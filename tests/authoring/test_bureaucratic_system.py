"""Acceptance tests for GLIDER Example 2: Bureaucratic System."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any, cast

import pytest

from examples.bureaucratic_system import (
    ARRIVALS_COUNT_METRIC,
    EXIT_RECORDS_TABLE,
    GATE_EVENTS_TABLE,
    REJECTED_COUNT_METRIC,
    BureaucraticParameters,
    Person,
)
from examples.bureaucratic_system import build_model as build_bureaucratic_model
from examples.bureaucratic_system import run_example as run_bureaucratic_example
from gliderx import AuthoringError, SimulationResult
from gliderx.cli import main
from gliderx.reporting import load_table_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_PATH = REPO_ROOT / "examples" / "bureaucratic_system.py"


def _metric_float(result: SimulationResult, name: str) -> float:
    return cast("float", result.value(name))


def _metric_int(result: SimulationResult, name: str) -> int:
    return cast("int", result.value(name))


def test_bureaucratic_parameters_preserve_defaults_and_validate() -> None:
    params = BureaucraticParameters()
    assert params.interarrival == 20.0
    assert params.rejection_probability == 0.2
    assert params.horizon == 1000.0
    assert params.gate_first_opening == 310.0
    assert params.gate_toggle_interval == 100.0
    assert params.mean_wait == (40.0, 39.0, 12.0, 62.0)
    assert params.std_dev_wait == (4.0, 5.0, 3.0, 12.0)
    assert all(isinstance(value, float) for value in params.mean_wait)
    assert all(isinstance(value, float) for value in params.std_dev_wait)

    normalized = BureaucraticParameters(
        mean_wait=(1, 2, 3, 4),
        std_dev_wait=(0, 0, 0, 0),
    )
    assert normalized.mean_wait == (1.0, 2.0, 3.0, 4.0)
    assert normalized.std_dev_wait == (0.0, 0.0, 0.0, 0.0)

    assert Person.message_type == "person"
    person = Person(person_type=4)
    assert person.person_type == 4
    assert person.rejected is False

    for kwargs, message in (
        ({"interarrival": 0.0}, "interarrival"),
        ({"rejection_probability": -0.1}, "rejection_probability"),
        ({"rejection_probability": 1.1}, "rejection_probability"),
        ({"horizon": 0.0}, "horizon"),
        ({"gate_first_opening": 0.0}, "gate_first_opening"),
        ({"gate_toggle_interval": 0.0}, "gate_toggle_interval"),
        ({"mean_wait": (1.0, 2.0, 3.0)}, "mean_wait"),
        ({"mean_wait": (1.0, 2.0, 3.0, 0.0)}, "mean_wait"),
        ({"mean_wait": (1.0, 2.0, 3.0, -1.0)}, "mean_wait"),
        ({"std_dev_wait": (1.0, 2.0, 3.0)}, "std_dev_wait"),
        ({"std_dev_wait": (1.0, 2.0, 3.0, -1.0)}, "std_dev_wait"),
        ({"interarrival": cast("Any", True)}, "interarrival"),
        ({"rejection_probability": cast("Any", True)}, "rejection_probability"),
    ):
        with pytest.raises(AuthoringError, match=message):
            BureaucraticParameters(**kwargs)


def test_bureaucratic_default_seeded_regression_invariants_and_outputs() -> None:
    result = run_bureaucratic_example(seed=42)
    values = result.metric_values()

    assert values["simulation.end_time"] == 1000.0
    assert values["result.reported_at"] == 1000.0
    assert values[ARRIVALS_COUNT_METRIC] == 51
    assert values[REJECTED_COUNT_METRIC] == 2
    assert values["exit.exit.count"] == 21
    assert values["resource.bureau.admitted"] == 20
    assert values["resource.bureau.departed"] == 19
    assert values["resource.bureau.active"] == 1
    assert values["queue.EL_bureau.length.final"] == 29
    assert values["queue.EL_bureau.length.peak"] == 29

    gate_entries = [cast("int", values[f"queue.EL_gates_{index}.entries"]) for index in range(1, 5)]
    gate_peaks = [
        cast("float", values[f"queue.EL_gates_{index}.length.peak"]) for index in range(1, 5)
    ]
    assert gate_entries == [7, 17, 14, 11]
    assert gate_peaks == [5.0, 4.0, 5.0, 2.0]
    assert all(values[f"queue.EL_gates_{index}.length.final"] == 0 for index in range(1, 5))

    generated = cast("int", values[ARRIVALS_COUNT_METRIC])
    rejected = cast("int", values[REJECTED_COUNT_METRIC])
    exits = cast("int", values["exit.exit.count"])
    active = cast("int", values["resource.bureau.active"])
    waiting = sum(
        cast("int", values[f"queue.EL_gates_{index}.length.final"]) for index in range(1, 5)
    )
    bureau_waiting = cast("int", values["queue.EL_bureau.length.final"])
    assert generated == exits + waiting + bureau_waiting + active
    assert generated == rejected + sum(gate_entries)
    assert exits == rejected + cast("int", values["resource.bureau.departed"])
    assert values["resource.bureau.admitted"] == (
        values["resource.bureau.departed"] + values["resource.bureau.active"]
    )

    table = result.table(EXIT_RECORDS_TABLE)
    assert table is not None
    assert table.columns == ("exit_time", "person_type", "time_in_system", "rejected")
    assert table.row_count == exits
    exit_times = tuple(cast("float", row[0]) for row in table.rows)
    types = tuple(cast("int", row[1]) for row in table.rows)
    sojourns = tuple(cast("float", row[2]) for row in table.rows)
    rejected_flags = tuple(cast("bool", row[3]) for row in table.rows)
    assert all(a <= b for a, b in itertools.pairwise(exit_times))
    assert all(1 <= person_type <= 4 for person_type in types)
    assert all(sojourn >= 0.0 for sojourn in sojourns)
    rejected_rows = [row for row in table.rows if cast("bool", row[3])]
    assert rejected_rows == [(820.0, 4, 0.0, True), (840.0, 4, 0.0, True)]
    assert sum(rejected_flags) == rejected
    assert sum(sojourns) / len(sojourns) == pytest.approx(
        _metric_float(result, "exit.exit.sojourn.mean")
    )

    report = result.format_text(title="Bureaucratic System")
    assert "arrivals.generated = 51" in report
    assert "rejected.count = 2" in report
    assert "exit_records" in report
    assert "gate_events" in report


def test_bureaucratic_gate_schedule_and_independent_indexed_collections() -> None:
    model = build_bureaucratic_model()
    gates = [node for node in model.nodes if node.collection == "gates"]
    lines = [node for node in model.nodes if node.collection == "inspec"]
    assert [node.index for node in gates] == [1, 2, 3, 4]
    assert [node.index for node in lines] == [1, 2, 3, 4]
    assert [node.name for node in gates] == ["gates_1", "gates_2", "gates_3", "gates_4"]
    assert [node.name for node in lines] == ["inspec_1", "inspec_2", "inspec_3", "inspec_4"]
    assert len({cast("Any", node).entry_list for node in gates}) == 4
    assert len({cast("Any", node).entry_list for node in lines}) == 4
    assert len({cast("Any", node).internal_list for node in lines}) == 4

    result = run_bureaucratic_example(seed=42)
    gate_events = result.table(GATE_EVENTS_TABLE)
    assert gate_events is not None
    assert gate_events.columns == ("time", "gate", "is_open", "queued")
    assert gate_events.row_count == 28
    for gate in range(1, 5):
        rows = [row for row in gate_events.rows if row[1] == gate]
        assert [row[0] for row in rows] == [
            310.0,
            410.0,
            510.0,
            610.0,
            710.0,
            810.0,
            910.0,
        ]
        assert [row[2] for row in rows] == [
            True,
            False,
            True,
            False,
            True,
            False,
            True,
        ]
        assert rows[0][3] == [5, 4, 5, 2][gate - 1]
        assert all(row[3] == 0 for row in rows if row[2] is False)

    for index in range(1, 5):
        assert result.metric(f"queue.EL_gates_{index}.entries") is not None
        assert result.metric(f"queue.EL_gates_{index}.wait.mean") is not None


def test_bureaucratic_closed_gate_scan_holds_and_release_follows_type_order() -> None:
    deterministic = BureaucraticParameters(
        interarrival=1.0,
        rejection_probability=0.0,
        horizon=4.0,
        gate_first_opening=5.0,
        gate_toggle_interval=10.0,
        mean_wait=(0.1, 0.1, 0.1, 0.1),
        std_dev_wait=(0.0, 0.0, 0.0, 0.0),
    )
    closed = build_bureaucratic_model(deterministic).run(seed=1, until=4.0)
    assert closed.value(ARRIVALS_COUNT_METRIC) == 5
    assert closed.value("exit.exit.count") == 0
    assert closed.value("queue.EL_bureau.length.final") == 0
    assert (
        sum(
            cast("int", closed.value(f"queue.EL_gates_{index}.length.final"))
            for index in range(1, 5)
        )
        == 5
    )
    assert closed.table(GATE_EVENTS_TABLE) is not None
    assert closed.table(GATE_EVENTS_TABLE).row_count == 0

    opened_params = BureaucraticParameters(
        interarrival=1.0,
        rejection_probability=0.0,
        horizon=40.0,
        gate_first_opening=5.0,
        gate_toggle_interval=10.0,
        mean_wait=(0.1, 0.1, 0.1, 0.1),
        std_dev_wait=(0.0, 0.0, 0.0, 0.0),
    )
    opened = build_bureaucratic_model(opened_params).run(seed=1, until=40.0)
    gate_events = opened.table(GATE_EVENTS_TABLE)
    exits = opened.table(EXIT_RECORDS_TABLE)
    assert gate_events is not None
    assert exits is not None
    first_open = [row for row in gate_events.rows if row[0] == 5.0]
    assert [row[1] for row in first_open] == [1, 2, 3, 4]
    assert all(row[2] is True for row in first_open)
    queued_at_open = sum(cast("int", row[3]) for row in first_open)
    assert queued_at_open == 5
    assert all(row[2] is False for row in gate_events.rows if row[0] == 15.0)

    served_types = [cast("int", row[1]) for row in exits.rows if row[3] is False]
    first_batch_types = served_types[:queued_at_open]
    assert first_batch_types == [1, 1, 2, 3, 4]
    assert first_batch_types == sorted(first_batch_types)


def test_bureaucratic_rejection_boundaries_and_statistical_rate() -> None:
    never = run_bureaucratic_example(BureaucraticParameters(rejection_probability=0.0), seed=42)
    assert never.value(REJECTED_COUNT_METRIC) == 0
    assert cast("int", never.value("queue.EL_gates_4.entries")) > 0
    never_records = never.table(EXIT_RECORDS_TABLE)
    assert never_records is not None
    assert all(row[3] is False for row in never_records.rows)

    always = run_bureaucratic_example(BureaucraticParameters(rejection_probability=1.0), seed=42)
    assert always.value(REJECTED_COUNT_METRIC) == 13
    assert always.value("queue.EL_gates_4.entries") == 0
    assert always.value("exit.exit.count") == 34
    always_records = always.table(EXIT_RECORDS_TABLE)
    assert always_records is not None
    rejected_rows = [row for row in always_records.rows if row[3] is True]
    assert len(rejected_rows) == 13
    assert all(row[1] == 4 and row[2] == 0.0 for row in rejected_rows)
    assert sum(
        cast("int", always.value(f"queue.EL_gates_{index}.entries")) for index in range(1, 5)
    ) + 13 == always.value(ARRIVALS_COUNT_METRIC)

    long_run = run_bureaucratic_example(
        BureaucraticParameters(horizon=20000.0),
        seed=1,
    )
    rejected = _metric_int(long_run, REJECTED_COUNT_METRIC)
    type_4_total = _metric_int(long_run, "queue.EL_gates_4.entries") + rejected
    assert type_4_total > 200
    assert rejected / type_4_total == pytest.approx(0.2, abs=0.05)


def test_bureaucratic_seeded_reproducibility_and_cli_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = build_bureaucratic_model()
    first = model.run(seed=42, until=1000.0)
    second = model.run(seed=42, until=1000.0)
    different = model.run(seed=43, until=1000.0)
    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()
    assert SimulationResult.from_json(first.to_json()) == first

    assert main(["validate", str(EXAMPLE_PATH)]) == 0
    captured = capsys.readouterr()
    assert "bureaucratic_system" in captured.out

    export_dir = tmp_path / "example2"
    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "42",
                "--json",
                "--export-csv",
                str(export_dir),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    data: dict[str, Any] = json.loads(captured.out)
    assert data["metadata"] == {"model": "bureaucratic_system", "seed": 42}
    assert data["metrics"]["simulation.end_time"]["value"] == 1000.0
    assert data["metrics"]["result.reported_at"]["value"] == 1000.0
    assert data["metrics"][ARRIVALS_COUNT_METRIC]["value"] == 51
    assert data["metrics"][REJECTED_COUNT_METRIC]["value"] == 2
    assert data["tables"][EXIT_RECORDS_TABLE]["columns"] == [
        "exit_time",
        "person_type",
        "time_in_system",
        "rejected",
    ]
    assert len(data["tables"][EXIT_RECORDS_TABLE]["rows"]) == 21
    assert len(data["tables"][GATE_EVENTS_TABLE]["rows"]) == 28

    exits_csv = export_dir / "tables" / f"{EXIT_RECORDS_TABLE}.csv"
    gates_csv = export_dir / "tables" / f"{GATE_EVENTS_TABLE}.csv"
    assert exits_csv.exists()
    assert gates_csv.exists()
    loaded_exits = load_table_csv(exits_csv, name=EXIT_RECORDS_TABLE)
    loaded_gates = load_table_csv(gates_csv, name=GATE_EVENTS_TABLE)
    assert loaded_exits.columns == ("exit_time", "person_type", "time_in_system", "rejected")
    assert loaded_exits.row_count == 21
    assert loaded_gates.columns == ("time", "gate", "is_open", "queued")
    assert loaded_gates.row_count == 28
