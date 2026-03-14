from __future__ import annotations

import ast
import os
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from bugzero_agent.config import load_config_for_repo
from bugzero_agent.incident_parser.models import IncidentCategory
from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext

from .models import BaseCodebaseAnalyzer, DefectCategory, StackFrame


_TRACE_FILE_RE = re.compile(
    r'^\s*File "(.+?)", line (\d+), in (.+)$',
)


class PythonCodebaseAnalyzer(BaseCodebaseAnalyzer):
    """Python-focused implementation of the codebase analyzer.

    Responsibilities:
    - Parse Python stack traces from the incident context and map them to files in repo_root.
    - Run lightweight AST-based heuristics to detect common issues (undefined names,
      suspicious SQL string interpolation, N+1 style loops, etc.).
    - Combine these signals into DiagnosisRecord instances ranked by confidence.
    """

    def analyze(self, repo_root: str, context: IncidentContext) -> List[DiagnosisRecord]:
        stack_frames = self._extract_stack_frames(context)
        file_hits = self._map_frames_to_repo_files(repo_root, stack_frames)
        stack_hit_paths = {repo_path for _frame, repo_path in file_hits}

        incident_category: Optional[IncidentCategory] = None
        if context.parsed_fields is not None:
            incident_category = context.parsed_fields.category
        elif context.payload.category is not None:
            incident_category = context.payload.category

        diagnoses: List[DiagnosisRecord] = []

        # 1. Stack-trace driven diagnoses.
        for rank, (frame, repo_path) in enumerate(file_hits):
            base_confidence = max(0.5, 0.9 - 0.1 * rank)  # top frame gets highest confidence
            severity = "high" if rank == 0 else "medium"
            if incident_category == IncidentCategory.RUNTIME_ERROR:
                base_confidence += 0.05
            diagnoses.append(
                DiagnosisRecord(
                    file_path=repo_path,
                    line_number=frame.line_number,
                    category=DefectCategory.UNKNOWN.value,
                    severity=severity,
                    summary=f"Stack trace points to {repo_path}:{frame.line_number or '?'}",
                    details=f"Frame in function {frame.function!r} mapped from incident stack trace.",
                    confidence=self._clamp_confidence(
                        base_confidence + self._severity_bonus(severity)
                    ),
                )
            )

        # 2. AST-based diagnostics for Python files under repo_root.
        config = load_config_for_repo(repo_root)
        ast_diagnoses = list(
            self._run_ast_heuristics(
                repo_root,
                context,
                file_hits,
                ignore_paths=config.analysis.ignore_paths,
            )
        )
        diagnoses.extend(ast_diagnoses)

        # De-duplicate by (file_path, line_number, category, summary).
        seen: Set[Tuple[Optional[int], str, str, str]] = set()
        unique: List[DiagnosisRecord] = []
        for d in diagnoses:
            key = (d.line_number, d.file_path, d.category, d.summary)
            if key in seen:
                continue
            seen.add(key)
            unique.append(d)

        # Sort by an adjusted confidence that incorporates severity, incident category,
        # and proximity to the stack trace.
        unique.sort(
            key=lambda d: self._rank_score(d, incident_category, stack_hit_paths),
            reverse=True,
        )
        return unique

    # --- Stack trace handling -------------------------------------------------

    def _extract_stack_frames(self, context: IncidentContext) -> List[StackFrame]:
        """Parse Python stack trace strings into StackFrame objects."""

        traces: Iterable[str] = []
        if context.parsed_fields and context.parsed_fields.stack_traces:
            traces = context.parsed_fields.stack_traces
        elif context.payload.stack_traces:
            traces = context.payload.stack_traces

        frames: List[StackFrame] = []
        for trace in traces:
            for line in trace.splitlines():
                m = _TRACE_FILE_RE.match(line.strip())
                if not m:
                    continue
                file_path, line_no_str, func = m.groups()
                try:
                    line_no = int(line_no_str)
                except ValueError:
                    line_no = None
                frames.append(
                    StackFrame(
                        file_path=file_path,
                        line_number=line_no,
                        function=func.strip() or None,
                        is_application_code=True,
                    )
                )
        return frames

    def _map_frames_to_repo_files(
        self, repo_root: str, frames: Iterable[StackFrame]
    ) -> List[Tuple[StackFrame, str]]:
        """Best-effort mapping from frame file paths to files under repo_root."""

        if not frames:
            return []

        repo_root = os.path.abspath(repo_root)
        by_basename: Dict[str, List[str]] = {}
        for root, _dirs, files in os.walk(repo_root):
            for f in files:
                if not f.endswith(".py"):
                    continue
                by_basename.setdefault(f, []).append(os.path.join(root, f))

        results: List[Tuple[StackFrame, str]] = []
        for frame in frames:
            candidate = self._map_single_frame(repo_root, by_basename, frame)
            if candidate is not None:
                results.append((frame, candidate))
        return results

    def _map_single_frame(
        self,
        repo_root: str,
        by_basename: Dict[str, List[str]],
        frame: StackFrame,
    ) -> Optional[str]:
        raw_path = frame.file_path
        if not raw_path:
            return None

        # Direct path under repo_root.
        abs_raw = os.path.abspath(raw_path)
        if abs_raw.startswith(repo_root) and os.path.isfile(abs_raw):
            return os.path.relpath(abs_raw, repo_root)

        basename = os.path.basename(raw_path)
        candidates = by_basename.get(basename)
        if not candidates:
            return None

        if len(candidates) == 1:
            return os.path.relpath(candidates[0], repo_root)

        # Disambiguate using package-like segments if present.
        parts = [p for p in raw_path.replace("\\", "/").split("/") if p]
        for c in candidates:
            if all(part in c.replace("\\", "/").split("/") for part in parts[-3:]):
                return os.path.relpath(c, repo_root)

        # Fallback: first candidate.
        return os.path.relpath(candidates[0], repo_root)

    # --- AST heuristics -------------------------------------------------------

    def _run_ast_heuristics(
        self,
        repo_root: str,
        context: IncidentContext,
        prioritized_files: Iterable[Tuple[StackFrame, str]],
        ignore_paths: Sequence[str] | None = None,
    ) -> Iterable[DiagnosisRecord]:
        """Run AST analyses focused on likely-relevant files first."""

        prioritized_paths = {os.path.join(repo_root, p) for _frame, p in prioritized_files}
        incident_category: Optional[IncidentCategory] = None
        if context.parsed_fields is not None:
            incident_category = context.parsed_fields.category

        # Walk all .py files, but visit prioritized ones first and honour ignore paths.
        all_py_files: List[str] = []

        def _is_ignored(path: str) -> bool:
            if not ignore_paths:
                return False
            rel = os.path.relpath(path, repo_root).replace("\\", "/")
            for pattern in ignore_paths:
                if not pattern:
                    continue
                pat = pattern.replace("\\", "/")
                if pat.endswith("/"):
                    pat = pat[:-1]
                if not pat:
                    continue
                if rel == pat or rel.startswith(pat + "/") or ("/" + pat + "/") in ("/" + rel + "/"):
                    return True
            return False

        for root, _dirs, files in os.walk(repo_root):
            for f in files:
                if not f.endswith(".py"):
                    continue
                path = os.path.join(root, f)
                if _is_ignored(path):
                    continue
                all_py_files.append(path)

        def sort_key(path: str) -> int:
            return 0 if path in prioritized_paths else 1

        for path in sorted(all_py_files, key=sort_key):
            rel_path = os.path.relpath(path, repo_root)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    source = f.read()
            except (OSError, UnicodeDecodeError):
                continue

            try:
                tree = ast.parse(source, filename=rel_path)
            except SyntaxError:
                # Syntax error itself may be the root cause.
                yield DiagnosisRecord(
                    file_path=rel_path,
                    line_number=None,
                    category=DefectCategory.CONFIG_ERROR.value,
                    severity="high",
                    summary=f"Syntax error while parsing {rel_path}",
                    details="The file could not be parsed as valid Python; this may indicate a bad deploy or merge.",
                    confidence=0.7,
                )
                continue

            framework_hints = self._detect_framework_hints(tree)

            yield from self._diagnose_undefined_names(tree, rel_path, incident_category)
            yield from self._diagnose_sql_injection(tree, rel_path, incident_category)
            yield from self._diagnose_http_call_issues(tree, rel_path, incident_category)
            yield from self._diagnose_n_plus_one(tree, rel_path, incident_category)
            yield from self._diagnose_mutable_default_arguments(tree, rel_path, incident_category)
            yield from self._diagnose_async_await_misuse(tree, rel_path, incident_category)
            yield from self._diagnose_framework_specific_issues(
                tree, rel_path, incident_category, framework_hints
            )

    def _clamp_confidence(self, value: float) -> float:
        if value < 0.0:
            return 0.0
        if value > 1.0:
            return 1.0
        return value

    def _rank_score(
        self,
        diagnosis: DiagnosisRecord,
        incident_category: Optional[IncidentCategory],
        stack_hit_paths: Set[str],
    ) -> float:
        """Combine confidence with additional signals to rank diagnoses.

        This remains a heuristic score (0–1) but prefers:
        - Findings in files that appear in the stack trace.
        - Categories that align with the high-level incident category.
        - High-severity and framework-aware findings.
        """
        score = diagnosis.confidence

        # Prefer files that appear directly in the incident stack trace.
        if diagnosis.file_path in stack_hit_paths:
            score += 0.1

        # Small bonus for higher severity.
        if diagnosis.severity == "high":
            score += 0.05
        elif diagnosis.severity == "medium":
            score += 0.02

        # Align with coarse incident category when available.
        if incident_category is not None:
            if incident_category == IncidentCategory.RUNTIME_ERROR and diagnosis.category in {
                DefectCategory.UNDEFINED_NAME.value,
                DefectCategory.CONFIG_ERROR.value,
                DefectCategory.ASYNC_AWAIT_MISUSE.value,
            }:
                score += 0.08
            elif incident_category == IncidentCategory.LOGIC_BUG and diagnosis.category in {
                DefectCategory.HTTP_CALL_ISSUE.value,
                DefectCategory.MUTABLE_DEFAULT_ARGUMENT.value,
                DefectCategory.N_PLUS_ONE_QUERY.value,
            }:
                score += 0.06

        # Slightly prioritise framework-aware findings.
        if diagnosis.category in {
            DefectCategory.DJANGO_VIEW_AUTH.value,
            DefectCategory.FLASK_SESSION_CONFIG.value,
        }:
            score += 0.05

        return self._clamp_confidence(score)

    def _severity_bonus(self, severity: Optional[str]) -> float:
        if severity == "high":
            return 0.15
        if severity == "medium":
            return 0.05
        return 0.0

    def _detect_framework_hints(self, tree: ast.AST) -> Dict[str, bool]:
        """Best-effort detection of popular Python web frameworks in a module."""

        hints = {"django": False, "flask": False, "fastapi": False}

        class ImportVisitor(ast.NodeVisitor):
            def visit_Import(self, node: ast.Import) -> None:  # type: ignore[override]
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root == "django":
                        hints["django"] = True
                    elif root == "flask":
                        hints["flask"] = True
                    elif root == "fastapi":
                        hints["fastapi"] = True

            def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # type: ignore[override]
                if not node.module:
                    return
                root = node.module.split(".")[0]
                if root == "django":
                    hints["django"] = True
                elif root == "flask":
                    hints["flask"] = True
                elif root == "fastapi":
                    hints["fastapi"] = True

        ImportVisitor().visit(tree)
        return hints

    def _diagnose_undefined_names(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
    ) -> Iterable[DiagnosisRecord]:
        defined: Set[str] = set()
        builtins: Set[str] = set(dir(__builtins__))  # type: ignore[arg-type]
        undefined_uses: Dict[str, int] = {}

        class NameVisitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                defined.add(node.name)
                for arg in node.args.args + node.args.posonlyargs + node.args.kwonlyargs:
                    defined.add(arg.arg)
                if node.args.vararg:
                    defined.add(node.args.vararg.arg)
                if node.args.kwarg:
                    defined.add(node.args.kwarg.arg)
                self.generic_visit(node)

            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # type: ignore[override]
                self.visit_FunctionDef(node)  # type: ignore[arg-type]

            def visit_ClassDef(self, node: ast.ClassDef) -> None:
                defined.add(node.name)
                self.generic_visit(node)

            def visit_Import(self, node: ast.Import) -> None:
                for alias in node.names:
                    defined.add(alias.asname or alias.name.split(".")[0])

            def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
                for alias in node.names:
                    defined.add(alias.asname or alias.name)

            def visit_Assign(self, node: ast.Assign) -> None:
                for target in node.targets:
                    self._mark_target(target)
                self.generic_visit(node)

            def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
                if node.target is not None:
                    self._mark_target(node.target)
                self.generic_visit(node)

            def visit_For(self, node: ast.For) -> None:
                self._mark_target(node.target)
                self.generic_visit(node)

            def visit_With(self, node: ast.With) -> None:
                for item in node.items:
                    if item.optional_vars is not None:
                        self._mark_target(item.optional_vars)
                self.generic_visit(node)

            def _mark_target(self, target: ast.AST) -> None:
                if isinstance(target, ast.Name):
                    defined.add(target.id)
                elif isinstance(target, (ast.Tuple, ast.List)):
                    for elt in target.elts:
                        self._mark_target(elt)

        NameVisitor().visit(tree)

        class UseVisitor(ast.NodeVisitor):
            def visit_Name(self, node: ast.Name) -> None:
                if isinstance(node.ctx, ast.Load):
                    if node.id not in defined and node.id not in builtins:
                        undefined_uses[node.id] = node.lineno

        UseVisitor().visit(tree)

        if not undefined_uses:
            return []

        for name, lineno in undefined_uses.items():
            conf = 0.6
            if incident_category == IncidentCategory.RUNTIME_ERROR:
                conf = 0.8
            severity = "high" if incident_category == IncidentCategory.RUNTIME_ERROR else "medium"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.UNDEFINED_NAME.value,
                severity=severity,
                summary=f"Name '{name}' appears to be used before definition.",
                details=(
                    "The name is referenced but not defined in the module scope or imports. "
                    "This often results in NameError at runtime."
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

    def _diagnose_sql_injection(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
    ) -> Iterable[DiagnosisRecord]:
        findings: List[Tuple[int, str, str]] = []

        SQL_KEYWORDS = ("SELECT", "INSERT", "UPDATE", "DELETE", "WHERE")

        class SqlVisitor(ast.NodeVisitor):
            def visit_Call(self, node: ast.Call) -> None:
                func = node.func
                func_name: Optional[str] = None
                if isinstance(func, ast.Attribute):
                    func_name = func.attr.lower()
                elif isinstance(func, ast.Name):
                    func_name = func.id.lower()

                if func_name not in {"execute", "executemany", "raw", "raw_sql"}:
                    self.generic_visit(node)
                    return

                if not node.args:
                    self.generic_visit(node)
                    return

                first = node.args[0]
                text, is_dynamic = _extract_stringish(first)
                if text is None:
                    self.generic_visit(node)
                    return

                upper = text.upper()
                if any(keyword in upper for keyword in SQL_KEYWORDS):
                    mode = "dynamic" if is_dynamic else "static"
                    findings.append((node.lineno, mode, text[:120]))

                self.generic_visit(node)

        SqlVisitor().visit(tree)

        for lineno, mode, snippet in findings:
            conf = 0.5
            if incident_category == IncidentCategory.LOGIC_BUG:
                conf = 0.6
            severity = "high" if mode == "dynamic" else "medium"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.SQL_INJECTION_RISK.value,
                severity=severity,
                summary=(
                    "Potential unsafe dynamic SQL execution detected."
                    if mode == "dynamic"
                    else "Potential raw SQL execution detected."
                ),
                details=(
                    "This call executes a SQL string directly. Review for parameterization and "
                    "ensure user input is not interpolated unsafely. "
                    f"Snippet: {snippet!r}"
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

    def _diagnose_http_call_issues(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
    ) -> Iterable[DiagnosisRecord]:
        findings: List[Tuple[int, str]] = []

        HTTP_HINTS = ("http://", "https://")
        HTTP_FUNCS = {"get", "post", "put", "patch", "delete", "request", "open"}

        class HttpVisitor(ast.NodeVisitor):
            def visit_Call(self, node: ast.Call) -> None:
                func_name = _call_func_name(node.func)
                if func_name is None or func_name.lower() not in HTTP_FUNCS:
                    self.generic_visit(node)
                    return

                if not node.args:
                    self.generic_visit(node)
                    return

                first = node.args[0]
                text, is_dynamic = _extract_stringish(first)
                if text is None:
                    self.generic_visit(node)
                    return

                lowered = text.lower()
                if not any(h in lowered for h in HTTP_HINTS):
                    self.generic_visit(node)
                    return

                if is_dynamic:
                    findings.append((node.lineno, text[:140]))

                self.generic_visit(node)

        HttpVisitor().visit(tree)

        for lineno, snippet in findings:
            conf = 0.45
            if incident_category == IncidentCategory.LOGIC_BUG:
                conf = 0.55
            severity = "medium"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.HTTP_CALL_ISSUE.value,
                severity=severity,
                summary="Potential unsafe dynamic URL construction in HTTP call.",
                details=(
                    "An HTTP call appears to build the URL dynamically (f-string/concatenation/formatting). "
                    "Review for URL encoding, host allowlisting, and SSRF-style risks when user-controlled input is involved. "
                    f"Snippet: {snippet!r}"
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

    def _diagnose_n_plus_one(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
    ) -> Iterable[DiagnosisRecord]:
        findings: List[int] = []

        class NPlusOneVisitor(ast.NodeVisitor):
            def visit_For(self, node: ast.For) -> None:
                # Heuristic: if loop body contains calls to typical ORM/query methods,
                # flag as potential N+1.
                if any(self._body_has_db_call(stmt) for stmt in node.body):
                    findings.append(node.lineno)
                self.generic_visit(node)

            def _body_has_db_call(self, node: ast.AST) -> bool:
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    return self._is_db_call(node.value)
                for child in ast.iter_child_nodes(node):
                    if self._body_has_db_call(child):
                        return True
                return False

            def _is_db_call(self, call: ast.Call) -> bool:
                func = call.func
                name: Optional[str] = None
                if isinstance(func, ast.Attribute):
                    name = func.attr.lower()
                elif isinstance(func, ast.Name):
                    name = func.id.lower()
                if name is None:
                    return False
                return any(token in name for token in ("get", "filter", "query", "all", "execute"))

        NPlusOneVisitor().visit(tree)

        for lineno in findings:
            conf = 0.4
            if incident_category == IncidentCategory.PERFORMANCE if hasattr(IncidentCategory, "PERFORMANCE") else False:  # type: ignore[attr-defined]
                conf = 0.7
            severity = "medium" if conf >= 0.6 else "low"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.N_PLUS_ONE_QUERY.value,
                severity=severity,
                summary="Loop may be executing a database/query call per-iteration (potential N+1).",
                details=(
                    "A for-loop body appears to call an ORM or query-like method, which can easily "
                    "degrade into an N+1 query pattern if iterating over many items."
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

    def _diagnose_mutable_default_arguments(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
    ) -> Iterable[DiagnosisRecord]:
        findings: List[Tuple[int, str]] = []

        def is_mutable_default(expr: ast.AST) -> bool:
            return isinstance(expr, (ast.List, ast.Dict, ast.Set)) or (
                isinstance(expr, ast.Call)
                and isinstance(expr.func, ast.Name)
                and expr.func.id in {"list", "dict", "set"}
            )

        class DefaultVisitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                defaults = list(node.args.defaults) + list(node.args.kw_defaults)
                for d in defaults:
                    if d is None:
                        continue
                    if is_mutable_default(d):
                        findings.append((getattr(d, "lineno", node.lineno), node.name))
                self.generic_visit(node)

            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # type: ignore[override]
                self.visit_FunctionDef(node)  # type: ignore[arg-type]

        DefaultVisitor().visit(tree)

        for lineno, fn in findings:
            conf = 0.55
            if incident_category == IncidentCategory.RUNTIME_ERROR:
                conf = 0.65
            severity = "medium"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.MUTABLE_DEFAULT_ARGUMENT.value,
                severity=severity,
                summary="Function uses a mutable default argument.",
                details=(
                    f"Function {fn!r} appears to use a mutable default (e.g. []/{{}}/set()). "
                    "This can leak state between calls. Prefer defaulting to None and initializing inside the function."
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

    def _diagnose_async_await_misuse(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
    ) -> Iterable[DiagnosisRecord]:
        findings_missing_await: List[Tuple[int, str]] = []

        class AsyncMisuseVisitor(ast.NodeVisitor):
            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:  # type: ignore[override]
                # Flag common async footgun: calling async functions in async context without await.
                # Heuristic: if a call expression statement calls a function named like "*async*"
                # or a known async method, and it's not awaited.
                for stmt in node.body:
                    if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
                        continue
                    call = stmt.value
                    name = _call_func_name(call.func) or ""
                    lowered = name.lower()
                    if lowered.endswith("_async") or lowered.startswith("async_") or lowered in {
                        "fetch",
                        "request",
                        "get",
                        "post",
                    }:
                        findings_missing_await.append((call.lineno, name or "<call>"))
                self.generic_visit(node)

        AsyncMisuseVisitor().visit(tree)

        for lineno, called in findings_missing_await:
            conf = 0.55
            if incident_category == IncidentCategory.RUNTIME_ERROR:
                conf = 0.65
            severity = "high"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.ASYNC_AWAIT_MISUSE.value,
                severity=severity,
                summary="Potential missing `await` for an async call.",
                details=(
                    f"An async function appears to call {called!r} without awaiting the result. "
                    "This can lead to 'coroutine was never awaited' warnings or logic bugs where work never runs."
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

    def _diagnose_framework_specific_issues(
        self,
        tree: ast.AST,
        rel_path: str,
        incident_category: Optional[IncidentCategory],
        framework_hints: Dict[str, bool],
    ) -> Iterable[DiagnosisRecord]:
        """Add lightweight framework-aware diagnostics (Django, Flask, FastAPI, etc.)."""

        if not any(framework_hints.values()):
            return []

        findings_django_auth: List[Tuple[int, str]] = []
        findings_flask_session: List[int] = []

        if framework_hints.get("django"):
            auth_decorators = {
                "login_required",
                "permission_required",
                "user_passes_test",
                "staff_member_required",
                "permission_classes",
                "authentication_classes",
            }

            def _has_auth_decorator(node: ast.FunctionDef) -> bool:
                for dec in node.decorator_list:
                    target = dec
                    if isinstance(dec, ast.Call):
                        target = dec.func
                    if isinstance(target, ast.Name) and target.id in auth_decorators:
                        return True
                    if isinstance(target, ast.Attribute) and target.attr in auth_decorators:
                        return True
                return False

            class DjangoViewVisitor(ast.NodeVisitor):
                def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # type: ignore[override]
                    # Heuristic: Django function-based view with (request, ...) signature that
                    # touches request.user/session/auth but lacks an auth/permission decorator.
                    if not node.args.args:
                        return
                    first_arg = node.args.args[0].arg
                    if first_arg != "request":
                        self.generic_visit(node)
                        return

                    uses_auth_related_attrs = False

                    class BodyVisitor(ast.NodeVisitor):
                        def visit_Attribute(self, attr_node: ast.Attribute) -> None:  # type: ignore[override]
                            nonlocal uses_auth_related_attrs
                            if isinstance(attr_node.value, ast.Name) and attr_node.value.id == "request":
                                if attr_node.attr in {"user", "session", "auth"}:
                                    uses_auth_related_attrs = True
                            self.generic_visit(attr_node)

                    BodyVisitor().visit(node)

                    if uses_auth_related_attrs and not _has_auth_decorator(node):
                        findings_django_auth.append((node.lineno, node.name))

                    self.generic_visit(node)

            DjangoViewVisitor().visit(tree)

        if framework_hints.get("flask"):
            # Flag obviously insecure session cookie configuration on Flask apps.
            class FlaskConfigVisitor(ast.NodeVisitor):
                def visit_Assign(self, node: ast.Assign) -> None:  # type: ignore[override]
                    for target in node.targets:
                        if not isinstance(target, ast.Subscript):
                            continue
                        value = target.value
                        if not (
                            isinstance(value, ast.Attribute)
                            and isinstance(value.value, ast.Name)
                            and value.attr == "config"
                        ):
                            continue
                        key = target.slice
                        key_name: Optional[str] = None
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            key_name = key.value
                        elif isinstance(key, ast.Index) and isinstance(  # type: ignore[attr-defined]
                            key.value, ast.Constant
                        ):
                            const = key.value
                            if isinstance(const.value, str):
                                key_name = const.value
                        if key_name not in {
                            "SESSION_COOKIE_SECURE",
                            "SESSION_COOKIE_HTTPONLY",
                        }:
                            continue

                        if isinstance(node.value, ast.Constant) and node.value.value is False:
                            findings_flask_session.append(node.lineno)

                    self.generic_visit(node)

            FlaskConfigVisitor().visit(tree)

        for lineno, fn_name in findings_django_auth:
            conf = 0.55
            if incident_category in {
                IncidentCategory.RUNTIME_ERROR,
                IncidentCategory.LOGIC_BUG,
            }:
                conf = 0.65
            severity = "high"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.DJANGO_VIEW_AUTH.value,
                severity=severity,
                summary=(
                    "Django view accesses authenticated user/session without an auth/permission decorator."
                ),
                details=(
                    f"Function {fn_name!r} looks like a Django view (takes a `request` argument) and "
                    "accesses `request.user`/`request.session`/`request.auth` without any obvious "
                    "authentication or permission decorator. This may expose the view without proper protection."
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )

        for lineno in findings_flask_session:
            conf = 0.5
            if incident_category == IncidentCategory.CONFIG_ERROR:
                conf = 0.65
            severity = "high"
            yield DiagnosisRecord(
                file_path=rel_path,
                line_number=lineno,
                category=DefectCategory.FLASK_SESSION_CONFIG.value,
                severity=severity,
                summary="Flask session cookie appears to be configured as insecure.",
                details=(
                    "Flask configuration sets `SESSION_COOKIE_SECURE` or `SESSION_COOKIE_HTTPONLY` to False. "
                    "This weakens cookie security and is generally unsafe in production environments."
                ),
                confidence=self._clamp_confidence(conf + self._severity_bonus(severity)),
            )


def _call_func_name(func: ast.AST) -> Optional[str]:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _extract_stringish(expr: ast.AST) -> Tuple[Optional[str], bool]:
    """
    Best-effort extraction of a string representation plus whether it's dynamic.

    Returns (text, is_dynamic). `is_dynamic=True` means the constructed string depends on
    non-literal values (f-string with formatted values, concatenation, `%` formatting, `.format`, etc.).
    """
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value, False

    if isinstance(expr, ast.JoinedStr):
        parts: List[str] = []
        dynamic = False
        for v in expr.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            else:
                dynamic = True
        return "".join(parts) if parts else None, dynamic or any(
            isinstance(v, ast.FormattedValue) for v in expr.values
        )

    if isinstance(expr, ast.BinOp):
        if isinstance(expr.op, ast.Add):
            left, l_dyn = _extract_stringish(expr.left)
            right, r_dyn = _extract_stringish(expr.right)
            text_parts: List[str] = []
            if left:
                text_parts.append(left)
            if right:
                text_parts.append(right)
            text = "".join(text_parts) if text_parts else None
            # Concatenation is dynamic unless both sides are purely literal strings.
            dynamic = True
            if left is not None and right is not None and not l_dyn and not r_dyn:
                dynamic = False
            return text, dynamic
        if isinstance(expr.op, ast.Mod) and isinstance(expr.left, ast.Constant) and isinstance(expr.left.value, str):
            return expr.left.value, True

    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        if expr.func.attr == "format":
            base, _ = _extract_stringish(expr.func.value)
            return base, True

    return None, True

