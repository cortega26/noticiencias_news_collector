"""Tests for granular EditorAgent live progress reporting and Admin UI parity."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from news_collector.components.editorial.ai_editor import EditorAgent
from news_collector.components.editorial.editorial_critic_gate import CriticVerdict
from news_collector.components.editorial.editorial_stages import EditorProgressStep
from news_collector.contracts.admin import AdminRunProgress
from news_collector.logic.workflows.refinery_engine import RefineryEngine

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PUBLISH_PROGRESS_TS = _REPO_ROOT / "apps/admin/src/lib/publishProgress.ts"


def _valid_markdown_body() -> str:
    return (
        "## El hallazgo\n\n"
        "Investigadores presentaron un estudio en 40 ratones sobre una proteína vinculada "
        "a la respuesta inmune celular. El trabajo detalla metodología, controles y límites "
        "experimentales suficientes para sostener una cobertura rigurosa sin extrapolar a "
        "pacientes humanos ni afirmar aplicaciones clínicas inmediatas. Además, el informe "
        "compara los registros celulares frente a grupos de control para aislar el efecto "
        "observado durante las pruebas preclínicas de laboratorio.\n\n"
        "## Qué sigue pendiente\n\n"
        "El equipo indicó que todavía faltan ensayos independientes para confirmar si el "
        "mecanismo se reproduce fuera del modelo animal y bajo distintas condiciones, antes "
        "de considerar cualquier evaluación en personas.\n"
    )


def _configure_stub_agent(tmp_path: Path, *, fact_check_side_effect) -> EditorAgent:
    agent = EditorAgent("http://example", "model")
    agent.cache_dir = tmp_path / "editor-cache"
    agent.cache_dir.mkdir(parents=True, exist_ok=True)
    agent.min_content_length = 0
    agent.category_resolver._classifier = MagicMock(
        try_classify_article=MagicMock(return_value=None)
    )
    agent._translate_scientific = lambda content: "Texto traducido base"  # type: ignore[method-assign]
    agent._adapt_editorial = lambda *args, **kwargs: _valid_markdown_body()  # type: ignore[method-assign]
    agent._critic_editorial_pass = lambda *args, **kwargs: CriticVerdict(True)  # type: ignore[method-assign]
    agent._headline_critic_pass = lambda *args, **kwargs: (True, None)  # type: ignore[method-assign]
    agent._generate_headlines = lambda *args: {  # type: ignore[method-assign]
        "direct": "Estudio en ratones identifica una proteína clave",
        "question": "¿Qué muestra el nuevo estudio en ratones?",
        "benefit": "Un avance preclínico para entender la respuesta inmune",
        "excerpt": "Un análisis en 40 ratones detalla una proteína inmune y sus límites.",
        "tags": ["biología", "inmunología"],
    }
    agent._generate_enrichment_fields = MagicMock(
        return_value={
            "summary_points": [
                "Ensayo realizado en 40 ratones.",
                "Faltan estudios humanos.",
            ],
            "glossary": [
                {"term": "Proteína", "definition": "Molécula biológica esencial."}
            ],
            "fact_check": [
                {"label": "El estudio analizó 40 ratones", "status": "confirmed"}
            ],
            "why_it_matters": ["Abre una línea de investigación preclínica."],
            "confidence": "Media — estudio preclínico en animales.",
            "sources": [
                {
                    "title": "Estudio original",
                    "url": "https://example.com/article",
                    "publisher": "Journal",
                }
            ],
        }
    )  # type: ignore[method-assign]
    agent._send_fact_check_prompt = MagicMock(side_effect=fact_check_side_effect)  # type: ignore[method-assign]
    return agent


def _sample_article() -> dict[str, str]:
    return {
        "id": "progress-test-1",
        "title": "Mouse immune protein study",
        "summary": "Researchers analyzed 40 mice to examine an immune protein.",
        "content": (
            "Researchers analyzed 40 mice to examine an immune protein and "
            "explicitly noted human trials remain pending. " * 20
        ),
        "url": "https://example.com/article",
        "image_url": "https://example.com/image.webp",
        "image_alt": "Ilustración del estudio",
    }


def test_prepare_article_emits_granular_sub_stages_in_order(tmp_path: Path) -> None:
    def _clean_fc(prompt: str, *args, **kwargs):
        if "BORRADOR_NO_CONFIABLE" in prompt:
            return {"overall_status": "clean", "material_findings": []}
        return {"status": "confirmed"}

    agent = _configure_stub_agent(tmp_path, fact_check_side_effect=_clean_fc)
    observed: list[str] = []
    agent.progress_callback = observed.append

    with patch.object(agent, "_critic_pass", return_value=(True, None, True)):
        draft = agent.prepare_article(_sample_article(), override_date="2026-12-16")

    assert (
        draft.frontmatter["title"] == "Estudio en ratones identifica una proteína clave"
    )
    assert observed == [
        EditorProgressStep.TRANSLATION,
        EditorProgressStep.ADAPTATION,
        EditorProgressStep.TECHNICAL_CRITIC,
        EditorProgressStep.EDITORIAL_CRITIC,
        EditorProgressStep.HEADLINES,
        EditorProgressStep.ENRICHMENT,
        EditorProgressStep.EVIDENCE_REPAIR,
        EditorProgressStep.QUOTE_FIDELITY,
        EditorProgressStep.FACT_CHECK,
        EditorProgressStep.BODY_AUDIT,
    ]
    assert EditorProgressStep.FACT_CHECK_CORRECTION not in observed


def test_prepare_article_emits_correction_sub_stage_when_disputed(
    tmp_path: Path,
) -> None:
    verify_calls = {"n": 0}

    def _disputed_then_clean(prompt: str, *args, **kwargs):
        if "ARTICULO_NO_CONFIABLE" in prompt:
            return {"results": [{"id": "r1", "still_asserted": False}]}
        if "BORRADOR_NO_CONFIABLE" in prompt:
            return {"overall_status": "clean", "material_findings": []}
        if "Titular principal" in prompt or "TITULAR_NO_CONFIABLE" in prompt:
            return {"headline_affected": False, "reason": "Detalle en el cuerpo"}
        verify_calls["n"] += 1
        if verify_calls["n"] == 1:
            return {"status": "disputed", "reason": "Cifra mal citada"}
        return {"status": "confirmed"}

    agent = _configure_stub_agent(tmp_path, fact_check_side_effect=_disputed_then_clean)
    agent._correct_disputed_claims = MagicMock(return_value=_valid_markdown_body())  # type: ignore[method-assign]
    observed: list[str] = []
    agent.progress_callback = observed.append

    with patch.object(agent, "_critic_pass", return_value=(True, None, True)):
        agent.prepare_article(_sample_article(), override_date="2026-12-16")

    assert EditorProgressStep.FACT_CHECK_CORRECTION in observed
    fc_idx = observed.index(EditorProgressStep.FACT_CHECK)
    corr_idx = observed.index(EditorProgressStep.FACT_CHECK_CORRECTION)
    assert corr_idx > fc_idx
    assert observed.count(EditorProgressStep.ENRICHMENT) >= 2
    assert observed.count(EditorProgressStep.FACT_CHECK) >= 2


def test_failing_progress_callback_never_breaks_editing(tmp_path: Path) -> None:
    def _clean_fc(prompt: str, *args, **kwargs):
        if "BORRADOR_NO_CONFIABLE" in prompt:
            return {"overall_status": "clean", "material_findings": []}
        return {"status": "confirmed"}

    agent = _configure_stub_agent(tmp_path, fact_check_side_effect=_clean_fc)

    def _boom(_step: str) -> None:
        raise RuntimeError("progress sink down")

    agent.progress_callback = _boom
    with patch.object(agent, "_critic_pass", return_value=(True, None, True)):
        draft = agent.prepare_article(_sample_article(), override_date="2026-12-16")
    assert draft.content


def test_refinery_engine_wires_and_restores_editor_progress_callback() -> None:
    engine = object.__new__(RefineryEngine)
    engine.policy = MagicMock(critic_threshold=80.0, mode="standard")
    engine.checkpoint_repository = None
    engine.stage_listener = None
    events: list[AdminRunProgress] = []
    engine.progress_listener = events.append
    engine._record_advisory_stages = lambda article, content, run: (content, "")  # type: ignore[method-assign]

    prior_callback = MagicMock()
    editor = MagicMock()
    editor.progress_callback = prior_callback
    editor.last_critic_verdict = None

    def _fake_process(article, override_date=None, explicit_article_id=None):
        editor.progress_callback(EditorProgressStep.ENRICHMENT)
        editor.progress_callback(EditorProgressStep.FACT_CHECK)
        return "---\ntitle: ok\n---\n\nbody"

    editor.process_article.side_effect = _fake_process
    engine.editor = editor
    run = MagicMock()

    out = engine._refine_article({"id": "1"}, "1", "2026-12-16", run)

    assert out is not None
    assert [e.step_key for e in events] == [
        EditorProgressStep.ENRICHMENT,
        EditorProgressStep.FACT_CHECK,
    ]
    assert all(e.phase_key == "editor" and e.phase_index == 1 for e in events)
    assert all(e.step_status == "running" for e in events)
    assert editor.progress_callback is prior_callback


def test_refinery_engine_restores_editor_progress_callback_on_exception() -> None:
    engine = object.__new__(RefineryEngine)
    engine.policy = MagicMock(critic_threshold=80.0, mode="standard")
    engine.checkpoint_repository = None
    engine.stage_listener = None
    engine.progress_listener = MagicMock()

    prior_callback = MagicMock()
    editor = MagicMock()
    editor.progress_callback = prior_callback
    editor.process_article.side_effect = RuntimeError("unexpected")
    engine.editor = editor

    with pytest.raises(RuntimeError, match="unexpected"):
        engine._refine_article({"id": "1"}, "1", "2026-12-16", MagicMock())

    assert editor.progress_callback is prior_callback


def test_every_editor_progress_step_has_admin_ui_label() -> None:
    """Backend EditorProgressStep and Admin UI PUBLICATION_STEPS must stay in sync."""
    ts_source = _PUBLISH_PROGRESS_TS.read_text(encoding="utf-8")
    mapped_keys = set(
        re.findall(r"^\s*([a-z0-9_]+)\s*:\s*'[^']+'\s*,", ts_source, re.M)
    )
    missing = [
        step.value for step in EditorProgressStep if step.value not in mapped_keys
    ]
    assert missing == [], f"Missing Admin UI label(s) in publishProgress.ts: {missing}"
