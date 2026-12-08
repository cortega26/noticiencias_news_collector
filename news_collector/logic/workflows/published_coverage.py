"""Plan 252: a study already published never returns as a candidate.

Two signals, with different weight:

- **DOI coverage (hard block).** A candidate whose DOI matches the DOI of a
  ``role: primary`` source of a published post — or of an article with an open
  PR — tells the same study again. Only primary sources count: a press
  release that links a background paper must not block a new study.
- **Title similarity (hold for a person).** Stories without a DOI are only
  caught by the candidate's title against the post's original source titles
  and ``source_url`` slug. A match marks a possible duplicate; it never
  rejects on its own.

The candidate's DOIs belong to its source page and are stored by the
primary-source screen; coverage changes with every publication, so it is
computed when read (triage) and at the refinery gate, never cached.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from news_collector.editorial.primary_sources import doi_of
from news_collector.enrichment.primary_source_screen import SCREEN_KEY
from news_collector.logic.workflows.published_content_utils import (
    parse_frontmatter_file,
)
from news_collector.utils.logger import get_logger
from news_collector.utils.similarity import feature_similarity, text_features

logger = get_logger().create_module_logger(__name__)

#: Plan 252 backtest: the only real duplicate scored 0.49, the highest
#: unrelated candidate 0.36. One positive sample: provisional.
SIMILARITY_THRESHOLD = 0.45
#: The publication pipeline's frontend clone (reset to ``origin/main`` on
#: every publish run). Triage reads it; the refinery gate re-checks fresh.
PUBLICATION_POSTS_DIR = Path("temp/target/src/content/posts")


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
    covered_by: str  # post slug, or "articulo <id>" for an open PR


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


def _post_texts(frontmatter: Mapping[str, Any]) -> list[str]:
    """The post's original-language identity: source_url slug + source titles."""
    url = str(frontmatter.get("source_url") or "").split("?")[0].rstrip("/")
    texts = [re.sub(r"[-_]+", " ", url.rsplit("/", 1)[-1])] if url else []
    texts.extend(
        str(source.get("title") or "")
        for source in frontmatter.get("sources") or []
        if isinstance(source, Mapping)
    )
    return [text for text in texts if text.strip()]


def read_post(path: Path) -> PublishedPost:
    frontmatter = parse_frontmatter_file(path)
    refinery_id = frontmatter.get("refinery_id")
    return PublishedPost(
        slug=path.stem,
        refinery_id=str(refinery_id).strip() if refinery_id is not None else None,
        dois=frozenset(post_primary_dois(frontmatter)),
        features=tuple(text_features(text) for text in _post_texts(frontmatter)),
    )


_CACHE: dict[Path, tuple[tuple[int, int], list[PublishedPost]]] = {}


def load_published_posts(posts_dir: Path) -> list[PublishedPost]:
    """Every post in ``posts_dir``; re-read only when a file changes.

    A post that cannot be parsed is logged and skipped: one broken file must
    not hide every other post from the check.
    """
    paths = sorted(posts_dir.glob("*.md"))
    key = (len(paths), max((p.stat().st_mtime_ns for p in paths), default=0))
    cached = _CACHE.get(posts_dir)
    if cached is not None and cached[0] == key:
        return cached[1]
    posts: list[PublishedPost] = []
    for path in paths:
        try:
            posts.append(read_post(path))
        except Exception as exc:  # noqa: BLE001 - logged, one file never hides the rest
            logger.error("Plan 252: no se pudo leer {}: {!r}", path, exc)
    _CACHE[posts_dir] = (key, posts)
    return posts


def _metadata(article: Mapping[str, Any]) -> Mapping[str, Any]:
    metadata = article.get("article_metadata") or article.get("metadata") or {}
    return metadata if isinstance(metadata, Mapping) else {}


def candidate_dois(article: Mapping[str, Any]) -> set[str]:
    """Every DOI the candidate is known to report on, normalized.

    Reads the ``doi`` field, ``source_metadata.doi``, the screen's stored DOIs
    and, at publication time, the resolved ``primary_sources``.
    """
    metadata = _metadata(article)
    source_metadata = metadata.get("source_metadata") or {}
    screen = metadata.get(SCREEN_KEY) or {}
    values: list[Any] = [article.get("doi")]
    if isinstance(source_metadata, Mapping):
        values.append(source_metadata.get("doi"))
    if isinstance(screen, Mapping):
        values.extend(screen.get("dois") or [])
    for link in article.get("primary_sources") or []:
        if isinstance(link, Mapping):
            values.extend([link.get("doi"), link.get("url")])
    return {doi for doi in (_doi(v) for v in values) if doi}


def find_doi_coverage(
    dois: Iterable[str],
    posts: Iterable[PublishedPost],
    *,
    in_flight: Mapping[str, int] | None = None,
    own_id: str | int | None = None,
) -> Coverage | None:
    """The first post (or open-PR article) that already reports one of ``dois``.

    ``own_id`` skips the candidate's own post and its own open PR, so an
    article resuming its publication never blocks itself.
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
    for doi in sorted(wanted):
        article_id = (in_flight or {}).get(doi)
        if article_id is not None and str(article_id) != own:
            return Coverage(doi=doi, covered_by=f"articulo {article_id}")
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
    best: tuple[str, float] | None = None
    for post in posts:
        if own is not None and post.refinery_id == own:
            continue
        score = max(
            (feature_similarity(features, vector) for vector in post.features),
            default=0.0,
        )
        if score >= threshold and (best is None or score > best[1]):
            best = (post.slug, round(score, 3))
    return best


def in_flight_dois(db_manager: Any) -> dict[str, int]:
    """``{doi: article_id}`` for articles with an open PR (``publishing``).

    Their posts are not on ``main`` yet, so a second outlet's version of the
    same study could otherwise reach a PR while the first one is open.
    """
    from news_collector.storage.models import Article

    with db_manager.get_session() as session:
        rows = (
            session.query(Article.id, Article.doi, Article.article_metadata)
            .filter(Article.processing_status == "publishing")
            .all()
        )
    out: dict[str, int] = {}
    for row in rows:
        payload = {"doi": row.doi, "article_metadata": row.article_metadata or {}}
        for doi in candidate_dois(payload):
            out.setdefault(doi, int(row.id))
    return out


def stored_dois(db_manager: Any, article_id: Any) -> set[str]:
    """DOIs the database holds for one article, screen included.

    The contract guard strips ``primary_source_screen`` (a lifecycle key)
    before the refinery sees the payload, so the gate reads it from the row.
    """
    from news_collector.storage.models import Article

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
