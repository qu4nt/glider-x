"""Acceptance tests for GLIDER Example 6: Port with Four Kinds of Ships."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from statistics import mean, stdev
from typing import Any, cast

import pytest

from examples.port_ships import (
    BERTH_SERVICE_COLUMNS,
    BERTH_SERVICES_TABLE,
    BULK_BERTH,
    BULK_BERTHS_INPUT,
    DEFAULT_BULK_BERTHS,
    DEFAULT_FREIGHTER_BERTHS,
    DEFAULT_REPAIR_BERTHS,
    DEFAULT_TOURIST_BERTHS,
    FCLA_EXIT_CURVE,
    FREIGHTER_BERTH,
    FREIGHTER_BERTHS_INPUT,
    FTBARR_CURVE,
    FTYP_TUR_CURVE,
    FTYPE_CURVE,
    HORIZON,
    NO_TOURIST_TYPE,
    PIER_WAIT_REPORTS,
    REPAIR_BERTH,
    REPAIR_BERTHS_INPUT,
    TBULK_CURVE,
    TFREIG_CURVE,
    TOURIST_BERTH,
    TOURIST_BERTHS_INPUT,
    TOURIST_TRIANGULAR_PARAMETERS,
    TREPAIR_CURVE,
    ExitClass,
    PortParameters,
    Ship,
    ShipType,
    TouristType,
)
from examples.port_ships import build_model as build_port_model
from examples.port_ships import run_example as run_port_example
from gliderx import AuthoringError, CurveDomainError, SimulationResult
from gliderx.cli import main
from gliderx.kernel import RandomStreams
from gliderx.reporting import load_table_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_PATH = REPO_ROOT / "examples" / "port_ships.py"

BERTH_FOR_SHIP_TYPE = {
    ShipType.FREIGHTER: FREIGHTER_BERTH,
    ShipType.BULK: BULK_BERTH,
    ShipType.TOURIST: TOURIST_BERTH,
    ShipType.REPAIR: REPAIR_BERTH,
}
TOURIST_BOUNDS = {
    tourist_type: (low, mode, high)
    for tourist_type, low, mode, high in TOURIST_TRIANGULAR_PARAMETERS
}
INVERSE_CURVE_SERVICE_BOUNDS = {
    ShipType.FREIGHTER: (7.0, 22.0),
    ShipType.BULK: (9.0, 22.5),
    ShipType.REPAIR: (55.0, 90.0),
}


def _rows(result: SimulationResult) -> tuple[tuple[object, ...], ...]:
    table = result.table(BERTH_SERVICES_TABLE)
    assert table is not None
    return table.rows


def _assert_routing_and_conservation(result: SimulationResult) -> None:
    values = result.metric_values()
    rows = _rows(result)
    row_counts = Counter(str(row[2]) for row in rows)

    for arrived_at, started_at, berth, ship_type_value, tourist_value, service_time in rows:
        assert isinstance(arrived_at, float)
        assert isinstance(started_at, float)
        assert isinstance(berth, str)
        assert isinstance(ship_type_value, int)
        assert isinstance(tourist_value, int)
        assert isinstance(service_time, float)
        assert arrived_at <= started_at
        ship_type = ShipType(ship_type_value)
        assert berth == BERTH_FOR_SHIP_TYPE[ship_type]
        if ship_type is ShipType.TOURIST:
            tourist_type = TouristType(tourist_value)
            low, _mode, high = TOURIST_BOUNDS[tourist_type]
            assert low <= service_time <= high
        else:
            assert tourist_value == NO_TOURIST_TYPE
            low, high = INVERSE_CURVE_SERVICE_BOUNDS[ship_type]
            assert low <= service_time <= high

    generated = cast("int", values["harbor.generated"])
    assert generated > 0
    assert rows
    for ship_type, berth in BERTH_FOR_SHIP_TYPE.items():
        assert values[f"resource.{berth}.capacity"] > 0.0
        admitted = cast("int", values[f"resource.{berth}.admitted"])
        departed = cast("int", values[f"resource.{berth}.departed"])
        active = cast("int", values[f"resource.{berth}.active"])
        assert admitted == departed + active
        assert admitted == row_counts[berth]
        assert active == values[f"queue.IL_{berth}.length.final"]
        assert values[f"resource.{berth}.in_use.max"] <= values[f"resource.{berth}.capacity"]
        assert values[f"queue.IL_{berth}.length.peak"] <= values[f"resource.{berth}.capacity"]
        assert ship_type in {ShipType(int(row[3])) for row in rows if row[2] == berth}

    exit_a = cast("int", values["exit.exit_a.count"])
    exit_b = cast("int", values["exit.exit_b.count"])
    exit_c = cast("int", values["exit.exit_c.count"])
    assert exit_a == (
        values[f"resource.{FREIGHTER_BERTH}.departed"] + values[f"resource.{BULK_BERTH}.departed"]
    )
    assert exit_b == values[f"resource.{TOURIST_BERTH}.departed"]
    assert exit_c == values[f"resource.{REPAIR_BERTH}.departed"]

    entry_final = sum(
        cast("int", values[f"queue.EL_{berth}.length.final"])
        for berth in BERTH_FOR_SHIP_TYPE.values()
    )
    internal_final = sum(
        cast("int", values[f"queue.IL_{berth}.length.final"])
        for berth in BERTH_FOR_SHIP_TYPE.values()
    )
    assert generated == exit_a + exit_b + exit_c + entry_final + internal_final
    assert len(rows) == exit_a + exit_b + exit_c + internal_final
    assert len(rows) + entry_final == generated


def _assert_wait_statistics(result: SimulationResult) -> None:
    values = result.metric_values()
    rows = _rows(result)
    for label, berth in PIER_WAIT_REPORTS:
        waits = [cast("float", row[1]) - cast("float", row[0]) for row in rows if row[2] == berth]
        assert waits
        expected_mean = mean(waits)
        expected_std_dev = stdev(waits) if len(waits) > 1 else 0.0
        assert values[f"mean_wait_{label}"] == pytest.approx(expected_mean, abs=1e-12)
        assert values[f"wait_std_dev_{label}"] == pytest.approx(
            expected_std_dev,
            abs=1e-12,
        )
        assert values[f"queue.EL_{berth}.wait.mean"] == pytest.approx(
            expected_mean,
            abs=1e-12,
        )
        assert values[f"queue.EL_{berth}.wait.std_dev"] == pytest.approx(
            expected_std_dev,
            abs=1e-12,
        )


def test_port_parameters_and_scenario_inputs_preserve_legacy_defaults() -> None:
    params = PortParameters()
    assert params.horizon == 4320.0
    assert params.horizon == HORIZON
    assert PortParameters(horizon=24).horizon == 24.0

    for bad_horizon in (0.0, -1.0, float("nan"), float("inf"), True):
        with pytest.raises(AuthoringError, match="horizon"):
            PortParameters(horizon=cast("Any", bad_horizon))

    model = build_port_model()
    assert tuple(model.inputs) == (
        FREIGHTER_BERTHS_INPUT,
        TOURIST_BERTHS_INPUT,
        BULK_BERTHS_INPUT,
        REPAIR_BERTHS_INPUT,
    )
    assert {name: definition.default for name, definition in model.inputs.items()} == {
        FREIGHTER_BERTHS_INPUT: DEFAULT_FREIGHTER_BERTHS,
        TOURIST_BERTHS_INPUT: DEFAULT_TOURIST_BERTHS,
        BULK_BERTHS_INPUT: DEFAULT_BULK_BERTHS,
        REPAIR_BERTHS_INPUT: DEFAULT_REPAIR_BERTHS,
    }
    assert model.resolve_inputs() == {
        FREIGHTER_BERTHS_INPUT: 5,
        TOURIST_BERTHS_INPUT: 3,
        BULK_BERTHS_INPUT: 2,
        REPAIR_BERTHS_INPUT: 1,
    }
    for name in model.inputs:
        assert "M_" in model.input(name).description
        assert "legacy" in model.input(name).description

    with pytest.raises(AuthoringError, match="Unknown scenario input"):
        model.resolve_inputs({"unknown_berths": 1})
    for value in (0, -1, True, 2.5, "2"):
        with pytest.raises(AuthoringError, match=BULK_BERTHS_INPUT):
            model.resolve_inputs({BULK_BERTHS_INPUT: cast("Any", value)})


def test_port_messages_and_legacy_enums() -> None:
    assert ShipType.names() == ("FREIGHTER", "BULK", "TOURIST", "REPAIR")
    assert ShipType.values() == (1, 2, 3, 4)
    assert ShipType.from_value(3) is ShipType.TOURIST
    assert ShipType.from_name("REPAIR") is ShipType.REPAIR
    assert TouristType.names() == ("STOPPING", "VISIT", "TRANSFER")
    assert TouristType.values() == (1, 2, 3)
    assert ExitClass.names() == ("A", "B", "C")
    assert ExitClass.values() == (1, 2, 3)

    assert Ship.message_type == "ship"
    assert Ship.message_schema().get_field("ship_type") is not None
    ship = Ship(ship_type=ShipType.TOURIST)
    assert ship.ship_type is ShipType.TOURIST
    assert ship.payload == {"ship_type": 3}
    assert Ship(ship_type=2).ship_type is ShipType.BULK

    with pytest.raises(AuthoringError, match="missing required field 'ship_type'"):
        Ship()
    for bad_field in (0, 5, True, "BULK"):
        with pytest.raises(AuthoringError, match="ship_type"):
            Ship(ship_type=cast("Any", bad_field))


def test_port_declares_legacy_curves_and_arrays() -> None:
    model = build_port_model()
    specs = {spec.name: spec for spec in model.curve_specs()}

    assert tuple(specs) == (
        FTBARR_CURVE,
        FTYPE_CURVE,
        TFREIG_CURVE,
        TBULK_CURVE,
        TREPAIR_CURVE,
        FTYP_TUR_CURVE,
        FCLA_EXIT_CURVE,
    )
    assert specs[FTBARR_CURVE].mode.value == "polyg"
    assert specs[FTBARR_CURVE].points == (
        (0.0, 0.5),
        (0.2, 1.0),
        (0.3, 2.0),
        (0.35, 2.5),
        (0.40, 3.5),
        (0.45, 3.9),
        (0.50, 4.1),
        (0.55, 4.8),
        (0.60, 5.0),
        (0.70, 5.5),
        (0.80, 6.0),
        (0.90, 6.25),
        (1.0, 6.5),
    )
    assert specs[FTYPE_CURVE].mode.value == "freq"
    assert specs[FTYPE_CURVE].points == (
        (1, 611.0),
        (2, 423.0),
        (3, 212.0),
        (4, 15.0),
    )
    assert specs[TFREIG_CURVE].mode.value == "spline"
    assert specs[TFREIG_CURVE].points == (
        (0.0, 7.0),
        (0.2, 13.0),
        (0.4, 15.0),
        (0.6, 19.0),
        (0.8, 21.0),
        (1.0, 22.0),
    )
    assert specs[TBULK_CURVE].mode.value == "spline"
    assert specs[TBULK_CURVE].points == (
        (0.0, 9.0),
        (0.2, 12.0),
        (0.4, 16.0),
        (0.6, 19.5),
        (0.8, 22.0),
        (1.0, 22.5),
    )
    assert specs[TREPAIR_CURVE].mode.value == "polyg"
    assert specs[TREPAIR_CURVE].points == (
        (0.0, 55.0),
        (0.3, 72.0),
        (0.7, 81.0),
        (0.9, 88.0),
        (1.0, 90.0),
    )
    assert specs[FTYP_TUR_CURVE].mode.value == "freq"
    assert specs[FTYP_TUR_CURVE].points == ((1, 75.0), (2, 122.0), (3, 15.0))
    assert specs[FCLA_EXIT_CURVE].mode.value == "disc"
    assert specs[FCLA_EXIT_CURVE].points == ((1, 1), (2, 1), (3, 2), (4, 3))

    for curve_name in (FTBARR_CURVE, TFREIG_CURVE, TBULK_CURVE, TREPAIR_CURVE):
        curve = model.curve(curve_name)
        assert curve.domain == (0.0, 1.0)
        assert curve.evaluate(0.0) == curve.points[0][1]
        assert curve.evaluate(1.0) == curve.points[-1][1]
        for x, y in curve.points:
            assert curve.evaluate(x) == pytest.approx(y)

    ftbarr = model.curve(FTBARR_CURVE)
    assert ftbarr.evaluate(0.65) == pytest.approx(5.25)
    trepair = model.curve(TREPAIR_CURVE)
    assert trepair.evaluate(0.5) == pytest.approx(76.5)
    with pytest.raises(CurveDomainError):
        trepair.evaluate(1.01)

    ftype = model.curve(FTYPE_CURVE)
    assert ftype.arguments == (
        ShipType.FREIGHTER,
        ShipType.BULK,
        ShipType.TOURIST,
        ShipType.REPAIR,
    )
    assert ftype.probabilities == pytest.approx((611 / 1261, 423 / 1261, 212 / 1261, 15 / 1261))
    ftyp_tur = model.curve(FTYP_TUR_CURVE)
    assert ftyp_tur.arguments == (
        TouristType.STOPPING,
        TouristType.VISIT,
        TouristType.TRANSFER,
    )
    assert ftyp_tur.probabilities == pytest.approx((75 / 212, 122 / 212, 15 / 212))

    fcla_exit = model.curve(FCLA_EXIT_CURVE)
    assert fcla_exit.evaluate(ShipType.FREIGHTER) is ExitClass.A
    assert fcla_exit.evaluate(ShipType.BULK) is ExitClass.A
    assert fcla_exit.evaluate(ShipType.TOURIST) is ExitClass.B
    assert fcla_exit.evaluate(ShipType.REPAIR) is ExitClass.C
    with pytest.raises(CurveDomainError):
        fcla_exit.evaluate("FREIGHTER")

    assert TOURIST_BOUNDS == {
        TouristType.STOPPING: (5.0, 6.0, 8.0),
        TouristType.VISIT: (27.0, 40.0, 47.0),
        TouristType.TRANSFER: (72.0, 93.0, 130.0),
    }


def test_port_default_seeded_regression_and_structured_outputs() -> None:
    result = run_port_example(seed=42)
    values = result.metric_values()
    metadata = dict(result.metadata)

    assert metadata == {
        "model": "port_ships",
        "seed": 42,
        "input.freighter_berths": 5,
        "input.tourist_berths": 3,
        "input.bulk_berths": 2,
        "input.repair_berths": 1,
    }
    assert values["simulation.end_time"] == 4320.0
    assert values["result.reported_at"] == 4320.0
    assert values["harbor.generated"] == 1133

    expected_resources = {
        FREIGHTER_BERTH: (5.0, 557, 554, 3),
        TOURIST_BERTH: (3.0, 186, 183, 3),
        BULK_BERTH: (2.0, 379, 379, 0),
        REPAIR_BERTH: (1.0, 11, 11, 0),
    }
    for berth, (capacity, admitted, departed, active) in expected_resources.items():
        assert values[f"resource.{berth}.capacity"] == capacity
        assert values[f"resource.{berth}.admitted"] == admitted
        assert values[f"resource.{berth}.departed"] == departed
        assert values[f"resource.{berth}.active"] == active

    assert values["exit.exit_a.count"] == 933
    assert values["exit.exit_b.count"] == 183
    assert values["exit.exit_c.count"] == 11
    assert values["mean_wait_freighter"] == pytest.approx(0.048473969482096625)
    assert values["wait_std_dev_freighter"] == pytest.approx(0.4074232587262191)
    assert values["mean_wait_tourist"] == pytest.approx(6.069510932019459)
    assert values["wait_std_dev_tourist"] == pytest.approx(15.94144682981717)
    assert values["mean_wait_bulk"] == pytest.approx(9.961898585089076)
    assert values["wait_std_dev_bulk"] == pytest.approx(13.158050957606813)
    assert values["mean_wait_repair"] == pytest.approx(12.066040952702306)
    assert values["wait_std_dev_repair"] == pytest.approx(21.195701583290678)

    table = result.table(BERTH_SERVICES_TABLE)
    assert table is not None
    assert table.columns == BERTH_SERVICE_COLUMNS
    assert table.row_count == 1133
    assert Counter(int(row[3]) for row in table.rows) == {
        1: 557,
        2: 379,
        3: 186,
        4: 11,
    }
    assert Counter(int(row[4]) for row in table.rows if int(row[3]) == 3) == {
        1: 54,
        2: 113,
        3: 19,
    }
    _assert_routing_and_conservation(result)
    _assert_wait_statistics(result)

    report = result.format_text(title="Port with Four Kinds of Ships")
    assert "mean_wait_freighter" in report
    assert "wait_std_dev_bulk" in report
    assert "berth_services" in report
    assert "resource.frei_berth.capacity = 5.0" in report


def test_port_curve_sampling_and_seeded_stream_reconstruction() -> None:
    model = build_port_model()
    result = run_port_example(seed=42)
    rows = _rows(result)

    streams = RandomStreams(42)
    ship_type_stream = streams.stream("harbor.ship_type")
    interarrival_stream = streams.stream("harbor.interarrival")
    ftype = model.curve(FTYPE_CURVE)
    ftbarr = model.curve(FTBARR_CURVE)
    expected_arrivals: list[tuple[float, ShipType]] = []
    now = 0.0
    while now <= HORIZON:
        ship_type = cast("ShipType", ftype.sample(ship_type_stream))
        expected_arrivals.append((now, ship_type))
        interarrival = cast("float", ftbarr.evaluate(interarrival_stream.uniform()))
        now += interarrival

    assert len(expected_arrivals) == result.value("harbor.generated") == len(rows)
    assert Counter(ship_type for _, ship_type in expected_arrivals) == {
        ShipType.FREIGHTER: 557,
        ShipType.BULK: 379,
        ShipType.TOURIST: 186,
        ShipType.REPAIR: 11,
    }

    for ship_type, berth in BERTH_FOR_SHIP_TYPE.items():
        expected_times = [
            arrived_at
            for arrived_at, arrived_type in expected_arrivals
            if arrived_type is ship_type
        ]
        actual_rows = [row for row in rows if int(row[3]) == int(ship_type)]
        assert [row[2] for row in actual_rows] == [berth] * len(actual_rows)
        assert [cast("float", row[0]) for row in actual_rows] == pytest.approx(
            expected_times,
            abs=1e-9,
        )

    for berth, curve_name in (
        (FREIGHTER_BERTH, TFREIG_CURVE),
        (BULK_BERTH, TBULK_CURVE),
        (REPAIR_BERTH, TREPAIR_CURVE),
    ):
        service_stream = RandomStreams(42).stream(f"{berth}.service")
        curve = model.curve(curve_name)
        berth_rows = [row for row in rows if row[2] == berth]
        expected_durations = [float(curve.evaluate(service_stream.uniform())) for _ in berth_rows]
        assert [cast("float", row[5]) for row in berth_rows] == expected_durations

    tourist_type_stream = RandomStreams(42).stream(f"{TOURIST_BERTH}.tourist_type")
    tourist_service_stream = RandomStreams(42).stream(f"{TOURIST_BERTH}.service")
    ftyp_tur = model.curve(FTYP_TUR_CURVE)
    for row in (row for row in rows if row[2] == TOURIST_BERTH):
        tourist_type = cast("TouristType", ftyp_tur.sample(tourist_type_stream))
        low, mode, high = TOURIST_BOUNDS[tourist_type]
        expected_duration = tourist_service_stream.triangular(low, mode, high)
        assert row[4] == int(tourist_type)
        assert row[5] == expected_duration
        assert low <= cast("float", row[5]) <= high


def test_port_capacity_sensitivity_through_scenario_inputs() -> None:
    model = build_port_model()
    default = run_port_example(seed=42)
    assert default.value("resource.frei_berth.capacity") == 5.0
    assert default.value("resource.tour_berth.capacity") == 3.0
    assert default.value("resource.bulk_berth.capacity") == 2.0
    assert default.value("resource.repair_berth.capacity") == 1.0

    custom_inputs = {
        FREIGHTER_BERTHS_INPUT: 7,
        TOURIST_BERTHS_INPUT: 2,
        BULK_BERTHS_INPUT: 3,
        REPAIR_BERTHS_INPUT: 2,
    }
    custom = model.run(seed=42, until=HORIZON, inputs=custom_inputs)
    custom_values = custom.metric_values()
    assert custom_values["resource.frei_berth.capacity"] == 7.0
    assert custom_values["resource.tour_berth.capacity"] == 2.0
    assert custom_values["resource.bulk_berth.capacity"] == 3.0
    assert custom_values["resource.repair_berth.capacity"] == 2.0
    assert custom_values["harbor.generated"] == default.value("harbor.generated")
    for berth, capacity in (
        (FREIGHTER_BERTH, 7.0),
        (TOURIST_BERTH, 2.0),
        (BULK_BERTH, 3.0),
        (REPAIR_BERTH, 2.0),
    ):
        assert custom_values[f"resource.{berth}.capacity"] == capacity
        assert custom_values[f"queue.IL_{berth}.length.peak"] <= capacity
    _assert_routing_and_conservation(custom)
    _assert_wait_statistics(custom)

    # Reusing the model without overrides must restore the declared defaults.
    assert model.run(seed=42, until=HORIZON).to_dict() == default.to_dict()

    low_inputs = {
        FREIGHTER_BERTHS_INPUT: 1,
        TOURIST_BERTHS_INPUT: 1,
        BULK_BERTHS_INPUT: 1,
        REPAIR_BERTHS_INPUT: 1,
    }
    high_inputs = {
        FREIGHTER_BERTHS_INPUT: 20,
        TOURIST_BERTHS_INPUT: 10,
        BULK_BERTHS_INPUT: 10,
        REPAIR_BERTHS_INPUT: 5,
    }
    low = model.run(seed=42, until=HORIZON, inputs=low_inputs)
    high = model.run(seed=42, until=HORIZON, inputs=high_inputs)
    low_values = low.metric_values()
    high_values = high.metric_values()
    default_values = default.metric_values()

    assert low_values["harbor.generated"] == default_values["harbor.generated"]
    assert high_values["harbor.generated"] == default_values["harbor.generated"]
    for berth in BERTH_FOR_SHIP_TYPE.values():
        assert low_values[f"resource.{berth}.capacity"] == 1.0
        assert low_values[f"resource.{berth}.in_use.max"] <= 1.0
        assert (
            high_values[f"queue.IL_{berth}.length.peak"]
            <= high_values[f"resource.{berth}.capacity"]
        )
    for label, _berth in PIER_WAIT_REPORTS:
        assert cast("float", low_values[f"mean_wait_{label}"]) >= cast(
            "float",
            default_values[f"mean_wait_{label}"],
        )
        assert high_values[f"mean_wait_{label}"] == 0.0
        assert high_values[f"wait_std_dev_{label}"] == 0.0
    for label in ("freighter", "tourist", "bulk"):
        assert cast("float", low_values[f"mean_wait_{label}"]) > cast(
            "float",
            default_values[f"mean_wait_{label}"],
        )
    _assert_routing_and_conservation(low)
    _assert_wait_statistics(low)
    _assert_routing_and_conservation(high)
    _assert_wait_statistics(high)


def test_port_statistical_type_and_subtype_proportions() -> None:
    result = run_port_example(PortParameters(horizon=43200.0), seed=42)
    values = result.metric_values()
    rows = _rows(result)
    total = sum(
        cast("int", values[f"resource.{berth}.admitted"]) for berth in BERTH_FOR_SHIP_TYPE.values()
    )
    assert total == len(rows)
    assert total > 11_000
    assert values["harbor.generated"] >= total

    # Expected type proportions from FType weights 611/423/212/15. Bands are
    # roughly 5-6 binomial standard deviations at this run length (~11.5k ships).
    type_expectations = {
        FREIGHTER_BERTH: (611 / 1261, 0.025),
        BULK_BERTH: (423 / 1261, 0.025),
        TOURIST_BERTH: (212 / 1261, 0.020),
        REPAIR_BERTH: (15 / 1261, 0.006),
    }
    for berth, (expected, tolerance) in type_expectations.items():
        admitted = cast("int", values[f"resource.{berth}.admitted"])
        assert admitted / total == pytest.approx(expected, abs=tolerance)

    subtype_counts = Counter(
        TouristType(int(row[4])) for row in rows if int(row[3]) == int(ShipType.TOURIST)
    )
    assert sum(subtype_counts.values()) == values[f"resource.{TOURIST_BERTH}.admitted"]
    assert sum(subtype_counts.values()) > 1800
    # Expected subtype proportions from FTypTur weights 75/122/15. Bands are
    # roughly 4.5-5 binomial standard deviations at this run length (~1.9k tours).
    subtype_expectations = {
        TouristType.STOPPING: (75 / 212, 0.05),
        TouristType.VISIT: (122 / 212, 0.05),
        TouristType.TRANSFER: (15 / 212, 0.025),
    }
    subtype_total = sum(subtype_counts.values())
    for tourist_type, (expected, tolerance) in subtype_expectations.items():
        assert subtype_counts[tourist_type] / subtype_total == pytest.approx(
            expected,
            abs=tolerance,
        )


def test_port_horizon_reporting_and_until_behavior() -> None:
    params = PortParameters()
    model = build_port_model(params)

    automatic = model.run(seed=42)
    assert automatic.value("simulation.end_time") == 4320.0
    assert automatic.value("result.reported_at") == 4320.0
    assert automatic.metric("mean_wait_repair") is not None
    assert all(cast("float", row[1]) <= 4320.0 for row in _rows(automatic))

    shorter = model.run(seed=42, until=50.0)
    assert shorter.value("simulation.end_time") == 50.0
    assert shorter.metric("result.reported_at") is None
    assert shorter.metric("mean_wait_freighter") is None
    assert shorter.metric("wait_std_dev_freighter") is None
    assert shorter.table(BERTH_SERVICES_TABLE) is not None
    assert _rows(shorter)
    assert all(cast("float", row[1]) <= 50.0 for row in _rows(shorter))

    longer = model.run(seed=42, until=10000.0)
    assert longer.value("simulation.end_time") == 4320.0
    assert longer.value("result.reported_at") == 4320.0
    assert longer.to_dict() == automatic.to_dict()

    custom = run_port_example(PortParameters(horizon=100.0), seed=42)
    assert custom.value("simulation.end_time") == 100.0
    assert custom.value("result.reported_at") == 100.0
    assert custom.metric("mean_wait_freighter") is not None
    assert all(cast("float", row[1]) <= 100.0 for row in _rows(custom))


def test_port_seeded_reproducibility_and_cli_export(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    model = build_port_model()
    first = model.run(seed=42, until=HORIZON)
    second = model.run(seed=42, until=HORIZON)
    different = model.run(seed=43, until=HORIZON)
    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()
    assert SimulationResult.from_json(first.to_json()) == first

    assert main(["validate", str(EXAMPLE_PATH)]) == 0
    captured = capsys.readouterr()
    assert "port_ships" in captured.out
    assert captured.err == ""

    export_dir = tmp_path / "example6"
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
        "input.bulk_berths": 2,
        "input.freighter_berths": 5,
        "input.repair_berths": 1,
        "input.tourist_berths": 3,
        "model": "port_ships",
        "seed": 42,
    }
    assert data["metrics"]["simulation.end_time"]["value"] == 4320.0
    assert data["metrics"]["result.reported_at"]["value"] == 4320.0
    assert data["metrics"]["harbor.generated"]["value"] == 1133
    assert data["metrics"]["exit.exit_a.count"]["value"] == 933
    assert data["metrics"]["exit.exit_b.count"]["value"] == 183
    assert data["metrics"]["exit.exit_c.count"]["value"] == 11
    assert data["metrics"]["mean_wait_tourist"]["value"] == pytest.approx(6.069510932019459)
    assert data["tables"][BERTH_SERVICES_TABLE]["columns"] == list(BERTH_SERVICE_COLUMNS)
    assert len(data["tables"][BERTH_SERVICES_TABLE]["rows"]) == 1133

    csv_path = export_dir / "tables" / f"{BERTH_SERVICES_TABLE}.csv"
    assert csv_path.exists()
    loaded = load_table_csv(
        csv_path,
        name=BERTH_SERVICES_TABLE,
        description=cast("Any", first.table(BERTH_SERVICES_TABLE)).description,
    )
    assert loaded.columns == BERTH_SERVICE_COLUMNS
    assert loaded.row_count == 1133
    assert loaded == first.table(BERTH_SERVICES_TABLE)

    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "42",
                "--json",
                "--input",
                f"{FREIGHTER_BERTHS_INPUT}=1",
                "--input",
                f"{TOURIST_BERTHS_INPUT}=1",
                "--input",
                f"{BULK_BERTHS_INPUT}=1",
                "--input",
                f"{REPAIR_BERTHS_INPUT}=1",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    overridden: dict[str, Any] = json.loads(captured.out)
    assert overridden["metadata"]["input.freighter_berths"] == 1
    assert overridden["metadata"]["input.tourist_berths"] == 1
    assert overridden["metadata"]["input.bulk_berths"] == 1
    assert overridden["metadata"]["input.repair_berths"] == 1
    assert overridden["metrics"]["harbor.generated"]["value"] == 1133
    assert overridden["metrics"]["resource.frei_berth.capacity"]["value"] == 1.0
    assert overridden["metrics"]["resource.tour_berth.capacity"]["value"] == 1.0
    assert overridden["metrics"]["resource.bulk_berth.capacity"]["value"] == 1.0
    assert overridden["metrics"]["resource.repair_berth.capacity"]["value"] == 1.0
    assert overridden["metrics"]["resource.frei_berth.in_use.max"]["value"] <= 1.0
    assert overridden["metrics"]["queue.EL_frei_berth.length.final"]["value"] > 0
    assert len(overridden["tables"][BERTH_SERVICES_TABLE]["rows"]) < 1133

    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "42",
                "--input",
                f"{FREIGHTER_BERTHS_INPUT}=0",
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "positive integer" in captured.err
