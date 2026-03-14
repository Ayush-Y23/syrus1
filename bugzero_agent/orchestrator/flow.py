from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional, Sequence, Tuple

from bugzero_agent.codebase_analyzer import analyze_codebase
from bugzero_agent.config import BugzeroConfig, load_config_for_repo
from bugzero_agent.fix_engine import AppliedFix, LLMClient, PythonFixEngine
from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.incident_parser.parser import IncidentParser
from bugzero_agent.orchestrator.context import (
    DiagnosisRecord,
    IncidentContext,
    ResolutionReport,
)
from bugzero_agent.reporting import ResolutionReport as ReportingResolutionReport  # re-export type
from bugzero_agent.reporting import render_markdown
from bugzero_agent.sandbox import SandboxSession
from bugzero_agent.validation_runner import run_python_validation
from bugzero_agent.validation_runner.repro_runner import build_incident_aware_repro_command
from bugzero_agent.integrations.github_client import GitHubClient, GitHubClientError
from bugzero_agent.history import RunHistoryStore, create_default_store_for_repo
from bugzero_agent.history.store import RunHistoryRecord
from bugzero_agent.fix_engine.git_adapter import FixGuardrails


def _select_primary_diagnosis(diagnoses: Sequence[DiagnosisRecord]) -> Optional[DiagnosisRecord]:
    if not diagnoses:
        return None
    return max(diagnoses, key=lambda d: d.confidence)


def _compute_confidence_score(context: IncidentContext) -> float:
    primary = _select_primary_diagnosis(context.diagnoses)
    base = primary.confidence if primary is not None else 0.3

    tests = context.validation_results
    if tests is None or tests.tests_after is None:
        test_adjust = 0.0
    elif tests.tests_after.succeeded:
        test_adjust = 0.2
    else:
        test_adjust = -0.2

    regression_penalty = -0.3 if tests and tests.regressions_detected else 0.0

    score = base + test_adjust + regression_penalty
    if score < 0.0:
        return 0.0
    if score > 1.0:
        return 1.0
    return score


def _infer_risk_level(
    changed_files: Iterable[str],
    context: IncidentContext,
) -> str:
    files = list(changed_files)
    num_files = len(files)

    sensitive_markers = ("auth", "payment", "billing", "card", "db", "database")
    sensitive_change = any(any(marker in path for marker in sensitive_markers) for path in files)

    guardrails_blocked = bool(
        context.fix_proposal
        and context.fix_proposal.risk_notes
        and "Fix guardrails blocked applying this patch" in context.fix_proposal.risk_notes
    )

    regressions = bool(context.validation_results and context.validation_results.regressions_detected)
    tests_after_failed = bool(
        context.validation_results
        and context.validation_results.tests_after
        and not context.validation_results.tests_after.succeeded
    )

    if guardrails_blocked or sensitive_change or regressions or tests_after_failed or num_files > 5:
        return "High"
    if num_files > 2:
        return "Medium"
    return "Low"


def _build_incident_summary_for_report(context: IncidentContext) -> str:
    payload = context.payload
    raw = payload.raw or {}

    summary = str(raw.get("summary") or raw.get("title") or "").strip()
    description = str(raw.get("description") or raw.get("body") or "").strip()

    if summary and description:
        return f"{summary}\n\n{description}"
    if summary:
        return summary
    if description:
        return description
    return "Automated BugZero Agent incident resolution run triggered via CLI."


def _assemble_resolution_report(
    *,
    context: IncidentContext,
    incident_started_at: datetime,
    changed_files: Iterable[str],
) -> ResolutionReport:
    primary = _select_primary_diagnosis(context.diagnoses)
    alternatives = [d for d in context.diagnoses if d is not primary]

    confidence = _compute_confidence_score(context)
    risk_level = _infer_risk_level(changed_files, context)

    summary = _build_incident_summary_for_report(context)

    payload = context.payload
    incident_id = str(payload.raw.get("incident_id") or payload.raw.get("id") or "") or None
    category = None
    if context.parsed_fields is not None:
        category = str(context.parsed_fields.category.value)
    elif payload.category is not None:
        category = str(payload.category.value)

    now = datetime.utcnow()
    time_to_resolution_seconds: Optional[float] = None
    try:
        delta = now - incident_started_at
        time_to_resolution_seconds = delta.total_seconds()
    except Exception:
        time_to_resolution_seconds = None

    report = ResolutionReport(
        incident_id=incident_id,
        incident_summary=summary,
        incident_category=category,
        primary_diagnosis=primary,
        alternative_diagnoses=alternatives,
        fix_proposal=context.fix_proposal,
        validation_results=context.validation_results,
        confidence_score=confidence,
        risk_level=risk_level,
        created_at=now,
        time_to_resolution_seconds=time_to_resolution_seconds,
    )

    context.report = report
    return report


def resolve_incident(
    incident_payload: IncidentPayload,
    *,
    repo_url: str,
    commit_ref: str | None = None,
    work_branch: str | None = None,
    create_pr: bool = False,
    pr_base: str | None = None,
    pr_title: str | None = None,
    llm_client: LLMClient | None = None,
    run_tests_before: bool = False,
    test_command: str | None = None,
    repro_command: str | None = None,
    timeout: float | None = None,
    run_history_store: RunHistoryStore | None = None,
) -> Tuple[IncidentContext, ReportingResolutionReport]:
    """
    End‑to‑end orchestrator for resolving an incident against a target repository.

    This function wires together the incident parser, codebase analyzer, fix
    engine, validation runner, and report generator. It executes all work inside
    a `SandboxSession` so that callers can safely run the pipeline against local
    or remote repositories.
    """

    started_at = datetime.utcnow()

    context = IncidentContext(payload=incident_payload)

    parser = IncidentParser()
    context.parsed_fields = parser.parse(incident_payload)

    changed_files: list[str] = []

    incident_id = str(incident_payload.raw.get("incident_id") or incident_payload.raw.get("id") or "").strip() or None
    if create_pr and not work_branch:
        suffix = incident_id or "incident"
        ts = started_at.strftime("%Y%m%d%H%M%S")
        work_branch = f"bugzero/{suffix}-{ts}"

    with SandboxSession.start(
        repo_url,
        commit_ref,
        work_branch=work_branch,
    ) as sandbox:
        repo_root = str(sandbox.repo_path)
        config: BugzeroConfig = load_config_for_repo(repo_root)

        # Record automation mode for downstream consumers and analytics.
        automation_cfg = config.automation
        context.metrics["automation_mode"] = automation_cfg.mode

        diagnoses = analyze_codebase(repo_root, context)
        context.diagnoses = list(diagnoses)

        applied_fix: Optional[AppliedFix] = None

        # Decide whether automated fixes are allowed based on automation mode.
        allow_auto_fix = automation_cfg.mode in {"guardrailed_auto", "auto_first"}

        if llm_client is not None and allow_auto_fix:
            guardrails = FixGuardrails.from_env(
                default_max_modified_files=config.fix_limits.max_modified_files,
                default_max_diff_bytes=config.fix_limits.max_diff_bytes,
                default_max_diff_lines=config.fix_limits.max_diff_lines,
            )
            engine = PythonFixEngine(llm_client=llm_client, guardrails=guardrails)
            applied_fix = engine.apply_fix(repo_root, context)

        if applied_fix is not None:
            changed_files = list(applied_fix.modified_files)
        else:
            changed_files = list(sandbox.list_changed_files())

        effective_repro_command = repro_command
        if effective_repro_command is None:
            effective_repro_command = build_incident_aware_repro_command(
                context,
                base_url=None,
                timeout_seconds=timeout if timeout is not None else 10.0,
            )
            if effective_repro_command is not None:
                context.metrics["auto_repro_enabled"] = True

        effective_test_command = test_command or config.test.command

        run_python_validation(
            repo_root,
            context,
            run_tests_before=run_tests_before,
            test_command=effective_test_command,
            repro_command=effective_repro_command,
            timeout=timeout,
            focused_tests=config.test.focused,
        )

        report = _assemble_resolution_report(
            context=context,
            incident_started_at=started_at,
            changed_files=changed_files,
        )

        # Determine whether to create a PR based on CLI flag, config, and automation guardrails.
        requested_create_pr = bool(create_pr or config.pr.auto_create)

        # In "analysis_only" mode we never auto-open PRs, even if requested.
        allow_auto_pr_in_mode = automation_cfg.mode in {"guardrailed_auto", "auto_first"}
        effective_create_pr = bool(requested_create_pr and allow_auto_pr_in_mode)

        if effective_create_pr and automation_cfg.max_auto_pr_per_run <= 0:
            # Explicitly record that automation guardrails disabled PR creation.
            context.metrics["pr_skipped_due_to_max_limit"] = True
            effective_create_pr = False

        if effective_create_pr:
            tests = context.validation_results
            tests_after_ok = bool(tests and tests.tests_after and tests.tests_after.succeeded)
            regressions = bool(tests and tests.regressions_detected)

            if automation_cfg.require_tests_for_auto_pr:
                ok_to_create_pr = bool(tests_after_ok and not regressions)
                reason_key = "pr_skipped_due_to_tests_required"
            else:
                # When tests are not strictly required, still avoid creating PRs
                # if explicit regressions were detected.
                ok_to_create_pr = not regressions
                reason_key = "pr_skipped_due_to_regressions"

            if not ok_to_create_pr:
                context.metrics[reason_key] = True
            else:
                title = pr_title
                if not title:
                    title = f"BugZero: fix {incident_id}" if incident_id else "BugZero: automated fix"
                body = render_markdown(report)

                try:
                    pr = GitHubClient().create_draft_pr(
                        repo_root=repo_root,
                        title=title,
                        body_markdown=body,
                        base_branch=pr_base or config.pr.base_branch,
                        head_branch=sandbox.work_branch,
                        labels=list(config.pr.labels),
                    )
                except GitHubClientError as exc:
                    # PR creation is best-effort; do not fail the run.
                    context.metrics["pr_error"] = str(exc)
                else:
                    context.metrics["pr_url"] = pr.url
                    report.pr_url = pr.url

    # Persist a best-effort run history record. Failures here must not break
    # the main resolution pipeline.
    try:
        store = run_history_store or create_default_store_for_repo(repo_url)
        record = RunHistoryRecord.from_components(
            context=context,
            report=report,
            incident_payload=incident_payload,
            repo_url=repo_url,
            commit_ref=commit_ref,
            work_branch=work_branch,
        )
        store.save(record)
    except Exception:
        # Swallow all errors – run history is a non-critical side channel.
        pass

    return context, report


__all__ = ["resolve_incident"]

