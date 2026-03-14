from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from bugzero_agent.incident_parser.models import IncidentPayload


def _get_first_component_name(fields: Mapping[str, Any]) -> Optional[str]:
    components = fields.get("components")
    if isinstance(components, list) and components:
        first = components[0]
        if isinstance(first, Mapping):
            name = first.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return None


def jira_issue_to_incident(issue: Mapping[str, Any]) -> IncidentPayload:
    """
    Convert a Jira issue JSON document into an IncidentPayload.

    The adapter focuses on a stable subset of fields that are commonly present
    across Jira instances:

    - id / key
    - fields.summary
    - fields.description
    - fields.environment (if configured)
    - fields.components[0].name (used as service_name when present)
    - fields.labels
    """
    issue_id = str(issue.get("id") or "").strip() or None
    key = str(issue.get("key") or "").strip() or None

    fields = issue.get("fields") or {}
    if not isinstance(fields, Mapping):
        fields = {}

    summary = fields.get("summary")
    description = fields.get("description")
    environment = fields.get("environment")
    labels = fields.get("labels")

    service_name = _get_first_component_name(fields)

    raw: Dict[str, Any] = {}
    if issue_id:
        raw["id"] = issue_id
    if key:
        raw["key"] = key
    if isinstance(summary, str) and summary.strip():
        raw["summary"] = summary
    if isinstance(description, str) and description.strip():
        raw["description"] = description
    if isinstance(environment, str) and environment.strip():
        raw["environment"] = environment
    if service_name:
        raw["service_name"] = service_name
    if isinstance(labels, list) and labels:
        raw["labels"] = labels

    # Keep the full fields payload under a namespaced key for future adapters.
    raw["jira_fields"] = dict(fields)

    return IncidentPayload(
        source="jira",
        raw=raw,
        environment=raw.get("environment"),
        affected_service=service_name,
    )


__all__ = ["jira_issue_to_incident"]

