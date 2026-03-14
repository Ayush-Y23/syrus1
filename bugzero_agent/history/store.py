from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from uuid import uuid4

from bugzero_agent.incident_parser.models import IncidentPayload
from bugzero_agent.orchestrator.context import (
    DiagnosisRecord,
    FixProposal,
    IncidentContext,
    ResolutionReport,
    ValidationResults,
)


def _model_to_dict(value: Any) -> Any:
    """
    Best-effort conversion of Pydantic models (v1 or v2) into plain dicts.
    """
    if value is None:
        return None

    def _json_safe(obj: Any) -> Any:
        if obj is None:
            return None
        if isinstance(obj, (str, int, float, bool)):
            return obj
        if isinstance(obj, datetime):
            # Keep consistent with other timestamps in this module.
            return obj.replace(microsecond=0).isoformat() + "Z"
        if isinstance(obj, dict):
            return {str(k): _json_safe(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [_json_safe(v) for v in obj]
        return str(obj)

    # Prefer Pydantic's JSON-mode dump when available (v2).
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json")
        except TypeError:
            return _json_safe(model_dump())

    # Pydantic v1: `.json()` exists and uses encoders for datetimes.
    json_fn = getattr(value, "json", None)
    if callable(json_fn):
        try:
            return json.loads(json_fn())
        except TypeError:
            return _json_safe(json.loads(json_fn()))  # type: ignore[arg-type]

    dict_fn = getattr(value, "dict", None)
    if callable(dict_fn):
        return _json_safe(dict_fn())

    return _json_safe(value)


def _list_of_models_to_dict(values: Iterable[Any]) -> List[Any]:
    return [_model_to_dict(v) for v in values]


@dataclass
class RunHistoryRecord:
    """
    Structured representation of a single incident resolution run.

    The fields are intentionally JSON-serializable primitives and nested
    structures so they can be stored in simple backends such as the filesystem
    or SQLite without additional encoding logic.
    """

    id: str
    created_at: str

    repo_url: Optional[str]
    commit_ref: Optional[str]
    work_branch: Optional[str]

    incident_id: Optional[str]
    incident_summary: str
    incident_category: Optional[str]
    incident_source: Optional[str]

    payload: Dict[str, Any]
    parsed_fields: Optional[Dict[str, Any]]
    diagnoses: List[Dict[str, Any]]
    fix_proposal: Optional[Dict[str, Any]]
    validation_results: Optional[Dict[str, Any]]
    resolution_report: Dict[str, Any]

    confidence_score: float
    risk_level: str
    time_to_resolution_seconds: Optional[float]

    metrics: Dict[str, Any]

    pr_url: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "repo_url": self.repo_url,
            "commit_ref": self.commit_ref,
            "work_branch": self.work_branch,
            "incident_id": self.incident_id,
            "incident_summary": self.incident_summary,
            "incident_category": self.incident_category,
            "incident_source": self.incident_source,
            "payload": self.payload,
            "parsed_fields": self.parsed_fields,
            "diagnoses": self.diagnoses,
            "fix_proposal": self.fix_proposal,
            "validation_results": self.validation_results,
            "resolution_report": self.resolution_report,
            "confidence_score": self.confidence_score,
            "risk_level": self.risk_level,
            "time_to_resolution_seconds": self.time_to_resolution_seconds,
            "metrics": self.metrics,
            "pr_url": self.pr_url,
        }

    @classmethod
    def from_components(
        cls,
        *,
        context: IncidentContext,
        report: ResolutionReport,
        incident_payload: IncidentPayload,
        repo_url: Optional[str],
        commit_ref: Optional[str],
        work_branch: Optional[str],
    ) -> "RunHistoryRecord":
        """
        Build a history record from the orchestrator context and final report.
        """

        payload_dict = {
            "source": incident_payload.source,
            "category": getattr(incident_payload.category, "value", None)
            if getattr(incident_payload, "category", None) is not None
            else None,
            "raw": dict(getattr(incident_payload, "raw", {}) or {}),
        }

        parsed_dict: Optional[Dict[str, Any]] = None
        if context.parsed_fields is not None:
            parsed_dict = _model_to_dict(context.parsed_fields)

        diagnoses_dicts = _list_of_models_to_dict(context.diagnoses or [])

        fix_dict: Optional[Dict[str, Any]] = None
        if context.fix_proposal is not None:
            fix_dict = _model_to_dict(context.fix_proposal)

        validation_dict: Optional[Dict[str, Any]] = None
        if context.validation_results is not None:
            validation_dict = _model_to_dict(context.validation_results)

        report_dict = _model_to_dict(report)

        created_at = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"

        return cls(
            id=uuid4().hex,
            created_at=created_at,
            repo_url=repo_url,
            commit_ref=commit_ref,
            work_branch=work_branch,
            incident_id=report.incident_id,
            incident_summary=report.incident_summary,
            incident_category=report.incident_category,
            incident_source=incident_payload.source,
            payload=payload_dict,
            parsed_fields=parsed_dict,
            diagnoses=diagnoses_dicts,
            fix_proposal=fix_dict,
            validation_results=validation_dict,
            resolution_report=report_dict,
            confidence_score=report.confidence_score,
            risk_level=report.risk_level,
            time_to_resolution_seconds=report.time_to_resolution_seconds,
            metrics=dict(context.metrics or {}),
            pr_url=report.pr_url,
        )


class RunHistoryStore:
    """
    Filesystem-based run history store.

    Each run is persisted as a single JSON file inside `runs_dir`, named
    `<run_id>.json`. Writes are best-effort and never raise in the orchestrator
    call sites so that history persistence cannot break the main pipeline.
    """

    def __init__(self, runs_dir: Path) -> None:
        self._runs_dir = runs_dir

    @property
    def runs_dir(self) -> Path:
        return self._runs_dir

    def save(self, record: RunHistoryRecord) -> str:
        """
        Persist a run record to disk, returning its ID.
        """

        self._runs_dir.mkdir(parents=True, exist_ok=True)

        run_id = record.id
        data = record.to_dict()

        tmp_path = self._runs_dir / f"{run_id}.json.tmp"
        final_path = self._runs_dir / f"{run_id}.json"

        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(final_path)

        return run_id

    def load(self, run_id: str) -> Dict[str, Any]:
        """
        Load a previously saved run record by ID.
        """

        path = self._runs_dir / f"{run_id}.json"
        raw = path.read_text(encoding="utf-8")
        return json.loads(raw)

    def list_runs(self) -> List[Dict[str, Any]]:
        """
        Return a list of all stored run records.

        This is primarily intended for analytics and CLI tooling.
        """

        records: List[Dict[str, Any]] = []
        if not self._runs_dir.exists():
            return records

        for path in sorted(self._runs_dir.glob("*.json")):
            try:
                raw = path.read_text(encoding="utf-8")
                data = json.loads(raw)
            except OSError:
                continue
            except json.JSONDecodeError:
                continue
            records.append(data)

        return records


def _default_runs_dir_for_repo(repo_url: Optional[str]) -> Path:
    """
    Choose a default `runs/` directory for a given repository URL or path.

    - If `repo_url` looks like a local path and exists, store history under
      `<repo_root>/runs`.
    - Otherwise, fall back to `~/.bugzero/runs`.
    """

    if repo_url:
        candidate = Path(repo_url)
        try:
            if candidate.exists():
                return candidate / "runs"
        except OSError:
            # If the path is not valid on this platform, ignore and fall back.
            pass

    return Path.home() / ".bugzero" / "runs"


def create_default_store_for_repo(repo_url: Optional[str]) -> RunHistoryStore:
    """
    Factory for the default run history store used by the orchestrator.
    """

    runs_dir = _default_runs_dir_for_repo(repo_url)
    return RunHistoryStore(runs_dir)


__all__ = [
    "RunHistoryRecord",
    "RunHistoryStore",
    "create_default_store_for_repo",
]

