#!/usr/bin/env python3
"""Real, bounded Fact-Check Canary (Plan 265 / docs/AGENTS.md §5.1).

Evaluates the configured ``[llm.purpose_chains].fact_check`` verifier chain
against the deterministic golden adversarial corpus in
``tests/data/fact_check_eval/cases.jsonl`` (claim verification + full-draft
body claim audit).

Usage:
    python scripts/fact_check_canary.py [--cases tests/data/fact_check_eval/cases.jsonl]
                                        [--min-disputed-recall 0.85]
                                        [--max-false-disputed 0]
                                        [--require-keys]

Exit codes:
    0 = pass (or skipped when no remote LLM key is configured without --require-keys)
    1 = threshold failed
    2 = skipped with --require-keys
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from noticiencias.config_manager import load_config

from news_collector.components.editorial.ai_editor import EditorAgent
from news_collector.components.editorial.fact_check_correction import DerivedArticle
from news_collector.infrastructure.llm.attempts import provider_name
from news_collector.infrastructure.llm.factory import get_provider


@dataclass
class CanaryMetrics:
    total_claims: int = 0
    exact_claim_matches: int = 0
    expected_disputed: int = 0
    detected_disputed: int = 0
    false_disputed: int = 0
    unverified_calls: int = 0
    body_cases: int = 0
    body_correct: int = 0
    latencies_s: list[float] = field(default_factory=list)
    providers_used: dict[str, int] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)

    @property
    def disputed_recall(self) -> float:
        if self.expected_disputed == 0:
            return 1.0
        return self.detected_disputed / self.expected_disputed

    @property
    def body_accuracy(self) -> float:
        if self.body_cases == 0:
            return 1.0
        return self.body_correct / self.body_cases


def _remote_fact_check_configured() -> bool:
    cfg = load_config()
    chain = get_provider(purpose="fact_check", config=cfg)
    return any(
        provider_name(p) != "ollama" for p in getattr(chain, "providers", [chain])
    )


def _load_cases(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            cases.append(json.loads(stripped))
    return cases


def _record_provider(agent: EditorAgent, metrics: CanaryMetrics) -> None:
    info = getattr(agent, "last_fact_check_provider_info", None) or {}
    key = f"{info.get('provider', 'unknown')}:{info.get('model', 'unknown')}"
    metrics.providers_used[key] = metrics.providers_used.get(key, 0) + 1


def _run_claim_case(
    agent: EditorAgent, case: dict[str, Any], metrics: CanaryMetrics
) -> None:
    raw_claims = [
        {"label": item["label"], "status": "uncertain"} for item in case["claims"]
    ]
    started = time.monotonic()
    verified = agent._verify_fact_check_claims(
        raw_claims,
        case["source"],
        case["title"],
        case.get("content_mode", "full_text"),
    )
    metrics.latencies_s.append(time.monotonic() - started)
    _record_provider(agent, metrics)

    verdict = getattr(agent, "last_source_support_verdict", None) or {}
    if verdict.get("verification_status") != "reviewed":
        metrics.unverified_calls += 1
        metrics.failures.append(f"{case['id']}: unverified ({verdict.get('issues')})")

    for expected_item, actual_item in zip(case["claims"], verified, strict=True):
        expected = expected_item["expected"]
        actual = actual_item["status"]
        metrics.total_claims += 1
        if actual == expected:
            metrics.exact_claim_matches += 1
        if expected == "disputed":
            metrics.expected_disputed += 1
            if actual == "disputed":
                metrics.detected_disputed += 1
            else:
                metrics.failures.append(
                    f"{case['id']}: missed disputed (got {actual!r}) for {expected_item['label']!r}"
                )
        elif actual == "disputed":
            metrics.false_disputed += 1
            metrics.failures.append(
                f"{case['id']}: false disputed (expected {expected!r}) for {expected_item['label']!r}"
            )


def _run_body_case(
    agent: EditorAgent, case: dict[str, Any], metrics: CanaryMetrics
) -> None:
    article = DerivedArticle(
        content=case["body"],
        headlines=case.get("headlines") or {},
        enrichment_fields=case.get("enrichment") or {},
    )
    started = time.monotonic()
    result = agent._audit_body_claims(
        article,
        case["source"],
        content_mode=case.get("content_mode", "full_text"),
    )
    metrics.latencies_s.append(time.monotonic() - started)
    _record_provider(agent, metrics)

    metrics.body_cases += 1
    if result.status == "unverified":
        metrics.unverified_calls += 1
        metrics.failures.append(
            f"{case['id']}: body_audit unverified ({result.issues})"
        )
        return
    got_blocking = bool(result.blocking_findings)
    expected_blocking = bool(case["expected_blocking"])
    if got_blocking == expected_blocking:
        metrics.body_correct += 1
    else:
        metrics.failures.append(
            f"{case['id']}: body_audit blocking={got_blocking}, expected={expected_blocking}"
        )


def run_canary(cases_path: Path) -> CanaryMetrics:
    cfg = load_config()
    agent = EditorAgent(
        api_url=cfg.ollama.api_url,
        model=cfg.ollama.model,
        config=cfg,
    )
    metrics = CanaryMetrics()
    for case in _load_cases(cases_path):
        if case.get("kind") == "body_audit":
            _run_body_case(agent, case, metrics)
        else:
            _run_claim_case(agent, case, metrics)
    return metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "tests"
        / "data"
        / "fact_check_eval"
        / "cases.jsonl",
    )
    parser.add_argument("--min-disputed-recall", type=float, default=0.85)
    parser.add_argument("--max-false-disputed", type=int, default=0)
    parser.add_argument("--min-body-accuracy", type=float, default=0.66)
    parser.add_argument("--require-keys", action="store_true")
    args = parser.parse_args(argv)

    if not _remote_fact_check_configured():
        print("⏭️  FACT-CHECK CANARY SKIPPED: no remote fact_check provider configured")
        return 2 if args.require_keys else 0

    metrics = run_canary(args.cases)
    avg_lat = (
        sum(metrics.latencies_s) / len(metrics.latencies_s)
        if metrics.latencies_s
        else 0.0
    )
    summary = {
        "total_claims": metrics.total_claims,
        "exact_claim_matches": metrics.exact_claim_matches,
        "disputed_recall": round(metrics.disputed_recall, 3),
        "false_disputed": metrics.false_disputed,
        "body_cases": metrics.body_cases,
        "body_accuracy": round(metrics.body_accuracy, 3),
        "unverified_calls": metrics.unverified_calls,
        "avg_latency_s": round(avg_lat, 2),
        "providers_used": metrics.providers_used,
        "failures": metrics.failures,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    passed = (
        metrics.unverified_calls == 0
        and metrics.disputed_recall >= args.min_disputed_recall
        and metrics.false_disputed <= args.max_false_disputed
        and metrics.body_accuracy >= args.min_body_accuracy
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
