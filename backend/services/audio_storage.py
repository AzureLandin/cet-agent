from __future__ import annotations

import os
import uuid
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath


class AudioStorage(ABC):
    """Abstract object storage interface for synthesized listening audio."""

    @abstractmethod
    def exists(self, object_key: str) -> bool:
        """Return True if the stored audio object exists."""

    @abstractmethod
    def put_bytes(self, object_key: str, data: bytes, content_type: str | None = None) -> None:
        """Persist audio bytes atomically under object_key."""

    @abstractmethod
    def get_file_path(self, object_key: str) -> Path:
        """Return a readable local file path for streaming playback."""

    @abstractmethod
    def read_bytes(self, object_key: str) -> bytes:
        """Read and return the full audio bytes for object_key."""

    @abstractmethod
    def delete(self, object_key: str) -> None:
        """Delete the stored audio object if it exists."""

    @abstractmethod
    def cleanup_temp_files(self) -> int:
        """Remove any leftover temporary upload/write files and return the count removed."""


class LocalAudioStorage(AudioStorage):
    """Local filesystem implementation of AudioStorage with atomic writes."""

    TEMP_PREFIX = ".tmp."

    def __init__(self, root_dir: str | os.PathLike[str]):
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_key(self, object_key: str) -> Path:
        if not isinstance(object_key, str) or not object_key.strip():
            raise ValueError("object_key must be a non-empty string.")
        if "\x00" in object_key or "\\" in object_key:
            raise ValueError("Invalid characters in object_key.")

        posix_path = PurePosixPath(object_key.strip())
        if posix_path.is_absolute() or any(part in ("", ".", "..") for part in posix_path.parts):
            raise ValueError(f"Unsafe object_key: {object_key!r}")

        resolved = (self.root_dir / Path(*posix_path.parts)).resolve()
        if resolved == self.root_dir or self.root_dir not in resolved.parents:
            raise ValueError(f"Path traversal detected for object_key: {object_key!r}")
        return resolved

    def exists(self, object_key: str) -> bool:
        target = self._resolve_key(object_key)
        return target.is_file()

    def put_bytes(self, object_key: str, data: bytes, content_type: str | None = None) -> None:
        if not data:
            raise ValueError("Audio payload cannot be empty.")

        target = self._resolve_key(object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.parent / f"{self.TEMP_PREFIX}{uuid.uuid4().hex}"

        try:
            with open(tmp_path, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def get_file_path(self, object_key: str) -> Path:
        return self._resolve_key(object_key)

    def read_bytes(self, object_key: str) -> bytes:
        target = self._resolve_key(object_key)
        return target.read_bytes()

    def delete(self, object_key: str) -> None:
        target = self._resolve_key(object_key)
        target.unlink(missing_ok=True)

    def cleanup_temp_files(self) -> int:
        removed = 0
        if not self.root_dir.exists():
            return 0
        for candidate in self.root_dir.rglob(f"{self.TEMP_PREFIX}*"):
            if candidate.is_file():
                try:
                    candidate.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
        return removed
