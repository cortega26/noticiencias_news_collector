"""Plan 239: a publication failure names its cause instead of a generic message.

Runs 222-241 reported "validación de frontend u otra etapa" with no error code
while the real cause was a contract-guard rejection.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from news_collector.contracts.publication_validation import (
    PublicationAttemptStageResult,
)
from news_collector.logic.workflows.publication_pipeline import (
    validate_collector_payload,
)
from news_collector.logic.workflows.refinery_engine import RefineryEngine


def _engine(tmp_path):
    config = SimpleNamespace(
        app=SimpleNamespace(
            policy_integrity_mode="disabled", editorial_mode="standard"
        ),
        paths=SimpleNamespace(data_dir=tmp_path / "data"),
        github=SimpleNamespace(target_repo_url="https://github.com/org/repo"),
    )
    engine = RefineryEngine(
        MagicMock(),
        MagicMock(),
        MagicMock(),
        config,
        contract_validator=validate_collector_payload,
    )
    engine.publication_attempts_dir = tmp_path / "attempts"
    engine.publication_attempts_dir.mkdir()
    return engine


def test_contract_rejection_has_its_own_code_and_field_names(tmp_path):
    engine = _engine(tmp_path)
    article = {
        "id": "7847",
        "url": "https://example.org/a",
        "title": "A sufficiently long title",
        "summary": "Summary",
        "source_id": "test",
        "source_name": "Test",
        "category": "salud",
        "published_date": "2026-11-18T12:00:00+00:00",
        "unexpected_key": True,
    }

    summary = engine.process_articles([article], MagicMock(), tmp_path)

    [error] = summary["errors"]
    assert error["error_code"] == "contract_validation_failed"
    assert "unexpected_key" in error["message"]
    assert "otra etapa" not in error["message"]


def test_unattributed_false_names_the_failed_stage(tmp_path):
    engine = _engine(tmp_path)

    def fail_at_frontend(*_args):
        engine._last_publication_stages = [
            PublicationAttemptStageResult(name="identity_resolved", success=True),
            PublicationAttemptStageResult(
                name="frontend_publication_validation",
                success=False,
                details={"error": "astro check failed"},
            ),
        ]
        return False

    engine.process_single_article = fail_at_frontend

    [error] = engine.process_articles([{"id": "1"}], MagicMock(), tmp_path)["errors"]

    assert error["error_code"] == "publication_stage_failed"
    assert error["failed_stage"] == "frontend_publication_validation"
    assert "astro check failed" in error["message"]


def test_unattributed_false_without_stages_keeps_an_explicit_code(tmp_path):
    engine = _engine(tmp_path)
    engine.process_single_article = MagicMock(return_value=False)

    [error] = engine.process_articles([{"id": "1"}], MagicMock(), tmp_path)["errors"]

    assert error["error_code"] == "publication_stage_unknown"
    assert "Publication pipeline failed" in error["error"]
