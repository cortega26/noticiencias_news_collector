#!/usr/bin/env python3
"""Replay stored deploy evidence for attempts a failed check rejected (plan 243).

Before plan 243 a ``publish_complete`` callback could not complete an attempt
that a failed Content Guard run had rejected, nor one whose PR was edited
before the merge. The callbacks were stored (``webhook_receipts`` and
``webhook_pull_receipts``) and left the articles ``rejected`` although the
site serves them. This replays those stored receipts through the same
audited callback path, keeping the time each deploy was received.

Dry-run by default; ``--apply`` writes. Idempotent: a completed attempt
answers ``already_applied``. Exit 1 when an applied replay did not complete
its attempt.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BASE_DIR not in sys.path:
    sys.path.append(BASE_DIR)

from news_collector.contracts.webhook import (  # noqa: E402
    PublishCompleteEvent,
    parse_webhook_payload,
)
from news_collector.logic.workflows.publication_callbacks import (  # noqa: E402
    apply_publish_complete,
)
from news_collector.storage.database import DatabaseManager  # noqa: E402
from news_collector.storage.lifecycle_repository import (  # noqa: E402
    _pull_request_number,
    _rejected_by_check,
)
from news_collector.storage.models import (  # noqa: E402
    PublicationAttemptRecord,
    WebhookPullReceipt,
    WebhookReceipt,
)

PREFIX = "[replay-deploy-evidence]"


@dataclass(frozen=True)
class Candidate:
    attempt_id: int
    article_id: int
    refinery_id: str
    pull_request_number: int


@dataclass(frozen=True)
class StoredDeploy:
    delivery_key: str
    received_at: datetime | None
    event: PublishCompleteEvent


def _event_payload(raw: Any) -> dict[str, Any] | None:
    """Stored payloads are the event itself or a hosted-inbox envelope."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    inner = raw.get("payload")
    if "event" not in raw and isinstance(inner, dict):
        return inner
    return raw


def _as_deploy(raw: Any) -> PublishCompleteEvent | None:
    payload = _event_payload(raw)
    if not payload or payload.get("event") != "publish_complete":
        return None
    try:
        event = parse_webhook_payload(payload)
    except ValueError:
        return None
    return event if isinstance(event, PublishCompleteEvent) else None


def check_rejected_attempts(session: Any) -> list[Candidate]:
    """REJECTED attempts whose only rejection is a failed Content Guard run."""
    found = []
    attempts = session.query(PublicationAttemptRecord).filter_by(state="REJECTED")
    for attempt in attempts.all():
        number = _pull_request_number(attempt.pr_url)
        if number is None or not _rejected_by_check(session, attempt.id):
            continue
        found.append(
            Candidate(attempt.id, attempt.article_id, attempt.refinery_id, number)
        )
    return found


def stored_deploys(session: Any) -> list[StoredDeploy]:
    """Every stored ``publish_complete`` receipt, oldest first, one per key."""
    seen: dict[str, StoredDeploy] = {}
    for model in (WebhookReceipt, WebhookPullReceipt):
        for row in session.query(model).all():
            event = _as_deploy(row.payload)
            if event is None or row.delivery_key in seen:
                continue
            seen[row.delivery_key] = StoredDeploy(
                row.delivery_key, row.received_at, event
            )
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(seen.values(), key=lambda d: _aware(d.received_at) or epoch)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _names(deploy: StoredDeploy, candidate: Candidate) -> bool:
    return any(
        ref.refinery_id == candidate.refinery_id
        and ref.pull_request_number == candidate.pull_request_number
        for ref in deploy.event.publication_attempt_refs
    )


def evidence_for(
    candidate: Candidate, deploys: list[StoredDeploy]
) -> StoredDeploy | None:
    """The earliest stored deploy naming this article and PR."""
    return next((d for d in deploys if _names(d, candidate)), None)


def _replay(db: Any, candidate: Candidate, deploy: StoredDeploy) -> bool:
    result = apply_publish_complete(
        deploy.event, db, occurred_at=_aware(deploy.received_at)
    )
    done = bool(result.get("updated")) or not result.get("needs_attention")
    print(
        f"{PREFIX} applied attempt={candidate.attempt_id} "
        f"action={result.get('action')} updated={result.get('updated')}"
    )
    return done


def run(db: Any, *, apply: bool) -> int:
    with db.get_session() as session:
        candidates = check_rejected_attempts(session)
        deploys = stored_deploys(session)
    print(f"{PREFIX} check_rejected={len(candidates)} stored_deploys={len(deploys)}")
    failures = 0
    for candidate in candidates:
        deploy = evidence_for(candidate, deploys)
        where = f"attempt={candidate.attempt_id} article={candidate.article_id} "
        where += f"pr=#{candidate.pull_request_number}"
        if deploy is None:
            print(f"{PREFIX} {where} no stored deploy: stays REJECTED")
            continue
        print(f"{PREFIX} {where} deploy={deploy.delivery_key} at {deploy.received_at}")
        if apply and not _replay(db, candidate, deploy):
            failures += 1
    if not apply:
        print(f"{PREFIX} dry-run: no rows were written (use --apply)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--apply", action="store_true", help="Write (default: dry-run)."
    )
    args = parser.parse_args(argv)
    db = DatabaseManager()
    try:
        return run(db, apply=args.apply)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
