from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class SlackClientError(RuntimeError):
    """Raised when the Slack client cannot fulfill a request."""


@dataclass
class SlackClient:
    """
    Minimal Slack Web API client for fetching a single message.

    This client focuses on read‑only access using a bot or user token. The
    preferred authentication method is a bot token provided via the
    BUGZERO_SLACK_BOT_TOKEN environment variable.
    """

    bot_token: str

    @classmethod
    def from_env(cls) -> "SlackClient":
        """
        Construct a SlackClient from standard BugZero env vars.

        Expected variables:
        - BUGZERO_SLACK_BOT_TOKEN
        """
        token = os.getenv("BUGZERO_SLACK_BOT_TOKEN") or ""

        if not token:
            raise SlackClientError(
                "Missing Slack configuration: BUGZERO_SLACK_BOT_TOKEN. "
                "Set this environment variable to enable Slack ingestion."
            )

        return cls(bot_token=token)

    def _build_auth_header(self) -> str:
        return f"Bearer {self.bot_token}"

    def fetch_message(self, channel: str, ts: str) -> Mapping[str, Any]:
        """
        Fetch a single Slack message by channel and timestamp.

        This uses the `conversations.history` Web API method with `latest` set
        to the target timestamp, `inclusive=true`, and `limit=1`. The first
        returned message is considered the target.

        Returns the parsed message object as a mapping. Raises SlackClientError
        on HTTP, network, or API‑level failures.
        """
        base_url = "https://slack.com/api/conversations.history"
        query = urlencode(
            {
                "channel": channel,
                "latest": ts,
                "inclusive": "true",
                "limit": "1",
            }
        )
        url = f"{base_url}?{query}"

        headers = {
            "Authorization": self._build_auth_header(),
            "Accept": "application/json",
        }

        request = Request(url, headers=headers, method="GET")

        try:
            with urlopen(request, timeout=30) as resp:  # type: ignore[call-arg]
                raw = resp.read()
        except HTTPError as exc:  # pragma: no cover - exercised indirectly via SlackClientError
            raise SlackClientError(
                f"Slack API request failed with status {exc.code}: {exc.reason}"
            ) from exc
        except URLError as exc:  # pragma: no cover - exercised indirectly via SlackClientError
            raise SlackClientError(f"Failed to reach Slack API at {url}: {exc.reason}") from exc

        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise SlackClientError("Slack API returned invalid JSON for conversations.history") from exc

        if not isinstance(data, dict):
            raise SlackClientError(
                f"Unexpected Slack API response type: expected object, got {type(data)!r}"
            )

        if not data.get("ok", False):
            error_code = data.get("error") or "unknown_error"
            raise SlackClientError(f"Slack API reported an error: {error_code}")

        messages = data.get("messages") or []
        if not isinstance(messages, list) or not messages:
            raise SlackClientError("Slack API returned no messages for the given channel/ts")

        message = messages[0]
        if not isinstance(message, Mapping):
            raise SlackClientError(
                f"Unexpected Slack message type: expected object, got {type(message)!r}"
            )

        return message


__all__ = ["SlackClient", "SlackClientError"]

