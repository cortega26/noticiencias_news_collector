"""Regression tests for Plan 263 Wave 0 security, correctness & reliability fixes."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from fastapi.testclient import TestClient
from noticiencias.config_schema import Config

from news_collector.infrastructure.llm import gemini_provider as gp
from news_collector.infrastructure.llm import health
from news_collector.infrastructure.llm.factory import FallbackProvider
from news_collector.infrastructure.llm.gemini_provider import GeminiProvider
from news_collector.infrastructure.llm.rate_limiter import (
    CircuitBreaker,
    CircuitState,
    LLMRateLimiter,
)
from news_collector.logic.workflows import publication_pipeline as pp
from news_collector.logic.workflows.refinery_engine import RefineryEngine
from news_collector.scoring.basic_scorer import BasicScorer
from news_collector.serving import api as serving_api
from news_collector.storage.database import DatabaseManager


def test_static_file_cache_replaces_entry_instead_of_leaking(tmp_path):
    serving_api._STATIC_FILE_CACHE.clear()
    target = tmp_path / "sample.txt"
    target.write_text("v1", encoding="utf-8")
    first = serving_api._cached_file_value(target, lambda: target.read_text("utf-8"))
    assert first == "v1"
    assert len(serving_api._STATIC_FILE_CACHE) == 1

    target.write_text("version-two", encoding="utf-8")
    second = serving_api._cached_file_value(target, lambda: target.read_text("utf-8"))
    assert second == "version-two"
    assert len(serving_api._STATIC_FILE_CACHE) == 1


def test_prompts_path_anchored_to_project_root_independent_of_cwd(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    resolved = serving_api._prompts_path()
    assert resolved.is_absolute()
    assert resolved.name == "prompts.yaml"
    assert resolved.parent.name == "config"
    assert tmp_path not in resolved.parents


def test_serving_app_emits_security_headers(tmp_path):
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "headers.db"})
    try:
        app = serving_api.create_app(database_manager=db)
        client = TestClient(app)
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "DENY"
    finally:
        db.close()


def test_composite_health_checker_survives_nvidia_failure_when_gemini_healthy():
    cfg = Config()
    cfg.gemini.api_key = "g-key"
    cfg.nvidia.api_key = "n-key"
    checker = health.resolve_health_checker(cfg)
    assert isinstance(checker, health.CompositeHealthChecker)

    with (
        patch(
            "news_collector.infrastructure.llm.gemini_provider.GeminiProvider"
        ) as g_cls,
        patch(
            "news_collector.infrastructure.llm.nvidia_provider.NvidiaProvider"
        ) as n_cls,
    ):
        g_cls.return_value.check_health.return_value = (True, "ok")
        n_cls.return_value.check_health.return_value = (False, "http_503")
        res = checker.check(cfg, MagicMock())
        assert res.healthy is True
        assert res.disable_llm is False


def test_fallback_provider_check_health_succeeds_if_secondary_healthy():
    p1 = MagicMock()
    p1.check_health.return_value = (False, "timeout")
    p2 = MagicMock()
    p2.check_health.return_value = (True, "ok")
    fb = FallbackProvider([p1, p2])
    ok, reason = fb.check_health(timeout_seconds=1.0)
    assert ok is True
    assert reason == "ok"


def test_circuit_breaker_honors_retry_after_cooldown(monkeypatch):
    now = {"t": 1000.0}
    monkeypatch.setattr(
        "news_collector.infrastructure.llm.rate_limiter.time.monotonic",
        lambda: now["t"],
    )
    breaker = CircuitBreaker(threshold=1, cooldown=60.0)
    breaker.record_rate_limit(retry_after=120.0)
    assert breaker.state == CircuitState.OPEN

    now["t"] = 1070.0  # Past default 60s, but inside 120s retry_after
    assert breaker.state == CircuitState.OPEN

    now["t"] = 1121.0  # Past 120s retry_after
    assert breaker.state == CircuitState.HALF_OPEN


def test_gemini_uses_header_auth_and_fast_fails_on_400(monkeypatch):
    seen: list[dict] = []

    class _BadResp(requests.Response):
        def __init__(self):
            super().__init__()
            self.status_code = 400

        def raise_for_status(self):
            raise requests.HTTPError("400 Bad Request", response=self)

    def _fake_post(url, headers=None, **kwargs):
        seen.append({"url": url, "headers": headers})
        return _BadResp()

    monkeypatch.setattr(gp.requests, "post", _fake_post)
    monkeypatch.setattr(gp.time, "sleep", lambda _s: None)
    monkeypatch.setattr("news_collector.config.settings.LLM_SYSTEM_AVAILABLE", True)
    LLMRateLimiter._instance = None

    provider = GeminiProvider(api_key="secret-test-key", max_retries=3)
    with pytest.raises(requests.HTTPError):
        provider.generate_sync("hello", system="be brief")

    assert len(seen) == 1  # Non-retryable 400 failed fast without retry loop
    assert "?key=" not in seen[0]["url"]
    assert seen[0]["headers"] == {"x-goog-api-key": "secret-test-key"}


def test_ambiguous_source_names_exclude_three_way_collision(tmp_path, monkeypatch):
    export_file = tmp_path / "export.json"
    export_file.write_text(
        '{"schema_version": 2, "articles": [{"id": "1", "title": "T", "url": "https://ex.org/1", "source_name": "Shared Name"}]}',
        encoding="utf-8",
    )
    three_way = {
        "src_a": {"name": "Shared Name"},
        "src_b": {"name": "shared name"},
        "src_c": {"name": "SHARED NAME"},
    }
    monkeypatch.setattr("news_collector.config.sources.ALL_SOURCES", three_way)
    articles = pp._load_export_articles(export_file, MagicMock(), None)
    # 3-way collision stays excluded as ambiguous, so article is rejected instead of attributed to src_c
    assert articles == []


def test_refinery_advisory_stages_fail_open_on_checker_error(monkeypatch):
    engine = RefineryEngine.__new__(RefineryEngine)
    engine.editor = SimpleNamespace(last_review_notes="")
    engine._prepared_draft = None

    recorded: list[tuple[str, bool, dict]] = []
    run = SimpleNamespace(
        record_stage=lambda name, ok, **kw: recorded.append((name, ok, kw))
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.refinery_engine.check_grounding",
        lambda *_a, **_k: SimpleNamespace(
            status="clean",
            findings=[],
            stage_details=lambda: {"status": "clean"},
            format_notes=lambda: "",
        ),
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.refinery_engine.analyze_body_readability",
        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("boom-readability")),
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.refinery_engine.check_voice_tics",
        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("boom-tics")),
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.refinery_engine.find_guarantee_language",
        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("boom-guarantees")),
    )

    content, _notes = engine._record_advisory_stages(
        {"id": 1, "content": "src"}, "body text", run
    )
    assert content == "body text"
    stage_map = {name: (ok, kw) for name, ok, kw in recorded}
    assert stage_map["readability"] == (True, {"skipped_reason": "checker_error"})
    assert stage_map["voice_tics"] == (True, {"skipped_reason": "checker_error"})
    assert stage_map["health_guarantees"] == (True, {"skipped_reason": "checker_error"})


def test_basic_scorer_fallback_uses_valid_component_key_and_does_not_mutate_input():
    scorer = BasicScorer()
    bad_article = SimpleNamespace(id=99, title=None)  # triggers error path
    fallback = scorer.score_article(bad_article)
    assert fallback["components"]["engagement_potential"] == 0.0
    assert fallback["components"]["source_credibility"] == 0.0

    payload = {
        "article": {
            "id": 1,
            "title": "New discovery in astronomy",
            "content": "Detailed scientific findings about exoplanets and atmospheres.",
            "summary": "Summary",
            "url": "https://example.org/astro",
            "source_id": "nasa",
            "published_date": "2026-12-01T10:00:00Z",
            "collected_date": "2026-12-01T12:00:00Z",
        }
    }
    asyncio.run(scorer.score_article_async(payload))
    assert isinstance(payload["article"]["published_date"], str)
    assert isinstance(payload["article"]["collected_date"], str)


def test_reject_article_editorially_records_editorial_decision(tmp_path):
    db = DatabaseManager({"type": "sqlite", "path": tmp_path / "reject.db"})
    try:
        saved = db.save_article(
            {
                "title": "Test Study on Quantum Sensors",
                "url": "https://example.org/study",
                "source_id": "src1",
                "source_name": "Example Science",
                "category": "physics",
                "summary": "Researchers evaluated a new quantum sensor prototype in controlled lab conditions.",
                "content": (
                    "Researchers evaluated a new quantum sensor prototype in controlled "
                    "laboratory conditions across 24 independent trials, measuring noise "
                    "floors and calibration drift over six weeks of continuous operation."
                ),
                "published_date": datetime.now(timezone.utc),
            }
        )
        assert saved is not None
        ok = db.reject_article_editorially(
            saved.id, error_code="editorial_fact_check_disputed", reason="Unsupported"
        )
        assert ok is True
        decisions = db.lifecycle.get_editorial_decisions_for_article(saved.id)
        assert len(decisions) == 1
        assert decisions[0].decision_type == "critic"
        assert decisions[0].outcome == "reject"
        assert decisions[0].details == {"error_code": "editorial_fact_check_disputed"}
    finally:
        db.close()
