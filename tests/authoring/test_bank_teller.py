"""Acceptance tests for GLIDER Example 4: Bank Teller with Two Functions."""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
from statistics import stdev
from typing import Any, cast

import pytest

from examples.bank_teller import (
    BALANCE_METRIC,
    DAILY_BALANCE_METRIC,
    REPORTED_AT_METRIC,
    TRANSACTION_COLUMNS,
    TRANSACTIONS_TABLE,
    BankTellerParameters,
    Customer,
    ProcedureOutcome,
    TellerProcedure,
)
from examples.bank_teller import build_model as build_bank_teller_model
from examples.bank_teller import run_example as run_bank_teller_example
from gliderx import AuthoringError, SimulationResult
from gliderx.cli import main
from gliderx.distributions import positive_normal
from gliderx.kernel import RandomStreams
from gliderx.reporting import load_table_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_PATH = REPO_ROOT / "examples" / "bank_teller.py"
WITHDRAWAL = int(TellerProcedure.CASH_WITHDRAWAL)
DEPOSIT = int(TellerProcedure.DEPOSIT)


def _rows(result: SimulationResult) -> tuple[tuple[object, ...], ...]:
    table = result.table(TRANSACTIONS_TABLE)
    assert table is not None
    return table.rows


def _assert_balance_sequence(
    result: SimulationResult,
    initial_balance: float,
) -> None:
    balance = initial_balance
    for started_at, procedure, amount, processing_time, balance_after in _rows(result):
        assert isinstance(started_at, float)
        assert isinstance(procedure, int)
        assert isinstance(amount, float)
        assert isinstance(processing_time, float)
        assert isinstance(balance_after, float)
        assert processing_time >= 0.0
        if procedure == WITHDRAWAL:
            balance -= amount
        else:
            assert procedure == DEPOSIT
            balance += amount
        assert balance_after == pytest.approx(balance)
    assert result.value(BALANCE_METRIC) == pytest.approx(balance)
    assert result.value(DAILY_BALANCE_METRIC) == pytest.approx(balance)


def test_bank_teller_parameters_preserve_defaults_and_validate() -> None:
    params = BankTellerParameters()
    assert params.mean_interarrival == 3.97
    assert params.withdrawal_probability == 0.5
    assert params.initial_balance == 0.0
    assert params.horizon == 240.0
    assert params.withdrawal_phase_mean == 750.0
    assert params.withdrawal_shape == 4
    assert params.withdrawal_time_per_unit == 0.00064
    assert params.withdrawal_base_time == 2.0
    assert params.withdrawal_overhead_max == 0.8
    assert params.deposit_mean == 3200.0
    assert params.deposit_std_dev == 250.0
    assert params.deposit_time_per_unit == 0.00061
    assert params.deposit_base_time == 1.0
    assert params.deposit_noise_mean == 0.0
    assert params.deposit_noise_std_dev == 1.0
    assert isinstance(params.withdrawal_shape, int)

    normalized = BankTellerParameters(
        mean_interarrival=4,
        withdrawal_probability=0,
        initial_balance=-5,
        horizon=10,
        withdrawal_phase_mean=100,
        withdrawal_time_per_unit=0,
        withdrawal_base_time=0,
        withdrawal_overhead_max=0,
        deposit_mean=200,
        deposit_std_dev=0,
        deposit_time_per_unit=0,
        deposit_base_time=0,
        deposit_noise_mean=-1,
        deposit_noise_std_dev=0,
    )
    assert normalized.mean_interarrival == 4.0
    assert normalized.withdrawal_probability == 0.0
    assert normalized.initial_balance == -5.0
    assert normalized.horizon == 10.0
    assert normalized.withdrawal_phase_mean == 100.0
    assert normalized.withdrawal_time_per_unit == 0.0
    assert normalized.withdrawal_base_time == 0.0
    assert normalized.withdrawal_overhead_max == 0.0
    assert normalized.deposit_mean == 200.0
    assert normalized.deposit_std_dev == 0.0
    assert normalized.deposit_time_per_unit == 0.0
    assert normalized.deposit_base_time == 0.0
    assert normalized.deposit_noise_mean == -1.0
    assert normalized.deposit_noise_std_dev == 0.0
    assert all(
        isinstance(value, float)
        for value in (
            normalized.mean_interarrival,
            normalized.withdrawal_probability,
            normalized.initial_balance,
            normalized.horizon,
            normalized.withdrawal_phase_mean,
            normalized.withdrawal_time_per_unit,
            normalized.withdrawal_base_time,
            normalized.withdrawal_overhead_max,
            normalized.deposit_mean,
            normalized.deposit_std_dev,
            normalized.deposit_time_per_unit,
            normalized.deposit_base_time,
            normalized.deposit_noise_mean,
            normalized.deposit_noise_std_dev,
        )
    )

    for kwargs, message in (
        ({"mean_interarrival": 0.0}, "mean_interarrival"),
        ({"mean_interarrival": -1.0}, "mean_interarrival"),
        ({"withdrawal_probability": -0.1}, "withdrawal_probability"),
        ({"withdrawal_probability": 1.1}, "withdrawal_probability"),
        ({"initial_balance": float("nan")}, "initial_balance"),
        ({"initial_balance": float("inf")}, "initial_balance"),
        ({"initial_balance": True}, "initial_balance"),
        ({"horizon": 0.0}, "horizon"),
        ({"withdrawal_phase_mean": 0.0}, "withdrawal_phase_mean"),
        ({"withdrawal_shape": 0}, "withdrawal_shape"),
        ({"withdrawal_shape": -1}, "withdrawal_shape"),
        ({"withdrawal_shape": 2.0}, "withdrawal_shape"),
        ({"withdrawal_shape": True}, "withdrawal_shape"),
        ({"withdrawal_time_per_unit": -0.1}, "withdrawal_time_per_unit"),
        ({"withdrawal_base_time": -0.1}, "withdrawal_base_time"),
        ({"withdrawal_overhead_max": -0.1}, "withdrawal_overhead_max"),
        ({"deposit_mean": 0.0}, "deposit_mean"),
        ({"deposit_std_dev": -0.1}, "deposit_std_dev"),
        ({"deposit_time_per_unit": -0.1}, "deposit_time_per_unit"),
        ({"deposit_base_time": -0.1}, "deposit_base_time"),
        ({"deposit_noise_mean": float("nan")}, "deposit_noise_mean"),
        ({"deposit_noise_mean": False}, "deposit_noise_mean"),
        ({"deposit_noise_std_dev": -0.1}, "deposit_noise_std_dev"),
        ({"mean_interarrival": cast("Any", True)}, "mean_interarrival"),
        ({"withdrawal_probability": cast("Any", True)}, "withdrawal_probability"),
    ):
        with pytest.raises(AuthoringError, match=message):
            BankTellerParameters(**cast("Any", kwargs))


def test_bank_teller_procedure_typed_message_representation() -> None:
    assert TellerProcedure.names() == ("CASH_WITHDRAWAL", "DEPOSIT")
    assert TellerProcedure.values() == (WITHDRAWAL, DEPOSIT)
    assert TellerProcedure.from_value(1) is TellerProcedure.CASH_WITHDRAWAL
    assert TellerProcedure.from_name("DEPOSIT") is TellerProcedure.DEPOSIT

    assert Customer.message_type == "customer"
    assert Customer.message_schema().get_field("procedure") is not None
    customer = Customer(procedure=TellerProcedure.CASH_WITHDRAWAL)
    assert customer.procedure is TellerProcedure.CASH_WITHDRAWAL
    assert customer.payload == {"procedure": WITHDRAWAL}
    assert Customer(procedure=2).procedure is TellerProcedure.DEPOSIT

    with pytest.raises(AuthoringError, match="missing required field 'procedure'"):
        Customer()
    for bad in (0, 3, True, "CASH_WITHDRAWAL"):
        with pytest.raises(AuthoringError, match="procedure"):
            Customer(procedure=cast("Any", bad))

    # Native handler outcomes are plain data; callables live in the model's
    # explicit dispatch mapping, not in the serializable message payload.
    outcome = ProcedureOutcome(
        amount=100.0,
        balance_delta=-100.0,
        processing_time=2.064,
    )
    assert outcome.balance_delta == -outcome.amount


def test_bank_teller_default_seeded_regression_balance_and_node_statistics() -> None:
    result = run_bank_teller_example(seed=42)
    values = result.metric_values()

    assert values["simulation.end_time"] == 240.0
    assert values[REPORTED_AT_METRIC] == 240.0
    assert values["entrance.generated"] == 64
    assert values["resource.teller.capacity"] == 1.0
    assert values["resource.teller.admitted"] == 61
    assert values["resource.teller.departed"] == 60
    assert values["resource.teller.active"] == 1
    assert values["queue.EL_teller.length.final"] == 3
    assert values["queue.EL_teller.length.peak"] == 7
    assert values["queue.IL_teller.length.final"] == 1
    assert values["queue.IL_teller.length.peak"] == 1
    assert values["exit.exit.count"] == 60
    assert cast("int", values["entrance.generated"]) == (
        cast("int", values["exit.exit.count"])
        + cast("int", values["queue.EL_teller.length.final"])
        + cast("int", values["queue.IL_teller.length.final"])
    )
    assert values["resource.teller.admitted"] == (
        cast("int", values["resource.teller.departed"])
        + cast("int", values["resource.teller.active"])
    )
    assert values["exit.exit.count"] == values["resource.teller.departed"]
    assert values[BALANCE_METRIC] == values[DAILY_BALANCE_METRIC]
    assert cast("float", values[BALANCE_METRIC]) == pytest.approx(-31911.55485925758)
    assert cast("float", values[DAILY_BALANCE_METRIC]) == pytest.approx(-31911.55485925758)

    table = result.table(TRANSACTIONS_TABLE)
    assert table is not None
    assert table.columns == TRANSACTION_COLUMNS
    assert table.row_count == 61
    assert table.row_count == values["resource.teller.admitted"]
    rows = table.rows
    times = tuple(cast("float", row[0]) for row in rows)
    procedures = tuple(cast("int", row[1]) for row in rows)
    amounts = tuple(cast("float", row[2]) for row in rows)
    durations = tuple(cast("float", row[3]) for row in rows)
    assert all(a <= b for a, b in itertools.pairwise(times))
    assert times[0] == 0.0
    assert times[-1] <= 240.0
    assert procedures.count(WITHDRAWAL) == 36
    assert procedures.count(DEPOSIT) == 25
    assert all(amount > 0.0 and math.isfinite(amount) for amount in amounts)
    assert all(duration >= 0.0 for duration in durations)

    params = BankTellerParameters()
    for row in rows:
        procedure = cast("int", row[1])
        amount = cast("float", row[2])
        duration = cast("float", row[3])
        if procedure == WITHDRAWAL:
            lower = params.withdrawal_time_per_unit * amount + params.withdrawal_base_time
            assert lower <= duration <= lower + params.withdrawal_overhead_max

    _assert_balance_sequence(result, params.initial_balance)
    report = result.format_text(title="Bank Teller")
    assert "daily_balance = -31911.55485925758" in report
    assert "teller_transactions" in report
    assert "resource.teller.admitted = 61" in report


def test_bank_teller_dispatch_boundaries_and_seeded_arrival_stream() -> None:
    withdrawals = run_bank_teller_example(
        BankTellerParameters(withdrawal_probability=1.0),
        seed=42,
    )
    withdrawal_rows = _rows(withdrawals)
    assert len(withdrawal_rows) > 0
    assert {cast("int", row[1]) for row in withdrawal_rows} == {WITHDRAWAL}
    assert cast("int", withdrawals.value("entrance.generated")) >= len(withdrawal_rows)

    deposits = run_bank_teller_example(
        BankTellerParameters(withdrawal_probability=0.0),
        seed=42,
    )
    deposit_rows = _rows(deposits)
    assert len(deposit_rows) > 0
    assert {cast("int", row[1]) for row in deposit_rows} == {DEPOSIT}
    assert cast("int", deposits.value("entrance.generated")) >= len(deposit_rows)

    zero_duration = BankTellerParameters(
        horizon=100.0,
        withdrawal_probability=0.35,
        withdrawal_time_per_unit=0.0,
        withdrawal_base_time=0.0,
        withdrawal_overhead_max=0.0,
        deposit_time_per_unit=0.0,
        deposit_base_time=0.0,
        deposit_noise_std_dev=0.0,
    )
    result = run_bank_teller_example(zero_duration, seed=123)
    rows = _rows(result)
    assert len(rows) == result.value("entrance.generated") == 25
    assert len(rows) == result.value("exit.exit.count")

    entrance_stream = RandomStreams(123).stream("entrance")
    expected_procedures: list[int] = []
    arrival_times: list[float] = []
    now = 0.0
    for _ in rows:
        procedure = (
            TellerProcedure.CASH_WITHDRAWAL
            if entrance_stream.bernoulli(zero_duration.withdrawal_probability)
            else TellerProcedure.DEPOSIT
        )
        expected_procedures.append(int(procedure))
        arrival_times.append(now)
        now += entrance_stream.exponential(zero_duration.mean_interarrival)
    assert [cast("int", row[1]) for row in rows] == expected_procedures
    assert [cast("float", row[0]) for row in rows] == pytest.approx(arrival_times)
    assert expected_procedures.count(WITHDRAWAL) == 8
    assert expected_procedures.count(DEPOSIT) == 17


def test_bank_teller_teller_stream_formulas_match_draws() -> None:
    withdrawal_params = BankTellerParameters(
        horizon=120.0,
        withdrawal_probability=1.0,
        initial_balance=10000.0,
        withdrawal_phase_mean=10.0,
        withdrawal_shape=3,
        withdrawal_time_per_unit=0.001,
        withdrawal_base_time=2.5,
        withdrawal_overhead_max=0.0,
    )
    withdrawal_result = run_bank_teller_example(withdrawal_params, seed=99)
    withdrawal_rows = _rows(withdrawal_result)
    assert len(withdrawal_rows) > 0
    withdrawal_stream = RandomStreams(99).stream("teller")
    for row in withdrawal_rows:
        started_at, procedure, amount, duration, _balance_after = row
        assert procedure == WITHDRAWAL
        expected_amount = withdrawal_stream.erlang(
            withdrawal_params.withdrawal_shape,
            withdrawal_params.withdrawal_phase_mean,
        )
        expected_duration = (
            withdrawal_params.withdrawal_time_per_unit * expected_amount
            + withdrawal_params.withdrawal_base_time
            + withdrawal_stream.uniform(0.0, withdrawal_params.withdrawal_overhead_max)
        )
        assert amount == expected_amount
        assert duration == expected_duration
        assert duration == pytest.approx(0.001 * expected_amount + 2.5)
        assert cast("float", started_at) >= 0.0
    _assert_balance_sequence(withdrawal_result, withdrawal_params.initial_balance)

    deposit_params = BankTellerParameters(
        horizon=120.0,
        withdrawal_probability=0.0,
        initial_balance=-500.0,
        deposit_mean=3000.0,
        deposit_std_dev=200.0,
        deposit_time_per_unit=0.00061,
        deposit_base_time=1.0,
        deposit_noise_mean=-0.25,
        deposit_noise_std_dev=0.5,
    )
    deposit_result = run_bank_teller_example(deposit_params, seed=7)
    deposit_rows = _rows(deposit_result)
    assert len(deposit_rows) > 0
    deposit_stream = RandomStreams(7).stream("teller")
    for row in deposit_rows:
        _started_at, procedure, amount, duration, _balance_after = row
        assert procedure == DEPOSIT
        expected_amount = positive_normal(
            deposit_stream,
            mean=deposit_params.deposit_mean,
            std_dev=deposit_params.deposit_std_dev,
        )
        raw_duration = (
            deposit_params.deposit_time_per_unit * expected_amount
            + deposit_params.deposit_base_time
            + deposit_stream.normal(
                deposit_params.deposit_noise_mean,
                deposit_params.deposit_noise_std_dev,
            )
        )
        expected_duration = max(0.0, raw_duration)
        assert amount == expected_amount
        assert cast("float", amount) > 0.0
        assert duration == expected_duration
    _assert_balance_sequence(deposit_result, deposit_params.initial_balance)


def test_bank_teller_negative_processing_time_is_clamped_to_zero() -> None:
    params = BankTellerParameters(
        horizon=30.0,
        withdrawal_probability=0.0,
        initial_balance=0.0,
        deposit_mean=100.0,
        deposit_std_dev=0.0,
        deposit_time_per_unit=0.00061,
        deposit_base_time=1.0,
        deposit_noise_mean=-2.0,
        deposit_noise_std_dev=0.0,
    )
    raw_processing_time = (
        params.deposit_time_per_unit * params.deposit_mean
        + params.deposit_base_time
        + params.deposit_noise_mean
    )
    assert raw_processing_time < 0.0

    result = run_bank_teller_example(params, seed=7)
    rows = _rows(result)
    assert len(rows) > 0
    assert all(cast("float", row[3]) == 0.0 for row in rows)
    assert all(cast("float", row[2]) == pytest.approx(params.deposit_mean) for row in rows)
    assert result.value(DAILY_BALANCE_METRIC) == pytest.approx(len(rows) * params.deposit_mean)
    assert result.value("queue.IL_teller.length.peak") == 1


def test_bank_teller_long_run_dispatch_rate_and_amount_statistics() -> None:
    params = BankTellerParameters(horizon=20000.0)
    result = run_bank_teller_example(params, seed=1)
    rows = _rows(result)
    assert len(rows) > 4000
    withdrawals = [cast("float", row[2]) for row in rows if row[1] == WITHDRAWAL]
    deposits = [cast("float", row[2]) for row in rows if row[1] == DEPOSIT]
    assert len(withdrawals) / len(rows) == pytest.approx(0.5, abs=0.04)
    assert len(deposits) / len(rows) == pytest.approx(0.5, abs=0.04)
    # ERLG(750, 4) has four phases of mean 750: total mean 3000, sd 1500.
    assert sum(withdrawals) / len(withdrawals) == pytest.approx(
        params.withdrawal_shape * params.withdrawal_phase_mean,
        abs=120.0,
    )
    assert stdev(withdrawals) == pytest.approx(
        math.sqrt(params.withdrawal_shape) * params.withdrawal_phase_mean,
        abs=200.0,
    )
    # positive_normal GAUSS(3200, 250) has mean and sd of the truncated normal.
    assert sum(deposits) / len(deposits) == pytest.approx(params.deposit_mean, abs=40.0)
    assert stdev(deposits) == pytest.approx(params.deposit_std_dev, abs=35.0)
    assert all(cast("float", row[3]) >= 0.0 for row in rows)
    assert result.value(DAILY_BALANCE_METRIC) == pytest.approx(
        cast("float", result.value(BALANCE_METRIC))
    )


def test_bank_teller_horizon_reporting_and_until_behavior() -> None:
    params = BankTellerParameters()
    model = build_bank_teller_model(params)

    automatic = model.run(seed=42)
    assert automatic.value("simulation.end_time") == 240.0
    assert automatic.value(REPORTED_AT_METRIC) == 240.0
    assert automatic.value(DAILY_BALANCE_METRIC) == automatic.value(BALANCE_METRIC)
    assert all(cast("float", row[0]) <= 240.0 for row in _rows(automatic))

    shorter = model.run(seed=42, until=50.0)
    assert shorter.value("simulation.end_time") == 50.0
    assert shorter.metric(REPORTED_AT_METRIC) is None
    assert shorter.metric(DAILY_BALANCE_METRIC) is None
    assert len(_rows(shorter)) > 0
    assert all(cast("float", row[0]) <= 50.0 for row in _rows(shorter))

    longer = model.run(seed=42, until=1000.0)
    assert longer.value("simulation.end_time") == 240.0
    assert longer.value(REPORTED_AT_METRIC) == 240.0
    assert longer.to_dict() == automatic.to_dict()

    custom = run_bank_teller_example(
        BankTellerParameters(horizon=80.0, initial_balance=1234.5),
        seed=42,
    )
    assert custom.value("simulation.end_time") == 80.0
    assert custom.value(REPORTED_AT_METRIC) == 80.0
    assert custom.value(DAILY_BALANCE_METRIC) == custom.value(BALANCE_METRIC)
    _assert_balance_sequence(custom, 1234.5)


def test_bank_teller_seeded_reproducibility_and_cli_export(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    model = build_bank_teller_model()
    first = model.run(seed=42, until=240.0)
    second = model.run(seed=42, until=240.0)
    different = model.run(seed=43, until=240.0)
    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()
    assert SimulationResult.from_json(first.to_json()) == first

    assert main(["validate", str(EXAMPLE_PATH)]) == 0
    captured = capsys.readouterr()
    assert "bank_teller" in captured.out

    export_dir = tmp_path / "example4"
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
    assert data["metadata"] == {"model": "bank_teller", "seed": 42}
    assert data["metrics"]["simulation.end_time"]["value"] == 240.0
    assert data["metrics"][REPORTED_AT_METRIC]["value"] == 240.0
    assert data["metrics"][BALANCE_METRIC]["value"] == -31911.55485925758
    assert data["metrics"][DAILY_BALANCE_METRIC]["value"] == -31911.55485925758
    assert data["metrics"]["entrance.generated"]["value"] == 64
    assert data["metrics"]["exit.exit.count"]["value"] == 60
    assert data["tables"][TRANSACTIONS_TABLE]["columns"] == list(TRANSACTION_COLUMNS)
    assert len(data["tables"][TRANSACTIONS_TABLE]["rows"]) == 61

    csv_path = export_dir / "tables" / f"{TRANSACTIONS_TABLE}.csv"
    assert csv_path.exists()
    loaded = load_table_csv(
        csv_path,
        name=TRANSACTIONS_TABLE,
        description=cast("Any", first.table(TRANSACTIONS_TABLE)).description,
    )
    assert loaded.columns == TRANSACTION_COLUMNS
    assert loaded.row_count == 61
    assert loaded == first.table(TRANSACTIONS_TABLE)
