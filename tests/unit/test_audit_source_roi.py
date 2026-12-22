from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from news_collector.config.sources import (
    ALL_SOURCES,
    CATEGORY_CONFIG,
    collect_source_strategy_audit,
    validate_source_catalog,
)
from news_collector.validation.validator import ContentValidator
from scripts.ops.audit_source_roi import (
    SourceRoiThresholds,
    SourceWindowStats,
    evaluate_source_roi,
    load_source_window_stats,
    main,
)


def test_evaluate_source_roi_flags_dead_high_rejection_and_llm_waste() -> None:
    sources = {
        "dead_zero": {"category": "space", "enabled": True},
        "dead_failing": {"category": "medicine", "enabled": True},
        "noisy_rejected": {"category": "multidisciplinary", "enabled": True},
        "llm_burner": {"category": "technology", "enabled": True},
        "healthy_gold": {"category": "biology", "enabled": True},
        "already_blacklisted": {
            "category": "medicine",
            "enabled": True,
            "blacklisted": True,
        },
    }
    stats = {
        "dead_failing": SourceWindowStats(
            source_id="dead_failing", total=5, completed=5, consecutive_failures=12
        ),
        "noisy_rejected": SourceWindowStats(
            source_id="noisy_rejected", total=50, completed=4, rejected=46
        ),
        "llm_burner": SourceWindowStats(
            source_id="llm_burner",
            total=40,
            completed=40,
            scored=40,
            low_score_count=24,
            high_score_count=1,
            avg_score=0.31,
        ),
        "healthy_gold": SourceWindowStats(
            source_id="healthy_gold",
            total=30,
            completed=30,
            scored=30,
            low_score_count=1,
            high_score_count=12,
            avg_score=0.71,
        ),
    }

    findings = evaluate_source_roi(sources, stats, SourceRoiThresholds())
    by_id = {f.source_id: f.code for f in findings}

    assert by_id == {
        "dead_zero": "DEAD_SOURCE",
        "dead_failing": "DEAD_SOURCE",
        "noisy_rejected": "HIGH_REJECTION",
        "llm_burner": "HIGH_LLM_WASTE",
    }


def test_evaluate_source_roi_keeps_source_with_multiple_high_score_hits() -> None:
    sources = {"high_volume_mixed": {"category": "technology", "enabled": True}}
    stats = {
        "high_volume_mixed": SourceWindowStats(
            source_id="high_volume_mixed",
            total=100,
            completed=100,
            scored=100,
            low_score_count=50,
            high_score_count=6,
            avg_score=0.45,
        )
    }

    assert evaluate_source_roi(sources, stats) == []


def test_load_source_window_stats_and_cli_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE sources (id TEXT PRIMARY KEY, consecutive_failures INTEGER)"
    )
    conn.execute("""
        CREATE TABLE articles (
            id INTEGER PRIMARY KEY,
            source_id TEXT,
            collected_date TEXT,
            processing_status TEXT,
            final_score REAL
        )
        """)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn.execute("INSERT INTO sources VALUES ('bad_feed', 0)")
    conn.execute("INSERT INTO sources VALUES ('good_feed', 0)")
    for i in range(12):
        conn.execute(
            "INSERT INTO articles VALUES (?, 'bad_feed', ?, 'rejected', NULL)",
            (i + 1, today),
        )
    for i in range(5):
        conn.execute(
            "INSERT INTO articles VALUES (?, 'good_feed', ?, 'completed', 0.82)",
            (100 + i, today),
        )
    conn.commit()
    conn.close()

    stats = load_source_window_stats(db_path, days=30)
    assert stats["bad_feed"].rejected == 12
    assert stats["good_feed"].high_score_count == 5

    sources_path = tmp_path / "sources.yaml"
    sources_path.write_text(
        yaml.safe_dump(
            {
                "bad_feed": {"category": "medicine", "enabled": True},
                "good_feed": {"category": "space", "enabled": True},
            }
        ),
        encoding="utf-8",
    )

    rc = main(
        [
            "--sources",
            str(sources_path),
            "--db",
            str(db_path),
            "--days",
            "30",
            "--json",
            "--fail-on-findings",
        ]
    )
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["findings_count"] == 1
    assert out["findings"][0]["source_id"] == "bad_feed"
    assert out["findings"][0]["code"] == "HIGH_REJECTION"


@pytest.mark.parametrize(
    ("title", "expected_valid"),
    [
        ("APOD: 2026 December 14 – Wings of the Seagull Nebula", False),
        ("How to watch the Geminid meteor shower tonight", False),
        ("Best telescopes for beginners in 2026", False),
        ("Skywatching guide: planets visible in December", False),
        ("Winter solstice 2026 marks the shortest day of the year", False),
        ("NASA's Chandra Confirms Record-Breaking Black Hole Pair", True),
        ("New heart disease guidelines change how doctors calculate risk", True),
    ],
)
def test_plan_272_pre_llm_blocklist_filters_noise_only(
    title: str, expected_valid: bool
) -> None:
    validator = ContentValidator()
    article = {
        "title": title,
        "content": (
            f"{title}. "
            + "Researchers analyzed empirical observations and published peer-reviewed "
            "measurements with detailed methodology and reproducible results. " * 12
        ),
        "content_mode": "full_text",
    }
    result = validator.validate_article(article)
    assert result.is_valid is expected_valid


def test_plan_272_catalog_invariants_and_new_high_signal_sources() -> None:
    assert validate_source_catalog(ALL_SOURCES) == []
    assert collect_source_strategy_audit(ALL_SOURCES) == {}

    for cat in ("physics", "chemistry", "mathematics", "archaeology"):
        assert cat in CATEGORY_CONFIG

    expected_new = {
        "medrxiv",
        "plos_medicine",
        "paho_news_es",
        "who_news",
        "noirlab_es",
        "esa_webb",
        "aps_physics",
        "archaeology_mag",
        "elife",
        "cen_acs",
        "pesquisa_fapesp_pt",
        "the_conversation_br",
        "cnrs_lejournal_fr",
    }
    assert expected_new.issubset(set(ALL_SOURCES))
    for sid in expected_new:
        assert not ALL_SOURCES[sid].get("blacklisted", False)

    assert ALL_SOURCES["nasa_news"]["url"] == "https://www.nasa.gov/news-release/feed/"
    assert ALL_SOURCES["nasa_news"]["crawl_interval_seconds"] >= 3600
    assert ALL_SOURCES["deepmind_blog"]["enrichment_strategy"] == "http"
    assert ALL_SOURCES["medicalxpress"]["content_mode"] == "full_text"
    assert ALL_SOURCES["scitechdaily"]["content_mode"] == "full_text"
