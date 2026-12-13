"""Plan 261: unit tests for pure multi-source corroboration matching."""

from __future__ import annotations

from news_collector.editorial.multi_source import select_corroborating_sources


def _long_body(topic: str) -> str:
    return (
        f"Investigadores documentaron nuevos resultados sobre {topic} con "
        f"mediciones detalladas, controles experimentales y limites claros. "
    ) * 10


def test_matches_by_shared_doi_across_distinct_hosts() -> None:
    target = {
        "id": 101,
        "url": "https://www.caltech.edu/about/news/el-nino-co2",
        "title": "Atmospheric carbon dioxide rises rapidly during El Nino",
        "summary": "Caltech researchers analyze satellite measurements.",
        "content": _long_body("El Nino CO2"),
        "published_date": "2026-12-09T12:00:00+00:00",
        "primary_sources": [{"url": "https://doi.org/10.1038/s41558-026-0001-x"}],
    }
    candidates = [
        {
            "id": 102,
            "url": "https://www.scientificamerican.com/article/el-nino-co2-double/",
            "title": "El Nino doubles atmospheric carbon jump",
            "summary": "Independent reporting citing 10.1038/s41558-026-0001-x.",
            "content": _long_body("El Nino CO2 jump")
            + " Paper: https://doi.org/10.1038/s41558-026-0001-x",
            "source_id": "scientific_american",
            "published_date": "2026-12-10T08:00:00+00:00",
        },
        {
            "id": 103,
            "url": "https://www.caltech.edu/about/news/el-nino-co2-followup",
            "title": "Same host duplicate must be skipped",
            "summary": "10.1038/s41558-026-0001-x",
            "content": _long_body("same host") + " 10.1038/s41558-026-0001-x",
            "source_id": "caltech_news",
            "published_date": "2026-12-10T09:00:00+00:00",
        },
    ]
    matched = select_corroborating_sources(target, candidates)
    assert len(matched) == 1
    assert matched[0]["url"] == candidates[0]["url"]
    assert matched[0]["kind"] == "corroborating"
    assert matched[0]["match_reason"] == "shared_doi:10.1038/s41558-026-0001-x"


def test_matches_high_lexical_overlap_and_rejects_noisy_cluster_neighbors() -> None:
    target = {
        "id": 201,
        "url": "https://www.theconversation.com/white-dwarf-brown-dwarf-pairing",
        "title": "In rare cosmic pairing, a white dwarf companion was likely a brown dwarf",
        "summary": "Astronomers observed an eclipsing binary system with a white dwarf and brown dwarf.",
        "content": _long_body("white dwarf brown dwarf"),
        "published_date": "2026-12-01T10:00:00+00:00",
    }
    candidates = [
        {
            "id": 202,
            "url": "https://phys.org/news/2026-12-rare-white-dwarf-brown-dwarf-pairing.html",
            "title": "Rare cosmic pairing shows white dwarf companion is a brown dwarf",
            "summary": "An eclipsing binary system pairs a white dwarf with a brown dwarf.",
            "content": _long_body("white dwarf eclipsing binary"),
            "source_id": "phys_org",
            "published_date": "2026-12-02T12:00:00+00:00",
        },
        {
            # Unrelated article that happened to sit in a noisy DB cluster.
            "id": 203,
            "url": "https://www.theverge.com/2026/12/01/switch-2-screen-protectors",
            "title": "I tested ten Switch 2 screen protectors for handheld gaming",
            "summary": "Comparing tempered glass accessories for consoles.",
            "content": _long_body("screen protectors"),
            "source_id": "the_verge",
            "published_date": "2026-12-01T14:00:00+00:00",
        },
        {
            # Same topic, but thin stub (< 600 chars) must be rejected.
            "id": 204,
            "url": "https://example.org/short-dwarf-stub",
            "title": "Rare cosmic pairing white dwarf companion brown dwarf",
            "summary": "Short stub.",
            "content": "Too short to corroborate.",
            "source_id": "stub",
            "published_date": "2026-12-01T15:00:00+00:00",
        },
        {
            # Same topic, but outside 14-day window.
            "id": 205,
            "url": "https://space.com/old-white-dwarf-brown-dwarf",
            "title": "Rare cosmic pairing white dwarf companion brown dwarf",
            "summary": "Eclipsing binary system white dwarf brown dwarf.",
            "content": _long_body("old article"),
            "source_id": "space_com",
            "published_date": "2026-10-01T10:00:00+00:00",
        },
    ]
    matched = select_corroborating_sources(target, candidates)
    assert len(matched) == 1
    assert matched[0]["source"] == "phys_org"
    assert matched[0]["match_reason"].startswith("lexical_overlap:")


def test_caps_at_max_sources_dedups_by_host_and_bounds_length() -> None:
    target = {
        "id": 301,
        "url": "https://nasa.gov/europa-plume",
        "title": "Europa plume methane chemistry",
        "primary_sources": [{"doi": "10.1126/science.abc1234"}],
        "published_date": "2026-12-10",
    }
    candidates = [
        {
            "id": 302,
            "url": "https://livescience.com/a",
            "title": "A",
            "content": ("Europa plume methane finding 10.1126/science.abc1234. ") * 200,
            "source_id": "livescience",
            "published_date": "2026-12-10",
        },
        {
            "id": 303,
            "url": "https://livescience.com/b",
            "title": "B (same host)",
            "content": ("Europa plume methane finding 10.1126/science.abc1234. ") * 200,
            "source_id": "livescience",
            "published_date": "2026-12-10",
        },
        {
            "id": 304,
            "url": "https://newscientist.com/c",
            "title": "C",
            "content": ("Europa plume methane finding 10.1126/science.abc1234. ") * 200,
            "source_id": "new_scientist",
            "published_date": "2026-12-10",
        },
        {
            "id": 305,
            "url": "https://wired.com/d",
            "title": "D",
            "content": ("Europa plume methane finding 10.1126/science.abc1234. ") * 200,
            "source_id": "wired",
            "published_date": "2026-12-10",
        },
    ]
    matched = select_corroborating_sources(
        target, candidates, max_sources=2, max_chars_per_source=1200
    )
    assert len(matched) == 2
    assert len({m["source"] for m in matched}) == 2
    assert all(len(m["text"]) <= 1201 for m in matched)


def test_edge_cases_cover_empty_dates_non_mappings_and_long_sentences() -> None:
    from datetime import datetime, timezone

    assert select_corroborating_sources({}, [], max_sources=2) == []
    assert select_corroborating_sources({}, [{"id": 1}], max_sources=0) == []

    target = {
        "id": 401,
        "url": "https://nasa.gov/jupiter-aurora",
        "title": "Jupiter polar aurora plasma waves discovered",
        "summary": "Magnetosphere sensors detect plasma waves near Jupiter poles.",
        "published_date": datetime(2026, 12, 10, 12, 0),
        "primary_sources": ["not-a-dict", {"doi": "10.1038/s41586-026-9999-z"}],
    }
    candidates = [
        "not-a-dict",
        {
            "id": 401,
            "url": "https://other.org/same-id",
            "content": _long_body("same id"),
        },
        {
            "id": 402,
            "url": "https://nasa.gov/jupiter-aurora",
            "content": _long_body("same url"),
        },
        {
            "id": 403,
            "url": "https://esa.int/jupiter-aurora-report",
            "title": "Jupiter aurora report",
            "content": "word " * 400 + "10.1038/s41586-026-9999-z",
            "source_id": "esa",
            "published_date": "2026-12-10T18:00:00Z",
        },
        {
            "id": 404,
            "url": "https://caltech.edu/jupiter-aurora-bad-date",
            "title": "Jupiter polar aurora plasma waves magnetosphere sensors",
            "summary": "Magnetosphere sensors detect plasma waves near Jupiter poles.",
            "content": _long_body("aurora") + "10.1038/s41586-026-9999-z",
            "source_id": "caltech",
            "published_date": "not-a-date",
        },
        {
            "id": 405,
            "url": "https://mit.edu/no-tokens",
            "title": "the and for with",
            "summary": "",
            "content": _long_body("no tokens"),
            "source_id": "mit",
            "published_date": datetime(2026, 12, 10, tzinfo=timezone.utc),
        },
    ]
    matched = select_corroborating_sources(
        target, candidates, max_sources=2, max_chars_per_source=700
    )
    assert len(matched) == 2
    assert any(m["text"].endswith("…") for m in matched)
