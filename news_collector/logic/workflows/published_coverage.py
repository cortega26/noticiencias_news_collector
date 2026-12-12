"""Plan 252: a study already published never returns as a candidate.

Root cause: the backend did not record which study it published. The study's
DOI is resolved at publication time and lived only in the frontend markdown;
the article row keeps the RSS DOI (often missing) and its state does not
reliably say "published". So the system that builds the candidate list could
not know a study was already told.

The registry (``published_posts``) is that record: synced from the frontend
``main`` at every publication run and written when a PR is created. Every
consumer reads it: the export, triage, the daily autopublisher and the
refinery gate.

Two signals, with different weight:

- **DOI coverage (hard block).** A candidate whose DOI matches the DOI of a
  ``role: primary`` source of a registered post tells the same study again.
  Only primary sources count: a press release that links a background paper
  must not block a new study.
- **Title similarity (hold for a person).** Stories without a DOI are only
  caught by the candidate's title against the post's original source titles
  and ``source_url`` slug. A match marks a possible duplicate; it never
  rejects on its own.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from sqlalchemy import or_

from news_collector.editorial.primary_sources import doi_of
from news_collector.enrichment.primary_source_screen import SCREEN_KEY
from news_collector.logic.workflows.published_content_utils import (
    parse_frontmatter_file,
)
from news_collector.storage.models import Article, PublishedPostRecord
from news_collector.utils.logger import get_logger
from news_collector.utils.similarity import feature_similarity, text_features

logger = get_logger().create_module_logger(__name__)

#: Plan 252 backtest: the only real duplicate scored 0.49, the highest
#: unrelated candidate 0.36. One positive sample: provisional.
SIMILARITY_THRESHOLD = 0.45


@dataclass(frozen=True)
class PublishedPost:
    slug: str
    refinery_id: str | None
    dois: frozenset[str]
    #: One vector per original-language text (source_url slug, each source
    #: title): a concatenation dilutes the one title that matches.
    features: tuple[Counter[str], ...]


@dataclass(frozen=True)
class Coverage:
    doi: str
    covered_by: str  # post slug


# --- Reading posts -----------------------------------------------------------


def _doi(value: Any) -> str | None:
    return doi_of(str(value)) if value else None


def post_primary_dois(frontmatter: Mapping[str, Any]) -> set[str]:
    """DOIs of the post's ``role: primary`` sources (``doi`` field or doi.org URL)."""
    out: set[str] = set()
    for source in frontmatter.get("sources") or []:
        if not isinstance(source, Mapping) or source.get("role") != "primary":
            continue
        for value in (source.get("doi"), source.get("url")):
            doi = _doi(value)
            if doi:
                out.add(doi)
    return out


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _mappings(values: Any) -> list[Mapping[str, Any]]:
    return [value for value in values or [] if isinstance(value, Mapping)]


def _url_slug(url: Any) -> str:
    """Last path segment of ``url`` as words (``a-b_c`` -> ``a b c``)."""
    path = str(url or "").split("?")[0].rstrip("/")
    return re.sub(r"[-_]+", " ", path.rsplit("/", 1)[-1])


def _post_texts(frontmatter: Mapping[str, Any]) -> list[str]:
    """The post's original-language identity: source_url slug + source titles."""
    texts = [_url_slug(frontmatter.get("source_url"))]
    texts.extend(
        str(source.get("title") or "")
        for source in _mappings(frontmatter.get("sources"))
    )
    return [text for text in texts if text.strip()]


def post_record(path: Path) -> dict[str, Any]:
    """Registry fields for one post file."""
    frontmatter = parse_frontmatter_file(path)
    raw_id = frontmatter.get("refinery_id")
    refinery_id = str(raw_id).strip() if raw_id is not None else None
    return {
        "slug": path.stem,
        "refinery_id": refinery_id or None,
        "article_id": (
            int(refinery_id) if refinery_id and refinery_id.isdigit() else None
        ),
        "dois": sorted(post_primary_dois(frontmatter)),
        "source_texts": _post_texts(frontmatter),
    }


def read_post_records(posts_dir: Path) -> list[dict[str, Any]]:
    """Every post in ``posts_dir``; an unreadable file is logged and skipped.

    One broken file must not hide every other post from the check.
    """
    return _scan_posts(posts_dir)[0]


def _scan_posts(posts_dir: Path) -> tuple[list[dict[str, Any]], set[str]]:
    # Enumerate before parsing. A directory read failure must abort the sync,
    # while a single malformed post must keep its last known coverage.
    try:
        paths = sorted(path for path in posts_dir.iterdir() if path.suffix == ".md")
    except (FileNotFoundError, NotADirectoryError):
        # Refinery treats a missing checkout like an empty one (ValueError).
        return [], set()
    records = []
    for path in paths:
        try:
            records.append(post_record(path))
        except Exception as exc:  # noqa: BLE001 - logged, one file never hides the rest
            logger.error("Plan 252: no se pudo leer {}: {!r}", path, exc)
    return records, {path.stem for path in paths}


# --- Registry ----------------------------------------------------------------


def _upsert(session: Any, record: Mapping[str, Any], state: str) -> None:
    row = session.get(PublishedPostRecord, record["slug"])
    if row is None:
        row = PublishedPostRecord(slug=record["slug"])
        session.add(row)
    row.refinery_id = record["refinery_id"]
    row.article_id = record["article_id"]
    row.state = state
    row.dois = list(record["dois"])
    row.source_texts = list(record["source_texts"])
    row.updated_at = datetime.now(timezone.utc)


def _live_article_filter() -> Any:
    """An open PR (``publishing``) or a deploy (``published_at``)."""
    return or_(
        Article.processing_status == "publishing", Article.published_at.isnot(None)
    )


def sync_published_posts(db_manager: Any, posts_dir: Path) -> int:
    """Make the registry match the frontend ``main`` checkout at ``posts_dir``.

    Every post on main is ``published``; a ``published`` row no longer on main
    (the post was removed) is dropped. An ``in_flight`` row whose article is no
    longer live (its PR was closed or rejected) is dropped too. Returns the
    number of successfully read posts. A checkout without readable posts
    raises instead of wiping the registry.
    """
    records, present = _scan_posts(posts_dir)
    if not records:
        raise ValueError(f"Plan 252: sin posts en {posts_dir}; registro intacto")
    with db_manager.get_session() as session:
        for record in records:
            _upsert(session, record, "published")
        _drop_rows_off_main(session, present)
    return len(records)


def _drop_rows_off_main(session: Any, on_main: set[str]) -> None:
    """Drop removed posts and the PR rows whose article is no longer live."""
    live_ids = {
        row.id for row in session.query(Article.id).filter(_live_article_filter())
    }
    for row in session.query(PublishedPostRecord).all():
        if row.slug not in on_main and (
            row.state == "published" or row.article_id not in live_ids
        ):
            session.delete(row)


def register_in_flight(db_manager: Any, post_path: Path) -> None:
    """Record the post an open PR proposes, so a second outlet's version of the
    same study cannot reach a PR while this one is open."""
    record = post_record(post_path)
    with db_manager.get_session() as session:
        existing = session.get(PublishedPostRecord, record["slug"])
        if existing is not None and existing.state == "published":
            return
        _upsert(session, record, "in_flight")


def load_registry(db_manager: Any) -> list[PublishedPost]:
    """Posts that count: on main, or proposed by a PR whose article is live."""
    with db_manager.get_session() as session:
        live_ids = {
            row.id for row in session.query(Article.id).filter(_live_article_filter())
        }
        rows = session.query(PublishedPostRecord).all()
        return [
            PublishedPost(
                slug=row.slug,
                refinery_id=row.refinery_id,
                dois=frozenset(row.dois or []),
                features=tuple(text_features(t) for t in row.source_texts or []),
            )
            for row in rows
            if row.state == "published" or row.article_id in live_ids
        ]


# --- Candidates ----------------------------------------------------------------


def _metadata(article: Mapping[str, Any]) -> Mapping[str, Any]:
    metadata = article.get("article_metadata") or article.get("metadata") or {}
    return metadata if isinstance(metadata, Mapping) else {}


def candidate_dois(article: Mapping[str, Any]) -> set[str]:
    """Every DOI the candidate is known to report on, normalized.

    Reads the ``doi`` field, ``source_metadata.doi``, the screen's stored DOIs
    and, at publication time, the resolved ``primary_sources``.
    """
    metadata = _metadata(article)
    values: list[Any] = [
        article.get("doi"),
        _mapping(metadata.get("source_metadata")).get("doi"),
        *(_mapping(metadata.get(SCREEN_KEY)).get("dois") or []),
    ]
    for link in _mappings(article.get("primary_sources")):
        values.extend([link.get("doi"), link.get("url")])
    return {doi for doi in (_doi(v) for v in values) if doi}


def stored_dois(db_manager: Any, article_id: Any) -> set[str]:
    """DOIs the database holds for one article, screen included.

    The contract guard strips ``primary_source_screen`` (a lifecycle key)
    before the refinery sees the payload, so the gate reads it from the row.
    """
    try:
        numeric_id = int(article_id)
    except (TypeError, ValueError):
        return set()
    with db_manager.get_session() as session:
        row = (
            session.query(Article.doi, Article.article_metadata)
            .filter(Article.id == numeric_id)
            .first()
        )
    if row is None:
        return set()
    return candidate_dois(
        {"doi": row.doi, "article_metadata": row.article_metadata or {}}
    )


def find_doi_coverage(
    dois: Iterable[str],
    posts: Iterable[PublishedPost],
    *,
    own_id: str | int | None = None,
) -> Coverage | None:
    """The first registered post that already reports one of ``dois``.

    ``own_id`` skips the candidate's own post (resumed or reprocessed).
    """
    wanted = set(dois)
    if not wanted:
        return None
    own = str(own_id) if own_id is not None else None
    for post in posts:
        if own is not None and post.refinery_id == own:
            continue
        hit = sorted(wanted & post.dois)
        if hit:
            return Coverage(doi=hit[0], covered_by=post.slug)
    return None


def find_similar_post(
    title: str,
    posts: Iterable[PublishedPost],
    *,
    own_id: str | int | None = None,
    threshold: float = SIMILARITY_THRESHOLD,
) -> tuple[str, float] | None:
    """``(slug, score)`` of the most similar post at or above ``threshold``."""
    features = text_features(title)
    own = str(own_id) if own_id is not None else None
    scored = [
        (post.slug, _post_score(features, post))
        for post in posts
        if own is None or post.refinery_id != own
    ]
    best = max(scored, key=lambda item: item[1], default=None)
    if best is None or best[1] < threshold:
        return None
    return best[0], round(best[1], 3)


def _post_score(features: Counter[str], post: PublishedPost) -> float:
    """Best match between ``features`` and any of the post's texts."""
    return max(
        (feature_similarity(features, vector) for vector in post.features),
        default=0.0,
    )


def covered_article_ids(
    db_manager: Any, article_ids: Iterable[int], posts: list[PublishedPost]
) -> dict[int, Coverage]:
    """``{article_id: coverage}`` for the given candidates whose study is told."""
    ids = sorted({int(i) for i in article_ids})
    if not ids or not posts:
        return {}
    with db_manager.get_session() as session:
        rows = (
            session.query(Article.id, Article.doi, Article.article_metadata)
            .filter(Article.id.in_(ids))
            .all()
        )
    out: dict[int, Coverage] = {}
    for row in rows:
        payload = {"doi": row.doi, "article_metadata": row.article_metadata or {}}
        hit = find_doi_coverage(candidate_dois(payload), posts, own_id=row.id)
        if hit is not None:
            out[int(row.id)] = hit
    return out
