"""
Reporting package for assembling and rendering incident resolution reports.
"""

from __future__ import annotations

from bugzero_agent.orchestrator.context import ResolutionReport

from .markdown_renderer import render_markdown

__all__ = ["ResolutionReport", "render_markdown"]

