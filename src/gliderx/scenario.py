"""Validated scenario-supplied input definitions (legacy ``INTI`` replacement).

A :class:`ScenarioInput` declares a named value, its type, default, optional
validation constraint, and description. Models attach definitions with
``model.add_input(...)``; runs resolve defaults plus scenario overrides before
execution and expose the resolved values to callbacks through
``ctx.input(name)`` / ``ctx.inputs``.
"""

from __future__ import annotations

import math
import re

from gliderx.errors import AuthoringError
from gliderx.spec.model import ParameterSpec, SpecScalar, ValueType
from gliderx.utils import finite_number
from gliderx.validation import FieldConstraint

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _input_name(value: object) -> str:
    if not isinstance(value, str) or _NAME_RE.fullmatch(value) is None:
        raise AuthoringError(
            f"Scenario input name must be a lowercase snake_case identifier, got {value!r}."
        )
    return value


def _infer_value_type(value: object) -> ValueType:
    if isinstance(value, bool):
        return ValueType.BOOLEAN
    if isinstance(value, str):
        return ValueType.STRING
    if isinstance(value, int):
        return ValueType.INTEGER
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AuthoringError(
                f"ScenarioInput default must be a finite real number, got {value!r}."
            )
        return ValueType.REAL
    raise AuthoringError(
        "ScenarioInput default must be a finite real number, integer, boolean, or string, "
        f"got {value!r}."
    )


def _coerce_value_type(value: object) -> ValueType:
    if value is float:
        return ValueType.REAL
    if value is int:
        return ValueType.INTEGER
    if value is bool:
        return ValueType.BOOLEAN
    if value is str:
        return ValueType.STRING
    if isinstance(value, ValueType):
        return value
    if isinstance(value, str):
        try:
            return ValueType(value.strip().lower())
        except ValueError:
            pass
    allowed = ", ".join(item.value for item in ValueType)
    raise AuthoringError(
        f"ScenarioInput value_type must be one of {allowed} or float/int/bool/str, got {value!r}."
    )


def _text(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise AuthoringError(f"{label} must be a string, got {value!r}.")
    return value


def _optional_constraint(value: object, *, name: str) -> FieldConstraint | None:
    if value is None:
        return None
    if not isinstance(value, FieldConstraint):
        raise AuthoringError(
            f"ScenarioInput {name!r} constraint must be a FieldConstraint "
            f"such as gx.Positive() or gx.NonNegative(), got {value!r}."
        )
    return value


def _coerce_typed(value: object, value_type: ValueType, *, label: str) -> SpecScalar:
    if value_type is ValueType.REAL:
        return finite_number(value, name=label)
    if value_type is ValueType.INTEGER:
        if isinstance(value, bool) or not isinstance(value, int):
            raise AuthoringError(f"{label} must be an integer, got {value!r}.")
        return value
    if value_type is ValueType.BOOLEAN:
        if not isinstance(value, bool):
            raise AuthoringError(f"{label} must be a boolean, got {value!r}.")
        return value
    if value_type is ValueType.STRING:
        if not isinstance(value, str):
            raise AuthoringError(f"{label} must be a string, got {value!r}.")
        return value
    raise AuthoringError(f"{label} has unsupported value type {value_type!r}.")  # pragma: no cover


class ScenarioInput:
    """Immutable validated definition of a scenario-supplied model input.

    Args:
        name: Lowercase snake_case input identifier.
        default: Default scalar value; its type is inferred unless
            ``value_type`` is given.
        value_type: Optional :class:`ValueType`, canonical type name, or Python
            scalar type (``float``, ``int``, ``bool``, ``str``).
        constraint: Optional :class:`FieldConstraint` such as ``gx.Positive()``.
        description: Human-readable description shown in reports/docs.
    """

    __slots__ = ("_constraint", "_default", "_description", "_name", "_value_type")

    def __init__(
        self,
        name: str,
        default: object,
        *,
        value_type: ValueType
        | str
        | type[float]
        | type[int]
        | type[bool]
        | type[str]
        | None = None,
        constraint: FieldConstraint | None = None,
        description: str = "",
    ) -> None:
        self._name = _input_name(name)
        self._description = _text(description, label=f"ScenarioInput {self._name!r} description")
        self._constraint = _optional_constraint(constraint, name=self._name)
        resolved_type = (
            _infer_value_type(default) if value_type is None else _coerce_value_type(value_type)
        )
        self._value_type = resolved_type
        self._default = self.validate(default)

    @property
    def name(self) -> str:
        """Scenario input identifier."""
        return self._name

    @property
    def value_type(self) -> ValueType:
        """Declared scalar type."""
        return self._value_type

    @property
    def default(self) -> SpecScalar:
        """Validated default value."""
        return self._default

    @property
    def constraint(self) -> FieldConstraint | None:
        """Optional validation constraint."""
        return self._constraint

    @property
    def description(self) -> str:
        """Human-readable description."""
        return self._description

    def validate(self, value: object) -> SpecScalar:
        """Validate and normalize a value against this input definition."""
        label = f"ScenarioInput {self._name!r}"
        normalized = _coerce_typed(value, self._value_type, label=label)
        if self._constraint is not None:
            constrained = self._constraint.validate(self._name, normalized)
            if (
                self._value_type is ValueType.INTEGER
                and isinstance(constrained, float)
                and constrained.is_integer()
            ):
                constrained = int(constrained)
            normalized = _coerce_typed(constrained, self._value_type, label=label)
        return normalized

    def parse_text(self, text: str) -> SpecScalar:
        """Parse a textual override (for CLI/configuration) and validate it."""
        raw_text = _text(text, label=f"ScenarioInput {self._name!r} textual value")
        if self._value_type is ValueType.STRING:
            raw: object = raw_text
        elif self._value_type is ValueType.INTEGER:
            try:
                raw = int(raw_text.strip())
            except ValueError as exc:
                raise AuthoringError(
                    f"ScenarioInput {self._name!r} expects an integer, got {text!r}."
                ) from exc
        elif self._value_type is ValueType.REAL:
            try:
                raw = float(raw_text.strip())
            except ValueError as exc:
                raise AuthoringError(
                    f"ScenarioInput {self._name!r} expects a real number, got {text!r}."
                ) from exc
        else:
            normalized = raw_text.strip().lower()
            if normalized == "true":
                raw = True
            elif normalized == "false":
                raw = False
            else:
                raise AuthoringError(
                    f"ScenarioInput {self._name!r} expects a boolean ('true' or 'false'), "
                    f"got {text!r}."
                )
        return self.validate(raw)

    def to_spec(self) -> ParameterSpec:
        """Return a portable :class:`~gliderx.spec.ParameterSpec` view."""
        return ParameterSpec(
            name=self._name,
            value_type=self._value_type,
            default=self._default,
            description=self._description,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ScenarioInput):
            return NotImplemented
        return (
            self._name == other._name
            and self._value_type is other._value_type
            and self._default == other._default
            and self._constraint == other._constraint
            and self._description == other._description
        )

    def __repr__(self) -> str:
        return (
            f"ScenarioInput(name={self._name!r}, value_type={self._value_type.value!r}, "
            f"default={self._default!r}, description={self._description!r})"
        )


__all__ = ["ScenarioInput"]
