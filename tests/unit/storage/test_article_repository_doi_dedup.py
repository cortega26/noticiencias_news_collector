"""Unit tests for pre-scoring canonical DOI deduplication in ArticleRepository (Plan 273)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from news_collector.storage.article_repository import extract_normalized_doi
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article, Base


def _article_payload(
    *,
    url: str,
    title: str,
    summary: str = "Detailed scientific summary covering peer-reviewed findings.",
    content: str | None = None,
    source_id: str = "openalex_latam_oa",
    doi: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "url": url,
        "title": title,
        "summary": summary,
        "content": content or (summary + " " * 1 + "Additional methodology details."),
        "source_id": source_id,
        "source_name": source_id,
        "category": "medicine",
        "published_date": datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc),
        "language": "en",
        "content_mode": "full_text",
    }
    if doi is not None:
        payload["doi"] = doi
    return payload


def test_extract_normalized_doi_handles_direct_text_and_multi_doi_roundup() -> None:
    assert (
        extract_normalized_doi({"doi": "https://doi.org/10.1038/S41586-026-00012."})
        == "10.1038/s41586-026-00012"
    )
    assert (
        extract_normalized_doi({"url": "https://doi.org/10.1101/2026.12.01.555555v2"})
        == "10.1101/2026.12.01.555555"
    )
    assert (
        extract_normalized_doi(
            {
                "url": "https://medicalxpress.com/news/2026-12-trial.html",
                "content": "More information: Journal of Medicine (2026). DOI: 10.1056/NEJMoa2600123.",
            }
        )
        == "10.1056/nejmoa2600123"
    )
    # Multi-DOI roundup must NOT guess a primary DOI (prevents false-positive drops)
    assert (
        extract_normalized_doi(
            {
                "url": "https://example.org/roundup",
                "content": (
                    "First study DOI: 10.1038/s41586-026-00001. "
                    "Second unrelated study DOI: 10.1126/science.abc999."
                ),
            }
        )
        is None
    )


def test_save_article_deduplicates_same_doi_across_distinct_sources(
    tmp_path: Path,
) -> None:
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "doi_dedup.db"})
    Base.metadata.create_all(db.engine)
    try:
        first = db.save_article(
            _article_payload(
                url="https://doi.org/10.1038/s41586-026-99999",
                title="Primary clinical trial results for dengue vaccine efficacy",
                source_id="openalex_latam_oa",
                doi="10.1038/S41586-026-99999",
            )
        )
        assert first is not None
        assert first.doi == "10.1038/s41586-026-99999"

        # Different URL, different press-release text, DOI mentioned in body
        second = db.save_article(
            _article_payload(
                url="https://medicalxpress.com/news/2026-12-dengue-vaccine-trial.html",
                title="New dengue vaccine shows strong efficacy in Latin America",
                summary="A press release reporting on a newly published trial.",
                content="Read the study at https://doi.org/10.1038/s41586-026-99999.",
                source_id="medicalxpress",
            )
        )
        assert second is None

        # Distinct DOI saves normally
        third = db.save_article(
            _article_payload(
                url="https://medicalxpress.com/news/2026-12-other-study.html",
                title="Unrelated cardiology cohort study finds new biomarker",
                summary="Different cohort study summary.",
                source_id="medicalxpress",
                doi="10.1056/nejmoa2609999",
            )
        )
        assert third is not None

        with db.get_session() as session:
            assert session.query(Article).count() == 2
    finally:
        db.close()


def test_save_articles_bulk_deduplicates_doi_in_batch_and_against_db(
    tmp_path: Path,
) -> None:
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "doi_bulk.db"})
    Base.metadata.create_all(db.engine)
    try:
        saved_first_batch = db.save_articles_bulk(
            [
                _article_payload(
                    url="https://doi.org/10.1371/journal.pmed.1004500",
                    title="PLOS Medicine primary paper on urban heat mortality",
                    summary="First summary text for urban heat study.",
                    source_id="plos_medicine",
                    doi="10.1371/journal.pmed.1004500",
                ),
                # Same DOI within the same bulk batch (different URL/title/summary)
                _article_payload(
                    url="https://scitechdaily.com/urban-heat-mortality-study/",
                    title="Urban heat islands drive measurable hospital admissions",
                    summary="Second summary text covering the exact same paper.",
                    content="Published in PLOS Medicine: DOI 10.1371/journal.pmed.1004500",
                    source_id="scitechdaily",
                ),
                # Article without DOI saves cleanly
                _article_payload(
                    url="https://www.nasa.gov/news-release/moon-base-update/",
                    title="NASA outlines lunar surface logistics roadmap",
                    summary="Third distinct article without a paper DOI.",
                    source_id="nasa_news",
                ),
            ]
        )
        assert saved_first_batch == 2

        # Subsequent batch containing same DOI (uppercase) must be skipped
        saved_second_batch = db.save_articles_bulk(
            [
                _article_payload(
                    url="https://phys.org/news/2026-12-urban-heat-plos.html",
                    title="Phys.org coverage of urban heat PLOS study",
                    summary="Fourth distinct text still referencing the same DOI.",
                    source_id="phys_org",
                    doi="10.1371/JOURNAL.PMED.1004500",
                ),
                _article_payload(
                    url="https://doi.org/10.7554/elife.99999",
                    title="eLife protein folding discovery with cryo-EM",
                    summary="Fifth genuinely new study.",
                    source_id="elife",
                    doi="10.7554/eLife.99999",
                ),
            ]
        )
        assert saved_second_batch == 1

        with db.get_session() as session:
            assert session.query(Article).count() == 3
    finally:
        db.close()
