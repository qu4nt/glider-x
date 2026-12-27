"""Tests for custom resource release hooks and explicit held capacity."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    AutonomousNode,
    ExitNode,
    HeldAllocation,
    InputNode,
    NetworkRuntime,
    NodeConfigurationError,
    NodeContext,
    NodeStateError,
    ResourceEvent,
    ResourceEventKind,
    ResourceNode,
    ResourceStats,
)
from tests.kernel.helpers import job_schema


def _single_job_network(
    release: Any,
    *,
    exits_main: list[tuple[float, int, object]],
    exits_alternate: list[tuple[float, int, object]],
    service_time: float = 2.0,
) -> tuple[NetworkRuntime, ResourceNode]:
    source = InputNode(
        "source",
        on_activate=lambda ctx: ctx.send(
            ctx.create("job", {"service": service_time, "priority": 1})
        ),
    )
    resource = ResourceNode(
        "clerk",
        capacity=1,
        service_time=service_time,
        on_release=release,
    )
    alternate = ExitNode(
        "alternate",
        on_receive=lambda ctx, message: exits_alternate.append(
            (ctx.now, message.id, message["priority"])
        ),
    )
    main = ExitNode(
        "main",
        on_receive=lambda ctx, message: exits_main.append(
            (ctx.now, message.id, message["priority"])
        ),
    )
    network = NetworkRuntime(
        nodes=[source, resource, alternate, main],
        messages=[job_schema()],
        connections={"clerk": ("main",), "alternate": (), "main": ()},
    )
    network.schedule_activation("source", 0.0)
    return network, resource


def test_release_hook_runs_before_free_and_can_modify_and_route() -> None:
    exits_main: list[tuple[float, int, object]] = []
    exits_alternate: list[tuple[float, int, object]] = []
    observed: list[tuple[float, float, float, float, float, object, float]] = []

    def release(ctx: NodeContext, message: Any) -> None:
        observed.append(
            (
                ctx.now,
                ctx.resource_in_use(),
                ctx.resource_available(),
                ctx.resource_capacity(),
                ctx.held_resource_capacity(),
                message["priority"],
                ctx.resource_in_use(),
            )
        )
        message["priority"] = 7
        ctx.send(message, "alternate")

    network, resource = _single_job_network(
        release,
        exits_main=exits_main,
        exits_alternate=exits_alternate,
    )
    stats = ResourceStats("clerk")
    network.add_observer(stats)

    network.run()

    assert observed == [(2.0, 1.0, 0.0, 1.0, 0.0, 1, 1.0)]
    assert exits_alternate == [(2.0, 1, 7)]
    assert exits_main == []
    assert resource.in_use == 0.0
    assert resource.available == 1.0
    assert resource.allocations == ()
    assert resource.held_allocations == ()
    summary = stats.summary(4.0)
    assert summary.admitted == 1
    assert summary.departed == 1
    assert summary.active == 0
    assert summary.in_use_mean == pytest.approx(0.5)
    assert summary.allocated_time == pytest.approx(2.0)


def test_release_hook_can_adjust_state_and_use_default_route() -> None:
    exits_main: list[tuple[float, int, object]] = []
    exits_alternate: list[tuple[float, int, object]] = []

    def release(ctx: NodeContext, message: Any) -> None:
        seen_now.append(ctx.now)
        message["priority"] = 9
        message["label"] = "vip"

    seen_now: list[float] = []
    network, resource = _single_job_network(
        release,
        exits_main=exits_main,
        exits_alternate=exits_alternate,
    )

    network.run()

    assert seen_now == [2.0]
    assert exits_main == [(2.0, 1, 9)]
    assert exits_alternate == []
    assert resource.in_use == 0.0


def test_release_hook_can_hold_capacity_and_release_it_later() -> None:
    exits: list[tuple[float, int, object]] = []
    events: list[ResourceEvent] = []
    control_seen: list[tuple[object, ...]] = []

    class Recorder:
        def on_event(self, event: Any) -> None:
            if isinstance(event, ResourceEvent) and event.node_id == "clerk":
                events.append(event)

    def emit_first(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 1}))
        ctx.schedule_after(0.5)

    def emit_second(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 2}))

    calls = 0

    def schedule_next(ctx: NodeContext) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            emit_first(ctx)
        else:
            emit_second(ctx)

    def release(ctx: NodeContext, message: Any) -> None:
        if message["priority"] == 1:
            ctx.hold_resource_release()
        ctx.send(message, "alternate")

    def controller(ctx: NodeContext) -> None:
        control_seen.append(
            (
                "before",
                ctx.now,
                ctx.resource_in_use("clerk"),
                ctx.resource_available("clerk"),
                ctx.held_resource_capacity("clerk"),
            )
        )
        freed = ctx.release_resource("clerk")
        control_seen.append(
            (
                "released",
                freed,
                ctx.resource_in_use("clerk"),
                ctx.resource_available("clerk"),
                ctx.held_resource_capacity("clerk"),
            )
        )

    source = InputNode("source", on_activate=schedule_next)
    resource = ResourceNode(
        "clerk",
        capacity=1,
        service_time=1.0,
        on_release=release,
    )
    alternate = ExitNode(
        "alternate",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id, message["priority"])),
    )
    controller_node = AutonomousNode("controller", on_activate=controller)
    stats = ResourceStats("clerk")
    network = NetworkRuntime(
        nodes=[source, resource, alternate, controller_node],
        messages=[job_schema()],
        connections={"clerk": ("alternate",), "alternate": (), "controller": ()},
        observers=[stats, Recorder()],
    )
    network.schedule_activation("source", 0.0)
    network.schedule_activation("controller", 2.0)

    network.run(until=1.5)
    assert exits == [(1.0, 1, 1)]
    assert resource.in_use == 1.0
    assert resource.available == 0.0
    assert resource.held_in_use == 1.0
    assert resource.held_allocations == (
        HeldAllocation(
            message_id=1,
            amount=1.0,
            admitted_at=0.0,
            scheduled_departure_at=1.0,
            held_at=1.0,
        ),
    )
    assert [message.id for message in resource.entry_list] == [2]
    assert resource.internal_list.messages() == ()
    assert resource.allocations == ()
    held_summary = stats.summary(1.5)
    assert held_summary.admitted == 1
    assert held_summary.departed == 0
    assert held_summary.active == 1
    assert held_summary.in_use_mean == pytest.approx(1.0)
    assert held_summary.in_use_final == 1.0
    assert held_summary.allocated_time == pytest.approx(1.5)
    assert [event.kind for event in events] == [ResourceEventKind.ADMITTED]

    network.run(until=4.0)
    assert control_seen == [
        ("before", 2.0, 1.0, 0.0, 1.0),
        ("released", 1.0, 0.0, 1.0, 0.0),
    ]
    assert exits == [(1.0, 1, 1), (3.0, 2, 2)]
    assert resource.in_use == 0.0
    assert resource.available == 1.0
    assert resource.held_allocations == ()
    assert resource.allocations == ()
    assert resource.entry_list.messages() == ()
    departed = [event for event in events if event.kind is ResourceEventKind.DEPARTED]
    assert [(event.time, event.message_id, event.amount) for event in departed] == [
        (2.0, 1, 1.0),
        (3.0, 2, 1.0),
    ]
    assert departed[0].admitted_at == 0.0
    assert departed[0].departure_at == 2.0
    final_summary = stats.summary(4.0)
    assert final_summary.admitted == 2
    assert final_summary.departed == 2
    assert final_summary.active == 0
    assert final_summary.in_use_mean == pytest.approx(3.0 / 4.0)
    assert final_summary.in_use_variance == pytest.approx(0.75 - 0.75**2)
    assert final_summary.allocated_time == pytest.approx(3.0)


def test_multiple_held_allocations_release_in_fifo_order_and_quantities() -> None:
    exits: list[tuple[float, int]] = []
    seen: list[tuple[object, ...]] = []

    def emit(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 1}))
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 2}))

    def release(ctx: NodeContext, message: Any) -> None:
        del message
        ctx.hold_resource_release()
        # Default routing after hook.

    def controller(ctx: NodeContext) -> None:
        seen.append(
            (
                "before",
                ctx.now,
                ctx.resource_in_use("clerk"),
                ctx.held_resource_capacity("clerk"),
                tuple(item.message_id for item in resource.held_allocations),
            )
        )
        first = ctx.release_resource("clerk", 1.0)
        seen.append(
            (
                "first",
                first,
                ctx.resource_in_use("clerk"),
                ctx.resource_available("clerk"),
                tuple(item.message_id for item in resource.held_allocations),
            )
        )
        second = ctx.release_resource("clerk", 1.0)
        seen.append(
            (
                "second",
                second,
                ctx.resource_in_use("clerk"),
                ctx.resource_available("clerk"),
                resource.held_allocations,
            )
        )

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode(
        "clerk",
        capacity=2,
        service_time=1.0,
        on_release=release,
    )
    sink = ExitNode("sink", on_receive=lambda ctx, message: exits.append((ctx.now, message.id)))
    controller_node = AutonomousNode("controller", on_activate=controller)
    stats = ResourceStats("clerk")
    network = NetworkRuntime(
        nodes=[source, resource, sink, controller_node],
        messages=[job_schema()],
        connections={"controller": ()},
        observers=[stats],
    )
    network.schedule_activation("source", 0.0)
    network.schedule_activation("controller", 2.0)

    network.run()
    assert exits == [(1.0, 1), (1.0, 2)]
    assert seen == [
        ("before", 2.0, 2.0, 2.0, (1, 2)),
        ("first", 1.0, 1.0, 1.0, (2,)),
        ("second", 1.0, 0.0, 2.0, ()),
    ]
    assert resource.in_use == 0.0
    assert resource.available == 2.0
    assert resource.held_allocations == ()
    summary = stats.summary(3.0)
    assert summary.admitted == 2
    assert summary.departed == 2
    assert summary.active == 0
    assert summary.in_use_mean == pytest.approx(4.0 / 3.0)
    assert summary.allocated_time == pytest.approx(4.0)


def test_release_control_validation_and_errors() -> None:
    with pytest.raises(NodeConfigurationError, match="on_release"):
        ResourceNode("clerk", on_release=cast("Any", 5))

    source = InputNode(
        "source",
        on_activate=lambda ctx: ctx.send(ctx.create("job", {"service": 1.0, "priority": 1})),
    )
    resource = ResourceNode("clerk", capacity=1, service_time=1.0)
    sink = ExitNode("sink")
    bad_hold = AutonomousNode(
        "bad_hold",
        on_activate=lambda ctx: ctx.hold_resource_release(),
    )
    network = NetworkRuntime(
        nodes=[source, resource, sink, bad_hold],
        messages=[job_schema()],
        connections={"bad_hold": ()},
    )
    network.schedule_activation("source", 0.0)
    network.schedule_activation("bad_hold", 0.5)
    with pytest.raises(NodeStateError, match="only valid inside a Resource on_release"):
        network.run()

    resource2 = ResourceNode("clerk", capacity=1, service_time=1.0)
    sink2 = ExitNode("sink")
    no_held = AutonomousNode("no_held", on_activate=lambda ctx: ctx.release_resource("clerk"))
    network2 = NetworkRuntime(
        nodes=[resource2, sink2, no_held],
        connections={"clerk": ("sink",), "sink": (), "no_held": ()},
    )
    network2.schedule_activation("no_held", 0.0)
    with pytest.raises(NodeStateError, match="held capacity"):
        network2.run()

    wrong_target = AutonomousNode("wrong", on_activate=lambda ctx: ctx.release_resource("sink"))
    network3 = NetworkRuntime(
        nodes=[ResourceNode("clerk"), ExitNode("sink"), wrong_target],
        connections={"wrong": ()},
    )
    network3.schedule_activation("wrong", 0.0)
    with pytest.raises(NodeStateError, match="not a Resource"):
        network3.run()

    fresh = ResourceNode("fresh")
    for amount in (0, -1, float("nan"), float("inf"), True, "1"):
        with pytest.raises(NodeStateError, match="positive"):
            fresh.release_held(cast("Any", amount))
    with pytest.raises(NodeStateError, match="held capacity"):
        fresh.release_held(1.0)

    # Releasing a fraction of a held unit allocation is rejected without mutating state.
    fractional_exits: list[tuple[float, int]] = []
    fractional_source = InputNode(
        "source",
        on_activate=lambda ctx: ctx.send(ctx.create("job", {"service": 1.0, "priority": 1})),
    )
    fractional_resource = ResourceNode(
        "clerk",
        capacity=1,
        service_time=1.0,
        on_release=lambda ctx, message: ctx.hold_resource_release(),
    )
    fractional_sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: fractional_exits.append((ctx.now, message.id)),
    )
    fractional_controller = AutonomousNode(
        "controller",
        on_activate=lambda ctx: ctx.release_resource("clerk", 0.5),
    )
    fractional_network = NetworkRuntime(
        nodes=[fractional_source, fractional_resource, fractional_sink, fractional_controller],
        messages=[job_schema()],
        connections={"controller": ()},
    )
    fractional_network.schedule_activation("source", 0.0)
    fractional_network.schedule_activation("controller", 2.0)
    with pytest.raises(NodeStateError, match="partially release"):
        fractional_network.run()
    assert fractional_resource.in_use == 1.0
    assert fractional_resource.held_in_use == 1.0
    assert fractional_exits == [(1.0, 1)]
