"""Structured trace records for the simulation kernel."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum


class TraceKind(StrEnum):
    """Kinds of records emitted through a trace callback."""

    EVENT_SCHEDULED = "event_scheduled"
    EVENT_CANCELLED = "event_cancelled"
    CLOCK_ADVANCED = "clock_advanced"
    BATCH_STARTED = "batch_started"
    BATCH_FINISHED = "batch_finished"
    EVENT_STARTED = "event_started"
    EVENT_FINISHED = "event_finished"
    EVENT_FAILED = "event_failed"
    REACTION_STARTED = "reaction_started"
    REACTION_STEP = "reaction_step"
    REACTION_FINISHED = "reaction_finished"
    REACTION_FAILED = "reaction_failed"


@dataclass(frozen=True, slots=True)
class TraceRecord:
    """An immutable record passed to a scheduler trace callback.

    Fields that do not apply to a particular record kind are ``None``.
    """

    kind: TraceKind
    time: float
    sequence: int | None = None
    priority: int | None = None
    label: str | None = None
    iteration: int | None = None
    changed: bool | None = None
    message: str | None = None


type TraceCallback = Callable[[TraceRecord], None]
