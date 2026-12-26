"""Immutable observation events and ordered observer dispatch.

Observers receive value snapshots only; they never receive mutable messages,
lists, nodes, or scheduler internals. Events are published synchronously in the
order kernel operations occur. Observer exceptions propagate to the caller, so
observers must be read-only and should not raise during normal operation.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from gliderx.kernel.messages import ListEvent, MessageId


class ResourceEventKind(StrEnum):
    """Resource lifecycle transitions published to observers."""

    ADMITTED = "admitted"
    DEPARTED = "departed"


@dataclass(frozen=True, slots=True)
class ResourceEvent:
    """Immutable snapshot of a resource admission or departure."""

    kind: ResourceEventKind
    node_id: str
    time: float
    message_id: MessageId
    amount: float
    capacity: float
    in_use: float
    available: float
    admitted_at: float
    departure_at: float


@dataclass(frozen=True, slots=True)
class ResourceCapacityEvent:
    """Immutable snapshot of a resource capacity update."""

    node_id: str
    time: float
    old_capacity: float
    new_capacity: float
    in_use: float
    available: float


@dataclass(frozen=True, slots=True)
class ExitEvent:
    """Immutable snapshot of a message processed by an Exit node."""

    node_id: str
    time: float
    message_id: MessageId
    message_type: str
    root_id: MessageId
    created_at: float
    sojourn_time: float


type Observation = ListEvent | ResourceEvent | ResourceCapacityEvent | ExitEvent


class Observer(Protocol):
    """Protocol implemented by objects that consume kernel observations."""

    def on_event(self, event: Observation) -> None:
        """Consume one immutable kernel event."""
        ...


class ObserverHub:
    """Dispatch immutable observations to registered observers in order."""

    __slots__ = ("_observers",)

    def __init__(self, observers: Iterable[Observer] = ()) -> None:
        self._observers: list[Observer] = []
        for observer in observers:
            self.add_observer(observer)

    @property
    def observers(self) -> tuple[Observer, ...]:
        """Registered observers in dispatch order."""
        return tuple(self._observers)

    def add_observer(self, observer: Observer) -> None:
        """Register an observer; duplicates are rejected."""
        if observer in self._observers:
            raise ValueError("Observer is already registered.")
        self._observers.append(observer)

    def remove_observer(self, observer: Observer) -> None:
        """Unregister an observer."""
        try:
            self._observers.remove(observer)
        except ValueError as exc:
            raise ValueError("Observer is not registered.") from exc

    def publish(self, event: Observation) -> None:
        """Deliver one immutable event to every observer in registration order."""
        for observer in tuple(self._observers):
            observer.on_event(event)

    def __len__(self) -> int:
        return len(self._observers)
