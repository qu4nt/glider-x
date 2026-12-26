"""GLIDER Example 1: Simple Teller, migrated to the GLIDER-X authoring API.

A single teller serves customers arriving with exponential interarrival times
(mean 4.0) and Gaussian service times (mean 3.8, standard deviation 0.8). The
legacy model asks how many arrivals during 1000 time units find more than 20
people waiting in the teller's entry queue and reports the count from a Result
autonomous node at time 1000.

Run from the repository root:

    uv run glider-x run examples/simple_teller.py --seed 42

The module-level ``model`` uses default parameters. Use ``build_model`` or
``run_example`` to vary scenario parameters without editing the model.
"""

from __future__ import annotations

from typing import Annotated

import gliderx as gx

QUEUE_THRESHOLD = 20
METRIC_QUEUE_OVER_20 = "arrivals_with_queue_over_20"


class Customer(gx.Message):
    """A customer message. The legacy model carries no custom fields."""


@gx.parameters
class SimpleTellerParameters:
    """Scenario parameters corresponding to the legacy INIT/INTI values."""

    mean_interarrival: Annotated[float, gx.Positive()] = 4.0
    mean_service: Annotated[float, gx.Positive()] = 3.8
    service_sd: Annotated[float, gx.NonNegative()] = 0.8
    horizon: Annotated[float, gx.Positive()] = 1000.0


def build_model(parameters: SimpleTellerParameters | None = None) -> gx.Model:
    """Build the Simple Teller model for the supplied scenario parameters."""
    params = parameters if parameters is not None else SimpleTellerParameters()
    model = gx.Model(
        "simple_teller",
        description=(
            "GLIDER Example 1: single-server queue with exponential arrivals "
            "and Gaussian service; counts arrivals finding more than 20 waiting."
        ),
    )
    teller = gx.Resource(
        "teller",
        capacity=1,
        service_time=gx.Distribution(
            "positive_normal",
            mean=params.mean_service,
            std_dev=params.service_sd,
        ),
    )

    def on_arrival(ctx: gx.ModelContext, _customer: gx.Message) -> None:
        ctx.increment_metric(
            METRIC_QUEUE_OVER_20,
            int(ctx.queue_length(teller) > QUEUE_THRESHOLD),
            description="Arrivals that found more than 20 people waiting (legacy NM20).",
        )

    arrivals = gx.Input(
        "arrivals",
        message=Customer,
        interarrival=gx.Distribution("exponential", mean=params.mean_interarrival),
        on_arrival=on_arrival,
    )
    exit_node = gx.Exit("exit")
    result_node = gx.Autonomous("result")

    model.add(arrivals)
    model.add(teller)
    model.add(exit_node)
    model.add(result_node)
    model.activate(arrivals, at=0.0)
    # Run after any arrival at the horizon timestamp, then stop the simulation.
    model.activate(result_node, at=params.horizon, priority=1)
    return model


def run_example(
    parameters: SimpleTellerParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
) -> gx.SimulationResult:
    """Build and run the Simple Teller example, returning the immutable result."""
    params = parameters if parameters is not None else SimpleTellerParameters()
    return build_model(params).run(seed=seed, until=params.horizon, cleanup=cleanup)


parameters = SimpleTellerParameters()
model = build_model(parameters)
