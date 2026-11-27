from __future__ import annotations

import base64
import binascii
from typing import Any

from services.http_client import create_httpx_client

AUDIO_MIME_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
}


class TTSUnavailableError(RuntimeError):
    """Raised when MiMo TTS is not configured on the server."""


class TTSSynthesisError(RuntimeError):
    """Raised when MiMo TTS fails or returns invalid audio data."""


class MiMoTTSClient:
    """Adapter for Xiaomi MiMo OpenAI-compatible chat completions audio synthesis."""

    def __init__(self, config: dict[str, Any] | None = None):
        cfg = config or {}
        self.api_key = str(cfg.get("api_key") or "").strip()
        self.base_url = str(cfg.get("base_url") or "https://api.xiaomimimo.com/v1").strip().rstrip("/")
        self.model = str(cfg.get("model") or "mimo-v2.5-tts").strip()
        self.voice = str(cfg.get("voice") or "mimo_default").strip()
        self.format = str(cfg.get("format") or "mp3").strip().lower()
        if self.format not in AUDIO_MIME_TYPES:
            raise ValueError(f"Unsupported TTS audio format: {self.format!r}")
        self.speed = float(cfg.get("speed") if cfg.get("speed") is not None else 1.0)
        self.timeout = float(cfg.get("timeout") if cfg.get("timeout") is not None else 60.0)

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    @property
    def mime_type(self) -> str:
        return AUDIO_MIME_TYPES[self.format]

    def sanitize_text(self, message: str) -> str:
        """Ensure the server API key never appears in error messages or logs."""
        if not message:
            return ""
        if self.api_key and self.api_key in message:
            return message.replace(self.api_key, "[REDACTED]")
        return message

    def _build_style_prompt(self, speed: float) -> str:
        if abs(speed - 1.0) < 1e-6:
            pace = "natural exam-standard pace (1.0x)"
        else:
            pace = f"clear pace at {speed:g}x speed"
        return (
            "Read the assistant's English text aloud clearly for CET-4/CET-6 listening dictation "
            f"with standard pronunciation and a {pace}."
        )

    def synthesize(self, text: str) -> tuple[bytes, str]:
        """Synthesize full English text into audio bytes and return (bytes, mime_type)."""
        if not self.is_configured:
            raise TTSUnavailableError("MiMo TTS API key is not configured.")

        cleaned = (text or "").strip()
        if not cleaned:
            raise TTSSynthesisError("Cannot synthesize empty text.")

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "user", "content": self._build_style_prompt(self.speed)},
                {"role": "assistant", "content": cleaned},
            ],
            "audio": {
                "format": self.format,
                "voice": self.voice,
            },
        }

        try:
            with create_httpx_client(timeout=self.timeout) as client:
                response = client.post(url, headers=headers, json=payload)
        except Exception as exc:
            raise TTSSynthesisError(self.sanitize_text(f"MiMo TTS request failed: {exc}")) from None

        if response.status_code >= 400:
            raise TTSSynthesisError(f"MiMo TTS gateway returned HTTP {response.status_code}.")

        try:
            body = response.json()
            b64_data = body["choices"][0]["message"]["audio"]["data"]
            if not isinstance(b64_data, str) or not b64_data.strip():
                raise ValueError("Missing base64 audio data")
            audio_bytes = base64.b64decode(b64_data.strip(), validate=True)
        except (ValueError, KeyError, IndexError, TypeError, binascii.Error):
            raise TTSSynthesisError("MiMo TTS returned invalid audio payload.") from None

        if not audio_bytes:
            raise TTSSynthesisError("MiMo TTS returned empty audio bytes.")

        return audio_bytes, self.mime_type
