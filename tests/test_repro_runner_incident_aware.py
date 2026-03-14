from __future__ import annotations

from bugzero_agent.incident_parser.models import IncidentPayload, ParsedIncidentFields
from bugzero_agent.orchestrator.context import IncidentContext
from bugzero_agent.validation_runner.repro_runner import build_incident_aware_repro_command


def test_build_incident_aware_repro_command_prefers_url_when_present():
    ctx = IncidentContext(
        payload=IncidentPayload(source="test", raw={}),
        parsed_fields=ParsedIncidentFields(
            http_method="GET",
            http_method_confidence=0.9,
            http_url="http://localhost:9999/health",
            http_url_confidence=0.9,
            http_route=None,
            http_route_confidence=0.0,
            http_body=None,
            http_body_confidence=0.0,
        ),
    )

    cmd = build_incident_aware_repro_command(ctx)
    assert cmd is not None
    assert isinstance(cmd, (list, tuple))
    assert "http://localhost:9999/health" in cmd[-1]


def test_build_incident_aware_repro_command_uses_base_url_plus_route():
    ctx = IncidentContext(
        payload=IncidentPayload(source="test", raw={}),
        parsed_fields=ParsedIncidentFields(
            http_method="POST",
            http_method_confidence=0.9,
            http_route="/v1/items",
            http_route_confidence=0.9,
            http_url=None,
            http_url_confidence=0.0,
            http_body={"name": "demo"},
            http_body_confidence=0.9,
        ),
    )

    cmd = build_incident_aware_repro_command(ctx, base_url="http://example.test:8000")
    assert cmd is not None
    assert isinstance(cmd, (list, tuple))
    # The URL is embedded in the python -c snippet.
    assert "http://example.test:8000/v1/items" in cmd[-1]
    # Ensure the method and body made it into the snippet.
    assert "POST" in cmd[-1]
    assert '"name": "demo"' in cmd[-1] or "'name': 'demo'" in cmd[-1]

