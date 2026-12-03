"""Fetch a candidate's source page and resolve its primary sources (plan 228).

I/O edge for ``news_collector.editorial.primary_sources``: one GET of the
source page (SSRF-checked, bounded), then Crossref metadata for DOIs so the
cited title and journal are the real ones. Only the article being published is
resolved, never the whole candidate pool.

Never raises: an unreachable page is reported in the outcome (and logged) so
the publication record says why no primary source was found; the publication
gates decide what that means.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

import requests

from news_collector.editorial.primary_sources import (
    PrimaryLink,
    clean_jats,
    extract_primary_links,
    link_kind,
    page_text,
)
from news_collector.utils.logger import get_logger
from news_collector.utils.security import validate_url_safety

logger = get_logger().create_module_logger(__name__)

PAGE_TIMEOUT = 15
CROSSREF_TIMEOUT = 10
MAX_PAGE_BYTES = 3_000_000
# Generic, honest client id; no personal contact data (privacy policy).
USER_AGENT = "noticiencias-source-resolver/1.0 (+https://noticiencias.com)"


def _crossref(doi: str, get: Callable[..., Any]) -> dict[str, Any]:
    try:
        response = get(
            f"https://api.crossref.org/works/{doi}",
            timeout=CROSSREF_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
        if response.status_code != 200:
            return {}
        message = response.json().get("message") or {}
    except (requests.RequestException, ValueError) as err:
        logger.warning("Crossref lookup failed for {}: {}", doi, err)
        return {}
    title = (message.get("title") or [""])[0]
    container = (message.get("container-title") or [""])[0]
    parts = (message.get("published") or message.get("issued") or {}).get(
        "date-parts"
    ) or [[]]
    date = ""
    if parts and len(parts[0]) == 3:
        date = "{:04d}-{:02d}-{:02d}".format(*parts[0])
    abstract = clean_jats(str(message.get("abstract") or ""))
    return {"title": title, "publisher": container, "date": date, "abstract": abstract}


def _page_details(url: str, get: Callable[..., Any]) -> tuple[str, str]:
    """``(title, main text)`` of a linked page; empty strings on failure."""
    from bs4 import BeautifulSoup

    try:
        validate_url_safety(url)
        response = get(
            url,
            timeout=PAGE_TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
        )
        if response.status_code != 200:
            return "", ""
        html = response.content[:MAX_PAGE_BYTES]
        soup = BeautifulSoup(html, "html.parser")
    except (requests.RequestException, ValueError) as err:
        logger.warning("Could not read {}: {}", url, err)
        return "", ""
    title = ""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = " ".join(str(og["content"]).split())[:300]
    elif soup.title and soup.title.string:
        title = " ".join(soup.title.string.split())[:300]
    return title, page_text(html.decode("utf-8", errors="replace"))


def _page_title(url: str, get: Callable[..., Any]) -> str:
    return _page_details(url, get)[0]


def resolve_primary_sources(
    source_url: str,
    *,
    session: Optional[requests.Session] = None,
) -> dict[str, Any]:
    """Return ``{"status", "links", "detail"}`` for one source page.

    ``status``: ``self_primary`` (the source URL is itself a study, DOI or
    institutional page), ``resolved``, ``none_found`` or ``fetch_failed``.
    """
    if not source_url:
        return {"status": "fetch_failed", "links": [], "detail": "sin URL"}
    if link_kind(source_url):
        return {"status": "self_primary", "links": [], "detail": source_url}
    get = (session or requests).get
    try:
        validate_url_safety(source_url)
        response = get(
            source_url,
            timeout=PAGE_TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
        )
        response.raise_for_status()
        html = response.content[:MAX_PAGE_BYTES].decode(
            response.encoding or "utf-8", errors="replace"
        )
    except (requests.RequestException, ValueError) as err:
        logger.warning(
            "Primary-source resolution could not fetch {}: {}", source_url, err
        )
        return {"status": "fetch_failed", "links": [], "detail": str(err)[:300]}

    links: list[PrimaryLink] = extract_primary_links(html, source_url)
    resolved: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    for link in links:
        entry = link.as_dict()
        if link.doi:
            meta = _crossref(link.doi, get)
            if not meta.get("title"):
                # Unconfirmed DOI (typo, not yet registered): never cite it.
                logger.warning("DOI {} not confirmed by Crossref; skipped", link.doi)
                continue
            abstract = meta.pop("abstract", "")
            entry.update({k: v for k, v in meta.items() if v})
            entry["url"] = f"https://doi.org/{link.doi}"
            if abstract:
                evidence.append(
                    {"url": entry["url"], "title": entry["title"], "text": abstract}
                )
        else:
            title, text = _page_details(link.url, get)
            entry["title"] = title or link.anchor
            if text:
                evidence.append(
                    {"url": link.url, "title": entry["title"], "text": text}
                )
        resolved.append(entry)
    if not resolved:
        logger.warning("No primary source linked from {}", source_url)
        return {"status": "none_found", "links": [], "detail": source_url}
    logger.info("Primary sources for {}: {}", source_url, [r["url"] for r in resolved])
    return {"status": "resolved", "links": resolved, "evidence": evidence, "detail": ""}
