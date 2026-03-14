from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Optional


class GitHubClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class DraftPullRequest:
    url: str


def _run(
    args: list[str],
    *,
    cwd: str,
    input_text: str | None = None,
    timeout_seconds: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            args,
            cwd=cwd,
            input=input_text,
            text=True,
            capture_output=True,
            check=False,
            timeout=timeout_seconds,
        )
    except FileNotFoundError as exc:
        raise GitHubClientError(f"Required command not found: {args[0]!r}") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitHubClientError(f"Command timed out: {' '.join(args)}") from exc
    except OSError as exc:
        raise GitHubClientError(f"Failed to run command: {' '.join(args)}: {exc}") from exc

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        stdout = (completed.stdout or "").strip()
        detail = stderr or stdout or f"exit code {completed.returncode}"
        raise GitHubClientError(f"Command failed: {' '.join(args)}: {detail}")

    return completed


def _git(
    git_args: list[str],
    *,
    cwd: str,
    input_text: str | None = None,
    timeout_seconds: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    return _run(["git", *git_args], cwd=cwd, input_text=input_text, timeout_seconds=timeout_seconds)


def _gh(
    gh_args: list[str],
    *,
    cwd: str,
    input_text: str | None = None,
    timeout_seconds: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    return _run(["gh", *gh_args], cwd=cwd, input_text=input_text, timeout_seconds=timeout_seconds)


def _extract_pr_url(text: str) -> Optional[str]:
    # `gh pr create` typically prints the PR URL on stdout.
    match = re.search(r"https://github\.com/[^\s]+/pull/\d+", text)
    return match.group(0) if match else None


class GitHubClient:
    """
    Minimal GitHub PR client.

    This implementation uses the GitHub CLI (`gh`) so authentication and remote
    discovery behave the same way developers expect locally.
    """

    def __init__(self, *, timeout_seconds: float = 120.0) -> None:
        self._timeout_seconds = timeout_seconds

    def ensure_gh_available(self, *, cwd: str) -> None:
        _gh(["--version"], cwd=cwd, timeout_seconds=self._timeout_seconds)

    def current_branch(self, *, repo_root: str) -> str:
        completed = _git(
            ["rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root,
            timeout_seconds=self._timeout_seconds,
        )
        branch = (completed.stdout or "").strip()
        if not branch or branch == "HEAD":
            raise GitHubClientError("Unable to determine current git branch for PR creation.")
        return branch

    def working_tree_is_clean(self, *, repo_root: str) -> bool:
        completed = _git(
            ["status", "--porcelain"],
            cwd=repo_root,
            timeout_seconds=self._timeout_seconds,
        )
        return not (completed.stdout or "").strip()

    def commit_all(self, *, repo_root: str, message: str) -> None:
        # Stage everything and create a single commit. We do NOT mutate git config.
        _git(["add", "-A"], cwd=repo_root, timeout_seconds=self._timeout_seconds)
        _run(
            [
                "git",
                "-c",
                "user.name=BugZero Agent",
                "-c",
                "user.email=bugzero-agent@local",
                "commit",
                "-m",
                message,
            ],
            cwd=repo_root,
            timeout_seconds=self._timeout_seconds,
        )

    def push_branch(self, *, repo_root: str, branch: str, remote: str = "origin") -> None:
        _git(
            ["push", "-u", remote, branch],
            cwd=repo_root,
            timeout_seconds=self._timeout_seconds,
        )

    def create_draft_pr(
        self,
        *,
        repo_root: str,
        title: str,
        body_markdown: str,
        base_branch: str | None = None,
        head_branch: str | None = None,
        labels: list[str] | None = None,
    ) -> DraftPullRequest:
        self.ensure_gh_available(cwd=repo_root)

        head = head_branch or self.current_branch(repo_root=repo_root)

        # Ensure a commit exists for the PR.
        if not self.working_tree_is_clean(repo_root=repo_root):
            self.commit_all(repo_root=repo_root, message=title)

        self.push_branch(repo_root=repo_root, branch=head)

        args = [
            "pr",
            "create",
            "--draft",
            "--title",
            title,
            "--body-file",
            "-",
            "--head",
            head,
        ]
        if base_branch:
            args.extend(["--base", base_branch])
        if labels:
            for label in labels:
                if label:
                    args.extend(["--label", label])

        completed = _gh(
            args,
            cwd=repo_root,
            input_text=body_markdown,
            timeout_seconds=max(self._timeout_seconds, 300.0),
        )

        url = _extract_pr_url((completed.stdout or "") + "\n" + (completed.stderr or ""))
        if not url:
            raise GitHubClientError(
                "Draft PR was created but the URL could not be parsed from `gh` output."
            )
        return DraftPullRequest(url=url)


__all__ = ["DraftPullRequest", "GitHubClient", "GitHubClientError"]
