from __future__ import annotations

"""
Central configuration system for BugZero runs.

Configuration is loaded per target repository from a `bugzero.toml` file located
at the repository root. Environment variables can override file values.

Schema (TOML):

    [test]
    command = "pytest"
    focused = true

    [analysis]
    ignore_paths = ["migrations/", "venv/"]

    [fix_limits]
    max_modified_files = 1
    max_diff_bytes = 24000
    max_diff_lines = 400

    [pr]
    auto_create = false
    base_branch = "main"
    labels = ["bugzero"]
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

try:  # Python 3.11+
    import tomllib  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - fallback for Python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]

_CONFIG_FILENAME = "bugzero.toml"


@dataclass(frozen=True)
class TestConfig:
    command: str = "pytest"
    focused: bool = True


@dataclass(frozen=True)
class AnalysisConfig:
    ignore_paths: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class FixLimitsConfig:
    max_modified_files: int = 1
    max_diff_bytes: int = 24_000
    max_diff_lines: int = 400


@dataclass(frozen=True)
class AutomationConfig:
    """
    Controls how aggressively BugZero automates fixes and PR creation.

    The `mode` field is a coarse switch:
    - "analysis_only": run analyzers and validation only; never auto‑apply fixes
      or open PRs.
    - "guardrailed_auto": allow automated changes/PRs when explicitly requested
      and within configured guardrails.
    - "auto_first": reserved for more aggressive automation strategies; behaves
      like "guardrailed_auto" in this phase.
    """

    mode: str = "analysis_only"
    max_auto_pr_per_run: int = 1
    require_tests_for_auto_pr: bool = True


@dataclass(frozen=True)
class PRConfig:
    auto_create: bool = False
    base_branch: Optional[str] = None
    labels: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class BugzeroConfig:
    test: TestConfig = field(default_factory=TestConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    fix_limits: FixLimitsConfig = field(default_factory=FixLimitsConfig)
    automation: AutomationConfig = field(default_factory=AutomationConfig)
    pr: PRConfig = field(default_factory=PRConfig)


_CONFIG_CACHE: Dict[Path, BugzeroConfig] = {}


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_str_list(value: Any, default: List[str]) -> List[str]:
    if isinstance(value, list):
        result: List[str] = []
        for item in value:
            if isinstance(item, str):
                item = item.strip()
                if item:
                    result.append(item)
        return result or list(default)
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",")]
        return [p for p in parts if p] or list(default)
    return list(default)


def _load_toml(path: Path) -> Mapping[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    except tomllib.TOMLDecodeError:
        # Invalid config should not break the main pipeline; fall back to defaults.
        return {}


def _apply_env_overrides(cfg: BugzeroConfig) -> BugzeroConfig:
    # Test configuration
    test_cmd_env = os.environ.get("BUGZERO_TEST_COMMAND")
    focused_env = os.environ.get("BUGZERO_FOCUSED_TESTS")

    test = TestConfig(
        command=test_cmd_env.strip() if test_cmd_env and test_cmd_env.strip() else cfg.test.command,
        focused=_as_bool(focused_env, cfg.test.focused) if focused_env is not None else cfg.test.focused,
    )

    # Analysis configuration
    ignore_paths_env = os.environ.get("BUGZERO_IGNORE_PATHS")
    analysis = AnalysisConfig(
        ignore_paths=_as_str_list(ignore_paths_env, cfg.analysis.ignore_paths)
        if ignore_paths_env is not None
        else list(cfg.analysis.ignore_paths),
    )

    # Fix limits – keep env compatibility with existing guardrail variables.
    max_files_env = os.environ.get("BUGZERO_MAX_FIX_FILES")
    max_bytes_env = os.environ.get("BUGZERO_MAX_FIX_DIFF_BYTES")
    max_lines_env = os.environ.get("BUGZERO_MAX_FIX_DIFF_LINES")

    fix_limits = FixLimitsConfig(
        max_modified_files=_as_int(max_files_env, cfg.fix_limits.max_modified_files)
        if max_files_env is not None
        else cfg.fix_limits.max_modified_files,
        max_diff_bytes=_as_int(max_bytes_env, cfg.fix_limits.max_diff_bytes)
        if max_bytes_env is not None
        else cfg.fix_limits.max_diff_bytes,
        max_diff_lines=_as_int(max_lines_env, cfg.fix_limits.max_diff_lines)
        if max_lines_env is not None
        else cfg.fix_limits.max_diff_lines,
    )

    # Automation configuration
    automation_mode_env = os.environ.get("BUGZERO_AUTOMATION_MODE")
    max_auto_pr_env = os.environ.get("BUGZERO_MAX_AUTO_PR_PER_RUN")
    require_tests_env = os.environ.get("BUGZERO_REQUIRE_TESTS_FOR_AUTO_PR")

    def _normalise_mode(value: str | None, default: str) -> str:
        if not value or not value.strip():
            return default
        lowered = value.strip().lower()
        # Only accept known modes; fall back to the previous value otherwise.
        if lowered in {"analysis_only", "guardrailed_auto", "auto_first"}:
            return lowered
        return default

    automation = AutomationConfig(
        mode=_normalise_mode(automation_mode_env, cfg.automation.mode),
        max_auto_pr_per_run=_as_int(max_auto_pr_env, cfg.automation.max_auto_pr_per_run)
        if max_auto_pr_env is not None
        else cfg.automation.max_auto_pr_per_run,
        require_tests_for_auto_pr=_as_bool(
            require_tests_env, cfg.automation.require_tests_for_auto_pr
        )
        if require_tests_env is not None
        else cfg.automation.require_tests_for_auto_pr,
    )

    # PR behaviour
    pr_auto_env = os.environ.get("BUGZERO_PR_AUTO_CREATE")
    pr_base_env = os.environ.get("BUGZERO_PR_BASE")
    pr_labels_env = os.environ.get("BUGZERO_PR_LABELS")

    pr = PRConfig(
        auto_create=_as_bool(pr_auto_env, cfg.pr.auto_create)
        if pr_auto_env is not None
        else cfg.pr.auto_create,
        base_branch=pr_base_env.strip() if pr_base_env and pr_base_env.strip() else cfg.pr.base_branch,
        labels=_as_str_list(pr_labels_env, cfg.pr.labels) if pr_labels_env is not None else list(cfg.pr.labels),
    )

    return BugzeroConfig(
        test=test,
        analysis=analysis,
        fix_limits=fix_limits,
        automation=automation,
        pr=pr,
    )


def _build_config_from_mapping(data: Mapping[str, Any]) -> BugzeroConfig:
    test_section = data.get("test") or {}
    analysis_section = data.get("analysis") or {}
    fix_section = data.get("fix_limits") or {}
    automation_section = data.get("automation") or {}
    pr_section = data.get("pr") or {}

    test = TestConfig(
        command=str(test_section.get("command") or "pytest").strip() or "pytest",
        focused=bool(test_section.get("focused")) if "focused" in test_section else True,
    )

    analysis = AnalysisConfig(
        ignore_paths=_as_str_list(analysis_section.get("ignore_paths"), []),
    )

    fix_limits = FixLimitsConfig(
        max_modified_files=_as_int(fix_section.get("max_modified_files"), 1),
        max_diff_bytes=_as_int(fix_section.get("max_diff_bytes"), 24_000),
        max_diff_lines=_as_int(fix_section.get("max_diff_lines"), 400),
    )

    def _normalise_mode(value: Any, default: str) -> str:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"analysis_only", "guardrailed_auto", "auto_first"}:
                return lowered
        return default

    automation = AutomationConfig(
        mode=_normalise_mode(automation_section.get("mode"), "analysis_only"),
        max_auto_pr_per_run=_as_int(automation_section.get("max_auto_pr_per_run"), 1),
        require_tests_for_auto_pr=bool(automation_section.get("require_tests_for_auto_pr"))
        if "require_tests_for_auto_pr" in automation_section
        else True,
    )

    pr = PRConfig(
        auto_create=bool(pr_section.get("auto_create")) if "auto_create" in pr_section else False,
        base_branch=(str(pr_section.get("base_branch")).strip() or None)
        if "base_branch" in pr_section and pr_section.get("base_branch") is not None
        else None,
        labels=_as_str_list(pr_section.get("labels"), []),
    )

    return BugzeroConfig(
        test=test,
        analysis=analysis,
        fix_limits=fix_limits,
        automation=automation,
        pr=pr,
    )


def load_config_for_repo(repo_root: str | Path) -> BugzeroConfig:
    """
    Load the BugZero configuration for a given repository root.

    Missing or invalid configuration files result in a default config. Environment
    variables are applied on top of file-based values.
    """

    root = Path(repo_root).resolve()

    # Cache by resolved path to avoid repeatedly parsing the same file when
    # multiple components read configuration during a single run.
    cached = _CONFIG_CACHE.get(root)
    if cached is not None:
        return cached

    config_path = root / _CONFIG_FILENAME
    data = _load_toml(config_path)
    base_cfg = _build_config_from_mapping(data) if data else BugzeroConfig()
    final_cfg = _apply_env_overrides(base_cfg)
    _CONFIG_CACHE[root] = final_cfg
    return final_cfg


__all__ = [
    "BugzeroConfig",
    "TestConfig",
    "AnalysisConfig",
    "FixLimitsConfig",
    "AutomationConfig",
    "PRConfig",
    "load_config_for_repo",
]

