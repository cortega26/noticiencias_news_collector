"""Unit tests for subprocess-free runtime Git commit resolution (Plan 268)."""

from __future__ import annotations

from pathlib import Path

from news_collector.observability.runtime_version import (
    get_runtime_commit,
    resolve_git_commit,
)

SHA_A = "a" * 40
SHA_B = "b1c2d3e4f5" * 4


def test_resolve_git_commit_detached_head(tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text(SHA_B.upper() + "\n", encoding="utf-8")

    assert resolve_git_commit(tmp_path) == SHA_B


def test_resolve_git_commit_loose_branch_ref(tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git_dir / "refs" / "heads" / "main").write_text(SHA_A + "\n", encoding="utf-8")

    assert resolve_git_commit(tmp_path) == SHA_A


def test_resolve_git_commit_packed_refs_fallback(tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/release\n", encoding="utf-8")
    (git_dir / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled\n"
        f"{SHA_A} refs/tags/v1\n"
        f"^{SHA_A}\n"
        f"{SHA_B} refs/heads/release\n",
        encoding="utf-8",
    )

    assert resolve_git_commit(tmp_path) == SHA_B


def test_resolve_git_commit_worktree_gitdir_and_commondir(tmp_path: Path) -> None:
    common = tmp_path / "main-repo" / ".git"
    wt_gitdir = common / "worktrees" / "wt1"
    wt_root = tmp_path / "wt1"
    (common / "refs" / "heads").mkdir(parents=True)
    wt_gitdir.mkdir(parents=True)
    wt_root.mkdir()

    (wt_root / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (wt_gitdir / "HEAD").write_text("ref: refs/heads/feature\n", encoding="utf-8")
    (common / "refs" / "heads" / "feature").write_text(SHA_B + "\n", encoding="utf-8")

    assert resolve_git_commit(wt_root) == SHA_B


def test_resolve_git_commit_missing_or_invalid_returns_none(tmp_path: Path) -> None:
    assert resolve_git_commit(tmp_path) is None

    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("not-a-sha-or-ref\n", encoding="utf-8")
    assert resolve_git_commit(tmp_path) is None

    (git_dir / "HEAD").write_text("ref: refs/heads/missing\n", encoding="utf-8")
    assert resolve_git_commit(tmp_path) is None


def test_resolve_git_commit_relative_worktree_gitdir(tmp_path: Path) -> None:
    common = tmp_path / "main-repo" / ".git"
    wt_gitdir = common / "worktrees" / "wt2"
    wt_root = tmp_path / "wt2"
    (common / "refs" / "heads").mkdir(parents=True)
    wt_gitdir.mkdir(parents=True)
    wt_root.mkdir()

    (wt_root / ".git").write_text(
        "gitdir: ../main-repo/.git/worktrees/wt2\n", encoding="utf-8"
    )
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (wt_gitdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (common / "refs" / "heads" / "main").write_text(SHA_A + "\n", encoding="utf-8")

    assert resolve_git_commit(wt_root) == SHA_A


def test_resolve_git_commit_handles_empty_gitdir_bad_utf8_and_permission_error(
    tmp_path: Path,
) -> None:
    # Empty gitdir pointer must never resolve to repo_root.
    empty_wt = tmp_path / "empty_wt"
    empty_wt.mkdir()
    (empty_wt / ".git").write_text("gitdir:   \n", encoding="utf-8")
    assert resolve_git_commit(empty_wt) is None

    # Invalid UTF-8 bytes in HEAD / .git must return None instead of raising.
    bad_utf8 = tmp_path / "bad_utf8"
    (bad_utf8 / ".git").mkdir(parents=True)
    (bad_utf8 / ".git" / "HEAD").write_bytes(b"\xff\xfe\xfd")
    assert resolve_git_commit(bad_utf8) is None

    # Unreadable directory (PermissionError on is_file / is_dir) must return None.
    locked = tmp_path / "locked"
    (locked / ".git").mkdir(parents=True)
    (locked / ".git" / "HEAD").write_text(SHA_A + "\n", encoding="utf-8")
    (locked / ".git").chmod(0o000)
    try:
        assert resolve_git_commit(locked) is None
    finally:
        (locked / ".git").chmod(0o700)


def test_resolve_git_commit_defensive_branches(tmp_path: Path, monkeypatch) -> None:
    from news_collector.observability import runtime_version as rv

    # Non-gitdir .git file and unreadable .git file
    non_gitdir = tmp_path / "non_gitdir"
    non_gitdir.mkdir()
    (non_gitdir / ".git").write_text("something else\n", encoding="utf-8")
    assert resolve_git_commit(non_gitdir) is None

    bad_dot_git = tmp_path / "bad_dot_git"
    bad_dot_git.mkdir()
    (bad_dot_git / ".git").write_bytes(b"\xff\xfe")
    assert resolve_git_commit(bad_dot_git) is None

    # Empty ref: line
    empty_ref = tmp_path / "empty_ref"
    (empty_ref / ".git").mkdir(parents=True)
    (empty_ref / ".git" / "HEAD").write_text("ref:   \n", encoding="utf-8")
    assert resolve_git_commit(empty_ref) is None

    # Unreadable loose ref file
    bad_ref = tmp_path / "bad_ref"
    (bad_ref / ".git" / "refs" / "heads").mkdir(parents=True)
    (bad_ref / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (bad_ref / ".git" / "refs" / "heads" / "main").write_bytes(b"\xff\xfe")
    assert resolve_git_commit(bad_ref) is None

    # Empty commondir, absolute commondir, and bad UTF-8 commondir / packed-refs
    common = tmp_path / "abs_common"
    (common / "refs" / "heads").mkdir(parents=True)
    (common / "refs" / "heads" / "abs").write_text(SHA_A + "\n", encoding="utf-8")
    wt = tmp_path / "wt_abs"
    (wt / ".git").mkdir(parents=True)
    (wt / ".git" / "HEAD").write_text("ref: refs/heads/abs\n", encoding="utf-8")
    (wt / ".git" / "commondir").write_text(str(common) + "\n", encoding="utf-8")
    assert resolve_git_commit(wt) == SHA_A

    (wt / ".git" / "commondir").write_text("   \n", encoding="utf-8")
    assert resolve_git_commit(wt) is None

    (wt / ".git" / "commondir").write_bytes(b"\xff\xfe")
    (wt / ".git" / "packed-refs").write_bytes(b"\xff\xfe")
    assert resolve_git_commit(wt) is None

    # Direct OSError paths in _is_dir_safe and _resolve_safe
    def _raise_oserror(self: Path):
        raise OSError("boom")

    monkeypatch.setattr(Path, "is_dir", _raise_oserror)
    assert rv._is_dir_safe(tmp_path) is False
    monkeypatch.setattr(Path, "resolve", _raise_oserror)
    assert rv._resolve_safe(tmp_path) is None


def test_get_runtime_commit_returns_hex_sha_for_checkout() -> None:
    commit = get_runtime_commit()
    assert isinstance(commit, str)
    assert len(commit) == 40
    assert all(ch in "0123456789abcdef" for ch in commit)
    assert get_runtime_commit() == commit
