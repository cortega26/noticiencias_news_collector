#!/usr/bin/env python3
"""Plan 252: sync the registry of published posts from a frontend checkout.

Every publication run already does this from its own clone; run it by hand
once after deploying plan 252 (backfill) or whenever the registry must match
``main`` before the next run:

    make published-registry-sync ARGS="--posts-dir ../noticiencias/src/content/posts"
"""

from __future__ import annotations

import argparse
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--posts-dir", type=Path, default=DEFAULT_POSTS_DIR)
    args = parser.parse_args(argv)
    if not args.posts_dir.is_dir():
        print(f"No existe {args.posts_dir}: indica --posts-dir", file=sys.stderr)
        return 2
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
