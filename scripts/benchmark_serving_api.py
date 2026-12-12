#!/usr/bin/env python3
"""
benchmark_serving_api.py — deterministic benchmark for GET /v1/articles
(plan 045).

Builds a seeded SQLite database with configurable article/score-log/topic
distributions (no external calls, no network), then measures the ranked
query across representative cases:

  - warm p50/p95 latency
  - SQL statement count (via SQLAlchemy event hook)
  - response payload bytes
  - EXPLAIN QUERY PLAN fingerprint for unfiltered, source and one_topic

Cases: unfiltered, source filter, date filter, one-topic, multi-topic,
including the first page and page four via server-issued cursors.

Usage:
  .venv/bin/python -m scripts.benchmark_serving_api \
      --articles 10000 --score-logs-per-article 3 --samples 30 \
      --output reports/perf/serving_api-latest.json

The dataset is seeded (--seed, default 42), so two runs on the same seed
produce the same ordering, statement counts, and explain fingerprints —
timing variance is reported, not hidden.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi.testclient import TestClient
from sqlalchemy import event

from news_collector.serving import create_app
from news_collector.serving.api import ArticlesEnvelope
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article, ScoreLog

SOURCES = ["nature", "science", "esa", "nejm", "arxiv", "mit", "cell", "phys"]
CATEGORIES = ["science", "health", "technology", "space", "climate", "economy"]
TOPIC_POOL = [
    "genetics",
    "cancer",
    "ai",
    "quantum",
    "climate",
    "neuroscience",
    "astronomy",
    "physics",
    "biology",
    "medicine",
    "energy",
    "robotics",
]
TOPIC_PROB = 0.35  # probability an article carries each topic


BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)
PUBLISH_INTERVAL = timedelta(hours=7)


def seed_database(
    manager: DatabaseManager, n_articles: int, logs_per: int, seed: int
) -> None:
    """Insert n_articles with logs_per score logs each, deterministically.

    Uses bulk_save_objects (not per-row add/flush) so 100k-article datasets
    seed in seconds instead of minutes — the benchmark measures the query,
    not the insert path.
    """
    rng = random.Random(seed)
    base_time = BASE_TIME
    with manager.get_session() as session:
        articles = []
        for i in range(n_articles):
            source = SOURCES[i % len(SOURCES)]
            topics = [t for t in TOPIC_POOL if rng.random() < TOPIC_PROB] or [
                TOPIC_POOL[0]
            ]
            articles.append(
                Article(
                    title=f"Benchmark article {i}",
                    url=f"https://example.com/benchmark/{i}",
                    summary="Benchmark summary " * 5,
                    source_id=source,
                    source_name=source.capitalize(),
                    category=CATEGORIES[i % len(CATEGORIES)],
                    final_score=rng.uniform(0.1, 0.99),
                    published_date=base_time - PUBLISH_INTERVAL * i,
                    collected_date=base_time - timedelta(minutes=i * 13),
                    processing_status="completed",
                    cluster_id=f"cluster-{i % 40}",
                    article_metadata={"enrichment": {"topics": topics}},
                    keywords=topics,
                    score_components={
                        "source_credibility": rng.uniform(0.2, 1.0),
                        "recency": rng.uniform(0.2, 1.0),
                        "content_quality": rng.uniform(0.2, 1.0),
                        "engagement_potential": rng.uniform(0.2, 1.0),
                    },
                )
            )
        session.bulk_save_objects(articles)
        session.flush()
        # bulk_save_objects does not refresh PKs into the objects; re-read
        # the ids in insertion order to attach score logs to the right rows.
        rows = (
            session.query(Article.id).order_by(Article.id.asc()).limit(n_articles).all()
        )
        article_ids = [row[0] for row in rows]
        logs = []
        for i, article_id in enumerate(article_ids):
            article = articles[i]
            for log_i in range(logs_per):
                logs.append(
                    ScoreLog(
                        article_id=article_id,
                        score_version="1.0",
                        calculated_at=base_time - timedelta(hours=log_i * 3 + (i % 5)),
                        final_score=article.final_score + rng.uniform(-0.05, 0.05),
                        score_explanation={
                            "key_strengths": ["Fuente confiable", "Relevante"],
                            "component_breakdown": {},
                        },
                        algorithm_weights={"source_credibility": 0.25},
                    )
                )
        session.bulk_save_objects(logs)
        session.commit()


def explain_fingerprint(manager: DatabaseManager, sql: str) -> str:
    """Return a stable fingerprint of EXPLAIN QUERY PLAN output.

    SQLite requires bound parameters when the statement uses placeholders
    (as ORM SQL always does). We re-execute the captured SELECT with dummy
    values supplied in placeholder order via raw sqlite3, bypassing
    SQLAlchemy's parameter distillation.
    """
    import sqlite3

    db_path = manager.config.get("path") if hasattr(manager, "config") else None
    if db_path is None:
        engine = getattr(manager, "engine", None) or getattr(manager, "_engine", None)
        db_path = engine.url.database if engine is not None else None
    if db_path is None:
        return ""
    conn = sqlite3.connect(str(db_path))
    try:
        n_params = sql.count("?")
        params = tuple("__b__" if i % 2 == 0 else 0.0 for i in range(n_params))
        rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    finally:
        conn.close()
    lines = [" ".join(str(c) for c in row) for row in rows]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16]


def measure_case(
    client: TestClient, params: Dict[str, Any]
) -> Tuple[float, int, ArticlesEnvelope]:
    """Measure the HTTP exchange only. Reject failed or malformed responses."""
    start = time.perf_counter()
    response = client.get("/v1/articles", params=params)
    elapsed_ms = (time.perf_counter() - start) * 1000
    response.raise_for_status()
    page = ArticlesEnvelope.model_validate_json(response.content)
    if page.pagination.returned != len(page.data):
        raise ValueError("Inconsistent article count")
    return elapsed_ms, len(response.content), page


def p95(samples: List[float]) -> float:
    """Empirical percentile by nearest rank, for nonempty samples."""
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def _fourth_page_cursor(client: TestClient) -> str:
    params: Dict[str, Any] = {"page_size": 20}
    for _ in range(3):
        _, _, page = measure_case(client, params)
        if len(page.data) != 20 or not page.pagination.next_cursor:
            raise ValueError("Expected three full pages and a fourth-page cursor")
        params["cursor"] = page.pagination.next_cursor
    return params["cursor"]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--articles", type=int, default=10_000)
    parser.add_argument("--score-logs-per-article", type=int, default=3)
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args(argv)

    if args.articles < 80 or args.samples < 1 or args.score_logs_per_article < 0:
        parser.error(
            "require articles >= 80, samples >= 1 and score-logs-per-article >= 0"
        )

    with tempfile.TemporaryDirectory(prefix="bench-serving-") as tmpdir:
        db_path = Path(tmpdir) / "bench.db"
        with closing(DatabaseManager({"type": "sqlite", "path": db_path})) as manager:
            seed_database(
                manager, args.articles, args.score_logs_per_article, args.seed
            )
            with closing(TestClient(create_app(database_manager=manager))) as client:
                results = _benchmark(manager, client, args.articles, args.samples)
            checksum = _dataset_checksum(manager)

    out = {
        "dataset": {
            "articles": args.articles,
            "score_logs_per_article": args.score_logs_per_article,
            "seed": args.seed,
            "checksum": checksum,
        },
        "environment": {
            "database": "sqlite",
            "db_path": str(db_path),
            "python": __import__("sys").version.split()[0],
        },
        "cases": results,
    }
    report = json.dumps(out, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    print(report)
    return 0


def _benchmark(
    manager: DatabaseManager, client: TestClient, articles: int, samples: int
) -> Dict[str, Any]:
    cutoff = BASE_TIME - PUBLISH_INTERVAL * (articles // 4 - 1)
    cases = {
        "unfiltered": {},
        "source": {"source": ["nature"]},
        "date": {"date_from": cutoff.isoformat()},
        "one_topic": {"topic": ["genetics"]},
        "multi_topic": {"topic": ["genetics", "ai"]},
        "deep_cursor": {"cursor": _fourth_page_cursor(client)},
    }
    statements: List[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith(("select", "with")):
            statements.append(statement)

    engines = _all_engines(manager)
    for engine in engines:
        event.listen(engine, "before_cursor_execute", capture)
    results = {}
    try:
        for case, params in cases.items():
            measure_case(client, params)  # Unmeasured warm-up.
            latencies = []
            counts = set()
            for _ in range(samples):
                statements.clear()
                elapsed, size, _ = measure_case(client, params)
                latencies.append(elapsed)
                counts.add(len(statements))
            if len(counts) != 1 or not statements:
                raise ValueError(f"Missing or inconsistent SELECT count for {case}")
            results[case] = {
                "p50_ms": round(statistics.median(latencies), 3),
                "p95_ms": round(p95(latencies), 3),
                "min_ms": round(min(latencies), 3),
                "max_ms": round(max(latencies), 3),
                "payload_bytes": size,
                "statement_count": len(statements),
                "explain_fingerprint": (
                    explain_fingerprint(manager, statements[0])
                    if case in ("unfiltered", "source", "one_topic")
                    else ""
                ),
            }
    finally:
        for engine in engines:
            event.remove(engine, "before_cursor_execute", capture)
    return results


def _all_engines(manager: DatabaseManager) -> List[Any]:
    engines = []
    engine = getattr(manager, "engine", None)
    if engine is not None:
        engines.append(engine)
    session_engine = getattr(manager, "_engine", None)
    if session_engine is not None and session_engine not in engines:
        engines.append(session_engine)
    return engines


def _dataset_checksum(manager: DatabaseManager) -> str:
    with manager.get_session() as session:
        n_articles = session.query(Article).count()
        n_logs = session.query(ScoreLog).count()
        top = (
            session.query(Article.final_score)
            .order_by(Article.final_score.desc(), Article.id.desc())
            .limit(5)
            .all()
        )
    raw = f"{n_articles}|{n_logs}|{top}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


if __name__ == "__main__":
    import sys

    sys.exit(main())
