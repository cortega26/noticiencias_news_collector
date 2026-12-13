"""Plan 229: audience-fit ranking of the daily shortlist."""

from __future__ import annotations

import json

import pytest

from news_collector.editorial import audience_fit as af
from news_collector.enrichment import audience_ranker as ar

# Real 2026-12-03 shortlist shape: the final_score winner was a niche preprint.
ZOTATIFIN = {
    "id": 7847,
    "title": "Targeting host eIF4A with zotatifin inhibits Bundibugyo virus",
    "category": "biology",
    "final_score": 0.91,
    "source": {"id": "biorxiv", "name": "bioRxiv"},
    "summary": "Antiviral activity in cell culture.",
}
AGAVE = {
    "id": 9101,
    "title": "Widespread Saccharomyces hybridization in agave fermentations",
    "category": "biology",
    "final_score": 0.835,
    "source": {"id": "biorxiv", "name": "bioRxiv"},
    "summary": "Mezcal and pulque yeasts in Mexico.",
}
OUTLET = {
    "id": 9200,
    "title": "Primordial black holes",
    "category": "space",
    "final_score": 0.90,
    "source": {"id": "space_com", "name": "Space.com"},
    "url": "https://space.com/x",
}
CATALOG = {
    "biorxiv": {"_group": "PREPRINT_SOURCES"},
    "space_com": {"_group": "SCIENCE_MEDIA"},
}


def judgement_json(rows):
    return json.dumps({"candidatos": rows})


ROWS = [
    {
        "id": 7847,
        "relevancia_local": 1,
        "utilidad_curiosidad": 3,
        "comprensibilidad": 2,
        "busqueda": 1,
        "tema_wikipedia": "Bundibugyo",
        "razon": "Nicho",
    },
    {
        "id": 9101,
        "relevancia_local": 9,
        "utilidad_curiosidad": 8,
        "comprensibilidad": 7,
        "busqueda": 6,
        "tema_wikipedia": "Mezcal",
        "razon": "México",
    },
]


def test_prompt_lists_every_candidate_with_its_id_and_rubric():
    prompt = af.build_prompt([ZOTATIFIN, AGAVE])
    assert "relevancia_local" in prompt and "tema_wikipedia" in prompt
    assert "id: 7847" in prompt and "id: 9101" in prompt
    assert "Latinoamérica o España" in prompt
    # Outlet-blind: publisher names must never bias the audience judge.
    assert "fuente:" not in prompt
    assert "bioRxiv" not in prompt


def test_parse_validates_ids_clamps_scores_and_rejects_empty():
    rows = ROWS + [
        {"id": 1, "relevancia_local": 10},  # not a candidate
        {"id": "x"},
        "junk",
        {"id": 9101, "relevancia_local": 0},  # duplicate ignored
    ]
    rows[0] = {**rows[0], "busqueda": 99}
    parsed = af.parse_judgements(
        "texto ```" + judgement_json(rows) + "```", [7847, 9101]
    )
    assert set(parsed) == {7847, 9101}
    assert parsed[7847].scores["busqueda"] == 10.0
    assert parsed[9101].wikipedia_topic == "Mezcal"
    with pytest.raises(ValueError):
        af.parse_judgements(judgement_json([]), [7847])
    with pytest.raises(ValueError):
        af.parse_judgements("sin json", [7847])
    with pytest.raises(ValueError):
        af.parse_judgements(["list"], [7847])


def test_local_story_beats_higher_final_score_niche_preprint():
    judgements = af.parse_judgements(judgement_json(ROWS), [7847, 9101])
    ranked = af.rank(
        [ZOTATIFIN, AGAVE],
        judgements,
        pageviews={7847: None, 9101: 3000},
        primary_likely={7847: True, 9101: True},
    )
    assert [r.item["id"] for r in ranked] == [9101, 7847]
    assert ranked[0].explain()["reason"] == "México"


def test_repeat_category_is_penalized_and_demand_is_log_scaled():
    assert af.demand_signal(None) == 0 and af.demand_signal(0) == 0
    assert af.demand_signal(10**9) == 1.0
    assert 0.7 < af.demand_signal(3300) < 0.8
    judgements = af.parse_judgements(judgement_json(ROWS), [7847, 9101])
    plain = af.rank([AGAVE], judgements)[0]
    repeated = af.rank([AGAVE], judgements, previous_category="Biology")[0]
    assert repeated.total == pytest.approx(plain.total - af.REPEAT_CATEGORY_PENALTY)
    assert repeated.parts["repeat_penalty"] < 0


class FakeProvider:
    def __init__(self, response=None, error=None):
        self.response, self.error = response, error

    def generate_sync(self, **kwargs):
        if self.error:
            raise self.error
        return self.response


def test_ranker_orders_explains_and_uses_catalog_for_primary_bonus():
    out = ar.rank_by_audience(
        [ZOTATIFIN, AGAVE, OUTLET],
        provider_factory=lambda: FakeProvider(judgement_json(ROWS)),
        catalog=CATALOG,
        pageviews_fn=lambda topic: {"Mezcal": 4000}.get(topic),
    )
    assert out["status"] == "ranked"
    assert out["order"][0]["id"] == 9101
    top = out["explain"][0]
    assert top["pageviews_30d"] == 4000 and top["wikipedia_topic"] == "Mezcal"
    outlet = next(e for e in out["explain"] if e["id"] == 9200)
    assert outlet["parts"]["primary"] == 0.0 and outlet["parts"]["audience"] == 0.0


def test_ranker_falls_back_to_final_score_order_loudly():
    out = ar.rank_by_audience(
        [ZOTATIFIN, AGAVE],
        provider_factory=lambda: FakeProvider(error=RuntimeError("chain down")),
        catalog=CATALOG,
    )
    assert out["status"] == "fallback" and "chain down" in out["detail"]
    assert [i["id"] for i in out["order"]] == [7847, 9101]
    assert (
        ar.rank_by_audience([], provider_factory=lambda: None, catalog={})["status"]
        == "empty"
    )


class Resp:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload


def test_wikipedia_pageviews_resolves_title_then_sums_views():
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        if "api.php" in url:
            return Resp(payload={"query": {"search": [{"title": "Péptido similar"}]}})
        return Resp(payload={"items": [{"views": 10}, {"views": 5}]})

    assert ar.wikipedia_pageviews("GLP-1", get=get) == 15
    assert "P%C3%A9ptido_similar" in calls[1]
    assert ar.wikipedia_pageviews("", get=get) is None


def test_wikipedia_failures_return_none():
    import requests

    def down(url, **kwargs):
        raise requests.ConnectionError("x")

    assert ar.resolve_wikipedia_title("x", get=down) is None
    assert ar.wikipedia_pageviews("x", get=down) is None
    assert ar.resolve_wikipedia_title("x", get=lambda *a, **k: Resp(500)) is None
    assert ar.wikipedia_pageviews("x", get=lambda *a, **k: Resp(404)) is None


def test_primary_likely_excludes_preprints_and_rewards_institutional_and_dois():
    catalog = {
        **CATALOG,
        "nasa_news": {"_group": "INSTITUTIONAL_SOURCES", "content_mode": "full_text"},
        "biorxiv": {"_group": "PREPRINT_SOURCES", "content_mode": "summary_only"},
    }
    nasa = {
        "id": 9300,
        "title": "NASA CO2",
        "category": "space",
        "source": {"id": "nasa_news", "name": "NASA"},
        "url": "https://www.nasa.gov/news/co2",
    }
    # Plan 260: preprints no longer earn the primary bonus.
    assert not ar.primary_likely(AGAVE, catalog)
    assert ar.is_preprint_candidate(AGAVE, catalog)
    assert ar.is_summary_only_candidate(AGAVE, catalog)
    assert ar.primary_likely(nasa, catalog)
    assert not ar.primary_likely(OUTLET, catalog)
    assert ar.primary_likely({**OUTLET, "url": "https://doi.org/10.1/x"}, catalog)


def test_outlet_neutral_ranking_ignores_publisher_prestige_and_penalizes_only_summary_stubs():
    assert af.WEIGHTS["primary"] == 0.0
    assert af.PREPRINT_PENALTY == 0.0
    judgements = af.parse_judgements(
        judgement_json(
            [
                {
                    "id": 7847,
                    "relevancia_local": 7,
                    "utilidad_curiosidad": 7,
                    "comprensibilidad": 7,
                    "busqueda": 7,
                    "tema_wikipedia": "Biología",
                    "razon": "Resumen corto",
                },
                {
                    "id": 9200,
                    "relevancia_local": 7,
                    "utilidad_curiosidad": 7,
                    "comprensibilidad": 7,
                    "busqueda": 7,
                    "tema_wikipedia": "Espacio",
                    "razon": "Texto completo",
                },
            ]
        ),
        [7847, 9200],
    )
    # Publisher/preprint prestige alone must not change rank when both have full text.
    equal_depth = af.rank(
        [
            {**ZOTATIFIN, "final_score": 0.80},
            {**OUTLET, "final_score": 0.80},
        ],
        judgements,
        primary_likely={7847: False, 9200: True},
        is_preprint={7847: True, 9200: False},
        is_summary_only={7847: False, 9200: False},
    )
    assert equal_depth[0].total == pytest.approx(equal_depth[1].total)
    assert "preprint_penalty" not in equal_depth[0].parts

    # Incomplete summary-only items still rank behind full-text articles.
    ranked = af.rank(
        [ZOTATIFIN, OUTLET],
        judgements,
        is_preprint={7847: True, 9200: False},
        is_summary_only={7847: True, 9200: False},
    )
    assert [r.item["id"] for r in ranked] == [9200, 7847]
    assert ranked[1].parts["summary_only_penalty"] == -af.SUMMARY_ONLY_PENALTY
