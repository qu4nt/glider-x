"""Tests for list statistics, frequency tables, and clear-statistics in authoring."""

from __future__ import annotations

import math
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, FrequencyTable, Message, ModelContext
from gliderx.kernel import FrequencyTableSummary, ListKind, QueueSummary, StatisticsError


class Job(Message):
    service: float = 1.0
    priority: int = 1


def test_list_statistics_context_methods_match_hand_computed_fixture() -> None:
    recorded: dict[str, object] = {}

    def controller(ctx: ModelContext) -> None:
        if ctx.now == 1.0:
            ctx.send(ctx.create(Job, priority=1), gate)
            ctx.send(ctx.create(Job, priority=2), gate)
        elif ctx.now == 4.0:
            ctx.send(ctx.create(Job, priority=3), gate)
        elif ctx.now == 7.0:
            ctx.set_gate_open(True, gate)
        elif ctx.now == 10.0:
            summary = ctx.list_statistics("EL_gate")
            recorded["summary"] = summary
            recorded["values"] = (
                ctx.list_length("EL_gate"),
                ctx.list_max_length("EL_gate"),
                ctx.list_min_length("EL_gate"),
                ctx.list_mean_length("EL_gate"),
                ctx.list_length_std_dev("EL_gate"),
                ctx.list_wait_mean("EL_gate"),
                ctx.list_wait_std_dev("EL_gate"),
                ctx.list_empty_time("EL_gate"),
                ctx.list_entries("EL_gate"),
            )

    model = gx.Model("list_statistics")
    gate = model.add(gx.Gate("gate", is_open=False))
    sink = model.add(gx.Exit("sink"))
    controller_node = model.add(gx.Autonomous("controller", on_activate=controller))
    model.connect(gate, sink).connect(sink).connect(controller_node)
    for time in (1.0, 4.0, 7.0, 10.0):
        model.activate(controller_node, at=time)

    result = model.run(seed=1, until=10.0)

    summary = cast("QueueSummary", recorded["summary"])
    assert summary.list_name == "EL_gate"
    assert summary.list_kind is ListKind.ENTRY
    assert summary.start_time == 0.0
    assert summary.end_time == 10.0
    assert summary.final_length == 0
    assert summary.max_length == 3
    assert summary.length_min == 0.0
    assert summary.length_max == 3.0
    assert summary.length_mean == pytest.approx(1.5)
    assert summary.length_variance == pytest.approx(1.65)
    assert summary.length_std_dev == pytest.approx(math.sqrt(1.65))
    assert summary.entries == 3
    assert summary.exits == 3
    assert summary.empty_time == pytest.approx(4.0)
    assert summary.empty_fraction == pytest.approx(0.4)
    assert summary.wait_count == 3
    assert summary.wait_min == 3.0
    assert summary.wait_max == 6.0
    assert summary.wait_mean == pytest.approx(5.0)
    assert summary.wait_variance == pytest.approx(3.0)
    assert summary.wait_std_dev == pytest.approx(math.sqrt(3.0))

    assert recorded["values"] == pytest.approx(
        (0, 3, 0.0, 1.5, math.sqrt(1.65), 5.0, math.sqrt(3.0), 4.0, 3)
    )
    assert result.value("queue.EL_gate.entries") == 3
    assert result.value("queue.EL_gate.exits") == 3
    assert result.value("queue.EL_gate.length.mean") == pytest.approx(1.5)
    assert result.value("queue.EL_gate.wait.mean") == pytest.approx(5.0)
    assert result.value("queue.EL_gate.wait.std_dev") == pytest.approx(math.sqrt(3.0))
    assert result.value("queue.EL_gate.empty_time") == pytest.approx(4.0)


def test_clear_statistics_resets_all_metrics_and_tables_without_changing_state() -> None:
    snapshots: dict[str, object] = {}
    exits: list[tuple[float, int, int]] = []

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, service=1.0, priority=1))
        ctx.send(ctx.create(Job, service=5.0, priority=2))
        ctx.send(ctx.create(Job, service=1.0, priority=3))

    def service(ctx: ModelContext, message: Message) -> float:
        del ctx
        return cast("Job", message).service

    def on_exit(ctx: ModelContext, message: Message) -> None:
        job = cast("Job", message)
        exits.append((ctx.now, message.id, job.priority))
        ctx.tabulate(ctx.now, "durations")

    def observer(ctx: ModelContext) -> None:
        if ctx.now == 2.0:
            ctx.tabulate(4.0, "durations")
        elif ctx.now == 3.0:
            snapshots["pre_table_counts"] = ctx.frequency_table("durations").counts
            snapshots["pre_queue_entries"] = ctx.list_entries("EL_clerk")
            snapshots["pre_queue_length"] = ctx.list_length("EL_clerk")
            snapshots["pre_resource_in_use"] = ctx.resource_in_use("clerk")
            ctx.clear_statistics()
            snapshots["post_table_counts"] = ctx.frequency_table("durations").counts
            snapshots["post_queue_length"] = ctx.list_length("EL_clerk")
            snapshots["post_resource_in_use"] = ctx.resource_in_use("clerk")
        elif ctx.now == 5.0:
            queue_summary = ctx.list_statistics("EL_clerk")
            snapshots["mid_queue"] = queue_summary
            snapshots["mid_queue_state"] = (
                ctx.list_length("EL_clerk"),
                ctx.resource_in_use("clerk"),
                ctx.resource_available("clerk"),
                ctx.held_resource_capacity("clerk"),
                ctx.frequency_table("durations").counts,
            )
        elif ctx.now == 8.0:
            snapshots["final_queue"] = ctx.list_statistics("EL_clerk")
            snapshots["final_il"] = ctx.list_statistics("IL_clerk")
            snapshots["final_table"] = ctx.frequency_table("durations").summary()
            snapshots["final_table_counts"] = ctx.frequency_table("durations").counts

    model = gx.Model("clear_all")
    durations = model.add_table(FrequencyTable("durations", start=0.0, width=5.0, intervals=2))
    assert model.table("durations") is durations
    source = model.add(gx.Input("source", on_activate=emit))
    clerk = model.add(gx.Resource("clerk", capacity=1, service_time=service))
    sink = model.add(gx.Exit("sink", on_receive=on_exit))
    observer_node = model.add(gx.Autonomous("observer", on_activate=observer))
    model.connect(source, clerk).connect(clerk, sink).connect(sink).connect(observer_node)
    model.activate(source, at=0.0)
    for time in (2.0, 3.0, 5.0, 8.0):
        model.activate(observer_node, at=time)

    result = model.run(seed=1, until=8.0)

    assert snapshots["pre_table_counts"] == (0, 2, 0, 0)
    assert snapshots["pre_queue_entries"] == 3
    assert snapshots["pre_queue_length"] == 1
    assert snapshots["pre_resource_in_use"] == 1.0
    assert snapshots["post_table_counts"] == (0, 0, 0, 0)
    assert snapshots["post_queue_length"] == 1
    assert snapshots["post_resource_in_use"] == 1.0

    mid_queue = cast("QueueSummary", snapshots["mid_queue"])
    assert mid_queue.start_time == 3.0
    assert mid_queue.entries == 0
    assert mid_queue.exits == 0
    assert mid_queue.max_length == 1
    assert mid_queue.length_min == 1.0
    assert mid_queue.length_mean == pytest.approx(1.0)
    assert mid_queue.wait_count == 0
    assert mid_queue.wait_mean is None
    assert mid_queue.empty_time == 0.0
    assert snapshots["mid_queue_state"] == (1, 1.0, 0.0, 0.0, (0, 0, 0, 0))

    final_queue = cast("QueueSummary", snapshots["final_queue"])
    assert final_queue.start_time == 3.0
    assert final_queue.end_time == 8.0
    assert final_queue.final_length == 0
    assert final_queue.max_length == 1
    assert final_queue.length_min == 0.0
    assert final_queue.length_max == 1.0
    assert final_queue.length_mean == pytest.approx(3.0 / 5.0)
    assert final_queue.length_std_dev == pytest.approx(math.sqrt(0.24))
    assert final_queue.entries == 0
    assert final_queue.exits == 1
    assert final_queue.empty_time == pytest.approx(2.0)
    assert final_queue.empty_fraction == pytest.approx(0.4)
    assert final_queue.wait_count == 1
    assert final_queue.wait_mean == 6.0
    assert final_queue.wait_std_dev == 0.0

    final_il = cast("QueueSummary", snapshots["final_il"])
    assert final_il.start_time == 3.0
    assert final_il.max_length == 1
    assert final_il.length_mean == pytest.approx(4.0 / 5.0)
    assert final_il.entries == 1
    assert final_il.exits == 2
    assert final_il.empty_time == pytest.approx(1.0)
    assert final_il.wait_count == 2
    assert final_il.wait_mean == 3.0
    assert final_il.wait_variance == pytest.approx(8.0)
    assert final_il.wait_min == 1.0
    assert final_il.wait_max == 5.0

    table_summary = cast("FrequencyTableSummary", snapshots["final_table"])
    assert table_summary.total == 2
    assert table_summary.underflow == 0
    assert table_summary.overflow == 0
    assert table_summary.counts == (0, 0, 2, 0)
    assert table_summary.bins[2].low == 5.0
    assert table_summary.bins[2].high == 10.0
    assert table_summary.bins[2].count == 2
    assert table_summary.bins[2].relative_frequency == 1.0

    assert result.value("simulation.end_time") == 8.0
    assert result.value("queue.EL_clerk.entries") == 0
    assert result.value("queue.EL_clerk.exits") == 1
    assert result.value("queue.EL_clerk.length.mean") == pytest.approx(0.6)
    assert result.value("queue.EL_clerk.length.peak") == 1
    assert result.value("queue.EL_clerk.wait.mean") == pytest.approx(6.0)
    assert result.value("queue.EL_clerk.empty_time") == pytest.approx(2.0)
    assert result.value("resource.clerk.admitted") == 1
    assert result.value("resource.clerk.departed") == 2
    assert result.value("resource.clerk.active") == 0
    assert result.value("resource.clerk.in_use.mean") == pytest.approx(0.8)
    assert result.value("resource.clerk.in_use.variance") == pytest.approx(0.16)
    assert result.value("resource.clerk.in_use.final") == 0.0
    assert result.value("resource.clerk.utilisation.mean") == pytest.approx(0.8)
    assert result.value("resource.clerk.allocated_time") == pytest.approx(4.0)
    assert result.value("exit.sink.count") == 2
    assert result.value("exit.sink.sojourn.mean") == pytest.approx(6.5)
    assert result.value("exit.sink.sojourn.variance") == pytest.approx(0.5)
    assert result.value("exit.sink.sojourn.min") == 6.0
    assert result.value("exit.sink.sojourn.max") == 7.0
    assert result.value("table.durations.total") == 2
    assert result.value("table.durations.underflow") == 0
    assert result.value("table.durations.overflow") == 0
    assert result.value("table.durations.interval_0.count") == 0
    assert result.value("table.durations.interval_1.count") == 2
    assert result.value("table.durations.interval_1.relative_frequency") == 1.0
    assert exits == [(1.0, 1, 1), (6.0, 2, 2), (7.0, 3, 3)]

    reference_model = gx.Model("clear_reference")
    reference_source = reference_model.add(gx.Input("source", on_activate=emit))
    reference_clerk = reference_model.add(gx.Resource("clerk", capacity=1, service_time=service))
    reference_sink = reference_model.add(
        gx.Exit(
            "sink",
            on_receive=lambda ctx, message: exits.append(
                (ctx.now, message.id, cast("Job", message).priority)
            ),
        )
    )
    reference_model.connect(reference_source, reference_clerk).connect(
        reference_clerk, reference_sink
    )
    reference_model.connect(reference_sink)
    reference_model.activate(reference_source, at=0.0)
    exits.clear()
    reference_result = reference_model.run(seed=1, until=8.0)
    assert exits == [(1.0, 1, 1), (6.0, 2, 2), (7.0, 3, 3)]
    assert reference_result.value("exit.sink.count") == 3
    assert reference_result.value("queue.EL_clerk.length.final") == 0
    assert reference_result.value("resource.clerk.in_use.final") == 0.0

    # Model table definitions remain untouched; fresh copies are used per run.
    assert durations.counts == (0, 0, 0, 0)
    second = model.run(seed=1, until=8.0)
    assert second.value("table.durations.total") == 2
    assert second.value("table.durations.interval_1.count") == 2


def test_clear_statistics_selectors_reset_only_selected_categories() -> None:
    def run_with_clear_mode(mode: str) -> dict[str, object]:
        observed: dict[str, object] = {}

        def emit(ctx: ModelContext) -> None:
            ctx.send(ctx.create(Job, service=1.0, priority=1))

        def service(ctx: ModelContext, message: Message) -> float:
            del ctx
            return cast("Job", message).service

        def on_exit(ctx: ModelContext, message: Message) -> None:
            del message
            ctx.tabulate(ctx.now, "durations")

        def observer(ctx: ModelContext) -> None:
            if ctx.now == 1.5:
                if mode == "nodes":
                    ctx.clear_statistics(nodes=["clerk"])
                elif mode == "lists":
                    ctx.clear_statistics(lists=["EL_clerk"])
                elif mode == "tables":
                    ctx.clear_statistics(tables=["durations"])
            elif ctx.now == 2.0:
                observed["queue_el_entries"] = ctx.list_entries("EL_clerk")
                observed["queue_il_entries"] = ctx.list_entries("IL_clerk")
                observed["table_total"] = ctx.frequency_table("durations").total

        model = gx.Model(f"clear_{mode}")
        model.add_table(FrequencyTable("durations", start=0.0, width=5.0, intervals=1))
        source = model.add(gx.Input("source", on_activate=emit))
        clerk = model.add(gx.Resource("clerk", capacity=1, service_time=service))
        sink = model.add(gx.Exit("sink", on_receive=on_exit))
        observer_node = model.add(gx.Autonomous("observer", on_activate=observer))
        model.connect(source, clerk).connect(clerk, sink).connect(sink).connect(observer_node)
        model.activate(source, at=0.0)
        model.activate(observer_node, at=1.5)
        model.activate(observer_node, at=2.0)
        result = model.run(seed=1, until=2.0)
        observed["result"] = result
        return observed

    nodes_result = run_with_clear_mode("nodes")
    assert nodes_result["queue_el_entries"] == 0
    assert nodes_result["queue_il_entries"] == 0
    assert nodes_result["table_total"] == 1
    nodes_metrics = cast("gx.SimulationResult", nodes_result["result"])
    assert nodes_metrics.value("queue.EL_clerk.entries") == 0
    assert nodes_metrics.value("queue.IL_clerk.entries") == 0
    assert nodes_metrics.value("resource.clerk.admitted") == 0
    assert nodes_metrics.value("resource.clerk.departed") == 0
    assert nodes_metrics.value("resource.clerk.allocated_time") == 0.0
    assert nodes_metrics.value("resource.clerk.in_use.mean") == 0.0
    assert nodes_metrics.value("exit.sink.count") == 1
    assert nodes_metrics.value("table.durations.total") == 1

    lists_result = run_with_clear_mode("lists")
    assert lists_result["queue_el_entries"] == 0
    assert lists_result["queue_il_entries"] == 1
    assert lists_result["table_total"] == 1
    lists_metrics = cast("gx.SimulationResult", lists_result["result"])
    assert lists_metrics.value("queue.EL_clerk.entries") == 0
    assert lists_metrics.value("queue.IL_clerk.entries") == 1
    assert lists_metrics.value("resource.clerk.admitted") == 1
    assert lists_metrics.value("exit.sink.count") == 1

    tables_result = run_with_clear_mode("tables")
    assert tables_result["queue_el_entries"] == 1
    assert tables_result["queue_il_entries"] == 1
    assert tables_result["table_total"] == 0
    tables_metrics = cast("gx.SimulationResult", tables_result["result"])
    assert tables_metrics.value("table.durations.total") == 0
    assert tables_metrics.value("exit.sink.count") == 1


def test_clear_statistics_validation_errors() -> None:
    def expect_error(
        callback: Any,
        message: str,
        *,
        table: bool = False,
    ) -> None:
        model = gx.Model("clear_errors")
        if table:
            model.add_table(FrequencyTable("durations", start=0.0, width=1.0, intervals=1))
        model.add(gx.Exit("sink"))
        model.add(gx.Autonomous("bad", on_activate=callback))
        model.activate("bad", at=0.0)
        with pytest.raises(AuthoringError, match=message):
            model.run(seed=1, until=1.0)

    expect_error(
        lambda ctx: ctx.clear_statistics(lists=["EL_missing"]),
        "Unknown message list",
    )
    expect_error(
        lambda ctx: ctx.clear_statistics(tables=["missing"]),
        "Unknown frequency table",
        table=True,
    )
    expect_error(
        lambda ctx: ctx.clear_statistics(nodes=["ghost"]),
        "has no node named 'ghost'",
    )
    expect_error(
        lambda ctx: ctx.clear_statistics(nodes=cast("Any", [5])),
        "nodes must contain",
    )
    expect_error(
        lambda ctx: ctx.clear_statistics(lists=cast("Any", 5)),
        "lists must be",
    )
    expect_error(
        lambda ctx: ctx.clear_statistics(tables=cast("Any", [5])),
        "tables must contain",
        table=True,
    )
    expect_error(
        lambda ctx: ctx.frequency_table("missing"),
        "has no frequency table named 'missing'",
        table=True,
    )
    expect_error(
        lambda ctx: ctx.tabulate(1.0, "missing"),
        "has no frequency table named 'missing'",
        table=True,
    )
    expect_error(
        lambda ctx: ctx.tabulate(1.0, cast("Any", 5)),
        "frequency table name or FrequencyTable",
        table=True,
    )

    model = gx.Model("tabulate_validation")
    model.add_table(FrequencyTable("durations", start=0.0, width=1.0, intervals=1))
    model.add(gx.Exit("sink"))
    model.add(
        gx.Autonomous(
            "bad",
            on_activate=lambda ctx: ctx.tabulate(cast("Any", math.nan), "durations"),
        )
    )
    model.activate("bad", at=0.0)
    with pytest.raises(StatisticsError, match="Frequency table value"):
        model.run(seed=1, until=1.0)


def test_model_tables_api_and_frequency_table_instances() -> None:
    model = gx.Model("tables_api")
    model.add(gx.Exit("sink"))
    durations = FrequencyTable("durations", start=0.0, width=5.0, intervals=2)
    attached = model.add_table(durations)
    assert attached is durations
    assert model.tables == {"durations": durations}
    assert model.get_table("durations") is durations
    assert model.get_table("missing") is None
    assert model.table("durations") is durations
    with pytest.raises(AuthoringError, match="no frequency table named"):
        model.table("missing")
    with pytest.raises(AuthoringError, match="already used"):
        model.add_table(FrequencyTable("durations"))
    with pytest.raises(AuthoringError, match="already named"):
        model.add_table("alias", durations)
    with pytest.raises(AuthoringError, match="already named"):
        model.add_table(durations, name="alias")
    with pytest.raises(AuthoringError, match="FrequencyTable instance"):
        model.add_table(cast("Any", 5))
    with pytest.raises(AuthoringError, match="requires a FrequencyTable"):
        model.add_table("missing", cast("Any", 5))
    with pytest.raises(AuthoringError, match="not both"):
        model.add_table("durations", durations, name="durations")
    with pytest.raises(AuthoringError, match="snake_case"):
        model.add_table("Bad Name", FrequencyTable("other"))

    used_definition = FrequencyTable("values", start=0.0, width=2.0, intervals=1)
    table_model = gx.Model("table_object_in_callback")
    table_model.add_table(used_definition)
    table_model.add(gx.Exit("sink"))
    table_model.add(
        gx.Autonomous(
            "writer",
            on_activate=lambda ctx: ctx.tabulate(1.0, used_definition),
        )
    )
    table_model.activate("writer", at=0.0)
    result = table_model.run(seed=1, until=1.0)
    assert result.value("table.values.total") == 1
    assert used_definition.counts == (0, 0, 0)

    session = table_model.session(seed=1, until=1.0, cleanup=False)
    assert session.frequency_table("values") is not used_definition
    assert session.frequency_tables["values"].counts == (0, 0, 0)
    session.run()
    session.close()
    with pytest.raises(AuthoringError, match="closed"):
        session.frequency_table("values")
    with pytest.raises(AuthoringError, match="closed"):
        session.clear_statistics()
