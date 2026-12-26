"""Property-based tests for scheduler ordering, cancellation, and zero-delay batches."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from gliderx.kernel import EventAction, Scheduler

EVENT_LISTS = st.lists(
    st.tuples(st.integers(min_value=0, max_value=25), st.integers(min_value=-4, max_value=4)),
    max_size=40,
)
CANCELLABLE_EVENTS = st.lists(
    st.tuples(
        st.integers(min_value=0, max_value=20),
        st.integers(min_value=-2, max_value=2),
        st.booleans(),
    ),
    max_size=35,
)


@settings(max_examples=75, deadline=None)
@given(EVENT_LISTS)
def test_events_execute_in_time_priority_sequence_order(
    events: list[tuple[int, int]],
) -> None:
    scheduler = Scheduler()
    executed: list[int] = []
    handles = []

    for index, (time, priority) in enumerate(events):
        handles.append(
            scheduler.schedule(
                float(time),
                lambda index=index: executed.append(index),
                priority=priority,
            )
        )

    expected = sorted(
        range(len(events)),
        key=lambda index: (
            float(events[index][0]),
            events[index][1],
            handles[index].sequence,
        ),
    )

    batches = scheduler.run()

    assert executed == expected
    assert scheduler.pending_count == 0
    assert scheduler.peek_time() is None
    assert batches == len({float(time) for time, _ in events})


@settings(max_examples=75, deadline=None)
@given(CANCELLABLE_EVENTS)
def test_cancellation_removes_exactly_the_marked_events(
    events: list[tuple[int, int, bool]],
) -> None:
    scheduler = Scheduler()
    executed: list[int] = []
    handles = []

    for index, (time, priority, _cancel) in enumerate(events):
        handles.append(
            scheduler.schedule(
                float(time),
                lambda index=index: executed.append(index),
                priority=priority,
            )
        )

    for handle, (_time, _priority, cancel) in zip(handles, events, strict=True):
        if cancel:
            assert handle.cancel() is True
            assert handle.cancel() is False

    expected = [index for index, (_time, _priority, cancel) in enumerate(events) if not cancel]
    expected.sort(
        key=lambda index: (
            float(events[index][0]),
            events[index][1],
            handles[index].sequence,
        )
    )

    scheduler.run()

    assert executed == expected
    assert scheduler.pending_count == 0
    assert scheduler.peek_time() is None
    assert all(
        handle.cancelled is cancel
        for handle, (_time, _priority, cancel) in zip(handles, events, strict=True)
    )


@settings(max_examples=40, deadline=None)
@given(st.integers(min_value=1, max_value=25), st.integers(min_value=0, max_value=10))
def test_zero_delay_chain_stays_at_one_simulation_time(length: int, start: int) -> None:
    scheduler = Scheduler()
    executed: list[int] = []

    def make_action(index: int) -> EventAction:
        def action() -> None:
            executed.append(index)
            if index + 1 < length:
                scheduler.schedule_after(0.0, make_action(index + 1))

        return action

    scheduler.schedule(float(start), make_action(0))
    batches = scheduler.run()

    assert executed == list(range(length))
    assert batches == length
    assert scheduler.now == float(start)
    assert scheduler.pending_count == 0
