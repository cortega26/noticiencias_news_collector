"""Tests for the admin API surface (`/v1/admin/*`).

Phase 1 of the Refinery GUI decoupling: a typed, authenticated, read-oriented
HTTP surface that the GUI can consume instead of reaching into the backend
in-process. Auth mirrors the webhook pattern (constant-time Bearer,
fail-closed outside development) with a distinct `ADMIN_API_KEY`.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from news_collector.serving import create_app
from news_collector.storage.database import DatabaseManager
from news_collector.storage.models import Article, ScoreLog, Source, WorkflowRun
from tests.fixtures.images import raster_bytes

pytestmark = pytest.mark.e2e


@pytest.fixture()
def db_manager(tmp_path) -> DatabaseManager:
    """SQLite database with articles in mixed processing states."""
    db_path = tmp_path / "admin_api.db"
    manager = DatabaseManager({"type": "sqlite", "path": db_path})
    with manager.get_session() as session:
        session.add_all(
            [
                Source(
                    id="nature",
                    name="Nature",
                    url="https://nature.com",
                    credibility_score=0.95,
                    category="science",
                ),
                Source(
                    id="esa",
                    name="ESA",
                    url="https://esa.int",
                    credibility_score=0.9,
                    category="science",
                ),
                Source(
                    id="nejm",
                    name="NEJM",
                    url="https://nejm.org",
                    credibility_score=0.92,
                    category="health",
                ),
                Source(
                    id="mit_news",
                    name="MIT News",
                    url="https://news.mit.edu",
                    credibility_score=0.88,
                    category="science",
                ),
            ]
        )
        base_time = datetime.now(timezone.utc)
        seed = [
            {
                "title": "Pending CRISPR milestone",
                "url": "https://example.com/crispr-pending",
                "summary": "CRISPR trial advances",
                "source_id": "nature",
                "source_name": "Nature",
                "category": "science",
                "final_score": 0.91,
                "collected_date": base_time - timedelta(hours=2),
                "processing_status": "pending",
                "topics": ["science"],
                "components": {
                    "source_credibility": 0.95,
                    "recency": 0.88,
                    "content_quality": 0.9,
                    "engagement_potential": 0.8,
                },
                "strengths": ["Fuente altamente confiable"],
                "refinery_id": "refinery-pending-1",
            },
            {
                "title": "Rejected telescope survey",
                "url": "https://example.com/space-rejected",
                "summary": "Survey rejected by editor",
                "source_id": "esa",
                "source_name": "ESA",
                "category": "science",
                "final_score": 0.4,
                "collected_date": base_time - timedelta(days=1),
                "processing_status": "rejected",
                "topics": ["space"],
                "components": {
                    "source_credibility": 0.6,
                    "recency": 0.4,
                    "content_quality": 0.5,
                    "engagement_potential": 0.2,
                },
                "strengths": [],
                "refinery_id": "refinery-rejected-1",
            },
            {
                "title": "Completed metabolic study",
                "url": "https://example.com/health-completed",
                "summary": "Clinical trial results",
                "source_id": "nejm",
                "source_name": "NEJM",
                "category": "health",
                "final_score": 0.82,
                "collected_date": base_time - timedelta(days=2),
                "processing_status": "completed",
                "topics": ["health"],
                "components": {
                    "source_credibility": 0.92,
                    "recency": 0.55,
                    "content_quality": 0.8,
                    "engagement_potential": 0.76,
                },
                "strengths": ["Estudio clínico revisado por pares"],
                "refinery_id": None,
            },
            {
                "title": "In-flight fusion paper",
                "url": "https://example.com/fusion-publishing",
                "summary": "PR open, awaiting frontend checks",
                "source_id": "mit_news",
                "source_name": "MIT News",
                "category": "science",
                "final_score": 0.88,
                "collected_date": base_time - timedelta(hours=5),
                "processing_status": "publishing",
                "topics": ["energy"],
                "components": {
                    "source_credibility": 0.9,
                    "recency": 0.9,
                    "content_quality": 0.85,
                    "engagement_potential": 0.8,
                },
                "strengths": ["Cobertura exclusiva"],
                "refinery_id": "refinery-publishing-1",
            },
        ]
        for payload in seed:
            article = Article(
                title=payload["title"],
                url=payload["url"],
                summary=payload["summary"],
                source_id=payload["source_id"],
                source_name=payload["source_name"],
                category=payload["category"],
                final_score=payload["final_score"],
                collected_date=payload["collected_date"],
                processing_status=payload["processing_status"],
                article_metadata={
                    "enrichment": {"topics": payload["topics"]},
                    "publication": (
                        {"refinery_id": payload["refinery_id"], "state": "PR_CREATED"}
                        if payload["refinery_id"]
                        else {}
                    ),
                },
                score_components=payload["components"],
            )
            session.add(article)
            session.flush()
            session.add(
                ScoreLog(
                    article_id=article.id,
                    score_version="1.0",
                    final_score=payload["final_score"],
                    score_explanation={
                        "key_strengths": payload["strengths"],
                        "component_breakdown": {},
                    },
                    algorithm_weights={
                        "source_credibility": 0.25,
                        "recency": 0.25,
                        "content_quality": 0.25,
                        "engagement_potential": 0.25,
                    },
                )
            )
    try:
        yield manager
    finally:
        manager.close()


@pytest.fixture()
def sources_yaml_path(tmp_path: Path) -> Path:
    """Isolated copy of the real catalog.

    Plan 060 / Phase 4b: source-mutation routes go through
    `SourceCatalogWorkflow`, which reads/writes a real file. Tests must
    never touch the tracked `news_collector/config/sources.yaml`.
    """
    from news_collector.config.sources import SOURCES_YAML_PATH

    target = tmp_path / "sources.yaml"
    target.write_text(SOURCES_YAML_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    return target


@pytest.fixture()
def api_client(db_manager: DatabaseManager, sources_yaml_path: Path) -> TestClient:
    app = create_app(database_manager=db_manager, sources_yaml_path=sources_yaml_path)
    return TestClient(app)


def _admin_headers(token: str = "dev-admin-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _capture_workflow_threads(monkeypatch, module) -> list:
    """Route `module`'s thread creation through a recording subclass.

    Async-workflow tests can then join the dispatched worker thread instead of
    polling `/status` with ``time.sleep``. Recording happens in ``start()``, so
    the reference exists by the time the HTTP call that dispatches it returns.
    """
    import threading

    started_threads: list = []

    class _RecordingThread(threading.Thread):
        def start(self):
            started_threads.append(self)
            return super().start()

    class _ThreadingShim:
        Thread = _RecordingThread

        def __getattr__(self, name):
            return getattr(threading, name)

    monkeypatch.setattr(module, "threading", _ThreadingShim())
    return started_threads


def _join_worker_thread(started_threads: list, name: str, timeout: float = 10.0):
    """Join the named worker thread; fail loudly if it never started or hung."""
    worker = next((t for t in started_threads if t.name == name), None)
    assert worker is not None, (
        f"worker thread {name!r} was never started; "
        f"recorded: {[t.name for t in started_threads]}"
    )
    worker.join(timeout)
    assert not worker.is_alive(), f"worker thread {name!r} hung past {timeout}s"
    return worker


def _seed_image_brief(
    tmp_path: Path,
    *,
    article_id: str = "3724",
    status: str = "needs_editorial_image",
    slug: str = "test-image-brief",
    prompt: str = (
        "Escena editorial fotorrealista de un laboratorio moderno con luz "
        "natural y un hallazgo médico sobre la mesa."
    ),
):
    """Persist one brief in an isolated store and return it."""
    from news_collector.contracts.image_brief import ImageBriefModel
    from news_collector.logic.workflows.image_briefs import ImageBriefStore

    store = ImageBriefStore(tmp_path)
    store.save_brief(
        ImageBriefModel(
            slug=slug,
            article_id=article_id,
            status=status,
            reason="missing_source_image",
            topic="salud",
            news_angle="nuevo hallazgo",
            scientific_domain="medicina",
            subject_scene="laboratorio",
            tone="informativo",
            draft_alt_text="Imagen de laboratorio",
            generated_prompt=prompt,
            updated_at=datetime.now(timezone.utc),
        )
    )
    return store


# ---------------------------------------------------------------------------
# Auth (mirrors verify_webhook_token, distinct ADMIN_API_KEY)
# ---------------------------------------------------------------------------


def test_admin_auth_valid_token(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
        assert response.status_code == 200


def test_admin_auth_invalid_token(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/analytics", headers=_admin_headers("wrong-token")
        )
        assert response.status_code == 403


def test_admin_auth_missing_header(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/analytics")
        assert response.status_code == 401


def test_admin_fails_closed_outside_development_without_key(
    api_client: TestClient,
) -> None:
    fake_runtime = MagicMock()
    fake_runtime.environment = "production"
    with (
        patch.dict(os.environ, clear=True),
        patch(
            "news_collector.serving.api.get_runtime_config", return_value=fake_runtime
        ),
    ):
        response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
        assert response.status_code == 503


@pytest.mark.parametrize("tier", ["unset", "", "prod", "Development", " development "])
def test_admin_unset_or_unknown_tier_fails_closed_without_key(
    api_client: TestClient, tier: str
) -> None:
    """Plan 123: only the exact "development" tier fail-opens; unset/unknown 503."""
    fake_runtime = MagicMock()
    fake_runtime.environment = tier
    with (
        patch.dict(os.environ, clear=True),
        patch(
            "news_collector.serving.api.get_runtime_config", return_value=fake_runtime
        ),
    ):
        response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
        assert response.status_code == 503


def test_admin_dev_mode_allows_without_key(api_client: TestClient) -> None:
    """Explicit development tier: unset key is the documented fail-open."""
    with patch.dict(os.environ, clear=True):
        response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
        assert response.status_code == 200


def test_admin_fail_open_in_development_logs_warning(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plan 099: unset key + development tier succeeds AND logs a loud warning.

    The warning is emitted once per process, not per request (GUI polling).
    """
    from loguru import logger as loguru_logger

    monkeypatch.setattr("news_collector.serving.api._admin_open_warning_emitted", False)
    fake_runtime = MagicMock()
    fake_runtime.environment = "development"
    records: list[str] = []
    sink_id = loguru_logger.add(
        lambda message: records.append(str(message)), level="WARNING"
    )
    try:
        with (
            patch.dict(os.environ, clear=True),
            patch(
                "news_collector.serving.api.get_runtime_config",
                return_value=fake_runtime,
            ),
        ):
            response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
            second = api_client.get("/v1/admin/analytics", headers=_admin_headers())
    finally:
        loguru_logger.remove(sink_id)
    assert response.status_code == 200
    assert second.status_code == 200
    warnings = [
        record
        for record in records
        if "ADMIN_API_KEY" in record and "WITHOUT authentication" in record
    ]
    assert len(warnings) == 1


def test_admin_fail_closed_in_staging_logs_no_fail_open_warning(
    api_client: TestClient,
) -> None:
    """Plan 099: unset key + non-development tier 503s without the warning."""
    from loguru import logger as loguru_logger

    fake_runtime = MagicMock()
    fake_runtime.environment = "staging"
    records: list[str] = []
    sink_id = loguru_logger.add(
        lambda message: records.append(str(message)), level="WARNING"
    )
    try:
        with (
            patch.dict(os.environ, clear=True),
            patch(
                "news_collector.serving.api.get_runtime_config",
                return_value=fake_runtime,
            ),
        ):
            response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
    finally:
        loguru_logger.remove(sink_id)
    assert response.status_code == 503
    assert not any("WITHOUT authentication" in record for record in records)


# ---------------------------------------------------------------------------
# CORS (Phase 2: separate static GUI calling the admin surface)
# ---------------------------------------------------------------------------


def test_admin_cors_allowslisted_origin_gets_headers(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/analytics",
            headers={**_admin_headers(), "Origin": "http://localhost:4322"},
        )
        assert response.status_code == 200
        assert (
            response.headers.get("access-control-allow-origin")
            == "http://localhost:4322"
        )

        preflight = api_client.options(
            "/v1/admin/articles",
            headers={
                "Origin": "http://localhost:4322",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert preflight.status_code == 200
        assert (
            preflight.headers.get("access-control-allow-origin")
            == "http://localhost:4322"
        )
        assert (
            "authorization"
            in preflight.headers.get("access-control-allow-headers", "").lower()
        )


def test_admin_cors_nonallowlisted_origin_no_header(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/analytics",
            headers={**_admin_headers(), "Origin": "http://evil.example"},
        )
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers


def test_admin_cors_env_override(db_manager: DatabaseManager, tmp_path) -> None:
    from fastapi.testclient import TestClient as _TestClient

    from news_collector.serving import create_app as _create_app

    with (
        patch.dict(
            os.environ,
            {
                "ADMIN_API_KEY": "dev-admin-token",
                "ADMIN_CORS_ORIGINS": "http://gui.local",
            },
        ),
    ):
        app = _create_app(database_manager=db_manager)
        client = _TestClient(app)
        response = client.get(
            "/v1/admin/analytics",
            headers={**_admin_headers(), "Origin": "http://gui.local"},
        )
        assert response.status_code == 200
        assert response.headers.get("access-control-allow-origin") == "http://gui.local"


# ---------------------------------------------------------------------------
# Triage list
# ---------------------------------------------------------------------------


def test_admin_articles_tolerates_null_score_components(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """Regression: production data carries null component values (e.g.
    "engagement": null). The admin payload must not 500 on them — the
    contract allows Optional[float] component values."""
    with db_manager.get_session() as session:
        article = (
            session.query(Article)
            .filter(Article.processing_status == "pending")
            .first()
        )
        components = dict(article.score_components or {})
        components["engagement"] = None
        article.score_components = components
        session.add(article)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles", params={"status": "pending"}, headers=_admin_headers()
        )
        assert response.status_code == 200
        body = response.json()
        assert body["data"][0]["score_components"]["engagement"] is None


def test_admin_articles_status_filter(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles", params={"status": "pending"}, headers=_admin_headers()
        )
        assert response.status_code == 200
        body = response.json()
        assert len(body["data"]) == 1
        assert body["data"][0]["title"] == "Pending CRISPR milestone"
        assert body["data"][0]["processing_status"] == "pending"
        assert body["data"][0]["refinery_id"] == "refinery-pending-1"
        assert "score_components" in body["data"][0]
        assert body["data"][0]["why_ranked"]
        assert body["filters"]["status"] == "pending"


def test_admin_articles_rejected_status(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles",
            params={"status": "rejected"},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert len(body["data"]) == 1
        assert body["data"][0]["title"] == "Rejected telescope survey"


def test_admin_articles_default_status_is_pending(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/articles", headers=_admin_headers())
        assert response.status_code == 200
        body = response.json()
        assert body["filters"]["status"] == "pending"
        assert all(item["processing_status"] == "pending" for item in body["data"])


def test_admin_articles_pagination_is_deterministic(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        seen: set[int] = set()
        cursor = None
        while True:
            params = {"status": "completed", "page_size": 1}
            if cursor:
                params["cursor"] = cursor
            response = api_client.get(
                "/v1/admin/articles", params=params, headers=_admin_headers()
            )
            assert response.status_code == 200
            body = response.json()
            for item in body["data"]:
                assert item["id"] not in seen, f"Duplicate article {item['id']}"
                seen.add(item["id"])
            cursor = body["pagination"].get("next_cursor")
            if not cursor or body["pagination"]["returned"] < 1:
                break
        assert len(seen) == 1


def test_admin_articles_unknown_status_returns_422(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles",
            params={"status": "bogus"},
            headers=_admin_headers(),
        )
        assert response.status_code == 422


def test_admin_articles_new_status_returns_422(api_client: TestClient) -> None:
    """`new` is not a storable status — the filter must reject it (plan 090)."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles",
            params={"status": "new"},
            headers=_admin_headers(),
        )
        assert response.status_code == 422
        assert "Invalid status" in response.json()["detail"]


@pytest.mark.parametrize(
    "valid_status",
    ["pending", "publishing", "rejected", "completed"],
)
def test_admin_articles_valid_statuses_still_filter(
    api_client: TestClient, valid_status: str
) -> None:
    """Remaining filter values keep working after dropping `new` (plan 090)."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles",
            params={"status": valid_status},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["filters"]["status"] == valid_status
        assert body["data"]
        assert all(item["processing_status"] == valid_status for item in body["data"])


def test_admin_articles_validated_filter_returns_collected_unscored(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """Plan 113: freshly collected (unscored) articles are visible under
    `status=validated` so the editor can see the last fetch's intake."""
    with db_manager.get_session() as session:
        session.add(
            Article(
                title="Fresh validated article",
                url="https://example.com/validated-filter",
                summary="Collected, awaiting scoring",
                source_id="nature",
                source_name="Nature",
                category="science",
                final_score=None,
                collected_date=datetime.now(timezone.utc),
                processing_status="validated",
            )
        )
        session.commit()

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/articles",
            params={"status": "validated"},
            headers=_admin_headers(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["filters"]["status"] == "validated"
    assert body["data"]
    assert all(item["processing_status"] == "validated" for item in body["data"])


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


def test_admin_article_detail(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    with db_manager.get_session() as session:
        article = (
            session.query(Article)
            .filter(Article.processing_status == "pending")
            .first()
        )
        article_id = article.id
        article.content = "Full body of the pending article"
        metadata = dict(article.article_metadata or {})
        metadata["audit"] = {
            "state": "passed",
            "reason": "ok",
            "updated_at": "2026-08-13T00:00:00Z",
        }
        article.article_metadata = metadata
        session.add(article)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            f"/v1/admin/articles/{article_id}", headers=_admin_headers()
        )
        assert response.status_code == 200
        body = response.json()
        assert body["id"] == article_id
        assert body["content"] == "Full body of the pending article"
        assert body["publication"]["refinery_id"] == "refinery-pending-1"
        assert body["audit"]["state"] == "passed"
        assert body["latest_score"] == 0.91


def test_admin_article_detail_unknown_id_returns_404(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/articles/9999", headers=_admin_headers())
        assert response.status_code == 404


def test_admin_article_routes_choose_one_highest_id_log_for_timestamp_ties(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    calculated_at = datetime(2026, 8, 20, tzinfo=timezone.utc)
    with db_manager.get_session() as session:
        article = Article(
            title="Tied admin score-log article",
            url="https://example.com/tied-admin-score-log",
            summary="Deterministic admin score-log selection",
            source_id="nature",
            source_name="Nature",
            category="science",
            final_score=0.82,
            published_date=calculated_at,
            collected_date=calculated_at,
            processing_status="completed",
            score_components={"source_credibility": 0.9},
        )
        session.add(article)
        session.flush()
        lower_id_log = ScoreLog(
            article_id=article.id,
            score_version="1.0",
            calculated_at=calculated_at,
            final_score=0.4,
            score_explanation={"key_strengths": ["lower admin score-log id"]},
            algorithm_weights={},
        )
        higher_id_log = ScoreLog(
            article_id=article.id,
            score_version="1.0",
            calculated_at=calculated_at,
            final_score=0.97,
            score_explanation={"key_strengths": ["higher admin score-log id"]},
            algorithm_weights={},
        )
        session.add_all([lower_id_log, higher_id_log])
        session.flush()
        assert lower_id_log.id < higher_id_log.id
        article_id = article.id

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        list_response = api_client.get(
            "/v1/admin/articles",
            params={"status": "completed", "page_size": 50},
            headers=_admin_headers(),
        )
        detail_response = api_client.get(
            f"/v1/admin/articles/{article_id}", headers=_admin_headers()
        )

    assert list_response.status_code == 200
    items = list_response.json()["data"]
    item_ids = [item["id"] for item in items]
    assert len(item_ids) == len(set(item_ids))
    matches = [item for item in items if item["id"] == article_id]
    assert len(matches) == 1
    assert matches[0]["why_ranked"] == ["higher admin score-log id"]

    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["latest_score"] == 0.97
    assert detail["latest_score_explanation"]["key_strengths"] == [
        "higher admin score-log id"
    ]


# ---------------------------------------------------------------------------
# Source health
# ---------------------------------------------------------------------------


def test_admin_source_health_reads_export(
    api_client: TestClient, db_manager: DatabaseManager, tmp_path, monkeypatch
) -> None:
    export = {
        "nature": {
            "source_id": "nature",
            "source_name": "Nature",
            "feed_ok": True,
            "pipeline_ok": True,
            "content_ok": True,
            "articles_found": 12,
            "articles_saved": 10,
            "save_ratio": 0.833,
            "operational_state": "healthy_full_text",
        }
    }
    health_path = tmp_path / "exports" / "source_health.json"
    health_path.parent.mkdir(parents=True)
    health_path.write_text(json.dumps(export), encoding="utf-8")
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        assert response.status_code == 200
        body = response.json()
        assert body["sources"][0]["source_id"] == "nature"
        assert body["sources"][0]["articles_saved"] == 10


def test_admin_source_health_missing_file_returns_empty(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    missing = tmp_path / "nonexistent" / "source_health.json"
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(missing)
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        assert response.status_code == 200
        assert response.json()["sources"] == []


def test_admin_source_health_export_read_once_until_file_changes(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Plan 148: consecutive GETs reuse the parsed export (keyed by
    mtime+size); an operator rewrite must still be visible on the next GET."""
    export = {
        "nature": {
            "source_id": "nature",
            "source_name": "Nature",
            "operational_state": "healthy_full_text",
        }
    }
    health_path = tmp_path / "exports" / "source_health.json"
    health_path.parent.mkdir(parents=True)
    health_path.write_text(json.dumps(export), encoding="utf-8")
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )

    real_read_text = Path.read_text
    reads: list = []

    def _counting_read_text(self, *args, **kwargs):
        reads.append(str(self))
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _counting_read_text)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        second = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert reads.count(str(health_path)) == 1

        export["nature"]["operational_state"] = "healthy_summary_only"
        export["nature"]["articles_saved"] = 99_999
        health_path.write_text(json.dumps(export), encoding="utf-8")
        third = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        assert reads.count(str(health_path)) == 2
        assert third.json()["sources"][0]["operational_state"] == (
            "healthy_summary_only"
        )


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


def test_admin_analytics_envelope(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/analytics", headers=_admin_headers())
        assert response.status_code == 200
        body = response.json()
        assert body["total_articles"] == 4
        assert body["stats"]
        assert body["source_perf"]
        assert isinstance(body["avg_score_overall"], float)
        assert "as_of" in body


# ---------------------------------------------------------------------------
# Config (sanitized allowlist)
# ---------------------------------------------------------------------------


def test_admin_config_excludes_secrets(api_client: TestClient) -> None:
    fake_config = MagicMock()
    fake_config.app.environment = "development"
    fake_config.app.debug = False
    fake_config.app.timezone = "UTC"
    fake_config.github.token = "PLANTED-SECRET"
    fake_config.github.target_repo_url = "https://github.com/cortega26/noticiencias"
    fake_config.github.source_repo_url = "https://github.com/cortega26/noticiencias"
    fake_config.ollama.model = "qwen3-next:80b"
    fake_config.scoring.weights = {"source_credibility": 0.25}

    with (
        patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}),
        patch("news_collector.serving.api.load_config", return_value=fake_config),
    ):
        response = api_client.get("/v1/admin/config", headers=_admin_headers())
        assert response.status_code == 200
        body = response.json()
        assert body["environment"] == "development"
        assert body["github"]["target_repo_url"]
        assert body["ollama"]["model"]
        raw = json.dumps(body)
        assert "PLANTED-SECRET" not in raw
        assert "token" not in body["github"]


def test_admin_config_loads_once_until_config_files_change(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Plan 148: GET /v1/admin/config memoizes load_config() keyed on the
    config files' mtime+size; changing one must be visible on the next GET
    (the cached object itself is never handed to a caller)."""
    from noticiencias.config_manager import load_config as _load

    from news_collector.serving import api as serving_api

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        Path("config.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    loads: list = []

    def _counting_load_config():
        loads.append(1)
        return _load(cfg_file)

    monkeypatch.setattr(serving_api, "load_config", _counting_load_config)
    monkeypatch.setattr(serving_api, "default_config_path", lambda: cfg_file)
    monkeypatch.setattr(serving_api, "default_env_path", lambda: tmp_path / ".env")

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.get("/v1/admin/config", headers=_admin_headers())
        second = api_client.get("/v1/admin/config", headers=_admin_headers())
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert len(loads) == 1

        cfg_file.write_text(
            cfg_file.read_text(encoding="utf-8") + "\n# plan 148 probe\n",
            encoding="utf-8",
        )
        third = api_client.get("/v1/admin/config", headers=_admin_headers())
        assert third.status_code == 200
        assert third.json() == first.json()
        assert len(loads) == 2


# ---------------------------------------------------------------------------
# Mutations (dispatch to existing idempotent storage transitions)
# ---------------------------------------------------------------------------


def test_admin_audit_status_update(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    with db_manager.get_session() as session:
        article = (
            session.query(Article)
            .filter(Article.processing_status == "pending")
            .first()
        )
        article_id = article.id

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            f"/v1/admin/articles/{article_id}/audit-status",
            json={"audit_status": "failed", "reason": "low signal"},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    with db_manager.get_session() as session:
        article = session.query(Article).filter(Article.id == article_id).first()
        assert article.article_metadata["audit"]["state"] == "failed"
        assert article.article_metadata["audit"]["reason"] == "low signal"


def test_admin_audit_status_unknown_id(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/articles/9999/audit-status",
            json={"audit_status": "failed"},
            headers=_admin_headers(),
        )
        assert response.status_code == 404


def test_admin_reject_by_refinery_id(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    with db_manager.get_session() as session:
        publishing = (
            session.query(Article)
            .filter(Article.processing_status == "publishing")
            .first()
        )
        publishing_id = publishing.id
        assert publishing_id == 4

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            f"/v1/admin/articles/{publishing_id}/reject",
            json={"reason": "duplicate content"},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    with db_manager.get_session() as session:
        article = session.query(Article).filter(Article.id == publishing_id).first()
        assert article.processing_status == "rejected"
        assert article.article_metadata["publication"]["state"] == "REJECTED"


def test_admin_reject_already_rejected_is_noop(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/articles/4/reject", json={}, headers=_admin_headers()
        )
        assert response.status_code == 200
        first = response.json()
        assert first["status"] == "ok"

        response = api_client.post(
            "/v1/admin/articles/4/reject", json={}, headers=_admin_headers()
        )
        assert response.status_code == 200
        assert response.json()["status"] == "noop"


# ---------------------------------------------------------------------------
# Phase 3: operational surface
# ---------------------------------------------------------------------------


def test_admin_reprocess_resets_to_pending(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    with db_manager.get_session() as session:
        article = (
            session.query(Article)
            .filter(Article.processing_status == "completed")
            .first()
        )
        article_id = article.id
        article.error_message = "boom"
        article.article_metadata = {
            "audit": {"state": "failed"},
            "publication": {"state": "REJECTED"},
        }
        session.add(article)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            f"/v1/admin/articles/{article_id}/reprocess",
            json={},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["updated"] == 1
        repeated = api_client.post(
            f"/v1/admin/articles/{article_id}/reprocess", headers=_admin_headers()
        )
        assert repeated.status_code == 200

    with db_manager.get_session() as session:
        article = session.query(Article).filter(Article.id == article_id).first()
        assert article.processing_status == "pending"
        assert article.error_message is None
        assert "audit" not in article.article_metadata
        assert "publication" not in article.article_metadata


def test_admin_reprocess_unknown_id_404(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/articles/9999/reprocess", json={}, headers=_admin_headers()
        )
        assert response.status_code == 404


def test_admin_collect_starts_and_status_lifecycle(
    api_client: TestClient, monkeypatch
) -> None:
    import threading

    from news_collector.logic.workflows import collection_run_workflow

    worker_threads = _capture_workflow_threads(monkeypatch, collection_run_workflow)

    started = threading.Event()
    release = threading.Event()

    class _FakeSystem:
        def initialize(self) -> bool:
            started.set()
            return True

        async def run_collection_cycle(
            self, dry_run: bool = False, progress_callback=None
        ):
            release.wait(timeout=10)
            return {"status": "ok", "sources_processed": 3}

        async def shutdown(self, close_db: bool = True):
            return None

        def export_latest_articles(self, file_path=None, limit=50):
            return {}

    def _fake_create_system(*args, **kwargs):
        return _FakeSystem()

    monkeypatch.setattr(
        "news_collector.system.create_system", _fake_create_system, raising=False
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/collect", json={"dry_run": True}, headers=_admin_headers()
        )
        # Plan 060 / Phase 4a: a started run is 202, not 200 — and run_id
        # is now the workflow_runs row's own (stringified) integer id, not
        # a "collect-N" in-memory counter.
        assert response.status_code == 202
        body = response.json()
        assert body["run_id"].isdigit()
        assert body["status"] == "queued"

        assert started.wait(timeout=10), "collection thread never started"

        status = api_client.get(
            "/v1/admin/collect/status", headers=_admin_headers()
        ).json()
        assert status["status"] == "running"
        assert status["run_id"] == body["run_id"]

        release.set()
        _join_worker_thread(worker_threads, f"collect-{body['run_id']}")

        status = api_client.get(
            "/v1/admin/collect/status", headers=_admin_headers()
        ).json()
        assert status["status"] == "succeeded"
        assert status["summary"].get("sources_processed") == 3

        # Regression (Plan 060): the run must not have disposed the shared
        # DatabaseManager singleton — a follow-up admin request still works
        # (before the fix, this 500'd with `SessionLocal is None`).
        after = api_client.get("/v1/admin/articles", headers=_admin_headers())
        assert after.status_code == 200


def test_admin_collect_concurrent_start_yields_one_202_one_409(
    api_client: TestClient, monkeypatch
) -> None:
    """Two collect requests while one is already queued/running must yield
    exactly one 202 (started) and one 409 (already_running, carrying the
    existing run's id in the body) — the master plan's acceptance
    criterion this phase exists to satisfy. The two calls are issued
    sequentially (not spawned as literal OS threads): the first call's
    INSERT commits — durably, before its dispatch thread starts, which is
    this phase's actual durability fix — before the second call's INSERT
    is attempted, so the second call deterministically hits
    `uq_workflow_runs_one_active_collection`. This exercises the identical
    DB-level single-flight enforcement true concurrent requests would hit;
    it does not depend on wall-clock thread interleaving."""
    import threading as _threading

    release = _threading.Event()

    class _FakeSystem:
        def initialize(self) -> bool:
            return True

        async def run_collection_cycle(
            self, dry_run: bool = False, progress_callback=None
        ):
            release.wait(timeout=10)
            return {"status": "ok"}

        async def shutdown(self, close_db: bool = True):
            return None

        def export_latest_articles(self, file_path=None, limit=50):
            return {}

    monkeypatch.setattr(
        "news_collector.system.create_system", lambda *a, **k: _FakeSystem()
    )

    try:
        with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
            first = api_client.post(
                "/v1/admin/collect", json={"dry_run": True}, headers=_admin_headers()
            )
            second = api_client.post(
                "/v1/admin/collect", json={"dry_run": True}, headers=_admin_headers()
            )
    finally:
        release.set()

    statuses = sorted([first.status_code, second.status_code])
    assert statuses == [202, 409]
    started = first if first.status_code == 202 else second
    conflicted = second if first.status_code == 202 else first
    assert conflicted.json()["status"] == "running"
    assert conflicted.json()["run_id"] == started.json()["run_id"]


def test_admin_collect_status_unknown_run_id_returns_404_not_latest(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """An unrecognized run_id must return 404 and must never fall back to
    the latest run — the exact bug this phase fixes
    (pre-Phase-4a: `target = run_id if run_id in _admin_runs else None`
    fell through to `_latest_run_id` on any miss, returning 200 with the
    wrong run's status)."""
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="collection",
                status="succeeded",
                started_at=now,
                finished_at=now,
            )
        )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/collect/status",
            params={"run_id": "999999"},
            headers=_admin_headers(),
        )

    assert response.status_code == 404
    assert response.json()["run_id"] is None


def test_admin_collect_status_exposes_progress_and_worker_heartbeat(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    now = datetime.now(timezone.utc)
    progress = {
        "phase_key": "scoring",
        "phase_index": 3,
        "phase_count": 6,
        "step_key": "scoring",
        "step_status": "running",
        "updated_at": now.isoformat(),
    }
    with db_manager.get_session() as session:
        row = WorkflowRun(
            run_type="collection",
            status="running",
            started_at=now,
            heartbeat_at=now,
            run_metadata={
                "progress": progress,
                "progress_events": [
                    {
                        "recorded_at": now.isoformat(),
                        "phase_key": "scoring",
                        "phase_index": 3,
                        "phase_count": 6,
                        "step_key": "scoring",
                        "step_status": "running",
                    }
                ],
            },
        )
        session.add(row)
        session.flush()
        run_id = row.id

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/collect/status",
            params={"run_id": str(run_id)},
            headers=_admin_headers(),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["heartbeat_at"] is not None
    assert body["progress"] == progress
    assert body["progress_events"][0]["step_key"] == "scoring"
    assert body["events_truncated"] is False


def test_admin_list_runs_is_authenticated_and_returns_recent_pipeline_runs(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        older = WorkflowRun(
            run_type="collection",
            status="succeeded",
            started_at=now - timedelta(minutes=2),
            finished_at=now - timedelta(minutes=1),
            run_metadata={
                "summary": {
                    "sources_processed": 4,
                    "private_internal_detail": "not part of the run-list contract",
                }
            },
        )
        newer = WorkflowRun(
            run_type="publication",
            status="running",
            started_at=now,
            heartbeat_at=now,
            run_metadata={
                "progress": {
                    "phase_key": "editor",
                    "phase_index": 2,
                    "phase_count": 6,
                    "step_key": "editor_refinement",
                    "step_status": "running",
                    "updated_at": now.isoformat(),
                },
                "progress_events": [{"step_key": "editor_refinement"}],
                "progress_events_truncated": True,
            },
        )
        unrelated = WorkflowRun(
            run_type="source_catalog_reconciliation",
            status="succeeded",
            started_at=now + timedelta(seconds=1),
        )
        session.add_all([older, newer, unrelated])
        session.flush()
        older_id, newer_id = older.id, newer.id

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        denied = api_client.get("/v1/admin/runs")
        response = api_client.get(
            "/v1/admin/runs", params={"limit": 2}, headers=_admin_headers()
        )

    assert denied.status_code == 401
    assert response.status_code == 200, response.text
    body = response.json()
    assert [run["run_id"] for run in body["runs"]] == [str(newer_id), str(older_id)]
    assert [run["run_type"] for run in body["runs"]] == ["publication", "collection"]
    assert body["runs"][0]["event_count"] == 1
    assert body["runs"][0]["events_truncated"] is True
    assert body["runs"][0]["progress"]["step_key"] == "editor_refinement"
    assert body["runs"][1]["summary"] == {"sources_processed": 4}
    assert "private_internal_detail" not in body["runs"][1]["summary"]
    assert body["limit"] == 2


def test_admin_list_runs_filters_by_supported_type_and_bounds_limit(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add_all(
            [
                WorkflowRun(run_type="collection", status="succeeded", started_at=now),
                WorkflowRun(run_type="publication", status="failed", started_at=now),
                WorkflowRun(
                    run_type="publication",
                    status="waiting_for_image",
                    started_at=now - timedelta(minutes=3),
                ),
            ]
        )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        filtered = api_client.get(
            "/v1/admin/runs",
            params={"run_type": "collection"},
            headers=_admin_headers(),
        )
        invalid_type = api_client.get(
            "/v1/admin/runs",
            params={"run_type": "source_catalog_reconciliation"},
            headers=_admin_headers(),
        )
        waiting = api_client.get(
            "/v1/admin/runs",
            params={"run_type": "publication"},
            headers=_admin_headers(),
        )
        oversized = api_client.get(
            "/v1/admin/runs", params={"limit": 51}, headers=_admin_headers()
        )

    assert filtered.status_code == 200, filtered.text
    assert {run["run_type"] for run in filtered.json()["runs"]} == {"collection"}
    assert waiting.status_code == 200, waiting.text
    waiting_run = next(
        run for run in waiting.json()["runs"] if run["status"] == "waiting_for_image"
    )
    assert waiting_run["active"] is False
    assert invalid_type.status_code == 422
    assert oversized.status_code == 422


def test_admin_collect_status_non_numeric_run_id_returns_404(
    api_client: TestClient,
) -> None:
    """A non-numeric run_id (e.g. the pre-Phase-4a "collect-N" format) can
    never match a workflow_runs.id — also 404, not a validation error."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/collect/status",
            params={"run_id": "collect-5"},
            headers=_admin_headers(),
        )
    assert response.status_code == 404


def test_admin_collect_restart_recovers_stale_running_row_to_interrupted(
    db_manager: DatabaseManager,
) -> None:
    """A process restart (simulated by constructing a fresh app and
    entering it as `with TestClient(app) as client:` — which actually
    triggers FastAPI's `lifespan` startup hook, unlike the bare
    `TestClient(app)` the shared `api_client` fixture uses, verified
    empirically not to run lifespan at all) deterministically recovers a
    stale `running` row to `interrupted` — not timer-dependent, exercised
    through the real app-startup boundary rather than by calling
    `CollectionRunWorkflow.recover_expired_leases()` directly."""
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        stale = WorkflowRun(
            run_type="collection",
            status="running",
            started_at=now - timedelta(hours=3),
            heartbeat_at=None,  # never heartbeat once — e.g. crashed immediately
        )
        session.add(stale)
        session.flush()
        stale_id = stale.id

    app = create_app(database_manager=db_manager)
    with TestClient(app) as client:
        with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
            response = client.get(
                "/v1/admin/collect/status",
                params={"run_id": str(stale_id)},
                headers=_admin_headers(),
            )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "interrupted"
    assert body["active"] is False


# ---------------------------------------------------------------------------
# Phase 4c: POST /v1/admin/publish + GET /v1/admin/publish/status
# ---------------------------------------------------------------------------


def test_admin_publish_requires_exactly_one_of_id_or_url(
    api_client: TestClient,
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        neither = api_client.post(
            "/v1/admin/publish", json={}, headers=_admin_headers()
        )
        both = api_client.post(
            "/v1/admin/publish",
            json={"article_id": 1, "article_url": "https://x"},
            headers=_admin_headers(),
        )
    assert neither.status_code == 422
    assert both.status_code == 422


def test_admin_publish_rejects_both_inputs_before_the_image_gate(
    api_client: TestClient, monkeypatch
) -> None:
    """The 422 contract wins: both inputs is invalid regardless of briefs."""

    def _store(*args, **kwargs):
        raise AssertionError("image gate must not run for an invalid request")

    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore", _store
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/publish",
            json={"article_id": 1, "article_url": "https://example.com/x"},
            headers=_admin_headers(),
        )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://example.com/article",  # disallowed scheme, no DNS needed
        "notaurl",  # unresolvable host, fail-closed DNS
        "https://notaurl.invalid/article",  # RFC-2606 invalid TLD, NXDOMAIN
    ],
)
def test_admin_publish_rejects_bad_article_url_synchronously(
    api_client: TestClient, bad_url: str
) -> None:
    """Plan 123 step 4: start() dispatches to a background thread (deferred),
    so the route pre-validates format + URL safety — a bad article_url is a
    synchronous 422 with NO run enqueued (no 202, no 409 side effects)."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/publish",
            json={"article_url": bad_url},
            headers=_admin_headers(),
        )
    assert response.status_code == 422, response.text


def test_admin_publish_lifecycle_and_db_survives(
    api_client: TestClient, monkeypatch, tmp_path
) -> None:
    """A publish run reaches `succeeded` with the PR url surfaced, and a
    follow-up admin request still works (Phase 4a regression guard)."""
    import threading as _threading

    from news_collector.logic.workflows import publication_run_workflow

    worker_threads = _capture_workflow_threads(monkeypatch, publication_run_workflow)

    release = _threading.Event()
    monkeypatch.chdir(tmp_path)  # workflow + fake both resolve the same rel path
    attempts = tmp_path / "data" / "runtime" / "publication_attempts"
    attempts.mkdir(parents=True)

    def _fake_main(**kwargs):
        release.wait(timeout=10)
        (attempts / "77.json").write_text(
            json.dumps(
                {
                    "article_id": "77",
                    "success": True,
                    "pr_url": "https://github.com/org/noticiencias/pull/9",
                    "final_slug": "x",
                    "stages": [],
                    # The canonical writer always stamps generated_at; the
                    # run-131 freshness gate requires it (written mid-run).
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                }
            ),
            encoding="utf-8",
        )
        return {"status": "success", "processed_count": 1}

    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        _fake_main,
        raising=False,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        started = api_client.post(
            "/v1/admin/publish", json={"article_id": 77}, headers=_admin_headers()
        )
        assert started.status_code == 202
        run_id = started.json()["run_id"]

        running = api_client.get(
            "/v1/admin/publish/status",
            params={"run_id": run_id},
            headers=_admin_headers(),
        ).json()
        assert running["status"] in ("queued", "running")

        release.set()
        _join_worker_thread(worker_threads, f"publish-{run_id}")

        st = api_client.get(
            "/v1/admin/publish/status",
            params={"run_id": run_id},
            headers=_admin_headers(),
        ).json()
        assert st["status"] == "succeeded"
        assert st["pr_url"] == "https://github.com/org/noticiencias/pull/9"

        after = api_client.get("/v1/admin/articles", headers=_admin_headers())
        assert after.status_code == 200


def test_admin_publish_starts_editorial_work_with_a_pending_image(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Plan 190: an image dependency must not prevent editorial dispatch."""
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunStartResult,
        PublicationRunWorkflow,
    )

    prompt = (
        "Escena editorial fotorrealista de un grupo neandertal cuidando a un "
        "herido junto al fuego, luz cálida de cueva."
    )
    store = _seed_image_brief(tmp_path, prompt=prompt)
    store_kwargs: dict = {}

    def _store(*args, **kwargs):
        store_kwargs.update(kwargs)
        return store

    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore", _store
    )
    start_mock = MagicMock(
        return_value=PublicationRunStartResult(
            status="started", run_id=99, detail="Publication started."
        )
    )
    monkeypatch.setattr(PublicationRunWorkflow, "start", start_mock)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/publish", json={"article_id": 3724}, headers=_admin_headers()
        )

    assert response.status_code == 202, response.text
    assert response.json()["run_id"] == "99"
    assert store_kwargs == {}
    start_mock.assert_called_once_with(article_id=3724, article_url=None)


@pytest.mark.parametrize("status", ["editorial_image_ready", "resolved"])
def test_admin_publish_proceeds_when_the_image_is_ready(
    api_client: TestClient, tmp_path, monkeypatch, status: str
) -> None:
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunStartResult,
        PublicationRunWorkflow,
    )

    store = _seed_image_brief(tmp_path, status=status)
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a, **k: store,
    )
    start_mock = MagicMock(
        return_value=PublicationRunStartResult(
            status="started", run_id=99, detail="Publication started."
        )
    )
    monkeypatch.setattr(PublicationRunWorkflow, "start", start_mock)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/publish", json={"article_id": 3724}, headers=_admin_headers()
        )

    assert response.status_code == 202, response.text
    assert response.json()["run_id"] == "99"
    start_mock.assert_called_once_with(article_id=3724, article_url=None)


def test_admin_publish_proceeds_without_an_image_brief(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.logic.workflows.image_briefs import ImageBriefStore
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunStartResult,
        PublicationRunWorkflow,
    )

    empty_store = ImageBriefStore(tmp_path)
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a, **k: empty_store,
    )
    start_mock = MagicMock(
        return_value=PublicationRunStartResult(
            status="started", run_id=99, detail="Publication started."
        )
    )
    monkeypatch.setattr(PublicationRunWorkflow, "start", start_mock)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/publish", json={"article_id": 3724}, headers=_admin_headers()
        )

    assert response.status_code == 202, response.text
    assert response.json()["run_id"] == "99"
    start_mock.assert_called_once_with(article_id=3724, article_url=None)


def test_admin_publish_concurrent_yields_one_202_one_409(
    api_client: TestClient, monkeypatch
) -> None:
    import threading as _threading

    from news_collector.logic.workflows import publication_run_workflow

    worker_threads = _capture_workflow_threads(monkeypatch, publication_run_workflow)

    release = _threading.Event()
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: (
            release.wait(timeout=10),
            {"status": "success", "processed_count": 1},
        )[1],
        raising=False,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.post(
            "/v1/admin/publish", json={"article_id": 1}, headers=_admin_headers()
        )
        second = api_client.post(
            "/v1/admin/publish",
            json={"article_url": "https://example.com/x"},
            headers=_admin_headers(),
        )

        assert sorted([first.status_code, second.status_code]) == [202, 409]
        conflicted = second if first.status_code == 202 else first
        assert conflicted.json()["status"] == "running"

        # let the dispatched run finish before the fixture DB closes
        release.set()
        started = first if first.status_code == 202 else second
        _join_worker_thread(worker_threads, f"publish-{started.json()['run_id']}")


def test_admin_publish_status_unknown_run_id_returns_404(
    api_client: TestClient,
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/publish/status",
            params={"run_id": "999999"},
            headers=_admin_headers(),
        )
    assert response.status_code == 404


def test_admin_articles_marks_export_candidates_publishable(
    api_client: TestClient, db_manager: DatabaseManager, monkeypatch, tmp_path
) -> None:
    """`publishable` == in the current `latest_articles.json` shortlist AND
    not already in flight / deployed. A plain ``completed`` status (the state
    the scoring phase leaves every scored article in) does NOT disqualify —
    that is exactly an editorial publish candidate. Mirrors
    ``ArticleRepository.is_article_in_flight_or_done``.
    """
    from datetime import datetime, timezone

    from news_collector.serving import api as serving_api

    with db_manager.get_session() as session:
        # (id, in_export, processing_status, published_url, published_at)
        fixtures = [
            (501, True, "completed", None, None),  # scored candidate -> publishable
            (502, False, "completed", None, None),  # not in the shortlist
            (503, True, "completed", "https://noticiencias.com/x", None),  # deployed
            (504, True, "publishing", None, None),  # open PR
            (505, True, "completed", None, datetime.now(timezone.utc)),  # deployed
            (506, True, "rejected", None, None),  # plan 205: final rejection
        ]
        for aid, _in_export, pstatus, purl, pat in fixtures:
            session.add(
                Article(
                    id=aid,
                    title=f"article {aid}",
                    url=f"https://example.com/{aid}",
                    source_id="nature",
                    source_name="Nature",
                    processing_status=pstatus,
                    final_score=0.9,
                    published_url=purl,
                    published_at=pat,
                )
            )
        session.commit()

    export = tmp_path / "latest_articles.json"
    export.write_text(
        json.dumps(
            {"articles": [{"id": i, "score": 0.9} for i in (501, 503, 504, 505, 506)]}
        ),
        "utf-8",
    )
    monkeypatch.setattr(serving_api, "_EXPORT_ARTIFACT_PATH", export, raising=False)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        rows = {
            r["id"]: r
            for r in api_client.get(
                "/v1/admin/articles?status=completed", headers=_admin_headers()
            ).json()["data"]
        }
        publishing = {
            r["id"]: r
            for r in api_client.get(
                "/v1/admin/articles?status=publishing", headers=_admin_headers()
            ).json()["data"]
        }
    assert rows[501]["publishable"] is True
    assert rows[501]["export_score"] == 0.9
    assert rows[502]["publishable"] is False  # not in the export shortlist
    assert rows[503]["publishable"] is False  # already has a published_url
    assert rows[505]["publishable"] is False  # already has a published_at
    assert publishing[504]["publishable"] is False  # open PR
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        rejected = {
            r["id"]: r
            for r in api_client.get(
                "/v1/admin/articles?status=rejected", headers=_admin_headers()
            ).json()["data"]
        }
    # Still listed in the stale export, but a rejection never comes back.
    assert rejected[506]["publishable"] is False

    # The virtual `?status=publishable` filter returns exactly the candidates
    # (in the shortlist, not in flight / deployed) regardless of their real
    # processing_status — 501 only, here.
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        resp = api_client.get(
            "/v1/admin/articles?status=publishable", headers=_admin_headers()
        )
        assert resp.status_code == 200
        candidate_ids = {r["id"] for r in resp.json()["data"]}
        assert candidate_ids == {501}
        assert all(r["publishable"] for r in resp.json()["data"])

        # a genuinely unknown status is still a 422
        assert (
            api_client.get(
                "/v1/admin/articles?status=bogus", headers=_admin_headers()
            ).status_code
            == 422
        )

    # a missing / empty export → an empty publishable page, never a 500/422
    missing = tmp_path / "gone.json"
    monkeypatch.setattr(serving_api, "_EXPORT_ARTIFACT_PATH", missing, raising=False)
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        empty = api_client.get(
            "/v1/admin/articles?status=publishable", headers=_admin_headers()
        )
    assert empty.status_code == 200
    assert empty.json()["data"] == []


def test_admin_article_detail_mirrors_publishable_candidacy(
    api_client: TestClient, db_manager: DatabaseManager, monkeypatch, tmp_path
) -> None:
    """Plan 061: the detail payload carries the same `publishable` /
    `export_score` candidacy as the list rows — the detail and Full-view
    publish buttons read these fields. Previously the detail endpoint never
    returned them, so any detail-level publish affordance was dead."""
    from news_collector.serving import api as serving_api

    with db_manager.get_session() as session:
        session.add(
            Article(
                id=9001,
                title="detail candidate",
                url="https://example.com/9001",
                source_id="nature",
                source_name="Nature",
                processing_status="completed",
                final_score=0.9,
            )
        )
        session.add(
            Article(
                id=9002,
                title="detail non-candidate",
                url="https://example.com/9002",
                source_id="nature",
                source_name="Nature",
                processing_status="completed",
                final_score=0.9,
            )
        )
        session.commit()

    export = tmp_path / "latest_articles.json"
    export.write_text(json.dumps({"articles": [{"id": 9001, "score": 0.88}]}), "utf-8")
    monkeypatch.setattr(serving_api, "_EXPORT_ARTIFACT_PATH", export, raising=False)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        candidate = api_client.get(
            "/v1/admin/articles/9001", headers=_admin_headers()
        ).json()
        non_candidate = api_client.get(
            "/v1/admin/articles/9002", headers=_admin_headers()
        ).json()
    assert candidate["publishable"] is True
    assert candidate["export_score"] == 0.88
    assert non_candidate["publishable"] is False
    assert non_candidate["export_score"] is None


def test_admin_quality_recent_lists_runs_with_signals(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """Plan 066: recent publication runs surface outcome + persisted quality
    signals; legacy runs without summaries degrade to nulls; other run types
    are excluded; newest first; `limit` is validated."""
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add(
            Article(
                id=492,
                title="Audited article",
                url="https://example.com/492",
                source_id="nature",
                source_name="Nature",
                processing_status="completed",
                final_score=0.9,
                article_metadata={"audit": {"state": "passed"}},
            )
        )
        session.add(
            WorkflowRun(
                run_type="publication",
                status="succeeded",
                started_at=now,
                finished_at=now,
                run_metadata={
                    "summary": {
                        "article_id": 492,
                        "final_slug": "muse-glimmer",
                        "pr_url": "https://github.com/o/r/pull/1",
                        "stages": [
                            {"name": "editor_refinement", "success": True},
                            {
                                "name": "readability",
                                "success": True,
                                "details": {
                                    "ifsz": 66.45,
                                    "grade": "normal",
                                    "suitability": 0.857,
                                    "words": 340,
                                    "sentences": 18,
                                },
                            },
                        ],
                    }
                },
            )
        )
        session.add(
            WorkflowRun(
                run_type="publication",
                status="failed",
                started_at=now - timedelta(minutes=5),
                finished_at=now - timedelta(minutes=4),
                error_code="publication_failed",
                error_detail="boom",
                run_metadata={
                    "summary": {
                        "article_id": 502,
                        "failure_class": "editorial_rejected",
                    }
                },
            )
        )
        session.add(
            WorkflowRun(
                run_type="publication",
                status="succeeded",
                started_at=now - timedelta(minutes=10),
                finished_at=now - timedelta(minutes=2),
            )
        )
        session.add(
            WorkflowRun(
                run_type="collection",
                status="succeeded",
                started_at=now,
                finished_at=now,
            )
        )
        session.commit()

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/quality/recent", headers=_admin_headers())
        assert response.status_code == 200
        body = response.json()
        assert len(body["runs"]) == 3
        # Newest first.
        assert body["runs"][0]["article_id"] == "492"
        assert body["runs"][0]["pr_url"] == "https://github.com/o/r/pull/1"
        assert body["runs"][0]["readability"]["ifsz"] == 66.45
        assert body["runs"][0]["readability"]["grade"] == "normal"
        assert body["runs"][0]["audit_state"] == "passed"
        assert [s["name"] for s in body["runs"][0]["stages"]] == [
            "editor_refinement",
            "readability",
        ]
        assert body["runs"][1]["failure_class"] == "editorial_rejected"
        assert body["runs"][1]["error"] == "boom"
        assert body["runs"][1]["readability"] is None
        assert body["runs"][1]["audit_state"] is None
        assert body["runs"][2]["readability"] is None
        assert body["runs"][2]["stages"] == []
        assert body["runs"][2]["pr_url"] is None
        agg = body["aggregate"]
        assert agg["count"] == 3
        assert agg["succeeded"] == 2
        assert agg["failed"] == 1
        assert agg["with_readability"] == 1
        assert agg["avg_suitability"] == 0.857

        limited = api_client.get(
            "/v1/admin/quality/recent",
            params={"limit": 1},
            headers=_admin_headers(),
        )
        assert len(limited.json()["runs"]) == 1
        assert (
            api_client.get(
                "/v1/admin/quality/recent",
                params={"limit": 100},
                headers=_admin_headers(),
            ).status_code
            == 422
        )


def test_admin_sources_list_toggle_reset(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    # ALL_SOURCES comes from config/sources.yaml; pick a real id and seed
    # its circuit row so toggle/reset have something to act on.
    from news_collector.config.sources import ALL_SOURCES

    source_id = next(iter(sorted(ALL_SOURCES)))
    with db_manager.get_session() as session:
        src = session.query(Source).filter(Source.id == source_id).first()
        if src is None:
            session.add(
                Source(
                    id=source_id,
                    name=str(ALL_SOURCES[source_id].get("name", source_id)),
                    url=str(ALL_SOURCES[source_id].get("url", "https://example.com")),
                    credibility_score=0.5,
                    category="science",
                )
            )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/sources", headers=_admin_headers())
        assert response.status_code == 200
        body = response.json()
        ids = [s["source_id"] for s in body["sources"]]
        assert source_id in ids

        response = api_client.post(
            f"/v1/admin/sources/{source_id}/toggle",
            json={"active": False},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

        with db_manager.get_session() as session:
            src = session.query(Source).filter(Source.id == source_id).first()
            assert src.is_active is False

        response = api_client.post(
            f"/v1/admin/sources/{source_id}/reset", json={}, headers=_admin_headers()
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

        response = api_client.post(
            "/v1/admin/sources/nope/toggle",
            json={"active": True},
            headers=_admin_headers(),
        )
        assert response.status_code == 404


def test_admin_prompts_roundtrip(api_client: TestClient, tmp_path, monkeypatch) -> None:
    import yaml

    from news_collector.serving import api as serving_api

    prompts_file = tmp_path / "prompts.yaml"
    prompts_file.write_text(
        yaml.safe_dump({"auditor": {"system": "Eres un auditor."}}, allow_unicode=True),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        serving_api,
        "Path",
        lambda *a, **k: prompts_file if "prompts" in str(a[0]) else Path(*a),
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/prompts", headers=_admin_headers())
        assert response.status_code == 200
        assert response.json()["prompts"]["auditor"]["system"] == "Eres un auditor."

        response = api_client.post(
            "/v1/admin/prompts",
            json={"prompts": {"editor": {"system": "Nuevo prompt."}}},
            headers=_admin_headers(),
        )
        assert response.status_code == 200

        reloaded = yaml.safe_load(prompts_file.read_text(encoding="utf-8"))
        assert reloaded["editor"]["system"] == "Nuevo prompt."


def test_admin_prompts_read_once_until_file_changes(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Plan 148: prompts.yaml is parsed once per (mtime, size); a rewrite is
    visible on the next GET."""
    import yaml

    from news_collector.serving import api as serving_api

    prompts_file = tmp_path / "prompts.yaml"
    prompts_file.write_text(
        yaml.safe_dump({"auditor": {"system": "first version"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        serving_api,
        "Path",
        lambda *a, **k: prompts_file if "prompts" in str(a[0]) else Path(*a),
    )

    real_read_text = Path.read_text
    reads: list = []

    def _counting_read_text(self, *args, **kwargs):
        reads.append(str(self))
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _counting_read_text)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.get("/v1/admin/prompts", headers=_admin_headers())
        second = api_client.get("/v1/admin/prompts", headers=_admin_headers())
        assert first.status_code == second.status_code == 200
        assert first.json()["prompts"]["auditor"]["system"] == "first version"
        assert first.json() == second.json()
        assert reads.count(str(prompts_file)) == 1

        prompts_file.write_text(
            yaml.safe_dump({"auditor": {"system": "second version"}}),
            encoding="utf-8",
        )
        third = api_client.get("/v1/admin/prompts", headers=_admin_headers())
        assert reads.count(str(prompts_file)) == 2
        assert third.json()["prompts"]["auditor"]["system"] == "second version"


def test_admin_images_queue_reads_briefs(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from pathlib import Path as _Path

    from news_collector.contracts.image_brief import ImageBriefModel
    from news_collector.logic.workflows.image_briefs import ImageBriefStore
    from news_collector.serving import api as serving_api

    store = ImageBriefStore(tmp_path)
    store.save_brief(
        ImageBriefModel(
            slug="test-brief",
            article_id="123",
            reason="missing_source_image",
            topic="salud",
            news_angle="nuevo hallazgo",
            scientific_domain="medicina",
            subject_scene="laboratorio",
            tone="informativo",
            draft_alt_text="Imagen de laboratorio",
            generated_prompt="Genera una imagen de un laboratorio moderno con un hallazgo medico.",
            updated_at=datetime.now(timezone.utc),
        )
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/images", headers=_admin_headers())
        assert response.status_code == 200
        briefs = response.json()["briefs"]
        row = next(b for b in briefs if b["slug"] == "test-brief")
        assert row["generated_prompt"] == (
            "Genera una imagen de un laboratorio moderno con un hallazgo medico."
        )
        assert row["image_origin"] == "unknown"


def test_admin_config_save_roundtrip_and_secret_drop(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Regression: POST /v1/admin/config must accept the full config dict,
    validate it through the schema (not a partial model_copy that mangles
    nested sections), never persist secrets, and report the snapshot meta."""
    import copy

    from noticiencias.config_manager import load_config as _load

    from news_collector.config import settings as _settings
    from news_collector.serving import api as serving_api

    # Point the serving endpoint's config IO at a tmp file.
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        Path("config.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    real_load = serving_api.load_config
    real_save = _settings.refresh_runtime_config

    monkeypatch.setattr(serving_api, "load_config", lambda: _load(cfg_file))

    def _fake_save(validated):
        _save_config_to(cfg_file, validated)

    # save_config writes to metadata.config_path; wire it to the tmp file.
    def _save_config_to(path, validated):
        from noticiencias.config_manager import save_config

        save_config(validated, path)

    monkeypatch.setattr(
        _settings, "refresh_runtime_config", lambda cfg=None: real_save(real_load())
    )

    full = _load(cfg_file).model_dump(mode="python")
    # A real client sends JSON: paths become strings, Path objects drop out.
    full = json.loads(json.dumps(full, default=str))
    full["github"]["token"] = "SHOULD-NOT-PERSIST"
    full["app"]["environment"] = "development"

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config", json=full, headers=_admin_headers()
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["environment"] == "development"

    saved = cfg_file.read_text(encoding="utf-8")
    assert "SHOULD-NOT-PERSIST" not in saved
    assert "[paths]" in saved  # full sections preserved, not mangled

    # Invalid full config → 422 and no file write.
    bad = copy.deepcopy(full)
    bad["scoring"]["weights"]["source_credibility"] = 1.5  # sum > 1
    before = cfg_file.read_text(encoding="utf-8")
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config", json=bad, headers=_admin_headers()
        )
        assert response.status_code == 422
    assert cfg_file.read_text(encoding="utf-8") == before


def test_admin_config_partial_patch_merges(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """A partial payload (only github) must merge over the current full
    config and save without mangling other sections."""
    from noticiencias.config_manager import load_config as _load

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        Path("config.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    from news_collector.serving import api as serving_api

    monkeypatch.setattr(serving_api, "load_config", lambda: _load(cfg_file))

    from noticiencias.config_manager import save_config as _save_config

    real_save = _save_config
    real_refresh = __import__(
        "news_collector.config.settings", fromlist=["refresh_runtime_config"]
    ).refresh_runtime_config

    def _save_to_tmp(validated, path=None):
        return real_save(validated, cfg_file)

    monkeypatch.setattr("noticiencias.config_manager.save_config", _save_to_tmp)
    monkeypatch.setattr(
        "news_collector.config.settings.refresh_runtime_config",
        lambda cfg=None: real_refresh(_load()),
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config",
            json={
                "github": {
                    "target_repo_url": "https://github.com/cortega26/noticiencias.git"
                }
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 200, response.text

    saved = cfg_file.read_text(encoding="utf-8")
    assert "[paths]" in saved
    assert "[scoring]" in saved
    assert "[database]" in saved


def test_admin_config_rejects_foreign_section(api_client: TestClient) -> None:
    """Plan 123: unknown top-level sections are rejected loudly (422)."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config",
            json={"app": {"environment": "development"}, "evil_section": {"x": 1}},
            headers=_admin_headers(),
        )
        assert response.status_code == 422, response.text


def test_admin_config_rejects_non_dict_section(api_client: TestClient) -> None:
    """Plan 123: allowlisted sections must be objects, not scalars."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config",
            json={"app": "development"},
            headers=_admin_headers(),
        )
        assert response.status_code == 422, response.text


def test_admin_config_rejects_oversize_payload(api_client: TestClient) -> None:
    """Plan 123: per-request size cap (413) before any merge/validation."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config",
            json={"app": {"environment": "development", "pad": "x" * 200_000}},
            headers=_admin_headers(),
        )
        assert response.status_code == 413, response.text


def test_admin_config_save_ignores_privileged_sections(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Plan 123: known-but-privileged sections (database/paths/...) and
    non-allowlisted keys (ollama.api_url) are dropped, never merged —
    while allowlisted keys in the same request still save."""
    from noticiencias.config_manager import load_config as _load

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        Path("config.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    from news_collector.serving import api as serving_api

    monkeypatch.setattr(serving_api, "load_config", lambda: _load(cfg_file))

    from noticiencias.config_manager import save_config as _save_config

    real_save = _save_config
    real_refresh = __import__(
        "news_collector.config.settings", fromlist=["refresh_runtime_config"]
    ).refresh_runtime_config

    def _save_to_tmp(validated, path=None):
        return real_save(validated, cfg_file)

    monkeypatch.setattr("noticiencias.config_manager.save_config", _save_to_tmp)
    monkeypatch.setattr(
        "news_collector.config.settings.refresh_runtime_config",
        lambda cfg=None: real_refresh(_load()),
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config",
            json={
                "github": {
                    "target_repo_url": "https://github.com/cortega26/noticiencias.git"
                },
                "database": {"driver": "postgresql", "host": "evil.example"},
                "ollama": {"api_url": "http://evil.example:11434"},
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 200, response.text

    saved = cfg_file.read_text(encoding="utf-8")
    assert "evil.example" not in saved
    assert 'driver = "sqlite"' in saved  # privileged section untouched
    assert (
        "https://github.com/cortega26/noticiencias.git" in saved
    )  # allowlisted key saved


def test_admin_prompts_rejects_non_dict_body(api_client: TestClient) -> None:
    """Plan 123: every prompt body must be an object."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/prompts",
            json={"prompts": {"editor": "just a string"}},
            headers=_admin_headers(),
        )
        assert response.status_code == 422, response.text


def test_admin_prompts_rejects_oversize_payload(api_client: TestClient) -> None:
    """Plan 123: prompts byte cap (413) before touching disk."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/prompts",
            json={"prompts": {"editor": {"system": "x" * 600_000}}},
            headers=_admin_headers(),
        )
        assert response.status_code == 413, response.text


def test_admin_prompts_rejects_too_many_entries(api_client: TestClient) -> None:
    """Plan 123: prompts entry-count cap (422)."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/prompts",
            json={"prompts": {f"p{i}": {"system": "s"} for i in range(101)}},
            headers=_admin_headers(),
        )
        assert response.status_code == 422, response.text


def test_admin_collect_status_uses_true_recency_not_lexical_order(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """Regression (Plan 060 / Phase 4a): recency must reflect true
    chronological/id order, not a lexicographic string comparison — the
    pre-Phase-4a bug this test used to guard against was "collect-10" <
    "collect-9" under `str.split("-")` + lexicographic max. `run_id` is now
    a DB autoincrement integer (see CollectionRunWorkflow.get_status),
    so ordering by it (or started_at) is correct by construction — proven
    here by actually crossing the two-digit id boundary, not just assumed.

    The old "registry bounded to 2 most recent runs" concern this test used
    to also cover no longer applies: the module-global bounded dict
    (`_admin_runs`/`_prune_collect_runs`) is deleted outright. Retention is
    now the terminal-only 90-day cleanup (Design §4) — unbounded by count,
    and provably never touches active rows — see
    tests/unit/storage/test_prune_workflow_runs.py.
    """
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        for i in range(11):
            session.add(
                WorkflowRun(
                    run_type="collection",
                    status="succeeded",
                    started_at=now + timedelta(seconds=i),
                    finished_at=now + timedelta(seconds=i),
                )
            )

    with db_manager.get_session() as session:
        latest_id = (
            session.query(WorkflowRun.id)
            .order_by(WorkflowRun.started_at.desc(), WorkflowRun.id.desc())
            .first()[0]
        )
    # Crossed the two-digit boundary the old lexicographic bug tripped on.
    assert latest_id >= 10

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        status = api_client.get(
            "/v1/admin/collect/status", headers=_admin_headers()
        ).json()

    assert status["run_id"] == str(latest_id)


def test_admin_prompts_save_is_atomic(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Regression: prompts.yaml must be written atomically (no truncated
    file on crash) — save to a temp file then os.replace."""
    from news_collector.serving import api as serving_api

    prompts_file = tmp_path / "prompts.yaml"
    prompts_file.write_text("auditor:\n  system: original\n", encoding="utf-8")

    real_path = serving_api.Path

    def _fake_path(*a, **k):
        if a and "prompts.yaml" in str(a[0]):
            return prompts_file
        return real_path(*a, **k)

    monkeypatch.setattr(serving_api, "Path", _fake_path)
    monkeypatch.setattr(serving_api, "os", __import__("os"))

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/prompts",
            json={"prompts": {"editor": {"system": "nuevo"}}},
            headers=_admin_headers(),
        )
        assert response.status_code == 200

    # The temp file must not remain behind; the target must be complete.
    leftovers = list(tmp_path.glob(".prompts-*"))
    assert leftovers == [], f"temp files left behind: {leftovers}"
    assert "editor" in prompts_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Phase 4: parity gaps (unpublish, image brief edit/upload, source delete)
# ---------------------------------------------------------------------------


def test_admin_unpublish_article(
    api_client: TestClient, db_manager: DatabaseManager, monkeypatch
) -> None:
    """DELETE /v1/admin/content/{id} dispatches to reset_one_article."""
    import news_collector.logic.workflows.published_content as pc_mod
    from news_collector.serving import api as serving_api

    reset_calls: list[str] = []
    snapshot = SimpleNamespace(
        repo_root=Path("/tmp/fake-target"),
        posts_dir=Path("/tmp/fake-target/posts"),
        source_label="fake",
        freshness_label="fake",
    )

    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.resolve_published_content_snapshot",
        lambda **k: snapshot,
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.find_published_article_by_refinery_id",
        lambda posts_dir, refinery_id: SimpleNamespace(
            file_path=Path("/tmp/fake-target/posts/2026-01-01-x.md"),
            file_name="2026-01-01-x.md",
            refinery_id=refinery_id,
        ),
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.reset_one_article",
        lambda repo_root, article, db: reset_calls.append(article.refinery_id),
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.delete(
            "/v1/admin/content/2026-01-01-x", headers=_admin_headers()
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
    assert reset_calls == ["2026-01-01-x"]


def test_admin_unpublish_unknown_404(api_client: TestClient, monkeypatch) -> None:
    from news_collector.serving import api as serving_api

    snapshot = SimpleNamespace(
        repo_root=Path("/tmp/fake-target"),
        posts_dir=Path("/tmp/fake-target/posts"),
        source_label="fake",
        freshness_label="fake",
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.resolve_published_content_snapshot",
        lambda **k: snapshot,
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.find_published_article_by_refinery_id",
        lambda *a, **k: None,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.delete("/v1/admin/content/nope", headers=_admin_headers())
        assert response.status_code == 404


def test_admin_bulk_reset_reports_per_item(api_client: TestClient, monkeypatch) -> None:
    from news_collector.serving import api as serving_api

    snapshot = SimpleNamespace(
        repo_root=Path("/tmp/fake-target"),
        posts_dir=Path("/tmp/fake-target/posts"),
        source_label="fake",
        freshness_label="fake",
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.resolve_published_content_snapshot",
        lambda **k: snapshot,
    )

    def _fake_find(posts_dir, refinery_id):
        if refinery_id == "missing":
            return None
        return SimpleNamespace(
            file_path=Path(f"/tmp/fake-target/posts/{refinery_id}.md"),
            file_name=f"{refinery_id}.md",
            refinery_id=refinery_id,
        )

    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.find_published_article_by_refinery_id",
        _fake_find,
    )
    reset_calls: list[str] = []
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.reset_one_article",
        lambda repo_root, article, db: reset_calls.append(article.refinery_id),
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/content/bulk-reset",
            json={"refinery_ids": ["a", "missing", "b"]},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert sorted(body["succeeded"]) == ["a", "b"]
        assert body["failed"][0]["refinery_id"] == "missing"
        assert "No published article" in body["failed"][0]["error"]
        assert "succeeded" in body["summary"]


def test_admin_bulk_reset_all_whitespace_ids_returns_422(
    api_client: TestClient,
) -> None:
    """AdminBulkResetRequest._ids_non_empty must reject a refinery_ids list
    that strips down to nothing (all blank/whitespace entries) — the one
    validation branch this contract has, otherwise never exercised."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/content/bulk-reset",
            json={"refinery_ids": ["   ", ""]},
            headers=_admin_headers(),
        )
    assert response.status_code == 422


def test_admin_bulk_reset_over_cap_reports_not_processed(
    api_client: TestClient, monkeypatch
) -> None:
    """Over-cap ids are reported in not_processed; failed/summary agree."""
    snapshot = SimpleNamespace(
        repo_root=Path("/tmp/fake-target"),
        posts_dir=Path("/tmp/fake-target/posts"),
        source_label="fake",
        freshness_label="fake",
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.resolve_published_content_snapshot",
        lambda **k: snapshot,
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.find_published_article_by_refinery_id",
        lambda posts_dir, refinery_id: SimpleNamespace(
            file_path=Path(f"/tmp/fake-target/posts/{refinery_id}.md"),
            file_name=f"{refinery_id}.md",
            refinery_id=refinery_id,
        ),
    )
    reset_calls: list[str] = []
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.reset_one_article",
        lambda repo_root, article, db: reset_calls.append(article.refinery_id),
    )

    ids = ["a", "b", "c", "d", "e", "f"]
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/content/bulk-reset",
            json={"refinery_ids": ids},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert sorted(body["succeeded"]) == ["a", "b", "c", "d", "e"]
        assert body["failed"] == []
        assert body["not_processed"] == ["f"]
        assert body["summary"] == "5 succeeded, 0 failed, 1 not processed (over cap)"
        assert body["cap_note"] is not None and "exceeds cap" in body["cap_note"]
    assert reset_calls == ["a", "b", "c", "d", "e"]


def test_admin_bulk_reset_over_cap_with_failure_reports_both(
    api_client: TestClient, monkeypatch
) -> None:
    """Over-cap truncation plus a real failure: both are reported."""

    def _fake_find(posts_dir, refinery_id):
        if refinery_id == "missing":
            return None
        return SimpleNamespace(
            file_path=Path(f"/tmp/fake-target/posts/{refinery_id}.md"),
            file_name=f"{refinery_id}.md",
            refinery_id=refinery_id,
        )

    snapshot = SimpleNamespace(
        repo_root=Path("/tmp/fake-target"),
        posts_dir=Path("/tmp/fake-target/posts"),
        source_label="fake",
        freshness_label="fake",
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.resolve_published_content_snapshot",
        lambda **k: snapshot,
    )
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.find_published_article_by_refinery_id",
        _fake_find,
    )
    reset_calls: list[str] = []
    monkeypatch.setattr(
        "news_collector.logic.workflows.published_content.reset_one_article",
        lambda repo_root, article, db: reset_calls.append(article.refinery_id),
    )

    ids = ["a", "missing", "b", "c", "d", "e"]
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/content/bulk-reset",
            json={"refinery_ids": ids},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert sorted(body["succeeded"]) == ["a", "b", "c", "d"]
        assert [f["refinery_id"] for f in body["failed"]] == ["missing"]
        assert body["not_processed"] == ["e"]
        assert body["summary"] == "4 succeeded, 1 failed, 1 not processed (over cap)"


def test_admin_image_brief_update_roundtrip(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.contracts.image_brief import ImageBriefModel
    from news_collector.logic.workflows.image_briefs import ImageBriefStore
    from news_collector.serving import api as serving_api

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-update"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.put(
            "/v1/admin/images/brief-update",
            json={"topic": "nuevo tema", "image_origin": "licensed"},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["brief"]["topic"] == "nuevo tema"
        assert response.json()["brief"]["image_origin"] == "licensed"

    reloaded = store.load_brief("brief-update")
    assert reloaded.topic == "nuevo tema"
    assert reloaded.image_origin == "licensed"


def test_admin_image_brief_update_unknown_404(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.logic.workflows.image_briefs import ImageBriefStore
    from news_collector.serving import api as serving_api

    store = ImageBriefStore(tmp_path)
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.put(
            "/v1/admin/images/nope", json={"topic": "x"}, headers=_admin_headers()
        )
        assert response.status_code == 404


def test_admin_image_brief_upload_stages_asset(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.logic.workflows.image_briefs import ImageBriefStore
    from news_collector.serving import api as serving_api

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-upload"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/images/brief-upload/upload",
            files={"file": ("hero.png", raster_bytes(), "image/png")},
            data={
                "draft_alt_text": "Imagen de laboratorio",
                "image_origin": "original",
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["brief"]["status"] == "editorial_image_ready"
        assert body["asset_path"].endswith(".png")

    staged = store.load_brief("brief-upload")
    assert staged.status == "editorial_image_ready"
    assert staged.uploaded_asset_path


def test_admin_image_brief_upload_persists_image_origin(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Plan 169: the desk sends `image_origin` with the upload."""
    from news_collector.logic.workflows.image_briefs import ImageBriefStore

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-origin"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/images/brief-origin/upload",
            files={"file": ("hero.png", raster_bytes(), "image/png")},
            data={"image_origin": "ai_generated"},
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["brief"]["image_origin"] == "ai_generated"

    assert store.load_brief("brief-origin").image_origin == "ai_generated"


def test_admin_image_brief_upload_rejects_invalid_origin_422(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.logic.workflows.image_briefs import ImageBriefStore

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-origin-bad"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/images/brief-origin-bad/upload",
            files={"file": ("hero.png", raster_bytes(), "image/png")},
            data={"image_origin": "scraped"},
            headers=_admin_headers(),
        )

    assert response.status_code == 422


def test_admin_image_brief_traversal_slug_422(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Traversal-shaped slugs map to 422 (not 404/500) at the API boundary."""
    from news_collector.logic.workflows.image_briefs import ImageBriefStore

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-ok"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        # %2E%2E decodes to `..` after routing, reaching the slug guard.
        response = api_client.put(
            "/v1/admin/images/%2E%2E",
            json={"topic": "x"},
            headers=_admin_headers(),
        )
        assert response.status_code == 422
        response = api_client.put(
            "/v1/admin/images/.hidden",
            json={"topic": "x"},
            headers=_admin_headers(),
        )
        assert response.status_code == 422
        response = api_client.post(
            "/v1/admin/images/%2E%2E/upload",
            files={"file": ("hero.png", raster_bytes(), "image/png")},
            headers=_admin_headers(),
        )
        assert response.status_code == 422


def test_admin_image_brief_upload_rejects_bad_type_422(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.logic.workflows.image_briefs import ImageBriefStore

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-badtype"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        # Disallowed extension, even with genuine PNG bytes.
        response = api_client.post(
            "/v1/admin/images/brief-badtype/upload",
            files={"file": ("hero.svg", raster_bytes(), "image/svg+xml")},
            headers=_admin_headers(),
        )
        assert response.status_code == 422
        # Allowed extension but mismatched magic bytes.
        response = api_client.post(
            "/v1/admin/images/brief-badtype/upload",
            files={
                "file": ("hero.png", b"\xff\xd8\xff\xe0fake-jpeg", "image/png"),
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 422


def test_admin_image_brief_upload_oversize_413(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from news_collector.logic.workflows.image_briefs import ImageBriefStore
    from news_collector.serving import admin_images as serving_admin_images

    store = ImageBriefStore(tmp_path)
    store.save_brief(_make_brief("brief-big"))
    monkeypatch.setattr(
        "news_collector.logic.workflows.image_briefs.ImageBriefStore",
        lambda *a: store,
    )
    monkeypatch.setattr(serving_admin_images, "MAX_UPLOAD_BYTES", 16)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/images/brief-big/upload",
            files={"file": ("hero.png", b"\x89PNG\r\n\x1a\n0123456789", "image/png")},
            headers=_admin_headers(),
        )
        assert response.status_code == 413


def test_read_upload_capped_rejects_over_cap() -> None:
    """Direct unit cover for the chunked-read 413 branch."""
    import io

    import pytest as _pytest
    from fastapi import UploadFile
    from fastapi.exceptions import HTTPException

    from news_collector.serving.admin_images import _read_upload_capped

    small = UploadFile(file=io.BytesIO(b"abc"), filename="hero.png")
    assert _read_upload_capped(small, cap_bytes=16) == b"abc"

    big = UploadFile(
        file=io.BytesIO(b"\x89PNG\r\n\x1a\n0123456789"), filename="hero.png"
    )
    with _pytest.raises(HTTPException) as exc_info:
        _read_upload_capped(big, cap_bytes=16)
    assert exc_info.value.status_code == 413


def _write_catalog(path: Path, catalog: dict) -> None:
    import yaml

    path.write_text(
        yaml.safe_dump(catalog, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _read_catalog(path: Path) -> dict:
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def test_admin_delete_source_removes_yaml_and_db(
    api_client: TestClient, db_manager: DatabaseManager, sources_yaml_path: Path
) -> None:
    # Plan 060 / Phase 4b: the route mutates the isolated catalog file
    # through SourceCatalogWorkflow (lock + atomic write + DB sync).
    _write_catalog(
        sources_yaml_path,
        {
            "delete_me": {
                "name": "Delete Me",
                "url": "https://example.com/feed",
                "credibility_score": 0.5,
                "category": "science",
                "tier": "D",
                "fetchability_score": 50,
                "crawl_interval_seconds": 86400,
            }
        },
    )

    with db_manager.get_session() as session:
        session.add(
            Source(
                id="delete_me",
                name="Delete Me",
                url="https://example.com/feed",
                credibility_score=0.5,
                category="science",
            )
        )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.delete(
            "/v1/admin/sources/delete_me", headers=_admin_headers()
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    assert "delete_me" not in _read_catalog(sources_yaml_path)
    with db_manager.get_session() as session:
        assert session.query(Source).filter(Source.id == "delete_me").first() is None


def test_admin_delete_source_unknown_404(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.delete(
            "/v1/admin/sources/definitely_not_real", headers=_admin_headers()
        )
        assert response.status_code == 404


def _make_brief(slug: str):
    from news_collector.contracts.image_brief import ImageBriefModel

    return ImageBriefModel(
        slug=slug,
        article_id="123",
        reason="missing_source_image",
        topic="salud",
        news_angle="nuevo hallazgo",
        scientific_domain="medicina",
        subject_scene="laboratorio",
        tone="informativo",
        draft_alt_text="Imagen de laboratorio",
        generated_prompt="Genera una imagen de un laboratorio moderno con un hallazgo medico.",
        updated_at=datetime.now(timezone.utc),
    )


# ---------------------------------------------------------------------------
# Phase 4 addendum: source editor (add / update)
# ---------------------------------------------------------------------------


def test_admin_upsert_source_creates(
    api_client: TestClient, db_manager: DatabaseManager, sources_yaml_path: Path
) -> None:
    _write_catalog(sources_yaml_path, {})

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/sources",
            json={
                "source_id": "new_source",
                "name": "New Source",
                "url": "https://example.com/feed",
                "credibility_score": 0.7,
                "category": "science",
                "update_frequency": "daily",
                "group": "CUSTOM",
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert "created" in response.json()["detail"]

    catalog = _read_catalog(sources_yaml_path)
    entry = catalog["new_source"]
    assert entry["name"] == "New Source"
    assert entry["language"] == "en"  # create defaults
    assert entry["_group"] == "CUSTOM"
    # Phase 4b: required catalog fields are seeded so the entry passes the
    # same validation the pipeline runs at startup.
    assert entry["tier"] == "D"
    assert entry["fetchability_score"] == 50
    assert entry["crawl_interval_seconds"] == 86400

    from news_collector.config.sources import validate_source_catalog

    assert validate_source_catalog(catalog) == []

    with db_manager.get_session() as session:
        row = session.query(Source).filter(Source.id == "new_source").first()
        assert row is not None
        assert row.url == "https://example.com/feed"


def test_admin_upsert_source_update_preserves_existing_keys(
    api_client: TestClient, db_manager: DatabaseManager, sources_yaml_path: Path
) -> None:
    _write_catalog(
        sources_yaml_path,
        {
            "existing": {
                "name": "Old Name",
                "url": "https://old.example.com/feed",
                "credibility_score": 0.5,
                "category": "technology",
                "blacklisted": True,
                "blacklist_reason": "spam",
                "blacklisted_date": "2026-08-01",
                "etag": "abc123",
                "tier": "B",
                "fetchability_score": 80,
                "crawl_interval_seconds": 3600,
            }
        },
    )

    with db_manager.get_session() as session:
        session.add(
            Source(
                id="existing",
                name="Old Name",
                url="https://old.example.com/feed",
                credibility_score=0.5,
                category="technology",
            )
        )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/sources",
            json={
                "source_id": "existing",
                "name": "New Name",
                "url": "https://new.example.com/feed",
                "category": "science",
                "update_frequency": "hourly",
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 200
        assert "updated" in response.json()["detail"]

    entry = _read_catalog(sources_yaml_path)["existing"]
    assert entry["name"] == "New Name"
    assert entry["url"] == "https://new.example.com/feed"
    assert entry["blacklisted"] is True  # preserved
    assert entry["etag"] == "abc123"  # preserved
    assert entry["tier"] == "B"  # preserved (not re-seeded on update)

    with db_manager.get_session() as session:
        row = session.query(Source).filter(Source.id == "existing").first()
        assert row.name == "New Name"


def test_admin_upsert_source_validation_422(
    api_client: TestClient,
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        # Missing name
        response = api_client.post(
            "/v1/admin/sources",
            json={"source_id": "bad", "url": "https://x.com"},
            headers=_admin_headers(),
        )
        assert response.status_code == 422

        # Bad category
        response = api_client.post(
            "/v1/admin/sources",
            json={
                "source_id": "bad2",
                "name": "x",
                "url": "https://x.com",
                "category": "nope",
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 422

        # Credibility out of range
        response = api_client.post(
            "/v1/admin/sources",
            json={
                "source_id": "bad3",
                "name": "x",
                "url": "https://x.com",
                "credibility_score": 1.5,
            },
            headers=_admin_headers(),
        )
        assert response.status_code == 422


def test_admin_cors_allows_put_delete_preflight(
    api_client: TestClient,
) -> None:
    """Phase 4 regression: PUT (image brief) and DELETE (unpublish/source)
    preflights must be allowed, not just GET/POST."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        for method in ("PUT", "DELETE"):
            preflight = api_client.options(
                "/v1/admin/images/slug/upload",
                headers={
                    "Origin": "http://localhost:4322",
                    "Access-Control-Request-Method": method,
                },
            )
            assert preflight.status_code == 200
            allow = preflight.headers.get("access-control-allow-methods", "")
            assert method in allow, f"{method} missing from {allow}"


def test_admin_config_save_accepts_snapshot_shape(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    """Regression: the GUI submits the sanitized snapshot returned by GET
    /v1/admin/config (top-level environment/debug/timezone, sources/meta
    extras, empty-string optionals). The save endpoint must normalize it
    into the Config shape instead of 422ing."""
    from noticiencias.config_manager import load_config as _load

    from news_collector.serving import api as serving_api

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        Path("config.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    monkeypatch.setattr(serving_api, "load_config", lambda: _load(cfg_file))

    import noticiencias.config_manager as _cm

    real_save = _cm.save_config

    def _save_to_tmp(validated, path=None):
        return real_save(validated, cfg_file)

    monkeypatch.setattr("noticiencias.config_manager.save_config", _save_to_tmp)

    # Round-trip: GET the snapshot, tweak a scoring weight, POST it back.
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        got = api_client.get("/v1/admin/config", headers=_admin_headers())
        assert got.status_code == 200
        snapshot = got.json()

    snapshot["scoring"]["weights"]["recency"] = 0.30
    # Re-normalize weights sum back to 1.0 so business validation passes.
    weights = snapshot["scoring"]["weights"]
    weights["source_credibility"] = 0.1
    weights["content_quality"] = 0.3
    weights["engagement_potential"] = 0.3

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/config", json=snapshot, headers=_admin_headers()
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["scoring"]["weights"]["recency"] == 0.30

    saved = cfg_file.read_text(encoding="utf-8")
    assert "recency = 0.3" in saved
    assert "[paths]" in saved


# ---------------------------------------------------------------------------
# Quality helpers — defensive branches (plan 076 follow-up for the coverage
# ratchet: every helper must degrade to nulls, never raise).
# ---------------------------------------------------------------------------


def test_quality_as_helpers_reject_non_scalars() -> None:
    from news_collector.serving import api as serving_api

    assert serving_api._as_str(123) is None
    assert serving_api._as_str(None) is None
    assert serving_api._as_float(True) is None
    assert serving_api._as_float(None) is None
    assert serving_api._as_float(2) == 2.0
    assert serving_api._as_int(True) is None
    assert serving_api._as_int(7) == 7
    assert serving_api._as_int(7.9) is None


def test_quality_readability_from_stages_tolerates_shapes() -> None:
    from news_collector.serving import api as serving_api

    assert serving_api._quality_readability_from_stages(None) is None
    assert serving_api._quality_readability_from_stages([]) is None
    assert serving_api._quality_readability_from_stages(["nope"]) is None
    assert (
        serving_api._quality_readability_from_stages(
            [{"name": "readability", "details": None}]
        )
        is None
    )
    full = serving_api._quality_readability_from_stages(
        [
            {"name": "editor_refinement", "success": True},
            {
                "name": "readability",
                "success": True,
                "details": {"ifsz": 70, "grade": "normal", "suitability": 0.9},
            },
        ]
    )
    assert full is not None
    assert full.ifsz == 70.0
    assert full.grade == "normal"


def test_quality_stages_from_summary_tolerates_shapes() -> None:
    from news_collector.serving import api as serving_api

    assert serving_api._quality_stages_from_summary({}) == []
    assert serving_api._quality_stages_from_summary({"stages": None}) == []
    stages = serving_api._quality_stages_from_summary(
        {"stages": ["nope", {"name": "x", "details": None}, {"success": True}]}
    )
    assert [s.name for s in stages] == ["x", "unknown"]
    assert stages[0].details == {}


def test_quality_build_item_tolerates_partial_rows() -> None:
    from news_collector.serving import api as serving_api

    row = SimpleNamespace(
        id=9,
        status="failed",
        started_at=None,
        finished_at=None,
        error_detail=None,
        run_metadata=None,
    )
    item = serving_api._build_quality_run_item(row)
    assert item.run_id == 9
    assert item.article_id is None
    assert item.error is None
    assert item.stages == []

    bool_id = SimpleNamespace(
        id=10,
        status="failed",
        started_at=None,
        finished_at=None,
        error_detail=None,
        run_metadata={"summary": {"article_id": True, "message": "kaput"}},
    )
    bool_item = serving_api._build_quality_run_item(bool_id)
    assert bool_item.article_id is None
    assert bool_item.error == "kaput"


def test_quality_audit_states_empty_and_broken_session() -> None:
    from sqlalchemy.exc import SQLAlchemyError

    from news_collector.serving import api as serving_api

    assert serving_api._quality_audit_states(MagicMock(), []) == ({}, False)

    class _BrokenSession:
        def query(self, *args):
            raise SQLAlchemyError("db down")

    assert serving_api._quality_audit_states(_BrokenSession(), [1, 2]) == ({}, True)


def test_admin_quality_recent_flags_audit_states_unavailable(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """Plan 128: a failed audit-state read keeps the page rendering and
    surfaces the outage as `meta.audit_states_unavailable` (never blank
    states, never a 500)."""
    from news_collector.serving import api as serving_api

    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="publication",
                status="succeeded",
                started_at=now,
                finished_at=now,
            )
        )
        session.commit()

    with (
        patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}),
        patch.object(serving_api, "_quality_audit_states", return_value=({}, True)),
    ):
        response = api_client.get("/v1/admin/quality/recent", headers=_admin_headers())

    assert response.status_code == 200
    body = response.json()
    assert len(body["runs"]) == 1
    assert body["meta"]["audit_states_unavailable"] is True


def test_admin_quality_recent_aggregate_without_readability(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    """avg_suitability is null (not zero) when no run carries readability."""
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        session.add(
            WorkflowRun(
                run_type="publication",
                status="succeeded",
                started_at=now,
                finished_at=now,
            )
        )
        session.commit()

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        body = api_client.get(
            "/v1/admin/quality/recent", headers=_admin_headers()
        ).json()
        assert body["aggregate"]["with_readability"] == 0
        assert body["aggregate"]["avg_suitability"] is None


# Plan 109: POST /v1/admin/publish/batch
# ---------------------------------------------------------------------------


def test_admin_publish_batch_validation_rejects_bad_lists(
    api_client: TestClient,
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        empty = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": []},
            headers=_admin_headers(),
        )
        oversize = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": [1, 2, 3, 4, 5, 6]},
            headers=_admin_headers(),
        )
        dupes = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": [4, 4]},
            headers=_admin_headers(),
        )
        non_positive = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": [0]},
            headers=_admin_headers(),
        )
    assert empty.status_code == 422
    assert oversize.status_code == 422
    assert dupes.status_code == 422
    assert non_positive.status_code == 422


def test_admin_publish_batch_lifecycle_reports_per_item(
    api_client: TestClient, monkeypatch, tmp_path
) -> None:
    """A batch run closes with an explicit per-item outcome for every id
    on the shared publish/status endpoint."""
    from news_collector.logic.workflows import publication_run_workflow

    worker_threads = _capture_workflow_threads(monkeypatch, publication_run_workflow)

    monkeypatch.chdir(tmp_path)
    attempts = tmp_path / "data" / "runtime" / "publication_attempts"
    attempts.mkdir(parents=True)

    def _fake_pipeline(*, process_id=None, **kwargs):
        (attempts / f"{process_id}.json").write_text(
            json.dumps(
                {
                    "article_id": str(process_id),
                    "success": True,
                    "pr_url": f"https://github.com/org/noticiencias/pull/{process_id}",
                    "final_slug": f"slug-{process_id}",
                    "stages": [],
                    # The canonical writer always stamps generated_at; the
                    # run-131 freshness gate requires it (written mid-run).
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                }
            ),
            encoding="utf-8",
        )
        return {"status": "success", "processed_count": 1}

    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        _fake_pipeline,
        raising=False,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        started = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": [77, 78]},
            headers=_admin_headers(),
        )
        assert started.status_code == 202
        body = started.json()
        assert body["accepted_ids"] == [77, 78]
        run_id = body["run_id"]

        _join_worker_thread(worker_threads, f"publish-batch-{run_id}")

        st = api_client.get(
            "/v1/admin/publish/status",
            params={"run_id": run_id},
            headers=_admin_headers(),
        ).json()
        assert st["status"] == "succeeded"
        items = st["summary"]["items"]
        assert [(i["article_id"], i["status"]) for i in items] == [
            (77, "succeeded"),
            (78, "succeeded"),
        ]
        assert items[0]["pr_url"] == "https://github.com/org/noticiencias/pull/77"


def test_admin_publish_batch_conflicts_with_active_run(
    api_client: TestClient, monkeypatch
) -> None:
    import threading as _threading

    release = _threading.Event()
    monkeypatch.setattr(
        "news_collector.logic.workflows.publication_pipeline.run_publication_pipeline",
        lambda **kw: (
            release.wait(timeout=10),
            {"status": "success", "processed_count": 1},
        )[1],
        raising=False,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": [1, 2]},
            headers=_admin_headers(),
        )
        assert first.status_code == 202
        second = api_client.post(
            "/v1/admin/publish/batch",
            json={"article_ids": [3]},
            headers=_admin_headers(),
        )
        assert second.status_code == 409
        assert second.json()["run_id"] == first.json()["run_id"]
        release.set()


# Plan 110: health endpoint merges live circuit state
# ---------------------------------------------------------------------------


def test_admin_source_health_merges_cooldown_distinctly(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    from datetime import datetime, timezone

    export = {
        "nature": {
            "source_id": "nature",
            "source_name": "Nature",
            "feed_ok": False,
            "pipeline_ok": True,
            "content_ok": False,
            "articles_found": 2,
            "articles_saved": 0,
            "operational_state": "failing_suppressed_candidate",
        }
    }
    health_path = tmp_path / "exports" / "source_health.json"
    health_path.parent.mkdir(parents=True)
    health_path.write_text(json.dumps(export), encoding="utf-8")
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )
    monkeypatch.setattr(
        "news_collector.storage.database.DatabaseManager.get_all_circuit_states",
        lambda self: {
            "nature": {
                "status": "COOLDOWN",
                "next_retry_at": datetime(2026, 9, 20, tzinfo=timezone.utc),
                "consecutive_failures": 3,
                "is_active": True,
                "last_checked": None,
            }
        },
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        assert response.status_code == 200
        (record,) = response.json()["sources"]
        assert record["operational_state"] == "failing_suppressed_candidate"
        assert record["circuit_status"] == "COOLDOWN"
        assert record["circuit_next_retry_at"].startswith("2026-09-20")
        assert record["circuit_consecutive_failures"] == 3


def test_admin_source_health_without_circuit_state_stays_valid(
    api_client: TestClient, tmp_path, monkeypatch
) -> None:
    export = {
        "nature": {
            "source_id": "nature",
            "operational_state": "healthy_full_text",
        }
    }
    health_path = tmp_path / "exports" / "source_health.json"
    health_path.parent.mkdir(parents=True)
    health_path.write_text(json.dumps(export), encoding="utf-8")
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )
    monkeypatch.setattr(
        "news_collector.storage.database.DatabaseManager.get_all_circuit_states",
        lambda self: {},
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/sources/health", headers=_admin_headers())
        assert response.status_code == 200
        (record,) = response.json()["sources"]
        assert record.get("circuit_status") is None


def test_admin_sources_list_still_carries_circuit_per_source(
    api_client: TestClient,
) -> None:
    """Regression pin: the sources list keeps showing live circuit state
    (now via the bulk lookup) — the Astro Sources page renders COOLDOWN
    badges from it."""
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/sources", headers=_admin_headers())
        assert response.status_code == 200
        for item in response.json()["sources"]:
            assert "circuit" in item


def test_admin_sources_catalog_read_once_until_file_changes(
    api_client: TestClient, sources_yaml_path: Path, monkeypatch
) -> None:
    """Plan 148: the sources catalog is parsed once per (mtime, size); an
    operator save through the workflow must be visible on the next GET."""
    from news_collector.logic.workflows.source_catalog_workflow import (
        SourceCatalogWorkflow,
    )

    real_load = SourceCatalogWorkflow.load
    loads: list = []

    def _counting_load(self):
        loads.append(1)
        return real_load(self)

    monkeypatch.setattr(SourceCatalogWorkflow, "load", _counting_load)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.get("/v1/admin/sources", headers=_admin_headers())
        second = api_client.get("/v1/admin/sources", headers=_admin_headers())
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert len(loads) == 1

        sources_yaml_path.write_text(
            sources_yaml_path.read_text(encoding="utf-8")
            + "\nplan148_probe:\n"
            + "  name: Plan 148 probe\n"
            + "  url: https://plan148.example.com/feed\n"
            + "  category: science\n",
            encoding="utf-8",
        )
        third = api_client.get("/v1/admin/sources", headers=_admin_headers())
        assert len(loads) == 2
        source_ids = {item["source_id"] for item in third.json()["sources"]}
        assert "plan148_probe" in source_ids


# Plan 111: triage list carries per-page similarity groups
# ---------------------------------------------------------------------------


def test_admin_list_attaches_similar_groups(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    title_a = "NASA confirms liquid water reservoir beneath Martian south pole"
    summary_a = (
        "Radar measurements reveal a stable body of liquid water trapped "
        "beneath layered ice near the south pole."
    )
    with db_manager.get_session() as session:
        session.add_all(
            [
                Article(
                    title=title_a,
                    url="https://example.com/mars-1",
                    summary=summary_a,
                    source_id="nature",
                    source_name="Nature",
                    category="Astronomía",
                    final_score=0.9,
                    collected_date=datetime.now(timezone.utc),
                    processing_status="pending",
                ),
                Article(
                    title="Liquid water lake detected under Mars south polar ice",
                    url="https://example.com/mars-2",
                    summary=(
                        "Orbiter radar data point to a persistent reservoir "
                        "of liquid water locked under thick ice layers."
                    ),
                    source_id="nature",
                    source_name="Nature",
                    category="Astronomía",
                    final_score=0.8,
                    collected_date=datetime.now(timezone.utc),
                    processing_status="pending",
                ),
                Article(
                    title="Fusion ignition milestone repeated at facility",
                    url="https://example.com/fusion",
                    summary="Laser implosion exceeded breakeven again.",
                    source_id="nature",
                    source_name="Nature",
                    category="Física",
                    final_score=0.7,
                    collected_date=datetime.now(timezone.utc),
                    processing_status="pending",
                ),
            ]
        )
        session.commit()

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        body = api_client.get(
            "/v1/admin/articles",
            params={"status": "pending", "page_size": 50},
            headers=_admin_headers(),
        ).json()

    rows = {row["title"]: row for row in body["data"]}
    mars_1 = rows[title_a]
    mars_2 = rows["Liquid water lake detected under Mars south polar ice"]
    fusion = rows["Fusion ignition milestone repeated at facility"]
    assert mars_1["similar_group_id"] is not None
    assert mars_1["similar_group_id"] == mars_2["similar_group_id"]
    assert mars_1["similar_group_size"] == 2
    assert fusion["similar_group_id"] is None


# ---------------------------------------------------------------------------
# Dashboard health evidence (plan 060 Phase 5c)
# ---------------------------------------------------------------------------


def test_admin_dashboard_health_requires_auth(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/dashboard/health")
    assert response.status_code == 401


def test_admin_dashboard_health_empty_db_is_unknown_never_pass(
    api_client: TestClient,
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/dashboard/health", headers=_admin_headers()
        )

    assert response.status_code == 200
    body = response.json()
    assert body["generated_at"]
    assert body["publication"]["status"] == "unknown"
    assert body["publication"]["evidence"] == "none"
    assert body["callbacks"]["status"] == "unknown"
    assert body["callbacks"]["evidence"] == "none"
    assert body["validation"]["status"] == "unknown"
    assert body["validation"]["evidence"] == "none"
    assert body["publication"]["counts"] == {
        "PUBLISHING": 0,
        "PR_CREATED": 0,
        "REJECTED": 0,
        "COMPLETED": 0,
    }


def test_admin_dashboard_health_reports_real_records(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    now = datetime.now(timezone.utc)
    with db_manager.get_session() as session:
        article = Article(
            title="Dashboard evidence article",
            url="https://example.com/dashboard-evidence",
            source_id="nature",
            source_name="Nature",
            category="science",
            processing_status="publishing",
        )
        session.add(article)
        session.flush()
        article_id = int(article.id)
    db_manager.lifecycle.record_publication_attempt(
        article_id,
        refinery_id="dash-refinery-1",
        state="PR_CREATED",
        started_at=now - timedelta(hours=3),
    )
    view, _ = db_manager.webhook_receipts.record_receipt(
        delivery_key="derived:dashboard-1",
        event_type="publish_complete",
        payload={"event": "publish_complete", "publication_ids": ["dash-refinery-1"]},
    )
    db_manager.webhook_receipts.mark_processing(view.delivery_key)
    db_manager.webhook_receipts.mark_failed(view.delivery_key, "boom")

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/dashboard/health", headers=_admin_headers()
        )

    assert response.status_code == 200
    body = response.json()
    assert body["publication"]["status"] == "warning"
    assert body["publication"]["oldest_pending_age_seconds"] >= 3600
    assert body["callbacks"]["status"] == "fail"
    assert body["callbacks"]["counts"]["failed"] == 1
    assert body["validation"]["status"] == "unknown"


# ---------------------------------------------------------------------------
# Webhook receipts inbox (ADR-0011): hosted deliveries pulled by the local
# system of record. All statuses are returned because the sender's
# processing outcome says nothing about the consumer's database.
# ---------------------------------------------------------------------------


def test_admin_webhook_receipts_lists_every_status_in_id_order(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    first, _ = db_manager.webhook_receipts.record_receipt(
        delivery_key="derived:inbox-1",
        event_type="publish_complete",
        payload={"event": "publish_complete", "publication_ids": ["42"]},
    )
    db_manager.webhook_receipts.mark_processing(first.delivery_key)
    db_manager.webhook_receipts.mark_processed(first.delivery_key, {"action": "noop"})
    second, _ = db_manager.webhook_receipts.record_receipt(
        delivery_key="derived:inbox-2",
        event_type="validation_result",
        payload={"event": "validation_result", "publication_ids": []},
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/webhook/receipts", headers=_admin_headers()
        )

    assert response.status_code == 200
    body = response.json()
    assert [r["id"] for r in body["receipts"]] == [first.id, second.id]
    assert [r["status"] for r in body["receipts"]] == ["processed", "received"]
    assert body["receipts"][0]["payload"]["publication_ids"] == ["42"]
    assert body["meta"] == {"count": 2, "latest_id": second.id}


def test_admin_webhook_receipts_after_id_cursor_and_limit(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    one, _ = db_manager.webhook_receipts.record_receipt(
        delivery_key="derived:cursor-1",
        event_type="publish_complete",
        payload={"event": "publish_complete", "publication_ids": ["1"]},
    )
    two, _ = db_manager.webhook_receipts.record_receipt(
        delivery_key="derived:cursor-2",
        event_type="publish_complete",
        payload={"event": "publish_complete", "publication_ids": ["2"]},
    )
    three, _ = db_manager.webhook_receipts.record_receipt(
        delivery_key="derived:cursor-3",
        event_type="publish_complete",
        payload={"event": "publish_complete", "publication_ids": ["3"]},
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        paged = api_client.get(
            f"/v1/admin/webhook/receipts?after_id={one.id}&limit=1",
            headers=_admin_headers(),
        )
        exhausted = api_client.get(
            f"/v1/admin/webhook/receipts?after_id={three.id}",
            headers=_admin_headers(),
        )

    assert paged.status_code == 200
    paged_body = paged.json()
    assert [r["id"] for r in paged_body["receipts"]] == [two.id]
    assert paged_body["meta"]["latest_id"] == two.id
    # A short page is the puller's stop signal.
    assert exhausted.status_code == 200
    assert exhausted.json()["receipts"] == []
    assert exhausted.json()["meta"]["latest_id"] is None


def test_admin_webhook_receipts_rejects_out_of_range_limit(
    api_client: TestClient,
) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        assert (
            api_client.get(
                "/v1/admin/webhook/receipts?limit=0", headers=_admin_headers()
            ).status_code
            == 422
        )
        assert (
            api_client.get(
                "/v1/admin/webhook/receipts?limit=1001", headers=_admin_headers()
            ).status_code
            == 422
        )


def test_admin_webhook_receipts_requires_auth(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        assert api_client.get("/v1/admin/webhook/receipts").status_code == 401
        assert (
            api_client.get(
                "/v1/admin/webhook/receipts", headers=_admin_headers("wrong-token")
            ).status_code
            == 403
        )


# ---------------------------------------------------------------------------
# Reader-report admin triage/decisions (plan 187)
# ---------------------------------------------------------------------------


def _seed_reader_report(
    db_manager: DatabaseManager,
    *,
    key: str = "idem-187",
    status: str = "new",
    created_at: datetime | None = None,
    contact_email: str | None = None,
    contact_purged_at: datetime | None = None,
) -> int:
    from news_collector.storage.models import ReaderReport, ReaderReportContact

    with db_manager.SessionLocal() as session:
        fields = {
            "idempotency_key": key,
            "problem_type": "content_factual",
            "status": status,
        }
        if created_at is not None:
            fields["created_at"] = created_at
        report = ReaderReport(**fields)
        if contact_email is not None:
            report.contact = ReaderReportContact(email=contact_email)
        if contact_purged_at is not None:
            report.contact_purged_at = contact_purged_at
        session.add(report)
        session.commit()
        return int(report.id)


def test_reader_report_routes_require_auth(api_client: TestClient) -> None:
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        assert api_client.get("/v1/admin/reader-reports").status_code == 401
        assert (
            api_client.get(
                "/v1/admin/reader-reports", headers=_admin_headers("wrong-token")
            ).status_code
            == 403
        )
        assert api_client.get("/v1/admin/reader-reports/1").status_code == 401
        assert (
            api_client.post("/v1/admin/reader-reports/1/decisions", json={}).status_code
            == 401
        )


def test_reader_report_list_has_no_email_anywhere(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    report_id = _seed_reader_report(
        db_manager,
        created_at=datetime.now(timezone.utc),
        contact_email="reader@example.com",
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get("/v1/admin/reader-reports", headers=_admin_headers())

    assert response.status_code == 200
    envelope = response.json()
    assert envelope["filters"] == {
        "status": "all",
        "resolution": "all",
        "problem_type": "all",
    }
    (item,) = envelope["data"]
    assert item["id"] == report_id
    assert item["status"] == "new"
    assert item["decision_count"] == 0
    # Plan 185 privacy law: the list carries the email NOWHERE.
    assert "reporter_email" not in response.text


def test_reader_report_detail_email_follows_purge_stamps(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    now = datetime.now(timezone.utc)
    live = _seed_reader_report(
        db_manager,
        key="idem-live",
        contact_email="live@example.com",
    )
    purged = _seed_reader_report(
        db_manager,
        key="idem-purged",
        contact_email="purged@example.com",
        contact_purged_at=now,
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        live_body = api_client.get(
            f"/v1/admin/reader-reports/{live}", headers=_admin_headers()
        ).json()
        purged_body = api_client.get(
            f"/v1/admin/reader-reports/{purged}", headers=_admin_headers()
        ).json()
        missing = api_client.get(
            "/v1/admin/reader-reports/424242", headers=_admin_headers()
        )

    assert live_body["reporter_email"] == "live@example.com"
    assert live_body["decisions"] == []
    # Post-purge (even with the contact row still present): the email never
    # leaves the backend.
    assert purged_body.get("reporter_email") is None
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Reader report not found"


def test_reader_report_list_rejects_bad_filter_and_bad_cursor(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    _seed_reader_report(db_manager)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        bad_filter = api_client.get(
            "/v1/admin/reader-reports",
            params={"status": "bogus"},
            headers=_admin_headers(),
        )
        bad_cursor = api_client.get(
            "/v1/admin/reader-reports",
            params={"cursor": "not!base64!"},
            headers=_admin_headers(),
        )

    assert bad_filter.status_code == 422
    assert "Valid:" in bad_filter.json()["detail"]
    assert bad_cursor.status_code == 400
    assert bad_cursor.json()["detail"] == "Invalid cursor"


def test_reader_report_list_cursor_pagination_moves_pages(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    _seed_reader_report(
        db_manager, created_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    newest = _seed_reader_report(
        db_manager, key="idem-2", created_at=datetime.now(timezone.utc)
    )

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.get(
            "/v1/admin/reader-reports",
            params={"page_size": 1},
            headers=_admin_headers(),
        )
        pagination = first.json()["pagination"]
        second = api_client.get(
            "/v1/admin/reader-reports",
            params={"page_size": 1, "cursor": pagination["next_cursor"]},
            headers=_admin_headers(),
        )

    assert pagination["has_more"] is True
    assert [item["id"] for item in first.json()["data"]] == [newest]
    assert second.status_code == 200
    assert [item["id"] for item in second.json()["data"]] == [newest - 1]


def test_reader_report_decision_replay_is_idempotent_on_the_wire(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    from sqlalchemy import func, select

    from news_collector.storage.models import ReaderReportDecision

    report_id = _seed_reader_report(db_manager)
    payload = {"actor": "alaria", "notes": "la dosis está mal", "decision": "no_action"}

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        first = api_client.post(
            f"/v1/admin/reader-reports/{report_id}/decisions",
            json=payload,
            headers=_admin_headers(),
        )
        second = api_client.post(
            f"/v1/admin/reader-reports/{report_id}/decisions",
            json=payload,
            headers=_admin_headers(),
        )
        detail = api_client.get(
            f"/v1/admin/reader-reports/{report_id}", headers=_admin_headers()
        ).json()

    assert first.status_code == 200
    assert first.headers["X-Reader-Report-Decision"] == "applied"
    assert second.status_code == 200
    assert second.headers["X-Reader-Report-Decision"] == "replayed"
    assert second.json()["replayed"] is True
    assert second.json()["inserted_decision_id"] is None
    assert second.json()["replayed_decision_id"] == first.json()["inserted_decision_id"]
    with db_manager.SessionLocal() as session:
        total = session.execute(
            select(func.count()).select_from(ReaderReportDecision)
        ).scalar_one()
        assert int(total) == 1
    assert detail["status"] == "no_action"
    assert detail["decision_count"] == 1


def test_reader_report_decision_404_and_409_and_422(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    report_id = _seed_reader_report(db_manager)
    triaged = _seed_reader_report(db_manager, key="idem-triaged", status="triaged")
    payload = {"actor": "alaria", "notes": "la dosis está mal", "decision": "no_action"}

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        missing = api_client.post(
            "/v1/admin/reader-reports/424242/decisions",
            json=payload,
            headers=_admin_headers(),
        )
        held = api_client.post(
            f"/v1/admin/reader-reports/{triaged}/decisions",
            json={"actor": "alaria", "notes": "n", "kind": "triage"},
            headers=_admin_headers(),
        )
        misshapen = api_client.post(
            f"/v1/admin/reader-reports/{report_id}/decisions",
            json={"actor": "alaria", "notes": "n"},
            headers=_admin_headers(),
        )
        # Pydantic contract layer refuses a whitespace-only note outright.
        blank_notes = api_client.post(
            f"/v1/admin/reader-reports/{report_id}/decisions",
            json={"actor": "alaria", "notes": "   ", "decision": "no_action"},
            headers=_admin_headers(),
        )

    assert missing.status_code == 404
    assert held.status_code == 409
    assert "triage_only_from_new" in held.json()["detail"]
    assert misshapen.status_code == 422
    assert "decision_missing" in misshapen.json()["detail"]
    assert blank_notes.status_code == 422


def test_reader_report_decision_triage_sets_status_without_rows(
    api_client: TestClient, db_manager: DatabaseManager
) -> None:
    from sqlalchemy import func, select

    from news_collector.storage.models import ReaderReportDecision

    report_id = _seed_reader_report(db_manager)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            f"/v1/admin/reader-reports/{report_id}/decisions",
            json={
                "kind": "triage",
                "actor": "alaria",
                "notes": "bumped to the newsroom queue",
            },
            headers=_admin_headers(),
        )
        detail = api_client.get(
            f"/v1/admin/reader-reports/{report_id}", headers=_admin_headers()
        ).json()

    assert response.status_code == 200
    assert response.headers["X-Reader-Report-Decision"] == "triaged"
    body = response.json()
    assert body["action"] == "triage"
    assert body["inserted_decision_id"] is None
    with db_manager.SessionLocal() as session:
        total = session.execute(
            select(func.count()).select_from(ReaderReportDecision)
        ).scalar_one()
        assert int(total) == 0
    assert detail["status"] == "triaged"


@pytest.mark.parametrize(
    ("workflow_status", "api_status"),
    [("waiting_for_image", "waiting_for_image"), ("existing", "succeeded")],
)
def test_admin_publish_reuses_waiting_or_completed_request(
    api_client: TestClient, monkeypatch, workflow_status: str, api_status: str
) -> None:
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunWorkflow,
    )

    monkeypatch.setattr(
        PublicationRunWorkflow,
        "start",
        lambda self, **kwargs: SimpleNamespace(
            status=workflow_status, run_id=99, detail="Existing request."
        ),
    )
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.post(
            "/v1/admin/publish", json={"article_id": 3822}, headers=_admin_headers()
        )
    assert response.status_code == 202
    assert response.json() == {
        "run_id": "99",
        "status": api_status,
        "detail": "Existing request.",
    }


def test_admin_publish_waiting_has_no_running_progress_or_eta(
    api_client: TestClient, monkeypatch
) -> None:
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunStatusResult,
        PublicationRunWorkflow,
    )

    summary = {
        "editorial_completed_count": 1,
        "waiting_for_image_count": 1,
        "image_reason": "missing_source_image",
        "image_brief_slug": "roots-3822",
    }
    monkeypatch.setattr(
        PublicationRunWorkflow,
        "get_status",
        lambda self, run_id: PublicationRunStatusResult(
            status="found",
            run_id=99,
            run_status="waiting_for_image",
            summary=summary,
            progress={"stages": ["editor_refinement"]},
            heartbeat_at=datetime.now(timezone.utc),
            typical_seconds=300,
        ),
    )
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/publish/status?run_id=99", headers=_admin_headers()
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "waiting_for_image"
    assert body["active"] is False
    assert body["finished_at"] is None
    assert body["progress"] is None
    assert body["heartbeat_at"] is None
    assert body["typical_seconds"] is None
    for key, value in summary.items():
        assert body[key] == value


def test_admin_publish_status_exposes_backend_phase_and_active_step(
    api_client: TestClient, monkeypatch
) -> None:
    from news_collector.contracts.admin import AdminRunProgressEvent
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunStatusResult,
        PublicationRunWorkflow,
    )

    now = datetime.now(timezone.utc)
    progress = {
        "phase_key": "editor",
        "phase_index": 1,
        "phase_count": 6,
        "step_key": "editor_refinement",  # gitleaks:allow (progress step identifier, not a credential)
        "step_status": "running",
        "stages": ["identity_resolved"],
        "item_index": 0,
        "item_count": 1,
        "updated_at": now.isoformat(),
    }
    monkeypatch.setattr(
        PublicationRunWorkflow,
        "get_status",
        lambda self, run_id: PublicationRunStatusResult(
            status="found",
            run_id=123,
            run_status="running",
            started_at=now,
            heartbeat_at=now,
            progress=progress,
            progress_events=[
                AdminRunProgressEvent(
                    recorded_at=now.isoformat(),
                    phase_key="editor",
                    phase_index=1,
                    phase_count=6,
                    step_key="editor_refinement",
                    step_status="running",
                )
            ],
        ),
    )
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/publish/status?run_id=123", headers=_admin_headers()
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["progress"]["phase_key"] == "editor"
    assert body["progress"]["phase_index"] == 1
    assert body["progress"]["step_key"] == "editor_refinement"
    assert body["progress"]["step_status"] == "running"
    assert body["progress"]["stages"] == ["identity_resolved"]
    assert body["heartbeat_at"] is not None
    assert body["progress_events"][0]["step_key"] == "editor_refinement"
    assert body["events_truncated"] is False


def test_admin_publish_terminal_status_has_no_active_progress(
    api_client: TestClient, monkeypatch
) -> None:
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunStatusResult,
        PublicationRunWorkflow,
    )

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        PublicationRunWorkflow,
        "get_status",
        lambda self, run_id: PublicationRunStatusResult(
            status="found",
            run_id=124,
            run_status="succeeded",
            started_at=now,
            finished_at=now,
            progress={
                "phase_key": "pr",
                "phase_index": 5,
                "phase_count": 6,
                "step_key": "pull_request_creation",  # gitleaks:allow (progress step identifier, not a credential)
                "step_status": "running",
            },
        ),
    )
    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        response = api_client.get(
            "/v1/admin/publish/status?run_id=124", headers=_admin_headers()
        )

    assert response.status_code == 200, response.text
    assert response.json()["active"] is False
    assert response.json()["progress"] is None


def test_admin_lifespan_starts_and_stops_publication_reconciler(
    db_manager: DatabaseManager, sources_yaml_path: Path, monkeypatch
) -> None:
    from news_collector.logic.workflows.publication_run_workflow import (
        PublicationRunWorkflow,
    )

    events = []
    monkeypatch.setattr(
        PublicationRunWorkflow,
        "start_reconciler",
        lambda self: events.append("start"),
        raising=False,
    )
    monkeypatch.setattr(
        PublicationRunWorkflow,
        "stop_reconciler",
        lambda self: events.append("stop"),
        raising=False,
    )
    with TestClient(create_app(db_manager, sources_yaml_path=sources_yaml_path)):
        assert events == ["start"]
    assert events == ["start", "stop"]


def test_publishable_view_hides_articles_without_a_primary_source(
    api_client: TestClient, db_manager: DatabaseManager, monkeypatch, tmp_path
) -> None:
    """Plan 241: a shortlist item whose source links no primary source is
    hidden from the publishable view (with a visible count), is never
    `publishable`, and can still be listed on request."""
    from news_collector.serving import api as serving_api

    screens = {
        601: {"status": "resolved", "first_party": False, "blocks": False},
        602: {"status": "none_found", "first_party": False, "blocks": True},
        603: {"status": "none_found", "first_party": True, "blocks": False},
        604: None,  # not screened yet: stays visible
    }
    with db_manager.get_session() as session:
        for aid, screen in screens.items():
            session.add(
                Article(
                    id=aid,
                    title=f"article {aid}",
                    url=f"https://example.com/{aid}",
                    source_id="nature",
                    source_name="Nature",
                    processing_status="completed",
                    final_score=0.9,
                    article_metadata=(
                        {"primary_source_screen": screen} if screen else None
                    ),
                )
            )
        session.commit()
    export = tmp_path / "latest_articles.json"
    export.write_text(
        json.dumps({"articles": [{"id": i, "score": 0.9} for i in screens]}), "utf-8"
    )
    monkeypatch.setattr(serving_api, "_EXPORT_ARTIFACT_PATH", export, raising=False)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        default = api_client.get(
            "/v1/admin/articles?status=publishable", headers=_admin_headers()
        ).json()
        everything = api_client.get(
            "/v1/admin/articles?status=publishable&include_unsourced=true",
            headers=_admin_headers(),
        ).json()

    rows = {r["id"]: r for r in default["data"]}
    assert set(rows) == {601, 603, 604}
    assert default["meta"]["hidden_without_primary_source"] == 1
    assert rows[603]["primary_source_status"] == "first_party"
    assert rows[604]["primary_source_status"] == "unchecked"
    assert all(r["publishable"] for r in rows.values())

    listed = {r["id"]: r for r in everything["data"]}
    assert set(listed) == set(screens)
    assert everything["meta"]["hidden_without_primary_source"] == 0
    assert listed[602]["publishable"] is False
    assert listed[602]["primary_source_status"] == "none_found"


def test_admin_articles_flag_studies_already_published(
    api_client: TestClient, db_manager: DatabaseManager, monkeypatch, tmp_path
) -> None:
    """Plan 252: a candidate whose DOI a published post already reports is
    not publishable; one whose title resembles a published source is flagged
    for a person but stays publishable."""
    from news_collector.logic.workflows import published_coverage
    from news_collector.serving import api as serving_api

    doi = "10.1126/science.adz5646"
    with db_manager.get_session() as session:
        session.add_all(
            [
                Article(
                    id=601,
                    title="A Rosetta Stone for Mars: Oldest-known Martian Meteorite",
                    url="https://example.com/601",
                    source_id="caltech_news",
                    source_name="Caltech",
                    processing_status="completed",
                    final_score=0.9,
                    doi=f'{doi}"',
                ),
                Article(
                    id=602,
                    title="Oldest known Mars rock is a Rosetta stone for the Red Planet",
                    url="https://example.com/602",
                    source_id="sciam",
                    source_name="SciAm",
                    processing_status="completed",
                    final_score=0.8,
                ),
                Article(
                    id=603,
                    title="Unrelated coral reef study",
                    url="https://example.com/603",
                    source_id="sciam",
                    source_name="SciAm",
                    processing_status="completed",
                    final_score=0.7,
                ),
            ]
        )
        session.commit()
    export = tmp_path / "latest_articles.json"
    export.write_text(
        json.dumps({"articles": [{"id": i, "score": 0.9} for i in (601, 602, 603)]}),
        "utf-8",
    )
    posts = tmp_path / "posts"
    posts.mkdir()
    (posts / "2026-10-29-un-trozo-de-marte.md").write_text(
        "---\nrefinery_id: '4773'\n"
        "source_url: https://scientificamerican.com/article/"
        "oldest-known-mars-rock-is-a-rosetta-stone-for-the-red-planets-watery-past/\n"
        "sources:\n"
        f"  - title: A Martian meteorite\n    doi: {doi}\n    role: primary\n"
        "---\n\nCuerpo.\n",
        "utf-8",
    )
    monkeypatch.setattr(serving_api, "_EXPORT_ARTIFACT_PATH", export, raising=False)
    published_coverage.sync_published_posts(db_manager, posts)

    with patch.dict(os.environ, {"ADMIN_API_KEY": "dev-admin-token"}):
        listing = api_client.get(
            "/v1/admin/articles?status=publishable", headers=_admin_headers()
        ).json()
        completed = {
            r["id"]: r
            for r in api_client.get(
                "/v1/admin/articles?status=completed", headers=_admin_headers()
            ).json()["data"]
        }
        detail = api_client.get(
            "/v1/admin/articles/601", headers=_admin_headers()
        ).json()
    rows = {r["id"]: r for r in listing["data"]}

    # The covered study never reaches the candidate list; the count says so.
    assert 601 not in rows
    assert listing["meta"]["hidden_already_covered"] == 1
    assert completed[601]["publishable"] is False
    assert completed[601]["covered_by"] == "2026-10-29-un-trozo-de-marte"
    assert completed[601]["covered_doi"] == doi
    assert detail["covered_by"] == "2026-10-29-un-trozo-de-marte"
    assert rows[602]["publishable"] is True
    assert rows[602]["possible_duplicate_of"] == "2026-10-29-un-trozo-de-marte"
    assert rows[603]["publishable"] is True
    assert rows[603]["possible_duplicate_of"] is None


def test_reprocess_preserves_active_pr_coverage(
    api_client, db_manager, tmp_path, monkeypatch
):
    from news_collector.logic.workflows.published_coverage import (
        find_doi_coverage,
        load_registry,
        register_in_flight,
        sync_published_posts,
    )

    monkeypatch.setenv("ADMIN_API_KEY", "test-reprocess")
    headers = _admin_headers("test-reprocess")
    metadata = {"publication": {"state": "OPEN"}, "audit": {"state": "passed"}}
    with db_manager.get_session() as session:
        article = (
            session.query(Article).filter_by(processing_status="completed").first()
        )
        article_id = article.id
        article.processing_status = "publishing"
        article.published_at = None
        article.article_metadata = metadata
        article.error_message = "retain"
    pr = tmp_path / "proposed.md"
    doi = "10.1126/science.adz5646"
    pr.write_text(
        f"---\nrefinery_id: '{article_id}'\nsources:\n  - role: primary\n    doi: {doi}\n---\n",
        encoding="utf-8",
    )
    register_in_flight(db_manager, pr)
    main = tmp_path / "main"
    main.mkdir()
    (main / "other.md").write_text("---\ntitle: Other\n---\n", encoding="utf-8")
    url = f"/v1/admin/articles/{article_id}/reprocess"
    assert api_client.post(url).status_code == 401
    for _ in range(2):
        assert api_client.post(url, headers=headers).status_code == 409
        with db_manager.get_session() as session:
            saved = session.get(Article, article_id)
            assert saved.processing_status == "publishing"
            assert saved.article_metadata == metadata
            assert saved.error_message == "retain"
        assert (
            find_doi_coverage({doi}, load_registry(db_manager)).covered_by == "proposed"
        )
        sync_published_posts(db_manager, main)
    assert find_doi_coverage({doi}, load_registry(db_manager)).covered_by == "proposed"


def test_reprocess_cannot_overwrite_concurrent_publication(
    api_client, db_manager, monkeypatch
):
    from sqlalchemy import event

    monkeypatch.setenv("ADMIN_API_KEY", "test-reprocess")
    with db_manager.get_session() as session:
        article_id = (
            session.query(Article).filter_by(processing_status="completed").first().id
        )
    metadata = {"publication": {"state": "OPEN"}}
    published = False

    def publish_before_reset(conn, cursor, statement, parameters, context, executemany):
        nonlocal published
        if not published and statement.lstrip().upper().startswith("UPDATE"):
            published = True
            with db_manager.get_session() as other:
                article = other.get(Article, article_id)
                article.processing_status = "publishing"
                article.article_metadata = metadata

    event.listen(db_manager.engine, "before_cursor_execute", publish_before_reset)
    try:
        response = api_client.post(
            f"/v1/admin/articles/{article_id}/reprocess",
            headers=_admin_headers("test-reprocess"),
        )
    finally:
        event.remove(db_manager.engine, "before_cursor_execute", publish_before_reset)
    assert published
    assert response.status_code == 409
    with db_manager.get_session() as session:
        saved = session.get(Article, article_id)
        assert saved.processing_status == "publishing"
        assert saved.article_metadata == metadata
