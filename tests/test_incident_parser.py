from bugzero_agent.incident_parser.models import IncidentCategory, IncidentPayload
from bugzero_agent.incident_parser.parser import IncidentParser


def make_payload(**overrides) -> IncidentPayload:
    base = {
        "source": "jira",
        "raw": {
            "summary": "Service foo-api crashes in prod",
            "description": "Traceback (most recent call last):\n  ValueError: invalid literal for int()",
            "environment": "production",
            "service_name": "foo-api",
        },
    }
    base.update(overrides)
    return IncidentPayload(**base)


def test_parser_extracts_core_fields_and_category():
    payload = make_payload()
    parser = IncidentParser()

    parsed = parser.parse(payload)

    assert parsed.error_type in {"ValueError", "RuntimeError", "Exception"}
    assert parsed.category in {
        IncidentCategory.RUNTIME_ERROR,
        IncidentCategory.CONFIG_ERROR,
        IncidentCategory.INFRASTRUCTURE,
        IncidentCategory.LOGIC_BUG,
    }
    assert parsed.environment == "prod"
    assert parsed.affected_service == "foo-api"
    assert parsed.error_type_confidence >= 0.5
    assert parsed.category_confidence > 0.0
    assert parsed.environment_confidence > 0.0


def test_requires_clarification_when_core_fields_missing():
    payload = IncidentPayload(
        source="slack",
        raw={"text": "Something is wrong"},
    )
    parser = IncidentParser()

    parsed = parser.parse(payload)

    assert parsed.requires_clarification is True


def test_parser_extracts_http_repro_fields_from_raw():
    payload = make_payload(
        raw={
            "summary": "POST /v1/items causes 500",
            "description": "Users report failures when creating items.",
            "http_method": "post",
            "http_route": "/v1/items",
            "http_body": {"name": "demo"},
        }
    )
    parser = IncidentParser()

    parsed = parser.parse(payload)

    assert parsed.http_method == "POST"
    assert parsed.http_route == "/v1/items"
    assert parsed.http_url is None
    assert parsed.http_body == {"name": "demo"}
    assert parsed.http_method_confidence > 0.0
    assert parsed.http_route_confidence > 0.0

