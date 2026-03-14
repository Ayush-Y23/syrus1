from __future__ import annotations

import re
from typing import Any, Iterable, List, Tuple

from .models import IncidentCategory, IncidentPayload, ParsedIncidentFields


_RUNTIME_KEYWORDS = [
    "traceback (most recent call last):",
    "exception:",
    "error:",
    "stack trace",
    "nullreference",
    "noneType",
    "keyerror",
    "indexerror",
    "valueerror",
    "typeerror",
]

_CONFIG_KEYWORDS = [
    "config",
    "configuration",
    "env var",
    "environment variable",
    "missing setting",
    "invalid setting",
    "no such file or directory",
    "file not found",
    "permission denied",
]

_LOGIC_KEYWORDS = [
    "off by one",
    "incorrect result",
    "wrong result",
    "unexpected behavior",
    "unexpected behaviour",
    "returns wrong",
    "should be",
    "expected",
]

_INFRA_KEYWORDS = [
    "timeout",
    "timed out",
    "connection refused",
    "connection reset",
    "connection aborted",
    "dns",
    "host unreachable",
    "network is unreachable",
    "502 bad gateway",
    "503 service unavailable",
]

_DEPLOYMENT_KEYWORDS = [
    "after deploy",
    "after deployment",
    "after release",
    "rollback",
    "roll back",
    "deployment failed",
    "canary",
]


_ENV_ALIASES = {
    "prod": "prod",
    "production": "prod",
    "staging": "staging",
    "stage": "staging",
    "preprod": "staging",
    "dev": "dev",
    "development": "dev",
    "qa": "qa",
    "test": "test",
    "testing": "test",
}


_SERVICE_KEYS = [
    "service",
    "service_name",
    "serviceName",
    "application",
    "app",
    "component",
]


def _extract_first_present(payload: IncidentPayload, keys: Iterable[str]) -> str | None:
    for key in keys:
        if isinstance(payload.raw.get(key), str) and payload.raw[key].strip():
            return str(payload.raw[key]).strip()
    return None


_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def _coerce_http_method(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip().upper()
    if candidate in _HTTP_METHODS:
        return candidate
    return None


def _extract_http_fields(payload: IncidentPayload, combined_text: str) -> Tuple[
    str | None,
    float,
    str | None,
    float,
    str | None,
    float,
    Any,
    float,
]:
    """
    Extract minimal HTTP request info (method/route/url/body) for incident-aware repro.

    Precedence:
    - Explicit fields on IncidentPayload (highest confidence)
    - Common keys in payload.raw
    - Heuristic extraction from reproduction_steps/description text (lower confidence)
    """

    if payload.http_method or payload.http_route or payload.http_url or payload.http_body is not None:
        return (
            _coerce_http_method(payload.http_method),
            0.9 if payload.http_method else 0.0,
            payload.http_route.strip() if isinstance(payload.http_route, str) and payload.http_route.strip() else None,
            0.9 if payload.http_route else 0.0,
            payload.http_url.strip() if isinstance(payload.http_url, str) and payload.http_url.strip() else None,
            0.9 if payload.http_url else 0.0,
            payload.http_body,
            0.9 if payload.http_body is not None else 0.0,
        )

    raw = payload.raw or {}

    method = _coerce_http_method(raw.get("http_method") or raw.get("method") or raw.get("request_method"))
    route = raw.get("http_route") or raw.get("route") or raw.get("path") or raw.get("endpoint")
    url = raw.get("http_url") or raw.get("url") or raw.get("request_url")
    body = raw.get("http_body") if "http_body" in raw else raw.get("body") or raw.get("payload") or raw.get("request_body")

    method_conf = 0.7 if method else 0.0
    route_norm = str(route).strip() if isinstance(route, str) and route.strip() else None
    route_conf = 0.7 if route_norm else 0.0
    url_norm = str(url).strip() if isinstance(url, str) and url.strip() else None
    url_conf = 0.7 if url_norm else 0.0
    body_conf = 0.7 if body is not None and body != "" else 0.0

    if method or route_norm or url_norm or (body is not None and body != ""):
        return (method, method_conf, route_norm, route_conf, url_norm, url_conf, body, body_conf)

    # Heuristic: look for "METHOD /path" or "METHOD https://host/path"
    text = combined_text.strip()
    if text:
        match = re.search(r"\b(?P<m>GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(?P<u>https?://\S+|/\S+)\b", text, re.IGNORECASE)
        if match:
            m = _coerce_http_method(match.group("m"))
            u = match.group("u")
            if isinstance(u, str):
                u = u.strip()
            guessed_url = u if isinstance(u, str) and u.lower().startswith("http") else None
            guessed_route = u if isinstance(u, str) and u.startswith("/") else None
            return (
                m,
                0.5 if m else 0.0,
                guessed_route,
                0.45 if guessed_route else 0.0,
                guessed_url,
                0.45 if guessed_url else 0.0,
                None,
                0.0,
            )

    return (None, 0.0, None, 0.0, None, 0.0, None, 0.0)


def _normalize_environment(payload: IncidentPayload, text_blob: str) -> Tuple[str | None, float]:
    if payload.environment:
        return payload.environment, 0.9

    lowered = text_blob.lower()
    for alias, normalized in _ENV_ALIASES.items():
        if alias in lowered:
            # Rule‑based, fairly strong signal.
            return normalized, 0.7

    candidate = _extract_first_present(payload, ["environment", "env", "env_name", "envName"])
    if candidate:
        normalized = _ENV_ALIASES.get(candidate.lower(), candidate)
        return normalized, 0.6

    return None, 0.0


def _extract_error_type(payload: IncidentPayload, text_blob: str, stack_traces: List[str]) -> Tuple[str | None, float]:
    if payload.error_type:
        return payload.error_type, 0.9

    # Look for "SomeError:" patterns in stack traces first.
    error_pattern = re.compile(r"(?P<etype>\w+Error|Exception|RuntimeError|TypeError|ValueError)\b")
    for trace in stack_traces:
        match = error_pattern.search(trace)
        if match:
            return match.group("etype"), 0.8

    match = error_pattern.search(text_blob)
    if match:
        return match.group("etype"), 0.6

    return None, 0.0


def classify_incident_category(text: str, traces: Iterable[str]) -> Tuple[IncidentCategory, float]:
    """Classify an incident into a coarse IncidentCategory based on text and traces."""

    joined = " ".join(list(traces)) + " " + text
    lowered = joined.lower()

    def has_any(keywords: List[str]) -> bool:
        return any(kw in lowered for kw in keywords)

    if has_any(_INFRA_KEYWORDS):
        return IncidentCategory.INFRASTRUCTURE, 0.8

    if has_any(_CONFIG_KEYWORDS):
        return IncidentCategory.CONFIG_ERROR, 0.75

    if has_any(_DEPLOYMENT_KEYWORDS):
        return IncidentCategory.DEPLOYMENT, 0.7

    if has_any(_RUNTIME_KEYWORDS):
        return IncidentCategory.RUNTIME_ERROR, 0.7

    if has_any(_LOGIC_KEYWORDS):
        return IncidentCategory.LOGIC_BUG, 0.6

    return IncidentCategory.UNKNOWN, 0.2


class IncidentParser:
    """Rule‑based incident parser that normalizes raw payloads into structured fields."""

    def parse(self, payload: IncidentPayload) -> ParsedIncidentFields:
        summary = str(payload.raw.get("summary") or payload.raw.get("title") or "").strip()
        description = str(
            payload.raw.get("description")
            or payload.raw.get("body")
            or payload.raw.get("text")
            or payload.raw.get("message")
            or ""
        ).strip()

        combined_text = " ".join(
            part for part in [summary, description, payload.reproduction_steps or ""] if part
        )

        stack_traces = list(payload.stack_traces)
        raw_trace = payload.raw.get("stack_trace") or payload.raw.get("stacktrace")
        if isinstance(raw_trace, str) and raw_trace.strip():
            stack_traces.append(raw_trace.strip())

        logs = list(payload.log_snippets)
        raw_logs = payload.raw.get("logs") or payload.raw.get("log_snippets")
        if isinstance(raw_logs, str) and raw_logs.strip():
            logs.append(raw_logs.strip())
        elif isinstance(raw_logs, list):
            logs.extend(str(item) for item in raw_logs if str(item).strip())

        environment, env_conf = _normalize_environment(payload, combined_text)

        affected_service = payload.affected_service
        svc_conf = 0.0
        if affected_service:
            svc_conf = 0.8
        else:
            candidate = _extract_first_present(payload, _SERVICE_KEYS)
            if candidate:
                affected_service = candidate
                svc_conf = 0.7

        error_type, et_conf = _extract_error_type(payload, combined_text, stack_traces)

        derived_category, cat_conf = classify_incident_category(combined_text, stack_traces or logs)
        if payload.category and payload.category != derived_category:
            category = payload.category
            cat_conf = max(cat_conf, 0.6)
        else:
            category = derived_category

        recent_deploy_refs = list(payload.recent_deploy_refs)
        raw_deploy = payload.raw.get("deploy") or payload.raw.get("deployment")
        if isinstance(raw_deploy, str) and raw_deploy.strip():
            recent_deploy_refs.append(raw_deploy.strip())
        elif isinstance(raw_deploy, list):
            recent_deploy_refs.extend(str(item) for item in raw_deploy if str(item).strip())

        repro = payload.reproduction_steps
        repro_conf = 0.0
        if not repro:
            repro_candidate = _extract_first_present(
                payload,
                ["reproduction_steps", "steps_to_reproduce", "how_to_reproduce", "repro_steps"],
            )
            if repro_candidate:
                repro = repro_candidate
                repro_conf = 0.6
        else:
            repro_conf = 0.7

        missing_core_fields = int(error_type is None) + int(affected_service is None) + int(
            environment is None
        )
        low_confidence_core = int(et_conf < 0.4) + int(svc_conf < 0.4) + int(env_conf < 0.4)
        requires_clarification = missing_core_fields >= 2 or low_confidence_core >= 2

        additional_metadata = {}
        if summary:
            additional_metadata["summary"] = summary
        if description:
            additional_metadata["description"] = description

        (
            http_method,
            http_method_conf,
            http_route,
            http_route_conf,
            http_url,
            http_url_conf,
            http_body,
            http_body_conf,
        ) = _extract_http_fields(payload, combined_text)

        return ParsedIncidentFields(
            error_type=error_type,
            error_type_confidence=et_conf,
            category=category,
            category_confidence=cat_conf,
            affected_service=affected_service,
            affected_service_confidence=svc_conf,
            environment=environment,
            environment_confidence=env_conf,
            stack_traces=stack_traces,
            log_snippets=logs,
            recent_deploy_refs=recent_deploy_refs,
            reproduction_steps=repro,
            reproduction_steps_confidence=repro_conf,
            http_method=http_method,
            http_method_confidence=http_method_conf,
            http_route=http_route,
            http_route_confidence=http_route_conf,
            http_url=http_url,
            http_url_confidence=http_url_conf,
            http_body=http_body,
            http_body_confidence=http_body_conf,
            additional_metadata=additional_metadata,
            requires_clarification=requires_clarification,
        )

