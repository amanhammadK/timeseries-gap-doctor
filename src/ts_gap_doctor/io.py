"""CSV/JSONL parsing, timestamp normalization, and deterministic output writing."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from .models import ParseIssue, Record

NULL_TOKENS = {"", "na", "n/a", "nan", "null", "none", "nil", "-"}
DURATION_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|sec|secs|m|min|mins|h|hr|hrs|d|day|days)?\s*$", re.IGNORECASE
)
EPOCH_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def parse_duration_seconds(spec: str | float | int) -> float:
    """Parse duration specs such as '60', '5m', '1h', '1d', or '500ms' into seconds."""
    if isinstance(spec, (int, float)):
        val = float(spec)
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"Duration must be a positive finite number, got {spec!r}")
        return val

    match = DURATION_RE.match(str(spec))
    if not match:
        raise ValueError(
            f"Invalid duration {spec!r}. Use seconds or suffix ms/s/m/h/d (e.g., 60, 5m, 1h, 1d)."
        )
    magnitude = float(match.group(1))
    unit = (match.group(2) or "s").lower()
    multipliers = {
        "ms": 0.001,
        "s": 1.0,
        "sec": 1.0,
        "secs": 1.0,
        "m": 60.0,
        "min": 60.0,
        "mins": 60.0,
        "h": 3600.0,
        "hr": 3600.0,
        "hrs": 3600.0,
        "d": 86400.0,
        "day": 86400.0,
        "days": 86400.0,
    }
    seconds = magnitude * multipliers[unit]
    if seconds <= 0 or not math.isfinite(seconds):
        raise ValueError(f"Duration must be positive, got {spec!r}")
    return seconds


def parse_timestamp(raw: Any, ts_format: str | None = None) -> tuple[datetime, float, float | None]:
    """Parse an ISO-8601, epoch (s/ms), or custom-formatted timestamp.

    Returns:
        (datetime_obj, epoch_seconds, tz_offset_seconds_or_None)
    """
    if raw is None:
        raise ValueError("Empty timestamp")

    text = str(raw).strip()
    if not text:
        raise ValueError("Empty timestamp")

    if ts_format:
        dt = datetime.strptime(text, ts_format)
        return _dt_to_tuple(dt)

    if EPOCH_RE.match(text):
        num = float(text)
        if not math.isfinite(num):
            raise ValueError(f"Non-finite epoch timestamp: {text!r}")
        # Heuristic: 13-digit epoch values are milliseconds.
        if abs(num) >= 1e11:
            num = num / 1000.0
        dt = datetime.fromtimestamp(num, tz=timezone.utc)
        return dt, num, 0.0

    normalized = text
    if normalized.endswith(("Z", "z")):
        normalized = normalized[:-1] + "+00:00"
    if " " in normalized and "T" not in normalized:
        # Handle "YYYY-MM-DD HH:MM:SS" cleanly across Python 3.10+.
        normalized = normalized.replace(" ", "T", 1)

    # Support compact offsets like +0200 -> +02:00 for Python 3.10 compatibility.
    compact_offset = re.search(r"([+-])(\d{2})(\d{2})$", normalized)
    if compact_offset:
        sign, hh, mm = compact_offset.groups()
        normalized = normalized[: compact_offset.start()] + f"{sign}{hh}:{mm}"

    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        # Fallback common slash-separated timestamps.
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
            try:
                dt = datetime.strptime(text, fmt)
                return _dt_to_tuple(dt)
            except ValueError:
                continue
        raise ValueError(f"Unparseable timestamp: {text!r}") from exc

    return _dt_to_tuple(dt)


def _dt_to_tuple(dt: datetime) -> tuple[datetime, float, float | None]:
    if dt.tzinfo is not None and dt.utcoffset() is not None:
        offset = dt.utcoffset()
        assert offset is not None
        offset_sec = offset.total_seconds()
        epoch = dt.astimezone(timezone.utc).timestamp()
        return dt, epoch, offset_sec
    # Treat naive datetimes consistently as UTC-anchored wall-clock seconds so
    # arithmetic is immune to local host DST rules.
    epoch = dt.replace(tzinfo=timezone.utc).timestamp()
    return dt, epoch, None


def format_timestamp(epoch_seconds: float, tz_aware: bool) -> str:
    """Format an epoch timestamp into canonical ISO-8601 string."""
    # Round tiny floating-point noise on whole seconds cleanly.
    rounded = round(epoch_seconds)
    if abs(epoch_seconds - rounded) < 1e-6:
        epoch_seconds = float(rounded)
    dt = datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
    if tz_aware:
        return dt.isoformat().replace("+00:00", "Z")
    return dt.replace(tzinfo=None).isoformat()


def detect_format(path: str | Path | None, explicit_format: str | None = None) -> str:
    """Infer file format ('csv' or 'jsonl') from explicit flag or filename."""
    if explicit_format:
        fmt = explicit_format.lower().strip()
        if fmt not in ("csv", "jsonl"):
            raise ValueError(f"Unsupported format {explicit_format!r}. Choose 'csv' or 'jsonl'.")
        return fmt
    if path is None or str(path) == "-":
        return "csv"
    suffix = Path(path).suffix.lower()
    if suffix in (".jsonl", ".ndjson", ".json"):
        return "jsonl"
    return "csv"


def _parse_float(raw: Any) -> tuple[float | None, bool]:
    """Parse a scalar into float or None. Returns (value, is_valid)."""
    if raw is None:
        return None, True
    if isinstance(raw, bool):
        return None, False
    if isinstance(raw, (int, float)):
        val = float(raw)
        if math.isnan(val) or math.isinf(val):
            return None, True
        return val, True
    text = str(raw).strip()
    if text.lower() in NULL_TOKENS:
        return None, True
    try:
        val = float(text)
    except ValueError:
        return None, False
    if math.isnan(val) or math.isinf(val):
        return None, True
    return val, True


def _detect_value_columns(
    raw_rows: list[dict[str, Any]],
    all_columns: list[str],
    timestamp_col: str,
) -> list[str]:
    """Infer numeric value columns when the user did not explicitly specify them."""
    candidates = [col for col in all_columns if col != timestamp_col]
    inferred: list[str] = []
    for col in candidates:
        non_empty = 0
        numeric_ok = 0
        for row in raw_rows:
            raw = row.get(col)
            if raw is None or str(raw).strip().lower() in NULL_TOKENS:
                continue
            non_empty += 1
            val, ok = _parse_float(raw)
            if ok and val is not None:
                numeric_ok += 1
        if non_empty > 0 and numeric_ok / non_empty >= 0.5:
            inferred.append(col)
    return inferred


def load_records(
    source: str | Path | TextIO,
    *,
    input_format: str | None = None,
    timestamp_col: str = "timestamp",
    value_cols: list[str] | None = None,
    ts_format: str | None = None,
) -> tuple[list[Record], list[ParseIssue], list[str], list[str], str, int]:
    """Load CSV or JSONL records into typed Record objects.

    Returns:
        (records, parse_issues, all_columns, resolved_value_cols, resolved_format, total_rows)
    """
    if isinstance(source, (str, Path)):
        fmt = detect_format(source, input_format)
        text = Path(source).read_text(encoding="utf-8-sig")
    else:
        fmt = detect_format(None, input_format)
        text = source.read()

    raw_rows: list[tuple[int, dict[str, Any]]] = []
    parse_issues: list[ParseIssue] = []
    all_columns: list[str] = []

    if fmt == "csv":
        stream = io.StringIO(text)
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            return [], [], [], value_cols or [], fmt, 0
        all_columns = [col.strip() for col in reader.fieldnames if col is not None]
        for idx, row in enumerate(reader, start=1):
            cleaned: dict[str, Any] = {}
            for k, v in row.items():
                if k is None:
                    parse_issues.append(
                        ParseIssue(
                            row_index=idx,
                            kind="extra_columns",
                            column=None,
                            raw_value=str(v),
                            message="Row contains extra unnamed CSV columns.",
                        )
                    )
                    continue
                cleaned[k.strip()] = v
            raw_rows.append((idx, cleaned))
    else:
        seen_cols: dict[str, None] = {}
        for idx, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                parse_issues.append(
                    ParseIssue(
                        row_index=idx,
                        kind="invalid_json",
                        column=None,
                        raw_value=stripped[:120],
                        message=f"Malformed JSONL record: {exc.msg}",
                    )
                )
                continue
            if not isinstance(obj, dict):
                parse_issues.append(
                    ParseIssue(
                        row_index=idx,
                        kind="invalid_json",
                        column=None,
                        raw_value=stripped[:120],
                        message="JSONL line must be a JSON object.",
                    )
                )
                continue
            for key in obj:
                seen_cols.setdefault(str(key), None)
            raw_rows.append((idx, obj))
        all_columns = list(seen_cols.keys())

    if raw_rows and timestamp_col not in all_columns:
        raise ValueError(
            f"Timestamp column {timestamp_col!r} not found. Available columns: {all_columns}"
        )

    if value_cols is not None:
        missing_cols = [c for c in value_cols if c not in all_columns and raw_rows]
        if missing_cols:
            raise ValueError(
                f"Value column(s) {missing_cols} not found. Available columns: {all_columns}"
            )
        resolved_value_cols = list(value_cols)
    else:
        resolved_value_cols = _detect_value_columns(
            [row for _, row in raw_rows], all_columns, timestamp_col
        )

    records: list[Record] = []
    for row_idx, row in raw_rows:
        raw_ts = row.get(timestamp_col)
        try:
            dt, epoch, offset_sec = parse_timestamp(raw_ts, ts_format=ts_format)
        except ValueError as exc:
            parse_issues.append(
                ParseIssue(
                    row_index=row_idx,
                    kind="invalid_timestamp",
                    column=timestamp_col,
                    raw_value="" if raw_ts is None else str(raw_ts),
                    message=str(exc),
                )
            )
            continue

        values: dict[str, float | None] = {}
        for col in resolved_value_cols:
            val, ok = _parse_float(row.get(col))
            if not ok:
                parse_issues.append(
                    ParseIssue(
                        row_index=row_idx,
                        kind="invalid_numeric",
                        column=col,
                        raw_value=str(row.get(col)),
                        message=f"Non-numeric value in column {col!r}; treated as null.",
                    )
                )
            values[col] = val

        extra = {
            k: v for k, v in row.items() if k != timestamp_col and k not in resolved_value_cols
        }
        records.append(
            Record(
                row_index=row_idx,
                raw_timestamp=str(raw_ts).strip(),
                timestamp=dt,
                epoch_seconds=epoch,
                tz_offset_seconds=offset_sec,
                values=values,
                extra=extra,
            )
        )

    total_rows = len(raw_rows) + sum(1 for issue in parse_issues if issue.kind == "invalid_json")
    return records, parse_issues, all_columns, resolved_value_cols, fmt, total_rows


def write_records(
    rows: list[dict[str, Any]],
    fieldnames: list[str],
    destination: str | Path | TextIO,
    *,
    output_format: str | None = None,
) -> None:
    """Write repaired records deterministically to CSV or JSONL."""
    if isinstance(destination, (str, Path)):
        fmt = detect_format(destination, output_format)
        with Path(destination).open("w", encoding="utf-8", newline="") as handle:
            _write_stream(rows, fieldnames, handle, fmt)
    else:
        fmt = detect_format(None, output_format)
        _write_stream(rows, fieldnames, destination, fmt)


def _write_stream(
    rows: list[dict[str, Any]],
    fieldnames: list[str],
    handle: TextIO,
    fmt: str,
) -> None:
    if fmt == "csv":
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            serialized = {
                key: "" if row.get(key) is None else _format_csv_scalar(row.get(key))
                for key in fieldnames
            }
            writer.writerow(serialized)
    else:
        for row in rows:
            ordered = {key: row.get(key) for key in fieldnames}
            handle.write(json.dumps(ordered, ensure_ascii=False) + "\n")


def _format_csv_scalar(val: Any) -> Any:
    if isinstance(val, float):
        if val.is_integer():
            return f"{val:.6g}" if abs(val) >= 1e9 else str(round(val, 6))
        return f"{val:.6f}".rstrip("0").rstrip(".")
    return val
