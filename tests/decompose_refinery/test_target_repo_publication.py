"""
tests/decompose_refinery/test_target_repo_publication.py

Verifies TargetRepoPublicationWorkflow (plan 060 Phase 7b).

Import path after implementation:
    from news_collector.logic.workflows.target_repo_publication import (
        PublicationDeps,
        PublicationOutcome,
        PublicationRequest,
        TargetRepoPublicationWorkflow,
    )
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from news_collector.contracts.publication_validation import PublicationValidationSummary
from news_collector.logic.workflows.target_repo_publication import (
    PublicationDeps,
    PublicationRequest,
    TargetRepoPublicationWorkflow,
)
from news_collector.logic.workflows.target_repo_writer import PendingImageAsset

MODULE = "news_collector.logic.workflows.target_repo_publication"


class StageLog:
    """`record_stage` callback that records ordered calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bool, dict]] = []

    def __call__(self, name: str, success: bool, **details) -> None:
        self.calls.append((name, success, details))

    @property
    def names(self) -> list[str]:
        return [call[0] for call in self.calls]

    def get(self, name: str) -> list[tuple[str, bool, dict]]:
        return [call for call in self.calls if call[0] == name]


def _request(tmp_path: Path, **overrides) -> PublicationRequest:
    target_dir = tmp_path / "target"
    (target_dir / "src/content/posts").mkdir(parents=True)
    defaults = {
        "article": {"id": "42", "url": "https://example.com/a"},
        "article_id": "42",
        "numeric_id": 42,
        "output_filename": "2024-01-25-test.md",
        # Cites a primary source so the primary-source gate lets the post through.
        "refined_content": (
            "---\ntitle: T\nsources:\n"
            "  - title: 'Fuente primaria'\n    url: 'https://www.nasa.gov/x'\n"
            "---\nBody"
        ),
        "grounding_notes": "notes",
        "target_repo_obj": MagicMock(),
        "target_dir": target_dir,
        "attempts_dir": tmp_path / "attempts",
    }
    defaults.update(overrides)
    return PublicationRequest(**defaults)


def _deps(**overrides) -> PublicationDeps:
    git = MagicMock()
    git.create_branch.return_value = "content/update-2024-01-25-test"
    pr_orchestrator = MagicMock()
    pr_orchestrator.create_pr.return_value = SimpleNamespace(
        pr_url="https://github.com/org/repo/pull/1"
    )
    defaults = {
        "writer": MagicMock(),
        "git": git,
        "pr_orchestrator": pr_orchestrator,
        "db": MagicMock(),
    }
    defaults.update(overrides)
    return PublicationDeps(**defaults)


def _publish(request, deps, stages: StageLog, progress_listener=None):
    if deps.writer.write_article.side_effect is None:

        def write_article_fixture(**kwargs) -> None:
            post_path = Path(kwargs["posts_dir"]) / kwargs["output_filename"]
            if not post_path.exists():
                post_path.write_text(kwargs["content"], encoding="utf-8")

        deps.writer.write_article.side_effect = write_article_fixture
    return TargetRepoPublicationWorkflow().publish(
        request, deps, stages, progress_listener=progress_listener
    )


def _publication_attempt_id(deps) -> str:
    return deps.db.mark_article_publishing.call_args.kwargs["publication_attempt_id"]


# ---------------------------------------------------------------------------
# happy path / stage order
# ---------------------------------------------------------------------------


class TestHappyPath:
    def test_image_is_written_after_branch_creation_and_before_post(
        self, tmp_path: Path
    ):
        request = _request(
            tmp_path,
            pending_image_asset=PendingImageAsset(
                filename="hero.png", content=b"editorial-image"
            ),
        )
        events: list[str] = []
        deps = _deps()
        deps.git.create_branch.side_effect = lambda *args, **kwargs: (
            events.append("branch") or "content/update-2024-01-25-test"
        )
        deps.writer.write_image_asset.side_effect = lambda **kwargs: events.append(
            "image"
        )

        def write_article(**kwargs):
            events.append("post")
            post_path = Path(kwargs["posts_dir"]) / kwargs["output_filename"]
            post_path.write_text(kwargs["content"], encoding="utf-8")

        deps.writer.write_article.side_effect = write_article

        outcome = _publish(request, deps, StageLog())

        assert outcome.success is True
        assert events == ["branch", "image", "post"]
        deps.writer.write_image_asset.assert_called_once_with(
            target_dir=request.target_dir,
            asset=request.pending_image_asset,
        )

    def test_image_write_failure_releases_state_without_writing_post(
        self, tmp_path: Path
    ):
        request = _request(
            tmp_path,
            pending_image_asset=PendingImageAsset(
                filename="hero.png", content=b"editorial-image"
            ),
        )
        deps = _deps()
        deps.writer.write_image_asset.side_effect = OSError("disk full")
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.branch_name == "content/update-2024-01-25-test"
        assert stages.get("image_asset_written")[0][1] is False
        assert stages.get("image_asset_written")[0][2]["error"] == "disk full"
        deps.writer.write_article.assert_not_called()
        deps.git.commit_and_push.assert_not_called()
        deps.db.release_article_publishing.assert_called_once_with(
            42,
            reason="image_write_failed",
            failure_class=None,
            branch_name="content/update-2024-01-25-test",
            publication_attempt_id=_publication_attempt_id(deps),
        )

    def test_progress_listener_reports_active_target_repo_steps(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps()
        stages = StageLog()
        progress: list[tuple[str, str, str]] = []

        outcome = _publish(
            request,
            deps,
            stages,
            lambda phase, step, status: progress.append((phase, step, status)),
        )

        assert outcome.success is True
        assert progress == [
            ("pr", "publication_branch_creation", "running"),
            ("pr", "publication_branch_creation", "completed"),
            ("pr", "publication_post_write", "running"),
            ("pr", "publication_post_write", "completed"),
            ("validate", "frontend_publication_validation", "running"),
            ("validate", "frontend_publication_validation", "completed"),
            ("validate", "publication_content_fingerprint", "running"),
            ("validate", "publication_content_fingerprint", "completed"),
            ("pr", "commit_and_push", "running"),
            ("pr", "commit_and_push", "completed"),
            ("pr", "pull_request_creation", "running"),
            ("pr", "pull_request_creation", "completed"),
        ]

    def test_without_frontend_workspace_skips_validation(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps()
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is True
        assert outcome.branch_name == "content/update-2024-01-25-test"
        assert outcome.pr_url == "https://github.com/org/repo/pull/1"
        assert outcome.failure_class is None
        assert stages.names == [
            "branch_created",
            "file_written",
            "frontend_publication_validation",
            "publication_content_fingerprint",
            "commit_pushed",
            "pr_created",
        ]

        fingerprint_stage = stages.get("publication_content_fingerprint")[0]
        expected_sha256 = hashlib.sha256(
            request.refined_content.encode("utf-8")
        ).hexdigest()
        assert fingerprint_stage[1] is True
        assert fingerprint_stage[2]["content_sha256"] == expected_sha256
        create_pr_kwargs = deps.pr_orchestrator.create_pr.call_args.kwargs
        assert create_pr_kwargs["publication_attempt_id"] == _publication_attempt_id(
            deps
        )
        assert create_pr_kwargs["content_sha256"] == expected_sha256
        skipped = stages.get("frontend_publication_validation")[0][2]
        assert skipped["skipped"] is True
        assert skipped["reason"] == "frontend_workspace_not_detected"

        deps.writer.write_article.assert_called_once()
        deps.git.commit_and_push.assert_called_once()
        deps.pr_orchestrator.create_pr.assert_called_once()

    def test_commit_scopes_article_and_new_image_not_shared_sidecars(
        self, tmp_path: Path
    ):
        request = _request(
            tmp_path,
            pending_image_asset=PendingImageAsset(
                filename="hero.png", content=b"editorial-image"
            ),
        )
        deps = _deps()
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is True
        deps.git.commit_and_push.assert_called_once_with(
            request.target_repo_obj,
            "Update article: 2024-01-25-test.md",
            "content/update-2024-01-25-test",
            staging_paths=[
                "src/content/posts/2024-01-25-test.md",
                "src/assets/images/hero.png",
            ],
            restore_paths=(
                "src/content/posts/refinery_manifest.json",
                "data/image-derivatives-manifest.json",
                "data/hero-image-placeholder-allowlist.json",
                "data/metrics/pipeline-metrics.json",
            ),
        )

    def test_full_validation_success_records_summary_path(self, tmp_path: Path):
        request = _request(tmp_path)
        (request.target_dir / "package.json").write_text("{}", encoding="utf-8")
        deps = _deps()
        stages = StageLog()
        summary = PublicationValidationSummary(
            generated_at="2026-05-08T12:00:00Z",
            frontend_root=str(request.target_dir),
            post_path=str(request.target_dir / "src/content/posts/x.md"),
            manifest_path=str(request.target_dir / "src/content/posts/m.json"),
            success=True,
            checks=[],
        )

        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(
                f"{MODULE}.run_frontend_publication_validation", return_value=summary
            ),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is True
        assert outcome.validation_summary_path is not None
        assert outcome.validation_summary_path.endswith("42.frontend_validation.json")
        validation_stage = stages.get("frontend_publication_validation")[0]
        assert validation_stage[1] is True
        assert validation_stage[2]["summary_path"] == outcome.validation_summary_path


# ---------------------------------------------------------------------------
# failure paths
# ---------------------------------------------------------------------------


class TestFailurePaths:
    def test_missing_output_filename_fails_before_side_effects(self, tmp_path: Path):
        request = _request(tmp_path, output_filename=None)
        deps = _deps()
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.branch_name is None
        assert stages.names == ["output_filename"]
        deps.git.create_branch.assert_not_called()
        deps.writer.write_article.assert_not_called()

    def test_writer_value_error_records_failure_without_commit(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps()
        deps.writer.write_article.side_effect = ValueError("bad write")
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.branch_name == "content/update-2024-01-25-test"
        assert stages.names == [
            "branch_created",
            "file_written",
            "publishing_state_released",
        ]
        assert stages.get("file_written")[0][1] is False
        assert stages.get("file_written")[0][2]["error"] == "bad write"
        deps.git.commit_and_push.assert_not_called()
        deps.pr_orchestrator.create_pr.assert_not_called()
        deps.db.release_article_publishing.assert_called_once_with(
            42,
            reason="file_write_failed",
            failure_class=None,
            branch_name="content/update-2024-01-25-test",
            publication_attempt_id=_publication_attempt_id(deps),
        )

    def test_fast_frontmatter_failure_skips_full_validation(self, tmp_path: Path):
        request = _request(tmp_path)
        (request.target_dir / "package.json").write_text("{}", encoding="utf-8")
        deps = _deps()
        stages = StageLog()

        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(
                    False,
                    "taxonomy_contract_violation",
                    "sources[].date: null",
                ),
            ),
            patch(f"{MODULE}.run_frontend_publication_validation") as full,
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.failure_class == "taxonomy_contract_violation"
        assert outcome.validation_summary_path is not None
        full.assert_not_called()
        failed = stages.get("frontend_publication_validation")[0]
        assert failed[1] is False
        assert failed[2]["fast"] is True
        deps.git.commit_and_push.assert_not_called()

    def test_fast_frontmatter_failure_without_class_uses_taxonomy_fallback(
        self, tmp_path: Path
    ):
        request = _request(tmp_path)
        (request.target_dir / "package.json").write_text("{}", encoding="utf-8")
        deps = _deps()
        stages = StageLog()

        with patch(
            f"{MODULE}.validate_post_frontmatter_fast",
            return_value=(False, None, "unclassified"),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.failure_class == "taxonomy_contract_violation"

    def test_full_validation_failure_carries_failure_class(self, tmp_path: Path):
        request = _request(tmp_path)
        (request.target_dir / "package.json").write_text("{}", encoding="utf-8")
        deps = _deps()
        stages = StageLog()
        summary = PublicationValidationSummary(
            generated_at="2026-05-08T12:00:00Z",
            frontend_root=str(request.target_dir),
            post_path=str(request.target_dir / "src/content/posts/x.md"),
            manifest_path=str(request.target_dir / "src/content/posts/m.json"),
            success=False,
            overall_failure_class="frontend_build_failure",
            checks=[],
        )

        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(
                f"{MODULE}.run_frontend_publication_validation", return_value=summary
            ),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.failure_class == "frontend_build_failure"
        deps.git.commit_and_push.assert_not_called()
        deps.pr_orchestrator.create_pr.assert_not_called()

    def test_pr_none_records_failure(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps()
        deps.pr_orchestrator.create_pr.return_value = SimpleNamespace(pr_url=None)
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.pr_url is None
        assert stages.get("pr_created")[0][1] is False
        deps.git.commit_and_push.assert_called_once()

    def test_falsy_pr_url_is_preserved_for_persistence(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps()
        deps.pr_orchestrator.create_pr.return_value = SimpleNamespace(pr_url="")
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.pr_url == ""
        assert stages.get("pr_created")[0][1] is False


# ---------------------------------------------------------------------------
# self-healing: bounded content repair + publishing-state release
# ---------------------------------------------------------------------------

POST_WITH_BAD_TAG = """---
title: La gravedad
tags:
  - ads/cft
  - gravedad
---

Body
"""


def _summary(
    target_dir: Path, *, success: bool, failure_class=None
) -> PublicationValidationSummary:
    return PublicationValidationSummary(
        generated_at="2026-05-08T12:00:00Z",
        frontend_root=str(target_dir),
        post_path=str(target_dir / "src/content/posts/x.md"),
        manifest_path=str(target_dir / "src/content/posts/m.json"),
        success=success,
        overall_failure_class=failure_class,
        checks=[],
    )


def _write_post_file(request: PublicationRequest) -> Path:
    post_path = request.target_dir / "src/content/posts" / request.output_filename
    post_path.write_text(POST_WITH_BAD_TAG, encoding="utf-8")
    return post_path


class TestSelfHealingRepair:
    def _prepared_request(self, tmp_path: Path) -> PublicationRequest:
        request = _request(tmp_path)
        (request.target_dir / "package.json").write_text("{}", encoding="utf-8")
        return request

    def test_full_validation_failure_is_repaired_and_publishes(self, tmp_path: Path):
        request = self._prepared_request(tmp_path)
        post_path = _write_post_file(request)
        deps = _deps()
        stages = StageLog()
        summaries = [
            _summary(
                request.target_dir,
                success=False,
                failure_class="taxonomy_contract_violation",
            ),
            _summary(request.target_dir, success=True),
        ]
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(
                f"{MODULE}.run_frontend_publication_validation",
                side_effect=summaries,
            ),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is True
        repaired = post_path.read_text(encoding="utf-8")
        assert "ads/cft" not in repaired
        assert "ads cft" in repaired
        repair_stage = stages.get("validation_self_repair")
        assert repair_stage and repair_stage[0][1] is True
        assert repair_stage[0][2]["failure_class"] == "taxonomy_contract_violation"
        deps.git.commit_and_push.assert_called_once()
        deps.db.release_article_publishing.assert_not_called()

    def test_repair_is_bounded_when_revalidation_still_fails(self, tmp_path: Path):
        request = self._prepared_request(tmp_path)
        _write_post_file(request)
        deps = _deps()
        stages = StageLog()
        summaries = [
            _summary(
                request.target_dir,
                success=False,
                failure_class="taxonomy_contract_violation",
            ),
            _summary(
                request.target_dir,
                success=False,
                failure_class="frontend_build_failure",
            ),
        ]
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(
                f"{MODULE}.run_frontend_publication_validation",
                side_effect=summaries,
            ) as run,
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert outcome.failure_class == "frontend_build_failure"
        assert run.call_count == 2  # one repair attempt, never a loop
        assert len(stages.get("validation_self_repair")) == 1
        deps.git.commit_and_push.assert_not_called()

    def test_unrepairable_failure_is_not_retried(self, tmp_path: Path):
        request = self._prepared_request(tmp_path)
        _write_post_file(request)
        deps = _deps()
        stages = StageLog()
        failed = _summary(
            request.target_dir,
            success=False,
            failure_class="frontend_build_failure",
        )
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(
                f"{MODULE}.run_frontend_publication_validation", return_value=failed
            ) as run,
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert run.call_count == 1
        assert stages.get("validation_self_repair") == []
        deps.git.commit_and_push.assert_not_called()

    def test_fast_guard_failure_is_repaired_before_full_validation(
        self, tmp_path: Path
    ):
        request = self._prepared_request(tmp_path)
        post_path = _write_post_file(request)
        deps = _deps()
        stages = StageLog()
        fast_results = [
            (False, "taxonomy_contract_violation", "tags"),
            (True, None, None),
        ]
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                side_effect=fast_results,
            ),
            patch(
                f"{MODULE}.run_frontend_publication_validation",
                return_value=_summary(request.target_dir, success=True),
            ) as run,
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is True
        assert run.call_count == 1
        assert "ads cft" in post_path.read_text(encoding="utf-8")
        assert stages.get("validation_self_repair")

    def test_release_on_validation_failure(self, tmp_path: Path):
        request = self._prepared_request(tmp_path)
        _write_post_file(request)
        deps = _deps()
        stages = StageLog()
        failed = _summary(
            request.target_dir,
            success=False,
            failure_class="frontend_build_failure",
        )
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(f"{MODULE}.run_frontend_publication_validation", return_value=failed),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        deps.db.release_article_publishing.assert_called_once_with(
            42,
            reason="frontend_validation_failed",
            failure_class="frontend_build_failure",
            branch_name="content/update-2024-01-25-test",
            publication_attempt_id=_publication_attempt_id(deps),
        )
        released = stages.get("publishing_state_released")
        assert released and released[0][1] is True

    def test_release_skipped_when_another_run_owns_the_article(self, tmp_path: Path):
        """A stale run must not release an article a newer run re-marked."""
        request = self._prepared_request(tmp_path)
        _write_post_file(request)
        deps = _deps()
        deps.db.release_article_publishing.return_value = False
        stages = StageLog()
        failed = _summary(
            request.target_dir,
            success=False,
            failure_class="frontend_build_failure",
        )
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(f"{MODULE}.run_frontend_publication_validation", return_value=failed),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert "publishing_state_released" not in stages.names

    def test_release_skipped_without_db_method(self, tmp_path: Path):
        request = self._prepared_request(tmp_path)
        _write_post_file(request)
        deps = _deps(db=SimpleNamespace())
        stages = StageLog()
        failed = _summary(
            request.target_dir,
            success=False,
            failure_class="frontend_build_failure",
        )
        with (
            patch(
                f"{MODULE}.validate_post_frontmatter_fast",
                return_value=(True, None, None),
            ),
            patch(f"{MODULE}.run_frontend_publication_validation", return_value=failed),
        ):
            outcome = _publish(request, deps, stages)

        assert outcome.success is False
        assert "publishing_state_released" not in stages.names

    def test_pr_failure_keeps_publishing_state_for_recovery(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps()
        deps.pr_orchestrator.create_pr.return_value = SimpleNamespace(pr_url=None)
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is False
        deps.db.release_article_publishing.assert_not_called()
        assert "publishing_state_released" not in stages.names


# ---------------------------------------------------------------------------
# publishing mark and dependency seams
# ---------------------------------------------------------------------------


class TestPublishingMark:
    def test_branch_failure_releases_only_the_current_publishing_attempt(
        self, tmp_path: Path
    ):
        request = _request(tmp_path)
        deps = _deps()
        deps.git.create_branch.side_effect = RuntimeError("branch setup failed")
        stages = StageLog()

        with pytest.raises(RuntimeError, match="branch setup failed"):
            _publish(request, deps, stages)

        publication_attempt_id = _publication_attempt_id(deps)
        deps.db.release_article_publishing.assert_called_once_with(
            42,
            reason="branch_setup_failed",
            failure_class=None,
            branch_name="content/update-2024-01-25-test",
            publication_attempt_id=publication_attempt_id,
        )
        assert "publishing_state_released" in stages.names

    def test_marks_publishing_before_branch_creation(self, tmp_path: Path):
        request = _request(tmp_path)
        events: list[str] = []
        db = MagicMock()
        db.mark_article_publishing.side_effect = lambda *a, **k: events.append("mark")
        git = MagicMock()
        git.create_branch.side_effect = lambda *a, **k: (
            events.append("branch") or "content/update-x"
        )
        deps = _deps(db=db, git=git)

        _publish(request, deps, StageLog())

        assert events == ["mark", "branch"]
        db.mark_article_publishing.assert_called_once_with(
            42,
            "content/update-2024-01-25-test",
            publication_attempt_id=db.mark_article_publishing.call_args.kwargs[
                "publication_attempt_id"
            ],
        )
        assert isinstance(
            db.mark_article_publishing.call_args.kwargs["publication_attempt_id"], str
        )

    def test_skips_mark_when_db_lacks_method(self, tmp_path: Path):
        request = _request(tmp_path)
        deps = _deps(db=SimpleNamespace())
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is True

    def test_swallows_mark_failure(self, tmp_path: Path):
        request = _request(tmp_path)
        db = MagicMock()
        db.mark_article_publishing.side_effect = RuntimeError("db down")
        deps = _deps(db=db)
        stages = StageLog()

        outcome = _publish(request, deps, stages)

        assert outcome.success is True
        assert "branch_created" in stages.names

    def test_no_mark_when_numeric_id_missing(self, tmp_path: Path):
        request = _request(tmp_path, numeric_id=None)
        deps = _deps()
        stages = StageLog()

        _publish(request, deps, stages)

        deps.db.mark_article_publishing.assert_not_called()

    def test_collaborators_come_from_deps_per_call(self, tmp_path: Path):
        request = _request(tmp_path)
        first_git = MagicMock()
        first_git.create_branch.return_value = "content/update-first"
        second_git = MagicMock()
        second_git.create_branch.return_value = "content/update-second"

        first = _publish(request, _deps(git=first_git), StageLog())
        second = _publish(request, _deps(git=second_git), StageLog())

        assert first.branch_name == "content/update-first"
        assert second.branch_name == "content/update-second"


def test_ready_article_pr_blocks_before_commit_push(tmp_path):
    """A later PR-creation refusal cannot protect an already-pushed ready PR."""
    import pytest

    from news_collector.components.publishing.github_publisher import GitHubPublisher
    from news_collector.logic.workflows.pr_orchestrator import PROrchestrator

    publisher = object.__new__(GitHubPublisher)
    publisher.headers = {}
    publisher.commit_and_push = MagicMock()
    orchestrator = PROrchestrator(
        publisher, MagicMock(), {"target_repo_url": "https://github.com/o/r"}
    )
    deps = _deps(git=publisher, pr_orchestrator=orchestrator)
    with patch(
        "news_collector.components.publishing.github_publisher.requests.get"
    ) as get:
        get.return_value.json.return_value = [{"draft": False}]
        with pytest.raises(ValueError, match="before changing its content"):
            TargetRepoPublicationWorkflow()._commit_and_push(
                _request(tmp_path), deps, "post.md", "article", StageLog()
            )
    publisher.commit_and_push.assert_not_called()
