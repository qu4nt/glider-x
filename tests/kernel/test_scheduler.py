"""Tests for deterministic event scheduling, batching, cancellation, and traces."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    EventStatus,
    InvalidPriorityError,
    InvalidTimeError,
    ReactionCycleError,
    ReactionGuard,
    ReactionResult,
    Scheduler,
    SchedulerError,
    SimulationClock,
    TraceKind,
    TraceRecord,
)


def test_events_execute_in_time_priority_sequence_order() -> None:
    scheduler = Scheduler()
    seen: list[str] = []
    late = scheduler.schedule(2.0, lambda: seen.append("time 2"), priority=0, label="late")
    lower_priority = scheduler.schedule(1.0, lambda: seen.append("time 1 priority 1"), priority=1)
    first = scheduler.schedule(1.0, lambda: seen.append("time 1 priority 0 first"), priority=0)
    second = scheduler.schedule(1.0, lambda: seen.append("time 1 priority 0 second"), priority=0)

    assert scheduler.peek_time() == 1.0
    assert scheduler.pending_count == 4
    assert [first.sequence, second.sequence, lower_priority.sequence, late.sequence] == [
        3,
        4,
        2,
        1,
    ]

    assert scheduler.step() is True
    assert seen == [
        "time 1 priority 0 first",
        "time 1 priority 0 second",
        "time 1 priority 1",
    ]
    assert scheduler.now == 1.0
    assert scheduler.pending_count == 1
    assert first.status is EventStatus.EXECUTED
    assert second.executed
    assert lower_priority.executed
    assert late.pending
    assert not late.cancelled
    assert not late.executed

    assert scheduler.step() is True
    assert seen[-1] == "time 2"
    assert scheduler.now == 2.0
    assert scheduler.pending_count == 0
    assert late.executed
    assert scheduler.step() is False
    assert scheduler.now == 2.0


def test_negative_priority_executes_before_lower_numbers() -> None:
    scheduler = Scheduler()
    seen: list[str] = []
    scheduler.schedule(1.0, lambda: seen.append("zero"), priority=0)
    scheduler.schedule(1.0, lambda: seen.append("urgent"), priority=-5)
    scheduler.schedule(1.0, lambda: seen.append("low"), priority=2)

    scheduler.run()

    assert seen == ["urgent", "zero", "low"]


def test_cancel_is_idempotent_and_prevents_execution() -> None:
    scheduler = Scheduler()
    calls: list[str] = []
    handle = scheduler.schedule(1.0, lambda: calls.append("should not run"))

    assert handle.pending
    assert handle.cancel() is True
    assert handle.cancelled
    assert not handle.pending
    assert handle.cancel() is False
    assert handle.status is EventStatus.CANCELLED
    assert scheduler.pending_count == 0
    assert scheduler.peek_time() is None
    assert scheduler.step() is False
    assert scheduler.now == 0.0
    assert calls == []


def test_cancelling_an_executed_event_has_no_effect() -> None:
    scheduler = Scheduler()
    handle = scheduler.schedule(1.0, lambda: None)
    scheduler.run()

    assert handle.executed
    assert handle.cancel() is False
    assert handle.executed


def test_peek_time_skips_cancelled_events() -> None:
    scheduler = Scheduler()
    seen: list[str] = []
    scheduler.schedule(1.0, lambda: seen.append("one"))
    cancelled = scheduler.schedule(2.0, lambda: seen.append("two"))
    scheduler.schedule(3.0, lambda: seen.append("three"))
    cancelled.cancel()

    assert scheduler.peek_time() == 1.0
    assert scheduler.step() is True
    assert scheduler.peek_time() == 3.0
    assert scheduler.pending_count == 1
    assert scheduler.step() is True
    assert seen == ["one", "three"]


def test_cancelling_a_later_event_in_the_same_batch_skips_it() -> None:
    scheduler = Scheduler()
    seen: list[str] = []
    later: list[Any] = []

    def first() -> None:
        seen.append("first")
        later[0].cancel()

    scheduler.schedule(1.0, first, priority=0)
    later.append(scheduler.schedule(1.0, lambda: seen.append("cancelled"), priority=1))
    scheduler.schedule(1.0, lambda: seen.append("last"), priority=2)

    assert scheduler.step() is True
    assert seen == ["first", "last"]
    assert later[0].cancelled
    assert scheduler.pending_count == 0


def test_event_cannot_cancel_itself_while_executing() -> None:
    scheduler = Scheduler()
    results: list[bool] = []

    def action() -> None:
        results.append(handle.cancel())

    handle: Any = scheduler.schedule(1.0, action)
    scheduler.run()

    assert results == [False]
    assert handle.executed


def test_zero_delay_events_scheduled_during_a_batch_run_in_a_later_batch() -> None:
    scheduler = Scheduler()
    seen: list[tuple[str, float]] = []

    def first() -> None:
        seen.append(("first", scheduler.now))
        scheduler.schedule_after(0.0, lambda: seen.append(("zero", scheduler.now)))

    scheduler.schedule(0.0, first)
    scheduler.schedule(0.0, lambda: seen.append(("second-original", scheduler.now)))

    assert scheduler.step() is True
    assert seen == [("first", 0.0), ("second-original", 0.0)]
    assert scheduler.now == 0.0
    assert scheduler.pending_count == 1
    assert scheduler.peek_time() == 0.0

    assert scheduler.step() is True
    assert seen == [("first", 0.0), ("second-original", 0.0), ("zero", 0.0)]
    assert scheduler.now == 0.0
    assert scheduler.pending_count == 0


def test_schedule_after_uses_the_current_clock() -> None:
    scheduler = Scheduler(clock=SimulationClock(10.0))
    seen: list[float] = []

    def later() -> None:
        seen.append(scheduler.now)
        scheduler.schedule_after(2.5, lambda: seen.append(scheduler.now))

    scheduler.schedule_after(1.5, later)
    scheduler.run()

    assert seen == [11.5, 14.0]
    assert scheduler.now == 14.0


def test_until_inclusive_run_stops_before_later_events() -> None:
    scheduler = Scheduler()
    seen: list[int] = []
    for index, time in enumerate([1.0, 2.0, 2.0, 3.0], start=1):
        scheduler.schedule(time, lambda index=index: seen.append(index))

    assert scheduler.run(until=2.0) == 2
    assert seen == [1, 2, 3]
    assert scheduler.now == 2.0
    assert scheduler.pending_count == 1
    assert scheduler.run(until=2.0) == 0
    with pytest.raises(InvalidTimeError, match="already at"):
        scheduler.run(until=1.0)
    assert scheduler.run(until=3.0) == 1
    assert seen == [1, 2, 3, 4]


def test_scheduler_is_reentrant_safe() -> None:
    scheduler = Scheduler()

    def misuse() -> None:
        scheduler.step()

    scheduler.schedule(1.0, misuse)
    with pytest.raises(SchedulerError, match="cannot be called"):
        scheduler.step()

    scheduler.schedule(2.0, lambda: None)
    assert scheduler.step() is True
    assert scheduler.now == 2.0


def test_scheduler_run_rejects_until_before_now() -> None:
    scheduler = Scheduler()
    scheduler.schedule(5.0, lambda: None)
    scheduler.step()
    with pytest.raises(InvalidTimeError):
        scheduler.run(until=4.0)
    with pytest.raises(InvalidTimeError):
        scheduler.run(until=-1.0)


def test_clock_moved_ahead_of_next_event_is_reported() -> None:
    scheduler = Scheduler()
    scheduler.schedule(1.0, lambda: None)
    scheduler.clock.advance_to(5.0)

    with pytest.raises(SchedulerError, match="ahead of the next pending event"):
        scheduler.step()
    assert scheduler.pending_count == 1


def test_event_failure_restores_remaining_batch_events_without_reaction() -> None:
    events: list[str] = []

    def reaction() -> ReactionResult:
        events.append("reaction")
        return ReactionResult(False)

    def fail() -> None:
        events.append("fail")
        raise RuntimeError("boom")

    scheduler = Scheduler(reaction=reaction)
    first = scheduler.schedule(1.0, lambda: events.append("first"), priority=0)
    failing = scheduler.schedule(1.0, fail, priority=1)
    remaining = scheduler.schedule(1.0, lambda: events.append("remaining"), priority=2)

    with pytest.raises(RuntimeError, match="boom"):
        scheduler.step()

    assert events == ["first", "fail"]
    assert first.executed
    assert failing.executed
    assert remaining.pending
    assert scheduler.now == 1.0
    assert scheduler.pending_count == 1
    assert scheduler.peek_time() == 1.0

    assert scheduler.step() is True
    assert events == ["first", "fail", "remaining", "reaction"]
    assert remaining.executed
    assert scheduler.pending_count == 0
    assert scheduler.now == 1.0


def test_reaction_runs_without_advancing_clock_and_zero_delay_events_wait() -> None:
    reaction_times: list[float] = []
    reaction_iterations = 0
    extra: list[float] = []

    def reaction() -> ReactionResult:
        nonlocal reaction_iterations
        reaction_times.append(scheduler.now)
        reaction_iterations += 1
        if reaction_iterations == 1:
            scheduler.schedule_after(0.0, lambda: extra.append(scheduler.now))
            return ReactionResult(True, state="changed")
        return ReactionResult(False)

    scheduler = Scheduler(reaction=reaction)
    first = scheduler.schedule(5.0, lambda: None)

    assert scheduler.step() is True
    assert first.executed
    assert scheduler.now == 5.0
    assert reaction_times == [5.0, 5.0]
    assert extra == []
    assert scheduler.pending_count == 1
    assert scheduler.peek_time() == 5.0

    assert scheduler.step() is True
    assert scheduler.now == 5.0
    assert extra == [5.0]
    assert scheduler.pending_count == 0


def test_reaction_cycle_propagates_and_leaves_clock_frozen() -> None:
    reactions = 0
    should_cycle = True

    def reaction() -> ReactionResult:
        nonlocal reactions
        if not should_cycle:
            return ReactionResult(False)
        reactions += 1
        return ReactionResult(True, state=reactions % 2)

    scheduler = Scheduler(
        reaction=reaction,
        reaction_guard=ReactionGuard(max_iterations=10),
    )
    scheduler.schedule(3.0, lambda: None)

    with pytest.raises(ReactionCycleError) as excinfo:
        scheduler.step()

    assert excinfo.value.at_time == 3.0
    assert scheduler.now == 3.0
    assert scheduler.pending_count == 0

    should_cycle = False
    scheduler.schedule(3.0, lambda: None)
    assert scheduler.step() is True


def test_trace_records_document_scheduling_cancellation_and_batches() -> None:
    trace: list[TraceRecord] = []

    def reaction() -> ReactionResult:
        return ReactionResult(False)

    scheduler = Scheduler(reaction=reaction, trace=trace.append)
    cancelled = scheduler.schedule(0.0, lambda: None, priority=1, label="cancelled")
    cancelled.cancel()
    kept = scheduler.schedule(1.0, lambda: None, priority=-2, label="kept")

    assert scheduler.run() == 1

    kinds = [record.kind for record in trace]
    assert kinds == [
        TraceKind.EVENT_SCHEDULED,
        TraceKind.EVENT_CANCELLED,
        TraceKind.EVENT_SCHEDULED,
        TraceKind.CLOCK_ADVANCED,
        TraceKind.BATCH_STARTED,
        TraceKind.EVENT_STARTED,
        TraceKind.EVENT_FINISHED,
        TraceKind.BATCH_FINISHED,
        TraceKind.REACTION_STARTED,
        TraceKind.REACTION_STEP,
        TraceKind.REACTION_FINISHED,
    ]
    assert trace[0].label == "cancelled"
    assert trace[0].priority == 1
    assert trace[0].sequence == 1
    assert trace[1].label == "cancelled"
    assert trace[2].label == "kept"
    assert trace[3].time == 1.0
    assert trace[3].message == "0.0 -> 1.0"
    assert trace[5].sequence == kept.sequence
    assert trace[5].priority == -2
    assert trace[5].label == "kept"
    assert trace[6].label == "kept"
    assert trace[9].changed is False


def test_trace_records_event_failure() -> None:
    trace: list[TraceRecord] = []

    def fail() -> None:
        raise ValueError("bad event")

    scheduler = Scheduler(trace=trace.append)
    scheduler.schedule(2.0, fail, label="bad")

    with pytest.raises(ValueError, match="bad event"):
        scheduler.step()

    failed = [record for record in trace if record.kind is TraceKind.EVENT_FAILED]
    assert len(failed) == 1
    assert failed[0].label == "bad"
    assert failed[0].time == 2.0
    assert failed[0].message == "ValueError: bad event"


def test_schedule_validation_errors() -> None:
    scheduler = Scheduler()

    def action() -> None:
        return None

    for bad_time in (-1.0, float("inf"), float("nan"), True):
        with pytest.raises(InvalidTimeError):
            scheduler.schedule(cast("Any", bad_time), action)
    for bad_priority in (True, 1.5, "1"):
        with pytest.raises(InvalidPriorityError):
            scheduler.schedule(0.0, action, priority=cast("Any", bad_priority))
    with pytest.raises(TypeError, match="callable"):
        scheduler.schedule(0.0, cast("Any", "not callable"))
    with pytest.raises(InvalidTimeError):
        scheduler.schedule_after(cast("Any", -0.5), action)
    with pytest.raises(InvalidTimeError):
        scheduler.schedule_after(cast("Any", float("inf")), action)

    fired = scheduler.schedule(1.0, action)
    scheduler.run()
    assert fired.executed
    with pytest.raises(InvalidTimeError, match="in the past"):
        scheduler.schedule(0.5, action)


def test_foreign_handle_cannot_be_cancelled() -> None:
    first = Scheduler()
    second = Scheduler()
    handle = first.schedule(1.0, lambda: None)

    with pytest.raises(SchedulerError, match="does not belong"):
        second.cancel(handle)
    assert handle.pending


def test_event_handle_is_read_only() -> None:
    scheduler = Scheduler()
    handle = scheduler.schedule(1.0, lambda: None, label="guard")
    with pytest.raises(AttributeError):
        handle.time = 5.0  # type: ignore[misc]
    with pytest.raises(AttributeError):
        handle.priority = 5  # type: ignore[misc]
    assert "EventHandle" in repr(handle)
    assert "status='pending'" in repr(handle)


def test_batch_count_tracks_processed_timestamp_batches() -> None:
    scheduler = Scheduler()
    assert scheduler.batch_count == 0
    scheduler.schedule(1.0, lambda: None)
    scheduler.schedule(1.0, lambda: None, priority=1)
    scheduler.schedule(2.0, lambda: None)

    assert scheduler.step() is True
    assert scheduler.batch_count == 1
    assert scheduler.step() is True
    assert scheduler.batch_count == 2
    assert scheduler.step() is False
    assert scheduler.batch_count == 2
