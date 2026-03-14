from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, List, Optional

from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext


class DefectCategory(str, Enum):
    """Diagnosis categories specific to static/code analysis."""

    MISSING_IMPORT = "missing_import"
    UNDEFINED_NAME = "undefined_name"
    DEPRECATED_CALL = "deprecated_call"
    SQL_INJECTION_RISK = "sql_injection_risk"
    HTTP_CALL_ISSUE = "http_call_issue"
    ASYNC_AWAIT_MISUSE = "async_await_misuse"
    MUTABLE_DEFAULT_ARGUMENT = "mutable_default_argument"
    N_PLUS_ONE_QUERY = "n_plus_one_query"
    CONFIG_ERROR = "config_error"
    DJANGO_VIEW_AUTH = "django_view_auth"
    FLASK_SESSION_CONFIG = "flask_session_config"
    UNKNOWN = "unknown"


@dataclass
class StackFrame:
    """Lightweight representation of a single stack frame derived from text traces."""

    file_path: str
    line_number: Optional[int]
    function: Optional[str]
    is_application_code: bool = True


class BaseCodebaseAnalyzer(ABC):
    """Abstract base for language-specific codebase analyzers."""

    @abstractmethod
    def analyze(self, repo_root: str, context: IncidentContext) -> List[DiagnosisRecord]:
        """Analyze the given repository and incident context and return diagnoses."""
        raise NotImplementedError


def extend_context_with_diagnoses(
    context: IncidentContext, diagnoses: Iterable[DiagnosisRecord]
) -> List[DiagnosisRecord]:
    """Append diagnoses to the context and return the updated list.

    This helper centralizes how analyzers contribute to the shared IncidentContext.
    """

    new_items = list(diagnoses)
    if not new_items:
        return context.diagnoses

    context.diagnoses.extend(new_items)
    return context.diagnoses

