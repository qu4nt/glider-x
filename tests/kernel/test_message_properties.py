"""Property-based tests for list ownership/order and copy lineage."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from gliderx.kernel import (
    ListEvent,
    ListEventKind,
    Message,
    MessageList,
    MessageNotInListError,
    MessageOwnershipError,
)
from tests.kernel.helpers import make_factory

OPERATIONS = st.lists(
    st.tuples(st.sampled_from(["append", "remove"]), st.integers(min_value=0, max_value=7)),
    max_size=40,
)


@settings(max_examples=100, deadline=None)
@given(OPERATIONS)
def test_list_matches_reference_queue_under_arbitrary_operations(
    operations: list[tuple[str, int]],
) -> None:
    factory = make_factory()
    messages = [factory.create("job", {"service": float(i)}) for i in range(8)]
    queue = MessageList("EL_jobs")
    events: list[ListEvent] = []
    queue.add_listener(events.append)
    reference: list[int] = []
    now = 0.0

    for kind, index in operations:
        message = messages[index]
        now += 1.0
        if kind == "append":
            if message.is_owned:
                try:
                    queue.append(message, at_time=now)
                except MessageOwnershipError:
                    pass
                else:
                    raise AssertionError("double ownership was accepted")
            else:
                queue.append(message, at_time=now)
                reference.append(index)
        elif message.owner is queue:
            queue.remove(message, at_time=now)
            reference.remove(index)
        else:
            try:
                queue.remove(message, at_time=now)
            except MessageNotInListError:
                pass
            else:
                raise AssertionError("removed a message that was not in the list")

        assert [item.id - 1 for item in queue.messages()] == reference
        assert len(queue) == len(reference)
        assert all(
            (item.owner is queue) is (position in reference)
            for position, item in enumerate(messages)
        )
        assert queue.event_sequence == len(events)
        assert [event.sequence for event in events] == list(range(1, len(events) + 1))
        assert queue.first is (messages[reference[0]] if reference else None)
        assert queue.last is (messages[reference[-1]] if reference else None)

    assert len(events) == queue.event_sequence
    assert sum(event.kind is ListEventKind.ENTERED for event in events) + sum(
        event.kind is ListEventKind.EXITED for event in events
    ) == len(events)
    assert all(event.length_after >= 0 for event in events)


@settings(max_examples=100, deadline=None)
@given(st.data())
def test_copy_identities_form_a_traceable_tree_with_independent_payloads(
    data: object,
) -> None:
    factory = make_factory()
    messages: list[Message] = [
        factory.create("job", {"service": 0.0, "priority": 0}, created_at=0.0)
    ]
    children_by_parent: dict[int, int] = {}

    count = data.draw(st.integers(min_value=1, max_value=30))
    for step in range(1, count + 1):
        parent = data.draw(st.sampled_from(messages))
        parent["service"] = float(step)
        parent["priority"] = step

        copied = factory.copy(parent, created_at=float(step))
        expected_index = children_by_parent.get(parent.id, 0)
        children_by_parent[parent.id] = expected_index + 1

        assert copied.id == step + 1
        assert copied.root_id == parent.root_id
        assert copied.parent_id == parent.id
        assert copied.copy_index == expected_index
        assert copied.created_at == float(step)
        assert copied.payload == parent.payload

        parent["service"] = -1.0
        parent["priority"] = -1
        assert copied["service"] == float(step)
        assert copied["priority"] == step
        assert copied.owner is None

        root = messages[0]
        if copied.root_id != root.id:
            raise AssertionError("copy root_id does not point at the lineage root")
        messages.append(copied)
