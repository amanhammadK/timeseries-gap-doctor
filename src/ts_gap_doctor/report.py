"""Human-readable plain-text and structured JSON report formatters."""

from __future__ import annotations

import json

from .models import AuditReport, RepairSummary


def format_duration(seconds: float | None) -> str:
    """Format seconds into a concise human-readable duration."""
    if seconds is None:
        return "n/a"
    abs_s = abs(seconds)
    sign = "-" if seconds < 0 else ""
    if abs_s < 1.0:
        return f"{sign}{abs_s * 1000:.1f}ms"
    if abs_s < 60.0:
        return f"{sign}{abs_s:g}s"
    if abs_s % 86400 == 0:
        return f"{sign}{int(abs_s // 86400)}d"
    if abs_s % 3600 == 0:
        return f"{sign}{int(abs_s // 3600)}h"
    if abs_s % 60 == 0:
        return f"{sign}{int(abs_s // 60)}m"
    return f"{sign}{abs_s:.2f}s"


def render_audit_json(report: AuditReport, *, indent: int = 2) -> str:
    """Serialize AuditReport to canonical indented JSON."""
    return json.dumps(report.to_dict(), indent=indent, ensure_ascii=False)


def render_audit_text(report: AuditReport, *, max_items: int = 10) -> str:
    """Format AuditReport as a crisp terminal-friendly summary."""
    val_cols = ", ".join(report.value_columns) if report.value_columns else "(none)"
    lines: list[str] = [
        f"ts-gap-doctor audit: {report.source}",
        "-" * 64,
        f"Format           : {report.input_format} (tz mode: {report.timezone_mode})",
        (
            f"Rows             : {report.total_rows} total, {report.valid_rows} valid, "
            f"{report.unique_timestamps} unique timestamps"
        ),
        f"Range            : {report.start_timestamp or 'n/a'} .. {report.end_timestamp or 'n/a'}",
        f"Value columns    : {val_cols}",
        (
            f"Cadence          : {format_duration(report.cadence.effective_seconds)} "
            f"(inferred={format_duration(report.cadence.inferred_seconds)}, "
            f"confidence={report.cadence.confidence * 100:.1f}%)"
        ),
        f"Health score     : {report.health_score:.2f} / 100 (issues: {report.issue_count})",
        "",
        "Findings",
        "-" * 64,
        f"  Parse issues      : {len(report.parse_issues)}",
        f"  Non-monotonic     : {len(report.non_monotonic_events)}",
        f"  Duplicate groups  : {len(report.duplicate_groups)}",
        f"  DST transitions   : {len(report.dst_transitions)}",
        (
            f"  Gap intervals     : {len(report.gaps)} "
            f"({report.total_missing_buckets} missing buckets)"
        ),
        f"  Step changes      : {len(report.step_changes)}",
        f"  Hampel outliers   : {len(report.hampel_outliers)}",
    ]

    if report.missing_values_by_column:
        null_summary = ", ".join(
            f"{col}={cnt}" for col, cnt in report.missing_values_by_column.items()
        )
        lines.append(f"  Null values       : {null_summary}")

    if report.gaps:
        lines.append("")
        lines.append("Missing Buckets (Gap Intervals)")
        for gap in report.gaps[:max_items]:
            lines.append(
                f"  - {gap.start_timestamp} -> {gap.end_timestamp} "
                f"({gap.missing_buckets} missing, {format_duration(gap.duration_seconds)})"
            )
        if len(report.gaps) > max_items:
            lines.append(f"  ... and {len(report.gaps) - max_items} more gap interval(s)")

    if report.dst_transitions:
        lines.append("")
        lines.append("DST Transitions")
        for dst in report.dst_transitions[:max_items]:
            offset_str = format_duration(dst.offset_change_seconds)
            lines.append(
                f"  - row {dst.row_index}: {dst.previous_timestamp} -> {dst.timestamp} "
                f"[{dst.kind}, {dst.detection_mode}, offset_delta={offset_str}]"
            )

    if report.non_monotonic_events:
        lines.append("")
        lines.append("Non-Monotonic Timestamps")
        for ev in report.non_monotonic_events[:max_items]:
            lines.append(
                f"  - row {ev.row_index}: {ev.previous_timestamp} -> {ev.current_timestamp} "
                f"(delta={format_duration(ev.delta_seconds)})"
            )

    if report.duplicate_groups:
        lines.append("")
        lines.append("Duplicate Timestamps")
        for dup in report.duplicate_groups[:max_items]:
            conflict = (
                f"CONFLICT on {', '.join(dup.conflicting_columns)}"
                if dup.has_conflicting_values
                else "identical values"
            )
            lines.append(f"  - {dup.timestamp}: {dup.count} rows {dup.row_indices} ({conflict})")

    if report.step_changes:
        lines.append("")
        lines.append("Step Changes")
        for sc in report.step_changes[:max_items]:
            lines.append(
                f"  - {sc.timestamp} [{sc.column}]: {sc.left_median:g} -> {sc.right_median:g} "
                f"(delta={sc.delta:+g}, z={sc.robust_z:g})"
            )

    if report.hampel_outliers:
        lines.append("")
        lines.append("Hampel Outliers")
        for out in report.hampel_outliers[:max_items]:
            lines.append(
                f"  - {out.timestamp} [{out.column}]: observed={out.observed:g}, "
                f"median={out.local_median:g}, sigma={out.sigma_factor:g} "
                f"(suggested={out.suggested_value:g})"
            )

    if report.parse_issues:
        lines.append("")
        lines.append("Parse Issues")
        for issue in report.parse_issues[:max_items]:
            lines.append(f"  - row {issue.row_index} [{issue.kind}]: {issue.message}")

    return "\n".join(lines)


def render_inspect_text(report: AuditReport) -> str:
    """Format quick cadence & schema inspection summary."""
    c = report.cadence
    val_cols = ", ".join(report.value_columns) if report.value_columns else "(none)"
    cadence_str = format_duration(c.inferred_seconds)
    lines = [
        f"ts-gap-doctor inspect: {report.source}",
        "-" * 64,
        f"Format           : {report.input_format} (tz mode: {report.timezone_mode})",
        f"Timestamp column : {report.timestamp_column}",
        f"Value columns    : {val_cols}",
        (
            f"Rows             : {report.total_rows} total, {report.valid_rows} valid, "
            f"{report.unique_timestamps} unique"
        ),
        f"Time span        : {report.start_timestamp or 'n/a'} .. {report.end_timestamp or 'n/a'}",
        f"Inferred cadence : {cadence_str} (confidence={c.confidence * 100:.1f}%)",
        (
            f"Delta stats      : min={format_duration(c.min_delta_seconds)}, "
            f"median={format_duration(c.median_delta_seconds)}, "
            f"p95={format_duration(c.p95_delta_seconds)}, "
            f"max={format_duration(c.max_delta_seconds)}"
        ),
    ]
    return "\n".join(lines)


def render_repair_text(summary: RepairSummary, output_target: str) -> str:
    """Format concise terminal summary for a completed repair."""
    filled_total = sum(summary.filled_values_by_column.values())
    unfilled_total = sum(summary.unfilled_values_by_column.values())
    replaced_total = sum(summary.outliers_replaced_by_column.values())
    lines = [
        f"ts-gap-doctor repair -> {output_target}",
        "-" * 64,
        f"Method           : {summary.method} (dedupe={summary.dedupe_strategy})",
        f"Cadence          : {format_duration(summary.cadence_seconds)}",
        f"Rows             : {summary.input_rows} in -> {summary.output_rows} out",
        f"Deduplicated     : {summary.rows_deduplicated} row(s) collapsed",
        f"Buckets inserted : {summary.buckets_inserted}",
        f"Values filled    : {filled_total} (unfilled: {unfilled_total})",
        f"Outliers fixed   : {replaced_total}",
    ]
    if summary.season_period_buckets is not None:
        lines.append(f"Season period    : {summary.season_period_buckets} bucket(s)")
    if summary.status_counts:
        statuses = ", ".join(f"{k}={v}" for k, v in summary.status_counts.items())
        lines.append(f"Row statuses     : {statuses}")
    return "\n".join(lines)
