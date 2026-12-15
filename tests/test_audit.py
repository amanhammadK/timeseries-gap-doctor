"""Tests for time-series parsing, cadence inference, and anomaly detection."""

from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from ts_gap_doctor import AuditConfig, audit_series, parse_duration_seconds, parse_timestamp


def _make_csv(
    rows: list[tuple[str, ...]], header: tuple[str, ...] = ("timestamp", "temp", "humidity")
) -> io.StringIO:
    lines = [",".join(header)]
    for row in rows:
        lines.append(",".join(row))
    return io.StringIO("\n".join(lines) + "\n")


def test_clean_series_scores_100() -> None:
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    rows = [
        (
            (start + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z"),
            f"{20.0 + 0.1 * i:.1f}",
            "55",
        )
        for i in range(20)
    ]
    report = audit_series(_make_csv(rows), input_format="csv")
    assert report.total_rows == 20
    assert report.valid_rows == 20
    assert report.unique_timestamps == 20
    assert report.timezone_mode == "aware"
    assert report.cadence.inferred_seconds == 300.0
    assert report.cadence.confidence == 1.0
    assert report.issue_count == 0
    assert report.health_score == 100.0
    assert report.gaps == []
    assert report.hampel_outliers == []
    assert report.step_changes == []


def test_detects_non_monotonic_and_duplicates_with_conflicts() -> None:
    rows = [
        ("2026-01-01T00:00:00Z", "10.0", "50"),
        ("2026-01-01T00:10:00Z", "11.0", "50"),
        ("2026-01-01T00:05:00Z", "10.5", "50"),  # out of order
        ("2026-01-01T00:10:00Z", "11.5", "50"),  # duplicate with conflicting temp
        ("2026-01-01T00:15:00Z", "12.0", "51"),
        ("2026-01-01T00:15:00Z", "12.0", "51"),  # duplicate with identical values
    ]
    report = audit_series(_make_csv(rows), input_format="csv")

    assert len(report.non_monotonic_events) == 1
    assert report.non_monotonic_events[0].row_index == 3
    assert report.non_monotonic_events[0].delta_seconds == -300.0

    assert len(report.duplicate_groups) == 2
    by_ts = {g.timestamp: g for g in report.duplicate_groups}
    assert by_ts["2026-01-01T00:10:00Z"].has_conflicting_values is True
    assert by_ts["2026-01-01T00:10:00Z"].conflicting_columns == ["temp"]
    assert by_ts["2026-01-01T00:15:00Z"].has_conflicting_values is False
    assert report.cadence.inferred_seconds == 300.0
    assert report.gaps == []


def test_detects_exact_gap_intervals_and_bucket_counts() -> None:
    # 1-hour cadence with a 2-bucket gap (02:00, 03:00) and a 1-bucket gap (06:00).
    timestamps = [
        "2026-03-01T00:00:00Z",
        "2026-03-01T01:00:00Z",
        "2026-03-01T04:00:00Z",
        "2026-03-01T05:00:00Z",
        "2026-03-01T07:00:00Z",
        "2026-03-01T08:00:00Z",
    ]
    rows = [(ts, "15.0", "60") for ts in timestamps]
    report = audit_series(_make_csv(rows), input_format="csv")

    assert report.cadence.inferred_seconds == 3600.0
    assert len(report.gaps) == 2
    assert report.gaps[0].missing_buckets == 2
    assert report.gaps[0].first_missing_timestamp == "2026-03-01T02:00:00Z"
    assert report.gaps[0].last_missing_timestamp == "2026-03-01T03:00:00Z"
    assert report.gaps[1].missing_buckets == 1
    assert report.gaps[1].first_missing_timestamp == "2026-03-01T06:00:00Z"
    assert report.total_missing_buckets == 3


def test_detects_tz_offset_dst_spring_forward_and_fall_back() -> None:
    rows = [
        ("2026-03-08T01:00:00-05:00", "5.0", "70"),
        ("2026-03-08T01:30:00-05:00", "5.1", "70"),
        ("2026-03-08T03:00:00-04:00", "5.2", "70"),  # spring forward (+3600s offset shift)
        ("2026-03-08T03:30:00-04:00", "5.3", "70"),
        ("2026-11-01T01:30:00-04:00", "8.0", "72"),
        ("2026-11-01T01:00:00-05:00", "7.9", "72"),  # fall back (-3600s offset shift)
    ]
    report = audit_series(_make_csv(rows), input_format="csv")

    assert len(report.dst_transitions) == 2
    assert report.dst_transitions[0].kind == "offset_spring_forward"
    assert report.dst_transitions[0].detection_mode == "tz_offset"
    assert report.dst_transitions[0].offset_change_seconds == 3600.0
    assert report.dst_transitions[0].utc_delta_seconds == 1800.0
    assert report.dst_transitions[1].kind == "offset_fall_back"
    assert report.dst_transitions[1].offset_change_seconds == -3600.0


def test_detects_naive_dst_spring_forward_and_fall_back() -> None:
    # 15-minute naive timestamps skipping 02:00..02:45 on spring-forward
    # and repeating 01:00 on fall-back.
    spring_rows = [
        ("2026-03-08T01:30:00", "10.0", "50"),
        ("2026-03-08T01:45:00", "10.1", "50"),
        ("2026-03-08T03:00:00", "10.2", "50"),
        ("2026-03-08T03:15:00", "10.3", "50"),
        ("2026-03-08T03:30:00", "10.4", "50"),
    ]
    spring_report = audit_series(_make_csv(spring_rows), input_format="csv")
    assert any(d.kind == "naive_spring_forward" for d in spring_report.dst_transitions)

    fall_rows = [
        ("2026-11-01T01:15:00", "12.0", "60"),
        ("2026-11-01T01:30:00", "12.1", "60"),
        ("2026-11-01T01:45:00", "12.2", "60"),
        ("2026-11-01T01:00:00", "12.3", "60"),  # repeated hour in naive local clock
        ("2026-11-01T01:15:00", "12.4", "60"),
    ]
    fall_report = audit_series(_make_csv(fall_rows), input_format="csv")
    assert any(d.kind == "naive_fall_back" for d in fall_report.dst_transitions)


def test_hampel_detects_spike_without_false_step_change() -> None:
    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    vals = [20.1, 20.0, 19.9, 20.2, 20.0, 20.1, 95.0, 20.0, 19.8, 20.1, 20.2, 19.9, 20.0, 20.1]
    rows = [
        ((start + timedelta(minutes=10 * i)).isoformat().replace("+00:00", "Z"), str(v))
        for i, v in enumerate(vals)
    ]
    report = audit_series(_make_csv(rows, header=("timestamp", "temp")), input_format="csv")

    assert len(report.hampel_outliers) == 1
    out = report.hampel_outliers[0]
    assert out.column == "temp"
    assert out.observed == 95.0
    assert out.sorted_index == 6
    assert abs(out.suggested_value - 20.0) <= 0.2
    # Isolated 1-point spike must NOT be misclassified as a persistent step change.
    assert report.step_changes == []


def test_hampel_detects_spike_on_flat_constant_baseline() -> None:
    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    vals = [10.0, 10.0, 10.0, 10.0, 42.0, 10.0, 10.0, 10.0, 10.0]
    rows = [
        ((start + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z"), str(v))
        for i, v in enumerate(vals)
    ]
    report = audit_series(_make_csv(rows, header=("timestamp", "pressure")), input_format="csv")
    assert len(report.hampel_outliers) == 1
    assert report.hampel_outliers[0].observed == 42.0
    assert report.hampel_outliers[0].suggested_value == 10.0


def test_detects_sustained_step_change_once_at_onset() -> None:
    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    vals = [10.0, 10.1, 9.9, 10.2, 10.0, 9.8, 10.1, 10.0] + [
        25.0,
        25.2,
        24.9,
        25.1,
        25.0,
        24.8,
        25.2,
        25.1,
    ]
    rows = [
        ((start + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z"), str(v))
        for i, v in enumerate(vals)
    ]
    report = audit_series(_make_csv(rows, header=("timestamp", "load")), input_format="csv")

    assert len(report.step_changes) == 1
    step = report.step_changes[0]
    assert step.column == "load"
    assert step.sorted_index == 8
    assert step.left_median == pytest.approx(10.0, abs=0.2)
    assert step.right_median == pytest.approx(25.0, abs=0.2)
    assert step.delta == pytest.approx(15.0, abs=0.3)


def test_jsonl_with_epoch_ms_and_malformed_rows() -> None:
    base_ms = 1767225600000  # 2026-01-01T00:00:00Z
    lines = [
        json.dumps({"ts": base_ms, "val": 1.0, "sensor": "s1"}),
        "{malformed json",
        json.dumps({"ts": base_ms + 60_000, "val": "bad_num", "sensor": "s1"}),
        json.dumps({"ts": "not-a-timestamp", "val": 2.0, "sensor": "s1"}),
        json.dumps({"ts": base_ms + 120_000, "val": 3.0, "sensor": "s1"}),
    ]
    stream = io.StringIO("\n".join(lines) + "\n")
    report = audit_series(
        stream,
        input_format="jsonl",
        config=AuditConfig(timestamp_col="ts", value_cols=["val"]),
    )

    assert report.input_format == "jsonl"
    assert report.valid_rows == 3
    assert report.cadence.inferred_seconds == 60.0
    issue_kinds = {i.kind for i in report.parse_issues}
    assert issue_kinds == {"invalid_json", "invalid_numeric", "invalid_timestamp"}
    assert report.missing_values_by_column == {"val": 1}


def test_mixed_timezones_and_empty_or_single_row_series() -> None:
    mixed_rows = [
        ("2026-01-01T00:00:00Z", "1.0"),
        ("2026-01-01T00:05:00", "2.0"),
    ]
    mixed_report = audit_series(
        _make_csv(mixed_rows, header=("timestamp", "v")), input_format="csv"
    )
    assert mixed_report.timezone_mode == "mixed"
    assert any(i.kind == "mixed_timezones" for i in mixed_report.parse_issues)

    empty_report = audit_series(io.StringIO("timestamp,v\n"), input_format="csv")
    assert empty_report.total_rows == 0
    assert empty_report.timezone_mode == "empty"
    assert empty_report.health_score == 0.0

    single_report = audit_series(
        io.StringIO("timestamp,v\n2026-01-01T00:00:00Z,42\n"), input_format="csv"
    )
    assert single_report.valid_rows == 1
    assert single_report.cadence.inferred_seconds is None


def test_parse_duration_and_custom_timestamp_format() -> None:
    assert parse_duration_seconds("500ms") == 0.5
    assert parse_duration_seconds("5m") == 300.0
    assert parse_duration_seconds("2h") == 7200.0
    assert parse_duration_seconds("1d") == 86400.0
    with pytest.raises(ValueError):
        parse_duration_seconds("0s")
    with pytest.raises(ValueError):
        parse_duration_seconds("abc")

    dt, epoch, offset = parse_timestamp("15-03-2026 08:30", ts_format="%d-%m-%Y %H:%M")
    assert dt.year == 2026 and dt.month == 3 and dt.day == 15
    assert offset is None
    assert epoch > 0
