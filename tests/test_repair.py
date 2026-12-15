"""Tests for deterministic deduplication, outlier replacement, and gap-filling methods."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import pytest

from ts_gap_doctor import AuditConfig, RepairConfig, repair_series


def _make_csv(
    rows: list[tuple[str, ...]], header: tuple[str, ...] = ("timestamp", "temp")
) -> io.StringIO:
    return io.StringIO("\n".join([",".join(header), *(",".join(r) for r in rows)]) + "\n")


def test_repair_linear_dedupe_mean_and_gap_interpolation() -> None:
    rows = [
        ("2026-01-01T00:00:00Z", "10.0"),
        ("2026-01-01T00:05:00Z", "15.0"),
        ("2026-01-01T00:05:00Z", "25.0"),  # duplicate -> mean = 20.0
        # 00:10 and 00:15 missing (linear -> 30.0, 40.0)
        ("2026-01-01T00:20:00Z", "50.0"),
        ("2026-01-01T00:25:00Z", "60.0"),
    ]
    res = repair_series(
        _make_csv(rows),
        input_format="csv",
        repair_config=RepairConfig(method="linear", dedupe="mean"),
    )

    assert res.summary.rows_deduplicated == 1
    assert res.summary.buckets_inserted == 2
    assert res.summary.filled_values_by_column == {"temp": 2}
    assert res.summary.unfilled_values_by_column == {"temp": 0}
    assert len(res.rows) == 6

    vals = [row["temp"] for row in res.rows]
    assert vals == [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]
    statuses = [row["_ts_gap_doctor_status"] for row in res.rows]
    assert statuses == [
        "original",
        "deduped",
        "filled:linear",
        "filled:linear",
        "original",
        "original",
    ]


def test_repair_ffill_respects_max_gap_limit() -> None:
    rows = [
        ("2026-01-01T00:00:00Z", "100.0"),
        # 1 missing bucket (01:00) -> should be filled
        ("2026-01-01T02:00:00Z", "120.0"),
        ("2026-01-01T03:00:00Z", "130.0"),
        # 3 missing buckets (04:00, 05:00, 06:00) -> exceeds max_gap=2, stays null
        ("2026-01-01T07:00:00Z", "170.0"),
        ("2026-01-01T08:00:00Z", "180.0"),
    ]
    res = repair_series(
        _make_csv(rows),
        input_format="csv",
        repair_config=RepairConfig(method="ffill", max_gap_buckets=2),
    )

    assert res.summary.buckets_inserted == 4
    assert res.summary.filled_values_by_column == {"temp": 1}
    assert res.summary.unfilled_values_by_column == {"temp": 3}

    by_ts = {row["timestamp"]: row for row in res.rows}
    assert by_ts["2026-01-01T01:00:00Z"]["temp"] == 100.0
    assert by_ts["2026-01-01T01:00:00Z"]["_ts_gap_doctor_status"] == "filled:ffill"
    assert by_ts["2026-01-01T04:00:00Z"]["temp"] is None
    assert by_ts["2026-01-01T04:00:00Z"]["_ts_gap_doctor_status"] == "unfilled"


def test_repair_seasonal_naive_copies_prior_cycle() -> None:
    # 4-bucket seasonal cycle: [10, 20, 30, 40] repeated 3 times, with cycle 2 index 1 missing
    # and cycle 3 index 1 missing (verifies multi-cycle lookback too).
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    pattern = [10.0, 20.0, 30.0, 40.0]
    rows: list[tuple[str, str]] = []
    for i in range(12):
        if i in (5, 9):  # both are phase 1 in cycles 2 and 3
            continue
        ts = (start + timedelta(hours=i)).isoformat().replace("+00:00", "Z")
        rows.append((ts, str(pattern[i % 4])))

    res = repair_series(
        _make_csv(rows),
        input_format="csv",
        repair_config=RepairConfig(method="seasonal-naive", season_period_buckets=4),
    )

    assert res.summary.buckets_inserted == 2
    assert res.summary.filled_values_by_column == {"temp": 2}
    assert [row["temp"] for row in res.rows] == pattern * 3
    assert res.rows[5]["_ts_gap_doctor_status"] == "filled:seasonal-naive"
    assert res.rows[9]["_ts_gap_doctor_status"] == "filled:seasonal-naive"


def test_repair_seasonal_naive_raises_without_inferable_period() -> None:
    rows = [
        ("2026-01-01T00:00:00Z", "1.0"),
        ("2026-01-01T00:05:00Z", "2.0"),
        ("2026-01-01T00:15:00Z", "4.0"),
    ]
    with pytest.raises(ValueError, match="season-period"):
        repair_series(
            _make_csv(rows),
            input_format="csv",
            repair_config=RepairConfig(method="seasonal-naive"),
        )


def test_repair_replaces_hampel_outliers_before_linear_interpolation() -> None:
    # Outlier right before a gap must be cleaned first so linear fill interpolates cleanly.
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    raw_points = [
        (0, 20.0),
        (1, 20.0),
        (2, 20.0),
        (3, 500.0),  # Hampel outlier
        # index 4 missing
        (5, 20.0),
        (6, 20.0),
        (7, 20.0),
    ]
    rows = [
        ((start + timedelta(minutes=5 * idx)).isoformat().replace("+00:00", "Z"), str(val))
        for idx, val in raw_points
    ]

    res = repair_series(
        _make_csv(rows),
        input_format="csv",
        audit_config=AuditConfig(hampel_window=3, hampel_sigma=3.0),
        repair_config=RepairConfig(method="linear", replace_outliers=True),
    )

    assert res.summary.outliers_replaced_by_column == {"temp": 1}
    assert res.summary.buckets_inserted == 1
    assert [row["temp"] for row in res.rows] == [20.0] * 8
    assert res.rows[3]["_ts_gap_doctor_status"] == "outlier_replaced"
    assert res.rows[4]["_ts_gap_doctor_status"] == "filled:linear"


def test_dedupe_strategies_first_last_median_and_no_flag_col() -> None:
    rows = [
        ("2026-01-01T00:00:00Z", "10.0", "east"),
        ("2026-01-01T00:00:00Z", "50.0", "west"),
        ("2026-01-01T00:00:00Z", "20.0", "north"),
        ("2026-01-01T00:05:00Z", "25.0", "east"),
    ]
    for strat, expected in [("first", 10.0), ("last", 20.0), ("median", 20.0)]:
        res = repair_series(
            _make_csv(rows, header=("timestamp", "temp", "zone")),
            input_format="csv",
            repair_config=RepairConfig(method="linear", dedupe=strat, flag_col=None),
        )
        assert res.rows[0]["temp"] == expected
        assert "_ts_gap_doctor_status" not in res.fieldnames
        assert "zone" in res.fieldnames
