from __future__ import annotations

import json
from typing import Any, Dict

import pytest

from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.integrations.slack_adapter import slack_message_to_incident
from bugzero_agent.integrations.slack_client import SlackClient, SlackClientError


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


def test_slack_client_from_env_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUGZERO_SLACK_BOT_TOKEN", "xoxb-1234567890")

    client = SlackClient.from_env()

    assert client.bot_token == "xoxb-1234567890"


def test_slack_client_from_env_missing_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BUGZERO_SLACK_BOT_TOKEN", raising=False)

    with pytest.raises(SlackClientError) as excinfo:
        SlackClient.from_env()

    msg = str(excinfo.value)
    assert "BUGZERO_SLACK_BOT_TOKEN" in msg


def test_slack_client_fetch_message_uses_expected_url_and_parses_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: Dict[str, Any] = {}

    def fake_urlopen(request, timeout=30):  # type: ignore[override]
        captured["url"] = getattr(request, "full_url", None)
        captured["headers"] = dict(getattr(request, "headers", {}))
        payload = {
            "ok": True,
            "messages": [
                {
                    "type": "message",
                    "user": "U123",
                    "text": "Service foo-api is failing in prod\n```Traceback (most recent call last): ...```",
                    "ts": "1700000000.000000",
                    "thread_ts": "1700000000.000000",
                }
            ],
        }
        return _FakeResponse(payload)

    monkeypatch.setenv("BUGZERO_SLACK_BOT_TOKEN", "xoxb-1234567890")

    client = SlackClient.from_env()

    import bugzero_agent.integrations.slack_client as slack_client_module

    monkeypatch.setattr(slack_client_module, "urlopen", fake_urlopen)

    message = client.fetch_message("C12345678", "1700000000.000000")

    assert "conversations.history" in captured["url"]
    assert "channel=C12345678" in captured["url"]
    assert "latest=1700000000.000000" in captured["url"]
    auth_header = captured["headers"].get("Authorization") or captured["headers"].get("authorization")
    assert auth_header is not None
    assert auth_header.startswith("Bearer ")

    assert message["user"] == "U123"
    assert "foo-api" in message["text"]


def test_slack_adapter_maps_message_into_incident_payload() -> None:
    message = {
        "type": "message",
        "user": "U123",
        "text": "Service foo-api is failing in prod\n```Traceback (most recent call last): ...```",
        "ts": "1700000000.000000",
        "thread_ts": "1700000000.000000",
        "files": [{"id": "F123", "name": "error.log"}],
        "attachments": [{"fallback": "fallback text"}],
    }

    payload = slack_message_to_incident(message, channel="C12345678")

    assert isinstance(payload, IncidentPayload)
    assert payload.source == "slack"
    assert payload.raw["user"] == "U123"
    assert payload.raw["ts"] == "1700000000.000000"
    assert payload.raw["thread_ts"] == "1700000000.000000"
    assert payload.raw["channel"] == "C12345678"
    assert payload.raw["files"][0]["name"] == "error.log"
    assert payload.raw["attachments"][0]["fallback"] == "fallback text"
    assert "foo-api" in (payload.reproduction_steps or "")
    assert any("Traceback" in s for s in payload.stack_traces)
    assert payload.log_snippets

