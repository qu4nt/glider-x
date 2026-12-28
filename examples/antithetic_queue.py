"""GLIDER Example 17: Normal and Antithetic Queue, migrated to GLIDER-X.

Two capacity-1 teller systems run simultaneously with a shared fixed service
time ``TAT = 3.99``. Their interarrival times are ``TRIA(2, 4, 6)`` drawn from
a paired normal/antithetic keyed stream: the normal teller uses the normal
stream view and the antithetic teller uses the antithetic view of the same key
(the legacy ``RN[1]:=111111`` / ``RN[2]:=-111111`` pair). Each arrival and exit
activates the ``gra`` observer with zero delay, recording both waiting queue
lengths ``LL(EL_TEL)`` and ``LL(EL_TELA)`` plus their combined mean
``RLM = 0.5 * (RLN + RLA)`` over the full run.

At the warm-up time ``ELIMTRA = 6000``, ``elimtra`` records the current queue
state and calls ``ctx.clear_statistics()``. Clearing resets automatic
queue/resource/exit statistics without changing queue contents, allocations,
random streams, or the full-run trajectories. The post-warm-up window therefore
excludes the initial transient while the trajectories still show the complete
experiment. The ``result`` node publishes combined-mean statistics for the
post-warm-up window and ends the run at ``TSIM = 12000``.

GLIDER-X replaces the legacy ``GRAPH`` display with named trajectory recorders
and structured result metrics suitable for reports, CSV/JSON export, and later
scenario comparison. No callback performs console or file I/O.

Run from the repository root:

    uv run glider-x run examples/antithetic_queue.py --seed 42

The module-level ``model`` uses the legacy default parameters. Use
``build_model`` or ``run_example`` to vary scenario parameters or seeds.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import gliderx as gx
from gliderx.kernel import TimeWeightedStats

MODEL_NAME = "antithetic_queue"

ENT_NODE = "ent"
ENTA_NODE = "enta"
TEL_NODE = "tel"
TELA_NODE = "tela"
EXT_NODE = "ext"
EXTA_NODE = "exta"
GRA_NODE = "gra"
ELIMTRA_NODE = "elimtra"
RESULT_NODE = "result"

INTERARRIVAL_STREAM_KEY = "antithetic_queue.interarrival"
NORMAL_QUEUE_TRAJECTORY = "normal_queue_length"
ANTITHETIC_QUEUE_TRAJECTORY = "antithetic_queue_length"
COMBINED_MEAN_TRAJECTORY = "combined_mean_queue_length"

STATISTICS_CLEARED_AT_METRIC = "statistics.cleared_at"
WARMUP_NORMAL_QUEUE_METRIC = "warmup.normal_queue_length"
WARMUP_ANTITHETIC_QUEUE_METRIC = "warmup.antithetic_queue_length"
WARMUP_COMBINED_MEAN_METRIC = "warmup.combined_mean_queue_length"
REPORTED_AT_METRIC = "result.reported_at"

DEFAULT_HORIZON = 12000.0
DEFAULT_WARMUP_TIME = 6000.0
DEFAULT_SERVICE_TIME = 3.99
DEFAULT_ARRIVAL_MIN = 2.0
DEFAULT_ARRIVAL_MODE = 4.0
DEFAULT_ARRIVAL_MAX = 6.0
LEGACY_NORMAL_SEED = 111111
LEGACY_ANTITHETIC_SEED = -111111


class Client(gx.Message):
    """A client arriving to a teller. The legacy message has no user fields."""


@gx.parameters
class AntitheticQueueParameters:
    """Scenario parameters corresponding to legacy ``INIT`` values."""

    horizon: Annotated[float, gx.Positive()] = DEFAULT_HORIZON
    warmup_time: Annotated[float, gx.NonNegative()] = DEFAULT_WARMUP_TIME
    service_time: Annotated[float, gx.Positive()] = DEFAULT_SERVICE_TIME
    arrival_min: Annotated[float, gx.Positive()] = DEFAULT_ARRIVAL_MIN
    arrival_mode: Annotated[float, gx.Positive()] = DEFAULT_ARRIVAL_MODE
    arrival_max: Annotated[float, gx.Positive()] = DEFAULT_ARRIVAL_MAX

    def __post_init__(self) -> None:
        if not self.arrival_min <= self.arrival_mode <= self.arrival_max:
            raise gx.AuthoringError(
                "arrival_min <= arrival_mode <= arrival_max is required, got "
                f"({self.arrival_min}, {self.arrival_mode}, {self.arrival_max})."
            )


def build_model(parameters: AntitheticQueueParameters | None = None) -> gx.Model:
    """Build the paired normal/antithetic teller model for the supplied parameters."""
    params = parameters if parameters is not None else AntitheticQueueParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 17: simultaneous normal and antithetic teller queues "
            "with keyed antithetic triangular arrivals, fixed service, full-run "
            "queue trajectories, and warm-up statistics clearing."
        ),
    )

    normal_trajectory = model.add_trajectory(
        NORMAL_QUEUE_TRAJECTORY,
        unit="clients",
        description=(
            "Normal teller waiting queue length LL(EL_tel) sampled after arrivals "
            "and exits (legacy RLN)."
        ),
    )
    antithetic_trajectory = model.add_trajectory(
        ANTITHETIC_QUEUE_TRAJECTORY,
        unit="clients",
        description=(
            "Antithetic teller waiting queue length LL(EL_tela) sampled after arrivals "
            "and exits (legacy RLA)."
        ),
    )
    combined_trajectory = model.add_trajectory(
        COMBINED_MEAN_TRAJECTORY,
        unit="clients",
        description=(
            "Mean of both waiting queue lengths 0.5*(RLN+RLA), the antithetic "
            "variance-reduced series (legacy RLM)."
        ),
    )

    def sample_queues(ctx: gx.ModelContext) -> None:
        """Legacy GRA: sample both queues and their combined mean."""
        normal_length = ctx.queue_length(TEL_NODE)
        antithetic_length = ctx.queue_length(TELA_NODE)
        combined_mean = 0.5 * (normal_length + antithetic_length)
        ctx.sample(normal_trajectory, float(normal_length))
        ctx.sample(antithetic_trajectory, float(antithetic_length))
        ctx.sample(combined_trajectory, combined_mean)

    graph = gx.Autonomous(GRA_NODE, on_activate=sample_queues)

    def trigger_graph(ctx: gx.ModelContext, _message: gx.Message) -> None:
        """Legacy ACT(GRA,0) from an exit event."""
        ctx.schedule_after(0.0, graph)

    def make_arrival_activation(
        input_name: str,
        *,
        antithetic: bool,
    ) -> Callable[[gx.ModelContext], None]:
        target = TELA_NODE if antithetic else TEL_NODE

        def arrive(ctx: gx.ModelContext) -> None:
            stream = ctx.streams.stream(
                INTERARRIVAL_STREAM_KEY,
                antithetic=antithetic,
            )
            interarrival = stream.triangular(
                params.arrival_min,
                params.arrival_mode,
                params.arrival_max,
            )
            client = ctx.create(Client)
            ctx.increment_metric(
                f"{input_name}.generated",
                1,
                initial=0,
                description=f"Clients generated by input node {input_name}.",
            )
            ctx.send(client, target)
            ctx.schedule_after(0.0, graph)
            ctx.inter_activate(interarrival)

        return arrive

    ent = gx.Input(
        ENT_NODE,
        on_activate=make_arrival_activation(ENT_NODE, antithetic=False),
    )
    enta = gx.Input(
        ENTA_NODE,
        on_activate=make_arrival_activation(ENTA_NODE, antithetic=True),
    )
    tel = gx.Resource(TEL_NODE, capacity=1, service_time=params.service_time)
    tela = gx.Resource(TELA_NODE, capacity=1, service_time=params.service_time)
    ext = gx.Exit(EXT_NODE, on_receive=trigger_graph)
    exta = gx.Exit(EXTA_NODE, on_receive=trigger_graph)

    def clear_warmup_statistics(ctx: gx.ModelContext) -> None:
        """Legacy ELIMTRA: CLRSTAT at the warm-up time without state changes."""
        normal_length = ctx.queue_length(TEL_NODE)
        antithetic_length = ctx.queue_length(TELA_NODE)
        ctx.set_metric(
            WARMUP_NORMAL_QUEUE_METRIC,
            float(normal_length),
            unit="clients",
            description="Normal queue length preserved when statistics were cleared.",
        )
        ctx.set_metric(
            WARMUP_ANTITHETIC_QUEUE_METRIC,
            float(antithetic_length),
            unit="clients",
            description="Antithetic queue length preserved when statistics were cleared.",
        )
        ctx.set_metric(
            WARMUP_COMBINED_MEAN_METRIC,
            0.5 * (normal_length + antithetic_length),
            unit="clients",
            description="Combined mean queue length preserved when statistics were cleared.",
        )
        ctx.set_metric(
            STATISTICS_CLEARED_AT_METRIC,
            ctx.now,
            unit="time",
            description="Simulation time at which CLRSTAT cleared automatic statistics.",
        )
        ctx.clear_statistics()

    elimtra = gx.Autonomous(ELIMTRA_NODE, on_activate=clear_warmup_statistics)

    def report_result(ctx: gx.ModelContext) -> None:
        """Publish combined-mean statistics for the post-warm-up window and stop."""
        stats_start = params.warmup_time if params.warmup_time < params.horizon else 0.0
        recorder = ctx.trajectory_recorder(COMBINED_MEAN_TRAJECTORY)
        times = recorder.times
        values = recorder.values
        initial_value = 0.0
        for sample_time, sample_value in zip(times, values, strict=True):
            if sample_time <= stats_start:
                initial_value = sample_value
            else:
                break
        stats = TimeWeightedStats(initial_value, start_time=stats_start)
        for sample_time, sample_value in zip(times, values, strict=True):
            if sample_time > stats_start:
                stats.observe(sample_value, sample_time)
        summary = stats.summary(ctx.now)
        prefix = COMBINED_MEAN_TRAJECTORY
        ctx.set_metric(
            f"{prefix}.mean",
            summary.mean,
            unit="clients",
            description="Time-weighted mean of the combined queue mean after warm-up.",
        )
        ctx.set_metric(
            f"{prefix}.variance",
            summary.variance,
            unit="clients^2",
            description="Time-weighted variance of the combined queue mean after warm-up.",
        )
        ctx.set_metric(
            f"{prefix}.std_dev",
            summary.std_dev,
            unit="clients",
            description="Time-weighted standard deviation of the combined queue mean.",
        )
        ctx.set_metric(
            f"{prefix}.min",
            summary.min,
            unit="clients",
            description="Minimum combined queue mean after warm-up.",
        )
        ctx.set_metric(
            f"{prefix}.max",
            summary.max,
            unit="clients",
            description="Maximum combined queue mean after warm-up.",
        )
        ctx.set_metric(
            f"{prefix}.final",
            summary.final,
            unit="clients",
            description="Final combined queue mean after warm-up.",
        )
        ctx.set_metric(
            REPORTED_AT_METRIC,
            ctx.now,
            unit="time",
            description="Time at which Autonomous node 'result' ran.",
        )
        ctx.end_simulation()

    result = gx.Autonomous(RESULT_NODE, on_activate=report_result)

    model.add(ent)
    model.add(enta)
    model.add(tel)
    model.add(tela)
    model.add(ext)
    model.add(exta)
    model.add(graph)
    model.add(elimtra)
    model.add(result)

    model.connect(ent, tel)
    model.connect(enta, tela)
    model.connect(tel, ext)
    model.connect(tela, exta)
    model.connect(ext)
    model.connect(exta)
    model.connect(graph)
    model.connect(elimtra)
    model.connect(result)

    model.activate(ent, at=0.0)
    model.activate(enta, at=0.0)
    if params.warmup_time < params.horizon:
        model.activate(elimtra, at=params.warmup_time)
    model.activate(result, at=params.horizon, priority=1)
    return model


def run_example(
    parameters: AntitheticQueueParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
) -> gx.SimulationResult:
    """Build and run Example 17, returning the immutable result."""
    params = parameters if parameters is not None else AntitheticQueueParameters()
    return build_model(params).run(seed=seed, until=params.horizon, cleanup=cleanup)


parameters = AntitheticQueueParameters()
model = build_model(parameters)
