"""Plan 226: one bounded repair before the evidence gate blocks a draft."""

from __future__ import annotations

from news_collector.components.editorial.evidence_repair import (
    EvidenceRepairHooks,
    run_evidence_repair,
)
from news_collector.components.editorial.fact_check_correction import DerivedArticle
from news_collector.editorial.evidence_gate import evaluate_evidence_gate, gate_markdown
from news_collector.editorial.grounding import check_grounding

SOURCE = (
    "Apple announced a large health study. Up to 200,000 people in the United "
    "States can join. Participants must be 21 or older and use an iPhone. "
    "They will rate answers from an AI chatbot for accuracy and relevance. "
) * 8

CLEAN = "Hasta 200,000 personas en Estados Unidos podrán participar en el estudio."
# Real 2026-11 failure shape: world-knowledge specifics the source lacks.
BLOCKED = (
    "Hasta 200,000 personas podrán participar. La ESA y la JAXA ya habían "
    "probado algo parecido en 2019 con 33 voluntarios."
)
REPAIRED = "Hasta 200,000 personas podrán participar en el estudio."


def article(body: str) -> DerivedArticle:
    return DerivedArticle(
        content=body,
        headlines={"direct": "Apple prueba la IA de salud con usuarios reales"},
        enrichment_fields={"summary_points": ["Hasta 200,000 participantes."]},
    )


class Hooks:
    def __init__(self, repaired: str | None = REPAIRED, error: Exception | None = None):
        self.repaired = repaired
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    def build(self) -> EvidenceRepairHooks:
        def repair(body, unsupported):
            self.calls.append((body, unsupported))
            if self.error:
                raise self.error
            return self.repaired

        return EvidenceRepairHooks(repair=repair, rederive=article)


def test_clean_draft_is_untouched_and_costs_no_llm_call():
    hooks = Hooks()
    outcome = run_evidence_repair(article(CLEAN), SOURCE, hooks.build())
    assert not outcome.repaired and outcome.record["decision"] == "clean"
    assert hooks.calls == []


def test_blocked_draft_is_repaired_and_then_passes_the_gate():
    hooks = Hooks()
    outcome = run_evidence_repair(article(BLOCKED), SOURCE, hooks.build())
    assert outcome.repaired and outcome.record["decision"] == "repaired"
    assert outcome.article.content == REPAIRED
    values = {item.value for item in hooks.calls[0][1]}
    assert {"ESA", "JAXA", "2019", "33"} <= values
    assert len(hooks.calls) == 1  # bounded: one round


def test_repair_that_introduces_new_specifics_is_discarded():
    hooks = Hooks(repaired="Según la NASA, 12 estudios previos fallaron en 2018.")
    outcome = run_evidence_repair(article(BLOCKED), SOURCE, hooks.build())
    assert not outcome.repaired and outcome.article.content == BLOCKED
    assert outcome.record["decision"] == "unrepaired"
    assert outcome.record["attempts"][0]["accepted"] is False
    assert outcome.record["attempts"][0]["introduced"]


def test_failed_repair_returns_the_original_for_the_engine_gate():
    hooks = Hooks(error=RuntimeError("provider down"))
    outcome = run_evidence_repair(article(BLOCKED), SOURCE, hooks.build())
    assert not outcome.repaired and outcome.article.content == BLOCKED
    assert "provider down" in outcome.record["attempts"][0]["error"]


def test_partial_improvement_is_kept_but_reported_as_still_blocked():
    partial = (
        "Hasta 200,000 personas podrán participar. La ESA y la JAXA ya lo probaron."
    )
    outcome = run_evidence_repair(article(BLOCKED), SOURCE, Hooks(partial).build())
    assert outcome.repaired and outcome.article.content == partial
    assert outcome.record["decision"] == "improved_still_blocked"


def test_gate_markdown_carries_headline_and_enrichment_fields():
    markdown = gate_markdown(
        "Cuerpo.",
        {"direct": "Titular con 7 cifras", "question": "¿Por qué 9?"},
        {"summary_points": ["Punto con 11"], "image": "ignored"},
    )
    decision = evaluate_evidence_gate(markdown, SOURCE)
    fields = {(item.field, item.value) for item in decision.unsupported}
    assert ("title", "7") in fields
    assert ("summary_points", "11") in fields
    assert ("headlines_variants", "9") in fields


def test_vague_quantity_is_grounded_by_an_exact_figure_of_its_magnitude():
    """2026-11-16 (article 7268): «miles de usuarios» for «200,000 people»."""
    report = check_grounding("Datos de miles de usuarios.", SOURCE)
    assert not [f for f in report.findings if f.kind == "vague_quantifier"]


def test_billions_are_not_grounded_by_a_thousands_figure():
    report = check_grounding("Tiene miles de millones de parámetros.", SOURCE)
    assert [f for f in report.findings if f.kind == "vague_quantifier"]


def test_eeuu_is_grounded_by_the_english_country_name():
    decision = evaluate_evidence_gate("Participantes en EEUU.", SOURCE)
    assert not [i for i in decision.unsupported if i.value == "EEUU"]
