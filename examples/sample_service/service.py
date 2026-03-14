from __future__ import annotations


def handle_event(payload: dict) -> str:
    """
    Very small example service function with an intentional bug.

    The function is supposed to return a stable identifier string for the
    incoming event, but currently references an undefined variable, which will
    raise a NameError at runtime.
    """

    event_type = payload.get("type", "unknown")
    # Intentional bug: `event_id` is never defined.
    return f"{event_type}:{event_id}"

