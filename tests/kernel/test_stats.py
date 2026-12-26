"""Tests for online sample/time-weighted statistics and queue/resource/exit metrics."""

from __future__ import annotations

import math
from typing import Any, cast

import pytest

from gliderx.kernel import (
    ExitNode,
    ExitStats,
    InputNode,
    InvalidTimeError,
    ListEvent,
    ListEventKind,
    ListKind,
    NetworkRuntime,
    NodeContext,
    QueueStats,
    ResourceNode,
    ResourceStats,
    ResultBuilder,
    RunningMoments,
    StatisticsError,
    TimeWeightedStats,
)
from tests.kernel.helpers import job_schema


def _list_event(
    kind: ListEventKind,
    sequence: int,
    time: float,
    before: int,
    after: int,
    message_id: int,
    *,
    list_name: str = "EL_queue",
    list_kind: ListKind = ListKind.ENTRY,
) -> ListEvent:
    return ListEvent(
        kind=kind,
        list_name=list_name,
        list_kind=list_kind,
        message_id=message_id,
        time=time,
        sequence=sequence,
        length_before=before,
        length_after=after,
    )


def test_running_moments_match_hand_computed_sample_statistics() -> None:
    moments = RunningMoments()
    for value in (2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0):
        moments.observe(value)

    summary = moments.summary()

    assert moments.count == 8
    assert summary.count == 8
    assert summary.mean == pytest.approx(5.0)
    assert summary.variance == pytest.approx(32.0 / 7.0)
    assert summary.std_dev == pytest.approx(math.sqrt(32.0 / 7.0))
    assert summary.min == 2.0
    assert summary.max == 9.0
    assert summary.total == 40.0


def test_running_moments_single_observation_and_empty_errors() -> None:
    moments = RunningMoments()
    with pytest.raises(StatisticsError, match="without observations"):
        moments.summary()
    moments.observe(3.5)
    summary = moments.summary()
    assert summary.count == 1
    assert summary.mean == 3.5
    assert summary.variance == 0.0
    assert summary.std_dev == 0.0
    assert summary.min == summary.max == 3.5


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, "1"])
def test_running_moments_reject_invalid_observations_without_mutating_state(
    value: Any,
) -> None:
    moments = RunningMoments()
    moments.observe(1.0)
    with pytest.raises(StatisticsError, match="Observation"):
        moments.observe(cast("Any", value))
    assert moments.count == 1
    assert moments.summary().mean == 1.0


def test_time_weighted_stats_match_hand_computed_piecewise_constant_integral() -> None:
    stats = TimeWeightedStats(initial_value=2.0, start_time=0.0)
    stats.observe(5.0, at_time=4.0)
    stats.observe(4.0, at_time=5.0)
    stats.observe(7.0, at_time=8.0)

    assert stats.current_value == 7.0
    assert stats.last_time == 8.0
    assert stats.start_time == 0.0

    summary = stats.summary(12.0)
    # Areas: 2*4 + 5*1 + 4*3 + 7*4 = 53; squares: 4*4 + 25*1 + 16*3 + 49*4 = 285.
    assert summary.elapsed == 12.0
    assert summary.mean == pytest.approx(53.0 / 12.0)
    assert summary.variance == pytest.approx(285.0 / 12.0 - (53.0 / 12.0) ** 2)
    assert summary.std_dev == pytest.approx(math.sqrt(285.0 / 12.0 - (53.0 / 12.0) ** 2))
    assert summary.min == 2.0
    assert summary.max == 7.0
    assert summary.final == 7.0

    # Summarizing is pure: accumulator state is unchanged.
    assert stats.last_time == 8.0
    assert stats.summary(12.0) == summary
    stats.observe(1.0, at_time=12.0)
    after_change = stats.summary(12.0)
    assert after_change.mean == summary.mean
    assert after_change.variance == summary.variance
    assert after_change.final == 1.0
    assert after_change.min == 1.0
    assert after_change.max == 7.0
    assert stats.summary(16.0).mean == pytest.approx((53.0 + 1.0 * 4.0) / 16.0)


def test_time_weighted_validation_and_zero_elapsed() -> None:
    stats = TimeWeightedStats(1.0, start_time=0.0)
    with pytest.raises(StatisticsError, match="positive elapsed"):
        stats.summary(0.0)
    with pytest.raises(InvalidTimeError, match="non-negative"):
        stats.observe(2.0, at_time=-1.0)
    with pytest.raises(StatisticsError, match="Time-weighted value"):
        stats.observe(cast("Any", True), at_time=1.0)
    with pytest.raises(StatisticsError, match="Time-weighted value"):
        stats.observe(cast("Any", float("nan")), at_time=1.0)
    stats.observe(3.0, at_time=2.0)
    with pytest.raises(InvalidTimeError, match="precedes"):
        stats.observe(4.0, at_time=1.5)
    with pytest.raises(InvalidTimeError, match="Cannot summarize"):
        stats.summary(1.5)
    assert stats.current_value == 3.0
    assert stats.last_time == 2.0


def test_time_weighted_zero_duration_observations_update_current_and_extrema() -> None:
    stats = TimeWeightedStats(1.0, start_time=0.0)
    stats.observe(9.0, at_time=0.0)
    stats.observe(4.0, at_time=0.0)
    summary = stats.summary(2.0)
    assert summary.mean == 4.0
    assert summary.variance == 0.0
    assert summary.min == 1.0
    assert summary.max == 9.0
    assert summary.final == 4.0


def test_queue_stats_match_hand_computed_events() -> None:
    stats = QueueStats("EL_queue", start_time=0.0)
    events = [
        _list_event(ListEventKind.ENTERED, 1, 1.0, 0, 1, 1),
        _list_event(ListEventKind.EXITED, 2, 4.0, 1, 0, 1),
        _list_event(ListEventKind.ENTERED, 3, 6.0, 0, 1, 2),
        _list_event(ListEventKind.ENTERED, 4, 8.0, 1, 2, 3),
        _list_event(ListEventKind.EXITED, 5, 10.0, 2, 1, 2),
        _list_event(ListEventKind.EXITED, 6, 12.0, 1, 0, 3),
    ]
    for event in events:
        stats.on_event(event)

    summary = stats.summary(16.0)

    assert summary.list_name == "EL_queue"
    assert summary.list_kind is ListKind.ENTRY
    assert summary.start_time == 0.0
    assert summary.end_time == 16.0
    # Lengths: 0 on [0,1), 1 on [1,4), 0 on [4,6), 1 on [6,8), 2 on [8,10), 1 on [10,12), 0 on [12,16)
    assert summary.length_mean == pytest.approx(11.0 / 16.0)
    assert summary.length_variance == pytest.approx(15.0 / 16.0 - (11.0 / 16.0) ** 2)
    assert summary.length_std_dev == pytest.approx(math.sqrt(15.0 / 16.0 - (11.0 / 16.0) ** 2))
    assert summary.length_min == 0.0
    assert summary.length_max == 2.0
    assert summary.final_length == 0
    assert summary.max_length == 2
    assert summary.entries == 3
    assert summary.exits == 3
    assert summary.empty_time == pytest.approx(7.0)
    assert summary.empty_fraction == pytest.approx(7.0 / 16.0)
    assert summary.wait_count == 3
    assert summary.wait_mean == pytest.approx(11.0 / 3.0)
    assert summary.wait_variance == pytest.approx(1.0 / 3.0)
    assert summary.wait_std_dev == pytest.approx(math.sqrt(1.0 / 3.0))
    assert summary.wait_min == 3.0
    assert summary.wait_max == 4.0

    at_twelve = stats.summary(12.0)
    assert at_twelve.length_mean == pytest.approx(11.0 / 12.0)
    assert at_twelve.empty_time == pytest.approx(3.0)
    assert at_twelve.empty_fraction == pytest.approx(3.0 / 12.0)
    with pytest.raises(InvalidTimeError, match="Cannot summarize"):
        stats.summary(11.0)


def test_queue_stats_ignores_other_lists_and_reports_empty_waits() -> None:
    stats = QueueStats("EL_queue")
    stats.on_event(_list_event(ListEventKind.ENTERED, 1, 1.0, 0, 1, 1, list_name="EL_other"))
    summary = stats.summary(2.0)
    assert summary.entries == 0
    assert summary.exits == 0
    assert summary.list_kind is None
    assert summary.length_mean == 0.0
    assert summary.empty_time == 2.0
    assert summary.wait_count == 0
    assert summary.wait_mean is None
    assert summary.wait_variance is None
    assert summary.wait_min is None


def test_queue_stats_reject_malformed_event_streams() -> None:
    with pytest.raises(StatisticsError, match="non-empty list name"):
        QueueStats("")

    stats = QueueStats("EL_queue")
    with pytest.raises(StatisticsError, match="without a recorded entry"):
        stats.on_event(_list_event(ListEventKind.EXITED, 1, 1.0, 1, 0, 99))

    stats = QueueStats("EL_queue")
    stats.on_event(_list_event(ListEventKind.ENTERED, 1, 2.0, 0, 1, 1))
    with pytest.raises(StatisticsError, match="before the previous event"):
        stats.on_event(_list_event(ListEventKind.ENTERED, 2, 1.0, 0, 1, 2))
    with pytest.raises(StatisticsError, match="out-of-order event sequence"):
        stats.on_event(_list_event(ListEventKind.ENTERED, 1, 2.0, 0, 1, 2))
    with pytest.raises(StatisticsError, match="duplicate entry"):
        stats.on_event(_list_event(ListEventKind.ENTERED, 2, 3.0, 0, 1, 1))


def _build_arrival_network(observers: list[Any]) -> tuple[NetworkRuntime, ResourceNode, ExitNode]:
    produced = 0
    exits: list[tuple[float, int]] = []

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        produced += 1
        ctx.send(ctx.create("job", {"service": 5.0, "priority": produced}))
        if produced < 3:
            ctx.schedule_after(1.0)

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("clerk", capacity=1, service_time=5.0)
    exit_node = ExitNode(
        "sink",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    network = NetworkRuntime(
        nodes=[source, resource, exit_node],
        messages=[job_schema()],
        connections={"sink": []},
        observers=observers,
    )
    network.schedule_activation("source", 0.0)
    return network, resource, exit_node


def test_queue_resource_and_exit_metrics_in_analytic_network() -> None:
    queue_el = QueueStats("EL_clerk")
    queue_il = QueueStats("IL_clerk")
    resource_stats = ResourceStats("clerk")
    exit_stats = ExitStats("sink")
    network, resource, exit_node = _build_arrival_network(
        [queue_el, queue_il, resource_stats, exit_stats]
    )

    assert network.run() == 6
    assert network.now == 15.0
    horizon = 16.0

    el = queue_el.summary(horizon)
    assert el.entries == 3
    assert el.exits == 3
    assert el.length_mean == pytest.approx(0.75)
    assert el.length_variance == pytest.approx(0.5625)
    assert el.length_std_dev == pytest.approx(0.75)
    assert el.length_min == 0.0
    assert el.length_max == 2.0
    assert el.final_length == 0
    assert el.max_length == 2
    assert el.empty_time == pytest.approx(7.0)
    assert el.empty_fraction == pytest.approx(7.0 / 16.0)
    assert el.wait_count == 3
    assert el.wait_mean == pytest.approx(4.0)
    assert el.wait_variance == pytest.approx(16.0)
    assert el.wait_std_dev == pytest.approx(4.0)
    assert el.wait_min == 0.0
    assert el.wait_max == 8.0

    il = queue_il.summary(horizon)
    assert il.list_kind is ListKind.INTERNAL
    assert il.length_mean == pytest.approx(15.0 / 16.0)
    assert il.length_variance == pytest.approx(15.0 / 16.0 - (15.0 / 16.0) ** 2)
    assert il.length_min == 0.0
    assert il.length_max == 1.0
    assert il.max_length == 1
    assert il.empty_time == pytest.approx(1.0)
    assert il.wait_count == 3
    assert il.wait_mean == pytest.approx(5.0)
    assert il.wait_variance == pytest.approx(0.0)
    assert il.wait_min == il.wait_max == 5.0

    resource_summary = resource_stats.summary(horizon)
    assert resource_summary.capacity == 1.0
    assert resource_summary.admitted == 3
    assert resource_summary.departed == 3
    assert resource_summary.active == 0
    assert resource_summary.in_use_mean == pytest.approx(15.0 / 16.0)
    assert resource_summary.in_use_variance == pytest.approx(15.0 / 16.0 - (15.0 / 16.0) ** 2)
    assert resource_summary.in_use_max == 1.0
    assert resource_summary.in_use_final == 0.0
    assert resource_summary.utilisation_mean == pytest.approx(15.0 / 16.0)
    assert resource_summary.utilisation_max == 1.0
    assert resource_summary.allocated_time == pytest.approx(15.0)

    exit_summary = exit_stats.summary(horizon)
    assert exit_summary.count == 3
    assert exit_summary.sojourn_mean == pytest.approx(9.0)
    assert exit_summary.sojourn_variance == pytest.approx(16.0)
    assert exit_summary.sojourn_std_dev == pytest.approx(4.0)
    assert exit_summary.sojourn_min == 5.0
    assert exit_summary.sojourn_max == 13.0

    assert len(resource.entry_list) == 0
    assert len(resource.internal_list) == 0
    assert len(exit_node.entry_list) == 0


def test_statistics_helpers_validate_configuration() -> None:
    with pytest.raises(StatisticsError, match="non-empty node id"):
        ResourceStats("")
    with pytest.raises(StatisticsError, match="capacity"):
        ResourceStats("clerk", capacity=0.0)
    with pytest.raises(StatisticsError, match="non-empty node id"):
        ExitStats("")
    with pytest.raises(InvalidTimeError, match="non-negative"):
        ExitStats("sink", start_time=-1.0)


def test_stats_record_metrics_with_stable_names() -> None:
    queue = QueueStats("EL_queue", start_time=0.0)
    queue.on_event(_list_event(ListEventKind.ENTERED, 1, 1.0, 0, 1, 1))
    queue.on_event(_list_event(ListEventKind.EXITED, 2, 4.0, 1, 0, 1))
    builder = ResultBuilder()

    queue_summary = queue.record_metrics(builder, 5.0)
    result = builder.snapshot()

    assert queue_summary.wait_mean == 3.0
    assert result.value("queue.EL_queue.length.mean") == pytest.approx(3.0 / 5.0)
    assert result.value("queue.EL_queue.length.peak") == 1
    assert result.value("queue.EL_queue.entries") == 1
    assert result.value("queue.EL_queue.wait.count") == 1
    assert result.value("queue.EL_queue.wait.mean") == pytest.approx(3.0)
    assert result.value("queue.EL_queue.wait.min") == pytest.approx(3.0)

    resource = ResourceStats("clerk", capacity=1.0)
    exit_stats = ExitStats("sink")
    resource_builder = ResultBuilder()
    resource.record_metrics(resource_builder, 2.0)
    exit_stats.record_metrics(resource_builder, 2.0)
    combined = resource_builder.snapshot()
    assert combined.value("resource.clerk.capacity") == 1.0
    assert combined.value("resource.clerk.utilisation.mean") == 0.0
    assert combined.value("exit.sink.count") == 0
    assert combined.value("exit.sink.sojourn.mean") is None
