"""Acceptance tests for GLIDER Example 17: Normal and Antithetic Queue."""

from __future__ import annotations

import itertools
import json
import statistics
from pathlib import Path
from typing import Any, cast

import pytest

import gliderx as gx
from examples.antithetic_queue import (
    ANTITHETIC_QUEUE_TRAJECTORY,
    COMBINED_MEAN_TRAJECTORY,
    DEFAULT_ARRIVAL_MAX,
    DEFAULT_ARRIVAL_MIN,
    DEFAULT_ARRIVAL_MODE,
    DEFAULT_HORIZON,
    DEFAULT_SERVICE_TIME,
    DEFAULT_WARMUP_TIME,
    INTERARRIVAL_STREAM_KEY,
    LEGACY_ANTITHETIC_SEED,
    LEGACY_NORMAL_SEED,
    NORMAL_QUEUE_TRAJECTORY,
    REPORTED_AT_METRIC,
    STATISTICS_CLEARED_AT_METRIC,
    WARMUP_ANTITHETIC_QUEUE_METRIC,
    WARMUP_COMBINED_MEAN_METRIC,
    WARMUP_NORMAL_QUEUE_METRIC,
    AntitheticQueueParameters,
    Client,
    build_model,
    run_example,
)
from gliderx import AuthoringError, SimulationResult
from gliderx.cli import main
from gliderx.kernel import (
    ExitEvent,
    ListEvent,
    ListEventKind,
    RandomStreams,
    TimeWeightedStats,
)
from gliderx.reporting import load_trajectory_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_PATH = REPO_ROOT / "examples" / "antithetic_queue.py"

SHORT_PARAMETERS = AntitheticQueueParameters(
    horizon=120.0,
    warmup_time=60.0,
    service_time=1.5,
    arrival_min=1.0,
    arrival_mode=2.0,
    arrival_max=3.0,
)
TRAJECTORY_NAMES = (
    NORMAL_QUEUE_TRAJECTORY,
    ANTITHETIC_QUEUE_TRAJECTORY,
    COMBINED_MEAN_TRAJECTORY,
)


class QueueEventObserver:
    """Collect teller entry times and exit times for sampling invariants."""

    def __init__(self) -> None:
        self.arrival_times: list[float] = []
        self.exit_times: list[float] = []

    def on_event(self, event: Any) -> None:
        if (
            isinstance(event, ListEvent)
            and event.kind is ListEventKind.ENTERED
            and event.list_name in ("EL_tel", "EL_tela")
        ):
            self.arrival_times.append(event.time)
        elif isinstance(event, ExitEvent):
            self.exit_times.append(event.time)


@pytest.fixture(scope="module")
def default_result() -> SimulationResult:
    return run_example(seed=42)


def _metric_int(result: SimulationResult, name: str) -> int:
    return cast("int", result.value(name))


def _metric_float(result: SimulationResult, name: str) -> float:
    return cast("float", result.value(name))


def _replay_arrivals(
    stream: Any,
    params: AntitheticQueueParameters,
) -> tuple[list[float], list[float]]:
    times = [0.0]
    draws: list[float] = []
    current_time = 0.0
    while True:
        draw = stream.triangular(params.arrival_min, params.arrival_mode, params.arrival_max)
        draws.append(draw)
        next_time = current_time + draw
        if next_time > params.horizon:
            break
        times.append(next_time)
        current_time = next_time
    return times, draws


def _post_warmup_stats(
    result: SimulationResult,
    trajectory_name: str,
    *,
    start: float,
    end: float,
) -> Any:
    trajectory = result.trajectory(trajectory_name)
    assert trajectory is not None
    initial_value = 0.0
    for time, value in zip(trajectory.times, trajectory.values, strict=True):
        if time <= start:
            initial_value = value
        else:
            break
    stats = TimeWeightedStats(initial_value, start_time=start)
    for time, value in zip(trajectory.times, trajectory.values, strict=True):
        if time > start:
            stats.observe(value, time)
    return stats.summary(end)


def test_antithetic_queue_parameters_defaults_and_validation() -> None:
    params = AntitheticQueueParameters()
    assert params.horizon == DEFAULT_HORIZON == 12000.0
    assert params.warmup_time == DEFAULT_WARMUP_TIME == 6000.0
    assert params.service_time == DEFAULT_SERVICE_TIME == 3.99
    assert params.arrival_min == DEFAULT_ARRIVAL_MIN == 2.0
    assert params.arrival_mode == DEFAULT_ARRIVAL_MODE == 4.0
    assert params.arrival_max == DEFAULT_ARRIVAL_MAX == 6.0
    assert LEGACY_NORMAL_SEED == 111111
    assert LEGACY_ANTITHETIC_SEED == -111111

    normalized = AntitheticQueueParameters(
        horizon=100,
        warmup_time=0,
        service_time=2,
        arrival_min=1,
        arrival_mode=2,
        arrival_max=3,
    )
    assert normalized.horizon == 100.0
    assert normalized.warmup_time == 0.0
    assert normalized.service_time == 2.0
    assert normalized.arrival_min == 1.0
    assert normalized.arrival_mode == 2.0
    assert normalized.arrival_max == 3.0
    assert all(
        isinstance(value, float)
        for value in (
            normalized.horizon,
            normalized.warmup_time,
            normalized.service_time,
            normalized.arrival_min,
            normalized.arrival_mode,
            normalized.arrival_max,
        )
    )

    invalid_cases: tuple[tuple[dict[str, Any], str], ...] = (
        ({"horizon": 0.0}, "horizon"),
        ({"horizon": -1.0}, "horizon"),
        ({"horizon": float("nan")}, "horizon"),
        ({"horizon": float("inf")}, "horizon"),
        ({"horizon": True}, "horizon"),
        ({"warmup_time": -0.1}, "warmup_time"),
        ({"warmup_time": float("nan")}, "warmup_time"),
        ({"warmup_time": float("inf")}, "warmup_time"),
        ({"warmup_time": True}, "warmup_time"),
        ({"service_time": 0.0}, "service_time"),
        ({"service_time": -1.0}, "service_time"),
        ({"service_time": float("nan")}, "service_time"),
        ({"service_time": True}, "service_time"),
        ({"arrival_min": 0.0}, "arrival_min"),
        ({"arrival_min": -1.0}, "arrival_min"),
        ({"arrival_min": float("nan")}, "arrival_min"),
        ({"arrival_min": True}, "arrival_min"),
        ({"arrival_mode": 0.0}, "arrival_mode"),
        ({"arrival_mode": -1.0}, "arrival_mode"),
        ({"arrival_mode": float("inf")}, "arrival_mode"),
        ({"arrival_mode": True}, "arrival_mode"),
        ({"arrival_max": 0.0}, "arrival_max"),
        ({"arrival_max": -1.0}, "arrival_max"),
        ({"arrival_max": float("nan")}, "arrival_max"),
        ({"arrival_max": True}, "arrival_max"),
        ({"arrival_min": 5.0}, "arrival_min <= arrival_mode <= arrival_max"),
        ({"arrival_mode": 1.0}, "arrival_min <= arrival_mode <= arrival_max"),
        ({"arrival_mode": 7.0}, "arrival_min <= arrival_mode <= arrival_max"),
        ({"arrival_max": 3.0}, "arrival_min <= arrival_mode <= arrival_max"),
    )
    for kwargs, message in invalid_cases:
        with pytest.raises(AuthoringError, match=message):
            AntitheticQueueParameters(**kwargs)


def test_antithetic_queue_message_model_structure_and_defaults(
    default_result: SimulationResult,
) -> None:
    assert Client.message_type == "client"
    assert Client().payload == {}

    model = build_model()
    nodes = {node.name: cast("Any", node) for node in model.nodes}
    assert tuple(nodes) == (
        "ent",
        "enta",
        "tel",
        "tela",
        "ext",
        "exta",
        "gra",
        "elimtra",
        "result",
    )
    assert isinstance(nodes["ent"], gx.Input)
    assert isinstance(nodes["enta"], gx.Input)
    assert isinstance(nodes["tel"], gx.Resource)
    assert isinstance(nodes["tela"], gx.Resource)
    assert isinstance(nodes["ext"], gx.Exit)
    assert isinstance(nodes["exta"], gx.Exit)
    assert isinstance(nodes["gra"], gx.Autonomous)
    assert isinstance(nodes["elimtra"], gx.Autonomous)
    assert isinstance(nodes["result"], gx.Autonomous)
    assert nodes["tel"].capacity == 1.0
    assert nodes["tela"].capacity == 1.0
    assert model.connections == {
        "ent": ("tel",),
        "enta": ("tela",),
        "tel": ("ext",),
        "tela": ("exta",),
        "ext": (),
        "exta": (),
        "gra": (),
        "elimtra": (),
        "result": (),
    }
    assert model.curves == {}
    assert model.tables == {}
    assert model.inputs == {}
    recorders = model.trajectory_recorders
    assert tuple(recorders) == TRAJECTORY_NAMES
    for name in TRAJECTORY_NAMES:
        assert recorders[name].unit == "clients"
        assert recorders[name].description

    assert dict(default_result.metadata) == {"model": "antithetic_queue", "seed": 42}
    assert default_result.value("simulation.end_time") == 12000.0
    assert default_result.value(REPORTED_AT_METRIC) == 12000.0
    assert default_result.value(STATISTICS_CLEARED_AT_METRIC) == 6000.0
    assert default_result.value(WARMUP_NORMAL_QUEUE_METRIC) == 1.0
    assert default_result.value(WARMUP_ANTITHETIC_QUEUE_METRIC) == 4.0
    assert default_result.value(WARMUP_COMBINED_MEAN_METRIC) == 2.5


def test_antithetic_stream_pair_reconstructs_both_arrival_streams(
    default_result: SimulationResult,
) -> None:
    params = AntitheticQueueParameters()
    normal_stream = RandomStreams(42).stream(INTERARRIVAL_STREAM_KEY)
    antithetic_stream = RandomStreams(42).stream(
        INTERARRIVAL_STREAM_KEY,
        antithetic=True,
    )
    normal_times, normal_draws = _replay_arrivals(normal_stream, params)
    antithetic_times, antithetic_draws = _replay_arrivals(antithetic_stream, params)

    assert len(normal_times) == _metric_int(default_result, "ent.generated") == 3002
    assert len(antithetic_times) == _metric_int(default_result, "enta.generated") == 2998
    assert normal_times[0] == antithetic_times[0] == 0.0
    assert all(2.0 <= draw <= 6.0 for draw in normal_draws)
    assert all(2.0 <= draw <= 6.0 for draw in antithetic_draws)
    assert all(a <= b for a, b in itertools.pairwise(normal_times))
    assert all(a <= b for a, b in itertools.pairwise(antithetic_times))

    # TRIA(2,4,6) is symmetric: antithetic uniform complements produce values
    # summing to arrival_min + arrival_max for every paired draw.
    paired_draws = min(len(normal_draws), len(antithetic_draws))
    assert paired_draws == 2998
    for normal_draw, antithetic_draw in zip(
        normal_draws[:paired_draws],
        antithetic_draws[:paired_draws],
        strict=True,
    ):
        assert normal_draw + antithetic_draw == pytest.approx(8.0, abs=1e-12)

    normal_trajectory = default_result.trajectory(NORMAL_QUEUE_TRAJECTORY)
    antithetic_trajectory = default_result.trajectory(ANTITHETIC_QUEUE_TRAJECTORY)
    assert normal_trajectory is not None
    assert antithetic_trajectory is not None
    normal_sample_times = set(normal_trajectory.times)
    antithetic_sample_times = set(antithetic_trajectory.times)
    assert set(normal_times) <= normal_sample_times
    assert set(antithetic_times) <= antithetic_sample_times

    different = run_example(seed=43)
    assert different.value("ent.generated") != _metric_int(default_result, "ent.generated")
    assert different.trajectory(NORMAL_QUEUE_TRAJECTORY) != normal_trajectory


def test_trajectories_combined_mean_variance_and_post_warmup_metrics(
    default_result: SimulationResult,
) -> None:
    trajectories = {name: default_result.trajectory(name) for name in TRAJECTORY_NAMES}
    normal = trajectories[NORMAL_QUEUE_TRAJECTORY]
    antithetic = trajectories[ANTITHETIC_QUEUE_TRAJECTORY]
    combined = trajectories[COMBINED_MEAN_TRAJECTORY]
    assert normal is not None
    assert antithetic is not None
    assert combined is not None

    assert len(normal.times) == len(antithetic.times) == len(combined.times) == 11987
    assert normal.times == antithetic.times == combined.times
    assert normal.times[0] == 0.0
    assert normal.times[-1] <= 12000.0
    assert all(a <= b for a, b in itertools.pairwise(normal.times))
    for trajectory in (normal, antithetic, combined):
        assert all(value >= 0.0 for value in trajectory.values)
    assert all(value.is_integer() for value in normal.values)
    assert all(value.is_integer() for value in antithetic.values)
    for normal_value, antithetic_value, combined_value in zip(
        normal.values,
        antithetic.values,
        combined.values,
        strict=True,
    ):
        assert combined_value == pytest.approx(
            0.5 * (normal_value + antithetic_value),
            abs=1e-15,
        )
    assert normal.values[-1] == _metric_float(default_result, "queue.EL_tel.length.final")
    assert antithetic.values[-1] == _metric_float(
        default_result,
        "queue.EL_tela.length.final",
    )
    assert combined.values[-1] == _metric_float(
        default_result,
        f"{COMBINED_MEAN_TRAJECTORY}.final",
    )

    normal_stats = _post_warmup_stats(
        default_result,
        NORMAL_QUEUE_TRAJECTORY,
        start=6000.0,
        end=12000.0,
    )
    antithetic_stats = _post_warmup_stats(
        default_result,
        ANTITHETIC_QUEUE_TRAJECTORY,
        start=6000.0,
        end=12000.0,
    )
    combined_stats = _post_warmup_stats(
        default_result,
        COMBINED_MEAN_TRAJECTORY,
        start=6000.0,
        end=12000.0,
    )
    assert normal_stats.mean == pytest.approx(
        _metric_float(default_result, "queue.EL_tel.length.mean"),
        abs=1e-12,
    )
    assert normal_stats.std_dev == pytest.approx(
        _metric_float(default_result, "queue.EL_tel.length.std_dev"),
        abs=1e-12,
    )
    assert normal_stats.variance == pytest.approx(
        _metric_float(default_result, "queue.EL_tel.length.variance"),
        abs=1e-12,
    )
    assert normal_stats.min == _metric_float(default_result, "queue.EL_tel.length.min")
    assert normal_stats.max == _metric_float(default_result, "queue.EL_tel.length.max")
    assert normal_stats.final == _metric_float(default_result, "queue.EL_tel.length.final")
    assert antithetic_stats.mean == pytest.approx(
        _metric_float(default_result, "queue.EL_tela.length.mean"),
        abs=1e-12,
    )
    assert antithetic_stats.std_dev == pytest.approx(
        _metric_float(default_result, "queue.EL_tela.length.std_dev"),
        abs=1e-12,
    )
    assert combined_stats.mean == pytest.approx(
        _metric_float(default_result, f"{COMBINED_MEAN_TRAJECTORY}.mean"),
        abs=1e-12,
    )
    assert combined_stats.std_dev == pytest.approx(
        _metric_float(default_result, f"{COMBINED_MEAN_TRAJECTORY}.std_dev"),
        abs=1e-12,
    )
    assert combined_stats.variance == pytest.approx(
        _metric_float(default_result, f"{COMBINED_MEAN_TRAJECTORY}.variance"),
        abs=1e-12,
    )
    assert combined_stats.min == _metric_float(default_result, f"{COMBINED_MEAN_TRAJECTORY}.min")
    assert combined_stats.max == _metric_float(default_result, f"{COMBINED_MEAN_TRAJECTORY}.max")
    assert combined_stats.final == _metric_float(
        default_result,
        f"{COMBINED_MEAN_TRAJECTORY}.final",
    )
    assert combined_stats.mean == pytest.approx(
        0.5 * (normal_stats.mean + antithetic_stats.mean),
        abs=1e-12,
    )

    # Antithetic pairing makes the combined mean much less variable than either queue.
    assert combined_stats.variance < normal_stats.variance
    assert combined_stats.variance < antithetic_stats.variance
    assert combined_stats.std_dev == pytest.approx(0.8007998832994593, abs=1e-12)
    assert normal_stats.std_dev == pytest.approx(3.4592846602726812, abs=1e-12)
    assert antithetic_stats.std_dev == pytest.approx(3.581234623411215, abs=1e-12)
    assert statistics.correlation(normal.values, antithetic.values) < 0.0
    assert statistics.correlation(normal.values, combined.values) > 0.0


def test_antithetic_queue_trajectories_sample_only_arrival_and_exit_events() -> None:
    params = SHORT_PARAMETERS
    observer = QueueEventObserver()
    result = build_model(params).run(seed=42, observers=[observer])

    assert result.value("simulation.end_time") == 120.0
    assert result.value(STATISTICS_CLEARED_AT_METRIC) == 60.0
    assert len(observer.arrival_times) == (
        _metric_int(result, "ent.generated") + _metric_int(result, "enta.generated")
    )
    assert observer.exit_times
    event_times = set(observer.arrival_times) | set(observer.exit_times)
    expected_samples = len(observer.arrival_times) + len(observer.exit_times)
    for name in TRAJECTORY_NAMES:
        trajectory = result.trajectory(name)
        assert trajectory is not None
        assert len(trajectory.times) == expected_samples
        assert set(trajectory.times) == event_times


def test_warmup_clear_statistics_resets_metrics_without_changing_state(
    default_result: SimulationResult,
) -> None:
    other = run_example(AntitheticQueueParameters(warmup_time=3000.0), seed=42)
    assert other.value(STATISTICS_CLEARED_AT_METRIC) == 3000.0
    assert other.value(WARMUP_NORMAL_QUEUE_METRIC) != default_result.value(
        WARMUP_NORMAL_QUEUE_METRIC
    )
    for name in TRAJECTORY_NAMES:
        assert other.trajectory(name) == default_result.trajectory(name)

    # Clearing statistics preserves simulation state and full-run streams.
    for metric in (
        "ent.generated",
        "enta.generated",
        "queue.EL_tel.length.final",
        "queue.EL_tela.length.final",
        "resource.tel.active",
        "resource.tela.active",
        f"{COMBINED_MEAN_TRAJECTORY}.final",
    ):
        assert other.value(metric) == default_result.value(metric)

    # Automatic statistics use the post-warm-up window only.
    assert _metric_int(other, "exit.ext.count") > _metric_int(default_result, "exit.ext.count")
    assert _metric_int(other, "exit.exta.count") > _metric_int(
        default_result,
        "exit.exta.count",
    )
    assert _metric_float(other, "queue.EL_tel.length.mean") != pytest.approx(
        _metric_float(default_result, "queue.EL_tel.length.mean")
    )
    assert _metric_float(other, "queue.EL_tela.length.mean") != pytest.approx(
        _metric_float(default_result, "queue.EL_tela.length.mean")
    )
    assert _metric_int(default_result, "exit.ext.count") == 1493
    assert _metric_int(default_result, "exit.exta.count") == 1500
    assert default_result.value(STATISTICS_CLEARED_AT_METRIC) == 6000.0

    # The combined-mean result metrics use the same post-clearing window.
    other_combined = _post_warmup_stats(
        other,
        COMBINED_MEAN_TRAJECTORY,
        start=3000.0,
        end=12000.0,
    )
    assert _metric_float(other, f"{COMBINED_MEAN_TRAJECTORY}.mean") == pytest.approx(
        other_combined.mean,
        abs=1e-12,
    )
    assert _metric_float(other, f"{COMBINED_MEAN_TRAJECTORY}.std_dev") == pytest.approx(
        other_combined.std_dev,
        abs=1e-12,
    )


def test_antithetic_queue_parameter_overrides_reproducibility_and_reset_edges() -> None:
    first = run_example(SHORT_PARAMETERS, seed=42)
    second = run_example(SHORT_PARAMETERS, seed=42)
    different = run_example(SHORT_PARAMETERS, seed=43)
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()
    assert SimulationResult.from_json(first.to_json()) == first

    assert first.value("simulation.end_time") == 120.0
    assert first.value(STATISTICS_CLEARED_AT_METRIC) == 60.0
    assert first.value(REPORTED_AT_METRIC) == 120.0
    assert _metric_int(first, "ent.generated") == 61
    assert _metric_int(first, "enta.generated") == 59
    assert _metric_int(first, "exit.ext.count") == 30
    assert _metric_int(first, "exit.exta.count") > 0
    assert _metric_float(first, f"{COMBINED_MEAN_TRAJECTORY}.std_dev") >= 0.0
    assert first.trajectory(NORMAL_QUEUE_TRAJECTORY) is not None
    normal = first.trajectory(NORMAL_QUEUE_TRAJECTORY)
    assert normal is not None
    assert 1.5 in normal.times

    # A warm-up time at or beyond the horizon skips clearing safely and runs full stats.
    no_clear_params = AntitheticQueueParameters(
        horizon=120.0,
        warmup_time=120.0,
        service_time=1.5,
        arrival_min=1.0,
        arrival_mode=2.0,
        arrival_max=3.0,
    )
    no_clear = run_example(no_clear_params, seed=42)
    assert no_clear.metric(STATISTICS_CLEARED_AT_METRIC) is None
    assert no_clear.metric(WARMUP_NORMAL_QUEUE_METRIC) is None
    assert no_clear.value("simulation.end_time") == 120.0
    for name in TRAJECTORY_NAMES:
        assert no_clear.trajectory(name) == first.trajectory(name)
    assert _metric_float(no_clear, f"{COMBINED_MEAN_TRAJECTORY}.mean") == pytest.approx(
        _post_warmup_stats(
            no_clear,
            COMBINED_MEAN_TRAJECTORY,
            start=0.0,
            end=120.0,
        ).mean,
        abs=1e-12,
    )

    # A zero warm-up time clears at time 0 and starts statistics from the origin.
    zero_warmup = run_example(
        AntitheticQueueParameters(
            horizon=120.0,
            warmup_time=0.0,
            service_time=1.5,
            arrival_min=1.0,
            arrival_mode=2.0,
            arrival_max=3.0,
        ),
        seed=42,
    )
    assert zero_warmup.value(STATISTICS_CLEARED_AT_METRIC) == 0.0
    assert zero_warmup.trajectory(NORMAL_QUEUE_TRAJECTORY) == first.trajectory(
        NORMAL_QUEUE_TRAJECTORY
    )

    # Common fixed service time sensitivity: slower service increases queueing.
    slow_params = AntitheticQueueParameters(
        horizon=120.0,
        warmup_time=60.0,
        service_time=2.8,
        arrival_min=1.0,
        arrival_mode=2.0,
        arrival_max=3.0,
    )
    slow = run_example(slow_params, seed=42)
    assert _metric_float(slow, f"{COMBINED_MEAN_TRAJECTORY}.mean") > _metric_float(
        first,
        f"{COMBINED_MEAN_TRAJECTORY}.mean",
    )

    model = build_model(SHORT_PARAMETERS)
    reused = model.run(seed=42)
    assert reused.to_dict() == first.to_dict()
    assert model.run(seed=43).to_dict() == different.to_dict()


def test_antithetic_queue_cli_validate_run_and_trajectory_export(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["validate", str(EXAMPLE_PATH)]) == 0
    captured = capsys.readouterr()
    assert "antithetic_queue" in captured.out
    assert captured.err == ""

    export_dir = tmp_path / "example17"
    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "42",
                "--until",
                "120",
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
    expected = build_model().run(seed=42, until=120.0)
    assert data["metadata"] == {"model": "antithetic_queue", "seed": 42}
    assert data["metrics"]["simulation.end_time"]["value"] == 120.0
    assert "result.reported_at" not in data["metrics"]
    assert data["metrics"]["ent.generated"]["value"] == _metric_int(expected, "ent.generated")
    assert set(data["trajectories"]) == set(TRAJECTORY_NAMES)
    assert data["tables"] == {}

    for name in TRAJECTORY_NAMES:
        csv_path = export_dir / "trajectories" / f"{name}.csv"
        assert csv_path.exists()
        expected_trajectory = expected.trajectory(name)
        assert expected_trajectory is not None
        loaded = load_trajectory_csv(
            csv_path,
            name=name,
            unit=expected_trajectory.unit,
            description=expected_trajectory.description,
        )
        assert loaded == expected_trajectory

    assert (
        main(
            [
                "run",
                str(EXAMPLE_PATH),
                "--seed",
                "111111",
                "--until",
                "120",
                "--json",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    legacy_seed_data: dict[str, Any] = json.loads(captured.out)
    assert legacy_seed_data["metadata"] == {"model": "antithetic_queue", "seed": 111111}
    assert legacy_seed_data["trajectories"] != data["trajectories"]
