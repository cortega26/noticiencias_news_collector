"""Unit tests for frontend publication validation helpers and failure branches."""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from news_collector.logic.workflows import frontend_publication_validation as fpv
from news_collector.logic.workflows.frontend_publication_validation import (
    _classify_failure,
    _cleanup_fixture,
    _load_manifest,
    _record_check,
    _stage_fixture,
    _use_local_fixture_image,
    render_fixture_markdown,
    run_frontend_publication_validation,
)


def test_render_fixture_markdown_omits_source_url_when_metadata_absent() -> None:
    """include_source_metadata=False (used by the sources missing-field
    regression test) must not leave a stale/fabricated source_url behind.
    The article's own Stage 6 ``sources`` entry still comes from the
    enrichment payload itself here (not the backfill), so this variant does
    not raise — only omitting the enrichment ``sources`` key too (see
    test_frontend_publication_validation.py) triggers the V2 gate."""
    rendered = render_fixture_markdown(include_source_metadata=False)
    frontmatter = rendered.split("---", 2)[1]
    data = yaml.safe_load(frontmatter)
    assert "source_url" not in data
    assert data.get("sources")


def test_classify_failure_permalink_collision() -> None:
    assert _classify_failure("lint", "duplicate permalink detected") == (
        "permalink_collision"
    )


def test_classify_failure_taxonomy_violations() -> None:
    assert _classify_failure("lint", "[check:tags] tag violations") == (
        "taxonomy_contract_violation"
    )
    assert _classify_failure("lint", "tag contains disallowed value") == (
        "taxonomy_contract_violation"
    )
    assert _classify_failure("lint", "taxonomy mismatch") == (
        "taxonomy_contract_violation"
    )


def test_classify_failure_sidecar_variants() -> None:
    assert _classify_failure("lint", "refinery_manifest missing") == (
        "sidecar_missing_or_malformed"
    )
    assert _classify_failure("lint", "stale manifest entry") == (
        "sidecar_missing_or_malformed"
    )
    assert _classify_failure("lint", "escapes posts directory") == (
        "sidecar_missing_or_malformed"
    )
    assert _classify_failure("lint", "must map to a non-empty filename") == (
        "sidecar_missing_or_malformed"
    )


def test_classify_failure_check_name_branches() -> None:
    assert _classify_failure("build", "output") == "frontend_build_failure"
    assert _classify_failure("test_dist", "output") == "frontend_dist_failure"
    assert _classify_failure("test_audit", "output") == "frontend_audit_failure"
    assert _classify_failure("other", "output") == "schema_mismatch"


def test_load_manifest_missing_and_malformed(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    assert _load_manifest(missing) == ({}, None)

    malformed = tmp_path / "malformed.json"
    malformed.write_text("[]", encoding="utf-8")
    try:
        _load_manifest(malformed)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "JSON object" in str(exc)

    non_strings = tmp_path / "mixed.json"
    non_strings.write_text(json.dumps({"a": "b", "num": 1}), encoding="utf-8")
    normalized, original = _load_manifest(non_strings)
    assert normalized == {"a": "b"}
    assert original is not None


def test_cleanup_fixture_without_original_manifest(tmp_path: Path) -> None:
    posts_dir = tmp_path / "src" / "content" / "posts"
    posts_dir.mkdir(parents=True)
    post_path = posts_dir / "_smoke-test.md"
    manifest_path = posts_dir / "refinery_manifest.json"
    post_path.write_text("fixture", encoding="utf-8")
    manifest_path.write_text("{}", encoding="utf-8")

    staged = {
        "post_path": str(post_path),
        "manifest_path": str(manifest_path),
        "original_manifest_text": None,
    }
    _cleanup_fixture(tmp_path, staged)
    assert not post_path.exists()
    assert not manifest_path.exists()


def test_stage_fixture_writes_post_and_manifest(tmp_path: Path) -> None:
    staged = _stage_fixture(tmp_path)
    post_path = Path(staged["post_path"])
    manifest_path = Path(staged["manifest_path"])
    assert post_path.exists()
    frontmatter = post_path.read_text(encoding="utf-8").split("---", 2)[1]
    data = yaml.safe_load(frontmatter)
    assert data["title"] == "Publication Smoke Test Article"
    assert data["schema_version"] == 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["smoke-test-ci-fixture"] == "_smoke-test.md"


def test_stage_fixture_stages_a_first_party_local_hero_image(tmp_path: Path) -> None:
    """The frontend rejects remote hero images in JSON-LD, so the fixture must
    reference a staged local asset (`~/assets/images/...`), like real posts."""
    staged = _stage_fixture(tmp_path)
    image_path = Path(staged["image_path"])
    assert image_path == tmp_path / "src" / "assets" / "images" / "_smoke-test.png"
    assert image_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    frontmatter = (
        Path(staged["post_path"]).read_text(encoding="utf-8").split("---", 2)[1]
    )
    assert yaml.safe_load(frontmatter)["image"] == "~/assets/images/_smoke-test.png"


def test_cleanup_fixture_removes_the_staged_image(tmp_path: Path) -> None:
    staged = _stage_fixture(tmp_path)
    _cleanup_fixture(tmp_path, staged)
    assert not Path(staged["image_path"]).exists()
    assert not Path(staged["post_path"]).exists()


def test_use_local_fixture_image_fails_loudly_when_the_line_is_missing() -> None:
    with pytest.raises(ValueError, match="image line not found"):
        _use_local_fixture_image(
            "---\ntitle: x\nimage: https://other.test/a.jpg\n---\n"
        )


def test_stage_fixture_failure_writes_summary(tmp_path: Path) -> None:
    posts_dir = tmp_path / "src" / "content" / "posts"
    posts_dir.mkdir(parents=True)
    (posts_dir / "refinery_manifest.json").write_text("[]", encoding="utf-8")
    summary_path = tmp_path / "summary.json"
    summary = run_frontend_publication_validation(
        tmp_path,
        summary_output_path=summary_path,
        command_runner=None,
    )
    assert summary.success is False
    assert summary.overall_failure_class == "sidecar_missing_or_malformed"
    assert summary.checks[0].name == "stage_fixture"
    persisted = json.loads(summary_path.read_text(encoding="utf-8"))
    assert persisted["success"] is False


def test_record_check_stdout_stderr_and_failure(tmp_path: Path) -> None:
    def runner(
        command: list[str], cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="out", stderr="err")

    result = _record_check("lint", ["npm", "run", "lint"], tmp_path, runner)
    assert result.success is False
    assert result.stdout == "out"
    assert result.stderr == "err"
    assert result.returncode == 1
    assert result.failure_class is not None


def test_run_current_state_without_post_path(tmp_path: Path) -> None:
    posts_dir = tmp_path / "src" / "content" / "posts"
    posts_dir.mkdir(parents=True)

    def runner(
        command: list[str], cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    summary = run_frontend_publication_validation(
        tmp_path,
        command_runner=runner,
        stage_fixture=False,
        install_dependencies=False,
    )
    assert summary.success is True
    assert summary.artifacts["validation_mode"] == "current_state"
    assert [check.name for check in summary.checks] == [
        "sync_hero_placeholders",
        "publish_image_derivatives",
        "lint",
        "validate_content",
        "build",
        "test_dist",
        "test_audit",
    ]


def test_validate_post_frontmatter_fast_rejects_null_source_date(
    tmp_path: Path,
) -> None:
    """2026-08-12 regression: sources[].date: null passed the backend but the
    frontend Zod schema (z.string().optional()) rejects it, aborting
    publication after the full build. The fast check must catch it."""
    from news_collector.logic.workflows.frontend_publication_validation import (
        validate_post_frontmatter_fast,
    )

    post = tmp_path / "post.md"
    post.write_text(
        "---\n"
        "title: Un modelo de IA realizó más de 17 500 acciones\n"
        "schema_version: 2\n"
        "date: 2026-08-12\n"
        "author: Noticiencias AI\n"
        "categories:\n"
        "  - Tecnología\n"
        "tags:\n"
        "  - ia\n"
        "excerpt: Un resumen suficientemente largo para el schema\n"
        "image: ~/assets/images/example.webp\n"
        "image_alt: Ilustración de ejemplo\n"
        "sources:\n"
        "  - title: Fuente original\n"
        "    url: https://example.com/fuente\n"
        "    publisher: Ejemplo\n"
        "    date: null\n"
        "summary_points:\n"
        "  - Punto uno\n"
        "fact_check:\n"
        "  - label: Afirmación\n"
        "    status: confirmed\n"
        "why_it_matters:\n"
        "  - Importa porque sí\n"
        "confidence: Alta\n"
        "---\n",
        encoding="utf-8",
    )

    ok, failure_class, error = validate_post_frontmatter_fast(post)
    assert ok is False
    assert failure_class == "taxonomy_contract_violation"
    assert "sources[0].date is null" in error


def test_validate_post_frontmatter_fast_accepts_omitted_date(tmp_path: Path) -> None:
    from news_collector.logic.workflows.frontend_publication_validation import (
        validate_post_frontmatter_fast,
    )

    post = tmp_path / "post.md"
    post.write_text(
        "---\n"
        "title: Un modelo de IA realizó más de 17 500 acciones\n"
        "schema_version: 2\n"
        "date: 2026-08-12\n"
        "author: Noticiencias AI\n"
        "categories:\n"
        "  - Tecnología\n"
        "tags:\n"
        "  - ia\n"
        "excerpt: Un resumen suficientemente largo para el schema\n"
        "image: ~/assets/images/example.webp\n"
        "image_alt: Ilustración de ejemplo\n"
        "sources:\n"
        "  - title: Fuente original\n"
        "    url: https://example.com/fuente\n"
        "    publisher: Ejemplo\n"
        "summary_points:\n"
        "  - Punto uno\n"
        "  - Punto dos\n"
        "glossary:\n"
        "  - term: IA\n"
        "    definition: Inteligencia artificial\n"
        "fact_check:\n"
        "  - label: Afirmación\n"
        "    status: confirmed\n"
        "why_it_matters:\n"
        "  - Importa porque sí\n"
        "confidence: Alta\n"
        "---\n",
        encoding="utf-8",
    )

    ok, failure_class, error = validate_post_frontmatter_fast(post)
    assert ok is True, error
    assert failure_class is None


def test_validate_post_frontmatter_fast_missing_file(tmp_path: Path) -> None:
    from news_collector.logic.workflows.frontend_publication_validation import (
        validate_post_frontmatter_fast,
    )

    ok, failure_class, _ = validate_post_frontmatter_fast(tmp_path / "missing.md")
    assert ok is False
    assert failure_class == "sidecar_missing_or_malformed"


def test_classify_failure_ignores_tag_check_noise_from_other_lint_failures() -> None:
    """A doc-drift failure must not be reported as a taxonomy violation just
    because lint output echoes `npm run check:tags` and its warning banner."""
    output = (
        "> npm run check:tags\n"
        "[check:tags] 1 post(s) have tag warnings:\n"
        "[check:tags] OK — 38 posts checked, no tag errors found.\n"
        "[check:doc-drift] 1 doc(s) not found:\n  • CONTRIBUTING.md\n"
    )
    assert _classify_failure("lint", output) == "schema_mismatch"


def test_classify_failure_real_tag_errors_still_taxonomy() -> None:
    assert _classify_failure("lint", "[check:tags] 2 post(s) have tag errors:") == (
        "taxonomy_contract_violation"
    )


def test_hung_check_fails_the_gate_with_a_timeout_cause(tmp_path):
    """Plan 246: TimeoutExpired is a failed check, never an unbounded wait."""
    seen: list[tuple[str, float]] = []

    def runner(command: list[str], cwd: Path, timeout: float):
        seen.append((command[-1], timeout))
        if command[-1] == "build":
            # Builds the exception object only; nothing is executed.
            raise subprocess.TimeoutExpired(  # nosemgrep
                cmd=command, timeout=timeout, stderr=b".."
            )
        # A result object for the fake runner; nothing is executed.
        return subprocess.CompletedProcess(  # nosemgrep
            command, 0, stdout="", stderr=""
        )

    summary = fpv.run_frontend_publication_validation(
        tmp_path,
        command_runner=runner,
        stage_fixture=False,
        install_dependencies=True,
    )

    assert summary.success is False
    assert summary.overall_failure_class == "frontend_check_timeout"
    build = summary.checks[-1]
    assert build.name == "build"
    assert build.failure_class == "frontend_check_timeout"
    assert "timeout: npm run build exceeded 3600s" in build.stderr
    timeouts = dict(seen)
    assert timeouts["--legacy-peer-deps"] == 3600  # npm ci
    assert timeouts["lint"] == fpv.DEFAULT_CHECK_TIMEOUT_SECONDS


def test_default_runner_passes_the_timeout_to_subprocess(tmp_path, monkeypatch):
    captured = {}

    def fake_run(*args, **kwargs):
        captured.update(kwargs)
        # A result object for the fake subprocess.run; nothing is executed.
        return subprocess.CompletedProcess(  # nosemgrep
            args[0], 0, stdout="", stderr=""
        )

    monkeypatch.setattr(fpv.subprocess, "run", fake_run)
    fpv._default_command_runner(["npm", "run", "lint"], tmp_path, 42)

    assert captured["timeout"] == 42


def test_audit_suite_names_do_not_trigger_article_repair():
    from types import SimpleNamespace

    from news_collector.logic.workflows.target_repo_publication import (
        _summarize_validation_failure,
    )

    output = (
        "FAIL tests/taxonomy-copy.test.ts\n" * 12
        + "\x1b[31mError\x1b[22m: Unknown system error -122, write"
    )
    assert _classify_failure("test_audit", output) == "frontend_audit_failure"
    check = SimpleNamespace(name="test_audit", success=False, stderr=output)
    summary = SimpleNamespace(success=False, checks=[check])
    assert _summarize_validation_failure(summary) == (
        "test_audit: Error: Unknown system error -122, write"
    )


def test_audit_uses_private_scratch_and_cleans_up_on_failure(tmp_path, monkeypatch):
    def run(command, **kwargs):
        nonlocal scratch
        scratch = Path(kwargs["env"]["TMPDIR"])
        assert scratch.is_relative_to(tmp_path)
        assert scratch.is_dir()
        return subprocess.CompletedProcess(command, 1)

    scratch = None
    monkeypatch.setattr(subprocess, "run", run)
    fpv._default_command_runner(["npm", "run", "test:audit"], tmp_path, 42)
    assert not scratch.exists()
