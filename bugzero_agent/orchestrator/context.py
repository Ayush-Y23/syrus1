from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, Field

from bugzero_agent.incident_parser.models import IncidentPayload, ParsedIncidentFields


class DiagnosisRecord(BaseModel):
    """Represents a candidate root cause for an incident."""

    file_path: str = Field(..., description="Path to the suspected source file within the repo.")
    line_number: Optional[int] = Field(
        default=None, description="Primary line number associated with the diagnosis, if any."
    )
    category: str = Field(
        ..., description="Diagnosis category, e.g. missing_import, logic_bug, config_error."
    )
    severity: Optional[str] = Field(
        default=None,
        description="Coarse severity assessment for this diagnosis: low|medium|high.",
    )
    summary: str = Field(..., description="Human‑readable summary of the suspected root cause.")
    details: Optional[str] = Field(
        default=None,
        description="Long‑form explanation with any supporting reasoning or evidence.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Model/heuristic confidence that this diagnosis is correct.",
    )


class FixProposal(BaseModel):
    """Description of a proposed code change to resolve an incident."""

    description: str = Field(
        ..., description="High‑level description of the fix in natural language."
    )
    target_files: List[str] = Field(
        default_factory=list,
        description="List of files that the fix intends to modify.",
    )
    diff: Optional[str] = Field(
        default=None,
        description="Unified diff representation of the proposed changes, if available.",
    )
    risk_notes: Optional[str] = Field(
        default=None,
        description="Any explicit risk notes or caveats associated with this fix.",
    )


class TestRunResult(BaseModel):
    """Represents the outcome of a single test run invocation."""

    command: str = Field(..., description="Command used to run the tests, e.g. 'pytest'.")
    succeeded: bool = Field(..., description="Whether the test command completed successfully.")
    stdout: Optional[str] = Field(default=None, description="Captured standard output, if any.")
    stderr: Optional[str] = Field(default=None, description="Captured standard error, if any.")
    duration_seconds: Optional[float] = Field(
        default=None, description="Wall‑clock duration of the test command in seconds."
    )


class ValidationResults(BaseModel):
    """Aggregated validation information before and after applying a fix."""

    tests_before: Optional[TestRunResult] = Field(
        default=None,
        description="Result of running the relevant tests before the fix, if executed.",
    )
    tests_after: Optional[TestRunResult] = Field(
        default=None,
        description="Result of running the relevant tests after the fix.",
    )
    regressions_detected: bool = Field(
        default=False,
        description="True if any new failing tests or regressions were detected after the fix.",
    )
    reproduction_check_passed: Optional[bool] = Field(
        default=None,
        description="If a reproducer was run, indicates whether it passed after the fix.",
    )
    notes: Optional[str] = Field(
        default=None,
        description="Free‑form notes about validation scope, coverage, or limitations.",
    )


class ResolutionReport(BaseModel):
    """Top‑level resolution report summarizing the entire incident lifecycle."""

    incident_id: Optional[str] = Field(
        default=None, description="Identifier for the incident in the upstream system."
    )
    incident_summary: str = Field(
        ..., description="Short human‑readable summary of the incident and its impact."
    )
    incident_category: Optional[str] = Field(
        default=None, description="Final categorized type of the incident."
    )

    primary_diagnosis: Optional[DiagnosisRecord] = Field(
        default=None, description="Primary diagnosis chosen as the root cause."
    )
    alternative_diagnoses: List[DiagnosisRecord] = Field(
        default_factory=list,
        description="Alternative plausible diagnoses retained for explainability.",
    )

    fix_proposal: Optional[FixProposal] = Field(
        default=None, description="Fix that was ultimately applied or recommended."
    )
    validation_results: Optional[ValidationResults] = Field(
        default=None, description="Validation/test results associated with the fix."
    )

    confidence_score: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Overall confidence in the proposed resolution.",
    )
    risk_level: str = Field(
        ...,
        description="Coarse risk assessment for shipping the fix, e.g. Low/Medium/High.",
    )

    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        description="Timestamp when the report was generated (UTC).",
    )
    time_to_resolution_seconds: Optional[float] = Field(
        default=None,
        description="Total time from incident creation to resolution, when known.",
    )

    pr_url: Optional[str] = Field(
        default=None,
        description="If a pull request was created, the URL of the draft PR.",
    )


class IncidentContext(BaseModel):
    """
    Mutable state object shared across modules while resolving an incident.

    This is intentionally centralized to keep cross‑module coupling manageable.
    """

    payload: IncidentPayload = Field(..., description="Normalized input payload for the incident.")

    parsed_fields: Optional[ParsedIncidentFields] = Field(
        default=None,
        description="Structured fields extracted by the incident parser module.",
    )
    diagnoses: List[DiagnosisRecord] = Field(
        default_factory=list, description="All candidate diagnoses discovered so far."
    )
    knowledge_snippets: List[str] = Field(
        default_factory=list,
        description="Relevant documentation or code snippets retrieved to aid analysis.",
    )
    fix_proposal: Optional[FixProposal] = Field(
        default=None, description="Fix proposal currently selected or being evaluated."
    )
    validation_results: Optional[ValidationResults] = Field(
        default=None, description="Results from running tests or reproduction steps."
    )
    report: Optional[ResolutionReport] = Field(
        default=None, description="Final resolution report once the pipeline completes."
    )

    metrics: dict[str, Any] = Field(
        default_factory=dict,
        description="Arbitrary metrics and timing data collected during the run.",
    )

