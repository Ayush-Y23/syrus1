from __future__ import annotations

import re
from typing import Any, Dict, Mapping, Optional

from bugzero_agent.incident_parser.models import IncidentPayload


_CODE_BLOCK_RE = re.compile(r"```(.*?)```", re.DOTALL)


def _extract_stack_traces_and_logs(text: str) -> Dict[str, Any]:
    """
    Heuristically extract stack traces and log snippets from a Slack message.

    - Triple‑backtick code blocks are treated as log/trace snippets.
    - If the message contains obvious exception markers, the full text is also
      added as a stack trace.
    """
    text = text or ""
    stack_traces = []
    log_snippets = []

    for block in _CODE_BLOCK_RE.findall(text):
        snippet = block.strip()
        if not snippet:
            continue
        log_snippets.append(snippet)
        if "Traceback (most recent call last):" in snippet or "Exception" in snippet:
            stack_traces.append(snippet)

    lowered = text.lower()
    if "traceback (most recent call last):" in lowered or "exception" in lowered:
        stack_traces.append(text.strip())

    return {
        "stack_traces": stack_traces,
        "log_snippets": log_snippets,
    }


def slack_message_to_incident(
    message: Mapping[str, Any],
    *,
    channel: Optional[str] = None,
) -> IncidentPayload:
    """
    Convert a Slack message object into an IncidentPayload.

    The adapter focuses on stable fields available from the Web API:

    - text
    - user
    - ts / thread_ts
    - channel (passed in separately from the conversations.history response)
    - files / attachments
    """
    raw: Dict[str, Any] = {}

    text = message.get("text")
    user = message.get("user")
    ts = message.get("ts")
    thread_ts = message.get("thread_ts")
    files = message.get("files")
    attachments = message.get("attachments")

    if isinstance(text, str) and text.strip():
        raw["text"] = text
    if isinstance(user, str) and user.strip():
        raw["user"] = user
    if isinstance(ts, str) and ts.strip():
        raw["ts"] = ts
    if isinstance(thread_ts, str) and thread_ts.strip():
        raw["thread_ts"] = thread_ts
    if channel:
        raw["channel"] = channel
    if isinstance(files, list) and files:
        raw["files"] = files
    if isinstance(attachments, list) and attachments:
        raw["attachments"] = attachments

    # Keep the full message payload under a namespaced key for future adapters.
    raw["slack_message"] = dict(message)

    stack_and_logs = _extract_stack_traces_and_logs(text or "") if isinstance(text, str) else {
        "stack_traces": [],
        "log_snippets": [],
    }

    return IncidentPayload(
        source="slack",
        raw=raw,
        reproduction_steps=text.strip() if isinstance(text, str) and text.strip() else None,
        stack_traces=stack_and_logs["stack_traces"],
        log_snippets=stack_and_logs["log_snippets"],
    )


__all__ = ["slack_message_to_incident"]

