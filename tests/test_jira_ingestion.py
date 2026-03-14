from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.integrations.jira_adapter import jira_issue_to_incident
from bugzero_agent.integrations.jira_client import JiraClient, JiraClientError


class _FakeResponse:
    def __init__(self, payload: Dict[str, Any]) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    # Context manager protocol
    def __enter__(self) -> "_FakeResponse":  # pragma: no cover - trivial
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - trivial
        return None


def test_jira_client_from_env_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUGZERO_JIRA_BASE_URL", "https://example.atlassian.net/")
    monkeypatch.setenv("BUGZERO_JIRA_EMAIL", "user@example.com")
    monkeypatch.setenv("BUGZERO_JIRA_API_TOKEN", "token123")

    client = JiraClient.from_env()

    assert client.base_url == "https://example.atlassian.net/"
    assert client.email == "user@example.com"
    assert client.api_token == "token123"


def test_jira_client_from_env_missing_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BUGZERO_JIRA_BASE_URL", raising=False)
    monkeypatch.delenv("BUGZERO_JIRA_EMAIL", raising=False)
    monkeypatch.delenv("BUGZERO_JIRA_API_TOKEN", raising=False)

    with pytest.raises(JiraClientError) as excinfo:
        JiraClient.from_env()

    msg = str(excinfo.value)
    assert "BUGZERO_JIRA_BASE_URL" in msg
    assert "BUGZERO_JIRA_EMAIL" in msg
    assert "BUGZERO_JIRA_API_TOKEN" in msg


def test_jira_client_fetch_issue_uses_expected_url_and_parses_json(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def fake_urlopen(request, timeout=30):  # type: ignore[override]
        captured["url"] = getattr(request, "full_url", None)
        captured["headers"] = dict(getattr(request, "headers", {}))
        payload = {
            "id": "10001",
            "key": "PROJ-123",
            "fields": {
                "summary": "Service foo-api crashes in prod",
                "description": "Traceback (most recent call last): ...",
            },
        }
        return _FakeResponse(payload)

    monkeypatch.setenv("BUGZERO_JIRA_BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("BUGZERO_JIRA_EMAIL", "user@example.com")
    monkeypatch.setenv("BUGZERO_JIRA_API_TOKEN", "token123")

    client = JiraClient.from_env()

    import bugzero_agent.integrations.jira_client as jira_client_module

    monkeypatch.setattr(jira_client_module, "urlopen", fake_urlopen)

    issue = client.fetch_issue("PROJ-123")

    assert captured["url"].endswith("/rest/api/2/issue/PROJ-123")
    auth_header = captured["headers"].get("Authorization") or captured["headers"].get("authorization")
    assert auth_header is not None
    assert auth_header.startswith("Basic ")

    assert issue["key"] == "PROJ-123"
    assert issue["fields"]["summary"]


def test_jira_adapter_maps_issue_into_incident_payload() -> None:
    issue = {
        "id": "10001",
        "key": "PROJ-123",
        "fields": {
            "summary": "Service foo-api crashes in prod",
            "description": "Traceback (most recent call last): ...",
            "environment": "production",
            "components": [{"name": "foo-api"}],
            "labels": ["incident", "sev-1"],
        },
    }

    payload = jira_issue_to_incident(issue)

    assert isinstance(payload, IncidentPayload)
    assert payload.source == "jira"
    assert payload.raw["id"] == "10001"
    assert payload.raw["key"] == "PROJ-123"
    assert payload.raw["summary"].startswith("Service foo-api")
    assert payload.raw["environment"] == "production"
    assert payload.raw["service_name"] == "foo-api"
    assert payload.raw["labels"] == ["incident", "sev-1"]
    assert payload.environment == "production"
    assert payload.affected_service == "foo-api"

