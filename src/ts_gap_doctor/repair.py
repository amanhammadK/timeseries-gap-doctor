"""Deterministic deduplication, grid materialization, outlier replacement, and gap repair."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import fmean, median
from typing import Any

from .anomalies import detect_hampel_outliers
from .io import format_timestamp
from .models import (
    AuditConfig,
    AuditReport,
    CadenceInfo,
    Record,
    RepairConfig,
    RepairResult,
    RepairSummary,
)

VALID_METHODS = ("ffill", "linear", "seasonal-naive")
VALID_DEDUPE = ("first", "last", "mean", "median")


@dataclass
class _WorkingRow:
    epoch_seconds: float
    values: dict[str, float | None]
    extra: dict[str, Any]
    inserted: bool = False
    deduped: bool = False
    outlier_replaced: bool = False
    filled_cols: int = 0
    unfilled_cols: int = 0


def _aggregate_group(
    group: list[Record],
    value_cols: list[str],
    extra_cols: list[str],
    strategy: str,
) -> _WorkingRow:
    if len(group) == 1:
        rec = group[0]
        return _WorkingRow(
            epoch_seconds=rec.epoch_seconds,
            values=dict(rec.values),
            extra={col: rec.extra.get(col) for col in extra_cols},
            deduped=False,
        )

    if strategy == "first":
        chosen = group[0]
        return _WorkingRow(
            epoch_seconds=chosen.epoch_seconds,
            values=dict(chosen.values),
            extra={col: chosen.extra.get(col) for col in extra_cols},
            deduped=True,
        )
    if strategy == "last":
        chosen = group[-1]
        return _WorkingRow(
            epoch_seconds=chosen.epoch_seconds,
            values=dict(chosen.values),
            extra={col: chosen.extra.get(col) for col in extra_cols},
            deduped=True,
        )

    agg_values: dict[str, float | None] = {}
    for col in value_cols:
        valid = [rec.values[col] for rec in group if rec.values.get(col) is not None]
        if not valid:
            agg_values[col] = None
        elif strategy == "mean":
            agg_values[col] = round(float(fmean(valid)), 6)
        else:
            agg_values[col] = round(float(median(valid)), 6)

    agg_extra: dict[str, Any] = {}
    for col in extra_cols:
        val = None
        for rec in reversed(group):
            candidate = rec.extra.get(col)
            if candidate is not None and str(candidate).strip() != "":
                val = candidate
                break
        agg_extra[col] = val

    return _WorkingRow(
        epoch_seconds=group[0].epoch_seconds,
        values=agg_values,
        extra=agg_extra,
        deduped=True,
    )


def deduplicate_and_sort(
    records: list[Record],
    value_cols: list[str],
    extra_cols: list[str],
    strategy: str,
) -> tuple[list[_WorkingRow], int]:
    """Deterministically sort by normalized epoch and collapse duplicate timestamps."""
    if strategy not in VALID_DEDUPE:
        raise ValueError(f"Invalid dedupe strategy {strategy!r}. Choose from {VALID_DEDUPE}.")

    grouped: dict[float, list[Record]] = defaultdict(list)
    for rec in records:
        grouped[round(rec.epoch_seconds, 6)].append(rec)

    rows: list[_WorkingRow] = []
    for key in sorted(grouped.keys()):
        rows.append(_aggregate_group(grouped[key], value_cols, extra_cols, strategy))

    deduped_count = len(records) - len(rows)
    return rows, deduped_count


def _materialize_missing_buckets(
    rows: list[_WorkingRow],
    value_cols: list[str],
    extra_cols: list[str],
    cadence: CadenceInfo,
) -> tuple[list[_WorkingRow], int]:
    step = cadence.effective_seconds
    if step is None or step <= 0 or len(rows) < 2:
        return list(rows), 0

    tol = cadence.tolerance_seconds
    grid: list[_WorkingRow] = [rows[0]]
    inserted = 0

    for i in range(1, len(rows)):
        prev = rows[i - 1]
        curr = rows[i]
        delta = curr.epoch_seconds - prev.epoch_seconds
        if delta > step + tol:
            exact_steps = delta / step
            rounded_steps = int(round(exact_steps))
            if rounded_steps >= 2:
                missing = rounded_steps - 1
            elif exact_steps >= 1.5:
                missing = 1
            else:
                missing = 0

            for k in range(1, missing + 1):
                grid.append(
                    _WorkingRow(
                        epoch_seconds=prev.epoch_seconds + k * step,
                        values={col: None for col in value_cols},
                        extra={col: None for col in extra_cols},
                        inserted=True,
                    )
                )
                inserted += 1

        grid.append(curr)

    return grid, inserted


def _contiguous_null_runs(values: list[float | None]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    i = 0
    n = len(values)
    while i < n:
        if values[i] is None:
            start = i
            while i < n and values[i] is None:
                i += 1
            runs.append((start, i))
        else:
            i += 1
    return runs


def _resolve_season_period(
    config: RepairConfig,
    cadence: CadenceInfo,
    grid_len: int,
) -> int:
    if config.season_period_buckets is not None:
        if config.season_period_buckets < 1:
            raise ValueError("season_period_buckets must be >= 1")
        return config.season_period_buckets

    step = cadence.effective_seconds
    if config.season_period_seconds is not None:
        if step is None or step <= 0:
            raise ValueError("Cannot convert season period seconds without a valid cadence.")
        buckets = int(round(config.season_period_seconds / step))
        if buckets < 1:
            raise ValueError("Resolved seasonal period must be at least 1 cadence bucket.")
        return buckets

    if step is not None and step > 0 and 86400.0 % step <= 1e-6:
        daily_buckets = int(round(86400.0 / step))
        if 1 <= daily_buckets < grid_len:
            return daily_buckets

    raise ValueError(
        "seasonal-naive requires --season-period (e.g. '24' buckets or '1d' duration) "
        "when a daily seasonal period cannot be inferred from the series length."
    )


def apply_repair(
    records: list[Record],
    all_columns: list[str],
    value_cols: list[str],
    audit_report: AuditReport,
    audit_config: AuditConfig,
    repair_config: RepairConfig,
) -> RepairResult:
    """Execute full deterministic repair on parsed records."""
    if repair_config.method not in VALID_METHODS:
        raise ValueError(
            f"Invalid repair method {repair_config.method!r}. Choose from {VALID_METHODS}."
        )
    if repair_config.dedupe not in VALID_DEDUPE:
        raise ValueError(
            f"Invalid dedupe strategy {repair_config.dedupe!r}. Choose from {VALID_DEDUPE}."
        )
    if repair_config.max_gap_buckets is not None and repair_config.max_gap_buckets < 1:
        raise ValueError("max_gap_buckets must be >= 1")

    tz_aware = audit_report.timezone_mode in ("aware", "mixed")
    extra_cols = [
        col for col in all_columns if col != audit_config.timestamp_col and col not in value_cols
    ]

    working_rows, deduped_count = deduplicate_and_sort(
        records, value_cols, extra_cols, repair_config.dedupe
    )

    outliers_replaced_by_col: dict[str, int] = {col: 0 for col in value_cols}
    if repair_config.replace_outliers and working_rows:
        epochs = [r.epoch_seconds for r in working_rows]
        col_series = {col: [r.values[col] for r in working_rows] for col in value_cols}
        outliers = detect_hampel_outliers(
            epochs,
            col_series,
            tz_aware=tz_aware,
            window_half_width=audit_config.hampel_window,
            n_sigma=audit_config.hampel_sigma,
        )
        for outlier in outliers:
            working_rows[outlier.sorted_index].values[outlier.column] = outlier.suggested_value
            working_rows[outlier.sorted_index].outlier_replaced = True
            outliers_replaced_by_col[outlier.column] += 1

    grid, buckets_inserted = _materialize_missing_buckets(
        working_rows, value_cols, extra_cols, audit_report.cadence
    )

    season_period: int | None = None
    if repair_config.method == "seasonal-naive" and grid:
        season_period = _resolve_season_period(repair_config, audit_report.cadence, len(grid))

    filled_by_col: dict[str, int] = {col: 0 for col in value_cols}
    unfilled_by_col: dict[str, int] = {col: 0 for col in value_cols}

    for col in value_cols:
        original_series = [row.values[col] for row in grid]
        repaired_series = list(original_series)
        runs = _contiguous_null_runs(original_series)

        for start, end in runs:
            run_len = end - start
            exceeds_limit = (
                repair_config.max_gap_buckets is not None
                and run_len > repair_config.max_gap_buckets
            )
            if exceeds_limit:
                unfilled_by_col[col] += run_len
                for idx in range(start, end):
                    grid[idx].unfilled_cols += 1
                continue

            if repair_config.method == "ffill":
                left_idx = start - 1
                if left_idx >= 0 and original_series[left_idx] is not None:
                    fill_val = original_series[left_idx]
                    for idx in range(start, end):
                        repaired_series[idx] = fill_val
                        grid[idx].filled_cols += 1
                        filled_by_col[col] += 1
                else:
                    unfilled_by_col[col] += run_len
                    for idx in range(start, end):
                        grid[idx].unfilled_cols += 1

            elif repair_config.method == "linear":
                left_idx = start - 1
                right_idx = end
                if (
                    left_idx >= 0
                    and right_idx < len(grid)
                    and original_series[left_idx] is not None
                    and original_series[right_idx] is not None
                ):
                    t0 = grid[left_idx].epoch_seconds
                    t1 = grid[right_idx].epoch_seconds
                    v0 = original_series[left_idx]
                    v1 = original_series[right_idx]
                    assert v0 is not None and v1 is not None
                    span = t1 - t0
                    for idx in range(start, end):
                        frac = (grid[idx].epoch_seconds - t0) / span if span > 0 else 0.0
                        repaired_series[idx] = round(v0 + (v1 - v0) * frac, 6)
                        grid[idx].filled_cols += 1
                        filled_by_col[col] += 1
                else:
                    unfilled_by_col[col] += run_len
                    for idx in range(start, end):
                        grid[idx].unfilled_cols += 1

            elif repair_config.method == "seasonal-naive":
                assert season_period is not None
                for idx in range(start, end):
                    source_val: float | None = None
                    back_idx = idx - season_period
                    while back_idx >= 0:
                        if original_series[back_idx] is not None:
                            source_val = original_series[back_idx]
                            break
                        back_idx -= season_period
                    if source_val is not None:
                        repaired_series[idx] = source_val
                        grid[idx].filled_cols += 1
                        filled_by_col[col] += 1
                    else:
                        unfilled_by_col[col] += 1
                        grid[idx].unfilled_cols += 1

        for idx, val in enumerate(repaired_series):
            grid[idx].values[col] = val

    fieldnames = [audit_config.timestamp_col, *value_cols, *extra_cols]
    if repair_config.flag_col and repair_config.flag_col not in fieldnames:
        fieldnames.append(repair_config.flag_col)

    status_counts: Counter[str] = Counter()
    output_rows: list[dict[str, Any]] = []
    for row in grid:
        status = _classify_row_status(row, repair_config.method)
        status_counts[status] += 1
        out: dict[str, Any] = {
            audit_config.timestamp_col: format_timestamp(row.epoch_seconds, tz_aware=tz_aware)
        }
        for col in value_cols:
            out[col] = row.values[col]
        for col in extra_cols:
            out[col] = row.extra.get(col)
        if repair_config.flag_col:
            out[repair_config.flag_col] = status
        output_rows.append(out)

    summary = RepairSummary(
        method=repair_config.method,
        dedupe_strategy=repair_config.dedupe,
        cadence_seconds=audit_report.cadence.effective_seconds,
        season_period_buckets=season_period,
        max_gap_buckets=repair_config.max_gap_buckets,
        replace_outliers=repair_config.replace_outliers,
        input_rows=len(records),
        output_rows=len(output_rows),
        rows_deduplicated=deduped_count,
        buckets_inserted=buckets_inserted,
        filled_values_by_column=filled_by_col,
        unfilled_values_by_column=unfilled_by_col,
        outliers_replaced_by_column=outliers_replaced_by_col,
        status_counts=dict(sorted(status_counts.items())),
    )
    return RepairResult(
        rows=output_rows,
        fieldnames=fieldnames,
        audit=audit_report,
        summary=summary,
    )


def _classify_row_status(row: _WorkingRow, method: str) -> str:
    if row.inserted:
        if row.filled_cols > 0 and row.unfilled_cols == 0:
            return f"filled:{method}"
        if row.filled_cols > 0 and row.unfilled_cols > 0:
            return f"partial:{method}"
        return "unfilled"

    tags: list[str] = []
    if row.deduped:
        tags.append("deduped")
    if row.outlier_replaced:
        tags.append("outlier_replaced")
    if row.filled_cols > 0:
        tags.append(f"filled:{method}")
    elif row.unfilled_cols > 0:
        tags.append("unfilled")

    return "+".join(tags) if tags else "original"
