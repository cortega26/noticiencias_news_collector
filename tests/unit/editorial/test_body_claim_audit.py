"""Unit tests for news_collector.editorial.body_claim_audit (Plan 265)."""

from __future__ import annotations

import json

from news_collector.editorial.body_claim_audit import (
    build_body_audit_draft_block,
    parse_body_audit_response,
)


def test_build_body_audit_draft_block_includes_all_claim_surfaces() -> None:
    block = build_body_audit_draft_block(
        "  Cuerpo principal con datos.  ",
        headlines={
            "direct": "Titular directo",
            "question": "¿Titular pregunta?",
            "benefit": "Relevancia directa",
            "excerpt": "Entradilla breve",
        },
        enrichment={
            "summary_points": ["Punto 1", "  ", "Punto 2"],
            "known_points": ["Demostrado en ratones"],
            "open_questions": ["Falta probar en humanos"],
            "why_it_matters": ["Impacto clínico futuro"],
            "evidence_detail": "Estudio en 30 ratones",
            "confidence": "Media — estudio preclínico.",
            "evidence_subject_type": "animals",
            "publication_status": "preprint",
            "institution": "MIT",
        },
    )
    assert block == (
        "### Titulares y entradilla\n"
        "Titular principal: Titular directo\n"
        "Titular pregunta: ¿Titular pregunta?\n"
        "Titular relevancia: Relevancia directa\n"
        "Entradilla: Entradilla breve\n\n"
        "### Puntos clave\n"
        "- Punto 1\n"
        "- Punto 2\n\n"
        "### Lo que muestra el estudio\n"
        "- Demostrado en ratones\n\n"
        "### Preguntas abiertas\n"
        "- Falta probar en humanos\n\n"
        "### Por qué importa\n"
        "- Impacto clínico futuro\n\n"
        "### Detalle de evidencia\n"
        "Estudio en 30 ratones\n\n"
        "### Nivel de confianza declarado\n"
        "Media — estudio preclínico.\n\n"
        "### Metadatos de estudio\n"
        "evidence_subject_type=animals, publication_status=preprint, institution=MIT\n\n"
        "### Cuerpo del artículo\n"
        "Cuerpo principal con datos."
    )


def test_build_body_audit_draft_block_handles_empty_optional_fields_and_string_bullets() -> (
    None
):
    block = build_body_audit_draft_block(
        "Cuerpo único.",
        headlines={"direct": "  ", "excerpt": None},
        enrichment={"summary_points": "not-a-list", "known_points": []},
    )
    assert block == "### Cuerpo del artículo\nCuerpo único."


def test_build_body_audit_draft_block_truncates_oversized_body_at_exact_boundary() -> (
    None
):
    exact = build_body_audit_draft_block("A" * 100, max_body_chars=100)
    assert exact == "### Cuerpo del artículo\n" + ("A" * 100)

    over = build_body_audit_draft_block("A" * 100 + "   extra", max_body_chars=100)
    assert over == "### Cuerpo del artículo\n" + ("A" * 100) + "\n[...]"


def test_parse_clean_response_and_as_dict() -> None:
    res = parse_body_audit_response(
        {"overall_status": " CLEAN ", "material_findings": []}
    )
    assert res.status == "clean"
    assert res.findings == ()
    assert res.blocking_findings == ()
    assert res.advisory_findings == ()
    assert res.as_dict() == {
        "status": "clean",
        "blocking_count": 0,
        "advisory_count": 0,
        "findings": [],
        "issues": [],
    }


def test_parse_issues_separates_blocking_and_advisory_and_dedupes() -> None:
    payload = {
        "overall_status": "issues_found",
        "material_findings": [
            {
                "category": " SPECIES_SCOPE ",
                "field": " title ",
                "claim": "El fármaco cura la diabetes en pacientes",
                "source_says": "El ensayo fue únicamente en ratones",
                "evidence_quote": "tested exclusively in mouse models",
                "severity": " CRITICAL ",
            },
            {
                "category": "species_scope",
                "field": "TITLE",
                "claim": "EL FÁRMACO CURA LA DIABETES EN PACIENTES",
                "source_says": "Duplicado",
                "severity": "major",
            },
            {
                "category": "unknown_cat",
                "field": "  ",
                "claim": "Matiz menor",
                "source_says": "Redacción ligeramente amplia",
                "severity": "minor",
            },
        ],
    }
    res = parse_body_audit_response("prefix " + json.dumps(payload) + " suffix")
    assert res.status == "issues_found"
    assert len(res.findings) == 2
    assert len(res.blocking_findings) == 1
    assert len(res.advisory_findings) == 1
    assert res.advisory_findings[0].category == "fabrication"
    assert res.advisory_findings[0].field == "body"
    assert res.advisory_findings[0].to_disputed_reason() == (
        "[fabrication/body] Redacción ligeramente amplia"
    )
    assert res.as_dict() == {
        "status": "issues_found",
        "blocking_count": 1,
        "advisory_count": 1,
        "findings": [
            {
                "category": "species_scope",
                "field": "title",
                "claim": "El fármaco cura la diabetes en pacientes",
                "source_says": "El ensayo fue únicamente en ratones",
                "evidence_quote": "tested exclusively in mouse models",
                "severity": "critical",
            },
            {
                "category": "fabrication",
                "field": "body",
                "claim": "Matiz menor",
                "source_says": "Redacción ligeramente amplia",
                "evidence_quote": "",
                "severity": "minor",
            },
        ],
        "issues": [],
    }
    reason = res.blocking_findings[0].to_disputed_reason()
    assert reason == (
        "[species_scope/title] El ensayo fue únicamente en ratones "
        "(Fuente: «tested exclusively in mouse models»)"
    )


def test_parse_truncates_long_fields_and_caps_at_max_findings() -> None:
    findings = [
        {
            "category": "figure",
            "field": "body",
            "claim": f"claim-{i}-" + ("x" * 350),
            "source_says": "s" * 600,
            "evidence_quote": "q" * 300,
            "severity": "major",
        }
        for i in range(12)
    ]
    res = parse_body_audit_response(
        {"overall_status": "issues_found", "material_findings": findings}
    )
    assert res.status == "issues_found"
    assert len(res.findings) == 10
    assert len(res.findings[0].claim) == 300
    assert len(res.findings[0].source_says) == 500
    assert len(res.findings[0].evidence_quote) == 220
    assert len(res.findings[0].to_disputed_reason()) == 500


def test_parse_contradictory_clean_with_findings_upgrades_to_issues_found() -> None:
    res = parse_body_audit_response(
        {
            "overall_status": "clean",
            "material_findings": [
                {
                    "category": "figure",
                    "field": "body",
                    "claim": "500 pacientes",
                    "source_says": "La fuente indica 50",
                    "severity": "major",
                }
            ],
        }
    )
    assert res.status == "issues_found"
    assert len(res.blocking_findings) == 1


def test_parse_malformed_or_incomplete_responses_fail_closed_to_unverified() -> None:
    for bad in (
        None,
        123,
        "no json",
        "{broken json}",
        {"overall_status": "clean"},
        {"overall_status": "maybe", "material_findings": []},
        {"overall_status": "issues_found", "material_findings": []},
        {"overall_status": "issues_found", "material_findings": ["not-a-dict"]},
        {
            "overall_status": "issues_found",
            "material_findings": [
                {"claim": "x", "source_says": "y", "severity": "bogus"}
            ],
        },
        {
            "overall_status": "issues_found",
            "material_findings": [
                {"claim": "", "source_says": "y", "severity": "major"}
            ],
        },
        {
            "overall_status": "issues_found",
            "material_findings": [
                {"claim": "x", "source_says": "", "severity": "major"}
            ],
        },
    ):
        res = parse_body_audit_response(bad)
        assert res.status == "unverified", f"expected unverified for {bad!r}"
        assert res.issues
