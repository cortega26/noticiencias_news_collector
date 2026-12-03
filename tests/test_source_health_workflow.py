from pathlib import Path

import yaml


def test_daily_source_health_upload_uses_put() -> None:
    workflow_path = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "daily_collector.yml"
    )
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["collect-and-commit"]["steps"]
    upload = next(
        step
        for step in steps
        if step.get("name") == "Upload source-health snapshot when configured"
    )

    assert "--request PUT" in upload["run"]
