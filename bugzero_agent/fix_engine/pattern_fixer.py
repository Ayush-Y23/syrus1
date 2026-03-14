from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass
from typing import Optional

from bugzero_agent.orchestrator.context import DiagnosisRecord, FixProposal, IncidentContext


@dataclass(frozen=True)
class PatternFix:
    description: str
    target_file: str
    diff: str
    risk_notes: Optional[str] = None


_NAME_IN_SUMMARY_RE = re.compile(r"Name\s+'(?P<name>[A-Za-z_][A-Za-z0-9_]*)'\s+appears")
_NAMEERROR_RE = re.compile(r"NameError:\s+name\s+'(?P<name>[A-Za-z_][A-Za-z0-9_]*)'\s+is\s+not\s+defined")


_SYMBOL_IMPORTS: dict[str, str] = {
    # stdlib "modules"
    "json": "import json",
    "re": "import re",
    "math": "import math",
    "os": "import os",
    "sys": "import sys",
    "time": "import time",
    "pathlib": "import pathlib",
    "logging": "import logging",
    "itertools": "import itertools",
    "functools": "import functools",
    "subprocess": "import subprocess",
    "typing": "import typing",
    # stdlib "symbols"
    "Path": "from pathlib import Path",
    "datetime": "from datetime import datetime",
    "timedelta": "from datetime import timedelta",
    "date": "from datetime import date",
    "UUID": "from uuid import UUID",
    "dataclass": "from dataclasses import dataclass",
    "field": "from dataclasses import field",
    # typing helpers commonly missing in quick scripts
    "Any": "from typing import Any",
    "Dict": "from typing import Dict",
    "List": "from typing import List",
    "Optional": "from typing import Optional",
    "Tuple": "from typing import Tuple",
    "Set": "from typing import Set",
}


def _extract_undefined_name(context: IncidentContext, diagnosis: DiagnosisRecord) -> Optional[str]:
    m = _NAME_IN_SUMMARY_RE.search(diagnosis.summary or "")
    if m:
        return m.group("name")

    for trace in context.payload.stack_traces:
        m = _NAMEERROR_RE.search(trace)
        if m:
            return m.group("name")

    if context.parsed_fields is not None:
        for trace in context.parsed_fields.stack_traces:
            m = _NAMEERROR_RE.search(trace)
            if m:
                return m.group("name")

    return None


def _has_any_import_line(source: str, import_line: str) -> bool:
    # Keep it intentionally simple: match exact import statement ignoring leading whitespace.
    needle = import_line.strip()
    for line in source.splitlines():
        if line.strip() == needle:
            return True
    return False


def _insert_import(source: str, import_line: str) -> str:
    lines = source.splitlines(keepends=True)
    if not lines:
        return f"{import_line}\n"

    insert_at = 0

    # Preserve shebang.
    if lines and lines[0].startswith("#!"):
        insert_at = 1

    # Preserve module docstring (best-effort).
    idx = insert_at
    while idx < len(lines) and lines[idx].strip() == "":
        idx += 1
    if idx < len(lines) and (lines[idx].lstrip().startswith('"""') or lines[idx].lstrip().startswith("'''")):
        quote = '"""' if '"""' in lines[idx] else "'''"
        # If single-line docstring, just skip it.
        if lines[idx].count(quote) >= 2:
            idx += 1
        else:
            idx += 1
            while idx < len(lines) and quote not in lines[idx]:
                idx += 1
            if idx < len(lines):
                idx += 1
        insert_at = idx

    # Keep __future__ imports at the very top.
    idx = insert_at
    while idx < len(lines) and lines[idx].strip() == "":
        idx += 1
    while idx < len(lines) and lines[idx].startswith("from __future__ import"):
        idx += 1
    insert_at = max(insert_at, idx)

    # Place after initial import block if present.
    idx = insert_at
    while idx < len(lines) and (lines[idx].strip() == "" or lines[idx].lstrip().startswith(("import ", "from "))):
        idx += 1
    insert_at = idx if idx > insert_at else insert_at

    prefix = "" if insert_at == 0 or lines[insert_at - 1].endswith("\n") else "\n"
    new_line = f"{prefix}{import_line}\n"
    lines.insert(insert_at, new_line)
    return "".join(lines)


def _unified_diff(*, file_path: str, before: str, after: str) -> str:
    # Use splitlines() (no keepends) so difflib doesn't embed newlines into each
    # diff line; `git apply` expects newline-terminated diff records.
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    diff = difflib.unified_diff(
        before_lines,
        after_lines,
        fromfile=f"a/{file_path}",
        tofile=f"b/{file_path}",
        lineterm="",
    )
    return "\n".join(diff) + "\n"


def _add_missing_await_for_async_call(original_content: str, diagnosis: DiagnosisRecord) -> Optional[str]:
    """
    Insert an `await` for a likely-misused async call.

    This uses AST coordinates to keep the change minimal and deterministic, and
    only touches a single expression statement within an async function.
    """

    try:
        tree = ast.parse(original_content)
    except SyntaxError:
        return None

    target_lineno = diagnosis.line_number
    candidate: Optional[tuple[int, int]] = None

    class _Visitor(ast.NodeVisitor):
        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # type: ignore[override]
            nonlocal candidate
            for stmt in node.body:
                if not isinstance(stmt, ast.Expr):
                    continue
                # Already awaited (Expr(value=Await(...))) – leave to LLM.
                if isinstance(stmt.value, ast.Await):
                    continue
                if not isinstance(stmt.value, ast.Call):
                    continue
                lineno = getattr(stmt, "lineno", None)
                col = getattr(stmt, "col_offset", None)
                if lineno is None or col is None:
                    continue
                if target_lineno is not None and lineno != target_lineno:
                    continue
                candidate = (lineno, col)
                return

    _Visitor().visit(tree)

    if candidate is None:
        return None

    lineno, col = candidate
    lines = original_content.splitlines(keepends=True)
    if lineno <= 0 or lineno > len(lines):
        return None

    line = lines[lineno - 1]
    # Avoid double-inserting if the text already contains `await` at or before the call.
    prefix = line[:col]
    suffix = line[col:]
    if "await " in suffix[:5]:
        return None

    lines[lineno - 1] = f"{prefix}await {suffix}"
    return "".join(lines)


def propose_pattern_fix(
    *,
    context: IncidentContext,
    diagnosis: DiagnosisRecord,
    file_path: str,
    original_content: str,
) -> Optional[PatternFix]:
    """
    Attempt deterministic fixes for a small set of common, low-risk issues.

    Currently supported patterns:
    - "undefined name"/"missing import" mapped to a known stdlib/typing import.
    - Async call likely missing an `await` (within an async function).
    """

    if diagnosis.category in {"undefined_name", "missing_import"}:
        missing_name = _extract_undefined_name(context, diagnosis)
        if not missing_name:
            return None

        import_line = _SYMBOL_IMPORTS.get(missing_name)
        if not import_line:
            return None

        if _has_any_import_line(original_content, import_line):
            return None

        patched = _insert_import(original_content, import_line)
        if patched == original_content:
            return None

        diff = _unified_diff(file_path=file_path, before=original_content, after=patched)
        return PatternFix(
            description=f"Pattern-based fix: add missing import for '{missing_name}'.",
            target_file=file_path,
            diff=diff,
            risk_notes="Deterministic fix applied: inserted a single import statement.",
        )

    if diagnosis.category == "async_await_misuse":
        patched = _add_missing_await_for_async_call(original_content, diagnosis)
        if patched is None or patched == original_content:
            return None

        diff = _unified_diff(file_path=file_path, before=original_content, after=patched)
        return PatternFix(
            description="Pattern-based fix: add missing 'await' to async call.",
            target_file=file_path,
            diff=diff,
            risk_notes="Deterministic fix applied: inserted 'await' for a call expression in an async function.",
        )

    return None


def to_fix_proposal(fix: PatternFix) -> FixProposal:
    return FixProposal(
        description=fix.description,
        target_files=[fix.target_file],
        diff=fix.diff,
        risk_notes=fix.risk_notes,
    )

