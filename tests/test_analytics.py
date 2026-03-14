from __future__ import annotations

import json
from pathlib import Path

from bugzero_agent.cli import main
from bugzero_agent.history.analytics import compute_analytics
from bugzero_agent.history.store import RunHistoryRecord, RunHistoryStore
from bugzero_agent.orchestrator.context import (
    DiagnosisRecord,
    FixProposal,
    IncidentContext,
    ResolutionReport,
    TestRunResult,
    ValidationResults,
)
from bugzero_agent.incident_parser.models import IncidentPayload


def _make_record(
    *,
    repo_root: Path,
    category: str,
    tests_after_succeeded: bool,
    regressions: bool = False,
    ttr_seconds: float | None = None,
) -> RunHistoryRecord:
    payload = IncidentPayload(
        source="test",
        raw={"summary": "Example incident", "incident_id": "INC-1"},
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

    tests_after = TestRunResult(command="pytest", succeeded=tests_after_succeeded)
    context.validation_results = ValidationResults(
        tests_before=None,
        tests_after=tests_after,
        regressions_detected=bool(regressions),
        reproduction_check_passed=None,
        notes=None,
    )

    report = ResolutionReport(
        incident_id="INC-1",
        incident_summary="Example incident summary",
        incident_category=category,
        primary_diagnosis=context.diagnoses[0],
        alternative_diagnoses=[],
        fix_proposal=context.fix_proposal,
        validation_results=context.validation_results,
        confidence_score=0.9,
        risk_level="Low",
        time_to_resolution_seconds=ttr_seconds,
    )

    return RunHistoryRecord.from_components(
        context=context,
        report=report,
        incident_payload=payload,
        repo_url=str(repo_root),
        commit_ref="abc123",
        work_branch="bugzero/test-branch",
    )


def test_compute_analytics_success_rate_median_and_top_categories(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    store = RunHistoryStore(runs_dir)

    store.save(
        _make_record(
            repo_root=tmp_path,
            category="runtime_error",
            tests_after_succeeded=True,
            regressions=False,
            ttr_seconds=10.0,
        )
    )
    store.save(
        _make_record(
            repo_root=tmp_path,
            category="runtime_error",
            tests_after_succeeded=False,
            regressions=False,
            ttr_seconds=30.0,
        )
    )
    store.save(
        _make_record(
            repo_root=tmp_path,
            category="config_error",
            tests_after_succeeded=True,
            regressions=True,  # regression means not successful
            ttr_seconds=20.0,
        )
    )

    summary = compute_analytics(store.list_runs(), top_n=2)
    assert summary.total_runs == 3
    assert summary.successful_runs == 1
    assert summary.success_rate == 1 / 3
    assert summary.median_time_to_resolution_seconds == 20.0
    assert summary.avg_time_to_resolution_seconds == 20.0
    assert summary.top_categories[0] == ("runtime_error", 2)
    assert summary.top_categories[1] == ("config_error", 1)


def test_cli_stats_json_output(tmp_path: Path, capsys) -> None:
    runs_dir = tmp_path / "runs"
    store = RunHistoryStore(runs_dir)
    store.save(
        _make_record(
            repo_root=tmp_path,
            category="runtime_error",
            tests_after_succeeded=True,
            regressions=False,
            ttr_seconds=12.0,
        )
    )

    exit_code = main(["stats", "--repo", str(tmp_path), "--json", "--top", "3"])
    assert exit_code == 0

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["total_runs"] == 1
    assert data["successful_runs"] == 1
    assert data["top_categories"][0]["category"] == "runtime_error"

