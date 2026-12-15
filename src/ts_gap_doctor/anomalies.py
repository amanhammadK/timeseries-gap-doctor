"""Detectors for ordering, duplicates, DST transitions, Hampel outliers, and step changes."""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import median

from .io import format_timestamp
from .models import (
    CadenceInfo,
    DstTransition,
    DuplicateGroup,
    HampelOutlier,
    NonMonotonicEvent,
    Record,
    StepChange,
)

MAD_SCALE = 1.4826


def detect_non_monotonic(records: list[Record]) -> list[NonMonotonicEvent]:
    """Detect timestamps that move backwards relative to the preceding row."""
    events: list[NonMonotonicEvent] = []
    for i in range(1, len(records)):
        prev = records[i - 1]
        curr = records[i]
        if curr.epoch_seconds < prev.epoch_seconds:
            events.append(
                NonMonotonicEvent(
                    row_index=curr.row_index,
                    previous_timestamp=prev.raw_timestamp,
                    current_timestamp=curr.raw_timestamp,
                    delta_seconds=round(curr.epoch_seconds - prev.epoch_seconds, 6),
                )
            )
    return events


def detect_duplicates(
    records: list[Record],
    value_cols: list[str],
    *,
    tz_aware: bool,
) -> list[DuplicateGroup]:
    """Group duplicate timestamps and identify conflicting values across duplicates."""
    grouped: dict[float, list[Record]] = defaultdict(list)
    for rec in records:
        key = round(rec.epoch_seconds, 6)
        grouped[key].append(rec)

    duplicates: list[DuplicateGroup] = []
    for epoch_key in sorted(grouped.keys()):
        group = grouped[epoch_key]
        if len(group) < 2:
            continue

        conflicting_cols: list[str] = []
        for col in value_cols:
            seen_vals = {
                None if rec.values.get(col) is None else round(rec.values[col], 9)  # type: ignore[arg-type]
                for rec in group
            }
            if len(seen_vals) > 1:
                conflicting_cols.append(col)

        duplicates.append(
            DuplicateGroup(
                timestamp=format_timestamp(epoch_key, tz_aware=tz_aware),
                epoch_seconds=epoch_key,
                row_indices=[rec.row_index for rec in group],
                count=len(group),
                has_conflicting_values=bool(conflicting_cols),
                conflicting_columns=conflicting_cols,
            )
        )
    return duplicates


def detect_dst_transitions(
    records: list[Record],
    cadence: CadenceInfo,
) -> list[DstTransition]:
    """Detect daylight-saving jumps via explicit tz offset changes or naive +/-1h heuristics."""
    if len(records) < 2:
        return []

    transitions: list[DstTransition] = []
    step = cadence.effective_seconds
    tol = cadence.tolerance_seconds

    for i in range(1, len(records)):
        prev = records[i - 1]
        curr = records[i]
        utc_delta = curr.epoch_seconds - prev.epoch_seconds

        # Case 1: Explicit timezone offsets changed between consecutive rows.
        if prev.tz_offset_seconds is not None and curr.tz_offset_seconds is not None:
            offset_diff = curr.tz_offset_seconds - prev.tz_offset_seconds
            if abs(offset_diff) >= 900:  # >= 15 minutes offset shift (covers 30m/45m/60m DST)
                wall_delta = utc_delta + offset_diff
                kind = "offset_spring_forward" if offset_diff > 0 else "offset_fall_back"
                transitions.append(
                    DstTransition(
                        row_index=curr.row_index,
                        timestamp=curr.raw_timestamp,
                        previous_timestamp=prev.raw_timestamp,
                        kind=kind,
                        detection_mode="tz_offset",
                        previous_offset_seconds=prev.tz_offset_seconds,
                        current_offset_seconds=curr.tz_offset_seconds,
                        offset_change_seconds=offset_diff,
                        utc_delta_seconds=round(utc_delta, 6),
                        wall_delta_seconds=round(wall_delta, 6),
                    )
                )
            continue

        # Case 2: Naive wall-clock timestamps showing classic +/- 3600s DST jump.
        if (
            prev.tz_offset_seconds is None
            and curr.tz_offset_seconds is None
            and step is not None
            and step <= 3600.0
            and (3600.0 % step <= 1e-6 or step % 60.0 == 0)
        ):
            # Spring forward: expected delta is `step`, observed is `step + 3600`
            # right around an hour boundary (minute == 0 or aligned with cadence).
            if abs(utc_delta - (step + 3600.0)) <= max(tol, 1.0) and curr.timestamp.minute == 0:
                transitions.append(
                    DstTransition(
                        row_index=curr.row_index,
                        timestamp=curr.raw_timestamp,
                        previous_timestamp=prev.raw_timestamp,
                        kind="naive_spring_forward",
                        detection_mode="naive_heuristic",
                        previous_offset_seconds=None,
                        current_offset_seconds=None,
                        offset_change_seconds=3600.0,
                        utc_delta_seconds=round(utc_delta, 6),
                        wall_delta_seconds=round(utc_delta, 6),
                    )
                )
            # Fall back: wall clock repeats an hour, so consecutive tick jumps back ~3600 - step
            # (e.g., 01:55 -> 01:00 has delta -3300s; hourly 01:00 -> 01:00 has delta 0s).
            elif abs(utc_delta - (step - 3600.0)) <= max(tol, 1.0) and (
                step < 3600.0 or (step == 3600.0 and curr.timestamp.minute == 0)
            ):
                transitions.append(
                    DstTransition(
                        row_index=curr.row_index,
                        timestamp=curr.raw_timestamp,
                        previous_timestamp=prev.raw_timestamp,
                        kind="naive_fall_back",
                        detection_mode="naive_heuristic",
                        previous_offset_seconds=None,
                        current_offset_seconds=None,
                        offset_change_seconds=-3600.0,
                        utc_delta_seconds=round(utc_delta, 6),
                        wall_delta_seconds=round(utc_delta, 6),
                    )
                )

    return transitions


def _mad(values: list[float], center: float | None = None) -> float:
    if not values:
        return 0.0
    med = median(values) if center is None else center
    return float(median([abs(v - med) for v in values]))


def detect_hampel_outliers(
    sorted_epochs: list[float],
    column_values: dict[str, list[float | None]],
    *,
    tz_aware: bool,
    window_half_width: int = 3,
    n_sigma: float = 3.0,
) -> list[HampelOutlier]:
    """Run a rolling Hampel median/MAD filter across every numeric column."""
    if window_half_width < 1:
        raise ValueError("hampel_window must be >= 1")
    if n_sigma <= 0:
        raise ValueError("hampel_sigma must be > 0")

    outliers: list[HampelOutlier] = []
    n = len(sorted_epochs)
    if n < 3:
        return outliers

    for col, series in column_values.items():
        valid_all = [v for v in series if v is not None]
        if len(valid_all) < 3:
            continue
        global_mad = _mad(valid_all)

        for i in range(n):
            val = series[i]
            if val is None:
                continue
            lo = max(0, i - window_half_width)
            hi = min(n, i + window_half_width + 1)
            window_vals = [series[j] for j in range(lo, hi) if series[j] is not None]
            if len(window_vals) < 3:
                continue

            local_med = float(median(window_vals))
            local_mad = _mad(window_vals, center=local_med)
            abs_dev = abs(val - local_med)

            sigma = MAD_SCALE * local_mad
            if sigma > 1e-12:
                factor = abs_dev / sigma
                is_outlier = factor > n_sigma
            else:
                # Local plateau (MAD == 0): only flag points that diverge from the
                # plateau beyond global robust scale (or non-zero jump on a constant series).
                if abs_dev <= 1e-12:
                    continue
                neighbors_at_med = sum(
                    1
                    for j in range(lo, hi)
                    if j != i and series[j] is not None and abs(series[j] - local_med) <= 1e-12  # type: ignore[operator]
                )
                if neighbors_at_med < 2:
                    continue
                if global_mad > 1e-12:
                    factor = abs_dev / (MAD_SCALE * global_mad)
                    is_outlier = factor > n_sigma
                else:
                    factor = float("inf")
                    is_outlier = True

            if is_outlier:
                capped_factor = 999.0 if math.isinf(factor) else round(factor, 4)
                outliers.append(
                    HampelOutlier(
                        column=col,
                        timestamp=format_timestamp(sorted_epochs[i], tz_aware=tz_aware),
                        sorted_index=i,
                        observed=round(val, 6),
                        local_median=round(local_med, 6),
                        local_mad=round(local_mad, 6),
                        sigma_factor=capped_factor,
                        suggested_value=round(local_med, 6),
                    )
                )

    return outliers


def detect_step_changes(
    sorted_epochs: list[float],
    column_values: dict[str, list[float | None]],
    *,
    tz_aware: bool,
    window: int = 5,
    sigma_threshold: float = 4.0,
) -> list[StepChange]:
    """Detect sustained level shifts using a persistent two-window median comparison."""
    if window < 2:
        raise ValueError("step_window must be >= 2")
    if sigma_threshold <= 0:
        raise ValueError("step_sigma must be > 0")

    changes: list[StepChange] = []
    n = len(sorted_epochs)
    min_side = max(2, (window + 1) // 2)
    if n < 2 * window:
        return changes

    for col, series in column_values.items():
        valid_all = [v for v in series if v is not None]
        if len(valid_all) < 2 * window:
            continue
        global_mad = _mad(valid_all)
        candidates: list[tuple[int, float, float, float, float]] = []

        for i in range(window, n - window + 1):
            left = [series[j] for j in range(i - window, i) if series[j] is not None]
            right = [series[j] for j in range(i, i + window) if series[j] is not None]
            if len(left) < min_side or len(right) < min_side:
                continue

            left_med = float(median(left))
            right_med = float(median(right))
            delta = right_med - left_med
            if abs(delta) <= 1e-12:
                continue

            # Persistence check: majority of each window must stay on its own side of the midpoint.
            midpoint = 0.5 * (left_med + right_med)
            if delta > 0:
                left_persist = sum(1 for v in left if v < midpoint) / len(left)
                right_persist = sum(1 for v in right if v > midpoint) / len(right)
            else:
                left_persist = sum(1 for v in left if v > midpoint) / len(left)
                right_persist = sum(1 for v in right if v < midpoint) / len(right)
            if left_persist < 0.7 or right_persist < 0.7:
                continue

            # Ensure the boundary point itself moved to the new level so onset index is accurate.
            curr_val = series[i]
            if curr_val is None:
                continue
            if delta > 0 and curr_val <= midpoint:
                continue
            if delta < 0 and curr_val >= midpoint:
                continue

            left_mad = _mad(left, center=left_med)
            right_mad = _mad(right, center=right_med)
            pooled_scale = MAD_SCALE * max(left_mad, right_mad)

            if pooled_scale > 1e-12:
                robust_z = abs(delta) / pooled_scale
            elif global_mad > 1e-12:
                # Clean noiseless plateau shift inside a series with nonzero global dispersion.
                robust_z = abs(delta) / (MAD_SCALE * global_mad)
                # If both halves are internally constant (left_mad == right_mad == 0),
                # a clean step from one plateau to another has very high signal-to-noise.
                if left_mad <= 1e-12 and right_mad <= 1e-12:
                    robust_z = max(robust_z, sigma_threshold + 1.0)
            else:
                robust_z = 999.0

            if robust_z >= sigma_threshold:
                candidates.append((i, left_med, right_med, delta, min(robust_z, 999.0)))

        # Non-maximum suppression within `window` points so each transition reports once
        # at the sharpest onset.
        suppressed: list[tuple[int, float, float, float, float]] = []
        for cand in candidates:
            if not suppressed or cand[0] - suppressed[-1][0] >= window:
                suppressed.append(cand)
            else:
                # Prefer larger |delta|, then higher robust_z, then earlier onset.
                prev = suppressed[-1]
                if (abs(cand[3]), cand[4]) > (abs(prev[3]), prev[4]):
                    suppressed[-1] = cand

        for idx, left_med, right_med, delta, robust_z in suppressed:
            changes.append(
                StepChange(
                    column=col,
                    timestamp=format_timestamp(sorted_epochs[idx], tz_aware=tz_aware),
                    sorted_index=idx,
                    left_median=round(left_med, 6),
                    right_median=round(right_med, 6),
                    delta=round(delta, 6),
                    robust_z=round(robust_z, 4),
                )
            )

    return changes
