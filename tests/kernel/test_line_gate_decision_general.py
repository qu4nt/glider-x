"""Tests for LineNode, GateNode, DecisionNode, and GeneralNode runtimes."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    DecisionNode,
    ExitNode,
    GateNode,
    GeneralNode,
    InputNode,
    LineNode,
    ListEvent,
    ListEventKind,
    ListKind,
    MessageList,
    NetworkRuntime,
    NodeConfigurationError,
    NodeContext,
    NodeStateError,
    ResourceNode,
    RoutingError,
)
from tests.kernel.helpers import job_schema


def _emit_jobs(*priorities: int, service: float = 1.0) -> InputNode:
    def emit(ctx: NodeContext) -> None:
        for priority in priorities:
            ctx.send(ctx.create("job", {"service": service, "priority": priority}))

    return InputNode("source", on_activate=emit)


def _line_network(
    line: LineNode,
    *priorities: int,
    connections: dict[str, str | list[str]] | None = None,
) -> NetworkRuntime:
    source = _emit_jobs(*priorities)
    network = NetworkRuntime(
        nodes=[source, line],
        messages=[job_schema()],
        connections={"source": "queue", "queue": []}
        if connections is None
        else {"source": "queue", **connections},
    )
    network.schedule_activation("source", 0.0)
    return network


# --- Line -----------------------------------------------------------------


def test_line_fifo_moves_entry_to_internal_and_exposes_lists() -> None:
    line = LineNode("queue")
    source = _emit_jobs(1, 2, 3)
    entry_events = []
    internal_events = []
    line.entry_list.add_listener(entry_events.append)
    line.internal_list.add_listener(internal_events.append)
    network = NetworkRuntime(
        nodes=[source, line],
        messages=[job_schema()],
        connections={"source": "queue", "queue": []},
    )
    network.schedule_activation("source", 0.0)

    assert network.run() == 1

    assert line.entry_list.name == "EL_queue"
    assert line.entry_list.kind is ListKind.ENTRY
    assert line.internal_list.name == "IL_queue"
    assert line.internal_list.kind is ListKind.INTERNAL
    assert line.entry_lists == (line.entry_list,)
    assert line.internal_lists == (line.internal_list,)
    assert line.discipline == "fifo"
    assert len(line.entry_list) == 0
    assert [int(cast("int", message["priority"])) for message in line.internal_list] == [1, 2, 3]
    assert [event.kind for event in entry_events] == [
        ListEventKind.ENTERED,
        ListEventKind.ENTERED,
        ListEventKind.ENTERED,
        ListEventKind.EXITED,
        ListEventKind.EXITED,
        ListEventKind.EXITED,
    ]
    assert [event.kind for event in internal_events] == [
        ListEventKind.ENTERED,
        ListEventKind.ENTERED,
        ListEventKind.ENTERED,
    ]


def test_line_lifo_and_priority_disciplines_preserve_order() -> None:
    lifo = LineNode("queue", discipline="lifo")
    _line_network(lifo, 1, 2, 3).run()
    assert [int(cast("int", message["priority"])) for message in lifo.internal_list] == [3, 2, 1]

    ascending = LineNode(
        "queue",
        discipline="priority",
        priority_key=lambda message: cast("int", message["priority"]),
    )
    _line_network(ascending, 5, 1, 3, 3).run()
    assert [int(cast("int", message["priority"])) for message in ascending.internal_list] == [
        1,
        3,
        3,
        5,
    ]

    descending = LineNode(
        "queue",
        discipline="priority",
        priority_key=lambda message: cast("int", message["priority"]),
        descending=True,
    )
    _line_network(descending, 5, 1, 3, 3).run()
    assert [int(cast("int", message["priority"])) for message in descending.internal_list] == [
        5,
        3,
        3,
        1,
    ]


def test_line_priority_inserts_into_existing_internal_order() -> None:
    line = LineNode(
        "queue",
        discipline="priority",
        priority_key=lambda message: cast("int", message["priority"]),
    )
    early = InputNode(
        "early",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 4})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 1})),
        ),
    )
    late = InputNode(
        "late",
        on_activate=lambda ctx: (
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 3})),
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 2})),
        ),
    )
    network = NetworkRuntime(
        nodes=[early, line, late],
        messages=[job_schema()],
        connections={"early": "queue", "queue": [], "late": "queue"},
    )
    network.schedule_activation("early", 0.0)
    network.schedule_activation("late", 1.0)

    network.run()

    assert [int(cast("int", message["priority"])) for message in line.internal_list] == [1, 2, 3, 4]


def test_line_configuration_and_priority_errors() -> None:
    with pytest.raises(NodeConfigurationError, match="discipline"):
        LineNode("queue", discipline=cast("Any", "random"))
    with pytest.raises(NodeConfigurationError, match="descending"):
        LineNode("queue", descending=cast("Any", 1))
    with pytest.raises(NodeConfigurationError, match="priority_key"):
        LineNode("queue", discipline="priority")
    with pytest.raises(NodeConfigurationError, match="callable"):
        LineNode("queue", priority_key=cast("Any", 42))
    with pytest.raises(NodeConfigurationError, match="callable"):
        LineNode("queue", priority_key=cast("Any", "key"))
    shared = MessageList("shared")
    with pytest.raises(NodeConfigurationError, match="distinct"):
        LineNode("queue", entry_list=shared, internal_list=shared)
    with pytest.raises(NodeConfigurationError, match="MessageList"):
        LineNode("queue", entry_list=cast("Any", "not a list"))

    bad_key = LineNode(
        "queue",
        discipline="priority",
        priority_key=lambda message: cast("Any", "not-number"),
    )
    with pytest.raises(NodeStateError, match="priority_key"):
        _line_network(bad_key, 1).run()

    nan_key = LineNode(
        "queue",
        discipline="priority",
        priority_key=lambda message: float("nan"),
    )
    with pytest.raises(NodeStateError, match="priority_key"):
        _line_network(nan_key, 1).run()


def test_line_does_not_implicitly_share_il_with_successor() -> None:
    line = LineNode("queue")
    resource = ResourceNode("clerk", service_time=1.0)
    sink = ExitNode("sink")
    source = _emit_jobs(1)
    network = NetworkRuntime(
        nodes=[source, line, resource, sink],
        messages=[job_schema()],
        connections={"source": "queue", "queue": "clerk", "clerk": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)

    network.run()

    assert [message.id for message in line.internal_list] == [1]
    assert len(resource.entry_list) == 0
    assert len(sink.entry_list) == 0
    assert line.internal_list is not resource.entry_list


def test_line_explicit_shared_list_feeds_resource_and_preserves_ownership() -> None:
    shared = MessageList("shared_buffer", kind=ListKind.ENTRY)
    line = LineNode("queue", internal_list=shared)
    resource = ResourceNode("clerk", service_time=1.0, entry_list=shared)
    received: list[tuple[float, int]] = []
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append((ctx.now, message.id)),
    )
    source = _emit_jobs(1, 2)
    network = NetworkRuntime(
        nodes=[source, line, resource, sink],
        messages=[job_schema()],
        connections={"source": "queue", "queue": "clerk", "clerk": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)

    assert network.lists == (line.entry_list, shared, resource.internal_list, sink.entry_list)
    assert network.get_list("shared_buffer") is shared
    assert line.internal_list is shared
    assert resource.entry_list is shared
    network.run()

    assert received == [(1.0, 1), (2.0, 2)]
    assert len(shared) == 0
    assert len(resource.internal_list) == 0
    assert line.entry_list is not shared


def test_runtime_rejects_distinct_lists_with_the_same_name() -> None:
    first = ExitNode("first", entry_list=MessageList("shared"))
    second = ExitNode("second", entry_list=MessageList("shared"))
    with pytest.raises(NodeConfigurationError, match="more than one MessageList"):
        NetworkRuntime(nodes=[first, second])


# --- Gate -----------------------------------------------------------------


def test_gate_holds_while_closed_and_passes_after_scheduled_activation() -> None:
    passed: list[tuple[float, int]] = []
    gate = GateNode("gate", is_open=False, on_activate=lambda ctx: gate.toggle())
    source = _emit_jobs(1, 2, 3)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: passed.append((ctx.now, message.id)),
    )
    network = NetworkRuntime(
        nodes=[source, gate, sink],
        messages=[job_schema()],
        connections={"source": "gate", "gate": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)

    assert network.run(until=0.0) == 1
    assert passed == []
    assert [message.id for message in gate.entry_list] == [1, 2, 3]
    assert gate.is_open is False

    network.schedule_activation("gate", 1.0)
    assert network.run(until=1.0) == 1
    assert gate.is_open is True
    assert passed == [(1.0, 1), (1.0, 2), (1.0, 3)]
    assert len(gate.entry_list) == 0

    network.schedule_activation("gate", 2.0)
    assert network.run(until=2.0) == 1
    assert gate.is_open is False


def test_gate_route_predicate_holds_current_and_later_messages() -> None:
    passed: list[int] = []
    gate = GateNode(
        "gate",
        on_route=lambda ctx, message: bool(message["priority"] >= 2),
    )
    source = _emit_jobs(3, 1, 2)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: passed.append(int(cast("int", message["priority"]))),
    )
    network = NetworkRuntime(
        nodes=[source, gate, sink],
        messages=[job_schema()],
        connections={"source": "gate", "gate": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)

    network.run()

    assert passed == [3]
    assert [int(cast("int", message["priority"])) for message in gate.entry_list] == [1, 2]


def test_gate_shared_entry_list_and_validation_errors() -> None:
    shared = MessageList("shared_gate")
    line = LineNode("queue", internal_list=shared)
    gate = GateNode("gate", is_open=True, entry_list=shared)
    received: list[int] = []
    sink = ExitNode("sink", on_receive=lambda ctx, message: received.append(message.id))
    source = _emit_jobs(1)
    network = NetworkRuntime(
        nodes=[source, line, gate, sink],
        messages=[job_schema()],
        connections={"source": "queue", "queue": "gate", "gate": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()
    assert received == [1]

    with pytest.raises(NodeConfigurationError, match="is_open"):
        GateNode("gate", is_open=cast("Any", "yes"))
    with pytest.raises(NodeConfigurationError, match="callable"):
        GateNode("gate", on_route=cast("Any", 42))
    with pytest.raises(NodeConfigurationError, match="callable"):
        GateNode("gate", on_activate=cast("Any", 42))
    with pytest.raises(NodeConfigurationError, match="MessageList"):
        GateNode("gate", entry_list=cast("Any", "missing"))

    bad_gate = GateNode("bad", on_route=lambda ctx, message: cast("Any", None))
    bad_source = _emit_jobs(1)
    bad_network = NetworkRuntime(
        nodes=[bad_source, bad_gate],
        messages=[job_schema()],
        connections={"source": "bad", "bad": []},
    )
    bad_network.schedule_activation("source", 0.0)
    with pytest.raises(NodeStateError, match="on_route must return a bool"):
        bad_network.run()

    bad_gate = GateNode("bad")
    with pytest.raises(NodeConfigurationError, match="is_open"):
        bad_gate.is_open = cast("Any", 1)


def test_gate_route_routing_error_propagates() -> None:
    gate = GateNode("gate")
    source = _emit_jobs(1)
    network = NetworkRuntime(
        nodes=[source, gate],
        messages=[job_schema()],
        connections={"source": "gate", "gate": []},
    )
    network.schedule_activation("source", 0.0)
    with pytest.raises(RoutingError, match="no successor"):
        network.run()
    assert gate.entry_list.messages() == ()


# --- Decision -------------------------------------------------------------


def test_decision_single_input_routes_all_messages_fifo() -> None:
    received: list[int] = []
    decision = DecisionNode("decide")
    source = _emit_jobs(1, 2, 3)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append(int(cast("int", message["priority"]))),
    )
    network = NetworkRuntime(
        nodes=[source, decision, sink],
        messages=[job_schema()],
        connections={"source": "decide", "decide": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)

    network.run()

    assert received == [1, 2, 3]
    assert decision.entry_list is not None
    assert decision.entry_list.name == "EL_decide"
    assert decision.input_lists == {"source": decision.entry_list}


def test_decision_single_predecessor_uses_default_named_entry_list() -> None:
    represented: list[int] = []
    decision = DecisionNode("decide", on_route=lambda ctx, message: "sink")
    source = _emit_jobs(7)
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: represented.append(int(cast("int", message["priority"]))),
    )
    network = NetworkRuntime(
        nodes=[source, decision, sink],
        messages=[job_schema()],
        connections={"source": "decide", "decide": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert represented == [7]
    assert decision.entry_lists == (decision.input_lists["source"],)
    assert decision.entry_lists[0].name == "EL_decide"
    assert decision.entry_list_for(source) is decision.entry_lists[0]


def test_decision_multiple_inputs_round_robin_and_fifo_selection() -> None:
    def build(selection: Any) -> tuple[list[int], DecisionNode]:
        received: list[int] = []

        def emit_one(ctx: NodeContext) -> None:
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 11}))
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 12}))

        def emit_two(ctx: NodeContext) -> None:
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 21}))
            ctx.send(ctx.create("job", {"service": 1.0, "priority": 22}))

        source_one = InputNode("source_one", on_activate=emit_one)
        source_two = InputNode("source_two", on_activate=emit_two)
        decision = DecisionNode("decide", selection=selection)
        sink = ExitNode(
            "sink",
            on_receive=lambda ctx, message: received.append(int(cast("int", message["priority"]))),
        )
        network = NetworkRuntime(
            nodes=[source_one, source_two, decision, sink],
            messages=[job_schema()],
            connections={
                "source_one": "decide",
                "source_two": "decide",
                "decide": "sink",
                "sink": [],
            },
        )
        network.schedule_activation("source_one", 0.0)
        network.schedule_activation("source_two", 0.0)
        network.run()
        assert decision.input_lists["source_one"].name == "EL_decide.source_one"
        assert decision.input_lists["source_two"].name == "EL_decide.source_two"
        assert decision.entry_list is None
        assert len(decision.entry_lists) == 2
        return received, decision

    round_robin, round_decision = build("round_robin")
    fifo, fifo_decision = build("fifo")

    assert round_robin == [11, 21, 12, 22]
    assert fifo == [11, 12, 21, 22]
    assert list(round_decision.input_lists) == ["source_one", "source_two"]
    assert list(fifo_decision.input_lists) == ["source_one", "source_two"]


def test_decision_route_hook_fans_out_and_validates_results() -> None:
    left: list[int] = []
    right: list[int] = []
    decision = DecisionNode("decide", on_route=lambda ctx, message: ("left", "right"))
    source = _emit_jobs(5)
    left_sink = ExitNode(
        "left", on_receive=lambda ctx, message: left.append(int(cast("int", message["priority"])))
    )
    right_sink = ExitNode(
        "right", on_receive=lambda ctx, message: right.append(int(cast("int", message["priority"])))
    )
    network = NetworkRuntime(
        nodes=[source, decision, left_sink, right_sink],
        messages=[job_schema()],
        connections={"source": "decide", "left": [], "right": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert left == [5]
    assert right == [5]

    for bad in (cast("Any", 42), cast("Any", []), cast("Any", [1])):
        bad_decision = DecisionNode("bad", on_route=lambda ctx, message, value=bad: value)
        bad_source = _emit_jobs(1)
        bad_network = NetworkRuntime(
            nodes=[bad_source, bad_decision],
            messages=[job_schema()],
            connections={"source": "bad", "bad": []},
        )
        bad_network.schedule_activation("source", 0.0)
        with pytest.raises(NodeStateError, match="on_route"):
            bad_network.run()


def test_decision_explicit_input_lists_and_configuration_errors() -> None:
    shared = MessageList("shared_decision", kind=ListKind.ENTRY)
    line = LineNode("queue", internal_list=shared)
    decision = DecisionNode("decide", input_lists={"queue": shared})
    received: list[int] = []
    sink = ExitNode(
        "sink",
        on_receive=lambda ctx, message: received.append(int(cast("int", message["priority"]))),
    )
    source = _emit_jobs(8)
    network = NetworkRuntime(
        nodes=[source, line, decision, sink],
        messages=[job_schema()],
        connections={"source": "queue", "queue": "decide", "decide": "sink", "sink": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()
    assert received == [8]
    assert decision.input_lists["queue"] is shared

    with pytest.raises(NodeConfigurationError, match="selection"):
        DecisionNode("decide", selection=cast("Any", "random"))
    with pytest.raises(NodeConfigurationError, match="not both"):
        DecisionNode("decide", entry_list=MessageList("a"), input_lists={"s": MessageList("b")})
    with pytest.raises(NodeConfigurationError, match="callable"):
        DecisionNode("decide", on_route=cast("Any", 42))
    with pytest.raises(NodeConfigurationError, match="mapping"):
        DecisionNode("decide", input_lists=cast("Any", []))
    with pytest.raises(NodeConfigurationError, match="keys"):
        DecisionNode("decide", input_lists=cast("Any", {1: MessageList("a")}))
    with pytest.raises(NodeConfigurationError, match="MessageList"):
        DecisionNode("decide", input_lists={"s": cast("Any", "bad")})

    two_sources = [
        InputNode("source_a", message_type="job", payload={"service": 1.0}),
        InputNode("source_b", message_type="job", payload={"service": 1.0}),
    ]
    bad_decision = DecisionNode("decide", entry_list=MessageList("single"))
    with pytest.raises(NodeConfigurationError, match="exactly one predecessor"):
        NetworkRuntime(
            nodes=[*two_sources, bad_decision],
            messages=[job_schema()],
            connections={"source_a": "decide", "source_b": "decide", "decide": []},
        )


# --- General --------------------------------------------------------------


def test_general_has_no_implicit_lists_and_rejects_routing_without_entry_list() -> None:
    general = GeneralNode("general")
    assert general.entry_list is None
    assert general.internal_list is None
    assert not general.accepts_messages
    assert general.entry_lists == ()
    assert general.internal_lists == ()

    source = _emit_jobs(1)
    network = NetworkRuntime(
        nodes=[source, general],
        messages=[job_schema()],
        connections={"source": "general", "general": []},
    )
    network.schedule_activation("source", 0.0)
    with pytest.raises(RoutingError, match="cannot receive messages"):
        network.run()

    sink = ExitNode("sink")
    general = GeneralNode("general")
    network = NetworkRuntime(
        nodes=[general, sink],
        connections={"general": "sink", "sink": []},
    )
    assert general.successors == (sink,)
    assert general.entry_list is None
    assert general.internal_list is None


def test_general_manages_explicit_entry_and_internal_lists() -> None:
    entry = MessageList("explicit_entry", kind=ListKind.ENTRY)
    internal = MessageList("explicit_internal", kind=ListKind.INTERNAL)
    moved: list[int] = []

    def scan(ctx: NodeContext) -> None:
        node = cast("GeneralNode", ctx.node)
        assert node.entry_list is entry
        assert node.internal_list is internal
        while node.entry_list is not None and node.entry_list.first is not None:
            message = node.entry_list.remove(node.entry_list.first, at_time=ctx.now)
            internal.append(message, at_time=ctx.now)
            moved.append(message.id)

    general = GeneralNode(
        "general",
        entry_list=entry,
        internal_list=internal,
        on_scan=scan,
    )
    assert general.accepts_messages
    assert general.entry_lists == (entry,)
    assert general.internal_lists == (internal,)
    source = _emit_jobs(1, 2)
    network = NetworkRuntime(
        nodes=[source, general],
        messages=[job_schema()],
        connections={"source": "general", "general": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()

    assert moved == [1, 2]
    assert entry.messages() == ()
    assert [message.id for message in internal] == [1, 2]


def test_general_scan_can_request_another_scan_and_validate_return() -> None:
    calls: list[int] = []
    state = {"remaining": 2}

    def scan(ctx: NodeContext) -> bool:
        calls.append(ctx.now)
        state["remaining"] -= 1
        return state["remaining"] > 0

    general = GeneralNode("general", on_scan=scan)
    network = NetworkRuntime(
        nodes=[general],
        connections={"general": []},
    )
    network.schedule_activation("general", 0.0)
    network.run()
    assert calls == [0.0, 0.0]

    bad = GeneralNode("bad", on_scan=lambda ctx: cast("Any", "again"))
    bad_network = NetworkRuntime(
        nodes=[bad],
        connections={"bad": []},
    )
    bad_network.schedule_activation("bad", 0.0)
    with pytest.raises(NodeStateError, match="on_scan"):
        bad_network.run()


def test_general_scheduled_activation_runs_hook_and_scan() -> None:
    activations: list[float] = []
    scans: list[float] = []

    def on_activate(ctx: NodeContext) -> None:
        activations.append(ctx.now)

    def on_scan(ctx: NodeContext) -> None:
        scans.append(ctx.now)

    general = GeneralNode("general", on_activate=on_activate, on_scan=on_scan)
    network = NetworkRuntime(
        nodes=[general],
        connections={"general": []},
    )
    network.schedule_activation("general", 3.0)
    network.run()

    assert activations == [3.0]
    assert scans == [3.0]


def test_general_explicit_shared_list_with_line_and_validation_errors() -> None:
    shared = MessageList("shared_general", kind=ListKind.ENTRY)
    line = LineNode("queue", internal_list=shared)
    seen: list[int] = []

    def scan(ctx: NodeContext) -> None:
        node = cast("GeneralNode", ctx.node)
        assert node.entry_list is shared
        message = shared.first
        if message is not None:
            shared.remove(message, at_time=ctx.now)
            seen.append(message.id)

    general = GeneralNode("general", entry_list=shared, on_scan=scan)
    source = _emit_jobs(1)
    network = NetworkRuntime(
        nodes=[source, line, general],
        messages=[job_schema()],
        connections={"source": "queue", "queue": "general", "general": []},
    )
    network.schedule_activation("source", 0.0)
    network.run()
    assert seen == [1]

    with pytest.raises(NodeConfigurationError, match="MessageList"):
        GeneralNode("general", entry_list=cast("Any", "bad"))
    with pytest.raises(NodeConfigurationError, match="callable"):
        GeneralNode("general", on_scan=cast("Any", 42))
    with pytest.raises(NodeConfigurationError, match="callable"):
        GeneralNode("general", on_activate=cast("Any", 42))
    same = MessageList("same")
    with pytest.raises(NodeConfigurationError, match="distinct"):
        GeneralNode("general", entry_list=same, internal_list=same)


def test_runtime_shared_list_events_are_delivered_once() -> None:
    events: list[Any] = []

    class Recorder:
        def on_event(self, event: Any) -> None:
            events.append(event)

    shared = MessageList("shared_events")
    line = LineNode("queue", internal_list=shared)
    gate = GateNode("gate", entry_list=shared)
    sink = ExitNode("sink")
    source = _emit_jobs(1)
    network = NetworkRuntime(
        nodes=[source, line, gate, sink],
        messages=[job_schema()],
        connections={"source": "queue", "queue": "gate", "gate": "sink", "sink": []},
        observers=[Recorder()],
    )
    network.schedule_activation("source", 0.0)
    network.run()
    assert len(events) > 0
    event_pairs = [
        (event.message_id, event.kind)
        for event in events
        if isinstance(event, ListEvent) and event.list_name == "shared_events"
    ]
    # Each message enters shared once and exits shared once; no duplicate hub registration.
    assert event_pairs.count((1, ListEventKind.ENTERED)) == 1
    assert event_pairs.count((1, ListEventKind.EXITED)) == 1
    assert isinstance(network.observers[0], Recorder)
