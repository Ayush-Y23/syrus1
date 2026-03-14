from __future__ import annotations

from examples.sample_service.service_fixed import handle_event


def example_service_behavior() -> None:
    """
    Example test-style function that documents the intended behaviour of the
    sample service without being collected by pytest at the project root.

    Integration tests copy this file into a temporary repository and rename it
    so that the contained checks become real pytest tests.
    """

    payload = {"type": "order_created", "id": "evt-123"}
    result = handle_event(payload)
    assert result == "order_created:evt-123"

