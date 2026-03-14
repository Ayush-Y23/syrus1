from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, median
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple


def _get_nested(mapping: Mapping[str, Any], *path: str) -> Any:
    cur: Any = mapping
    for key in path:
        if not isinstance(cur, Mapping):
            return None
        cur = cur.get(key)
    return cur


def _coerce_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _is_success(record: Mapping[str, Any]) -> bool:
    """
    Determine whether a run is considered "successful" for analytics purposes.

    We treat a run as successful when:
    - tests_after succeeded (if present), and
    - regressions were not detected (if present).

    If tests_after is missing, the run is not counted as a success.
    """

    validation = record.get("validation_results")
    if not isinstance(validation, Mapping):
        validation = _get_nested(record, "resolution_report", "validation_results")
    if not isinstance(validation, Mapping):
        return False

    tests_after = _get_nested(validation, "tests_after")
    if not isinstance(tests_after, Mapping):
        return False

    succeeded = bool(tests_after.get("succeeded"))
    regressions = bool(validation.get("regressions_detected"))
    return succeeded and not regressions


def _category(record: Mapping[str, Any]) -> str:
    value = record.get("incident_category")
    if value is None:
        value = _get_nested(record, "payload", "category")
    value = str(value).strip() if value is not None else ""
    return value or "unknown"


def _ttr_seconds(record: Mapping[str, Any]) -> Optional[float]:
    value = record.get("time_to_resolution_seconds")
    if value is None:
        value = _get_nested(record, "resolution_report", "time_to_resolution_seconds")
    return _coerce_float(value)


@dataclass(frozen=True)
class AnalyticsSummary:
    total_runs: int
    successful_runs: int
    success_rate: float
    avg_time_to_resolution_seconds: Optional[float]
    median_time_to_resolution_seconds: Optional[float]
    top_categories: List[Tuple[str, int]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_runs": self.total_runs,
            "successful_runs": self.successful_runs,
            "success_rate": self.success_rate,
            "avg_time_to_resolution_seconds": self.avg_time_to_resolution_seconds,
            "median_time_to_resolution_seconds": self.median_time_to_resolution_seconds,
            "top_categories": [{"category": c, "count": n} for c, n in self.top_categories],
        }


def compute_analytics(
    runs: Iterable[Mapping[str, Any]],
    *,
    top_n: int = 5,
) -> AnalyticsSummary:
    records = list(runs)
    total = len(records)

    successful = sum(1 for r in records if _is_success(r))
    success_rate = (successful / total) if total else 0.0

    ttrs: List[float] = []
    for r in records:
        ttr = _ttr_seconds(r)
        if ttr is not None and ttr >= 0:
            ttrs.append(ttr)

    avg_ttr = mean(ttrs) if ttrs else None
    median_ttr = median(ttrs) if ttrs else None

    counts: Dict[str, int] = {}
    for r in records:
        cat = _category(r)
        counts[cat] = counts.get(cat, 0) + 1

    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[: max(0, int(top_n))]

    return AnalyticsSummary(
        total_runs=total,
        successful_runs=successful,
        success_rate=success_rate,
        avg_time_to_resolution_seconds=avg_ttr,
        median_time_to_resolution_seconds=median_ttr,
        top_categories=top,
    )


__all__ = ["AnalyticsSummary", "compute_analytics"]

