"""Tests for result tables, trajectory/table recorders, and structured exports."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from gliderx.kernel import (
    Metric,
    ResultBuilder,
    ResultError,
    ResultTable,
    SimulationResult,
    TableRecorder,
    Trajectory,
    TrajectoryRecorder,
)


def test_result_table_validation_export_csv_and_records() -> None:
    table = ResultTable(
        "measurements",
        ("time", "value", "flag", "label", "count", "optional"),
        (
            (0.0, 1.5, True, "alpha", 2, None),
            (1.0, 2.25, False, "beta,gamma", 3, None),
        ),
        description="Measured values",
    )
    assert table.column_count == 6
    assert table.row_count == 2
    assert table.column_index("value") == 1
    with pytest.raises(ResultError, match="no column"):
        table.column_index("missing")
    with pytest.raises(ResultError, match="column names"):
        table.column_index("bad name")

    records = table.to_records()
    assert records[0] == {
        "time": 0.0,
        "value": 1.5,
        "flag": True,
        "label": "alpha",
        "count": 2,
        "optional": None,
    }
    assert records[1]["label"] == "beta,gamma"

    assert table.to_dict() == {
        "name": "measurements",
        "description": "Measured values",
        "columns": ["time", "value", "flag", "label", "count", "optional"],
        "rows": [
            [0.0, 1.5, True, "alpha", 2, None],
            [1.0, 2.25, False, "beta,gamma", 3, None],
        ],
    }
    csv_text = table.to_csv()
    assert csv_text.splitlines()[0] == "time,value,flag,label,count,optional"
    assert '"beta,gamma"' in csv_text
    restored = ResultTable.from_csv("measurements", csv_text, description="Measured values")
    assert restored == table
    assert restored.rows[1][3] == "beta,gamma"
    assert restored.rows[0][5] is None

    text = table.format_text()
    assert "time | value | flag" in text
    assert "alpha" in text
    assert "--------" in text or "-----" in text


def test_result_table_validation_errors() -> None:
    with pytest.raises(ResultError, match="Table name"):
        ResultTable("Bad Name", ("a",))
    with pytest.raises(ResultError, match="description"):
        ResultTable("table", ("a",), description=cast("Any", 5))
    with pytest.raises(ResultError, match="at least one column"):
        ResultTable("table", ())
    with pytest.raises(ResultError, match="column names"):
        ResultTable("table", ("Bad Name",))
    with pytest.raises(ResultError, match="column names"):
        ResultTable("table", (cast("Any", 5),))
    with pytest.raises(ResultError, match="more than once"):
        ResultTable("table", ("a", "a"))
    with pytest.raises(ResultError, match="row 0 must be a tuple"):
        ResultTable("table", ("a",), rows=(cast("Any", [1]),))
    with pytest.raises(ResultError, match="row 0 has 1 values"):
        ResultTable("table", ("a", "b"), rows=((1,),))
    with pytest.raises(ResultError, match="must not be NaN"):
        ResultTable("table", ("a",), rows=((float("nan"),),))
    with pytest.raises(ResultError, match="scalar metric value"):
        ResultTable("table", ("a",), rows=((cast("Any", [1]),),))

    with pytest.raises(ResultError, match="non-empty header"):
        ResultTable.from_csv("table", "")
    with pytest.raises(ResultError, match="row 1 has 1 values"):
        ResultTable.from_csv("table", "a,b\n1\n")
    with pytest.raises(ResultError, match="column names"):
        ResultTable.from_csv("table", "bad name\n1\n")


def test_trajectory_recorder_fresh_sampling_validation_and_csv() -> None:
    recorder = TrajectoryRecorder("queue.length", unit="jobs", description="Queue length")
    assert recorder.name == "queue.length"
    assert recorder.unit == "jobs"
    assert recorder.description == "Queue length"
    assert len(recorder) == 0
    assert recorder.to_trajectory() is None

    recorder.sample(2.0, 0.0)
    recorder.sample(3, 1.5)
    recorder.sample(4.0, 1.5)
    assert recorder.times == (0.0, 1.5, 1.5)
    assert recorder.values == (2.0, 3.0, 4.0)
    trajectory = recorder.to_trajectory()
    assert trajectory is not None
    assert trajectory.times == (0.0, 1.5, 1.5)
    assert trajectory.values == (2.0, 3.0, 4.0)
    assert trajectory.unit == "jobs"
    assert trajectory.description == "Queue length"

    fresh = recorder.fresh()
    assert fresh is not recorder
    assert len(fresh) == 0
    assert fresh.to_trajectory() is None
    fresh.sample(9.0, 5.0)
    assert recorder.values == (2.0, 3.0, 4.0)

    with pytest.raises(ResultError, match="precedes"):
        recorder.sample(5.0, 1.0)
    with pytest.raises(ResultError, match="finite real"):
        recorder.sample(float("nan"), 2.0)
    with pytest.raises(ResultError, match="finite real"):
        recorder.sample(cast("Any", True), 2.0)
    with pytest.raises(ResultError, match="non-negative"):
        recorder.sample(1.0, -1.0)
    with pytest.raises(ResultError, match="Trajectory recorder name"):
        TrajectoryRecorder("Bad Name")
    with pytest.raises(ResultError, match="unit"):
        TrajectoryRecorder("valid", unit=cast("Any", 5))
    with pytest.raises(ResultError, match="description"):
        TrajectoryRecorder("valid", description=cast("Any", 5))

    csv_text = trajectory.to_csv()
    assert csv_text.splitlines()[0] == "time,value"
    restored = Trajectory.from_csv(
        "queue.length", csv_text, unit="jobs", description="Queue length"
    )
    assert restored == trajectory
    with pytest.raises(ResultError, match="header"):
        Trajectory.from_csv("bad", "x,y\n0,1\n")
    with pytest.raises(ResultError, match="row 1 has 1 values"):
        Trajectory.from_csv("bad", "time,value\n0\n")
    with pytest.raises(ResultError, match="row 1 time must be numeric"):
        Trajectory.from_csv("bad", "time,value\nx,1\n")


def test_table_recorder_mapping_sequence_fresh_and_validation() -> None:
    recorder = TableRecorder("completions", ["time", "label", "count"], description="Rows")
    assert recorder.name == "completions"
    assert recorder.columns == ("time", "label", "count")
    assert recorder.description == "Rows"
    assert len(recorder) == 0
    recorder.record({"time": 1.5, "label": "a", "count": 2})
    recorder.record([2.0, "b", 3])
    assert recorder.rows == ((1.5, "a", 2), (2.0, "b", 3))
    table = recorder.to_result_table()
    assert table.name == "completions"
    assert table.rows == recorder.rows
    assert table.description == "Rows"

    fresh = recorder.fresh()
    assert fresh is not recorder
    assert len(fresh) == 0
    fresh.record([0.0, "x", 1])
    assert len(recorder) == 2

    with pytest.raises(ResultError, match="row keys must be strings"):
        recorder.record(cast("Any", {1: 2}))
    with pytest.raises(ResultError, match="missing column"):
        recorder.record({"time": 1.0, "label": "a"})
    with pytest.raises(ResultError, match="unknown column"):
        recorder.record({"time": 1.0, "label": "a", "count": 1, "extra": 2})
    with pytest.raises(ResultError, match="mapping or sequence"):
        recorder.record(cast("Any", 5))
    with pytest.raises(ResultError, match="mapping or sequence"):
        recorder.record(cast("Any", "abc"))
    with pytest.raises(ResultError, match="row has 2 values"):
        recorder.record([1.0, "a"])
    with pytest.raises(ResultError, match="must not be NaN"):
        recorder.record([float("nan"), "a", 1])

    with pytest.raises(ResultError, match="Table recorder name"):
        TableRecorder("Bad Name", ["a"])
    with pytest.raises(ResultError, match="non-empty sequence"):
        TableRecorder("table", cast("Any", 5))
    with pytest.raises(ResultError, match="non-empty sequence"):
        TableRecorder("table", cast("Any", "ab"))
    with pytest.raises(ResultError, match="at least one column"):
        TableRecorder("table", [])
    with pytest.raises(ResultError, match="column names"):
        TableRecorder("table", ["Bad Name"])
    with pytest.raises(ResultError, match="more than once"):
        TableRecorder("table", ["a", "a"])
    with pytest.raises(ResultError, match="description"):
        TableRecorder("table", ["a"], description=cast("Any", 5))


def test_simulation_result_tables_json_roundtrip_and_report_sections() -> None:
    builder = ResultBuilder(metadata={"seed": 7, "tags": ("a", ("b", 2))})
    builder.set_metric("exit.sink.count", 2, unit="jobs", description="Exits")
    builder.observe("queue.length", 1.0, 0.5, unit="jobs")
    builder.observe("queue.length", 2.0, 1.5)
    table = ResultTable(
        "summary",
        ("name", "value"),
        (("alpha", 1.0), ("beta", 2.5)),
        description="Summary table",
    )
    builder.set_table(table)
    assert builder.table("summary") == table
    with pytest.raises(ResultError, match="already recorded"):
        builder.set_table(table)
    builder.set_trajectory(Trajectory("extra", (0.0,), (4.0,)))
    with pytest.raises(ResultError, match="already recorded"):
        builder.set_trajectory(Trajectory("extra", (0.0,), (5.0,)))

    result = builder.snapshot()
    assert result.table("summary") == table
    assert result.table("missing") is None
    structured = result.to_dict()
    assert structured["tables"] == {"summary": table.to_dict()}
    assert result.to_json() == json.dumps(structured, indent=2, sort_keys=True, allow_nan=False)

    decoded = SimulationResult.from_json(result.to_json())
    assert decoded == result
    assert decoded.metadata == (("seed", 7), ("tags", ("a", ("b", 2))))
    assert SimulationResult.from_dict(structured) == result
    assert SimulationResult.from_dict({}) == SimulationResult()

    report = result.format_text(title="Run report")
    assert report.startswith("Run report\n\nMetrics:")
    assert "Tables:\n  summary - Summary table" in report
    assert "name  | value" in report
    assert "alpha | 1.0" in report
    assert "Trajectories:" in report
    assert "queue.length: 2 points" in report
    assert "Metadata:" in report
    no_tables = result.format_text(title="No tables", include_tables=False)
    assert "Tables:" not in no_tables
    only_tables = result.format_text(
        include_metrics=False,
        include_trajectories=False,
        include_metadata=False,
    )
    assert only_tables.startswith("Simulation result\n\nTables:")
    assert "Metrics:" not in only_tables
    assert "Trajectories:" not in only_tables
    assert "Metadata:" not in only_tables

    empty_tables = SimulationResult(
        metrics=(),
        trajectories=(),
        metadata=(),
        tables=(ResultTable("empty", ("a",)),),
    )
    assert "Tables:\n  empty\n    a" in empty_tables.format_text()


def test_simulation_result_decode_errors() -> None:
    with pytest.raises(ResultError, match="root must be an object"):
        SimulationResult.from_json("[]")
    with pytest.raises(ResultError, match="Invalid result JSON"):
        SimulationResult.from_json("{not json")
    with pytest.raises(ResultError, match="document must be a mapping"):
        SimulationResult.from_dict(cast("Any", []))
    with pytest.raises(ResultError, match="'metrics' must be an object"):
        SimulationResult.from_dict({"metrics": []})
    with pytest.raises(ResultError, match="must be an object"):
        SimulationResult.from_dict({"metrics": {"x": 1}})
    with pytest.raises(ResultError, match="missing 'value'"):
        SimulationResult.from_dict({"metrics": {"x": {"unit": None}}})
    with pytest.raises(ResultError, match="trajectory names must be strings"):
        SimulationResult.from_dict({"trajectories": {cast("Any", 1): {}}})
    with pytest.raises(ResultError, match="'times' must be a list"):
        SimulationResult.from_dict({"trajectories": {"x": {"times": "bad", "values": []}}})
    with pytest.raises(ResultError, match="'values' must be a list"):
        SimulationResult.from_dict({"trajectories": {"x": {"times": [0.0], "values": 1}}})
    with pytest.raises(ResultError, match="table names must be strings"):
        SimulationResult.from_dict({"tables": {cast("Any", 1): {}}})
    with pytest.raises(ResultError, match="'columns' must be a list"):
        SimulationResult.from_dict({"tables": {"t": {"columns": "a"}}})
    with pytest.raises(ResultError, match="rows must be lists"):
        SimulationResult.from_dict({"tables": {"t": {"columns": ["a"], "rows": [1]}}})
    with pytest.raises(ResultError, match="metadata keys must be strings"):
        SimulationResult.from_dict({"metadata": {cast("Any", 1): 2}})
    with pytest.raises(ResultError, match="Metadata"):
        SimulationResult.from_dict({"metadata": {"x": {"bad": "object"}}})
    with pytest.raises(ResultError, match="metric names must be strings"):
        SimulationResult.from_dict({"metrics": {cast("Any", 1): {"value": 1}}})
    with pytest.raises(ResultError, match="Trajectory name"):
        SimulationResult.from_dict(
            {"trajectories": {"Bad Name": {"times": [0.0], "values": [1.0]}}}
        )


def test_result_classes_are_exported_and_immutable() -> None:
    import gliderx as gx

    assert gx.ResultTable is ResultTable
    assert gx.TableRecorder is TableRecorder
    assert gx.TrajectoryRecorder is TrajectoryRecorder
    table = ResultTable("t", ("a",), ((1,),))
    with pytest.raises(FrozenInstanceError):
        table.name = "other"  # type: ignore[misc]
    recorder = TrajectoryRecorder("r")
    assert recorder.name == "r"
    assert Metric("m", 1).value == 1
