from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Any, Dict
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class JiraClientError(RuntimeError):
    """Raised when the Jira client cannot fulfill a request."""


@dataclass
class JiraClient:
    """
    Minimal Jira REST API v2 client for fetching issues.

    Authentication is done via basic auth using an email address and an API
    token (for Jira Cloud) or password (for on‑prem instances). Callers are
    expected to pass in already‑validated credentials, typically read from
    environment variables.
    """

    base_url: str
    email: str
    api_token: str

    @classmethod
    def from_env(cls) -> "JiraClient":
        """
        Construct a JiraClient from standard BugZero env vars.

        Expected variables:
        - BUGZERO_JIRA_BASE_URL
        - BUGZERO_JIRA_EMAIL
        - BUGZERO_JIRA_API_TOKEN
        """
        base_url = os.getenv("BUGZERO_JIRA_BASE_URL") or ""
        email = os.getenv("BUGZERO_JIRA_EMAIL") or ""
        api_token = os.getenv("BUGZERO_JIRA_API_TOKEN") or ""

        missing = []
        if not base_url:
            missing.append("BUGZERO_JIRA_BASE_URL")
        if not email:
            missing.append("BUGZERO_JIRA_EMAIL")
        if not api_token:
            missing.append("BUGZERO_JIRA_API_TOKEN")

        if missing:
            joined = ", ".join(missing)
            raise JiraClientError(
                f"Missing Jira configuration: {joined}. "
                "Set these environment variables to enable Jira ingestion."
            )

        return cls(base_url=base_url, email=email, api_token=api_token)

    def _build_auth_header(self) -> str:
        token = f"{self.email}:{self.api_token}".encode("utf-8")
        encoded = base64.b64encode(token).decode("ascii")
        return f"Basic {encoded}"

    def fetch_issue(self, issue_key: str) -> Dict[str, Any]:
        """
        Fetch a Jira issue by key using the REST API v2.

        Returns the parsed JSON response as a dict. Raises JiraClientError on
        HTTP or network failures.
        """
        # Normalize base URL once here to avoid subtle "//" issues.
        base = self.base_url.rstrip("/") + "/"
        url = urljoin(base, f"rest/api/2/issue/{issue_key}")

        headers = {
            "Authorization": self._build_auth_header(),
            "Accept": "application/json",
        }

        request = Request(url, headers=headers, method="GET")

        try:
            with urlopen(request, timeout=30) as resp:  # type: ignore[call-arg]
                raw = resp.read()
        except HTTPError as exc:  # pragma: no cover - exercised indirectly via JiraClientError
            raise JiraClientError(
                f"Jira API request failed with status {exc.code}: {exc.reason}"
            ) from exc
        except URLError as exc:  # pragma: no cover - exercised indirectly via JiraClientError
            raise JiraClientError(f"Failed to reach Jira at {url}: {exc.reason}") from exc

        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise JiraClientError(f"Jira API returned invalid JSON for issue {issue_key}") from exc

        if not isinstance(data, dict):
            raise JiraClientError(
                f"Unexpected Jira API response for issue {issue_key}: expected object, got {type(data)!r}"
            )

        return data


__all__ = ["JiraClient", "JiraClientError"]

