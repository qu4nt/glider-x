"""Acceptance tests for GLIDER Example 7: System with Three Queues."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Any, cast

import pytest

from examples.three_queues import (
    ABANDONED_COUNT_METRIC,
    ARRIVAL_COLUMNS,
    ARRIVALS_TABLE,
    EXIT_RECORD_COLUMNS,
    EXIT_RECORDS_TABLE,
    FTB_CURVE,
    FTB_POINTS,
    HORIZON_INPUT,
    LEGACY_STREAM_SEED,
    TBA_BASE_INPUT,
    TBA_FINAL_METRIC,
    TBA_GROWTH_INPUT,
    TBA_TRAJECTORY,
    TBB_BASE_INPUT,
    TBB_FINAL_METRIC,
    TBB_GROWTH_INPUT,
    TBB_TRAJECTORY,
    TIME_IN_SYSTEM_TABLE,
    Person,
    PersonType,
    ThreeQueuesParameters,
    build_model,
    person_priority,
    run_example,
)
from gliderx import AuthoringError, FrequencyTable, SimulationResult
from gliderx.cli import main
from gliderx.kernel import CurveDomainError, ListEvent, ListEventKind, RandomStreams
from gliderx.reporting import load_table_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_PATH = REPO_ROOT / "examples" / "three_queues.py"

DOWNSTREAM_GATE_LISTS = ("EL_d12", "EL_qb1", "IL_qb1", "EL_qb2", "IL_qb2")
TRACKED_LISTS = ("IL_qg", *DOWNSTREAM_GATE_LISTS)
MAP_LISTS = (
    "EL_qa",
    "IL_qa",
    "IL_wa",
    "EL_dab",
    "EL_qg",
    "IL_qg",
    "EL_d12",
    "EL_qb1",
    "IL_qb1",
    "EL_qb2",
    "IL_qb2",
    "IL_wb1",
    "IL_wb2",
    "EL_exit",
)
DEFAULT_INPUTS = {
    HORIZON_INPUT: 400.0,
    TBA_BASE_INPUT: 3.0,
    TBA_GROWTH_INPUT: 0.02,
    TBB_BASE_INPUT: 3.5,
    TBB_GROWTH_INPUT: 0.01,
}
DEFAULT_FREQ_COUNTS = (0, 11, 7, 6, 23, 33, 24, 12, 12, 3, 0, 0, 0, 0, 0, 0, 0)


class GateAndRoutingObserver:
    """Observe gate cap, wakeups, and D12 decisions from kernel list events."""

    def __init__(self, gate_limit: int) -> None:
        self.gate_limit = gate_limit
        self.lengths = {name: 0 for name in TRACKED_LISTS}
        self.max_downstream = 0
        self.gate_admissions: list[tuple[float, int]] = []
        self.blocked_states: list[tuple[float, int, int]] = []
        self.qb_routes: list[tuple[float, str, int, int]] = []
        self.tie_routes: list[tuple[float, str, int]] = []

    def downstream_total(self) -> int:
        return sum(self.lengths[name] for name in DOWNSTREAM_GATE_LISTS)

    def on_event(self, event: Any) -> None:
        if not isinstance(event, ListEvent) or event.list_name not in self.lengths:
            return
        name = event.list_name
        pre_qb1 = self.lengths["EL_qb1"] + self.lengths["IL_qb1"]
        pre_qb2 = self.lengths["EL_qb2"] + self.lengths["IL_qb2"]
        if event.kind is ListEventKind.EXITED and name == "IL_qg":
            self.gate_admissions.append((event.time, self.downstream_total()))
        if event.kind is ListEventKind.ENTERED and name in ("EL_qb1", "EL_qb2"):
            self.qb_routes.append((event.time, name, pre_qb1, pre_qb2))
            if pre_qb1 == pre_qb2:
                self.tie_routes.append((event.time, name, pre_qb1))
        self.lengths[name] = event.length_after
        downstream = self.downstream_total()
        self.max_downstream = max(self.max_downstream, downstream)
        if self.lengths["IL_qg"] > 0 and downstream >= self.gate_limit:
            self.blocked_states.append((event.time, self.lengths["IL_qg"], downstream))


def _metric_int(result: SimulationResult, name: str) -> int:
    return cast("int", result.value(name))


def _metric_float(result: SimulationResult, name: str) -> float:
    return cast("float", result.value(name))


def test_three_queues_parameters_defaults_validation_and_legacy_order() -> None:
    params = ThreeQueuesParameters()
    assert params.horizon == 400.0
    assert params.tba_base == 3.0
    assert params.tba_growth == 0.02
    assert params.tbb_base == 3.5
    assert params.tbb_growth == 0.01
    assert params.ftb_points == FTB_POINTS
    assert params.table_start == 0.0
    assert params.table_width == 10.0
    assert params.table_intervals == 15
    assert params.service_a == 4.0
    assert params.service_b_after_a == 5.0
    assert params.service_b_direct == 8.0
    assert params.service_variation == 0.1
    assert params.abandonment_probability == 0.2
    assert params.gate_limit == 10
    assert params.first_inb_arrival == 0.2
    assert LEGACY_STREAM_SEED == 29871
    assert all(isinstance(value, float) for value in params.ftb_points[0])

    normalized = ThreeQueuesParameters(
        horizon=100,
        tba_base=5,
        tbb_base=4,
        table_start=1,
        table_intervals=5,
        gate_limit=3,
    )
    assert normalized.horizon == 100.0
    assert normalized.tba_base == 5.0
    assert normalized.tbb_base == 4.0
    assert normalized.table_start == 1.0
    assert normalized.table_intervals == 5
    assert normalized.gate_limit == 3

    invalid_cases: tuple[tuple[dict[str, Any], str], ...] = (
        ({"horizon": 0.0}, "horizon"),
        ({"horizon": -1.0}, "horizon"),
        ({"horizon": float("nan")}, "horizon"),
        ({"horizon": float("inf")}, "horizon"),
        ({"horizon": True}, "horizon"),
        ({"tba_base": 0.0}, "tba_base"),
        ({"tba_base": -1.0}, "tba_base"),
        ({"tba_base": True}, "tba_base"),
        ({"tba_growth": -0.01}, "tba_growth"),
        ({"tba_growth": True}, "tba_growth"),
        ({"tbb_base": 0.0}, "tbb_base"),
        ({"tbb_base": float("inf")}, "tbb_base"),
        ({"tbb_growth": -0.01}, "tbb_growth"),
        ({"table_start": float("nan")}, "table_start"),
        ({"table_start": True}, "table_start"),
        ({"table_width": 0.0}, "table_width"),
        ({"table_width": -10.0}, "table_width"),
        ({"table_width": True}, "table_width"),
        ({"table_intervals": 0}, "table_intervals"),
        ({"table_intervals": -1}, "table_intervals"),
        ({"table_intervals": 1.5}, "table_intervals"),
        ({"table_intervals": True}, "table_intervals"),
        ({"service_a": 0.0}, "service_a"),
        ({"service_b_after_a": 0.0}, "service_b_after_a"),
        ({"service_b_direct": 0.0}, "service_b_direct"),
        ({"service_a": -1.0}, "service_a"),
        ({"service_variation": -0.1}, "service_variation"),
        ({"service_variation": 1.1}, "service_variation"),
        ({"service_variation": True}, "service_variation"),
        ({"abandonment_probability": -0.1}, "abandonment_probability"),
        ({"abandonment_probability": 1.1}, "abandonment_probability"),
        ({"abandonment_probability": True}, "abandonment_probability"),
        ({"gate_limit": 0}, "gate_limit"),
        ({"gate_limit": -1}, "gate_limit"),
        ({"gate_limit": 1.5}, "gate_limit"),
        ({"gate_limit": True}, "gate_limit"),
        ({"first_inb_arrival": -0.1}, "first_inb_arrival"),
        ({"first_inb_arrival": True}, "first_inb_arrival"),
    )
    for kwargs, message in invalid_cases:
        with pytest.raises(AuthoringError, match=message):
            ThreeQueuesParameters(**kwargs)

    with pytest.raises(AuthoringError, match="at least two points"):
        build_model(ThreeQueuesParameters(ftb_points=((0.0, 0.2),)))
    with pytest.raises(AuthoringError, match="strictly increasing"):
        build_model(
            ThreeQueuesParameters(
                ftb_points=((0.0, -0.2), (0.0, 0.2)),
            )
        )


def test_three_queues_message_curve_table_and_priority_ready_structure() -> None:
    assert PersonType.names() == ("TYPA", "TYPB")
    assert PersonType.values() == (1, 2)
    assert Person.message_type == "person"
    assert Person.message_schema().get_field("priority") is not None
    person = Person(person_type=PersonType.TYPA, priority=4, ta=4.0, tb=5.0)
    assert person.person_type is PersonType.TYPA
    assert person.priority == 4
    assert person.ta == 4.0
    assert person.tb == 5.0
    assert person.payload == {"person_type": 1, "priority": 4, "tb": 5.0, "ta": 4.0}
    assert person_priority(person) == 4
    direct_b = Person(person_type=PersonType.TYPB, priority=3, tb=8.0)
    assert direct_b.ta == 0.0
    assert direct_b.person_type is PersonType.TYPB
    assert direct_b.priority == 3
    assert Person(person_type=2, priority=3, tb=8).person_type is PersonType.TYPB
    with pytest.raises(AuthoringError, match="missing required field 'tb'"):
        Person(person_type=PersonType.TYPA, priority=4)
    for bad_fields in (
        {"person_type": 0, "priority": 3, "tb": 8.0},
        {"person_type": PersonType.TYPA, "priority": True, "tb": 8.0},
        {"person_type": PersonType.TYPA, "priority": 4, "tb": True},
    ):
        with pytest.raises(AuthoringError):
            Person(**bad_fields)

    model = build_model()
    specs = {spec.name: spec for spec in model.curve_specs()}
    assert tuple(specs) == (FTB_CURVE,)
    assert specs[FTB_CURVE].mode.value == "polyg"
    assert specs[FTB_CURVE].points == (
        (0.0, -0.2),
        (0.3, -0.1),
        (0.5, 0.0),
        (0.8, 0.2),
        (1.0, 0.2),
    )
    ftb = model.curve(FTB_CURVE)
    assert ftb.domain == (0.0, 1.0)
    assert ftb.evaluate(0.0) == -0.2
    assert ftb.evaluate(0.15) == pytest.approx(-0.15)
    assert ftb.evaluate(0.5) == 0.0
    assert ftb.evaluate(0.65) == pytest.approx(0.1)
    assert ftb.evaluate(1.0) == 0.2
    with pytest.raises(CurveDomainError):
        ftb.evaluate(1.01)

    table = model.table(TIME_IN_SYSTEM_TABLE)
    assert table.name == "ts"
    assert table.start == 0.0
    assert table.width == 10.0
    assert table.intervals == 15
    assert table.end == 150.0
    assert table.edges == tuple(float(index * 10) for index in range(16))
    assert table.counts == (0,) * 17

    # Legacy TTS := 0.0, 15, 10 is start, number of intervals, interval width.
    swapped = build_model(
        ThreeQueuesParameters(
            table_start=0.0,
            table_width=15.0,
            table_intervals=10,
        )
    )
    assert swapped.table("ts").edges == tuple(float(index * 15) for index in range(11))

    nodes = {node.name: cast("Any", node) for node in model.nodes}
    assert nodes["wa"].entry_list == nodes["qa"].internal_list == "IL_qa"
    assert nodes["gate"].entry_list == nodes["qg"].internal_list == "IL_qg"
    assert nodes["wb1"].entry_list == nodes["qb1"].internal_list == "IL_qb1"
    assert nodes["wb2"].entry_list == nodes["qb2"].internal_list == "IL_qb2"
    assert nodes["qg"].discipline == "fifo"
    assert nodes["dab"].entry_list == "EL_dab"
    assert nodes["d12"].entry_list == "EL_d12"

    assert tuple(model.inputs) == (
        HORIZON_INPUT,
        TBA_BASE_INPUT,
        TBA_GROWTH_INPUT,
        TBB_BASE_INPUT,
        TBB_GROWTH_INPUT,
    )
    assert model.resolve_inputs() == DEFAULT_INPUTS
    for definition in model.inputs.values():
        assert definition.description
        assert "legacy" in definition.description
    with pytest.raises(AuthoringError, match="Unknown scenario input"):
        model.resolve_inputs({"unknown": 1})
    with pytest.raises(AuthoringError, match=HORIZON_INPUT):
        model.resolve_inputs({HORIZON_INPUT: 0.0})
    with pytest.raises(AuthoringError, match=TBA_GROWTH_INPUT):
        model.resolve_inputs({TBA_GROWTH_INPUT: -0.1})


def test_three_queues_default_seeded_regression_routes_and_conservation() -> None:
    result = run_example(seed=42)
    values = result.metric_values()

    assert dict(result.metadata) == {
        "model": "three_queues",
        "seed": 42,
        **{f"input.{name}": value for name, value in DEFAULT_INPUTS.items()},
    }
    assert values["simulation.end_time"] == 400.0
    assert values["result.reported_at"] == 400.0

    assert values["ina.generated"] == 69
    assert values["inb.generated"] == 73
    assert values["queue.EL_qa.entries"] == 69
    assert values["resource.wa.admitted"] == 69
    assert values["resource.wa.departed"] == 69
    assert values[ABANDONED_COUNT_METRIC] == 14
    assert values["queue.EL_dab.entries"] == 69
    assert values["queue.EL_qg.entries"] == 128
    assert values["queue.IL_qg.entries"] == 128
    assert values["queue.IL_qg.exits"] == 128
    assert values["queue.EL_d12.entries"] == 128
    assert values["queue.EL_qb1.entries"] == 63
    assert values["queue.EL_qb2.entries"] == 65
    assert values["resource.wb1.admitted"] == 59
    assert values["resource.wb1.departed"] == 58
    assert values["resource.wb1.active"] == 1
    assert values["resource.wb2.admitted"] == 60
    assert values["resource.wb2.departed"] == 59
    assert values["resource.wb2.active"] == 1
    assert values["exit.exit.count"] == 131
    assert values["table.ts.total"] == 131
    assert values[TBA_FINAL_METRIC] == pytest.approx(3.0 + 0.02 * 389.9635842734592)
    assert values[TBB_FINAL_METRIC] == pytest.approx(3.5 + 0.01 * 395.5867433535223)

    generated = _metric_int(result, "ina.generated") + _metric_int(result, "inb.generated")
    exited = _metric_int(result, "exit.exit.count")
    exited_after_a = _metric_int(result, ABANDONED_COUNT_METRIC)
    qg_from_dab = _metric_int(result, "queue.EL_qg.entries") - _metric_int(result, "inb.generated")
    assert generated == 142
    assert exited_after_a + qg_from_dab == _metric_int(result, "resource.wa.departed")
    assert qg_from_dab == 55
    assert _metric_int(result, "queue.EL_qb1.entries") + _metric_int(
        result, "queue.EL_qb2.entries"
    ) == _metric_int(result, "queue.EL_d12.entries")
    assert (
        exited_after_a
        + _metric_int(result, "resource.wb1.departed")
        + _metric_int(result, "resource.wb2.departed")
        == exited
    )

    final_lists = sum(_metric_int(result, f"queue.{name}.length.final") for name in MAP_LISTS)
    assert final_lists == 11
    assert generated == exited + final_lists

    # Shared list owners track the same waiting queues.
    assert values["queue.IL_qa.entries"] == values["resource.wa.admitted"]
    assert values["queue.IL_qb1.entries"] == values["queue.EL_qb1.entries"]
    assert values["queue.IL_qb2.entries"] == values["queue.EL_qb2.entries"]

    report = result.format_text(title="System with Three Queues")
    assert "ina.generated = 69" in report
    assert "abandoned.count = 14" in report
    assert "arrivals" in report
    assert "exit_records" in report
    assert "ts" in report


def test_three_queues_arrival_streams_reconstruct_time_varying_rates() -> None:
    result = run_example(seed=42)
    arrivals = result.table(ARRIVALS_TABLE)
    assert arrivals is not None
    assert arrivals.columns == ARRIVAL_COLUMNS
    assert arrivals.row_count == 142
    rows = arrivals.rows
    assert all(cast("float", row[0]) <= 400.0 for row in rows)
    assert all(cast("float", row[2]) > 0.0 for row in rows)

    for stream_name, base, growth, seed, start in (
        ("ina", 3.0, 0.02, 42, 0.0),
        ("inb", 3.5, 0.01, 42, 0.2),
    ):
        stream = RandomStreams(seed).stream(f"{stream_name}.interarrival")
        expected: list[tuple[float, float, float]] = []
        time = start
        mean = base
        while time <= 400.0:
            interarrival = stream.exponential(mean)
            next_mean = base + growth * time
            expected.append((time, interarrival, next_mean))
            mean = next_mean
            time += interarrival
        actual = [row for row in rows if row[1] == stream_name]
        assert len(actual) == len(expected)
        assert [cast("float", row[0]) for row in actual] == pytest.approx(
            [item[0] for item in expected],
            abs=1e-9,
        )
        assert [cast("float", row[2]) for row in actual] == pytest.approx(
            [item[1] for item in expected],
            abs=1e-12,
        )
        assert [cast("float", row[3]) for row in actual] == pytest.approx(
            [item[2] for item in expected],
            abs=1e-12,
        )
        assert all(
            cast("float", row[3]) == pytest.approx(base + growth * cast("float", row[0]))
            for row in actual
        )

    assert _metric_int(result, "ina.generated") == sum(1 for row in rows if row[1] == "ina")
    assert _metric_int(result, "inb.generated") == sum(1 for row in rows if row[1] == "inb")
    assert rows[0][1] == "ina"
    assert rows[0][0] == 0.0
    inb_times = [cast("float", row[0]) for row in rows if row[1] == "inb"]
    assert min(inb_times) == 0.2

    tba = result.trajectory(TBA_TRAJECTORY)
    tbb = result.trajectory(TBB_TRAJECTORY)
    assert tba is not None
    assert tbb is not None
    assert len(tba.times) == _metric_int(result, "ina.generated") + 1
    assert len(tbb.times) == _metric_int(result, "inb.generated") + 1
    assert tba.times[0] == 0.0
    assert tba.values[0] == 3.0
    assert tbb.times[0] == 0.0
    assert tbb.values[0] == 3.5
    assert tba.values == pytest.approx(tuple(3.0 + 0.02 * t for t in tba.times))
    assert tbb.values == pytest.approx(tuple(3.5 + 0.01 * t for t in tbb.times))
    assert tba.values[-1] == _metric_float(result, TBA_FINAL_METRIC)
    assert tbb.values[-1] == _metric_float(result, TBB_FINAL_METRIC)


def test_three_queues_frequency_table_tabulation_and_overrides() -> None:
    result = run_example(seed=42)
    exits = result.table(EXIT_RECORDS_TABLE)
    table = result.table(TIME_IN_SYSTEM_TABLE)
    assert exits is not None
    assert table is not None
    assert exits.columns == EXIT_RECORD_COLUMNS
    assert table.columns == ("kind", "index", "low", "high", "count", "relative_frequency")
    assert exits.row_count == _metric_int(result, "exit.exit.count") == 131
    assert table.row_count == 17

    times = [cast("float", row[0]) for row in exits.rows]
    sojourns = [cast("float", row[3]) for row in exits.rows]
    assert all(a <= b for a, b in itertools.pairwise(times))
    assert all(sojourn >= 0.0 for sojourn in sojourns)
    assert all(row[1] in (1, 2) for row in exits.rows)
    assert all(row[2] == (4 if row[1] == 1 else 3) for row in exits.rows)
    assert sum(sojourns) / len(sojourns) == pytest.approx(
        _metric_float(result, "exit.exit.sojourn.mean")
    )
    assert max(sojourns) == pytest.approx(_metric_float(result, "exit.exit.sojourn.max"))
    assert min(sojourns) == pytest.approx(_metric_float(result, "exit.exit.sojourn.min"))

    expected = FrequencyTable("expected", start=0.0, width=10.0, intervals=15)
    for sojourn in sojourns:
        expected.add(sojourn)
    assert expected.counts == DEFAULT_FREQ_COUNTS
    assert tuple(cast("int", row[4]) for row in table.rows) == expected.counts
    assert tuple(cast("int", row[4]) for row in table.rows) == (
        _metric_int(result, "table.ts.underflow"),
        *(_metric_int(result, f"table.ts.interval_{index}.count") for index in range(15)),
        _metric_int(result, "table.ts.overflow"),
    )
    assert table.rows[0] == ("underflow", 0, None, 0.0, 0, 0.0)
    assert table.rows[1][0:4] == ("interval", 1, 0.0, 10.0)
    assert table.rows[15][0:4] == ("interval", 15, 140.0, 150.0)
    assert table.rows[16] == ("overflow", 16, 150.0, None, 0, 0.0)
    assert _metric_int(result, "table.ts.total") == len(sojourns)
    assert _metric_int(result, "table.ts.underflow") == 0
    assert _metric_int(result, "table.ts.overflow") == 0
    assert _metric_float(result, "table.ts.interval_0.relative_frequency") == pytest.approx(
        11 / 131
    )
    assert sum(cast("float", row[5]) for row in table.rows) == pytest.approx(1.0)

    custom = ThreeQueuesParameters(
        table_start=10.0,
        table_width=20.0,
        table_intervals=3,
    )
    custom_result = run_example(custom, seed=42)
    custom_exits = custom_result.table(EXIT_RECORDS_TABLE)
    custom_table = custom_result.table(TIME_IN_SYSTEM_TABLE)
    assert custom_exits is not None
    assert custom_table is not None
    assert custom_exits.rows == exits.rows
    assert custom_table.row_count == 5
    expected_custom = FrequencyTable("expected_custom", start=10.0, width=20.0, intervals=3)
    for sojourn in sojourns:
        expected_custom.add(sojourn)
    assert tuple(cast("int", row[4]) for row in custom_table.rows) == expected_custom.counts
    assert custom_table.rows[0][0] == "underflow"
    assert custom_table.rows[0][4] != 0
    assert custom_table.rows[4][0] == "overflow"
    assert custom_table.rows[4][4] != 0
    assert _metric_int(custom_result, "table.ts.total") == 131
    assert custom_table.rows[1][2:4] == (10.0, 30.0)
    assert custom_table.rows[3][2:4] == (50.0, 70.0)


def test_three_queues_gate_cap_blocking_and_wakeup() -> None:
    observer = GateAndRoutingObserver(gate_limit=10)
    result = build_model().run(seed=42, observers=[observer])
    assert result.value("simulation.end_time") == 400.0
    assert len(observer.gate_admissions) == 128
    assert observer.max_downstream == 10
    assert all(load < 10 for _, load in observer.gate_admissions)
    assert observer.blocked_states
    first_blocked_time = observer.blocked_states[0][0]
    assert any(time > first_blocked_time and load < 10 for time, load in observer.gate_admissions)

    low_limit = GateAndRoutingObserver(gate_limit=1)
    low_result = build_model(ThreeQueuesParameters(gate_limit=1)).run(
        seed=42,
        observers=[low_limit],
    )
    assert low_result.value("simulation.end_time") == 400.0
    assert low_limit.gate_admissions
    assert all(load < 1 for _, load in low_limit.gate_admissions)
    assert low_limit.max_downstream <= 1
    assert _metric_int(low_result, "queue.IL_qg.length.final") >= 0
    # With one downstream slot, the gate queue must hold messages at some point.
    assert _metric_int(low_result, "queue.IL_qg.length.peak") > 0
    assert low_limit.blocked_states
    first_low_block = low_limit.blocked_states[0][0]
    assert any(time > first_low_block and load < 1 for time, load in low_limit.gate_admissions)


def test_three_queues_shortest_queue_routing_and_tie_rule() -> None:
    observer = GateAndRoutingObserver(gate_limit=10)
    result = build_model().run(seed=42, observers=[observer])
    assert len(observer.qb_routes) == _metric_int(result, "queue.EL_d12.entries") == 128
    assert observer.tie_routes
    assert all(target == "EL_qb2" for _, target, _ in observer.tie_routes)
    assert {target for _, target, _, _ in observer.qb_routes} == {"EL_qb1", "EL_qb2"}
    for _time, target, pre_qb1, pre_qb2 in observer.qb_routes:
        if target == "EL_qb1":
            assert pre_qb1 < pre_qb2
        else:
            assert pre_qb1 >= pre_qb2
    assert observer.qb_routes[0][1] == "EL_qb2"
    assert observer.qb_routes[0][2:] == (0, 0)


def test_three_queues_abandonment_boundaries_and_long_run_rate() -> None:
    always_params = ThreeQueuesParameters(abandonment_probability=1.0, horizon=80.0)
    always = run_example(always_params, seed=42)
    assert _metric_int(always, ABANDONED_COUNT_METRIC) == _metric_int(
        always, "resource.wa.departed"
    )
    assert _metric_int(always, "queue.EL_qg.entries") == _metric_int(always, "inb.generated")
    assert _metric_int(always, "queue.EL_qg.entries") > 0
    assert _metric_int(always, "resource.wa.departed") > 0
    assert _metric_int(always, "exit.exit.count") == _metric_int(
        always, ABANDONED_COUNT_METRIC
    ) + _metric_int(always, "resource.wb1.departed") + _metric_int(always, "resource.wb2.departed")

    never_params = ThreeQueuesParameters(abandonment_probability=0.0, horizon=80.0)
    never = run_example(never_params, seed=42)
    assert _metric_int(never, ABANDONED_COUNT_METRIC) == 0
    assert _metric_int(never, "queue.EL_qg.entries") == _metric_int(
        never, "inb.generated"
    ) + _metric_int(never, "resource.wa.departed")
    assert _metric_int(never, "resource.wa.departed") > 0
    assert _metric_int(never, "exit.exit.count") == _metric_int(
        never, "resource.wb1.departed"
    ) + _metric_int(never, "resource.wb2.departed")

    long_result = run_example(ThreeQueuesParameters(horizon=4000.0), seed=42)
    abandoned = _metric_int(long_result, ABANDONED_COUNT_METRIC)
    after_a = _metric_int(long_result, "resource.wa.departed")
    assert after_a > 150
    assert abandoned / after_a == pytest.approx(0.2, abs=0.06)


def test_three_queues_scenario_inputs_parameter_overrides_and_reuse() -> None:
    model = build_model()
    first = model.run(seed=42)
    second = model.run(seed=42)
    different = model.run(seed=43)
    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()
    assert SimulationResult.from_json(first.to_json()) == first

    overrides = {
        HORIZON_INPUT: 120.0,
        TBA_BASE_INPUT: 6.0,
        TBA_GROWTH_INPUT: 0.0,
        TBB_BASE_INPUT: 7.0,
        TBB_GROWTH_INPUT: 0.0,
    }
    overridden = run_example(seed=42, inputs=overrides)
    overridden_values = overridden.metric_values()
    assert dict(overridden.metadata) == {
        "model": "three_queues",
        "seed": 42,
        **{f"input.{name}": value for name, value in overrides.items()},
    }
    assert overridden_values["simulation.end_time"] == 120.0
    assert overridden_values["result.reported_at"] == 120.0
    assert cast("int", overridden_values["ina.generated"]) < cast(
        "int", first.value("ina.generated")
    )
    assert cast("int", overridden_values["inb.generated"]) < cast(
        "int", first.value("inb.generated")
    )
    over_arrivals = overridden.table(ARRIVALS_TABLE)
    assert over_arrivals is not None
    assert all(
        cast("float", row[3]) == (6.0 if row[1] == "ina" else 7.0) for row in over_arrivals.rows
    )
    over_tba = overridden.trajectory(TBA_TRAJECTORY)
    over_tbb = overridden.trajectory(TBB_TRAJECTORY)
    assert over_tba is not None
    assert over_tbb is not None
    assert set(over_tba.values) == {6.0}
    assert set(over_tbb.values) == {7.0}
    assert overridden_values[TBA_FINAL_METRIC] == 6.0
    assert overridden_values[TBB_FINAL_METRIC] == 7.0

    # Reusing the same model after overrides restores its declared defaults.
    restored = model.run(seed=42)
    assert restored.to_dict() == first.to_dict()

    with pytest.raises(AuthoringError, match=HORIZON_INPUT):
        run_example(seed=42, inputs={HORIZON_INPUT: 0.0})
    with pytest.raises(AuthoringError, match="Unknown scenario input"):
        run_example(seed=42, inputs={"unknown": 1.0})

    custom_params = ThreeQueuesParameters(
        horizon=80.0,
        tba_base=8.0,
        tba_growth=0.0,
        tbb_base=9.0,
        tbb_growth=0.0,
        ftb_points=((0.0, 0.0), (1.0, 0.5)),
        table_start=1.0,
        table_width=20.0,
        table_intervals=4,
        service_a=1.0,
        service_b_after_a=2.0,
        service_b_direct=3.0,
        service_variation=0.0,
        abandonment_probability=0.5,
        gate_limit=2,
        first_inb_arrival=0.5,
    )
    custom_model = build_model(custom_params)
    assert custom_model.curve(FTB_CURVE).evaluate(0.5) == pytest.approx(0.25)
    assert custom_model.table(TIME_IN_SYSTEM_TABLE).edges == (1.0, 21.0, 41.0, 61.0, 81.0)
    assert custom_model.resolve_inputs() == {
        HORIZON_INPUT: 80.0,
        TBA_BASE_INPUT: 8.0,
        TBA_GROWTH_INPUT: 0.0,
        TBB_BASE_INPUT: 9.0,
        TBB_GROWTH_INPUT: 0.0,
    }
    custom_observer = GateAndRoutingObserver(gate_limit=2)
    custom = custom_model.run(seed=42, observers=[custom_observer])
    assert custom.value("simulation.end_time") == 80.0
    assert custom.value("result.reported_at") == 80.0
    custom_arrivals = custom.table(ARRIVALS_TABLE)
    assert custom_arrivals is not None
    custom_inb_times = [cast("float", row[0]) for row in custom_arrivals.rows if row[1] == "inb"]
    assert custom_inb_times[0] == 0.5
    assert all(
        cast("float", row[3]) == (8.0 if row[1] == "ina" else 9.0) for row in custom_arrivals.rows
    )
    assert custom_observer.max_downstream <= 2
    assert custom.table(TIME_IN_SYSTEM_TABLE) is not None
    assert cast("Any", custom.table(TIME_IN_SYSTEM_TABLE)).row_count == 6
    assert _metric_int(custom, "table.ts.total") == _metric_int(custom, "exit.exit.count")


def test_three_queues_horizon_reporting_and_cli_export(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    model = build_model()
    automatic = model.run(seed=42)
    assert automatic.value("simulation.end_time") == 400.0
    assert automatic.value("result.reported_at") == 400.0

    shorter = model.run(seed=42, until=50.0)
    assert shorter.value("simulation.end_time") == 50.0
    assert shorter.metric("result.reported_at") is None
    assert cast("int", shorter.value("exit.exit.count")) < cast(
        "int", automatic.value("exit.exit.count")
    )
    assert shorter.table(ARRIVALS_TABLE) is not None
    assert shorter.table(TIME_IN_SYSTEM_TABLE) is not None

    longer = model.run(seed=42, until=1000.0)
    assert longer.value("simulation.end_time") == 400.0
    assert longer.value("result.reported_at") == 400.0
    assert longer.to_dict() == automatic.to_dict()

    assert main(["validate", str(EXAMPLE_PATH)]) == 0
    captured = capsys.readouterr()
    assert "three_queues" in captured.out
    assert captured.err == ""

    export_dir = tmp_path / "example7"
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
    assert data["metadata"] == {
        "input.horizon": 400.0,
        "input.tba_base": 3.0,
        "input.tba_growth": 0.02,
        "input.tbb_base": 3.5,
        "input.tbb_growth": 0.01,
        "model": "three_queues",
        "seed": 42,
    }
    assert data["metrics"]["simulation.end_time"]["value"] == 400.0
    assert data["metrics"]["result.reported_at"]["value"] == 400.0
    assert data["metrics"]["ina.generated"]["value"] == 69
    assert data["metrics"]["inb.generated"]["value"] == 73
    assert data["metrics"]["abandoned.count"]["value"] == 14
    assert data["metrics"]["exit.exit.count"]["value"] == 131
    assert data["metrics"]["table.ts.total"]["value"] == 131
    assert data["tables"][ARRIVALS_TABLE]["columns"] == list(ARRIVAL_COLUMNS)
    assert data["tables"][EXIT_RECORDS_TABLE]["columns"] == list(EXIT_RECORD_COLUMNS)
    assert data["tables"][TIME_IN_SYSTEM_TABLE]["columns"] == [
        "kind",
        "index",
        "low",
        "high",
        "count",
        "relative_frequency",
    ]
    assert len(data["tables"][TIME_IN_SYSTEM_TABLE]["rows"]) == 17
    assert len(data["trajectories"][TBA_TRAJECTORY]["times"]) == 70
    assert len(data["trajectories"][TBB_TRAJECTORY]["times"]) == 74

    for table_name in (ARRIVALS_TABLE, EXIT_RECORDS_TABLE, TIME_IN_SYSTEM_TABLE):
        csv_path = export_dir / "tables" / f"{table_name}.csv"
        assert csv_path.exists()
        first_table = automatic.table(table_name)
        assert first_table is not None
        loaded = load_table_csv(
            csv_path,
            name=table_name,
            description=first_table.description,
        )
        assert loaded == first_table
    for trajectory_name in (TBA_TRAJECTORY, TBB_TRAJECTORY):
        assert (export_dir / "trajectories" / f"{trajectory_name}.csv").exists()

    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "42",
                "--json",
                "--input",
                f"{HORIZON_INPUT}=100",
                "--input",
                f"{TBA_BASE_INPUT}=6",
                "--input",
                f"{TBA_GROWTH_INPUT}=0",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    overridden: dict[str, Any] = json.loads(captured.out)
    assert overridden["metadata"]["input.horizon"] == 100.0
    assert overridden["metadata"]["input.tba_base"] == 6.0
    assert overridden["metadata"]["input.tba_growth"] == 0.0
    assert overridden["metrics"]["simulation.end_time"]["value"] == 100.0
    assert overridden["metrics"]["result.reported_at"]["value"] == 100.0

    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "42",
                "--input",
                f"{HORIZON_INPUT}=0",
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "positive" in captured.err
