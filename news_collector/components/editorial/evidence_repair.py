"""Plan 226: one bounded repair before the evidence gate blocks a draft.

Between 2026-11-10 and 2026-11-25 the evidence gate (plan 212) blocked 12 of 15
daily publications. Almost every block was a handful of specifics the drafting
model added from its own knowledge (agency acronyms, context years, "miles de
millones"). The gate was right to block them, but nothing tried to fix the
draft, so each block cost the whole day.

This loop runs the same gate on the derived draft before assembly. When it
would block, the drafting model gets ONE chance to remove or source-ground the
listed specifics; headlines and enrichment are re-derived from the repaired
body and the gate runs again. The repaired draft is kept only when it is
strictly better (fewer unsupported specifics and no new ones). The publication
gate in the refinery engine still runs afterwards and still fails closed.

Pure policy: no network, no disk. The LLM call and the re-derivation are hooks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Tuple

from news_collector.components.editorial.fact_check_correction import DerivedArticle
from news_collector.editorial.evidence_gate import (
    UnsupportedSpecific,
    evaluate_evidence_gate,
    gate_markdown,
)
from news_collector.editorial.grounding import fold_text

MAX_REPAIR_ROUNDS = 1


@dataclass(frozen=True)
class EvidenceRepairHooks:
    # (body, unsupported specifics) -> repaired body; raises to abort.
    repair: Callable[[str, Tuple[UnsupportedSpecific, ...]], str]
    # repaired body -> re-derived headlines + enrichment (same as Stage 5/6).
    rederive: Callable[[str], DerivedArticle]


@dataclass
class EvidenceRepairOutcome:
    article: DerivedArticle
    repaired: bool
    record: Dict[str, Any] = field(default_factory=dict)


def _keys(items: Tuple[UnsupportedSpecific, ...]) -> set[Tuple[str, str]]:
    return {(item.kind, fold_text(item.value)) for item in items}


def _evaluate(article: DerivedArticle, source_text: str) -> Any:
    return evaluate_evidence_gate(
        gate_markdown(article.content, article.headlines, article.enrichment_fields),
        source_text,
    )


def run_evidence_repair(
    article: DerivedArticle, source_text: str, hooks: EvidenceRepairHooks
) -> EvidenceRepairOutcome:
    """Return the article to assemble plus a trace for the review notes.

    Never raises for a failed repair: the original article comes back and the
    engine's gate blocks it with the usual message. A defect in the gate
    itself propagates (fail closed, as in the engine).
    """
    before = _evaluate(article, source_text)
    record: Dict[str, Any] = {
        "decision": "clean",
        "before": [item.as_dict() for item in before.unsupported],
    }
    if not before.blocked:
        return EvidenceRepairOutcome(article, False, record)

    attempts: List[Dict[str, Any]] = []
    current, current_gate = article, before
    for _ in range(MAX_REPAIR_ROUNDS):
        try:
            body = hooks.repair(current.content, current_gate.unsupported)
            candidate = hooks.rederive(body)
        except Exception as exc:  # noqa: BLE001 - the engine gate still blocks
            attempts.append({"error": f"{type(exc).__name__}: {exc}"[:300]})
            break
        gate = _evaluate(candidate, source_text)
        introduced = _keys(gate.unsupported) - _keys(current_gate.unsupported)
        attempt = {
            "after": [item.as_dict() for item in gate.unsupported],
            "introduced": sorted(f"{k}:{v}" for k, v in introduced),
            "blocked": gate.blocked,
        }
        attempts.append(attempt)
        if introduced or len(gate.unsupported) >= len(current_gate.unsupported):
            attempt["accepted"] = False
            break
        attempt["accepted"] = True
        current, current_gate = candidate, gate
        if not gate.blocked:
            break

    repaired = current is not article
    record.update(
        decision=(
            "repaired"
            if repaired and not current_gate.blocked
            else "improved_still_blocked" if repaired else "unrepaired"
        ),
        attempts=attempts,
    )
    return EvidenceRepairOutcome(current, repaired, record)
