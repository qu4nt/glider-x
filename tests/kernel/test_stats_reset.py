"""Hand-computed tests for statistics reset semantics (legacy CLRSTAT)."""

from __future__ import annotations

import math

import pytest

from gliderx.kernel import (
    ExitEvent,
    ExitStats,
    InvalidTimeError,
    ListEvent,
    ListEventKind,
    ListKind,
    QueueStats,
    ResourceEvent,
    ResourceEventKind,
    ResourceStats,
    RunningMoments,
    StatisticsError,
    TimeWeightedStats,
)


def _list_event(
    kind: ListEventKind,
    sequence: int,
    time: float,
    before: int,
    after: int,
    message_id: int,
) -> ListEvent:
    return ListEvent(
        kind=kind,
        list_name="EL_queue",
        list_kind=ListKind.ENTRY,
        message_id=message_id,
        time=time,
        sequence=sequence,
        length_before=before,
        length_after=after,
    )


def _resource_event(
    kind: ResourceEventKind,
    time: float,
    message_id: int,
    *,
    in_use: float,
    available: float,
    admitted_at: float,
) -> ResourceEvent:
    return ResourceEvent(
        kind=kind,
        node_id="clerk",
        time=time,
        message_id=message_id,
        amount=1.0,
        capacity=2.0,
        in_use=in_use,
        available=available,
        admitted_at=admitted_at,
        departure_at=time,
    )


def _exit_event(time: float, message_id: int, sojourn_time: float) -> ExitEvent:
    return ExitEvent(
        node_id="sink",
        time=time,
        message_id=message_id,
        message_type="job",
        root_id=message_id,
        created_at=time - sojourn_time,
        sojourn_time=sojourn_time,
    )


def test_running_moments_and_time_weighted_reset_hand_calculations() -> None:
    moments = RunningMoments()
    moments.observe(2.0)
    moments.observe(4.0)
    assert moments.summary().mean == 3.0
    moments.reset()
    assert moments.count == 0
    with pytest.raises(StatisticsError, match="without observations"):
        moments.summary()
    moments.observe(7.0)
    assert moments.summary().mean == 7.0
    assert moments.summary().variance == 0.0

    stats = TimeWeightedStats(2.0, start_time=0.0)
    stats.observe(5.0, at_time=4.0)
    stats.reset(at_time=6.0)
    assert stats.start_time == 6.0
    assert stats.last_time == 6.0
    assert stats.current_value == 5.0
    assert stats.summary(8.0).mean == 5.0
    assert stats.summary(8.0).min == 5.0
    assert stats.summary(8.0).max == 5.0

    stats.observe(7.0, at_time=8.0)
    summary = stats.summary(10.0)
    # New window starts at 6 with value 5 until t=8, then 7 until t=10:
    # area = 5*2 + 7*2 = 24; area_sq = 25*2 + 49*2 = 148.
    assert summary.start_time == 6.0
    assert summary.elapsed == 4.0
    assert summary.mean == pytest.approx(6.0)
    assert summary.variance == pytest.approx(148.0 / 4.0 - 36.0)
    assert summary.std_dev == pytest.approx(1.0)
    assert summary.min == 5.0
    assert summary.max == 7.0
    assert summary.final == 7.0
    with pytest.raises(InvalidTimeError, match="Cannot reset"):
        stats.reset(7.5)


def test_queue_stats_reset_preserves_current_contents_and_wait_timestamps() -> None:
    stats = QueueStats("EL_queue")
    events = [
        _list_event(ListEventKind.ENTERED, 1, 1.0, 0, 1, 1),
        _list_event(ListEventKind.ENTERED, 2, 3.0, 1, 2, 2),
        _list_event(ListEventKind.EXITED, 3, 5.0, 2, 1, 1),
    ]
    for event in events:
        stats.on_event(event)

    before = stats.summary(6.0)
    assert before.entries == 2
    assert before.exits == 1
    assert before.max_length == 2
    assert before.length_mean == pytest.approx(7.0 / 6.0)
    assert before.empty_time == pytest.approx(1.0)
    assert before.wait_mean == 4.0

    stats.reset(at_time=6.0)
    reset_summary = stats.summary(6.5)
    assert reset_summary.start_time == 6.0
    assert reset_summary.entries == 0
    assert reset_summary.exits == 0
    assert reset_summary.wait_count == 0
    assert reset_summary.wait_mean is None
    assert reset_summary.max_length == 1
    assert reset_summary.final_length == 1
    assert reset_summary.empty_time == 0.0
    assert reset_summary.length_mean == 1.0

    stats.on_event(_list_event(ListEventKind.EXITED, 4, 9.0, 1, 0, 2))
    summary = stats.summary(11.0)
    # Window [6, 11]: length 1 on [6, 9], 0 on [9, 11].
    assert summary.start_time == 6.0
    assert summary.end_time == 11.0
    assert summary.length_mean == pytest.approx(3.0 / 5.0)
    assert summary.length_variance == pytest.approx(3.0 / 5.0 - (3.0 / 5.0) ** 2)
    assert summary.length_std_dev == pytest.approx(math.sqrt(0.24))
    assert summary.length_min == 0.0
    assert summary.length_max == 1.0
    assert summary.final_length == 0
    assert summary.max_length == 1
    assert summary.entries == 0
    assert summary.exits == 1
    assert summary.empty_time == pytest.approx(2.0)
    assert summary.empty_fraction == pytest.approx(2.0 / 5.0)
    assert summary.wait_count == 1
    assert summary.wait_mean == 6.0  # full wait from original entry at t=3
    assert summary.wait_std_dev == 0.0
    assert summary.wait_min == summary.wait_max == 6.0

    other = QueueStats("EL_queue")
    with pytest.raises(InvalidTimeError, match="non-negative"):
        other.reset(-1.0)
    fresh = QueueStats("EL_queue")
    fresh.on_event(_list_event(ListEventKind.ENTERED, 1, 2.0, 0, 1, 1))
    with pytest.raises(InvalidTimeError, match="Cannot reset QueueStats"):
        fresh.reset(1.5)


def test_resource_stats_reset_preserves_active_capacity_and_current_gauge() -> None:
    stats = ResourceStats("clerk", capacity=2.0)
    events = [
        _resource_event(
            ResourceEventKind.ADMITTED,
            0.0,
            1,
            in_use=1.0,
            available=1.0,
            admitted_at=0.0,
        ),
        _resource_event(
            ResourceEventKind.ADMITTED,
            1.0,
            2,
            in_use=2.0,
            available=0.0,
            admitted_at=1.0,
        ),
    ]
    for event in events:
        stats.on_event(event)

    stats.reset(at_time=2.0)
    stats.on_event(
        _resource_event(
            ResourceEventKind.DEPARTED,
            3.0,
            1,
            in_use=1.0,
            available=1.0,
            admitted_at=0.0,
        )
    )
    stats.on_event(
        _resource_event(
            ResourceEventKind.ADMITTED,
            4.0,
            3,
            in_use=2.0,
            available=0.0,
            admitted_at=4.0,
        )
    )
    summary = stats.summary(5.0)
    # Window [2, 5]: in_use 2 on [2, 3], 1 on [3, 4], 2 on [4, 5].
    # area = 5, area_sq = 9; mean = 5/3, E[x^2] = 3, variance = 2/9.
    assert summary.start_time == 2.0
    assert summary.end_time == 5.0
    assert summary.capacity == 2.0
    assert summary.in_use_mean == pytest.approx(5.0 / 3.0)
    assert summary.in_use_variance == pytest.approx(2.0 / 9.0)
    assert summary.in_use_std_dev == pytest.approx(math.sqrt(2.0 / 9.0))
    assert summary.in_use_min == 1.0
    assert summary.in_use_max == 2.0
    assert summary.in_use_final == 2.0
    assert summary.utilisation_mean == pytest.approx(5.0 / 6.0)
    assert summary.utilisation_max == 1.0
    assert summary.allocated_time == pytest.approx(5.0)
    assert summary.admitted == 1
    assert summary.departed == 1
    assert summary.active == 2

    with pytest.raises(InvalidTimeError, match="Cannot reset ResourceStats"):
        stats.reset(3.5)

    empty = ResourceStats("clerk", capacity=2.0)
    with pytest.raises(StatisticsError, match="more departures than admissions"):
        empty.on_event(
            _resource_event(
                ResourceEventKind.DEPARTED,
                0.0,
                1,
                in_use=0.0,
                available=1.0,
                admitted_at=0.0,
            )
        )


def test_exit_stats_reset_starts_new_sample_window() -> None:
    stats = ExitStats("sink")
    stats.on_event(_exit_event(time=1.0, message_id=1, sojourn_time=2.0))
    stats.on_event(_exit_event(time=3.0, message_id=2, sojourn_time=4.0))
    before = stats.summary(4.0)
    assert before.count == 2
    assert before.sojourn_mean == 3.0
    assert before.sojourn_variance == 2.0

    stats.reset(at_time=4.0)
    after_reset = stats.summary(5.0)
    assert after_reset.start_time == 4.0
    assert after_reset.count == 0
    assert after_reset.sojourn_mean is None
    stats.on_event(_exit_event(time=6.0, message_id=3, sojourn_time=7.0))
    summary = stats.summary(8.0)
    assert summary.start_time == 4.0
    assert summary.end_time == 8.0
    assert summary.count == 1
    assert summary.sojourn_mean == 7.0
    assert summary.sojourn_variance == 0.0
    assert summary.sojourn_min == summary.sojourn_max == 7.0

    with pytest.raises(InvalidTimeError, match="Cannot reset ExitStats"):
        stats.reset(5.0)
