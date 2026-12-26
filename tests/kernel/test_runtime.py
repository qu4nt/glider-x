"""Tests for NetworkRuntime connections, scheduling, and routing validation."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    AutonomousNode,
    ExitNode,
    InputNode,
    MessageOwnershipError,
    NetworkRuntime,
    NodeConfigurationError,
    NodeContext,
    NodeStateError,
    ResourceNode,
    RoutingError,
    SimulationClock,
)
from gliderx.spec import NodeKind
from tests.kernel.helpers import job_schema


def test_default_sequence_successors_and_explicit_overrides() -> None:
    source = InputNode("source", message_type="job", payload={"service": 1.0})
    resource = ResourceNode("clerk")
    exit_node = ExitNode("exit")
    finish = AutonomousNode("finish")
    network = NetworkRuntime(
        nodes=[source, resource, exit_node, finish],
        messages=[job_schema()],
    )

    assert network.nodes == (source, resource, exit_node, finish)
    assert network.successors("source") == (resource,)
    assert network.successors("clerk") == (exit_node,)
    assert network.successors("exit") == (finish,)
    assert network.successors("finish") == ()
    assert source.kind is NodeKind.INPUT
    assert resource.kind is NodeKind.RESOURCE
    assert exit_node.kind is NodeKind.EXIT
    assert finish.kind is NodeKind.AUTONOMOUS
    assert network.get_node("clerk") is resource
    with pytest.raises(KeyError, match="missing"):
        network.get_node("missing")

    source2 = InputNode("source", message_type="job", payload={"service": 1.0})
    resource2 = ResourceNode("clerk")
    exit2 = ExitNode("exit")
    finish2 = AutonomousNode("finish")
    custom = NetworkRuntime(
        nodes=[source2, resource2, exit2, finish2],
        messages=[job_schema()],
        connections={"source": "exit", "exit": []},
    )
    assert custom.successors("source") == (exit2,)
    assert custom.successors("clerk") == (exit2,)
    assert custom.successors("exit") == ()
    assert custom.successors("finish") == ()


def test_network_accepts_shared_clock_and_reports_properties() -> None:
    clock = SimulationClock(3.0)
    observer = AutonomousNode("observer")
    network = NetworkRuntime(nodes=[observer], clock=clock)

    assert network.clock is clock
    assert network.now == 3.0
    network.schedule_activation("observer", 5.0)
    network.run()
    assert clock.now == 5.0
    assert network.scheduler.clock is clock
    assert network.messages.schemas() == {}


def test_network_configuration_validation() -> None:
    with pytest.raises(NodeConfigurationError, match="at least one node"):
        NetworkRuntime(nodes=[])

    first = AutonomousNode("node")
    second = AutonomousNode("node")
    with pytest.raises(NodeConfigurationError, match="more than once"):
        NetworkRuntime(nodes=[first, second])

    bare = AutonomousNode("node")
    NetworkRuntime(nodes=[bare])
    with pytest.raises(NodeConfigurationError, match="already attached"):
        NetworkRuntime(nodes=[bare])

    observer = AutonomousNode("observer")
    sink = ExitNode("sink")
    with pytest.raises(NodeConfigurationError, match="source 'ghost'"):
        NetworkRuntime(
            nodes=[observer, sink],
            connections={"ghost": ["sink"]},
        )
    fresh_observer = AutonomousNode("observer")
    fresh_sink = ExitNode("sink")
    with pytest.raises(NodeConfigurationError, match="unknown node 'ghost'"):
        NetworkRuntime(
            nodes=[fresh_observer, fresh_sink],
            connections={"observer": ["ghost"]},
        )
    fresh_observer = AutonomousNode("observer")
    fresh_sink = ExitNode("sink")
    with pytest.raises(NodeConfigurationError, match="more than once"):
        NetworkRuntime(
            nodes=[fresh_observer, fresh_sink],
            connections={"observer": ["sink", "sink"]},
        )


def test_node_id_validation() -> None:
    for node_id in ("", "Upper", "has space", "1node", "with-dash"):
        with pytest.raises(NodeConfigurationError, match="snake_case"):
            AutonomousNode(node_id)


def test_unknown_node_cannot_be_activated() -> None:
    network = NetworkRuntime(nodes=[AutonomousNode("observer")])
    with pytest.raises(NodeConfigurationError, match="Unknown node"):
        network.schedule_activation("missing", 1.0)
    with pytest.raises(NodeConfigurationError, match="Unknown node"):
        network.schedule_activation_after(1.0, "missing")


def test_schedule_activation_after_and_reject_direct_resource_or_exit_activation() -> None:
    calls: list[float] = []
    observer = AutonomousNode("observer", on_activate=lambda ctx: calls.append(ctx.now))
    resource = ResourceNode("clerk")
    exit_node = ExitNode("exit")
    network = NetworkRuntime(
        nodes=[observer, resource, exit_node],
        connections={"observer": [], "clerk": [], "exit": []},
    )
    network.schedule_activation_after(2.5, "observer")
    assert network.run() == 1
    assert calls == [2.5]

    with pytest.raises(NodeStateError, match="cannot be activated by a scheduled event"):
        network.schedule_activation("clerk", 0.0)
    with pytest.raises(NodeStateError, match="cannot be activated by a scheduled event"):
        network.schedule_activation("exit", 0.0)
    with pytest.raises(NodeStateError, match="cannot be activated by a scheduled event"):
        network.schedule_activation_after(1.0, "clerk")


def test_routing_without_any_successor_is_an_error() -> None:
    source = InputNode("source", message_type="job", payload={"service": 1.0})
    network = NetworkRuntime(nodes=[source], messages=[job_schema()])
    network.schedule_activation("source", 0.0)

    with pytest.raises(RoutingError, match="no successor or routing target"):
        network.run()
    assert network.now == 0.0


def _run_hook_routing(
    hook: Any,
    *,
    nodes: list[Any],
) -> tuple[NetworkRuntime, list[Any]]:
    created: list[Any] = []

    def on_activate(ctx: NodeContext) -> None:
        message = ctx.create("job", {"service": 1.0})
        created.append(message)
        hook(ctx, message)

    source = InputNode("source", on_activate=on_activate)
    network = NetworkRuntime(
        nodes=[source, *nodes],
        messages=[job_schema()],
        connections={node.id: [] for node in nodes},
    )
    network.schedule_activation("source", 0.0)
    return network, created


def test_routing_rejects_unknown_duplicate_empty_and_non_accepting_targets() -> None:
    sink = ExitNode("sink")
    network, _ = _run_hook_routing(
        lambda ctx, message: ctx.send(message, targets="ghost"), nodes=[sink]
    )
    with pytest.raises(RoutingError, match="unknown node 'ghost'"):
        network.run()
    assert len(sink.entry_list) == 0

    sink = ExitNode("sink")
    network, _ = _run_hook_routing(
        lambda ctx, message: ctx.send(message, targets=["sink", "sink"]), nodes=[sink]
    )
    with pytest.raises(RoutingError, match="more than once"):
        network.run()
    assert len(sink.entry_list) == 0

    sink = ExitNode("sink")
    network, _ = _run_hook_routing(lambda ctx, message: ctx.send(message, targets=[]), nodes=[sink])
    with pytest.raises(RoutingError, match="empty set"):
        network.run()

    observer = AutonomousNode("observer")
    sink = ExitNode("sink")
    network, _ = _run_hook_routing(
        lambda ctx, message: ctx.send(message, targets="observer"),
        nodes=[sink, observer],
    )
    with pytest.raises(RoutingError, match="cannot receive messages"):
        network.run()


def test_routing_rejects_message_still_owned_by_a_list() -> None:
    sink = ExitNode("sink")

    def hook(ctx: NodeContext, message: Any) -> None:
        sink.entry_list.append(message, at_time=ctx.now)
        ctx.send(message)

    network, created = _run_hook_routing(hook, nodes=[sink])

    with pytest.raises(MessageOwnershipError, match="still owned by list 'EL_sink'"):
        network.run()
    assert created[0].owner is sink.entry_list
    assert network.now == 0.0


def test_failed_delivery_validation_does_not_consume_copy_ids() -> None:
    sink = ExitNode("sink")
    observer = AutonomousNode("observer")
    network, created = _run_hook_routing(
        lambda ctx, message: ctx.send(message, targets=["sink", "observer"]),
        nodes=[sink, observer],
    )

    with pytest.raises(RoutingError, match="cannot receive messages"):
        network.run()
    assert len(sink.entry_list) == 0
    assert created[0].id == 1
    assert network.messages.next_id == 2


def test_target_list_named_as_string_in_network_connections() -> None:
    sink = ExitNode("sink")
    source = InputNode("source", message_type="job", payload={"service": 1.0})
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=[job_schema()],
        connections={"source": "sink", "sink": []},
    )
    assert network.successors("source") == (sink,)
    network.schedule_activation("source", 0.0)
    network.run()
    assert len(sink.entry_list) == 0


def test_exit_and_autonomous_nodes_have_expected_message_capabilities() -> None:
    exit_node = ExitNode("exit")
    observer = AutonomousNode("observer")
    assert exit_node.accepts_messages
    assert exit_node.entry_list.name == "EL_exit"
    assert not observer.accepts_messages
    assert observer.entry_list is None
    assert cast("Any", exit_node.allow_scheduled_activation) is False
    assert cast("Any", observer.allow_scheduled_activation) is True
