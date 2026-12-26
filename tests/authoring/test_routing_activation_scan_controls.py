"""Tests for authoring routing, activation, and scan controls."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message, ModelContext
from gliderx.kernel import NodeStateError, RoutingError


class Job(Message):
    priority: int = 1
    service: float = 1.0


def test_model_resolved_and_default_successors() -> None:
    model = gx.Model("successors")
    source = model.add(gx.Input("source", message=Job, payload=Job()))
    model.add(gx.Line("queue"))
    gate = model.add(gx.Gate("gate"))
    decision = model.add(gx.Decision("decide"))
    resource = model.add(gx.Resource("clerk"))
    sink = model.add(gx.Exit("sink"))
    model.add(gx.General("observer"))

    assert model.successors(source) == ("queue",)
    assert model.successors("queue") == ("gate",)
    assert model.successors(gate) == ("decide",)
    assert model.successors(decision) == ("clerk",)
    assert model.successors(resource) == ("sink",)
    assert model.successors(sink) == ("observer",)
    assert model.successors("observer") == ()
    assert model.resolved_connections() == {
        "source": ("queue",),
        "queue": ("gate",),
        "gate": ("decide",),
        "decide": ("clerk",),
        "clerk": ("sink",),
        "sink": ("observer",),
        "observer": (),
    }
    model.validate()

    explicit = gx.Model("explicit_successors")
    first = explicit.add(gx.Input("first", message=Job, payload=Job()))
    second = explicit.add(gx.Exit("second"))
    third = explicit.add(gx.Exit("third"))
    explicit.connect(first, second, third).connect(second).connect(third)
    assert explicit.successors(first) == ("second", "third")
    assert explicit.successors(second) == ()
    assert explicit.successors(third) == ()

    with pytest.raises(AuthoringError, match="has no node named 'missing'"):
        model.successors("missing")
    outsider = gx.Exit("outsider")
    with pytest.raises(AuthoringError, match="does not belong"):
        model.successors(outsider)


def test_send_position_first_and_last_orders_destination_lists() -> None:
    received: list[tuple[float, int]] = []
    activations = 0

    def emit(ctx: ModelContext) -> None:
        nonlocal activations
        activations += 1
        if activations == 1:
            ctx.send(ctx.create(Job, priority=1), "gate")
            ctx.schedule_after(1.0)
            return
        ctx.send(ctx.create(Job, priority=2), "gate", position="first")

    source = gx.Input("source", on_activate=emit)
    gate = gx.Gate(
        "gate",
        is_open=False,
        on_activate=lambda ctx: ctx.set_gate_open(True),
    )
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: received.append((ctx.now, cast("Job", job).priority)),
    )
    model = gx.Model("placement")
    model.add(source)
    model.add(gate)
    model.add(sink)
    model.connect(source, gate).connect(gate, sink).connect(sink)
    model.activate(source, at=0.0)
    model.activate(gate, at=2.0)

    model.run(seed=1, until=2.0)

    assert received == [(2.0, 2), (2.0, 1)]


def test_invalid_position_and_duplicate_live_targets_fail() -> None:
    bad_position = gx.Model("bad_position")
    source = gx.Input(
        "source",
        on_activate=lambda ctx: ctx.send(ctx.create(Job), "sink", position=cast("Any", "middle")),
    )
    sink = gx.Exit("sink")
    bad_position.add(source)
    bad_position.add(sink)
    bad_position.connect(source, sink).connect(sink)
    bad_position.activate(source, at=0.0)
    with pytest.raises(AuthoringError, match="position"):
        bad_position.run(seed=1, until=1.0)

    duplicate = gx.Model("duplicate_live_targets")
    source2 = gx.Input(
        "source",
        on_activate=lambda ctx: ctx.send(ctx.create(Job), targets=["sink", "sink"]),
    )
    sink2 = gx.Exit("sink")
    duplicate.add(source2)
    duplicate.add(sink2)
    duplicate.connect(source2, sink2).connect(sink2)
    duplicate.activate(source2, at=0.0)
    with pytest.raises(RoutingError, match="more than once"):
        duplicate.run(seed=1, until=1.0)

    empty = gx.Model("empty_targets")
    source3 = gx.Input(
        "source",
        on_activate=lambda ctx: ctx.send(ctx.create(Job), targets=[]),
    )
    sink3 = gx.Exit("sink")
    empty.add(source3)
    empty.add(sink3)
    empty.connect(source3, sink3).connect(sink3)
    empty.activate(source3, at=0.0)
    with pytest.raises(AuthoringError, match="at least one target"):
        empty.run(seed=1, until=1.0)


def test_line_on_receive_typed_hook_routes_or_retains_messages() -> None:
    received: list[int] = []

    def route_selective(ctx: ModelContext, job: Message) -> None:
        typed = cast("Job", job)
        if typed.priority == 1:
            ctx.send(typed, "sink", position="first")

    source = gx.Input(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create(Job, priority=1)),
            ctx.send(ctx.create(Job, priority=2)),
            ctx.send(ctx.create(Job, priority=3)),
        ),
    )
    line = gx.Line("queue", on_receive=route_selective)
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: received.append(cast("Job", job).priority),
    )
    model = gx.Model("line_routing")
    model.add(source)
    model.add(line)
    model.add(sink)
    model.connect(source, line).connect(line, sink).connect(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=1.0)

    assert received == [1]
    assert result.value("queue.EL_queue.entries") == 3
    assert result.value("queue.EL_queue.exits") == 3
    assert result.value("queue.IL_queue.entries") == 2
    assert result.value("queue.IL_queue.length.final") == 2

    with pytest.raises(AuthoringError, match="callable"):
        gx.Line("queue", on_receive=cast("Any", 42))


def test_authoring_activation_controls_and_gate_transitions() -> None:
    calls: list[tuple[str, float]] = []
    gate_states: list[bool] = []

    def worker_activate(ctx: ModelContext) -> None:
        calls.append(("worker", ctx.now))
        if ctx.now == 0.0:
            ctx.inter_activate(1.0)
        elif ctx.now == 1.0:
            ctx.inter_activate(5.0)
            assert ctx.deactivate() == 1

    def controller_activate(ctx: ModelContext) -> None:
        calls.append(("controller", ctx.now))
        ctx.activate_now("target")

    def gate_activate(ctx: ModelContext) -> None:
        ctx.toggle_gate()
        gate_states.append(ctx.gate_is_open())
        if len(gate_states) == 1:
            ctx.inter_activate(1.0)
        else:
            assert ctx.deactivate() == 0

    worker = gx.Autonomous("worker", on_activate=worker_activate)
    target = gx.Autonomous("target", on_activate=lambda ctx: calls.append(("target", ctx.now)))
    controller = gx.Autonomous("controller", on_activate=controller_activate)
    gate = gx.Gate("gate", is_open=False, on_activate=gate_activate)
    model = gx.Model("activation_controls")
    for node in (worker, target, controller, gate):
        model.add(node)
    model.connect(worker).connect(target).connect(controller).connect(gate)
    model.activate(worker, at=0.0)
    model.activate(controller, at=0.0)
    model.activate(gate, at=0.0)

    result = model.run(seed=1, until=10.0)

    assert calls == [
        ("worker", 0.0),
        ("controller", 0.0),
        ("target", 0.0),
        ("worker", 1.0),
    ]
    assert gate_states == [True, False]
    assert result.value("simulation.end_time") == 10.0


def test_input_on_arrival_deactivate_skips_next_activation() -> None:
    def stop_arrivals(ctx: ModelContext, job: Message) -> None:
        del job
        assert ctx.deactivate() == 0

    source = gx.Input(
        "source",
        message=Job,
        payload=Job(),
        interarrival=1.0,
        on_arrival=stop_arrivals,
    )
    sink = gx.Exit("sink")
    model = gx.Model("input_deactivate")
    model.add(source)
    model.add(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=10.0)

    assert result.value("source.generated") == 1
    assert result.value("exit.sink.count") == 1


def test_authoring_scan_controls_restart_once_stop_and_misuse() -> None:
    calls: list[tuple[float, int, bool, int, bool]] = []

    def scan(ctx: ModelContext) -> None:
        first = ctx.once_per_event("restart")
        calls.append(
            (
                ctx.now,
                ctx.scan_number,
                ctx.first_scan,
                ctx.reaction_pass,
                first,
            )
        )
        if first:
            ctx.restart_scan()

    general = gx.General("general", on_scan=scan)
    model = gx.Model("scan_restart")
    model.add(general)
    model.activate(general, at=2.0)
    model.run(seed=1, until=3.0)
    assert calls == [
        (2.0, 1, True, 1, True),
        (2.0, 2, False, 2, False),
    ]

    seen: list[int] = []

    def receive(ctx: ModelContext, job: Message) -> None:
        seen.append(job.id)
        ctx.stop_scan()

    source = gx.Input(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create(Job)),
            ctx.send(ctx.create(Job)),
            ctx.send(ctx.create(Job)),
        ),
    )
    sink = gx.Exit("sink", on_receive=receive)
    stop_model = gx.Model("scan_stop")
    stop_model.add(source)
    stop_model.add(sink)
    stop_model.connect(source, sink).connect(sink)
    stop_model.activate(source, at=0.0)
    stop_result = stop_model.run(seed=1, until=1.0)
    assert seen == [1]
    assert stop_result.value("queue.EL_sink.length.final") == 2
    assert stop_result.value("exit.sink.count") == 1

    misuse = gx.Model("scan_misuse")
    observer = gx.Autonomous(
        "observer",
        on_activate=lambda ctx: ctx.stop_scan(),
    )
    misuse.add(observer)
    misuse.activate(observer, at=0.0)
    with pytest.raises(NodeStateError, match="only valid during a network scan"):
        misuse.run(seed=1, until=1.0)


def test_node_route_position_validation_and_gate_routing_position() -> None:
    for factory in (gx.Gate, gx.Decision, gx.Resource):
        with pytest.raises(AuthoringError, match="position"):
            factory("node", position=cast("Any", "middle"))

    received: list[int] = []
    source = gx.Input(
        "source",
        on_activate=lambda ctx: (
            ctx.send(ctx.create(Job, priority=1)),
            ctx.send(ctx.create(Job, priority=2)),
        ),
    )
    gate = gx.Gate("gate", is_open=True, position="first")
    sink = gx.Exit(
        "sink",
        on_receive=lambda ctx, job: received.append(cast("Job", job).priority),
    )
    model = gx.Model("gate_route_position")
    model.add(source)
    model.add(gate)
    model.add(sink)
    model.connect(source, gate).connect(gate, sink).connect(sink)
    model.activate(source, at=0.0)

    model.run(seed=1, until=1.0)

    assert received == [2, 1]
