import json
from datetime import datetime, timezone

import pytest

from news_collector.contracts.source_health import SourceHealthSnapshot
from news_collector.storage.source_health_snapshot import write_source_health_snapshot


def test_write_source_health_snapshot_atomically_replaces_runtime_file(tmp_path):
    path = tmp_path / "exports" / "source_health.json"
    snapshot = SourceHealthSnapshot.model_validate(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": {
                "nature": {
                    "source_id": "nature",
                    "operational_state": "healthy_full_text",
                }
            },
        }
    )

    write_source_health_snapshot(path, snapshot)

    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["sources"]["nature"]["source_id"] == "nature"
    assert persisted["generated_at"].endswith(("Z", "+00:00"))
    assert list(path.parent.glob(".source_health.json.*.tmp")) == []


def test_replace_failure_preserves_snapshot_and_cleans_temporary_file(
    tmp_path, monkeypatch
):
    path = tmp_path / "exports" / "source_health.json"
    path.parent.mkdir(parents=True)
    path.write_text("previous snapshot", encoding="utf-8")
    snapshot = SourceHealthSnapshot.model_validate(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": {
                "nature": {
                    "source_id": "nature",
                    "operational_state": "healthy_full_text",
                }
            },
        }
    )

    def fail_replace(_source, _destination):
        raise OSError("replace failed")

    monkeypatch.setattr(
        "news_collector.storage.source_health_snapshot.os.replace", fail_replace
    )

    with pytest.raises(OSError, match="replace failed"):
        write_source_health_snapshot(path, snapshot)

    assert path.read_text(encoding="utf-8") == "previous snapshot"
    assert list(path.parent.glob(".source_health.json.*.tmp")) == []


def test_temp_file_creation_failure_does_not_leave_an_artifact(tmp_path, monkeypatch):
    path = tmp_path / "exports" / "source_health.json"
    snapshot = SourceHealthSnapshot.model_validate(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": {
                "nature": {
                    "source_id": "nature",
                    "operational_state": "healthy_full_text",
                }
            },
        }
    )

    def fail_temp_file(**_kwargs):
        raise OSError("temp creation failed")

    monkeypatch.setattr(
        "news_collector.storage.source_health_snapshot.tempfile.NamedTemporaryFile",
        fail_temp_file,
    )

    with pytest.raises(OSError, match="temp creation failed"):
        write_source_health_snapshot(path, snapshot)

    assert path.exists() is False
    assert list(path.parent.glob(".source_health.json.*.tmp")) == []
