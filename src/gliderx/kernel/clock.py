"""Simulation clock."""

from __future__ import annotations

import math

from gliderx.kernel.errors import InvalidTimeError


def coerce_time(value: object, *, name: str = "time") -> float:
    """Validate and normalise a non-negative finite simulation time.

    Args:
        value: Candidate numeric value. Booleans are rejected.
        name: Label used in error messages.

    Returns:
        A finite non-negative ``float``. Negative zero is normalised to ``0.0``.

    Raises:
        InvalidTimeError: If the value is not a finite non-negative number.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidTimeError(f"{name} must be a finite non-negative number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise InvalidTimeError(f"{name} must be a finite non-negative number, got {value!r}.")
    return 0.0 if result == 0 else result


class SimulationClock:
    """A monotonic simulation clock.

    The clock starts at ``start_time`` (zero by default) and can only move
    forward. The scheduler is the component that advances it during a run;
    callers normally read :attr:`now` rather than calling :meth:`advance_to`.
    """

    __slots__ = ("_now",)

    def __init__(self, start_time: float = 0.0) -> None:
        self._now = coerce_time(start_time, name="start_time")

    @property
    def now(self) -> float:
        """Current simulation time."""
        return self._now

    def advance_to(self, time: float) -> None:
        """Move the clock to ``time``.

        Advancing to the current time is a no-op. Moving backwards raises
        :class:`InvalidTimeError`.
        """
        target = coerce_time(time, name="time")
        if target < self._now:
            raise InvalidTimeError(
                f"Cannot move the simulation clock backwards from {self._now} to {target}."
            )
        self._now = target

    def __repr__(self) -> str:
        return f"SimulationClock(now={self._now!r})"
