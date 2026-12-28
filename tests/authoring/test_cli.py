"""Tests for the glider-x validate/run CLI and local model loading."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from gliderx.cli import main
from gliderx.experiments import ResultReference
from gliderx.project import Project, ScenarioDefinition
from gliderx.spec import ExperimentSpec
from tests.spec.helpers import make_model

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


def _project_document() -> dict[str, object]:
    project = Project(
        id="cli_project",
        name="CLI project",
        description="Project validated by the CLI.",
        models=(make_model(),),
        scenarios=(
            ScenarioDefinition(
                name="baseline",
                model="clinic",
                inputs=(("capacity", 2),),
                horizon=10.0,
                replications=2,
                labels=(("site", "main"),),
            ),
        ),
        experiments=(ExperimentSpec(name="baseline_run", horizon=10.0, replications=2, seed=1),),
        result_references=(
            ResultReference(
                run_id="a" * 64,
                scenario_hash="b" * 64,
                model_hash="c" * 64,
                replication_index=0,
                seed=1,
                result_hash="d" * 64,
            ),
        ),
    )
    return project.to_dict()


def test_validate_project_json_and_yaml_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = _project_document()
    json_path = _write(tmp_path, "project.json", json.dumps(document, indent=2))
    yaml_path = _write(tmp_path, "project.yaml", yaml.safe_dump(document, sort_keys=False))
    yml_path = _write(tmp_path, "project.yml", yaml.safe_dump(document, sort_keys=False))

    assert main(["validate", str(json_path)]) == 0
    assert capsys.readouterr().out.strip() == "Project 'cli_project' is valid."
    assert main(["validate", str(yaml_path)]) == 0
    assert capsys.readouterr().out.strip() == "Project 'cli_project' is valid."
    assert main(["validate", str(yml_path)]) == 0
    assert capsys.readouterr().out.strip() == "Project 'cli_project' is valid."

    extensionless = _write(tmp_path, "project.data", yaml.safe_dump(document, sort_keys=False))
    assert main(["validate", str(extensionless), "--format", "yaml"]) == 0
    assert capsys.readouterr().out.strip() == "Project 'cli_project' is valid."

    definition = document["scenarios"]
    assert isinstance(definition, list)
    definition_path = _write(
        tmp_path, "scenario.yaml", yaml.safe_dump(definition[0], sort_keys=False)
    )
    assert main(["validate", str(definition_path)]) == 0
    assert capsys.readouterr().out.strip() == "Scenario definition 'baseline' is valid."


def test_validate_invalid_project_files_and_unsafe_yaml(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = _project_document()
    document["unknown"] = True
    invalid_json = _write(tmp_path, "invalid.json", json.dumps(document))

    assert main(["validate", str(invalid_json)]) == 1
    error = capsys.readouterr().err
    assert "error:" in error
    assert "project: unknown key(s): unknown" in error

    document = _project_document()
    scenarios = document["scenarios"]
    assert isinstance(scenarios, list)
    scenarios[0]["model"] = "missing_model"
    invalid_reference = _write(tmp_path, "invalid-ref.json", json.dumps(document))
    assert main(["validate", str(invalid_reference)]) == 1
    error = capsys.readouterr().err
    assert "unknown_model" in error
    assert "scenarios[0].model" in error

    unsupported = _project_document()
    unsupported["schema_version"] = "9.9"
    unsupported_path = _write(tmp_path, "unsupported.json", json.dumps(unsupported))
    assert main(["validate", str(unsupported_path)]) == 1
    error = capsys.readouterr().err
    assert "schema_version" in error
    assert "unsupported schema version '9.9'" in error

    malformed_path = _write(tmp_path, "malformed.json", '{"schema_version":')
    assert main(["validate", str(malformed_path)]) == 1
    assert "invalid JSON" in capsys.readouterr().err

    sentinel = tmp_path / "cli-unsafe-ran"
    unsafe_path = _write(
        tmp_path,
        "unsafe.yaml",
        (
            'schema_version: "0.1"\n'
            "kind: scenario_definition\n"
            "name: unsafe\n"
            "model: clinic\n"
            "inputs:\n"
            f"  capacity: !!python/object/apply:os.system ['touch {sentinel}']\n"
        ),
    )
    assert main(["validate", str(unsafe_path)]) == 1
    error = capsys.readouterr().err
    assert "unsafe or unsupported YAML tag" in error
    assert "unsafe.yaml:6:" in error
    assert not sentinel.exists()

    missing = tmp_path / "missing.yaml"
    assert main(["validate", str(missing)]) == 1
    assert "Document file not found" in capsys.readouterr().err


def test_legacy_gld_files_are_never_executed_and_project_files_are_not_runnable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sentinel = tmp_path / "legacy-ran"
    legacy_path = _write(
        tmp_path,
        "legacy-example.gld",
        f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('ran')\n",
    )
    assert main(["validate", str(legacy_path)]) == 1
    assert "Legacy GLIDER file" in capsys.readouterr().err
    assert main(["run", str(legacy_path)]) == 1
    assert "Legacy GLIDER file" in capsys.readouterr().err
    assert not sentinel.exists()

    project_path = _write(tmp_path, "project.json", json.dumps(_project_document()))
    assert main(["run", str(project_path)]) == 1
    assert "not an executable Python model module" in capsys.readouterr().err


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
