from __future__ import annotations

import os
from pathlib import Path

import pytest

from bugzero_agent.config import (
    AnalysisConfig,
    AutomationConfig,
    BugzeroConfig,
    FixLimitsConfig,
    PRConfig,
    TestConfig,
    load_config_for_repo,
)
from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.orchestrator import resolve_incident
import bugzero_agent.orchestrator.flow as orchestrator_flow


def test_load_config_defaults_when_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Ensure env vars do not interfere with this test.
    for key in list(os.environ.keys()):
        if key.startswith("BUGZERO_"):
            monkeypatch.delenv(key, raising=False)

    cfg = load_config_for_repo(tmp_path)

    assert isinstance(cfg, BugzeroConfig)
    assert cfg.test == TestConfig()
    assert cfg.analysis == AnalysisConfig()
    assert cfg.fix_limits == FixLimitsConfig()
    assert cfg.automation == AutomationConfig()
    assert cfg.pr == PRConfig()


def test_load_config_from_toml_and_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_text = """
    [test]
    command = "python -m pytest -q"
    focused = false

    [analysis]
    ignore_paths = ["migrations", "venv/"]

    [fix_limits]
    max_modified_files = 3
    max_diff_bytes = 1024
    max_diff_lines = 50

    [automation]
    mode = "guardrailed_auto"
    max_auto_pr_per_run = 2
    require_tests_for_auto_pr = false

    [pr]
    auto_create = true
    base_branch = "main"
    labels = ["bugzero", "auto-fix"]
    """
    (tmp_path / "bugzero.toml").write_text(config_text, encoding="utf-8")

    # Apply a couple of env overrides on top of file config.
    monkeypatch.setenv("BUGZERO_TEST_COMMAND", "pytest -vv")
    monkeypatch.setenv("BUGZERO_FOCUSED_TESTS", "1")
    monkeypatch.setenv("BUGZERO_MAX_FIX_FILES", "5")
    monkeypatch.setenv("BUGZERO_AUTOMATION_MODE", "auto_first")
    monkeypatch.setenv("BUGZERO_MAX_AUTO_PR_PER_RUN", "5")
    monkeypatch.setenv("BUGZERO_REQUIRE_TESTS_FOR_AUTO_PR", "true")
    monkeypatch.setenv("BUGZERO_PR_BASE", "develop")
    monkeypatch.setenv("BUGZERO_PR_LABELS", "team-bugzero,high-priority")

    cfg = load_config_for_repo(tmp_path)

    assert cfg.test.command == "pytest -vv"
    assert cfg.test.focused is True  # env override

    assert cfg.analysis.ignore_paths == ["migrations", "venv/"]

    assert cfg.fix_limits.max_modified_files == 5  # env override
    assert cfg.fix_limits.max_diff_bytes == 1024
    assert cfg.fix_limits.max_diff_lines == 50

    assert cfg.automation.mode == "auto_first"
    assert cfg.automation.max_auto_pr_per_run == 5
    assert cfg.automation.require_tests_for_auto_pr is True

    assert cfg.pr.auto_create is True
    assert cfg.pr.base_branch == "develop"
    assert cfg.pr.labels == ["team-bugzero", "high-priority"]


def test_resolve_incident_uses_config_for_tests_and_guardrails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Create a minimal Python file so that the analyzer has something to scan.
    (tmp_path / "service").mkdir(parents=True, exist_ok=True)
    (tmp_path / "service" / "app.py").write_text("x = 1\n", encoding="utf-8")

    # Write a config file that sets a custom test command and focused mode.
    (tmp_path / "bugzero.toml").write_text(
        """
        [test]
        command = "python -m pytest -q"
        focused = false

        [fix_limits]
        max_modified_files = 2
        max_diff_bytes = 2048
        max_diff_lines = 80
        """,
        encoding="utf-8",
    )

    # Fake SandboxSession so the orchestrator uses our tmp_path as repo_root.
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

    monkeypatch.setattr("bugzero_agent.orchestrator.flow.SandboxSession", _FakeSandboxSession)

    # Capture the arguments passed into run_python_validation.
    captured: dict = {}

    def fake_validation(
        repo_root: str,
        context,
        *,
        run_tests_before: bool = False,
        test_command: str | None = None,
        repro_command=None,
        timeout: float | None = None,
        focused_tests: bool = True,
    ):
        captured.update(
            {
                "repo_root": repo_root,
                "run_tests_before": run_tests_before,
                "test_command": test_command,
                "repro_command": repro_command,
                "timeout": timeout,
                "focused_tests": focused_tests,
            }
        )
        # Minimal validation results to keep the orchestrator happy.
        payload = context.payload
        context.validation_results = orchestrator_flow.ValidationResults(
            tests_before=None,
            tests_after=orchestrator_flow.TestRunResult(
                command=test_command or "pytest",
                succeeded=True,
                stdout="ok",
                stderr="",
                duration_seconds=0.1,
            ),
            regressions_detected=False,
            reproduction_check_passed=None,
            notes=None,
        )

    monkeypatch.setattr("bugzero_agent.orchestrator.flow.run_python_validation", fake_validation)

    # Avoid invoking the real analyzer and fix engine – they are not under test here.
    monkeypatch.setattr("bugzero_agent.orchestrator.flow.analyze_codebase", lambda *_args, **_kw: [])
    monkeypatch.setattr("bugzero_agent.orchestrator.flow.PythonFixEngine", lambda *a, **k: None)

    payload = IncidentPayload(source="cli", raw={"incident_id": "INC-42", "summary": "config test"})
    resolve_incident(
        payload,
        repo_url=str(tmp_path),
        create_pr=False,
        work_branch=None,
        llm_client=None,
        test_command=None,
    )

    assert captured["repo_root"] == str(tmp_path)
    assert captured["test_command"] == "python -m pytest -q"
    assert captured["focused_tests"] is False


def test_automation_require_tests_for_auto_pr_controls_pr_creation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Use a fake sandbox session to keep everything local and cheap.
    class _FakeSandboxSession:
        def __init__(self, repo_path: Path, work_branch: str | None) -> None:
            self.repo_path = repo_path
            self.work_branch = work_branch or "bugzero/test-branch"

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        @classmethod
        def start(cls, repo_url: str, commit_ref=None, *, work_branch=None, **_kwargs):
            return cls(Path(repo_url), work_branch)

        def list_changed_files(self):
            return []

    monkeypatch.setattr("bugzero_agent.orchestrator.flow.SandboxSession", _FakeSandboxSession)

    # Keep the analyzer/lightweight pieces trivial – they are not under test here.
    monkeypatch.setattr("bugzero_agent.orchestrator.flow.analyze_codebase", lambda *_a, **_k: [])

    def fake_validation(
        repo_root: str,
        context,
        *,
        run_tests_before: bool = False,
        test_command: str | None = None,
        repro_command=None,
        timeout: float | None = None,
        focused_tests: bool = True,
    ):
        # Produce validation results with no explicit tests_after entry; this
        # allows us to exercise the `require_tests_for_auto_pr` guardrail.
        context.validation_results = orchestrator_flow.ValidationResults(
            tests_before=None,
            tests_after=None,
            regressions_detected=False,
            reproduction_check_passed=None,
            notes=None,
        )

    monkeypatch.setattr("bugzero_agent.orchestrator.flow.run_python_validation", fake_validation)

    # Track GitHub PR creations without touching the real client.
    class _FakePR:
        def __init__(self, url: str) -> None:
            self.url = url

    class _FakeGitHubClient:
        calls = 0

        def __init__(self, *a, **k) -> None:
            pass

        def create_draft_pr(self, **_kwargs):
            type(self).calls += 1
            return _FakePR(url="https://example.test/pr/1")

    monkeypatch.setattr("bugzero_agent.orchestrator.flow.GitHubClient", _FakeGitHubClient)

    payload = IncidentPayload(source="cli", raw={"incident_id": "INC-automation"})

    # Case 1: automation.require_tests_for_auto_pr = true -> no PR when tests_after is missing.
    repo1 = tmp_path / "repo1"
    repo1.mkdir()
    (repo1 / "service").mkdir(parents=True, exist_ok=True)
    (repo1 / "service" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo1 / "bugzero.toml").write_text(
        """
        [test]
        command = "pytest"
        focused = true

        [pr]
        auto_create = true

        [automation]
        mode = "guardrailed_auto"
        max_auto_pr_per_run = 1
        require_tests_for_auto_pr = true
        """,
        encoding="utf-8",
    )

    _, report1 = resolve_incident(
        payload,
        repo_url=str(repo1),
        create_pr=True,
        work_branch=None,
        llm_client=None,
        test_command=None,
    )

    assert _FakeGitHubClient.calls == 0
    assert report1.pr_url is None

    # Case 2: automation.require_tests_for_auto_pr = false -> PR is created even
    # when tests_after is missing (as long as there are no regressions).
    repo2 = tmp_path / "repo2"
    repo2.mkdir()
    (repo2 / "service").mkdir(parents=True, exist_ok=True)
    (repo2 / "service" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo2 / "bugzero.toml").write_text(
        """
        [test]
        command = "pytest"
        focused = true

        [pr]
        auto_create = true

        [automation]
        mode = "guardrailed_auto"
        max_auto_pr_per_run = 1
        require_tests_for_auto_pr = false
        """,
        encoding="utf-8",
    )

    _, report2 = resolve_incident(
        payload,
        repo_url=str(repo2),
        create_pr=True,
        work_branch=None,
        llm_client=None,
        test_command=None,
    )

    assert _FakeGitHubClient.calls == 1
    assert report2.pr_url == "https://example.test/pr/1"

