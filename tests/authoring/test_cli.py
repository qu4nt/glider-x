"""Tests for the glider-x validate/run CLI and local model loading."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gliderx.cli import main

CLINIC_MODEL = """\
from __future__ import annotations
import gliderx as gx
from gliderx import Message

class Item(Message):
    service: float

model = gx.Model("cli_clinic")
arrivals = model.add(
    gx.Input("arrivals", message=Item, payload=Item(service=2.0), interarrival=5.0)
)
model.add(gx.Resource("teller", capacity=1, service_time=lambda ctx, item: item.service))
model.add(gx.Exit("sink"))
model.activate(arrivals, 0.0)

alternate = gx.Model("alternate")
source = alternate.add(gx.Input("source", message=Item, payload=Item(service=1.0)))
clerk = alternate.add(gx.Resource("clerk", service_time=1.0))
sink = alternate.add(gx.Exit("sink"))
alternate.connect(source, clerk).connect(clerk, sink).connect(sink)
alternate.activate(source, 0.0)

not_a_model = 42
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_validate_file_and_named_attribute(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    assert main(["validate", str(path)]) == 0
    assert capsys.readouterr().out.strip() == "Model 'cli_clinic' is valid."

    assert main(["validate", f"{path}:alternate"]) == 0
    assert capsys.readouterr().out.strip() == "Model 'alternate' is valid."


def test_run_text_output_is_noninteractive_and_honours_seed_and_until(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    assert main(["run", str(path), "--seed", "7", "--until", "20"]) == 0
    captured = capsys.readouterr()

    assert captured.err == ""
    assert captured.out.startswith("cli_clinic\n\nMetrics:\n")
    assert "exit.sink.count = 4" in captured.out
    assert "simulation.end_time = 20.0" in captured.out
    assert "seed = 7" in captured.out


def test_run_json_output_with_model_attribute(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    assert main(["run", f"{path}:alternate", "--until", "3", "--seed", "5", "--json"]) == 0
    captured = capsys.readouterr()
    data: dict[str, Any] = json.loads(captured.out)

    assert data["metadata"] == {"model": "alternate", "seed": 5}
    assert data["metrics"]["exit.sink.count"]["value"] == 1
    assert data["metrics"]["simulation.end_time"]["value"] == 3.0
    assert "queue.EL_sink.length.mean" in data["metrics"]


def test_run_without_until_finishes_when_no_events_remain(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    assert main(["run", f"{path}:alternate", "--seed", "1", "--json"]) == 0
    data: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert data["metrics"]["exit.sink.count"]["value"] == 1
    assert data["metrics"]["simulation.end_time"]["value"] == 1.0


def test_cleanup_flags_and_run_setting_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    for flag in ("--cleanup", "--no-cleanup"):
        assert main(["run", str(path), "--until", "20", flag, "--json"]) == 0
        data: dict[str, Any] = json.loads(capsys.readouterr().out)
        assert data["metrics"]["exit.sink.count"]["value"] == 4

    assert main(["run", str(path), "--until", "0"]) == 1
    assert "horizon" in capsys.readouterr().err

    assert main(["run", str(path), "--seed", "-1", "--until", "20"]) == 1
    assert "seed" in capsys.readouterr().err


def test_validate_does_not_execute_callbacks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(
        tmp_path,
        "exploding.py",
        """\
import gliderx as gx

def explode(ctx):
    raise RuntimeError("hook must not run during validate")

model = gx.Model("exploding")
source = model.add(gx.Input("source", on_activate=explode))
sink = model.add(gx.Exit("sink"))
model.connect(source, sink).connect(sink)
model.activate(source, 0.0)
""",
    )

    assert main(["validate", str(path)]) == 0
    assert "Model 'exploding' is valid." in capsys.readouterr().out
    assert main(["run", str(path), "--until", "1"]) == 1
    assert "hook must not run during validate" in capsys.readouterr().err


def test_cli_loading_and_validation_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    assert main(["validate", str(tmp_path / "missing.py")]) == 1
    assert "Model file not found" in capsys.readouterr().err

    assert main(["validate", f"{path}:missing"]) == 1
    assert "has no attribute 'missing'" in capsys.readouterr().err

    assert main(["validate", f"{path}:not_a_model"]) == 1
    assert "is not a gliderx.Model" in capsys.readouterr().err

    empty = _write(tmp_path, "empty.py", 'import gliderx as gx\nmodel = gx.Model("empty")\n')
    assert main(["validate", str(empty)]) == 1
    assert "at least one node" in capsys.readouterr().err

    broken = _write(tmp_path, "broken.py", "this is not valid python !!!\n")
    assert main(["validate", str(broken)]) == 1
    assert "Cannot load model module" in capsys.readouterr().err


def test_cli_usage_errors_exit_with_code_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "clinic.py", CLINIC_MODEL)

    with pytest.raises(SystemExit) as excinfo:
        main(["run", str(path), "--until", "not-a-number"])
    assert excinfo.value.code == 2
    capsys.readouterr()

    with pytest.raises(SystemExit) as excinfo:
        main(["run"])
    assert excinfo.value.code == 2
    capsys.readouterr()


def test_cli_can_import_model_by_module_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "importable_cli_model.py", CLINIC_MODEL)
    monkeypatch.syspath_prepend(str(tmp_path))

    assert main(["validate", "importable_cli_model"]) == 0
    assert "Model 'cli_clinic' is valid." in capsys.readouterr().out
    assert main(["run", "importable_cli_model:alternate", "--until", "3", "--json"]) == 0
    data: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert data["metadata"]["model"] == "alternate"


RECORDER_MODEL = """\
from __future__ import annotations
import gliderx as gx
from gliderx import Message

class Item(Message):
    service: float = 1.0

model = gx.Model("cli_recorders")
model.add_input("service", 2.0, constraint=gx.Positive(), description="Mean service")
model.add_trajectory("service_samples", unit="time")
model.add_table_recorder("completions", ["time", "service"])
model.add_table(gx.FrequencyTable("hist", start=0.0, width=1.0, intervals=3))

def emit(ctx):
    ctx.send(ctx.create(Item, service=ctx.input("service")))

def serve(ctx, item):
    del ctx
    return item.service

def on_exit(ctx, item):
    ctx.record_row("completions", time=ctx.now, service=item.service)
    ctx.sample("service_samples", item.service, at_time=ctx.now)
    ctx.tabulate(ctx.now, "hist")

source = model.add(gx.Input("arrivals", on_activate=emit))
clerk = model.add(gx.Resource("teller", service_time=serve))
sink = model.add(gx.Exit("sink", on_receive=on_exit))
model.connect(source, clerk).connect(clerk, sink).connect(sink)
model.activate(source, at=0.0)
"""


def test_run_scenario_inputs_report_output_and_csv_exports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "recorders.py", RECORDER_MODEL)
    output_path = tmp_path / "out" / "result.json"
    csv_dir = tmp_path / "exports"

    assert (
        main(
            [
                "run",
                str(path),
                "--seed",
                "1",
                "--until",
                "5",
                "--json",
                "--input",
                "service=1.5",
                "--output",
                str(output_path),
                "--export-csv",
                str(csv_dir),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["metadata"]["input.service"] == 1.5
    assert data["metrics"]["exit.sink.sojourn.mean"]["value"] == 1.5
    assert data["metrics"]["table.hist.total"]["value"] == 1
    assert data["tables"]["completions"]["rows"] == [[1.5, 1.5]]
    assert data["tables"]["hist"]["name"] == "hist"
    assert json.loads(output_path.read_text(encoding="utf-8")) == data

    completions_csv = csv_dir / "tables" / "completions.csv"
    hist_csv = csv_dir / "tables" / "hist.csv"
    trajectory_csv = csv_dir / "trajectories" / "service_samples.csv"
    assert completions_csv.read_text(encoding="utf-8") == "time,service\n1.5,1.5\n"
    assert hist_csv.read_text(encoding="utf-8").startswith(
        "kind,index,low,high,count,relative_frequency\n"
    )
    assert trajectory_csv.read_text(encoding="utf-8") == "time,value\n1.5,1.5\n"

    assert main(["run", str(path), "--seed", "1", "--until", "5", "--json"]) == 0
    default_data = json.loads(capsys.readouterr().out)
    assert default_data["metadata"]["input.service"] == 2.0
    assert default_data["metrics"]["exit.sink.sojourn.mean"]["value"] == 2.0

    text_path = tmp_path / "out" / "result.txt"
    assert main(["run", str(path), "--seed", "1", "--until", "5", "--output", str(text_path)]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("cli_recorders\n\nMetrics:\n")
    assert "Tables:" in captured.out
    assert text_path.read_text(encoding="utf-8").startswith("cli_recorders\n\nMetrics:\n")


def test_cli_input_override_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write(tmp_path, "recorders.py", RECORDER_MODEL)
    cases = (
        (["--input", "missing_equals"], "NAME=VALUE"),
        (["--input", "ghost=1"], "has no scenario input named 'ghost'"),
        (["--input", "service=0"], "must be positive"),
        (["--input", "service=not-a-number"], "expects a real number"),
        (["--input", "service=1", "--input", "service=2"], "more than once"),
    )
    for extra, message in cases:
        assert main(["run", str(path), "--until", "5", *extra]) == 1
        assert message in capsys.readouterr().err
