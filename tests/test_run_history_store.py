from __future__ import annotations

import json
from pathlib import Path

from bugzero_agent.history.store import RunHistoryRecord, RunHistoryStore
from bugzero_agent.orchestrator.context import (
    DiagnosisRecord,
    FixProposal,
    IncidentContext,
    ResolutionReport,
    ValidationResults,
)
from bugzero_agent.incident_parser.models import IncidentPayload


def _build_minimal_context_and_report() -> tuple[IncidentContext, ResolutionReport, IncidentPayload]:
    payload = IncidentPayload(
        source="test",
        raw={"summary": "Example incident"},
    )

    context = IncidentContext(payload=payload)
    context.diagnoses.append(
        DiagnosisRecord(
            file_path="example.py",
            line_number=10,
            category="logic_bug",
            severity="medium",
            summary="Example diagnosis",
            details=None,
            confidence=0.8,
        )
    )

    context.fix_proposal = FixProposal(
        description="Example fix",
        target_files=["example.py"],
        diff="--- a/example.py\n+++ b/example.py\n",
        risk_notes=None,
    )

    context.validation_results = ValidationResults(
        tests_before=None,
        tests_after=None,
        regressions_detected=False,
        reproduction_check_passed=None,
        notes=None,
    )

    report = ResolutionReport(
        incident_id="INC-1",
        incident_summary="Example incident summary",
        incident_category="runtime_error",
        primary_diagnosis=context.diagnoses[0],
        alternative_diagnoses=[],
        fix_proposal=context.fix_proposal,
        validation_results=context.validation_results,
        confidence_score=0.9,
        risk_level="Low",
    )

    return context, report, payload


def test_run_history_store_persists_and_loads_records(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    store = RunHistoryStore(runs_dir)

    context, report, payload = _build_minimal_context_and_report()

    record = RunHistoryRecord.from_components(
        context=context,
        report=report,
        incident_payload=payload,
        repo_url=str(tmp_path),
        commit_ref="abc123",
        work_branch="bugzero/test-branch",
    )

    run_id = store.save(record)

    # Ensure the JSON file was written.
    json_path = runs_dir / f"{run_id}.json"
    assert json_path.exists()

    loaded = store.load(run_id)

    assert loaded["id"] == record.id
    assert loaded["incident_id"] == "INC-1"
    assert loaded["incident_summary"] == "Example incident summary"
    assert loaded["repo_url"] == str(tmp_path)
    assert loaded["commit_ref"] == "abc123"
    assert loaded["work_branch"] == "bugzero/test-branch"

    # Basic sanity checks on nested structures.
    assert loaded["payload"]["raw"]["summary"] == "Example incident"
    assert loaded["diagnoses"]
    assert loaded["resolution_report"]["risk_level"] == "Low"

