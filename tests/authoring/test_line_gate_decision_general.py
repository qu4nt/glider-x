"""Tests for Line, Gate, Decision, and General authoring nodes."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message, ModelContext
from gliderx.kernel import RoutingError


class Job(Message):
    priority: int = 1
    service: float = 1.0


def test_line_default_fifo_and_explicit_shared_list_with_resource() -> None:
    model = gx.Model("line_resource")
    line = gx.Line("queue")
    resource = gx.Resource("clerk", service_time=1.0, entry_list=line.internal_list)
    source = gx.Input("source", message=Job, payload=Job(priority=1), interarrival=2.0)
    sink = gx.Exit("sink")
    model.add(source)
    model.add(line)
    model.add(resource)
    model.add(sink)
    model.activate(source, at=0.0)

    assert line.discipline == "fifo"
    assert line.entry_list == "EL_queue"
    assert line.internal_list == "IL_queue"
    assert resource.entry_list == "IL_queue"

    first = model.run(seed=1, until=6.0)
    second = model.run(seed=1, until=6.0)

    assert first.to_dict() == second.to_dict()
    assert first.value("exit.sink.count") == 3
    assert first.value("queue.IL_queue.entries") == 4
    assert first.value("queue.IL_queue.exits") == 4
    assert first.value("queue.IL_queue.length.final") == 0
    assert first.value("queue.IL_clerk.length.final") == 1
    assert first.metric("queue.EL_clerk.length.mean") is None
    assert first.metric("queue.EL_queue.length.mean") is not None
    assert first.value("source.generated") == 4


def test_line_priority_accepts_typed_priority_key_and_authoring_lists() -> None:
    seen: list[int] = []
    line = gx.Line(
        "queue",
        discipline="priority",
        priority_key=lambda message: cast("Job", message).priority,
    )

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, priority=2))
        ctx.send(ctx.create(Job, priority=1))
        ctx.send(ctx.create(Job, priority=3))

    def drain(ctx: ModelContext) -> None:
        while (message := ctx.take_message(line.internal_list)) is not None:
            seen.append(cast("Job", message).priority)

    drainer = gx.General("drain", entry_list=line.internal_list, on_scan=drain)
    source = gx.Input("source", on_activate=emit)
    model = gx.Model("line_priority")
    model.add(source)
    model.add(line)
    model.add(drainer)
    model.connect(source, line).connect(line, drainer).connect(drainer)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=1.0)

    assert seen == [1, 2, 3]
    assert result.value("queue.IL_queue.entries") == 3
    assert result.trajectory("missing") is None


def test_line_configuration_errors_are_early() -> None:
    with pytest.raises(AuthoringError, match="discipline"):
        gx.Line("queue", discipline=cast("Any", "random"))
    with pytest.raises(AuthoringError, match="descending"):
        gx.Line("queue", descending=cast("Any", 1))
    with pytest.raises(AuthoringError, match="priority_key"):
        gx.Line("queue", discipline="priority")
    with pytest.raises(AuthoringError, match="priority_key"):
        gx.Line("queue", priority_key=cast("Any", 42))
    with pytest.raises(AuthoringError, match="dotted identifier"):
        gx.Line("queue", entry_list="bad name")
    with pytest.raises(AuthoringError, match="distinct"):
        gx.Line("queue", entry_list="same", internal_list="same")

    bad_key = gx.Line(
        "queue",
        discipline="priority",
        priority_key=lambda message: cast("Any", "bad"),
    )
    bad_model = gx.Model("bad_line_key")
    bad_source = gx.Input("source", message=Job, payload=Job())
    bad_model.add(bad_source)
    bad_model.add(bad_key)
    bad_model.connect(bad_source, bad_key).connect(bad_key)
    bad_model.activate(bad_source, at=0.0)
    with pytest.raises(AuthoringError, match="priority_key must return a finite number"):
        bad_model.run(seed=1, until=1.0)


def test_gate_authoring_state_transitions_and_metrics() -> None:
    passed: list[tuple[float, int, bool]] = []

    def toggle(ctx: ModelContext) -> None:
        new_state = ctx.toggle_gate()
        assert ctx.gate_is_open() is new_state

    gate = gx.Gate("gate", is_open=False, on_activate=toggle)

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, priority=1))
        ctx.send(ctx.create(Job, priority=2))

    source = gx.Input("source", on_activate=emit)
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: passed.append((ctx.now, job.id, ctx.gate_is_open(gate))),
    )
    model = gx.Model("gate_state")
    model.add(source)
    model.add(gate)
    model.add(sink)
    model.connect(source, gate).connect(gate, sink).connect(sink)
    model.activate(source, at=0.0)
    model.activate(gate, at=2.0)

    held = model.run(seed=1, until=1.0)
    assert held.value("exit.sink.count") == 0
    assert held.value("queue.EL_gate.length.final") == 2

    opened = model.run(seed=1, until=2.0)
    assert opened.value("exit.sink.count") == 2
    assert passed == [(2.0, 1, True), (2.0, 2, True)]
    assert opened.value("queue.EL_gate.length.final") == 0
    assert opened.value("queue.EL_gate.entries") == 2

    # A fresh run starts from the declared initial state (closed), not run state.
    fresh = model.run(seed=1, until=1.0)
    assert fresh.value("queue.EL_gate.length.final") == 2


def test_gate_reopens_with_set_gate_open_and_route_predicate_uses_typed_view() -> None:
    seen: list[int] = []
    gate = gx.Gate(
        "gate",
        is_open=True,
        on_route=lambda ctx, job: cast("Job", job).priority >= 2,
        on_activate=lambda ctx: ctx.set_gate_open(True),
    )

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, priority=3))
        ctx.send(ctx.create(Job, priority=1))
        ctx.send(ctx.create(Job, priority=2))

    source = gx.Input("source", on_activate=emit)
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: seen.append(cast("Job", job).priority),
    )
    model = gx.Model("gate_predicate")
    model.add(source)
    model.add(gate)
    model.add(sink)
    model.connect(source, gate).connect(gate, sink).connect(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=1.0)

    assert seen == [3]
    assert result.value("queue.EL_gate.entries") == 3
    assert result.value("queue.EL_gate.exits") == 1
    assert result.value("queue.EL_gate.length.final") == 2


def test_gate_hook_validation_and_context_errors() -> None:
    with pytest.raises(AuthoringError, match="is_open"):
        gx.Gate("gate", is_open=cast("Any", "yes"))
    with pytest.raises(AuthoringError, match="callable"):
        gx.Gate("gate", on_route=cast("Any", 42))
    with pytest.raises(AuthoringError, match="callable"):
        gx.Gate("gate", on_activate=cast("Any", 42))
    with pytest.raises(AuthoringError, match="dotted identifier"):
        gx.Gate("gate", entry_list="bad name")

    model = gx.Model("bad_gate_route")
    gate = gx.Gate("gate", on_route=lambda ctx, job: cast("Any", None))
    source = gx.Input("source", message=Job, payload=Job())
    sink = gx.Exit("sink")
    model.add(source)
    model.add(gate)
    model.add(sink)
    model.connect(source, gate).connect(gate, sink).connect(sink)
    model.activate(source, at=0.0)
    with pytest.raises(AuthoringError, match="on_route must return a bool"):
        model.run(seed=1, until=1.0)

    model2 = gx.Model("bad_gate_helpers")
    source2 = gx.Input("source", message=Job, payload=Job())
    sink2 = gx.Exit("sink2")
    bad = gx.Autonomous(
        "bad",
        on_activate=lambda ctx: ctx.set_gate_open(True, sink2),
    )
    model2.add(source2)
    model2.add(sink2)
    model2.add(bad)
    model2.connect(source2, sink2).connect(sink2).connect(bad)
    model2.activate(source2, at=0.0)
    model2.activate(bad, at=1.0)
    with pytest.raises(AuthoringError, match="not a Gate"):
        model2.run(seed=1, until=2.0)


def test_decision_authoring_multi_input_and_metrics() -> None:
    seen: list[int] = []
    model = gx.Model("decision_authoring")
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: seen.append(cast("Job", job).priority),
    )
    decision = gx.Decision("decide", on_route=lambda ctx, job: sink)
    source_one = gx.Input(
        "source_one",
        message=Job,
        payload=Job(priority=11),
    )
    source_two = gx.Input(
        "source_two",
        message=Job,
        payload=Job(priority=21),
    )
    model.add(source_one)
    model.add(source_two)
    model.add(decision)
    model.add(sink)
    model.connect(source_one, decision).connect(source_two, decision)
    model.connect(decision, sink).connect(sink)
    model.activate(source_one, at=0.0)
    model.activate(source_two, at=0.0)

    result = model.run(seed=1, until=1.0)

    assert seen == [11, 21]
    assert result.metric("queue.EL_decide.source_one.length.mean") is not None
    assert result.metric("queue.EL_decide.source_two.length.mean") is not None
    assert result.value("queue.EL_decide.source_one.entries") == 1
    assert result.value("queue.EL_decide.source_one.exits") == 1

    fifo_model = gx.Model("decision_fifo_authoring")
    fifo_seen: list[int] = []
    fifo_sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: fifo_seen.append(cast("Job", job).priority),
    )
    fifo_decision = gx.Decision(
        "decide",
        selection="fifo",
        on_route=lambda ctx, job: fifo_sink,
    )
    fifo_one = gx.Input("source_one", message=Job, payload=Job(priority=11))
    fifo_two = gx.Input("source_two", message=Job, payload=Job(priority=21))
    fifo_model.add(fifo_one)
    fifo_model.add(fifo_two)
    fifo_model.add(fifo_decision)
    fifo_model.add(fifo_sink)
    fifo_model.connect(fifo_one, fifo_decision).connect(fifo_two, fifo_decision)
    fifo_model.connect(fifo_decision, fifo_sink).connect(fifo_sink)
    fifo_model.activate(fifo_one, at=0.0)
    fifo_model.activate(fifo_two, at=0.0)
    fifo_model.run(seed=1, until=1.0)
    assert fifo_seen == [11, 21]


def test_decision_route_targets_nodes_names_iterables_and_default_successor() -> None:
    left: list[int] = []
    right: list[int] = []
    model = gx.Model("decision_targets")
    source = gx.Input("source", message=Job, payload=Job(priority=7))
    left_sink = gx.Exit(
        "left",
        on_receive=lambda ctx, job: left.append(cast("Job", job).priority),
    )
    right_sink = gx.Exit(
        "right",
        on_receive=lambda ctx, job: right.append(cast("Job", job).priority),
    )

    def route(ctx: ModelContext, job: Message) -> tuple[gx.Node, str]:
        del ctx
        assert cast("Job", job).priority == 7
        return (left_sink, "right")

    decision = gx.Decision("decide", on_route=route)
    model.add(source)
    model.add(decision)
    model.add(left_sink)
    model.add(right_sink)
    model.connect(source, decision).connect(decision, left_sink)
    model.connect(left_sink).connect(right_sink)
    model.activate(source, at=0.0)
    model.run(seed=1, until=1.0)
    assert left == [7]
    assert right == [7]

    default_seen: list[int] = []
    default_model = gx.Model("decision_default")
    default_source = gx.Input("source", message=Job, payload=Job(priority=5))
    default_decision = gx.Decision("decide", on_route=lambda ctx, job: None)
    default_sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: default_seen.append(cast("Job", job).priority),
    )
    default_model.add(default_source)
    default_model.add(default_decision)
    default_model.add(default_sink)
    default_model.connect(default_source, default_decision)
    default_model.connect(default_decision, default_sink).connect(default_sink)
    default_model.activate(default_source, at=0.0)
    default_model.run(seed=1, until=1.0)
    assert default_seen == [5]


def test_decision_validation_and_diagnostics() -> None:
    with pytest.raises(AuthoringError, match="selection"):
        gx.Decision("decide", selection=cast("Any", "random"))
    with pytest.raises(AuthoringError, match="not both"):
        gx.Decision(
            "decide",
            entry_list="a",
            input_lists={"source": "b"},
        )
    with pytest.raises(AuthoringError, match="mapping"):
        gx.Decision("decide", input_lists=cast("Any", []))
    with pytest.raises(AuthoringError, match="keys"):
        gx.Decision("decide", input_lists=cast("Any", {1: "a"}))
    with pytest.raises(AuthoringError, match="callable"):
        gx.Decision("decide", on_route=cast("Any", 42))
    with pytest.raises(AuthoringError, match="dotted identifier"):
        gx.Decision("decide", entry_list="bad name")

    model = gx.Model("bad_decision_ref")
    source = gx.Input("source", message=Job, payload=Job())
    decision = gx.Decision("decide", input_lists={"missing": "shared"})
    model.add(source)
    model.add(decision)
    model.connect(source, decision).connect(decision)
    with pytest.raises(AuthoringError, match="has no node named 'missing'"):
        model.validate()

    model2 = gx.Model("bad_decision_preds")
    source_a = gx.Input("source_a", message=Job, payload=Job())
    source_b = gx.Input("source_b", message=Job, payload=Job())
    decision2 = gx.Decision("decide", entry_list="single")
    model2.add(source_a)
    model2.add(source_b)
    model2.add(decision2)
    model2.connect(source_a, decision2).connect(source_b, decision2)
    model2.connect(decision2)
    with pytest.raises(AuthoringError, match="exactly one predecessor"):
        model2.validate()

    bad_route_model = gx.Model("bad_decision_route")
    bad_source = gx.Input("source", message=Job, payload=Job())
    bad_decision = gx.Decision("decide", on_route=lambda ctx, job: cast("Any", 42))
    bad_sink = gx.Exit("sink")
    bad_route_model.add(bad_source)
    bad_route_model.add(bad_decision)
    bad_route_model.add(bad_sink)
    bad_route_model.connect(bad_source, bad_decision)
    bad_route_model.connect(bad_decision, bad_sink).connect(bad_sink)
    bad_route_model.activate(bad_source, at=0.0)
    with pytest.raises(AuthoringError, match="on_route must return"):
        bad_route_model.run(seed=1, until=1.0)


def test_decision_input_lists_can_share_line_internal_list() -> None:
    seen: list[int] = []
    model = gx.Model("decision_shared_line")
    line = gx.Line("queue")
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: seen.append(cast("Job", job).priority),
    )
    decision = gx.Decision(
        "decide",
        input_lists={line: line.internal_list},
        on_route=lambda ctx, job: sink,
    )
    source = gx.Input(
        "source",
        message=Job,
        payload=Job(priority=9),
    )
    model.add(source)
    model.add(line)
    model.add(decision)
    model.add(sink)
    model.connect(source, line).connect(line, decision)
    model.connect(decision, sink).connect(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=1.0)

    assert seen == [9]
    assert result.value("queue.IL_queue.entries") == 1
    assert result.value("queue.IL_queue.exits") == 1
    assert result.metric("queue.EL_decide.length.mean") is None


def test_general_authoring_explicit_lists_helpers_and_metrics() -> None:
    seen: list[int] = []

    def scan(ctx: ModelContext) -> None:
        messages = ctx.list_messages("buffer")
        assert len(messages) == ctx.list_length("buffer")
        while (message := ctx.take_message("buffer")) is not None:
            seen.append(cast("Job", message).priority)
            cast("Job", message).priority += 10
            ctx.send(message)

    general = gx.General(
        "general",
        entry_list="buffer",
        internal_list="general_internal",
        on_scan=scan,
    )
    source = gx.Input(
        "source",
        message=Job,
        payload=Job(priority=1),
        interarrival=1.0,
    )
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: cast("Job", job).priority == 11,
    )
    model = gx.Model("general_authoring")
    model.add(source)
    model.add(general)
    model.add(sink)
    model.connect(source, general).connect(general, sink).connect(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=2.0)

    assert seen == [1, 1, 1]
    assert result.value("exit.sink.count") == 3
    assert result.value("queue.buffer.entries") == 3
    assert result.value("queue.buffer.exits") == 3
    assert result.value("queue.general_internal.entries") == 0
    assert general.entry_list == "buffer"
    assert general.internal_list == "general_internal"


def test_general_authoring_no_implicit_lists_and_scheduled_scan() -> None:
    model = gx.Model("general_no_list")
    general = gx.General("general")
    source = gx.Input("source", message=Job, payload=Job())
    model.add(source)
    model.add(general)
    model.connect(source, general).connect(general)
    model.activate(source, at=0.0)
    with pytest.raises(RoutingError, match="cannot receive messages"):
        model.run(seed=1, until=1.0)

    activations: list[float] = []
    scans: list[float] = []
    scheduled = gx.General(
        "scheduled",
        on_activate=lambda ctx: activations.append(ctx.now),
        on_scan=lambda ctx: scans.append(ctx.now),
    )
    model2 = gx.Model("general_scheduled")
    model2.add(scheduled)
    model2.activate(scheduled, at=2.0)
    result = model2.run(seed=1, until=3.0)
    assert activations == [2.0]
    assert scans == [2.0]
    assert result.value("simulation.end_time") == 3.0


def test_general_authoring_hook_validation() -> None:
    with pytest.raises(AuthoringError, match="callable"):
        gx.General("general", on_scan=cast("Any", 42))
    with pytest.raises(AuthoringError, match="callable"):
        gx.General("general", on_activate=cast("Any", 42))
    with pytest.raises(AuthoringError, match="dotted identifier"):
        gx.General("general", entry_list="bad name")
    with pytest.raises(AuthoringError, match="distinct"):
        gx.General("general", entry_list="same", internal_list="same")

    bad_scan = gx.General(
        "general",
        on_scan=lambda ctx: cast("Any", "repeat"),
    )
    model = gx.Model("general_bad_scan")
    model.add(bad_scan)
    model.activate(bad_scan, at=0.0)
    with pytest.raises(AuthoringError, match="on_scan must return bool or None"):
        model.run(seed=1, until=1.0)

    bad_handle = gx.Model("bad_handle")
    source = gx.Input("source", message=Job, payload=Job())
    sink = gx.Exit("sink")
    bad = gx.Autonomous(
        "bad",
        on_activate=lambda ctx: ctx.take_message("missing"),
    )
    bad_handle.add(source)
    bad_handle.add(sink)
    bad_handle.add(bad)
    bad_handle.connect(source, sink).connect(sink).connect(bad)
    bad_handle.activate(source, at=0.0)
    bad_handle.activate(bad, at=1.0)
    with pytest.raises(AuthoringError, match="Unknown message list"):
        bad_handle.run(seed=1, until=2.0)

    model_invalid_index = gx.Model("bad_index")
    source2 = gx.Input("source", message=Job, payload=Job())
    general2 = gx.General(
        "general",
        entry_list="buffer",
        on_scan=lambda ctx: ctx.take_message("buffer", cast("Any", True)),
    )
    model_invalid_index.add(source2)
    model_invalid_index.add(general2)
    model_invalid_index.connect(source2, general2).connect(general2)
    model_invalid_index.activate(source2, at=0.0)
    with pytest.raises(AuthoringError, match="Message index must be an integer"):
        model_invalid_index.run(seed=1, until=1.0)


def test_new_nodes_are_exported_at_top_level() -> None:
    for name in ("Line", "Gate", "Decision", "General"):
        assert hasattr(gx, name)
    assert cast("Any", gx.Line) is not None
