from __future__ import annotations

"""
Minimal git helpers used by the sandbox layer.

Phase 1 focuses on a small, explicit surface area:
- clone a repository at a given ref
- create or switch to a working branch
- compute diffs for reporting

All operations are executed via the `git` CLI so that the implementation
remains lightweight and easy to mock in tests.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class GitCommandError(RuntimeError):
    """Raised when an underlying git command fails."""

    def __init__(self, message: str, *, command: str, returncode: int, stderr: str) -> None:
        super().__init__(message)
        self.command = command
        self.returncode = returncode
        self.stderr = stderr


@dataclass(frozen=True)
class GitCloneResult:
    """Metadata describing the outcome of a clone operation."""

    repo_path: Path
    checked_out_ref: Optional[str]


class GitManager:
    """
    Thin wrapper around the `git` command‑line interface.

    The class deliberately keeps state to a minimum; callers are expected to
    pass explicit repository paths into each method so that the behaviour is
    easy to reason about and to test.
    """

    def __init__(self, *, timeout_seconds: float = 300.0) -> None:
        self._timeout_seconds = timeout_seconds

    def _run(
        self,
        args: list[str],
        *,
        cwd: Path,
        check: bool = True,
        timeout: Optional[float] = None,
    ) -> subprocess.CompletedProcess:
        cmd = ["git", *args]
        try:
            completed = subprocess.run(
                cmd,
                cwd=str(cwd),
                check=False,
                capture_output=True,
                timeout=timeout or self._timeout_seconds,
                text=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitCommandError(
                f"git command timed out: {' '.join(cmd)}",
                command=" ".join(cmd),
                returncode=-1,
                stderr=str(exc),
            ) from exc
        except OSError as exc:
            raise GitCommandError(
                f"failed to invoke git: {' '.join(cmd)}",
                command=" ".join(cmd),
                returncode=-1,
                stderr=str(exc),
            ) from exc

        if check and completed.returncode != 0:
            raise GitCommandError(
                f"git command failed with exit code {completed.returncode}: {completed.stderr.strip()}",
                command=" ".join(cmd),
                returncode=completed.returncode,
                stderr=completed.stderr,
            )
        return completed

    def clone_repo(
        self,
        repo_url: str,
        dest: Path,
        *,
        ref: Optional[str] = None,
    ) -> GitCloneResult:
        """
        Clone `repo_url` into the directory `dest`.

        `repo_url` may be a remote URL or a local filesystem path. If `ref`
        is provided, the clone will check out that ref (branch, tag, or
        commit hash) after cloning.
        """

        dest_parent = dest.parent
        dest_parent.mkdir(parents=True, exist_ok=True)

        # We rely on `git clone` to create the destination directory.
        self._run(["clone", repo_url, str(dest)], cwd=dest_parent)

        checked_out_ref: Optional[str] = None
        repo_path = dest

        if ref:
            self._run(["checkout", ref], cwd=repo_path)
            checked_out_ref = ref

        return GitCloneResult(repo_path=repo_path, checked_out_ref=checked_out_ref)

    def create_or_checkout_branch(
        self,
        repo_path: Path,
        branch_name: str,
        *,
        base_ref: Optional[str] = None,
    ) -> None:
        """
        Create (or reset) a local branch and check it out.

        - If `base_ref` is provided, the branch will be based on that ref.
        - If the branch already exists, it will be moved to `base_ref` when
          provided, mirroring `git checkout -B`.
        """

        args: list[str]
        if base_ref:
            args = ["checkout", "-B", branch_name, base_ref]
        else:
            # `-B` also works without `base_ref`, but we keep the intent
            # explicit for readability.
            args = ["checkout", "-B", branch_name]

        self._run(args, cwd=repo_path)

    def working_tree_diff(self, repo_path: Path) -> str:
        """
        Return the diff for uncommitted changes in the working tree.

        This is intended for inclusion in resolution reports and logging,
        not for patch application (which is handled by `git_adapter`).
        """

        completed = self._run(["diff"], cwd=repo_path, check=False)
        return completed.stdout

    def diff_against_ref(self, repo_path: Path, ref: str) -> str:
        """
        Return the diff between `ref` and the current working tree.
        """

        completed = self._run(["diff", ref], cwd=repo_path, check=False)
        return completed.stdout

