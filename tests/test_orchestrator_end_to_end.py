from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

import pytest

from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.orchestrator import resolve_incident
from bugzero_agent.orchestrator.context import IncidentContext


class _FakeSandboxSession:
    """
    Minimal stand-in for `SandboxSession` used by the orchestrator.

    The real implementation clones a git repository into a temporary directory
    and executes commands via a Docker-aware backend. For these integration
    tests we want a cheaper, fully local setup that still exercises the
    orchestrator, parser, analyzer, validation runner, and reporting logic
    together.
    """

    def __init__(self, repo_path: Path) -> None:
        self.repo_path = repo_path

    # Context manager protocol -------------------------------------------------

    def __enter__(self) -> "_FakeSandboxSession":  # pragma: no cover - trivial
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - trivial
        # No cleanup required: the temporary directory is owned by the test.
        return None

    # API surface used in `resolve_incident` -----------------------------------

    @classmethod
    def start(
        cls,
        repo_url: str,
        commit_ref: Optional[str] = None,
        *,
        work_branch: Optional[str] = None,
        base_dir: Optional[Path] = None,
        git_manager: Any = None,
        executor: Any = None,
    ) -> "_FakeSandboxSession":
        # For the purposes of these tests, `repo_url` is expected to be a
        # filesystem path to the already-prepared example repo.
        return cls(Path(repo_url))

    def list_changed_files(self) -> Iterable[str]:
        # The orchestrator only uses this as a fallback when no explicit fix
        # has been applied. For our purposes it is sufficient to return an
        # empty sequence.
        return []


def _load_runtime_example_payload(project_root: Path) -> IncidentPayload:
    incident_path = project_root / "examples" / "incidents" / "runtime_error_example.json"
    data: Dict[str, Any] = json.loads(incident_path.read_text(encoding="utf-8"))
    return IncidentPayload(
        source="cli",
        raw=dict(data),
    )


def test_resolve_incident_runs_end_to_end_with_example_service(monkeypatch, tmp_path: Path) -> None:
    """
    Exercise the full orchestrator pipeline against a small, realistic example.

    The pipeline is run inside a lightweight fake sandbox that points directly
    at the project root. This avoids the need for a real git clone while still
    validating that:

    - The incident parser normalizes the example incident.
    - The codebase analyzer produces at least one diagnosis.
    - The validation runner executes pytest tests in the target repository.
    - The final ResolutionReport is assembled with reasonable fields.
    """

    # Point the fake sandbox at the real project root so that the analyzer sees
    # the checked-in example service code.
    project_root = Path(__file__).resolve().parents[1]

    # Monkeypatch the orchestrator to use the fake sandbox session.
    import bugzero_agent.orchestrator.flow as flow_module

    monkeypatch.setattr(flow_module, "SandboxSession", _FakeSandboxSession)

    payload = _load_runtime_example_payload(project_root)

    context, report = resolve_incident(
        payload,
        repo_url=str(project_root),
        commit_ref=None,
        work_branch=None,
        llm_client=None,
        run_tests_before=False,
        test_command="pytest",
        repro_command=None,
        timeout=60.0,
    )

    # Basic sanity checks on the context.
    assert isinstance(context, IncidentContext)
    assert context.parsed_fields is not None
    assert context.diagnoses, "expected at least one diagnosis for the sample incident"

    # The validation runner should have executed pytest in the target repo.
    assert context.validation_results is not None
    assert context.validation_results.tests_after is not None
    assert "pytest" in (context.validation_results.tests_after.command or "")

    # The assembled report should reference the incident summary and category.
    assert report.incident_summary
    assert report.confidence_score >= 0.0
    assert report.risk_level in {"Low", "Medium", "High"}

    # A run history entry should have been persisted alongside the example repo.
    runs_dir = project_root / "runs"
    json_runs = list(runs_dir.glob("*.json"))
    assert json_runs, "expected at least one run history JSON file to be written"

