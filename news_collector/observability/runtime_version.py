"""Lightweight, subprocess-free runtime commit resolution (Plan 268).

Resolves the checked-out Git HEAD commit SHA once per process directly from
``.git`` metadata (supporting branch refs, detached HEAD checkouts like
``_deploy``, worktree ``.git`` pointer files, and ``packed-refs``). Strictly
total: returns ``None`` cleanly when ``.git`` metadata is absent, unreadable,
or malformed (e.g. slim containers, permission errors, corrupt bytes).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]


def _is_dir_safe(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _is_file_safe(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _resolve_safe(path: Path) -> Path | None:
    try:
        return path.resolve()
    except OSError:
        return None


def _read_text_safe(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _resolve_git_dir(repo_root: Path) -> Path | None:
    dot_git = repo_root / ".git"
    if _is_dir_safe(dot_git):
        return dot_git
    if not _is_file_safe(dot_git):
        return None
    raw = _read_text_safe(dot_git)
    if raw is None:
        return None
    line = raw.strip()
    if not line.startswith("gitdir:"):
        return None
    target_str = line[len("gitdir:") :].strip()
    if not target_str:
        return None
    target = Path(target_str)
    return target if target.is_absolute() else _resolve_safe(repo_root / target)


def _resolve_common_dir(git_dir: Path) -> Path:
    commondir_file = git_dir / "commondir"
    if not _is_file_safe(commondir_file):
        return git_dir
    raw = _read_text_safe(commondir_file)
    if raw is None:
        return git_dir
    rel = raw.strip()
    if not rel:
        return git_dir
    target = Path(rel)
    if target.is_absolute():
        return target
    return _resolve_safe(git_dir / target) or git_dir


def _read_packed_ref(common_dir: Path, ref_name: str) -> str | None:
    packed = common_dir / "packed-refs"
    if not _is_file_safe(packed):
        return None
    raw_text = _read_text_safe(packed)
    if raw_text is None:
        return None
    for raw in raw_text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "^")):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1] == ref_name and _HEX_SHA_RE.match(parts[0]):
            return parts[0].lower()
    return None


def resolve_git_commit(repo_root: Path) -> str | None:
    """Resolve the 40-char lowercase Git commit SHA for ``repo_root``, or ``None``."""
    git_dir = _resolve_git_dir(repo_root)
    if git_dir is None:
        return None
    head_file = git_dir / "HEAD"
    if not _is_file_safe(head_file):
        return None
    raw_head = _read_text_safe(head_file)
    if raw_head is None:
        return None
    head = raw_head.strip()
    if _HEX_SHA_RE.match(head):
        return head.lower()
    if not head.startswith("ref:"):
        return None
    ref_name = head[len("ref:") :].strip()
    if not ref_name:
        return None
    common_dir = _resolve_common_dir(git_dir)
    for base in (git_dir, common_dir):
        ref_file = base / ref_name
        if _is_file_safe(ref_file):
            raw_sha = _read_text_safe(ref_file)
            if raw_sha is None:
                return None
            sha = raw_sha.strip()
            return sha.lower() if _HEX_SHA_RE.match(sha) else None
    return _read_packed_ref(common_dir, ref_name)


@lru_cache(maxsize=1)
def get_runtime_commit() -> str | None:
    """Cached process-level Git commit SHA for the running backend checkout."""
    return resolve_git_commit(_DEFAULT_REPO_ROOT)
