from __future__ import annotations


def handle_event(payload: dict) -> str:
    """
    Corrected version of the example service function.

    This version is used by integration tests as the "fixed" target when
    constructing synthetic diffs for the LLM-driven fix engine.
    """

    event_type = payload.get("type", "unknown")
    event_id = payload.get("id", "missing-id")
    return f"{event_type}:{event_id}"

