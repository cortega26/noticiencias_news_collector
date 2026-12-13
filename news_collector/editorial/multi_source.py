"""Plan 261: pure multi-source corroboration matcher for editorial enrichment.

Selects genuinely corroborating sibling coverage from candidate DB articles
without contaminating the editorial prompt with noisy cluster neighbors.

Pure policy module: no network, no DB, no filesystem, no env lookups
(LAW-B3, LAW-B4).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from news_collector.editorial.primary_sources import DOI_RE, host_of, normalize_doi

MIN_CORROBORATING_CONTENT_CHARS = 600
MAX_CORROBORATING_SOURCES = 2
MAX_CHARS_PER_CORROBORATING_SOURCE = 4000
MAX_DATE_GAP_DAYS = 14
MIN_SHARED_TOKENS = 4
MIN_OVERLAP_COEFF = 0.45
MIN_JACCARD = 0.28

_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")
_STOPWORDS = frozenset(
    {
        # English common & science-news boilerplate
        "about",
        "after",
        "also",
        "been",
        "between",
        "could",
        "data",
        "discovery",
        "during",
        "find",
        "finding",
        "findings",
        "first",
        "found",
        "from",
        "have",
        "into",
        "just",
        "like",
        "make",
        "may",
        "might",
        "more",
        "most",
        "much",
        "near",
        "news",
        "only",
        "other",
        "over",
        "paper",
        "report",
        "reported",
        "research",
        "researcher",
        "researchers",
        "reveals",
        "reveal",
        "said",
        "says",
        "science",
        "scientist",
        "scientists",
        "show",
        "shows",
        "shown",
        "some",
        "study",
        "studies",
        "suggest",
        "suggests",
        "team",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "through",
        "under",
        "university",
        "using",
        "very",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "work",
        "world",
        "would",
        "year",
        "years",
        # Spanish common & science-news boilerplate
        "ahora",
        "ante",
        "aunque",
        "cada",
        "ciencia",
        "cientifico",
        "cientificos",
        "como",
        "contra",
        "cual",
        "cuando",
        "datos",
        "desde",
        "descubren",
        "descubrimiento",
        "donde",
        "durante",
        "entre",
        "equipo",
        "esta",
        "estan",
        "este",
        "esto",
        "estudio",
        "estudios",
        "forma",
        "grupo",
        "hace",
        "hallazgo",
        "hasta",
        "investigacion",
        "investigadores",
        "menos",
        "mismo",
        "muestra",
        "muestran",
        "nuevo",
        "nueva",
        "nuevos",
        "nuevas",
        "otro",
        "otra",
        "otros",
        "para",
        "pero",
        "puede",
        "pueden",
        "podria",
        "podrian",
        "porque",
        "revela",
        "revelan",
        "segun",
        "sobre",
        "solo",
        "tambien",
        "tiene",
        "tienen",
        "todo",
        "todos",
        "trabajo",
        "universidad",
    }
)


def _strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _canonical_url(url: str) -> str:
    return (url or "").strip().split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()


def _extract_dois(article: Mapping[str, Any]) -> frozenset[str]:
    found: set[str] = set()
    for field in ("url", "original_url", "summary", "content"):
        raw = str(article.get(field) or "")
        if field == "content":
            raw = raw[:3000]
        if "10." not in raw:
            continue
        for match in DOI_RE.findall(raw):
            found.add(normalize_doi(match))
    for item in article.get("primary_sources") or []:
        if not isinstance(item, Mapping):
            continue
        for field in ("doi", "url"):
            raw = str(item.get(field) or "")
            for match in DOI_RE.findall(raw):
                found.add(normalize_doi(match))
    return frozenset(found)


def _significant_tokens(article: Mapping[str, Any]) -> frozenset[str]:
    title = str(article.get("title") or "")
    summary = str(article.get("summary") or "")[:300]
    raw = _strip_accents(f"{title} {summary}").lower()
    return frozenset(tok for tok in _TOKEN_RE.findall(raw) if tok not in _STOPWORDS)


def _parse_date(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        try:
            dt = datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _within_date_window(
    target_date: datetime | None,
    candidate_date: datetime | None,
    max_gap_days: int = MAX_DATE_GAP_DAYS,
) -> bool:
    if target_date is None or candidate_date is None:
        return True
    return abs((target_date - candidate_date).days) <= max_gap_days


def _trim_sentence_boundary(text: str, limit: int) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[:limit]
    last_dot = cut.rfind(".")
    if last_dot >= int(limit * 0.6):
        return cut[: last_dot + 1]
    return cut.rstrip() + "…"


def _match_score(
    target_dois: frozenset[str],
    target_tokens: frozenset[str],
    candidate: Mapping[str, Any],
) -> tuple[bool, float, str] | None:
    cand_dois = _extract_dois(candidate)
    shared_dois = target_dois & cand_dois
    if shared_dois:
        doi = sorted(shared_dois)[0]
        return True, 1.0, f"shared_doi:{doi}"

    cand_tokens = _significant_tokens(candidate)
    if not target_tokens or not cand_tokens:
        return None
    shared = target_tokens & cand_tokens
    if len(shared) < MIN_SHARED_TOKENS:
        return None
    overlap_coeff = len(shared) / min(len(target_tokens), len(cand_tokens))
    jaccard = len(shared) / len(target_tokens | cand_tokens)
    if overlap_coeff >= MIN_OVERLAP_COEFF or jaccard >= MIN_JACCARD:
        return False, overlap_coeff, f"lexical_overlap:{len(shared)}"
    return None


def _score_candidate(
    cand: Mapping[str, Any],
    *,
    target_id: str,
    target_url: str,
    target_host: str,
    target_dois: frozenset[str],
    target_tokens: frozenset[str],
    target_date: datetime | None,
    max_chars_per_source: int,
) -> tuple[tuple[int, float, int], str, dict[str, Any]] | None:
    if not isinstance(cand, Mapping):
        return None
    if target_id and str(cand.get("id") or "") == target_id:
        return None
    cand_url = str(cand.get("url") or cand.get("original_url") or "").strip()
    canon_url = _canonical_url(cand_url)
    cand_host = host_of(canon_url)
    if (
        not canon_url
        or canon_url == target_url
        or not cand_host
        or cand_host == target_host
    ):
        return None
    text = str(cand.get("content") or "").strip()
    if len(text) < MIN_CORROBORATING_CONTENT_CHARS:
        return None
    if not _within_date_window(target_date, _parse_date(cand.get("published_date"))):
        return None
    matched = _match_score(target_dois, target_tokens, cand)
    if matched is None:
        return None
    shared_doi, overlap, reason = matched
    entry = {
        "url": cand_url,
        "title": str(cand.get("title") or cand_url).strip(),
        "source": str(cand.get("source_id") or cand_host),
        "text": _trim_sentence_boundary(text, max_chars_per_source),
        "kind": "corroborating",
        "match_reason": reason,
    }
    return (1 if shared_doi else 0, overlap, len(text)), cand_host, entry


def select_corroborating_sources(
    target: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    *,
    max_sources: int = MAX_CORROBORATING_SOURCES,
    max_chars_per_source: int = MAX_CHARS_PER_CORROBORATING_SOURCE,
) -> list[dict[str, Any]]:
    """Select distinct, verified corroborating articles for multi-source synthesis.

    Returns bounded evidence dicts ready to append to ``primary_evidence`` with
    ``kind="corroborating"``. Never includes same-host or thin stub articles.
    """
    if max_sources <= 0 or not candidates:
        return []

    target_url = _canonical_url(
        str(target.get("url") or target.get("original_url") or "")
    )
    scored = [
        result
        for cand in candidates
        if (
            result := _score_candidate(
                cand,
                target_id=str(target.get("id") or ""),
                target_url=target_url,
                target_host=host_of(target_url),
                target_dois=_extract_dois(target),
                target_tokens=_significant_tokens(target),
                target_date=_parse_date(target.get("published_date")),
                max_chars_per_source=max_chars_per_source,
            )
        )
        is not None
    ]
    scored.sort(key=lambda row: row[0], reverse=True)
    selected: list[dict[str, Any]] = []
    seen_hosts: set[str] = set()
    for _, cand_host, entry in scored:
        if cand_host in seen_hosts:
            continue
        seen_hosts.add(cand_host)
        selected.append(entry)
        if len(selected) >= max_sources:
            break
    return selected
