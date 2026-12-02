import json
from datetime import datetime, timezone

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
