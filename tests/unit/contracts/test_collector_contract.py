"""Tests for Collector Article Contract."""

import copy
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from news_collector.contracts.collector import CollectorArticleModel


def test_collector_article_valid():
    """Verify valid collector payload."""
    data = {
        "url": "http://example.com/foo",
        "title": "A very long title that meets the requirements",
        "summary": "Short summary",
        "content": "A" * 501,  # Must be > 500 check config
        "source_id": "test_src",
        "source_name": "Test Source",
        "category": "science",
        "published_date": datetime(2025, 1, 1),
        "reading_time_minutes": 5,
        "word_count": 100,
    }
    model = CollectorArticleModel(**data)
    assert model.language == "en"
    assert model.authors == []


def test_collector_article_invalid_lang():
    """Verify invalid language rejected."""
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "published_date": datetime.now(),
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": 1,
        "reading_time_minutes": 1,
        "language": "klingon",  # Invalid
        "content": "A" * 501,
    }
    with pytest.raises(ValidationError) as exc:
        CollectorArticleModel(**data)
    assert "language" in str(exc.value)


def test_collector_article_authors_normalization():
    """Verify authors normalization."""
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "summary": "x" * 60,
        "published_date": datetime.now(),
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": 10,
        "reading_time_minutes": 1,
        "authors": ["Admin", "Real Person", "Staff"],
        "content": "A" * 501,
    }
    model = CollectorArticleModel(**data)
    assert model.authors == ["Real Person"]


def test_collector_article_empty_content():
    """Verify empty content check."""
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "summary": "   ",
        "content": "",
        "published_date": datetime.now(),
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": 0,
        "reading_time_minutes": 1,
    }
    with pytest.raises(ValidationError) as exc:
        CollectorArticleModel(**data)
    assert "Article content/summary empty" in str(exc.value)


def test_collector_article_date_tz():
    """Verify timezone enforcement."""
    # Naive date
    dt = datetime(2025, 1, 1)
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "summary": "x" * 60,
        "published_date": dt,
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": 10,
        "reading_time_minutes": 1,
        "content": "A" * 501,
    }
    model = CollectorArticleModel(**data)
    assert model.published_date.tzinfo == timezone.utc


def test_dump_for_storage():
    """Verify storage dump format."""
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "summary": "x" * 60,
        "published_date": datetime.now(timezone.utc),
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": 10,
        "reading_time_minutes": 1,
        "article_metadata": {
            "original_url": "http://orig.com",
            "credibility_score": 0.9,
        },
        "content": "A" * 501,
    }
    model = CollectorArticleModel(**data)
    dump = model.model_dump_for_storage()
    assert (
        dump["url"] == "https://example.com/"
    )  # Canonicalized: http → https + trailing slash
    assert dump["article_metadata"]["credibility_score"] == 0.9


@pytest.mark.parametrize(
    "bad_word_count,expected",
    [
        (float("inf"), 0),
        (float("-inf"), 0),
        ("1e999", 0),
        (float("nan"), 0),
        ("not-a-number", 0),
        (None, 0),
        (-17, 0),
        ("", 0),
    ],
)
def test_word_count_sanitizer_clamps_all_non_finite(bad_word_count, expected):
    """±inf/1e999/NaN/negative/non-numeric word counts must not crash or leak."""
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "summary": "x" * 60,
        "published_date": datetime.now(timezone.utc),
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": bad_word_count,
        "reading_time_minutes": 1,
        "content": "A" * 501,
    }
    model = CollectorArticleModel(**data)
    assert model.word_count == expected


@pytest.mark.parametrize(
    "bad_reading_time,expected",
    [
        (float("inf"), 1),
        (float("-inf"), 1),
        ("1e999", 1),
        (float("nan"), 1),
        ("not-a-number", 1),
        (None, 1),
        (-5, 1),
        (0, 1),
        ("", 1),
    ],
)
def test_reading_time_sanitizer_clamps_all_non_finite(bad_reading_time, expected):
    """±inf/1e999/NaN/negative/zero reading times must clamp to a safe minimum."""
    data = {
        "url": "http://example.com",
        "title": "Title sufficient length",
        "summary": "x" * 60,
        "published_date": datetime.now(timezone.utc),
        "source_id": "src_id",
        "source_name": "SrcName",
        "category": "category",
        "word_count": 10,
        "reading_time_minutes": bad_reading_time,
        "content": "A" * 501,
    }
    model = CollectorArticleModel(**data)
    assert model.reading_time_minutes == expected


def test_collector_article_id_preserved_when_present():
    """Plan 077: export/DB identity survives validation (int and str)."""
    base = {
        "url": "http://example.com/foo",
        "title": "A very long title that meets the requirements",
        "summary": "Short summary",
        "content": "A" * 501,
        "source_id": "test_src",
        "source_name": "Test Source",
        "category": "science",
        "published_date": datetime(2025, 1, 1),
    }
    assert CollectorArticleModel(**{**base, "id": 158}).id == 158
    assert CollectorArticleModel(**{**base, "id": "158"}).id == "158"
    assert CollectorArticleModel(**base).id is None


def test_adapt_export_payload_preserves_id():
    """Plan 077: the export->collector adapter no longer strips `id`."""
    from news_collector.contracts.adapters import (
        adapt_export_article_to_collector_payload,
    )

    out = adapt_export_article_to_collector_payload(
        {
            "id": 158,
            "title": "A very long title that meets the requirements",
            "url": "https://example.com/x",
            "summary": "s",
            "content": "c",
            "source_id": "nature",
            "source_name": "Nature",
            "category": "science",
            "published_date": "2026-01-01T00:00:00",
        }
    )
    assert out["id"] == 158


def _db_sourced_collector_payload(**metadata_extra):
    """Article 502 shape: valid content payload plus persisted run-scoped metadata."""
    return {
        "url": "http://example.com/audited-502",
        "title": "A very long title that meets the requirements",
        "summary": "Short summary",
        "content": "A" * 501,
        "source_id": "test_src",
        "source_name": "Test Source",
        "category": "science",
        "published_date": datetime(2026, 9, 3, tzinfo=timezone.utc),
        "reading_time_minutes": 5,
        "word_count": 100,
        "article_metadata": {
            "source_metadata": {"source_id": "test_src"},
            "credibility_score": 0.9,
            **metadata_extra,
        },
    }


@pytest.mark.parametrize(
    "lifecycle_metadata",
    [
        {
            "audit": {
                "state": "passed",
                "reason": "",
                "updated_at": "2026-09-03T00:00:00+00:00",
            }
        },
        {
            "publication": {
                "state": "PR_CREATED",
                "refinery_id": "502",
                "pr_url": "https://github.com/org/repo/pull/1",
            }
        },
        {
            "audit": {
                "state": "passed",
                "reason": "",
                "updated_at": "2026-09-03T00:00:00+00:00",
            },
            "publication": {"state": "PR_CREATED", "refinery_id": "502"},
            "publishing_started_at": "2026-09-03T00:01:00+00:00",
            "publishing_branch": "content/update-example",
        },
        {
            # Plan 241 shortlist screen, as written by _build_screen.
            "primary_source_screen": {
                "status": "resolved",
                "first_party": False,
                "link_count": 2,
                "checked_at": "2026-12-08T10:34:00+00:00",
                "blocks": False,
            }
        },
        {
            # Run 290 (article 8636): released after frontend validation failed,
            # then re-screened and retried.
            "primary_source_screen": {
                "status": "resolved",
                "first_party": False,
                "link_count": 2,
                "dois": ["10.1103/683f-3qxt"],
                "checked_at": "2026-12-12T20:22:17+00:00",
                "blocks": False,
            },
            "publication_released": {
                "reason": "frontend_validation_failed",
                "at": "2026-12-10T12:06:43+00:00",
            },
        },
        {
            "publishing_started_at": "2026-09-03T00:01:00+00:00",
            "publishing_branch": "content/update-example",
            "publication_attempt_id": "a1b2c3d4e5f6",
            "legacy_recovery_sha256": "deadbeef" * 8,
        },
        {
            "editorial_rejection": {
                "error_code": "missing_primary_source",
                "reason": "Sin fuente primaria",
                "previous_status": "completed",
                "rejected_at": "2026-12-10T12:06:43+00:00",
            }
        },
    ],
)
def test_lifecycle_metadata_stripped_before_validation(lifecycle_metadata):
    """Plan 104: persisted audit/publication state must not fail the S1 guard."""
    from news_collector.contracts.adapters import strip_lifecycle_metadata

    payload = _db_sourced_collector_payload(**lifecycle_metadata)
    snapshot = copy.deepcopy(payload)

    cleaned = strip_lifecycle_metadata(payload)
    model = CollectorArticleModel.model_validate(cleaned)

    assert payload == snapshot  # persisted evidence untouched by validation
    dumped = model.model_dump()
    for key in lifecycle_metadata:
        assert key not in dumped["article_metadata"]
    assert dumped["article_metadata"]["credibility_score"] == 0.9
    assert dumped["article_metadata"]["source_metadata"] == {"source_id": "test_src"}


def test_lifecycle_keys_still_forbidden_without_strip():
    """Plan 104: schemas unchanged — raw lifecycle keys are still rejected."""
    payload = _db_sourced_collector_payload(
        audit={
            "state": "passed",
            "reason": "",
            "updated_at": "2026-09-03T00:00:00+00:00",
        }
    )
    with pytest.raises(ValidationError) as exc:
        CollectorArticleModel.model_validate(payload)
    assert "article_metadata.audit" in str(exc.value)


def test_unknown_metadata_key_still_rejected_after_strip():
    """Plan 104: the strip is a scalpel — genuinely unknown keys still fail."""
    from news_collector.contracts.adapters import strip_lifecycle_metadata

    payload = _db_sourced_collector_payload(bogus_key=1)
    with pytest.raises(ValidationError) as exc:
        CollectorArticleModel.model_validate(strip_lifecycle_metadata(payload))
    assert "bogus_key" in str(exc.value)


def test_screened_article_passes_publication_guard():
    """2026-12-08: every screened article failed the S1 guard (runs 248-250)."""
    from news_collector.enrichment.primary_source_screen import SCREEN_KEY
    from news_collector.logic.workflows.publication_pipeline import (
        validate_collector_payload,
    )

    screen = {"status": "none_found", "first_party": True, "link_count": 0}
    payload = _db_sourced_collector_payload(**{SCREEN_KEY: screen})

    validated = validate_collector_payload(payload)

    assert SCREEN_KEY not in validated["article_metadata"]
    assert payload["article_metadata"][SCREEN_KEY] == screen  # DB copy untouched


def test_released_and_storage_lifecycle_writers_pass_publication_guard(tmp_path):
    """Run 290 regression + Plan 104 writer round-trip invariant.

    Every storage lifecycle writer that persists keys into ``article_metadata``
    must produce payloads that pass the S1 publication guard without raising
    ``ValidationError``, while leaving the persisted metadata untouched.
    """
    from news_collector.logic.workflows.publication_pipeline import (
        validate_collector_payload,
    )
    from news_collector.storage.database import DatabaseManager
    from news_collector.storage.models import Article, Base

    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "lifecycle.db"})
    try:
        Base.metadata.create_all(db.engine)
        db.initialize_sources(
            {
                "test_src": {
                    "url": "http://example.com",
                    "name": "Test Source",
                    "credibility_score": 0.9,
                    "category": "science",
                }
            }
        )

        def _save_fresh(slug: str) -> int:
            payload = _db_sourced_collector_payload()
            payload["url"] = f"http://example.com/{slug}"
            payload["title"] = f"Valid science article title for {slug}"
            saved = db.save_article(payload)
            assert saved is not None
            return int(saved.id)

        def _assert_db_article_passes_guard(article_id: int, expected_keys: set[str]):
            with db.get_session() as session:
                row = session.query(Article).filter(Article.id == article_id).first()
                assert row is not None
                metadata = copy.deepcopy(row.article_metadata or {})
            assert expected_keys.issubset(metadata.keys())
            payload = _db_sourced_collector_payload()
            payload["article_metadata"] = copy.deepcopy(metadata)
            validated = validate_collector_payload(payload)
            for key in expected_keys:
                assert key not in validated["article_metadata"]
            assert payload["article_metadata"] == metadata

        # 1. Pre-PR release (Run 290 exact path: mark_article_publishing -> release)
        released_id = _save_fresh("released-article")
        branch = "content/update-released-article"
        assert db.mark_article_publishing(
            released_id, branch, publication_attempt_id="attempt-290"
        )
        _assert_db_article_passes_guard(
            released_id,
            {"publishing_started_at", "publishing_branch", "publication_attempt_id"},
        )
        assert db.release_article_publishing(
            released_id, reason="frontend_validation_failed", branch_name=branch
        )
        # Note: branch-only release keeps publication_attempt_id alongside
        # publication_released — both must be stripped by S1.
        _assert_db_article_passes_guard(
            released_id, {"publication_released", "publication_attempt_id"}
        )

        # 2. Legacy crash-recovery adoption (writes legacy_recovery_sha256)
        legacy_id = _save_fresh("legacy-recovery")
        legacy_branch = "content/update-legacy-recovery"
        assert db.mark_article_publishing(legacy_id, legacy_branch)
        state = db.get_publishing_state(legacy_id)
        assert state is not None
        token = db.lifecycle.adopt_legacy_recovery(
            legacy_id,
            legacy_branch,
            "a" * 64,
            state["publishing_started_at"],
        )
        assert token is not None
        _assert_db_article_passes_guard(
            legacy_id, {"publication_attempt_id", "legacy_recovery_sha256"}
        )

        # 3. Audit + PR creation
        published_id = _save_fresh("published-article")
        assert db.update_article_audit_status(published_id, "passed", "ok")
        assert db.mark_article_published(
            published_id,
            "https://github.com/org/repo/pull/99",
            refinery_id=str(published_id),
            publication_attempt_id="attempt-99",
        )
        _assert_db_article_passes_guard(published_id, {"audit", "publication"})

        # 4. Editorial rejection
        rejected_id = _save_fresh("rejected-article")
        assert db.reject_article_editorially(
            rejected_id,
            error_code="missing_primary_source",
            reason="Sin fuente primaria",
        )
        _assert_db_article_passes_guard(rejected_id, {"editorial_rejection"})
    finally:
        db.close()
