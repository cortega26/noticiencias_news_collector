import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Import moved to test/setup to allow patching
# from news_collector.logic.workflows.refinery_engine import RefineryEngine


class TestRefineryEngine(unittest.TestCase):
    def setUp(self):
        self.mock_db = MagicMock()
        self.mock_git = MagicMock()
        self.mock_git.create_branch.return_value = "content/update/test-branch"
        self.mock_git.create_pull_request.return_value = (
            "https://github.com/owner/repo/pull/1"
        )
        self.mock_editor = MagicMock()
        self.mock_config = MagicMock()
        self._data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._data_dir.cleanup)
        self.mock_config.paths = SimpleNamespace(data_dir=self._data_dir.name)
        self.mock_config.github = SimpleNamespace(
            target_repo_url="http://github.com/target"
        )
        self.mock_config.app.policy_integrity_mode = "disabled"

        # B-01: Ensure publishing recovery does not interfere with normal tests
        self.mock_db.get_publishing_state.return_value = None

        # Safe patching context
        self.git_patch = patch.dict(sys.modules, {"git": self.mock_git})
        self.git_patch.start()
        self.auditor_patch = patch(
            "news_collector.logic.workflows.refinery_engine.EditorialAuditor"
        )
        self.mock_auditor_cls = self.auditor_patch.start()
        self.mock_auditor = MagicMock()
        self.mock_auditor.should_run_fast.return_value = False
        self.mock_auditor.get_cached_score.return_value = None
        self.mock_auditor_cls.return_value = self.mock_auditor

        # Import inside patch context
        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        self.engine = RefineryEngine(
            self.mock_db, self.mock_git, self.mock_editor, self.mock_config
        )
        self.engine._download_image = MagicMock(
            return_value="~/assets/images/test-image.png"
        )

    def test_progress_callback_failure_does_not_interrupt_publication_step(self):
        def fail(_progress):
            raise RuntimeError("progress callback unavailable")

        completed: list[str] = []
        self.engine.progress_listener = fail

        result = self.engine._run_progress_step(
            "editor",
            "editor_refinement",
            lambda: completed.append("editor") or True,
            succeeded=bool,
        )

        self.assertTrue(result)
        self.assertEqual(completed, ["editor"])

    def tearDown(self):
        self.auditor_patch.stop()
        self.git_patch.stop()

    def test_remote_image_hosts_are_forwarded_to_the_image_handler(self):
        """The engine exposes the image allowlist as an explicit seam (used by
        the e2e harness); omitting it keeps the module default."""
        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        engine = RefineryEngine(
            self.mock_db,
            self.mock_git,
            self.mock_editor,
            self.mock_config,
            remote_image_hosts=frozenset({"images.example.org"}),
        )

        self.assertTrue(
            engine.image_handler._remote_image_allowed(
                "https://cdn.images.example.org/a.jpg"
            )
        )
        self.assertFalse(
            engine.image_handler._remote_image_allowed("https://example.net/a.jpg")
        )

    def test_image_resolution_carries_the_brief_origin(self):
        """Plan 169: the publisher receives the brief's provenance."""
        from news_collector.logic.workflows.image_handler import ImageResolution

        def resolve_image(**kwargs):
            assets_dir = kwargs["target_dir"] / "src/assets/images"
            assets_dir.mkdir(parents=True)
            (assets_dir / "staged.png").write_bytes(b"image-bytes")
            return ImageResolution(
                resolved=True,
                image_url="~/assets/images/staged.png",
                image_alt="Descripción",
                image_origin="ai_generated",
            )

        self.engine.image_handler.resolve = MagicMock(side_effect=resolve_image)
        run = MagicMock()
        identity = SimpleNamespace(
            final_slug="2026-01-01-test", is_new=False, canonical_date="2026-01-01"
        )
        article = {"title": "Test"}

        resolved = self.engine._resolve_article_image(
            article, "3724", identity, Path("/tmp"), run
        )

        self.assertTrue(resolved)
        self.assertEqual(article["image_origin"], "ai_generated")
        self.assertEqual(run.pending_image_asset.filename, "staged.png")
        self.assertEqual(run.pending_image_asset.content, b"image-bytes")

    def test_image_resolution_stages_asset_outside_target_checkout(self):
        """Resolving a ready brief cannot dirty the target Git checkout."""
        from news_collector.logic.workflows.image_handler import ImageResolution

        with tempfile.TemporaryDirectory() as target_dir_str:
            target_dir = Path(target_dir_str)
            observed: dict[str, Path] = {}

            def resolve_image(**kwargs):
                staging_dir = kwargs["target_dir"]
                observed["staging_dir"] = staging_dir
                staged_path = staging_dir / "src/assets/images/brief.png"
                staged_path.parent.mkdir(parents=True)
                staged_path.write_bytes(b"verified-editorial-image")
                return ImageResolution(
                    resolved=True,
                    image_url="~/assets/images/brief.png",
                    image_alt="Una imagen editorial",
                    image_origin="ai_generated",
                )

            self.engine.image_handler.resolve = MagicMock(side_effect=resolve_image)
            run = SimpleNamespace(
                record_stage=MagicMock(),
                persist_attempt=MagicMock(),
                pending_image_asset=None,
            )
            identity = SimpleNamespace(
                final_slug="2026-01-01-test",
                is_new=False,
                canonical_date="2026-01-01",
            )
            article = {"title": "Test"}

            resolved = self.engine._resolve_article_image(
                article, "3724", identity, target_dir, run
            )

            self.assertTrue(resolved)
            self.assertNotEqual(observed["staging_dir"], target_dir)
            self.assertFalse((target_dir / "src/assets/images").exists())
            self.assertEqual(
                run.pending_image_asset.content, b"verified-editorial-image"
            )
            self.assertEqual(article["image_url"], "~/assets/images/brief.png")
            self.assertEqual(article["image_alt"], "Una imagen editorial")
            self.assertEqual(article["image_origin"], "ai_generated")

    def test_image_resolution_failure_names_missing_source_reason(self):
        """Plan 168: a message-less unresolved image still names the cause."""
        from news_collector.logic.workflows.image_handler import ImageResolution

        self.engine.image_handler.resolve = MagicMock(
            return_value=ImageResolution(
                resolved=False, queued_brief=True, reason="missing_source_image"
            )
        )
        run = MagicMock()
        identity = SimpleNamespace(
            final_slug="2026-01-01-test", is_new=False, canonical_date="2026-01-01"
        )

        resolved = self.engine._resolve_article_image(
            {"title": "Test"}, "3724", identity, Path("/tmp"), run
        )

        self.assertFalse(resolved)
        error = self.engine._last_blocked_error
        self.assertIn("missing_source_image", error["message"])
        self.assertIn("3724", error["message"])
        self.assertEqual(error["reason"], "missing_source_image")
        run.persist_attempt.assert_called_once_with(False)

    def test_image_resolution_failure_keeps_handler_message(self):
        """A handler-supplied message still wins over the reason template."""
        from news_collector.logic.workflows.image_handler import ImageResolution

        message = "The source image is not reused without a licence."
        self.engine.image_handler.resolve = MagicMock(
            return_value=ImageResolution(
                resolved=False,
                queued_brief=True,
                message=message,
                reason="third_party_image_blocked",
            )
        )
        run = MagicMock()
        identity = SimpleNamespace(
            final_slug="2026-01-01-test", is_new=False, canonical_date="2026-01-01"
        )

        resolved = self.engine._resolve_article_image(
            {"title": "Test"}, "3724", identity, Path("/tmp"), run
        )

        self.assertFalse(resolved)
        self.assertEqual(self.engine._last_blocked_error["message"], message)
        self.assertEqual(
            self.engine._last_blocked_error["reason"], "third_party_image_blocked"
        )
        run.persist_attempt.assert_called_once_with(False)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_records_readability_stage(self, mock_dt_refinery):
        """Plan 065: a successful run persists a `readability` stage with the
        deterministic legibility snapshot of the refined body."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"
        article = {
            "id": "123",
            "title": "Test valid title",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for refinery validation.",
            "image_url": "https://example.com/test-image.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()
        self.mock_editor.process_article.return_value = (
            "---\nslug: test-slug\n---\n"
            "La fotosíntesis convierte la luz solar en energía química. "
            "Las plantas usan este proceso cada día."
        )
        self.mock_db.get_canonical_slug.return_value = None

        with tempfile.TemporaryDirectory() as tmpdir:
            self.engine.publication_attempts_dir = Path(tmpdir)
            target_dir = Path(tmpdir) / "target"
            target_dir.mkdir()
            result = self.engine.process_single_article(article, mock_repo, target_dir)

            self.assertTrue(result)
            summary = json.loads((Path(tmpdir) / "123.json").read_text())
            stages = {stage["name"]: stage for stage in summary["stages"]}
            self.assertIn("readability", stages)
            details = stages["readability"]["details"]
            self.assertTrue(stages["readability"]["success"])
            self.assertEqual(details["words"], 16)
            self.assertEqual(details["sentences"], 2)
            self.assertEqual(details["grade"], "normal")
            self.assertAlmostEqual(details["ifsz"], 62.56, places=1)
            self.assertGreaterEqual(details["suitability"], 0.0)
            self.assertLessEqual(details["suitability"], 1.0)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_text_hygiene_is_repaired_and_recorded_only_when_needed(
        self, mock_dt_refinery
    ):
        """Special typography (U+202F/U+2011) is normalized over the whole file
        before it is written; clean output records no `text_hygiene` stage."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"
        article = {
            "id": "123",
            "title": "Test valid title",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for refinery validation.",
            # Evidence long enough (and containing the 5 % figure) that the
            # plan-212 evidence gate has nothing to flag: this test is about
            # typography, not grounding.
            "content": "The measured effect was a 5 percent increase. " * 40,
            "image_url": "https://example.com/test-image.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }

        def run(body, excerpt="dato\u202fclave"):
            self.mock_editor.process_article.return_value = (
                f"---\nslug: test-slug\nexcerpt: {excerpt}\n---\n" + body
            )
            self.mock_db.get_canonical_slug.return_value = None
            with tempfile.TemporaryDirectory() as tmpdir:
                self.engine.publication_attempts_dir = Path(tmpdir)
                target_dir = Path(tmpdir) / "target"
                target_dir.mkdir()
                self.assertTrue(
                    self.engine.process_single_article(article, MagicMock(), target_dir)
                )
                summary = json.loads((Path(tmpdir) / "123.json").read_text())
                written = "".join(f.read_text() for f in target_dir.rglob("*.md"))
                return {s["name"]: s for s in summary["stages"]}, written

        stages, written = run("Un 5\u202f% más y co\u2011operación. Otra frase corta.")
        self.assertEqual(stages["text_hygiene"]["details"]["repaired_chars"], 3)
        self.assertNotIn("\u202f", written)
        self.assertNotIn("\u2011", written)
        self.assertIn("5 % más y co-operación", written)

        clean_stages, _ = run(
            "Frase limpia sin rarezas. Otra frase corta.", "dato clave"
        )
        self.assertNotIn("text_hygiene", clean_stages)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_grounding_stage_is_advisory_and_persists_findings(self, mock_dt_refinery):
        """An unsupported figure is recorded as a failed `grounding` stage but the
        publication still succeeds; a short source records a skipped stage."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        def run(content):
            article = {
                "id": "123",
                "title": "Test valid title",
                "url": "http://x",
                "summary": "This is a sufficiently long summary for refinery validation.",
                "content": content,
                "image_url": "https://example.com/test-image.png",
                "image_alt": "Fotografía de prueba para la suite.",
                "source_id": "src",
                "source_name": "src",
                "category": "cat",
                "published_date": __import__("datetime").datetime(2024, 1, 1),
                "source_metadata": {},
            }
            self.mock_editor.process_article.return_value = (
                "---\nslug: test-slug\n---\nLa recuperación fue del 95 %. Otra frase."
            )
            self.mock_db.get_canonical_slug.return_value = None
            with tempfile.TemporaryDirectory() as tmpdir:
                self.engine.publication_attempts_dir = Path(tmpdir)
                target_dir = Path(tmpdir) / "target"
                target_dir.mkdir()
                ok = self.engine.process_single_article(
                    article, MagicMock(), target_dir
                )
                summary = json.loads((Path(tmpdir) / "123.json").read_text())
                return ok, {s["name"]: s for s in summary["stages"]}

        long_source = "Cell recovery was 91 percent after 25 days of culture. " * 40
        ok, stages = run(long_source)
        self.assertTrue(ok)  # advisory: never blocks
        body = self.mock_git.create_pull_request.call_args.kwargs["body"]
        self.assertIn("Verificación de grounding", body)
        self.assertIn("95", body)  # the unsupported figure reaches the reviewer
        self.assertFalse(stages["grounding"]["success"])
        details = stages["grounding"]["details"]
        self.assertEqual(details["errors"], 1)
        self.assertEqual(details["findings"][0]["kind"], "number")
        self.assertIn("95", details["findings"][0]["detail"])

        # Plan 212: thin evidence fails closed. The advisory grounding stage
        # still skips (nothing to compare), but the evidence gate blocks the
        # draft because its figure cannot be grounded in a too-short source.
        self.mock_git.create_pull_request.reset_mock()
        ok, stages = run("fuente corta")
        self.assertFalse(ok)
        self.mock_git.create_pull_request.assert_not_called()
        self.assertTrue(stages["grounding"]["success"])
        self.assertEqual(
            stages["grounding"]["details"]["skipped_reason"], "source_too_short"
        )
        self.assertFalse(stages["evidence_gate"]["success"])
        self.assertTrue(stages["evidence_gate"]["details"]["short_source"])

    def test_grounding_failure_never_blocks_and_is_recorded(self):
        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        calls = []

        def record(name, success, **details):
            calls.append((name, success, details))

        for exc in (ValueError("boom"), RuntimeError("checker defect")):
            calls.clear()
            with patch(
                "news_collector.logic.workflows.refinery_engine.check_grounding",
                side_effect=exc,
            ):
                RefineryEngine._record_grounding_stage({"id": 7}, "texto", record)
            self.assertEqual(calls[0][:2], ("grounding", True))
            self.assertEqual(calls[0][2]["skipped_reason"], "checker_error")
            self.assertIn(type(exc).__name__, calls[0][2]["error"])

        # a failure while *recording* the stage is swallowed too
        def bad_record(*a, **k):
            raise RuntimeError("persist failed")

        RefineryEngine._record_grounding_stage(
            {"id": 7, "content": "x" * 2000}, "texto", bad_record
        )

        # non-string refined content (mock editors) is skipped silently
        calls.clear()
        RefineryEngine._record_grounding_stage({}, None, record)
        self.assertEqual(calls, [])

    def test_interrupted_attempt_persists_recorded_stages(self):
        """Plan 069: an unexpected mid-pipeline raise still persists the
        stages recorded so far (success=False); the error entry is intact."""
        article = {
            "id": "123",
            "title": "Test valid title",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for refinery validation.",
            "image_url": "https://example.com/test-image.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        self.mock_editor.process_article.side_effect = RuntimeError("boom")
        self.mock_db.get_canonical_slug.return_value = None

        with tempfile.TemporaryDirectory() as tmpdir:
            self.engine.publication_attempts_dir = Path(tmpdir)
            target_dir = Path(tmpdir) / "target"
            target_dir.mkdir()
            summary = self.engine.process_articles([article], MagicMock(), target_dir)

            self.assertEqual(summary["processed_count"], 0)
            self.assertEqual(len(summary["errors"]), 1)
            self.assertEqual(summary["errors"][0]["error"], "boom")
            persisted = json.loads((Path(tmpdir) / "123.json").read_text())
            self.assertFalse(persisted["success"])
            self.assertEqual(
                [stage["name"] for stage in persisted["stages"]],
                ["identity_resolved", "image_resolution"],
            )

    def test_interrupted_attempt_never_overwrites_successful_file(self):
        """Plan 069: a re-publish crash must not destroy the prior PR record."""
        article = {
            "id": "123",
            "title": "Test valid title",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for refinery validation.",
            "image_url": "https://example.com/test-image.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        self.mock_editor.process_article.side_effect = RuntimeError("boom")
        self.mock_db.get_canonical_slug.return_value = None

        with tempfile.TemporaryDirectory() as tmpdir:
            self.engine.publication_attempts_dir = Path(tmpdir)
            (Path(tmpdir) / "123.json").write_text(
                json.dumps(
                    {
                        "success": True,
                        "pr_url": "http://pr.url",
                        "stages": [{"name": "pr_created", "success": True}],
                    }
                )
            )
            target_dir = Path(tmpdir) / "target"
            target_dir.mkdir()
            summary = self.engine.process_articles([article], MagicMock(), target_dir)

            self.assertEqual(len(summary["errors"]), 1)
            persisted = json.loads((Path(tmpdir) / "123.json").read_text())
            self.assertTrue(persisted["success"])
            self.assertEqual(persisted["pr_url"], "http://pr.url")

    def test_interrupted_attempt_skips_unattributable_id(self):
        """Plan 069: no summary file is written when the article id cannot
        be resolved (avoids an "unknown.json" collision across articles)."""
        from news_collector.contracts.publication_validation import (
            PublicationAttemptStageResult,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            self.engine.publication_attempts_dir = Path(tmpdir)
            stages = [
                PublicationAttemptStageResult(name="identity_resolved", success=True)
            ]
            self.engine._persist_interrupted_attempt("unknown", stages)
            self.engine._persist_interrupted_attempt("", stages)
            self.engine._persist_interrupted_attempt("123", [])
            self.engine._persist_interrupted_attempt("123", None)
            self.assertEqual(list(Path(tmpdir).iterdir()), [])

    def test_process_single_article_records_critic_stage(self):
        """Plan 076: the editor's stashed critic verdict is persisted as an
        `editorial_critic` stage (mock editors without the attribute are
        skipped silently)."""
        article = {
            "id": "123",
            "title": "Test valid title",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for refinery validation.",
            "image_url": "https://example.com/test-image.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        self.mock_editor.process_article.return_value = (
            "---\nslug: test-slug\n---\nContent"
        )
        self.mock_editor.last_critic_verdict = {
            "approved": True,
            "average": 8.5,
        }
        self.mock_db.get_canonical_slug.return_value = None

        with tempfile.TemporaryDirectory() as tmpdir:
            self.engine.publication_attempts_dir = Path(tmpdir)
            target_dir = Path(tmpdir) / "target"
            target_dir.mkdir()
            result = self.engine.process_single_article(
                article, MagicMock(), target_dir
            )

            self.assertTrue(result)
            summary = json.loads((Path(tmpdir) / "123.json").read_text())
            stages = {stage["name"]: stage for stage in summary["stages"]}
            self.assertIn("editorial_critic", stages)
            self.assertTrue(stages["editorial_critic"]["success"])
            self.assertEqual(stages["editorial_critic"]["details"]["average"], 8.5)

    def test_process_articles_batch(self):
        articles = [{"id": "1"}, {"id": "2"}]
        self.engine.process_single_article = MagicMock(side_effect=[True, False])

        summary = self.engine.process_articles(articles, MagicMock(), MagicMock())

        self.assertEqual(summary["processed_count"], 1)
        # A False return WITHOUT a blocked-error code is now surfaced as an
        # error (2026-08-11 regression: frontend validation failures aborted
        # publication but the CLI reported success with 0 processed).
        self.assertEqual(len(summary["errors"]), 1)
        self.assertIn("Publication pipeline failed", summary["errors"][0]["error"])

        # If one raises exception
        self.engine.process_single_article = MagicMock(side_effect=Exception("Boom"))
        summary = self.engine.process_articles([{"id": "3"}], MagicMock(), MagicMock())
        self.assertEqual(len(summary["errors"]), 1)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_no_file_write_if_branch_setup_fails(self, mock_dt_refinery):
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        article = {
            "id": "123",
            "title": "Test valid title",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for refinery validation.",
            "image_url": "https://example.com/test-image.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()
        self.mock_editor.process_article.return_value = (
            "---\nslug: test-slug\n---\nContent"
        )
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_git.create_branch.side_effect = RuntimeError("fetch failed")

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            expected_file = target_dir / "src/content/posts/2026-01-01-test-slug.md"
            with patch("pathlib.Path.write_text") as write_mock:
                with self.assertRaises(RuntimeError):
                    self.engine.process_single_article(article, mock_repo, target_dir)

            write_mock.assert_not_called()
            self.assertFalse(expected_file.exists())
            self.mock_git.commit_and_push.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_no_file_write_if_branch_sync_rebase_fails(self, mock_dt_refinery):
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        article = {
            "id": "124",
            "title": "Test Title 2",
            "url": "http://x",
            "summary": "This is another sufficiently long summary for refinery validation.",
            "image_url": "https://example.com/test-image-2.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()
        self.mock_editor.process_article.return_value = (
            "---\nslug: test-slug-sync\n---\nContent"
        )
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_git.create_branch.side_effect = RuntimeError("rebase failed")

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            expected_file = (
                target_dir / "src/content/posts/2026-01-01-test-slug-sync.md"
            )
            with patch("pathlib.Path.write_text") as write_mock:
                with self.assertRaises(RuntimeError):
                    self.engine.process_single_article(article, mock_repo, target_dir)

            write_mock.assert_not_called()
            self.assertFalse(expected_file.exists())
            self.mock_git.commit_and_push.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_override_date_uses_payload_published_date(self, mock_dt_refinery):
        # System time is mocked to 2050 to prove it is NOT used — the payload
        # published_date (1999-12-31) must win (LAW-B5).
        mock_dt_refinery.now.return_value.strftime.return_value = "2050-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2050-01-01T12:00:00"

        article = {
            # Numeric fixture id (plan 086): non-numeric identities now fail
            # closed in PROrchestrator.create_pr before any PR side effect,
            # so end-to-end fixtures must use DB-like numeric ids. The "1999"
            # still matches this test's 1999-12-31 payload date below.
            "id": "1999",
            "title": "A vintage article",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for vintage refinery validation.",
            "image_url": "https://example.com/vintage.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(1999, 12, 31),
            "source_metadata": {},
        }
        mock_repo = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            target_dir / "src/content/posts"

            self.mock_editor.process_article.return_value = (
                "---\nslug: test-slug\n---\nContent"
            )
            self.mock_db.get_canonical_slug.return_value = None

            result = self.engine.process_single_article(article, mock_repo, target_dir)

            self.assertTrue(result)
            self.assertEqual(
                self.mock_editor.process_article.call_args.kwargs["override_date"],
                "1999-12-31",
            )

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_uses_image_url_from_article_metadata(
        self, mock_dt_refinery
    ):
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"
        article = {
            "id": "125",
            "title": "Test Title With Metadata Image",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for metadata image handling.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "article_metadata": {"image_url": "https://example.com/test.png"},
            "image_alt": "Fotografía de prueba para la suite.",
            "source_metadata": {},
        }
        mock_repo = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            self.mock_editor.process_article.return_value = (
                "---\nslug: image-test\n---\nContent"
            )
            self.mock_db.get_canonical_slug.return_value = None
            self.mock_git.create_branch.return_value = "content/add/image-test"
            self.mock_git.create_pull_request.return_value = "http://pr.url/image"
            self.engine._download_image = MagicMock(
                return_value="~/assets/images/image-test.png"
            )

            result = self.engine.process_single_article(article, mock_repo, target_dir)

            self.assertTrue(result)
            self.engine._download_image.assert_called_once()
            download_url, download_slug, staging_dir = (
                self.engine._download_image.call_args.args
            )
            self.assertEqual(download_url, "https://example.com/test.png")
            self.assertEqual(download_slug, "2024-01-01-test-title-with-metadata-image")
            self.assertNotEqual(staging_dir, target_dir)
            editor_payload = self.mock_editor.process_article.call_args.args[0]
            self.assertEqual(
                editor_payload["image_url"],
                "~/assets/images/image-test.png",
            )

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_blocks_quoted_date_only_frontmatter_before_git(self, mock_dt_refinery):
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        article = {
            "id": "125",
            "title": "Quoted date should be blocked",
            "url": "http://x",
            "summary": "sum",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.return_value = (
            "---\nslug: test-slug\ndate: '2026-03-02'\n---\nContent"
        )

        result = self.engine.process_single_article(article, mock_repo, Path("/tmp"))

        self.assertFalse(result)
        self.mock_git.create_branch.assert_not_called()
        self.mock_git.commit_and_push.assert_not_called()
        self.mock_git.create_pull_request.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_returns_false_for_placeholder_block(
        self, mock_dt_refinery
    ):
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        from news_collector.components.editorial.ai_editor import (
            GeneratedArticleValidationError,
        )

        article = {
            "id": "127",
            "title": "Placeholder blocked article",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for placeholder blocking.",
            "image_url": "https://example.com/test-image-4.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }

        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.side_effect = GeneratedArticleValidationError(
            "Generated article body contains placeholder/error language and cannot be published."
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            result = self.engine.process_single_article(
                article, MagicMock(), target_dir
            )

        self.assertFalse(result)
        self.assertEqual(
            self.engine._last_blocked_error["error_code"],
            "editorial_placeholder_blocked",
        )
        self.mock_git.create_branch.assert_not_called()
        self.mock_git.commit_and_push.assert_not_called()
        self.mock_git.create_pull_request.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_returns_false_for_v2_incomplete_block(
        self, mock_dt_refinery
    ):
        """Integration-boundary regression for the v2 fail-closed gate
        (news_collector/components/editorial/ai_editor.py:2177-2190, added
        in 65e934a). Every existing test exercises process_article directly;
        nothing pinned that RefineryEngine.process_single_article itself
        stops BEFORE any writer/Git side effect when process_article raises
        editorial_v2_incomplete. This test closes that gap."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        from news_collector.components.editorial.ai_editor import (
            GeneratedArticleValidationError,
        )

        article = {
            "id": "128",
            "title": "V2 incomplete enrichment article",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for v2 gate testing.",
            "image_url": "https://example.com/test-image-5.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }

        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.side_effect = GeneratedArticleValidationError(
            "V2 article missing required enrichment fields: ['sources']. "
            "Stage 6 output is incomplete; retry or supply fields manually.",
            error_code="editorial_v2_incomplete",
        )
        self.engine.writer.write_article = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            result = self.engine.process_single_article(
                article, MagicMock(), target_dir
            )

        self.assertFalse(result)
        self.assertEqual(
            self.engine._last_blocked_error["error_code"],
            "editorial_v2_incomplete",
        )
        self.mock_git.create_branch.assert_not_called()
        self.mock_git.commit_and_push.assert_not_called()
        self.mock_git.create_pull_request.assert_not_called()
        self.engine.writer.write_article.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_returns_false_for_fact_check_disputed_block(
        self, mock_dt_refinery
    ):
        """Integration-boundary regression for the Phase 2c fact-check gate
        (news_collector/components/editorial/ai_editor.py, Stage 7 +
        "editorial_fact_check_disputed"). Mirrors
        test_process_single_article_returns_false_for_v2_incomplete_block
        above: RefineryEngine.process_single_article must stop BEFORE any
        writer/Git side effect when process_article raises
        editorial_fact_check_disputed, exactly like every other
        GeneratedArticleValidationError-based gate."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        from news_collector.components.editorial.ai_editor import (
            GeneratedArticleValidationError,
        )

        article = {
            "id": "130",
            "title": "Fact-check disputed article",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for fact-check gate testing.",
            "image_url": "https://example.com/test-image-7.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }

        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.side_effect = GeneratedArticleValidationError(
            "Fact-check verification disputed the following claim(s) against "
            "the article's own source content: ['Afirmación falsa']. "
            "Publication blocked pending correction.",
            error_code="editorial_fact_check_disputed",
        )
        self.engine.writer.write_article = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            result = self.engine.process_single_article(
                article, MagicMock(), target_dir
            )

        self.assertFalse(result)
        self.assertEqual(
            self.engine._last_blocked_error["error_code"],
            "editorial_fact_check_disputed",
        )
        self.mock_git.create_branch.assert_not_called()
        self.mock_git.commit_and_push.assert_not_called()
        self.mock_git.create_pull_request.assert_not_called()
        self.engine.writer.write_article.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_unpublishable_decision_removes_article_from_candidates(
        self, mock_dt_refinery
    ):
        """Plan 205: `editorial_fact_check_unpublishable` is final, so the
        engine records the rejection in the DB; the retryable
        `editorial_fact_check_disputed` never does."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        from news_collector.components.editorial.ai_editor import (
            GeneratedArticleValidationError,
        )

        article = {
            "id": "131",
            "title": "Unpublishable article",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for fact-check gate testing.",
            "image_url": "https://example.com/test-image-7.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        self.mock_db.get_canonical_slug.return_value = None
        self.engine.writer.write_article = MagicMock()

        for code, expect_rejection in (
            ("editorial_fact_check_disputed", False),
            ("editorial_fact_check_unpublishable", True),
        ):
            self.mock_db.reject_article_editorially.reset_mock()
            self.mock_editor.process_article.side_effect = (
                GeneratedArticleValidationError(
                    f"No se publica: {code}", error_code=code
                )
            )
            with tempfile.TemporaryDirectory() as tmpdir:
                result = self.engine.process_single_article(
                    article, MagicMock(), Path(tmpdir)
                )
            self.assertFalse(result)
            if expect_rejection:
                self.mock_db.reject_article_editorially.assert_called_once_with(
                    131,
                    error_code="editorial_fact_check_unpublishable",
                    reason="No se publica: editorial_fact_check_unpublishable",
                )
            else:
                self.mock_db.reject_article_editorially.assert_not_called()
        self.engine.writer.write_article.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_editor_refinement_failure_persists_correction_record_in_stage_details(
        self, mock_dt_refinery
    ):
        """Plan 268: when EditorAgent attaches correction_record to a blocked
        GeneratedArticleValidationError, RefineryEngine persists it inside the
        editor_refinement failure stage details for run-history diagnostics."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-12-19"
        mock_dt_refinery.now.return_value.isoformat.return_value = (
            "2026-12-19T23:17:00+00:00"
        )

        from news_collector.components.editorial.ai_editor import (
            GeneratedArticleValidationError,
        )

        article = {
            "id": "132",
            "title": "Blocked with trace",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for fact-check gate testing.",
            "image_url": "https://example.com/test-image-7.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2026, 12, 18),
            "source_metadata": {},
        }
        err = GeneratedArticleValidationError(
            "No se publica: contradicción persistente",
            error_code="editorial_fact_check_unpublishable",
        )
        err.correction_record = {
            "decision": "unpublishable",
            "attempts": [{"attempt": 1, "mode": "body_correction"}],
            "ungrounded_panel_claims": [],
        }
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.side_effect = err

        with tempfile.TemporaryDirectory() as tmpdir:
            self.engine.publication_attempts_dir = Path(tmpdir)
            target_dir = Path(tmpdir) / "target"
            target_dir.mkdir()
            result = self.engine.process_single_article(
                article, MagicMock(), target_dir
            )
            summary = json.loads((Path(tmpdir) / "132.json").read_text())

        self.assertFalse(result)
        stages = summary["stages"]
        editor_stage = next(s for s in stages if s["name"] == "editor_refinement")
        self.assertFalse(editor_stage["success"])
        self.assertEqual(
            editor_stage["details"]["correction_record"],
            {
                "decision": "unpublishable",
                "attempts": [{"attempt": 1, "mode": "body_correction"}],
                "ungrounded_panel_claims": [],
            },
        )

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_proceeds_past_editor_refinement_on_v2_success(
        self, mock_dt_refinery
    ):
        """Control case for the v2-incomplete boundary test above: a
        successful process_article() output (the common case — schema v2
        with all enrichment fields present) must NOT be blocked, and the
        pipeline must proceed past editor_refinement into branch creation."""
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        article = {
            "id": "129",
            "title": "V2 complete enrichment article",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for v2 gate testing.",
            "image_url": "https://example.com/test-image-6.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()

        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.return_value = (
            "---\nslug: v2-complete\n---\nContent"
        )
        self.mock_git.create_branch.return_value = "content/update/v2-complete"
        self.mock_git.create_pull_request.return_value = "http://pr.url/v2-complete"

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            result = self.engine.process_single_article(article, mock_repo, target_dir)

        self.assertTrue(result)
        self.mock_git.create_branch.assert_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_process_single_article_prunes_stale_hero_placeholder_allowlist(
        self, mock_dt_refinery
    ):
        mock_dt_refinery.now.return_value.strftime.return_value = "2026-01-01"
        mock_dt_refinery.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"

        article = {
            "id": "126",
            "title": "Test Title With Real Hero",
            "url": "http://x",
            "summary": "This is a sufficiently long summary for allowlist cleanup.",
            "image_url": "https://example.com/test-image-3.png",
            "image_alt": "Fotografía de prueba para la suite.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            allowlist_path = (
                target_dir / "data" / "hero-image-placeholder-allowlist.json"
            )
            allowlist_path.parent.mkdir(parents=True, exist_ok=True)
            allowlist_path.write_text(
                "{\n"
                '  "allowedPlaceholders": {\n'
                '    "src/content/posts/2024-01-01-real-hero.md": "Old placeholder."\n'
                "  }\n"
                "}\n",
                encoding="utf-8",
            )

            self.mock_editor.process_article.return_value = (
                "---\n"
                "slug: real-hero\n"
                'image: "~/assets/images/real-hero.png"\n'
                "image_alt: Real hero image\n"
                "---\n"
                "Content"
            )
            self.mock_db.get_canonical_slug.return_value = None
            self.mock_git.create_branch.return_value = "content/update/real-hero"
            self.mock_git.create_pull_request.return_value = "http://pr.url/real-hero"
            self.engine._download_image = MagicMock(
                return_value="~/assets/images/real-hero.png"
            )

            result = self.engine.process_single_article(article, mock_repo, target_dir)

            self.assertTrue(result)
            synced_allowlist = json.loads(allowlist_path.read_text(encoding="utf-8"))
            self.assertEqual(synced_allowlist["allowedPlaceholders"], {})

    def test_already_published_article_skips_republication(self):
        """2026-08-12 regression: re-selecting an already-published article
        (identity resolves to an existing post via manifest/FS, is_new=False)
        must NOT re-run the pipeline — it previously burned ~15 min of LLM
        calls and created a duplicate PR."""
        article = {
            "id": "already-published-1",
            "title": "Already Published Title",
            "url": "http://x",
            "summary": "This article already exists on the target.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        mock_repo = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            target_dir = Path(tmpdir)
            posts_dir = target_dir / "src/content/posts"
            posts_dir.mkdir(parents=True)
            # The post already exists on the target (published previously)
            (posts_dir / "2026-01-01-already-published-title.md").write_text(
                "---\nrefinery_id: already-published-1\n---\nExisting content",
                encoding="utf-8",
            )
            # Manifest hit: identity resolves is_new=False + existing file
            self.mock_db.get_canonical_slug.return_value = None

            result = self.engine.process_single_article(article, mock_repo, target_dir)

            self.assertFalse(result)
            # The editor must NOT have been called (no LLM work burned)
            self.mock_editor.process_article.assert_not_called()
            self.mock_git.create_branch.assert_not_called()
            self.mock_git.commit_and_push.assert_not_called()
            self.mock_git.create_pull_request.assert_not_called()


class TestRefineryEngineCoverage(unittest.TestCase):
    """Coverage-focused tests for editorial/workflow paths not exercised elsewhere."""

    def setUp(self):
        self.mock_db = MagicMock()
        self.mock_git = MagicMock()
        self.mock_git.create_branch.return_value = "content/update/test-branch"
        self.mock_git.create_pull_request.return_value = (
            "https://github.com/owner/repo/pull/1"
        )
        self.mock_editor = MagicMock()
        self.mock_config = MagicMock()
        self._data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._data_dir.cleanup)
        self.mock_config.paths = SimpleNamespace(data_dir=self._data_dir.name)
        self.mock_config.github = SimpleNamespace(
            target_repo_url="http://github.com/target"
        )
        self.mock_config.app.policy_integrity_mode = "disabled"

        self.mock_db.get_publishing_state.return_value = None

        self.git_patch = patch.dict(sys.modules, {"git": self.mock_git})
        self.git_patch.start()
        self.auditor_patch = patch(
            "news_collector.logic.workflows.refinery_engine.EditorialAuditor"
        )
        self.mock_auditor_cls = self.auditor_patch.start()
        self.mock_auditor = MagicMock()
        self.mock_auditor.should_run_fast.return_value = False
        self.mock_auditor.get_cached_score.return_value = None
        self.mock_auditor_cls.return_value = self.mock_auditor

        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        self.engine = RefineryEngine(
            self.mock_db, self.mock_git, self.mock_editor, self.mock_config
        )
        self.engine._download_image = MagicMock(
            return_value="~/assets/images/test-image.png"
        )

    def tearDown(self):
        self.auditor_patch.stop()
        self.git_patch.stop()

    def _make_engine(self, config):
        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        return RefineryEngine(self.mock_db, self.mock_git, self.mock_editor, config)

    def _mock_now(self, dt):
        dt.now.return_value.strftime.return_value = "2026-01-01"
        dt.now.return_value.isoformat.return_value = "2026-05-10T12:00:00"
        return dt

    def _article(self, aid="500", image=True):
        article = {
            "id": aid,
            "title": f"Coverage article {aid}",
            "url": f"http://x/{aid}",
            "summary": "This is a sufficiently long summary for refinery coverage.",
            "source_id": "src",
            "source_name": "src",
            "category": "cat",
            "published_date": __import__("datetime").datetime(2024, 1, 1),
            "source_metadata": {},
        }
        if image:
            article["image_url"] = f"https://example.com/{aid}.png"
            article["image_alt"] = "Fotografía de prueba para la suite."
        return article

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_blocks_quoted_date_only_frontmatter_reaching_guard(self, mock_dt_refinery):
        self._mock_now(mock_dt_refinery)

        article = self._article("501")
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.return_value = (
            "---\nslug: quote-guard\ndate: '2026-03-02'\n---\nContent"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            result = self.engine.process_single_article(
                article, MagicMock(), Path(tmpdir)
            )

        self.assertFalse(result)
        self.mock_git.create_branch.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_blocks_translation_guardrail(self, mock_dt_refinery):
        self._mock_now(mock_dt_refinery)

        article = self._article("502")
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.side_effect = ValueError(
            "Editorial Policy (Critic): Translation Guardrail triggered."
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            result = self.engine.process_single_article(
                article, MagicMock(), Path(tmpdir)
            )

        self.assertFalse(result)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_blocks_when_output_filename_missing(self, mock_dt_refinery):
        self._mock_now(mock_dt_refinery)

        article = self._article("503")
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.return_value = (
            "---\nslug: no-filename\n---\nContent"
        )
        self.engine.identity_resolver.finalize_slug = MagicMock(
            return_value=SimpleNamespace(
                is_new=True, final_slug="no-filename", output_filename=None
            )
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            result = self.engine.process_single_article(
                article, MagicMock(), Path(tmpdir)
            )

        self.assertFalse(result)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_continues_when_mark_publishing_fails(self, mock_dt_refinery):
        self._mock_now(mock_dt_refinery)

        article = self._article("504")
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_db.mark_article_publishing.side_effect = RuntimeError("db down")
        self.mock_editor.process_article.return_value = (
            "---\nslug: publish-fail\n---\nContent"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            result = self.engine.process_single_article(
                article, MagicMock(), Path(tmpdir)
            )

        self.mock_git.create_branch.assert_called()
        self.assertTrue(result)

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_s0_guard_value_error_on_write(self, mock_dt_refinery):
        self._mock_now(mock_dt_refinery)

        article = self._article("505")
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.return_value = (
            "---\nslug: badwrite\n---\nContent"
        )
        with patch.object(
            self.engine.writer, "write_article", side_effect=ValueError("bad write")
        ):
            with tempfile.TemporaryDirectory() as tmpdir:
                result = self.engine.process_single_article(
                    article, MagicMock(), Path(tmpdir)
                )

        self.assertFalse(result)
        self.mock_git.commit_and_push.assert_not_called()

    @patch("news_collector.logic.workflows.refinery_engine.datetime")
    def test_pr_failure_returns_false(self, mock_dt_refinery):
        self._mock_now(mock_dt_refinery)

        article = self._article("506")
        self.mock_db.get_canonical_slug.return_value = None
        self.mock_editor.process_article.return_value = "---\nslug: no-pr\n---\nContent"
        self.engine.pr_orchestrator.create_pr = MagicMock(
            return_value=SimpleNamespace(pr_url=None)
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            result = self.engine.process_single_article(
                article, MagicMock(), Path(tmpdir)
            )

        self.assertFalse(result)

    def test_safe_publication_artifact_name_normalizes_unsafe_characters(self):
        filename = self.engine._safe_publication_artifact_name("á_b$c")
        self.assertNotEqual(filename, "á_b$c")

    def test_record_audit_status_handles_missing_db_method(self):
        self.mock_db.update_article_audit_status = None
        self.engine._record_audit_status(1, "audit_pending", "r", attempts=0)

    def test_record_audit_status_swallows_db_error(self):
        self.mock_db.update_article_audit_status = MagicMock(
            side_effect=RuntimeError("boom")
        )
        self.engine._record_audit_status(1, "audit_pending", "r", attempts=0)

    def test_normalize_article_payload_branches(self):
        nested = SimpleNamespace(model_dump=lambda mode=None: {"x": 1})
        payload = self.engine._normalize_article_payload(
            {"a": nested, "b": (1, 2), "c": None}
        )
        self.assertEqual(payload["a"], {"x": 1})
        self.assertEqual(payload["b"], [1, 2])
        self.assertIsNone(payload["c"])

        with self.assertRaises(TypeError):
            self.engine._normalize_article_payload("not-a-dict")

    def test_enforce_editorial_policy_handles_error(self):
        with patch.object(self.engine, "_log_enforcement_decision"):
            result = self.engine._enforce_editorial_policy(
                "1", {"epistemic_rigor_score": "not-a-number"}
            )
        self.assertFalse(result)

    def test_download_image_rejects_non_http(self):
        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        with tempfile.TemporaryDirectory() as tmpdir:
            result = RefineryEngine._download_image(
                self.engine, "not-http", "slug", Path(tmpdir)
            )
        self.assertIsNone(result)

    def test_download_image_extension_heuristics(self):
        from news_collector.infrastructure.requests_client import RobustRequestsClient
        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        with tempfile.TemporaryDirectory() as tmpdir:
            for content_type, url, expected in [
                ("", "https://x.com/a", ".jpg"),
                ("", "https://x.com/a.png?size=1", ".png"),
                ("image/svg+xml", "https://x.com/a", ".svg"),
            ]:
                mock_client = MagicMock()
                mock_client.__enter__.return_value = mock_client
                response = MagicMock()
                response.headers = {"Content-Type": content_type}
                response.content = b"\x89PNG"
                mock_client.get.return_value = response
                with patch(
                    "news_collector.infrastructure.requests_client.RobustRequestsClient",
                    return_value=mock_client,
                ):
                    result = RefineryEngine._download_image(
                        self.engine, url, "slug", Path(tmpdir)
                    )
                self.assertEqual(result, f"~/assets/images/slug{expected}")

    def test_policy_integrity_warn_mode(self):
        mock_policy = MagicMock()
        mock_policy.verify_integrity.side_effect = RuntimeError("integrity broke")
        mock_policy.mode = "standard"
        mock_policy.critic_threshold = 80.0
        mock_policy.auditor_threshold = 50.0

        config = MagicMock()
        config.paths = SimpleNamespace(data_dir=self._data_dir.name)
        config.github = SimpleNamespace(target_repo_url="http://x")
        config.app.policy_integrity_mode = "warn"

        with patch(
            "news_collector.editorial.policy.EditorialPolicy.from_mode",
            return_value=mock_policy,
        ):
            engine = self._make_engine(config)
        self.assertIsNotNone(engine.policy)

    def test_policy_integrity_non_fatal_outer_error(self):
        config = MagicMock()
        config.paths = SimpleNamespace(data_dir=self._data_dir.name)
        config.github = SimpleNamespace(target_repo_url="http://x")
        config.app.policy_integrity_mode = "warn"

        with patch("news_collector.editorial.__file__", None):
            engine = self._make_engine(config)
        self.assertIsNotNone(engine.policy)

    def test_data_dir_dict_paths(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            config = MagicMock()
            config.github = SimpleNamespace(target_repo_url="http://x")
            config.app.policy_integrity_mode = "disabled"
            config.app.editorial_mode = "standard"
            config.paths = {"data_dir": tmpdir}
            engine = self._make_engine(config)
            self.assertEqual(str(engine.data_dir), tmpdir)

    def test_data_dir_non_pathlike(self):
        config = MagicMock()
        config.github = SimpleNamespace(target_repo_url="http://x")
        config.app.policy_integrity_mode = "disabled"
        config.app.editorial_mode = "standard"
        config.paths = {"data_dir": 123}
        with self.assertRaisesRegex(TypeError, "data_dir as str or Path"):
            self._make_engine(config)

    def test_data_dir_unconfigured_mock_fails_loudly(self):
        # Plan 247: a bare MagicMock implements __fspath__; it used to become
        # a real ``MagicMock/mock.paths.data_dir/<id>`` tree in the repo.
        config = MagicMock()
        config.github = SimpleNamespace(target_repo_url="http://x")
        config.app.policy_integrity_mode = "disabled"
        config.app.editorial_mode = "standard"
        with self.assertRaisesRegex(TypeError, "got MagicMock"):
            self._make_engine(config)

    def test_has_quoted_date_only_unclosed_frontmatter(self):
        self.assertFalse(
            self.engine._has_quoted_date_only_frontmatter(
                "---\ndate: '2026-03-02'\nnever closes"
            )
        )

    def test_schedule_optional_audit_backpressure(self):
        pending = MagicMock()
        pending.done.return_value = False
        self.engine._last_audit_future = pending
        with patch.object(self.engine, "_record_audit_status") as recorder:
            self.engine._schedule_optional_audit(
                article_id="1",
                article_numeric_id=1,
                content="c",
                source_url="http://x",
                article_data={},
            )
        recorder.assert_called_once()
        self.assertEqual(
            recorder.call_args.kwargs["status"], "audit_skipped_backpressure"
        )

    def test_schedule_optional_audit_submission_failure(self):
        self.engine._last_audit_future = None
        self.engine.executor = MagicMock()
        self.engine.executor.submit.side_effect = RuntimeError("pool gone")
        with patch.object(self.engine, "_record_audit_status") as recorder:
            self.engine._schedule_optional_audit(
                article_id="1",
                article_numeric_id=1,
                content="c",
                source_url="http://x",
                article_data={},
            )
        recorder.assert_called_once()
        self.assertEqual(recorder.call_args.kwargs["status"], "audit_failed")

    def test_schedule_optional_audit_callback_crash(self):
        future = MagicMock()
        done_fake = MagicMock()
        done_fake.result.side_effect = RuntimeError("crashed")
        self.engine._last_audit_future = None
        self.engine.executor = MagicMock()
        self.engine.executor.submit.return_value = future

        self.engine._schedule_optional_audit(
            article_id="1",
            article_numeric_id=1,
            content="c",
            source_url="http://x",
            article_data={},
        )
        callback = future.add_done_callback.call_args[0][0]
        with patch.object(self.engine, "_record_audit_status") as recorder:
            callback(done_fake)
        recorder.assert_called_once_with(
            article_numeric_id=1,
            status="audit_failed",
            reason=unittest.mock.ANY,
            attempts=0,
        )

    def test_schedule_optional_audit_callback_bad_types(self):
        future = MagicMock()
        done_fake = MagicMock()
        done_fake.result.return_value = {
            "status": "audit_passed",
            "reason": "ok",
            "attempts": "not-int",
            "timeout_seconds": "not-int",
            "model": "m",
            "endpoint": "e",
        }
        self.engine._last_audit_future = None
        self.engine.executor = MagicMock()
        self.engine.executor.submit.return_value = future

        self.engine._schedule_optional_audit(
            article_id="1",
            article_numeric_id=1,
            content="c",
            source_url="http://x",
            article_data={},
        )
        callback = future.add_done_callback.call_args[0][0]
        with patch.object(self.engine, "_record_audit_status") as recorder:
            callback(done_fake)
        recorder.assert_called_once()
        self.assertEqual(recorder.call_args.kwargs["attempts"], 0)
        self.assertIsNone(recorder.call_args.kwargs["timeout_seconds"])

    def test_close_releases_the_audit_worker_thread(self):
        """Plan 149 item 1: without `close()` the single worker stays alive
        blocked on its queue forever (one per audited publish/batch item)."""
        finished = threading.Event()

        class _FastAuditor:
            def audit_article_sync(self, **_kwargs):
                finished.set()  # proves the in-flight audit was not cut off
                return {"status": "audit_passed", "reason": "ok", "attempts": 1}

        baseline = threading.active_count()
        self.engine.auditor = _FastAuditor()
        with patch.object(self.engine, "_record_audit_status") as recorder:
            self.engine._schedule_optional_audit(
                article_id="1",
                article_numeric_id=1,
                content="c",
                source_url="http://x",
                article_data={},
            )
            future = self.engine._last_audit_future
            self.assertIsNotNone(future)
            self.engine.close()
            self.assertTrue(finished.wait(10), "in-flight audit was cut off")
            future.result(timeout=10)  # drain (the done callback already read it)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and (
                any(t.is_alive() for t in self.engine.executor._threads)
                or threading.active_count() > baseline
            ):
                time.sleep(0.01)

        # `_threads` keeps stopped Thread handles (CPython behaviour), so
        # liveness — not set emptiness — is the leak signal.
        self.assertFalse(any(t.is_alive() for t in self.engine.executor._threads))
        recorder.assert_called_once()
        self.assertEqual(threading.active_count(), baseline)

    def test_close_is_idempotent_and_safe_without_any_audit_run(self):
        baseline = threading.active_count()
        self.assertEqual(self.engine.executor._threads, set())

        self.engine.close()
        self.engine.close()

        self.assertFalse(any(t.is_alive() for t in self.engine.executor._threads))
        self.assertEqual(threading.active_count(), baseline)


class TestDownloadImageDelegation(unittest.TestCase):
    """Plan 093: RefineryEngine._download_image delegates to ArticleImageHandler.download."""

    def setUp(self):
        self.mock_db = MagicMock()
        self.mock_git = MagicMock()
        self.mock_editor = MagicMock()
        self.mock_config = MagicMock()
        self._data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._data_dir.cleanup)
        self.mock_config.paths = SimpleNamespace(data_dir=self._data_dir.name)
        self.mock_config.github = SimpleNamespace(
            target_repo_url="http://github.com/target"
        )
        self.mock_config.app.policy_integrity_mode = "disabled"

        self.mock_db.get_publishing_state.return_value = None

        self.git_patch = patch.dict(sys.modules, {"git": self.mock_git})
        self.git_patch.start()
        self.auditor_patch = patch(
            "news_collector.logic.workflows.refinery_engine.EditorialAuditor"
        )
        self.auditor_patch.start()

        from news_collector.logic.workflows.refinery_engine import RefineryEngine

        # NOTE: unlike the other classes in this file, do NOT shadow
        # _download_image with a MagicMock — these tests exercise the real delegate.
        self.engine = RefineryEngine(
            self.mock_db, self.mock_git, self.mock_editor, self.mock_config
        )

    def tearDown(self):
        self.auditor_patch.stop()
        self.git_patch.stop()

    def _fake_client(self, content=b"\x89PNG", content_type="image/png", error=None):
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        if error is not None:
            mock_client.get.side_effect = error
        else:
            response = MagicMock()
            response.headers = {"Content-Type": content_type}
            response.content = content
            mock_client.get.return_value = response
        return mock_client

    def test_delegates_to_image_handler(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir)
            with patch.object(
                self.engine.image_handler,
                "download",
                return_value="~/assets/images/slug.jpg",
            ) as spy:
                result = self.engine._download_image(
                    "https://x.com/a.png", "slug", target
                )
            self.assertEqual(result, "~/assets/images/slug.jpg")
            spy.assert_called_once_with("https://x.com/a.png", "slug", target)

    def test_parity_success(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine_dir = Path(tmpdir) / "engine"
            handler_dir = Path(tmpdir) / "handler"
            with patch(
                "news_collector.infrastructure.requests_client.RobustRequestsClient",
                return_value=self._fake_client(),
            ):
                engine_result = self.engine._download_image(
                    "https://x.com/a.png", "slug", engine_dir
                )
            with patch(
                "news_collector.infrastructure.requests_client.RobustRequestsClient",
                return_value=self._fake_client(),
            ):
                handler_result = self.engine.image_handler.download(
                    "https://x.com/a.png", "slug", handler_dir
                )
            self.assertEqual(engine_result, handler_result)
            self.assertEqual(engine_result, "~/assets/images/slug.png")

    def test_parity_failure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine_dir = Path(tmpdir) / "engine"
            handler_dir = Path(tmpdir) / "handler"
            with patch(
                "news_collector.infrastructure.requests_client.RobustRequestsClient",
                return_value=self._fake_client(error=RuntimeError("boom")),
            ):
                engine_result = self.engine._download_image(
                    "https://x.com/a.png", "slug", engine_dir
                )
            with patch(
                "news_collector.infrastructure.requests_client.RobustRequestsClient",
                return_value=self._fake_client(error=RuntimeError("boom")),
            ):
                handler_result = self.engine.image_handler.download(
                    "https://x.com/a.png", "slug", handler_dir
                )
            self.assertIsNone(engine_result)
            self.assertIsNone(handler_result)

    def test_parity_non_http(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir)
            for bad_url in ("not-http", "", "   "):
                self.assertIsNone(self.engine._download_image(bad_url, "slug", target))
                self.assertIsNone(
                    self.engine.image_handler.download(bad_url, "slug", target)
                )


if __name__ == "__main__":
    unittest.main()
