"""GLIDER Example 7: System with Three Queues, migrated to GLIDER-X.

People arrive through two exponential streams whose mean interarrival times
grow with simulation time: procedure-A arrivals (`ina`) start at time 0 with
mean ``TBA`` and procedure-B arrivals (`inb`) start at time 0.2 with mean
``TBB``. Procedure-A people queue at `qa` for window `wa` (uniform +/-10%
service around ``TA``); on release, 20% abandon to `exit` and the rest join
`qg` ahead of the procedure-B gate `gate` together with direct procedure-B
arrivals. The gate lets a person through only while the total pending/waiting
length of the downstream procedure-B queues is below ten, and `d12` routes the
person to the shorter of `qb1`/`qb2` (ties go to `qb2`). `wb1` uses uniform
+/-10% service around ``TB``; `wb2` uses the piecewise-linear empirical
function ``TB + FTB(RANDOM) * TB``. At `exit` the person's time in system is
tabulated in the frequency table `ts`.

The active legacy model uses FIFO at `qg`; its commented-out ``ORDER(PRIOR,A)``
is intentionally not enabled yet. `Person` still carries the legacy priority
field and `qg` is constructed with an ascending priority key so priority
ordering can be enabled in M4 by changing its discipline.

GLIDER-X replaces ``FILE(Arba,TIME,IT)`` with the structured `arrivals` result
table, records per-exit values in `exit_records`, and publishes the frequency
table `ts` with the legacy ``TTS`` class geometry. The legacy ``RN[1]:=29871``
seed maps to the run `seed` argument (keyed PCG64 streams replace numbered
legacy streams). No callback performs console or file I/O.

Run from the repository root:

    uv run glider-x run examples/three_queues.py --seed 42

The module-level ``model`` uses the legacy default parameters. Use
``build_model`` or ``run_example`` to vary scenario parameters or inputs.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, cast

import gliderx as gx

MODEL_NAME = "three_queues"

INA_NODE = "ina"
INB_NODE = "inb"
QA_NODE = "qa"
WA_NODE = "wa"
DAB_NODE = "dab"
QG_NODE = "qg"
GATE_NODE = "gate"
D12_NODE = "d12"
QB1_NODE = "qb1"
QB2_NODE = "qb2"
WB1_NODE = "wb1"
WB2_NODE = "wb2"
EXIT_NODE = "exit"
SETUP_NODE = "startup"
RESULT_NODE = "result"

DAB_ENTRY_LIST = "EL_dab"
D12_ENTRY_LIST = "EL_d12"
FTB_CURVE = "ftb"
TIME_IN_SYSTEM_TABLE = "ts"
TBA_TRAJECTORY = "tba"
TBB_TRAJECTORY = "tbb"

ARRIVALS_TABLE = "arrivals"
ARRIVAL_COLUMNS = ("time", "stream", "interarrival", "next_mean")
EXIT_RECORDS_TABLE = "exit_records"
EXIT_RECORD_COLUMNS = ("time", "person_type", "priority", "time_in_system")

HORIZON_INPUT = "horizon"
TBA_BASE_INPUT = "tba_base"
TBA_GROWTH_INPUT = "tba_growth"
TBB_BASE_INPUT = "tbb_base"
TBB_GROWTH_INPUT = "tbb_growth"

ABANDONED_COUNT_METRIC = "abandoned.count"
ABANDONED_DESCRIPTION = "People abandoning after procedure A (legacy BER(0.2))."
TBA_FINAL_METRIC = "tba.final"
TBB_FINAL_METRIC = "tbb.final"

PRIORITY_A = 4
PRIORITY_B = 3
DEFAULT_HORIZON = 400.0
DEFAULT_TBA_BASE = 3.0
DEFAULT_TBA_GROWTH = 0.02
DEFAULT_TBB_BASE = 3.5
DEFAULT_TBB_GROWTH = 0.01
DEFAULT_TABLE_START = 0.0
DEFAULT_TABLE_INTERVALS = 15
DEFAULT_TABLE_WIDTH = 10.0
DEFAULT_SERVICE_A = 4.0
DEFAULT_SERVICE_B_AFTER_A = 5.0
DEFAULT_SERVICE_B_DIRECT = 8.0
DEFAULT_SERVICE_VARIATION = 0.1
DEFAULT_ABANDONMENT_PROBABILITY = 0.2
DEFAULT_GATE_LIMIT = 10
DEFAULT_FIRST_INB_ARRIVAL = 0.2
LEGACY_STREAM_SEED = 29871

FTB_POINTS: tuple[tuple[float, float], ...] = (
    (0.0, -0.2),
    (0.3, -0.1),
    (0.5, 0.0),
    (0.8, 0.2),
    (1.0, 0.2),
)


class PersonType(gx.Enum):
    """Legacy ``TT`` person/procedure types."""

    TYPA = 1
    TYPB = 2


class Person(gx.Message):
    """A person carrying the legacy ``PRIOR``, ``TYP``, ``TA`` and ``TB`` fields.

    Procedure-B-only people have no procedure-A duration, so ``ta`` defaults
    to ``0.0`` while ``tb`` is always present.
    """

    person_type: PersonType
    priority: int
    tb: float
    ta: float = 0.0


@gx.parameters
class ThreeQueuesParameters:
    """Scenario parameters corresponding to legacy ``EXPER``/node constants.

    The legacy ``EXPER`` assignment ``TTS := 0.0, 15, 10`` uses the documented
    order initial value, number of intervals, interval width. It maps to
    ``table_start=0.0``, ``table_intervals=15`` and ``table_width=10.0``.
    """

    horizon: Annotated[float, gx.Positive()] = DEFAULT_HORIZON
    tba_base: Annotated[float, gx.Positive()] = DEFAULT_TBA_BASE
    tba_growth: Annotated[float, gx.NonNegative()] = DEFAULT_TBA_GROWTH
    tbb_base: Annotated[float, gx.Positive()] = DEFAULT_TBB_BASE
    tbb_growth: Annotated[float, gx.NonNegative()] = DEFAULT_TBB_GROWTH
    ftb_points: tuple[tuple[float, float], ...] = FTB_POINTS
    table_start: Annotated[float, gx.Finite()] = DEFAULT_TABLE_START
    table_width: Annotated[float, gx.Positive()] = DEFAULT_TABLE_WIDTH
    table_intervals: Annotated[int, gx.PositiveInt()] = DEFAULT_TABLE_INTERVALS
    service_a: Annotated[float, gx.Positive()] = DEFAULT_SERVICE_A
    service_b_after_a: Annotated[float, gx.Positive()] = DEFAULT_SERVICE_B_AFTER_A
    service_b_direct: Annotated[float, gx.Positive()] = DEFAULT_SERVICE_B_DIRECT
    service_variation: Annotated[float, gx.Probability()] = DEFAULT_SERVICE_VARIATION
    abandonment_probability: Annotated[float, gx.Probability()] = DEFAULT_ABANDONMENT_PROBABILITY
    gate_limit: Annotated[int, gx.PositiveInt()] = DEFAULT_GATE_LIMIT
    first_inb_arrival: Annotated[float, gx.NonNegative()] = DEFAULT_FIRST_INB_ARRIVAL


def person_priority(message: gx.Message) -> int:
    """Legacy ``PRIOR`` key for priority-ready ``qg`` ordering."""
    return cast("Person", message).priority


def build_model(parameters: ThreeQueuesParameters | None = None) -> gx.Model:
    """Build the three-queue administrative model for the supplied parameters."""
    params = parameters if parameters is not None else ThreeQueuesParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 7: two time-varying arrival streams, procedure-A "
            "window with abandonment, gate-limited shared queue, shortest-queue "
            "procedure-B routing, and tabulated time in system."
        ),
    )

    model.add_curve(gx.Curve.polyg(list(params.ftb_points), name=FTB_CURVE))
    model.add_table(
        gx.FrequencyTable(
            TIME_IN_SYSTEM_TABLE,
            start=params.table_start,
            width=params.table_width,
            intervals=params.table_intervals,
        )
    )

    model.add_input(
        HORIZON_INPUT,
        params.horizon,
        value_type=float,
        constraint=gx.Positive(),
        description="Simulation horizon TSIM (legacy EXPER TSIM:=400).",
    )
    model.add_input(
        TBA_BASE_INPUT,
        params.tba_base,
        value_type=float,
        constraint=gx.Positive(),
        description="Base procedure-A interarrival mean (legacy EXPER TBA:=3).",
    )
    model.add_input(
        TBA_GROWTH_INPUT,
        params.tba_growth,
        value_type=float,
        constraint=gx.NonNegative(),
        description="Procedure-A linear interarrival growth (legacy 0.02).",
    )
    model.add_input(
        TBB_BASE_INPUT,
        params.tbb_base,
        value_type=float,
        constraint=gx.Positive(),
        description="Base procedure-B interarrival mean (legacy EXPER TBB:=3.5).",
    )
    model.add_input(
        TBB_GROWTH_INPUT,
        params.tbb_growth,
        value_type=float,
        constraint=gx.NonNegative(),
        description="Procedure-B linear interarrival growth (legacy 0.01).",
    )

    tba_trajectory = model.add_trajectory(
        TBA_TRAJECTORY,
        unit="time",
        description="Procedure-A mean interarrival TBA updates (legacy STATISTICS TBA).",
    )
    tbb_trajectory = model.add_trajectory(
        TBB_TRAJECTORY,
        unit="time",
        description="Procedure-B mean interarrival TBB updates (legacy STATISTICS TBB).",
    )
    arrivals = model.add_table_recorder(
        ARRIVALS_TABLE,
        ARRIVAL_COLUMNS,
        description=(
            "Generated arrivals from both streams replacing legacy FILE(Arba,TIME,IT): "
            "arrival time, stream node, drawn interarrival IT, and next mean."
        ),
    )
    exit_records = model.add_table_recorder(
        EXIT_RECORDS_TABLE,
        EXIT_RECORD_COLUMNS,
        description=(
            "Every exited person: exit time, person type, priority, and time in "
            "system (legacy TIME-GT / TS)."
        ),
    )

    # Reset on every run so repeated runs of a reusable model are reproducible.
    arrival_means = {"tba": params.tba_base, "tbb": params.tbb_base}

    def reset_arrival_means(ctx: gx.ModelContext) -> tuple[float, float]:
        tba_base = cast("float", ctx.input(TBA_BASE_INPUT))
        tbb_base = cast("float", ctx.input(TBB_BASE_INPUT))
        arrival_means["tba"] = tba_base
        arrival_means["tbb"] = tbb_base
        return tba_base, tbb_base

    def record_exit(ctx: gx.ModelContext, message: gx.Message) -> None:
        """Exit hook: legacy TS:=TIME-GT; TAB(TS,TTS) plus structured records."""
        person = cast("Person", message)
        time_in_system = ctx.now - person.created_at
        ctx.tabulate(time_in_system, TIME_IN_SYSTEM_TABLE)
        ctx.record_row(
            exit_records,
            time=ctx.now,
            person_type=int(person.person_type),
            priority=person.priority,
            time_in_system=time_in_system,
        )

    def varied_service(ctx: gx.ModelContext, base: float) -> float:
        """Legacy base + UNIF(-fraction, fraction) * base."""
        fraction = ctx.stream("service").uniform(
            -params.service_variation,
            params.service_variation,
        )
        return base + fraction * base

    def serve_wa(ctx: gx.ModelContext, message: gx.Message) -> float:
        """Procedure-A window: TA + UNIF(-0.1,0.1) * TA."""
        return varied_service(ctx, cast("Person", message).ta)

    def serve_wb1(ctx: gx.ModelContext, message: gx.Message) -> float:
        """Procedure-B window WB1: TB + UNIF(-0.1,0.1) * TB; wake the gate."""
        duration = varied_service(ctx, cast("Person", message).tb)
        # Admission removed this person from IL_qb1 during the resource scan,
        # so wake the gate for the next reaction pass when a slot frees up.
        ctx.activate_now(gate)
        return duration

    def serve_wb2(ctx: gx.ModelContext, message: gx.Message) -> float:
        """Procedure-B window WB2: TB + FTB(RANDOM) * TB; wake the gate."""
        person = cast("Person", message)
        fraction = cast(
            "float",
            ctx.curve(FTB_CURVE).evaluate(ctx.stream("service").uniform()),
        )
        duration = person.tb + fraction * person.tb
        ctx.activate_now(gate)
        return duration

    def release_wa(ctx: gx.ModelContext, message: gx.Message) -> None:
        """Legacy RELEASE SENDTO(DAB): explicit departure route after WA."""
        ctx.send(message, dab)

    def route_after_a(ctx: gx.ModelContext, _message: gx.Message) -> gx.Node:
        """Legacy DAB: abandon with probability 0.2, otherwise join QG."""
        if ctx.stream("abandon").bernoulli(params.abandonment_probability):
            ctx.increment_metric(
                ABANDONED_COUNT_METRIC,
                1,
                initial=0,
                description=ABANDONED_DESCRIPTION,
            )
            return exit_node
        return queue_g

    def choose_queue(ctx: gx.ModelContext, _message: gx.Message) -> gx.Node:
        """Legacy D12 shortest-queue choice with pending messages included."""
        qb1_load = ctx.list_length(qb1.entry_list) + ctx.list_length(qb1.internal_list)
        qb2_load = ctx.list_length(qb2.entry_list) + ctx.list_length(qb2.internal_list)
        # Strict inequality preserves the legacy tie rule: equal loads go to QB2.
        if qb1_load < qb2_load:
            return qb1
        return qb2

    def downstream_load(ctx: gx.ModelContext) -> int:
        """Total admitted/pending procedure-B queue length tracked by the gate."""
        return (
            ctx.list_length(D12_ENTRY_LIST)
            + ctx.list_length(qb1.entry_list)
            + ctx.list_length(qb1.internal_list)
            + ctx.list_length(qb2.entry_list)
            + ctx.list_length(qb2.internal_list)
        )

    def admit_through_gate(ctx: gx.ModelContext, _message: gx.Message) -> bool:
        """Legacy G condition: pass only while downstream queue length is < 10."""
        # Returning False holds the current and all later messages, the explicit
        # equivalent of the legacy ELSE STOPSCAN branch.
        return downstream_load(ctx) < params.gate_limit

    result_node = gx.Autonomous(RESULT_NODE)
    exit_node = gx.Exit(EXIT_NODE, on_receive=record_exit)

    qa = gx.Line(QA_NODE)
    queue_g = gx.Line(QG_NODE, priority_key=person_priority)
    qb1 = gx.Line(QB1_NODE)
    qb2 = gx.Line(QB2_NODE)

    dab = gx.Decision(
        DAB_NODE,
        entry_list=DAB_ENTRY_LIST,
        on_route=route_after_a,
    )
    d12 = gx.Decision(
        D12_NODE,
        entry_list=D12_ENTRY_LIST,
        on_route=choose_queue,
    )
    gate = gx.Gate(
        GATE_NODE,
        entry_list=queue_g.internal_list,
        on_route=admit_through_gate,
    )
    wa = gx.Resource(
        WA_NODE,
        capacity=1,
        entry_list=qa.internal_list,
        service_time=serve_wa,
        on_release=release_wa,
    )
    wb1 = gx.Resource(
        WB1_NODE,
        capacity=1,
        entry_list=qb1.internal_list,
        service_time=serve_wb1,
    )
    wb2 = gx.Resource(
        WB2_NODE,
        capacity=1,
        entry_list=qb2.internal_list,
        service_time=serve_wb2,
    )

    def arrive_a(ctx: gx.ModelContext) -> None:
        """Legacy INA: draw IT, assign TYPA fields, raise TBA, route to QA."""
        interarrival = ctx.stream("interarrival").exponential(
            arrival_means["tba"],
        )
        person = ctx.create(
            Person,
            person_type=PersonType.TYPA,
            priority=PRIORITY_A,
            ta=params.service_a,
            tb=params.service_b_after_a,
        )
        tba_base = cast("float", ctx.input(TBA_BASE_INPUT))
        tba_growth = cast("float", ctx.input(TBA_GROWTH_INPUT))
        next_mean = tba_base + tba_growth * ctx.now
        arrival_means["tba"] = next_mean
        ctx.increment_metric(
            f"{INA_NODE}.generated",
            1,
            initial=0,
            description="Procedure-A people generated by input node ina.",
        )
        ctx.record_row(
            arrivals,
            time=ctx.now,
            stream=INA_NODE,
            interarrival=interarrival,
            next_mean=next_mean,
        )
        ctx.sample(tba_trajectory, next_mean)
        ctx.set_metric(
            TBA_FINAL_METRIC,
            next_mean,
            unit="time",
            description="Current procedure-A mean interarrival TBA.",
        )
        ctx.send(person, qa)
        ctx.inter_activate(interarrival)

    def arrive_b(ctx: gx.ModelContext) -> None:
        """Legacy INB: draw IT, assign TYPB fields, raise TBB, route to QG."""
        interarrival = ctx.stream("interarrival").exponential(
            arrival_means["tbb"],
        )
        person = ctx.create(
            Person,
            person_type=PersonType.TYPB,
            priority=PRIORITY_B,
            tb=params.service_b_direct,
        )
        tbb_base = cast("float", ctx.input(TBB_BASE_INPUT))
        tbb_growth = cast("float", ctx.input(TBB_GROWTH_INPUT))
        next_mean = tbb_base + tbb_growth * ctx.now
        arrival_means["tbb"] = next_mean
        ctx.increment_metric(
            f"{INB_NODE}.generated",
            1,
            initial=0,
            description="Procedure-B people generated by input node inb.",
        )
        ctx.record_row(
            arrivals,
            time=ctx.now,
            stream=INB_NODE,
            interarrival=interarrival,
            next_mean=next_mean,
        )
        ctx.sample(tbb_trajectory, next_mean)
        ctx.set_metric(
            TBB_FINAL_METRIC,
            next_mean,
            unit="time",
            description="Current procedure-B mean interarrival TBB.",
        )
        ctx.send(person, queue_g)
        ctx.inter_activate(interarrival)

    ina = gx.Input(INA_NODE, on_activate=arrive_a)
    inb = gx.Input(INB_NODE, on_activate=arrive_b)

    def prepare_run(ctx: gx.ModelContext) -> None:
        """Reset mutable arrival-rate state and schedule the Result node."""
        tba_initial, tbb_initial = reset_arrival_means(ctx)
        ctx.increment_metric(
            ABANDONED_COUNT_METRIC,
            0,
            initial=0,
            description=ABANDONED_DESCRIPTION,
        )
        ctx.sample(tba_trajectory, tba_initial)
        ctx.sample(tbb_trajectory, tbb_initial)
        ctx.set_metric(
            TBA_FINAL_METRIC,
            tba_initial,
            unit="time",
            description="Current procedure-A mean interarrival TBA.",
        )
        ctx.set_metric(
            TBB_FINAL_METRIC,
            tbb_initial,
            unit="time",
            description="Current procedure-B mean interarrival TBB.",
        )
        horizon = cast("float", ctx.input(HORIZON_INPUT))
        ctx.schedule_activation(horizon, result_node, priority=1)

    startup = gx.Autonomous(SETUP_NODE, on_activate=prepare_run)

    model.add(ina)
    model.add(inb)
    model.add(qa)
    model.add(wa)
    model.add(dab)
    model.add(queue_g)
    model.add(gate)
    model.add(d12)
    model.add(qb1)
    model.add(qb2)
    model.add(wb1)
    model.add(wb2)
    model.add(exit_node)
    model.add(startup)
    model.add(result_node)

    model.connect(ina, qa)
    model.connect(inb, queue_g)
    model.connect(qa, wa)
    model.connect(wa, dab)
    model.connect(dab, exit_node, queue_g)
    model.connect(queue_g, gate)
    model.connect(gate, d12)
    model.connect(d12, qb1, qb2)
    model.connect(qb1, wb1)
    model.connect(qb2, wb2)
    model.connect(wb1, exit_node)
    model.connect(wb2, exit_node)
    model.connect(exit_node)
    model.connect(startup)
    model.connect(result_node)

    # Reset arrival-rate state before INA runs at time 0; INB starts at 0.2.
    model.activate(startup, at=0.0, priority=-1)
    model.activate(ina, at=0.0)
    model.activate(inb, at=params.first_inb_arrival)
    return model


def run_example(
    parameters: ThreeQueuesParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
    inputs: Mapping[str, object] | None = None,
) -> gx.SimulationResult:
    """Build and run Example 7, returning the immutable result."""
    params = parameters if parameters is not None else ThreeQueuesParameters()
    model = build_model(params)
    resolved = model.resolve_inputs(inputs)
    horizon = cast("float", resolved[HORIZON_INPUT])
    return model.run(
        seed=seed,
        until=horizon,
        cleanup=cleanup,
        inputs=inputs,
    )


parameters = ThreeQueuesParameters()
model = build_model(parameters)
