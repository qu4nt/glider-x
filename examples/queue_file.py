"""GLIDER Example 5: Filing the Values of a Queue, migrated to GLIDER-X.

The model matches the single cashier queue of Example 3: exponential arrivals
with mean 4.0 and exponential service with mean 3.8. In the legacy program the
Input (`Arrivals`) and Exit nodes executed ``FILE(Arc,TIME:5:1,RL:5:1)`` to
write ``TIME`` and the waiting queue length ``RL := LL(EL_TAQ)`` to a text file
for later plotting with the GRAPHIC menu option, over 300 time units.

GLIDER-X replaces the fixed-width file writes with a named ``TableRecorder``
fed by an Autonomous sampler triggered at arrival and exit events. The rows are
available as the structured result table ``queue_samples`` with columns
``time`` and ``queue_length`` for plotting, CSV export, and JSON export.

Run from the repository root:

    uv run glider-x run examples/queue_file.py --seed 42

The module-level ``model`` uses the legacy default parameters. Use
``build_model`` or ``run_example`` to vary scenario parameters without editing
the model.
"""

from __future__ import annotations

from typing import Annotated

import gliderx as gx

MODEL_NAME = "queue_file"
ARRIVALS_NODE = "arrivals"
TELLER_NODE = "teller"
EXIT_NODE = "exit"
SAMPLER_NODE = "sampler"
RESULT_NODE = "result"
QUEUE_SAMPLES_TABLE = "queue_samples"
QUEUE_SAMPLE_COLUMNS = ("time", "queue_length")


class Client(gx.Message):
    """A client message. The legacy model carries no custom fields."""


@gx.parameters
class QueueFileParameters:
    """Scenario parameters corresponding to the legacy INIT values."""

    mean_interarrival: Annotated[float, gx.Positive()] = 4.0
    mean_service: Annotated[float, gx.Positive()] = 3.8
    horizon: Annotated[float, gx.Positive()] = 300.0


def build_model(parameters: QueueFileParameters | None = None) -> gx.Model:
    """Build the Example 5 queue-filing model for the supplied parameters."""
    params = parameters if parameters is not None else QueueFileParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 5: records waiting queue length at arrival and exit "
            "events as a structured result table replacing FILE output."
        ),
    )
    samples = model.add_table_recorder(
        QUEUE_SAMPLES_TABLE,
        QUEUE_SAMPLE_COLUMNS,
        description=(
            "Queue length LL(EL_teller) sampled after arrival and exit events (legacy FILE output)."
        ),
    )
    teller = gx.Resource(
        TELLER_NODE,
        capacity=1,
        service_time=gx.Distribution("exponential", mean=params.mean_service),
    )

    def sample_queue(ctx: gx.ModelContext) -> None:
        """Autonomous observer replacing the inline FILE writes."""
        ctx.record_row(
            samples,
            time=ctx.now,
            queue_length=float(ctx.queue_length(teller)),
        )

    sampler = gx.Autonomous(SAMPLER_NODE, on_activate=sample_queue)

    def trigger_sampler(ctx: gx.ModelContext, _client: gx.Message) -> None:
        # Legacy inline FILE calls after LL(EL_TAQ): a zero-delay event observes
        # the queue after the arrival or exit has updated EL_teller.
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
    parameters: QueueFileParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
) -> gx.SimulationResult:
    """Build and run Example 5, returning the immutable result."""
    params = parameters if parameters is not None else QueueFileParameters()
    return build_model(params).run(seed=seed, until=params.horizon, cleanup=cleanup)


parameters = QueueFileParameters()
model = build_model(parameters)
