"""Tests for dynamic and parametric resource capacity updates."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    AutonomousNode,
    ExitNode,
    InputNode,
    InvalidCapacityError,
    NetworkRuntime,
    NodeContext,
    NodeStateError,
    ResourceCapacityEvent,
    ResourceNode,
    ResourceStats,
)
from tests.kernel.helpers import job_schema


def test_capacity_increase_admits_queued_messages_and_updates_stats() -> None:
    events: list[Any] = []

    class Recorder:
        def on_event(self, event: Any) -> None:
            events.append(event)

    exits: list[tuple[float, int]] = []
    produced = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        for index in range(3):
            produced += 1
            ctx.send(ctx.create("job", {"service": 1.0, "priority": produced + index}))

    def enlarge(ctx: NodeContext) -> None:
        assert ctx.resource_capacity("clerk") == 1.0
        ctx.set_resource_capacity(3.0, "clerk")
        assert ctx.resource_capacity("clerk") == 3.0

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("clerk", capacity=1.0, service_time=10.0)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    controller = AutonomousNode("controller", on_activate=enlarge)
    stats = ResourceStats("clerk")
    network = NetworkRuntime(
        nodes=[source, resource, sink, controller],
        messages=[job_schema()],
        connections={"sink": [], "controller": []},
        observers=[stats, Recorder()],
    )
    network.schedule_activation("source", 0.0)
    network.schedule_activation("controller", 0.5)

    network.run(until=1.0)

    assert resource.capacity == 3.0
    assert resource.in_use == 3.0
    assert resource.available == 0.0
    assert [message.id for message in resource.entry_list] == []
    assert [message.id for message in resource.internal_list] == [1, 2, 3]
    assert exits == []

    capacity_events = [event for event in events if isinstance(event, ResourceCapacityEvent)]
    assert capacity_events == [
        ResourceCapacityEvent(
            node_id="clerk",
            time=0.5,
            old_capacity=1.0,
            new_capacity=3.0,
            in_use=1.0,
            available=2.0,
        )
    ]
    summary = stats.summary(1.0)
    assert summary.capacity == 3.0
    assert summary.admitted == 3
    assert summary.in_use_mean == pytest.approx(2.0)
    assert summary.utilisation_mean == pytest.approx(1.0)


def test_capacity_reduction_prevents_admission_until_departures_free_space() -> None:
    exits: list[tuple[float, int]] = []

    def emit(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 1}))
        ctx.send(ctx.create("job", {"service": 2.0, "priority": 2}))
        ctx.send(ctx.create("job", {"service": 3.0, "priority": 3}))

    def shrink(ctx: NodeContext) -> None:
        ctx.set_resource_capacity(1.0, "clerk")

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("clerk", capacity=2.0, service_time=5.0)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    controller = AutonomousNode("controller", on_activate=shrink)
    network = NetworkRuntime(
        nodes=[source, resource, sink, controller],
        messages=[job_schema()],
        connections={"sink": [], "controller": []},
    )
    network.schedule_activation("source", 0.0)
    network.schedule_activation("controller", 1.0)

    network.run(until=1.0)
    assert resource.capacity == 1.0
    assert resource.in_use == 2.0
    assert resource.available == 0.0
    assert [message.id for message in resource.internal_list] == [1, 2]
    assert [message.id for message in resource.entry_list] == [3]

    network.run(until=5.0)
    assert exits == [(5.0, 1), (5.0, 2)]
    assert resource.in_use == 1.0
    assert [message.id for message in resource.internal_list] == [3]
    assert len(resource.entry_list) == 0

    network.run(until=11.0)
    assert exits == [(5.0, 1), (5.0, 2), (10.0, 3)]


def test_capacity_setter_validation_noop_and_no_successor_behavior() -> None:
    resource = ResourceNode("clerk", capacity=1.0)
    resource.capacity = 2.5
    assert resource.capacity == 2.5
    for invalid in (0, -1, float("nan"), float("inf"), True, "2"):
        with pytest.raises(InvalidCapacityError, match="positive finite"):
            resource.set_capacity(cast("Any", invalid))

    source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.set_resource_capacity(2.0),
            ctx.send(ctx.create("job", {"service": 1.0})),
        ),
    )
    network = NetworkRuntime(
        nodes=[source, resource],
        messages=[job_schema()],
        connections={"clerk": []},
    )
    # Source is not a Resource node for the default target.
    network.schedule_activation("source", 0.0)
    with pytest.raises(NodeStateError, match="not a Resource"):
        network.run()

    # Same-value updates are no-ops.
    r2 = ResourceNode("r2", capacity=2.0)
    r2.set_capacity(2.0)
    assert r2.capacity == 2.0

    # A non-Resource node cannot query capacity.
    observer = AutonomousNode("observer", on_activate=lambda ctx: ctx.resource_capacity("observer"))
    wrong = NetworkRuntime(nodes=[observer], connections={"observer": []})
    wrong.schedule_activation("observer", 0.0)
    with pytest.raises(NodeStateError, match="not a Resource"):
        wrong.run()
