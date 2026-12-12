"""Plan 252: the registry of published posts and the coverage checks."""

from datetime import datetime, timezone

import pytest

from news_collector.logic.workflows.published_coverage import (
    PublishedPost,
    candidate_dois,
    covered_article_ids,
    find_doi_coverage,
    find_similar_post,
    load_registry,
    post_primary_dois,
    read_post_records,
    register_in_flight,
    stored_dois,
    sync_published_posts,
)
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article, PublishedPostRecord
from news_collector.utils.similarity import text_features

DOI = "10.1126/science.adz5646"
NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


def _write(posts_dir, slug, body):
    posts_dir.mkdir(parents=True, exist_ok=True)
    path = posts_dir / f"{slug}.md"
    path.write_text(f"---\n{body}---\n\nCuerpo.\n", encoding="utf-8")
    return path


def _primary(doi, refinery_id):
    return (
        f"refinery_id: '{refinery_id}'\nsources:\n"
        f"  - title: A study\n    doi: {doi}\n    role: primary\n"
    )


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager({"type": "sqlite", "path": tmp_path / "registry.db"})
    yield manager
    manager.close()


def _article(db, article_id, **fields):
    with db.get_session() as session:
        session.add(
            Article(
                id=article_id,
                title=f"a{article_id}",
                url=f"https://example.org/{article_id}",
                source_id="s",
                source_name="S",
                collected_date=NOW,
                **fields,
            )
        )


# --- pure ---------------------------------------------------------------------


def test_primary_dois_come_from_doi_field_and_doi_org_urls_only():
    frontmatter = {
        "sources": [
            {"url": f"https://doi.org/{DOI}", "role": "primary"},
            {"doi": "10.1038/S41586-026-1.", "role": "primary"},
            {"doi": "10.9999/context", "role": "secondary"},
            "not a mapping",
        ]
    }
    assert post_primary_dois(frontmatter) == {DOI, "10.1038/s41586-026-1"}


def test_candidate_dois_read_every_payload_place_and_normalize():
    article = {
        "doi": f'{DOI}"',  # the malformed RSS value of article 8534
        "article_metadata": {
            "source_metadata": {"doi": "10.1101/2026.01.01.123456v2"},
            "primary_source_screen": {"dois": ["10.5555/screened"]},
        },
        "primary_sources": [{"url": "https://doi.org/10.7777/resolved"}],
    }
    assert candidate_dois(article) == {
        DOI,
        "10.1101/2026.01.01.123456",
        "10.5555/screened",
        "10.7777/resolved",
    }
    assert candidate_dois({"metadata": {"source_metadata": {"doi": DOI}}}) == {DOI}
    assert candidate_dois({}) == set()


def _post(slug, dois=(), refinery_id=None, texts=()):
    return PublishedPost(
        slug, refinery_id, frozenset(dois), tuple(text_features(t) for t in texts)
    )


def test_doi_coverage_skips_the_candidates_own_post():
    posts = [_post("own", [DOI], "8534"), _post("other", [DOI], "4773")]
    hit = find_doi_coverage({DOI}, posts, own_id=8534)
    assert (hit.doi, hit.covered_by) == (DOI, "other")
    assert find_doi_coverage({DOI}, posts[:1], own_id=8534) is None
    assert find_doi_coverage(set(), posts) is None


def test_similarity_flags_the_real_duplicate_and_not_a_related_story(tmp_path):
    # Real titles from the plan 252 backtest.
    posts = [
        _post(
            "2026-10-29-un-trozo-de-marte",
            refinery_id="4773",
            texts=[
                "oldest known mars rock is a rosetta stone for the red planets watery past",
                "A Martian meteorite that formed more than 4.1 billion years ago"
                " samples Mars’ early crust and mantle",
            ],
        ),
        _post("2026-02-16-un-agujero-negro", "1", texts=["A black hole formed"]),
    ]
    slug, score = find_similar_post(
        "A Rosetta Stone for Mars: Oldest-known Martian Meteorite Discovered", posts
    )
    assert slug == "2026-10-29-un-trozo-de-marte" and score >= 0.45
    assert (
        find_similar_post(
            "Event Horizon Telescope views the dynamics of a black hole", posts
        )
        is None
    )
    assert find_similar_post("A Rosetta Stone for Mars", posts, own_id="4773") is None


def test_unreadable_post_is_skipped_not_fatal(tmp_path):
    _write(tmp_path, "good", _primary(DOI, "1"))
    _write(tmp_path, "broken", "sources: [unclosed\n")
    assert [r["slug"] for r in read_post_records(tmp_path)] == ["good"]


# --- registry -----------------------------------------------------------------


def test_sync_records_every_post_on_main_including_legacy_ids(db, tmp_path):
    posts = tmp_path / "posts"
    _write(posts, "2026-10-29-un-trozo-de-marte", _primary(DOI, "4773"))
    _write(posts, "2026-02-12-legacy", _primary("10.1/legacy", "abc-legacy"))
    assert sync_published_posts(db, posts) == 2
    registry = {p.slug: p for p in load_registry(db)}
    assert registry["2026-10-29-un-trozo-de-marte"].dois == frozenset({DOI})
    assert registry["2026-02-12-legacy"].refinery_id == "abc-legacy"


def test_an_open_pr_counts_while_its_article_is_live(db, tmp_path):
    _article(db, 9001, processing_status="publishing")
    branch_post = _write(tmp_path / "branch", "2026-12-08-nuevo", _primary(DOI, "9001"))
    register_in_flight(db, branch_post)
    assert [p.slug for p in load_registry(db)] == ["2026-12-08-nuevo"]

    # The PR is closed: the article leaves `publishing` and stops counting...
    with db.get_session() as session:
        session.get(Article, 9001).processing_status = "rejected"
    assert load_registry(db) == []
    # ...and the next sync from main drops the stale row.
    main = tmp_path / "main"
    _write(main, "2026-10-29-otro", _primary("10.1/other", "4773"))
    sync_published_posts(db, main)
    with db.get_session() as session:
        assert [r.slug for r in session.query(PublishedPostRecord)] == [
            "2026-10-29-otro"
        ]


def test_the_registry_mirrors_main_and_refuses_an_empty_checkout(db, tmp_path):
    main = tmp_path / "main"
    kept = _write(main, "2026-10-29-sigue", _primary(DOI, "4773"))
    removed = _write(main, "2026-11-01-retirado", _primary("10.1/gone", "5000"))
    sync_published_posts(db, main)
    removed.unlink()
    sync_published_posts(db, main)
    assert [p.slug for p in load_registry(db)] == [kept.stem]

    empty = tmp_path / "wrong-path"
    empty.mkdir()
    with pytest.raises(ValueError):
        sync_published_posts(db, empty)
    assert [p.slug for p in load_registry(db)] == [kept.stem]


def test_a_deployed_pr_keeps_counting_until_main_is_synced(db, tmp_path):
    _article(db, 9002, processing_status="completed", published_at=NOW)
    register_in_flight(
        db, _write(tmp_path, "2026-12-08-desplegado", _primary(DOI, "9002"))
    )
    assert [p.slug for p in load_registry(db)] == ["2026-12-08-desplegado"]
    sync_published_posts(db, tmp_path)
    with db.get_session() as session:
        assert session.get(PublishedPostRecord, "2026-12-08-desplegado").state == (
            "published"
        )


def test_registering_a_pr_never_downgrades_a_published_post(db, tmp_path):
    path = _write(tmp_path, "2026-10-29-un-trozo-de-marte", _primary(DOI, "4773"))
    sync_published_posts(db, tmp_path)
    register_in_flight(db, path)
    with db.get_session() as session:
        assert session.get(PublishedPostRecord, path.stem).state == "published"


def test_covered_article_ids_and_stored_dois_read_the_row(db, tmp_path):
    _write(tmp_path, "2026-10-29-un-trozo-de-marte", _primary(DOI, "4773"))
    sync_published_posts(db, tmp_path)
    _article(db, 8534, doi=f'{DOI}"')
    _article(db, 8535, article_metadata={"primary_source_screen": {"dois": [DOI]}})
    _article(db, 8536, doi="10.1/new-study")
    covered = covered_article_ids(db, [8534, 8535, 8536], load_registry(db))
    assert set(covered) == {8534, 8535}
    assert covered[8534].covered_by == "2026-10-29-un-trozo-de-marte"
    assert stored_dois(db, 8535) == {DOI}
    assert stored_dois(db, "not-a-number") == set()


def test_partial_sync_keeps_last_known_coverage_until_repaired_or_removed(db, tmp_path):
    main = tmp_path / "main"
    broken = _write(main, "first", _primary(DOI, "4773"))
    _write(main, "second", _primary("10.1000/old", "5000"))
    assert sync_published_posts(db, main) == 2
    original = {post.slug: post for post in load_registry(db)}["first"]

    _write(main, "first", "sources: [unclosed\n")
    _write(main, "never-read", "sources: [unclosed\n")
    _write(main, "second", _primary("10.1000/new", "5000"))
    assert sync_published_posts(db, main) == 1
    registry = {post.slug: post for post in load_registry(db)}
    assert set(registry) == {"first", "second"}
    assert registry["first"] == original
    assert find_doi_coverage({DOI}, registry.values()).covered_by == "first"
    assert registry["second"].dois == {"10.1000/new"}

    _write(main, "second", "sources: [unclosed\n")
    with pytest.raises(ValueError):
        sync_published_posts(db, main)
    assert {post.slug: post for post in load_registry(db)} == registry

    _write(main, "first", _primary("10.1000/repaired", "4773"))
    _write(main, "second", _primary("10.1000/new", "5000"))
    for _ in range(2):
        assert sync_published_posts(db, main) == 2
        posts = load_registry(db)
        assert find_doi_coverage({DOI}, posts) is None
        assert find_doi_coverage({"10.1000/repaired"}, posts).covered_by == "first"

    broken.unlink()
    assert sync_published_posts(db, main) == 1
    assert [post.slug for post in load_registry(db)] == ["second"]


def test_incomplete_directory_listing_aborts_before_pruning(db, tmp_path, monkeypatch):
    main = tmp_path / "main"
    first = _write(main, "first", _primary(DOI, "4773"))
    _write(main, "second", _primary("10.1000/second", "5000"))
    sync_published_posts(db, main)

    def interrupted_listing(path):
        yield first
        raise OSError("incomplete listing")

    with monkeypatch.context() as patch:
        patch.setattr(type(main), "iterdir", interrupted_listing)
        with pytest.raises(OSError, match="incomplete listing"):
            sync_published_posts(db, main)
    assert {post.slug for post in load_registry(db)} == {"first", "second"}


def test_missing_checkout_retains_registry_and_reports_no_posts(db, tmp_path):
    _write(tmp_path, "first", _primary(DOI, "4773"))
    sync_published_posts(db, tmp_path)
    missing = tmp_path / "not-checked-out"
    with pytest.raises(ValueError, match="sin posts"):
        sync_published_posts(db, missing)
    assert read_post_records(missing) == []
    assert [post.slug for post in load_registry(db)] == ["first"]
