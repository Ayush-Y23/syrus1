"""
Codebase analysis package for deriving diagnosis records from source code.

The public entrypoint for most callers is `analyze_codebase`, which selects an
appropriate language-specific analyzer (currently Python-focused with a Node.js
stub) and returns/augments `DiagnosisRecord` instances on the shared
`IncidentContext`.
"""

from .dispatcher import analyze_codebase
from .models import BaseCodebaseAnalyzer, DefectCategory, StackFrame
from .python_analyzer import PythonCodebaseAnalyzer
from .node_analyzer import NodeCodebaseAnalyzer

__all__ = [
    "analyze_codebase",
    "BaseCodebaseAnalyzer",
    "DefectCategory",
    "StackFrame",
    "PythonCodebaseAnalyzer",
    "NodeCodebaseAnalyzer",
]
