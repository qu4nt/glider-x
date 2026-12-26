"""Tests for routing placement, activation controls, and scan controls."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    AutonomousNode,
    DecisionNode,
    ExitNode,
    GateNode,
    GeneralNode,
    InputNode,
    LineNode,
    NetworkRuntime,
    NodeConfigurationError,
    NodeContext,
    NodeStateError,
    ReactionGuard,
    ReactionLimitError,
    ResourceNode,
    RoutingError,
)
from tests.kernel.helpers import job_schema

# --- Routing geometry and multi-target copies -----------------------------


def test_send_position_first_and_last_and_multi_target_copies() -> None:
    gate_a = GateNode("gate_a", is_open=False)
    gate_b = GateNode("gate_b", is_open=False)
    delivered: list[tuple[int, int, int | None, int | None, int]] = []
    step = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal step
        step += 1
        if step == 1:
            ctx.send(
                ctx.create("job", {"service": 1.0, "priority": 1}),
                targets=["gate_a", "gate_b"],
            )
            ctx.schedule_after(1.0)
            return
        sent = ctx.send(
            ctx.create("job", {"service": 1.0, "priority": 2}),
            targets=["gate_a", "gate_b"],
            position="first",
        )
        delivered.extend(
            (
                message.id,
                message.root_id,
                message.parent_id,
                message.copy_index,
                int(cast("int", message["priority"])),
            )
            for message in sent
        )

    source = InputNode("source", on_activate=emit)
    network = NetworkRuntime(
        nodes=[source, gate_a, gate_b],
        messages=[job_schema()],
        connections={"source": ["gate_a", "gate_b"], "gate_a": [], "gate_b": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert [int(cast("int", message["priority"])) for message in gate_a.entry_list] == [2, 1]
    assert [int(cast("int", message["priority"])) for message in gate_b.entry_list] == [2, 1]
    assert len(delivered) == 2
    assert [row[0] for row in delivered] == [5, 6]
    assert delivered[0][1] == delivered[1][1] == 4
    assert delivered[0][2] == delivered[1][2] == 4
    assert delivered[0][3:] == (0, 2)
    assert delivered[1][3:] == (1, 2)


def test_invalid_routing_position_fails_before_delivery() -> None:
    sink = ExitNode("sink")
    source = InputNode(
        "source",
        on_activate=lambda ctx: ctx.send(
            ctx.create("job", {"service": 1.0}),
            "sink",
            position=cast("Any", "middle"),
        ),
    )
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=[job_schema()],
        connections={"sink": []},
    )
    network.schedule_activation("source", 0.0)
    with pytest.raises(RoutingError, match="position"):
        network.run()
    assert len(sink.entry_list) == 0
    assert network.messages.next_id == 2


# --- Routing across node types --------------------------------------------


def test_routing_from_input_line_decision_gate_and_resource() -> None:
    received: list[tuple[float, int, int]] = []

    def emit(ctx: NodeContext) -> None:
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 1}))
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 2}))
        ctx.send(ctx.create("job", {"service": 1.0, "priority": 3}))

    def line_receive(ctx: NodeContext, message: Any) -> None:
        if message["priority"] == 1:
            ctx.send(message, "decide", position="first")

    source = InputNode("source", on_activate=emit)
    line = LineNode("queue", on_receive=line_receive)
    decision = DecisionNode("decide")
    gate = GateNode("gate", is_open=True)
    resource = ResourceNode("clerk", service_time=1.0)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append(
            (ctx.now, message.id, int(cast("int", message["priority"])))
        ),
    )
    network = NetworkRuntime(
        nodes=[source, line, decision, gate, resource, sink],
        messages=[job_schema()],
        connections={
            "source": "queue",
            "queue": "decide",
            "decide": "gate",
            "gate": "clerk",
            "clerk": "sink",
            "sink": [],
        },
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert received == [(1.0, 1, 1)]
    assert [int(cast("int", message["priority"])) for message in line.internal_list] == [2, 3]
    assert len(line.entry_list) == 0
    assert len(resource.entry_list) == 0
    assert len(resource.internal_list) == 0
    assert resource.allocations == ()


def test_line_receive_hook_can_keep_message_in_internal_list() -> None:
    source = InputNode(
        "source",
        on_activate=lambda ctx: ctx.send(ctx.create("job", {"service": 1.0, "priority": 4})),
    )
    line = LineNode("queue", on_receive=lambda ctx, message: None)
    network = NetworkRuntime(
        nodes=[source, line],
        messages=[job_schema()],
        connections={"source": "queue", "queue": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()
    assert [int(cast("int", message["priority"])) for message in line.internal_list] == [4]


# --- Activation controls ---------------------------------------------------


def test_scheduled_immediate_inter_activation_and_deactivation() -> None:
    calls: list[tuple[str, float]] = []

    target = AutonomousNode("target", on_activate=lambda ctx: calls.append(("target", ctx.now)))

    def worker_activate(ctx: NodeContext) -> None:
        calls.append(("worker", ctx.now))
        if ctx.now == 0.0:
            ctx.inter_activate(1.0)
        elif ctx.now == 1.0:
            ctx.inter_activate(5.0)
            assert ctx.deactivate() == 1

    def controller_activate(ctx: NodeContext) -> None:
        calls.append(("controller", ctx.now))
        ctx.activate_now("target")

    worker = AutonomousNode("worker", on_activate=worker_activate)
    controller = AutonomousNode("controller", on_activate=controller_activate)
    network = NetworkRuntime(
        nodes=[worker, target, controller],
        connections={"worker": [], "target": [], "controller": []},
    )
    network.schedule_activation("worker", 0.0)
    network.schedule_activation("controller", 0.0)

    assert network.run() == 2
    assert calls == [
        ("worker", 0.0),
        ("controller", 0.0),
        ("target", 0.0),
        ("worker", 1.0),
    ]
    assert network.scheduler.pending_count == 0
    assert network.now == 1.0


def test_deactivate_cancels_all_pending_activations_and_allows_rescheduling() -> None:
    seen: list[float] = []
    node = AutonomousNode("observer", on_activate=lambda ctx: seen.append(ctx.now))
    network = NetworkRuntime(nodes=[node], connections={"observer": []})
    first = network.schedule_activation("observer", 1.0)
    network.schedule_activation_after(2.0, "observer")
    network.schedule_activation("observer", 3.0)

    assert network.deactivate("observer") == 3
    assert first.cancelled
    assert network.scheduler.pending_count == 0
    assert network.deactivate("observer") == 0
    with pytest.raises(NodeConfigurationError, match="Unknown node"):
        network.deactivate("missing")

    network.schedule_activation("observer", 4.0)
    network.run()
    assert seen == [4.0]


def test_activation_handle_cancellation_and_input_self_deactivation() -> None:
    produced = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        produced += 1
        ctx.send(ctx.create("job", {"service": 1.0}))
        ctx.schedule_after(1.0)
        ctx.deactivate()

    source = InputNode("source", on_activate=emit)
    sink = ExitNode("sink")
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=[job_schema()],
        connections={"sink": []},
    )
    cancelled = network.schedule_activation("source", 10.0)
    assert cancelled.cancel()
    assert network.deactivate("source") == 0
    network.schedule_activation("source", 0.0)
    network.run()

    assert produced == 1
    assert len(sink.entry_list) == 0
    assert network.scheduler.pending_count == 0


def test_immediate_activation_rejects_non_schedulable_nodes() -> None:
    source = InputNode(
        "source",
        on_activate=lambda ctx: ctx.activate_now("clerk"),
    )
    sink = ExitNode("sink")
    resource = ResourceNode("clerk")
    network = NetworkRuntime(
        nodes=[source, resource, sink],
        messages=[job_schema()],
        connections={"clerk": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)
    with pytest.raises(NodeStateError, match="cannot be activated"):
        network.run()


# --- Scan controls ---------------------------------------------------------


def test_stop_scan_stops_current_loop_in_exit_and_preserves_remaining_messages() -> None:
    seen: list[tuple[int, int, bool, bool]] = []

    def receive(ctx: NodeContext, message: Any) -> None:
        seen.append(
            (
                message.id,
                ctx.scan_number,
                ctx.first_scan,
                ctx.is_scanning,
            )
        )
        ctx.stop_scan()
        assert ctx.scan_stopped

    source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0})),
            ctx.send(ctx.create("job", {"service": 2.0})),
            ctx.send(ctx.create("job", {"service": 3.0})),
        ),
    )
    sink = ExitNode("sink", on_receive=receive)
    network = NetworkRuntime(
        nodes=[source, sink],
        messages=[job_schema()],
        connections={"sink": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert seen == [(1, 1, True, True)]
    assert [message.id for message in sink.entry_list] == [2, 3]


def test_stop_scan_from_gate_decision_resource_and_line_hooks() -> None:
    # Gate: let the current message pass, then stop.
    gate_seen: list[int] = []

    def gate_route(ctx: NodeContext, message: Any) -> bool:
        if message["priority"] == 2:
            ctx.stop_scan()
        return True

    gate_source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 1})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 2})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 3})),
        ),
    )
    gate = GateNode("gate", on_route=gate_route)
    gate_sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: gate_seen.append(int(cast("int", message["priority"]))),
    )
    gate_network = NetworkRuntime(
        nodes=[gate_source, gate, gate_sink],
        messages=[job_schema()],
        connections={"source": "gate", "gate": "sink", "sink": []},
    )
    gate_network.schedule_activation("source", 0.0)
    gate_network.run()
    assert gate_seen == [1, 2]
    assert [int(cast("int", message["priority"])) for message in gate.entry_list] == [3]

    # Decision: stop after routing the current message.
    decision_seen: list[int] = []

    def decision_route(ctx: NodeContext, message: Any) -> str:
        if message["priority"] == 2:
            ctx.stop_scan()
        return "sink"

    decision_source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 1})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 2})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 3})),
        ),
    )
    decision = DecisionNode("decide", on_route=decision_route)
    decision_sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: decision_seen.append(int(cast("int", message["priority"]))),
    )
    decision_network = NetworkRuntime(
        nodes=[decision_source, decision, decision_sink],
        messages=[job_schema()],
        connections={"source": "decide", "decide": "sink", "sink": []},
    )
    decision_network.schedule_activation("source", 0.0)
    decision_network.run()
    assert decision_seen == [1, 2]
    assert [int(cast("int", message["priority"])) for message in decision.entry_list] == [3]

    # Resource: stop admitting after the first callback request.
    service_calls = 0

    def service(ctx: NodeContext, message: Any) -> float:
        nonlocal service_calls
        service_calls += 1
        ctx.stop_scan()
        return 1.0

    resource_source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0})),
            ctx.send(ctx.create("job", {"service": 2.0})),
            ctx.send(ctx.create("job", {"service": 3.0})),
        ),
    )
    resource = ResourceNode("clerk", service_time=service)
    resource_network = NetworkRuntime(
        nodes=[resource_source, resource],
        messages=[job_schema()],
        connections={"source": "clerk", "clerk": []},
    )
    resource_network.schedule_activation("source", 0.0)
    resource_network.run(until=0.0)
    assert service_calls == 1
    assert len(resource.internal_list) == 1
    assert len(resource.entry_list) == 2

    # Line: move one message, then stop.
    line_source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0})),
            ctx.send(ctx.create("job", {"service": 2.0})),
        ),
    )
    line = LineNode("queue", on_receive=lambda ctx, message: ctx.stop_scan())
    line_network = NetworkRuntime(
        nodes=[line_source, line],
        messages=[job_schema()],
        connections={"source": "queue", "queue": []},
    )
    line_network.schedule_activation("source", 0.0)
    line_network.run()
    assert len(line.internal_list) == 1
    assert len(line.entry_list) == 1


def test_restart_scan_and_once_per_event_control_convergence_and_reset() -> None:
    calls: list[tuple[float, int, bool, int, bool]] = []

    def scan(ctx: NodeContext) -> None:
        first = ctx.once_per_event("restart")
        calls.append((ctx.now, ctx.scan_number, ctx.first_scan, ctx.reaction_pass, first))
        if first:
            ctx.restart_scan()

    general = GeneralNode("general", on_scan=scan)
    network = NetworkRuntime(nodes=[general], connections={"general": []})
    network.schedule_activation("general", 5.0)
    network.schedule_activation("general", 6.0)
    network.run()

    assert calls == [
        (5.0, 1, True, 1, True),
        (5.0, 2, False, 2, False),
        (6.0, 1, True, 1, True),
        (6.0, 2, False, 2, False),
    ]


def test_restart_scan_runaway_loop_is_bounded_by_reaction_guard() -> None:
    scans = 0

    def scan(ctx: NodeContext) -> None:
        nonlocal scans
        scans += 1
        ctx.restart_scan()

    general = GeneralNode("general", on_scan=scan)
    network = NetworkRuntime(
        nodes=[general],
        connections={"general": []},
        reaction_guard=ReactionGuard(max_iterations=3),
    )
    network.schedule_activation("general", 0.0)
    with pytest.raises(ReactionLimitError, match="within 3 iterations"):
        network.run()
    assert scans == 3


def test_scan_controls_are_rejected_outside_scans_and_validate_tokens() -> None:
    def activate(ctx: NodeContext) -> None:
        ctx.stop_scan()

    observer = AutonomousNode("observer", on_activate=activate)
    network = NetworkRuntime(nodes=[observer], connections={"observer": []})
    network.schedule_activation("observer", 0.0)
    with pytest.raises(NodeStateError, match="only valid during a network scan"):
        network.run()

    def activate_restart(ctx: NodeContext) -> None:
        ctx.restart_scan()

    observer2 = AutonomousNode("observer", on_activate=activate_restart)
    network2 = NetworkRuntime(nodes=[observer2], connections={"observer": []})
    network2.schedule_activation("observer", 0.0)
    with pytest.raises(NodeStateError, match="only valid during a network scan"):
        network2.run()

    bad_general = GeneralNode("general", on_scan=lambda ctx: ctx.once_per_event("  "))
    network3 = NetworkRuntime(nodes=[bad_general], connections={"general": []})
    network3.schedule_activation("general", 0.0)
    with pytest.raises(NodeStateError, match="non-empty string"):
        network3.run()


def test_resource_automatic_routing_honours_configured_position() -> None:
    target_gate = GateNode("target", is_open=False)
    source = InputNode(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 1})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 2})),
        ),
    )
    resource = ResourceNode(
        "clerk",
        capacity=2,
        service_time=1.0,
        position="first",
    )
    network = NetworkRuntime(
        nodes=[source, resource, target_gate],
        messages=[job_schema()],
        connections={"source": "clerk", "clerk": "target", "target": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert [int(cast("int", message["priority"])) for message in target_gate.entry_list] == [
        2,
        1,
    ]


def test_node_route_position_configuration_validation() -> None:
    for factory in (GateNode, DecisionNode, ResourceNode):
        with pytest.raises(NodeConfigurationError, match="position"):
            factory("node", position=cast("Any", "middle"))
