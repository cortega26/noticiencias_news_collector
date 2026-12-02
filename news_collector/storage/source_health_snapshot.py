"""Atomic persistence for the latest collector source-health snapshot."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from news_collector.contracts.source_health import SourceHealthSnapshot


def write_source_health_snapshot(path: Path, snapshot: SourceHealthSnapshot) -> None:
    """Replace the current snapshot without exposing a partially written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(snapshot.model_dump_json(indent=2))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    except OSError:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
