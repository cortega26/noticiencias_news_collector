"""Unit tests for the OpenAlex LATAM Open-Access collector (Plan 273)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest

from news_collector.collectors.base_collector import create_collector
from news_collector.collectors.dispatcher import CollectorDispatcher
from news_collector.collectors.openalex_collector import (
    OpenAlexCollector,
    build_openalex_query_params,
    map_openalex_category,
    normalize_openalex_doi,
    reconstruct_abstract,
    work_to_collector_article,
)
from news_collector.config.sources import (
    ALL_SOURCES,
    collect_source_strategy_audit,
    validate_source_catalog,
)


def _sample_inverted_index() -> dict[str, list[int]]:
    words = (
        "Astronomers working across observatories in Chile and Argentina "
        "measured subtle gravitational anomalies in wide binary star systems "
        "using high-precision Gaia astrometry and spectroscopic radial velocities "
        "collected over five years of observations with reproducible open data."
    ).split()
    index: dict[str, list[int]] = {}
    for pos, word in enumerate(words):
        index.setdefault(word, []).append(pos)
    return index


def _sample_work(**overrides: Any) -> dict[str, Any]:
    work: dict[str, Any] = {
        "id": "https://openalex.org/W1234567890",
        "doi": "https://doi.org/10.3847/1538-4357/ab1234",
        "title": "Gravitational Anomaly Measurements in Wide Binary Systems",
        "publication_date": "2026-12-18",
        "language": "en",
        "cited_by_count": 4,
        "abstract_inverted_index": _sample_inverted_index(),
        "open_access": {
            "is_oa": True,
            "oa_url": "https://iopscience.iop.org/article/10.3847/1538-4357/ab1234/pdf",
        },
        "primary_location": {
            "landing_page_url": "https://doi.org/10.3847/1538-4357/ab1234",
            "source": {"display_name": "The Astrophysical Journal"},
        },
        "primary_topic": {
            "display_name": "Galactic Dynamics",
            "subfield": {"display_name": "Astronomy and Astrophysics"},
            "field": {"display_name": "Physics and Astronomy"},
        },
        "authorships": [
            {
                "author": {"display_name": "María Pérez"},
                "institutions": [{"country_code": "CL"}],
            },
            {
                "author": {"display_name": "Juan Gómez"},
                "institutions": [{"country_code": "AR"}],
            },
        ],
    }
    work.update(overrides)
    return work


def test_reconstruct_abstract_orders_positions_and_handles_empty() -> None:
    assert reconstruct_abstract(None) == ""
    assert reconstruct_abstract({}) == ""
    assert (
        reconstruct_abstract({"science": [0, 3], "is": [1], "good": [2]})
        == "science is good science"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://doi.org/10.1038/S41586-026-0001.", "10.1038/s41586-026-0001"),
        ("http://dx.doi.org/10.1126/science.abc123", "10.1126/science.abc123"),
        ("doi: 10.1371/journal.pmed.1004001", "10.1371/journal.pmed.1004001"),
        ("not-a-doi", None),
        (None, None),
    ],
)
def test_normalize_openalex_doi(raw: str | None, expected: str | None) -> None:
    assert normalize_openalex_doi(raw) == expected


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        (
            {
                "subfield": {"display_name": "Astronomy and Astrophysics"},
                "field": {"display_name": "Physics and Astronomy"},
            },
            "space",
        ),
        (
            {
                "subfield": {"display_name": "Artificial Intelligence"},
                "field": {"display_name": "Computer Science"},
            },
            "artificial_intelligence",
        ),
        (
            {
                "subfield": {"display_name": "Archeology"},
                "field": {"display_name": "Arts and Humanities"},
            },
            "archaeology",
        ),
        (
            {"field": {"display_name": "Medicine"}},
            "medicine",
        ),
        (
            {"field": {"display_name": "Chemistry"}},
            "chemistry",
        ),
        (
            {"field": {"display_name": "Mathematics"}},
            "mathematics",
        ),
        (
            {"field": {"display_name": "Physics and Astronomy"}},
            "physics",
        ),
        (None, "multidisciplinary"),
    ],
)
def test_map_openalex_category(topic: dict[str, Any] | None, expected: str) -> None:
    assert map_openalex_category({"primary_topic": topic}) == expected


def test_build_openalex_query_params_caps_future_dates_and_attaches_key() -> None:
    ref_now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    params = build_openalex_query_params(
        {"lookback_days": 10, "latam_countries": ["CL", "MX"]},
        now=ref_now,
        per_page=12,
        api_key="test-key-123",
    )
    assert "from_publication_date:2026-12-12" in params["filter"]
    assert "to_publication_date:2026-12-22" in params["filter"]
    assert "authorships.institutions.country_code:CL|MX" in params["filter"]
    assert "is_oa:true" in params["filter"]
    assert "primary_location.source.type:journal" in params["filter"]
    assert params["per-page"] == 12
    assert params["api_key"] == "test-key-123"

    mailto_params = build_openalex_query_params(
        {}, now=ref_now, mailto="ops@noticiencias.com"
    )
    assert mailto_params["mailto"] == "ops@noticiencias.com"
    assert "api_key" not in mailto_params


def test_work_to_collector_article_maps_full_record_and_skips_short_abstract() -> None:
    cfg = {
        "name": "OpenAlex LATAM Open Access",
        "category": "multidisciplinary",
        "language": "es",
        "credibility_score": 0.94,
        "content_mode": "full_text",
    }
    article = work_to_collector_article(_sample_work(), "openalex_latam_oa", cfg)
    assert article is not None
    assert str(article.url) == "https://doi.org/10.3847/1538-4357/ab1234"
    assert article.doi == "10.3847/1538-4357/ab1234"
    assert article.journal == "The Astrophysical Journal"
    assert article.category == "space"
    assert article.language == "en"
    assert article.authors == ["María Pérez", "Juan Gómez"]
    assert article.content is not None and len(article.content) > 200
    assert article.article_metadata is not None
    assert article.article_metadata.source_metadata["institution_countries"] == [
        "AR",
        "CL",
    ]

    short = _sample_work(abstract_inverted_index={"Short": [0], "text": [1]})
    assert work_to_collector_article(short, "openalex_latam_oa", cfg) is None

    no_title = _sample_work(title="Tiny")
    assert work_to_collector_article(no_title, "openalex_latam_oa", cfg) is None

    no_url = _sample_work(doi=None, primary_location={}, open_access={})
    assert work_to_collector_article(no_url, "openalex_latam_oa", cfg) is None

    no_date = _sample_work(publication_date="")
    assert work_to_collector_article(no_date, "openalex_latam_oa", cfg) is None


def test_openalex_collector_fetch_works_and_error_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collector = OpenAlexCollector()

    fake_resp = MagicMock()
    fake_resp.json.return_value = {"results": [_sample_work()]}
    fake_resp.raise_for_status.return_value = None
    monkeypatch.setattr(
        "news_collector.collectors.openalex_collector.requests.get",
        lambda *args, **kwargs: fake_resp,
    )
    payload = collector._fetch_works("https://api.openalex.org/works", {"per-page": 1})
    assert payload is not None and len(payload["results"]) == 1

    monkeypatch.setattr(
        collector, "_enforce_domain_rate_limit", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(
        collector,
        "_fetch_works",
        lambda endpoint, params: {
            "results": [
                "not-a-dict",
                _sample_work(publication_date="invalid-date-value"),
                _sample_work(),
            ]
        },
    )
    monkeypatch.setattr(
        collector,
        "_filter_and_save_articles",
        lambda source_id, articles, limit=5: len(articles),
    )
    stats = collector.collect_from_source(
        "openalex_latam_oa", ALL_SOURCES["openalex_latam_oa"]
    )
    assert stats["success"] is True
    assert stats["articles_found"] == 3
    assert stats["articles_saved"] == 1

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("network timeout")

    monkeypatch.setattr(collector, "_fetch_works", _boom)
    errored = collector.collect_from_source(
        "openalex_latam_oa", ALL_SOURCES["openalex_latam_oa"]
    )
    assert errored["success"] is False
    assert "network timeout" in str(errored["error_message"])


def test_openalex_collector_collect_from_source_and_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collector = create_collector("openalex")
    assert isinstance(collector, OpenAlexCollector)
    assert "openalex" in CollectorDispatcher._KNOWN_COLLECTOR_TYPES

    monkeypatch.setattr(
        collector, "_enforce_domain_rate_limit", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(
        collector,
        "_fetch_works",
        lambda endpoint, params: {"results": [_sample_work()]},
    )
    saved_calls: list[Any] = []
    monkeypatch.setattr(
        collector,
        "_filter_and_save_articles",
        lambda source_id, articles, limit=5: (
            saved_calls.extend(articles),
            len(articles),
        )[1],
    )

    stats = collector.collect_from_source(
        "openalex_latam_oa", ALL_SOURCES["openalex_latam_oa"]
    )
    assert stats["success"] is True
    assert stats["articles_found"] == 1
    assert stats["articles_saved"] == 1
    assert len(saved_calls) == 1

    blocked = collector.collect_from_source("openalex_latam_oa", {"status": "blocked"})
    assert blocked["success"] is True
    assert blocked["articles_saved"] == 0

    monkeypatch.setattr(collector, "_fetch_works", MagicMock(return_value={}))
    empty = collector.collect_from_source(
        "openalex_latam_oa", ALL_SOURCES["openalex_latam_oa"]
    )
    assert empty["success"] is False


def test_openalex_source_catalog_entry_is_valid() -> None:
    assert "openalex_latam_oa" in ALL_SOURCES
    cfg = ALL_SOURCES["openalex_latam_oa"]
    assert cfg["collector_type"] == "openalex"
    assert cfg["enrichment_strategy"] == "scholarly"
    assert cfg["headless_enabled"] is False
    assert validate_source_catalog(ALL_SOURCES) == []
    assert collect_source_strategy_audit(ALL_SOURCES) == {}
