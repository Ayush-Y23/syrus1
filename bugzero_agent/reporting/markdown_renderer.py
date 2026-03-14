from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from bugzero_agent.orchestrator.context import (
    DiagnosisRecord,
    FixProposal,
    ResolutionReport,
    TestRunResult,
    ValidationResults,
)


def _format_datetime(dt: Optional[datetime]) -> str:
    if dt is None:
        return "N/A"
    # Use ISO 8601 for easy machine parsing while remaining human friendly.
    return dt.replace(microsecond=0).isoformat() + "Z"


def _format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "N/A"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, remainder = divmod(seconds, 60.0)
    if minutes < 60:
        return f"{int(minutes)}m {remainder:.0f}s"
    hours, remainder = divmod(minutes, 60.0)
    return f"{int(hours)}h {int(remainder)}m"


def _render_overview(report: ResolutionReport) -> str:
    lines: List[str] = []
    lines.append("## Overview")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("| ----- | ----- |")
    lines.append(f"| Incident ID | {report.incident_id or 'N/A'} |")
    lines.append(f"| Category | {report.incident_category or 'N/A'} |")
    if report.pr_url:
        lines.append(f"| Draft PR | {report.pr_url} |")
    lines.append(f"| Risk level | {report.risk_level} |")
    lines.append(f"| Confidence | {report.confidence_score:.2f} |")
    lines.append(f"| Created at | {_format_datetime(report.created_at)} |")
    lines.append(
        f"| Time to resolution | {_format_duration(report.time_to_resolution_seconds)} |"
    )
    return "\n".join(lines)


def _render_diagnosis_section(
    primary: Optional[DiagnosisRecord], alternatives: List[DiagnosisRecord]
) -> str:
    lines: List[str] = []
    lines.append("## Diagnosis")
    lines.append("")

    if primary is None and not alternatives:
        lines.append("_No diagnosis information available._")
        return "\n".join(lines)

    if primary is not None:
        lines.append("### Primary diagnosis")
        lines.append("")
        loc = f"{primary.file_path}"
        if primary.line_number is not None:
            loc += f":{primary.line_number}"
        lines.append(f"- **Location**: `{loc}`")
        lines.append(f"- **Category**: `{primary.category}`")
        if primary.severity:
            lines.append(f"- **Severity**: `{primary.severity}`")
        lines.append(f"- **Confidence**: {primary.confidence:.2f}")
        lines.append(f"- **Summary**: {primary.summary}")
        if primary.details:
            lines.append("")
            lines.append("**Details**:")
            lines.append("")
            lines.append(primary.details)
            lines.append("")

    if alternatives:
        lines.append("### Alternative diagnoses")
        lines.append("")
        for alt in alternatives:
            loc = f"{alt.file_path}"
            if alt.line_number is not None:
                loc += f":{alt.line_number}"
            sev = f", severity {alt.severity}" if alt.severity else ""
            lines.append(
                f"- `{loc}` – `{alt.category}` "
                f"(confidence {alt.confidence:.2f}{sev}): {alt.summary}"
            )

    return "\n".join(lines)


def _render_fix_section(fix: Optional[FixProposal]) -> str:
    lines: List[str] = []
    lines.append("## Fix")
    lines.append("")

    if fix is None:
        lines.append("_No fix was proposed or applied._")
        return "\n".join(lines)

    lines.append(fix.description)
    lines.append("")

    if fix.target_files:
        lines.append("**Target files:**")
        lines.append("")
        for path in fix.target_files:
            lines.append(f"- `{path}`")
        lines.append("")

    if fix.diff:
        lines.append("**Proposed diff:**")
        lines.append("")
        lines.append("```diff")
        lines.append(fix.diff.rstrip("\n"))
        lines.append("```")
        lines.append("")

    if fix.risk_notes:
        lines.append("**Risk notes:**")
        lines.append("")
        lines.append(fix.risk_notes)
        lines.append("")

    return "\n".join(lines)


def _render_test_run(label: str, result: Optional[TestRunResult]) -> List[str]:
    if result is None:
        return [f"- **{label}**: _not run_"]

    lines: List[str] = []
    status = "passed" if result.succeeded else "failed"
    lines.append(
        f"- **{label}**: {status} "
        f"(command: `{result.command}`, duration: {_format_duration(result.duration_seconds)})"
    )

    if result.stdout:
        lines.append("")
        lines.append(f"  <details>")
        lines.append(f"  <summary>{label} stdout</summary>")
        lines.append("")
        lines.append("  ```")
        lines.append("  " + result.stdout.replace("\n", "\n  "))
        lines.append("  ```")
        lines.append("  </details>")

    if result.stderr:
        lines.append("")
        lines.append(f"  <details>")
        lines.append(f"  <summary>{label} stderr</summary>")
        lines.append("")
        lines.append("  ```")
        lines.append("  " + result.stderr.replace("\n", "\n  "))
        lines.append("  ```")
        lines.append("  </details>")

    return lines


def _render_validation_section(results: Optional[ValidationResults]) -> str:
    lines: List[str] = []
    lines.append("## Validation")
    lines.append("")

    if results is None:
        lines.append("_No automated validation was recorded._")
        return "\n".join(lines)

    lines.extend(_render_test_run("Tests before fix", results.tests_before))
    lines.append("")
    lines.extend(_render_test_run("Tests after fix", results.tests_after))
    lines.append("")
    lines.append(f"- **Regressions detected**: {results.regressions_detected}")
    if results.reproduction_check_passed is not None:
        lines.append(
            f"- **Reproduction check passed**: {results.reproduction_check_passed}"
        )
    if results.notes:
        lines.append("")
        lines.append("**Notes:**")
        lines.append("")
        lines.append(results.notes)

    return "\n".join(lines)


def _render_risk_and_confidence(report: ResolutionReport) -> str:
    lines: List[str] = []
    lines.append("## Risk and confidence")
    lines.append("")
    lines.append(f"- **Risk level**: {report.risk_level}")
    lines.append(f"- **Confidence score**: {report.confidence_score:.2f}")
    return "\n".join(lines)


def render_markdown(report: ResolutionReport) -> str:
    """
    Render a `ResolutionReport` into a human-readable Markdown document.

    The layout is designed to be suitable for posting into Jira tickets,
    Slack messages, or pull request descriptions while remaining structured
    enough for downstream tooling to parse if needed.
    """

    lines: List[str] = []

    title = "Incident Resolution Report"
    if report.incident_id:
        title = f"Incident Resolution Report – {report.incident_id}"

    lines.append(f"# {title}")
    lines.append("")
    lines.append(report.incident_summary)
    lines.append("")

    lines.append(_render_overview(report))
    lines.append("")
    lines.append(
        _render_diagnosis_section(report.primary_diagnosis, report.alternative_diagnoses)
    )
    lines.append("")
    lines.append(_render_fix_section(report.fix_proposal))
    lines.append("")
    lines.append(_render_validation_section(report.validation_results))
    lines.append("")
    lines.append(_render_risk_and_confidence(report))

    return "\n".join(lines).rstrip() + "\n"


__all__ = ["render_markdown"]

