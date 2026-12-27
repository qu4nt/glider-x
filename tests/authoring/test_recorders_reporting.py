"""Tests for named trajectory/table recorders in the authoring API."""

from __future__ import annotations

import math
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import (
    AuthoringError,
    FrequencyTable,
    Message,
    ModelContext,
    TableRecorder,
    TrajectoryRecorder,
)
from gliderx.kernel import ResultError


class Job(Message):
    priority: int = 1


def test_model_recorder_declarations_lookup_and_name_conflicts() -> None:
    model = gx.Model("recorder_declarations")
    model.add(gx.Exit("sink"))

    series = model.add_trajectory("series", unit="jobs", description="Series")
    rows = model.add_table_recorder("rows", ["time", "value"], description="Rows")
    hist = FrequencyTable("hist", start=0.0, width=1.0, intervals=1)
    model.add_table(hist)

    assert isinstance(series, TrajectoryRecorder)
    assert series.name == "series"
    assert series.unit == "jobs"
    assert series.description == "Series"
    assert isinstance(rows, TableRecorder)
    assert rows.name == "rows"
    assert rows.columns == ("time", "value")
    assert model.trajectory_recorders == {"series": series}
    assert model.table_recorders == {"rows": rows}
    assert model.get_trajectory_recorder("series") is series
    assert model.get_trajectory_recorder("missing") is None
    assert model.trajectory_recorder("series") is series
    assert model.get_table_recorder("rows") is rows
    assert model.get_table_recorder("missing") is None
    assert model.table_recorder("rows") is rows
    with pytest.raises(AuthoringError, match="no trajectory recorder named"):
        model.trajectory_recorder("missing")
    with pytest.raises(AuthoringError, match="no table recorder named"):
        model.table_recorder("missing")

    prebuilt_trajectory = TrajectoryRecorder("markers", unit="count")
    prebuilt_table = TableRecorder("batches", ["value"])
    assert model.add_recorder(prebuilt_trajectory) is prebuilt_trajectory
    assert model.add_recorder(prebuilt_table) is prebuilt_table
    assert set(model.trajectory_recorders) == {"series", "markers"}
    assert set(model.table_recorders) == {"rows", "batches"}

    with pytest.raises(AuthoringError, match="already used"):
        model.add_trajectory("series")
    with pytest.raises(AuthoringError, match="already used"):
        model.add_table_recorder("rows", ["value"])
    with pytest.raises(AuthoringError, match="already used"):
        model.add_recorder(TrajectoryRecorder("rows"))
    with pytest.raises(AuthoringError, match="already used"):
        model.add_recorder(TableRecorder("series", ["value"]))
    with pytest.raises(AuthoringError, match="already used"):
        model.add_trajectory("hist")
    with pytest.raises(AuthoringError, match="already used"):
        model.add_table_recorder("hist", ["value"])
    with pytest.raises(AuthoringError, match="already used"):
        model.add_table(FrequencyTable("series"))
    with pytest.raises(AuthoringError, match="already used"):
        model.add_table(FrequencyTable("rows"))
    with pytest.raises(AuthoringError, match="TrajectoryRecorder or TableRecorder"):
        model.add_recorder(cast("Any", 5))
    with pytest.raises(AuthoringError, match="recorder name"):
        model.add_trajectory("Bad Name")
    with pytest.raises(AuthoringError, match="column names"):
        model.add_table_recorder("bad_columns", ["Bad Name"])


def _build_recorder_model() -> tuple[
    gx.Model, TrajectoryRecorder, TableRecorder, FrequencyTable, gx.Node, gx.Node
]:
    model = gx.Model("recorder_model")
    series = model.add_trajectory("queue.length", unit="jobs", description="Queue length")
    completions = model.add_table_recorder(
        "completions", ("time", "priority"), description="Completed jobs"
    )
    hist = FrequencyTable("hist", start=0.0, width=2.0, intervals=2)
    model.add_table(hist)

    clerk = gx.Resource("clerk", capacity=1, service_time=2.0)

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, priority=1))
        ctx.send(ctx.create(Job, priority=2))
        ctx.sample(series, float(ctx.queue_length(clerk)))

    def pulse(ctx: ModelContext) -> None:
        ctx.sample("queue.length", float(ctx.queue_length(clerk)), at_time=ctx.now)

    def on_exit(ctx: ModelContext, message: Message) -> None:
        job = cast("Job", message)
        if job.priority == 1:
            ctx.record_row(completions, time=ctx.now, priority=job.priority)
        else:
            ctx.record_row("completions", [ctx.now, job.priority])
        ctx.sample("queue.length", float(ctx.queue_length(clerk)))
        ctx.tabulate(ctx.now, hist)

    source = model.add(gx.Input("source", on_activate=emit))
    model.add(clerk)
    sink = model.add(gx.Exit("sink", on_receive=on_exit))
    sampler = model.add(gx.Autonomous("sampler", on_activate=pulse))
    model.connect(source, clerk).connect(clerk, sink).connect(sink).connect(sampler)
    model.activate(source, at=0.0)
    model.activate(sampler, at=1.0)
    return model, series, completions, hist, source, sink


def test_model_recorders_capture_events_and_frequency_tables_in_result() -> None:
    model, series, completions, hist, _, _ = _build_recorder_model()
    result = model.run(seed=1, until=5.0)

    trajectory = result.trajectory("queue.length")
    assert trajectory is not None
    assert trajectory.times == (0.0, 1.0, 2.0, 4.0)
    assert trajectory.values == (2.0, 1.0, 0.0, 0.0)
    assert trajectory.unit == "jobs"
    assert trajectory.description == "Queue length"

    table = result.table("completions")
    assert table is not None
    assert table.columns == ("time", "priority")
    assert table.rows == ((2.0, 1), (4.0, 2))
    assert table.description == "Completed jobs"

    histogram = result.table("hist")
    assert histogram is not None
    assert histogram.columns == (
        "kind",
        "index",
        "low",
        "high",
        "count",
        "relative_frequency",
    )
    assert histogram.rows == (
        ("underflow", 0, None, 0.0, 0, 0.0),
        ("interval", 1, 0.0, 2.0, 0, 0.0),
        ("interval", 2, 2.0, 4.0, 1, 0.5),
        ("overflow", 3, 4.0, None, 1, 0.5),
    )
    assert result.value("table.hist.total") == 2
    assert result.value("table.hist.overflow") == 1
    assert result.value("table.hist.interval_1.count") == 1
    assert result.value("table.hist.interval_1.relative_frequency") == pytest.approx(0.5)

    # Model definitions stay empty; runs use fresh recorder copies.
    assert series.to_trajectory() is None
    assert len(completions) == 0
    assert hist.total == 0
    second = model.run(seed=1, until=5.0)
    assert second.to_dict() == result.to_dict()
    assert result.to_json() == result.to_json()

    session = model.session(seed=1, until=5.0, cleanup=False)
    assert session.trajectory_recorders["queue.length"].times == ()
    assert session.table_recorders["completions"].rows == ()
    assert session.frequency_table("hist").total == 0
    session_result = session.run()
    assert session.trajectory_recorders["queue.length"].times == (0.0, 1.0, 2.0, 4.0)
    assert session.table_recorders["completions"].rows == ((2.0, 1), (4.0, 2))
    assert session.frequency_table("hist").total == 2
    assert session_result.table("hist") is not None
    session.close()
    with pytest.raises(AuthoringError, match="closed"):
        session.trajectory_recorder("queue.length")
    with pytest.raises(AuthoringError, match="closed"):
        session.table_recorder("completions")


def test_context_sample_explicit_time_and_recorder_errors() -> None:
    model = gx.Model("explicit_time")
    model.add_trajectory("markers", unit="count")
    model.add_table_recorder("rows", ("value",))
    model.add(gx.Exit("sink"))

    def activate(ctx: ModelContext) -> None:
        ctx.sample("markers", 7.0, at_time=2.0)

    node = model.add(gx.Autonomous("marker", on_activate=activate))
    model.activate(node, at=0.0)
    result = model.run(seed=1, until=3.0)
    trajectory = result.trajectory("markers")
    assert trajectory is not None
    assert trajectory.times == (2.0,)
    assert trajectory.values == (7.0,)
    assert result.table("rows") is not None
    assert result.table("rows").rows == ()

    def expect_run_error(callback: Any, error_type: type[Exception], message: str) -> None:
        error_model = gx.Model("context_errors")
        error_model.add_trajectory("series")
        error_model.add_table_recorder("rows", ("value",))
        error_model.add(gx.Exit("sink"))
        bad = error_model.add(gx.Autonomous("bad", on_activate=callback))
        error_model.activate(bad, at=0.0)
        with pytest.raises(error_type, match=message):
            error_model.run(seed=1, until=1.0)

    expect_run_error(
        lambda ctx: ctx.sample("missing", 1.0),
        AuthoringError,
        "no trajectory recorder named 'missing'",
    )
    expect_run_error(
        lambda ctx: ctx.record_row("missing", [1]),
        AuthoringError,
        "no table recorder named 'missing'",
    )
    expect_run_error(
        lambda ctx: ctx.sample(cast("Any", 5), 1.0),
        AuthoringError,
        "recorder name or TrajectoryRecorder",
    )
    expect_run_error(
        lambda ctx: ctx.record_row(cast("Any", 5), [1]),
        AuthoringError,
        "recorder name or TableRecorder",
    )
    expect_run_error(
        lambda ctx: ctx.record_row("rows"),
        AuthoringError,
        "requires a values mapping/sequence or keyword columns",
    )
    expect_run_error(
        lambda ctx: ctx.record_row("rows", [1], value=2),
        AuthoringError,
        "not both",
    )
    expect_run_error(
        lambda ctx: ctx.sample("series", math.nan),
        ResultError,
        "finite real",
    )
    expect_run_error(
        lambda ctx: ctx.sample("series", 1.0, at_time=-1.0),
        ResultError,
        "non-negative",
    )
    expect_run_error(
        lambda ctx: (
            ctx.sample("series", 1.0, at_time=2.0),
            ctx.sample("series", 2.0, at_time=1.0),
        ),
        ResultError,
        "precedes",
    )
    expect_run_error(
        lambda ctx: ctx.record_row("rows", {"wrong": 1}),
        ResultError,
        "does not match schema",
    )
    expect_run_error(
        lambda ctx: ctx.record_row("rows", [1, 2]),
        ResultError,
        "row has 2 values",
    )
    expect_run_error(
        lambda ctx: ctx.record_row("rows", [math.nan]),
        ResultError,
        "must not be NaN",
    )
    expect_run_error(
        lambda ctx: ctx.trajectory_recorder("missing"),
        AuthoringError,
        "no trajectory recorder named 'missing'",
    )
    expect_run_error(
        lambda ctx: ctx.table_recorder("missing"),
        AuthoringError,
        "no table recorder named 'missing'",
    )
