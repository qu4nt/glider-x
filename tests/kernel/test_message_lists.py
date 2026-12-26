"""Tests for FIFO message lists, ownership, timestamps, and list events."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from gliderx.kernel import (
    InvalidTimeError,
    ListEvent,
    ListEventKind,
    ListKind,
    MessageList,
    MessageNotInListError,
    MessageOwnershipError,
)
from tests.kernel.helpers import make_factory


def test_fifo_insertion_iteration_and_removal_by_handle() -> None:
    factory = make_factory()
    messages = [factory.create("job", {"service": float(i)}) for i in range(1, 5)]
    queue = MessageList("EL_jobs")

    for index, message in enumerate(messages, start=1):
        queue.append(message, at_time=float(index))

    assert queue.name == "EL_jobs"
    assert queue.kind is ListKind.ENTRY
    assert len(queue) == 4
    assert queue.first is messages[0]
    assert queue.last is messages[3]
    assert queue.messages() == tuple(messages)
    assert list(queue) == messages
    assert all(message.owner is queue for message in messages)
    assert [message.entered_at for message in messages] == [1.0, 2.0, 3.0, 4.0]

    removed = queue.remove(messages[1], at_time=5.5)

    assert removed is messages[1]
    assert messages[1].owner is None
    assert messages[1].exited_at == 5.5
    assert messages[1].entered_at == 2.0
    assert queue.messages() == (messages[0], messages[2], messages[3])
    assert queue.last is messages[3]
    assert repr(queue) == "MessageList(name='EL_jobs', kind='entry', length=3)"


def test_empty_list_properties() -> None:
    queue = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    assert queue.kind is ListKind.INTERNAL
    assert len(queue) == 0
    assert queue.first is None
    assert queue.last is None
    assert queue.messages() == ()
    assert list(queue) == []


def test_ownership_rejects_messages_in_another_live_list() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 1.0})
    entry = MessageList("EL_jobs")
    internal = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    entry.append(message, at_time=1.0)

    with pytest.raises(MessageOwnershipError, match="already belongs to list 'EL_jobs'"):
        internal.append(message, at_time=2.0)
    with pytest.raises(MessageOwnershipError, match="already belongs"):
        entry.append(message, at_time=2.0)

    assert entry.messages() == (message,)
    assert len(internal) == 0
    assert message.owner is entry
    assert message.entered_at == 1.0

    entry.remove(message, at_time=3.0)
    internal.append(message, at_time=4.0)

    assert message.owner is internal
    assert message.entered_at == 4.0
    assert message.exited_at == 3.0
    assert len(entry) == 0
    assert internal.messages() == (message,)


def test_removing_from_wrong_or_missing_list_is_rejected_without_changes() -> None:
    factory = make_factory()
    first = factory.create("job", {"service": 1.0})
    second = factory.create("job", {"service": 2.0})
    entry = MessageList("EL_jobs")
    internal = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    entry.append(first, at_time=1.0)

    with pytest.raises(MessageNotInListError, match="belongs to list 'EL_jobs'"):
        internal.remove(first, at_time=2.0)
    with pytest.raises(MessageNotInListError, match="not in list 'EL_jobs'"):
        entry.remove(second, at_time=2.0)

    assert first.owner is entry
    assert first.exited_at is None
    assert entry.messages() == (first,)
    assert second.owner is None


def test_list_timestamps_are_validated_before_mutation() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 1.0}, created_at=10.0)
    first = MessageList("EL_jobs")
    second = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    events: list[ListEvent] = []
    first.add_listener(events.append)

    with pytest.raises(InvalidTimeError, match="before its creation time"):
        first.append(message, at_time=9.5)
    assert message.owner is None
    assert len(first) == 0
    assert events == []

    first.append(message, at_time=10.5)
    assert message.entered_at == 10.5
    before_events = len(events)

    with pytest.raises(InvalidTimeError, match="before its entry time"):
        first.remove(message, at_time=10.49)
    assert message.owner is first
    assert message.exited_at is None
    assert first.messages() == (message,)
    assert len(events) == before_events

    first.remove(message, at_time=12.0)
    assert message.exited_at == 12.0

    with pytest.raises(InvalidTimeError, match="before its previous exit time"):
        second.append(message, at_time=11.5)
    assert message.owner is None
    assert len(second) == 0

    second.append(message, at_time=12.0)
    second.remove(message, at_time=12.0)
    assert message.entered_at == 12.0
    assert message.exited_at == 12.0


def test_transactional_failure_for_invalid_time() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 1.0})
    queue = MessageList("EL_jobs")

    with pytest.raises(InvalidTimeError):
        queue.append(message, at_time=float("nan"))
    with pytest.raises(InvalidTimeError):
        queue.append(message, at_time=-1.0)
    assert message.owner is None
    assert message.entered_at is None
    assert len(queue) == 0
    assert queue.event_sequence == 0


def test_list_events_are_immutable_ordered_and_carry_stable_metadata() -> None:
    factory = make_factory()
    first = factory.create("job", {"service": 1.0})
    second = factory.create("job", {"service": 2.0})
    queue = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    events: list[ListEvent] = []
    queue.add_listener(events.append)

    queue.append(first, at_time=1.0)
    queue.append(second, at_time=2.0)
    queue.remove(first, at_time=3.0)
    queue.remove(second, at_time=4.0)

    assert queue.event_sequence == 4
    assert [event.kind for event in events] == [
        ListEventKind.ENTERED,
        ListEventKind.ENTERED,
        ListEventKind.EXITED,
        ListEventKind.EXITED,
    ]
    assert [(event.length_before, event.length_after) for event in events] == [
        (0, 1),
        (1, 2),
        (2, 1),
        (1, 0),
    ]
    assert [event.time for event in events] == [1.0, 2.0, 3.0, 4.0]
    assert [event.sequence for event in events] == [1, 2, 3, 4]
    assert [event.message_id for event in events] == [1, 2, 1, 2]
    assert all(event.list_name == "IL_jobs" for event in events)
    assert all(event.list_kind is ListKind.INTERNAL for event in events)
    with pytest.raises(FrozenInstanceError):
        events[0].time = 99.0  # type: ignore[misc]


def test_multiple_listeners_and_unregistration() -> None:
    message = make_factory().create("job", {"service": 1.0})
    queue = MessageList("EL_jobs")
    first_events: list[ListEvent] = []
    second_events: list[ListEvent] = []

    queue.add_listener(first_events.append)
    queue.add_listener(second_events.append)
    with pytest.raises(ValueError, match="already registered"):
        queue.add_listener(first_events.append)

    queue.append(message, at_time=1.0)
    queue.remove(message, at_time=2.0)

    assert [event.sequence for event in first_events] == [1, 2]
    assert [event.sequence for event in second_events] == [1, 2]

    queue.remove_listener(first_events.append)
    with pytest.raises(ValueError, match="not registered"):
        queue.remove_listener(first_events.append)

    queue.append(message, at_time=3.0)
    assert len(first_events) == 2
    assert [event.sequence for event in second_events] == [1, 2, 3]


def test_failed_operations_do_not_emit_or_advance_events() -> None:
    factory = make_factory()
    owned = factory.create("job", {"service": 1.0})
    other = factory.create("job", {"service": 2.0})
    first = MessageList("EL_jobs")
    second = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    events: list[ListEvent] = []
    first.add_listener(events.append)
    first.append(owned, at_time=1.0)

    with pytest.raises(MessageOwnershipError):
        first.append(owned, at_time=2.0)
    with pytest.raises(MessageOwnershipError):
        second.append(owned, at_time=2.0)
    with pytest.raises(MessageNotInListError):
        first.remove(other, at_time=2.0)
    with pytest.raises(InvalidTimeError):
        first.remove(owned, at_time=0.5)

    assert len(events) == 1
    assert events[0].sequence == 1
    assert first.event_sequence == 1
    assert first.messages() == (owned,)


@pytest.mark.parametrize("name", ["", "   "])
def test_list_requires_non_empty_name(name: str) -> None:
    with pytest.raises(ValueError, match="non-empty"):
        MessageList(name)


def test_list_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="Unsupported list kind"):
        MessageList("EL_jobs", kind=cast("Any", "stack"))


def test_insert_and_prepend_preserve_order_ownership_and_events() -> None:
    factory = make_factory()
    first = factory.create("job", {"service": 1.0})
    second = factory.create("job", {"service": 2.0})
    third = factory.create("job", {"service": 3.0})
    queue = MessageList("IL_jobs", kind=ListKind.INTERNAL)
    events: list[ListEvent] = []
    queue.add_listener(events.append)

    queue.append(second, at_time=1.0)
    queue.prepend(first, at_time=2.0)
    queue.insert(1, third, at_time=3.0)

    assert queue.messages() == (first, third, second)
    assert all(message.owner is queue for message in (first, second, third))
    assert [message.entered_at for message in queue.messages()] == [2.0, 3.0, 1.0]
    assert [event.sequence for event in events] == [1, 2, 3]
    assert [event.message_id for event in events] == [2, 1, 3]
    assert [(event.length_before, event.length_after) for event in events] == [
        (0, 1),
        (1, 2),
        (2, 3),
    ]

    with pytest.raises(TypeError, match="integer"):
        queue.insert(cast("Any", True), factory.create("job", {"service": 4.0}), at_time=4.0)
    with pytest.raises(TypeError, match="integer"):
        queue.insert(cast("Any", 1.5), factory.create("job", {"service": 4.0}), at_time=4.0)
    with pytest.raises(IndexError, match="outside"):
        queue.insert(4, factory.create("job", {"service": 4.0}), at_time=4.0)
    with pytest.raises(IndexError, match="outside"):
        queue.insert(-1, factory.create("job", {"service": 4.0}), at_time=4.0)
    assert len(events) == 3
    assert queue.messages() == (first, third, second)
