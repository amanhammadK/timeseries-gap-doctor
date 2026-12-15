"""Dominant sampling cadence inference and missing-bucket gap detection."""

from __future__ import annotations

import math
from collections import Counter

from .io import format_timestamp
from .models import CadenceInfo, GapInterval


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        raise ValueError("Cannot compute percentile of empty list")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * pct
    low = int(math.floor(pos))
    high = int(math.ceil(pos))
    if low == high:
        return sorted_vals[low]
    frac = pos - low
    return sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * frac


def _quantize_delta(delta: float) -> float:
    """Quantize deltas to suppress sub-millisecond floating-point noise."""
    if delta >= 1.0:
        return round(delta, 3)
    return round(delta, 6)


def infer_cadence(
    sorted_unique_epochs: list[float],
    *,
    configured_seconds: float | None = None,
    jitter_ratio: float = 0.05,
) -> CadenceInfo:
    """Infer dominant sampling cadence from sorted unique epoch timestamps."""
    deltas = [
        sorted_unique_epochs[i] - sorted_unique_epochs[i - 1]
        for i in range(1, len(sorted_unique_epochs))
        if sorted_unique_epochs[i] > sorted_unique_epochs[i - 1]
    ]

    if not deltas:
        effective = configured_seconds
        tol = max(1e-6, effective * jitter_ratio) if effective else 0.0
        return CadenceInfo(
            inferred_seconds=None,
            configured_seconds=configured_seconds,
            effective_seconds=effective,
            confidence=0.0,
            tolerance_seconds=tol,
            positive_deltas=0,
            matching_deltas=0,
            min_delta_seconds=None,
            median_delta_seconds=None,
            p95_delta_seconds=None,
            max_delta_seconds=None,
        )

    quantized = [_quantize_delta(d) for d in deltas]
    counts = Counter(quantized)
    max_freq = max(counts.values())
    # Deterministic tie-breaking: prefer the smallest interval among modal ties
    # because larger intervals are typically multi-step gaps.
    modal_candidates = sorted(val for val, freq in counts.items() if freq == max_freq)
    inferred = modal_candidates[0]

    # If every delta is unique (max_freq == 1), check median as a fallback estimate
    # so jittery series still get a sensible cadence.
    sorted_deltas = sorted(deltas)
    median_delta = _percentile(sorted_deltas, 0.5)
    if max_freq == 1 and len(deltas) >= 3:
        inferred = _quantize_delta(median_delta)

    effective = configured_seconds if configured_seconds is not None else inferred
    tol = max(1e-6, effective * jitter_ratio)
    matching = sum(1 for d in deltas if abs(d - effective) <= tol)
    confidence = round(matching / len(deltas), 4)

    return CadenceInfo(
        inferred_seconds=inferred,
        configured_seconds=configured_seconds,
        effective_seconds=effective,
        confidence=confidence,
        tolerance_seconds=round(tol, 6),
        positive_deltas=len(deltas),
        matching_deltas=matching,
        min_delta_seconds=round(sorted_deltas[0], 6),
        median_delta_seconds=round(median_delta, 6),
        p95_delta_seconds=round(_percentile(sorted_deltas, 0.95), 6),
        max_delta_seconds=round(sorted_deltas[-1], 6),
    )


def detect_gaps(
    sorted_unique_epochs: list[float],
    cadence: CadenceInfo,
    *,
    tz_aware: bool,
) -> list[GapInterval]:
    """Identify every missing bucket interval exceeding effective cadence + tolerance."""
    step = cadence.effective_seconds
    if step is None or step <= 0 or len(sorted_unique_epochs) < 2:
        return []

    tol = cadence.tolerance_seconds
    gaps: list[GapInterval] = []

    for i in range(1, len(sorted_unique_epochs)):
        prev_ep = sorted_unique_epochs[i - 1]
        curr_ep = sorted_unique_epochs[i]
        delta = curr_ep - prev_ep
        if delta <= step + tol:
            continue

        # Number of missing cadence buckets strictly between prev_ep and curr_ep.
        exact_steps = delta / step
        rounded_steps = int(round(exact_steps))
        if rounded_steps < 2:
            # Delta exceeded step + tol, e.g. 1.4x step -> irregular delay with at least 1 gap slot
            # only if >= 1.5x step, otherwise skip jittery non-missing delay unless clearly missing.
            if exact_steps < 1.5:
                continue
            missing = 1
        else:
            missing = rounded_steps - 1

        first_missing_ep = prev_ep + step
        last_missing_ep = prev_ep + missing * step
        gaps.append(
            GapInterval(
                start_timestamp=format_timestamp(prev_ep, tz_aware=tz_aware),
                end_timestamp=format_timestamp(curr_ep, tz_aware=tz_aware),
                first_missing_timestamp=format_timestamp(first_missing_ep, tz_aware=tz_aware),
                last_missing_timestamp=format_timestamp(last_missing_ep, tz_aware=tz_aware),
                duration_seconds=round(delta, 6),
                missing_buckets=missing,
            )
        )

    return gaps
