"""Tests for observers, immutable events, result containers, and report output."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from gliderx.kernel import (
    ExitEvent,
    ExitNode,
    ExitStats,
    InputNode,
    ListEvent,
    ListEventKind,
    ListKind,
    Metric,
    NetworkRuntime,
    NodeContext,
    Observation,
    ObserverHub,
    QueueStats,
    ResourceEvent,
    ResourceEventKind,
    ResourceNode,
    ResourceStats,
    ResultBuilder,
    ResultError,
    SimulationResult,
    Trajectory,
)
from tests.kernel.helpers import job_schema


class _Recorder:
    def __init__(self, name: str, log: list[tuple[str, Observation]]) -> None:
        self.name = name
        self.log = log

    def on_event(self, event: Observation) -> None:
        self.log.append((self.name, event))


def _sample_list_event(sequence: int = 1) -> ListEvent:
    return ListEvent(
        kind=ListEventKind.ENTERED,
        list_name="EL_queue",
        list_kind=ListKind.ENTRY,
        message_id=1,
        time=1.0,
        sequence=sequence,
        length_before=0,
        length_after=1,
    )


def test_observer_hub_dispatches_in_registration_order_and_validates_membership() -> None:
    log: list[tuple[str, Observation]] = []
    first = _Recorder("first", log)
    second = _Recorder("second", log)
    hub = ObserverHub([first, second])
    event = _sample_list_event()

    assert len(hub) == 2
    assert hub.observers == (first, second)
    hub.publish(event)
    assert log == [("first", event), ("second", event)]
    assert log[0][1] is log[1][1] is event

    with pytest.raises(ValueError, match="already registered"):
        hub.add_observer(first)
    hub.remove_observer(first)
    with pytest.raises(ValueError, match="not registered"):
        hub.remove_observer(first)
    hub.publish(_sample_list_event(2))
    assert log[-1][0] == "second"
    assert len(hub) == 1


def test_observer_exception_propagates_to_caller() -> None:
    class FailingObserver:
        def on_event(self, event: Observation) -> None:
            raise RuntimeError("observer failed")

    hub = ObserverHub([FailingObserver()])
    with pytest.raises(RuntimeError, match="observer failed"):
        hub.publish(_sample_list_event())


def _build_network(observers: list[Any]) -> NetworkRuntime:
    produced = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        produced += 1
        ctx.send(ctx.create("job", {"service": 5.0, "priority": produced}))
        if produced < 3:
            ctx.schedule_after(1.0)

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("clerk", capacity=1, service_time=5.0)
    exit_node = ExitNode("sink")
    network = NetworkRuntime(
        nodes=[source, resource, exit_node],
        messages=[job_schema()],
        connections={"sink": []},
        observers=observers,
    )
    network.schedule_activation("source", 0.0)
    return network


def test_network_observers_receive_ordered_immutable_events() -> None:
    log_a: list[tuple[str, Observation]] = []
    log_b: list[tuple[str, Observation]] = []
    first = _Recorder("a", log_a)
    second = _Recorder("b", log_b)
    network = _build_network([first, second])

    assert network.observers == (first, second)
    assert network.run() == 6

    assert [event for _name, event in log_a] == [event for _name, event in log_b]
    assert all(a is b for (_na, a), (_nb, b) in zip(log_a, log_b, strict=True))
    events = [event for _name, event in log_a]
    assert [event.time for event in events] == sorted(event.time for event in events)

    list_events = [event for event in events if isinstance(event, ListEvent)]
    resource_events = [event for event in events if isinstance(event, ResourceEvent)]
    exit_events = [event for event in events if isinstance(event, ExitEvent)]
    assert len(list_events) == 18
    assert len(resource_events) == 6
    assert len(exit_events) == 3
    assert [event.kind for event in resource_events] == [
        ResourceEventKind.ADMITTED,
        ResourceEventKind.DEPARTED,
        ResourceEventKind.ADMITTED,
        ResourceEventKind.DEPARTED,
        ResourceEventKind.ADMITTED,
        ResourceEventKind.DEPARTED,
    ]
    assert [event.sojourn_time for event in exit_events] == [5.0, 9.0, 13.0]
    assert [event.message_id for event in exit_events] == [1, 2, 3]

    for event, field, value in (
        (events[0], "time", 99.0),
        (resource_events[0], "in_use", 0.0),
        (exit_events[0], "node_id", "other"),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(event, field, value)


def test_observer_can_be_added_and_removed_after_network_construction() -> None:
    log: list[tuple[str, Observation]] = []
    network = _build_network([])
    observer = _Recorder("late", log)
    network.add_observer(observer)
    network.run()
    assert len(log) == 27

    log.clear()
    network.remove_observer(observer)
    with pytest.raises(ValueError, match="not registered"):
        network.remove_observer(observer)


def test_result_builder_snapshots_metrics_metadata_and_trajectories() -> None:
    builder = ResultBuilder(metadata={"seed": 42, "tags": ("a", "b")})
    builder.set_metric("queue.wait.mean", 3.5, unit="minutes", description="Mean wait")
    builder.set_metric("count", 2)
    builder.set_metric("queue.wait.mean", 4.5, unit="minutes", description="Mean wait")
    builder.observe("queue.length", 1.0, 0.5, unit="jobs")
    builder.observe("queue.length", 2.0, 1.5, description="Queue length")
    builder.observe("arrivals.count", 5.0, 0.0)

    result = builder.snapshot()
    assert isinstance(result, SimulationResult)
    assert [metric.name for metric in result.metrics] == ["count", "queue.wait.mean"]
    assert result.value("count") == 2
    assert result.value("queue.wait.mean") == 4.5
    assert result.metric_values() == {"count": 2, "queue.wait.mean": 4.5}
    assert result.metric("missing") is None
    with pytest.raises(KeyError, match="missing"):
        result.value("missing")
    assert result.trajectory("missing") is None

    trajectory = result.trajectory("queue.length")
    assert trajectory is not None
    assert trajectory.times == (0.5, 1.5)
    assert trajectory.values == (1.0, 2.0)
    assert trajectory.unit == "jobs"
    assert trajectory.description == "Queue length"
    assert trajectory.last_time == 1.5
    assert trajectory.last_value == 2.0

    # Snapshot is immutable and detached from later builder changes.
    builder.set_metric("count", 99)
    builder.observe("queue.length", 99.0, 3.0)
    assert result.value("count") == 2
    assert result.trajectory("queue.length") == trajectory
    with pytest.raises(FrozenInstanceError):
        result.metadata = ()  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        trajectory.unit = "other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.metrics[0].value = 1  # type: ignore[misc]

    structured = result.to_dict()
    assert structured["metrics"] == {
        "count": {"value": 2, "unit": None, "description": ""},
        "queue.wait.mean": {"value": 4.5, "unit": "minutes", "description": "Mean wait"},
    }
    assert structured["trajectories"] == {
        "arrivals.count": {
            "name": "arrivals.count",
            "unit": None,
            "description": "",
            "times": [0.0],
            "values": [5.0],
        },
        "queue.length": {
            "name": "queue.length",
            "unit": "jobs",
            "description": "Queue length",
            "times": [0.5, 1.5],
            "values": [1.0, 2.0],
        },
    }
    assert structured["metadata"] == {"seed": 42, "tags": ("a", "b")}

    report = result.format_text(title="Clinic run")
    assert report.startswith("Clinic run\n\nMetrics:\n")
    assert "queue.wait.mean = 4.5 [minutes] - Mean wait" in report
    assert "queue.length: 2 points, last=2.0 at t=1.5 [jobs]" in report
    assert "seed = 42" in report


def test_result_validation_errors() -> None:
    builder = ResultBuilder()
    for name in ("", "bad name", "1metric", ".leading"):
        with pytest.raises(ResultError, match="Metric name"):
            builder.set_metric(name, 1.0)
    for value in (float("nan"), float("inf"), [1, 2], {"a": 1}):
        with pytest.raises(ResultError):
            builder.set_metric("valid.metric", cast("Any", value))
    with pytest.raises(ResultError, match="Metadata key"):
        ResultBuilder(metadata={"bad key": 1})
    with pytest.raises(ResultError, match="Metadata"):
        ResultBuilder(metadata={"valid": [1, 2]})
    with pytest.raises(ResultError, match="Metadata"):
        ResultBuilder(metadata={"valid": float("nan")})

    builder.observe("traj", 1.0, 0.0)
    with pytest.raises(ResultError, match="Trajectory 'traj' time"):
        builder.observe("traj", 1.0, -1.0)
    builder.observe("traj", 2.0, 1.0, unit="seconds", description="Length")
    with pytest.raises(ResultError, match="unit conflicts"):
        builder.observe("traj", 3.0, 2.0, unit="minutes")
    with pytest.raises(ResultError, match="description conflicts"):
        builder.observe("traj", 3.0, 2.0, description="Other")
    with pytest.raises(ResultError, match="finite real"):
        builder.observe("traj", float("nan"), 2.0)
    with pytest.raises(ResultError, match="Trajectory name"):
        builder.observe("Bad Name", 1.0, 0.0)
    with pytest.raises(ResultError, match="precedes"):
        builder.observe("traj", 1.0, 0.5)


def test_trajectory_direct_validation_and_report_with_no_data() -> None:
    with pytest.raises(ResultError, match="at least one point"):
        Trajectory("empty", (), ())
    with pytest.raises(ResultError, match="times and"):
        Trajectory("bad", (0.0, 1.0), (1.0,))
    with pytest.raises(ResultError, match="non-decreasing"):
        Trajectory("bad", (1.0, 0.5), (1.0, 2.0))
    with pytest.raises(ResultError, match="finite real"):
        Trajectory("bad", (0.0,), (float("nan"),))
    with pytest.raises(ResultError, match="Metric"):
        Metric("bad name", 1.0)

    empty = ResultBuilder().snapshot()
    report = empty.format_text()
    assert report == (
        "Simulation result\n\nMetrics:\n  (none)\n\nTables:\n  (none)\n\nTrajectories:\n  (none)"
    )


def test_end_to_end_stats_metrics_are_inspectable_with_stable_names() -> None:
    queue_el = QueueStats("EL_clerk")
    queue_il = QueueStats("IL_clerk")
    resource_stats = ResourceStats("clerk")
    exit_stats = ExitStats("sink")
    network = _build_network([queue_el, queue_il, resource_stats, exit_stats])
    network.run()
    horizon = 16.0

    builder = ResultBuilder(metadata={"engine": "glider-x", "seed": 0})
    queue_el.record_metrics(builder, horizon)
    queue_il.record_metrics(builder, horizon)
    resource_stats.record_metrics(builder, horizon)
    exit_stats.record_metrics(builder, horizon)
    builder.observe("queue.EL_clerk.length", 1.0, 1.0)
    result = builder.snapshot()

    assert result.value("queue.EL_clerk.length.mean") == pytest.approx(0.75)
    assert result.value("queue.EL_clerk.length.peak") == 2
    assert result.value("queue.EL_clerk.wait.mean") == pytest.approx(4.0)
    assert result.value("queue.IL_clerk.length.mean") == pytest.approx(15.0 / 16.0)
    assert result.value("queue.IL_clerk.wait.max") == 5.0
    assert result.value("resource.clerk.utilisation.mean") == pytest.approx(15.0 / 16.0)
    assert result.value("resource.clerk.allocated_time") == pytest.approx(15.0)
    assert result.value("exit.sink.count") == 3
    assert result.value("exit.sink.sojourn.mean") == pytest.approx(9.0)
    assert result.to_dict()["metrics"]["exit.sink.count"]["value"] == 3
    assert "exit.sink.sojourn.max = 13.0" in result.format_text()
