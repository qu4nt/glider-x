"""Acceptance tests for GLIDER Examples 3 and 5: queue recording."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any, cast

import pytest

from examples.queue_file import (
    QUEUE_SAMPLES_TABLE,
    QueueFileParameters,
)
from examples.queue_file import build_model as build_file_model
from examples.queue_file import run_example as run_file_example
from examples.queue_graph import (
    QUEUE_LENGTH_TRAJECTORY,
    QUEUE_MEAN_REFERENCE_TRAJECTORY,
    QUEUE_REFERENCE_MEAN_METRIC,
    QUEUE_STATISTICAL_MEAN_TRAJECTORY,
    QueueGraphParameters,
)
from examples.queue_graph import build_model as build_graph_model
from examples.queue_graph import run_example as run_graph_example
from gliderx import AuthoringError, SimulationResult
from gliderx.cli import main
from gliderx.kernel import ExitEvent, ListEvent
from gliderx.reporting import (
    export_table_csv,
    export_trajectory_csv,
    load_table_csv,
    load_trajectory_csv,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GRAPH_EXAMPLE_PATH = REPO_ROOT / "examples" / "queue_graph.py"
FILE_EXAMPLE_PATH = REPO_ROOT / "examples" / "queue_file.py"


class EventRecorder:
    """Collect documented queue/exit event times for trajectory checks."""

    def __init__(self) -> None:
        self.list_times: set[float] = set()
        self.exit_times: set[float] = set()

    def on_event(self, event: Any) -> None:
        if isinstance(event, ListEvent) and event.list_name == "EL_teller":
            self.list_times.add(event.time)
        elif isinstance(event, ExitEvent):
            self.exit_times.add(event.time)

    @property
    def event_times(self) -> set[float]:
        return self.list_times | self.exit_times


def test_queue_parameters_preserve_legacy_defaults_and_validate() -> None:
    graph_params = QueueGraphParameters()
    assert graph_params.mean_interarrival == 4.0
    assert graph_params.mean_service == 3.8
    assert graph_params.horizon == 50000.0
    assert graph_params.traffic_intensity == pytest.approx(0.95)
    assert graph_params.theoretical_mean == pytest.approx(20.0)

    file_params = QueueFileParameters()
    assert file_params.mean_interarrival == 4.0
    assert file_params.mean_service == 3.8
    assert file_params.horizon == 300.0

    for kwargs, message in (
        ({"mean_interarrival": 0.0}, "mean_interarrival"),
        ({"mean_interarrival": -1.0}, "mean_interarrival"),
        ({"mean_service": 0.0}, "mean_service"),
        ({"horizon": 0.0}, "horizon"),
        ({"mean_service": 4.0}, "stable"),
        ({"mean_service": 5.0}, "stable"),
        ({"mean_interarrival": cast("Any", True)}, "mean_interarrival"),
    ):
        with pytest.raises(AuthoringError, match=message):
            QueueGraphParameters(**kwargs)

    for kwargs, message in (
        ({"mean_interarrival": 0.0}, "mean_interarrival"),
        ({"mean_service": -1.0}, "mean_service"),
        ({"horizon": 0.0}, "horizon"),
        ({"mean_service": float("nan")}, "mean_service"),
    ):
        with pytest.raises(AuthoringError, match=message):
            QueueFileParameters(**kwargs)


def test_example3_default_seeded_regression_and_reference_outputs() -> None:
    result = run_graph_example(seed=42)
    values = result.metric_values()

    assert values["simulation.end_time"] == 50000.0
    assert values["result.reported_at"] == 50000.0
    assert values["arrivals.generated"] == 12620
    assert values["exit.exit.count"] == 12593
    assert values["queue.EL_teller.length.final"] == 26
    assert values["queue.IL_teller.length.final"] == 1
    assert values["queue.EL_teller.length.peak"] == 71
    assert values["arrivals.generated"] == (
        cast("int", values["exit.exit.count"])
        + cast("int", values["queue.EL_teller.length.final"])
        + cast("int", values["queue.IL_teller.length.final"])
    )

    reference_mean = cast("float", values[QUEUE_REFERENCE_MEAN_METRIC])
    observed_mean = cast("float", values["queue.EL_teller.length.mean"])
    assert reference_mean == pytest.approx(20.0)
    assert observed_mean == pytest.approx(15.5576, abs=0.001)
    assert 0.0 < observed_mean < reference_mean

    queue = result.trajectory(QUEUE_LENGTH_TRAJECTORY)
    reference = result.trajectory(QUEUE_MEAN_REFERENCE_TRAJECTORY)
    statistical = result.trajectory(QUEUE_STATISTICAL_MEAN_TRAJECTORY)
    assert queue is not None
    assert reference is not None
    assert statistical is not None

    assert len(queue.times) == 25213
    assert queue.times[0] == 0.0
    assert queue.values[0] == 0.0
    assert queue.values[-1] == 26.0
    assert min(queue.values) == 0.0
    assert max(queue.values) == float(values["queue.EL_teller.length.peak"])
    assert all(a <= b for a, b in zip(queue.times, queue.times[1:], strict=False))

    assert reference.times == queue.times
    assert reference.values == pytest.approx(tuple(reference_mean for _ in queue.values))

    assert len(statistical.times) == len(queue.times) - 1
    assert statistical.times[0] > 0.0
    assert all(a <= b for a, b in zip(statistical.times, statistical.times[1:], strict=False))
    assert statistical.values[-1] == pytest.approx(observed_mean, abs=0.01)
    assert min(statistical.values) >= 0.0


def test_example3_samples_only_at_events_and_changes_follow_queue_events() -> None:
    params = QueueGraphParameters(horizon=2000.0)
    recorder = EventRecorder()
    result = build_graph_model(params).run(
        seed=7,
        until=params.horizon,
        observers=[recorder],
    )
    queue = result.trajectory(QUEUE_LENGTH_TRAJECTORY)
    assert queue is not None

    assert len(recorder.event_times) > 0
    assert set(queue.times) <= recorder.event_times
    assert queue.times[0] == 0.0
    assert queue.values[0] == 0.0

    changed_times = {
        queue.times[index]
        for index in range(1, len(queue.times))
        if queue.values[index] != queue.values[index - 1]
    }
    assert changed_times
    assert changed_times <= recorder.event_times

    values = result.metric_values()
    assert len(queue.times) == (
        cast("int", values["arrivals.generated"]) + cast("int", values["exit.exit.count"])
    )


def test_example3_seeded_reproducibility_parameter_sensitivity_and_export(
    tmp_path: Path,
) -> None:
    high_params = QueueGraphParameters(horizon=2000.0)
    high = build_graph_model(high_params)
    first = high.run(seed=42, until=high_params.horizon)
    second = high.run(seed=42, until=high_params.horizon)
    different = high.run(seed=43, until=high_params.horizon)
    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()

    low_params = QueueGraphParameters(mean_interarrival=8.0, horizon=2000.0)
    low = build_graph_model(low_params).run(seed=42, until=low_params.horizon)
    high_values = first.metric_values()
    low_values = low.metric_values()
    assert low_params.theoretical_mean == pytest.approx(1.0 / (1.0 - 3.8 / 8.0))
    assert cast("float", low_values[QUEUE_REFERENCE_MEAN_METRIC]) == pytest.approx(
        low_params.theoretical_mean
    )
    assert cast("int", low_values["arrivals.generated"]) < cast(
        "int", high_values["arrivals.generated"]
    )
    assert cast("float", low_values["queue.EL_teller.length.mean"]) < cast(
        "float", high_values["queue.EL_teller.length.mean"]
    )
    assert cast("int", low_values["queue.EL_teller.length.peak"]) < cast(
        "int", high_values["queue.EL_teller.length.peak"]
    )
    low_reference = low.trajectory(QUEUE_MEAN_REFERENCE_TRAJECTORY)
    assert low_reference is not None
    assert low_reference.values == pytest.approx(
        tuple(low_params.theoretical_mean for _ in low_reference.values)
    )

    queue = first.trajectory(QUEUE_LENGTH_TRAJECTORY)
    assert queue is not None
    csv_path = tmp_path / "queue_length.csv"
    assert export_trajectory_csv(queue, csv_path) == queue.to_csv()
    assert csv_path.read_text(encoding="utf-8").splitlines()[0] == "time,value"
    loaded = load_trajectory_csv(
        csv_path,
        name=queue.name,
        unit=queue.unit,
        description=queue.description,
    )
    assert loaded == queue
    assert SimulationResult.from_json(first.to_json()) == first


def test_example5_default_seeded_regression_and_table() -> None:
    result = run_file_example(seed=42)
    values = result.metric_values()

    assert values["simulation.end_time"] == 300.0
    assert values["result.reported_at"] == 300.0
    assert values["arrivals.generated"] == 72
    assert values["exit.exit.count"] == 71
    assert values["queue.EL_teller.length.final"] == 0
    assert values["queue.IL_teller.length.final"] == 1
    assert values["queue.EL_teller.length.peak"] == 10
    assert cast("int", values["arrivals.generated"]) == (
        cast("int", values["exit.exit.count"])
        + cast("int", values["queue.EL_teller.length.final"])
        + cast("int", values["queue.IL_teller.length.final"])
    )
    assert cast("float", values["queue.EL_teller.length.mean"]) == pytest.approx(3.0099008841407136)

    table = result.table(QUEUE_SAMPLES_TABLE)
    assert table is not None
    assert table.columns == ("time", "queue_length")
    assert table.row_count == 143
    assert table.row_count == (
        cast("int", values["arrivals.generated"]) + cast("int", values["exit.exit.count"])
    )
    assert table.rows[0] == (0.0, 0.0)
    times = tuple(cast("float", row[0]) for row in table.rows)
    lengths = tuple(cast("float", row[1]) for row in table.rows)
    assert all(a <= b for a, b in itertools.pairwise(times))
    assert all(length >= 0.0 for length in lengths)
    assert max(lengths) == float(values["queue.EL_teller.length.peak"])


def test_example5_samples_only_at_events_and_is_reproducible(tmp_path: Path) -> None:
    params = QueueFileParameters()
    model = build_file_model(params)
    recorder = EventRecorder()
    result = model.run(
        seed=42,
        until=params.horizon,
        observers=[recorder],
    )
    table = result.table(QUEUE_SAMPLES_TABLE)
    assert table is not None
    sample_times = {cast("float", row[0]) for row in table.rows}
    assert len(recorder.event_times) > 0
    assert sample_times <= recorder.event_times
    changed_times = {
        cast("float", table.rows[index][0])
        for index in range(1, len(table.rows))
        if table.rows[index][1] != table.rows[index - 1][1]
    }
    assert changed_times
    assert changed_times <= recorder.event_times

    same = model.run(seed=42, until=params.horizon)
    different = model.run(seed=43, until=params.horizon)
    assert same.to_dict() == result.to_dict()
    assert different.to_dict() != result.to_dict()

    csv_path = tmp_path / "queue_samples.csv"
    assert export_table_csv(table, csv_path) == table.to_csv()
    assert csv_path.read_text(encoding="utf-8").splitlines()[0] == "time,queue_length"
    loaded = load_table_csv(
        csv_path,
        name=table.name,
        description=table.description,
    )
    assert loaded == table
    assert SimulationResult.from_json(result.to_json()) == result


def test_example5_parameter_sensitivity_moves_records_and_statistics() -> None:
    high_params = QueueFileParameters()
    low_params = QueueFileParameters(mean_interarrival=8.0)
    high = build_file_model(high_params).run(seed=42, until=high_params.horizon)
    low = build_file_model(low_params).run(seed=42, until=low_params.horizon)
    high_values = high.metric_values()
    low_values = low.metric_values()
    high_table = high.table(QUEUE_SAMPLES_TABLE)
    low_table = low.table(QUEUE_SAMPLES_TABLE)
    assert high_table is not None
    assert low_table is not None

    assert cast("int", low_values["arrivals.generated"]) < cast(
        "int", high_values["arrivals.generated"]
    )
    assert cast("float", low_values["queue.EL_teller.length.mean"]) < cast(
        "float", high_values["queue.EL_teller.length.mean"]
    )
    assert cast("int", low_values["queue.EL_teller.length.peak"]) < cast(
        "int", high_values["queue.EL_teller.length.peak"]
    )
    assert low_table.row_count < high_table.row_count


def test_queue_examples_cli_validate_run_and_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["validate", str(GRAPH_EXAMPLE_PATH)]) == 0
    assert "queue_graph" in capsys.readouterr().out
    assert main(["validate", str(FILE_EXAMPLE_PATH)]) == 0
    assert "queue_file" in capsys.readouterr().out

    graph_exports = tmp_path / "graph"
    assert (
        main(
            [
                "run",
                str(GRAPH_EXAMPLE_PATH),
                "--seed",
                "42",
                "--until",
                "500",
                "--json",
                "--export-csv",
                str(graph_exports),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    graph_data: dict[str, Any] = json.loads(captured.out)
    assert graph_data["metadata"] == {"model": "queue_graph", "seed": 42}
    assert graph_data["metrics"]["simulation.end_time"]["value"] == 500.0
    assert graph_data["metrics"][QUEUE_REFERENCE_MEAN_METRIC]["value"] == pytest.approx(20.0)
    assert set(graph_data["trajectories"]) == {
        QUEUE_LENGTH_TRAJECTORY,
        QUEUE_MEAN_REFERENCE_TRAJECTORY,
        QUEUE_STATISTICAL_MEAN_TRAJECTORY,
    }
    queue_csv = graph_exports / "trajectories" / f"{QUEUE_LENGTH_TRAJECTORY}.csv"
    assert queue_csv.exists()
    loaded_queue = load_trajectory_csv(queue_csv, name=QUEUE_LENGTH_TRAJECTORY, unit="clients")
    assert len(loaded_queue.times) == len(
        graph_data["trajectories"][QUEUE_LENGTH_TRAJECTORY]["times"]
    )

    file_exports = tmp_path / "file"
    assert (
        main(
            [
                "run",
                str(FILE_EXAMPLE_PATH),
                "--seed",
                "42",
                "--json",
                "--export-csv",
                str(file_exports),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    file_data: dict[str, Any] = json.loads(captured.out)
    assert file_data["metadata"] == {"model": "queue_file", "seed": 42}
    assert file_data["metrics"]["simulation.end_time"]["value"] == 300.0
    assert file_data["metrics"]["result.reported_at"]["value"] == 300.0
    assert file_data["tables"][QUEUE_SAMPLES_TABLE]["columns"] == ["time", "queue_length"]
    assert len(file_data["tables"][QUEUE_SAMPLES_TABLE]["rows"]) == 143
    table_csv = file_exports / "tables" / f"{QUEUE_SAMPLES_TABLE}.csv"
    assert table_csv.exists()
    loaded_table = load_table_csv(table_csv, name=QUEUE_SAMPLES_TABLE)
    assert loaded_table.row_count == 143
