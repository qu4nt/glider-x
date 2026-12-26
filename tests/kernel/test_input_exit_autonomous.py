"""Tests for InputNode, ExitNode, and AutonomousNode behaviour."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    AutonomousNode,
    ExitNode,
    InputNode,
    InvalidTimeError,
    ListEventKind,
    NetworkRuntime,
    NodeConfigurationError,
    NodeContext,
    RoutingError,
)
from gliderx.spec import MessageSpec
from tests.kernel.helpers import job_schema


def job_messages() -> list[MessageSpec]:
    return [job_schema()]


def test_input_uses_default_successor_and_interarrival() -> None:
    received: list[tuple[float, int, object, object]] = []
    source = InputNode(
        "source",
        message_type="job",
        payload={"priority": 3, "service": 2},
        interarrival=4.0,
    )
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append(
            (ctx.now, message.id, message["priority"], message["service"])
        ),
    )
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=job_messages(),
        connections={"sink": []},
    )

    assert source.successors == (sink,)
    assert source.entry_list is None
    handle = network.schedule_activation("source", 1.0)
    assert handle.label == "activate:source"
    assert handle.time == 1.0
    assert network.run(until=9.0) == 3

    assert received == [
        (1.0, 1, 3, 2.0),
        (5.0, 2, 3, 2.0),
        (9.0, 3, 3, 2.0),
    ]
    assert network.now == 9.0
    assert network.scheduler.peek_time() == 13.0
    assert network.scheduler.pending_count == 1
    assert len(sink.entry_list) == 0


def test_input_hook_sends_to_multiple_explicit_targets_as_independent_copies() -> None:
    received_a: list[tuple[int, int, int | None, int | None, object, float]] = []
    received_b: list[tuple[int, int, int | None, int | None, object, float]] = []
    roots: list[Any] = []

    def emit(ctx: NodeContext) -> None:
        root = ctx.create("job", {"service": 2.5})
        roots.append(root)
        delivered = ctx.send(root, targets=["exit_a", "exit_b"])
        assert len(delivered) == 2

    def receive_a(ctx: NodeContext, message: Any) -> None:
        received_a.append(
            (
                message.id,
                message.root_id,
                message.parent_id,
                message.copy_index,
                message["service"],
                ctx.now,
            )
        )
        message["service"] = 99.0

    def receive_b(ctx: NodeContext, message: Any) -> None:
        received_b.append(
            (
                message.id,
                message.root_id,
                message.parent_id,
                message.copy_index,
                message["service"],
                ctx.now,
            )
        )

    source = InputNode("source", on_activate=emit)
    exit_a = ExitNode("exit_a", on_receive=receive_a)
    exit_b = ExitNode("exit_b", on_receive=receive_b)
    network = NetworkRuntime(
        nodes=[source, exit_a, exit_b],
        messages=job_messages(),
        connections={"exit_a": [], "exit_b": []},
    )
    network.schedule_activation("source", 2.0)

    assert network.run(until=2.0) == 1

    assert roots[0].id == 1
    assert received_a == [(2, 1, 1, 0, 2.5, 2.0)]
    assert received_b == [(3, 1, 1, 1, 2.5, 2.0)]
    assert roots[0].owner is None
    assert len(exit_a.entry_list) == 0
    assert len(exit_b.entry_list) == 0
    assert network.messages.next_id == 4


def test_input_hook_single_explicit_target_receives_original_message() -> None:
    received: list[int] = []
    roots: list[Any] = []

    def emit(ctx: NodeContext) -> None:
        message = ctx.create("job", {"service": 1.0})
        roots.append(message)
        delivered = ctx.send(message, "exit_b")
        assert delivered == (message,)

    source = InputNode("source", on_activate=emit)
    exit_a = ExitNode("exit_a", on_receive=lambda ctx, message: received.append(100))
    exit_b = ExitNode("exit_b", on_receive=lambda ctx, message: received.append(message.id))
    network = NetworkRuntime(
        nodes=[source, exit_a, exit_b],
        messages=job_messages(),
        connections={"exit_a": [], "exit_b": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert received == [1]
    assert roots[0].id == 1
    assert roots[0].parent_id is None
    assert len(exit_a.entry_list) == 0


def test_input_declarative_callbacks_receive_context_and_resolve_delay_before_send() -> None:
    calls: list[tuple[str, float, str]] = []
    received: list[tuple[float, object]] = []

    def payload(ctx: NodeContext) -> dict[str, object]:
        calls.append(("payload", ctx.now, ctx.node.id))
        return {"service": ctx.now + 1.0}

    def interarrival(ctx: NodeContext) -> float:
        calls.append(("interarrival", ctx.now, ctx.node.id))
        return 2.0

    source = InputNode(
        "source",
        message_type="job",
        payload=payload,
        interarrival=interarrival,
    )
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append((ctx.now, message["service"])),
    )
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=job_messages(),
        connections={"sink": []},
    )
    network.schedule_activation("source", 3.0)

    assert network.run(until=5.0) == 2

    assert received == [(3.0, 4.0), (5.0, 6.0)]
    assert calls == [
        ("payload", 3.0, "source"),
        ("interarrival", 3.0, "source"),
        ("payload", 5.0, "source"),
        ("interarrival", 5.0, "source"),
    ]
    assert network.scheduler.peek_time() == 7.0


def test_input_configuration_and_runtime_errors() -> None:
    with pytest.raises(NodeConfigurationError, match="requires message_type"):
        InputNode("source")
    with pytest.raises(NodeConfigurationError, match="requires message_type"):
        InputNode("source", message_type=" ")
    with pytest.raises(NodeConfigurationError, match="payload must be"):
        InputNode("source", message_type="job", payload=cast("Any", 42))
    for bad_delay in (-1.0, float("nan"), float("inf"), True, "soon"):
        with pytest.raises(NodeConfigurationError, match="interarrival"):
            InputNode(
                "source",
                message_type="job",
                interarrival=cast("Any", bad_delay),
            )
    with pytest.raises(NodeConfigurationError, match="callable"):
        InputNode("source", on_activate=cast("Any", "not callable"))
    with pytest.raises(NodeConfigurationError, match="not both"):
        InputNode(
            "source",
            message_type="job",
            on_activate=lambda ctx: None,
        )
    with pytest.raises(NodeConfigurationError, match="unregistered message type"):
        NetworkRuntime(
            nodes=[InputNode("source", message_type="missing")],
            messages=job_messages(),
        )

    def bad_payload(ctx: NodeContext) -> Any:
        return "not a mapping"

    bad_source = InputNode("source", message_type="job", payload=bad_payload)
    sink = ExitNode("sink")
    network = NetworkRuntime(
        nodes=[bad_source, sink],
        messages=job_messages(),
        connections={"sink": []},
    )
    network.schedule_activation("source", 0.0)
    with pytest.raises(NodeConfigurationError, match="must return a mapping"):
        network.run()
    assert network.messages.next_id == 1

    def bad_delay(ctx: NodeContext) -> float:
        return -1.0

    delay_source = InputNode(
        "source", message_type="job", payload={"service": 1.0}, interarrival=bad_delay
    )
    delay_sink = ExitNode("sink")
    delay_network = NetworkRuntime(
        nodes=[delay_source, delay_sink],
        messages=job_messages(),
        connections={"sink": []},
    )
    delay_network.schedule_activation("source", 0.0)
    with pytest.raises(InvalidTimeError, match="interarrival"):
        delay_network.run()
    assert delay_network.messages.next_id == 1
    assert len(delay_sink.entry_list) == 0


def test_exit_destroys_messages_in_fifo_order_by_default_with_list_events() -> None:
    def emit(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0}))
        ctx.send(ctx.create("job", {"service": 2.0}))

    source = InputNode("source", on_activate=emit)
    sink = ExitNode("sink")
    events = []
    sink.entry_list.add_listener(events.append)
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=job_messages(),
        connections={"sink": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert [event.kind for event in events] == [
        ListEventKind.ENTERED,
        ListEventKind.ENTERED,
        ListEventKind.EXITED,
        ListEventKind.EXITED,
    ]
    assert [(event.length_before, event.length_after) for event in events] == [
        (0, 1),
        (1, 2),
        (2, 1),
        (1, 0),
    ]
    assert [event.message_id for event in events] == [1, 2, 1, 2]
    assert all(event.time == 0.0 for event in events)
    assert len(sink.entry_list) == 0
    assert sink.entry_list.event_sequence == 4


def test_exit_can_route_existing_messages_or_send_new_messages() -> None:
    received: list[tuple[int, int | None, int | None, object, object]] = []
    destroyed: list[Any] = []

    def emit(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 1}))
        ctx.send(ctx.create("job", {"service": 2.0, "priority": 2}))

    def route(ctx: NodeContext, message: Any) -> None:
        if message["priority"] == 1:
            ctx.send(message)
        else:
            destroyed.append(message)
            ctx.send(ctx.create("job", {"service": 7.0, "priority": 9}), "sink")

    source = InputNode("source", on_activate=emit)
    router = ExitNode("router", on_receive=route)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append(
            (
                message.id,
                message.parent_id,
                message.copy_index,
                message["priority"],
                message["service"],
            )
        ),
    )
    network = NetworkRuntime(
        nodes=[source, router, sink],
        messages=job_messages(),
        connections={"sink": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert router.successors == (sink,)
    assert received == [
        (1, None, None, 1, 1.0),
        (3, None, None, 9, 7.0),
    ]
    assert len(router.entry_list) == 0
    assert len(sink.entry_list) == 0
    assert destroyed[0].id == 2
    assert destroyed[0].owner is None


def test_autonomous_nodes_execute_only_on_scheduled_activations() -> None:
    calls: list[tuple[float, str]] = []
    observer = AutonomousNode(
        "observer",
        on_activate=lambda ctx: calls.append((ctx.now, ctx.node.id)),
    )
    network = NetworkRuntime(nodes=[observer])
    network.schedule_activation("observer", 5.0)
    network.schedule_activation("observer", 2.0)
    cancelled = network.schedule_activation("observer", 9.0)
    cancelled.cancel()

    assert observer.entry_list is None
    assert not observer.accepts_messages
    assert observer.successors == ()
    assert network.run() == 2
    assert calls == [(2.0, "observer"), (5.0, "observer")]
    assert network.now == 5.0


def test_autonomous_node_without_hook_is_a_noop_and_nothing_scans_it() -> None:
    observer = AutonomousNode("observer")
    sink = ExitNode("sink")
    network = NetworkRuntime(
        nodes=[observer, sink],
        messages=job_messages(),
        connections={"observer": [], "sink": []},
    )
    network.schedule_activation("observer", 1.0)
    assert network.run() == 1
    assert network.now == 1.0
    assert len(sink.entry_list) == 0


def test_routing_to_autonomous_node_is_rejected_before_callback_runs() -> None:
    calls: list[float] = []
    source = InputNode("source", message_type="job", payload={"service": 1.0})
    observer = AutonomousNode("observer", on_activate=lambda ctx: calls.append(ctx.now))
    network = NetworkRuntime(
        nodes=[source, observer],
        messages=job_messages(),
        connections={"observer": []},
    )
    network.schedule_activation("source", 0.0)

    with pytest.raises(RoutingError, match="cannot receive messages"):
        network.run()
    assert calls == []


def test_autonomous_hook_can_schedule_another_node() -> None:
    received: list[tuple[float, int]] = []

    def wake_source(ctx: NodeContext) -> None:
        ctx.schedule_activation(7.5, "source")

    source = InputNode("source", message_type="job", payload={"service": 1.0})
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append((ctx.now, message.id)),
    )
    waker = AutonomousNode("waker", on_activate=wake_source)
    network = NetworkRuntime(
        nodes=[waker, source, sink],
        messages=job_messages(),
        connections={"waker": [], "sink": []},
    )
    network.schedule_activation("waker", 2.0)
    network.run()

    assert received == [(7.5, 1)]
    assert network.now == 7.5
