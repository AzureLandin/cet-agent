from __future__ import annotations

import argparse
import csv
import hashlib
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

EXPECTED_CSV_SHA256 = "d1ecbdf9ee2b920afb6f430ca6b6bb9f559588cf0dff86e04bd255f9390843cc"
PINNED_COMMIT = "39cfb9672c0906b63569e0453c2e6abfb9ab182a"
DICT_VERSION = f"ecdict-{PINNED_COMMIT[:12]}"

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CSV_PATH = REPO_ROOT / "data" / "ecdict-validation" / "ecdict.csv"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "data" / "dictionary" / "ecdict.sqlite"


def normalize_key(text: str) -> str:
    return " ".join(text.casefold().split())


def extract_lemma(exchange: str) -> str | None:
    if not exchange:
        return None
    for part in exchange.split("/"):
        if part.startswith("0:"):
            lemma = part[2:].strip()
            if lemma:
                return lemma
    return None


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def build_dictionary(
    csv_path: Path,
    output_path: Path,
    license_path: Path | None = None,
    expected_sha256: str = EXPECTED_CSV_SHA256,
) -> dict:
    if not csv_path.is_file():
        raise FileNotFoundError(f"ECDICT CSV file not found: {csv_path}")

    actual_sha256 = compute_sha256(csv_path)
    if actual_sha256 != expected_sha256:
        raise ValueError(
            f"ECDICT CSV SHA-256 mismatch: expected {expected_sha256}, got {actual_sha256}"
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f".{output_path.name}.tmp.{os.getpid()}")
    if tmp_path.exists():
        tmp_path.unlink()

    row_count = 0
    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.execute("PRAGMA journal_mode = OFF;")
            conn.execute("PRAGMA synchronous = OFF;")
            conn.execute("PRAGMA temp_store = MEMORY;")
            conn.execute(
                """
                CREATE TABLE metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE terms (
                    term_key TEXT PRIMARY KEY,
                    word TEXT NOT NULL,
                    norm_key TEXT NOT NULL UNIQUE,
                    meaning TEXT NOT NULL,
                    tag TEXT NOT NULL DEFAULT '',
                    exchange TEXT NOT NULL DEFAULT '',
                    lemma TEXT,
                    cet INTEGER NOT NULL DEFAULT 0,
                    freq INTEGER NOT NULL DEFAULT 0,
                    dict_version TEXT NOT NULL
                )
                """
            )

            batch: list[tuple] = []
            batch_size = 5000
            with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f, strict=True)
                for r in reader:
                    if None in r or None in r.values():
                        raise ValueError(f"Malformed CSV row near word={r.get('word')!r}")
                    word = r["word"]
                    norm_key = normalize_key(word)
                    tag = r["tag"] or ""
                    exchange = r["exchange"] or ""
                    lemma = extract_lemma(exchange)
                    cet = 1 if ({"cet4", "cet6"} & set(tag.split())) else 0
                    freq = int(r["frq"] or 0)
                    batch.append(
                        (
                            norm_key,
                            word,
                            norm_key,
                            r["translation"] or "",
                            tag,
                            exchange,
                            lemma,
                            cet,
                            freq,
                            DICT_VERSION,
                        )
                    )
                    row_count += 1
                    if len(batch) >= batch_size:
                        conn.executemany(
                            "INSERT INTO terms VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            batch,
                        )
                        batch.clear()
                if batch:
                    conn.executemany(
                        "INSERT INTO terms VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        batch,
                    )
                    batch.clear()

            conn.execute("CREATE INDEX idx_terms_norm_key ON terms(norm_key)")
            built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.executemany(
                "INSERT INTO metadata (key, value) VALUES (?, ?)",
                [
                    ("dict_version", DICT_VERSION),
                    ("source_commit", PINNED_COMMIT),
                    ("csv_sha256", actual_sha256),
                    ("row_count", str(row_count)),
                    ("built_at", built_at),
                ],
            )
            conn.execute("ANALYZE;")
            conn.commit()
        finally:
            conn.close()

        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    copied_license = None
    src_license = license_path or (csv_path.parent / "LICENSE")
    if src_license.is_file():
        dst_license = output_path.parent / "LICENSE"
        if src_license.resolve() != dst_license.resolve():
            shutil.copy2(src_license, dst_license)
        copied_license = str(dst_license)

    return {
        "output": str(output_path),
        "dict_version": DICT_VERSION,
        "csv_sha256": actual_sha256,
        "row_count": row_count,
        "license": copied_license,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify pinned ECDICT CSV SHA-256 and build read-only SQLite index."
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_CSV_PATH,
        help=f"Path to ecdict.csv (default: {DEFAULT_CSV_PATH})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output SQLite path (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument(
        "--license",
        type=Path,
        default=None,
        help="Optional path to upstream LICENSE file (defaults to LICENSE beside CSV)",
    )
    args = parser.parse_args(argv)

    try:
        info = build_dictionary(args.csv, args.output, license_path=args.license)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Built {info['output']} ({info['row_count']} terms, version={info['dict_version']}, sha256={info['csv_sha256']})"
    )
    if info["license"]:
        print(f"Preserved upstream license at {info['license']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
