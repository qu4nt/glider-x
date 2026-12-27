"""Tests for reporting and CSV/JSON file export helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from gliderx import (
    ResultTable,
    SimulationResult,
    export_result_json,
    export_result_tables_csv,
    export_result_trajectories_csv,
    export_table_csv,
    export_trajectory_csv,
    load_result_json,
    load_table_csv,
    load_trajectory_csv,
    render_report,
    write_report_text,
)
from gliderx.kernel import ResultBuilder


def _sample_result() -> SimulationResult:
    builder = ResultBuilder(metadata={"seed": 5, "model": "demo", "tags": ("a", ("b", 2))})
    builder.set_metric("exit.sink.count", 2, unit="jobs", description="Exits")
    builder.observe("queue", 1.5, 0.5, unit="jobs", description="Queue length")
    builder.observe("queue", 2.5, 1.5)
    builder.set_table(
        ResultTable(
            "measurements",
            ("time", "value", "ok", "label"),
            ((0.0, 1.5, True, "alpha"), (1.0, 2.0, False, "beta,gamma")),
            description="Measured values",
        )
    )
    builder.set_table(ResultTable("empty", ("x",)))
    return builder.snapshot()


def test_render_and_write_report(tmp_path: Path) -> None:
    result = _sample_result()
    rendered = render_report(result, title="Demo report")
    assert rendered == result.format_text(title="Demo report")
    assert "Demo report" in rendered
    assert "Tables:" in rendered
    assert "measurements - Measured values" in rendered
    assert "alpha" in rendered
    assert "exit.sink.count = 2 [jobs] - Exits" in rendered

    filtered = render_report(result, include_metrics=False, include_tables=False)
    assert "Metrics:" not in filtered
    assert "Tables:" not in filtered
    assert "Trajectories:" in filtered

    output_path = tmp_path / "nested" / "report.txt"
    returned = write_report_text(
        result,
        output_path,
        title="Saved report",
        include_trajectories=False,
    )
    assert returned == render_report(result, title="Saved report", include_trajectories=False)
    assert output_path.read_text(encoding="utf-8") == returned + "\n"
    assert "Trajectories:" not in output_path.read_text(encoding="utf-8")


def test_result_json_export_and_load_roundtrip(tmp_path: Path) -> None:
    result = _sample_result()
    text = export_result_json(result)
    assert text == result.to_json()
    assert SimulationResult.from_json(text) == result

    path = tmp_path / "nested" / "result.json"
    assert export_result_json(result, path, indent=None) == result.to_json(indent=None)
    assert path.exists()
    loaded = load_result_json(path)
    assert loaded == result
    assert loaded.metadata == (("model", "demo"), ("seed", 5), ("tags", ("a", ("b", 2))))
    assert loaded.table("measurements") == result.table("measurements")
    assert loaded.trajectory("queue") == result.trajectory("queue")


def test_table_and_trajectory_csv_roundtrip(tmp_path: Path) -> None:
    result = _sample_result()
    table = result.table("measurements")
    assert table is not None
    csv_text = export_table_csv(table)
    assert csv_text == table.to_csv()
    table_path = tmp_path / "measurements.csv"
    export_table_csv(table, table_path)
    loaded_table = load_table_csv(table_path, description="Measured values")
    assert loaded_table == table
    named = load_table_csv(table_path, name="renamed", description="Other")
    assert named.name == "renamed"
    assert named.description == "Other"
    assert named.rows == table.rows

    trajectory = result.trajectory("queue")
    assert trajectory is not None
    trajectory_csv = export_trajectory_csv(trajectory)
    assert trajectory_csv == trajectory.to_csv()
    trajectory_path = tmp_path / "queue.csv"
    export_trajectory_csv(trajectory, trajectory_path)
    loaded_trajectory = load_trajectory_csv(
        trajectory_path,
        unit="jobs",
        description="Queue length",
    )
    assert loaded_trajectory == trajectory
    named_trajectory = load_trajectory_csv(trajectory_path, name="custom")
    assert named_trajectory.name == "custom"
    assert named_trajectory.times == trajectory.times


def test_export_all_tables_and_trajectories_csv(tmp_path: Path) -> None:
    result = _sample_result()
    tables_dir = tmp_path / "csv" / "tables"
    written_tables = export_result_tables_csv(result, tables_dir)
    assert set(written_tables) == {"measurements", "empty"}
    for name, path in written_tables.items():
        assert path.parent == tables_dir
        assert path.name == f"{name}.csv"
        loaded = load_table_csv(path)
        original = result.table(name)
        assert original is not None
        assert loaded.name == original.name
        assert loaded.columns == original.columns
        assert loaded.rows == original.rows

    trajectories_dir = tmp_path / "csv" / "trajectories"
    written_trajectories = export_result_trajectories_csv(result, trajectories_dir)
    assert set(written_trajectories) == {"queue"}
    for name, path in written_trajectories.items():
        assert path.parent == trajectories_dir
        loaded_trajectory = load_trajectory_csv(path, unit="jobs", description="Queue length")
        assert loaded_trajectory == result.trajectory(name)

    with pytest.raises(FileNotFoundError):
        load_result_json(tmp_path / "missing.json")
