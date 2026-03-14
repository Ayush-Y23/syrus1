from __future__ import annotations

import textwrap
from pathlib import Path

from bugzero_agent.fix_engine import PythonFixEngine
from bugzero_agent.fix_engine.llm_client import LLMClient
from bugzero_agent.fix_engine.git_adapter import PatchSafetyError
from bugzero_agent.incident_parser.models import IncidentPayload, ParsedIncidentFields, IncidentCategory
from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext


class FakeLLM(LLMClient):
    def __init__(self, diff: str) -> None:
        self._diff = diff
        self.calls = 0

    def propose_patch(
        self,
        *,
        file_path: str,
        original_content: str,
        diagnosis_summary: str,
        incident_summary: str | None = None,
    ) -> str:
        self.calls += 1
        # For the purposes of the tests we ignore the inputs and return a
        # pre‑baked diff.
        return self._diff


def _make_context_for_file(rel_path: str) -> IncidentContext:
    payload = IncidentPayload(
        source="test",
        raw={"summary": "Simple Python incident"},
        stack_traces=[],
    )
    parsed = ParsedIncidentFields(
        category=IncidentCategory.RUNTIME_ERROR,
        category_confidence=0.9,
    )
    diagnosis = DiagnosisRecord(
        file_path=rel_path,
        line_number=1,
        category="undefined_name",
        summary="NameError due to undefined symbol",
        details=None,
        confidence=0.9,
    )
    return IncidentContext(payload=payload, parsed_fields=parsed, diagnoses=[diagnosis])


def _make_context_for_undefined_name(rel_path: str, *, missing_name: str, stack_trace: str) -> IncidentContext:
    payload = IncidentPayload(
        source="test",
        raw={"summary": "NameError incident"},
        stack_traces=[stack_trace],
        error_type="NameError",
        category=IncidentCategory.RUNTIME_ERROR,
    )
    parsed = ParsedIncidentFields(
        category=IncidentCategory.RUNTIME_ERROR,
        category_confidence=0.9,
        stack_traces=[stack_trace],
        error_type="NameError",
        error_type_confidence=0.9,
    )
    diagnosis = DiagnosisRecord(
        file_path=rel_path,
        line_number=1,
        category="undefined_name",
        summary=f"Name '{missing_name}' appears to be used before definition.",
        details=None,
        confidence=0.9,
    )
    return IncidentContext(payload=payload, parsed_fields=parsed, diagnoses=[diagnosis])


def _make_context_for_async_await_misuse(rel_path: str, *, line_number: int) -> IncidentContext:
    payload = IncidentPayload(
        source="test",
        raw={"summary": "Async/await misuse incident"},
        stack_traces=[],
    )
    parsed = ParsedIncidentFields(
        category=IncidentCategory.RUNTIME_ERROR,
        category_confidence=0.9,
    )
    diagnosis = DiagnosisRecord(
        file_path=rel_path,
        line_number=line_number,
        category="async_await_misuse",
        summary="Potential missing await for async call.",
        details=None,
        confidence=0.9,
    )
    return IncidentContext(payload=payload, parsed_fields=parsed, diagnoses=[diagnosis])


def test_python_fix_engine_applies_llm_diff_to_diagnosed_file(tmp_path: Path) -> None:
    repo_root = tmp_path
    src_dir = repo_root / "service"
    src_dir.mkdir()
    module = src_dir / "handler.py"
    module.write_text(
        textwrap.dedent(
            """
            def handle():
                return 1
            """
        ),
        encoding="utf-8",
    )

    original = module.read_text(encoding="utf-8").splitlines(keepends=True)
    patched = [line.replace("1", "2") for line in original]

    # Construct a minimal unified diff for the single file.
    diff_lines = [
        f"--- a/service/handler.py\n",
        f"+++ b/service/handler.py\n",
        "@@ -1,3 +1,3 @@\n",
    ]
    for before, after in zip(original, patched):
        if before == after:
            diff_lines.append(f" {before}")
        else:
            diff_lines.append(f"-{before}")
            diff_lines.append(f"+{after}")
    diff = "".join(diff_lines)

    llm = FakeLLM(diff=diff)
    engine = PythonFixEngine(llm_client=llm)
    context = _make_context_for_file("service/handler.py")

    applied = engine.apply_fix(str(repo_root), context)

    assert applied is not None, "Expected a fix to be applied"
    assert "service/handler.py" in applied.modified_files
    assert context.fix_proposal is not None
    assert llm.calls == 1

    updated = module.read_text(encoding="utf-8")
    assert "return 2" in updated


def test_python_fix_engine_rejects_diff_touching_unrelated_file(tmp_path: Path) -> None:
    repo_root = tmp_path
    src_dir = repo_root / "service"
    src_dir.mkdir()
    module = src_dir / "handler.py"
    module.write_text("value = 1\n", encoding="utf-8")

    # Diff that attempts to modify a different file than the diagnosis target.
    diff = textwrap.dedent(
        """
        --- a/other.py
        +++ b/other.py
        @@ -1,1 +1,1 @@
        -x = 1
        +x = 2
        """
    )

    llm = FakeLLM(diff=diff)
    engine = PythonFixEngine(llm_client=llm)
    context = _make_context_for_file("service/handler.py")

    # The internal guardrails should detect the mismatch and refuse to apply.
    applied = engine.apply_fix(str(repo_root), context)
    assert applied is None


def test_python_fix_engine_blocks_patch_exceeding_guardrails(monkeypatch, tmp_path: Path) -> None:
    repo_root = tmp_path
    src_dir = repo_root / "service"
    src_dir.mkdir()
    module = src_dir / "handler.py"
    module.write_text("value = 1\n", encoding="utf-8")

    # Construct a diff with many lines to exceed the default max_diff_lines.
    body = "\n".join([f"+x{i} = {i}" for i in range(0, 600)])
    diff = textwrap.dedent(
        f"""
        --- a/service/handler.py
        +++ b/service/handler.py
        @@ -1,1 +1,601 @@
        -value = 1
        +value = 1
        {body}
        """
    )

    # Make sure environment guardrails are at defaults (or at least strict).
    monkeypatch.delenv("BUGZERO_MAX_FIX_DIFF_LINES", raising=False)
    monkeypatch.delenv("BUGZERO_MAX_FIX_DIFF_BYTES", raising=False)
    monkeypatch.delenv("BUGZERO_MAX_FIX_FILES", raising=False)

    llm = FakeLLM(diff=diff)
    engine = PythonFixEngine(llm_client=llm)
    context = _make_context_for_file("service/handler.py")

    applied = engine.apply_fix(str(repo_root), context)
    assert applied is None
    assert context.fix_proposal is not None
    assert context.fix_proposal.risk_notes is not None
    assert "Fix guardrails blocked applying this patch" in context.fix_proposal.risk_notes


def test_python_fix_engine_applies_pattern_fix_for_missing_stdlib_import(tmp_path: Path) -> None:
    repo_root = tmp_path
    src_dir = repo_root / "service"
    src_dir.mkdir()
    module = src_dir / "handler.py"
    module.write_text(
        textwrap.dedent(
            """
            def handle():
                return Path("x")
            """
        ).lstrip(),
        encoding="utf-8",
    )

    trace = textwrap.dedent(
        f'''
        Traceback (most recent call last):
          File "{module}", line 2, in handle
            return Path("x")
        NameError: name 'Path' is not defined
        '''
    )
    context = _make_context_for_undefined_name("service/handler.py", missing_name="Path", stack_trace=trace)

    llm = FakeLLM(diff="")  # should not be used
    engine = PythonFixEngine(llm_client=llm)

    applied = engine.apply_fix(str(repo_root), context)

    assert applied is not None
    assert llm.calls == 0
    updated = module.read_text(encoding="utf-8")
    assert "from pathlib import Path" in updated


def test_python_fix_engine_falls_back_to_llm_when_pattern_fix_not_available(tmp_path: Path) -> None:
    repo_root = tmp_path
    src_dir = repo_root / "service"
    src_dir.mkdir()
    module = src_dir / "handler.py"
    module.write_text(
        textwrap.dedent(
            """
            def handle():
                return missing_symbol
            """
        ).lstrip(),
        encoding="utf-8",
    )

    original = module.read_text(encoding="utf-8").splitlines(keepends=True)
    patched = [line.replace("missing_symbol", "1") for line in original]

    diff_lines = [
        "--- a/service/handler.py\n",
        "+++ b/service/handler.py\n",
        "@@ -1,2 +1,2 @@\n",
    ]
    for before, after in zip(original, patched):
        if before == after:
            diff_lines.append(f" {before}")
        else:
            diff_lines.append(f"-{before}")
            diff_lines.append(f"+{after}")
    diff = "".join(diff_lines)

    trace = textwrap.dedent(
        f'''
        Traceback (most recent call last):
          File "{module}", line 2, in handle
            return missing_symbol
        NameError: name 'missing_symbol' is not defined
        '''
    )
    context = _make_context_for_undefined_name(
        "service/handler.py",
        missing_name="missing_symbol",
        stack_trace=trace,
    )

    llm = FakeLLM(diff=diff)
    engine = PythonFixEngine(llm_client=llm)

    applied = engine.apply_fix(str(repo_root), context)

    assert applied is not None
    assert llm.calls == 1
    updated = module.read_text(encoding="utf-8")
    assert "return 1" in updated


def test_python_fix_engine_applies_pattern_fix_for_missing_await_in_async_function(tmp_path: Path) -> None:
    repo_root = tmp_path
    src_dir = repo_root / "service"
    src_dir.mkdir()
    module = src_dir / "handler.py"
    module.write_text(
        textwrap.dedent(
            """
            async def handle(client):
                client.fetch()
            """
        ).lstrip(),
        encoding="utf-8",
    )

    # The async call is on line 2 after lstrip.
    context = _make_context_for_async_await_misuse("service/handler.py", line_number=2)

    llm = FakeLLM(diff="")  # should not be used when pattern fix succeeds
    engine = PythonFixEngine(llm_client=llm)

    applied = engine.apply_fix(str(repo_root), context)

    assert applied is not None
    assert llm.calls == 0
    updated = module.read_text(encoding="utf-8")
    assert "await client.fetch()" in updated
