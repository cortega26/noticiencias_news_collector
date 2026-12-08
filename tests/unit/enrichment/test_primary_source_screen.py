"""Plan 241: screen the export shortlist for a primary source before triage."""

import json
from datetime import datetime, timezone

import pytest

from news_collector.editorial.primary_sources import screen_blocks
from news_collector.enrichment.primary_source_screen import (
    SCREEN_KEY,
    screen_label,
    screen_shortlist,
    shortlist_ids,
)
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager({"type": "sqlite", "path": tmp_path / "screen.db"})
    with manager.get_session() as session:
        for aid, source in ((1, "wired"), (2, "wired"), (3, "mit_news"), (4, "wired")):
            session.add(
                Article(
                    id=aid,
                    title=f"a{aid}",
                    url=f"https://example.org/{aid}",
                    source_id=source,
                    source_name=source,
                    collected_date=NOW,
                    article_metadata={"keep": aid},
                )
            )
    yield manager
    manager.close()


RESOLUTIONS = {
    "https://example.org/1": {"status": "resolved", "links": [{"url": "u"}]},
    "https://example.org/2": {"status": "none_found", "links": []},
    "https://example.org/3": {"status": "none_found", "links": []},
    "https://example.org/4": {"status": "fetch_failed", "links": []},
}


def _screens(db):
    with db.get_session() as session:
        return {a.id: (a.article_metadata or {}) for a in session.query(Article)}


def test_screen_stores_status_and_blocks_only_unsourced_third_party(db):
    calls = []

    def resolver(url):
        calls.append(url)
        return RESOLUTIONS[url]

    report = screen_shortlist(
        db,
        [1, 2, 3, 4],
        resolver=resolver,
        is_first_party=lambda source_id: source_id == "mit_news",
        now=lambda: NOW,
    )

    meta = _screens(db)
    assert meta[1]["keep"] == 1  # existing metadata preserved
    assert meta[2][SCREEN_KEY]["blocks"] is True
    assert meta[3][SCREEN_KEY]["blocks"] is False  # first-party page is primary
    assert meta[4][SCREEN_KEY]["blocks"] is False  # unread page is not "no"
    assert report.as_summary() == {
        "screened": 4,
        "reused": 0,
        "blocked": 1,
        "by_status": {
            "fetch_failed": 1,
            "first_party": 1,
            "none_found": 1,
            "resolved": 1,
        },
    }
    assert sorted(calls) == sorted(RESOLUTIONS)


def test_screen_is_reused_but_fetch_failures_are_retried(db):
    first = screen_shortlist(
        db, [1, 2, 4], resolver=RESOLUTIONS.__getitem__, is_first_party=lambda _: False
    )
    assert first.screened == 3
    calls = []

    def resolver(url):
        calls.append(url)
        return {"status": "resolved", "links": [{"url": "u"}]}

    second = screen_shortlist(
        db, [1, 2, 4], resolver=resolver, is_first_party=lambda _: False
    )

    assert calls == ["https://example.org/4"]
    assert (second.screened, second.reused) == (1, 2)
    assert _screens(db)[4][SCREEN_KEY]["status"] == "resolved"


def test_a_crashing_page_does_not_stop_the_batch(db):
    def resolver(url):
        if url.endswith("/2"):
            raise RuntimeError("boom")
        return RESOLUTIONS[url]

    report = screen_shortlist(
        db, [1, 2], resolver=resolver, is_first_party=lambda _: False
    )

    assert report.screened == 2
    assert _screens(db)[2][SCREEN_KEY]["status"] == "fetch_failed"


def test_labels_and_blocking_rule():
    assert screen_label(None) == "unchecked"
    assert screen_label({"status": "none_found", "first_party": True}) == "first_party"
    assert screen_label({"status": "self_primary"}) == "self_primary"
    assert screen_blocks({"status": "none_found", "first_party": False})
    assert not screen_blocks({"status": "none_found", "first_party": True})
    assert not screen_blocks({"status": "fetch_failed"})
    assert not screen_blocks(None)


def test_shortlist_ids_reads_the_export(tmp_path):
    export = tmp_path / "latest.json"
    export.write_text(
        json.dumps({"articles": [{"id": 7}, {"id": "8"}, {"id": "x"}, "junk"]}),
        encoding="utf-8",
    )
    assert shortlist_ids(export) == [7, 8]


def test_screen_stores_the_dois_the_page_links(db):
    # Plan 252: the already-published check reads the study from the screen.
    doi = "10.1126/science.adz5646"
    resolution = {
        "status": "resolved",
        "links": [
            {"url": f"https://doi.org/{doi}", "kind": "doi", "doi": doi},
            {"url": "https://lab.example.edu/news", "kind": "institutional"},
        ],
    }
    screen_shortlist(
        db, [1], resolver=lambda _: resolution, is_first_party=lambda _: False
    )
    assert _screens(db)[1][SCREEN_KEY]["dois"] == [doi]


def test_resolved_screens_without_dois_are_read_again_once(db):
    with db.get_session() as session:
        article = session.get(Article, 1)
        article.article_metadata = {
            SCREEN_KEY: {"status": "resolved", "first_party": False, "blocks": False}
        }
        session.get(Article, 2).article_metadata = {
            SCREEN_KEY: {"status": "none_found", "first_party": False, "blocks": True}
        }
    calls: list[str] = []

    def resolver(url):
        calls.append(url)
        return {"status": "resolved", "links": []}

    screen_shortlist(db, [1, 2], resolver=resolver, is_first_party=lambda _: False)
    assert calls == ["https://example.org/1"]
    assert _screens(db)[1][SCREEN_KEY]["dois"] == []
    screen_shortlist(db, [1, 2], resolver=resolver, is_first_party=lambda _: False)
    assert calls == ["https://example.org/1"]


def test_screen_fetches_the_feed_link_not_the_dedup_key(tmp_path):
    # The stored url drops www. (dedup key); bare caltech.edu has a broken
    # TLS chain, so the screen must read the feed's own link.
    manager = DatabaseManager({"type": "sqlite", "path": tmp_path / "www.db"})
    original = "https://www.caltech.edu/about/news/rosetta?utm_source=rss"
    with manager.get_session() as session:
        session.add(
            Article(
                id=9,
                title="a9",
                url="https://caltech.edu/about/news/rosetta",
                source_id="caltech_news",
                source_name="Caltech",
                collected_date=NOW,
                article_metadata={"original_url": original},
            )
        )
    fetched: list[str] = []

    def resolver(url):
        fetched.append(url)
        return {"status": "resolved", "links": [{"url": "u"}]}

    try:
        screen_shortlist(
            manager, [9], resolver=resolver, is_first_party=lambda _: False
        )
    finally:
        manager.close()
    assert fetched == ["https://www.caltech.edu/about/news/rosetta"]
