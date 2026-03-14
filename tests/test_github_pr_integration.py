from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.integrations.github_client import DraftPullRequest, GitHubClient
from bugzero_agent.orchestrator import resolve_incident
import bugzero_agent.orchestrator.context as orchestrator_models


def test_github_client_parses_pr_url_from_gh_output(monkeypatch, tmp_path: Path) -> None:
    repo_root = str(tmp_path)

    calls: list[list[str]] = []

    def fake_run(*args, **kwargs):
        cmd = list(args[0])
        calls.append(cmd)

        if cmd[:2] == ["gh", "--version"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="gh version 2.0.0", stderr="")
        if cmd[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="bugzero/test-branch\n", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            # Clean working tree: no commit needed.
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "push", "-u"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="pushed", stderr="")
        if cmd[:3] == ["gh", "pr", "create"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="https://github.com/acme/repo/pull/123\n",
                stderr="",
            )

        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    client = GitHubClient(timeout_seconds=5.0)
    pr = client.create_draft_pr(
        repo_root=repo_root,
        title="BugZero: automated fix",
        body_markdown="# Report\n",
        base_branch="main",
        head_branch=None,
    )

    assert isinstance(pr, DraftPullRequest)
    assert pr.url == "https://github.com/acme/repo/pull/123"
    assert any(cmd[:3] == ["gh", "pr", "create"] for cmd in calls)


def test_resolve_incident_sets_pr_url_when_create_pr_and_validation_succeeds(
    monkeypatch, tmp_path: Path
) -> None:
    class _FakeSandboxSession:
        def __init__(self, repo_path: Path, work_branch: str | None) -> None:
            self.repo_path = repo_path
            self.work_branch = work_branch

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        @classmethod
        def start(cls, repo_url: str, commit_ref=None, *, work_branch=None, **_kwargs):
            return cls(Path(repo_url), work_branch)

        def list_changed_files(self):
            return []

    class _FakeGitHubClient:
        def __init__(self, *args, **kwargs) -> None:
            return None

        def create_draft_pr(self, **_kwargs):
            return DraftPullRequest(url="https://github.com/acme/repo/pull/1")

    def fake_validation(repo_root: str, context, **_kwargs):
        context.validation_results = orchestrator_models.ValidationResults(
            tests_before=None,
            tests_after=orchestrator_models.TestRunResult(
                command="pytest",
                succeeded=True,
                stdout="ok",
                stderr="",
                duration_seconds=0.1,
            ),
            regressions_detected=False,
            reproduction_check_passed=None,
            notes=None,
        )

    monkeypatch.setattr("bugzero_agent.orchestrator.flow.SandboxSession", _FakeSandboxSession)
    monkeypatch.setattr("bugzero_agent.orchestrator.flow.GitHubClient", _FakeGitHubClient)
    monkeypatch.setattr("bugzero_agent.orchestrator.flow.run_python_validation", fake_validation)
    monkeypatch.setattr("bugzero_agent.orchestrator.flow.analyze_codebase", lambda *_args, **_kw: [])

    payload = IncidentPayload(source="cli", raw={"incident_id": "INC-1", "summary": "oops"})
    context, report = resolve_incident(
        payload,
        repo_url=str(tmp_path),
        create_pr=True,
        work_branch="bugzero/INC-1",
    )

    assert context.metrics.get("pr_url") == "https://github.com/acme/repo/pull/1"
    assert report.pr_url == "https://github.com/acme/repo/pull/1"

