import os
from datetime import datetime, timezone

# Set test mode BEFORE importing any news_collector package module:
# get_logger() configures the loguru file sink on first import, and that
# first import happens while this conftest module is being loaded (via
# `from news_collector.storage import database` below) — before any
# pytest_configure hook runs. Without this, pytest would write test noise
# into the production data/logs/collector.log.
os.environ.setdefault("NEWS_COLLECTOR_TEST_MODE", "1")
# Aísla la suite del .env local del repo: sin esto, sus overrides (p. ej. pesos
# de scoring) se mezclan con las configs temporales de los tests. Los
# subprocesos heredan la variable.
os.environ.setdefault(
    "NOTICIENCIAS_DEFAULT_ENV_PATH",
    os.path.join(os.path.dirname(__file__), "_no_such_dir", ".env"),
)
# Plan 247: every runtime file (SQLite DB, metrics, caches, exports) resolves
# under paths.data_dir; pointing it at a per-session temp dir keeps the suite
# out of the repo's data/ even on a fresh checkout. Set before any
# news_collector import so the first config refresh already sees it;
# subprocesses inherit it. Each xdist worker gets its own directory.
import tempfile  # noqa: E402

_TEST_DATA_ROOT = tempfile.mkdtemp(prefix="noticiencias-tests-")
os.environ.setdefault(
    "NOTICIENCIAS__PATHS__DATA_DIR", os.path.join(_TEST_DATA_ROOT, "data")
)
os.environ.setdefault(
    "NOTICIENCIAS__DATABASE__PATH",
    os.path.join(_TEST_DATA_ROOT, "data", "news_v3.db"),
)

import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from news_collector.logic.workflows import publication_run_workflow
from news_collector.storage import database as database_module

# Frozen instant for fixture payload timestamps, so shared fixtures cannot
# drift into time-bomb behavior as the wall clock moves.
_FIXED_PAYLOAD_INSTANT = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _primary_source_gate_passes_by_default():
    """Let publication tests reach the publish path by default.

    The primary-source gate has its own suite (test_primary_source_gate.py).
    Many publication fixtures cite no sources, so the gate is replaced here by
    a passing verdict. The original is restored by hand, not via monkeypatch,
    for the reason in the autouse notes below.
    """
    from news_collector.logic.workflows import refinery_engine, target_repo_publication
    from news_collector.logic.workflows.primary_source_gate import PrimarySourceVerdict

    modules = (target_repo_publication, refinery_engine)
    originals = [m.primary_source_verdict for m in modules]
    for module in modules:
        module.primary_source_verdict = lambda _content: PrimarySourceVerdict(
            True, "test seam"
        )
    try:
        yield
    finally:
        for module, original in zip(modules, originals):
            module.primary_source_verdict = original


@pytest.fixture(autouse=True)
def _substance_gate_passes_by_default():
    """Let legacy mock-stub publication tests reach the publish path by default.

    The real substance gates have their own dedicated suites
    (test_substance_gate.py and test_substance_gate_wiring.py).
    """
    from news_collector.editorial.substance_gate import (
        ArticleSubstanceDecision,
        SourceSubstanceDecision,
    )
    from news_collector.logic.workflows import refinery_engine

    orig_source = refinery_engine.evaluate_source_substance
    orig_article = refinery_engine.evaluate_article_substance
    refinery_engine.evaluate_source_substance = lambda _article: (
        SourceSubstanceDecision(True, "test seam", "full_text", 5000, 1800)
    )
    refinery_engine.evaluate_article_substance = lambda _md: (
        ArticleSubstanceDecision(True, (), 800, 3, 150, (), True)
    )
    try:
        yield
    finally:
        refinery_engine.evaluate_source_substance = orig_source
        refinery_engine.evaluate_article_substance = orig_article


@pytest.fixture(autouse=True)
def _allow_example_com_source_images():
    """Publication tests mock the downloader and use https://example.com images.

    The shipped allowlist is empty (source images are not reused without a
    licence); the policy itself is covered in
    tests/decompose_refinery/test_image_handler.py with explicit handlers.

    Restores the attribute by hand instead of requesting ``monkeypatch``: an
    autouse fixture that depends on ``monkeypatch`` changes the teardown order
    of every test that patches module state itself.
    """
    from news_collector.logic.workflows import image_handler

    original = image_handler.REMOTE_IMAGE_ALLOWLIST
    image_handler.REMOTE_IMAGE_ALLOWLIST = frozenset({"example.com"})
    try:
        yield
    finally:
        image_handler.REMOTE_IMAGE_ALLOWLIST = original


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """Drain dispatched publication workers before fixture finalizers run.

    Fixture finalizers execute inside this hook, and a test-requested fixture
    such as ``monkeypatch`` finalizes *before* the autouse DB fixture. Joining
    only in the fixture would therefore let a still-starting batch pick up the
    already-restored real pipeline (and then the closed DB). Joining here runs
    while every fixture — including the test's fakes — is still installed.
    """
    publication_run_workflow.join_dispatched_publication_threads()
    yield


@pytest.fixture(autouse=True)
def _restore_runtime_config_state():
    """Restore the global runtime-config state around every test (plan 152).

    ``refresh_runtime_config()`` mutates the process-wide ``RUNTIME`` holder
    and publishes a new ``_CURRENT_SNAPSHOT``.  A test that refreshes with a
    partial config — e.g. ``test_main_manual_url`` drives
    ``run_publication_pipeline`` with a ``SimpleNamespace`` (a non-``Config``
    double, so the resolvers/builders are skipped) while a previous test's
    teardown has already swapped ``RUNTIME`` for a pristine
    ``RuntimeSettings()`` — leaves a snapshot with empty ``database_config``
    (``KeyError: 'type'`` in ``DatabaseManager._setup_database``) and no
    ``min_content_length`` (admission falls back to 1000).  Later tests then
    read it via ``get_runtime_config()`` as if it were their own.  Reproduce
    with ``-p randomly`` seeds ``722672841`` / ``303127521``.

    The process-wide global is production semantics (refreshed once per
    pipeline cycle), so the isolation belongs here, in the harness: save the
    module globals plus every ``RUNTIME`` field (identity references only —
    the resolvers rebind whole attributes and dicts, they never mutate the
    previous dicts in place), then restore them in ``finally``.

    Manual save/restore, not ``monkeypatch``: an autouse fixture that depends
    on ``monkeypatch`` changes the teardown order of every test that patches
    module state itself (see ``_allow_example_com_source_images``).
    """
    import dataclasses

    from news_collector.config import settings as settings_module

    runtime = settings_module.RUNTIME
    saved_runtime_fields = {
        field.name: getattr(runtime, field.name)
        for field in dataclasses.fields(runtime)
    }
    saved_snapshot = settings_module._CURRENT_SNAPSHOT
    saved_config_state = settings_module._CONFIG_STATE
    saved_version = settings_module._CONFIG_VERSION
    try:
        yield
    finally:
        settings_module._CURRENT_SNAPSHOT = saved_snapshot
        settings_module._CONFIG_STATE = saved_config_state
        settings_module._CONFIG_VERSION = saved_version
        # A test may have swapped RUNTIME for a new holder (module reload or
        # an explicit cleanup); restore the original object and its pre-test
        # field values so accessors see a consistent state again.
        settings_module.RUNTIME = runtime
        for name, value in saved_runtime_fields.items():
            setattr(runtime, name, value)


@pytest.fixture(autouse=True)
def _close_global_db_manager():
    yield
    # Last line of defence before the shared manager is closed: a publication
    # worker still finishing would otherwise reach complete()/fail() against
    # a disposed engine (issue #367). The registry is module-level because
    # teardown has no workflow instance. No timeout: a hung worker must fail
    # loudly rather than be hidden by closing the DB underneath it.
    publication_run_workflow.join_dispatched_publication_threads()
    manager = getattr(database_module, "_db_manager", None)
    if manager is not None:
        manager.close()
        database_module._db_manager = None

    # The global metrics stores keep a sqlite connection open for the whole
    # session. Without this they can be collected in the middle of an unrelated
    # test and surface as an unclosed-database ResourceWarning. They reconnect
    # lazily on the next write, so closing after each test is safe.
    try:
        from news_collector.observability.enrichment_metrics_store import (
            enrichment_metrics,
            production_metrics_view,
        )

        enrichment_metrics.close()
        production_metrics_view.close()
    except (ImportError, AttributeError):
        pass


@pytest.fixture
def mock_article_payload():
    """Returns a valid dictionary payload for a CollectorArticleModel."""
    return {
        "url": "https://example.com/test-article",
        "original_url": "https://example.com/test-article",
        "title": "A Valid Title for Testing Purposes",
        "summary": "This is a sufficiently long summary that meets the minimum length requirements for testing validation logic.",
        "content": (
            "This is the main content of the article. It has enough words to pass the validation "
            "checks. We need to ensure that the content is sufficiently long so that the heuristic "
            "rules for quality do not trigger a validation error. This should be more than enough characters now. "
            * 30
        ),
        "source_id": "test_source",
        "source_name": "Test Source",
        "category": "science",
        "published_date": _FIXED_PAYLOAD_INSTANT,
        "published_tz_offset_minutes": 0,
        "published_tz_name": "UTC",
        "authors": ["Test Author"],
        "language": "en",
        "word_count": 100,
        "reading_time_minutes": 5,
        "article_metadata": {
            "credibility_score": 0.9,
            "processing_timestamp": _FIXED_PAYLOAD_INSTANT.isoformat(),
            "original_url": "https://example.com/test-article",
        },
    }


# --- Plan 247: tests never write inside the repository ---------------------
# Every test must write under ``tmp_path``. A session-level guard records the
# start time and, at the end, lists files created or modified anywhere in the
# checkout (outside tool caches). Any hit fails the run, so a leak like the
# former ``MagicMock/mock.paths.data_dir/`` tree (333 MB) cannot come back.
_REPO_ROOT = Path(__file__).resolve().parents[1]
_REPO_WRITE_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        ".test_venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".hypothesis",
        "mutants",
    }
)
_REPO_WRITE_IGNORED_PREFIXES = (".coverage",)
# Deliberate tool outputs: coverage (`make typecheck`, `make coverage-full`)
# and JUnit XML (`make perf`). The directory is git-ignored.
_REPO_WRITE_IGNORED_PATHS = (Path("reports"),)
_session_started_at: float | None = None


def _is_ignored_repo_file(name: str, relative: Path) -> bool:
    return name.startswith(_REPO_WRITE_IGNORED_PREFIXES) or any(
        relative.is_relative_to(p) for p in _REPO_WRITE_IGNORED_PATHS
    )


def _modified_since(path: Path, started_at: float) -> bool:
    try:
        return path.stat().st_mtime >= started_at
    except FileNotFoundError:  # removed by the test that created it
        return False


def _files_written_since(started_at: float) -> list[Path]:
    written: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(_REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _REPO_WRITE_IGNORED_DIRS]
        for name in filenames:
            path = Path(dirpath, name)
            relative = path.relative_to(_REPO_ROOT)
            if not _is_ignored_repo_file(name, relative) and _modified_since(
                path, started_at
            ):
                written.append(relative)
    return sorted(written)


def _is_xdist_worker(session) -> bool:
    return hasattr(session.config, "workerinput")


def pytest_sessionstart(session):
    global _session_started_at
    if not _is_xdist_worker(session):
        # Whole-second floor: some filesystems store coarse mtimes.
        _session_started_at = float(int(time.time()))


def _check_repo_writes(session) -> None:
    if _session_started_at is None or _is_xdist_worker(session):
        return
    if os.environ.get("NOTICIENCIAS_ALLOW_REPO_WRITES") == "1":
        return
    written = _files_written_since(_session_started_at)
    if not written:
        return
    shown = "\n".join(f"  {path}" for path in written[:30])
    more = f"\n  ... and {len(written) - 30} more" if len(written) > 30 else ""
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    message = (
        "Tests wrote files inside the repository (use tmp_path; plan 247):\n"
        f"{shown}{more}"
    )
    if reporter is not None:
        reporter.write_line(message, red=True)
    else:
        print(message)
    session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_sessionfinish(session, exitstatus):
    """Clean up sqlite connections after all tests to prevent ResourceWarnings."""
    import gc
    import logging

    _check_repo_writes(session)

    try:
        from news_collector.observability.enrichment_metrics_store import (
            enrichment_metrics,
            production_metrics_view,
        )

        enrichment_metrics.close()
        production_metrics_view.close()
    except (ImportError, AttributeError, sqlite3.OperationalError) as e:
        logging.warning("Skipped cleanup of metrics DB: %s", e)

    # Tests may leave raw sqlite3.Connection objects to the garbage collector.
    # CPython emits ResourceWarning at interpreter shutdown, after pytest's
    # warning summary, so close any survivors deterministically here.
    for obj in gc.get_objects():
        if isinstance(obj, sqlite3.Connection):
            try:
                obj.close()
            except sqlite3.Error:
                pass

    # Plan 247: the per-session data dir is disposable; a leftover temp dir
    # is harmless, so a failed removal is reported but does not fail the run.
    try:
        shutil.rmtree(_TEST_DATA_ROOT)
    except OSError as exc:
        logging.warning("Could not remove test data dir %s: %s", _TEST_DATA_ROOT, exc)
