"""Command-line interface for timeseries-gap-doctor (`ts-gap-doctor`)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .audit import audit_series, repair_series
from .io import parse_duration_seconds, write_records
from .models import AuditConfig, RepairConfig
from .report import render_audit_json, render_audit_text, render_inspect_text, render_repair_text


def _add_common_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "input",
        help="Path to input CSV/JSONL file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--input-format",
        choices=("csv", "jsonl"),
        default=None,
        help="Input file format (default: inferred from extension, csv for stdin).",
    )
    parser.add_argument(
        "--ts-col",
        default="timestamp",
        help="Timestamp column name (default: timestamp).",
    )
    parser.add_argument(
        "--value-cols",
        default=None,
        help="Comma-separated numeric value columns (default: auto-detected).",
    )
    parser.add_argument(
        "--ts-format",
        default=None,
        help="Explicit strptime timestamp format (default: ISO-8601 / epoch auto-parse).",
    )
    parser.add_argument(
        "--cadence",
        default=None,
        help="Override sampling cadence (e.g. 60, 5m, 1h, 1d).",
    )
    parser.add_argument(
        "--jitter-ratio",
        type=float,
        default=0.05,
        help="Allowed fractional cadence jitter tolerance (default: 0.05).",
    )


def _add_detector_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--hampel-window",
        type=int,
        default=3,
        help="Half-width k of rolling Hampel window (window size = 2k+1, default: 3).",
    )
    parser.add_argument(
        "--hampel-sigma",
        type=float,
        default=3.0,
        help="Sigma multiplier for Hampel MAD outlier threshold (default: 3.0).",
    )
    parser.add_argument(
        "--step-window",
        type=int,
        default=5,
        help="Window length per side for persistent step-change detection (default: 5).",
    )
    parser.add_argument(
        "--step-sigma",
        type=float,
        default=4.0,
        help="Robust z-score threshold for step-change detection (default: 4.0).",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ts-gap-doctor",
        description=(
            "Audit time-series CSV/JSONL files for timestamp anomalies and perform "
            "deterministic gap repair with transparent JSON quality reports."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # audit subcommand
    audit_p = subparsers.add_parser(
        "audit",
        help="Audit a CSV/JSONL series for cadence gaps, duplicates, DST jumps, and outliers.",
    )
    _add_common_input_args(audit_p)
    _add_detector_args(audit_p)
    audit_p.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        dest="report_format",
        help="Output format for audit report (default: text).",
    )
    audit_p.add_argument(
        "--report",
        default=None,
        help="Optional file path to write the full JSON audit report.",
    )
    audit_p.add_argument(
        "--fail-on-issues",
        action="store_true",
        help="Exit with status code 2 when any integrity issue is detected.",
    )
    audit_p.add_argument(
        "--min-health",
        type=float,
        default=None,
        help="Exit with status code 2 when health score falls below this threshold (0-100).",
    )

    # repair subcommand
    repair_p = subparsers.add_parser(
        "repair",
        help="Sort, deduplicate, fill missing buckets, and optionally replace Hampel outliers.",
    )
    _add_common_input_args(repair_p)
    _add_detector_args(repair_p)
    repair_p.add_argument(
        "-o",
        "--output",
        required=True,
        help="Destination path for repaired CSV/JSONL output, or '-' for stdout.",
    )
    repair_p.add_argument(
        "--output-format",
        choices=("csv", "jsonl"),
        default=None,
        help="Output format (default: inferred from output path, or matches input).",
    )
    repair_p.add_argument(
        "--method",
        choices=("ffill", "linear", "seasonal-naive"),
        default="linear",
        help="Deterministic gap-filling method (default: linear).",
    )
    repair_p.add_argument(
        "--dedupe",
        choices=("first", "last", "mean", "median"),
        default="last",
        help="Duplicate timestamp aggregation strategy (default: last).",
    )
    repair_p.add_argument(
        "--max-gap",
        type=int,
        default=None,
        help="Maximum contiguous missing buckets to fill; larger gaps remain null.",
    )
    repair_p.add_argument(
        "--season-period",
        default=None,
        help=(
            "Seasonal period for seasonal-naive "
            "(integer bucket count, e.g. 24, or duration like 1d)."
        ),
    )
    repair_p.add_argument(
        "--replace-outliers",
        action="store_true",
        help="Replace Hampel outliers with their local rolling median before gap-filling.",
    )
    repair_p.add_argument(
        "--flag-col",
        default="_ts_gap_doctor_status",
        help="Provenance status column name in output (default: _ts_gap_doctor_status).",
    )
    repair_p.add_argument(
        "--no-flag-col",
        action="store_true",
        help="Omit the provenance status column from repaired output.",
    )
    repair_p.add_argument(
        "--report",
        default=None,
        help="Optional file path to write the combined JSON audit + repair report.",
    )
    repair_p.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        dest="report_format",
        help="Summary output format printed to stdout/stderr (default: text).",
    )

    # inspect subcommand
    inspect_p = subparsers.add_parser(
        "inspect",
        help="Inspect schema, time range, inferred cadence, and delta percentiles.",
    )
    _add_common_input_args(inspect_p)
    inspect_p.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        dest="report_format",
        help="Output format (default: text).",
    )

    return parser


def _parse_audit_config(args: argparse.Namespace) -> AuditConfig:
    value_cols = (
        [c.strip() for c in args.value_cols.split(",") if c.strip()] if args.value_cols else None
    )
    cadence_sec = parse_duration_seconds(args.cadence) if args.cadence else None
    return AuditConfig(
        timestamp_col=args.ts_col,
        value_cols=value_cols,
        ts_format=args.ts_format,
        cadence_seconds=cadence_sec,
        jitter_ratio=args.jitter_ratio,
        hampel_window=getattr(args, "hampel_window", 3),
        hampel_sigma=getattr(args, "hampel_sigma", 3.0),
        step_window=getattr(args, "step_window", 5),
        step_sigma=getattr(args, "step_sigma", 4.0),
    )


def _parse_season_period(raw: str | None) -> tuple[int | None, float | None]:
    if raw is None:
        return None, None
    stripped = raw.strip()
    if stripped.isdigit():
        return int(stripped), None
    return None, parse_duration_seconds(stripped)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        audit_cfg = _parse_audit_config(args)
        source = sys.stdin if args.input == "-" else Path(args.input)

        if args.command == "inspect":
            report = audit_series(source, input_format=args.input_format, config=audit_cfg)
            if args.report_format == "json":
                payload = {
                    "source": report.source,
                    "input_format": report.input_format,
                    "timezone_mode": report.timezone_mode,
                    "timestamp_column": report.timestamp_column,
                    "value_columns": report.value_columns,
                    "total_rows": report.total_rows,
                    "valid_rows": report.valid_rows,
                    "unique_timestamps": report.unique_timestamps,
                    "start_timestamp": report.start_timestamp,
                    "end_timestamp": report.end_timestamp,
                    "cadence": report.cadence.to_dict(),
                }
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print(render_inspect_text(report))
            return 0

        if args.command == "audit":
            report = audit_series(source, input_format=args.input_format, config=audit_cfg)
            json_text = render_audit_json(report)
            if args.report:
                Path(args.report).write_text(json_text + "\n", encoding="utf-8")

            if args.report_format == "json":
                print(json_text)
            else:
                print(render_audit_text(report))

            if args.fail_on_issues and report.issue_count > 0:
                return 2
            if args.min_health is not None and report.health_score < args.min_health:
                return 2
            return 0

        if args.command == "repair":
            season_buckets, season_seconds = _parse_season_period(args.season_period)
            flag_col = None if args.no_flag_col else args.flag_col
            repair_cfg = RepairConfig(
                method=args.method,
                dedupe=args.dedupe,
                max_gap_buckets=args.max_gap,
                season_period_buckets=season_buckets,
                season_period_seconds=season_seconds,
                replace_outliers=args.replace_outliers,
                flag_col=flag_col,
            )
            result = repair_series(
                source,
                input_format=args.input_format,
                audit_config=audit_cfg,
                repair_config=repair_cfg,
            )

            out_fmt = args.output_format
            if args.output == "-":
                write_records(
                    result.rows,
                    result.fieldnames,
                    sys.stdout,
                    output_format=out_fmt or result.audit.input_format,
                )
            else:
                write_records(
                    result.rows,
                    result.fieldnames,
                    Path(args.output),
                    output_format=out_fmt,
                )

            report_json = json.dumps(result.to_report_dict(), indent=2, ensure_ascii=False)
            if args.report:
                Path(args.report).write_text(report_json + "\n", encoding="utf-8")

            summary_stream = sys.stderr if args.output == "-" else sys.stdout
            if args.report_format == "json":
                print(report_json, file=summary_stream)
            else:
                print(render_repair_text(result.summary, args.output), file=summary_stream)
            return 0

    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
