"""Plan 265 / Plan 209: RefineryEngine fact-check attestation, observability,
checkpoint fingerprinting, and source_integrity calibration tests."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from news_collector.contracts.editorial_draft import EditorialDraft
from news_collector.editorial.draft_identity import editorial_fingerprint
from news_collector.editorial.fact_check_policy import (
    FACT_CHECK_UNVERIFIED_ERROR_CODE,
    build_fact_check_attestation,
)
from news_collector.editorial.source_integrity import downgrade_unattributed_certainty
from news_collector.infrastructure.llm.factory import FallbackProvider
from news_collector.logic.workflows.publication_identity import PublicationIdentity
from news_collector.logic.workflows.refinery_engine import (
    RefineryEngine,
    _PublicationRun,
)


def _minimal_engine(tmp_path: Path) -> RefineryEngine:
    engine = object.__new__(RefineryEngine)
    engine.db = MagicMock()
    engine.policy = SimpleNamespace(
        mode="standard",
        critic_threshold=70,
        auditor_threshold=8.0,
        require_caveats=False,
        policy_sha256="abc",
    )
    engine.auditor = SimpleNamespace(blocking=False, get_cached_score=lambda _: None)
    engine.identity_resolver = MagicMock()
    engine.publication_attempts_dir = tmp_path / "attempts"
    engine.publication_attempts_dir.mkdir(parents=True, exist_ok=True)
    engine.enforcement_log_path = tmp_path / "enforcement.jsonl"
    engine._last_blocked_error = None
    engine._last_publication_stages = None
    engine._prepared_draft = None
    engine.stage_listener = None
    engine.config = {}
    engine.editor = SimpleNamespace(
        min_content_length=500,
        max_headline_retries=2,
        model="gemini-4-hydrogen",
        editor_model="gemini-4-hydrogen",
        translator_model="gemini-4-hydrogen",
        headlines_model="gemini-3.8-flash",
        enrichment_model="gemini-3.8-flash",
        fact_check_model="qwen3.6:35b",
        fact_check_provider=FallbackProvider(
            [
                SimpleNamespace(name="groq", model="openai/gpt-oss-120b"),
                SimpleNamespace(name="gemini", model="gemini-4-neon"),
            ],
            purpose="fact_check",
        ),
        prompts={},
        last_critic_verdict=None,
        last_source_support_verdict=None,
        last_fact_check_attestation=None,
        last_quote_check={},
        last_review_notes="",
    )
    return engine


def _sample_v2_frontmatter() -> dict:
    return {
        "title": "Titular de prueba verificado",
        "schema_version": 2,
        "date": date(2026, 12, 16),
        "author": "Noticiencias AI",
        "categories": ["Ciencia"],
        "tags": ["ciencia"],
        "excerpt": "Entradilla de prueba suficientemente larga para contrato.",
        "summary_points": ["Punto clave uno.", "Punto clave dos."],
        "glossary": [{"term": "Prueba", "definition": "Definición clara."}],
        "fact_check": [{"label": "El ensayo usó 40 ratones", "status": "confirmed"}],
        "why_it_matters": ["Aporta evidencia preclínica."],
        "confidence": "Moderada — estudio en animales.",
        "sources": [
            {
                "title": "Estudio primario",
                "url": "https://doi.org/10.1038/example",
                "role": "primary",
                "doi": "10.1038/example",
            }
        ],
    }


def test_resumed_draft_without_attestation_blocks_fail_closed_and_is_not_rejected(
    tmp_path: Path,
) -> None:
    engine = _minimal_engine(tmp_path)
    draft = EditorialDraft(
        article_id="901",
        content="Cuerpo verificado sin atestación.",
        frontmatter=_sample_v2_frontmatter(),
        fact_check_attestation=None,
    )
    engine._prepared_draft = draft
    run = _PublicationRun(engine, "901")
    identity = PublicationIdentity(
        final_slug="2026-12-16-prueba",
        canonical_date="2026-12-16",
        output_filename="2026-12-16-prueba.md",
        is_new=False,
    )
    allowed = engine._enforce_publication_gates(
        "901",
        draft.preview_markdown,
        identity,
        run,
        article={"id": "901", "content": "x" * 2000},
    )
    assert allowed is False
    assert engine._last_blocked_error is not None
    assert engine._last_blocked_error["error_code"] == FACT_CHECK_UNVERIFIED_ERROR_CODE
    assert any(s.name == "fact_check" and not s.success for s in run.stages)
    # Retryable unverified failure must never permanently reject the article.
    engine.db.reject_article_editorially.assert_not_called()


def test_record_fact_check_and_quote_stages_emits_structured_metrics(
    tmp_path: Path,
) -> None:
    engine = _minimal_engine(tmp_path)
    fm = _sample_v2_frontmatter()
    body = "Cuerpo completo sobre 40 ratones."
    att = build_fact_check_attestation(
        verification_status="reviewed",
        claims=fm["fact_check"],
        claims_checked=1,
        body_text=body,
        source_text="40 mice were tested.",
        body_audit_status="clean",
        body_findings_count=0,
        provider="gemini",
        model="gemini-4-neon",
        independent_from_drafter=True,
    ).as_dict()
    engine._prepared_draft = EditorialDraft(
        article_id="902",
        content=body,
        frontmatter=fm,
        fact_check_attestation=att,
    )
    engine.editor.last_source_support_verdict = {
        "verification_status": "reviewed",
        "corrections": {"decision": "corrected", "attempts": [{"attempt": 1}]},
    }
    engine.editor.last_quote_check = {
        "checked": 2,
        "repaired": True,
        "removed": ["Cita inventada"],
        "remaining": [],
    }
    run = _PublicationRun(engine, "902")
    engine._record_fact_check_and_quote_stages(run)

    by_name = {stage.name: stage for stage in run.stages}
    assert by_name["fact_check"].success is True
    assert by_name["fact_check"].details["provider"] == "gemini"
    assert by_name["fact_check"].details["model"] == "gemini-4-neon"
    assert by_name["fact_check"].details["corrected"] is True
    assert by_name["fact_check"].details["correction_attempts"] == 1
    assert by_name["quote_fidelity"].success is True
    assert by_name["quote_fidelity"].details["checked"] == 2
    assert by_name["quote_fidelity"].details["removed_count"] == 1


def test_draft_settings_fingerprint_changes_when_fact_check_chain_changes(
    tmp_path: Path,
) -> None:
    engine = _minimal_engine(tmp_path)
    article = {"id": "903", "title": "T", "content": "C" * 100}
    fp1 = editorial_fingerprint(article, engine._draft_settings())
    engine.editor.fact_check_provider = FallbackProvider(
        [
            SimpleNamespace(name="opencode_go", model="kimi-k3"),
            SimpleNamespace(name="gemini", model="gemini-4-neon"),
        ],
        purpose="fact_check",
    )
    fp2 = editorial_fingerprint(article, engine._draft_settings())
    assert fp1 != fp2


def test_downgrade_unattributed_certainty_respects_scoped_and_attributed_claims() -> (
    None
):
    claims = [
        {
            "label": "Primera prueba en ratones que redujo el marcador en laboratorio",
            "status": "confirmed",
        },
        {
            "label": "Según los autores, el mecanismo explica el fenómeno observado",
            "status": "confirmed",
        },
        {
            "label": "El compuesto cura la enfermedad de forma definitiva",
            "status": "confirmed",
        },
    ]
    result, downgraded = downgrade_unattributed_certainty(
        claims, requires_uncertainty_note=True
    )
    assert result[0]["status"] == "confirmed"
    assert result[1]["status"] == "confirmed"
    assert result[2]["status"] == "uncertain"
    assert downgraded == ["El compuesto cura la enfermedad de forma definitiva"]


def _reviewed_draft(source_text: str) -> EditorialDraft:
    fm = _sample_v2_frontmatter()
    body = "Se observaron 40 ratones."
    attestation = build_fact_check_attestation(
        verification_status="reviewed",
        claims=fm["fact_check"],
        claims_checked=1,
        body_text=body,
        source_text=source_text,
        body_audit_status="clean",
    )
    return EditorialDraft(
        article_id="901",
        content=body,
        frontmatter=fm,
        fact_check_attestation=attestation.as_dict(),
    ).bind_final_review(body_audit_status="clean", source_text=source_text)


def test_resealing_changed_work_does_not_restore_final_review() -> None:
    original = _reviewed_draft("40 mice")
    stored = EditorialDraft.model_validate_json(original.model_dump_json())
    assert stored.matches_final_review("40 mice")
    assert not stored.matches_final_review("41 mice")
    assert not stored.matches_final_review("")
    for field in ("metadata", "body", "policy", "audit", "legacy"):
        changed = stored.model_dump(exclude={"seal"})
        if field == "metadata":
            changed["frontmatter"]["summary_points"][0] = "Se observaron 400 ratones."
        elif field == "body":
            changed["content"] += " Y otros 400."
        elif field == "policy":
            changed["fact_check_attestation"]["review_policy"] = "old"
        elif field == "audit":
            changed["fact_check_attestation"]["body_audit_status"] = "skipped"
        else:
            del changed["fact_check_attestation"]["metadata_sha256"]
        assert not EditorialDraft.model_validate(changed).matches_final_review(
            "40 mice"
        )


def test_checkpoint_gate_checks_full_evidence_and_rejects_stale_review(
    tmp_path: Path,
) -> None:
    from news_collector.editorial.primary_sources import with_primary_evidence

    engine = _minimal_engine(tmp_path)
    primary = [{"url": "https://example.org/results", "text": "Study results. " * 100}]
    article = {
        "id": "901",
        "content": "",
        "summary": "<p>40 mice</p>",
        "primary_evidence": primary,
    }
    evidence = with_primary_evidence("40 mice", primary)
    engine._prepared_draft = _reviewed_draft(evidence)
    run = _PublicationRun(engine, "901")
    assert engine._enforce_fact_check_attestation_gate("901", run, article)
    primary[0]["text"] += " Changed conclusion."
    assert not engine._enforce_fact_check_attestation_gate("901", run, article)
    assert engine._last_blocked_error["error_code"] == FACT_CHECK_UNVERIFIED_ERROR_CODE
    engine.db.reject_article_editorially.assert_not_called()


def test_manual_override_is_explicit_and_needs_full_body_review() -> None:
    import pytest

    from news_collector.editorial.fact_check_policy import (
        build_manual_override_attestation,
    )

    draft = _reviewed_draft("40 mice")
    manual = build_manual_override_attestation(
        claims=draft.frontmatter["fact_check"],
        body_text=draft.content,
        source_text="40 mice",
    )
    pending = EditorialDraft.model_validate(
        {
            **draft.model_dump(exclude={"seal"}),
            "fact_check_attestation": manual.as_dict(),
        }
    )
    assert not pending.matches_final_review("40 mice")
    with pytest.raises(ValueError, match="audit"):
        pending.bind_final_review(body_audit_status="skipped")
    with pytest.raises(ValueError, match="stale"):
        pending.bind_final_review(body_audit_status="clean", source_text="41 mice")
    bound = pending.bind_final_review(
        body_audit_status="issues_found", body_findings_count=1, source_text="40 mice"
    )
    assert bound.fact_check_attestation["body_findings_count"] == 1
    assert bound.matches_final_review("40 mice")
    assert bound.fact_check_attestation["status"] == "manual_override"
