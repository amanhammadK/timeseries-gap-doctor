# timeseries-gap-doctor

Time-series integrity auditor and deterministic gap-repair CLI (`ts-gap-doctor`) for timestamped CSV and JSONL files. Built on the Python 3.10+ standard library with zero third-party runtime dependencies.

## Capabilities

- **Cadence inference**: Infers the dominant sampling interval from positive inter-arrival deltas, reports delta percentiles (`min`, `median`, `p95`, `max`) and confidence ratio, or accepts an explicit override (`--cadence 5m`).
- **Structural timestamp checks**: Detects non-monotonic (out-of-order) timestamps, duplicate timestamp groups (flagging value conflicts across columns), malformed rows, and mixed naive/aware timezones.
- **DST jump detection**: Identifies explicit timezone offset shifts (such as `-05:00` to `-04:00`) as well as suspected naive wall-clock spring-forward (`+1h`) and fall-back (`-1h`) transitions.
- **Exact gap intervals**: Lists every missing cadence window with boundary timestamps, first/last missing bucket, duration, and exact missing bucket count.
- **Signal anomaly detection**: Runs a rolling Hampel median/MAD filter for isolated spikes and a persistent two-window robust detector for sustained step changes.
- **Deterministic repair**: Sorts timestamps, collapses duplicates (`first`, `last`, `mean`, `median`), optionally replaces Hampel outliers with local medians, materializes missing cadence buckets, fills gaps (`ffill`, `linear`, `seasonal-naive`), tags every row with a provenance status column, and emits a transparent JSON quality report.

## Architecture

```
  CSV / JSONL / stdin
          |
          v
  +------------------+
  |  io.py           |  Parse ISO-8601 / epoch (s, ms) / strptime + numeric inference
  +--------+---------+
           |
           v
  +------------------+     +------------------+     +---------------------+
  |  cadence.py      | --> |  anomalies.py    | --> |  audit.py           |
  |  mode cadence &  |     |  order, dupes,   |     |  health score &     |
  |  gap intervals   |     |  DST, Hampel,    |     |  AuditReport        |
  +------------------+     |  step changes    |     +----------+----------+
                           +------------------+                |
                                                               v
                                                    +---------------------+
                                                    |  repair.py          |
                                                    |  dedupe -> clean -> |
                                                    |  grid -> fill       |
                                                    +----------+----------+
                                                               |
                                                               v
                                               Repaired CSV/JSONL + JSON report
```

## Installation

Install directly from GitHub:

```bash
pip install git+https://github.com/amanhammadK/timeseries-gap-doctor.git
```

Or run from a local checkout:

```bash
pip install -e ".[dev]"
```

## CLI Usage

### 1. Audit a series

```bash
ts-gap-doctor audit sensor.csv --report quality_report.json --fail-on-issues
```

Sample output:

```text
ts-gap-doctor audit: sensor.csv
----------------------------------------------------------------
Format           : csv (tz mode: aware)
Rows             : 5 total, 5 valid, 4 unique timestamps
Range            : 2026-04-01T00:00:00Z .. 2026-04-01T00:25:00Z
Value columns    : temp, pressure
Cadence          : 5m (inferred=5m, confidence=66.7%)
Health score     : 54.67 / 100 (issues: 2)

Findings
----------------------------------------------------------------
  Parse issues      : 0
  Non-monotonic     : 0
  Duplicate groups  : 1
  DST transitions   : 0
  Gap intervals     : 1 (2 missing buckets)
  Step changes      : 0
  Hampel outliers   : 0
  Null values       : temp=0, pressure=0

Missing Buckets (Gap Intervals)
  - 2026-04-01T00:05:00Z -> 2026-04-01T00:20:00Z (2 missing, 15m)

Duplicate Timestamps
  - 2026-04-01T00:05:00Z: 2 rows [2, 3] (CONFLICT on temp)
```

### 2. Repair gaps, duplicates, and outliers

```bash
ts-gap-doctor repair sensor.csv \
  -o repaired.csv \
  --dedupe mean \
  --method linear \
  --max-gap 12 \
  --replace-outliers \
  --report repair_report.json
```

Use seasonal-naive gap filling on hourly weather or load series:

```bash
ts-gap-doctor repair hourly_weather.jsonl \
  -o repaired.jsonl \
  --method seasonal-naive \
  --season-period 1d \
  --report repair_report.json
```

### 3. Quick cadence inspection

```bash
ts-gap-doctor inspect sensor.csv --format json
```

## Subcommands and Flags

| Subcommand | Purpose | Key Flags |
| --- | --- | --- |
| `audit <input>` | Run full integrity audit and print text or JSON report | `--ts-col`, `--value-cols`, `--cadence`, `--ts-format`, `--hampel-window`, `--hampel-sigma`, `--step-window`, `--step-sigma`, `--format text\|json`, `--report <path>`, `--fail-on-issues`, `--min-health <0-100>` |
| `repair <input> -o <output>` | Sort, dedupe, materialize missing buckets, and fill gaps | `--method ffill\|linear\|seasonal-naive`, `--dedupe first\|last\|mean\|median`, `--max-gap <buckets>`, `--season-period <N\|duration>`, `--replace-outliers`, `--flag-col <name>`, `--no-flag-col`, `--output-format csv\|jsonl`, `--report <path>` |
| `inspect <input>` | Print schema, time range, inferred cadence, and delta stats | `--ts-col`, `--value-cols`, `--cadence`, `--input-format csv\|jsonl`, `--format text\|json` |

### Exit Codes

- `0`: Completed without errors (or audit passed thresholds).
- `1`: Fatal I/O, format, or invalid argument error.
- `2`: Audit completed with integrity issues when `--fail-on-issues` is set, or health score is below `--min-health`.

## Python API

```python
from ts_gap_doctor import AuditConfig, RepairConfig, audit_series, repair_series

report = audit_series("sensor.csv", config=AuditConfig(timestamp_col="timestamp"))
print(report.health_score, report.total_missing_buckets)

result = repair_series(
    "sensor.csv",
    repair_config=RepairConfig(method="linear", dedupe="mean", replace_outliers=True),
)
print(result.summary.to_dict())
```

## Development

```bash
ruff format --check src tests
ruff check src tests
pytest -q
python -m ts_gap_doctor --help
```

## License

MIT License. See [LICENSE](LICENSE).
