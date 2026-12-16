"""Unit tests for news_collector.editorial.fact_check_policy (Plan 265 / 209)."""

from __future__ import annotations

import pytest

from news_collector.editorial.fact_check_policy import (
    FACT_CHECK_ATTESTATION_VERSION,
    FACT_CHECK_DISPUTED_ERROR_CODE,
    FACT_CHECK_UNVERIFIED_ERROR_CODE,
    budget_verification_source,
    build_fact_check_attestation,
    build_manual_override_attestation,
    compute_fact_check_claims_hash,
    count_claim_statuses,
    effective_is_summary,
    evaluate_fact_check_attestation,
    normalize_fact_check_claims,
    rebind_attestation_after_seal,
)


class TestClaimsNormalizationAndHashing:
    def test_normalize_and_hash_ignore_extra_keys_and_whitespace(self) -> None:
        a = [{"label": " Afirmación 1 ", "status": "CONFIRMED", "extra": "x"}]
        b = [{"label": "Afirmación 1", "status": "confirmed"}]
        assert normalize_fact_check_claims(a) == [
            {"label": "Afirmación 1", "status": "confirmed"}
        ]
        assert compute_fact_check_claims_hash(a) == compute_fact_check_claims_hash(b)

    def test_normalize_skips_non_mapping_entries(self) -> None:
        assert normalize_fact_check_claims(
            ["bad", None, {"label": "A", "status": "uncertain"}]
        ) == [{"label": "A", "status": "uncertain"}]

    def test_count_claim_statuses_buckets_all_values(self) -> None:
        counts = count_claim_statuses(
            [
                {"label": "A", "status": "confirmed"},
                {"label": "B", "status": "uncertain"},
                {"label": "C", "status": "disputed"},
                {"label": "D", "status": "needs_review"},
            ]
        )
        assert counts == {"confirmed": 1, "uncertain": 1, "disputed": 1, "other": 1}


class TestFactCheckAttestationEvaluation:
    def test_valid_reviewed_attestation_with_uncertain_claim_passes_and_serializes_all_fields(
        self,
    ) -> None:
        claims = [
            {"label": "Cifra respaldada", "status": "confirmed"},
            {"label": "Matiz abierto", "status": "uncertain"},
        ]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=2,
            body_text="Cuerpo final.",
            source_text="Fuente original.",
            body_audit_status="clean",
            body_findings_count=0,
            provider="groq",
            model="openai/gpt-oss-120b",
            independent_from_drafter=True,
        )
        as_dict = att.as_dict()
        assert set(as_dict.keys()) == {
            "version",
            "status",
            "claims_hash",
            "body_sha256",
            "source_sha256",
            "claims_total",
            "claims_checked",
            "confirmed_count",
            "uncertain_count",
            "disputed_count",
            "body_audit_status",
            "body_findings_count",
            "provider",
            "model",
            "independent_from_drafter",
            "issues",
        }
        assert as_dict["version"] == FACT_CHECK_ATTESTATION_VERSION
        assert as_dict["status"] == "reviewed"
        assert as_dict["claims_hash"] == compute_fact_check_claims_hash(claims)
        assert len(as_dict["body_sha256"]) == 64
        assert len(as_dict["source_sha256"]) == 64
        assert as_dict["body_sha256"] != as_dict["source_sha256"]
        assert as_dict["claims_total"] == 2
        assert as_dict["claims_checked"] == 2
        assert as_dict["confirmed_count"] == 1
        assert as_dict["uncertain_count"] == 1
        assert as_dict["disputed_count"] == 0
        assert as_dict["body_audit_status"] == "clean"
        assert as_dict["body_findings_count"] == 0
        assert as_dict["provider"] == "groq"
        assert as_dict["model"] == "openai/gpt-oss-120b"
        assert as_dict["independent_from_drafter"] is True
        assert as_dict["issues"] == []

        decision = evaluate_fact_check_attestation(
            as_dict, final_claims=claims, body_text="Cuerpo final."
        )
        assert decision.ok is True
        assert decision.error_code == ""
        assert decision.reason == ""

    def test_build_attestation_downgrades_unknown_status_empty_claims_other_status_and_issues(
        self,
    ) -> None:
        bad_status = build_fact_check_attestation(
            verification_status="bogus",
            claims=[{"label": "A", "status": "confirmed"}],
            claims_checked=1,
            body_text="B",
            source_text="S",
        )
        assert bad_status.status == "unverified"

        empty_claims = build_fact_check_attestation(
            verification_status="reviewed",
            claims=[],
            claims_checked=0,
            body_text="B",
            source_text="S",
        )
        assert empty_claims.status == "unverified"

        other_status = build_fact_check_attestation(
            verification_status="reviewed",
            claims=[{"label": "A", "status": "weird"}],
            claims_checked=1,
            body_text="B",
            source_text="S",
        )
        assert other_status.status == "unverified"

        with_issue = build_fact_check_attestation(
            verification_status="reviewed",
            claims=[{"label": "A", "status": "confirmed"}],
            claims_checked=1,
            body_text="B",
            source_text="S",
            issues=("  ", "fallo transitorio"),
        )
        assert with_issue.status == "unverified"
        assert with_issue.issues == ("fallo transitorio",)

    def test_missing_attestation_blocks_fail_closed_as_unverified(self) -> None:
        decision = evaluate_fact_check_attestation(
            None,
            final_claims=[{"label": "A", "status": "confirmed"}],
            body_text="Cuerpo.",
        )
        assert decision.ok is False
        assert decision.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert decision.issues == ("missing_attestation",)
        assert "Stage 7" in decision.reason

    def test_evaluate_rejects_empty_claims_and_non_int_totals(self) -> None:
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=[{"label": "A", "status": "confirmed"}],
            claims_checked=1,
            body_text="Cuerpo.",
            source_text="Fuente.",
        ).as_dict()
        att["claims_total"] = 0
        att["claims_checked"] = 0
        decision = evaluate_fact_check_attestation(
            att, final_claims=[], body_text="Cuerpo."
        )
        assert decision.ok is False
        assert decision.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert "vacía" in decision.reason
        assert "frontmatter sin afirmaciones" in decision.reason

    def test_evaluate_without_body_text_skips_body_hash_check(self) -> None:
        claims = [{"label": "A", "status": "confirmed"}]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=1,
            body_text="Cuerpo.",
            source_text="Fuente.",
        ).as_dict()
        assert (
            evaluate_fact_check_attestation(att, final_claims=claims, body_text=None).ok
            is True
        )

    def test_partial_verification_downgrades_attestation_and_blocks(self) -> None:
        claims = [
            {"label": "A", "status": "confirmed"},
            {"label": "B", "status": "uncertain"},
        ]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=1,
            body_text="Cuerpo.",
            source_text="Fuente.",
            issues=("Sin veredicto para: c2",),
        )
        assert att.status == "unverified"
        decision = evaluate_fact_check_attestation(
            att.as_dict(), final_claims=claims, body_text="Cuerpo."
        )
        assert decision.ok is False
        assert decision.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert "Sin veredicto para: c2" in decision.reason
        assert "1 de 2" in decision.reason

    def test_unverified_body_audit_downgrades_attestation_and_blocks(self) -> None:
        claims = [{"label": "A", "status": "confirmed"}]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=1,
            body_text="Cuerpo.",
            source_text="Fuente.",
            body_audit_status="unverified",
        )
        assert att.status == "unverified"
        decision = evaluate_fact_check_attestation(
            att.as_dict(), final_claims=claims, body_text="Cuerpo."
        )
        assert decision.ok is False
        assert decision.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert "auditoría de afirmaciones del cuerpo incompleta" in decision.reason

    def test_disputed_claim_always_blocks_with_disputed_code(self) -> None:
        claims = [
            {"label": "Error", "status": "disputed"},
            {"label": "", "status": "disputed"},
        ]
        decision = evaluate_fact_check_attestation(
            None, final_claims=claims, body_text="Cuerpo."
        )
        assert decision.ok is False
        assert decision.error_code == FACT_CHECK_DISPUTED_ERROR_CODE
        assert decision.issues == ("Error", "(sin descripción)")
        assert "Error" in decision.reason
        assert "(sin descripción)" in decision.reason

    def test_tampered_claims_or_body_fails_hash_check(self) -> None:
        claims = [{"label": "A", "status": "confirmed"}]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=1,
            body_text="Cuerpo 1.",
            source_text="Fuente.",
        ).as_dict()
        bad_claims = evaluate_fact_check_attestation(
            att,
            final_claims=[{"label": "Otra afirmación", "status": "confirmed"}],
            body_text="Cuerpo 1.",
        )
        assert bad_claims.ok is False
        assert bad_claims.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert "difiere" in bad_claims.reason

        bad_body = evaluate_fact_check_attestation(
            att, final_claims=claims, body_text="Cuerpo modificado."
        )
        assert bad_body.ok is False
        assert bad_body.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert "cambió" in bad_body.reason

    def test_incompatible_version_blocks(self) -> None:
        claims = [{"label": "A", "status": "confirmed"}]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=claims,
            claims_checked=1,
            body_text="Cuerpo.",
            source_text="Fuente.",
        ).as_dict()
        att["version"] = FACT_CHECK_ATTESTATION_VERSION + 1
        decision = evaluate_fact_check_attestation(
            att, final_claims=claims, body_text="Cuerpo."
        )
        assert decision.ok is False
        assert decision.error_code == FACT_CHECK_UNVERIFIED_ERROR_CODE
        assert "versión" in decision.reason

    def test_manual_override_valid_passes_and_invalid_blocks(self) -> None:
        valid_claims = [
            {"label": "Revisado por editor", "status": "confirmed"},
            {"label": "Matiz pendiente", "status": "uncertain"},
        ]
        att = build_manual_override_attestation(
            claims=valid_claims, body_text="Cuerpo.", source_text="Fuente."
        )
        d = att.as_dict()
        assert d["status"] == "manual_override"
        assert d["body_audit_status"] == "manual_override"
        assert d["provider"] == "manual_override"
        assert d["model"] == "operator"
        assert d["independent_from_drafter"] is True
        assert d["claims_total"] == 2
        assert d["claims_checked"] == 2
        assert d["confirmed_count"] == 1
        assert d["uncertain_count"] == 1
        assert d["disputed_count"] == 0
        assert d["issues"] == []
        assert len(d["source_sha256"]) == 64
        assert (
            evaluate_fact_check_attestation(
                d, final_claims=valid_claims, body_text="Cuerpo."
            ).ok
            is True
        )

        invalid_att = build_manual_override_attestation(
            claims=[{"label": "", "status": "confirmed"}], body_text="Cuerpo."
        )
        assert invalid_att.status == "unverified"
        assert invalid_att.body_audit_status == "unverified"
        assert invalid_att.claims_checked == 0
        assert invalid_att.issues == ("Manual fact_check override vacío o inválido",)
        assert (
            evaluate_fact_check_attestation(
                invalid_att.as_dict(),
                final_claims=[{"label": "", "status": "confirmed"}],
                body_text="Cuerpo.",
            ).ok
            is False
        )

        invalid_status_att = build_manual_override_attestation(
            claims=[{"label": "Texto", "status": "invalid"}], body_text="Cuerpo."
        )
        assert invalid_status_att.status == "unverified"

    def test_rebind_attestation_after_seal_updates_hashes_and_counts(self) -> None:
        initial = [{"label": "Primera prueba", "status": "confirmed"}]
        att = build_fact_check_attestation(
            verification_status="reviewed",
            claims=initial,
            claims_checked=1,
            body_text="Cuerpo bruto.",
            source_text="Fuente.",
        ).as_dict()
        downgraded = [{"label": "Primera prueba", "status": "uncertain"}]
        rebound = rebind_attestation_after_seal(
            att, final_claims=downgraded, sealed_body="Cuerpo sellado."
        )
        assert rebound["confirmed_count"] == 0
        assert rebound["uncertain_count"] == 1
        assert rebound["disputed_count"] == 0
        assert rebound["claims_total"] == 1
        assert rebound["claims_hash"] == compute_fact_check_claims_hash(downgraded)
        assert rebound["body_sha256"] != att["body_sha256"]
        assert (
            evaluate_fact_check_attestation(
                rebound, final_claims=downgraded, body_text="Cuerpo sellado."
            ).ok
            is True
        )


class TestEffectiveIsSummaryAndBudgeting:
    @pytest.mark.parametrize("mode", ["full_text", "", "unknown"])
    def test_full_text_mode_is_never_summary(self, mode: str) -> None:
        assert effective_is_summary(mode, None) is False

    def test_summary_mode_without_hydration_stays_summary(self) -> None:
        assert effective_is_summary(" SUMMARY_ONLY ", []) is True
        assert effective_is_summary("summary_fallback", ["non-mapping"]) is True
        assert (
            effective_is_summary(
                "summary_fallback",
                [{"kind": "corroborating", "text": "x" * 3000}],
            )
            is True
        )
        assert (
            effective_is_summary(
                "summary_only",
                [{"kind": "primary", "text": "x" * 1799}],
            )
            is True
        )

    @pytest.mark.parametrize("kind", ["source_full_text", "primary", ""])
    def test_summary_mode_with_hydrated_full_text_is_not_summary(
        self, kind: str
    ) -> None:
        evidence = [{"kind": kind, "text": "x" * 1800}]
        assert effective_is_summary("summary_only", evidence) is False

    def test_budget_verification_source_preserves_primary_and_full_text_ahead_of_secondary(
        self,
    ) -> None:
        base = "Nota breve inicial. " * 120
        full_text = "Texto completo del artículo fuente:\n" + ("Cuerpo fuente. " * 90)
        primary = "Fuente primaria: Paper (https://doi.org/10.1000/abc)\n" + (
            "Primary data 14 out of 89 designs. " * 70
        )
        secondary = (
            "Cobertura adicional para contraste (fuente secundaria): Medio B\n"
            + ("Secondary filler text. " * 300)
        )
        combined = "\n\n---\n".join([base, full_text, primary, secondary])
        budgeted = budget_verification_source(combined, max_chars=4500)
        assert budgeted.truncated is True
        assert budgeted.original_chars == len(combined)
        assert primary in budgeted.text
        assert full_text in budgeted.text
        assert budgeted.sections_dropped >= 1
        assert len(budgeted.text) <= 4550

    def test_budget_verification_source_returns_short_text_unchanged(self) -> None:
        res = budget_verification_source("Fuente corta.", max_chars=1000)
        assert res.text == "Fuente corta."
        assert res.original_chars == len("Fuente corta.")
        assert res.truncated is False
        assert res.sections_dropped == 0

        exact = budget_verification_source("12345", max_chars=5)
        assert exact.text == "12345"
        assert exact.truncated is False

        empty = budget_verification_source(None, max_chars=100)
        assert empty.text == ""
        assert empty.original_chars == 0
        assert empty.truncated is False

    def test_budget_verification_source_samples_single_giant_block_and_tiny_cap(
        self,
    ) -> None:
        giant = "A" * 5000 + "MIDDLE_MARKER" + "B" * 5000
        res = budget_verification_source(giant, max_chars=1000)
        assert res.truncated is True
        assert res.original_chars == len(giant)
        assert "\n\n[...]\n\n" in res.text
        assert "MIDDLE_MARKER" in res.text
        assert len(res.text) <= 1020

        tiny = budget_verification_source("0123456789" * 5, max_chars=20)
        assert tiny.truncated is True
        assert tiny.text == "01234567890123456789"
