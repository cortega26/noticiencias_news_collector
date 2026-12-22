"""Deterministic reranker enforcing source/topic/category caps and tie-breaking."""

from __future__ import annotations

import random
from collections import defaultdict
from typing import Any, DefaultDict, Dict, List, Optional


def _article_topics(article: Dict[str, Any]) -> List[str]:
    """Return enrichment topics list safely even when metadata/enrichment is None."""
    metadata = article.get("article_metadata")
    if not isinstance(metadata, dict):
        return []
    enrichment = metadata.get("enrichment")
    if not isinstance(enrichment, dict):
        return []
    topics = enrichment.get("topics")
    return topics if isinstance(topics, list) else []


def _article_category_key(article: Dict[str, Any]) -> Optional[str]:
    """Return normalized category key for portfolio diversity capping, or None."""
    raw = article.get("category") or article.get("editorial_category")
    if not raw:
        metadata = article.get("article_metadata")
        if isinstance(metadata, dict):
            editorial = metadata.get("editorial")
            if isinstance(editorial, dict):
                raw = editorial.get("category")
    if not raw or not isinstance(raw, str):
        return None
    normalized = raw.strip().casefold()
    return normalized or None


def rerank_articles(
    articles: List[Dict[str, Any]],
    limit: int,
    source_cap_percentage: float,
    topic_cap_percentage: float,
    seed: int,
    category_cap_percentage: Optional[float] = None,
) -> List[Dict[str, Any]]:
    if not articles:
        return []

    rng = random.Random(seed)  # noqa: S311
    shuffled = articles[:]
    rng.shuffle(shuffled)

    def tie_key(article: Dict[str, Any]):
        return (
            article.get("final_score", 0.0),
            article.get("published_date", ""),
            article.get("source_name", article.get("source_id", "")),
        )

    shuffled.sort(key=tie_key, reverse=True)

    max_source = max(1, int(limit * source_cap_percentage))
    max_topic = max(1, int(limit * topic_cap_percentage))
    max_category = (
        max(1, int(limit * category_cap_percentage))
        if category_cap_percentage is not None
        else None
    )
    source_counts: DefaultDict[str, int] = defaultdict(int)
    topic_counts: DefaultDict[str, int] = defaultdict(int)
    category_counts: DefaultDict[str, int] = defaultdict(int)

    reranked: List[Dict[str, Any]] = []
    for article in shuffled:
        if len(reranked) >= limit:
            break

        source = article.get("source_id") or article.get("source_name") or "unknown"
        topics = _article_topics(article)
        category_key = (
            _article_category_key(article) if max_category is not None else None
        )

        if source_counts[source] >= max_source:
            continue
        if topics and any(topic_counts[t] >= max_topic for t in topics):
            continue
        if (
            max_category is not None
            and category_key is not None
            and category_counts[category_key] >= max_category
        ):
            continue

        reranked.append(article)
        source_counts[source] += 1
        for t in topics:
            topic_counts[t] += 1
        if category_key is not None:
            category_counts[category_key] += 1

    return reranked[:limit]


__all__ = ["rerank_articles"]
