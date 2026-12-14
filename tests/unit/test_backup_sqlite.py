"""Unit tests for online WAL-safe SQLite backup utility (Wave 5)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scripts.backup_sqlite import backup_sqlite_db, main


def _create_wal_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE articles (id INTEGER PRIMARY KEY, title TEXT)")
        conn.execute("INSERT INTO articles (title) VALUES ('Galapagos corals')")
        conn.commit()
    finally:
        conn.close()


def test_backup_sqlite_db_copies_wal_data_and_prunes_old_backups(tmp_path: Path):
    src = tmp_path / "news_v3.db"
    backups = tmp_path / "backups"
    _create_wal_db(src)

    b1 = backup_sqlite_db(src, backups, keep=2, timestamp="20261212T000000Z")
    b2 = backup_sqlite_db(src, backups, keep=2, timestamp="20261213T000000Z")
    b3 = backup_sqlite_db(src, backups, keep=2, timestamp="20261214T000000Z")

    assert not b1.exists()
    assert b2.is_file()
    assert b3.is_file()

    conn = sqlite3.connect(str(b3))
    try:
        rows = conn.execute("SELECT title FROM articles").fetchall()
    finally:
        conn.close()
    assert rows == [("Galapagos corals",)]


def test_backup_sqlite_db_validates_inputs_and_cli_entrypoint(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        backup_sqlite_db(tmp_path / "missing.db", tmp_path / "backups")

    src = tmp_path / "news_v3.db"
    _create_wal_db(src)
    with pytest.raises(ValueError):
        backup_sqlite_db(src, tmp_path / "backups", keep=0)

    exit_code = main(
        [
            "--source",
            str(src),
            "--dest-dir",
            str(tmp_path / "cli-backups"),
            "--keep",
            "3",
        ]
    )
    assert exit_code == 0
    assert len(list((tmp_path / "cli-backups").glob("news_v3-*.db"))) == 1
