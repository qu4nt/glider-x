"""Typed message classes for the Python authoring API.

Users declare a schema by subclassing :class:`Message` and annotating fields
with built-in scalar types. Instances act as payload templates; during a run,
callbacks receive live views whose field attributes read and update the
underlying kernel message. System metadata properties are read-only.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from enum import IntEnum
from inspect import get_annotations
from typing import ClassVar, cast, get_origin, get_type_hints

from gliderx.errors import AuthoringError
from gliderx.kernel.errors import MessageValidationError
from gliderx.kernel.messages import Message as KernelMessage
from gliderx.spec.model import FieldSpec, MessageSpec, SpecScalar, ValueType

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<!^)(?=[A-Z])")
_MISSING = object()
_RESERVED_FIELDS = frozenset({"message_type"})


def _snake_case(name: str) -> str:
    return _CAMEL_BOUNDARY_RE.sub("_", name).lower()


def _coerce_typed_value(
    value_type: ValueType,
    value: object,
    *,
    context: str,
    field_name: str,
    enum_type: type[IntEnum] | None = None,
) -> SpecScalar:
    if value_type is ValueType.REAL:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AuthoringError(
                f"{context}: field {field_name!r} expects a real number, got {value!r}."
            )
        real = float(value)
        if not math.isfinite(real):
            raise AuthoringError(f"{context}: field {field_name!r} must be a finite real number.")
        return 0.0 if real == 0 else real
    if value_type is ValueType.INTEGER:
        if enum_type is not None:
            if isinstance(value, enum_type):
                return int(value.value)
            if isinstance(value, bool) or not isinstance(value, int):
                raise AuthoringError(
                    f"{context}: field {field_name!r} expects {enum_type.__name__}, got {value!r}."
                )
            try:
                return int(enum_type(value).value)
            except ValueError as exc:
                allowed = ", ".join(f"{member.name}={int(member.value)}" for member in enum_type)
                raise AuthoringError(
                    f"{context}: field {field_name!r} expects {enum_type.__name__} "
                    f"({allowed}), got {value!r}."
                ) from exc
        if isinstance(value, bool) or not isinstance(value, int):
            raise AuthoringError(
                f"{context}: field {field_name!r} expects an integer, got {value!r}."
            )
        return value
    if value_type is ValueType.BOOLEAN:
        if not isinstance(value, bool):
            raise AuthoringError(
                f"{context}: field {field_name!r} expects a boolean, got {value!r}."
            )
        return value
    if value_type is ValueType.STRING:
        if not isinstance(value, str):
            raise AuthoringError(
                f"{context}: field {field_name!r} expects a string, got {value!r}."
            )
        return value
    raise AuthoringError(
        f"{context}: field {field_name!r} has unsupported value type {value_type!r}."
    )


def _hint_value_type(hint: object) -> ValueType | None:
    if hint is float:
        return ValueType.REAL
    if hint is int:
        return ValueType.INTEGER
    if hint is bool:
        return ValueType.BOOLEAN
    if hint is str:
        return ValueType.STRING
    if isinstance(hint, type) and issubclass(hint, IntEnum):
        return ValueType.INTEGER
    return None


class Message:
    """Base class for user-declared typed messages.

    Declare fields with annotations using ``float``, ``int``, ``bool``, or
    ``str`` or an integer-backed :class:`enum.IntEnum` subclass. A class
    attribute gives a field a default; annotate without a value to make it
    required::

        class Patient(Message):
            service: float
            priority: int = 1

    The schema name defaults to the class name in snake_case and can be set
    explicitly with the ``name=`` class keyword. Message classes may only
    subclass ``Message`` directly. Reserved metadata/method names cannot be
    used as fields.
    """

    message_type: ClassVar[str] = ""
    _schema: ClassVar[MessageSpec]
    _field_specs: ClassVar[tuple[FieldSpec, ...]] = ()
    _field_map: ClassVar[dict[str, FieldSpec]] = {}
    _enum_fields: ClassVar[dict[str, type[IntEnum]]] = {}

    __slots__ = ("_data", "_kernel", "_session")

    def __init_subclass__(cls, *, name: str | None = None) -> None:
        super().__init_subclass__()
        if cls.__bases__ != (Message,):
            raise AuthoringError("Message classes may only subclass Message directly.")

        raw_annotations = get_annotations(cls, eval_str=False)
        try:
            hints = get_type_hints(cls)
        except Exception as exc:
            raise AuthoringError(
                f"Cannot resolve annotations for message class {cls.__name__!r}: {exc}"
            ) from exc

        fields: list[FieldSpec] = []
        enum_fields: dict[str, type[IntEnum]] = {}
        for field_name in raw_annotations:
            hint: object = cast("object", hints.get(field_name))
            if get_origin(hint) is ClassVar:
                continue
            if _IDENTIFIER_RE.fullmatch(field_name) is None:
                raise AuthoringError(
                    f"Message {cls.__name__!r} field names must be lowercase snake_case, "
                    f"got {field_name!r}."
                )
            if field_name.startswith("_") or field_name in _RESERVED_FIELDS:
                raise AuthoringError(f"Message {cls.__name__!r} field {field_name!r} is reserved.")
            if hasattr(Message, field_name):
                raise AuthoringError(
                    f"Message {cls.__name__!r} field {field_name!r} conflicts with a "
                    "Message attribute and is reserved."
                )
            value_type = _hint_value_type(hint)
            if value_type is None:
                raise AuthoringError(
                    f"Message {cls.__name__!r} field {field_name!r} must be annotated "
                    f"float, int, bool, str, or an IntEnum subclass, got {hint!r}."
                )
            enum_type: type[IntEnum] | None = (
                hint if isinstance(hint, type) and issubclass(hint, IntEnum) else None
            )
            if enum_type is not None:
                enum_fields[field_name] = enum_type
            raw_default = cls.__dict__.get(field_name, _MISSING)
            if raw_default is _MISSING:
                fields.append(FieldSpec(field_name, value_type))
            else:
                if raw_default is None:
                    raise AuthoringError(
                        f"Message {cls.__name__!r} field {field_name!r} cannot default to "
                        "None; omit the default for a required field."
                    )
                default = _coerce_typed_value(
                    value_type,
                    raw_default,
                    context=f"Message {cls.__name__!r} default",
                    field_name=field_name,
                    enum_type=enum_type,
                )
                fields.append(FieldSpec(field_name, value_type, default=default))

        type_name = _snake_case(cls.__name__) if name is None else name
        if _IDENTIFIER_RE.fullmatch(type_name) is None:
            raise AuthoringError(
                f"Message type name must be a lowercase snake_case identifier, got {type_name!r}."
            )

        for field in fields:
            if field.name in cls.__dict__:
                delattr(cls, field.name)

        schema = MessageSpec(
            type_name,
            fields=tuple(fields),
            description=(cls.__doc__ or "").strip(),
        )
        cls.message_type = type_name
        cls._schema = schema
        cls._field_specs = tuple(fields)
        cls._field_map = {field.name: field for field in fields}
        cls._enum_fields = enum_fields

    def __init__(self, **values: object) -> None:
        message_cls = type(self)
        if message_cls is Message:
            raise AuthoringError("Message is a base class and cannot be instantiated directly.")
        data = self._normalize_values(values)
        object.__setattr__(self, "_kernel", None)
        object.__setattr__(self, "_data", data)
        object.__setattr__(self, "_session", None)

    @classmethod
    def message_schema(cls) -> MessageSpec:
        """Return the schema derived from this message class."""
        if cls is Message:
            raise AuthoringError("Message is a base class and has no schema.")
        return cls._schema

    @classmethod
    def _normalize_values(cls, values: Mapping[str, object]) -> dict[str, SpecScalar]:
        field_map = cls._field_map
        unknown = sorted(set(values) - set(field_map))
        if unknown:
            names = ", ".join(repr(name) for name in unknown)
            raise AuthoringError(f"{cls.__name__} has no field(s): {names}.")
        data: dict[str, SpecScalar] = {}
        for field in cls._field_specs:
            if field.name in values:
                raw_value = values[field.name]
            elif field.default is not None:
                raw_value = field.default
            else:
                raise AuthoringError(f"{cls.__name__} is missing required field {field.name!r}.")
            data[field.name] = _coerce_typed_value(
                field.value_type,
                raw_value,
                context=cls.__name__,
                field_name=field.name,
                enum_type=cls._enum_fields.get(field.name),
            )
        return data

    def __getitem__(self, field_name: str) -> SpecScalar:
        if field_name not in type(self)._field_map:
            raise KeyError(f"{type(self).__name__} has no field {field_name!r}.")
        value = self.__getattr__(field_name)
        return cast("SpecScalar", value)

    def __setitem__(self, field_name: str, value: object) -> None:
        if field_name not in type(self)._field_map:
            raise AuthoringError(f"{type(self).__name__} has no field {field_name!r}.")
        self.__setattr__(field_name, value)

    def __getattr__(self, name: str) -> object:
        if name in type(self)._field_map:
            kernel = object.__getattribute__(self, "_kernel")
            if kernel is not None:
                value: object = kernel[name]
            else:
                data = object.__getattribute__(self, "_data")
                if data is None:  # pragma: no cover - defensive invariant
                    raise AttributeError(name)
                value = data[name]
            enum_type = type(self)._enum_fields.get(name)
            if enum_type is not None:
                return enum_type(cast("int", value))
            return value
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def __setattr__(self, name: str, value: object) -> None:
        if name in type(self)._field_map:
            field = type(self)._field_map[name]
            enum_type = type(self)._enum_fields.get(name)
            normalized = value
            if enum_type is not None:
                normalized = _coerce_typed_value(
                    field.value_type,
                    value,
                    context=type(self).__name__,
                    field_name=name,
                    enum_type=enum_type,
                )
            kernel = object.__getattribute__(self, "_kernel")
            if kernel is not None:
                try:
                    kernel.set_field(name, normalized)
                except MessageValidationError as exc:
                    raise AuthoringError(str(exc)) from exc
                return
            data = object.__getattribute__(self, "_data")
            if data is None:  # pragma: no cover - defensive invariant
                raise AuthoringError("Message has no payload data.")
            data[name] = _coerce_typed_value(
                field.value_type,
                normalized,
                context=type(self).__name__,
                field_name=name,
                enum_type=enum_type,
            )
            return
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        raise AttributeError(
            f"{type(self).__name__} has no field {name!r}; cannot set arbitrary attributes."
        )

    def _require_kernel(self) -> KernelMessage:
        kernel = object.__getattribute__(self, "_kernel")
        if kernel is None:
            raise AuthoringError(
                "Message template is not attached to a simulation run; create it in a "
                "callback with ctx.create(...) before using metadata or sending it."
            )
        return kernel

    @property
    def payload(self) -> dict[str, SpecScalar]:
        """Return a copy of the payload for a template or live message."""
        kernel = object.__getattribute__(self, "_kernel")
        if kernel is not None:
            return kernel.payload
        data = object.__getattribute__(self, "_data")
        return {} if data is None else dict(data)

    @property
    def id(self) -> int:
        """Runtime message identity (live messages only)."""
        return self._require_kernel().id

    @property
    def root_id(self) -> int:
        """Runtime lineage root identity (live messages only)."""
        return self._require_kernel().root_id

    @property
    def parent_id(self) -> int | None:
        """Runtime parent identity for copies (live messages only)."""
        return self._require_kernel().parent_id

    @property
    def copy_index(self) -> int | None:
        """Runtime zero-based copy index (live messages only)."""
        return self._require_kernel().copy_index

    @property
    def created_at(self) -> float:
        """Runtime creation time (live messages only)."""
        return self._require_kernel().created_at

    @property
    def entered_at(self) -> float | None:
        """Runtime most recent list-entry time (live messages only)."""
        return self._require_kernel().entered_at

    @property
    def exited_at(self) -> float | None:
        """Runtime most recent list-exit time (live messages only)."""
        return self._require_kernel().exited_at

    def __repr__(self) -> str:
        kernel = object.__getattribute__(self, "_kernel")
        payload = self.payload
        if kernel is not None:
            fields = ", ".join(f"{name}={value!r}" for name, value in payload.items())
            return f"{type(self).__name__}(id={kernel.id}, {fields})"
        fields = ", ".join(f"{name}={value!r}" for name, value in payload.items())
        return f"{type(self).__name__}({fields})"


def wrap_kernel_message[MessageT: Message](
    message_cls: type[MessageT],
    kernel_message: KernelMessage,
    session_token: object,
) -> MessageT:
    """Create a live typed view for a kernel message (engine helper)."""
    view = object.__new__(message_cls)
    object.__setattr__(view, "_kernel", kernel_message)
    object.__setattr__(view, "_data", None)
    object.__setattr__(view, "_session", session_token)
    return view


def live_kernel_message(message: Message, session_token: object) -> KernelMessage:
    """Return the kernel message behind a live view in this run (engine helper)."""
    kernel = object.__getattribute__(message, "_kernel")
    if kernel is None:
        raise AuthoringError(
            "This message is a template, not a live message in the current run. "
            "Create it with ctx.create(...) or route a received message."
        )
    if object.__getattribute__(message, "_session") is not session_token:
        raise AuthoringError("This message belongs to a different simulation run.")
    return cast("KernelMessage", kernel)


def is_live_message(message: Message) -> bool:
    """Return whether a message is a live view attached to a run (engine helper)."""
    return object.__getattribute__(message, "_kernel") is not None
