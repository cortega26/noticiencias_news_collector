"""Primary-source gate: classifier decisions and the publish-time hold."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import ANY, MagicMock

import pytest

from news_collector.logic.workflows import target_repo_publication
from news_collector.logic.workflows.primary_source_gate import primary_source_verdict
from news_collector.logic.workflows.target_repo_publication import (
    PublicationDeps,
    PublicationRequest,
    TargetRepoPublicationWorkflow,
)


def _post(sources_yaml: str) -> str:
    return (
        "---\n"
        "title: 'Prueba'\n"
        "schema_version: 2\n"
        "sources:\n"
        f"{sources_yaml}"
        "---\n"
        "Cuerpo del artículo.\n"
    )


def _source(url: str, extra: str = "") -> str:
    return f"  - title: 'Fuente'\n    url: '{url}'\n{extra}"


@pytest.mark.parametrize(
    "url",
    [
        "https://biorxiv.org/content/10.64898/2026.11.04.764147v1?rss",
        "https://pubmed.ncbi.nlm.nih.gov/42912137/",
        "https://www.science.org/doi/10.1126/science.ady8560",
        "https://www.nature.com/articles/s41586-026-00001-1",
        "https://www.nasa.gov/missions/artemis",
        "https://www.uchile.edu/investigacion",
        "https://doi.org/10.15184/aqy.2026.10439",
    ],
)
def test_primary_hosts_pass(url: str) -> None:
    verdict = primary_source_verdict(_post(_source(url)))
    assert verdict.ok, verdict.reason


@pytest.mark.parametrize(
    "url",
    [
        "https://statnews.com/2026/11/02/three-parent-ivf",
        "https://the-decoder.com/gpt-6-astra",
        "https://arstechnica.com/science/2026/11/astronomers",
        "https://sciencenews.org/article/evidence-dinosaur-blood",
        "https://scientificamerican.com/article/incan-children",
    ],
)
def test_news_hosts_do_not_pass(url: str) -> None:
    verdict = primary_source_verdict(_post(_source(url)))
    assert not verdict.ok


def test_news_only_post_is_held() -> None:
    post = _post(
        _source("https://statnews.com/2026/11/02/a")
        + _source("https://arstechnica.com/science/2026/11/b")
    )
    verdict = primary_source_verdict(post)
    assert not verdict.ok
    assert "statnews.com" in verdict.reason


def test_one_primary_source_among_news_passes() -> None:
    post = _post(
        _source("https://scientificamerican.com/article/x")
        + _source("https://www.cambridge.org/core/journals/antiquity/x")
    )
    assert primary_source_verdict(post).ok


def test_role_primary_passes_even_without_known_host() -> None:
    post = _post(_source("https://example.org/report", "    role: primary\n"))
    assert primary_source_verdict(post).ok


def test_doi_field_passes_without_role() -> None:
    post = _post(_source("https://example.org/paper", "    doi: '10.1000/xyz123'\n"))
    assert primary_source_verdict(post).ok


def test_missing_frontmatter_is_held_fail_closed() -> None:
    assert not primary_source_verdict("Sin frontmatter\n").ok


def test_malformed_yaml_is_held_fail_closed() -> None:
    post = "---\nsources: [unclosed\n---\nCuerpo\n"
    assert not primary_source_verdict(post).ok


def test_empty_sources_are_held() -> None:
    assert not primary_source_verdict(_post("")).ok


def test_source_without_url_is_held() -> None:
    post = _post("  - title: 'Sin enlace'\n")
    assert not primary_source_verdict(post).ok


def test_lookalike_host_does_not_match_suffix() -> None:
    # "sciencenews.org" must not match "science.org".
    assert not primary_source_verdict(
        _post(_source("https://sciencenews.org/article/x"))
    ).ok


def _request(tmp_path: Path, refined_content: str) -> PublicationRequest:
    target_dir = tmp_path / "target"
    (target_dir / "src/content/posts").mkdir(parents=True)
    return PublicationRequest(
        article={"id": "42", "url": "https://example.com/a"},
        article_id="42",
        numeric_id=42,
        output_filename="2026-12-01-prueba.md",
        refined_content=refined_content,
        grounding_notes="notas",
        target_repo_obj=MagicMock(),
        target_dir=target_dir,
        attempts_dir=tmp_path / "attempts",
    )


def test_publish_holds_news_only_post_before_any_side_effect(tmp_path: Path) -> None:
    refined = _post(_source("https://statnews.com/2026/11/02/a"))
    deps = PublicationDeps(
        writer=MagicMock(),
        git=MagicMock(),
        pr_orchestrator=MagicMock(),
        db=MagicMock(),
    )
    stages: list[tuple[str, bool]] = []

    # The conftest seam passes every post by default; this test needs the real gate.
    seam = target_repo_publication.primary_source_verdict
    target_repo_publication.primary_source_verdict = primary_source_verdict
    try:
        outcome = TargetRepoPublicationWorkflow().publish(
            _request(tmp_path, refined),
            deps,
            lambda name, success, **_details: stages.append((name, success)),
        )
    finally:
        target_repo_publication.primary_source_verdict = seam

    assert outcome.success is False
    assert outcome.failure_class == "missing_primary_source"
    assert ("primary_source", False) in stages
    deps.git.create_branch.assert_not_called()
    deps.writer.write_article.assert_not_called()
    deps.db.mark_article_publishing.assert_not_called()
    deps.db.reject_article_editorially.assert_called_once_with(
        42, error_code="missing_primary_source", reason=ANY
    )


def test_engine_holds_before_the_image_step_and_leaves_the_pool(monkeypatch):
    """A held draft must not spend an image generation (plan 228 follow-up)."""
    from types import SimpleNamespace

    from news_collector.logic.workflows import primary_source_gate, refinery_engine

    monkeypatch.setattr(
        refinery_engine,
        "primary_source_verdict",
        primary_source_gate.primary_source_verdict,
    )
    rejections, stages = [], []
    engine = SimpleNamespace(
        _record_editorial_rejection=lambda *a: rejections.append(a),
        _last_blocked_error=None,
    )
    # Plan 241: the hold itself is shared with the early (pre-editor) hold.
    engine._hold_missing_primary_source = lambda article, reason, run: refinery_engine.RefineryEngine._hold_missing_primary_source(
        engine, article, reason, run
    )
    run = SimpleNamespace(
        record_stage=lambda *a, **k: stages.append((a, k)),
        persist_attempt=lambda ok: stages.append(("persist", ok)),
    )
    news_only = (
        "---\ntitle: T\nsources:\n  - title: Outlet\n"
        "    url: https://the-decoder.com/x/\n---\n\nCuerpo."
    )
    ok = refinery_engine.RefineryEngine._enforce_primary_source(
        engine, {"id": 8530}, news_only, run
    )
    assert ok is False
    assert rejections[0][:2] == ("8530", "missing_primary_source")
    assert engine._last_blocked_error["error_code"] == "missing_primary_source"
    with_primary = news_only.replace(
        "url: https://the-decoder.com/x/", "url: https://news.mit.edu/2026/x"
    )
    assert refinery_engine.RefineryEngine._enforce_primary_source(
        engine, {"id": 1}, with_primary, run
    )
