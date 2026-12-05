"""Regression tests for the standalone factory-reset verification script."""

from __future__ import annotations

import sqlite3

from scripts import verify_fix


def test_factory_reset_logs_missing_tables_and_continues(tmp_path, monkeypatch):
    database = tmp_path / "verification.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE articles (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO articles (id) VALUES (1)")
        connection.execute(
            "CREATE TABLE sources (last_checked, last_successful_check, feed_etag, feed_last_modified)"
        )
        connection.execute(
            "INSERT INTO sources VALUES ('checked', 'success', 'etag', 'modified')"
        )

    monkeypatch.setitem(verify_fix.DATABASE_CONFIG, "path", str(database))
    warnings = []
    monkeypatch.setattr(
        verify_fix.logger,
        "warning",
        lambda message, *args: warnings.append(message % args),
    )

    verify_fix.factory_reset()

    assert (
        "Skipping table article_metrics during reset: no such table: article_metrics"
        in warnings
    )
    assert (
        "Skipping table score_logs during reset: no such table: score_logs" in warnings
    )
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM articles").fetchone() == (0,)
        assert connection.execute(
            "SELECT last_checked, last_successful_check, feed_etag, feed_last_modified FROM sources"
        ).fetchone() == (None, None, None, None)
