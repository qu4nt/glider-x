"""Reaction/scan phase loop with cycle detection and iteration guard."""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass

from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import (
    ReactionCycleError,
    ReactionLimitError,
    ReactionLoopError,
    ReactionStateError,
)
from gliderx.kernel.trace import TraceCallback, TraceKind, TraceRecord

DEFAULT_MAX_REACTION_ITERATIONS = 10_000


@dataclass(frozen=True, slots=True)
class ReactionResult:
    """Outcome of one reaction-phase iteration.

    Attributes:
        changed: Whether this iteration performed any state transition or
            message movement. The reaction phase stops when this is false.
        state: Optional hashable snapshot of the relevant network state. When
            supplied for a changing iteration, a repeated snapshot indicates a
            cycle and aborts the phase with :class:`ReactionCycleError`.
    """

    changed: bool
    state: Hashable | None = None


type ReactionStepFn = Callable[[], ReactionResult]


@dataclass(frozen=True, slots=True)
class ReactionGuard:
    """Limits for a reaction phase."""

    max_iterations: int = DEFAULT_MAX_REACTION_ITERATIONS

    def __post_init__(self) -> None:
        if isinstance(self.max_iterations, bool) or self.max_iterations < 1:
            raise ValueError(
                f"max_iterations must be an integer >= 1, got {self.max_iterations!r}."
            )


class ReactionLoop:
    """Run a reaction callback until quiescence, a repeated state, or a guard.

    The loop calls ``step()`` repeatedly. Each call returns a
    :class:`ReactionResult`. A non-changing result ends the phase. A changing
    result with a state key already seen ends the phase with a cycle error.
    Exhausting ``max_iterations`` without quiescence raises a limit error.
    """

    __slots__ = ("_guard", "_trace")

    def __init__(
        self,
        guard: ReactionGuard | None = None,
        *,
        trace: TraceCallback | None = None,
    ) -> None:
        self._guard = guard if guard is not None else ReactionGuard()
        self._trace = trace

    @property
    def guard(self) -> ReactionGuard:
        """The guard applied to each reaction phase."""
        return self._guard

    def run(self, step: ReactionStepFn, *, at_time: float) -> int:
        """Run ``step`` at simulation time ``at_time`` and return the iteration count.

        Raises:
            ReactionCycleError: If a changing iteration repeats a state key.
            ReactionLimitError: If the phase does not settle within the guard.
            ReactionStateError: If a state key is not hashable.
        """
        time = coerce_time(at_time, name="at_time")
        limit = self._guard.max_iterations
        seen: set[Hashable] = set()
        iterations = 0
        self._emit(TraceKind.REACTION_STARTED, time, message=f"limit={limit}")
        try:
            while True:
                iterations += 1
                outcome = step()
                self._emit(
                    TraceKind.REACTION_STEP,
                    time,
                    iteration=iterations,
                    changed=outcome.changed,
                )
                if outcome.changed and outcome.state is not None:
                    try:
                        repeated = outcome.state in seen
                    except TypeError as exc:
                        raise ReactionStateError(
                            f"Reaction state at iteration {iterations} on time {time} "
                            "must be hashable for cycle detection."
                        ) from exc
                    if repeated:
                        raise ReactionCycleError(
                            at_time=time,
                            iterations=iterations,
                            max_iterations=limit,
                            repeated_state=outcome.state,
                        )
                    seen.add(outcome.state)
                if not outcome.changed:
                    self._emit(
                        TraceKind.REACTION_FINISHED,
                        time,
                        iteration=iterations,
                        message="quiescent",
                    )
                    return iterations
                if iterations >= limit:
                    raise ReactionLimitError(
                        f"Reaction phase did not settle within {limit} iterations at time {time}.",
                        at_time=time,
                        iterations=iterations,
                        max_iterations=limit,
                    )
        except ReactionLoopError as exc:
            self._emit(TraceKind.REACTION_FAILED, time, iteration=iterations, message=str(exc))
            raise
        except Exception as exc:
            self._emit(
                TraceKind.REACTION_FAILED,
                time,
                iteration=iterations,
                message=f"{type(exc).__name__}: {exc}",
            )
            raise

    def _emit(
        self,
        kind: TraceKind,
        time: float,
        *,
        iteration: int | None = None,
        changed: bool | None = None,
        message: str | None = None,
    ) -> None:
        if self._trace is None:
            return
        self._trace(
            TraceRecord(
                kind=kind,
                time=time,
                iteration=iteration,
                changed=changed,
                message=message,
            )
        )
