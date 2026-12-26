"""Deterministic future-event scheduler with batches and reaction phases."""

from __future__ import annotations

import heapq
from collections.abc import Callable
from enum import StrEnum
from typing import cast

from gliderx.kernel.clock import SimulationClock, coerce_time
from gliderx.kernel.errors import (
    InvalidPriorityError,
    InvalidTimeError,
    SchedulerError,
)
from gliderx.kernel.reaction import ReactionGuard, ReactionLoop, ReactionStepFn
from gliderx.kernel.trace import TraceCallback, TraceKind, TraceRecord

type EventAction = Callable[[], None]
type HeapEntry = tuple[float, int, int, EventHandle]


def _coerce_priority(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidPriorityError(f"Event priority must be an integer, got {value!r}.")
    return value


def _coerce_action(action: object) -> EventAction:
    if not callable(action):
        raise TypeError(f"Event action must be callable, got {type(action).__name__}.")
    return cast("EventAction", action)


class EventStatus(StrEnum):
    """Lifecycle status of a scheduled event."""

    PENDING = "pending"
    CANCELLED = "cancelled"
    EXECUTED = "executed"


class EventHandle:
    """Read-only handle for a scheduled event.

    Handles are created by :meth:`Scheduler.schedule` and can be used to cancel
    a pending event. All attributes are read-only; only the scheduler changes
    the event status.
    """

    __slots__ = (
        "_action",
        "_label",
        "_priority",
        "_scheduler",
        "_sequence",
        "_status",
        "_time",
    )

    def __init__(
        self,
        scheduler: Scheduler,
        sequence: int,
        time: float,
        priority: int,
        label: str | None,
        action: EventAction,
    ) -> None:
        self._scheduler = scheduler
        self._sequence = sequence
        self._time = time
        self._priority = priority
        self._label = label
        self._action = action
        self._status = EventStatus.PENDING

    @property
    def sequence(self) -> int:
        """Monotonic sequence number assigned when the event was scheduled."""
        return self._sequence

    @property
    def time(self) -> float:
        """Simulation time at which the event is scheduled."""
        return self._time

    @property
    def priority(self) -> int:
        """Priority of the event; lower numbers execute earlier."""
        return self._priority

    @property
    def label(self) -> str | None:
        """Optional human-readable label used in traces."""
        return self._label

    @property
    def status(self) -> EventStatus:
        """Current lifecycle status."""
        return self._status

    @property
    def pending(self) -> bool:
        """Whether the event is still waiting to be executed."""
        return self._status is EventStatus.PENDING

    @property
    def cancelled(self) -> bool:
        """Whether the event was cancelled before execution."""
        return self._status is EventStatus.CANCELLED

    @property
    def executed(self) -> bool:
        """Whether execution of the event has started."""
        return self._status is EventStatus.EXECUTED

    def cancel(self) -> bool:
        """Cancel the event if it is still pending.

        Returns:
            ``True`` if this call cancelled the event, ``False`` if it was
            already cancelled or executed. Cancellation is idempotent.
        """
        return self._scheduler.cancel(self)

    def __repr__(self) -> str:
        return (
            f"EventHandle(sequence={self._sequence}, time={self._time!r}, "
            f"priority={self._priority}, label={self._label!r}, "
            f"status={self._status.value!r})"
        )


class Scheduler:
    """Deterministic discrete-event scheduler.

    Events are ordered by ``(time, priority, sequence)``. Lower priority values
    run earlier, and equal time/priority ties are resolved by scheduling order.
    A call to :meth:`step` processes one timestamp batch, then optionally runs
    the configured reaction phase at the same simulation time.

    Zero-delay events scheduled during a batch or reaction are placed in the
    future-event list and processed in a subsequent batch at the same time, not
    appended to the batch currently executing.
    """

    __slots__ = (
        "_batch_count",
        "_busy",
        "_clock",
        "_counter",
        "_heap",
        "_pending_count",
        "_reaction",
        "_reaction_loop",
        "_trace",
    )

    def __init__(
        self,
        *,
        clock: SimulationClock | None = None,
        reaction: ReactionStepFn | None = None,
        reaction_guard: ReactionGuard | None = None,
        trace: TraceCallback | None = None,
    ) -> None:
        self._clock = clock if clock is not None else SimulationClock()
        self._heap: list[HeapEntry] = []
        self._batch_count = 0
        self._counter = 0
        self._pending_count = 0
        self._trace = trace
        self._reaction = reaction
        self._reaction_loop = ReactionLoop(reaction_guard, trace=trace)
        self._busy = False

    @property
    def clock(self) -> SimulationClock:
        """The clock advanced by this scheduler."""
        return self._clock

    @property
    def now(self) -> float:
        """Current simulation time."""
        return self._clock.now

    @property
    def pending_count(self) -> int:
        """Number of scheduled events that are still pending."""
        return self._pending_count

    @property
    def batch_count(self) -> int:
        """Number of timestamp batches processed since construction."""
        return self._batch_count

    @property
    def reaction_loop(self) -> ReactionLoop:
        """The reaction loop used after each event batch."""
        return self._reaction_loop

    def schedule(
        self,
        at: float,
        action: EventAction,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule ``action`` at absolute simulation time ``at``.

        Args:
            at: Non-negative, finite, and not earlier than the current clock.
            action: Zero-argument callable executed when the event fires.
            priority: Integer priority; lower values execute earlier at the same
                time. Defaults to zero.
            label: Optional label included in trace records.

        Returns:
            A handle that can be used to inspect or cancel the event.
        """
        time = coerce_time(at, name="at")
        safe_priority = _coerce_priority(priority)
        safe_action = _coerce_action(action)
        if time < self._clock.now:
            raise InvalidTimeError(
                f"Cannot schedule an event at {time} in the past; "
                f"the simulation clock is at {self._clock.now}."
            )
        self._counter += 1
        handle = EventHandle(self, self._counter, time, safe_priority, label, safe_action)
        heapq.heappush(self._heap, (time, safe_priority, handle.sequence, handle))
        self._pending_count += 1
        self._emit(
            TraceKind.EVENT_SCHEDULED,
            time=time,
            sequence=handle.sequence,
            priority=safe_priority,
            label=label,
        )
        return handle

    def schedule_after(
        self,
        delay: float,
        action: EventAction,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule ``action`` after a non-negative ``delay`` from the clock now."""
        offset = coerce_time(delay, name="delay")
        return self.schedule(self._clock.now + offset, action, priority=priority, label=label)

    def cancel(self, handle: EventHandle) -> bool:
        """Cancel ``handle`` if it belongs to this scheduler and is pending.

        Returns ``False`` when the event was already cancelled or executed.
        Raises :class:`SchedulerError` for a handle from another scheduler.
        """
        if handle._scheduler is not self:  # pyright: ignore[reportPrivateUsage]
            raise SchedulerError("Event handle does not belong to this scheduler.")
        if handle._status is not EventStatus.PENDING:  # pyright: ignore[reportPrivateUsage]
            return False
        handle._status = EventStatus.CANCELLED  # pyright: ignore[reportPrivateUsage]
        self._pending_count -= 1
        self._emit(
            TraceKind.EVENT_CANCELLED,
            time=handle.time,
            sequence=handle.sequence,
            priority=handle.priority,
            label=handle.label,
        )
        return True

    def peek_time(self) -> float | None:
        """Return the earliest pending event time, or ``None`` if no event waits."""
        self._discard_cancelled_top()
        return self._heap[0][0] if self._heap else None

    def step(self) -> bool:
        """Process the next timestamp batch and the following reaction phase.

        Returns:
            ``True`` if a batch was processed, ``False`` if no pending event
            exists.

        Raises:
            SchedulerError: If called re-entrantly from an event or reaction, or
                if the clock was advanced past the next pending event externally.
            InvalidTimeError, ReactionLoopError, Exception: Propagated from
                validation, the reaction phase, or event callbacks.
        """
        if self._busy:
            raise SchedulerError("Scheduler.step() cannot be called while processing an event.")
        self._busy = True
        try:
            self._discard_cancelled_top()
            if not self._heap:
                return False

            batch_time = self._heap[0][0]
            current_time = self._clock.now
            if batch_time < current_time:
                raise SchedulerError(
                    f"Simulation clock at {current_time} is ahead of the next pending "
                    f"event at {batch_time}; do not advance the clock outside the scheduler."
                )

            batch: list[EventHandle] = []
            while self._heap and self._heap[0][0] == batch_time:
                _, _, _, handle = heapq.heappop(self._heap)
                if handle.status is EventStatus.PENDING:
                    batch.append(handle)
            if not batch:
                return False

            if batch_time > current_time:
                self._clock.advance_to(batch_time)
                self._emit(
                    TraceKind.CLOCK_ADVANCED,
                    time=batch_time,
                    message=f"{current_time} -> {batch_time}",
                )

            self._batch_count += 1
            self._emit(
                TraceKind.BATCH_STARTED,
                time=batch_time,
                message=f"{len(batch)} event(s)",
            )
            for index, handle in enumerate(batch):
                if handle.status is EventStatus.CANCELLED:
                    continue
                handle._status = EventStatus.EXECUTED  # pyright: ignore[reportPrivateUsage]
                self._pending_count -= 1
                self._emit(
                    TraceKind.EVENT_STARTED,
                    time=batch_time,
                    sequence=handle.sequence,
                    priority=handle.priority,
                    label=handle.label,
                )
                try:
                    handle._action()  # pyright: ignore[reportPrivateUsage]
                except Exception as exc:
                    self._emit(
                        TraceKind.EVENT_FAILED,
                        time=batch_time,
                        sequence=handle.sequence,
                        priority=handle.priority,
                        label=handle.label,
                        message=f"{type(exc).__name__}: {exc}",
                    )
                    for pending in batch[index + 1 :]:
                        if pending.status is EventStatus.PENDING:
                            heapq.heappush(
                                self._heap,
                                (
                                    pending.time,
                                    pending.priority,
                                    pending.sequence,
                                    pending,
                                ),
                            )
                    raise
                self._emit(
                    TraceKind.EVENT_FINISHED,
                    time=batch_time,
                    sequence=handle.sequence,
                    priority=handle.priority,
                    label=handle.label,
                )
            self._emit(
                TraceKind.BATCH_FINISHED,
                time=batch_time,
                message=f"{len(batch)} event(s)",
            )

            if self._reaction is not None:
                self._reaction_loop.run(self._reaction, at_time=batch_time)
            return True
        finally:
            self._busy = False

    def run(self, until: float | None = None) -> int:
        """Process batches while events remain up to ``until`` (inclusive).

        Args:
            until: Optional inclusive end time. When ``None``, run until no
                pending events remain.

        Returns:
            The number of timestamp batches processed.

        Raises:
            InvalidTimeError: If ``until`` is invalid or before the current time.
            SchedulerError: If called while another step is executing.
        """
        if self._busy:
            raise SchedulerError("Scheduler.run() cannot be called while processing an event.")
        limit = coerce_time(until, name="until") if until is not None else None
        if limit is not None and limit < self._clock.now:
            raise InvalidTimeError(
                f"Cannot run until {limit}; the simulation clock is already at {self._clock.now}."
            )
        batches = 0
        while True:
            next_time = self.peek_time()
            if next_time is None or (limit is not None and next_time > limit):
                return batches
            if not self.step():
                return batches
            batches += 1

    def _discard_cancelled_top(self) -> None:
        while self._heap and self._heap[0][3].status is EventStatus.CANCELLED:
            heapq.heappop(self._heap)

    def _emit(
        self,
        kind: TraceKind,
        *,
        time: float,
        sequence: int | None = None,
        priority: int | None = None,
        label: str | None = None,
        message: str | None = None,
    ) -> None:
        if self._trace is None:
            return
        self._trace(
            TraceRecord(
                kind=kind,
                time=time,
                sequence=sequence,
                priority=priority,
                label=label,
                message=message,
            )
        )
