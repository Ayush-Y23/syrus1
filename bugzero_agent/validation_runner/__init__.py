"""
Validation runner package for executing tests and reproduction workflows.

This module provides lightweight helpers for Python projects:
- `run_python_tests` executes pytest in a given repository root and returns a
  structured `TestRunResult` instance.
- `run_reproducer` runs an optional reproduction command and reports whether it
  succeeded.
- `run_python_validation` ties these together to populate an
  `IncidentContext.validation_results` instance for downstream reporting.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Sequence

from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext, TestRunResult, ValidationResults

from .python_tests import run_python_tests
from .repro_runner import ReproCommand, run_reproducer


def _select_diagnosis_paths(diagnoses: Sequence[DiagnosisRecord], limit: int = 5) -> List[str]:
    """
    Pick a small set of candidate source files that should drive focused test selection.

    We prioritize higher-confidence diagnoses first and cap the total number so that
    pytest invocations stay reasonably small even for noisy incidents.
    """

    paths: List[str] = []
    for d in diagnoses:
        if not d.file_path:
            continue
        if d.file_path in paths:
            continue
        paths.append(d.file_path)
        if len(paths) >= limit:
            break
    return paths


def _compute_focused_test_args(repo_root: str, context: IncidentContext) -> List[str]:
    """
    Derive pytest path arguments that focus the run on tests most relevant to the
    diagnosed source files.

    Strategy:
    - Take the top few diagnosed `file_path` entries.
    - For each, add its parent directory (relative to repo_root) if it exists.
    - De-duplicate and return these directories as positional pytest arguments.

    This naturally prefers tests that live alongside the diagnosed modules within
    the same package or directory.
    """

    if not context.diagnoses:
        return []

    repo = Path(repo_root)
    dirs: set[Path] = set()

    for rel_path in _select_diagnosis_paths(context.diagnoses):
        # Normalise and avoid escaping the repo root.
        norm = Path(rel_path)
        # If a diagnosis points to a directory or file path under repo_root, use its parent.
        parent = norm.parent
        if str(parent) == "":
            continue
        candidate = repo / parent
        try:
            # Only include directories that actually exist inside the repo.
            if candidate.is_dir():
                dirs.add(candidate)
        except OSError:
            continue

    # Fall back to no focusing if we could not resolve any meaningful directories.
    if not dirs:
        return []

    args: List[str] = []
    for d in sorted(dirs):
        try:
            rel = d.relative_to(repo)
        except ValueError:
            # Should not normally happen, but avoid leaking absolute paths to pytest.
            rel = d
        rel_str = os.fspath(rel)
        if rel_str and rel_str != ".":
            args.append(rel_str)

    return args


def run_python_validation(
    repo_root: str,
    context: IncidentContext,
    *,
    run_tests_before: bool = False,
    test_command: str | None = None,
    repro_command: ReproCommand | None = None,
    timeout: float | None = None,
    focused_tests: bool = True,
) -> ValidationResults:
    """
    Run pytest-based validation for a Python service and update the context.

    Workflow:
    - Optionally run tests before applying a fix (controlled by `run_tests_before`).
    - Always run tests after (representing the post-fix state).
    - Optionally run a reproduction command (if `repro_command` is provided).
    - When `focused_tests` is enabled, restrict pytest to tests living in the same
      packages/directories as the diagnosed source files.

    A basic regression heuristic is applied: if tests previously passed but fail
    afterwards, `regressions_detected` is set to True.
    """

    extra_args = _compute_focused_test_args(repo_root, context) if focused_tests else None

    tests_before: TestRunResult | None = None
    if run_tests_before:
        tests_before = run_python_tests(
            repo_root,
            test_command=test_command,
            extra_args=extra_args,
            timeout=timeout,
        )

    tests_after = run_python_tests(
        repo_root,
        test_command=test_command,
        extra_args=extra_args,
        timeout=timeout,
    )

    reproduction_passed = None
    if repro_command:
        reproduction_passed, _ = run_reproducer(
            repo_root,
            command=repro_command,
            timeout=timeout,
        )

    regressions = False
    if tests_before is not None and tests_after is not None:
        if tests_before.succeeded and not tests_after.succeeded:
            regressions = True

    results = ValidationResults(
        tests_before=tests_before,
        tests_after=tests_after,
        regressions_detected=regressions,
        reproduction_check_passed=reproduction_passed,
        notes=None,
    )

    context.validation_results = results
    return results


__all__ = [
    "run_python_tests",
    "run_reproducer",
    "run_python_validation",
]
