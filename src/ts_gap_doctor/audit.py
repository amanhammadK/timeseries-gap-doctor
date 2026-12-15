"""Top-level orchestration for auditing and repairing time-series files."""

from __future__ import annotations

from pathlib import Path
from typing import TextIO

from .anomalies import (
    detect_dst_transitions,
    detect_duplicates,
    detect_hampel_outliers,
    detect_non_monotonic,
    detect_step_changes,
)
from .cadence import detect_gaps, infer_cadence
from .io import format_timestamp, load_records
from .models import AuditConfig, AuditReport, ParseIssue, Record, RepairConfig, RepairResult
from .repair import apply_repair, deduplicate_and_sort


def _detect_timezone_mode(records: list[Record]) -> str:
    if not records:
        return "empty"
    aware = sum(1 for rec in records if rec.tz_offset_seconds is not None)
    if aware == 0:
        return "naive"
    if aware == len(records):
        return "aware"
    return "mixed"


def _compute_health_score(
    *,
    total_rows: int,
    unique_timestamps: int,
    parse_issues: int,
    non_monotonic: int,
    duplicate_groups: int,
    dst_transitions: int,
    missing_buckets: int,
    step_changes: int,
    outliers: int,
    missing_values: int,
    value_col_count: int,
) -> float:
    """Compute a deterministic 0-100 data integrity score."""
    if total_rows == 0:
        return 0.0

    denom = max(1, total_rows)
    expected_buckets = max(1, unique_timestamps + missing_buckets)
    value_cells = max(1, unique_timestamps * max(1, value_col_count))

    penalty = 0.0
    penalty += min(25.0, (parse_issues / denom) * 100.0)
    penalty += min(20.0, (non_monotonic / denom) * 80.0)
    penalty += min(15.0, (duplicate_groups / denom) * 60.0)
    penalty += min(30.0, (missing_buckets / expected_buckets) * 100.0)
    penalty += min(10.0, (missing_values / value_cells) * 40.0)
    penalty += min(15.0, (outliers / value_cells) * 120.0)
    penalty += min(10.0, step_changes * 2.5)
    penalty += min(10.0, dst_transitions * 2.0)

    return round(max(0.0, 100.0 - penalty), 2)


def audit_records(
    records: list[Record],
    parse_issues: list[ParseIssue],
    all_columns: list[str],
    value_cols: list[str],
    *,
    source_name: str,
    input_format: str,
    total_rows: int,
    config: AuditConfig,
) -> AuditReport:
    """Run all integrity detectors over already-loaded Record objects."""
    tz_mode = _detect_timezone_mode(records)
    tz_aware = tz_mode in ("aware", "mixed")

    extra_issues = list(parse_issues)
    if tz_mode == "mixed":
        extra_issues.append(
            ParseIssue(
                row_index=0,
                kind="mixed_timezones",
                column=config.timestamp_col,
                raw_value="",
                message=(
                    "Dataset mixes timezone-aware and naive timestamps; naive timestamps "
                    "were normalized as UTC for ordering."
                ),
            )
        )

    non_monotonic = detect_non_monotonic(records)
    duplicates = detect_duplicates(records, value_cols, tz_aware=tz_aware)

    # Deduplicate (keeping last) & sort for cadence, gap, outlier, and step analysis.
    extra_cols = [c for c in all_columns if c != config.timestamp_col and c not in value_cols]
    sorted_rows, _ = deduplicate_and_sort(records, value_cols, extra_cols, strategy="last")
    sorted_epochs = [r.epoch_seconds for r in sorted_rows]

    cadence = infer_cadence(
        sorted_epochs,
        configured_seconds=config.cadence_seconds,
        jitter_ratio=config.jitter_ratio,
    )
    dst_transitions = detect_dst_transitions(records, cadence)
    gaps = detect_gaps(sorted_epochs, cadence, tz_aware=tz_aware)
    total_missing_buckets = sum(g.missing_buckets for g in gaps)

    col_series = {col: [r.values[col] for r in sorted_rows] for col in value_cols}
    missing_values_by_col = {
        col: sum(1 for val in series if val is None) for col, series in col_series.items()
    }

    outliers = detect_hampel_outliers(
        sorted_epochs,
        col_series,
        tz_aware=tz_aware,
        window_half_width=config.hampel_window,
        n_sigma=config.hampel_sigma,
    )
    step_changes = detect_step_changes(
        sorted_epochs,
        col_series,
        tz_aware=tz_aware,
        window=config.step_window,
        sigma_threshold=config.step_sigma,
    )

    issue_count = (
        len(extra_issues)
        + len(non_monotonic)
        + len(duplicates)
        + len(dst_transitions)
        + len(gaps)
        + len(step_changes)
        + len(outliers)
        + sum(missing_values_by_col.values())
    )
    health_score = _compute_health_score(
        total_rows=total_rows,
        unique_timestamps=len(sorted_epochs),
        parse_issues=len(extra_issues),
        non_monotonic=len(non_monotonic),
        duplicate_groups=len(duplicates),
        dst_transitions=len(dst_transitions),
        missing_buckets=total_missing_buckets,
        step_changes=len(step_changes),
        outliers=len(outliers),
        missing_values=sum(missing_values_by_col.values()),
        value_col_count=len(value_cols),
    )

    start_ts = format_timestamp(sorted_epochs[0], tz_aware=tz_aware) if sorted_epochs else None
    end_ts = format_timestamp(sorted_epochs[-1], tz_aware=tz_aware) if sorted_epochs else None

    return AuditReport(
        source=source_name,
        input_format=input_format,
        timestamp_column=config.timestamp_col,
        value_columns=value_cols,
        total_rows=total_rows,
        valid_rows=len(records),
        unique_timestamps=len(sorted_epochs),
        start_timestamp=start_ts,
        end_timestamp=end_ts,
        timezone_mode=tz_mode,
        cadence=cadence,
        parse_issues=extra_issues,
        non_monotonic_events=non_monotonic,
        duplicate_groups=duplicates,
        dst_transitions=dst_transitions,
        gaps=gaps,
        step_changes=step_changes,
        hampel_outliers=outliers,
        total_missing_buckets=total_missing_buckets,
        missing_values_by_column=missing_values_by_col,
        health_score=health_score,
        issue_count=issue_count,
    )


def audit_series(
    source: str | Path | TextIO,
    *,
    input_format: str | None = None,
    config: AuditConfig | None = None,
) -> AuditReport:
    """Load a CSV or JSONL time series and produce an integrity AuditReport."""
    cfg = config or AuditConfig()
    source_name = str(source) if isinstance(source, (str, Path)) else "<stdin>"
    records, parse_issues, all_cols, value_cols, resolved_fmt, total_rows = load_records(
        source,
        input_format=input_format,
        timestamp_col=cfg.timestamp_col,
        value_cols=cfg.value_cols,
        ts_format=cfg.ts_format,
    )
    return audit_records(
        records,
        parse_issues,
        all_cols,
        value_cols,
        source_name=source_name,
        input_format=resolved_fmt,
        total_rows=total_rows,
        config=cfg,
    )


def repair_series(
    source: str | Path | TextIO,
    *,
    input_format: str | None = None,
    audit_config: AuditConfig | None = None,
    repair_config: RepairConfig | None = None,
) -> RepairResult:
    """Load, audit, and deterministically repair a CSV or JSONL time series."""
    a_cfg = audit_config or AuditConfig()
    r_cfg = repair_config or RepairConfig()
    source_name = str(source) if isinstance(source, (str, Path)) else "<stdin>"
    records, parse_issues, all_cols, value_cols, resolved_fmt, total_rows = load_records(
        source,
        input_format=input_format,
        timestamp_col=a_cfg.timestamp_col,
        value_cols=a_cfg.value_cols,
        ts_format=a_cfg.ts_format,
    )
    report = audit_records(
        records,
        parse_issues,
        all_cols,
        value_cols,
        source_name=source_name,
        input_format=resolved_fmt,
        total_rows=total_rows,
        config=a_cfg,
    )
    return apply_repair(
        records,
        all_cols,
        value_cols,
        report,
        a_cfg,
        r_cfg,
    )
