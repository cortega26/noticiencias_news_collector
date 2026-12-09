#!/usr/bin/env python3
"""Plan 252: sync the registry of published posts from a frontend checkout.

Every publication run already does this from its own clone; run it by hand
once after deploying plan 252 (backfill) or whenever the registry must match
``main`` before the next run:

    git -C ../noticiencias pull --ff-only
    make published-registry-sync ARGS="--posts-dir ../noticiencias/src/content/posts"

The registry mirrors the checkout (a post missing from it is dropped), so a
checkout whose HEAD is not ``origin/main`` is refused.
"""

from __future__ import annotations

import argparse
import subprocess  # nosec B404 - fixed git argv, no shell
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from news_collector.logic.workflows.published_coverage import (  # noqa: E402
    load_registry,
    sync_published_posts,
)
from news_collector.storage.database import get_database_manager  # noqa: E402

DEFAULT_POSTS_DIR = Path("temp/target/src/content/posts")


def _git(posts_dir: Path, *args: str) -> str:
    return subprocess.run(  # nosec B603 B607 - fixed git argv
        ["git", "-C", str(posts_dir), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout.strip()


def off_main_reason(posts_dir: Path) -> str | None:
    """Why ``posts_dir`` is not a checkout of ``origin/main``, or None."""
    try:
        head = _git(posts_dir, "rev-parse", "HEAD")
        main = _git(posts_dir, "rev-parse", "origin/main")
    except (OSError, subprocess.SubprocessError) as exc:
        return f"no es un checkout git con origin/main ({exc})"
    if head != main:
        return f"HEAD {head[:8]} no es origin/main {main[:8]}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--posts-dir", type=Path, default=DEFAULT_POSTS_DIR)
    args = parser.parse_args(argv)
    if not args.posts_dir.is_dir():
        print(f"No existe {args.posts_dir}: indica --posts-dir", file=sys.stderr)
        return 2
    reason = off_main_reason(args.posts_dir)
    if reason:
        print(
            f"{args.posts_dir}: {reason}. Actualiza main (git pull) y reintenta.",
            file=sys.stderr,
        )
        return 1
    db = get_database_manager()
    try:
        count = sync_published_posts(db, args.posts_dir)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    with_doi = sum(1 for post in load_registry(db) if post.dois)
    print(f"Registro sincronizado: {count} posts en main, {with_doi} con DOI primario.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
