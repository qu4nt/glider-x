"""GLIDER Example 6: Port with Four Kinds of Ships, migrated to GLIDER-X.

Ships arrive at a port with empirical interarrival times and take one of four
types (Freighter, Bulk, Tourist, Repair) according to the legacy frequency
function. Each type is routed to its own pier Resource: Freighter, Bulk, and
Repair service times come from empirical inverse-CDF curves, while Tourist
ships draw a Stopping/Visit/Transfer subtype and a subtype-specific triangular
service time. On completion, ships are routed to ExitA, ExitB, or ExitC by
their exit class. The Result node reports the mean and standard deviation of
waiting times at each pier entry list after 180 days (4320 hours).

Capacities can be varied through the scenario inputs ``freighter_berths``,
``tourist_berths``, ``bulk_berths``, and ``repair_berths`` without editing the
model.

Run from the repository root:

    uv run glider-x run examples/port_ships.py --seed 42

The module-level ``model`` uses the legacy default parameters. Use
``build_model`` or ``run_example`` to vary scenario parameters or inputs.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, cast

import gliderx as gx

MODEL_NAME = "port_ships"
HARBOR_NODE = "harbor"
FREIGHTER_BERTH = "frei_berth"
BULK_BERTH = "bulk_berth"
TOURIST_BERTH = "tour_berth"
REPAIR_BERTH = "repair_berth"
DEC_EXIT_NODE = "dec_exit"
EXIT_A_NODE = "exit_a"
EXIT_B_NODE = "exit_b"
EXIT_C_NODE = "exit_c"
RESULT_NODE = "result"
CAPACITY_SETUP_NODE = "apply_berth_capacities"

FTBARR_CURVE = "ftbarr"
FTYPE_CURVE = "ftype"
TFREIG_CURVE = "tfreig"
TBULK_CURVE = "tbulk"
TREPAIR_CURVE = "trepair"
FTYP_TUR_CURVE = "ftyp_tur"
FCLA_EXIT_CURVE = "fcla_exit"

FREIGHTER_BERTHS_INPUT = "freighter_berths"
TOURIST_BERTHS_INPUT = "tourist_berths"
BULK_BERTHS_INPUT = "bulk_berths"
REPAIR_BERTHS_INPUT = "repair_berths"
DEFAULT_FREIGHTER_BERTHS = 5
DEFAULT_TOURIST_BERTHS = 3
DEFAULT_BULK_BERTHS = 2
DEFAULT_REPAIR_BERTHS = 1

HORIZON = 180.0 * 24.0
NO_TOURIST_TYPE = 0

BERTH_SERVICES_TABLE = "berth_services"
BERTH_SERVICE_COLUMNS = (
    "arrived_at",
    "started_at",
    "berth",
    "ship_type",
    "tourist_type",
    "service_time",
)

PIER_WAIT_REPORTS = (
    ("freighter", FREIGHTER_BERTH),
    ("tourist", TOURIST_BERTH),
    ("bulk", BULK_BERTH),
    ("repair", REPAIR_BERTH),
)


class ShipType(gx.Enum):
    """Legacy ``TTypShip`` values, in declaration order."""

    FREIGHTER = 1
    BULK = 2
    TOURIST = 3
    REPAIR = 4


class TouristType(gx.Enum):
    """Legacy ``TTypTur`` tourist subtypes."""

    STOPPING = 1
    VISIT = 2
    TRANSFER = 3


class ExitClass(gx.Enum):
    """Legacy ``TExit`` exit classes."""

    A = 1
    B = 2
    C = 3


TOURIST_TRIANGULAR_PARAMETERS = (
    (TouristType.STOPPING, 5.0, 6.0, 8.0),
    (TouristType.VISIT, 27.0, 40.0, 47.0),
    (TouristType.TRANSFER, 72.0, 93.0, 130.0),
)


class Ship(gx.Message):
    """A ship message carrying the legacy ``ShipType`` field."""

    ship_type: ShipType


@gx.parameters
class PortParameters:
    """Scenario parameters corresponding to the legacy INIT horizon."""

    horizon: Annotated[float, gx.Positive()] = HORIZON


def build_model(parameters: PortParameters | None = None) -> gx.Model:
    """Build the four-pier port model for the supplied scenario parameters."""
    params = parameters if parameters is not None else PortParameters()
    model = gx.Model(
        MODEL_NAME,
        description=(
            "GLIDER Example 6: a harbour with four ship types, empirical "
            "interarrival and service curves, subtype-dependent tourist "
            "triangular service, configurable pier berth capacities, and "
            "type-based exit-class routing."
        ),
    )

    model.add_input(
        FREIGHTER_BERTHS_INPUT,
        DEFAULT_FREIGHTER_BERTHS,
        constraint=gx.PositiveInt(),
        description="Number of berths at the Freighter pier (legacy M_FreiBerth).",
    )
    model.add_input(
        TOURIST_BERTHS_INPUT,
        DEFAULT_TOURIST_BERTHS,
        constraint=gx.PositiveInt(),
        description="Number of berths at the Tourist pier (legacy M_TourBerth).",
    )
    model.add_input(
        BULK_BERTHS_INPUT,
        DEFAULT_BULK_BERTHS,
        constraint=gx.PositiveInt(),
        description="Number of berths at the Bulk pier (legacy M_BulkBerth).",
    )
    model.add_input(
        REPAIR_BERTHS_INPUT,
        DEFAULT_REPAIR_BERTHS,
        constraint=gx.PositiveInt(),
        description="Number of berths at the Repair pier (legacy M_RepairBerth).",
    )

    model.add_curve(
        gx.Curve.polyg(
            [
                (0.0, 0.5),
                (0.2, 1.0),
                (0.3, 2.0),
                (0.35, 2.5),
                (0.40, 3.5),
                (0.45, 3.9),
                (0.50, 4.1),
                (0.55, 4.8),
                (0.60, 5.0),
                (0.70, 5.5),
                (0.80, 6.0),
                (0.90, 6.25),
                (1.0, 6.5),
            ],
            name=FTBARR_CURVE,
        )
    )
    model.add_curve(
        gx.Curve.freq(
            [
                (ShipType.FREIGHTER, 611),
                (ShipType.BULK, 423),
                (ShipType.TOURIST, 212),
                (ShipType.REPAIR, 15),
            ],
            name=FTYPE_CURVE,
        )
    )
    model.add_curve(
        gx.Curve.spline(
            [(0, 7), (0.2, 13), (0.4, 15), (0.6, 19), (0.8, 21), (1, 22)],
            name=TFREIG_CURVE,
        )
    )
    model.add_curve(
        gx.Curve.spline(
            [(0, 9), (0.2, 12), (0.4, 16), (0.6, 19.5), (0.8, 22), (1, 22.5)],
            name=TBULK_CURVE,
        )
    )
    model.add_curve(
        gx.Curve.polyg(
            [(0, 55), (0.3, 72), (0.7, 81), (0.9, 88), (1, 90)],
            name=TREPAIR_CURVE,
        )
    )
    model.add_curve(
        gx.Curve.freq(
            [
                (TouristType.STOPPING, 75),
                (TouristType.VISIT, 122),
                (TouristType.TRANSFER, 15),
            ],
            name=FTYP_TUR_CURVE,
        )
    )
    model.add_curve(
        gx.Curve.disc(
            [
                (ShipType.FREIGHTER, ExitClass.A),
                (ShipType.BULK, ExitClass.A),
                (ShipType.TOURIST, ExitClass.B),
                (ShipType.REPAIR, ExitClass.C),
            ],
            name=FCLA_EXIT_CURVE,
        )
    )

    min_stay = gx.Array.for_enum(TouristType, default=0.0)
    mode_stay = gx.Array.for_enum(TouristType, default=0.0)
    max_stay = gx.Array.for_enum(TouristType, default=0.0)
    for tourist_type, low, mode, high in TOURIST_TRIANGULAR_PARAMETERS:
        min_stay[tourist_type] = low
        mode_stay[tourist_type] = mode
        max_stay[tourist_type] = high

    berth_services = model.add_table_recorder(
        BERTH_SERVICES_TABLE,
        BERTH_SERVICE_COLUMNS,
        description=(
            "One row per pier admission: ship arrival and service start times, "
            "berth, ship type, tourist subtype (0 when not applicable), and "
            "sampled service time."
        ),
    )

    def record_service(
        ctx: gx.ModelContext,
        ship: Ship,
        *,
        berth: str,
        tourist_type: int,
        service_time: float,
    ) -> None:
        ctx.record_row(
            berth_services,
            arrived_at=ship.created_at,
            started_at=ctx.now,
            berth=berth,
            ship_type=int(ship.ship_type),
            tourist_type=tourist_type,
            service_time=service_time,
        )

    def serve_freighter(ctx: gx.ModelContext, message: gx.Message) -> float:
        ship = cast("Ship", message)
        duration = cast(
            "float",
            ctx.curve(TFREIG_CURVE).evaluate(ctx.stream("service").uniform()),
        )
        record_service(
            ctx,
            ship,
            berth=FREIGHTER_BERTH,
            tourist_type=NO_TOURIST_TYPE,
            service_time=duration,
        )
        return duration

    def serve_bulk(ctx: gx.ModelContext, message: gx.Message) -> float:
        ship = cast("Ship", message)
        duration = cast(
            "float",
            ctx.curve(TBULK_CURVE).evaluate(ctx.stream("service").uniform()),
        )
        record_service(
            ctx,
            ship,
            berth=BULK_BERTH,
            tourist_type=NO_TOURIST_TYPE,
            service_time=duration,
        )
        return duration

    def serve_tourist(ctx: gx.ModelContext, message: gx.Message) -> float:
        ship = cast("Ship", message)
        tourist_type = cast(
            "TouristType",
            ctx.curve(FTYP_TUR_CURVE).sample(ctx.stream("tourist_type")),
        )
        duration = ctx.stream("service").triangular(
            cast("float", min_stay[tourist_type]),
            cast("float", mode_stay[tourist_type]),
            cast("float", max_stay[tourist_type]),
        )
        record_service(
            ctx,
            ship,
            berth=TOURIST_BERTH,
            tourist_type=int(tourist_type),
            service_time=duration,
        )
        return duration

    def serve_repair(ctx: gx.ModelContext, message: gx.Message) -> float:
        ship = cast("Ship", message)
        duration = cast(
            "float",
            ctx.curve(TREPAIR_CURVE).evaluate(ctx.stream("service").uniform()),
        )
        record_service(
            ctx,
            ship,
            berth=REPAIR_BERTH,
            tourist_type=NO_TOURIST_TYPE,
            service_time=duration,
        )
        return duration

    frei_berth = gx.Resource(
        FREIGHTER_BERTH,
        capacity=DEFAULT_FREIGHTER_BERTHS,
        service_time=serve_freighter,
    )
    tour_berth = gx.Resource(
        TOURIST_BERTH,
        capacity=DEFAULT_TOURIST_BERTHS,
        service_time=serve_tourist,
    )
    bulk_berth = gx.Resource(
        BULK_BERTH,
        capacity=DEFAULT_BULK_BERTHS,
        service_time=serve_bulk,
    )
    repair_berth = gx.Resource(
        REPAIR_BERTH,
        capacity=DEFAULT_REPAIR_BERTHS,
        service_time=serve_repair,
    )
    berths: dict[ShipType, gx.Resource] = {
        ShipType.FREIGHTER: frei_berth,
        ShipType.BULK: bulk_berth,
        ShipType.TOURIST: tour_berth,
        ShipType.REPAIR: repair_berth,
    }

    def harbor_arrival(ctx: gx.ModelContext) -> None:
        """Legacy Harbor: draw interarrival and type, route to the type's pier."""
        ship_type = cast(
            "ShipType",
            ctx.curve(FTYPE_CURVE).sample(ctx.stream("ship_type")),
        )
        ship = ctx.create(Ship, ship_type=ship_type)
        ctx.increment_metric(
            f"{HARBOR_NODE}.generated",
            1,
            initial=0,
            description="Ships generated by the Harbor Input node.",
        )
        ctx.send(ship, berths[ship_type])
        interarrival = cast(
            "float",
            ctx.curve(FTBARR_CURVE).evaluate(ctx.stream("interarrival").uniform()),
        )
        ctx.inter_activate(interarrival)

    harbor = gx.Input(HARBOR_NODE, on_activate=harbor_arrival)

    capacity_inputs = (
        (FREIGHTER_BERTHS_INPUT, frei_berth),
        (TOURIST_BERTHS_INPUT, tour_berth),
        (BULK_BERTHS_INPUT, bulk_berth),
        (REPAIR_BERTHS_INPUT, repair_berth),
    )

    def apply_berth_capacities(ctx: gx.ModelContext) -> None:
        """Apply scenario-input berth counts before the first Harbor arrival."""
        for input_name, berth in capacity_inputs:
            ctx.set_resource_capacity(cast("float", ctx.input(input_name)), berth)

    capacity_setup = gx.Autonomous(
        CAPACITY_SETUP_NODE,
        on_activate=apply_berth_capacities,
    )

    exit_nodes: dict[ExitClass, gx.Exit] = {
        ExitClass.A: gx.Exit(EXIT_A_NODE),
        ExitClass.B: gx.Exit(EXIT_B_NODE),
        ExitClass.C: gx.Exit(EXIT_C_NODE),
    }

    def route_exit_class(ctx: gx.ModelContext, message: gx.Message) -> gx.Exit:
        """Legacy DecExit: map the ship type through FClaExit to an exit node."""
        ship = cast("Ship", message)
        exit_class = cast(
            "ExitClass",
            ctx.curve(FCLA_EXIT_CURVE).evaluate(ship.ship_type),
        )
        return exit_nodes[exit_class]

    dec_exit = gx.Decision(DEC_EXIT_NODE, on_route=route_exit_class)

    def report_wait_statistics(ctx: gx.ModelContext) -> None:
        """Legacy RESUL: publish MSTL/DMSTL for each pier and stop."""
        for label, berth in PIER_WAIT_REPORTS:
            entry_list = f"EL_{berth}"
            ctx.set_metric(
                f"mean_wait_{label}",
                ctx.list_wait_mean(entry_list),
                unit="time",
                description=f"Mean wait in {entry_list} (legacy MSTL).",
            )
            ctx.set_metric(
                f"wait_std_dev_{label}",
                ctx.list_wait_std_dev(entry_list),
                unit="time",
                description=f"Wait standard deviation in {entry_list} (legacy DMSTL).",
            )
        ctx.set_metric(
            "result.reported_at",
            ctx.now,
            unit="time",
            description="Time at which Autonomous node 'result' ran.",
        )
        ctx.end_simulation()

    result_node = gx.Autonomous(RESULT_NODE, on_activate=report_wait_statistics)

    model.add(harbor)
    model.add(capacity_setup)
    model.add(frei_berth)
    model.add(tour_berth)
    model.add(bulk_berth)
    model.add(repair_berth)
    model.add(dec_exit)
    model.add(exit_nodes[ExitClass.A])
    model.add(exit_nodes[ExitClass.B])
    model.add(exit_nodes[ExitClass.C])
    model.add(result_node)

    model.connect(harbor)
    model.connect(capacity_setup)
    model.connect(frei_berth, dec_exit)
    model.connect(tour_berth, dec_exit)
    model.connect(bulk_berth, dec_exit)
    model.connect(repair_berth, dec_exit)
    model.connect(
        dec_exit,
        exit_nodes[ExitClass.A],
        exit_nodes[ExitClass.B],
        exit_nodes[ExitClass.C],
    )
    model.connect(exit_nodes[ExitClass.A])
    model.connect(exit_nodes[ExitClass.B])
    model.connect(exit_nodes[ExitClass.C])
    model.connect(result_node)

    # Apply capacity overrides at time 0 before Harbor generates its first ship.
    model.activate(capacity_setup, at=0.0, priority=-1)
    model.activate(harbor, at=0.0)
    # Stop at the legacy RESUL activation time after same-time events.
    model.activate(result_node, at=params.horizon, priority=1)
    return model


def run_example(
    parameters: PortParameters | None = None,
    *,
    seed: int = 42,
    cleanup: bool = True,
    inputs: Mapping[str, object] | None = None,
) -> gx.SimulationResult:
    """Build and run Example 6, returning the immutable result."""
    params = parameters if parameters is not None else PortParameters()
    return build_model(params).run(
        seed=seed,
        until=params.horizon,
        cleanup=cleanup,
        inputs=inputs,
    )


parameters = PortParameters()
model = build_model(parameters)
