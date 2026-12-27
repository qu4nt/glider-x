"""GLIDER Example 3: Graphing the Values of a Queue, migrated to GLIDER-X.

Clients arrive at a single cashier with exponential interarrival times (mean
4.0) and receive exponential service (mean 3.8). The legacy `Gra` Autonomous
node was activated at every arrival and exit and executed a `GRAPH` instruction
plotting the waiting queue length `LL(EL_Teller)` together with a constant
reference line at the theoretical mean 20. The legacy run lasted 50000 time
units.

GLIDER-X replaces `GRAPH` with named trajectory recorders sampled by an
Autonomous observer on the same arrival/exit events. It also records the
cumulative time-weighted statistical mean queue length as a rolling output, and
publishes the theoretical reference mean as both a trajectory and a scalar
metric. Results can be inspected, reported, and exported as CSV/JSON without any
interactive graphics or console I/O in model logic.

Run from the repository root:

    uv run glider-x run examples/queue_graph.py --seed 42

The module-level ``model`` uses the legacy default parameters. Use
``build_model`` or ``run_example`` to vary scenario parameters without editing
the model.
"""

from __future__ import annotations

from typing import Annotated

import gliderx as gx

MODEL_NAME = "queue_graph"
ARRIVALS_NODE = "arrivals"
TELLER_NODE = "teller"
EXIT_NODE = "exit"
SAMPLER_NODE = "graph"
RESULT_NODE = "result"
QUEUE_LENGTH_TRAJECTORY = "queue.length"
QUEUE_MEAN_REFERENCE_TRAJECTORY = "queue.mean_reference"
QUEUE_STATISTICAL_MEAN_TRAJECTORY = "queue.statistical_mean"
QUEUE_REFERENCE_MEAN_METRIC = "queue.reference_mean"


class Client(gx.Message):
    """A client message. The legacy model carries no custom fields."""


@gx.parameters
class QueueGraphParameters:
    """Scenario parameters corresponding to the legacy INIT values."""

    mean_interarrival: Annotated[float, gx.Positive()] = 4.0
    mean_service: Annotated[float, gx.Positive()] = 3.8
    horizon: Annotated[float, gx.Positive()] = 50000.0

    def __post_init__(self) -> None:
        if self.mean_interarrival <= self.mean_service:
            raise gx.AuthoringError(
                "mean_interarrival must exceed mean_service for a stable M/M/1 queue, "
                f"got mean_interarrival={self.mean_interarrival} and "
                f"mean_service={self.mean_service}."
            )

    @property
    def traffic_intensity(self) -> float:
        """Legacy load ratio ``mean_service / mean_interarrival`` (0.95 by default)."""
        return self.mean_service / self.mean_interarrival

    @property
    def theoretical_mean(self) -> float:
        """Legacy plotted reference mean ``1 / (1 - mean_service/mean_interarrival)``."""
        return 1.0 / (1.0 - self.traffic_intensity)


def build_model(parameters: QueueGraphParameters | None = None) -> gx.Model:
    """Build the Example 3 queue-recording model for the supplied parameters."""
    params = parameters if parameters is not None else QueueGraphParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 3: plots a single-server waiting-queue trajectory and "
            "theoretical reference mean using event-triggered trajectory recorders."
        ),
    )

    queue_trajectory = model.add_trajectory(
        QUEUE_LENGTH_TRAJECTORY,
        unit="clients",
        description="Waiting queue length LL(EL_teller) at arrival and exit events.",
    )
    reference_trajectory = model.add_trajectory(
        QUEUE_MEAN_REFERENCE_TRAJECTORY,
        unit="clients",
        description=(
            "Constant theoretical M/M/1 reference mean (legacy plotted Mean line, 20 by default)."
        ),
    )
    statistical_trajectory = model.add_trajectory(
        QUEUE_STATISTICAL_MEAN_TRAJECTORY,
        unit="clients",
        description="Cumulative time-weighted statistical mean queue length (rolling mean).",
    )

    reference_mean = params.theoretical_mean
    teller = gx.Resource(
        TELLER_NODE,
        capacity=1,
        service_time=gx.Distribution("exponential", mean=params.mean_service),
    )

    def sample_queue(ctx: gx.ModelContext) -> None:
        """Autonomous observer equivalent to the legacy Gra node."""
        ctx.sample(queue_trajectory, float(ctx.queue_length(teller)))
        ctx.sample(reference_trajectory, reference_mean)
        ctx.set_metric(
            QUEUE_REFERENCE_MEAN_METRIC,
            reference_mean,
            unit="clients",
            description=(
                "Theoretical reference mean 1/(1 - mean_service/mean_interarrival) "
                "(legacy plotted Mean line)."
            ),
        )
        if ctx.now > 0.0:
            rolling_mean = ctx.list_statistics(teller.entry_list).length_mean
            ctx.sample(statistical_trajectory, rolling_mean)

    sampler = gx.Autonomous(SAMPLER_NODE, on_activate=sample_queue)

    def trigger_sampler(ctx: gx.ModelContext, _client: gx.Message) -> None:
        # Legacy ACT(Gra, 0): a zero-delay event runs after the arrival or exit
        # has updated EL_teller, so the sample reflects the post-event queue.
        ctx.schedule_after(0.0, sampler)

    arrivals = gx.Input(
        ARRIVALS_NODE,
        message=Client,
        interarrival=gx.Distribution("exponential", mean=params.mean_interarrival),
        on_arrival=trigger_sampler,
    )
    exit_node = gx.Exit(EXIT_NODE, on_receive=trigger_sampler)
    result_node = gx.Autonomous(RESULT_NODE)

    model.add(arrivals)
    model.add(teller)
    model.add(exit_node)
    model.add(sampler)
    model.add(result_node)
    model.connect(arrivals, teller)
    model.connect(teller, exit_node)
    model.connect(exit_node)
    model.connect(sampler)
    model.connect(result_node)
    model.activate(arrivals, at=0.0)
    # Stop at the legacy TSIM horizon after any same-time arrival/exit events.
    model.activate(result_node, at=params.horizon, priority=1)
    return model


def run_example(
    parameters: QueueGraphParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
) -> gx.SimulationResult:
    """Build and run Example 3, returning the immutable result."""
    params = parameters if parameters is not None else QueueGraphParameters()
    return build_model(params).run(seed=seed, until=params.horizon, cleanup=cleanup)


parameters = QueueGraphParameters()
model = build_model(parameters)
