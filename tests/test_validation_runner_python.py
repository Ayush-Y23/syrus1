from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext, IncidentPayload, TestRunResult
from bugzero_agent.validation_runner import run_python_tests, run_python_validation


if shutil.which("pytest") is None:  # pragma: no cover - environment dependent
    pytest.skip("pytest CLI is not available on PATH", allow_module_level=True)


def _make_minimal_context() -> IncidentContext:
    payload = IncidentPayload(
        source="test",
        raw={"summary": "Validation runner test incident"},
    )
    return IncidentContext(payload=payload)


def test_run_python_tests_executes_pytest_in_repo(tmp_path: Path) -> None:
    # Create a tiny Python project with a single passing test.
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(
        "def test_sample():\n"
        "    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )

    result = run_python_tests(str(tmp_path))

    assert isinstance(result, TestRunResult)
    assert "pytest" in result.command
    assert result.succeeded is True
    assert result.duration_seconds is not None and result.duration_seconds >= 0.0


def test_run_python_validation_sets_regressions_and_repro(monkeypatch, tmp_path: Path) -> None:
    # Use a fake test runner and reproducer so this test does not depend on
    # actually mutating the repo between "before" and "after" runs.
    calls: list[str] = []

    def fake_run_python_tests(
        repo_root: str,
        *,
        test_command: str | None = None,
        extra_args=None,
        timeout: float | None = None,
    ) -> TestRunResult:
        succeeded = len(calls) == 0  # first call passes, second fails
        calls.append("call")
        return TestRunResult(
            command=test_command or "pytest",
            succeeded=succeeded,
            stdout="ok" if succeeded else "failed",
            stderr="",
            duration_seconds=0.01,
        )

    def fake_run_reproducer(
        repo_root: str,
        *,
        command,
        timeout: float | None = None,
    ):
        return True, TestRunResult(
            command="repro" if not command else (command if isinstance(command, str) else " ".join(command)),
            succeeded=True,
            stdout="repro ok",
            stderr="",
            duration_seconds=0.01,
        )

    monkeypatch.setattr(
        "bugzero_agent.validation_runner.python_tests.run_python_tests",
        fake_run_python_tests,
    )
    monkeypatch.setattr(
        "bugzero_agent.validation_runner.repro_runner.run_reproducer",
        fake_run_reproducer,
    )

    ctx = _make_minimal_context()

    results = run_python_validation(
        str(tmp_path),
        ctx,
        run_tests_before=True,
        repro_command="echo repro",
    )

    assert results.tests_before is not None
    assert results.tests_before.succeeded is True
    assert results.tests_after is not None
    assert results.tests_after.succeeded is False
    assert results.regressions_detected is True
    assert results.reproduction_check_passed is True
    assert ctx.validation_results is results


def test_run_python_validation_uses_focused_test_selection(monkeypatch, tmp_path: Path) -> None:
    # Create a directory that mimics the package containing the diagnosed file.
    pkg_dir = tmp_path / "service" / "api"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    calls: list[dict] = []

    def fake_run_python_tests(
        repo_root: str,
        *,
        test_command: str | None = None,
        extra_args=None,
        timeout: float | None = None,
    ) -> TestRunResult:
        calls.append(
            {
                "repo_root": repo_root,
                "test_command": test_command,
                "extra_args": list(extra_args) if extra_args is not None else None,
                "timeout": timeout,
            }
        )
        return TestRunResult(
            command=test_command or "pytest",
            succeeded=True,
            stdout="ok",
            stderr="",
            duration_seconds=0.01,
        )

    monkeypatch.setattr(
        "bugzero_agent.validation_runner.python_tests.run_python_tests",
        fake_run_python_tests,
    )

    ctx = _make_minimal_context()
    ctx.diagnoses.append(
        DiagnosisRecord(
            file_path="service/api/handlers.py",
            line_number=42,
            category="logic_bug",
            severity="high",
            summary="Example diagnosis pointing at service/api/handlers.py",
            details=None,
            confidence=0.9,
        )
    )

    result = run_python_validation(
        str(tmp_path),
        ctx,
        run_tests_before=False,
        test_command="pytest",
        repro_command=None,
        timeout=30.0,
        focused_tests=True,
    )

    assert result.tests_after is not None
    assert calls, "expected run_python_tests to be invoked at least once"
    # With focused test selection enabled we should pass the diagnosed package
    # directory to pytest as a positional argument.
    last_call = calls[-1]
    assert last_call["extra_args"] == ["service/api"]

