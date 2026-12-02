"""Route-handler coverage for source-health snapshot ingestion and reads."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from news_collector.config.sources import SOURCES_YAML_PATH
from news_collector.contracts.source_health import SourceHealthSnapshot
from news_collector.serving.api import (
    SOURCE_HEALTH_MAX_BODY_BYTES,
    ValidationError,
    create_app,
    verify_admin_token,
    verify_source_health_ingest_token,
)
from news_collector.storage.database import DatabaseManager


@pytest.fixture()
def source_health_app(tmp_path: Path) -> Iterator[tuple[FastAPI, DatabaseManager]]:
    manager = DatabaseManager(
        {"type": "sqlite", "path": tmp_path / "source-health-api.db"}
    )
    sources_path = tmp_path / "sources.yaml"
    sources_path.write_text(
        SOURCES_YAML_PATH.read_text(encoding="utf-8"), encoding="utf-8"
    )
    app = create_app(database_manager=manager, sources_yaml_path=sources_path)
    try:
        yield app, manager
    finally:
        manager.close()


def _snapshot(generated_at: datetime) -> dict[str, object]:
    timestamp = generated_at.astimezone(timezone.utc).isoformat()
    return {
        "generated_at": timestamp,
        "sources": {
            "nature": {
                "source_id": "nature",
                "source_name": "Nature",
                "operational_state": "unknown",
                "failure_count": 2,
                "last_run": timestamp,
            }
        },
    }


def _route_handler(app: FastAPI, path: str, method: str) -> Callable[..., Any]:
    def find(routes: list[Any]) -> Callable[..., Any] | None:
        for route in routes:
            if getattr(route, "path", None) == path and method in getattr(
                route, "methods", set()
            ):
                return route.endpoint
            nested_router = getattr(route, "original_router", None)
            if nested_router is not None:
                endpoint = find(nested_router.routes)
                if endpoint is not None:
                    return endpoint
        return None

    endpoint = find(app.routes)
    if endpoint is None:
        raise LookupError(f"No {method} route registered for {path}")
    return endpoint


def test_upload_uses_scoped_auth_and_round_trips(
    source_health_app: tuple[FastAPI, DatabaseManager],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, manager = source_health_app
    health_path = tmp_path / "exports" / "source_health.json"
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )
    monkeypatch.setenv("SOURCE_HEALTH_INGEST_TOKEN", "health-ingest-token")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-token")

    with pytest.raises(HTTPException) as wrong_scope:
        verify_source_health_ingest_token("Bearer admin-token")
    assert wrong_scope.value.status_code == 403
    assert not health_path.exists()

    verify_source_health_ingest_token("Bearer health-ingest-token")
    snapshot = SourceHealthSnapshot.model_validate(
        _snapshot(datetime.now(timezone.utc))
    )
    stored = _route_handler(app, "/v1/admin/sources/health", "PUT")(snapshot)
    assert stored.status == "stored"
    assert stored.source_count == 1

    verify_admin_token("Bearer admin-token")
    response = _route_handler(app, "/v1/admin/sources/health", "GET")(
        manager=manager, _=None
    )
    assert response.status == "available"
    assert response.sources[0].source_id == "nature"
    assert response.sources[0].operational_state == "unknown"
    assert response.sources[0].failure_count == 2
    assert response.generated_at is not None

    persisted = json.loads(health_path.read_text(encoding="utf-8"))
    assert persisted["sources"]["nature"]["source_id"] == "nature"


def test_upload_fails_closed_when_ingest_token_is_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    health_path = tmp_path / "source_health.json"
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )
    monkeypatch.delenv("SOURCE_HEALTH_INGEST_TOKEN", raising=False)

    with pytest.raises(HTTPException) as error:
        verify_source_health_ingest_token("Bearer admin-token")

    assert error.value.status_code == 503
    assert not health_path.exists()


def test_upload_rejects_invalid_source_mapping_before_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    health_path = tmp_path / "source_health.json"
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )
    monkeypatch.setenv("SOURCE_HEALTH_INGEST_TOKEN", "health-ingest-token")
    snapshot_payload = _snapshot(datetime.now(timezone.utc))
    snapshot_payload["sources"]["nature"]["source_id"] = "esa"  # type: ignore[index]

    verify_source_health_ingest_token("Bearer health-ingest-token")
    with pytest.raises(ValidationError):
        SourceHealthSnapshot.model_validate(snapshot_payload)

    assert not health_path.exists()


@pytest.mark.asyncio
async def test_upload_rejects_oversized_body_before_json_parsing(
    source_health_app: tuple[FastAPI, DatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _ = source_health_app
    monkeypatch.setenv("SOURCE_HEALTH_INGEST_TOKEN", "health-ingest-token")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.put(
            "/v1/admin/sources/health",
            content=b"x" * (SOURCE_HEALTH_MAX_BODY_BYTES + 1),
            headers={
                "Authorization": "Bearer health-ingest-token",
                "Content-Type": "application/json",
            },
        )

    assert response.status_code == 413
    assert (
        "1 MiB" in response.json()["detail"] or "1048576" in response.json()["detail"]
    )


def test_get_distinguishes_missing_stale_legacy_and_invalid_snapshots(
    source_health_app: tuple[FastAPI, DatabaseManager],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, manager = source_health_app
    health_path = tmp_path / "source_health.json"
    monkeypatch.setattr(
        "news_collector.serving.api.ADMIN_SOURCE_HEALTH_PATH", str(health_path)
    )
    monkeypatch.setenv("ADMIN_API_KEY", "admin-token")
    verify_admin_token("Bearer admin-token")
    get_source_health = _route_handler(app, "/v1/admin/sources/health", "GET")

    missing = get_source_health(manager=manager, _=None)
    assert missing.status == "missing"
    assert missing.sources == []

    health_path.parent.mkdir(parents=True, exist_ok=True)
    health_path.write_text(
        json.dumps(_snapshot(datetime.now(timezone.utc) - timedelta(hours=97))),
        encoding="utf-8",
    )
    stale = get_source_health(manager=manager, _=None)
    assert stale.status == "stale"
    assert stale.sources[0].source_id == "nature"

    legacy = _snapshot(datetime.now(timezone.utc))["sources"]
    health_path.write_text(json.dumps(legacy), encoding="utf-8")
    available_legacy = get_source_health(manager=manager, _=None)
    assert available_legacy.status == "available"

    legacy_without_timestamp = json.loads(json.dumps(legacy))
    legacy_without_timestamp["nature"]["last_run"] = None
    health_path.write_text(json.dumps(legacy_without_timestamp), encoding="utf-8")
    stale_legacy = get_source_health(manager=manager, _=None)
    assert stale_legacy.status == "stale"

    future = datetime.now(timezone.utc) + timedelta(minutes=6)
    health_path.write_text(json.dumps(_snapshot(future)), encoding="utf-8")
    invalid_future = get_source_health(manager=manager, _=None)
    assert invalid_future.status == "invalid"

    health_path.write_text("{broken", encoding="utf-8")
    invalid = get_source_health(manager=manager, _=None)
    assert invalid.status == "invalid"
    assert invalid.sources == []
