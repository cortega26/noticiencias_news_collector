"""Online WAL-safe SQLite backup utility with integrity verification and pruning.

Uses ``sqlite3.Connection.backup()`` so backups are transactionally consistent
even while the collector or serving process is actively writing in WAL mode.
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def backup_sqlite_db(
    source_db: Path,
    backup_dir: Path,
    *,
    keep: int = 14,
    timestamp: str | None = None,
) -> Path:
    """Create a verified online SQLite backup and prune backups older than ``keep``."""
    src_path = Path(source_db)
    if not src_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {src_path}")
    if keep < 1:
        raise ValueError("keep must be >= 1")

    dest_dir = Path(backup_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    stamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = src_path.stem
    tmp_path = dest_dir / f".{stem}-{stamp}.db.tmp"
    final_path = dest_dir / f"{stem}-{stamp}.db"

    src_conn = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30.0)
    dst_conn = sqlite3.connect(str(tmp_path))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
        check_rows = dst_conn.execute("PRAGMA quick_check").fetchall()
        if check_rows != [("ok",)]:
            raise RuntimeError(f"Backup integrity check failed: {check_rows!r}")
    except Exception:
        dst_conn.close()
        src_conn.close()
        tmp_path.unlink(missing_ok=True)
        raise
    else:
        dst_conn.close()
        src_conn.close()

    tmp_path.replace(final_path)
    prune_old_backups(dest_dir, prefix=f"{stem}-", suffix=".db", keep=keep)
    return final_path


def prune_old_backups(
    backup_dir: Path, *, prefix: str, suffix: str = ".db", keep: int = 14
) -> list[Path]:
    """Delete oldest matching backups beyond the newest ``keep`` files."""
    candidates = sorted(
        (
            p
            for p in Path(backup_dir).iterdir()
            if p.is_file() and p.name.startswith(prefix) and p.name.endswith(suffix)
        ),
        key=lambda p: p.name,
    )
    if len(candidates) <= keep:
        return []
    to_remove = candidates[: len(candidates) - keep]
    for old_file in to_remove:
        old_file.unlink(missing_ok=True)
    return to_remove


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a WAL-safe verified SQLite backup with retention pruning."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("data/news_v3.db"),
        help="Path to source SQLite database (default: data/news_v3.db)",
    )
    parser.add_argument(
        "--dest-dir",
        type=Path,
        default=Path("data/backups"),
        help="Directory to write backups into (default: data/backups)",
    )
    parser.add_argument(
        "--keep",
        type=int,
        default=14,
        help="Number of newest backups to retain (default: 14)",
    )
    args = parser.parse_args(argv)
    created = backup_sqlite_db(args.source, args.dest_dir, keep=args.keep)
    print(f"Created verified backup: {created}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
