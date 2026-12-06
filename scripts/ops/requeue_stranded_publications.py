#!/usr/bin/env python3
"""Requeue publication runs that failed while resuming a sealed draft (plan 239).

A publication that waits for an image keeps its editorial draft sealed in a
``waiting_for_image`` checkpoint. If the run then fails while resuming (runs
222-241: the contract guard rejected the enriched snapshot), the run row is
``failed`` but the draft is intact, and the image reconciler, which only reads
``waiting_for_image`` rows, never retries it.

This script lists those stranded runs and, with ``--apply``, returns eligible
ones to ``waiting_for_image``. The running admin service's reconciler then
resumes each one with the exact sealed draft: no LLM call and no new evidence.
A run is eligible only when every checkpoint is still waiting (or succeeded),
the source article is unchanged, the article is not published, and no newer
run owns or already published the same article. The previous failure is kept
in ``run_metadata.requeues``.

Usage:
    python scripts/ops/requeue_stranded_publications.py [--run-id N ...] [--apply]

Exit codes: 0 when the pass completes (ineligible runs are a report), 1 when a
requested ``--run-id`` is not eligible or not found, so automation notices.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Sequence

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE_DIR not in sys.path:
    sys.path.append(BASE_DIR)

from news_collector.storage.database import DatabaseManager  # noqa: E402
from news_collector.storage.publication_checkpoint_repository import (  # noqa: E402
    PublicationCheckpointRepository,
    StrandedWaitDecision,
)

DEFAULT_REASON = "operator requeue of a sealed draft stranded by a resume failure"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Requeue publication runs that failed while resuming a sealed draft."
    )
    parser.add_argument(
        "--run-id",
        type=int,
        action="append",
        default=[],
        help="Limit to this run (repeatable). Default: every stranded run.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Requeue eligible runs. Without it the pass is read-only.",
    )
    parser.add_argument("--reason", default=DEFAULT_REASON)
    return parser


def _line(decision: StrandedWaitDecision, verb: str) -> str:
    ids = ",".join(decision.article_ids) or "-"
    return (
        f"run {decision.run_id} [{ids}] {verb}: {decision.reason} "
        f"(previous error: {decision.previous_error_code})"
    )


def _handle(
    repository: PublicationCheckpointRepository,
    run_id: int,
    decision: StrandedWaitDecision | None,
    *,
    apply: bool,
    reason: str,
) -> bool:
    """Report or requeue one run; return False when it could not be requeued."""
    if decision is None:
        print(f"run {run_id}: not a failed publication holding a waiting draft")
        return False
    if not decision.eligible:
        print(_line(decision, "SKIP"))
        return False
    if not apply:
        print(_line(decision, "ELIGIBLE (dry run)"))
        return True
    result = repository.requeue_stranded_wait(run_id, reason=reason)
    print(_line(result, "REQUEUED" if result.eligible else "SKIP"))
    return result.eligible


def run(
    repository: PublicationCheckpointRepository,
    run_ids: Sequence[int],
    *,
    apply: bool,
    reason: str,
) -> int:
    candidates = {d.run_id: d for d in repository.stranded_waits()}
    targets = list(run_ids) or sorted(candidates)
    if not targets:
        print("No stranded publication runs.")
    failed = [
        run_id
        for run_id in targets
        if not _handle(
            repository, run_id, candidates.get(run_id), apply=apply, reason=reason
        )
    ]
    # Ineligible runs found by a full scan are a report; an explicitly
    # requested run that cannot be requeued is an error the caller must see.
    return 1 if failed and run_ids else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    db = DatabaseManager()
    try:
        return run(
            PublicationCheckpointRepository(db),
            args.run_id,
            apply=args.apply,
            reason=args.reason,
        )
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
