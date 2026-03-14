from __future__ import annotations

import textwrap
from pathlib import Path

from bugzero_agent.codebase_analyzer import analyze_codebase
from bugzero_agent.incident_parser.models import IncidentCategory, IncidentPayload, ParsedIncidentFields
from bugzero_agent.orchestrator.context import IncidentContext


def _make_context_with_trace(stack_trace: str) -> IncidentContext:
    payload = IncidentPayload(
        source="test",
        raw={},
        stack_traces=[stack_trace],
    )
    parsed = ParsedIncidentFields(
        stack_traces=[stack_trace],
        category=IncidentCategory.RUNTIME_ERROR,
        category_confidence=0.9,
    )
    return IncidentContext(payload=payload, parsed_fields=parsed)


def _make_context_no_trace() -> IncidentContext:
    payload = IncidentPayload(
        source="test",
        raw={},
        stack_traces=[],
    )
    parsed = ParsedIncidentFields(
        stack_traces=[],
        category=IncidentCategory.LOGIC_BUG,
        category_confidence=0.9,
    )
    return IncidentContext(payload=payload, parsed_fields=parsed)


def test_python_analyzer_produces_diagnosis_from_stack_trace(tmp_path: Path) -> None:
    # Create a simple Python file with an obvious undefined name, and a stack trace
    # that points to it.
    src = tmp_path / "service"
    src.mkdir()
    module = src / "handler.py"
    module.write_text(
        textwrap.dedent(
            """
            def handle():
                return missing_symbol  # noqa: F821
            """
        ),
        encoding="utf-8",
    )

    trace = textwrap.dedent(
        f'''
        Traceback (most recent call last):
          File "{module}", line 2, in handle
            return missing_symbol
        NameError: name 'missing_symbol' is not defined
        '''
    )

    ctx = _make_context_with_trace(trace)
    diagnoses = analyze_codebase(str(tmp_path), ctx)

    assert diagnoses, "Expected at least one diagnosis from the analyzer"
    # The highest-confidence diagnosis should be associated with our handler module.
    top = diagnoses[0]
    assert "handler.py" in top.file_path
    assert top.line_number is not None


def test_python_analyzer_flags_mutable_default_arguments(tmp_path: Path) -> None:
    module = tmp_path / "mod.py"
    module.write_text(
        textwrap.dedent(
            """
            def f(x, cache={}):
                cache[x] = 1
                return cache[x]
            """
        ),
        encoding="utf-8",
    )

    ctx = _make_context_no_trace()
    diagnoses = analyze_codebase(str(tmp_path), ctx)
    assert any(
        d.category == "mutable_default_argument" and d.severity in {"medium", "high"}
        for d in diagnoses
    )


def test_python_analyzer_flags_dynamic_sql_execution(tmp_path: Path) -> None:
    module = tmp_path / "db.py"
    module.write_text(
        textwrap.dedent(
            """
            def q(cursor, user_id):
                cursor.execute(f"SELECT * FROM users WHERE id={user_id}")
            """
        ),
        encoding="utf-8",
    )

    ctx = _make_context_no_trace()
    diagnoses = analyze_codebase(str(tmp_path), ctx)
    assert any(
        d.category == "sql_injection_risk" and d.severity == "high" for d in diagnoses
    )


def test_python_analyzer_flags_dynamic_url_construction(tmp_path: Path) -> None:
    module = tmp_path / "http_client.py"
    module.write_text(
        textwrap.dedent(
            """
            import requests

            def fetch(host, path):
                return requests.get(f"https://{host}/{path}")
            """
        ),
        encoding="utf-8",
    )

    ctx = _make_context_no_trace()
    diagnoses = analyze_codebase(str(tmp_path), ctx)
    assert any(
        d.category == "http_call_issue" and d.severity in {"medium", "high"} for d in diagnoses
    )


def test_python_analyzer_flags_missing_await_in_async(tmp_path: Path) -> None:
    module = tmp_path / "async_mod.py"
    module.write_text(
        textwrap.dedent(
            """
            async def fetch_async():
                return 1

            async def main():
                fetch_async()
            """
        ),
        encoding="utf-8",
    )

    ctx = _make_context_no_trace()
    diagnoses = analyze_codebase(str(tmp_path), ctx)
    assert any(
        d.category == "async_await_misuse" and d.severity == "high" for d in diagnoses
    )
