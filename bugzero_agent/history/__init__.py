from __future__ import annotations

"""
Run history storage for BugZero Agent.

This package currently provides a simple filesystem-based implementation that
persists one JSON file per run in a `runs/` directory. The interface is kept
small so it can be extended to support alternative backends such as SQLite in
the future without changing callers.
"""

from .store import RunHistoryStore, create_default_store_for_repo
from .analytics import AnalyticsSummary, compute_analytics

__all__ = [
    "RunHistoryStore",
    "create_default_store_for_repo",
    "AnalyticsSummary",
    "compute_analytics",
]

