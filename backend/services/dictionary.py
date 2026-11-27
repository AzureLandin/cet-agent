from __future__ import annotations

import os
import sqlite3
from pathlib import Path


class DictionaryUnavailableError(RuntimeError):
    """Raised when the read-only ECDICT SQLite index cannot be opened or queried."""


def normalize_word(text: str) -> str:
    """Normalize a word/phrase for case- and whitespace-insensitive lookup."""
    return " ".join((text or "").casefold().split())


def normalize_display_word(text: str) -> str:
    """Trim outer whitespace and collapse internal whitespace while keeping casing."""
    return " ".join((text or "").split())


def _prefix_upper_bound(prefix: str) -> str:
    if not prefix:
        return ""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


class DictionaryService:
    """Read-only ECDICT SQLite query service."""

    def __init__(self, db_path: str):
        self.db_path = (db_path or "").strip()

    def _open_readonly(self) -> sqlite3.Connection:
        if not self.db_path:
            raise DictionaryUnavailableError("词典索引路径未配置，暂时无法检索。")
        if not os.path.isfile(self.db_path):
            raise DictionaryUnavailableError("词典索引文件不存在，暂时无法检索。")
        uri = f"{Path(self.db_path).resolve().as_uri()}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error as exc:
            raise DictionaryUnavailableError("词典索引暂时不可用，请稍后重试。") from exc

    def search_terms(self, query: str, limit: int = 20) -> list[dict]:
        norm_q = normalize_word(query)
        if not norm_q:
            return []
        upper = _prefix_upper_bound(norm_q)
        safe_limit = max(1, min(int(limit), 50))
        sql = """
            SELECT word, meaning, lemma, tag
            FROM terms
            WHERE norm_key >= ? AND norm_key < ?
            ORDER BY (norm_key = ?) DESC, cet DESC, (freq > 0) DESC, freq ASC, norm_key ASC
            LIMIT ?
        """
        conn = self._open_readonly()
        try:
            rows = conn.execute(sql, (norm_q, upper, norm_q, safe_limit)).fetchall()
            return [
                {
                    "word": row["word"],
                    "meaning": row["meaning"],
                    "lemma": row["lemma"] or None,
                    "tag": row["tag"] or None,
                }
                for row in rows
            ]
        except sqlite3.Error as exc:
            raise DictionaryUnavailableError("词典索引暂时不可用，请稍后重试。") from exc
        finally:
            conn.close()

    def lookup_exact(self, word: str) -> dict | None:
        norm_w = normalize_word(word)
        if not norm_w:
            return None
        sql = """
            SELECT term_key, word, meaning, lemma, tag
            FROM terms
            WHERE norm_key = ?
            LIMIT 1
        """
        conn = self._open_readonly()
        try:
            row = conn.execute(sql, (norm_w,)).fetchone()
            if row is None:
                return None
            return {
                "term_key": row["term_key"],
                "word": row["word"],
                "meaning": row["meaning"],
                "lemma": row["lemma"] or None,
                "tag": row["tag"] or None,
            }
        except sqlite3.Error as exc:
            raise DictionaryUnavailableError("词典索引暂时不可用，请稍后重试。") from exc
        finally:
            conn.close()

    def resolve_saved_terms(self, keys: list[str]) -> dict[str, dict]:
        if not keys:
            return {}
        conn = self._open_readonly()
        result = {}
        try:
            for start in range(0, len(keys), 500):
                batch = keys[start:start + 500]
                placeholders = ','.join('?' for _ in batch)
                for row in conn.execute(
                    f'SELECT term_key, meaning, lemma FROM terms WHERE term_key IN ({placeholders})', batch
                ):
                    result[row['term_key']] = dict(row)
            return result
        except sqlite3.Error as exc:
            raise DictionaryUnavailableError('词典索引暂时不可用，请稍后重试。') from exc
        finally:
            conn.close()
