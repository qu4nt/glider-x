"""Tests for ResourceNode capacity, allocations, service, and departures."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from gliderx.kernel import (
    Allocation,
    ExitNode,
    InputNode,
    InvalidCapacityError,
    InvalidTimeError,
    ListEventKind,
    ListKind,
    NetworkRuntime,
    NodeConfigurationError,
    NodeContext,
    ResourceNode,
    RoutingError,
)
from tests.kernel.helpers import job_schema


def make_burst_source(count: int, spacing: float = 1.0) -> InputNode:
    produced = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        produced += 1
        ctx.send(ctx.create("job", {"service": float(produced), "priority": produced}))
        if produced < count:
            ctx.schedule_after(spacing)

    return InputNode("source", on_activate=emit)


def build_resource_network(
    source: InputNode,
    resource: ResourceNode,
    exit_node: ExitNode,
) -> NetworkRuntime:
    return NetworkRuntime(
        nodes=[source, resource, exit_node],
        messages=[job_schema()],
        connections={"exit": []},
    )


def test_resource_contention_queues_allocs_and_departs_in_order() -> None:
    exits: list[tuple[float, int, int]] = []
    source = make_burst_source(3)
    resource = ResourceNode("clerk", capacity=1, service_time=5.0)
    exit_node = ExitNode(
        "exit",
        on_receive=lambda ctx, message: exits.append(
            (ctx.now, message.id, int(cast("int", message["priority"])))
        ),
    )
    entry_events = []
    internal_events = []
    resource.entry_list.add_listener(entry_events.append)
    resource.internal_list.add_listener(internal_events.append)
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)

    assert resource.entry_list.name == "EL_clerk"
    assert resource.entry_list.kind is ListKind.ENTRY
    assert resource.internal_list.name == "IL_clerk"
    assert resource.internal_list.kind is ListKind.INTERNAL

    assert network.run(until=2.0) == 3
    assert network.now == 2.0
    assert network.scheduler.peek_time() == 5.0
    assert exits == []
    assert resource.in_use == 1.0
    assert resource.available == 0.0
    assert resource.allocations == (
        Allocation(message_id=1, amount=1.0, admitted_at=0.0, departure_at=5.0),
    )
    assert [message.id for message in resource.entry_list] == [2, 3]
    assert [message.id for message in resource.internal_list] == [1]
    assert [(event.kind, event.message_id, event.time) for event in entry_events] == [
        (ListEventKind.ENTERED, 1, 0.0),
        (ListEventKind.EXITED, 1, 0.0),
        (ListEventKind.ENTERED, 2, 1.0),
        (ListEventKind.ENTERED, 3, 2.0),
    ]
    assert [(event.kind, event.message_id, event.time) for event in internal_events] == [
        (ListEventKind.ENTERED, 1, 0.0),
    ]

    assert network.run(until=5.0) == 1
    assert network.now == 5.0
    assert exits == [(5.0, 1, 1)]
    assert resource.in_use == 1.0
    assert resource.allocations == (
        Allocation(message_id=2, amount=1.0, admitted_at=5.0, departure_at=10.0),
    )
    assert [message.id for message in resource.entry_list] == [3]
    assert [message.id for message in resource.internal_list] == [2]

    assert network.run(until=15.0) == 2
    assert exits == [(5.0, 1, 1), (10.0, 2, 2), (15.0, 3, 3)]
    assert network.now == 15.0
    assert resource.in_use == 0.0
    assert resource.available == 1.0
    assert resource.allocations == ()
    assert resource.entry_list.messages() == ()
    assert resource.internal_list.messages() == ()
    assert resource.entry_list.event_sequence == 6
    assert resource.internal_list.event_sequence == 6
    assert network.scheduler.pending_count == 0


def test_resource_capacity_two_admits_parallel_work_and_frees_capacity() -> None:
    exits: list[tuple[float, int]] = []
    source = make_burst_source(3)
    resource = ResourceNode("clerk", capacity=2, service_time=10.0)
    exit_node = ExitNode(
        "exit",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)

    assert network.run() == 6

    assert exits == [(10.0, 1), (11.0, 2), (20.0, 3)]
    assert network.now == 20.0
    assert resource.in_use == 0.0
    assert resource.allocations == ()
    assert network.scheduler.pending_count == 0


def test_zero_duration_stay_departs_at_the_same_simulation_time() -> None:
    exits: list[tuple[float, int]] = []
    produced = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        produced += 1
        ctx.send(ctx.create("job", {"service": float(produced), "priority": produced}))
        if produced < 2:
            ctx.schedule_after(0.0)

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("instant", capacity=1, service_time=0.0)
    exit_node = ExitNode(
        "exit",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)

    batches = network.run()

    assert batches == 3
    assert network.now == 0.0
    assert exits == [(0.0, 1), (0.0, 2)]
    assert resource.in_use == 0.0
    assert resource.allocations == ()
    assert len(resource.entry_list) == 0
    assert len(resource.internal_list) == 0
    assert network.scheduler.pending_count == 0


def test_service_time_callable_uses_message_and_context() -> None:
    exits: list[tuple[float, int]] = []
    service_calls: list[tuple[float, str, int]] = []

    def emit(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 1}))
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 2}))

    def service_time(ctx: NodeContext, message: Any) -> float:
        service_calls.append((ctx.now, ctx.node.id, int(message["priority"])))
        return 2.0 if message["priority"] == 1 else 4.0

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("clerk", capacity=1, service_time=service_time)
    exit_node = ExitNode(
        "exit",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)

    assert network.run() == 3

    assert service_calls == [(0.0, "clerk", 1), (2.0, "clerk", 2)]
    assert exits == [(2.0, 1), (6.0, 2)]
    assert network.now == 6.0


def test_invalid_service_duration_leaves_request_queued() -> None:
    def bad_service(ctx: NodeContext, message: Any) -> float:
        return -1.0

    source = make_burst_source(1)
    resource = ResourceNode("clerk", capacity=1, service_time=bad_service)
    exit_node = ExitNode("exit")
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)

    with pytest.raises(InvalidTimeError, match="service_time"):
        network.run()

    message = resource.entry_list.first
    assert message is not None
    assert message.id == 1
    assert message.owner is resource.entry_list
    assert message.entered_at == 0.0
    assert message.exited_at is None
    assert resource.in_use == 0.0
    assert resource.allocations == ()
    assert len(resource.internal_list) == 0
    assert network.now == 0.0
    assert len(exit_node.entry_list) == 0


def test_departure_without_successor_raises_and_releases_capacity() -> None:
    source = make_burst_source(1)
    resource = ResourceNode("clerk", capacity=1, service_time=2.0)
    exit_node = ExitNode("exit")
    network = NetworkRuntime(
        nodes=[source, resource, exit_node],
        messages=[job_schema()],
        connections={"clerk": [], "exit": []},
    )
    network.schedule_activation("source", 0.0)

    with pytest.raises(RoutingError, match="no successor"):
        network.run()

    assert network.now == 2.0
    assert resource.in_use == 0.0
    assert resource.allocations == ()
    assert resource.internal_list.messages() == ()
    assert resource.entry_list.messages() == ()


def test_fractional_capacity_uses_unit_requests() -> None:
    source = make_burst_source(1)
    resource = ResourceNode("clerk", capacity=0.5, service_time=1.0)
    exit_node = ExitNode("exit")
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)

    assert network.run() == 1

    assert resource.in_use == 0.0
    assert resource.available == 0.5
    assert resource.allocations == ()
    assert len(resource.entry_list) == 1
    assert len(resource.internal_list) == 0
    assert network.scheduler.pending_count == 0


@pytest.mark.parametrize("capacity", [0, -1, float("nan"), float("inf"), True, "1"])
def test_invalid_capacities_are_rejected(capacity: Any) -> None:
    with pytest.raises(InvalidCapacityError, match="positive finite"):
        ResourceNode("clerk", capacity=cast("Any", capacity))


@pytest.mark.parametrize("service_time", [-0.1, float("nan"), float("inf"), True, "soon"])
def test_invalid_fixed_service_times_are_rejected(service_time: Any) -> None:
    with pytest.raises(NodeConfigurationError, match="service_time"):
        ResourceNode("clerk", service_time=cast("Any", service_time))


def test_resource_properties_and_allocation_snapshots_are_immutable() -> None:
    resource = ResourceNode("clerk", capacity=2.5, service_time=1.5)
    assert resource.capacity == 2.5
    assert resource.available == 2.5
    assert resource.in_use == 0.0
    assert resource.allocations == ()
    source = make_burst_source(1)
    exit_node = ExitNode("exit")
    network = build_resource_network(source, resource, exit_node)
    network.schedule_activation("source", 0.0)
    assert network.run(until=0.0) == 1
    snapshot = resource.allocations[0]
    assert snapshot == Allocation(1, 1.0, 0.0, 1.5)
    with pytest.raises(FrozenInstanceError):
        snapshot.amount = 2.0  # type: ignore[misc]
    assert network.run() == 1
    assert resource.allocations == ()


def test_resource_cannot_be_activated_directly() -> None:
    resource = ResourceNode("clerk")
    network = NetworkRuntime(nodes=[resource])
    with pytest.raises(Exception, match="cannot be activated by a scheduled event"):
        network.schedule_activation("clerk", 1.0)
    assert network.scheduler.pending_count == 0
