"""Plan 205: bucle de corrección automática tras la verificación de respaldo.

Cubre cada rama de ``run_fact_check_correction`` con hooks falsos
deterministas: el módulo es política pura, sin red.
"""

from __future__ import annotations

from typing import Any

import pytest

from news_collector.components.editorial.editorial_publication_artifact import (
    GeneratedArticleValidationError,
)
from news_collector.components.editorial.fact_check_correction import (
    UNDECIDED_ERROR_CODE,
    UNPUBLISHABLE_ERROR_CODE,
    DerivedArticle,
    DisputedClaim,
    FactCheckCorrectionHooks,
    SeverityJudgement,
    disputed_claims,
    run_fact_check_correction,
)

WRONG = "Solo 14 de 89 diseños tenían actividad residual"
WRONG_2 = "La evolución dirigida in silico mejoró la actividad"
OK = "Modelar el agua mejora el diseño de enzimas"


def _article(content: str = "cuerpo original", claims=None) -> DerivedArticle:
    return DerivedArticle(
        content=content,
        headlines={"direct": "Modelar el agua mejora el diseño de enzimas"},
        enrichment_fields={"fact_check": claims or []},
    )


class FakeHooks:
    """Hooks configurables que registran cada llamada."""

    def __init__(
        self,
        *,
        severity: list[SeverityJudgement] | None = None,
        verdicts: list[dict[str, str]] | None = None,
        residual: dict[str, bool | None] | None = None,
        correct_error: Exception | None = None,
        reasons: dict[str, str] | None = None,
    ) -> None:
        self.severity = list(severity or [SeverityJudgement(False, "secundario")])
        # Un dict de label -> status por cada llamada a verify tras corregir.
        self.verdicts = list(verdicts or [])
        self.residual = residual or {}
        self.correct_error = correct_error
        self._reasons = reasons or {WRONG: "La fuente dice 3 de 89"}
        self.calls: list[tuple[str, Any]] = []
        self.corrections = 0

    def verify(self, claims: list[dict]) -> list[dict]:
        self.calls.append(("verify", [c["label"] for c in claims]))
        statuses = self.verdicts.pop(0) if self.verdicts else {}
        return [{**c, "status": statuses.get(c["label"], "confirmed")} for c in claims]

    def reasons(self) -> dict[str, str]:
        return self._reasons

    def judge_severity(self, claims, headlines) -> SeverityJudgement:
        self.calls.append(("severity", [c.label for c in claims]))
        return self.severity.pop(0) if len(self.severity) > 1 else self.severity[0]

    def correct(self, content: str, claims) -> str:
        self.calls.append(("correct", [c.label for c in claims]))
        if self.correct_error is not None:
            raise self.correct_error
        self.corrections += 1
        return f"cuerpo corregido {self.corrections}"

    def rederive(self, content: str) -> DerivedArticle:
        self.calls.append(("rederive", content))
        return _article(content, [{"label": OK, "status": "needs_review"}])

    def still_asserted(self, content: str, claim: DisputedClaim) -> bool | None:
        self.calls.append(("residual", claim.label))
        return self.residual.get(claim.label, False)

    def hooks(self) -> FactCheckCorrectionHooks:
        return FactCheckCorrectionHooks(
            verify=self.verify,
            reasons=self.reasons,
            judge_severity=self.judge_severity,
            correct=self.correct,
            rederive=self.rederive,
            still_asserted=self.still_asserted,
        )

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def _disputed(*labels: str) -> list[dict]:
    return [{"label": label, "status": "disputed"} for label in labels] + [
        {"label": OK, "status": "confirmed"}
    ]


def test_clean_verification_returns_input_without_calling_hooks() -> None:
    fake = FakeHooks()
    article = _article()
    verified = [{"label": OK, "status": "confirmed"}]

    outcome = run_fact_check_correction(article, verified, fake.hooks())

    assert outcome.article is article
    assert outcome.verified_fact_check is verified
    assert outcome.corrected is False
    assert outcome.record["decision"] == "clean"
    assert fake.calls == []


def test_headline_affected_is_terminal_and_never_corrects() -> None:
    fake = FakeHooks(severity=[SeverityJudgement(True, "El titular promete X")])

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNPUBLISHABLE_ERROR_CODE
    assert "titular" in str(excinfo.value)
    assert WRONG in str(excinfo.value)
    assert "La fuente dice 3 de 89" in str(excinfo.value)
    assert "correct" not in fake.names()


def test_undeterminable_severity_is_retryable_not_terminal() -> None:
    fake = FakeHooks(severity=[SeverityJudgement(None, "timeout")])

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNDECIDED_ERROR_CODE
    assert "correct" not in fake.names()


def test_secondary_error_is_corrected_and_published() -> None:
    fake = FakeHooks()

    outcome = run_fact_check_correction(
        _article(), _disputed(WRONG, WRONG_2), fake.hooks()
    )

    assert outcome.corrected is True
    assert outcome.record["decision"] == "corrected"
    assert outcome.article.content == "cuerpo corregido 1"
    assert outcome.verified_fact_check == [{"label": OK, "status": "confirmed"}]
    # La corrección recibe ambas afirmaciones; el residual revisa ambas.
    assert ("correct", [WRONG, WRONG_2]) in fake.calls
    assert ("residual", WRONG) in fake.calls
    assert ("residual", WRONG_2) in fake.calls
    assert outcome.record["initial_disputed"][0] == {
        "label": WRONG,
        "reason": "La fuente dice 3 de 89",
    }


def test_second_attempt_can_succeed() -> None:
    fake = FakeHooks(verdicts=[{OK: "disputed"}, {}])

    outcome = run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert fake.corrections == 2
    assert outcome.article.content == "cuerpo corregido 2"
    assert len(outcome.record["attempts"]) == 2
    # Tras el 1.er intento, la afirmación nueva se juzga antes de corregir otra vez.
    assert fake.names().count("severity") == 2


def test_persistent_dispute_after_max_attempts_is_terminal() -> None:
    fake = FakeHooks(verdicts=[{OK: "disputed"}, {OK: "disputed"}])

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNPUBLISHABLE_ERROR_CODE
    assert "2 intento(s)" in str(excinfo.value)
    assert fake.corrections == 2


def test_residual_check_catches_claim_omitted_from_new_fact_check() -> None:
    """El fact_check regenerado ya no lista el dato erróneo, pero el cuerpo
    corregido lo sigue afirmando: no basta para publicar."""
    fake = FakeHooks(residual={WRONG: True})

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNPUBLISHABLE_ERROR_CODE
    assert fake.corrections == 2


def test_inconclusive_residual_is_retryable() -> None:
    fake = FakeHooks(residual={WRONG: None})

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNDECIDED_ERROR_CODE
    assert WRONG in str(excinfo.value)


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("provider down"),
        GeneratedArticleValidationError("técnica", error_code="E_X"),
    ],
)
def test_corrector_failure_is_retryable(error: Exception) -> None:
    fake = FakeHooks(correct_error=error)

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNDECIDED_ERROR_CODE
    assert "rederive" not in fake.names()


def test_headline_affected_on_second_round_is_terminal() -> None:
    fake = FakeHooks(
        severity=[SeverityJudgement(False), SeverityJudgement(True, "nuevo titular")],
        verdicts=[{OK: "disputed"}],
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNPUBLISHABLE_ERROR_CODE
    assert fake.corrections == 1


def test_disputed_claims_dedupes_and_ignores_malformed_items() -> None:
    claims = disputed_claims(
        [
            {"label": WRONG, "status": "disputed"},
            {"label": WRONG, "status": "disputed"},
            {"label": "", "status": "disputed"},
            {"label": OK, "status": "confirmed"},
            "no es un dict",
        ],
        {WRONG: "motivo"},
    )

    assert claims == [
        DisputedClaim(WRONG, "motivo"),
        DisputedClaim("(sin descripción)", ""),
    ]


def test_negative_decision_carries_the_full_trace() -> None:
    fake = FakeHooks(severity=[SeverityJudgement(True, "El titular promete X")])

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    record = excinfo.value.correction_record  # type: ignore[attr-defined]
    assert record["decision"] == "unpublishable"
    assert record["severity"][0]["reason"] == "El titular promete X"
    assert record["initial_disputed"][0]["label"] == WRONG


def test_rederive_failure_is_retryable() -> None:
    fake = FakeHooks()

    def _boom(content: str) -> DerivedArticle:
        raise ValueError("E_HEADLINE_EVIDENCE")

    hooks = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=hooks.verify,
        reasons=hooks.reasons,
        judge_severity=hooks.judge_severity,
        correct=hooks.correct,
        rederive=_boom,
        still_asserted=hooks.still_asserted,
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert excinfo.value.error_code == UNDECIDED_ERROR_CODE
    assert "regeneración" in str(excinfo.value)


def test_undecided_severity_on_last_round_stays_retryable() -> None:
    """Con afirmaciones pendientes tras el último intento, un juicio de
    gravedad fallido no se convierte en rechazo definitivo."""
    fake = FakeHooks(
        severity=[
            SeverityJudgement(False),
            SeverityJudgement(False),
            SeverityJudgement(None, "timeout"),
        ],
        verdicts=[{OK: "disputed"}, {OK: "disputed"}],
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), fake.hooks())

    assert excinfo.value.error_code == UNDECIDED_ERROR_CODE
    assert fake.corrections == 2


def test_post_correction_unverified_verify_blocks_as_unverified() -> None:
    """Plan 265 / 209: if re-verification after correction fails or is partial,
    the loop must never declare 'corrected'."""
    from news_collector.components.editorial.fact_check_correction import (
        UNVERIFIED_ERROR_CODE,
    )

    fake = FakeHooks()
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (False, ["TimeoutError"]),
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert excinfo.value.error_code == UNVERIFIED_ERROR_CODE
    assert "TimeoutError" in str(excinfo.value)


def test_post_correction_verify_and_batched_residual_and_body_audit_hooks() -> None:
    """Plan 265: post_correction_verify, audit_body, and residual_batch hooks
    run in order and use a single batched residual call."""
    fake = FakeHooks()
    base = fake.hooks()
    order: list[str] = []

    def _post_verify(art: DerivedArticle) -> DerivedArticle:
        order.append("post_verify")
        return DerivedArticle(
            content=art.content + " [verified-quotes]",
            headlines=art.headlines,
            enrichment_fields=art.enrichment_fields,
        )

    def _audit_body(art: DerivedArticle) -> list[DisputedClaim]:
        order.append("audit_body")
        return []

    def _residual_batch(
        art: DerivedArticle, claims: list[DisputedClaim]
    ) -> dict[str, bool | None]:
        order.append(f"residual_batch:{len(claims)}")
        assert "[verified-quotes]" in art.content
        return {c.label: False for c in claims}

    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        post_correction_verify=_post_verify,
        audit_body=_audit_body,
        residual_batch=_residual_batch,
    )

    outcome = run_fact_check_correction(_article(), _disputed(WRONG, WRONG_2), hooks)
    assert outcome.corrected is True
    assert "[verified-quotes]" in outcome.article.content
    assert order == ["post_verify", "audit_body", "residual_batch:2"]
    assert "residual" not in fake.names()


def test_initial_extra_disputed_from_body_audit_triggers_correction() -> None:
    fake = FakeHooks()
    extra = [DisputedClaim("Cura en humanos", "[species_scope/body] Solo en ratones")]
    outcome = run_fact_check_correction(
        _article(),
        [{"label": OK, "status": "confirmed"}],
        fake.hooks(),
        initial_extra_disputed=extra,
    )
    assert outcome.corrected is True
    assert ("correct", ["Cura en humanos"]) in fake.calls


# ---------------------------------------------------------------------------
# Plan 266: ungrounded Stage-6 fact_check panel claims vs real draft errors.
# ---------------------------------------------------------------------------


def test_ungrounded_panel_claim_regenerates_enrichment_without_rejecting_body() -> None:
    """Ejecución 300 / 296 regression: when the independent verifier confirms
    the draft does NOT assert a disputed fact_check label, Stage 6 regenerates
    without calling judge_severity or rewriting the body."""
    fake = FakeHooks(severity=[SeverityJudgement(True, "would wrongly kill article")])
    base = fake.hooks()
    regenerated_avoided: list[list[str]] = []

    def _regen(art: DerivedArticle, avoided: list[DisputedClaim]) -> DerivedArticle:
        regenerated_avoided.append([c.label for c in avoided])
        return DerivedArticle(
            content=art.content,
            headlines=art.headlines,
            enrichment_fields={"fact_check": [{"label": OK, "status": "confirmed"}]},
        )

    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
        regenerate_enrichment=_regen,
    )

    outcome = run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert outcome.corrected is True
    assert outcome.record["decision"] == "corrected"
    assert outcome.article.content == "cuerpo original"
    assert outcome.verified_fact_check == [{"label": OK, "status": "confirmed"}]
    assert "severity" not in fake.names()
    assert "correct" not in fake.names()
    assert regenerated_avoided == [[WRONG]]
    assert outcome.record["attempts"][0]["mode"] == "enrichment_regeneration"
    assert outcome.record["ungrounded_panel_claims"] == [
        {"attempt": 0, "claims": [WRONG]}
    ]


def test_mixed_real_and_ungrounded_panel_claims_only_judge_and_correct_real() -> None:
    """When one disputed label is in the draft and another is a Stage-6
    strawman, judge_severity and correct receive only the real error."""
    fake = FakeHooks()
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        draft_grounding_check=lambda art, claims: {WRONG: True, WRONG_2: False},
    )

    outcome = run_fact_check_correction(_article(), _disputed(WRONG, WRONG_2), hooks)

    assert outcome.corrected is True
    assert ("severity", [WRONG]) in fake.calls
    assert ("correct", [WRONG]) in fake.calls
    assert outcome.record["ungrounded_panel_claims"] == [
        {"attempt": 0, "claims": [WRONG_2]}
    ]
    assert outcome.record["attempts"][0]["mode"] == "body_correction"


@pytest.mark.parametrize(
    "grounding_hook",
    [
        lambda art, claims: {c.label: None for c in claims},
        lambda art, claims: {},
        lambda art, claims: (_ for _ in ()).throw(RuntimeError("verifier timeout")),
    ],
)
def test_draft_grounding_check_fails_closed_on_inconclusive_or_error(
    grounding_hook,
) -> None:
    fake = FakeHooks(severity=[SeverityJudgement(True, "headline affected")])
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        draft_grounding_check=grounding_hook,
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert excinfo.value.error_code == UNPUBLISHABLE_ERROR_CODE
    assert "severity" in fake.names()


def test_exhausted_ungrounded_panel_regenerations_stay_retryable() -> None:
    """Persistent Stage-6 strawman claims must fail retryably (undecided),
    never permanently blacklist a clean article as unpublishable."""
    fake = FakeHooks(verdicts=[{OK: "disputed"}, {OK: "disputed"}])
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert excinfo.value.error_code == UNDECIDED_ERROR_CODE
    assert "regenerar el panel" in str(excinfo.value)
    assert "severity" not in fake.names()
    assert "correct" not in fake.names()


def test_enrichment_regeneration_verification_incomplete_blocks_as_unverified() -> None:
    from news_collector.components.editorial.fact_check_correction import (
        UNVERIFIED_ERROR_CODE,
    )

    fake = FakeHooks()
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (False, ["partial verdict"]),
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
        regenerate_enrichment=lambda art, avoided: art,
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert excinfo.value.error_code == UNVERIFIED_ERROR_CODE
    assert "partial verdict" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Plan 268: fail-closed deterministic pruning of verified-phantom panel claims.
# ---------------------------------------------------------------------------


def test_ungrounded_panel_claims_pruned_deterministically_when_two_verified_remain() -> (
    None
):
    """Run-321 shape: 2 confirmed claims + 2 Stage-6 strawman claims with clean
    body audit and complete Stage 7 verification -> prune phantom entries
    without re-running Stage 6, Stage 7, severity, or body correction."""
    ok_2 = "DES, DESI y el CMB combinan datos observacionales a tres sigma"
    initial_verified = [
        {"label": OK, "status": "confirmed"},
        {"label": ok_2, "status": "confirmed"},
        {"label": WRONG, "status": "disputed"},
        {"label": WRONG_2, "status": "disputed"},
    ]
    fake = FakeHooks()
    base = fake.hooks()
    regen_calls = {"n": 0}

    def _regen(art: DerivedArticle, avoided: list[DisputedClaim]) -> DerivedArticle:
        regen_calls["n"] += 1
        return art

    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
        regenerate_enrichment=_regen,
    )

    outcome = run_fact_check_correction(
        _article(claims=initial_verified), initial_verified, hooks
    )

    assert outcome.corrected is True
    assert outcome.record["decision"] == "corrected"
    assert outcome.record["pruned_panel_claims"] == [WRONG, WRONG_2]
    assert outcome.record["attempts"] == [
        {
            "attempt": 1,
            "mode": "panel_prune",
            "addressed": [WRONG, WRONG_2],
            "remaining_disputed": [],
            "residual_inconclusive": [],
        }
    ]
    assert outcome.verified_fact_check == [
        {"label": OK, "status": "confirmed"},
        {"label": ok_2, "status": "confirmed"},
    ]
    assert (
        outcome.article.enrichment_fields["fact_check"] == outcome.verified_fact_check
    )
    assert regen_calls["n"] == 0
    assert fake.calls == []


def test_panel_prune_refused_when_verification_incomplete_fails_closed() -> None:
    """Even with >= 2 surviving confirmed claims, an incomplete Stage 7
    verification must never be pruned into a passing outcome."""
    from news_collector.components.editorial.fact_check_correction import (
        UNVERIFIED_ERROR_CODE,
    )

    ok_2 = "Segunda afirmación confirmada"
    initial_verified = [
        {"label": OK, "status": "confirmed"},
        {"label": ok_2, "status": "confirmed"},
        {"label": WRONG, "status": "disputed"},
    ]
    fake = FakeHooks()
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (False, ["missing verdict"]),
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
        regenerate_enrichment=lambda art, avoided: art,
    )

    with pytest.raises(GeneratedArticleValidationError) as excinfo:
        run_fact_check_correction(
            _article(claims=initial_verified), initial_verified, hooks
        )

    assert excinfo.value.error_code == UNVERIFIED_ERROR_CODE
    assert "missing verdict" in str(excinfo.value)


def test_panel_prune_never_runs_when_body_audit_flagged_real_error() -> None:
    """A blocking body-audit finding must trigger body correction, never panel
    pruning, even when >= 2 panel claims are confirmed."""
    ok_2 = "Segunda afirmación confirmada"
    initial_verified = [
        {"label": OK, "status": "confirmed"},
        {"label": ok_2, "status": "confirmed"},
        {"label": WRONG, "status": "disputed"},
    ]
    fake = FakeHooks()
    base = fake.hooks()
    body_finding = DisputedClaim("Cifra errónea en el cuerpo", "[figure/body] 35 000")
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
    )

    outcome = run_fact_check_correction(
        _article(claims=initial_verified),
        initial_verified,
        hooks,
        initial_extra_disputed=[body_finding],
    )

    assert outcome.record["attempts"][0]["mode"] == "body_correction"
    assert "pruned_panel_claims" not in outcome.record
    assert ("correct", [body_finding.label]) in fake.calls


def test_panel_prune_recovers_on_second_round_after_enrichment_regeneration() -> None:
    """When round 0 has only 1 surviving claim (< 2), Stage 6 regenerates; if
    round 1 yields 2 confirmed + 1 new phantom claim, round 1 prunes cleanly."""
    ok_2 = "Segunda afirmación regenerada"
    fake = FakeHooks(
        verdicts=[{OK: "confirmed", ok_2: "confirmed", WRONG_2: "disputed"}]
    )
    base = fake.hooks()

    def _regen(art: DerivedArticle, avoided: list[DisputedClaim]) -> DerivedArticle:
        return _article(
            art.content,
            [
                {"label": OK, "status": "confirmed"},
                {"label": ok_2, "status": "confirmed"},
                {"label": WRONG_2, "status": "uncertain"},
            ],
        )

    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
        regenerate_enrichment=_regen,
    )

    outcome = run_fact_check_correction(_article(), _disputed(WRONG), hooks)

    assert outcome.corrected is True
    assert [a["mode"] for a in outcome.record["attempts"]] == [
        "enrichment_regeneration",
        "panel_prune",
    ]
    assert outcome.record["pruned_panel_claims"] == [WRONG_2]
    assert [c["label"] for c in outcome.verified_fact_check] == [OK, ok_2]


def test_panel_prune_refused_when_body_audit_is_unverified() -> None:
    """Plan 268 (P1-3): when initial body_audit was unverified, panel_prune
    must not short-circuit; Stage 7b runs enrichment_regeneration + audit_body."""
    ok_2 = "Segunda afirmación confirmada"
    initial_verified = [
        {"label": OK, "status": "confirmed"},
        {"label": ok_2, "status": "confirmed"},
        {"label": WRONG, "status": "disputed"},
    ]
    fake = FakeHooks()
    base = fake.hooks()
    audit_calls = {"n": 0}

    def _audit(art: DerivedArticle) -> list[DisputedClaim]:
        audit_calls["n"] += 1
        return []

    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        audit_body=_audit,
        draft_grounding_check=lambda art, claims: {c.label: False for c in claims},
        regenerate_enrichment=lambda art, avoided: _article(
            art.content,
            [
                {"label": OK, "status": "confirmed"},
                {"label": ok_2, "status": "confirmed"},
            ],
        ),
    )

    outcome = run_fact_check_correction(
        _article(claims=initial_verified),
        initial_verified,
        hooks,
        body_audit_clean=False,
    )

    assert outcome.record["attempts"][0]["mode"] == "enrichment_regeneration"
    assert "pruned_panel_claims" not in outcome.record
    assert audit_calls["n"] == 1


def test_panel_prune_refused_for_mixed_real_and_phantom_claims() -> None:
    """When both a real draft error and a phantom claim exist alongside >= 2
    confirmed claims, panel_prune must not run; body_correction owns it."""
    ok_2 = "Segunda afirmación confirmada"
    initial_verified = [
        {"label": OK, "status": "confirmed"},
        {"label": ok_2, "status": "confirmed"},
        {"label": WRONG, "status": "disputed"},
        {"label": WRONG_2, "status": "disputed"},
    ]
    fake = FakeHooks()
    base = fake.hooks()
    hooks = FactCheckCorrectionHooks(
        verify=base.verify,
        reasons=base.reasons,
        judge_severity=base.judge_severity,
        correct=base.correct,
        rederive=base.rederive,
        still_asserted=base.still_asserted,
        verification_complete=lambda: (True, []),
        draft_grounding_check=lambda art, claims: {WRONG: True, WRONG_2: False},
    )

    outcome = run_fact_check_correction(
        _article(claims=initial_verified), initial_verified, hooks
    )

    assert outcome.record["attempts"][0]["mode"] == "body_correction"
    assert "pruned_panel_claims" not in outcome.record
    assert ("correct", [WRONG]) in fake.calls


def test_panel_prune_refused_when_unrecognized_status_or_non_phantom_disputed() -> None:
    """Fail-closed: _prune_verified_phantom_claims rejects unrecognized statuses
    and non-phantom disputed items rather than silently keeping/dropping them."""
    from news_collector.components.editorial.fact_check_correction import (
        _prune_verified_phantom_claims,
    )

    art = _article()
    phantom = [DisputedClaim(WRONG, "strawman")]
    # Unrecognized status on a surviving item fails closed -> None.
    bad_status = [
        {"label": OK, "status": "confirmed"},
        {"label": "otra", "status": "needs_review"},
        {"label": WRONG, "status": "disputed"},
    ]
    assert _prune_verified_phantom_claims(art, bad_status, phantom) is None

    # Non-phantom disputed item (mixed-case status) fails closed -> None.
    other_disputed = [
        {"label": OK, "status": "confirmed"},
        {"label": "segunda", "status": "confirmed"},
        {"label": WRONG_2, "status": "DISPUTED"},
        {"label": WRONG, "status": "disputed"},
    ]
    assert _prune_verified_phantom_claims(art, other_disputed, phantom) is None

    # min_remaining <= 0 still requires at least 1 surviving claim.
    only_phantom = [{"label": WRONG, "status": "disputed"}]
    assert (
        _prune_verified_phantom_claims(art, only_phantom, phantom, min_remaining=0)
        is None
    )
