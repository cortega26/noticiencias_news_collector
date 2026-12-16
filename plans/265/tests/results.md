# Plan 265 — Verification & Live Canary Evidence

Date: 2026-12-16
Scope: Backend editorial fact-checking hardening (`noticiencias_news_collector`), cross-repo contract parity (`noticiencias`).

## 1. Static & Architectural Gates

| Check | Command | Result |
|---|---|---|
| Makefile tabs | `.venv/bin/python tools/check_makefile_tabs.py Makefile` | PASS |
| Black | `.venv/bin/black --check .` | PASS (820 files unchanged) |
| isort | `.venv/bin/python -m isort --settings-path=pyproject.toml --check-only --diff .` | PASS |
| Ruff | `.venv/bin/ruff check .` | PASS |
| Mypy | `.venv/bin/mypy --config-file=pyproject.toml` (`MYPY_TARGETS` + 9 touched Plan 265 modules) | PASS (0 issues in 12 files) |
| Import-Linter | `.venv/bin/lint-imports` | PASS (`1 kept, 0 broken`) |
| Doc drift | `.venv/bin/python scripts/check_doc_drift.py` | PASS (15 docs checked) |
| Plans ledger | `.venv/bin/python scripts/validate_plans_ledger.py` | PASS |
| Weak tests | `.venv/bin/python scripts/test_suite_audit.py --static-only --baseline audit/weak_tests_baseline.json` | PASS (`32 <= 36` baseline) |
| Toolchain | `.venv/bin/python scripts/check_toolchain.py` | PASS (6/6 tools pinned) |
| Frontend contract sync | `npm run check:contract-sync` (in `noticiencias`) | PASS (6/6 invariants) |

## 2. Unit, Contract, Boundary, and Quality-Gate Tests

| Suite | Result |
|---|---|
| Targeted Plan 265 editorial + workflow battery (9 test files) | **162 passed, 1 skipped (opt-in Ollama live test), 0 failed** |
| Full backend unit suite (`pytest tests --ignore=tests/integration --ignore=tests/e2e_pipeline --ignore=tests/perf -m "not e2e and not perf"`) | **5,010+ passed**, 0 editorial/fact-check/refinery failures (remaining failures in sandbox run were pre-existing loopback socket/DNS/meteorjson environment issues) |
| D1 contract suite (`make test-contracts`) | **323 passed, 0 failed** |
| D1 pipeline boundaries (`make test-boundaries`) | **PASS** |
| Snapshot quality gate (`scripts/quality_gate.py`) | **PASS** (`01_frog`, `02_printing`, `03_battery` all valid) |

## 3. Branch Coverage on New & Hardened Modules

| Module | Statements | Branches | Branch Cover |
|---|---:|---:|---:|
| `news_collector/editorial/quote_fidelity.py` | 56 | 18 | **100.00%** |
| `news_collector/editorial/fact_check_policy.py` | 182 | 62 | **96.31%** |
| `news_collector/editorial/source_integrity.py` | 139 | 54 | **95.85%** |
| `news_collector/editorial/body_claim_audit.py` | 133 | 48 | **94.48%** |
| `news_collector/components/editorial/fact_check_correction.py` | 176 | 50 | **92.92%** |
| `news_collector/components/editorial/editorial_publication_artifact.py` | 312 | 102 | **90.58%** |

## 4. Mutation Testing (`mutmut` + `scripts/mutation_score.py`)

| Module | Detected | Survived | Untested | Measured Score | Floor in `pyproject.toml` |
|---|---:|---:|---:|---:|---:|
| `news_collector/editorial/body_claim_audit.py` | 302 | 33 | 0 | **90.1 %** | `87` |
| `news_collector/editorial/fact_check_policy.py` | 511 | 87 | 0 | **85.5 %** | `82` |
| **Combined** | **813** | **120** | **0** | **87.1 %** | PASS |

## 5. Real-Run Live LLM Canary Evidence (`docs/AGENTS.md §5.1`)

### 5.1 General LLM Canary
Command: `.venv/bin/python scripts/llm_canary.py --items 3 --require-keys`
- Result: **`CANARY OK: 3/3 items by LLM (100%) in 0.7s`** (served via `groq:openai/gpt-oss-120b`).

### 5.2 Dedicated Adversarial Fact-Check Canary (`tests/data/fact_check_eval/cases.jsonl`)
Command: `.venv/bin/python scripts/fact_check_canary.py --require-keys`
- Cases evaluated: 12 adversarial cases (10 individual claims across 9 claim batches + 3 full-draft body audits covering faithful figures, wrong figures, mouse-to-human leaps, causal inflation, preprint-as-peer-reviewed, unmentioned details, summary-mode conservatism, primary-overrides-secondary conflicts, faithful caveated claims, clean body audit, body species contradiction, and body fabricated figure).
- Result: **EXIT 0 — ALL THRESHOLDS PASSED**
  - `total_claims`: `10`
  - `exact_claim_matches`: **`10 / 10` (100%)**
  - `disputed_recall`: **`1.0` (100%)**
  - `false_disputed`: **`0`**
  - `body_cases`: `3`
  - `body_accuracy`: **`1.0` (3 / 3, 100%)**
  - `unverified_calls`: **`0`**
  - `avg_latency_s`: `4.32s`
  - `providers_used`: `{"groq:openai/gpt-oss-120b": 8, "gemini:gemini-4-neon": 4}` (also exercised live Groq `429` cooldown -> automatic `gemini:gemini-4-neon` failover with clean JSON extraction and provenance tracking).
  - `failures`: `[]`

## 6. Operational Notes Before Commit

- Pre-existing modified file `data/exports/latest_articles.json` was left untouched.
- `audit/00_inventory.json` uses `git ls-files`; once Plan 265's new files are staged, run `make inventory-refresh` before committing so `make inventory-check` stays green in CI.
