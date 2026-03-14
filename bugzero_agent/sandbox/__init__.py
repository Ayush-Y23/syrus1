"""
Sandbox package for managing isolated execution environments and git workspaces.

Phase 1 provides a lightweight, filesystem‑based sandbox that can be upgraded
to use real Docker containers without changing the public API.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

from .docker_manager import CommandResult, DockerManager
from .git_manager import GitManager


@dataclass
class SandboxSession:
    """
    High‑level context manager for working with a checked‑out repository.

    Typical usage:

        with SandboxSession.start(repo_url, commit_ref) as sandbox:
            sandbox.run_command(["pytest"])

    All filesystem state is created inside a temporary directory and removed
    during `cleanup()` / context manager exit.
    """

    repo_url: str
    commit_ref: Optional[str]
    repo_path: Path
    work_branch: Optional[str]

    _git: GitManager
    _executor: DockerManager
    _root_dir: Path

    @classmethod
    def start(
        cls,
        repo_url: str,
        commit_ref: Optional[str] = None,
        *,
        work_branch: Optional[str] = None,
        base_dir: Optional[Path] = None,
        git_manager: Optional[GitManager] = None,
        executor: Optional[DockerManager] = None,
    ) -> "SandboxSession":
        """
        Create a new sandbox by cloning the target repository into a temporary
        working directory and (optionally) checking out a specific ref and
        working branch.
        """

        git = git_manager or GitManager()
        exec_backend = executor or DockerManager()

        root_dir = Path(
            tempfile.mkdtemp(prefix="bugzero-sandbox-", dir=str(base_dir) if base_dir else None)
        )
        repo_path = root_dir / "repo"

        clone_result = git.clone_repo(repo_url, repo_path, ref=commit_ref)
        active_ref = clone_result.checked_out_ref

        if work_branch is not None:
            # Use the explicitly requested base ref when provided, otherwise
            # default to the cloned ref (or the default branch).
            base_ref = commit_ref or active_ref
            git.create_or_checkout_branch(repo_path, work_branch, base_ref=base_ref)

        return cls(
            repo_url=repo_url,
            commit_ref=commit_ref,
            repo_path=repo_path,
            work_branch=work_branch,
            _git=git,
            _executor=exec_backend,
            _root_dir=root_dir,
        )

    # Context manager protocol -------------------------------------------------

    def __enter__(self) -> "SandboxSession":  # pragma: no cover - trivial
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - trivial
        self.cleanup()

    # Public API ---------------------------------------------------------------

    def run_command(
        self,
        args: Sequence[str],
        *,
        env: Optional[dict[str, str]] = None,
        timeout_seconds: Optional[float] = None,
        check: bool = False,
    ) -> CommandResult:
        """
        Execute a command inside the sandboxed repository.
        """

        return self._executor.run(
            args,
            workdir=self.repo_path,
            env=env,
            timeout_seconds=timeout_seconds,
            check=check,
        )

    def working_diff(self) -> str:
        """
        Return a unified diff for all uncommitted changes in the sandbox.
        """

        return self._git.working_tree_diff(self.repo_path)

    def diff_against_ref(self, ref: str) -> str:
        """
        Return a unified diff between `ref` and the current working tree.
        """

        return self._git.diff_against_ref(self.repo_path, ref)

    def list_changed_files(self) -> Iterable[str]:
        """
        Return a simple list of paths that differ from the last committed
        state. This is a convenience wrapper that callers may use when
        assembling reports.
        """

        # `git diff --name-only` is cheaper than computing the full diff.
        from .git_manager import GitCommandError  # local import to avoid cycles

        try:
            completed = self._git._run(  # type: ignore[attr-defined]
                ["diff", "--name-only"],
                cwd=self.repo_path,
                check=False,
            )
        except GitCommandError:
            # In the rare event this fails, fall back to an empty list to
            # avoid breaking the resolution pipeline.
            return []

        return [line for line in completed.stdout.splitlines() if line.strip()]

    def cleanup(self) -> None:
        """
        Remove all temporary filesystem state associated with the sandbox.
        """

        shutil.rmtree(self._root_dir, ignore_errors=True)

