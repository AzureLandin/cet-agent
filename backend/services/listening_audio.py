from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from db import DB
from services.audio_storage import AudioStorage


class AudioAccessError(ValueError):
    """Raised when an audio request references a missing or invalid exercise/item."""

    def __init__(self, error_code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code


class _InflightSynthesis:
    def __init__(self):
        self.event = threading.Event()
        self.result: dict[str, Any] | None = None
        self.error: Exception | None = None


def compute_synthesis_key(
    *,
    scope: str,
    owner_user_id: int | None,
    transcript: str,
    model: str,
    voice: str,
    speed: float,
    audio_format: str,
) -> str:
    """Compute a deterministic SHA-256 synthesis key isolated by scope and owner."""
    normalized_owner = None if scope == "public" else int(owner_user_id)  # type: ignore[arg-type]
    payload = {
        "scope": scope,
        "owner_user_id": normalized_owner,
        "transcript": transcript,
        "model": model,
        "voice": voice,
        "speed": float(speed),
        "format": audio_format,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def reconstruct_cloze_transcript(segments: list[dict[str, Any]]) -> str:
    """Reassemble the full English passage from ordered cloze segments."""
    parts: list[str] = []
    for seg in segments:
        if seg.get("type") == "text":
            parts.append(str(seg.get("text") or ""))
        else:
            parts.append(str(seg.get("answer") or ""))
    return "".join(parts).strip()


class ListeningAudioService:
    """Coordinates on-demand TTS synthesis, single-flight deduplication, caching, and played tracking."""

    def __init__(self, db: DB, storage: AudioStorage, tts_client: Any):
        self.db = db
        self.storage = storage
        self.tts_client = tts_client
        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, _InflightSynthesis] = {}

    def recover_stale_pending(self) -> tuple[int, int]:
        """Mark interrupted pending syntheses as failed and clean up leftover temp files."""
        recovered = self.db.execute(
            """
            UPDATE audio_assets
            SET status = 'failed',
                error_message = 'Recovered from interrupted synthesis.',
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'pending'
            """
        )
        cleaned = self.storage.cleanup_temp_files()
        return recovered, cleaned

    def _fetch_exercise(self, user_id: int, exercise_id: int) -> dict[str, Any]:
        row = self.db.fetchone(
            "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
            (exercise_id, user_id),
        )
        if not row:
            raise AudioAccessError("EXERCISE_NOT_FOUND", "练习不存在或无权访问。", 404)
        return row

    def _tts_params(self) -> tuple[str, str, float, str]:
        model = str(getattr(self.tts_client, "model", "mimo-v2.5-tts"))
        voice = str(getattr(self.tts_client, "voice", "mimo_default"))
        speed = float(getattr(self.tts_client, "speed", 1.0))
        audio_format = str(getattr(self.tts_client, "format", "mp3")).lower()
        return model, voice, speed, audio_format

    def _build_object_key(self, scope: str, owner_user_id: int | None, synthesis_key: str, audio_format: str) -> str:
        owner_segment = "shared" if scope == "public" else f"user_{int(owner_user_id)}"  # type: ignore[arg-type]
        return f"{scope}/{owner_segment}/{synthesis_key}.{audio_format}"

    def _lookup_ready_asset(self, synthesis_key: str) -> dict[str, Any] | None:
        row = self.db.fetchone(
            "SELECT * FROM audio_assets WHERE synthesis_key = ?",
            (synthesis_key,),
        )
        if not row or row.get("status") != "ready":
            return None
        object_key = row.get("object_key")
        if not object_key or not self.storage.exists(object_key):
            return None
        file_path: Path = self.storage.get_file_path(object_key)
        byte_size = row.get("byte_size")
        if byte_size is None and file_path.is_file():
            byte_size = file_path.stat().st_size
        return {
            "object_key": object_key,
            "file_path": file_path,
            "mime_type": row.get("mime_type") or "audio/mpeg",
            "byte_size": int(byte_size or 0),
            "cached": True,
        }

    def _mark_asset_pending(
        self,
        *,
        scope: str,
        owner_user_id: int | None,
        synthesis_key: str,
        audio_format: str,
        model: str,
        voice: str,
        speed: float,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO audio_assets (
                scope, owner_user_id, synthesis_key, status,
                audio_format, model, voice, speed, error_message, updated_at
            )
            VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, NULL, CURRENT_TIMESTAMP)
            ON CONFLICT(synthesis_key) DO UPDATE SET
                status = 'pending',
                error_message = NULL,
                updated_at = CURRENT_TIMESTAMP
            """,
            (scope, owner_user_id, synthesis_key, audio_format, model, voice, speed),
        )

    def _mark_asset_ready(
        self,
        *,
        synthesis_key: str,
        object_key: str,
        mime_type: str,
        byte_size: int,
    ) -> None:
        self.db.execute(
            """
            UPDATE audio_assets
            SET status = 'ready',
                object_key = ?,
                mime_type = ?,
                byte_size = ?,
                error_message = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE synthesis_key = ?
            """,
            (object_key, mime_type, byte_size, synthesis_key),
        )

    def _mark_asset_failed(self, synthesis_key: str, exc: Exception) -> None:
        raw_msg = str(exc) or exc.__class__.__name__
        sanitizer = getattr(self.tts_client, "sanitize_text", None)
        safe_msg = sanitizer(raw_msg) if callable(sanitizer) else raw_msg
        safe_msg = safe_msg[:500]
        try:
            self.db.execute(
                """
                UPDATE audio_assets
                SET status = 'failed',
                    error_message = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE synthesis_key = ?
                """,
                (safe_msg, synthesis_key),
            )
        except Exception:
            pass

    def _ensure_audio(self, scope: str, owner_user_id: int | None, transcript: str) -> dict[str, Any]:
        model, voice, speed, audio_format = self._tts_params()
        synthesis_key = compute_synthesis_key(
            scope=scope,
            owner_user_id=owner_user_id,
            transcript=transcript,
            model=model,
            voice=voice,
            speed=speed,
            audio_format=audio_format,
        )

        cached = self._lookup_ready_asset(synthesis_key)
        if cached is not None:
            return cached

        with self._inflight_lock:
            existing_holder = self._inflight.get(synthesis_key)
            if existing_holder is not None:
                holder = existing_holder
                is_leader = False
            else:
                holder = _InflightSynthesis()
                self._inflight[synthesis_key] = holder
                is_leader = True

        if not is_leader:
            holder.event.wait()
            if holder.error is not None:
                raise holder.error
            assert holder.result is not None
            return {**holder.result, "cached": True}

        try:
            cached_again = self._lookup_ready_asset(synthesis_key)
            if cached_again is not None:
                holder.result = cached_again
                return cached_again

            self._mark_asset_pending(
                scope=scope,
                owner_user_id=owner_user_id,
                synthesis_key=synthesis_key,
                audio_format=audio_format,
                model=model,
                voice=voice,
                speed=speed,
            )

            audio_bytes, mime_type = self.tts_client.synthesize(transcript)
            object_key = self._build_object_key(scope, owner_user_id, synthesis_key, audio_format)
            self.storage.put_bytes(object_key, audio_bytes, content_type=mime_type)
            self._mark_asset_ready(
                synthesis_key=synthesis_key,
                object_key=object_key,
                mime_type=mime_type,
                byte_size=len(audio_bytes),
            )
            result = {
                "object_key": object_key,
                "file_path": self.storage.get_file_path(object_key),
                "mime_type": mime_type,
                "byte_size": len(audio_bytes),
                "cached": False,
            }
            holder.result = result
            return result
        except Exception as exc:
            self._mark_asset_failed(synthesis_key, exc)
            holder.error = exc
            raise
        finally:
            with self._inflight_lock:
                self._inflight.pop(synthesis_key, None)
            holder.event.set()

    def ensure_cloze_audio(self, user_id: int, exercise_id: int) -> dict[str, Any]:
        row = self._fetch_exercise(user_id, exercise_id)
        if row["mode"] != "cloze":
            raise AudioAccessError("INVALID_EXERCISE_MODE", "当前练习模式不支持整段音频。", 400)

        segments = json.loads(row.get("segments_json") or "[]")
        transcript = reconstruct_cloze_transcript(segments)
        if not transcript:
            raise AudioAccessError("EMPTY_TRANSCRIPT", "练习原文为空，无法合成音频。", 400)

        scope = row["scope"]
        owner_user_id = None if scope == "public" else int(row["user_id"])
        material_ids = [int(mid) for mid in json.loads(row.get("material_ids_json") or "[]")]
        info = self._ensure_audio(scope, owner_user_id, transcript)
        info["material_ids"] = material_ids
        return info

    def ensure_item_audio(self, user_id: int, exercise_id: int, item_id: int) -> dict[str, Any]:
        row = self._fetch_exercise(user_id, exercise_id)
        if row["mode"] != "examples":
            raise AudioAccessError("INVALID_EXERCISE_MODE", "当前练习模式不支持单句音频。", 400)

        items = json.loads(row.get("items_json") or "[]")
        target_item = next((it for it in items if int(it.get("id", -1)) == int(item_id)), None)
        if target_item is None:
            raise AudioAccessError("ITEM_NOT_FOUND", "例句不存在。", 404)

        transcript = str(target_item.get("transcript") or "").strip()
        if not transcript:
            raise AudioAccessError("EMPTY_TRANSCRIPT", "例句原文为空，无法合成音频。", 400)

        scope = row["scope"]
        owner_user_id = None if scope == "public" else int(row["user_id"])
        material_id = target_item.get("material_id")
        material_ids = [int(material_id)] if material_id is not None else []
        info = self._ensure_audio(scope, owner_user_id, transcript)
        info["material_ids"] = material_ids
        info["item_id"] = int(item_id)
        return info

    def record_material_played(self, user_id: int, material_ids: list[int]) -> None:
        for mid in material_ids:
            self.db.execute(
                """
                INSERT INTO listening_material_history (user_id, material_id, played_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id, material_id) DO UPDATE SET
                    played_at = CURRENT_TIMESTAMP
                """,
                (user_id, int(mid)),
            )

    def mark_played(self, user_id: int, exercise_id: int, item_id: int | None = None) -> None:
        row = self._fetch_exercise(user_id, exercise_id)
        if item_id is not None:
            if row["mode"] != "examples":
                raise AudioAccessError("INVALID_EXERCISE_MODE", "当前练习模式不支持按句标记已听。", 400)
            items = json.loads(row.get("items_json") or "[]")
            target_item = next((it for it in items if int(it.get("id", -1)) == int(item_id)), None)
            if target_item is None:
                raise AudioAccessError("ITEM_NOT_FOUND", "例句不存在。", 404)
            material_id = target_item.get("material_id")
            material_ids = [int(material_id)] if material_id is not None else []
        else:
            material_ids = [int(mid) for mid in json.loads(row.get("material_ids_json") or "[]")]

        self.record_material_played(user_id, material_ids)
