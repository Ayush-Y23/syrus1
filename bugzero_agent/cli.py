from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.integrations.jira_adapter import jira_issue_to_incident
from bugzero_agent.integrations.jira_client import JiraClient, JiraClientError
from bugzero_agent.integrations.slack_adapter import slack_message_to_incident
from bugzero_agent.integrations.slack_client import SlackClient, SlackClientError
from bugzero_agent.history import compute_analytics, create_default_store_for_repo
from bugzero_agent.orchestrator import resolve_incident
from bugzero_agent.reporting import render_markdown


def _load_incident_payload(path: Path) -> IncidentPayload:
    try:
        raw_data: Mapping[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:  # pragma: no cover - straightforward I/O failure
        raise SystemExit(f"Failed to read incident file '{path}': {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Incident file '{path}' is not valid JSON: {exc}") from exc

    return IncidentPayload(
        source="cli",
        raw=dict(raw_data),
    )


def _add_common_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repo",
        required=True,
        help=(
            "Target repository to analyze. Can be a local filesystem path or a git URL "
            "understood by `git clone`."
        ),
    )
    parser.add_argument(
        "--ref",
        dest="commit_ref",
        default=None,
        help="Optional git ref (branch, tag, or commit) to check out before analysis.",
    )
    parser.add_argument(
        "--branch",
        dest="work_branch",
        default=None,
        help="Optional working branch name to create/check out in the sandbox.",
    )
    parser.add_argument(
        "--run-tests-before",
        action="store_true",
        help="Run tests before attempting a fix in addition to after.",
    )
    parser.add_argument(
        "--test-command",
        dest="test_command",
        default=None,
        help="Override the default pytest command (e.g. 'python -m pytest').",
    )
    parser.add_argument(
        "--repro-command",
        dest="repro_command",
        default=None,
        help="Optional shell command to run as an incident reproducer.",
    )
    parser.add_argument(
        "--timeout",
        dest="timeout",
        type=float,
        default=None,
        help="Optional timeout in seconds applied to test and repro commands.",
    )
    parser.add_argument(
        "--create-pr",
        action="store_true",
        help=(
            "After a successful run (tests after fix pass and no regressions), "
            "push the work branch and open a draft GitHub pull request."
        ),
    )
    parser.add_argument(
        "--pr-base",
        dest="pr_base",
        default=None,
        help="Optional base branch name for the pull request (defaults to the repo default).",
    )
    parser.add_argument(
        "--pr-title",
        dest="pr_title",
        default=None,
        help="Optional title to use for the draft pull request.",
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bugzero",
        description="BugZero Agent CLI for running the incident resolution pipeline locally.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    resolve_parser = subparsers.add_parser(
        "resolve",
        help="Run the full resolve_incident pipeline for a given incident and repository.",
    )
    resolve_parser.add_argument(
        "incident",
        type=str,
        help="Path to a JSON file containing the raw incident payload.",
    )
    _add_common_run_arguments(resolve_parser)

    jira_parser = subparsers.add_parser(
        "ingest-jira",
        help=(
            "Fetch a Jira issue by key, convert it into an incident, and run the "
            "resolve_incident pipeline."
        ),
    )
    jira_parser.add_argument(
        "issue_key",
        type=str,
        help="Jira issue key (e.g. PROJ-123) to ingest.",
    )
    _add_common_run_arguments(jira_parser)

    slack_parser = subparsers.add_parser(
        "ingest-slack",
        help=(
            "Fetch a Slack message by channel and timestamp, convert it into an incident, "
            "and run the resolve_incident pipeline."
        ),
    )
    slack_parser.add_argument(
        "channel",
        type=str,
        help="Slack channel ID containing the message to ingest.",
    )
    slack_parser.add_argument(
        "ts",
        type=str,
        help=(
            "Slack message timestamp (ts) identifying the message to ingest, as returned "
            "by the Slack Web API."
        ),
    )
    _add_common_run_arguments(slack_parser)

    stats_parser = subparsers.add_parser(
        "stats",
        help="Compute basic analytics over stored BugZero run history.",
    )
    stats_parser.add_argument(
        "--repo",
        default=".",
        help=(
            "Repository whose `runs/` directory should be analyzed. Defaults to the current "
            "directory. If this is not a valid local path, BugZero falls back to "
            "`~/.bugzero/runs`."
        ),
    )
    stats_parser.add_argument(
        "--top",
        dest="top_n",
        type=int,
        default=5,
        help="Number of top incident categories to display (default: 5).",
    )
    stats_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit analytics summary as JSON.",
    )

    return parser


def _run_pipeline_for_payload(
    payload: IncidentPayload,
    *,
    repo: str,
    commit_ref: str | None,
    work_branch: str | None,
    run_tests_before: bool,
    test_command: str | None,
    repro_command: str | None,
    timeout: float | None,
    create_pr: bool,
    pr_base: str | None,
    pr_title: str | None,
) -> None:
    _, report = resolve_incident(
        payload,
        repo_url=repo,
        commit_ref=commit_ref,
        work_branch=work_branch,
        create_pr=bool(create_pr),
        pr_base=pr_base,
        pr_title=pr_title,
        llm_client=None,
        run_tests_before=bool(run_tests_before),
        test_command=test_command,
        repro_command=repro_command,
        timeout=timeout,
    )

    markdown = render_markdown(report)
    sys.stdout.write(markdown)


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.command == "resolve":
        incident_path = Path(args.incident)
        payload = _load_incident_payload(incident_path)
        _run_pipeline_for_payload(
            payload,
            repo=args.repo,
            commit_ref=args.commit_ref,
            work_branch=args.work_branch,
            run_tests_before=bool(args.run_tests_before),
            test_command=args.test_command,
            repro_command=args.repro_command,
            timeout=args.timeout,
            create_pr=bool(args.create_pr),
            pr_base=args.pr_base,
            pr_title=args.pr_title,
        )
        return 0

    if args.command == "ingest-jira":
        try:
            client = JiraClient.from_env()
        except JiraClientError as exc:
            raise SystemExit(str(exc)) from exc

        try:
            issue = client.fetch_issue(args.issue_key)
        except JiraClientError as exc:
            raise SystemExit(str(exc)) from exc

        payload = jira_issue_to_incident(issue)
        _run_pipeline_for_payload(
            payload,
            repo=args.repo,
            commit_ref=args.commit_ref,
            work_branch=args.work_branch,
            run_tests_before=bool(args.run_tests_before),
            test_command=args.test_command,
            repro_command=args.repro_command,
            timeout=args.timeout,
            create_pr=bool(args.create_pr),
            pr_base=args.pr_base,
            pr_title=args.pr_title,
        )
        return 0

    if args.command == "ingest-slack":
        try:
            client = SlackClient.from_env()
        except SlackClientError as exc:
            raise SystemExit(str(exc)) from exc

        try:
            message = client.fetch_message(args.channel, args.ts)
        except SlackClientError as exc:
            raise SystemExit(str(exc)) from exc

        payload = slack_message_to_incident(message, channel=args.channel)
        _run_pipeline_for_payload(
            payload,
            repo=args.repo,
            commit_ref=args.commit_ref,
            work_branch=args.work_branch,
            run_tests_before=bool(args.run_tests_before),
            test_command=args.test_command,
            repro_command=args.repro_command,
            timeout=args.timeout,
            create_pr=bool(args.create_pr),
            pr_base=args.pr_base,
            pr_title=args.pr_title,
        )
        return 0

    if args.command == "stats":
        store = create_default_store_for_repo(str(args.repo))
        summary = compute_analytics(store.list_runs(), top_n=int(args.top_n))
        if args.json:
            sys.stdout.write(json.dumps(summary.to_dict(), ensure_ascii=False, indent=2) + "\n")
            return 0

        sys.stdout.write(f"Total runs: {summary.total_runs}\n")
        sys.stdout.write(f"Successful runs: {summary.successful_runs}\n")
        sys.stdout.write(f"Success rate: {summary.success_rate:.1%}\n")
        if summary.avg_time_to_resolution_seconds is not None:
            sys.stdout.write(
                f"Avg time-to-resolution (s): {summary.avg_time_to_resolution_seconds:.2f}\n"
            )
        else:
            sys.stdout.write("Avg time-to-resolution (s): n/a\n")

        if summary.median_time_to_resolution_seconds is not None:
            sys.stdout.write(
                f"Median time-to-resolution (s): {summary.median_time_to_resolution_seconds:.2f}\n"
            )
        else:
            sys.stdout.write("Median time-to-resolution (s): n/a\n")

        sys.stdout.write("Top categories:\n")
        for category, count in summary.top_categories:
            sys.stdout.write(f"- {category}: {count}\n")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover - manual invocation entrypoint
    raise SystemExit(main())

