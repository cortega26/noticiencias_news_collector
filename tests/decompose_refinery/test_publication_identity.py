"""
tests/decompose_refinery/test_publication_identity.py

Verifies PublicationIdentityResolver and PublicationIdentity (spec §3.1, §6.3 IDENT-01..08).

Import path after implementation:
    from news_collector.logic.workflows.publication_identity import (
        PublicationIdentity,
        PublicationIdentityResolver,
    )
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from news_collector.logic.workflows.publication_identity import (
    PublicationIdentity,
    PublicationIdentityResolver,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_manifest_stub():
    """Minimal stand-in for TargetRepoWriter that supports find_existing_file."""
    m = MagicMock()
    m.find_existing_file.return_value = None
    return m


def _make_resolver(db=None, manifest=None) -> PublicationIdentityResolver:
    if db is None:
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        db.set_canonical_slug.return_value = True
    manifest = manifest or _make_manifest_stub()
    return PublicationIdentityResolver(db=db, manifest=manifest)


# ---------------------------------------------------------------------------
# IDENT-01: DB canonical slug present → locked identity returned, no FS scan
# ---------------------------------------------------------------------------


class TestIdentityFromDB:
    def test_ident_01_db_slug_used(self, tmp_path):
        """IDENT-01: DB slug present → is_new=False, slug from DB, no manifest scan."""
        db = MagicMock()
        db.get_canonical_slug.return_value = "2024-01-25-my-article"
        manifest = _make_manifest_stub()

        resolver = PublicationIdentityResolver(db=db, manifest=manifest)
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        identity = resolver.resolve(
            article_id="99",
            article={"published_date": datetime(2026, 1, 1)},
            posts_dir=posts_dir,
        )

        assert identity.final_slug == "2024-01-25-my-article"
        assert identity.canonical_date == "2024-01-25"
        assert identity.output_filename == "2024-01-25-my-article.md"
        assert identity.is_new is False
        # Manifest scan must NOT be called when DB has the slug
        manifest.find_existing_file.assert_not_called()

    def test_ident_01_malformed_db_slug_falls_through(self, tmp_path):
        """IDENT-01 edge: DB slug without date prefix falls through to creation mode."""
        db = MagicMock()
        db.get_canonical_slug.return_value = "no-date-prefix"  # malformed
        manifest = _make_manifest_stub()

        resolver = PublicationIdentityResolver(db=db, manifest=manifest)
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        identity = resolver.resolve(
            article_id="99",
            article={"published_date": datetime(2024, 3, 15)},
            posts_dir=posts_dir,
        )

        # Should produce a valid identity regardless
        assert re.match(r"^\d{4}-\d{2}-\d{2}-", identity.final_slug)
        assert identity.canonical_date  # non-empty


# ---------------------------------------------------------------------------
# IDENT-02: DB empty, file exists in FS → recovered, manifest self-healed
# ---------------------------------------------------------------------------


class TestIdentityFromFilesystem:
    def test_p2_recovery_dateless_filename_is_deterministic(self, tmp_path):
        """P2 recovery rejects a filename that cannot yield a stable date."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None

        existing_file = tmp_path / "some-article-without-date.md"
        existing_file.write_text("---\n---\nContent")
        manifest = MagicMock()
        manifest.find_existing_file.return_value = existing_file

        resolver = PublicationIdentityResolver(db=db, manifest=manifest)

        with pytest.raises(ValueError, match="no parseable date prefix"):
            resolver.resolve(article_id="77", article={}, posts_dir=tmp_path)

        db.set_canonical_slug.assert_not_called()

    def test_p2_recovery_dated_filename_uses_slug_date(self, tmp_path):
        """P2 recovery keeps deriving canonical dates from valid filenames."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None

        existing_file = tmp_path / "2026-01-15-some-slug.md"
        existing_file.write_text("---\n---\nContent")
        manifest = MagicMock()
        manifest.find_existing_file.return_value = existing_file

        resolver = PublicationIdentityResolver(db=db, manifest=manifest)
        identity = resolver.resolve(article_id="77", article={}, posts_dir=tmp_path)

        assert identity.canonical_date == "2026-01-15"
        assert identity.is_new is False

    def test_ident_02_existing_file_recovered(self, tmp_path):
        """IDENT-02: No DB slug, but file found on FS → is_new=False, manifest self-healed."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None

        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)
        existing_file = posts_dir / "2025-06-01-old-slug.md"
        existing_file.write_text('---\nrefinery_id: "77"\n---\nOld content')

        # Manifest stub reports the existing file
        manifest = MagicMock()
        manifest.find_existing_file.return_value = existing_file

        resolver = PublicationIdentityResolver(db=db, manifest=manifest)
        identity = resolver.resolve(
            article_id="77",
            article={},
            posts_dir=posts_dir,
        )

        assert identity.final_slug == "2025-06-01-old-slug"
        assert identity.canonical_date == "2025-06-01"
        assert identity.output_filename == "2025-06-01-old-slug.md"
        assert identity.is_new is False

    def test_ident_02_manifest_self_heal_called(self, tmp_path):
        """IDENT-02: backfill_slug is called when identity comes from FS."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        db.set_canonical_slug.return_value = True

        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)
        existing_file = posts_dir / "2025-06-01-old-slug.md"
        existing_file.write_text("---\n---\nContent")

        manifest = MagicMock()
        manifest.find_existing_file.return_value = existing_file

        resolver = PublicationIdentityResolver(db=db, manifest=manifest)
        resolver.resolve(article_id="77", article={}, posts_dir=posts_dir)

        # backfill should have been called
        db.set_canonical_slug.assert_called_once_with("77", "2025-06-01-old-slug")


# ---------------------------------------------------------------------------
# IDENT-03: Creation mode — date from published_date
# ---------------------------------------------------------------------------


class TestIdentityCreationMode:
    def test_ident_03_uses_published_date(self, tmp_path):
        """IDENT-03: New article, published_date present → its date is canonical.

        LAW-B5: runtime time must never enter canonical identity — the date
        comes from the article payload, deterministically."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None

        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        manifest = _make_manifest_stub()
        resolver = PublicationIdentityResolver(db=db, manifest=manifest)

        identity = resolver.resolve(
            article_id="1",
            article={"published_date": datetime(2025, 12, 25)},
            posts_dir=posts_dir,
        )

        assert identity.canonical_date == "2025-12-25"
        assert identity.is_new is True
        assert identity.final_slug.startswith("2025-12-25-")

    @pytest.mark.parametrize(
        "raw",
        [
            "2025-12-25",
            "2025-12-25T10:30:00",
            "2025-12-25T10:30:00+02:00",
            "2025-12-25T10:30:00Z",
            "2025-12-25 10:30:00",
            "2025-12-25 00:00:00.123456",
            datetime(2025, 12, 25, 10, 30, tzinfo=timezone.utc),
        ],
    )
    def test_ident_03_string_and_aware_datetime_published_date(self, tmp_path, raw):
        """IDENT-03b: published_date in every shape the payload can carry
        (ISO strings, the str(datetime) space-separated form produced by
        _normalize_article_payload, naive and tz-aware datetimes)."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        identity = PublicationIdentityResolver(
            db=db, manifest=_make_manifest_stub()
        ).resolve(
            article_id="1b",
            article={"published_date": raw},
            posts_dir=posts_dir,
        )

        assert identity.canonical_date == "2025-12-25"

    def test_ident_04_uses_collected_date(self, tmp_path):
        """IDENT-04: No published_date, collected_date present → its date is canonical."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        manifest = _make_manifest_stub()
        resolver = PublicationIdentityResolver(db=db, manifest=manifest)

        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        identity = resolver.resolve(
            article_id="2",
            article={"collected_date": datetime(2025, 11, 10)},
            posts_dir=posts_dir,
        )

        assert identity.canonical_date == "2025-11-10"
        assert identity.is_new is True
        assert identity.final_slug.startswith("2025-11-10-")

    def test_ident_04_published_date_wins_over_collected(self, tmp_path):
        """IDENT-04b: both dates present → source date (published) wins."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        identity = PublicationIdentityResolver(
            db=db, manifest=_make_manifest_stub()
        ).resolve(
            article_id="2b",
            article={
                "published_date": datetime(2025, 12, 25),
                "collected_date": datetime(2025, 11, 10),
            },
            posts_dir=posts_dir,
        )

        assert identity.canonical_date == "2025-12-25"

    def test_ident_05_no_dates_quarantines(self, tmp_path):
        """IDENT-05: No dates at all → typed quarantine error, never today.

        LAW-B5 forbids inventing a non-deterministic date (same philosophy as
        Priority 2's existing refusal). The engine surfaces public_message
        and error_code per-article."""
        from news_collector.logic.workflows.publication_identity import (
            UndatedArticleError,
        )

        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        with pytest.raises(UndatedArticleError) as exc_info:
            PublicationIdentityResolver(db=db, manifest=_make_manifest_stub()).resolve(
                article_id="3",
                article={},
                posts_dir=posts_dir,
            )

        assert exc_info.value.error_code == "E_IDENTITY_NO_DATE"
        assert exc_info.value.public_message  # user-facing Spanish text
        assert "published_date" in str(exc_info.value)

    def test_ident_05_unparseable_published_date_quarantines(self, tmp_path):
        """IDENT-05b: published_date present but garbage → quarantine, do not
        silently skip to collected_date or today."""
        from news_collector.logic.workflows.publication_identity import (
            UndatedArticleError,
        )

        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        with pytest.raises(UndatedArticleError):
            PublicationIdentityResolver(db=db, manifest=_make_manifest_stub()).resolve(
                article_id="3b",
                article={"published_date": "not-a-date"},
                posts_dir=posts_dir,
            )

    def test_ident_05_whitespace_published_date_falls_through(self, tmp_path):
        """IDENT-05e: whitespace-only published_date is missing (not garbage) —
        falls through to collected_date like None/''."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        identity = PublicationIdentityResolver(
            db=db, manifest=_make_manifest_stub()
        ).resolve(
            article_id="3e",
            article={
                "published_date": "   ",
                "collected_date": datetime(2025, 11, 10),
            },
            posts_dir=posts_dir,
        )

        assert identity.canonical_date == "2025-11-10"

    def test_ident_05_whitespace_both_dates_quarantines(self, tmp_path):
        """IDENT-05f: whitespace-only published_date AND collected_date →
        quarantine, never today."""
        from news_collector.logic.workflows.publication_identity import (
            UndatedArticleError,
        )

        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        with pytest.raises(UndatedArticleError):
            PublicationIdentityResolver(db=db, manifest=_make_manifest_stub()).resolve(
                article_id="3f",
                article={"published_date": "   ", "collected_date": "  \t "},
                posts_dir=posts_dir,
            )

    def test_ident_05_garbage_published_date_quarantines_despite_collected(
        self, tmp_path
    ):
        """IDENT-05g: genuinely-unparseable published_date still quarantines
        even when collected_date is valid — garbage is a data problem, not
        a silent skip."""
        from news_collector.logic.workflows.publication_identity import (
            UndatedArticleError,
        )

        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        with pytest.raises(UndatedArticleError):
            PublicationIdentityResolver(db=db, manifest=_make_manifest_stub()).resolve(
                article_id="3g",
                article={
                    "published_date": "not-a-date",
                    "collected_date": datetime(2025, 11, 10),
                },
                posts_dir=posts_dir,
            )

    def test_ident_05_identity_is_clock_independent(self, tmp_path):
        """IDENT-05c: same article resolved twice yields the identical
        identity — no runtime clock input anywhere in the derivation."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        resolver = PublicationIdentityResolver(db=db, manifest=_make_manifest_stub())
        article = {"published_date": datetime(2025, 12, 25)}
        first = resolver.resolve(article_id="3c", article=article, posts_dir=posts_dir)
        second = resolver.resolve(article_id="3c", article=article, posts_dir=posts_dir)

        assert first == second

    @pytest.mark.parametrize(
        "raw",
        ["", None, "2025-12-25T10:00:00z", "2025-12-25t10:30:00+02:00"],
    )
    def test_ident_05_empty_or_lowercase_z_dates(self, tmp_path, raw):
        """IDENT-05d: empty/None published_date falls through to
        collected_date; lowercase 'z' (RFC-3339-legal) and lowercase 't'
        must parse rather than false-quarantine."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        article = {"published_date": raw, "collected_date": datetime(2025, 11, 10)}
        if raw in ("", None):
            identity = PublicationIdentityResolver(
                db=db, manifest=_make_manifest_stub()
            ).resolve(article_id="3d", article=article, posts_dir=posts_dir)
            assert identity.canonical_date == "2025-11-10"
        else:
            identity = PublicationIdentityResolver(
                db=db, manifest=_make_manifest_stub()
            ).resolve(
                article_id="3d",
                article={"published_date": raw},
                posts_dir=posts_dir,
            )
            assert identity.canonical_date == "2025-12-25"

    def test_ident_06_collision_avoidance(self, tmp_path):
        """IDENT-06: When target file already exists, suffix counter is appended."""
        db = MagicMock()
        db.get_canonical_slug.return_value = None
        manifest = _make_manifest_stub()
        resolver = PublicationIdentityResolver(db=db, manifest=manifest)

        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)

        canonical = "2024-01-01"
        expected_colliding_name = f"{canonical}-test-article-title.md"
        # Pre-create the file that would be the first choice
        (posts_dir / expected_colliding_name).write_text("existing")

        identity = resolver.resolve(
            article_id="10",
            article={
                "published_date": datetime(2024, 1, 1),
                "title": "Test Article Title",
            },
            posts_dir=posts_dir,
        )

        # The resolver must NOT use the colliding filename
        assert identity.output_filename != expected_colliding_name
        # But must still start with the deterministic canonical date
        assert identity.final_slug.startswith(f"{canonical}-")
        # And must not overwrite the existing file
        assert not (posts_dir / expected_colliding_name).read_text().startswith("---")


# ---------------------------------------------------------------------------
# IDENT-07 / IDENT-08: extract_slug — pure function, path traversal + Unicode
# ---------------------------------------------------------------------------


class TestExtractSlug:
    """extract_slug is a pure static method — no I/O required."""

    @pytest.mark.parametrize(
        "content, expected",
        [
            ("slug: ../../../etc/passwd", "etc-passwd"),
            ("slug: ..\\\\..\\\\secret", "secret"),
            ("slug: %2e%2e/forbidden", "2e-2e-forbidden"),
            ("slug: a/../../b", "a-b"),
            ("slug: ¡weird-çhars!", "weird-chars"),
            ("slug: \x00null-byte", "null-byte"),
            ("slug: ---repeated---dashes---", "repeated-dashes"),
        ],
    )
    def test_ident_07_path_traversal_and_sanitization(self, content, expected):
        """IDENT-07: Path traversal and special chars are sanitized."""
        result = PublicationIdentityResolver.extract_slug(content, "fallback")
        assert result == expected

    def test_ident_07_empty_slug_uses_fallback(self):
        """IDENT-07 edge: Slug that reduces to empty → article-{fallback}."""
        result = PublicationIdentityResolver.extract_slug(
            "slug: !@#$%^&*()", "fallback"
        )
        assert result == "article-fallback"

    def test_ident_08_unicode_normalization(self):
        """IDENT-08: Unicode slug is NFKD-normalized and ASCII-encoded."""
        result = PublicationIdentityResolver.extract_slug("slug: café résumé", "x")
        # After NFKD + ASCII encode: 'cafe-resume'
        assert result == "cafe-resume"

    def test_ident_08_title_fallback_when_no_slug_field(self):
        """IDENT-08: If no 'slug:' field, title: is used."""
        result = PublicationIdentityResolver.extract_slug(
            "title: My Great Article", "fallback"
        )
        assert "my-great-article" in result


# ---------------------------------------------------------------------------
# Plan 094: engine _extract_slug delegates to the resolver (parity pin)
# ---------------------------------------------------------------------------


def _make_engine_for_slug_parity(data_dir):
    """Minimal RefineryEngine (mirrors tests/test_refinery_slug_security.py)."""
    from news_collector.logic.workflows.refinery_engine import RefineryEngine

    with patch("news_collector.logic.workflows.refinery_engine.EditorialAuditor"):
        mock_config = MagicMock()
        mock_config.paths = SimpleNamespace(data_dir=str(data_dir))
        mock_config.app.policy_integrity_mode = "disabled"
        mock_config.app.editorial_mode = "standard"
        mock_config.github = SimpleNamespace(
            target_repo_url="https://github.com/org/repo"
        )
        return RefineryEngine(MagicMock(), MagicMock(), MagicMock(), mock_config)


class TestSlugExtractionParity:
    """Plan 094: RefineryEngine._extract_slug is a thin wrapper over
    PublicationIdentityResolver.extract_slug — both entry points must agree
    byte-for-byte on every corpus case. The single implementation lives in
    the resolver; all slug-extraction fixes land there."""

    @pytest.mark.parametrize(
        "content, fallback_id",
        [
            ("---\nslug: my-slug\n---", "123"),
            ('---\nslug: "quoted-slug"\n---', "123"),
            ("---\ntitle: My Title Here\n---", "123"),
            ('---\ntitle: "Quoted Title"\n---', "123"),
            ("Just content", "123"),
            ("", "123"),
            ("slug: café résumé", "x"),
            ("slug: ../../../etc/passwd", "fallback"),
            ("slug: !@#$%^&*()", "fallback"),
            ("slug: ---repeated---dashes---", "fallback"),
            ("slug:   spaced-out   ", "123"),
            ("---\nslug: my-slug\ntitle: Other Title\n---", "123"),
        ],
    )
    def test_engine_delegates_to_resolver(self, content, fallback_id, tmp_path):
        engine = _make_engine_for_slug_parity(tmp_path)
        assert engine._extract_slug(
            content, fallback_id
        ) == PublicationIdentityResolver.extract_slug(content, fallback_id)


# ---------------------------------------------------------------------------
# backfill_slug / register_slug
# ---------------------------------------------------------------------------


class TestSlugPersistence:
    def test_backfill_slug_calls_db(self):
        db = MagicMock()
        db.set_canonical_slug.return_value = True
        resolver = _make_resolver(db=db)
        assert resolver.backfill_slug("77", "2025-06-01-old-slug") is True
        db.set_canonical_slug.assert_called_once_with("77", "2025-06-01-old-slug")

    def test_backfill_slug_returns_false_on_refusal(self):
        db = MagicMock()
        db.set_canonical_slug.return_value = False
        resolver = _make_resolver(db=db)
        assert resolver.backfill_slug("77", "2025-06-01-old-slug") is False

    def test_backfill_slug_returns_false_on_outage(self):
        db = MagicMock()
        db.set_canonical_slug.side_effect = RuntimeError("db down")
        resolver = _make_resolver(db=db)
        assert resolver.backfill_slug("77", "2025-06-01-old-slug") is False

    def test_resolve_backfill_failure_raises_explicit_error(self, tmp_path):
        """Plan 121 Step 2: FS-recovered but DB backfill fails → explicit
        per-item error, never silent recovery as locked."""
        from news_collector.logic.workflows.publication_identity import (
            IdentityPersistenceError,
        )

        db = MagicMock()
        db.get_canonical_slug.return_value = None
        db.set_canonical_slug.return_value = False  # backfill refused
        posts_dir = tmp_path / "src/content/posts"
        posts_dir.mkdir(parents=True)
        existing = posts_dir / "2025-06-01-old-slug.md"
        existing.write_text("---\n---\nContent")
        manifest = MagicMock()
        manifest.find_existing_file.return_value = existing
        resolver = PublicationIdentityResolver(db=db, manifest=manifest)
        with pytest.raises(IdentityPersistenceError) as exc_info:
            resolver.resolve(article_id="77", article={}, posts_dir=posts_dir)
        assert exc_info.value.error_code == "E_IDENTITY_PERSISTENCE"

    def test_register_slug_returns_bool(self):
        db = MagicMock()
        db.set_canonical_slug.return_value = True
        resolver = _make_resolver(db=db)
        result = resolver.register_slug("42", "2025-01-01-new-slug")
        assert result is True

    def test_register_reregistration_vs_collision(self):
        """Plan 121 Step 2: same-row retry locks (True); different article
        same slug collides (typed error) — repository distinction plumbed
        through, never conflated."""
        from news_collector.logic.workflows.publication_identity import (
            SlugCollisionError,
        )

        # Same article retries its own slug → True (idempotent, per repository:
        # same-row same-slug persists as True).
        db = MagicMock()
        db.set_canonical_slug.return_value = True
        assert _make_resolver(db=db).register_slug("42", "2025-01-01-same") is True

        # Different article, same slug → repository refuses (False) → typed
        # collision error with error_code for the batch reporter.
        db2 = MagicMock()
        db2.set_canonical_slug.return_value = False
        with pytest.raises(SlugCollisionError) as exc_info:
            _make_resolver(db=db2).register_slug("43", "2025-01-01-same")
        assert exc_info.value.error_code == "E_IDENTITY_SLUG_COLLISION"
        assert exc_info.value.public_message

    def test_register_db_outage_raises_persistence_error(self):
        from news_collector.logic.workflows.publication_identity import (
            IdentityPersistenceError,
        )

        db = MagicMock()
        db.set_canonical_slug.side_effect = RuntimeError("db down")
        with pytest.raises(IdentityPersistenceError) as exc_info:
            _make_resolver(db=db).register_slug("42", "2025-01-01-new-slug")
        assert exc_info.value.error_code == "E_IDENTITY_PERSISTENCE"


# ---------------------------------------------------------------------------
# IDENT-09: finalize_slug — completes creation-mode identity post-AI-edit
# ---------------------------------------------------------------------------


class TestFinalizeSlug:
    def test_ident_09_basic_slug_derived_from_content(self, tmp_path):
        """IDENT-09: finalize_slug sets final_slug and output_filename from content."""
        resolver = _make_resolver()
        identity = PublicationIdentity(
            final_slug=None,
            canonical_date="2025-06-01",
            output_filename=None,
            is_new=True,
        )
        content = "slug: my-great-story\ntitle: My Great Story\nbody text"

        result = resolver.finalize_slug(
            identity=identity,
            refined_content=content,
            article_id="99",
            posts_dir=tmp_path,
        )

        assert result.final_slug == "2025-06-01-my-great-story"
        assert result.output_filename == "2025-06-01-my-great-story.md"
        assert result.is_new is True
        assert result.canonical_date == "2025-06-01"

    def test_ident_09_collision_avoidance(self, tmp_path):
        """IDENT-09: When target file already exists, suffix counter is appended."""
        # Pre-create the would-be output file to trigger collision avoidance.
        (tmp_path / "2025-06-01-my-great-story.md").write_text("existing")

        resolver = _make_resolver()
        identity = PublicationIdentity(
            final_slug=None,
            canonical_date="2025-06-01",
            output_filename=None,
            is_new=True,
        )
        content = "slug: my-great-story\ntitle: My Great Story"

        result = resolver.finalize_slug(
            identity=identity,
            refined_content=content,
            article_id="99",
            posts_dir=tmp_path,
        )

        assert result.final_slug == "2025-06-01-my-great-story-1"
        assert result.output_filename == "2025-06-01-my-great-story-1.md"

    def test_ident_09_extract_slug_fn_override(self, tmp_path):
        """IDENT-09: extract_slug_fn kwarg overrides default static method."""
        resolver = _make_resolver()
        identity = PublicationIdentity(
            final_slug=None,
            canonical_date="2025-03-15",
            output_filename=None,
            is_new=True,
        )

        result = resolver.finalize_slug(
            identity=identity,
            refined_content="irrelevant content",
            article_id="7",
            posts_dir=tmp_path,
            extract_slug_fn=lambda _content, _id: "custom-slug",
        )

        assert result.final_slug == "2025-03-15-custom-slug"
        assert result.output_filename == "2025-03-15-custom-slug.md"

    def test_ident_09_guard_raises_on_non_new_identity(self, tmp_path):
        """IDENT-09: Calling finalize_slug on a locked (is_new=False) identity raises."""
        from news_collector.logic.workflows.publication_identity import (
            FinalizeSlugError,
        )

        resolver = _make_resolver()
        locked_identity = PublicationIdentity(
            final_slug="2025-06-01-existing",
            canonical_date="2025-06-01",
            output_filename="2025-06-01-existing.md",
            is_new=False,
        )

        with pytest.raises(FinalizeSlugError) as exc_info:
            resolver.finalize_slug(
                identity=locked_identity,
                refined_content="slug: anything",
                article_id="5",
                posts_dir=tmp_path,
            )
        assert exc_info.value.error_code == "E_IDENTITY_FINALIZE_NOT_NEW"
        assert exc_info.value.public_message


# ---------------------------------------------------------------------------
# Plan 121 Step 3: atomic resolve-vs-write (DB lock + O_EXCL primitive)
# ---------------------------------------------------------------------------


class _FakeSlugDB:
    """Stateful stand-in enforcing real unique-slug semantics (thread-safe).

    Mirrors article_repository.set_canonical_slug: same-row same-slug retry
    → True; different article same slug → False (collision); missing methods
    intentionally absent (resolver requires set_canonical_slug).
    """

    def __init__(self):
        import threading

        self._lock = threading.Lock()
        self._by_id: dict[str, str] = {}
        self._by_slug: dict[str, str] = {}

    def get_canonical_slug(self, article_id):
        with self._lock:
            return self._by_id.get(str(article_id))

    def set_canonical_slug(self, article_id, slug):
        with self._lock:
            aid = str(article_id)
            if aid in self._by_id and self._by_id[aid] != slug:
                return False  # overwrite refusal
            owner = self._by_slug.get(slug)
            if owner is not None and owner != aid:
                return False  # genuine collision
            self._by_id[aid] = slug
            self._by_slug[slug] = aid
            return True


class TestAtomicResolveVsWrite:
    def test_concurrent_same_slug_winner_loser_no_overwrite(self, tmp_path):
        """Two finalize+register flows, same canonical slug, different ids →
        exactly one winner (True), one explicit SlugCollisionError loser;
        winner's file never overwritten."""
        import threading

        from news_collector.logic.workflows.publication_identity import (
            PublicationIdentityResolver,
            SlugCollisionError,
        )

        db = _FakeSlugDB()
        manifest = MagicMock()
        manifest.find_existing_file.return_value = None
        slug = "2026-05-01-same-story"
        barrier = threading.Barrier(2)
        outcomes: dict[str, object] = {}

        def _run(article_id: str):
            resolver = PublicationIdentityResolver(db=db, manifest=manifest)
            identity = PublicationIdentity(
                final_slug=None,
                canonical_date="2026-05-01",
                output_filename=None,
                is_new=True,
            )
            try:
                barrier.wait(timeout=10)
                finalized = resolver.finalize_slug(
                    identity=identity,
                    refined_content=f"slug: same-story\ntitle: Same Story",
                    article_id=article_id,
                    posts_dir=tmp_path,
                )
                assert finalized.final_slug == slug
                resolver.register_slug(article_id, finalized.final_slug)
                outcomes[article_id] = "winner"
            except SlugCollisionError:
                outcomes[article_id] = "collision"
            except Exception as exc:  # pragma: no cover - must not happen
                outcomes[article_id] = f"unexpected:{exc!r}"

        threads = [
            threading.Thread(target=_run, args=("9001",)),
            threading.Thread(target=_run, args=("9002",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert sorted(outcomes.values()) == ["collision", "winner"]
        winner_id = next(aid for aid, res in outcomes.items() if res == "winner")
        # Winner's DB lock intact; loser holds nothing (no overwrite).
        assert db.get_canonical_slug(winner_id) == slug
        loser_id = "9002" if winner_id == "9001" else "9001"
        assert db.get_canonical_slug(loser_id) is None
        # Winner writes; loser never reaches write (failed at register).
        target = tmp_path / f"{slug}.md"
        target.write_text(f"winner:{winner_id}", encoding="utf-8")
        assert target.read_text(encoding="utf-8") == f"winner:{winner_id}"

    def test_concurrent_exclusive_create_no_overwrite(self, tmp_path):
        """O_EXCL primitive: two claims, same filename → one winner, one
        explicit collision, winner content intact (never overwritten)."""
        import threading

        from news_collector.logic.workflows.publication_identity import (
            PublicationIdentityResolver,
            SlugCollisionError,
        )

        barrier = threading.Barrier(2)
        outcomes: dict[str, object] = {}

        def _run(name: str):
            try:
                barrier.wait(timeout=10)
                PublicationIdentityResolver.exclusive_create_file(
                    tmp_path, "2026-05-01-race.md", content=f"content:{name}"
                )
                outcomes[name] = "winner"
            except SlugCollisionError:
                outcomes[name] = "collision"

        threads = [
            threading.Thread(target=_run, args=("a",)),
            threading.Thread(target=_run, args=("b",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        assert sorted(outcomes.values()) == ["collision", "winner"]
        body = (tmp_path / "2026-05-01-race.md").read_text(encoding="utf-8")
        winner = next(name for name, res in outcomes.items() if res == "winner")
        assert body == f"content:{winner}"
