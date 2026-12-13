"""Plan 260: RefineryEngine wiring for source-substance and article-substance gates."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from news_collector.editorial import substance_gate
from news_collector.logic.workflows import refinery_engine
from news_collector.logic.workflows.refinery_engine import (
    RefineryEngine,
    _PublicationRun,
)


def _make_engine() -> RefineryEngine:
    engine = object.__new__(RefineryEngine)
    engine.db = MagicMock()
    engine.config = MagicMock()
    engine._last_publication_stages = None
    engine._last_blocked_error = None
    engine._notify_stage = MagicMock()
    engine._persist_publication_attempt_summary = MagicMock()
    return engine


def test_pre_editor_source_substance_hold_blocks_thin_biorxiv_abstract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        refinery_engine,
        "evaluate_source_substance",
        substance_gate.evaluate_source_substance,
    )
    engine = _make_engine()
    run = _PublicationRun(engine, "9578")
    article = {
        "id": 9578,
        "title": "Axolotl regeneration",
        "content_mode": "summary_only",
        "content": "Abstract of 200 words only. " * 20,
        "primary_evidence": [],
    }
    held = engine._hold_thin_source_before_editor(article, run)
    assert held is True
    assert engine._last_blocked_error is not None
    assert (
        engine._last_blocked_error["error_code"]
        == substance_gate.SOURCE_SUBSTANCE_ERROR_CODE
    )
    assert run.stages[-1].name == "source_substance"
    assert run.stages[-1].success is False
    engine.db.reject_article_editorially.assert_called_once()


def test_post_editor_article_substance_gate_blocks_amputated_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        refinery_engine,
        "evaluate_article_substance",
        substance_gate.evaluate_article_substance,
    )
    engine = _make_engine()
    run = _PublicationRun(engine, "10001")
    amputated = (
        "---\ntitle: Ratones\n---\n\n"
        + ("Oración científica completa sobre el experimento. " * 80)
        + "\n\n## Qué queda fuera del alcance\n\n"
        + "Conviene mantener la cautela.\n"
    )
    ok = engine._enforce_article_substance({"id": 10001}, amputated, run)
    assert ok is False
    assert engine._last_blocked_error is not None
    assert (
        engine._last_blocked_error["error_code"]
        == substance_gate.ARTICLE_SUBSTANCE_ERROR_CODE
    )
    assert run.stages[-1].name == "article_substance"
    assert run.stages[-1].success is False


def test_post_editor_article_substance_gate_fails_closed_on_checker_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(_md: str) -> object:
        raise RuntimeError("checker bug")

    monkeypatch.setattr(refinery_engine, "evaluate_article_substance", boom)
    engine = _make_engine()
    run = _PublicationRun(engine, "10002")
    ok = engine._enforce_article_substance({"id": 10002}, "texto", run)
    assert ok is False
    assert (
        engine._last_blocked_error["error_code"]
        == substance_gate.ARTICLE_SUBSTANCE_ERROR_CODE
    )
    assert run.stages[-1].details.get("reason") == "checker_error"
