"""Pipeline enrichment crosses the S1 contract guard unchanged.

Regression for run 241 (2026-12-06): a checkpoint parked for an image carried
plan 228/230 primary-source keys; resuming it re-ran the collector schema
(extra="forbid") and failed, stranding the sealed draft.
"""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from news_collector.contracts.adapters import (
    PIPELINE_ENRICHMENT_KEYS,
    split_pipeline_enrichment,
)
from news_collector.editorial.draft_identity import editorial_fingerprint
from news_collector.logic.workflows.publication_pipeline import (
    validate_collector_payload,
)
from news_collector.logic.workflows.refinery_engine import RefineryEngine

# Enrichment exactly as persisted for article 7847 in run 241.
RUN_241_ENRICHMENT = {
    "primary_sources": [],
    "primary_evidence": [],
    "primary_resolution": "self_primary",
    "source_first_party": True,
}


def _article(**overrides):
    payload = {
        "id": 7847,
        "url": "https://www.biorxiv.org/content/10.64898/2026.11.18.767653v1",
        "original_url": "https://www.biorxiv.org/content/10.64898/2026.11.18.767653v1",
        "title": "Targeting host eIF4A with zotatifin inhibits Bundibugyo virus",
        "summary": "Filoviruses depend on host eIF4A helicase activity for replication.",
        "content": "Filoviruses depend on host eIF4A helicase activity. " * 8,
        "source_id": "biorxiv",
        "source_name": "bioRxiv",
        "category": "salud",
        "published_date": "2026-11-18T12:00:00+00:00",
        "language": "en",
        "is_preprint": True,
    }
    payload.update(overrides)
    return payload


def test_split_separates_enrichment_from_collector_content():
    payload = _article(**RUN_241_ENRICHMENT)

    contract, enrichment = split_pipeline_enrichment(payload)

    assert enrichment == RUN_241_ENRICHMENT
    assert set(contract) == set(payload) - PIPELINE_ENRICHMENT_KEYS
    assert set(enrichment) <= PIPELINE_ENRICHMENT_KEYS


def test_split_does_not_mutate_its_input():
    payload = _article(**RUN_241_ENRICHMENT)
    snapshot = dict(payload)

    split_pipeline_enrichment(payload)

    assert payload == snapshot


def test_validator_returns_enrichment_verbatim():
    result = validate_collector_payload(_article(**RUN_241_ENRICHMENT))

    for key, value in RUN_241_ENRICHMENT.items():
        assert result[key] == value
    assert result["title"].startswith("Targeting host eIF4A")


def test_validator_still_rejects_unknown_keys():
    with pytest.raises(ValidationError, match="surprise"):
        validate_collector_payload(_article(surprise="not a contract field"))


def test_validator_output_is_a_fixed_point_for_fingerprinting():
    # Resume re-validates the checkpointed article; the draft fingerprint must
    # not drift or the sealed editorial draft is discarded.
    once = validate_collector_payload(_article(**RUN_241_ENRICHMENT))
    twice = validate_collector_payload(once)

    assert editorial_fingerprint(once, {}) == editorial_fingerprint(twice, {})


def test_attach_primary_sources_writes_only_registered_keys():
    engine_like = SimpleNamespace(
        primary_source_resolver=lambda url: {
            "status": "resolved",
            "links": [{"url": "https://doi.org/10.1000/example"}],
            "evidence": [{"text": "Primary study text."}],
        }
    )
    run = SimpleNamespace(record_stage=lambda *args, **kwargs: None)
    article = {"id": 1, "source_id": "biorxiv", "url": "https://example.org/x"}

    attached = RefineryEngine._attach_primary_sources(engine_like, article, run)

    written = set(attached) - set(article)
    assert written == PIPELINE_ENRICHMENT_KEYS
