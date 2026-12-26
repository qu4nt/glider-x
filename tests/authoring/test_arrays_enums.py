"""Tests for typed arrays and integer-backed enumerations."""

from __future__ import annotations

from enum import IntEnum
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import Array, AuthoringError, Enum, Message
from gliderx.spec import ValueType


class Status(gx.Enum):
    OPEN = 1
    CLOSED = 2


class Priority(IntEnum):
    LOW = 10
    HIGH = 20


def test_enum_base_helpers_and_stdlib_int_enum_support() -> None:
    assert Status.names() == ("OPEN", "CLOSED")
    assert Status.values() == (1, 2)
    assert Status.from_name("OPEN") is Status.OPEN
    assert Status.from_value(2) is Status.CLOSED
    assert Status.OPEN == 1
    assert int(Priority.HIGH) == 20
    with pytest.raises(KeyError, match="MISSING"):
        Status.from_name("MISSING")
    with pytest.raises(ValueError, match="99"):
        Status.from_value(99)


def test_message_enum_fields_validate_convert_and_compare() -> None:
    class Ticket(Message):
        status: Status = Status.OPEN
        priority: Priority = Priority.LOW

    assert Ticket.message_schema().get_field("status") is not None
    status_field = Ticket.message_schema().get_field("status")
    assert status_field is not None
    assert status_field.value_type is ValueType.INTEGER
    assert status_field.default == 1

    ticket = Ticket()
    assert ticket.status is Status.OPEN
    assert ticket.priority is Priority.LOW
    assert ticket.status == Status.OPEN
    assert ticket.status == 1
    assert ticket.payload == {"status": 1, "priority": 10}

    ticket.status = Status.CLOSED
    ticket.priority = Priority.HIGH
    assert ticket.status is Status.CLOSED
    assert ticket.priority is Priority.HIGH
    ticket["status"] = 1
    assert ticket.status is Status.OPEN

    for bad in (0, 3, True, "OPEN"):
        with pytest.raises(AuthoringError, match="status"):
            Ticket(status=cast("Any", bad))
    with pytest.raises(AuthoringError, match="priority"):
        Ticket(priority=cast("Any", 15))

    # Invalid defaults are rejected during class creation, not deferred.
    with pytest.raises(AuthoringError, match="status"):

        class BadDefault(Message):
            status: Status = cast("Any", 3)

    class Required(Message):
        status: Status

    with pytest.raises(AuthoringError, match="missing required field 'status'"):
        Required()
    assert Required(status=Status.CLOSED).status is Status.CLOSED


def test_enum_message_fields_roundtrip_live_views() -> None:
    class Ticket(Message):
        status: Status = Status.OPEN

    seen: list[tuple[Status, bool, dict[str, object]]] = []

    def receive(ctx: gx.ModelContext, job: Message) -> None:
        ticket = cast("Ticket", job)
        seen.append((ticket.status, ticket.status is Status.CLOSED, ticket.payload))
        ticket.status = Status.OPEN
        assert ticket.status is Status.OPEN

    source = gx.Input(
        "source",
        message=Ticket,
        payload=Ticket(status=Status.CLOSED),
    )
    sink = gx.Exit("sink", on_receive=receive)
    model = gx.Model("enum_live")
    model.add(source)
    model.add(sink)
    model.activate(source, at=0.0)
    model.run(seed=1, until=1.0)

    assert seen == [(Status.CLOSED, True, {"status": 2})]


def test_array_construction_indexing_mutation_and_nested_shape() -> None:
    vector = Array([1, 2, 3])
    assert vector.shape == (3,)
    assert vector.lower == (0,)
    assert vector.upper == (2,)
    assert vector.ndim == 1
    assert vector.size == 3
    assert vector.dtype is int
    assert len(vector) == 3
    assert list(vector) == [1, 2, 3]
    assert vector[0] == 1
    assert vector[2] == 3
    vector[1] = 7
    assert vector.to_nested() == [1, 7, 3]

    matrix = Array((2, 3), default=0.0)
    assert matrix.shape == (2, 3)
    assert matrix.dtype is float
    assert matrix.lower == (0, 0)
    assert matrix.upper == (1, 2)
    assert matrix[1, 2] == 0.0
    matrix[1, 2] = 4
    matrix[0, 1] = 2.5
    assert matrix[1, 2] == 4.0
    assert matrix.to_nested() == [[0.0, 2.5, 0.0], [0.0, 0.0, 4.0]]
    assert matrix.values == (0.0, 2.5, 0.0, 0.0, 0.0, 4.0)

    nested = Array([[1, 2], [3, 4]])
    assert nested.shape == (2, 2)
    assert nested[1, 0] == 3
    assert nested.to_nested() == [[1, 2], [3, 4]]
    assert nested.ndim == 2

    filled = Array.filled((2,), 9, dtype=float)
    assert filled.values == (9.0, 9.0)
    filled.fill(5)
    assert filled.values == (5.0, 5.0)
    clone = filled.copy()
    clone[0] = 99.0
    assert filled[0] == 5.0
    assert clone[0] == 99.0


def test_array_legacy_bounds_2d_and_enum_indexing() -> None:
    legacy = Array((4,), default=0.0, lower=1)
    assert legacy.lower == (1,)
    assert legacy.upper == (4,)
    legacy[1] = 10.0
    legacy[4] = 40.0
    assert legacy.to_nested() == [10.0, 0.0, 0.0, 40.0]

    matrix = Array.from_bounds((1, 1), (7, 5), default=0.0)
    assert matrix.shape == (7, 5)
    assert matrix.lower == (1, 1)
    assert matrix.upper == (7, 5)
    matrix[7, 5] = 3.5
    assert matrix[7, 5] == 3.5
    assert matrix[1, 1] == 0.0

    enum_array = Array.for_enum(Status, default=Status.OPEN)
    assert enum_array.shape == (2,)
    assert enum_array.lower == (1,)
    assert enum_array.upper == (2,)
    assert enum_array[Status.OPEN] is Status.OPEN
    assert enum_array[Status.CLOSED] is Status.OPEN
    enum_array[Status.CLOSED] = Status.CLOSED
    assert enum_array[2] is Status.CLOSED
    assert enum_array.dtype is Status

    direct = Array([Status.OPEN, Status.CLOSED])
    assert direct.dtype is Status
    assert direct[0] is Status.OPEN
    assert direct.to_nested() == [Status.OPEN, Status.CLOSED]

    negative_lower = Array((2,), default=0, lower=-1)
    negative_lower[-1] = 5
    assert negative_lower[-1] == 5
    assert negative_lower[0] == 0


def test_array_out_of_range_and_wrong_dimension_indexes() -> None:
    vector = Array([1, 2, 3], lower=1)
    with pytest.raises(IndexError, match="out of bounds"):
        _ = vector[0]
    with pytest.raises(IndexError, match="out of bounds"):
        _ = vector[4]
    with pytest.raises(IndexError, match="expects one index"):
        _ = vector[1, 1]  # type: ignore[index]
    with pytest.raises(IndexError, match="integer"):
        _ = vector[cast("Any", True)]
    with pytest.raises(IndexError, match="integer"):
        _ = vector[cast("Any", "1")]

    matrix = Array([[1, 2], [3, 4]])
    with pytest.raises(IndexError, match="expects a tuple"):
        _ = matrix[0]  # type: ignore[index]
    with pytest.raises(IndexError, match="expects 2 indexes"):
        _ = matrix[0, 1, 2]  # type: ignore[index]
    with pytest.raises(IndexError, match="out of bounds"):
        matrix[0, 2] = 5
    with pytest.raises(IndexError, match="out of bounds"):
        matrix[-1, 0] = 5
    assert matrix.to_nested() == [[1, 2], [3, 4]]


def test_array_dtype_and_dimension_validation_errors() -> None:
    with pytest.raises(AuthoringError, match="mismatched dimensions"):
        Array([[1, 2], [3]])
    with pytest.raises(AuthoringError, match="mismatched dimensions"):
        Array.from_bounds((1, 1), (2, 3, 4), default=0.0)
    with pytest.raises(AuthoringError, match="homogeneous"):
        Array([1, "two"])
    with pytest.raises(AuthoringError, match="homogeneous"):
        Array([True, 1])
    with pytest.raises(AuthoringError, match="expects a finite real"):
        Array([1.0, float("nan")])
    with pytest.raises(AuthoringError, match="expects a boolean"):
        Array([1, 2], dtype=bool)
    with pytest.raises(AuthoringError, match="expects an integer"):
        Array([1, 2], dtype=int)[0] = 1.5
    with pytest.raises(AuthoringError, match="expects a string"):
        Array(["a", "b"], dtype=str)[0] = 1
    with pytest.raises(AuthoringError, match="dtype"):
        Array([1, 2], dtype=list)
    with pytest.raises(AuthoringError, match="default"):
        Array(shape=(2, 2))
    with pytest.raises(AuthoringError, match="non-empty nested sequence"):
        Array(4)
    with pytest.raises(AuthoringError, match="positive integer"):
        Array((2, 0), default=0)
    with pytest.raises(AuthoringError, match="dimension"):
        Array((2, 2), default=0, lower=(1, 1, 1))
    with pytest.raises(AuthoringError, match="mismatched dimensions"):
        Array.from_bounds(1, (2, 3), default=0)
    with pytest.raises(AuthoringError, match="lower bound"):
        Array.from_bounds((1, 5), (2, 4), default=0)
    with pytest.raises(AuthoringError, match="default"):
        Array.from_bounds(1, 3)
    with pytest.raises(AuthoringError, match="default"):
        Array.for_enum(Status)
    with pytest.raises(AuthoringError, match="IntEnum"):
        Array.for_enum(cast("Any", int), default=0)
    with pytest.raises(AuthoringError, match="contiguous"):
        Array.for_enum(Priority, default=0)
    with pytest.raises(AuthoringError, match="Status"):
        Array([1, 3], dtype=Status)
    assert Array([1, 2], dtype=Status)[0] is Status.OPEN
    enum_array = Array([Status.OPEN, Status.CLOSED])
    with pytest.raises(AuthoringError, match="Status"):
        enum_array[0] = cast("Any", 5)
    with pytest.raises(AuthoringError, match="empty"):
        Array([])
    with pytest.raises(AuthoringError, match="both"):
        Array([1], shape=(1,), default=0)


def test_public_array_enum_exports() -> None:
    assert gx.Array is Array
    assert gx.Enum is Enum
    assert cast("Any", Array) is not None
