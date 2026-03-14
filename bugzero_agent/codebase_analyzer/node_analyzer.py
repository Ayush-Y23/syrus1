from __future__ import annotations

from typing import List

from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext

from .models import BaseCodebaseAnalyzer


class NodeCodebaseAnalyzer(BaseCodebaseAnalyzer):
    """Node.js-focused analyzer stub.

    This is intentionally minimal for Phase 1. It exists to keep the dispatcher and
    orchestrator interfaces stable while we iterate on the Python analyzer first.
    """

    def analyze(self, repo_root: str, context: IncidentContext) -> List[DiagnosisRecord]:
        # TODO: Implement Node.js analysis in a later phase.
        return []

