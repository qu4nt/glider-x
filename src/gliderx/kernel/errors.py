"""Kernel-level exceptions."""

from __future__ import annotations

from collections.abc import Hashable


class KernelError(Exception):
    """Base class for simulation kernel errors."""


class InvalidTimeError(KernelError):
    """Raised when a simulation time or delay is invalid or in the past."""


class InvalidPriorityError(KernelError):
    """Raised when an event priority is not an integer."""


class SchedulerError(KernelError):
    """Raised when the scheduler is used incorrectly or re-entered."""


class ReactionLoopError(KernelError):
    """Base class for failures to settle a reaction phase."""

    def __init__(
        self,
        message: str,
        *,
        at_time: float,
        iterations: int,
        max_iterations: int,
    ) -> None:
        self.at_time = at_time
        self.iterations = iterations
        self.max_iterations = max_iterations
        super().__init__(message)


class ReactionCycleError(ReactionLoopError):
    """Raised when the reaction phase returns to a previously seen state."""

    def __init__(
        self,
        *,
        at_time: float,
        iterations: int,
        max_iterations: int,
        repeated_state: Hashable,
    ) -> None:
        self.repeated_state = repeated_state
        super().__init__(
            f"Reaction phase entered a cycle at time {at_time} after {iterations} "
            f"iterations (repeated state: {repeated_state!r}).",
            at_time=at_time,
            iterations=iterations,
            max_iterations=max_iterations,
        )


class ReactionLimitError(ReactionLoopError):
    """Raised when the reaction phase exceeds its iteration guard."""


class ReactionStateError(KernelError):
    """Raised when a reaction state key cannot be hashed for cycle detection."""
