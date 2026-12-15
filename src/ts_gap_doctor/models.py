"""Typed data models for time-series auditing and deterministic repair."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Record:
    """Single parsed observation from CSV or JSONL."""

    row_index: int
    raw_timestamp: str
    timestamp: datetime
    epoch_seconds: float
    tz_offset_seconds: float | None
    values: dict[str, float | None]
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParseIssue:
    """Malformed row, unparseable timestamp, or non-numeric value warning."""

    row_index: int
    kind: str
    column: str | None
    raw_value: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CadenceInfo:
    """Inferred or configured sampling interval statistics."""

    inferred_seconds: float | None
    configured_seconds: float | None
    effective_seconds: float | None
    confidence: float
    tolerance_seconds: float
    positive_deltas: int
    matching_deltas: int
    min_delta_seconds: float | None
    median_delta_seconds: float | None
    p95_delta_seconds: float | None
    max_delta_seconds: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NonMonotonicEvent:
    """Out-of-order timestamp where current timestamp precedes previous."""

    row_index: int
    previous_timestamp: str
    current_timestamp: str
    delta_seconds: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DuplicateGroup:
    """Timestamp occurring more than once in the input series."""

    timestamp: str
    epoch_seconds: float
    row_indices: list[int]
    count: int
    has_conflicting_values: bool
    conflicting_columns: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DstTransition:
    """Detected daylight saving offset shift or suspected naive 1-hour jump."""

    row_index: int
    timestamp: str
    previous_timestamp: str
    # "offset_spring_forward" | "offset_fall_back" | "naive_spring_forward" | "naive_fall_back"
    kind: str
    detection_mode: str  # "tz_offset" | "naive_heuristic"
    previous_offset_seconds: float | None
    current_offset_seconds: float | None
    offset_change_seconds: float
    utc_delta_seconds: float
    wall_delta_seconds: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GapInterval:
    """Contiguous range of missing time buckets between observed ticks."""

    start_timestamp: str
    end_timestamp: str
    first_missing_timestamp: str
    last_missing_timestamp: str
    duration_seconds: float
    missing_buckets: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StepChange:
    """Sustained level shift detected in a numeric column."""

    column: str
    timestamp: str
    sorted_index: int
    left_median: float
    right_median: float
    delta: float
    robust_z: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HampelOutlier:
    """Point anomaly detected by rolling Hampel median/MAD filter."""

    column: str
    timestamp: str
    sorted_index: int
    observed: float
    local_median: float
    local_mad: float
    sigma_factor: float
    suggested_value: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AuditConfig:
    """Configuration for time-series integrity auditing."""

    timestamp_col: str = "timestamp"
    value_cols: list[str] | None = None
    ts_format: str | None = None
    cadence_seconds: float | None = None
    jitter_ratio: float = 0.05
    hampel_window: int = 3
    hampel_sigma: float = 3.0
    step_window: int = 5
    step_sigma: float = 4.0


@dataclass
class RepairConfig:
    """Configuration for deterministic time-series repair."""

    method: str = "linear"  # "ffill" | "linear" | "seasonal-naive"
    dedupe: str = "last"  # "first" | "last" | "mean" | "median"
    max_gap_buckets: int | None = None
    season_period_buckets: int | None = None
    season_period_seconds: float | None = None
    replace_outliers: bool = False
    flag_col: str | None = "_ts_gap_doctor_status"


@dataclass
class AuditReport:
    """Full transparent audit report for a time-series dataset."""

    source: str
    input_format: str
    timestamp_column: str
    value_columns: list[str]
    total_rows: int
    valid_rows: int
    unique_timestamps: int
    start_timestamp: str | None
    end_timestamp: str | None
    timezone_mode: str  # "aware" | "naive" | "mixed" | "empty"
    cadence: CadenceInfo
    parse_issues: list[ParseIssue]
    non_monotonic_events: list[NonMonotonicEvent]
    duplicate_groups: list[DuplicateGroup]
    dst_transitions: list[DstTransition]
    gaps: list[GapInterval]
    step_changes: list[StepChange]
    hampel_outliers: list[HampelOutlier]
    total_missing_buckets: int
    missing_values_by_column: dict[str, int]
    health_score: float
    issue_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "input_format": self.input_format,
            "timestamp_column": self.timestamp_column,
            "value_columns": self.value_columns,
            "summary": {
                "total_rows": self.total_rows,
                "valid_rows": self.valid_rows,
                "unique_timestamps": self.unique_timestamps,
                "start_timestamp": self.start_timestamp,
                "end_timestamp": self.end_timestamp,
                "timezone_mode": self.timezone_mode,
                "health_score": self.health_score,
                "issue_count": self.issue_count,
                "parse_issue_count": len(self.parse_issues),
                "non_monotonic_count": len(self.non_monotonic_events),
                "duplicate_group_count": len(self.duplicate_groups),
                "dst_transition_count": len(self.dst_transitions),
                "gap_interval_count": len(self.gaps),
                "total_missing_buckets": self.total_missing_buckets,
                "step_change_count": len(self.step_changes),
                "hampel_outlier_count": len(self.hampel_outliers),
                "missing_values_by_column": self.missing_values_by_column,
            },
            "cadence": self.cadence.to_dict(),
            "parse_issues": [item.to_dict() for item in self.parse_issues],
            "non_monotonic_events": [item.to_dict() for item in self.non_monotonic_events],
            "duplicate_groups": [item.to_dict() for item in self.duplicate_groups],
            "dst_transitions": [item.to_dict() for item in self.dst_transitions],
            "gaps": [item.to_dict() for item in self.gaps],
            "step_changes": [item.to_dict() for item in self.step_changes],
            "hampel_outliers": [item.to_dict() for item in self.hampel_outliers],
        }


@dataclass
class RepairSummary:
    """Transparent summary of deterministic repair operations."""

    method: str
    dedupe_strategy: str
    cadence_seconds: float | None
    season_period_buckets: int | None
    max_gap_buckets: int | None
    replace_outliers: bool
    input_rows: int
    output_rows: int
    rows_deduplicated: int
    buckets_inserted: int
    filled_values_by_column: dict[str, int]
    unfilled_values_by_column: dict[str, int]
    outliers_replaced_by_column: dict[str, int]
    status_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RepairResult:
    """Output bundle containing repaired rows, audit report, and repair summary."""

    rows: list[dict[str, Any]]
    fieldnames: list[str]
    audit: AuditReport
    summary: RepairSummary

    def to_report_dict(self) -> dict[str, Any]:
        return {
            "audit": self.audit.to_dict(),
            "repair": self.summary.to_dict(),
        }
