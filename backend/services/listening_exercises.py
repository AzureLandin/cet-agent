from __future__ import annotations

import hashlib
import json
import random
import re
from typing import Any

from db import DB
from services.dictionary import DictionaryService, DictionaryUnavailableError, normalize_word

RULE_VERSION = 1
EXAMPLES_COUNT = 3
CLOZE_MIN_WORDS = 2
CLOZE_MAX_WORDS = 6
CLOZE_AUTO_COUNT = 5


class ExerciseValidationError(ValueError):
    """Raised when user input or notebook state cannot produce an exercise."""

    def __init__(self, error_code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code


class GenerationFailedError(RuntimeError):
    """Raised when the text model fails or produces invalid output after retry."""


def normalize_answer(text: str) -> str:
    return " ".join((text or "").casefold().split())


def compute_content_hash(text: str) -> str:
    normalized = " ".join((text or "").casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _build_word_pattern(word: str) -> re.Pattern[str]:
    tokens = (word or "").split()
    if not tokens:
        raise ValueError("Target word cannot be empty")
    body = r"\s+".join(re.escape(tok) for tok in tokens)
    return re.compile(rf"(?<![A-Za-z0-9_]){body}(?![A-Za-z0-9_])", re.IGNORECASE)


def sentence_matches_word(sentence: str, word: str) -> bool:
    if not sentence or not sentence.strip():
        return False
    pattern = _build_word_pattern(word)
    return bool(pattern.search(sentence))


def build_cloze_segments(text: str, targets: list[dict]) -> tuple[list[dict], list[str]]:
    """
    Match target words/phrases in `text` using longest-phrase-first, non-overlapping spans.
    Every non-overlapping occurrence of every target is blanked to prevent leakage.
    Returns (segments, missing_words).
    """
    if not text or not text.strip():
        return [], [t["word"] for t in targets]

    sorted_targets = sorted(
        targets,
        key=lambda t: (-len(t["word"].split()), -len(t["word"]), t["norm_word"]),
    )

    claimed: list[tuple[int, int, str]] = []  # (start, end, norm_word)

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= c_start or start >= c_end) for c_start, c_end, _ in claimed)

    for target in sorted_targets:
        pattern = _build_word_pattern(target["word"])
        for match in pattern.finditer(text):
            s, e = match.span()
            if not _overlaps(s, e):
                claimed.append((s, e, target["norm_word"]))

    covered_norms = {norm for _, _, norm in claimed}
    missing = [t["word"] for t in targets if t["norm_word"] not in covered_norms]
    if missing:
        return [], missing

    claimed.sort(key=lambda item: item[0])
    segments: list[dict] = []
    cursor = 0
    blank_id = 1
    for start, end, _ in claimed:
        if start > cursor:
            segments.append({"type": "text", "text": text[cursor:start]})
        segments.append({"type": "blank", "id": blank_id, "answer": text[start:end]})
        blank_id += 1
        cursor = end
    if cursor < len(text):
        segments.append({"type": "text", "text": text[cursor:]})

    # Safety check: ensure no target word leaks in any text segment
    for seg in segments:
        if seg["type"] == "text":
            for target in sorted_targets:
                if _build_word_pattern(target["word"]).search(seg["text"]):
                    return [], [target["word"]]

    return segments, []


def _extract_json_payload(raw: str) -> dict[str, Any] | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            return None
    return None


def _parse_cloze_response(raw: str) -> str:
    payload = _extract_json_payload(raw)
    if payload is not None:
        for key in ("paragraph", "text", "passage", "content"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                return " ".join(val.strip().split())
    cleaned = (raw or "").strip()
    if cleaned and not cleaned.startswith("{"):
        return " ".join(cleaned.split())
    return ""


def _parse_examples_response(raw: str) -> list[str]:
    payload = _extract_json_payload(raw)
    candidates: list[str] = []
    if payload is not None:
        raw_list = payload.get("sentences")
        if raw_list is None:
            raw_list = payload.get("items")
        if raw_list is None:
            raw_list = payload.get("examples")
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, str) and entry.strip():
                    candidates.append(" ".join(entry.strip().split()))
                elif isinstance(entry, dict):
                    txt = entry.get("transcript") or entry.get("sentence") or entry.get("text")
                    if isinstance(txt, str) and txt.strip():
                        candidates.append(" ".join(txt.strip().split()))
    return candidates


def resolve_targets_and_scope(
    rows: list[dict],
    dictionary_service: DictionaryService,
    use_personal: bool,
) -> tuple[list[dict], str, str]:
    """
    Resolve authoritative word meanings and sharing scope on the server.
    Returns (targets_snapshot, scope, target_key).
    """
    public_keys = [r["term_key"] for r in rows if r.get("is_public") and r.get("term_key")]
    dict_terms: dict[str, dict] = {}
    if public_keys:
        dict_terms = dictionary_service.resolve_saved_terms(public_keys)

    targets: list[dict] = []
    has_personal_content = False

    for row in rows:
        is_public_word = bool(row.get("is_public")) and bool(row.get("term_key"))
        personal_meaning = (row.get("personal_meaning") or "").strip() or None

        if not is_public_word:
            has_personal_content = True
            effective_meaning = personal_meaning
            effective_source = row.get("meaning_source") or "private"
            term_key = None
        elif use_personal and personal_meaning is not None:
            has_personal_content = True
            effective_meaning = personal_meaning
            effective_source = "user"
            term_key = row["term_key"]
        else:
            term = dict_terms.get(row["term_key"], {})
            effective_meaning = term.get("meaning")
            effective_source = "dictionary"
            term_key = row["term_key"]

        targets.append(
            {
                "word": row["word"],
                "norm_word": row.get("norm_word") or normalize_word(row["word"]),
                "term_key": term_key,
                "is_public": is_public_word,
                "meaning": effective_meaning,
                "meaning_source": effective_source,
            }
        )

    scope = "user" if has_personal_content else "public"
    target_key = compute_target_key(targets, scope)
    return targets, scope, target_key


def compute_target_key(targets: list[dict], scope: str) -> str:
    if scope == "public":
        canonical = sorted(
            [
                {
                    "norm_word": t["norm_word"],
                    "term_key": t.get("term_key") or "",
                }
                for t in targets
            ],
            key=lambda item: (item["norm_word"], item["term_key"]),
        )
    else:
        canonical = sorted(
            [
                {
                    "norm_word": t["norm_word"],
                    "term_key": t.get("term_key") or "",
                    "meaning_source": t.get("meaning_source") or "",
                    "meaning": t.get("meaning") or "",
                }
                for t in targets
            ],
            key=lambda item: (
                item["norm_word"],
                item["term_key"],
                item["meaning_source"],
                item["meaning"],
            ),
        )
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _format_target_descriptions(targets: list[dict]) -> str:
    lines = []
    for t in targets:
        meaning = t.get("meaning")
        if meaning:
            lines.append(f"- {t['word']} ({meaning})")
        else:
            lines.append(f"- {t['word']}")
    return "\n".join(lines)


def _generate_cloze_material(
    model_client: Any,
    targets: list[dict],
    level: str,
    existing_hashes: set[str],
) -> dict:
    target_desc = _format_target_descriptions(targets)
    system_prompt = (
        f"You are an English listening material writer for {level} students. "
        "Write one natural, coherent English paragraph suitable for listening dictation. "
        "Every target word/phrase MUST appear in its exact given form as a standalone word or phrase "
        "(do not inflect or embed inside another word). "
        'Return JSON only: {"paragraph": "..."}.'
    )
    user_prompt = (
        f"Level: {level}\n"
        f"Target words/phrases (all must be included in exact form):\n{target_desc}\n"
        "Write 2 to 4 natural sentences forming one paragraph."
    )

    last_error = ""
    for attempt in range(2):
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if attempt == 1 and last_error:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"The previous output was rejected: {last_error}. "
                        "Please regenerate a fresh paragraph that strictly includes every exact target word/phrase "
                        "with non-overlapping positions."
                    ),
                }
            )
        try:
            raw = model_client.chat_completion(messages, response_format={"type": "json_object"})
        except Exception as exc:
            last_error = f"Model call failed: {exc}"
            continue

        paragraph = _parse_cloze_response(raw)
        if not paragraph:
            last_error = "Empty paragraph"
            continue

        c_hash = compute_content_hash(paragraph)
        if c_hash in existing_hashes:
            last_error = "Duplicate paragraph already exists"
            continue

        segments, missing = build_cloze_segments(paragraph, targets)
        if missing:
            last_error = f"Missing or overlapped target words: {', '.join(missing)}"
            continue

        return {
            "content_json": json.dumps(
                {"segments": segments, "full_text": paragraph},
                ensure_ascii=False,
            ),
            "content_hash": c_hash,
            "segments": segments,
        }

    raise GenerationFailedError(last_error or "Failed to generate valid cloze paragraph")


def _generate_example_materials(
    model_client: Any,
    target: dict,
    level: str,
    needed: int,
    existing_hashes: set[str],
) -> list[dict]:
    if needed <= 0:
        return []

    target_desc = _format_target_descriptions([target])
    system_prompt = (
        f"You are an English listening material writer for {level} students. "
        "Write distinct, natural English sentences in different everyday/academic contexts. "
        "Each sentence MUST contain the exact target word/phrase as a standalone word or phrase. "
        'Return JSON only: {"sentences": ["...", ...]}.'
    )

    accepted: list[dict] = []
    seen_hashes = set(existing_hashes)
    last_error = ""

    for attempt in range(2):
        remaining = needed - len(accepted)
        if remaining <= 0:
            break

        avoid_list = [item["transcript"] for item in accepted]
        extra = ""
        if avoid_list:
            extra += "\nDo not repeat these sentences:\n" + "\n".join(f"- {s}" for s in avoid_list)
        if attempt == 1 and last_error:
            extra += f"\nPrevious batch had issues ({last_error}). Please provide {remaining} valid distinct sentence(s)."

        user_prompt = (
            f"Level: {level}\n"
            f"Target word/phrase:\n{target_desc}\n"
            f"Generate {remaining} distinct sentence(s).{extra}"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        try:
            raw = model_client.chat_completion(messages, response_format={"type": "json_object"})
        except Exception as exc:
            last_error = f"Model call failed: {exc}"
            continue

        candidates = _parse_examples_response(raw)
        if not candidates:
            last_error = "Empty sentence list"
            continue

        reasons: list[str] = []
        for sentence in candidates:
            if len(accepted) >= needed:
                break
            if not sentence_matches_word(sentence, target["word"]):
                reasons.append(f"missing exact word '{target['word']}'")
                continue
            c_hash = compute_content_hash(sentence)
            if c_hash in seen_hashes:
                reasons.append("duplicate sentence")
                continue
            seen_hashes.add(c_hash)
            accepted.append(
                {
                    "transcript": sentence,
                    "content_json": json.dumps(
                        {"transcript": sentence, "word": target["word"]},
                        ensure_ascii=False,
                    ),
                    "content_hash": c_hash,
                }
            )
        if len(accepted) < needed:
            last_error = "; ".join(reasons) if reasons else f"only {len(accepted)}/{needed} valid sentences"

    if len(accepted) < needed:
        raise GenerationFailedError(last_error or "Failed to generate enough valid example sentences")

    return accepted


def _fetch_pool_materials(
    db: DB,
    scope: str,
    owner_user_id: int | None,
    mode: str,
    level: str,
    target_key: str,
) -> list[dict]:
    if scope == "public":
        return db.fetchall(
            """
            SELECT *
            FROM listening_materials
            WHERE scope = 'public'
              AND owner_user_id IS NULL
              AND mode = ?
              AND level = ?
              AND rule_version = ?
              AND target_key = ?
            ORDER BY id ASC
            """,
            (mode, level, RULE_VERSION, target_key),
        )
    return db.fetchall(
        """
        SELECT *
        FROM listening_materials
        WHERE scope = 'user'
          AND owner_user_id = ?
          AND mode = ?
          AND level = ?
          AND rule_version = ?
          AND target_key = ?
        ORDER BY id ASC
        """,
        (owner_user_id, mode, level, RULE_VERSION, target_key),
    )


def _fetch_user_seen_material_ids(db: DB, user_id: int) -> set[int]:
    rows = db.fetchall(
        "SELECT material_id FROM listening_material_history WHERE user_id = ?",
        (user_id,),
    )
    return {int(r["material_id"]) for r in rows}


def _record_user_material_history(db: DB, user_id: int, material_ids: list[int]) -> None:
    for mid in material_ids:
        db.execute(
            """
            INSERT OR IGNORE INTO listening_material_history (user_id, material_id)
            VALUES (?, ?)
            """,
            (user_id, mid),
        )


def _insert_material(
    db: DB,
    scope: str,
    owner_user_id: int | None,
    mode: str,
    level: str,
    target_key: str,
    content_json: str,
    content_hash: str,
) -> int:
    return db.lastrowid(
        """
        INSERT INTO listening_materials (
            scope, owner_user_id, mode, level, rule_version, target_key, content_json, content_hash
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (scope, owner_user_id, mode, level, RULE_VERSION, target_key, content_json, content_hash),
    )


def _acquire_cloze_material(
    db: DB,
    model_client: Any,
    user_id: int,
    scope: str,
    owner_user_id: int | None,
    level: str,
    target_key: str,
    targets: list[dict],
    exclude_material_ids: set[int] | None = None,
) -> tuple[int, list[dict]]:
    pool = _fetch_pool_materials(db, scope, owner_user_id, "cloze", level, target_key)
    seen_ids = _fetch_user_seen_material_ids(db, user_id)
    if exclude_material_ids:
        seen_ids = seen_ids | exclude_material_ids

    unseen = [m for m in pool if int(m["id"]) not in seen_ids]
    if unseen:
        chosen = unseen[0]
        content = json.loads(chosen["content_json"])
        return int(chosen["id"]), content["segments"]

    existing_hashes = {m["content_hash"] for m in pool}
    generated = _generate_cloze_material(model_client, targets, level, existing_hashes)
    material_id = _insert_material(
        db,
        scope,
        owner_user_id,
        "cloze",
        level,
        target_key,
        generated["content_json"],
        generated["content_hash"],
    )
    return material_id, generated["segments"]


def _acquire_examples_materials(
    db: DB,
    model_client: Any,
    user_id: int,
    scope: str,
    owner_user_id: int | None,
    level: str,
    target_key: str,
    targets: list[dict],
    exclude_material_ids: set[int] | None = None,
) -> tuple[list[int], list[dict]]:
    pool = _fetch_pool_materials(db, scope, owner_user_id, "examples", level, target_key)
    seen_ids = _fetch_user_seen_material_ids(db, user_id)
    if exclude_material_ids:
        seen_ids = seen_ids | exclude_material_ids

    unseen = [m for m in pool if int(m["id"]) not in seen_ids]
    chosen_materials = unseen[:EXAMPLES_COUNT]
    needed = EXAMPLES_COUNT - len(chosen_materials)

    existing_hashes = {m["content_hash"] for m in pool}
    if needed > 0:
        generated_list = _generate_example_materials(
            model_client, targets[0], level, needed, existing_hashes
        )
        for gen in generated_list:
            mid = _insert_material(
                db,
                scope,
                owner_user_id,
                "examples",
                level,
                target_key,
                gen["content_json"],
                gen["content_hash"],
            )
            chosen_materials.append(
                {
                    "id": mid,
                    "content_json": gen["content_json"],
                    "content_hash": gen["content_hash"],
                }
            )

    material_ids: list[int] = []
    items: list[dict] = []
    for idx, mat in enumerate(chosen_materials, start=1):
        material_ids.append(int(mat["id"]))
        content = json.loads(mat["content_json"])
        items.append({"id": idx, "material_id": int(mat["id"]), "transcript": content["transcript"]})

    return material_ids, items


def _create_exercise_record(
    db: DB,
    user_id: int,
    mode: str,
    level: str,
    scope: str,
    target_key: str,
    targets: list[dict],
    material_ids: list[int],
    segments: list[dict],
    items: list[dict],
) -> dict:
    with db.transaction() as cur:
        cur.execute(
            "UPDATE listening_exercises SET is_current = 0 WHERE user_id = ? AND is_current = 1",
            (user_id,),
        )
        cur.execute(
            """
            INSERT INTO listening_exercises (
                user_id, mode, level, scope, rule_version, target_key,
                targets_snapshot_json, material_ids_json, segments_json, items_json,
                answers_json, revealed_item_ids_json, results_json, is_current
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', '[]', NULL, 1)
            """,
            (
                user_id,
                mode,
                level,
                scope,
                RULE_VERSION,
                target_key,
                json.dumps(targets, ensure_ascii=False),
                json.dumps(material_ids),
                json.dumps(segments, ensure_ascii=False),
                json.dumps(items, ensure_ascii=False),
            ),
        )
        exercise_id = cur.lastrowid
        for mid in material_ids:
            cur.execute(
                """
                INSERT OR IGNORE INTO listening_material_history (user_id, material_id)
                VALUES (?, ?)
                """,
                (user_id, mid),
            )
        cur.execute(
            "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
            (exercise_id, user_id),
        )
        row = cur.fetchone()
    assert row is not None
    return row


def serialize_exercise(row: dict) -> dict:
    mode = row["mode"]
    raw_segments = json.loads(row.get("segments_json") or "[]")
    raw_items = json.loads(row.get("items_json") or "[]")
    answers = json.loads(row.get("answers_json") or "{}")
    revealed_ids = set(json.loads(row.get("revealed_item_ids_json") or "[]"))
    raw_results = row.get("results_json")
    results = json.loads(raw_results) if raw_results is not None else None

    public_segments: list[dict] = []
    if mode == "cloze":
        for seg in raw_segments:
            if seg["type"] == "text":
                public_segments.append({"type": "text", "text": seg["text"]})
            else:
                # Never expose answer in segments!
                public_segments.append({"type": "blank", "id": seg["id"]})

    public_items: list[dict] = []
    if mode == "examples":
        for item in raw_items:
            entry: dict[str, Any] = {"id": item["id"]}
            if item["id"] in revealed_ids:
                entry["transcript"] = item["transcript"]
            public_items.append(entry)

    return {
        "id": row["id"],
        "mode": mode,
        "level": row["level"],
        "segments": public_segments,
        "items": public_items,
        "answers": answers,
        "results": results,
    }


def select_words_for_exercise(
    db: DB,
    user_id: int,
    mode: str,
    selection: str,
    word_ids: list[int] | None,
) -> tuple[str, list[dict]]:
    """
    Validate and select user_words rows for exercise creation.
    Returns (effective_mode, selected_rows).
    """
    if selection == "manual":
        if not isinstance(word_ids, list) or not all(isinstance(wid, int) and not isinstance(wid, bool) for wid in word_ids):
            raise ExerciseValidationError("INVALID_WORD_IDS", "请提供有效的生词 ID 列表。")
        unique_ids = list(dict.fromkeys(word_ids))
        if mode == "cloze" and not (CLOZE_MIN_WORDS <= len(unique_ids) <= CLOZE_MAX_WORDS):
            raise ExerciseValidationError(
                "INVALID_WORD_COUNT",
                f"多词段落听写需要选择 {CLOZE_MIN_WORDS} 到 {CLOZE_MAX_WORDS} 个生词。",
            )
        if mode == "examples" and len(unique_ids) != 1:
            raise ExerciseValidationError(
                "INVALID_WORD_COUNT",
                "单词多语境精听需要选择 1 个生词。",
            )

        placeholders = ",".join("?" for _ in unique_ids)
        rows = db.fetchall(
            f"""
            SELECT *
            FROM user_words
            WHERE user_id = ? AND id IN ({placeholders})
            """,
            [user_id, *unique_ids],
        )
        by_id = {int(r["id"]): r for r in rows}
        if len(by_id) != len(unique_ids):
            raise ExerciseValidationError("WORD_NOT_FOUND", "所选生词不存在或无权访问。", status_code=404)
        return mode, [by_id[wid] for wid in unique_ids]

    # selection == "auto"
    all_rows = db.fetchall(
        """
        SELECT *
        FROM user_words
        WHERE user_id = ?
        ORDER BY id ASC
        """,
        (user_id,),
    )
    if not all_rows:
        raise ExerciseValidationError(
            "EMPTY_NOTEBOOK",
            "生词本为空，请先搜索并收藏生词后再开始练习。",
        )

    if len(all_rows) == 1:
        # 1 word -> automatically switch to examples mode
        return "examples", [all_rows[0]]

    if mode == "examples":
        return "examples", [random.choice(all_rows)]

    # mode == "cloze" with >= 2 words
    if len(all_rows) <= CLOZE_AUTO_COUNT:
        return "cloze", list(all_rows)
    return "cloze", random.sample(all_rows, CLOZE_AUTO_COUNT)


def create_exercise(
    db: DB,
    dictionary_service: DictionaryService,
    model_client: Any,
    user_id: int,
    mode: str,
    level: str,
    selection: str,
    word_ids: list[int] | None,
    use_personal: bool,
) -> dict:
    effective_mode, rows = select_words_for_exercise(db, user_id, mode, selection, word_ids)
    try:
        targets, scope, target_key = resolve_targets_and_scope(rows, dictionary_service, use_personal)
    except DictionaryUnavailableError:
        raise

    owner_user_id = user_id if scope == "user" else None
    if effective_mode == "cloze":
        mat_id, segments = _acquire_cloze_material(
            db, model_client, user_id, scope, owner_user_id, level, target_key, targets
        )
        material_ids = [mat_id]
        items: list[dict] = []
    else:
        material_ids, items = _acquire_examples_materials(
            db, model_client, user_id, scope, owner_user_id, level, target_key, targets
        )
        segments = []

    row = _create_exercise_record(
        db, user_id, effective_mode, level, scope, target_key, targets, material_ids, segments, items
    )
    return serialize_exercise(row)


def get_current_exercise(db: DB, user_id: int) -> dict | None:
    row = db.fetchone(
        """
        SELECT *
        FROM listening_exercises
        WHERE user_id = ? AND is_current = 1
        ORDER BY id DESC
        LIMIT 1
        """,
        (user_id,),
    )
    if not row:
        return None
    return serialize_exercise(row)


def next_exercise(
    db: DB,
    model_client: Any,
    user_id: int,
    exercise_id: int,
) -> dict:
    row = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    if not row:
        raise ExerciseValidationError("EXERCISE_NOT_FOUND", "练习不存在或无权访问。", status_code=404)

    mode = row["mode"]
    level = row["level"]
    scope = row["scope"]
    target_key = row["target_key"]
    targets = json.loads(row["targets_snapshot_json"])
    prev_material_ids = {int(mid) for mid in json.loads(row["material_ids_json"])}
    owner_user_id = user_id if scope == "user" else None

    if mode == "cloze":
        mat_id, segments = _acquire_cloze_material(
            db,
            model_client,
            user_id,
            scope,
            owner_user_id,
            level,
            target_key,
            targets,
            exclude_material_ids=prev_material_ids,
        )
        material_ids = [mat_id]
        items: list[dict] = []
    else:
        material_ids, items = _acquire_examples_materials(
            db,
            model_client,
            user_id,
            scope,
            owner_user_id,
            level,
            target_key,
            targets,
            exclude_material_ids=prev_material_ids,
        )
        segments = []

    new_row = _create_exercise_record(
        db, user_id, mode, level, scope, target_key, targets, material_ids, segments, items
    )
    return serialize_exercise(new_row)


def save_exercise_draft(
    db: DB,
    user_id: int,
    exercise_id: int,
    answers: dict[str, str],
) -> dict:
    row = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    if not row:
        raise ExerciseValidationError("EXERCISE_NOT_FOUND", "练习不存在或无权访问。", status_code=404)
    if row["mode"] != "cloze":
        raise ExerciseValidationError(
            "INVALID_EXERCISE_MODE",
            "仅多词段落听写支持保存作答草稿。",
            status_code=400,
        )
    if row.get("results_json") is not None:
        raise ExerciseValidationError(
            "EXERCISE_ALREADY_CHECKED",
            "当前练习已核对答案，请先点击重做后再修改作答。",
            status_code=409,
        )

    db.execute(
        """
        UPDATE listening_exercises
        SET answers_json = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        """,
        (json.dumps(answers, ensure_ascii=False), exercise_id, user_id),
    )
    updated = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    assert updated is not None
    return serialize_exercise(updated)


def check_exercise(
    db: DB,
    user_id: int,
    exercise_id: int,
    answers: dict[str, str],
) -> dict:
    row = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    if not row:
        raise ExerciseValidationError("EXERCISE_NOT_FOUND", "练习不存在或无权访问。", status_code=404)
    if row["mode"] != "cloze":
        raise ExerciseValidationError(
            "INVALID_EXERCISE_MODE",
            "仅多词段落听写支持提交核对。",
            status_code=400,
        )

    segments = json.loads(row.get("segments_json") or "[]")
    results: dict[str, dict] = {}
    for seg in segments:
        if seg["type"] == "blank":
            blank_key = str(seg["id"])
            expected = seg["answer"]
            submitted = answers.get(blank_key, "")
            results[blank_key] = {
                "correct": normalize_answer(submitted) == normalize_answer(expected),
                "answer": expected,
            }

    db.execute(
        """
        UPDATE listening_exercises
        SET answers_json = ?, results_json = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        """,
        (
            json.dumps(answers, ensure_ascii=False),
            json.dumps(results, ensure_ascii=False),
            exercise_id,
            user_id,
        ),
    )
    updated = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    assert updated is not None
    return serialize_exercise(updated)


def reset_exercise(
    db: DB,
    user_id: int,
    exercise_id: int,
) -> dict:
    row = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    if not row:
        raise ExerciseValidationError("EXERCISE_NOT_FOUND", "练习不存在或无权访问。", status_code=404)
    if row["mode"] != "cloze":
        raise ExerciseValidationError(
            "INVALID_EXERCISE_MODE",
            "仅多词段落听写支持清空重做。",
            status_code=400,
        )

    db.execute(
        """
        UPDATE listening_exercises
        SET answers_json = '{}', results_json = NULL, updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        """,
        (exercise_id, user_id),
    )
    updated = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    assert updated is not None
    return serialize_exercise(updated)


def reveal_exercise_item(
    db: DB,
    user_id: int,
    exercise_id: int,
    item_id: int,
) -> dict:
    row = db.fetchone(
        "SELECT * FROM listening_exercises WHERE id = ? AND user_id = ?",
        (exercise_id, user_id),
    )
    if not row:
        raise ExerciseValidationError("EXERCISE_NOT_FOUND", "练习不存在或无权访问。", status_code=404)

    if row["mode"] != "examples":
        raise ExerciseValidationError("ITEM_NOT_FOUND", "仅例句精听支持逐句揭晓原文。", status_code=400)

    items = json.loads(row.get("items_json") or "[]")
    target_item = next((item for item in items if item["id"] == item_id), None)
    if target_item is None:
        raise ExerciseValidationError("ITEM_NOT_FOUND", "句子不存在。", status_code=404)

    revealed_ids = json.loads(row.get("revealed_item_ids_json") or "[]")
    if item_id not in revealed_ids:
        revealed_ids.append(item_id)
        db.execute(
            """
            UPDATE listening_exercises
            SET revealed_item_ids_json = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (json.dumps(revealed_ids), exercise_id, user_id),
        )

    return {"id": target_item["id"], "transcript": target_item["transcript"]}
