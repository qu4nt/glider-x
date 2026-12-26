"""Typed messages, identities, lineage, and message lists.

A :class:`MessageFactory` assigns deterministic identities and copies inside a
simulation run. :class:`Message` exposes immutable system metadata and a
schema-validated payload. :class:`MessageList` stores messages with single-list
ownership and emits immutable list events for statistics and tracing.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, cast

from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import (
    DuplicateMessageTypeError,
    ForeignMessageError,
    InvalidTimeError,
    MessageNotInListError,
    MessageOwnershipError,
    MessageSchemaError,
    MessageValidationError,
    UnknownMessageTypeError,
)
from gliderx.spec.model import FieldSpec, MessageSpec, SpecScalar, ValueType

type MessageId = int
type ListEventCallback = Callable[[ListEvent], None]
type RoutingPosition = Literal["first", "last"]


class ListKind(StrEnum):
    """Role of a message list in a model network."""

    ENTRY = "entry"
    INTERNAL = "internal"


class ListEventKind(StrEnum):
    """Kinds of list lifecycle events emitted to listeners."""

    ENTERED = "entered"
    EXITED = "exited"


@dataclass(frozen=True, slots=True)
class ListEvent:
    """Immutable record of a message entering or leaving a list.

    ``sequence`` is local to the list and increments for every successful
    insertion or removal. Failed operations do not advance it or emit events.
    """

    kind: ListEventKind
    list_name: str
    list_kind: ListKind
    message_id: MessageId
    time: float
    sequence: int
    length_before: int
    length_after: int


def _normalize_value(
    value_type: ValueType,
    value: object,
    *,
    context: str,
    field_name: str,
) -> SpecScalar:
    if value_type is ValueType.REAL:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MessageValidationError(
                f"{context}: field {field_name!r} expects a real number, got {value!r}.",
                field=field_name,
            )
        real = float(value)
        if not math.isfinite(real):
            raise MessageValidationError(
                f"{context}: field {field_name!r} must be a finite real number.",
                field=field_name,
            )
        return 0.0 if real == 0 else real
    if value_type is ValueType.INTEGER:
        if isinstance(value, bool) or not isinstance(value, int):
            raise MessageValidationError(
                f"{context}: field {field_name!r} expects an integer, got {value!r}.",
                field=field_name,
            )
        return value
    if value_type is ValueType.BOOLEAN:
        if not isinstance(value, bool):
            raise MessageValidationError(
                f"{context}: field {field_name!r} expects a boolean, got {value!r}.",
                field=field_name,
            )
        return value
    if value_type is ValueType.STRING:
        if not isinstance(value, str):
            raise MessageValidationError(
                f"{context}: field {field_name!r} expects a string, got {value!r}.",
                field=field_name,
            )
        return value
    raise MessageValidationError(
        f"{context}: field {field_name!r} has unsupported value type {value_type!r}.",
        field=field_name,
    )


def _field_map(schema: MessageSpec) -> dict[str, FieldSpec]:
    """Validate a message schema and return its fields by name."""
    if not schema.name:
        raise MessageSchemaError("Message schema name must be a non-empty string.")
    fields: dict[str, FieldSpec] = {}
    for field in schema.fields:
        if not field.name:
            raise MessageSchemaError(f"Message {schema.name!r} has a field without a name.")
        if field.name in fields:
            raise MessageSchemaError(
                f"Message {schema.name!r} declares field {field.name!r} more than once."
            )
        if field.value_type not in tuple(ValueType):
            raise MessageSchemaError(
                f"Message {schema.name!r} field {field.name!r} has unsupported value type "
                f"{field.value_type!r}."
            )
        if field.default is not None:
            try:
                _normalize_value(
                    field.value_type,
                    field.default,
                    context=f"schema {schema.name!r}",
                    field_name=field.name,
                )
            except MessageValidationError as exc:
                raise MessageSchemaError(str(exc)) from exc
        fields[field.name] = field
    return fields


class Message:
    """A typed message with immutable system metadata and validated payload.

    Instances are created by :class:`MessageFactory`. System metadata properties
    have no setters. Payload fields can be changed through :meth:`set_field` or
    item assignment, which validate values against the registered schema.
    """

    __slots__ = (
        "_copy_index",
        "_created_at",
        "_entered_at",
        "_exited_at",
        "_factory",
        "_field_map",
        "_id",
        "_owner",
        "_parent_id",
        "_root_id",
        "_schema",
        "_values",
    )

    def __init__(
        self,
        *,
        factory: MessageFactory,
        message_id: MessageId,
        schema: MessageSpec,
        fields: dict[str, FieldSpec],
        values: dict[str, SpecScalar],
        root_id: MessageId,
        parent_id: MessageId | None,
        copy_index: int | None,
        created_at: float,
    ) -> None:
        self._factory = factory
        self._id = message_id
        self._schema = schema
        self._field_map = fields
        self._values = values
        self._root_id = root_id
        self._parent_id = parent_id
        self._copy_index = copy_index
        self._created_at = created_at
        self._entered_at: float | None = None
        self._exited_at: float | None = None
        self._owner: MessageList | None = None

    @property
    def id(self) -> MessageId:
        """Deterministic identity within the owning message factory."""
        return self._id

    @property
    def message_type(self) -> str:
        """Name of the message schema."""
        return self._schema.name

    @property
    def root_id(self) -> MessageId:
        """Identity of the root message in this lineage."""
        return self._root_id

    @property
    def parent_id(self) -> MessageId | None:
        """Identity of the message this copy was made from, or ``None`` for roots."""
        return self._parent_id

    @property
    def copy_index(self) -> int | None:
        """Zero-based sibling copy number, or ``None`` for root messages."""
        return self._copy_index

    @property
    def is_copy(self) -> bool:
        """Whether this message was created as a copy."""
        return self._parent_id is not None

    @property
    def created_at(self) -> float:
        """Simulation time at which the message was created."""
        return self._created_at

    @property
    def entered_at(self) -> float | None:
        """Time of the most recent insertion into a list, or ``None``."""
        return self._entered_at

    @property
    def exited_at(self) -> float | None:
        """Time of the most recent removal from a list, or ``None``."""
        return self._exited_at

    @property
    def owner(self) -> MessageList | None:
        """The list currently owning this message, or ``None``."""
        return self._owner

    @property
    def is_owned(self) -> bool:
        """Whether the message currently belongs to a list."""
        return self._owner is not None

    @property
    def payload(self) -> dict[str, SpecScalar]:
        """Return a copy of the validated payload."""
        return dict(self._values)

    @property
    def field_names(self) -> tuple[str, ...]:
        """Names of the message fields in schema order."""
        return tuple(self._field_map)

    def __getitem__(self, field_name: str) -> SpecScalar:
        try:
            return self._values[field_name]
        except KeyError as exc:
            raise KeyError(
                f"Message type {self.message_type!r} has no field {field_name!r}."
            ) from exc

    def __setitem__(self, field_name: str, value: object) -> None:
        self.set_field(field_name, value)

    def set_field(self, field_name: str, value: object) -> None:
        """Validate and set one payload field.

        Raises:
            MessageValidationError: If the field is unknown or the value has the
                wrong type.
        """
        field = self._field_map.get(field_name)
        if field is None:
            raise MessageValidationError(
                f"Message type {self.message_type!r} has no field {field_name!r}.",
                field=field_name,
            )
        self._values[field_name] = _normalize_value(
            field.value_type,
            value,
            context=f"message {self._id} ({self.message_type})",
            field_name=field_name,
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible diagnostic view of the message."""
        return {
            "id": self._id,
            "message_type": self.message_type,
            "root_id": self._root_id,
            "parent_id": self._parent_id,
            "copy_index": self._copy_index,
            "created_at": self._created_at,
            "entered_at": self._entered_at,
            "exited_at": self._exited_at,
            "owner": self._owner.name if self._owner is not None else None,
            "payload": self.payload,
        }

    def _enter(self, owner: MessageList, at_time: float) -> float:
        if self._owner is not None:
            raise MessageOwnershipError(
                f"Message {self._id} already belongs to list {self._owner.name!r}."
            )
        entry_time = coerce_time(at_time, name="at_time")
        if entry_time < self._created_at:
            raise InvalidTimeError(
                f"Message {self._id} cannot enter list {owner.name!r} at {entry_time} "
                f"before its creation time {self._created_at}."
            )
        if self._exited_at is not None and entry_time < self._exited_at:
            raise InvalidTimeError(
                f"Message {self._id} cannot enter list {owner.name!r} at {entry_time} "
                f"before its previous exit time {self._exited_at}."
            )
        self._entered_at = entry_time
        self._owner = owner
        return entry_time

    def _leave(self, owner: MessageList, at_time: float) -> float:
        if self._owner is not owner:
            raise MessageNotInListError(
                f"Message {self._id} does not belong to list {owner.name!r}."
            )
        exit_time = coerce_time(at_time, name="at_time")
        if self._entered_at is None or exit_time < self._entered_at:
            raise InvalidTimeError(
                f"Message {self._id} cannot leave list {owner.name!r} at {exit_time} "
                f"before its entry time {self._entered_at}."
            )
        self._owner = None
        self._exited_at = exit_time
        return exit_time

    def __repr__(self) -> str:
        owner = self._owner.name if self._owner is not None else None
        return (
            f"Message(id={self._id}, message_type={self.message_type!r}, "
            f"root_id={self._root_id}, parent_id={self._parent_id}, "
            f"copy_index={self._copy_index}, owner={owner!r})"
        )


class MessageFactory:
    """Register message schemas and create messages with deterministic identities.

    Identities start at 1 for each factory and are never reused. A factory is
    intended to belong to one simulation run or replication. Copies must be
    created through the same factory that created the parent.
    """

    __slots__ = ("_copy_counts", "_field_maps", "_next_id", "_schemas")

    def __init__(self, schemas: Iterable[MessageSpec] = ()) -> None:
        self._schemas: dict[str, MessageSpec] = {}
        self._field_maps: dict[str, dict[str, FieldSpec]] = {}
        self._next_id: MessageId = 1
        self._copy_counts: dict[MessageId, int] = {}
        for schema in schemas:
            self.register(schema)

    @property
    def next_id(self) -> MessageId:
        """The next identity that will be assigned."""
        return self._next_id

    def schemas(self) -> dict[str, MessageSpec]:
        """Return a copy of the registered schemas by name."""
        return dict(self._schemas)

    def register(self, schema: MessageSpec) -> None:
        """Register a message schema.

        Raises:
            DuplicateMessageTypeError: If the schema name is already registered.
            MessageSchemaError: If the schema has invalid fields or defaults.
        """
        if schema.name in self._schemas:
            raise DuplicateMessageTypeError(f"Message type {schema.name!r} is already registered.")
        field_map = _field_map(schema)
        self._schemas[schema.name] = schema
        self._field_maps[schema.name] = field_map

    def create(
        self,
        message_type: str,
        payload: Mapping[str, object] | None = None,
        *,
        created_at: float = 0.0,
    ) -> Message:
        """Create a root message of ``message_type``.

        Missing fields use their schema defaults; fields without defaults are
        required. Numeric integers supplied for ``real`` fields are normalised
        to floats. Copies are created with :meth:`copy`.
        """
        schema = self._schemas.get(message_type)
        if schema is None:
            raise UnknownMessageTypeError(f"Message type {message_type!r} is not registered.")
        created = coerce_time(created_at, name="created_at")
        field_map = self._field_maps[message_type]
        values = self._normalize_payload(message_type, schema, field_map, payload)
        message_id = self._allocate_id()
        return Message(
            factory=self,
            message_id=message_id,
            schema=schema,
            fields=field_map,
            values=values,
            root_id=message_id,
            parent_id=None,
            copy_index=None,
            created_at=created,
        )

    def copy(self, message: Message, *, created_at: float) -> Message:
        """Create an independent copy of ``message`` with lineage metadata.

        The copy receives a new identity, inherits ``root_id``, records
        ``parent_id``, and gets the next zero-based ``copy_index`` among copies
        of that parent. Its payload is independent; list/timestamp state is not
        copied.

        Raises:
            ForeignMessageError: If ``message`` belongs to another factory.
            InvalidTimeError: If ``created_at`` is invalid or before the
                parent's creation time.
        """
        if message._factory is not self:  # pyright: ignore[reportPrivateUsage]
            raise ForeignMessageError(
                f"Message {message.id} belongs to a different MessageFactory."
            )
        created = coerce_time(created_at, name="created_at")
        if created < message.created_at:
            raise InvalidTimeError(
                f"Cannot copy message {message.id} at {created} before its creation "
                f"time {message.created_at}."
            )
        copy_index = self._copy_counts.get(message.id, 0)
        self._copy_counts[message.id] = copy_index + 1
        message_id = self._allocate_id()
        message_type = message.message_type
        return Message(
            factory=self,
            message_id=message_id,
            schema=self._schemas[message_type],
            fields=self._field_maps[message_type],
            values=message.payload,
            root_id=message.root_id,
            parent_id=message.id,
            copy_index=copy_index,
            created_at=created,
        )

    def _allocate_id(self) -> MessageId:
        message_id = self._next_id
        self._next_id += 1
        return message_id

    @staticmethod
    def _normalize_payload(
        message_type: str,
        schema: MessageSpec,
        field_map: dict[str, FieldSpec],
        payload: Mapping[str, object] | None,
    ) -> dict[str, SpecScalar]:
        supplied = {} if payload is None else dict(payload)
        unknown = sorted(set(supplied) - set(field_map))
        if unknown:
            names = ", ".join(repr(name) for name in unknown)
            raise MessageValidationError(f"Message type {message_type!r} has no field(s): {names}.")
        values: dict[str, SpecScalar] = {}
        for field in schema.fields:
            if field.name in supplied:
                raw_value = supplied[field.name]
            elif field.default is not None:
                raw_value = field.default
            else:
                raise MessageValidationError(
                    f"Message type {message_type!r} is missing required field {field.name!r}.",
                    field=field.name,
                )
            values[field.name] = _normalize_value(
                field.value_type,
                raw_value,
                context=f"message type {message_type!r}",
                field_name=field.name,
            )
        return values


class MessageList:
    """A FIFO message list with exclusive ownership and lifecycle events.

    Messages are appended at the end and can be removed by their handle (the
    :class:`Message` object itself). A message can belong to at most one live
    list at a time; removal releases ownership for insertion into another list.
    List entries are iterated in insertion order.
    """

    __slots__ = ("_items", "_kind", "_listeners", "_name", "_sequence")

    def __init__(self, name: str, *, kind: ListKind = ListKind.ENTRY) -> None:
        if not name.strip():
            raise ValueError("Message list name must be a non-empty string.")
        if kind not in (ListKind.ENTRY, ListKind.INTERNAL):
            raise ValueError(f"Unsupported list kind: {kind!r}.")
        self._name = name
        self._kind = kind
        self._items: dict[Message, None] = {}
        self._listeners: list[ListEventCallback] = []
        self._sequence = 0

    @property
    def name(self) -> str:
        """Name of the list, such as ``EL_teller`` or ``IL_teller``."""
        return self._name

    @property
    def kind(self) -> ListKind:
        """Whether this is an entry list or an internal list."""
        return self._kind

    @property
    def event_sequence(self) -> int:
        """Sequence number of the most recently emitted list event."""
        return self._sequence

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[Message]:
        return iter(tuple(self._items))

    def messages(self) -> tuple[Message, ...]:
        """Return the list contents in FIFO order."""
        return tuple(self._items)

    @property
    def first(self) -> Message | None:
        """The first message, or ``None`` when empty."""
        return next(iter(self._items), None)

    @property
    def last(self) -> Message | None:
        """The last message, or ``None`` when empty."""
        if not self._items:
            return None
        return next(reversed(self._items))

    def add_listener(self, callback: ListEventCallback) -> None:
        """Register a listener for subsequent list events."""
        if callback in self._listeners:
            raise ValueError("List event listener is already registered.")
        self._listeners.append(callback)

    def remove_listener(self, callback: ListEventCallback) -> None:
        """Unregister a previously registered listener."""
        try:
            self._listeners.remove(callback)
        except ValueError as exc:
            raise ValueError("List event listener is not registered.") from exc

    def append(self, message: Message, *, at_time: float) -> None:
        """Append ``message`` at the end of the list at simulation time ``at_time``.

        Raises:
            MessageOwnershipError: If the message already belongs to any list.
            InvalidTimeError: If ``at_time`` is invalid or earlier than the
                message's creation or previous exit time.
        """
        self.insert(len(self._items), message, at_time=at_time)

    def prepend(self, message: Message, *, at_time: float) -> None:
        """Insert ``message`` at the front of the list at simulation time ``at_time``."""
        self.insert(0, message, at_time=at_time)

    def insert(self, index: int, message: Message, *, at_time: float) -> None:
        """Insert ``message`` at ``index`` in list order.

        Raises:
            TypeError: If ``index`` is not an integer (booleans are rejected).
            IndexError: If ``index`` is outside ``0..len(list)``.
            MessageOwnershipError: If the message already belongs to any list.
            InvalidTimeError: If ``at_time`` is invalid or earlier than the
                message's creation or previous exit time.
        """
        raw_index: object = cast("object", index)
        if isinstance(raw_index, bool) or not isinstance(raw_index, int):
            raise TypeError(f"MessageList insert index must be an integer, got {index!r}.")
        size = len(self._items)
        if index < 0 or index > size:
            raise IndexError(
                f"MessageList insert index {index} is outside 0..{size} for list {self._name!r}."
            )
        if message.owner is not None:
            raise MessageOwnershipError(
                f"Message {message.id} already belongs to list {message.owner.name!r}; "
                f"it cannot be added to list {self._name!r}."
            )
        before = size
        entry_time = message._enter(self, at_time)  # pyright: ignore[reportPrivateUsage]
        items = list(self._items)
        items.insert(index, message)
        self._items = dict.fromkeys(items)
        after = len(self._items)
        self._sequence += 1
        self._emit(
            ListEvent(
                kind=ListEventKind.ENTERED,
                list_name=self._name,
                list_kind=self._kind,
                message_id=message.id,
                time=entry_time,
                sequence=self._sequence,
                length_before=before,
                length_after=after,
            )
        )

    def remove(self, message: Message, *, at_time: float) -> Message:
        """Remove ``message`` from this list at simulation time ``at_time``.

        Returns the removed message. The message is released for reuse in
        another list and its ``exited_at`` metadata is updated.

        Raises:
            MessageNotInListError: If the message is not in this list.
            InvalidTimeError: If ``at_time`` is invalid or before the message's
                entry time.
        """
        if message not in self._items:
            owner = message.owner
            detail = f"; it belongs to list {owner.name!r}" if owner is not None else ""
            raise MessageNotInListError(
                f"Message {message.id} is not in list {self._name!r}{detail}."
            )
        before = len(self._items)
        exit_time = message._leave(self, at_time)  # pyright: ignore[reportPrivateUsage]
        del self._items[message]
        after = len(self._items)
        self._sequence += 1
        self._emit(
            ListEvent(
                kind=ListEventKind.EXITED,
                list_name=self._name,
                list_kind=self._kind,
                message_id=message.id,
                time=exit_time,
                sequence=self._sequence,
                length_before=before,
                length_after=after,
            )
        )
        return message

    def _emit(self, event: ListEvent) -> None:
        for listener in tuple(self._listeners):
            listener(event)

    def __repr__(self) -> str:
        return (
            f"MessageList(name={self._name!r}, kind={self._kind.value!r}, "
            f"length={len(self._items)})"
        )
