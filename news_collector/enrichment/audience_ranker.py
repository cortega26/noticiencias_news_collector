"""I/O edge for the plan 229 audience ranking.

One LLM call judges the shortlist (``editorial.audience_fit``); the Wikimedia
REST API gives 30-day pageviews of each candidate's main topic on
es.wikipedia (free, public, no key). The primary-source bonus uses the source
catalog: first-party groups and DOI-bearing candidates.

Failures never stop the daily publication: the caller falls back to the
``final_score`` order, and the outcome says why (logged as an error).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Optional, Sequence
from urllib.parse import quote

import requests

from news_collector.editorial.audience_fit import (
    SYSTEM_PROMPT,
    build_prompt,
    parse_judgements,
    rank,
)
from news_collector.editorial.primary_sources import (
    FIRST_PARTY_GROUPS,
    host_of,
    link_kind,
)
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger(__name__)

_PREPRINT_HOSTS = frozenset({"biorxiv.org", "medrxiv.org", "arxiv.org", "chemrxiv.org"})
_PRIMARY_BONUS_GROUPS = FIRST_PARTY_GROUPS - {"PREPRINT_SOURCES"}

WIKIMEDIA = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
USER_AGENT = "noticiencias-audience/1.0 (+https://noticiencias.com)"


def resolve_wikipedia_title(
    topic: str, *, get: Callable[..., Any] = requests.get
) -> Optional[str]:
    """Canonical es.wikipedia title for ``topic`` (search + redirects), or None."""
    try:
        response = get(
            "https://es.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": topic,
                "srlimit": 1,
                "format": "json",
            },
            timeout=10,
            headers={"User-Agent": USER_AGENT},
        )
        if response.status_code != 200:
            return None
        hits = response.json().get("query", {}).get("search", [])
    except (requests.RequestException, ValueError) as err:
        logger.warning("Wikipedia search failed for {!r}: {}", topic, err)
        return None
    return str(hits[0]["title"]) if hits else None


def wikipedia_pageviews(
    topic: str,
    *,
    today: Optional[date] = None,
    get: Callable[..., Any] = requests.get,
) -> Optional[int]:
    """Total es.wikipedia views of ``topic`` over the last 30 days, or None."""
    if not topic:
        return None
    topic = resolve_wikipedia_title(topic, get=get) or topic
    end = (today or date.today()) - timedelta(days=1)
    start = end - timedelta(days=29)
    title = quote(topic.replace(" ", "_"), safe="")
    url = (
        f"{WIKIMEDIA}/es.wikipedia/all-access/user/{title}/daily/"
        f"{start:%Y%m%d}/{end:%Y%m%d}"
    )
    try:
        response = get(url, timeout=10, headers={"User-Agent": USER_AGENT})
        if response.status_code != 200:
            return None
        return int(sum(i.get("views", 0) for i in response.json().get("items", [])))
    except (requests.RequestException, ValueError) as err:
        logger.warning("Wikipedia pageviews failed for {!r}: {}", topic, err)
        return None


def is_preprint_candidate(item: dict[str, Any], catalog: dict[str, Any]) -> bool:
    """True when the candidate comes from a preprint server or carries is_preprint."""
    if item.get("is_preprint"):
        return True
    source = item.get("source") or {}
    entry = catalog.get(str(source.get("id") or "")) or {}
    if (
        entry.get("_group") == "PREPRINT_SOURCES"
        or entry.get("special_handling") == "preprint"
    ):
        return True
    host = host_of(str(item.get("url") or ""))
    return any(host == p or host.endswith("." + p) for p in _PREPRINT_HOSTS)


def is_summary_only_candidate(item: dict[str, Any], catalog: dict[str, Any]) -> bool:
    """True when the candidate only has a feed abstract/summary."""
    mode = str(item.get("content_mode") or "").strip().lower()
    if mode in {"summary_only", "summary_fallback"}:
        return True
    source = item.get("source") or {}
    entry = catalog.get(str(source.get("id") or "")) or {}
    return str(entry.get("content_mode") or "").strip().lower() == "summary_only"


def primary_likely(item: dict[str, Any], catalog: dict[str, Any]) -> bool:
    """Plan 260: institutional, AI-lab, and peer-reviewed primary sources earn
    the primary bonus; un-peer-reviewed preprint feeds do not."""
    if is_preprint_candidate(item, catalog):
        return False
    source = item.get("source") or {}
    group = (catalog.get(str(source.get("id") or "")) or {}).get("_group")
    return group in _PRIMARY_BONUS_GROUPS or bool(link_kind(str(item.get("url") or "")))


def rank_by_audience(
    candidates: Sequence[dict[str, Any]],
    *,
    provider_factory: Callable[[], Any],
    catalog: dict[str, Any],
    previous_category: Optional[str] = None,
    pageviews_fn: Callable[[str], Optional[int]] = wikipedia_pageviews,
) -> dict[str, Any]:
    """``{"status", "order", "explain", "detail"}``; ``order`` holds the items."""
    if not candidates:
        return {"status": "empty", "order": [], "explain": [], "detail": ""}
    try:
        response = provider_factory().generate_sync(
            prompt=build_prompt(candidates), system=SYSTEM_PROMPT, json_mode=True
        )
        judgements = parse_judgements(
            response, [int(c.get("id") or 0) for c in candidates]
        )
    except Exception as exc:  # noqa: BLE001 - fall back to final_score, loudly
        logger.error("Audience ranking failed; keeping final_score order: {}", exc)
        return {
            "status": "fallback",
            "order": list(candidates),
            "explain": [],
            "detail": f"{type(exc).__name__}: {exc}"[:300],
        }
    views = {aid: pageviews_fn(j.wikipedia_topic) for aid, j in judgements.items()}
    ranked = rank(
        candidates,
        judgements,
        pageviews=views,
        primary_likely={
            int(c.get("id") or 0): primary_likely(c, catalog) for c in candidates
        },
        is_preprint={
            int(c.get("id") or 0): is_preprint_candidate(c, catalog) for c in candidates
        },
        is_summary_only={
            int(c.get("id") or 0): is_summary_only_candidate(c, catalog)
            for c in candidates
        },
        previous_category=previous_category,
    )
    explain = [r.explain() for r in ranked]
    for entry in explain:
        judgement = judgements.get(int(entry["id"] or 0))
        if judgement:
            entry["scores"] = judgement.scores
            entry["wikipedia_topic"] = judgement.wikipedia_topic
            entry["pageviews_30d"] = views.get(judgement.article_id)
    return {
        "status": "ranked",
        "order": [r.item for r in ranked],
        "explain": explain,
        "detail": "",
    }
