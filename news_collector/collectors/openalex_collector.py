"""OpenAlex REST API collector for open-access peer-reviewed works (Plan 273).

Collects recent open-access peer-reviewed journal articles with reconstructed
abstracts and DOIs via the free OpenAlex REST API (``https://api.openalex.org/works``).

Works out-of-the-box with zero credentials under OpenAlex's free daily budget,
and automatically attaches ``OPENALEX_API_KEY`` when configured in the environment.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional

import requests

from news_collector.config.settings import get_runtime_config
from news_collector.contracts import CollectorArticleModel
from news_collector.contracts.common import ArticleMetadataModel

from .base_collector import BaseCollector

if TYPE_CHECKING:
    from news_collector.utils.logger import NewsCollectorLogger

_API_URL = "https://api.openalex.org/works"
_DEFAULT_COUNTRIES = ("AR", "BR", "CL", "CO", "EC", "MX", "PE", "UY")
_DEFAULT_DOMAINS = ("domains/1", "domains/3", "domains/4")
_DEFAULT_LANGUAGES = ("es", "en", "pt", "fr")
_SUPPORTED_LANG_SET = frozenset(_DEFAULT_LANGUAGES)
_MIN_ABSTRACT_CHARS = 200
_MAX_AUTHORS = 10
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)

_FIELD_CATEGORY_MAP: dict[str, str] = {
    "medicine": "medicine",
    "health professions": "medicine",
    "nursing": "medicine",
    "dentistry": "medicine",
    "pharmacology, toxicology and pharmaceutics": "medicine",
    "immunology and microbiology": "medicine",
    "neuroscience": "medicine",
    "biochemistry, genetics and molecular biology": "biology",
    "agricultural and biological sciences": "biology",
    "veterinary": "biology",
    "environmental science": "climate",
    "earth and planetary sciences": "climate",
    "chemistry": "chemistry",
    "chemical engineering": "chemistry",
    "materials science": "chemistry",
    "physics and astronomy": "physics",
    "mathematics": "mathematics",
    "computer science": "technology",
    "engineering": "technology",
    "energy": "climate",
}

_SUBFIELD_CATEGORY_OVERRIDES: dict[str, str] = {
    "astronomy and astrophysics": "space",
    "space and planetary science": "space",
    "artificial intelligence": "artificial_intelligence",
    "computer vision and pattern recognition": "artificial_intelligence",
    "archeology": "archaeology",
    "archaeology": "archaeology",
    "paleontology": "archaeology",
}


def reconstruct_abstract(
    inverted_index: Mapping[str, Sequence[int]] | None,
) -> str:
    """Reconstruct plain-text abstract from an OpenAlex ``abstract_inverted_index``."""
    if not inverted_index:
        return ""
    positioned: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        if not isinstance(word, str) or not positions:
            continue
        for pos in positions:
            if isinstance(pos, int) and pos >= 0:
                positioned.append((pos, word))
    if not positioned:
        return ""
    positioned.sort(key=lambda item: item[0])
    text = " ".join(word for _, word in positioned)
    return re.sub(r"\s+", " ", text).strip()


def normalize_openalex_doi(raw_doi: str | None) -> Optional[str]:
    """Normalize an OpenAlex DOI URL or bare identifier into lowercase ``10.xxxx/...``."""
    if not raw_doi or not isinstance(raw_doi, str):
        return None
    cleaned = _DOI_PREFIX_RE.sub("", raw_doi.strip()).strip().rstrip(".,;)")
    if not cleaned.lower().startswith("10.") or "/" not in cleaned:
        return None
    return cleaned.lower()


def map_openalex_category(
    work: Mapping[str, Any], default_category: str = "multidisciplinary"
) -> str:
    """Map an OpenAlex work's primary topic subfield/field to a catalog category."""
    primary_topic = work.get("primary_topic")
    if not isinstance(primary_topic, Mapping):
        return default_category

    subfield = primary_topic.get("subfield")
    if isinstance(subfield, Mapping):
        sub_name = str(subfield.get("display_name") or "").strip().lower()
        if sub_name in _SUBFIELD_CATEGORY_OVERRIDES:
            return _SUBFIELD_CATEGORY_OVERRIDES[sub_name]

    field = primary_topic.get("field")
    if isinstance(field, Mapping):
        field_name = str(field.get("display_name") or "").strip().lower()
        if field_name in _FIELD_CATEGORY_MAP:
            return _FIELD_CATEGORY_MAP[field_name]

    return default_category


def build_openalex_query_params(
    source_config: Mapping[str, Any],
    *,
    now: datetime | None = None,
    per_page: int = 20,
    api_key: str | None = None,
    mailto: str | None = None,
) -> Dict[str, Any]:
    """Build deterministic OpenAlex ``/works`` query parameters (pure, no I/O)."""
    ref_now = now or datetime.now(timezone.utc)
    lookback_days = max(1, int(source_config.get("lookback_days", 14)))
    end_date = ref_now.date()
    start_date = end_date - timedelta(days=lookback_days)

    countries = source_config.get("latam_countries") or _DEFAULT_COUNTRIES
    domains = source_config.get("openalex_domains") or _DEFAULT_DOMAINS
    languages = source_config.get("openalex_languages") or _DEFAULT_LANGUAGES

    filters = [
        f"authorships.institutions.country_code:{'|'.join(countries)}",
        "is_oa:true",
        "has_abstract:true",
        "has_doi:true",
        "type:article",
        "primary_location.source.type:journal",
        f"primary_topic.domain.id:{'|'.join(domains)}",
        f"language:{'|'.join(languages)}",
        f"from_publication_date:{start_date.isoformat()}",
        f"to_publication_date:{end_date.isoformat()}",
    ]

    params: Dict[str, Any] = {
        "filter": ",".join(filters),
        "sort": str(
            source_config.get("openalex_sort")
            or "cited_by_count:desc,publication_date:desc"
        ),
        "per-page": max(1, min(int(per_page), 50)),
    }
    if api_key:
        params["api_key"] = api_key
    elif mailto:
        params["mailto"] = mailto
    return params


def _extract_authors_and_countries(
    work: Mapping[str, Any],
) -> tuple[list[str], list[str]]:
    authors: list[str] = []
    countries: set[str] = set()
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, Mapping):
            continue
        author_obj = authorship.get("author")
        if isinstance(author_obj, Mapping):
            name = str(author_obj.get("display_name") or "").strip()
            if name and len(authors) < _MAX_AUTHORS:
                authors.append(name)
        for inst in authorship.get("institutions") or []:
            if isinstance(inst, Mapping):
                code = str(inst.get("country_code") or "").strip().upper()
                if code:
                    countries.add(code)
    return authors, sorted(countries)


def work_to_collector_article(
    work: Mapping[str, Any],
    source_id: str,
    source_config: Mapping[str, Any],
) -> Optional[CollectorArticleModel]:
    """Convert a single OpenAlex work payload into a ``CollectorArticleModel``."""
    raw_title = str(work.get("title") or "").strip()
    if len(raw_title) < 10:
        return None

    abstract = reconstruct_abstract(work.get("abstract_inverted_index"))
    if len(abstract) < _MIN_ABSTRACT_CHARS:
        return None

    doi = normalize_openalex_doi(work.get("doi"))
    primary_location = work.get("primary_location") or {}
    open_access = work.get("open_access") or {}
    landing_url = (
        primary_location.get("landing_page_url")
        if isinstance(primary_location, Mapping)
        else None
    )
    oa_url = open_access.get("oa_url") if isinstance(open_access, Mapping) else None
    canonical_url = (
        f"https://doi.org/{doi}" if doi else str(landing_url or oa_url or "").strip()
    )
    if not canonical_url.startswith(("http://", "https://")):
        return None

    pub_date_raw = str(work.get("publication_date") or "").strip()
    if not pub_date_raw:
        return None

    venue_source = (
        primary_location.get("source")
        if isinstance(primary_location, Mapping)
        else None
    )
    journal = (
        str(venue_source.get("display_name") or "").strip() or None
        if isinstance(venue_source, Mapping)
        else None
    )

    raw_lang = str(work.get("language") or "").strip().lower()
    language = (
        raw_lang
        if raw_lang in _SUPPORTED_LANG_SET
        else str(source_config.get("language") or "en")
    )

    authors, countries = _extract_authors_and_countries(work)
    category = map_openalex_category(
        work, default_category=str(source_config.get("category") or "multidisciplinary")
    )
    primary_topic = work.get("primary_topic")
    topic_name = (
        str(primary_topic.get("display_name") or "").strip() or None
        if isinstance(primary_topic, Mapping)
        else None
    )

    metadata = ArticleMetadataModel(
        source_metadata={
            "openalex_id": work.get("id"),
            "oa_url": oa_url,
            "landing_page_url": landing_url,
            "cited_by_count": work.get("cited_by_count"),
            "institution_countries": countries,
            "primary_topic": topic_name,
        },
        credibility_score=source_config.get("credibility_score"),
    )

    summary = abstract[:500].rstrip()
    return CollectorArticleModel(
        url=canonical_url,  # type: ignore[arg-type]
        original_url=str(oa_url or landing_url or canonical_url),
        title=raw_title,
        summary=summary,
        content=abstract,
        source_id=source_id,
        source_name=str(source_config.get("name") or "OpenAlex LATAM Open Access"),
        category=category,
        published_date=pub_date_raw,  # type: ignore[arg-type]
        authors=authors,
        doi=doi,
        journal=journal,
        is_preprint=False,
        language=language,
        content_mode=str(source_config.get("content_mode") or "full_text"),
        article_metadata=metadata,
    )


class OpenAlexCollector(BaseCollector):
    """Collects open-access peer-reviewed papers from the OpenAlex REST API."""

    def __init__(
        self,
        logger_factory: Optional["NewsCollectorLogger"] = None,
        health_tracker: Optional[Any] = None,
    ) -> None:
        super().__init__(logger_factory=logger_factory, health_tracker=health_tracker)
        cfg = get_runtime_config()
        self._api_key = os.getenv("OPENALEX_API_KEY", "").strip() or None
        self._mailto = os.getenv("OPENALEX_MAILTO", "").strip() or None
        self._user_agent: str = cfg.collection_config.get(
            "user_agent", "NoticienciasBot/1.0 (+https://noticiencias.com)"
        )

    def _fetch_works(
        self, endpoint: str, params: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        cfg = get_runtime_config()
        resp = requests.get(
            endpoint,
            params=params,
            headers={"User-Agent": self._user_agent},
            timeout=int(cfg.collection_config.get("request_timeout_seconds", 30)),
        )
        resp.raise_for_status()
        payload = resp.json()
        return payload if isinstance(payload, dict) else None

    def collect_from_source(
        self, source_id: str, source_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        cfg = get_runtime_config()
        start_time = time.time()
        stats: Dict[str, Any] = {
            "source_id": source_id,
            "success": False,
            "articles_found": 0,
            "articles_saved": 0,
            "error_message": None,
            "processing_time": 0,
            "content_mode": source_config.get("content_mode", "full_text"),
        }

        if source_config.get("status") == "blocked":
            stats["success"] = True
            stats["error_message"] = "Source blocked in config"
            stats["processing_time"] = round(time.time() - start_time, 3)
            return stats

        try:
            limit = int(cfg.collection_config.get("max_articles_per_source", 5))
            fetch_limit = min(max(limit * 4, 15), 50)
            endpoint = str(source_config.get("url") or _API_URL)
            params = build_openalex_query_params(
                source_config,
                per_page=fetch_limit,
                api_key=self._api_key,
                mailto=self._mailto,
            )

            self._enforce_domain_rate_limit(
                "api.openalex.org",
                robots_delay=None,
                source_min_delay=source_config.get("min_delay_seconds"),
            )

            self._emit_log(
                "info",
                "collector.openalex.fetch_start",
                source_id=source_id,
                details={"endpoint": endpoint, "per_page": fetch_limit},
            )

            data = self._fetch_works(endpoint, params)
            if not data or not isinstance(data.get("results"), list):
                stats["error_message"] = "Empty or invalid OpenAlex API response"
                return stats

            works = data["results"]
            stats["articles_found"] = len(works)

            articles: List[CollectorArticleModel] = []
            for work in works:
                if not isinstance(work, Mapping):
                    continue
                try:
                    article = work_to_collector_article(work, source_id, source_config)
                except Exception as exc:
                    self._emit_log(
                        "warning",
                        "collector.openalex.work_parse_error",
                        source_id=source_id,
                        details={"error": str(exc), "work_id": work.get("id")},
                    )
                    continue
                if article is not None:
                    articles.append(article)

            stats["articles_saved"] = self._filter_and_save_articles(
                source_id, articles, limit=limit
            )
            stats["success"] = True

        except Exception as exc:
            stats["error_message"] = str(exc)
            self._emit_log(
                "error",
                "collector.openalex.error",
                source_id=source_id,
                details={"error": str(exc)},
            )
        finally:
            stats["processing_time"] = round(time.time() - start_time, 3)

        return stats
