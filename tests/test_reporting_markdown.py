from __future__ import annotations

from datetime import datetime, timedelta

from bugzero_agent.orchestrator.context import (
    DiagnosisRecord,
    FixProposal,
    ResolutionReport,
    TestRunResult,
    ValidationResults,
)
from bugzero_agent.reporting import render_markdown


def _make_minimal_report() -> ResolutionReport:
    return ResolutionReport(
        incident_id="INC-123",
        incident_summary="Service foo-api returned 500 errors for 3 minutes.",
        incident_category="runtime_error",
        confidence_score=0.85,
        risk_level="Medium",
    )


def test_render_markdown_includes_core_sections() -> None:
    report = _make_minimal_report()
    markdown = render_markdown(report)

    assert "# Incident Resolution Report" in markdown
    assert "## Overview" in markdown
    assert "## Diagnosis" in markdown
    assert "## Fix" in markdown
    assert "## Validation" in markdown
    assert "## Risk and confidence" in markdown
    assert "INC-123" in markdown
    assert "runtime_error" in markdown


def test_render_markdown_with_full_details() -> None:
    now = datetime.utcnow()
    report = ResolutionReport(
        incident_id="INC-999",
        incident_summary="Database connection pool exhausted under load.",
        incident_category="infrastructure",
        primary_diagnosis=DiagnosisRecord(
            file_path="service/db.py",
            line_number=42,
            category="config_error",
            summary="Connection pool size too small for traffic profile.",
            details="Observed spikes in connection acquisition time and pool exhaustion.",
            confidence=0.92,
        ),
        alternative_diagnoses=[
            DiagnosisRecord(
                file_path="service/cache.py",
                line_number=None,
                category="unknown",
                summary="Potential cache stampede.",
                details=None,
                confidence=0.4,
            )
        ],
        fix_proposal=FixProposal(
            description="Increase pool size and add backoff on connection retries.",
            target_files=["service/db.py"],
            diff="--- a/service/db.py\n+++ b/service/db.py\n@@ -1,2 +1,2 @@\n-POOL_SIZE = 5\n+POOL_SIZE = 20\n",
            risk_notes="May increase DB resource usage under peak load.",
        ),
        validation_results=ValidationResults(
            tests_before=TestRunResult(
                command="pytest",
                succeeded=False,
                stdout="1 failed",
                stderr="",
                duration_seconds=1.2,
            ),
            tests_after=TestRunResult(
                command="pytest",
                succeeded=True,
                stdout="1 passed",
                stderr="",
                duration_seconds=1.1,
            ),
            regressions_detected=False,
            reproduction_check_passed=True,
            notes="Load test at 2x normal traffic showed no pool exhaustion.",
        ),
        confidence_score=0.95,
        risk_level="Low",
        created_at=now,
        time_to_resolution_seconds=3600.0,
    )

    markdown = render_markdown(report)

    # Sanity check that key pieces of information make it through to the output.
    assert "INC-999" in markdown
    assert "Database connection pool exhausted under load." in markdown
    assert "`service/db.py:42`" in markdown
    assert "config_error" in markdown
    assert "Increase pool size and add backoff" in markdown
    assert "POOL_SIZE = 20" in markdown
    assert "Regressions detected" in markdown or "Regressions detected" in markdown
    assert "Risk level" in markdown
    assert "Confidence score" in markdown

