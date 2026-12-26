"""Tests for indexed node collections and parametric resource capacities."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import Array, AuthoringError, Message, ModelContext, NodeCollection
from gliderx.kernel import NodeStateError


class Job(Message):
    priority: int = 1


def test_node_collection_indexes_names_and_per_instance_context() -> None:
    calls: list[tuple[int, str | None, str, bool, bool, float]] = []

    def activate(ctx: ModelContext) -> None:
        before = ctx.gate_is_open()
        ctx.toggle_gate()
        calls.append(
            (
                cast("int", ctx.index),
                ctx.collection,
                ctx.node_name,
                before,
                ctx.gate_is_open(),
                ctx.now,
            )
        )

    model = gx.Model("indexed_gates")
    gates = model.add_indexed(
        gx.Gate("gates", is_open=False, on_activate=activate),
        indexes=range(1, 5),
    )
    assert isinstance(gates, NodeCollection)
    assert gates.name == "gates"
    assert gates.indexes == (1, 2, 3, 4)
    assert len(gates) == 4
    assert [node.name for node in gates] == ["gates_1", "gates_2", "gates_3", "gates_4"]
    assert gates[1] is gates.nodes[0]
    assert gates[4].index == 4
    assert gates[4].collection == "gates"
    assert gates[4].is_indexed
    assert [node for node in model.nodes] == list(gates.nodes)
    with pytest.raises(IndexError, match="no index 0"):
        _ = gates[0]
    with pytest.raises(IndexError, match="no index 9"):
        _ = gates[9]
    with pytest.raises(TypeError, match="integers"):
        _ = gates[cast("Any", "1")]

    model.activate(gates[1], at=1.0)
    model.activate(gates, at=2.0)
    model.run(seed=1, until=3.0)

    assert calls == [
        (1, "gates", "gates_1", False, True, 1.0),
        (1, "gates", "gates_1", True, False, 2.0),
        (2, "gates", "gates_2", False, True, 2.0),
        (3, "gates", "gates_3", False, True, 2.0),
        (4, "gates", "gates_4", False, True, 2.0),
    ]


def test_node_collection_pythonic_count_start_and_custom_name() -> None:
    model = gx.Model("pythonic_indices")
    gates = model.add_indexed(
        gx.Gate("gate_template", is_open=False),
        count=3,
        start=0,
        name="gates",
    )
    assert gates.indexes == (0, 1, 2)
    assert [node.name for node in gates] == ["gates_0", "gates_1", "gates_2"]
    assert [node.entry_list for node in gates] == ["EL_gates_0", "EL_gates_1", "EL_gates_2"]
    assert gates[0].index == 0
    assert gates[2].index == 2

    legacy = NodeCollection(gx.Gate("gates_legacy"), count=2, start=1)
    assert legacy.indexes == (1, 2)
    assert [node.name for node in legacy] == ["gates_legacy_1", "gates_legacy_2"]


def test_indexed_lines_and_resources_keep_independent_state_and_metrics() -> None:
    model = gx.Model("indexed_lines")
    queues = model.add_indexed(gx.Line("queues"), indexes=range(1, 3))

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job), queues[1])
        ctx.send(ctx.create(Job), queues[2])
        ctx.send(ctx.create(Job), queues[2])

    source = model.add(gx.Input("source", on_activate=emit))
    model.connect(source)
    model.activate(source, at=0.0)
    result = model.run(seed=1, until=1.0)

    assert result.value("queue.EL_queues_1.entries") == 1
    assert result.value("queue.EL_queues_1.exits") == 1
    assert result.value("queue.IL_queues_1.entries") == 1
    assert result.value("queue.EL_queues_2.entries") == 2
    assert result.value("queue.IL_queues_2.entries") == 2
    assert result.value("queue.IL_queues_1.length.final") == 1
    assert result.value("queue.IL_queues_2.length.final") == 2

    resource_model = gx.Model("indexed_resources")
    capacities = Array.from_bounds(1, 2, default=0.0)
    capacities[1] = 2.0
    capacities[2] = 1.0
    servers = resource_model.add_indexed(
        gx.Resource("servers", capacity=capacities, service_time=2.0),
        indexes=range(1, 3),
    )
    resource_model.add(gx.Exit("exit"))

    def route_by_kind(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job), servers[1])
        ctx.send(ctx.create(Job), servers[2])
        ctx.send(ctx.create(Job), servers[2])

    source = resource_model.add(gx.Input("source", on_activate=route_by_kind))
    resource_model.connect(source)
    resource_model.activate(source, at=0.0)
    result2 = resource_model.run(seed=1, until=5.0)

    assert [node.capacity for node in servers] == [2.0, 1.0]
    assert [server.entry_list for server in servers] == ["EL_servers_1", "EL_servers_2"]
    assert [server.internal_list for server in servers] == ["IL_servers_1", "IL_servers_2"]
    assert result2.value("resource.servers_1.capacity") == 2.0
    assert result2.value("resource.servers_2.capacity") == 1.0
    assert result2.value("resource.servers_1.admitted") == 1
    assert result2.value("resource.servers_2.admitted") == 2
    assert result2.value("exit.exit.count") == 3


def test_default_sequence_successors_for_collections_and_ambiguity() -> None:
    model = gx.Model("indexed_defaults")
    gates = model.add_indexed(gx.Gate("gates", is_open=False), indexes=range(1, 3))
    exits = model.add_indexed(gx.Exit("exits"), indexes=range(1, 3))

    assert model.successors(gates[1]) == ("exits_1",)
    assert model.successors(gates[2]) == ("exits_2",)
    assert model.successors(exits[1]) == ()
    model.validate()

    to_single = gx.Model("indexed_to_single")
    gates2 = to_single.add_indexed(gx.Gate("gates", is_open=False), indexes=range(1, 3))
    sink = to_single.add(gx.Exit("sink"))
    assert to_single.successors(gates2[1]) == ("sink",)
    assert to_single.successors(gates2[2]) == ("sink",)
    assert to_single.successors(sink) == ()
    to_single.validate()

    ambiguous = gx.Model("ambiguous_default")
    ambiguous.add(gx.Input("source", message=Job, payload=Job()))
    ambiguous.add_indexed(gx.Gate("gates"), indexes=range(1, 3))
    with pytest.raises(AuthoringError, match="ambiguous"):
        ambiguous.validate()

    mismatched = gx.Model("mismatched_default")
    mismatched.add_indexed(gx.Gate("gates"), indexes=range(1, 3))
    mismatched.add_indexed(gx.Exit("exits"), indexes=range(2, 4))
    with pytest.raises(AuthoringError, match="matching index"):
        mismatched.validate()


def test_collection_connect_and_activate_validation() -> None:
    model = gx.Model("collection_connect")
    gates = model.add_indexed(gx.Gate("gates"), indexes=range(1, 3))
    exits = model.add_indexed(gx.Exit("exits"), indexes=range(1, 3))
    model.connect(gates, exits)
    model.connect("exits_1").connect("exits_2")
    assert model.successors(gates[1]) == ("exits_1",)
    assert model.successors(gates[2]) == ("exits_2",)
    assert model.successors(exits[1]) == ()
    assert model.successors(exits[2]) == ()

    single = gx.Model("collection_to_single")
    gates2 = single.add_indexed(gx.Gate("gates"), indexes=range(1, 3))
    sink = single.add(gx.Exit("sink"))
    single.connect(gates2, sink).connect(sink)
    assert single.successors(gates2[1]) == ("sink",)
    assert single.successors(gates2[2]) == ("sink",)

    mismatch = gx.Model("collection_connect_mismatch")
    gates3 = mismatch.add_indexed(gx.Gate("gates"), indexes=range(1, 3))
    exits3 = mismatch.add_indexed(gx.Exit("exits"), indexes=(1, 3))
    with pytest.raises(AuthoringError, match="matching index"):
        mismatch.connect(gates3, exits3)

    non_indexed = gx.Model("non_indexed_to_collection")
    source = non_indexed.add(gx.Input("source", message=Job, payload=Job()))
    targets = non_indexed.add_indexed(gx.Exit("targets"), indexes=range(1, 3))
    with pytest.raises(AuthoringError, match="ambiguous"):
        non_indexed.connect(source, targets)

    activation = gx.Model("collection_activation")
    observers = activation.add_indexed(
        gx.Autonomous("observers"),
        indexes=range(1, 3),
    )
    activation.activate(observers, at=3.0)
    activation.run(seed=1, until=4.0)


def test_node_collection_constructor_and_model_add_errors() -> None:
    proto = gx.Gate("gates")
    with pytest.raises(AuthoringError, match="either count or indexes"):
        NodeCollection(proto, count=2, indexes=range(2))
    with pytest.raises(AuthoringError, match="requires count"):
        NodeCollection(proto)
    with pytest.raises(AuthoringError, match="positive integer"):
        NodeCollection(proto, count=0)
    with pytest.raises(AuthoringError, match="non-negative integer"):
        NodeCollection(proto, count=2, start=-1)
    with pytest.raises(AuthoringError, match="iterable"):
        NodeCollection(proto, indexes=cast("Any", 5))
    with pytest.raises(AuthoringError, match="empty"):
        NodeCollection(proto, indexes=[])
    with pytest.raises(AuthoringError, match="integers"):
        NodeCollection(proto, indexes=cast("Any", ["1"]))
    with pytest.raises(AuthoringError, match="non-negative"):
        NodeCollection(proto, indexes=(-1, 0))
    with pytest.raises(AuthoringError, match="more than once"):
        NodeCollection(proto, indexes=(1, 1))
    with pytest.raises(AuthoringError, match="snake_case"):
        NodeCollection(proto, count=2, name="Bad Name")

    model = gx.Model("errors")
    model.add(gx.Exit("existing"))
    with pytest.raises(AuthoringError, match="already used"):
        model.add(gx.Exit("existing"))

    used = gx.Model("used")
    collection = used.add_indexed(gx.Gate("gates"), count=2)
    with pytest.raises(AuthoringError, match="already belongs"):
        gx.Model("other").add(collection)
    with pytest.raises(AuthoringError, match="already belongs"):
        gx.Model("other2").add(collection[0])

    reused_proto = gx.Gate("reused")
    other = gx.Model("other3")
    other.add(reused_proto)
    with pytest.raises(AuthoringError, match="already belongs"):
        NodeCollection(reused_proto, count=2)
    unadded = NodeCollection(gx.Gate("standalone"), count=2)
    with pytest.raises(AuthoringError, match="indexed"):
        NodeCollection(unadded[0], count=2)


def test_parametric_capacity_sources_and_errors() -> None:
    capacities = Array.from_bounds(1, 3, default=1.0)
    capacities[1] = 3.0
    capacities[2] = 2.0
    capacities[3] = 1.0
    array_collection = NodeCollection(
        gx.Resource("array_berth", capacity=capacities),
        indexes=range(1, 4),
    )
    assert [node.capacity for node in array_collection] == [3.0, 2.0, 1.0]

    mapping_collection = NodeCollection(
        gx.Resource("map_berth", capacity={1: 4.0, 2: 2.0}),
        indexes=range(1, 3),
    )
    assert [node.capacity for node in mapping_collection] == [4.0, 2.0]

    sequence_collection = NodeCollection(
        gx.Resource("seq_berth", capacity=[1.0, 5.0]),
        indexes=range(4, 6),
    )
    assert [node.capacity for node in sequence_collection] == [1.0, 5.0]

    callable_collection = NodeCollection(
        gx.Resource("fn_berth", capacity=lambda index: float(index) + 0.5),
        indexes=range(1, 3),
    )
    assert [node.capacity for node in callable_collection] == [1.5, 2.5]

    with pytest.raises(AuthoringError, match="capacity"):
        gx.Resource("bad", capacity=cast("Any", "big"))
    with pytest.raises(AuthoringError, match="capacity"):
        gx.Resource("bad", capacity=cast("Any", [1.0, -1.0]))
    with pytest.raises(AuthoringError, match="mapping keys"):
        NodeCollection(
            gx.Resource("bad_map", capacity={1: 1.0}),
            indexes=range(1, 3),
        )
    with pytest.raises(AuthoringError, match="sequence length"):
        NodeCollection(
            gx.Resource("bad_seq", capacity=[1.0]),
            indexes=range(1, 3),
        )
    with pytest.raises(AuthoringError, match="array"):
        NodeCollection(
            gx.Resource("bad_array", capacity=Array.from_bounds(1, 2, default=1.0)),
            indexes=range(1, 4),
        )
    with pytest.raises(AuthoringError, match="one-dimensional"):
        NodeCollection(
            gx.Resource("bad_array2", capacity=Array((2, 2), default=1.0)),
            indexes=range(1, 3),
        )
    with pytest.raises(AuthoringError, match="numeric dtype"):
        NodeCollection(
            gx.Resource("bad_array3", capacity=Array([True, False])),
            indexes=range(1, 3),
        )
    with pytest.raises(AuthoringError, match="capacity"):
        NodeCollection(
            gx.Resource("negative_fn", capacity=lambda index: -1.0),
            indexes=range(1, 3),
        )

    standalone = gx.Model("standalone_parametric")
    standalone.add(gx.Resource("berth", capacity=Array((2,), default=1.0)))
    with pytest.raises(AuthoringError, match="parametric"):
        standalone.run(seed=1, until=1.0)
    with pytest.raises(AuthoringError, match="parametric"):
        _ = gx.Resource("proto", capacity=[1.0]).capacity


def test_parametric_capacity_updates_from_authoring_context() -> None:
    seen: list[float] = []

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job))
        ctx.send(ctx.create(Job))
        ctx.send(ctx.create(Job))

    def control(ctx: ModelContext) -> None:
        seen.append(ctx.resource_capacity(clerk))
        assert ctx.resource_capacity("clerk") == 1.0
        ctx.set_resource_capacity(3.0, clerk)
        seen.append(ctx.resource_capacity("clerk"))

    model = gx.Model("capacity_updates")
    source = gx.Input("source", on_activate=emit)
    clerk = gx.Resource("clerk", capacity=1.0, service_time=5.0)
    sink = gx.Exit("sink")
    controller = gx.Autonomous("controller", on_activate=control)
    model.add(source)
    model.add(clerk)
    model.add(sink)
    model.add(controller)
    model.connect(source, clerk).connect(clerk, sink).connect(sink).connect(controller)
    model.activate(source, at=0.0)
    model.activate(controller, at=0.5)

    result = model.run(seed=1, until=1.0)

    assert seen == [1.0, 3.0]
    assert result.value("resource.clerk.capacity") == 3.0
    assert result.value("queue.IL_clerk.length.final") == 3
    assert result.value("queue.IL_clerk.length.peak") == 3

    bad = gx.Model("bad_capacity_update")
    source2 = gx.Input("source", message=Job, payload=Job())
    sink2 = gx.Exit("sink")
    updater = gx.Autonomous(
        "updater",
        on_activate=lambda ctx: ctx.set_resource_capacity(cast("Any", -1.0), source2),
    )
    bad.add(source2)
    bad.add(sink2)
    bad.add(updater)
    bad.connect(source2, sink2).connect(sink2).connect(updater)
    bad.activate(source2, at=0.0)
    bad.activate(updater, at=1.0)
    with pytest.raises(AuthoringError, match="capacity"):
        bad.run(seed=1, until=2.0)

    wrong = gx.Model("wrong_capacity_target")
    source3 = gx.Input("source", message=Job, payload=Job())
    sink3 = gx.Exit("sink")
    observer = gx.Autonomous(
        "observer",
        on_activate=lambda ctx: ctx.resource_capacity(sink3),
    )
    wrong.add(source3)
    wrong.add(sink3)
    wrong.add(observer)
    wrong.connect(source3, sink3).connect(sink3).connect(observer)
    wrong.activate(source3, at=0.0)
    wrong.activate(observer, at=1.0)
    with pytest.raises(NodeStateError, match="not a Resource"):
        wrong.run(seed=1, until=2.0)


def test_public_indexed_node_exports() -> None:
    assert gx.NodeCollection is NodeCollection
    assert cast("Any", gx.NodeCollection) is not None
