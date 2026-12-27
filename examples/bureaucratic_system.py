"""GLIDER Example 2: Bureaucratic System, migrated to GLIDER-X.

People arrive every 20 time units and are assigned one of four office types
(`PeType := UNIFI(1,4)`). Each type has an indexed inspection `Line` and a
matching indexed `Gate`. Type-4 people are rejected at inspection with
probability 0.2 (`BER(0.2)`), bypassing the gates and bureau and going directly
to the Exit. Gates start closed, first open 310 time units after the run starts,
and thereafter toggle open/closed every 100 time units. While open, each gate
releases its queued people in type order (type 1 through type 4) to the shared
Bureau Resource, whose Gaussian service time depends on the person's type.
The run lasts 1000 time units.

GLIDER-X replaces `WRITELN`/`WRITE` console output with structured result tables:
``exit_records`` records each exiting person's type, time in system, and
rejection indicator; ``gate_events`` records gate open/close transitions and
pre-toggle queue lengths. No callback performs console or file I/O.

Run from the repository root:

    uv run glider-x run examples/bureaucratic_system.py --seed 42
"""

from __future__ import annotations

from typing import Annotated, cast

import gliderx as gx
from gliderx.distributions import positive_normal

MODEL_NAME = "bureaucratic_system"
ARRIVALS_NODE = "arrivals"
INSPEC_COLLECTION = "inspec"
GATES_COLLECTION = "gates"
BUREAU_NODE = "bureau"
EXIT_NODE = "exit"
RESULT_NODE = "result"
EXIT_RECORDS_TABLE = "exit_records"
GATE_EVENTS_TABLE = "gate_events"
REJECTED_COUNT_METRIC = "rejected.count"
ARRIVALS_COUNT_METRIC = "arrivals.generated"
PERSON_TYPES = 4
TYPE_4 = 4
REJECTION_PROBABILITY = 0.2
GATE_FIRST_OPENING = 310.0
GATE_TOGGLE_INTERVAL = 100.0
SIMULATION_HORIZON = 1000.0
ARRIVAL_INTERVAL = 20.0
MEAN_WAIT = (40.0, 39.0, 12.0, 62.0)
STD_DEV_WAIT = (4.0, 5.0, 3.0, 12.0)
REJECTED_DESCRIPTION = "Type-4 people rejected at inspection (legacy BER(0.2))."


class Person(gx.Message):
    """A person visiting the bureaucratic system."""

    person_type: int
    rejected: bool = False


def _validated_waits(
    values: object,
    *,
    label: str,
    strictly_positive: bool,
) -> tuple[float, float, float, float]:
    if not isinstance(values, tuple):
        raise gx.AuthoringError(
            f"{label} must be a tuple of {PERSON_TYPES} numbers, got {values!r}."
        )
    raw_values = cast("tuple[object, ...]", values)
    if len(raw_values) != PERSON_TYPES:
        raise gx.AuthoringError(
            f"{label} must be a tuple of {PERSON_TYPES} numbers, got {values!r}."
        )
    validated: list[float] = []
    for index, value in enumerate(raw_values, start=1):
        number = gx.finite_number(value, name=f"{label}[{index}]")
        if strictly_positive and number <= 0.0:
            raise gx.AuthoringError(f"{label}[{index}] must be positive, got {value!r}.")
        if not strictly_positive and number < 0.0:
            raise gx.AuthoringError(f"{label}[{index}] must be non-negative, got {value!r}.")
        validated.append(number)
    return (validated[0], validated[1], validated[2], validated[3])


@gx.parameters
class BureaucraticParameters:
    """Scenario parameters corresponding to the legacy INIT/global arrays."""

    interarrival: Annotated[float, gx.Positive()] = ARRIVAL_INTERVAL
    rejection_probability: Annotated[float, gx.NonNegative()] = REJECTION_PROBABILITY
    horizon: Annotated[float, gx.Positive()] = SIMULATION_HORIZON
    gate_first_opening: Annotated[float, gx.Positive()] = GATE_FIRST_OPENING
    gate_toggle_interval: Annotated[float, gx.Positive()] = GATE_TOGGLE_INTERVAL
    mean_wait: tuple[float, float, float, float] = MEAN_WAIT
    std_dev_wait: tuple[float, float, float, float] = STD_DEV_WAIT

    def __post_init__(self) -> None:
        if self.rejection_probability > 1.0:
            raise gx.AuthoringError(
                "rejection_probability must be between 0 and 1, "
                f"got {self.rejection_probability!r}."
            )
        object.__setattr__(
            self,
            "mean_wait",
            _validated_waits(self.mean_wait, label="mean_wait", strictly_positive=True),
        )
        object.__setattr__(
            self,
            "std_dev_wait",
            _validated_waits(
                self.std_dev_wait,
                label="std_dev_wait",
                strictly_positive=False,
            ),
        )


def build_model(parameters: BureaucraticParameters | None = None) -> gx.Model:
    """Build the indexed four-type bureaucratic system for the supplied parameters."""
    params = parameters if parameters is not None else BureaucraticParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 2: four indexed inspection/gate lanes feeding one "
            "shared Bureau resource; type-4 rejection and periodic gate opening."
        ),
    )

    exit_records = model.add_table_recorder(
        EXIT_RECORDS_TABLE,
        ("exit_time", "person_type", "time_in_system", "rejected"),
        description=(
            "Every person leaving the system: exit time, type, time in system "
            "(TIME-GT), and rejection indicator."
        ),
    )
    gate_events = model.add_table_recorder(
        GATE_EVENTS_TABLE,
        ("time", "gate", "is_open", "queued"),
        description=(
            "Gate state toggles with the number of people waiting just before each toggle."
        ),
    )

    mean_wait = gx.Array.from_bounds(1, PERSON_TYPES, default=0.0)
    std_dev_wait = gx.Array.from_bounds(1, PERSON_TYPES, default=0.0)
    for index in range(1, PERSON_TYPES + 1):
        mean_wait[index] = params.mean_wait[index - 1]
        std_dev_wait[index] = params.std_dev_wait[index - 1]

    def record_exit(ctx: gx.ModelContext, message: gx.Message) -> None:
        """Write one structured exit record replacing the legacy WRITE/WRITELN."""
        person = cast("Person", message)
        exit_time = ctx.now
        ctx.record_row(
            exit_records,
            exit_time=exit_time,
            person_type=person.person_type,
            time_in_system=exit_time - person.created_at,
            rejected=person.rejected,
        )

    exit_node = model.add(gx.Exit(EXIT_NODE, on_receive=record_exit))

    def toggle_gate(ctx: gx.ModelContext) -> None:
        """STATE/IT toggle: flip one gate and schedule its next toggle."""
        gate_index = ctx.index
        if gate_index is None:  # pragma: no cover - gates are an indexed collection
            raise gx.AuthoringError("Gate toggle callback requires an indexed gate.")
        queued = ctx.queue_length(ctx.node)
        is_open = ctx.toggle_gate()
        ctx.record_row(
            gate_events,
            time=ctx.now,
            gate=gate_index,
            is_open=is_open,
            queued=queued,
        )
        ctx.inter_activate(params.gate_toggle_interval)

    gates = model.add_indexed(
        gx.Gate(
            GATES_COLLECTION,
            is_open=False,
            on_activate=toggle_gate,
        ),
        indexes=range(1, PERSON_TYPES + 1),
    )

    def inspect_person(ctx: gx.ModelContext, message: gx.Message) -> None:
        """Inspection Line hook: reject 20% of type 4, otherwise queue at its gate."""
        person = cast("Person", message)
        if person.person_type == TYPE_4 and ctx.rng.bernoulli(params.rejection_probability):
            person.rejected = True
            ctx.increment_metric(
                REJECTED_COUNT_METRIC,
                1,
                initial=0,
                description=REJECTED_DESCRIPTION,
            )
            ctx.send(person, exit_node)
            return
        ctx.send(person, gates[person.person_type])

    inspec = model.add_indexed(
        gx.Line(INSPEC_COLLECTION, on_receive=inspect_person),
        indexes=range(1, PERSON_TYPES + 1),
    )

    def serve_person(ctx: gx.ModelContext, message: gx.Message) -> float:
        """Type-dependent positive Gaussian service (legacy GAUSS)."""
        person = cast("Person", message)
        if not 1 <= person.person_type <= PERSON_TYPES:
            raise gx.AuthoringError(
                f"Person type must be between 1 and {PERSON_TYPES}, got {person.person_type!r}."
            )
        return positive_normal(
            ctx.rng,
            mean=cast("float", mean_wait[person.person_type]),
            std_dev=cast("float", std_dev_wait[person.person_type]),
        )

    bureau = model.add(gx.Resource(BUREAU_NODE, capacity=1, service_time=serve_person))

    def arrive(ctx: gx.ModelContext) -> None:
        """Input hook: choose PeType uniformly, route to Inspec[PeType], reschedule."""
        person_type = ctx.rng.uniform_int(1, PERSON_TYPES)
        person = ctx.create(Person, person_type=person_type, rejected=False)
        ctx.increment_metric(
            ARRIVALS_COUNT_METRIC,
            1,
            initial=0,
            description="People generated by the Arrivals Input node.",
        )
        # Ensure the rejection metric exists as 0 even when no one is rejected.
        ctx.increment_metric(
            REJECTED_COUNT_METRIC,
            0,
            initial=0,
            description=REJECTED_DESCRIPTION,
        )
        ctx.send(person, inspec[person_type])
        ctx.inter_activate(params.interarrival)

    arrivals = model.add(gx.Input(ARRIVALS_NODE, on_activate=arrive))
    result_node = model.add(gx.Autonomous(RESULT_NODE))

    # Explicit connections: lines handle rejection/pass-through in their hook,
    # gates feed the shared Bureau in index order, and Bureau departures exit.
    model.connect(exit_node)
    model.connect(result_node)
    for gate in gates:
        model.connect(gate, bureau)
    model.connect(bureau, exit_node)
    for line in inspec:
        model.connect(line)
    model.connect(arrivals)
    model.activate(arrivals, at=0.0)
    for gate in gates:
        model.activate(gate, at=params.gate_first_opening)
    model.activate(result_node, at=params.horizon, priority=1)
    return model


def run_example(
    parameters: BureaucraticParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
) -> gx.SimulationResult:
    """Build and run Example 2, returning the immutable result."""
    params = parameters if parameters is not None else BureaucraticParameters()
    return build_model(params).run(seed=seed, until=params.horizon, cleanup=cleanup)


parameters = BureaucraticParameters()
model = build_model(parameters)
