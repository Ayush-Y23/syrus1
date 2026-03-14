from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Any, Optional, Sequence, Tuple, Union

from bugzero_agent.incident_parser.models import IncidentPayload, ParsedIncidentFields
from bugzero_agent.orchestrator.context import IncidentContext, TestRunResult

ReproCommand = Union[str, Sequence[str]]


def _join_command_for_display(command: ReproCommand) -> str:
    if isinstance(command, str):
        return command
    try:
        return " ".join(str(part) for part in command)
    except Exception:
        return str(command)


def _normalize_base_url(base_url: str) -> str:
    base = base_url.strip()
    if not base:
        return "http://localhost:8000"
    # Allow users to provide host:port without scheme.
    if "://" not in base:
        base = "http://" + base
    return base.rstrip("/")


def build_http_repro_command(
    *,
    method: str,
    url: str,
    body: Any = None,
    timeout_seconds: float | None = 10.0,
) -> Sequence[str]:
    """
    Build a cross-platform repro command that performs an HTTP request.

    We intentionally prefer `python -c ...` using the stdlib over `curl` because
    quoting rules vary across shells (cmd.exe, PowerShell, bash).
    """

    m = method.strip().upper()
    if not m:
        raise ValueError("HTTP method is required")
    target = url.strip()
    if not target:
        raise ValueError("HTTP url is required")

    payload_json = json.dumps(body) if body is not None else "null"
    timeout_literal = repr(float(timeout_seconds)) if timeout_seconds is not None else "None"

    # Keep this as a single Python statement block to avoid shell escaping issues.
    code = (
        "import json,sys,urllib.request,urllib.error;"
        f"url={target!r};"
        f"method={m!r};"
        f"body_json={payload_json!r};"
        "data=(None if body_json=='null' else body_json.encode('utf-8'));"
        "req=urllib.request.Request(url,data=data,method=method);"
        "req.add_header('Accept','application/json');"
        "req.add_header('Content-Type','application/json') if data is not None else None;"
        f"to={timeout_literal};"
        "try:"
        "  resp=urllib.request.urlopen(req,timeout=to);"
        "  status=getattr(resp,'status',200);"
        "  sys.exit(0 if 200<=int(status)<400 else 1);"
        "except urllib.error.HTTPError as e:"
        "  sys.stderr.write(str(e)); sys.exit(1);"
        "except Exception as e:"
        "  sys.stderr.write(str(e)); sys.exit(1);"
    )

    return [sys.executable, "-c", code]


def build_incident_aware_repro_command(
    context: IncidentContext,
    *,
    base_url: str | None = None,
    timeout_seconds: float | None = 10.0,
) -> ReproCommand | None:
    """
    Build a reproduction command from an incident's structured HTTP fields, if present.

    If a full URL is present, it is used as-is. Otherwise we combine `base_url` (or
    a localhost default) with the extracted route/path.
    """

    parsed: ParsedIncidentFields | None = context.parsed_fields
    payload: IncidentPayload = context.payload

    method = None
    route = None
    url = None
    body = None

    if parsed is not None:
        method = parsed.http_method or method
        route = parsed.http_route or route
        url = parsed.http_url or url
        body = parsed.http_body if parsed.http_body is not None else body

    # Fallback to explicit payload-level fields when parser wasn't run or didn't infer.
    method = payload.http_method or method
    route = payload.http_route or route
    url = payload.http_url or url
    body = payload.http_body if payload.http_body is not None else body

    method_norm = method.strip().upper() if isinstance(method, str) and method.strip() else None
    if not method_norm:
        return None

    if isinstance(url, str) and url.strip():
        final_url = url.strip()
    elif isinstance(route, str) and route.strip():
        final_url = _normalize_base_url(base_url or "http://localhost:8000") + route.strip()
    else:
        return None

    try:
        return build_http_repro_command(
            method=method_norm,
            url=final_url,
            body=body,
            timeout_seconds=timeout_seconds,
        )
    except Exception:
        return None


def run_reproducer(
    repo_root: str,
    *,
    command: ReproCommand | None,
    timeout: float | None = None,
) -> Tuple[Optional[bool], Optional[TestRunResult]]:
    """
    Run a basic reproduction command in the target repository.

    This is intentionally lightweight for the MVP: the caller supplies a shell
    command (for example, a curl invocation or a small script) that attempts to
    reproduce the incident. A boolean indicating overall success and a
    `TestRunResult` with captured output are returned. If no command is
    provided, both values are `None`.
    """

    if not command:
        return None, None

    start = time.perf_counter()
    try:
        shell = isinstance(command, str)
        completed = subprocess.run(
            command,
            cwd=repo_root,
            shell=shell,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        duration = time.perf_counter() - start
    except FileNotFoundError as exc:
        result = TestRunResult(
            command=_join_command_for_display(command),
            succeeded=False,
            stdout=None,
            stderr=str(exc),
            duration_seconds=None,
        )
        return False, result
    except subprocess.TimeoutExpired as exc:
        result = TestRunResult(
            command=_join_command_for_display(command),
            succeeded=False,
            stdout=exc.stdout,
            stderr=exc.stderr or f"Reproducer command timed out after {timeout} seconds.",
            duration_seconds=timeout,
        )
        return False, result

    result = TestRunResult(
        command=_join_command_for_display(command),
        succeeded=completed.returncode == 0,
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_seconds=duration,
    )
    return result.succeeded, result


__all__ = ["ReproCommand", "build_http_repro_command", "build_incident_aware_repro_command", "run_reproducer"]

