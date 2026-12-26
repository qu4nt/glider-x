"""Discrete-event simulation kernel: clock, scheduler, reaction loop, and traces."""

from gliderx.kernel.clock import SimulationClock
from gliderx.kernel.errors import (
    InvalidPriorityError,
    InvalidTimeError,
    KernelError,
    ReactionCycleError,
    ReactionLimitError,
    ReactionLoopError,
    ReactionStateError,
    SchedulerError,
)
from gliderx.kernel.reaction import (
    DEFAULT_MAX_REACTION_ITERATIONS,
    ReactionGuard,
    ReactionLoop,
    ReactionResult,
    ReactionStepFn,
)
from gliderx.kernel.scheduler import (
    EventAction,
    EventHandle,
    EventStatus,
    Scheduler,
)
from gliderx.kernel.trace import TraceCallback, TraceKind, TraceRecord

__all__ = [
    "DEFAULT_MAX_REACTION_ITERATIONS",
    "EventAction",
    "EventHandle",
    "EventStatus",
    "InvalidPriorityError",
    "InvalidTimeError",
    "KernelError",
    "ReactionCycleError",
    "ReactionGuard",
    "ReactionLimitError",
    "ReactionLoop",
    "ReactionLoopError",
    "ReactionResult",
    "ReactionStateError",
    "ReactionStepFn",
    "Scheduler",
    "SchedulerError",
    "SimulationClock",
    "TraceCallback",
    "TraceKind",
    "TraceRecord",
]
