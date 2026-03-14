from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class IncidentCategory(str, Enum):
    """Coarse incident categories used across the pipeline."""

    RUNTIME_ERROR = "runtime_error"
    LOGIC_BUG = "logic_bug"
    CONFIG_ERROR = "config_error"
    INFRASTRUCTURE = "infrastructure_error"
    DEPLOYMENT = "deployment_issue"
    UNKNOWN = "unknown"


class IncidentPayload(BaseModel):
    """Normalized representation of a raw incident coming from Jira/Slack/JSON, etc.

    This captures both the original payload as‑received and any immediately obvious
    top‑level fields. The incident parser will further normalize this into
    ParsedIncidentFields.
    """

    source: str = Field(..., description="Origin of the incident payload, e.g. jira, slack, cli.")
    raw: Dict[str, Any] = Field(
        default_factory=dict,
        description="Original incident payload as received from the upstream system.",
    )

    error_type: Optional[str] = Field(
        default=None, description="High‑level error type or exception name if known."
    )
    category: Optional[IncidentCategory] = Field(
        default=None,
        description="Initial coarse incident category, if the source system already provided one.",
    )
    affected_service: Optional[str] = Field(
        default=None, description="Name of the affected service or application."
    )
    environment: Optional[str] = Field(
        default=None, description="Environment in which the incident occurred (prod, staging, etc.)."
    )
    stack_traces: List[str] = Field(
        default_factory=list, description="One or more raw stack trace strings."
    )
    log_snippets: List[str] = Field(
        default_factory=list, description="Relevant log lines or snippets."
    )
    recent_deploy_refs: List[str] = Field(
        default_factory=list,
        description="Identifiers for recent deploys/releases that may be related.",
    )
    reproduction_steps: Optional[str] = Field(
        default=None,
        description="Free‑form text describing how to reproduce the issue, if available.",
    )

    http_method: Optional[str] = Field(
        default=None,
        description="Optional HTTP method (GET/POST/PUT/PATCH/DELETE) for incident-aware repro.",
    )
    http_route: Optional[str] = Field(
        default=None,
        description="Optional HTTP route/path (e.g. /v1/items/123) for incident-aware repro.",
    )
    http_url: Optional[str] = Field(
        default=None,
        description="Optional full URL (including scheme/host) for incident-aware repro.",
    )
    http_body: Any = Field(
        default=None,
        description="Optional example HTTP request payload/body for incident-aware repro.",
    )


class ParsedIncidentFields(BaseModel):
    """Structured fields extracted from a raw IncidentPayload by the parser.

    Includes per‑field confidence scores and a flag indicating whether follow‑up
    clarification from a human is recommended.
    """

    error_type: Optional[str] = Field(
        default=None, description="Canonical error/exception type derived from the payload."
    )
    error_type_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that the extracted error_type is correct.",
    )

    category: IncidentCategory = Field(
        default=IncidentCategory.UNKNOWN,
        description="Derived incident category based on text, traces, and heuristics.",
    )
    category_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that the chosen incident category is correct.",
    )

    affected_service: Optional[str] = Field(
        default=None,
        description="Best‑effort name of the affected service or application.",
    )
    affected_service_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that the affected_service value is correct.",
    )

    environment: Optional[str] = Field(
        default=None,
        description="Best‑effort normalized environment (prod, staging, dev, etc.).",
    )
    environment_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that the environment value is correct.",
    )

    stack_traces: List[str] = Field(
        default_factory=list,
        description="Normalized stack traces extracted from the payload.",
    )
    log_snippets: List[str] = Field(
        default_factory=list,
        description="Curated log snippets that appear relevant to the incident.",
    )

    recent_deploy_refs: List[str] = Field(
        default_factory=list,
        description="Identifiers for recent deploys/releases that appear related.",
    )

    reproduction_steps: Optional[str] = Field(
        default=None,
        description="Consolidated reproduction steps inferred or copied from the payload.",
    )
    reproduction_steps_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that the reproduction_steps are sufficient/accurate.",
    )

    http_method: Optional[str] = Field(
        default=None,
        description="HTTP method (GET/POST/PUT/PATCH/DELETE) when available for auto-repro.",
    )
    http_method_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that http_method is correct.",
    )
    http_route: Optional[str] = Field(
        default=None,
        description="HTTP route/path when available for auto-repro.",
    )
    http_route_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that http_route is correct.",
    )
    http_url: Optional[str] = Field(
        default=None,
        description="Full HTTP URL when available for auto-repro.",
    )
    http_url_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that http_url is correct.",
    )
    http_body: Any = Field(
        default=None,
        description="Example HTTP request body/payload when available for auto-repro.",
    )
    http_body_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence that http_body is correct.",
    )

    additional_metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Bag of extra normalized fields that may be useful to downstream modules.",
    )

    requires_clarification: bool = Field(
        default=False,
        description="True when key fields are missing/low‑confidence and human follow‑up is recommended.",
    )

