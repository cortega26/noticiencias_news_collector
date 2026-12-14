"""Unit tests for Wave 3 SOLID extracted modules (auth, run state, image autogen)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

from news_collector.logic.workflows import image_autogen
from news_collector.logic.workflows.image_autogen import GeminiImagenTool
from news_collector.logic.workflows.refinery_run_state import (
    _PublicationRun,
    _resolve_article_identity,
    _validation_error_fields,
)
from news_collector.serving.auth import (
    _access_status,
    _webhook_payload_too_large,
    verify_bearer_token,
)


def test_refinery_run_state_helpers_and_publication_run():
    assert _resolve_article_identity({"id": 7, "title": "Coral"}) == "7"
    assert _resolve_article_identity({"title": "Fallback Title"}) == "Fallback Title"

    assert _validation_error_fields(ValueError("bad")) == "ValueError"

    class _FakeValidationError(Exception):
        def errors(self):
            return [{"loc": ("sources", 0, "url")}, {"loc": ("title",)}]

    assert _validation_error_fields(_FakeValidationError()) == "sources.0.url, title"

    class _BrokenErrors(Exception):
        def errors(self):
            raise RuntimeError("boom")

    assert _validation_error_fields(_BrokenErrors()) == "_BrokenErrors"

    engine = MagicMock()
    engine.config = SimpleNamespace(
        github=SimpleNamespace(target_repo_url="https://github.com/org/repo")
    )
    run = _PublicationRun(engine, "42")
    run.final_slug = "coral-slug"
    run.record_stage("edit", True, notes="ok", omitted=None)
    assert len(run.stages) == 1
    assert run.stages[0].details == {"notes": "ok"}
    assert engine._last_publication_stages == run.stages
    engine._notify_stage.assert_called_once_with("42", "edit", True)

    run.persist_attempt(success=True)
    engine._persist_publication_attempt_summary.assert_called_once()


def test_serving_auth_helpers_and_warn_once(monkeypatch):
    exc = _webhook_payload_too_large(300, 100)
    assert exc.status_code == 413
    assert "300" in exc.detail

    assert _access_status((True, "GET", "200")) == 200
    assert _access_status(("x", 404)) == 404
    assert _access_status(("x", "not-a-code")) is None

    monkeypatch.delenv("WAVE3_TEST_KEY", raising=False)
    dev_runtime = lambda: SimpleNamespace(environment="development")  # noqa: E731
    verify_bearer_token(
        authorization=None,
        env_var="WAVE3_TEST_KEY",
        subject="test",
        invalid_detail="bad",
        unconfigured_detail="unconfigured",
        allow_dev_fail_open=True,
        warn_once=True,
        runtime_config_getter=dev_runtime,
    )
    # Second call takes the already-warned branch.
    verify_bearer_token(
        authorization=None,
        env_var="WAVE3_TEST_KEY",
        subject="test",
        invalid_detail="bad",
        unconfigured_detail="unconfigured",
        allow_dev_fail_open=True,
        warn_once=True,
        runtime_config_getter=dev_runtime,
    )


def test_gemini_imagen_tool_error_branches(tmp_path: Path, monkeypatch):
    tool = GeminiImagenTool(api_key="test-key", model="gemini-3.1-flash-image")

    def raise_timeout(*a, **k):
        raise requests.Timeout("slow")

    monkeypatch.setattr(image_autogen.requests, "post", raise_timeout)
    with pytest.raises(RuntimeError, match="timed out"):
        tool.generate("prompt", [], tmp_path)

    def raise_conn(*a, **k):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(image_autogen.requests, "post", raise_conn)
    with pytest.raises(RuntimeError, match="network error"):
        tool.generate("prompt", [], tmp_path)

    class _ServerError:
        status_code = 500
        text = "internal failure"

    monkeypatch.setattr(image_autogen.requests, "post", lambda *a, **k: _ServerError())
    with pytest.raises(RuntimeError, match="HTTP 500"):
        tool.generate("prompt", [], tmp_path)

    class _BadB64:
        status_code = 200
        text = "ok"

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": "%%%bad%%%",
                                    }
                                }
                            ]
                        }
                    }
                ]
            }

    monkeypatch.setattr(image_autogen.requests, "post", lambda *a, **k: _BadB64())
    with pytest.raises(RuntimeError, match="invalid base64"):
        tool.generate("prompt", [], tmp_path)
