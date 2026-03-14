"""
Fix engine package for generating and applying code changes to address incidents.

The public entrypoint for most callers in Phase 1 is the Python‑focused
`PythonFixEngine`, which uses an `LLMClient` abstraction to propose minimal
unified diffs and applies them to a checked‑out repository via `git apply`.
"""

from .git_adapter import PatchApplicationError, PatchSafetyError, apply_diff
from .llm_client import LLMClient
from .models import AppliedFix
from .python_fixer import PythonFixEngine

__all__ = [
    "LLMClient",
    "AppliedFix",
    "PythonFixEngine",
    "apply_diff",
    "PatchSafetyError",
    "PatchApplicationError",
]
