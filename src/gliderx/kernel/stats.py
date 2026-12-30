"""Online statistics, queue/resource/exit metrics, and the observer protocol.

Definitions used throughout:

- Sample moments use Welford's online algorithm. Variance is the unbiased sample
  variance (``n - 1`` denominator) and is defined as ``0`` for one observation.
- Time-weighted moments describe piecewise-constant values held on intervals.
  Variance uses the population definition over elapsed simulation time
  (``E[x^2] - E[x]^2``).
- Queue waiting times measure completed time in a message list; queue length is
  time-weighted over the simulation interval.
- Resource utilisation is time-weighted capacity in use divided by capacity.
- Exit sojourn time is processing time at an Exit node minus message creation
  time.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import InvalidTimeError, StatisticsError
from gliderx.kernel.messages import ListEvent, ListEventKind, ListKind, MessageId
from gliderx.kernel.observers import (
    ExitEvent,
    Observation,
    ResourceCapacityEvent,
    ResourceEvent,
    ResourceEventKind,
)
from gliderx.kernel.results import MetricValue
from gliderx.metrics import standard_metric_definition

if TYPE_CHECKING:
    from gliderx.kernel.results import ResultBuilder


def _observation_value(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StatisticsError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise StatisticsError(f"{label} must be a finite real number, got {value!r}.")
    return result


def _positive_capacity(value: object, *, label: str) -> float:
    result = _observation_value(value, label=label)
    if result <= 0.0:
        raise StatisticsError(f"{label} must be positive, got {value!r}.")
    return result


def _record_standard_metric(
    builder: ResultBuilder,
    name: str,
    value: MetricValue,
) -> None:
    definition = standard_metric_definition(name)
    if definition is None:
        builder.set_metric(name, value)
        return
    builder.set_metric(name, value, unit=definition.unit, description=definition.description)


@dataclass(frozen=True, slots=True)
class SampleSummary:
    """Immutable summary of sample observations."""

    count: int
    mean: float
    variance: float
    std_dev: float
    min: float
    max: float
    total: float


@dataclass(frozen=True, slots=True)
class TimeWeightedSummary:
    """Immutable summary of a piecewise-constant time-weighted process."""

    start_time: float
    end_time: float
    elapsed: float
    mean: float
    variance: float
    std_dev: float
    min: float
    max: float
    final: float


class RunningMoments:
    """Online sample statistics using Welford's algorithm."""

    __slots__ = ("_count", "_m2", "_max", "_mean", "_min", "_total")

    def __init__(self) -> None:
        self._count = 0
        self._mean = 0.0
        self._m2 = 0.0
        self._total = 0.0
        self._min = math.inf
        self._max = -math.inf

    @property
    def count(self) -> int:
        """Number of observations."""
        return self._count

    def observe(self, value: float) -> None:
        """Add one finite numeric observation."""
        observation = _observation_value(value, label="Observation")
        self._count += 1
        delta = observation - self._mean
        self._mean += delta / self._count
        self._m2 += delta * (observation - self._mean)
        self._total += observation
        if observation < self._min:
            self._min = observation
        if observation > self._max:
            self._max = observation

    def summary(self) -> SampleSummary:
        """Return sample statistics, raising when no observation exists."""
        if self._count == 0:
            raise StatisticsError("Cannot summarize sample statistics without observations.")
        variance = self._m2 / (self._count - 1) if self._count > 1 else 0.0
        variance = max(0.0, variance)
        return SampleSummary(
            count=self._count,
            mean=self._mean,
            variance=variance,
            std_dev=math.sqrt(variance),
            min=self._min,
            max=self._max,
            total=self._total,
        )

    def reset(self) -> None:
        """Discard accumulated observations and return to the empty state."""
        self._count = 0
        self._mean = 0.0
        self._m2 = 0.0
        self._total = 0.0
        self._min = math.inf
        self._max = -math.inf


class TimeWeightedStats:
    """Piecewise-constant time-weighted statistics.

    The initial value holds from ``start_time`` until the first ``observe`` call
    (or the summary time). Each observation closes the previous interval and
    makes the new value current at the observation time. Calling ``summary`` is
    pure: it includes the interval from the last observation to ``at_time``
    without changing the accumulator.
    """

    __slots__ = (
        "_area",
        "_area_sq",
        "_current",
        "_last_time",
        "_max",
        "_min",
        "_start_time",
    )

    def __init__(self, initial_value: float, start_time: float = 0.0) -> None:
        self._start_time = coerce_time(start_time, name="start_time")
        initial = _observation_value(initial_value, label="Initial value")
        self._current = initial
        self._last_time = self._start_time
        self._area = 0.0
        self._area_sq = 0.0
        self._min = initial
        self._max = initial

    @property
    def start_time(self) -> float:
        """Beginning of the observation window."""
        return self._start_time

    @property
    def last_time(self) -> float:
        """Time of the most recent value change."""
        return self._last_time

    @property
    def current_value(self) -> float:
        """Current value held since ``last_time``."""
        return self._current

    def observe(self, value: float, at_time: float) -> None:
        """Make ``value`` current at simulation time ``at_time``."""
        observation = _observation_value(value, label="Time-weighted value")
        time = coerce_time(at_time, name="at_time")
        if time < self._last_time:
            raise InvalidTimeError(
                f"Time-weighted observation at {time} precedes last observation at "
                f"{self._last_time}."
            )
        duration = time - self._last_time
        self._area += self._current * duration
        self._area_sq += self._current * self._current * duration
        self._current = observation
        self._last_time = time
        if observation < self._min:
            self._min = observation
        if observation > self._max:
            self._max = observation

    def summary(self, at_time: float) -> TimeWeightedSummary:
        """Summarize the process through ``at_time`` without mutating state."""
        end = coerce_time(at_time, name="at_time")
        if end < self._last_time:
            raise InvalidTimeError(
                f"Cannot summarize at {end}; last observation was at {self._last_time}."
            )
        elapsed = end - self._start_time
        if elapsed <= 0.0:
            raise StatisticsError("Time-weighted statistics require a positive elapsed time.")
        duration = end - self._last_time
        area = self._area + self._current * duration
        area_sq = self._area_sq + self._current * self._current * duration
        mean = area / elapsed
        variance = max(0.0, area_sq / elapsed - mean * mean)
        return TimeWeightedSummary(
            start_time=self._start_time,
            end_time=end,
            elapsed=elapsed,
            mean=mean,
            variance=variance,
            std_dev=math.sqrt(variance),
            min=self._min,
            max=self._max,
            final=self._current,
        )

    def reset(self, at_time: float) -> None:
        """Start a new observation window at ``at_time`` from the current value.

        Accumulated area, extrema, and history before ``at_time`` are discarded;
        the current piecewise-constant value remains in force from the new
        start time. This is the accumulator primitive behind ``CLRSTAT``.
        """
        time = coerce_time(at_time, name="at_time")
        if time < self._last_time:
            raise InvalidTimeError(
                f"Cannot reset time-weighted statistics at {time}; "
                f"last observation was at {self._last_time}."
            )
        self._start_time = time
        self._last_time = time
        self._area = 0.0
        self._area_sq = 0.0
        self._min = self._current
        self._max = self._current


@dataclass(frozen=True, slots=True)
class QueueSummary:
    """Immutable queue/list metrics snapshot."""

    list_name: str
    list_kind: ListKind | None
    start_time: float
    end_time: float
    length_mean: float
    length_variance: float
    length_std_dev: float
    length_min: float
    length_max: float
    final_length: int
    max_length: int
    entries: int
    exits: int
    empty_time: float
    empty_fraction: float
    wait_count: int
    wait_mean: float | None
    wait_variance: float | None
    wait_std_dev: float | None
    wait_min: float | None
    wait_max: float | None


class QueueStats:
    """Observer computing time-weighted length and completed-wait metrics for one list.

    Attach at simulation start via ``NetworkRuntime(..., observers=[...])``.
    The tracker receives list events by name and reconstructs length and waiting
    time without touching list internals.
    """

    __slots__ = (
        "_current_length",
        "_empty_time",
        "_entries",
        "_exits",
        "_kind",
        "_last_sequence",
        "_last_time",
        "_lengths",
        "_list_name",
        "_max_length",
        "_start_time",
        "_waiting_since",
        "_waits",
    )

    def __init__(self, list_name: str, *, start_time: float = 0.0) -> None:
        if not list_name:
            raise StatisticsError("QueueStats requires a non-empty list name.")
        self._list_name = list_name
        self._start_time = coerce_time(start_time, name="start_time")
        self._lengths = TimeWeightedStats(0.0, start_time=self._start_time)
        self._waits = RunningMoments()
        self._waiting_since: dict[MessageId, float] = {}
        self._last_time = self._start_time
        self._last_sequence = 0
        self._current_length = 0
        self._max_length = 0
        self._entries = 0
        self._exits = 0
        self._empty_time = 0.0
        self._kind: ListKind | None = None

    @property
    def list_name(self) -> str:
        """Name of the tracked message list."""
        return self._list_name

    def on_event(self, event: Observation) -> None:
        """Consume list events for the tracked list and ignore other events."""
        if not isinstance(event, ListEvent) or event.list_name != self._list_name:
            return
        if event.time < self._last_time:
            raise StatisticsError(
                f"QueueStats {self._list_name!r} received an event at {event.time} "
                f"before the previous event at {self._last_time}."
            )
        if event.sequence <= self._last_sequence:
            raise StatisticsError(
                f"QueueStats {self._list_name!r} received out-of-order event sequence "
                f"{event.sequence} after {self._last_sequence}."
            )
        if self._kind is None:
            self._kind = event.list_kind
        elif self._kind is not event.list_kind:
            raise StatisticsError(
                f"QueueStats {self._list_name!r} observed conflicting list kinds."
            )
        if event.kind is ListEventKind.ENTERED:
            if event.message_id in self._waiting_since:
                raise StatisticsError(
                    f"QueueStats {self._list_name!r} observed duplicate entry for "
                    f"message {event.message_id}."
                )
            entered_at: float | None = None
        else:
            entered_at = self._waiting_since.get(event.message_id)
            if entered_at is None:
                raise StatisticsError(
                    f"QueueStats {self._list_name!r} observed an exit for message "
                    f"{event.message_id} without a recorded entry."
                )
        interval = event.time - self._last_time
        if self._current_length == 0:
            self._empty_time += interval
        self._lengths.observe(float(event.length_after), event.time)
        if event.kind is ListEventKind.ENTERED:
            self._entries += 1
            self._waiting_since[event.message_id] = event.time
            if event.length_after > self._max_length:
                self._max_length = event.length_after
        else:
            self._waiting_since.pop(event.message_id)
            self._exits += 1
            if entered_at is None:  # pragma: no cover - validated above
                raise StatisticsError("Missing queue entry time.")
            self._waits.observe(event.time - entered_at)
        self._current_length = event.length_after
        self._last_time = event.time
        self._last_sequence = event.sequence

    def summary(self, at_time: float) -> QueueSummary:
        """Return a snapshot of length, wait, and occupancy metrics at ``at_time``."""
        lengths = self._lengths.summary(at_time)
        empty_time = self._empty_time
        if self._current_length == 0:
            empty_time += lengths.end_time - self._last_time
        waits = self._waits.summary() if self._waits.count > 0 else None
        return QueueSummary(
            list_name=self._list_name,
            list_kind=self._kind,
            start_time=lengths.start_time,
            end_time=lengths.end_time,
            length_mean=lengths.mean,
            length_variance=lengths.variance,
            length_std_dev=lengths.std_dev,
            length_min=lengths.min,
            length_max=lengths.max,
            final_length=self._current_length,
            max_length=self._max_length,
            entries=self._entries,
            exits=self._exits,
            empty_time=empty_time,
            empty_fraction=empty_time / lengths.elapsed,
            wait_count=self._waits.count,
            wait_mean=None if waits is None else waits.mean,
            wait_variance=None if waits is None else waits.variance,
            wait_std_dev=None if waits is None else waits.std_dev,
            wait_min=None if waits is None else waits.min,
            wait_max=None if waits is None else waits.max,
        )

    def reset(self, at_time: float) -> None:
        """Clear accumulated list statistics at ``at_time``.

        Current list contents, message entry timestamps, and event sequencing
        are preserved. Counts, completed-wait observations, empty time, and
        length integrals restart at ``at_time`` with the current length as the
        initial time-weighted value and peak. Waits of messages that entered
        before the reset and exit later are recorded in full when they exit.
        """
        time = coerce_time(at_time, name="at_time")
        if time < self._last_time:
            raise InvalidTimeError(
                f"Cannot reset QueueStats {self._list_name!r} at {time}; "
                f"last event was at {self._last_time}."
            )
        self._lengths.reset(time)
        self._waits.reset()
        self._empty_time = 0.0
        self._entries = 0
        self._exits = 0
        self._max_length = self._current_length
        self._last_time = time

    def record_metrics(
        self,
        builder: ResultBuilder,
        at_time: float,
        *,
        prefix: str | None = None,
    ) -> QueueSummary:
        """Record this snapshot under stable metric names and return the summary."""
        summary = self.summary(at_time)
        base = f"queue.{self._list_name}" if prefix is None else prefix
        _record_standard_metric(builder, f"{base}.length.mean", summary.length_mean)
        _record_standard_metric(builder, f"{base}.length.variance", summary.length_variance)
        _record_standard_metric(builder, f"{base}.length.std_dev", summary.length_std_dev)
        _record_standard_metric(builder, f"{base}.length.min", summary.length_min)
        _record_standard_metric(builder, f"{base}.length.max", summary.length_max)
        _record_standard_metric(builder, f"{base}.length.final", summary.final_length)
        _record_standard_metric(builder, f"{base}.length.peak", summary.max_length)
        _record_standard_metric(builder, f"{base}.entries", summary.entries)
        _record_standard_metric(builder, f"{base}.exits", summary.exits)
        _record_standard_metric(builder, f"{base}.empty_time", summary.empty_time)
        _record_standard_metric(builder, f"{base}.empty_fraction", summary.empty_fraction)
        _record_standard_metric(builder, f"{base}.wait.count", summary.wait_count)
        _record_standard_metric(builder, f"{base}.wait.mean", summary.wait_mean)
        _record_standard_metric(builder, f"{base}.wait.variance", summary.wait_variance)
        _record_standard_metric(builder, f"{base}.wait.std_dev", summary.wait_std_dev)
        _record_standard_metric(builder, f"{base}.wait.min", summary.wait_min)
        _record_standard_metric(builder, f"{base}.wait.max", summary.wait_max)
        return summary


@dataclass(frozen=True, slots=True)
class ResourceSummary:
    """Immutable resource utilisation snapshot."""

    node_id: str
    start_time: float
    end_time: float
    capacity: float | None
    admitted: int
    departed: int
    active: int
    in_use_mean: float
    in_use_variance: float
    in_use_std_dev: float
    in_use_min: float
    in_use_max: float
    in_use_final: float
    utilisation_mean: float | None
    utilisation_max: float | None
    allocated_time: float


class ResourceStats:
    """Observer computing time-weighted capacity usage for one Resource node."""

    __slots__ = (
        "_active",
        "_admitted",
        "_capacity",
        "_departed",
        "_in_use",
        "_last_time",
        "_node_id",
        "_start_time",
        "_utilisation",
    )

    def __init__(
        self,
        node_id: str,
        *,
        capacity: float | None = None,
        start_time: float = 0.0,
    ) -> None:
        if not node_id:
            raise StatisticsError("ResourceStats requires a non-empty node id.")
        self._node_id = node_id
        self._start_time = coerce_time(start_time, name="start_time")
        self._capacity = (
            None if capacity is None else _positive_capacity(capacity, label="Resource capacity")
        )
        self._in_use = TimeWeightedStats(0.0, start_time=self._start_time)
        self._utilisation = TimeWeightedStats(0.0, start_time=self._start_time)
        self._admitted = 0
        self._departed = 0
        self._active = 0
        self._last_time = self._start_time

    @property
    def node_id(self) -> str:
        """Identifier of the tracked resource node."""
        return self._node_id

    def on_event(self, event: Observation) -> None:
        """Consume resource and capacity events for the tracked node."""
        if not isinstance(event, (ResourceEvent, ResourceCapacityEvent)):
            return
        if event.node_id != self._node_id:
            return
        if event.time < self._last_time:
            raise StatisticsError(
                f"ResourceStats {self._node_id!r} received an event at {event.time} "
                f"before the previous event at {self._last_time}."
            )
        if isinstance(event, ResourceCapacityEvent):
            previous = _positive_capacity(event.old_capacity, label="Old capacity")
            if self._capacity is not None and self._capacity != previous:
                raise StatisticsError(
                    f"ResourceStats {self._node_id!r} observed an inconsistent capacity "
                    f"change from {self._capacity} to {previous}."
                )
            self._capacity = _positive_capacity(event.new_capacity, label="New capacity")
            self._in_use.observe(event.in_use, event.time)
            self._utilisation.observe(event.in_use / self._capacity, event.time)
            self._last_time = event.time
            return
        event_capacity = _positive_capacity(event.capacity, label="Event capacity")
        if self._capacity is None:
            self._capacity = event_capacity
        elif event_capacity != self._capacity:
            raise StatisticsError(
                f"ResourceStats {self._node_id!r} observed a capacity change from "
                f"{self._capacity} to {event_capacity}."
            )
        self._in_use.observe(event.in_use, event.time)
        self._utilisation.observe(event.in_use / event_capacity, event.time)
        if event.kind is ResourceEventKind.ADMITTED:
            self._admitted += 1
            self._active += 1
        else:
            if self._active <= 0:
                raise StatisticsError(
                    f"ResourceStats {self._node_id!r} observed more departures than admissions."
                )
            self._departed += 1
            self._active -= 1
        self._last_time = event.time

    def reset(self, at_time: float) -> None:
        """Clear accumulated resource statistics at ``at_time``.

        Capacity, current in-use value, utilisation ratio, and the actual number
        of active allocations are preserved as simulation state. Admission and
        departure counters, time-weighted integrals, extrema, and allocated time
        restart from ``at_time``.
        """
        time = coerce_time(at_time, name="at_time")
        if time < self._last_time:
            raise InvalidTimeError(
                f"Cannot reset ResourceStats {self._node_id!r} at {time}; "
                f"last event was at {self._last_time}."
            )
        self._in_use.reset(time)
        self._utilisation.reset(time)
        self._admitted = 0
        self._departed = 0
        self._last_time = time

    def summary(self, at_time: float) -> ResourceSummary:
        """Return time-weighted in-use and utilisation metrics at ``at_time``."""
        usage = self._in_use.summary(at_time)
        utilisation = self._utilisation.summary(at_time)
        capacity = self._capacity
        return ResourceSummary(
            node_id=self._node_id,
            start_time=usage.start_time,
            end_time=usage.end_time,
            capacity=capacity,
            admitted=self._admitted,
            departed=self._departed,
            active=self._active,
            in_use_mean=usage.mean,
            in_use_variance=usage.variance,
            in_use_std_dev=usage.std_dev,
            in_use_min=usage.min,
            in_use_max=usage.max,
            in_use_final=usage.final,
            utilisation_mean=None if capacity is None else utilisation.mean,
            utilisation_max=None if capacity is None else utilisation.max,
            allocated_time=usage.mean * usage.elapsed,
        )

    def record_metrics(
        self,
        builder: ResultBuilder,
        at_time: float,
        *,
        prefix: str | None = None,
    ) -> ResourceSummary:
        """Record this snapshot under stable metric names and return the summary."""
        summary = self.summary(at_time)
        base = f"resource.{self._node_id}" if prefix is None else prefix
        _record_standard_metric(builder, f"{base}.capacity", summary.capacity)
        _record_standard_metric(builder, f"{base}.admitted", summary.admitted)
        _record_standard_metric(builder, f"{base}.departed", summary.departed)
        _record_standard_metric(builder, f"{base}.active", summary.active)
        _record_standard_metric(builder, f"{base}.in_use.mean", summary.in_use_mean)
        _record_standard_metric(builder, f"{base}.in_use.variance", summary.in_use_variance)
        _record_standard_metric(builder, f"{base}.in_use.std_dev", summary.in_use_std_dev)
        _record_standard_metric(builder, f"{base}.in_use.min", summary.in_use_min)
        _record_standard_metric(builder, f"{base}.in_use.max", summary.in_use_max)
        _record_standard_metric(builder, f"{base}.in_use.final", summary.in_use_final)
        _record_standard_metric(builder, f"{base}.utilisation.mean", summary.utilisation_mean)
        _record_standard_metric(builder, f"{base}.utilisation.max", summary.utilisation_max)
        _record_standard_metric(builder, f"{base}.allocated_time", summary.allocated_time)
        return summary


@dataclass(frozen=True, slots=True)
class ExitSummary:
    """Immutable exit sojourn-time snapshot."""

    node_id: str
    start_time: float
    end_time: float
    count: int
    sojourn_mean: float | None
    sojourn_variance: float | None
    sojourn_std_dev: float | None
    sojourn_min: float | None
    sojourn_max: float | None


class ExitStats:
    """Observer computing sample sojourn-time metrics for one Exit node."""

    __slots__ = ("_last_time", "_node_id", "_sojourn", "_start_time")

    def __init__(self, node_id: str, *, start_time: float = 0.0) -> None:
        if not node_id:
            raise StatisticsError("ExitStats requires a non-empty node id.")
        self._node_id = node_id
        self._start_time = coerce_time(start_time, name="start_time")
        self._last_time = self._start_time
        self._sojourn = RunningMoments()

    @property
    def node_id(self) -> str:
        """Identifier of the tracked Exit node."""
        return self._node_id

    def on_event(self, event: Observation) -> None:
        """Consume exit events for the tracked node."""
        if not isinstance(event, ExitEvent) or event.node_id != self._node_id:
            return
        if event.time < self._last_time:
            raise StatisticsError(
                f"ExitStats {self._node_id!r} received an event at {event.time} "
                f"before the previous event at {self._last_time}."
            )
        self._sojourn.observe(event.sojourn_time)
        self._last_time = event.time

    def reset(self, at_time: float) -> None:
        """Clear accumulated exit sojourn statistics at ``at_time``."""
        time = coerce_time(at_time, name="at_time")
        if time < self._last_time:
            raise InvalidTimeError(
                f"Cannot reset ExitStats {self._node_id!r} at {time}; "
                f"last exit was at {self._last_time}."
            )
        self._sojourn.reset()
        self._start_time = time
        self._last_time = time

    def summary(self, at_time: float) -> ExitSummary:
        """Return sample sojourn-time metrics at ``at_time``."""
        end = coerce_time(at_time, name="at_time")
        if end < self._last_time:
            raise InvalidTimeError(
                f"Cannot summarize exit stats at {end}; last exit was at {self._last_time}."
            )
        sample = self._sojourn.summary() if self._sojourn.count > 0 else None
        return ExitSummary(
            node_id=self._node_id,
            start_time=self._start_time,
            end_time=end,
            count=self._sojourn.count,
            sojourn_mean=None if sample is None else sample.mean,
            sojourn_variance=None if sample is None else sample.variance,
            sojourn_std_dev=None if sample is None else sample.std_dev,
            sojourn_min=None if sample is None else sample.min,
            sojourn_max=None if sample is None else sample.max,
        )

    def record_metrics(
        self,
        builder: ResultBuilder,
        at_time: float,
        *,
        prefix: str | None = None,
    ) -> ExitSummary:
        """Record this snapshot under stable metric names and return the summary."""
        summary = self.summary(at_time)
        base = f"exit.{self._node_id}" if prefix is None else prefix
        _record_standard_metric(builder, f"{base}.count", summary.count)
        _record_standard_metric(builder, f"{base}.sojourn.mean", summary.sojourn_mean)
        _record_standard_metric(builder, f"{base}.sojourn.variance", summary.sojourn_variance)
        _record_standard_metric(builder, f"{base}.sojourn.std_dev", summary.sojourn_std_dev)
        _record_standard_metric(builder, f"{base}.sojourn.min", summary.sojourn_min)
        _record_standard_metric(builder, f"{base}.sojourn.max", summary.sojourn_max)
        return summary
