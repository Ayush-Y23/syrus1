from __future__ import annotations

import subprocess
import time
from typing import List, Optional

from bugzero_agent.orchestrator.context import TestRunResult


def _build_pytest_command(test_command: Optional[str], extra_args: Optional[List[str]] = None) -> List[str]:
    """
    Construct the pytest invocation command.

    For the MVP we keep this deliberately simple: callers may override the base
    `test_command` string (e.g. "pytest -q" or "python -m pytest"), and can
    supply additional arguments.
    """

    base = (test_command or "pytest").strip()
    if not base:
        base = "pytest"

    # Avoid pulling in `shlex` for now; the common case is a simple command
    # such as "pytest" or "python -m pytest".
    cmd = base.split()
    if extra_args:
        cmd.extend(extra_args)
    return cmd


def run_python_tests(
    repo_root: str,
    *,
    test_command: str | None = None,
    extra_args: Optional[List[str]] = None,
    timeout: float | None = None,
) -> TestRunResult:
    """
    Run pytest for a Python project rooted at `repo_root`.

    The function shells out to the `pytest` CLI (or the overridden `test_command`)
    inside the target repository and captures stdout/stderr and wall-clock
    duration into a `TestRunResult` model.
    """

    cmd = _build_pytest_command(test_command, extra_args)
    start = time.perf_counter()

    try:
        completed = subprocess.run(
            cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        duration = time.perf_counter() - start
    except FileNotFoundError as exc:
        # Pytest (or the specified test command) is not installed / not on PATH.
        return TestRunResult(
            command=" ".join(cmd),
            succeeded=False,
            stdout=None,
            stderr=str(exc),
            duration_seconds=None,
        )
    except subprocess.TimeoutExpired as exc:
        return TestRunResult(
            command=" ".join(cmd),
            succeeded=False,
            stdout=exc.stdout,
            stderr=exc.stderr or f"Test command timed out after {timeout} seconds.",
            duration_seconds=timeout,
        )

    return TestRunResult(
        command=" ".join(cmd),
        succeeded=completed.returncode == 0,
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_seconds=duration,
    )


__all__ = ["run_python_tests"]

