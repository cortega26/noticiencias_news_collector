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

import re
from typing import Any, Callable, Optional
from urllib.parse import quote, urljoin

import requests

from news_collector.editorial.primary_sources import (
    MIN_EVIDENCE_CHARS,
    PrimaryLink,
    clean_jats,
    extract_primary_links,
    host_of,
    link_kind,
    page_text,
)
from news_collector.utils.logger import get_logger
from news_collector.utils.security import validate_url_safety

logger = get_logger().create_module_logger(__name__)

PAGE_TIMEOUT = 15
CROSSREF_TIMEOUT = 10
MAX_PAGE_BYTES = 3_000_000
MAX_REDIRECTS = 5
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}
# Generic, honest client id; no personal contact data (privacy policy).
USER_AGENT = "noticiencias-source-resolver/1.0 (+https://noticiencias.com)"


def _crossref(doi: str, get: Callable[..., Any]) -> dict[str, Any]:
    try:
        response = get(
            f"https://api.crossref.org/works/{quote(doi.strip(), safe='/')}",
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


def _read_html_response(response: Any) -> tuple[bytes, str] | None:
    content_type = getattr(response, "headers", {}).get("Content-Type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type and media_type not in _HTML_CONTENT_TYPES:
        return None

    chunks: list[bytes] = []
    total_bytes = 0
    iter_content = getattr(response, "iter_content", None)
    if callable(iter_content):
        for chunk in iter_content(chunk_size=16_384):
            if not chunk:
                continue
            remaining = MAX_PAGE_BYTES - total_bytes
            bounded_chunk = chunk[:remaining]
            chunks.append(bounded_chunk)
            total_bytes += len(bounded_chunk)
            if total_bytes >= MAX_PAGE_BYTES:
                break
    else:
        chunks.append(response.content[:MAX_PAGE_BYTES])
    return b"".join(chunks), response.encoding or "utf-8"


def _safe_get_html(url: str, get: Callable[..., Any]) -> tuple[bytes, str] | None:
    """Fetch a bounded HTML body, validating every redirect target."""
    current_url = url
    for redirect_count in range(MAX_REDIRECTS + 1):
        validate_url_safety(current_url)
        response = get(
            current_url,
            timeout=PAGE_TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
            allow_redirects=False,
            stream=True,
        )
        try:
            if response.status_code in _REDIRECT_STATUSES:
                location = getattr(response, "headers", {}).get("Location")
                if not location:
                    return None
                if redirect_count >= MAX_REDIRECTS:
                    raise ValueError("Too many redirects")
                current_url = urljoin(current_url, location)
                continue
            if response.status_code != 200:
                return None
            return _read_html_response(response)
        finally:
            response.close()

    raise ValueError("Too many redirects")


def _page_details(url: str, get: Callable[..., Any]) -> tuple[str, str]:
    """``(title, main text)`` of a linked page; empty strings on failure."""
    from bs4 import BeautifulSoup

    try:
        result = _safe_get_html(url, get)
        if result is None:
            return "", ""
        html, encoding = result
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
    return title, page_text(html.decode(encoding, errors="replace"))


def _page_title(url: str, get: Callable[..., Any]) -> str:
    return _page_details(url, get)[0]


def _resolve_primary_link(
    link: PrimaryLink, get: Callable[..., Any]
) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    entry = link.as_dict()
    if link.doi:
        meta = _crossref(link.doi, get)
        if not meta.get("title"):
            logger.warning("DOI {} not confirmed by Crossref; skipped", link.doi)
            return None
        abstract = meta.pop("abstract", "")
        entry.update({key: value for key, value in meta.items() if value})
        entry["url"] = f"https://doi.org/{link.doi}"
        evidence = (
            {"url": entry["url"], "title": entry["title"], "text": abstract}
            if abstract
            else None
        )
        return entry, evidence

    title, text = _page_details(link.url, get)
    entry["title"] = title or link.anchor
    evidence = (
        {"url": link.url, "title": entry["title"], "text": text} if text else None
    )
    return entry, evidence


_FULL_HTML_PREPRINT_HOSTS = frozenset({"biorxiv.org", "medrxiv.org"})
_ARXIV_ID_RE = re.compile(
    r"/(?:abs|pdf)/([a-z\-]+/\d{7}|\d{4}\.\d{4,5}(?:v\d+)?)", re.I
)


def _preprint_full_text_url(source_url: str) -> str | None:
    """Map a bioRxiv/medRxiv RSS/abstract URL to its `.full` HTML text URL."""
    host = host_of(source_url)
    if not any(host == h or host.endswith("." + h) for h in _FULL_HTML_PREPRINT_HOSTS):
        return None
    base = source_url.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if "/content/" not in base:
        return None
    return base if base.endswith(".full") else f"{base}.full"


def _arxiv_html_url(source_url: str) -> str | None:
    """Map an arXiv /abs/ or /pdf/ URL to arXiv's native HTML5 full-paper URL."""
    host = host_of(source_url)
    if host != "arxiv.org" and not host.endswith(".arxiv.org"):
        return None
    base = source_url.split("#", 1)[0].split("?", 1)[0]
    match = _ARXIV_ID_RE.search(base)
    if not match:
        return None
    paper_id = match.group(1).removesuffix(".pdf")
    return f"https://arxiv.org/html/{paper_id}"


def _extract_html_title(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        return " ".join(str(og["content"]).split())[:300]
    if soup.title and soup.title.string:
        return " ".join(soup.title.string.split())[:300]
    return ""


def _html_source_evidence(source_url: str, html: str) -> dict[str, Any] | None:
    """Extract readable article text from an already-fetched source HTML page."""
    text = page_text(html)
    if len(text) < MIN_EVIDENCE_CHARS:
        return None
    title = _extract_html_title(html) or source_url
    return {
        "url": source_url,
        "title": title,
        "text": text,
        "kind": "source_full_text",
    }


def _self_primary_evidence(
    source_url: str, get: Callable[..., Any]
) -> list[dict[str, Any]]:
    """Plan 260/261: hydrate full readable text for self-primary URLs.

    Tries bioRxiv/medRxiv `.full`, arXiv `/html/<id>`, and falls back to the
    URL itself so institutional newsrooms (Caltech, Harvard, Michigan, UW,
    MIT, NASA, ESA, AI labs) and open research pages carry full text at
    publication time even when their RSS feed is `summary_only`.
    """
    candidates: list[tuple[str, str]] = []
    preprint_url = _preprint_full_text_url(source_url)
    if preprint_url:
        candidates.append((preprint_url, "primary"))
    arxiv_url = _arxiv_html_url(source_url)
    if arxiv_url:
        candidates.append((arxiv_url, "primary"))
    if source_url not in {u for u, _ in candidates}:
        candidates.append((source_url, "source_full_text"))

    for target_url, kind in candidates:
        title, text = _page_details(target_url, get)
        if len(text) >= MIN_EVIDENCE_CHARS:
            return [
                {
                    "url": target_url,
                    "title": title or target_url,
                    "text": text,
                    "kind": kind,
                }
            ]
    return []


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
    get = (session or requests).get
    if link_kind(source_url):
        return {
            "status": "self_primary",
            "links": [],
            "evidence": _self_primary_evidence(source_url, get),
            "detail": source_url,
        }
    try:
        result = _safe_get_html(source_url, get)
        if result is None:
            return {
                "status": "fetch_failed",
                "links": [],
                "detail": "Could not fetch an HTML source page",
            }
        page_bytes, encoding = result
        html = page_bytes.decode(encoding, errors="replace")
    except (requests.RequestException, ValueError) as err:
        logger.warning(
            "Primary-source resolution could not fetch {}: {}", source_url, err
        )
        return {"status": "fetch_failed", "links": [], "detail": str(err)[:300]}

    links: list[PrimaryLink] = extract_primary_links(html, source_url)
    resolved: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    hydrated = _html_source_evidence(source_url, html)
    if hydrated is not None:
        evidence.append(hydrated)
    for link in links:
        outcome = _resolve_primary_link(link, get)
        if outcome is None:
            continue
        entry, source_evidence = outcome
        resolved.append(entry)
        if source_evidence:
            evidence.append(source_evidence)
    if not resolved:
        logger.warning("No primary source linked from {}", source_url)
        return {"status": "none_found", "links": [], "detail": source_url}
    logger.info("Primary sources for {}: {}", source_url, [r["url"] for r in resolved])
    return {"status": "resolved", "links": resolved, "evidence": evidence, "detail": ""}
