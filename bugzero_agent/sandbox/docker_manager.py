from __future__ import annotations

"""
Execution backend for sandboxed commands.

Phase 1 intentionally avoids hard dependencies on Docker while still providing
an abstraction boundary that can be swapped for a real container‑based
implementation later. For now, commands are executed directly on the host
machine within the checked‑out repository directory.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Sequence


@dataclass(frozen=True)
class CommandResult:
    """Represents the outcome of running a command inside the sandbox."""

    args: Sequence[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def succeeded(self) -> bool:
        return self.returncode == 0


class CommandExecutionError(RuntimeError):
    """Raised when a sandbox command fails and `check=True` is requested."""

    def __init__(self, message: str, *, result: CommandResult) -> None:
        super().__init__(message)
        self.result = result


class DockerManager:
    """
    Phase‑1 execution backend.

    Despite the name, this class currently executes commands directly on the
    host. The API is designed so that a drop‑in Docker implementation can be
    added later without changing callers.
    """

    def __init__(self, *, default_timeout_seconds: float = 600.0) -> None:
        self._default_timeout_seconds = default_timeout_seconds

    def run(
        self,
        args: Sequence[str],
        *,
        workdir: Path,
        env: Optional[Mapping[str, str]] = None,
        timeout_seconds: Optional[float] = None,
        check: bool = False,
    ) -> CommandResult:
        """
        Execute `args` inside the given working directory.

        The command is run using `subprocess.run` with stdout/stderr captured
        for logging and reporting. If `check` is True and the command exits
        with a non‑zero status, `CommandExecutionError` is raised.
        """

        try:
            completed = subprocess.run(
                list(args),
                cwd=str(workdir),
                env=dict(env) if env is not None else None,
                capture_output=True,
                text=True,
                timeout=timeout_seconds or self._default_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            result = CommandResult(
                args=list(args),
                returncode=-1,
                stdout=exc.stdout or "",
                stderr=(exc.stderr or "") + "\nCommand timed out.",
            )
            if check:
                raise CommandExecutionError("Sandbox command timed out", result=result) from exc
            return result
        except OSError as exc:
            result = CommandResult(
                args=list(args),
                returncode=-1,
                stdout="",
                stderr=str(exc),
            )
            if check:
                raise CommandExecutionError("Failed to execute sandbox command", result=result) from exc
            return result

        result = CommandResult(
            args=list(args),
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )

        if check and completed.returncode != 0:
            raise CommandExecutionError(
                f"Sandbox command failed with exit code {completed.returncode}", result=result
            )

        return result

