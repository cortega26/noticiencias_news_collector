"""Coverage of the final revision, including deliberately late contradictions."""

import pytest

from news_collector.editorial.body_claim_audit import (
    audit_blocks,
    build_body_audit_draft_block,
    merge_audits,
    parse_body_audit_response,
)


def clean():
    return parse_body_audit_response(
        {"overall_status": "clean", "material_findings": []}
    )


@pytest.mark.parametrize(
    "size", [15999, 16000, 16001, 17999, 18000, 18001, 20000, 20001]
)
@pytest.mark.parametrize("position", ["start", "middle", "end"])
def test_all_markers_reach_audit_or_hold(size, position):
    body = ("Texto. " * 3000)[:size]
    index = {"start": 0, "middle": size // 2, "end": size - 1}[position]
    body = body[:index] + "Ω" + body[index + 1 :]
    if size > 20000:
        with pytest.raises(ValueError):
            audit_blocks(body)
        return
    blocks = audit_blocks(body)
    assert "".join(body[b.start : b.end] for b in blocks) == body
    assert all(b.end - b.start <= 18000 for b in blocks)
    assert "Ω" in build_body_audit_draft_block(body)


def test_quote_crossing_boundary_is_atomic_and_exact_partition_required():
    quote = "«Una afirmación.\n\nOtra afirmación distinta.»"
    body = "A. " * 5998 + quote + " Fin."
    a, b = audit_blocks(body)
    assert quote in body[b.start : b.end]
    for rows in [
        [(a, clean())],
        [(a, clean()), (a, clean())],
        [(a, clean()), (b, parse_body_audit_response({}))],
    ]:
        assert merge_audits(body, rows, clean()).status == "unverified"
    rows = [(a, clean()), (b, clean())]
    assert merge_audits(body, rows, None).status == "unverified"
    assert merge_audits(body + "!", rows, clean()).status == "unverified"
    assert merge_audits(body, rows, clean()).status == "clean"


def test_late_critical_and_shared_prefix_remain_blocking():
    items = [
        {"claim": "x" * 300 + str(i), "source_says": "no", "severity": "minor"}
        for i in range(11)
    ]
    items.append(dict(items[-1], severity="critical"))
    result = parse_body_audit_response(
        {"overall_status": "issues_found", "material_findings": items}
    )
    assert len(result.findings) == 11
    assert result.blocking_findings[0].claim.endswith("10")


def test_indivisible_sentence_or_quote_is_held():
    for text in ("x" * 18001, "«" + "a. " * 6100 + "»", " "):
        with pytest.raises(ValueError):
            audit_blocks(text)


def test_revision_and_positions_distinguish_repeated_findings():
    import hashlib

    body = "A. " * 6400
    a, b = audit_blocks(body)
    assert (a.start, a.end, b.start, b.end) == (0, 18000, 18000, len(body))
    assert a.revision == b.revision == hashlib.sha256(body.encode()).hexdigest()
    result = parse_body_audit_response(
        {
            "overall_status": "issues_found",
            "material_findings": [
                {
                    "field": "body",
                    "claim": "mismo texto",
                    "source_says": "no",
                    "severity": "major",
                }
            ],
        }
    )
    merged = merge_audits(body, [(a, result), (b, result)], clean())
    assert merged.status == "issues_found"
    assert [x.span for x in merged.blocking_findings] == [(0, 18000), (18000, 19200)]
    assert merge_audits(body, [(a, clean()), (b, clean())], result).blocking_findings[
        0
    ].span == (0, len(body))
    assert (
        merge_audits(
            body, [(a, clean()), (b, clean())], parse_body_audit_response(None)
        ).status
        == "unverified"
    )


def test_enrichment_surfaces_are_present():
    values = {
        k: "dato-" + k
        for k in ("glossary", "sources", "uncertainty_note", "investigation")
    }
    block = build_body_audit_draft_block("prueba", enrichment=values)
    for key, value in values.items():
        assert f'### {key}\n"{value}"' in block


def test_bad_rows_keep_valid_findings_for_diagnosis_but_cannot_approve():
    good = {"claim": "a", "source_says": "b", "severity": "critical"}
    rows = [None, {}, dict(good, claim=["a"]), good, dict(good, source_says={"x": 1})]
    audit = parse_body_audit_response(
        {"overall_status": "issues_found", "material_findings": rows}
    )
    assert audit.status == "unverified"
    assert audit.issues == (
        "Hallazgo de auditoría con formato inválido",
        "Hallazgo sin 'claim' o 'source_says'",
        "Tipo inválido en hallazgo",
    )
    assert len(audit.findings) == 1 and audit.findings[0].field == "body"


def test_single_block_needs_no_cross_review_and_failure_reason_survives():
    from news_collector.editorial.body_claim_audit import BodyClaimAuditResult

    body = "x" * 18000
    (block,) = audit_blocks(body)
    assert merge_audits(body, [(block, clean())], None).status == "clean"
    assert merge_audits(body, [], None).issues == (
        "Cobertura incompleta o de otra revisión",
    )
    invalid = BodyClaimAuditResult("skipped")
    assert merge_audits(body, [(block, invalid)], None).issues == (
        "Bloque sin verificar",
    )
    invalid = BodyClaimAuditResult("clean", issues=("fallo",))
    assert merge_audits(body, [(block, invalid)], None).issues == ("fallo",)


def test_malformed_review_distinguishes_transport_and_missing_details():
    assert parse_body_audit_response(None).issues == (
        "Respuesta de auditoría del cuerpo no es un objeto JSON",
    )
    assert parse_body_audit_response({}).issues == (
        "Respuesta de auditoría sin 'overall_status' o 'material_findings' válidos",
    )
    assert parse_body_audit_response(
        {"overall_status": "issues_found", "material_findings": []}
    ).issues == ("La auditoría indicó 'issues_found' sin hallazgos detallados",)
    assert (
        parse_body_audit_response(
            '{\n"overall_status":"clean",\n"material_findings":[]}'
        )
        == clean()
    )


def test_range_in_trace_and_preserved_first_reason_at_equal_severity():
    body = "Texto."
    (block,) = audit_blocks(body)
    rows = [
        {"claim": "dato", "source_says": reason, "severity": level}
        for reason, level in [
            ("a", "minor"),
            ("b", "major"),
            ("c", "critical"),
            ("d", "critical"),
        ]
    ]
    audit = parse_body_audit_response(
        {"overall_status": "issues_found", "material_findings": rows}
    )
    (finding,) = merge_audits(body, [(block, audit)], None).as_dict()["findings"]
    assert (finding["range"], finding["severity"], finding["source_says"]) == (
        "(0, 6)",
        "critical",
        "c",
    )


def test_final_panel_and_non_ascii_reference_dates_survive_rendering():
    from datetime import date

    fields = {
        "final_panel": ["Año"],
        "sources": [{"date": date(2026, 1, 1)}],
        "known_points": [None, ""],
    }
    block = build_body_audit_draft_block("", enrichment=fields)
    assert '### final_panel\n["Año"]' in block
    assert "2026-01-01" in block and "Lo que muestra" not in block
    assert block.endswith("### Cuerpo del artículo\n")
    with pytest.raises(
        ValueError, match="^El cuerpo excede la capacidad de auditoría$"
    ):
        build_body_audit_draft_block("a" * 20001)
