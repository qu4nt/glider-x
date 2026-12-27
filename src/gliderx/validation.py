"""Reusable validation helpers and validated parameter dataclasses.

Parameters are declared with ordinary dataclass annotations. Numeric
constraints are attached with :class:`typing.Annotated`; the :func:`parameters`
decorator generates the dataclass ``__init__`` and a validating
``__post_init__`` so definitions stay declarative::

    from typing import Annotated
    import gliderx as gx


    @gx.parameters
    class Scenario:
        arrival_rate: Annotated[float, gx.Positive()] = 4.0
        noise_sd: Annotated[float, gx.NonNegative()] = 0.8
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass as stdlib_dataclass
from typing import (
    Annotated,
    cast,
    dataclass_transform,
    get_args,
    get_origin,
    get_type_hints,
    overload,
)

from gliderx.errors import AuthoringError
from gliderx.utils import finite_number


class FieldConstraint:
    """Base class for constraints attached to annotated parameter fields."""

    def validate(self, name: str, value: object) -> object:
        """Validate and normalise ``value`` for the field called ``name``."""
        raise NotImplementedError


@stdlib_dataclass(frozen=True, slots=True)
class Finite(FieldConstraint):
    """Constraint requiring any finite real number."""

    def validate(self, name: str, value: object) -> float:
        return finite_number(value, name=name)


@stdlib_dataclass(frozen=True, slots=True)
class Positive(FieldConstraint):
    """Constraint requiring a finite number strictly greater than zero."""

    def validate(self, name: str, value: object) -> float:
        number = finite_number(value, name=name)
        if number <= 0.0:
            raise AuthoringError(f"{name} must be positive, got {value!r}.")
        return number


@stdlib_dataclass(frozen=True, slots=True)
class PositiveInt(FieldConstraint):
    """Constraint requiring an integer strictly greater than zero."""

    def validate(self, name: str, value: object) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise AuthoringError(f"{name} must be an integer, got {value!r}.")
        if value <= 0:
            raise AuthoringError(f"{name} must be a positive integer, got {value!r}.")
        return value


@stdlib_dataclass(frozen=True, slots=True)
class NonNegative(FieldConstraint):
    """Constraint requiring a finite number greater than or equal to zero."""

    def validate(self, name: str, value: object) -> float:
        number = finite_number(value, name=name)
        if number < 0.0:
            raise AuthoringError(f"{name} must be non-negative, got {value!r}.")
        return 0.0 if number == 0 else number


@stdlib_dataclass(frozen=True, slots=True)
class Probability(FieldConstraint):
    """Constraint requiring a finite probability in the closed interval ``[0, 1]``."""

    def validate(self, name: str, value: object) -> float:
        number = finite_number(value, name=name)
        if not 0.0 <= number <= 1.0:
            raise AuthoringError(f"{name} must be between 0 and 1, got {value!r}.")
        return number


@stdlib_dataclass(frozen=True, slots=True)
class TupleOf(FieldConstraint):
    """Constraint requiring a fixed-length tuple validated item by item.

    Every element is validated and normalized by ``item``; item errors use the
    indexed field name (for example ``mean_wait[2]``).
    """

    length: int
    item: FieldConstraint

    def __post_init__(self) -> None:
        raw_length = cast("object", self.length)
        if isinstance(raw_length, bool) or not isinstance(raw_length, int) or raw_length <= 0:
            raise AuthoringError(f"TupleOf length must be a positive integer, got {self.length!r}.")
        raw_item = cast("object", self.item)
        if not isinstance(raw_item, FieldConstraint):
            raise AuthoringError(f"TupleOf item must be a FieldConstraint, got {self.item!r}.")

    def validate(self, name: str, value: object) -> tuple[object, ...]:
        if not isinstance(value, tuple):
            raise AuthoringError(f"{name} must be a tuple of {self.length} numbers, got {value!r}.")
        raw_values = cast("tuple[object, ...]", value)
        if len(raw_values) != self.length:
            raise AuthoringError(f"{name} must be a tuple of {self.length} numbers, got {value!r}.")
        return tuple(
            self.item.validate(f"{name}[{index}]", item)
            for index, item in enumerate(raw_values, start=1)
        )


_ExistingPostInit = Callable[[object], None]


def _constraints_by_field(cls: type[object]) -> dict[str, tuple[FieldConstraint, ...]]:
    hints = get_type_hints(cls, include_extras=True)
    constrained: dict[str, tuple[FieldConstraint, ...]] = {}
    for field_name, hint in hints.items():
        if get_origin(hint) is not Annotated:
            continue
        metadata = get_args(hint)[1:]
        constraints = tuple(item for item in metadata if isinstance(item, FieldConstraint))
        if constraints:
            constrained[field_name] = constraints
    return constrained


def _install_validation(cls: type[object]) -> None:
    constrained = _constraints_by_field(cls)
    raw_post_init = cls.__dict__.get("__post_init__")
    existing = cast("_ExistingPostInit | None", raw_post_init) if callable(raw_post_init) else None
    if not constrained and existing is None:
        return

    def __post_init__(self: object) -> None:
        for field_name, constraints in constrained.items():
            value: object = object.__getattribute__(self, field_name)
            for constraint in constraints:
                value = constraint.validate(field_name, value)
            object.__setattr__(self, field_name, value)
        if existing is not None:
            existing(self)

    setattr(cls, "__post_init__", __post_init__)  # noqa: B010 - attach generated hook


@overload
def parameters[T](
    cls: type[T],
    /,
    *,
    frozen: bool = True,
    slots: bool = True,
) -> type[T]: ...


@overload
def parameters[T](
    cls: None = None,
    /,
    *,
    frozen: bool = True,
    slots: bool = True,
) -> Callable[[type[T]], type[T]]: ...


@dataclass_transform(frozen_default=True)
def parameters[T](
    cls: type[T] | None = None,
    /,
    *,
    frozen: bool = True,
    slots: bool = True,
) -> type[T] | Callable[[type[T]], type[T]]:
    """Turn an annotated class into a validated parameter dataclass.

    Fields with :class:`typing.Annotated` constraints gain automatic
    validation in a generated ``__post_init__`` method. Existing
    ``__post_init__`` methods are preserved and run after constraint checks.
    Defaults are ``frozen=True`` and ``slots=True``.
    """

    def decorate(target: type[T]) -> type[T]:
        _install_validation(target)
        return stdlib_dataclass(target, frozen=frozen, slots=slots)

    if cls is None:
        return decorate
    return decorate(cls)


__all__ = [
    "FieldConstraint",
    "Finite",
    "NonNegative",
    "Positive",
    "PositiveInt",
    "Probability",
    "TupleOf",
    "parameters",
]
