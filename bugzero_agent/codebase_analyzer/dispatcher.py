from __future__ import annotations

import os
from typing import List

from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext

from .models import BaseCodebaseAnalyzer, extend_context_with_diagnoses
from .node_analyzer import NodeCodebaseAnalyzer
from .python_analyzer import PythonCodebaseAnalyzer


def _detect_language(repo_root: str) -> str:
    """Rudimentary language detection based on repo contents."""

    has_py = False
    has_node = False

    for root, _dirs, files in os.walk(repo_root):
        for f in files:
            if f.endswith(".py"):
                has_py = True
            if f == "package.json":
                has_node = True
        if has_py and has_node:
            break

    if has_py:
        return "python"
    if has_node:
        return "node"
    return "unknown"


def _get_analyzer_for_repo(repo_root: str) -> BaseCodebaseAnalyzer:
    lang = _detect_language(repo_root)
    if lang == "python":
        return PythonCodebaseAnalyzer()
    if lang == "node":
        return NodeCodebaseAnalyzer()
    # Default to Python for now; many incident flows will be Python-first.
    return PythonCodebaseAnalyzer()


def analyze_codebase(repo_root: str, context: IncidentContext) -> List[DiagnosisRecord]:
    """Entry point used by the orchestrator to run static analysis.

    This function selects an appropriate language-specific analyzer for the given
    repository root, executes it, and merges the resulting diagnoses into the
    shared IncidentContext.
    """

    analyzer = _get_analyzer_for_repo(repo_root)
    diagnoses = analyzer.analyze(repo_root, context)
    return extend_context_with_diagnoses(context, diagnoses)

