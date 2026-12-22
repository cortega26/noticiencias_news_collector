#!/usr/bin/env python3
"""Read-only Source ROI Audit for the Noticiencias backend catalog (Plan 272).

Separates pure ROI evaluation (`evaluate_source_roi`) from read-only SQLite
statistics loading (`load_source_window_stats`) so the logic is deterministic,
fast, and unit-testable without touching production state.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

DEFAULT_SOURCES_PATH = (
    Path(__file__).resolve().parents[2] / "news_collector" / "config" / "sources.yaml"
)
DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "news_v3.db"


@dataclass(frozen=True)
class SourceWindowStats:
    """Aggregated ingestion and scoring counts for one source in a time window."""

    source_id: str
    total: int = 0
    completed: int = 0
    rejected: int = 0
    scored: int = 0
    low_score_count: int = 0
    high_score_count: int = 0
    avg_score: float | None = None
    consecutive_failures: int = 0


@dataclass(frozen=True)
class SourceRoiThresholds:
    """Configurable thresholds for flagging dead, high-rejection, or wasteful feeds."""

    min_rejection_articles: int = 10
    rejection_rate_threshold: float = 0.80
    min_scored_articles: int = 20
    low_score_rate_threshold: float = 0.45
    max_high_score_hits_for_waste: int = 1
    max_consecutive_failures: int = 10
    low_score_cutoff: float = 0.30
    high_score_cutoff: float = 0.75


@dataclass(frozen=True)
class SourceRoiFinding:
    """One actionable finding emitted for an active catalog source."""

    source_id: str
    category: str
    code: str
    severity: str
    summary: str
    metrics: dict[str, Any]


def _is_active_source(config: Mapping[str, Any]) -> bool:
    return bool(config.get("enabled", True)) and not bool(
        config.get("blacklisted", False)
    )


def evaluate_source_roi(
    sources: Mapping[str, Mapping[str, Any]],
    stats_by_source: Mapping[str, SourceWindowStats],
    thresholds: SourceRoiThresholds | None = None,
) -> list[SourceRoiFinding]:
    """Evaluate active sources against ROI and health thresholds (pure, no I/O)."""
    cfg = thresholds or SourceRoiThresholds()
    findings: list[SourceRoiFinding] = []

    for source_id in sorted(sources):
        source_cfg = sources[source_id]
        if not _is_active_source(source_cfg):
            continue

        category = str(source_cfg.get("category") or "unknown")
        stats = stats_by_source.get(source_id) or SourceWindowStats(source_id=source_id)

        if (
            stats.total == 0
            or stats.consecutive_failures >= cfg.max_consecutive_failures
        ):
            findings.append(
                SourceRoiFinding(
                    source_id=source_id,
                    category=category,
                    code="DEAD_SOURCE",
                    severity="high",
                    summary=(
                        f"Active source has {stats.total} articles in window "
                        f"and {stats.consecutive_failures} consecutive failures."
                    ),
                    metrics=asdict(stats),
                )
            )
            continue

        rejection_rate = stats.rejected / stats.total
        if (
            stats.total >= cfg.min_rejection_articles
            and rejection_rate >= cfg.rejection_rate_threshold
        ):
            findings.append(
                SourceRoiFinding(
                    source_id=source_id,
                    category=category,
                    code="HIGH_REJECTION",
                    severity="high",
                    summary=(
                        f"{stats.rejected}/{stats.total} articles rejected "
                        f"({rejection_rate * 100:.1f}%)."
                    ),
                    metrics={
                        **asdict(stats),
                        "rejection_rate": round(rejection_rate, 4),
                    },
                )
            )

        if stats.scored >= cfg.min_scored_articles:
            low_rate = stats.low_score_count / stats.scored
            if (
                low_rate >= cfg.low_score_rate_threshold
                and stats.high_score_count <= cfg.max_high_score_hits_for_waste
            ):
                findings.append(
                    SourceRoiFinding(
                        source_id=source_id,
                        category=category,
                        code="HIGH_LLM_WASTE",
                        severity="medium",
                        summary=(
                            f"{stats.low_score_count}/{stats.scored} scored articles "
                            f"below {cfg.low_score_cutoff:.2f} ({low_rate * 100:.1f}%) "
                            f"with only {stats.high_score_count} >= {cfg.high_score_cutoff:.2f}."
                        ),
                        metrics={
                            **asdict(stats),
                            "low_score_rate": round(low_rate, 4),
                        },
                    )
                )

    return findings


def load_source_window_stats(
    db_path: Path,
    *,
    days: int = 30,
    thresholds: SourceRoiThresholds | None = None,
) -> dict[str, SourceWindowStats]:
    """Load per-source ingestion/scoring stats from SQLite in read-only mode."""
    cfg = thresholds or SourceRoiThresholds()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")

    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        failures_by_source: dict[str, int] = {}
        try:
            for row in cur.execute("SELECT id, consecutive_failures FROM sources"):
                failures_by_source[str(row["id"])] = int(
                    row["consecutive_failures"] or 0
                )
        except sqlite3.OperationalError:
            failures_by_source = {}

        stats: dict[str, SourceWindowStats] = {}
        rows = cur.execute(
            """
            SELECT source_id,
                   COUNT(*) AS total,
                   SUM(CASE WHEN processing_status = 'completed' THEN 1 ELSE 0 END) AS completed,
                   SUM(CASE WHEN processing_status = 'rejected' THEN 1 ELSE 0 END) AS rejected,
                   SUM(CASE WHEN final_score IS NOT NULL THEN 1 ELSE 0 END) AS scored,
                   SUM(CASE WHEN final_score IS NOT NULL AND final_score < ? THEN 1 ELSE 0 END) AS low_score_count,
                   SUM(CASE WHEN final_score IS NOT NULL AND final_score >= ? THEN 1 ELSE 0 END) AS high_score_count,
                   AVG(CASE WHEN final_score IS NOT NULL THEN final_score END) AS avg_score
            FROM articles
            WHERE collected_date >= ?
            GROUP BY source_id
            """,
            (cfg.low_score_cutoff, cfg.high_score_cutoff, cutoff),
        ).fetchall()

        for row in rows:
            sid = str(row["source_id"])
            avg_raw = row["avg_score"]
            stats[sid] = SourceWindowStats(
                source_id=sid,
                total=int(row["total"] or 0),
                completed=int(row["completed"] or 0),
                rejected=int(row["rejected"] or 0),
                scored=int(row["scored"] or 0),
                low_score_count=int(row["low_score_count"] or 0),
                high_score_count=int(row["high_score_count"] or 0),
                avg_score=round(float(avg_raw), 4) if avg_raw is not None else None,
                consecutive_failures=failures_by_source.get(sid, 0),
            )

        for sid, fails in failures_by_source.items():
            if sid not in stats:
                stats[sid] = SourceWindowStats(
                    source_id=sid, consecutive_failures=fails
                )
        return stats
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sources",
        type=Path,
        default=DEFAULT_SOURCES_PATH,
        help="Path to sources.yaml",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to SQLite database (opened read-only)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Lookback window in days (default: 30)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON output",
    )
    parser.add_argument(
        "--fail-on-findings",
        action="store_true",
        help="Exit 1 when any finding is reported",
    )
    args = parser.parse_args(argv)

    sources = yaml.safe_load(args.sources.read_text(encoding="utf-8")) or {}
    stats = load_source_window_stats(args.db, days=args.days)
    findings = evaluate_source_roi(sources, stats)

    if args.json:
        payload = {
            "window_days": args.days,
            "active_sources": sum(
                1 for cfg in sources.values() if _is_active_source(cfg)
            ),
            "findings_count": len(findings),
            "findings": [asdict(item) for item in findings],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        active_count = sum(1 for cfg in sources.values() if _is_active_source(cfg))
        print(
            f"Source ROI audit (window={args.days}d, active_sources={active_count}): "
            f"{len(findings)} finding(s)"
        )
        for item in findings:
            print(
                f"  [{item.severity.upper():6}] {item.code:14} | "
                f"{item.source_id:24} ({item.category}) — {item.summary}"
            )

    if args.fail_on_findings and findings:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
