"""End-to-end CLI tests for `ts-gap-doctor` subcommands, outputs, and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

from ts_gap_doctor.cli import main


def _write_sample_csv(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "timestamp,temp,pressure",
                "2026-04-01T00:00:00Z,20.0,1012",
                "2026-04-01T00:05:00Z,20.2,1012",
                "2026-04-01T00:05:00Z,20.4,1012",
                "2026-04-01T00:20:00Z,20.8,1013",
                "2026-04-01T00:25:00Z,21.0,1013",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def test_cli_audit_json_and_exit_codes(tmp_path: Path, capsys) -> None:
    csv_path = tmp_path / "sensor.csv"
    report_path = tmp_path / "report.json"
    _write_sample_csv(csv_path)

    # Default exit code is 0 even when issues exist unless --fail-on-issues or --min-health is set.
    code = main(["audit", str(csv_path), "--format", "json", "--report", str(report_path)])
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["summary"]["duplicate_group_count"] == 1
    assert payload["summary"]["total_missing_buckets"] == 2
    assert report_path.exists()
    assert json.loads(report_path.read_text(encoding="utf-8")) == payload

    # --fail-on-issues returns exit code 2.
    code_fail = main(["audit", str(csv_path), "--fail-on-issues"])
    assert code_fail == 2
    out_text = capsys.readouterr().out
    assert "Missing Buckets" in out_text

    # --min-health above actual health returns exit code 2.
    code_health = main(["audit", str(csv_path), "--min-health", "99.9"])
    assert code_health == 2
    capsys.readouterr()


def test_cli_repair_csv_to_jsonl_with_report(tmp_path: Path, capsys) -> None:
    csv_path = tmp_path / "sensor.csv"
    out_jsonl = tmp_path / "repaired.jsonl"
    report_path = tmp_path / "repair_report.json"
    _write_sample_csv(csv_path)

    code = main(
        [
            "repair",
            str(csv_path),
            "-o",
            str(out_jsonl),
            "--method",
            "linear",
            "--dedupe",
            "mean",
            "--report",
            str(report_path),
        ]
    )
    assert code == 0
    stdout = capsys.readouterr().out
    assert "Buckets inserted : 2" in stdout

    lines = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 6
    assert lines[1]["temp"] == 20.3
    assert lines[2]["timestamp"] == "2026-04-01T00:10:00Z"
    assert lines[2]["_ts_gap_doctor_status"] == "filled:linear"

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["repair"]["buckets_inserted"] == 2
    assert report["repair"]["rows_deduplicated"] == 1


def test_cli_inspect_and_error_handling(tmp_path: Path, capsys) -> None:
    csv_path = tmp_path / "sensor.csv"
    _write_sample_csv(csv_path)

    code = main(["inspect", str(csv_path), "--format", "json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["cadence"]["inferred_seconds"] == 300.0
    assert payload["value_columns"] == ["temp", "pressure"]

    # Missing file returns exit code 1 with clean stderr message.
    err_code = main(["audit", str(tmp_path / "does_not_exist.csv")])
    assert err_code == 1
    assert "error:" in capsys.readouterr().err

    # Unknown timestamp column returns exit code 1.
    col_code = main(["audit", str(csv_path), "--ts-col", "nonexistent"])
    assert col_code == 1
    assert "not found" in capsys.readouterr().err


def test_cli_seasonal_naive_duration_and_stdin_pipe(tmp_path: Path, monkeypatch, capsys) -> None:
    # 2 days of hourly data with hour 27 missing -> seasonal-naive with --season-period 1d
    lines = ["timestamp,load"]
    for h in range(36):
        if h == 27:
            continue
        day = 1 + (h // 24)
        hour = h % 24
        lines.append(f"2026-05-{day:02d}T{hour:02d}:00:00Z,{100 + hour}")
    csv_payload = "\n".join(lines) + "\n"

    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(csv_payload))
    out_csv = tmp_path / "seasonal.csv"
    code = main(
        [
            "repair",
            "-",
            "-o",
            str(out_csv),
            "--method",
            "seasonal-naive",
            "--season-period",
            "1d",
        ]
    )
    assert code == 0
    assert "Season period    : 24 bucket(s)" in capsys.readouterr().out
    repaired_lines = out_csv.read_text(encoding="utf-8").splitlines()
    # header + 36 hourly rows
    assert len(repaired_lines) == 37
    # Row for 2026-05-02T03:00:00Z (hour 27) should copy hour 3's value (103)
    assert "2026-05-02T03:00:00Z,103.0,filled:seasonal-naive" in repaired_lines
