"""GLIDER Example 1: Simple Teller, migrated to the GLIDER-X authoring API.

A single teller serves customers arriving with exponential interarrival times
(mean 4.0) and Gaussian service times (mean 3.8, standard deviation 0.8). The
legacy model asks how many arrivals during 1000 time units find more than 20
people waiting in the teller's entry queue and prints the count from a Result
autonomous node at time 1000.

Run from the repository root:

    uv run glider-x run examples/simple_teller.py --seed 42

The module-level ``model`` uses default parameters. Use ``build_model`` or
``run_example`` to vary scenario parameters without editing the model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist

import gliderx as gx

QUEUE_THRESHOLD = 20
METRIC_GENERATED = "arrivals.generated"
METRIC_QUEUE_OVER_20 = "arrivals_with_queue_over_20"
_STANDARD_NORMAL = NormalDist()


def _finite_number(value: object, *, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise gx.AuthoringError(f"{name} must be a finite number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise gx.AuthoringError(f"{name} must be a finite number, got {value!r}.")
    return result


@dataclass(frozen=True, slots=True)
class SimpleTellerParameters:
    """Scenario parameters corresponding to the legacy INIT/INTI values."""

    mean_interarrival: float = 4.0
    mean_service: float = 3.8
    service_sd: float = 0.8
    horizon: float = 1000.0

    def __post_init__(self) -> None:
        interarrival = _finite_number(self.mean_interarrival, name="mean_interarrival")
        service = _finite_number(self.mean_service, name="mean_service")
        deviation = _finite_number(self.service_sd, name="service_sd")
        horizon = _finite_number(self.horizon, name="horizon")
        if interarrival <= 0.0:
            raise gx.AuthoringError("mean_interarrival must be positive.")
        if service <= 0.0:
            raise gx.AuthoringError("mean_service must be positive.")
        if deviation < 0.0:
            raise gx.AuthoringError("service_sd must be non-negative.")
        if horizon <= 0.0:
            raise gx.AuthoringError("horizon must be positive.")
        object.__setattr__(self, "mean_interarrival", interarrival)
        object.__setattr__(self, "mean_service", service)
        object.__setattr__(self, "service_sd", deviation)
        object.__setattr__(self, "horizon", horizon)


class Customer(gx.Message):
    """A customer message. The legacy model carries no custom fields."""


def sample_positive_gaussian(rng, mean: float, std_dev: float) -> float:
    """Sample a normal variate conditioned on being positive (legacy GAUSS).

    GLIDER's ``GAUSS(mean, deviation)`` considers only positive values of the
    normal distribution. Sampling uses the truncated normal inverse CDF on the
    current node stream, so no unbounded rejection loop is needed.
    """
    if std_dev == 0.0:
        return mean
    tail_probability = _STANDARD_NORMAL.cdf(-mean / std_dev)
    remaining = 1.0 - tail_probability
    while True:
        probability = tail_probability + remaining * rng.uniform()
        if probability >= 1.0:
            probability = math.nextafter(1.0, 0.0)
        value = mean + std_dev * _STANDARD_NORMAL.inv_cdf(probability)
        if value > 0.0:
            return value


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
    teller_holder: list[gx.Resource] = []

    def on_arrival(ctx: gx.ModelContext) -> None:
        next_interarrival = ctx.rng.exponential(params.mean_interarrival)
        ctx.increment_metric(METRIC_GENERATED)
        if ctx.queue_length(teller_holder[0]) > QUEUE_THRESHOLD:
            ctx.increment_metric(
                METRIC_QUEUE_OVER_20,
                description=(
                    "Arrivals that found more than 20 people waiting (legacy NM20 / OUTG result)"
                ),
            )
        customer = ctx.create(Customer)
        ctx.send(customer)
        ctx.schedule_after(next_interarrival)

    def serve(ctx: gx.ModelContext, customer: gx.Message) -> None:
        del customer
        service_time = sample_positive_gaussian(ctx.rng, params.mean_service, params.service_sd)
        ctx.stay(service_time)

    def report(ctx: gx.ModelContext) -> None:
        generated = ctx.get_metric(METRIC_GENERATED, 0)
        over_threshold = ctx.get_metric(METRIC_QUEUE_OVER_20, 0)
        ctx.set_metric(
            METRIC_QUEUE_OVER_20,
            over_threshold,
            unit="arrivals",
            description=(
                "Arrivals that found more than 20 people waiting (legacy NM20 / OUTG result)"
            ),
        )
        ctx.set_metric(
            "result.generated_arrivals",
            generated,
            unit="arrivals",
            description="Customers generated through time 1000 (legacy Gate # Gen)",
        )
        ctx.set_metric(
            "result.arrivals_with_queue_over_20",
            over_threshold,
            unit="arrivals",
            description="Final legacy NM20 result reported at the Result node",
        )
        ctx.set_metric(
            "result.reported_at",
            ctx.now,
            unit="time",
            description="Time at which the Result node ran",
        )
        ctx.end_simulation()

    arrivals = gx.Input("arrivals", on_activate=on_arrival)
    teller = gx.Resource("teller", capacity=1, service_time=serve)
    teller_holder.append(teller)
    exit_node = gx.Exit("exit")
    result_node = gx.Autonomous("result", on_activate=report)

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
