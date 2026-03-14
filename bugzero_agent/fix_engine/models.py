from __future__ import annotations

from dataclasses import dataclass
from typing import List

from bugzero_agent.orchestrator.context import FixProposal


@dataclass
class AppliedFix:
    """
    Lightweight record describing a fix that was successfully applied.

    This complements the higher‑level `FixProposal` model by recording concrete
    implementation details such as which files were actually modified on disk.
    """

    proposal: FixProposal
    modified_files: List[str]

