.PHONY: bootstrap lint lint-fix fix-makefile-tabs type typecheck coverage-full test test-all test-integration test-e2e e2e perf audit security build clean help bump-version audit-todos audit-todos-baseline audit-todos-check docs-api docs format audit-issues config-docs config-docs-check docs-config-fields bootstrap-refinery test-refinery bootstrap-security docs-check docs-review toolchain-check lock-parity-check lint-imports deps-check test-parallel test-audit weak-tests-baseline weak-tests-check editorial-eval-install editorial-eval-replay

VENV ?= .venv
VENV_REFINERY ?= .venv-refinery
VENV_SECURITY ?= .venv-security
ifeq ($(OS),Windows_NT)
BIN_DIR := Scripts
PYTHON ?= python
else
BIN_DIR := bin
PYTHON ?= python3
endif

PYTHON_BIN := $(VENV)/$(BIN_DIR)/python
PIP := $(PYTHON_BIN) -m pip
PYTEST := $(PYTHON_BIN) -m pytest
RUFF := $(PYTHON_BIN) -m ruff
MYPY := $(PYTHON_BIN) -m mypy
ALEMBIC := $(PYTHON_BIN) -m alembic
BLACK := $(PYTHON_BIN) -m black
ISORT := $(PYTHON_BIN) -m isort
PRE_COMMIT := $(PYTHON_BIN) -m pre_commit
PDOC := $(PYTHON_BIN) -m pdoc
PIP_AUDIT := $(PYTHON_BIN) -m pip_audit
BANDIT := $(PYTHON_BIN) -m bandit
SEMGREP := $(VENV_SECURITY)/$(BIN_DIR)/semgrep

# Refinery Environment
PIP_REFINERY := $(VENV_REFINERY)/$(BIN_DIR)/pip
PYTHON_REFINERY := $(VENV_REFINERY)/$(BIN_DIR)/python

# Security tool Environment (semgrep is a pinned tool, not an audited dependency)
PYTHON_SECURITY := $(VENV_SECURITY)/$(BIN_DIR)/python

REPORTS_DIR := reports
COVERAGE_DIR := $(REPORTS_DIR)/coverage
PERF_DIR := $(REPORTS_DIR)/perf
E2E_DIR := $(REPORTS_DIR)/e2e
SECURITY_DIR := $(REPORTS_DIR)/security
EDITORIAL_EVAL_DIR := $(REPORTS_DIR)/editorial-eval
PLACEHOLDER_REPORT_JSON := $(REPORTS_DIR)/placeholders.json
PLACEHOLDER_REPORT_MD := $(REPORTS_DIR)/placeholders.md
PLACEHOLDER_SARIF := $(REPORTS_DIR)/placeholder-audit.sarif
PLACEHOLDER_COMMENT := $(REPORTS_DIR)/placeholder-comment.md
PLACEHOLDER_BASE ?= $(shell \
	if git rev-parse --verify origin/main >/dev/null 2>&1; then \
		echo origin/main; \
	elif git rev-parse --verify main >/dev/null 2>&1; then \
		echo main; \
	else \
		echo HEAD; \
	fi)
PLACEHOLDER_PATTERNS := tools/placeholder_patterns.yml
PIP_AUDIT_REPORT := $(SECURITY_DIR)/pip-audit.json
BANDIT_REPORT := $(SECURITY_DIR)/bandit.json
GITLEAKS_REPORT := $(SECURITY_DIR)/gitleaks.json
SECURITY_STATUS := $(SECURITY_DIR)/status.json
BOOTSTRAP_STAMP := $(VENV)/.bootstrap-complete
BOOTSTRAP_REFINERY_STAMP := $(VENV_REFINERY)/.bootstrap-complete
BOOTSTRAP_SECURITY_STAMP := $(VENV_SECURITY)/.bootstrap-complete

CONFIG_FILE ?= $(CURDIR)/config.toml
KEY ?=
EXTRA ?=
AUDIT_ISSUES_FLAGS ?=

.DEFAULT_GOAL := help

PYTHON_MAJOR := 3
PYTHON_MINOR := 13

$(BOOTSTRAP_STAMP): requirements.lock requirements-security.lock
	@echo "[bootstrap] Setting up virtual environment in $(VENV)"
	@if [ -d $(VENV) ]; then \
		if ! $(VENV)/$(BIN_DIR)/python -c "import sys; v=sys.version_info; sys.exit(0 if (v.major,v.minor)==($(PYTHON_MAJOR),$(PYTHON_MINOR)) else 1)" 2>/dev/null; then \
			echo "[bootstrap] Existing venv Python version mismatch or broken, recreating..."; \
			rm -rf $(VENV); \
		elif ! $(VENV)/$(BIN_DIR)/python -c "import pytest, mypy, ruff, black, isort" 2>/dev/null; then \
			echo "[bootstrap] Existing venv missing key packages, recreating..."; \
			rm -rf $(VENV); \
		fi \
	fi
	@test -d $(VENV) || $(PYTHON) -m venv $(VENV)
	@$(PYTHON_BIN) -m ensurepip --upgrade 2>/dev/null || true
	@$(PYTHON_BIN) -m pip install --upgrade pip
	@$(PYTHON_BIN) -m pip install --no-deps --require-hashes -r requirements.lock
	@$(PYTHON_BIN) -m pip install --no-deps --require-hashes -r requirements-security.lock
	@$(PYTHON_BIN) -m pip uninstall -y orjson
	@$(PYTHON_BIN) scripts/patch_scrapling_metadata.py
	@# Gate tools are pinned to the pre-commit revisions; the single source of
	@# truth is .pre-commit-config.yaml and `make toolchain-check` fails on drift.
	@# virtualenv (via pre-commit) older than 21.15 caps filelock<4 and silently
	@# downgraded the lock's patched filelock to a vulnerable 3.x; keep them in
	@# step with requirements-security.lock.
	@$(PYTHON_BIN) -m pip install \
		"ruff==0.14.14" \
		"black==26.1.0" \
		"isort==5.13.2" \
		"bandit==1.7.9" \
		"pdoc==15.0.4" \
		"mypy==2.4.0" \
		pre-commit \
		"virtualenv>=21.15.1" \
		"filelock==4.2.4" \
		types-requests \
		"types-PyYAML==6.0.12.20250915" \
		"types-python-dateutil==2.9.0.20260124"
	@$(PYTHON_BIN) -c "import pytest, mypy, ruff, black, isort; print('[bootstrap] Key packages verified')" || { echo "[bootstrap] Package verification failed"; exit 1; }
	@touch $(BOOTSTRAP_STAMP)

$(BOOTSTRAP_REFINERY_STAMP): requirements-refinery.lock
	@echo "[bootstrap-refinery] Creating isolated environment in $(VENV_REFINERY)"
	@test -d $(VENV_REFINERY) || $(PYTHON) -m venv $(VENV_REFINERY)
	@$(PYTHON_REFINERY) -m ensurepip --upgrade 2>/dev/null || true
	@$(PYTHON_REFINERY) -m pip install --upgrade pip
	@$(PYTHON_REFINERY) -m pip install --no-deps --require-hashes -r requirements-refinery.lock
	@$(PYTHON_REFINERY) -m pip uninstall -y orjson
	@$(PYTHON_REFINERY) scripts/patch_scrapling_metadata.py
	@# Install app in editable mode, assuming refinery deps cover runtime needs
	@$(PYTHON_REFINERY) -m pip install -e . --no-deps
	@# Test-only tooling (unpinned, not part of the hash-pinned runtime lock —
	@# same pattern as the main venv's ruff/mypy/black/isort dev-tools install).
	@$(PYTHON_REFINERY) -m pip install pytest
	@touch $(BOOTSTRAP_REFINERY_STAMP)

$(BOOTSTRAP_SECURITY_STAMP): requirements-semgrep.lock
	@echo "[bootstrap-security] Creating isolated tool environment in $(VENV_SECURITY)"
	@# A cached env whose interpreter link points to a removed Python is rebuilt.
	@$(PYTHON_SECURITY) -c '' 2>/dev/null || $(PYTHON) -m venv --clear $(VENV_SECURITY)
	@$(PYTHON_SECURITY) -m ensurepip --upgrade 2>/dev/null || true
	@$(PYTHON_SECURITY) -m pip install --upgrade pip
	@$(PYTHON_SECURITY) -m pip install --no-deps --require-hashes -r requirements-semgrep.lock
	@$(PYTHON_SECURITY) -m pip uninstall -y orjson
	@$(PYTHON_SECURITY) scripts/patch_scrapling_metadata.py
	@touch $(BOOTSTRAP_SECURITY_STAMP)

bootstrap: $(BOOTSTRAP_STAMP) ## Provision local environment with dependencies
	@$(PYTHON_BIN) -c "import pytest_timeout" >/dev/null 2>&1 || $(PYTHON_BIN) -m pip install "pytest-timeout>=2.3.0"
	@$(PYTHON_BIN) -c "import pytest_randomly" >/dev/null 2>&1 || $(PYTHON_BIN) -m pip install "pytest-randomly>=3.15.0"
	@echo "Environment ready at $(VENV)"

run-local: bootstrap ## Run the collector locally
	@$(PYTHON) scripts/run_collector.py

bootstrap-refinery: $(BOOTSTRAP_REFINERY_STAMP) ## Provision refinery environment

bootstrap-security: $(BOOTSTRAP_SECURITY_STAMP) ## Provision isolated semgrep tool environment
	@echo "Security tool environment ready at $(VENV_SECURITY)"

published-registry-sync: bootstrap ## Plan 252: sync the published-posts registry from a frontend checkout (ARGS="--posts-dir <frontend>/src/content/posts")
	@$(PYTHON_BIN) scripts/ops/sync_published_registry.py $(ARGS)

migrate: bootstrap ## Run database migrations (up to head)
	@NEWS_COLLECTOR_PATH="$(CURDIR)" $(PYTHON_BIN) scripts/migrate.py up


refinery: bootstrap-refinery migrate ## Launch the Refinery Admin Panel (Streamlit UI) in isolated env
	@NEWS_COLLECTOR_PATH="$(CURDIR)" $(PYTHON_REFINERY) -m streamlit run apps/refinery/admin_panel.py

test-refinery: bootstrap-refinery ## Run AppTest-based characterization tests for the Refinery admin panel (isolated env)
	@NEWS_COLLECTOR_PATH="$(CURDIR)" REFINERY_UI_UNSAFE_ALLOW=1 PYTHONPATH=$(CURDIR) $(PYTHON_REFINERY) -m pytest -c tools/ci/pytest_refinery.toml --rootdir=.


.PHONY: serve admin admin-install admin-dev admin-build admin-test admin-lint webhooks-pull deploy-runtime published-registry-sync
serve: ## Run the serving API (FastAPI, autoreload). Port: SERVING_PORT, or `make serve API_PORT=9000` (default 8000, honored strictly)
	@NEWS_COLLECTOR_PATH="$(CURDIR)" SERVING_PORT="$(or $(SERVING_PORT),$(or $(API_PORT),8000))" $(PYTHON_BIN) -m news_collector.serving

admin-install: ## Install the new Refinery admin GUI (Astro app in apps/admin/)
	@cd apps/admin && npm ci

admin-dev: ## Run ONLY the admin GUI (default :4321, proxying /v1/* at the API port). Overrides: `make admin-dev API_PORT=8001 GUI_PORT=4330`. You must run `make serve` in another terminal, or the GUI gets connection-refused on every /v1/* call. Most of the time you want `make admin`.
	@bash scripts/dev/check_admin_dependencies.sh
	@bash -c 'if ! (exec 3<>/dev/tcp/127.0.0.1/$(or $(API_PORT),8000)) 2>/dev/null; then \
	  echo "WARNING: nothing is listening on :$(or $(API_PORT),8000) — the serving API is not running."; \
	  echo "         Run \`make serve\` in another terminal, or just use \`make admin\` (runs both)."; \
	  echo; \
	fi'
	@cd apps/admin && ADMIN_API_TARGET="$(or $(ADMIN_API_TARGET),http://localhost:$(or $(API_PORT),8000))" npm run dev -- --port $(or $(GUI_PORT),4321)

admin: ## Run the full Refinery admin stack (API + GUI). Busy default ports auto-bump (API 8000→…, GUI 4321→…); explicit API_PORT=/GUI_PORT= are strict. One Ctrl+C stops both. If a healthy stack (e.g. the systemd service) already runs it is reused; ADMIN_STACK_MODE=restart|heal|status changes that (plan 204).
	@PYTHON_BIN="$(PYTHON_BIN)" bash scripts/dev/admin_stack.sh

admin-build: ## Type-check and build the Refinery admin GUI to apps/admin/dist/
	@cd apps/admin && npm run check && npm run build

admin-test: ## Run the Refinery admin GUI client unit tests (vitest)
	@cd apps/admin && npm test

admin-lint: ## Lint the Astro admin app (prettier + eslint)
	@cd apps/admin && npm run lint

deploy-runtime: ## Advance the _deploy checkout (all systemd units run from it) to origin/main when idle; dry-run unless ARGS=--apply (plan 242)
	@python3 scripts/ops/deploy_runtime.py $(ARGS)

webhooks-pull: bootstrap ## Replay frontend callback receipts from the hosted serving inbox into the local DB (ADR-0011). Needs BACKEND_ADMIN_URL or BACKEND_WEBHOOK_URL + ADMIN_API_KEY; extra flags via ARGS=
	@$(PYTHON_BIN) scripts/ops/pull_webhook_receipts.py $(ARGS)

admin-contracts-generate: bootstrap ## Regenerate the admin OpenAPI artifact and generated TS types (plan 080 Phase 2)
	@PYTHONPATH=$(CURDIR) $(PYTHON_BIN) scripts/export_admin_openapi.py --output apps/admin/openapi.json
	@cd apps/admin && npm run contracts:generate

admin-contracts-check: bootstrap ## Fail if the admin OpenAPI artifact or generated TS types are stale (plan 080 Phase 2)
	@PYTHONPATH=$(CURDIR) $(PYTHON_BIN) scripts/export_admin_openapi.py --check apps/admin/openapi.json
	@cd apps/admin && npm run contracts:check

EDITORIAL_EVAL_ENV := PROMPTFOO_PYTHON=$(CURDIR)/$(VENV)/$(BIN_DIR)/python \
	PROMPTFOO_DISABLE_TELEMETRY=1 \
	PROMPTFOO_DISABLE_UPDATE=1 \
	PROMPTFOO_DISABLE_REMOTE_GENERATION=true \
	PROMPTFOO_DISABLE_SHARING=1 \
	PROMPTFOO_SELF_HOSTED=1

editorial-eval-install: ## Install the dev-only Promptfoo replay package (plan 080 Phase 3; not used by test/CI)
	@cd tools/editorial_eval && npm ci --no-audit --no-fund

editorial-eval-replay: ## Prepare and run the offline editorial replay controls (plan 080 Phase 3; not part of ordinary test/CI)
	@test -x $(CURDIR)/$(VENV)/$(BIN_DIR)/python || { echo "Run 'make bootstrap' first (missing $(VENV)/$(BIN_DIR)/python)." >&2; exit 1; }
	@test -d tools/editorial_eval/node_modules || { echo "Run 'make editorial-eval-install' first (missing tools/editorial_eval/node_modules)." >&2; exit 1; }
	@$(PYTHON_BIN) tools/editorial_eval/prepare.py \
		--cases tests/data/editorial_eval/cases.jsonl \
		--baseline tests/data/editorial_eval/baseline.jsonl \
		--candidate tests/data/editorial_eval/candidate.jsonl \
		--output-dir $(EDITORIAL_EVAL_DIR)
	@cd tools/editorial_eval && $(EDITORIAL_EVAL_ENV) npm run eval:validate
	@cd tools/editorial_eval && $(EDITORIAL_EVAL_ENV) npm run eval:baseline
	@cd tools/editorial_eval && $(EDITORIAL_EVAL_ENV) npm run eval:replay; \
		status=$$?; \
		if [ $$status -ne 100 ]; then \
			echo "Unexpected paired-replay exit $$status (expected negative-control exit 100)." >&2; \
			exit 1; \
		fi; \
		echo "Paired replay returned the expected negative-control exit 100; see $(EDITORIAL_EVAL_DIR)/results.json."


enrichment-eval: bootstrap ## Plan 048: evaluate production pattern_v1 + curated candidate against the reviewed corpus (reports/evaluation/)
	@mkdir -p reports/evaluation
	@$(PYTHON_BIN) scripts/evaluate_enrichment_registry.py \
		--model pattern_v1 \
		--compare curated_candidate \
		--corpus tests/data/enrichment_eval.jsonl \
		--output reports/evaluation/enrichment-pattern-v1.json


debug: bootstrap ## Run the collector in debug mode (verbose)
	@$(PYTHON) scripts/run_collector.py --verbose

lint: bootstrap ## Run code quality checks (check-only)
	@$(PYTHON_BIN) tools/check_makefile_tabs.py Makefile
	@$(BLACK) --check .
	@$(PYTHON_BIN) -m isort --settings-path=pyproject.toml --check-only --diff .
	@$(RUFF) check .
	@$(MAKE) check-deprecated

fix-makefile-tabs: ## Normalize Makefile recipes to start with tabs
	@$(PYTHON) -m tools.fix_makefile_tabs

lint-fix: bootstrap ## Auto-format using Black/isort and fix Ruff findings
	@$(BLACK) .
	@$(RUFF) check . --fix

quality: bootstrap $(BOOTSTRAP_SECURITY_STAMP) ## Run all quality checks (lint, type, security, audit)
	@echo "[quality] Running Ruff (Lint + Security)..."
	@$(RUFF) check .
	@echo "[quality] Running Mypy (Types)..."
	@$(MAKE) type
	@echo "[quality] Running Bandit (Security)..."
	@$(BANDIT) -q -r news_collector scripts -c pyproject.toml -f txt
	@echo "[quality] Running pip-audit..."
	@# Audit exceptions live only in scripts/security_gate.py (PIP_AUDIT_ALLOWLIST,
	@# reason + expires_on enforced) — never as Makefile --ignore-vuln flags.
	@mkdir -p $(SECURITY_DIR)
	@$(PIP_AUDIT) -r requirements.lock --disable-pip --require-hashes -f json -o $(PIP_AUDIT_REPORT) --progress-spinner off || true
	@$(PYTHON) scripts/security_gate.py pip-audit $(PIP_AUDIT_REPORT) --severity HIGH --status $(SECURITY_STATUS)
	@echo "[quality] Running Semgrep..."
	@$(MAKE) semgrep-audit

.PHONY: semgrep-audit
semgrep-audit: $(BOOTSTRAP_SECURITY_STAMP) ## Official rule profiles; findings advisory, scanner failures fatal
	@mkdir -p $(SECURITY_DIR)
	@status=0; $(SEMGREP) scan --config p/python --config p/security-audit --config p/secrets \
		--metrics=off --strict --error --json --output $(SECURITY_DIR)/semgrep.json || status=$$?; \
	if [ $$status -eq 1 ]; then \
		echo "Semgrep findings are advisory; review $(SECURITY_DIR)/semgrep.json."; \
	elif [ $$status -ne 0 ]; then \
		echo "Semgrep failed technically (exit $$status)." >&2; exit $$status; \
	fi

quality-fix: bootstrap ## Run auto-fixers then quality checks
	@echo "[quality-fix] Auto-formatting..."
	@$(MAKE) lint-fix
	@$(MAKE) quality

quality-ci: bootstrap context-validate $(BOOTSTRAP_SECURITY_STAMP) ## Run strict quality checks for CI (no fix, fail on error)
	@echo "[quality-ci] Running Ruff..."
	@$(RUFF) check . --output-format=github
	@echo "[quality-ci] Running Mypy..."
	@$(MAKE) type
	@echo "[quality-ci] Running Bandit..."
	@mkdir -p $(SECURITY_DIR)
	@$(BANDIT) -r news_collector scripts -c pyproject.toml -f json -o $(BANDIT_REPORT) --severity-level high --confidence-level high
	@$(PYTHON) scripts/security_gate.py bandit $(BANDIT_REPORT) --severity HIGH --status $(SECURITY_STATUS)
	@echo "[quality-ci] Running pip-audit..."
	@# Same exception source as every other pip-audit leg: PIP_AUDIT_ALLOWLIST in scripts/security_gate.py.
	@$(PIP_AUDIT) -r requirements.lock --disable-pip --require-hashes -f json -o $(PIP_AUDIT_REPORT) --progress-spinner off || true
	@$(PYTHON) scripts/security_gate.py pip-audit $(PIP_AUDIT_REPORT) --severity HIGH --status $(SECURITY_STATUS)
	@echo "[quality-ci] Running Semgrep..."
	@$(MAKE) semgrep-audit

context-validate: bootstrap ## Validate context files against MODULE_INDEX.md
	@$(PYTHON_BIN) scripts/validate_context.py

lint-changed: bootstrap ## Run ruff only on changed Python files
	@$(PYTHON_BIN) scripts/lint_changed.py

quality-ci-diff: context-validate lint-changed ## Run context validation and lint changed files for CI

docs-api: bootstrap ## Generate API reference documentation with pdoc
	@$(PYTHON_BIN) scripts/generate_api_docs.py

docs: docs-api ## Alias for generating API documentation

docs-check: bootstrap ## Validate active docs: paths, make targets, workflow files, declared invariants (plan 043)
	@$(PYTHON_BIN) scripts/check_doc_drift.py

docs-review: bootstrap ## Changed-file gate: protected code changes require an active-doc review (plan 043)
	@$(PYTHON_BIN) scripts/check_doc_review.py

format: lint-fix ## Alias for auto-formatting helpers

type: typecheck ## Run incremental mypy plus unit coverage ratchet

quality-gate: bootstrap ## Run snapshot-first quality gate (No LLM required)
	@$(PYTHON) scripts/quality_gate.py

quality-gate-refresh: bootstrap ## Regenerate snapshots using local LLM (Overwrite warning!)
	@PYTHONPATH=$(CURDIR) $(PYTHON) scripts/quality_gate_refresh.py

prepush: test-all quality-gate ## Run all checks required before pushing (Full Test Suite + Quality Gate)

toolchain-check: bootstrap ## Fail when venv gate tools drift from the .pre-commit-config.yaml pins
	@$(PYTHON_BIN) scripts/check_toolchain.py

lock-parity-check: bootstrap ## Fail when the venv diverges from requirements.lock
	@$(PYTHON_BIN) scripts/check_lock_parity.py

verify-ci: lint type test weak-tests-check test-integration test-e2e test-contracts test-boundaries security config-docs-check inventory-check docs-check plans-ledger-check toolchain-check lock-parity-check lint-imports ## Run all required non-deploy backend checks once (plan 041 canonical CI gate)

plans-ledger-check: bootstrap ## Validate plans/README.md ledger (statuses, archiving, commit refs, row drift)
	@$(PYTHON_BIN) scripts/validate_plans_ledger.py

MYPY_TARGETS := scripts/generate_api_docs.py \
news_collector/utils/logger.py \
news_collector/utils/url_canonicalizer.py

typecheck: bootstrap ## Static mypy check plus unit tests and coverage ratchet
	@$(PYTHON_BIN) -m mypy --config-file=pyproject.toml $(MYPY_TARGETS)

	@mkdir -p $(COVERAGE_DIR)
	@$(PYTEST) tests --ignore=tests/integration --ignore=tests/e2e_pipeline --ignore=tests/perf -m "not e2e and not perf" --cov-report=xml:$(COVERAGE_DIR)/coverage.xml --cov-report=html:$(COVERAGE_DIR)/html
	@COVERAGE_PROFILE=unit COVERAGE_XML=$(COVERAGE_DIR)/coverage.xml bash scripts/coverage_ratcheter.sh check

# Union measurement for the CI "full" coverage profile: unit + integration +
# e2e-marked suites in one instrumented run. `-p no:randomly` keeps the
# measurement stable (no per-run seed reordering execution/collection).
coverage-full: bootstrap ## Run the union suite (unit + integration + e2e-marked) with coverage into coverage-full.xml
	@mkdir -p $(COVERAGE_DIR)
	@$(PYTEST) tests --ignore=tests/e2e_pipeline --ignore=tests/perf -m "not perf" -p no:randomly --cov-report=xml:$(COVERAGE_DIR)/coverage-full.xml --cov-report=

test: bootstrap ## Run unit tests (excludes integration, pipeline E2E, and performance suites)
	@$(PYTEST) tests --ignore=tests/integration --ignore=tests/e2e_pipeline --ignore=tests/perf -m "not e2e and not perf" --no-cov

test-parallel: bootstrap ## Run the unit suite in parallel with pytest-xdist (same scope as `make test`)
	@$(PYTEST) tests --ignore=tests/integration --ignore=tests/e2e_pipeline --ignore=tests/perf -m "not e2e and not perf" --no-cov -n auto

lint-imports: bootstrap ## Enforce import-linter layer contracts from pyproject.toml (plan 196)
	@$(VENV)/$(BIN_DIR)/lint-imports

deps-check: bootstrap ## Advisory deptry audit: unused, missing and transitive dependencies (plan 196, not a CI gate)
	@$(PYTHON_BIN) -m deptry . || true

test-all: bootstrap ## Run all tests including slow e2e pipeline
	# Keep unit, integration, pipeline E2E, and performance results separate.
	@$(MAKE) test
	@$(MAKE) test-integration
	@$(MAKE) test-e2e
	@$(MAKE) perf

test-integration: bootstrap ## Run integration tests and root-level tests marked e2e
	@$(PYTEST) tests/integration --no-cov
	@$(PYTEST) tests --ignore=tests/integration --ignore=tests/e2e_pipeline --ignore=tests/perf -m "e2e" --no-cov

test-e2e: bootstrap ## Run the isolated pipeline E2E suite (randomized order)
	# e2e scenarios are tmp_path-isolated and order-safe under
	# pytest-randomly (plan 126 verification: seeds 9/13/31 → 13/13 each,
	# 2026-10-12). The historical --randomly-dont-reorganize workaround was
	# added 2026-08-12 and the global-state bugs it papered over were fixed
	# in 7d82a18 the next day.
	@$(PYTEST) tests/e2e_pipeline --no-cov

check-coverage: bootstrap ## Check if coverage meets the required threshold (fails under 80%)
	@echo "[coverage] Checking coverage threshold..."
	@$(PYTHON_BIN) -m coverage report --fail-under=80

test-system: bootstrap ## Run S1-scoped verification (Contract + Coverage Gate)
	@echo "[test-system] Running S1 Refactor Verification..."
	@PYTHONPATH=$(CURDIR) $(PYTEST) -c tools/ci/pytest_system.toml --cov-config=tools/ci/coverage_system.rc tests/unit/system/test_s1_refactor.py tests/unit/system/test_activity_monitor.py tests/unit/system/test_bootstrap_coverage.py

test-contracts: bootstrap ## Run D1 Contract enforcement tests (Contract + Coverage Gate)
	@echo "[test-contracts] Running D1 Contract Enforcement..."
	@PYTHONPATH=$(CURDIR) $(PYTEST) -c tools/ci/pytest_contracts.toml --rootdir=.

test-boundaries: bootstrap ## Run D1 System Boundary tests (Behavior only, no coverage)
	@echo "[test-boundaries] Verifying System Boundaries (D1 Phase 2)..."
	@PYTHONPATH=$(CURDIR) $(PYTEST) tests/unit/system/test_d1_pipeline_boundaries.py --no-cov

e2e: bootstrap ## Run end-to-end pytest suite (marked tests)
	@mkdir -p $(E2E_DIR)
	@$(PYTEST) -m "e2e" --junitxml=$(E2E_DIR)/junit.xml; \
	code=$$?; \
	if [ $$code -eq 5 ]; then \
		echo "E2E tests not defined; skipped."; \
		touch $(E2E_DIR)/SKIPPED; \
	elif [ $$code -ne 0 ]; then \
		exit $$code; \
	fi

perf: bootstrap ## Run performance-focused pytest suite (marked tests)
	@mkdir -p $(PERF_DIR)
	@$(PYTEST) -m "perf" --no-cov --junitxml=$(PERF_DIR)/junit.xml; \
	code=$$?; \
	if [ $$code -eq 5 ]; then \
		echo "Performance tests not defined; skipped."; \
		touch $(PERF_DIR)/SKIPPED; \
	elif [ $$code -ne 0 ]; then \
		exit $$code; \
	fi

audit: security ## Run supply-chain and security audits (alias for `make security`)

security: bootstrap $(BOOTSTRAP_SECURITY_STAMP) ## Run security and dependency scans
	@mkdir -p $(SECURITY_DIR)
	@echo "[security] Running pip-audit"
	@# Same exception source as every other pip-audit leg: PIP_AUDIT_ALLOWLIST in scripts/security_gate.py.
	@$(PIP_AUDIT) -r requirements.lock --disable-pip --require-hashes --format json --output $(PIP_AUDIT_REPORT) || true
	@$(PYTHON_BIN) scripts/security_gate.py pip-audit $(PIP_AUDIT_REPORT) --severity HIGH --status $(SECURITY_STATUS)
	@echo "[security] Running bandit"
	@$(BANDIT) -q -r news_collector scripts -c pyproject.toml -f json -o $(BANDIT_REPORT) --severity-level high --confidence-level high || true
	@$(PYTHON_BIN) scripts/security_gate.py bandit $(BANDIT_REPORT) --severity HIGH --status $(SECURITY_STATUS)
	@echo "[security] Running gitleaks"
	@if command -v gitleaks >/dev/null 2>&1; then \
		gitleaks detect --source . --config .gitleaks.toml --baseline-path .gitleaks-baseline.json --report-format json --report-path $(GITLEAKS_REPORT) --no-banner || true; \
		$(PYTHON_BIN) scripts/security_gate.py gitleaks $(GITLEAKS_REPORT) --severity HIGH --status $(SECURITY_STATUS); \
	elif [ "$${SKIP_SECRET_SCAN:-0}" = "1" ]; then \
		echo "[security] secret scan skipped by SKIP_SECRET_SCAN=1"; \
	else \
		echo "[security] gitleaks not installed; install it or set SKIP_SECRET_SCAN=1 to skip explicitly" >&2; \
		exit 1; \
	fi

security-dev: bootstrap ## Run security audit on dev and refinery environments
	@echo "[security-dev] Auditing dev and refinery dependencies..."
	@# Same exception source as every other pip-audit leg: PIP_AUDIT_ALLOWLIST in
	@# scripts/security_gate.py (reason + expires_on enforced) — never as
	@# Makefile --ignore-vuln flags. Dev-lock verdicts persist to status-dev.json
	@# so they cannot clobber the application-lock verdicts in status.json.
	@mkdir -p $(SECURITY_DIR)
	@$(PIP_AUDIT) -r requirements-security.lock --disable-pip --require-hashes --format json --output $(SECURITY_DIR)/pip-audit-security.json || true
	@$(PYTHON_BIN) scripts/security_gate.py pip-audit $(SECURITY_DIR)/pip-audit-security.json --severity HIGH --status $(SECURITY_DIR)/status-dev.json
	@$(PIP_AUDIT) -r requirements-refinery.lock --disable-pip --require-hashes --format json --output $(SECURITY_DIR)/pip-audit-refinery.json || true
	@$(PYTHON_BIN) scripts/security_gate.py pip-audit $(SECURITY_DIR)/pip-audit-refinery.json --severity HIGH --status $(SECURITY_DIR)/status-dev.json
	@echo "[security-dev] All dev/refinery audits passed (no known vulnerabilities)."

audit-issues: ## Create GitHub issues for each markdown audit finding (AUDIT_ISSUES_FLAGS=-n for dry-run)
	@tools/audit_to_issues.sh $(AUDIT_ISSUES_FLAGS)

build: bootstrap ## Produce a wheel artifact in dist/ using pinned dependencies
	@rm -rf dist
	@mkdir -p dist
	@$(PYTHON_BIN) -m pip wheel --no-deps --wheel-dir dist .

audit-todos: bootstrap ## Run structured placeholder audit and store reports
	@mkdir -p $(REPORTS_DIR)
	@$(PYTHON_BIN) -m tools.placeholder_audit --format json | awk '/^Summary:/ {exit} {print}' > $(PLACEHOLDER_REPORT_JSON)
	@$(PYTHON_BIN) -m tools.placeholder_audit --format table | tee $(PLACEHOLDER_REPORT_MD)

audit-todos-baseline: audit-todos ## Legacy compatibility target (structured audit owns gating now)

audit-todos-check: bootstrap ## Run PR-scoped placeholder audit with SARIF + comment artifacts
	@mkdir -p $(REPORTS_DIR)
	@$(PYTHON_BIN) -m tools.placeholder_audit \
		--pr-diff-only \
		--base $(PLACEHOLDER_BASE) \
		--halo 10 \
		--format json | awk '/^Summary:/ {exit} {print}' > $(PLACEHOLDER_REPORT_JSON)
	@$(PYTHON_BIN) -m tools.placeholder_audit \
		--pr-diff-only \
		--base $(PLACEHOLDER_BASE) \
		--halo 10 \
		--sarif $(PLACEHOLDER_SARIF) \
		--comment $(PLACEHOLDER_COMMENT) \
		--format table | tee $(PLACEHOLDER_REPORT_MD)
config-gui: bootstrap ## Launch the desktop configuration editor
	@CMD="$(PYTHON_BIN) -m noticiencias.gui_config \"$(CONFIG_FILE)\""; \
	echo "[config-gui] $$CMD"; \
	eval $$CMD

config-set: bootstrap ## Update configuration without opening the GUI (KEY=section.name=value)
	@if [ -z "$(KEY)" ]; then \
	        echo "Usage: make config-set KEY=section.key=value [CONFIG_FILE=path] [EXTRA=\"other.key=value\"]"; \
	        exit 1; \
	fi
	@CMD="$(PYTHON_BIN) -m noticiencias.config_manager --config \"$(CONFIG_FILE)\" --set \"$(KEY)\""; \
	for kv in $(EXTRA); do \
	        CMD="$$CMD --set \"$$kv\""; \
	done; \
	echo "[config-set] $$CMD"; \
	eval $$CMD

config-validate: bootstrap ## Validate active configuration sources
	@echo "[config-validate] $(PYTHON_BIN) -m noticiencias.config_manager --config \"$(CONFIG_FILE)\" --validate"
	@$(PYTHON_BIN) -m noticiencias.config_manager --config "$(CONFIG_FILE)" --validate

config-dump: bootstrap ## Print the built-in default configuration
	@$(PYTHON_BIN) -m noticiencias.config_manager --dump-defaults

llm-report: bootstrap ## LLM provider behaviour report (ARGS="--days 7 --by-purpose")
	@$(PYTHON_BIN) scripts/llm_health_report.py $(ARGS)

llm-canary: bootstrap ## Real bounded LLM canary (needs keys; ARGS="--items 20 --require-keys")
	@$(PYTHON_BIN) scripts/llm_canary.py $(ARGS)

review-local: bootstrap ## Local adversarial review of the working diff (Ollama, unlimited, advisory). NOT in CI. Usage: make review-local [ARGS="--ref origin/main --out /tmp/rev.md"]
	@$(PYTHON_BIN) scripts/adversarial_review.py $(ARGS)

test-timeshift: bootstrap ## Run tests with the clock +120 days to expose time-bomb tests (time-machine comes from the test extra)
	@PYTHONPATH=tests/_plugins:. $(PYTHON_BIN) -m pytest tests -q --no-cov -p time_shift_plugin --ignore=tests/e2e_pipeline

test-audit: bootstrap ## Audit the test suite: coverage incl. noticiencias+scripts, weak tests, tests touching no code (slow: full run)
	@mkdir -p reports/audit
	@$(PYTHON_BIN) -m pytest tests --ignore=tests/e2e_pipeline --collect-only -q --no-cov -p no:randomly 2>/dev/null | grep "::" > reports/audit/collected.txt
	@$(PYTHON_BIN) -m pytest tests --ignore=tests/e2e_pipeline -q -p no:randomly --cov=news_collector --cov=apps --cov=noticiencias --cov=scripts --cov-config=scripts/audit.coveragerc --cov-context=test --cov-report=json:reports/audit/cov.json --cov-report=
	@$(PYTHON_BIN) scripts/test_suite_audit.py --coverage reports/audit/cov.json --collected reports/audit/collected.txt

weak-tests-baseline: bootstrap ## Refresh the assertion-free-test baseline (deliberate, reviewer-visible decision)
	@$(PYTHON_BIN) scripts/test_suite_audit.py --static-only --write-baseline audit/weak_tests_baseline.json

weak-tests-check: bootstrap ## Fail when assertion-free tests grow beyond audit/weak_tests_baseline.json (static: seconds)
	@$(PYTHON_BIN) scripts/test_suite_audit.py --static-only --baseline audit/weak_tests_baseline.json

mutation: bootstrap ## Mutation testing of the critical pure modules + per-module score vs floors (slow; installs mutmut in .mutlib, not in the venv)
	@$(PYTHON_BIN) -m pip install -q --target .mutlib mutmut
	@rm -rf mutants
	@PYTHONPATH=.mutlib $(PYTHON_BIN) -m mutmut run --max-children 4
	@$(PYTHON_BIN) scripts/mutation_score.py --check

config-docs: bootstrap ## Regenerate docs/config_fields.md from the schema
	@$(PYTHON_BIN) -m noticiencias.config_manager --print-schema > docs/config_fields.md

docs-config-fields: config-docs ## Alias for regenerating docs/config_fields.md

config-docs-check: bootstrap ## Ensure docs/config_fields.md matches schema output
	@TMP_FILE="$$(mktemp)"; \
	$(PYTHON_BIN) -m noticiencias.config_manager --print-schema > "$$TMP_FILE"; \
	if ! diff -u docs/config_fields.md "$$TMP_FILE" >/dev/null; then \
		echo "docs/config_fields.md is out of date. Run 'make config-docs' and commit the result."; \
		rm -f "$$TMP_FILE"; \
		exit 1; \
	fi; \
	rm -f "$$TMP_FILE"

inventory-refresh: bootstrap ## Regenerate the committed repository inventory baseline (audit/00_inventory.json)
	@$(PYTHON_BIN) scripts/generate_inventory.py --output audit/00_inventory.json --sample-size 10

inventory-check: bootstrap ## Fail if audit/00_inventory.json is stale (inventory drift gate)
	@$(PYTHON_BIN) scripts/generate_inventory.py \
		--output reports/audit/00_inventory.generated.json \
		--sample-size 10 \
		--compare-to audit/00_inventory.json \
		--fail-on-drift

clean: ## Remove virtual environment and caches
	@rm -rf $(VENV) $(VENV_REFINERY) .pytest_cache .mypy_cache

help: ## Show this help message
	@echo "Available targets:"
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*## "}; {printf "  %-12s %s\n", $$1, $$2}'

bump-version: ## Bump project version (PART=major|minor|patch or VERSION=X.Y.Z)
	@if [ -n "$(VERSION)" ]; then \
		$(PYTHON) scripts/bump_version.py --set "$(VERSION)"; \
	elif [ -n "$(PART)" ]; then \
		$(PYTHON) scripts/bump_version.py --part "$(PART)"; \
	else \
		echo "Usage: make bump-version PART=major|minor|patch | VERSION=X.Y.Z"; \
		exit 1; \
	fi

.PHONY: audit-placeholders
audit-placeholders: audit-todos-check ## Alias: diff-aware placeholder audit (CONTRIBUTING entry point)

.PHONY: check-deprecated
check-deprecated: ## Check for deprecated Streamlit arguments
	@echo "[check-deprecated] Scanning for 'use_container_width'..."
	@if grep -r --include="*.py" --exclude-dir=".*" "use_container_width" apps/refinery; then \
		echo "Error: usage of deprecated 'use_container_width' found in apps/refinery."; \
		exit 1; \
	fi
