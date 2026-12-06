"""Bounded persistence helpers for backend-reported workflow progress."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from news_collector.contracts.admin import AdminRunProgressEvent

MAX_PROGRESS_EVENTS = 250
_EVENT_STATE_FIELDS = (
    "phase_key",
    "phase_index",
    "phase_count",
    "step_key",
    "step_status",
    "stages",
    "item_index",
    "item_count",
)


def _same_as_last(events: list[Any], snapshot: dict[str, Any]) -> bool:
    previous = events[-1] if events else None
    if not isinstance(previous, dict):
        return False
    return {key: previous.get(key) for key in _EVENT_STATE_FIELDS} == snapshot


def append_progress_event(
    metadata: dict[str, Any], progress: dict[str, Any], *, recorded_at: str
) -> None:
    """Append a changed backend snapshot and cap its durable history."""
    snapshot = {key: progress.get(key) for key in _EVENT_STATE_FIELDS}
    if not isinstance(snapshot["stages"], list):
        snapshot["stages"] = []
    event = AdminRunProgressEvent.model_validate(
        {"recorded_at": recorded_at, **snapshot}
    )
    events = metadata.get("progress_events")
    if not isinstance(events, list):
        events = []
        metadata["progress_events"] = events
    if _same_as_last(events, snapshot):
        return

    events.append(event.model_dump(mode="json"))
    overflow = len(events) - MAX_PROGRESS_EVENTS
    if overflow > 0:
        del events[:overflow]
        metadata["progress_events_truncated"] = True


def read_progress_events(
    metadata: dict[str, Any],
) -> tuple[list[AdminRunProgressEvent], bool]:
    """Validate stored events at the API boundary, preserving legacy rows."""
    raw_events = metadata.get("progress_events")
    events: list[AdminRunProgressEvent] = []
    invalid_event = False
    if isinstance(raw_events, list):
        for item in raw_events:
            if not isinstance(item, dict):
                invalid_event = True
                continue
            try:
                events.append(AdminRunProgressEvent.model_validate(item))
            except ValidationError:
                invalid_event = True
    return events, bool(metadata.get("progress_events_truncated")) or invalid_event
