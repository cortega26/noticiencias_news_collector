from __future__ import annotations

from pathlib import Path

import git

from news_collector.logic.workflows import published_content


def _init_repo(path: Path, remote_url: str) -> git.Repo:
    repo = git.Repo.init(path)
    repo.create_remote("origin", remote_url)
    return repo


def _write_post(
    posts_dir: Path, name: str, frontmatter: str, body: str = "Body"
) -> Path:
    posts_dir.mkdir(parents=True, exist_ok=True)
    file_path = posts_dir / name
    file_path.write_text(f"---\n{frontmatter}\n---\n\n{body}\n", encoding="utf-8")
    return file_path


class _FakeResponse:
    def __init__(self, payload, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_read_published_article_supports_numeric_and_string_refinery_ids(
    tmp_path: Path,
):
    numeric_post = _write_post(
        tmp_path,
        "2026-01-01-numeric.md",
        'title: "Numeric"\nrefinery_id: "123"',
    )
    string_post = _write_post(
        tmp_path,
        "2026-01-02-string.md",
        "title: String\nrefinery_id: A Massive Star Suddenly Vanished and Left a Black Hole Behind",
    )
    missing_id_post = _write_post(
        tmp_path,
        "2026-01-03-missing.md",
        'title: "Missing"',
    )

    numeric_record = published_content.read_published_article(numeric_post)
    string_record = published_content.read_published_article(string_post)
    missing_id_record = published_content.read_published_article(missing_id_post)

    assert numeric_record.refinery_id == "123"
    assert string_record.refinery_id == (
        "A Massive Star Suddenly Vanished and Left a Black Hole Behind"
    )
    assert missing_id_record.refinery_id is None


def test_parse_frontmatter_text_ignores_body_content(tmp_path: Path):
    article = _write_post(
        tmp_path,
        "2026-02-16-black-hole.md",
        "title: Stable metadata\nrefinery_id: visible-id",
        body=(
            "Paragraph.\n\n"
            "refinery_id: this value belongs to the body and must not leak into the UI.\n"
        ),
    )

    parsed = published_content.parse_frontmatter_file(article)
    record = published_content.read_published_article(article)

    assert parsed["refinery_id"] == "visible-id"
    assert record.refinery_id == "visible-id"


def test_resolve_published_content_snapshot_prefers_verified_local_checkout(
    tmp_path: Path,
):
    collector_repo_root = tmp_path / "collector"
    collector_repo_root.mkdir()

    frontend_repo = tmp_path / "noticiencias"
    _init_repo(frontend_repo, "https://github.com/cortega26/noticiencias.git")
    frontend_posts = frontend_repo / "src/content/posts"
    _write_post(
        frontend_posts, "2026-03-27-live.md", 'title: "Frontend"\nrefinery_id: "27"'
    )
    _write_post(
        frontend_posts, "2026-03-26-live.md", 'title: "Frontend 2"\nrefinery_id: "26"'
    )

    clone_repo = tmp_path / "temp-target"
    _init_repo(clone_repo, "https://github.com/cortega26/noticiencias.git")
    clone_posts = clone_repo / "src/content/posts"
    _write_post(
        clone_posts, "2026-02-18-stale.md", 'title: "Stale"\nrefinery_id: "849"'
    )

    snapshot = published_content.resolve_published_content_snapshot(
        target_repo_url="https://github.com/cortega26/noticiencias.git",
        collector_repo_root=collector_repo_root,
        temp_target_dir=clone_repo,
        refresh_clone=False,
        # Prefer the verified local checkout deterministically — the
        # sibling scan (parent_dir.iterdir()) order is filesystem-dependent
        # and CI may surface the temp clone first (2026-08-12).
        extra_candidates=[frontend_repo],
    )

    assert snapshot.source_label == "Checkout local verificado del frontend"
    assert snapshot.repo_root == frontend_repo.resolve()
    assert len(snapshot.articles) == 2


def test_fetch_frontend_pr_check_health_requires_green_frontend_workflows(
    monkeypatch,
):
    responses = [
        _FakeResponse(
            {
                "state": "open",
                "mergeable_state": "clean",
                "head": {"sha": "abc123", "ref": "content/update-laser"},
            }
        ),
        _FakeResponse(
            {
                "workflow_runs": [
                    {
                        "name": "Content Guard",
                        "status": "completed",
                        "conclusion": "success",
                    },
                    {
                        "name": "Deploy to GitHub Pages",
                        "status": "completed",
                        "conclusion": "success",
                    },
                ]
            }
        ),
    ]

    def fake_get(*_args, **_kwargs):
        return responses.pop(0)

    monkeypatch.setattr(published_content.requests, "get", fake_get)

    status = published_content.fetch_frontend_pr_check_health(
        target_repo_url="https://github.com/cortega26/noticiencias.git",
        pr_url="https://github.com/cortega26/noticiencias/pull/96",
        github_token="token",
    )

    assert status is not None
    assert status.pr_number == 96
    assert status.head_sha == "abc123"
    assert status.workflow_conclusions == {
        "Content Guard": "success",
        "Deploy to GitHub Pages": "success",
    }
    assert status.is_publish_ready is True


def test_fetch_frontend_pr_check_health_stays_pending_until_all_required_workflows_finish(
    monkeypatch,
):
    responses = [
        _FakeResponse(
            {
                "state": "open",
                "mergeable_state": "clean",
                "head": {"sha": "abc123", "ref": "content/update-laser"},
            }
        ),
        _FakeResponse(
            {
                "workflow_runs": [
                    {
                        "name": "Content Guard",
                        "status": "completed",
                        "conclusion": "success",
                    },
                    {
                        "name": "Deploy to GitHub Pages",
                        "status": "in_progress",
                        "conclusion": None,
                    },
                ]
            }
        ),
    ]

    def fake_get(*_args, **_kwargs):
        return responses.pop(0)

    monkeypatch.setattr(published_content.requests, "get", fake_get)

    status = published_content.fetch_frontend_pr_check_health(
        target_repo_url="https://github.com/cortega26/noticiencias.git",
        pr_url="https://github.com/cortega26/noticiencias/pull/96",
    )

    assert status is not None
    assert status.workflow_conclusions["Content Guard"] == "success"
    assert status.workflow_conclusions["Deploy to GitHub Pages"] == "pending"
    assert status.is_publish_ready is False


def test_resolve_published_content_snapshot_refreshes_clone_when_no_local_checkout(
    tmp_path: Path, monkeypatch
):
    collector_repo_root = tmp_path / "collector"
    collector_repo_root.mkdir()
    temp_target_dir = tmp_path / "temp-target"

    def fake_refresh(*, target_repo_url: str, target_dir: Path, github_token: str = ""):
        _init_repo(target_dir, target_repo_url)
        _write_post(
            target_dir / "src/content/posts",
            "2026-02-18-article-849.md",
            'title: "Durable storage"\nrefinery_id: "849"',
        )
        return target_dir, "Clon temporal actualizado desde origin"

    monkeypatch.setattr(
        published_content, "refresh_published_target_clone", fake_refresh
    )

    snapshot = published_content.resolve_published_content_snapshot(
        target_repo_url="https://github.com/cortega26/noticiencias.git",
        collector_repo_root=collector_repo_root,
        temp_target_dir=temp_target_dir,
        refresh_clone=True,
        extra_candidates=[collector_repo_root],
    )

    assert snapshot.source_label == "Clon temporal actualizado desde origin"
    assert snapshot.repo_root == temp_target_dir.resolve()
    assert len(snapshot.articles) == 1


def test_resolve_published_content_snapshot_prefers_remote_clone_when_requested(
    tmp_path: Path, monkeypatch
):
    collector_repo_root = tmp_path / "collector"
    collector_repo_root.mkdir()

    frontend_repo = tmp_path / "noticiencias"
    _init_repo(frontend_repo, "https://github.com/cortega26/noticiencias.git")
    _write_post(
        frontend_repo / "src/content/posts",
        "2026-03-27-local.md",
        'title: "Local"\nrefinery_id: "27"',
    )

    temp_target_dir = tmp_path / "temp-target"

    def fake_refresh(*, target_repo_url: str, target_dir: Path, github_token: str = ""):
        _init_repo(target_dir, target_repo_url)
        _write_post(
            target_dir / "src/content/posts",
            "2026-03-27-remote.md",
            'title: "Remote"\nrefinery_id: "99"',
        )
        return target_dir, "Clon temporal actualizado desde origin"

    monkeypatch.setattr(
        published_content, "refresh_published_target_clone", fake_refresh
    )

    snapshot = published_content.resolve_published_content_snapshot(
        target_repo_url="https://github.com/cortega26/noticiencias.git",
        collector_repo_root=collector_repo_root,
        temp_target_dir=temp_target_dir,
        refresh_clone=True,
        prefer_remote_checkout=True,
        extra_candidates=[frontend_repo],
    )

    assert snapshot.source_label == "Clon temporal actualizado desde origin"
    assert snapshot.repo_root == temp_target_dir.resolve()
    assert [article.file_name for article in snapshot.articles] == [
        "2026-03-27-remote.md"
    ]


def test_prune_hero_placeholder_allowlist_for_post_is_noop_without_allowlist(
    tmp_path: Path,
):
    repo_root = tmp_path / "frontend"
    post_file = _write_post(
        repo_root / "src/content/posts",
        "2026-04-02-live.md",
        'title: "Live"\nimage: "~/assets/images/default.png"',
    )

    changed = published_content.prune_hero_placeholder_allowlist_for_post(
        repo_root, post_file
    )

    assert changed is False
