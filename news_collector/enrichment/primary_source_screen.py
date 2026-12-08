"""Plan 241: screen the export shortlist for a primary source before triage.

An article whose source page links no primary source (study, DOI, journal,
preprint or institution) is held by the publication gate (plan 228). Screening
the shortlist once, right after the export, keeps those articles out of triage
and out of the daily job, instead of discovering the hold after the editor ran.

The result is stored under ``article_metadata["primary_source_screen"]``. It is
deliberately not ``primary_resolution``: publication still resolves the source
itself (evidence text, editorial fingerprint), and the export payload does not
change.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from sqlalchemy import select

from news_collector.editorial.primary_sources import screen_blocks
from news_collector.storage.models import Article
from news_collector.utils.logger import get_logger
from news_collector.utils.url_canonicalizer import article_public_url

logger = get_logger().create_module_logger(__name__)

SCREEN_KEY = (
    "primary_source_screen"  # gitleaks:allow (metadata key name, not a credential)
)
# Statuses worth asking again on the next export: the page could not be read.
_RETRY_STATUSES = frozenset({"fetch_failed"})

Resolver = Callable[[str], Mapping[str, Any]]
FirstPartyCheck = Callable[[str], bool]


def screen_label(screen: Mapping[str, Any] | None) -> str:
    """Triage badge: the resolver status, ``first_party`` or ``unchecked``."""
    if not isinstance(screen, Mapping) or not screen.get("status"):
        return "unchecked"
    if screen.get("first_party") and screen.get("status") == "none_found":
        return "first_party"
    return str(screen["status"])


@dataclass
class ScreenReport:
    screened: int = 0
    reused: int = 0
    blocked: int = 0
    by_status: dict[str, int] = field(default_factory=dict)

    def as_summary(self) -> dict[str, Any]:
        return {
            "screened": self.screened,
            "reused": self.reused,
            "blocked": self.blocked,
            "by_status": dict(sorted(self.by_status.items())),
        }


def _needs_screen(metadata: Any) -> bool:
    screen = metadata.get(SCREEN_KEY) if isinstance(metadata, dict) else None
    if not isinstance(screen, Mapping):
        return True
    # Plan 252: screens from before DOIs were stored are read again once, so
    # the already-published check sees the study the page links.
    if screen.get("status") == "resolved" and "dois" not in screen:
        return True
    return screen.get("status") in _RETRY_STATUSES


def _resolve(resolver: Resolver, url: str) -> Mapping[str, Any]:
    try:
        return resolver(url)
    except Exception as exc:  # noqa: BLE001 - one bad page must not stop the batch
        logger.error("Primary-source screen crashed for {}: {!r}", url, exc)
        return {"status": "fetch_failed", "links": [], "detail": repr(exc)[:300]}


def _page_url(row: Any) -> str:
    """The feed's own link: the canonical ``url`` may name a bare host that
    does not serve (``caltech.edu`` has a broken TLS chain)."""
    metadata = row.article_metadata if isinstance(row.article_metadata, dict) else {}
    return article_public_url({"url": row.url, "article_metadata": metadata}) or ""


def _build_screen(
    row: Any, outcome: Mapping[str, Any], is_first_party: FirstPartyCheck, at: str
) -> dict[str, Any]:
    screen: dict[str, Any] = {
        "status": str(outcome.get("status") or "fetch_failed"),
        "first_party": bool(is_first_party(str(row.source_id or ""))),
        "link_count": len(outcome.get("links") or []),
        # Plan 252: the studies the page reports on, for the coverage check.
        "dois": sorted(
            {
                str(link["doi"])
                for link in outcome.get("links") or []
                if isinstance(link, Mapping) and link.get("doi")
            }
        ),
        "checked_at": at,
    }
    # Stored, so triage can filter in SQL without re-deriving policy.
    screen["blocks"] = screen_blocks(screen)
    return screen


def _pending_rows(manager: Any, ids: list[int]) -> tuple[list[Any], int]:
    """Rows that still need a screen, and how many already had a usable one."""
    with manager.get_session() as session:
        rows = session.execute(
            select(
                Article.id, Article.url, Article.source_id, Article.article_metadata
            ).where(Article.id.in_(ids))
        ).all()
    pending = [row for row in rows if _needs_screen(row.article_metadata)]
    return pending, len(rows) - len(pending)


def _store_screen(session: Any, article_id: int, screen: dict[str, Any]) -> bool:
    article = session.get(Article, article_id)
    if article is None:
        return False
    article.article_metadata = {**(article.article_metadata or {}), SCREEN_KEY: screen}
    return True


def _count(report: ScreenReport, screen: Mapping[str, Any]) -> None:
    report.screened += 1
    report.blocked += int(bool(screen["blocks"]))
    label = screen_label(screen)
    report.by_status[label] = report.by_status.get(label, 0) + 1


def screen_shortlist(
    manager: Any,
    article_ids: Iterable[int],
    *,
    resolver: Resolver,
    is_first_party: FirstPartyCheck,
    max_workers: int = 8,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> ScreenReport:
    """Resolve and store the screen for shortlisted articles that lack one."""
    pending, reused = _pending_rows(manager, sorted({int(i) for i in article_ids}))
    report = ScreenReport(reused=reused)
    if not pending:
        return report

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        outcomes = list(
            pool.map(lambda row: _resolve(resolver, _page_url(row)), pending)
        )

    checked_at = now().isoformat()
    with manager.get_session() as session:
        for row, outcome in zip(pending, outcomes, strict=True):
            screen = _build_screen(row, outcome, is_first_party, checked_at)
            if _store_screen(session, row.id, screen):
                _count(report, screen)
    return report


def shortlist_ids(export_path: Path) -> list[int]:
    """Article ids in the ``latest_articles.json`` shortlist (triage's source)."""
    payload = json.loads(Path(export_path).read_text(encoding="utf-8"))
    articles = payload.get("articles") if isinstance(payload, dict) else payload
    ids: list[int] = []
    for item in articles if isinstance(articles, list) else []:
        if isinstance(item, dict) and str(item.get("id") or "").isdecimal():
            ids.append(int(item["id"]))
    return ids
