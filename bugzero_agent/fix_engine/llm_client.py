from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional


class LLMClient(ABC):
    """
    Abstraction over the underlying large language model used for code fixes.

    The Fix Engine relies on this interface to remain agnostic to the concrete
    provider (Cursor, OpenAI, local model, etc.) and to make unit testing
    straightforward by injecting a fake implementation.
    """

    @abstractmethod
    def propose_patch(
        self,
        *,
        file_path: str,
        original_content: str,
        diagnosis_summary: str,
        incident_summary: Optional[str] = None,
    ) -> str:
        """
        Propose a unified diff that amends `file_path` to address the diagnosis.

        The returned string MUST be a valid unified diff that can be consumed by
        `git apply`, and all hunks should target the same `file_path`. Callers
        are responsible for constraining which files are ultimately allowed to
        change before applying the patch.
        """

