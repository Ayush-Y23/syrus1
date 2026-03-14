from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Iterable, List, Optional, Set, Tuple


class PatchSafetyError(Exception):
    """Raised when a diff attempts to touch disallowed or unsafe paths."""


class PatchApplicationError(Exception):
    """Raised when `git apply` fails to apply an otherwise‑valid diff."""


@dataclass(frozen=True)
class FixGuardrails:
    """
    Configurable safety limits for applying LLM-generated diffs.

    These limits reduce blast radius by constraining the scale of automated
    changes. They do not prove correctness.
    """

    max_modified_files: int = 1
    max_diff_bytes: int = 24_000
    max_diff_lines: int = 400

    @classmethod
    def from_env(
        cls,
        *,
        default_max_modified_files: int | None = None,
        default_max_diff_bytes: int | None = None,
        default_max_diff_lines: int | None = None,
    ) -> "FixGuardrails":
        def _read_int(name: str, default: int) -> int:
            raw = os.environ.get(name)
            if raw is None or not str(raw).strip():
                return default
            try:
                value = int(str(raw).strip())
            except ValueError:
                return default
            if value < 0:
                return default
            return value

        files_default = default_max_modified_files if default_max_modified_files is not None else cls.max_modified_files
        bytes_default = default_max_diff_bytes if default_max_diff_bytes is not None else cls.max_diff_bytes
        lines_default = default_max_diff_lines if default_max_diff_lines is not None else cls.max_diff_lines

        return cls(
            max_modified_files=_read_int("BUGZERO_MAX_FIX_FILES", files_default),
            max_diff_bytes=_read_int("BUGZERO_MAX_FIX_DIFF_BYTES", bytes_default),
            max_diff_lines=_read_int("BUGZERO_MAX_FIX_DIFF_LINES", lines_default),
        )


def _extract_touched_files_from_diff(diff: str) -> List[str]:
    """
    Return a list of file paths mentioned in the diff's `+++` headers.

    Only non `/dev/null` paths are returned; prefixes such as `a/` and `b/`
    are stripped to yield repository‑relative paths using POSIX separators.
    """

    files: List[str] = []
    for line in diff.splitlines():
        if not line.startswith("+++ "):
            continue

        # Line format is typically: +++ a/path/to/file or +++ b/path/to/file
        _, path = line.split(" ", 1)
        path = path.strip()
        if path == "/dev/null":
            # Deleted files are not currently supported in the MVP.
            continue

        # Drop leading a/ or b/ prefixes if present.
        if path.startswith("a/") or path.startswith("b/"):
            path = path[2:]

        # Normalise to a POSIX‑style relative path.
        norm = str(PurePosixPath(path))
        files.append(norm)

    return files


def diff_stats(diff: str) -> Tuple[List[str], int, int]:
    """
    Compute basic stats for a unified diff.

    Returns (touched_files, diff_lines, diff_bytes).
    """

    touched = _extract_touched_files_from_diff(diff)
    diff_lines = len(diff.splitlines())
    diff_bytes = len(diff.encode("utf-8", errors="ignore"))
    return touched, diff_lines, diff_bytes


def evaluate_guardrails(diff: str, guardrails: FixGuardrails) -> List[str]:
    """
    Return a list of guardrail violation messages for the given diff.

    An empty list means the diff is within configured limits.
    """

    touched, diff_lines, diff_bytes = diff_stats(diff)
    unique_files = sorted(set(touched))

    violations: List[str] = []
    if guardrails.max_modified_files and len(unique_files) > guardrails.max_modified_files:
        violations.append(
            "Modified files limit exceeded: "
            f"{len(unique_files)} > {guardrails.max_modified_files} "
            f"(files={unique_files!r})"
        )
    if guardrails.max_diff_lines and diff_lines > guardrails.max_diff_lines:
        violations.append(f"Diff line limit exceeded: {diff_lines} > {guardrails.max_diff_lines}")
    if guardrails.max_diff_bytes and diff_bytes > guardrails.max_diff_bytes:
        violations.append(
            f"Diff size limit exceeded: {diff_bytes} > {guardrails.max_diff_bytes} bytes"
        )

    return violations


def _ensure_safe_paths(paths: Iterable[str], allowed_files: Optional[Set[str]] = None) -> List[str]:
    """
    Validate that all paths are repository‑relative and, if provided, within
    the `allowed_files` set.
    """

    safe_paths: List[str] = []
    for path in paths:
        if not path or path.startswith("/") or path.startswith("\\"):
            raise PatchSafetyError(f"Refusing to apply patch to absolute path: {path!r}")
        if ".." in path.split("/"):
            raise PatchSafetyError(f"Refusing to apply patch to parent‑relative path: {path!r}")

        if allowed_files is not None and path not in allowed_files:
            raise PatchSafetyError(
                f"Patch attempts to touch disallowed file {path!r} (allowed: {sorted(allowed_files)!r})"
            )

        safe_paths.append(path)

    return safe_paths


def apply_diff(
    repo_root: str,
    diff: str,
    *,
    allowed_files: Optional[Iterable[str]] = None,
) -> List[str]:
    """
    Apply a unified diff to the working tree at `repo_root` using `git apply`.

    The function enforces basic guardrails:
    - Rejects patches that reference absolute or parent‑relative paths.
    - Optionally restricts modifications to a whitelist of `allowed_files`.

    Returns the list of repository‑relative files that were touched by the diff.
    """

    touched = _extract_touched_files_from_diff(diff)
    if not touched:
        raise PatchSafetyError("Diff does not appear to modify any files.")

    allowed_set: Optional[Set[str]]
    if allowed_files is not None:
        allowed_set = {str(PurePosixPath(p)) for p in allowed_files}
    else:
        allowed_set = None

    safe_paths = _ensure_safe_paths(touched, allowed_set)

    try:
        completed = subprocess.run(
            ["git", "apply", "--whitespace=nowarn", "-"],
            input=diff.encode("utf-8"),
            cwd=repo_root,
            check=False,
            capture_output=True,
        )
    except OSError as exc:  # e.g. git not installed
        raise PatchApplicationError(f"Failed to invoke git apply: {exc}") from exc

    if completed.returncode != 0:
        raise PatchApplicationError(
            "git apply failed with exit code "
            f"{completed.returncode}: {completed.stderr.decode('utf-8', errors='ignore')}"
        )

    return safe_paths

