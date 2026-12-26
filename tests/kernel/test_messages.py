"""Tests for typed messages, identity, lineage, and immutable metadata."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    DuplicateMessageTypeError,
    ForeignMessageError,
    InvalidTimeError,
    ListKind,
    Message,
    MessageList,
    MessageSchemaError,
    MessageValidationError,
    UnknownMessageTypeError,
)
from gliderx.spec import FieldSpec, MessageSpec, ValueType
from tests.kernel.helpers import job_schema, make_factory


def test_create_fills_defaults_normalises_real_and_assigns_identity() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 3}, created_at=2.5)

    assert message.id == 1
    assert message.message_type == "job"
    assert message.root_id == 1
    assert message.parent_id is None
    assert message.copy_index is None
    assert not message.is_copy
    assert message.created_at == 2.5
    assert message.entered_at is None
    assert message.exited_at is None
    assert message.owner is None
    assert not message.is_owned
    assert message.field_names == ("priority", "service", "urgent", "label")
    assert message["priority"] == 1
    assert message["service"] == 3.0
    assert isinstance(message["service"], float)
    assert message["urgent"] is False
    assert message["label"] == "standard"
    assert message.payload == {
        "priority": 1,
        "service": 3.0,
        "urgent": False,
        "label": "standard",
    }
    assert factory.next_id == 2


def test_create_empty_schema_message() -> None:
    factory = make_factory()
    message = factory.create("signal")
    assert message.payload == {}
    assert message.field_names == ()


def test_creation_errors_do_not_consume_identities() -> None:
    factory = make_factory()

    with pytest.raises(UnknownMessageTypeError, match="not registered"):
        factory.create("missing")
    with pytest.raises(MessageValidationError, match="missing required field"):
        factory.create("job")
    with pytest.raises(MessageValidationError, match="no field"):
        factory.create("job", {"service": 1.0, "extra": 2})
    assert factory.next_id == 1


@pytest.mark.parametrize(
    ("field_name", "value", "expected_type"),
    [
        ("service", "slow", "real"),
        ("service", True, "real"),
        ("service", float("nan"), "finite real"),
        ("service", float("inf"), "finite real"),
        ("priority", 1.5, "integer"),
        ("priority", True, "integer"),
        ("urgent", 1, "boolean"),
        ("label", 3, "string"),
    ],
)
def test_payload_types_are_validated(field_name: str, value: Any, expected_type: str) -> None:
    factory = make_factory()
    payload: dict[str, object] = {"service": 1.0}
    payload[field_name] = value

    with pytest.raises(MessageValidationError, match=expected_type) as excinfo:
        factory.create("job", cast("dict[str, object]", payload))

    assert excinfo.value.field == field_name
    assert factory.next_id == 1


def test_set_field_and_item_assignment_validate_and_normalise() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 1})

    message["priority"] = 5
    message.set_field("service", 2)
    assert message["priority"] == 5
    assert message["service"] == 2.0

    with pytest.raises(MessageValidationError, match="no field"):
        message.set_field("missing", 1)
    with pytest.raises(MessageValidationError, match="expects a boolean"):
        message["urgent"] = 1
    with pytest.raises(KeyError, match="no field"):
        _ = message["missing"]
    assert message["priority"] == 5


def test_payload_view_does_not_allow_bypassing_validation() -> None:
    message = make_factory().create("job", {"service": 1.5})
    view = message.payload
    view["priority"] = 99
    view["service"] = "broken"
    assert message["priority"] == 1
    assert message["service"] == 1.5


def test_system_metadata_is_read_only() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 1.0}, created_at=1.0)
    owned = [
        "id",
        "message_type",
        "root_id",
        "parent_id",
        "copy_index",
        "created_at",
        "entered_at",
        "exited_at",
        "owner",
        "payload",
        "field_names",
    ]
    for attribute in owned:
        with pytest.raises(AttributeError):
            setattr(message, attribute, "changed")


def test_copies_have_deterministic_identity_lineage_and_independent_payloads() -> None:
    factory = make_factory()
    root = factory.create("job", {"service": 5.0, "priority": 2}, created_at=1.0)

    first = factory.copy(root, created_at=3.0)
    second = factory.copy(root, created_at=4.0)
    grandchild = factory.copy(first, created_at=5.0)

    assert [root.id, first.id, second.id, grandchild.id] == [1, 2, 3, 4]
    assert first.parent_id == root.id
    assert first.root_id == root.id
    assert first.copy_index == 0
    assert second.parent_id == root.id
    assert second.root_id == root.id
    assert second.copy_index == 1
    assert grandchild.parent_id == first.id
    assert grandchild.root_id == root.id
    assert grandchild.copy_index == 0
    assert first.is_copy
    assert grandchild.is_copy
    assert first.created_at == 3.0
    assert first.entered_at is None
    assert first.exited_at is None
    assert first.owner is None

    root["priority"] = 9
    first["service"] = 100.0
    assert root["service"] == 5.0
    assert first["priority"] == 2
    assert second["priority"] == 2
    assert grandchild["service"] == 5.0
    assert grandchild.payload == {
        "priority": 2,
        "service": 5.0,
        "urgent": False,
        "label": "standard",
    }


def test_copy_is_independent_of_live_parent_list_state() -> None:
    factory = make_factory()
    root = factory.create("job", {"service": 5.0}, created_at=1.0)
    queue = MessageList("EL_jobs", kind=ListKind.ENTRY)
    queue.append(root, at_time=2.0)

    copy = factory.copy(root, created_at=3.0)

    assert root.owner is queue
    assert copy.owner is None
    assert copy.entered_at is None
    assert copy.exited_at is None
    assert copy["service"] == 5.0


def test_copy_validates_factory_and_time() -> None:
    factory = make_factory()
    other_factory = make_factory()
    root = factory.create("job", {"service": 2.0}, created_at=5.0)

    with pytest.raises(ForeignMessageError, match="different MessageFactory"):
        other_factory.copy(root, created_at=6.0)
    with pytest.raises(InvalidTimeError, match="before its creation time"):
        factory.copy(root, created_at=4.0)
    with pytest.raises(InvalidTimeError):
        factory.copy(root, created_at=float("nan"))
    assert factory.next_id == 2


def test_factory_registration_and_schema_validation() -> None:
    factory = make_factory()
    schemas = factory.schemas()
    schemas.clear()
    assert set(factory.schemas()) == {"job", "signal"}

    with pytest.raises(DuplicateMessageTypeError, match="already registered"):
        factory.register(job_schema())

    duplicate_fields = MessageSpec(
        "duplicate",
        fields=(
            FieldSpec("value", ValueType.REAL),
            FieldSpec("value", ValueType.INTEGER),
        ),
    )
    with pytest.raises(MessageSchemaError, match="more than once"):
        factory.register(duplicate_fields)

    bad_default = MessageSpec(
        "bad_default", fields=(FieldSpec("count", ValueType.INTEGER, default="x"),)
    )
    with pytest.raises(MessageSchemaError, match="integer"):
        factory.register(bad_default)

    empty_name = MessageSpec("")
    with pytest.raises(MessageSchemaError, match="non-empty"):
        factory.register(empty_name)

    empty_field = MessageSpec("empty_field", fields=(FieldSpec("", ValueType.REAL),))
    with pytest.raises(MessageSchemaError, match="without a name"):
        factory.register(empty_field)

    bad_type = MessageSpec(
        "bad_type",
        fields=(FieldSpec("value", cast("Any", "decimal")),),
    )
    with pytest.raises(MessageSchemaError, match="unsupported value type"):
        factory.register(bad_type)


def test_message_to_dict_reflects_payload_and_owner() -> None:
    factory = make_factory()
    message = factory.create("job", {"service": 4.0}, created_at=1.0)
    list_ = MessageList("EL_jobs")
    list_.append(message, at_time=2.0)

    assert isinstance(message, Message)
    view = message.to_dict()
    assert view == {
        "id": 1,
        "message_type": "job",
        "root_id": 1,
        "parent_id": None,
        "copy_index": None,
        "created_at": 1.0,
        "entered_at": 2.0,
        "exited_at": None,
        "owner": "EL_jobs",
        "payload": {"priority": 1, "service": 4.0, "urgent": False, "label": "standard"},
    }
    assert "Message(id=1" in repr(message)
    assert "owner='EL_jobs'" in repr(message)
