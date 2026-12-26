"""Acceptance tests for GLIDER Example 1: Simple Teller."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from examples.simple_teller import (
    QUEUE_THRESHOLD,
    Customer,
    SimpleTellerParameters,
    build_model,
    run_example,
    sample_positive_gaussian,
)
from gliderx import AuthoringError
from gliderx.cli import main
from gliderx.kernel import RandomStreams

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_PATH = REPO_ROOT / "examples" / "simple_teller.py"


def test_parameters_expose_legacy_defaults_and_validate() -> None:
    params = SimpleTellerParameters()
    assert params.mean_interarrival == 4.0
    assert params.mean_service == 3.8
    assert params.service_sd == 0.8
    assert params.horizon == 1000.0
    assert QUEUE_THRESHOLD == 20
    assert Customer.message_type == "customer"

    for kwargs, message in (
        ({"mean_interarrival": 0.0}, "mean_interarrival"),
        ({"mean_interarrival": -1.0}, "mean_interarrival"),
        ({"mean_service": 0.0}, "mean_service"),
        ({"service_sd": -0.1}, "service_sd"),
        ({"horizon": 0.0}, "horizon"),
        ({"mean_interarrival": float("nan")}, "mean_interarrival"),
        ({"mean_service": cast("Any", True)}, "mean_service"),
    ):
        with pytest.raises(AuthoringError, match=message):
            SimpleTellerParameters(**kwargs)


def test_positive_gaussian_distribution_matches_positive_only_semantics() -> None:
    stream = RandomStreams(2026).stream("gauss.check")
    values = [sample_positive_gaussian(stream, 0.5, 1.0) for _ in range(2000)]

    assert all(value > 0.0 for value in values)
    # For a normal conditioned on x > 0, mean is mu + sigma*phi(mu/sigma)/Phi(mu/sigma).
    # With mu=0.5, sigma=1.0 the conditional mean is about 1.009.
    assert sum(values) / len(values) == pytest.approx(1.009, abs=0.08)
    assert sample_positive_gaussian(stream, 3.5, 0.0) == 3.5


def test_default_example_runs_noninteractively_with_legacy_parameters() -> None:
    model = build_model()
    model.validate()
    result = run_example(seed=42)

    values = result.metric_values()
    generated = cast("int", values["arrivals.generated"])
    exits = cast("int", values["exit.exit.count"])
    queue_final = cast("int", values["queue.EL_teller.length.final"])
    service_final = cast("int", values["queue.IL_teller.length.final"])

    assert values["simulation.end_time"] == 1000.0
    assert values["result.reported_at"] == 1000.0
    assert values["result.generated_arrivals"] == generated
    assert values["result.arrivals_with_queue_over_20"] == values["arrivals_with_queue_over_20"]
    assert values["arrivals_with_queue_over_20"] == 2

    # Message conservation: every generated customer has exited or is queued/in service.
    assert generated == exits + queue_final + service_final
    assert 180 <= generated <= 330
    assert exits > 150
    assert queue_final == 8
    assert service_final == 1

    # Queueing patterns for the documented high-load scenario (rho = 3.8/4.0 = 0.95).
    queue_mean = cast("float", values["queue.EL_teller.length.mean"])
    utilization = cast("float", values["resource.teller.utilisation.mean"])
    sojourn_mean = cast("float", values["exit.exit.sojourn.mean"])
    assert 2.0 < queue_mean < 30.0
    assert 0.75 <= utilization <= 1.0
    assert 15.0 < sojourn_mean < 100.0
    assert cast("float", values["queue.EL_teller.length.peak"]) >= 20
    assert cast("float", values["queue.IL_teller.wait.mean"]) == pytest.approx(3.8, abs=0.3)

    report = result.format_text(title="Simple Teller")
    assert "arrivals_with_queue_over_20 = 2" in report
    assert "result.arrivals_with_queue_over_20 = 2" in report
    assert "exit.exit.count = 242" in report


def test_same_seed_is_identical_and_different_seed_changes_stochastic_path() -> None:
    first = run_example(seed=42)
    second = run_example(seed=42)
    different = run_example(seed=43)

    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.metric_values() != different.metric_values()
    assert first.value("arrivals.generated") != different.value("arrivals.generated") or (
        first.value("exit.exit.sojourn.mean") != different.value("exit.exit.sojourn.mean")
    )


def test_congested_seed_exercises_queue_threshold_counter() -> None:
    result = run_example(seed=18)
    values = result.metric_values()

    over_threshold = cast("int", values["arrivals_with_queue_over_20"])
    generated = cast("int", values["arrivals.generated"])
    assert 0 < over_threshold < generated
    assert values["result.arrivals_with_queue_over_20"] == over_threshold
    assert cast("int", values["queue.EL_teller.length.peak"]) > QUEUE_THRESHOLD
    assert generated == (
        cast("int", values["exit.exit.count"])
        + cast("int", values["queue.EL_teller.length.final"])
        + cast("int", values["queue.IL_teller.length.final"])
    )


def test_parameter_changes_move_metrics_in_expected_direction() -> None:
    high_load = run_example(SimpleTellerParameters(), seed=42).metric_values()
    low_load = run_example(SimpleTellerParameters(mean_interarrival=8.0), seed=42).metric_values()

    assert low_load["arrivals.generated"] < high_load["arrivals.generated"]
    assert low_load["queue.EL_teller.length.mean"] < high_load["queue.EL_teller.length.mean"]
    assert (
        low_load["resource.teller.utilisation.mean"] < high_load["resource.teller.utilisation.mean"]
    )
    assert low_load["exit.exit.sojourn.mean"] < high_load["exit.exit.sojourn.mean"]
    assert low_load["arrivals_with_queue_over_20"] == 0
    assert low_load["result.generated_arrivals"] == low_load["arrivals.generated"]

    shorter = run_example(SimpleTellerParameters(horizon=250.0), seed=42).metric_values()
    assert shorter["simulation.end_time"] == 250.0
    assert shorter["result.reported_at"] == 250.0
    assert shorter["arrivals.generated"] < high_load["arrivals.generated"]


def test_cli_runs_example_without_until_and_stops_at_result_node(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["validate", str(EXAMPLE_PATH)]) == 0
    capsys.readouterr()

    assert main(["run", str(EXAMPLE_PATH), "--seed", "42", "--json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    data: dict[str, Any] = json.loads(captured.out)
    metrics = data["metrics"]
    assert data["metadata"] == {"model": "simple_teller", "seed": 42}
    assert metrics["simulation.end_time"]["value"] == 1000.0
    assert metrics["result.reported_at"]["value"] == 1000.0
    assert metrics["result.generated_arrivals"]["value"] == 251
    assert metrics["result.arrivals_with_queue_over_20"]["value"] == 2

    # A shorter explicit horizon stops before the Result node at 1000.
    assert main(["run", str(EXAMPLE_PATH), "--seed", "42", "--until", "250", "--json"]) == 0
    shorter: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert shorter["metrics"]["simulation.end_time"]["value"] == 250.0
    assert "result.reported_at" not in shorter["metrics"]

    # A horizon beyond the Result node still stops at the Result node.
    assert main(["run", str(EXAMPLE_PATH), "--seed", "42", "--until", "2000", "--json"]) == 0
    longer: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert longer["metrics"]["simulation.end_time"]["value"] == 1000.0
    assert longer["metrics"]["result.reported_at"]["value"] == 1000.0
