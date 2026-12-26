"""Typed integer-indexed arrays with explicit bounds and dimensions.

Arrays are lightweight mutable model variables used by callbacks and
parameterization. Every axis has an inclusive integer range: by default axes
start at ``0`` (Pythonic indexing), while explicit ``lower`` bounds support
legacy GLIDER ``ARRAY[1..N]`` or ``ARRAY[a..b, c..d]`` declarations.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from enum import IntEnum
from typing import cast

from gliderx.errors import AuthoringError

type ArrayScalar = int | float | bool | str
type ArrayDType = type[int] | type[float] | type[bool] | type[str] | type[IntEnum]

_MISSING = object()


def _as_sequence(value: object) -> Sequence[object] | None:
    if isinstance(value, (str, bytes, bytearray)):
        return None
    if isinstance(value, Sequence):
        return cast("Sequence[object]", value)
    return None


def _positive_dimension(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise AuthoringError(f"{label} must be a positive integer, got {value!r}.")
    return value


def _coerce_shape(value: object) -> tuple[int, ...]:
    if isinstance(value, int) and not isinstance(value, bool):
        return (_positive_dimension(value, label="Array dimension"),)
    sequence = _as_sequence(value)
    if sequence is None:
        raise AuthoringError(
            f"Array shape must be a positive integer or sequence of positive integers, got {value!r}."
        )
    if not sequence:
        raise AuthoringError("Array shape must contain at least one dimension.")
    return tuple(
        _positive_dimension(item, label=f"Array dimension[{index}]")
        for index, item in enumerate(sequence)
    )


def _coerce_int_tuple(value: object, *, label: str, ndim: int) -> tuple[int, ...]:
    if isinstance(value, int) and not isinstance(value, bool):
        return (value,) * ndim
    sequence = _as_sequence(value)
    if sequence is None:
        raise AuthoringError(
            f"Array {label} must be an integer or a sequence of {ndim} integers, got {value!r}."
        )
    if len(sequence) != ndim:
        raise AuthoringError(f"Array {label} has {len(sequence)} dimension(s), expected {ndim}.")
    values: list[int] = []
    for item in sequence:
        if isinstance(item, bool) or not isinstance(item, int):
            raise AuthoringError(f"Array {label} entries must be integers, got {item!r}.")
        values.append(item)
    return tuple(values)


def _is_enum_type(value: object) -> bool:
    return isinstance(value, type) and issubclass(value, IntEnum)


def _validate_dtype(value: object) -> ArrayDType:
    if value is int or value is float or value is bool or value is str:
        return cast("ArrayDType", value)
    if _is_enum_type(value):
        return cast("ArrayDType", value)
    raise AuthoringError(
        f"Array dtype must be int, float, bool, str, or an IntEnum subclass, got {value!r}."
    )


def _coerce_enum_value(value: object, enum_type: type[IntEnum], *, label: str) -> ArrayScalar:
    if isinstance(value, enum_type):
        return cast("ArrayScalar", value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise AuthoringError(f"{label} expects {enum_type.__name__}, got {value!r}.")
    try:
        return cast("ArrayScalar", enum_type(value))
    except ValueError as exc:
        allowed = ", ".join(f"{member.name}={int(member.value)}" for member in enum_type)
        raise AuthoringError(
            f"{label} expects {enum_type.__name__} ({allowed}), got {value!r}."
        ) from exc


def _coerce_value(value: object, dtype: ArrayDType, *, label: str) -> ArrayScalar:
    if dtype is bool:
        if not isinstance(value, bool):
            raise AuthoringError(f"{label} expects a boolean, got {value!r}.")
        return value
    if dtype is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise AuthoringError(f"{label} expects an integer, got {value!r}.")
        return int(value)
    if dtype is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AuthoringError(f"{label} expects a finite real number, got {value!r}.")
        result = float(value)
        if not math.isfinite(result):
            raise AuthoringError(f"{label} expects a finite real number, got {value!r}.")
        return 0.0 if result == 0 else result
    if dtype is str:
        if not isinstance(value, str):
            raise AuthoringError(f"{label} expects a string, got {value!r}.")
        return value
    enum_type = cast("type[IntEnum]", dtype)
    return _coerce_enum_value(value, enum_type, label=label)


def _infer_dtype(values: Sequence[object]) -> ArrayDType:
    if all(isinstance(value, bool) for value in values):
        return bool
    if all(isinstance(value, str) for value in values):
        return str
    enum_types = {type(value) for value in values if isinstance(value, IntEnum)}
    if len(enum_types) == 1 and all(isinstance(value, IntEnum) for value in values):
        enum_type = next(iter(enum_types))
        return cast("ArrayDType", enum_type)
    if all(isinstance(value, int) and not isinstance(value, bool) for value in values):
        return int
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
        return float
    raise AuthoringError(
        "Array values must be homogeneous (bool, int, float, str, or one IntEnum type)."
    )


def _flatten_nested(value: object, *, path: str) -> tuple[list[object], tuple[int, ...]]:
    sequence = _as_sequence(value)
    if sequence is None:
        return [value], ()
    if not sequence:
        raise AuthoringError(f"{path}: array dimensions must be non-empty.")
    flattened: list[object] = []
    child_shape: tuple[int, ...] | None = None
    for index, item in enumerate(sequence):
        child_values, shape = _flatten_nested(item, path=f"{path}[{index}]")
        if child_shape is None:
            child_shape = shape
        elif shape != child_shape:
            raise AuthoringError(
                f"{path}: mismatched dimensions at index {index}: "
                f"expected {child_shape}, got {shape}."
            )
        flattened.extend(child_values)
    return flattened, (len(sequence), *(child_shape or ()))


class Array:
    """Mutable homogeneous array with explicit integer bounds on every axis.

    Examples:
        Pythonic 0-based::

            rates = Array([1.0, 2.0, 3.0])  # shape (3,), indexes 0..2
            grid = Array((2, 3), default=0.0)  # shape (2, 3), indexes 0..1, 0..2

        Legacy GLIDER bounds (inclusive) 1-based or 2D::

            legacy = Array((4,), default=0.0, lower=1)  # ARRAY[1..4]
            matrix = Array.from_bounds((1, 1), (7, 5), default=0.0)
    """

    __slots__ = ("_dtype", "_lower", "_shape", "_values")

    def __init__(
        self,
        content: object = _MISSING,
        *,
        default: object = _MISSING,
        shape: int | Sequence[int] | None = None,
        lower: int | Sequence[int] = 0,
        dtype: object = None,
    ) -> None:
        raw_values: list[object]
        if shape is not None:
            if content is not _MISSING:
                raise AuthoringError("Array accepts either values or shape=, not both.")
            resolved_shape = _coerce_shape(shape)
            if default is _MISSING:
                raise AuthoringError("Array with shape= requires default=...")
            raw_values = [default]
            shape_mode = True
        elif default is not _MISSING:
            if content is _MISSING:
                raise AuthoringError("Array with default= requires a shape argument.")
            resolved_shape = _coerce_shape(content)
            raw_values = [default]
            shape_mode = True
        else:
            if content is _MISSING:
                raise AuthoringError("Array requires initial values or shape/default.")
            raw_values, resolved_shape = _flatten_nested(content, path="Array")
            if not resolved_shape:
                raise AuthoringError(
                    "Array initial values must be a non-empty nested sequence; "
                    "use default=... with a shape for scalar arrays."
                )
            shape_mode = False

        resolved_dtype = _infer_dtype(raw_values) if dtype is None else _validate_dtype(dtype)
        coerced = [
            _coerce_value(value, resolved_dtype, label="Array value") for value in raw_values
        ]
        resolved_lower = _coerce_int_tuple(lower, label="lower", ndim=len(resolved_shape))

        self._shape = resolved_shape
        self._lower = resolved_lower
        self._dtype: ArrayDType = resolved_dtype
        if shape_mode:
            size = math.prod(resolved_shape)
            self._values: list[ArrayScalar] = [coerced[0]] * size
        else:
            self._values = coerced

    @classmethod
    def filled(
        cls,
        shape: int | Sequence[int],
        default: object,
        *,
        lower: int | Sequence[int] = 0,
        dtype: object = None,
    ) -> Array:
        """Create an array with ``shape`` filled with ``default``."""
        return cls(shape, default=default, lower=lower, dtype=dtype)

    @classmethod
    def from_bounds(
        cls,
        lower: int | Sequence[int],
        upper: int | Sequence[int],
        *,
        default: object = _MISSING,
        dtype: object = None,
    ) -> Array:
        """Create an array from inclusive legacy bounds (for example ``1..4``)."""
        if default is _MISSING:
            raise AuthoringError("Array.from_bounds() requires default=...")
        lower_sequence = _as_sequence(lower)
        upper_sequence = _as_sequence(upper)
        lower_values = (
            (lower,)
            if isinstance(lower, int) and not isinstance(lower, bool)
            else tuple(lower_sequence)
            if lower_sequence is not None
            else None
        )
        upper_values = (
            (upper,)
            if isinstance(upper, int) and not isinstance(upper, bool)
            else tuple(upper_sequence)
            if upper_sequence is not None
            else None
        )
        if lower_values is None or upper_values is None:
            raise AuthoringError("Array bounds must be integers or sequences of integers.")
        if len(lower_values) != len(upper_values):
            raise AuthoringError(
                f"Array bounds have mismatched dimensions: lower has {len(lower_values)}, "
                f"upper has {len(upper_values)}."
            )
        resolved_lower: list[int] = []
        shape: list[int] = []
        for index, (low_raw, high_raw) in enumerate(zip(lower_values, upper_values, strict=True)):
            if isinstance(low_raw, bool) or not isinstance(low_raw, int):
                raise AuthoringError(
                    f"Array lower bound[{index}] must be an integer, got {low_raw!r}."
                )
            if isinstance(high_raw, bool) or not isinstance(high_raw, int):
                raise AuthoringError(
                    f"Array upper bound[{index}] must be an integer, got {high_raw!r}."
                )
            if low_raw > high_raw:
                raise AuthoringError(
                    f"Array lower bound {low_raw} exceeds upper bound {high_raw} on axis {index}."
                )
            resolved_lower.append(low_raw)
            shape.append(high_raw - low_raw + 1)
        return cls(
            tuple(shape),
            default=default,
            lower=tuple(resolved_lower),
            dtype=dtype,
        )

    @classmethod
    def for_enum(
        cls,
        enum_type: type[IntEnum],
        *,
        default: object = _MISSING,
        dtype: object = None,
    ) -> Array:
        """Create an array indexed by a contiguous IntEnum's integer values."""
        if default is _MISSING:
            raise AuthoringError("Array.for_enum() requires default=...")
        if not _is_enum_type(enum_type):
            raise AuthoringError(
                f"Array.for_enum() requires an IntEnum subclass, got {enum_type!r}."
            )
        values = sorted(int(member.value) for member in enum_type)
        if not values:
            raise AuthoringError("Array.for_enum() requires a non-empty enumeration.")
        if values != list(range(values[0], values[0] + len(values))):
            raise AuthoringError(
                f"Array.for_enum() requires contiguous integer values, got {values!r}."
            )
        return cls(
            len(values),
            default=default,
            lower=values[0],
            dtype=dtype,
        )

    @property
    def shape(self) -> tuple[int, ...]:
        """Number of positions along each axis."""
        return self._shape

    @property
    def lower(self) -> tuple[int, ...]:
        """Inclusive lower bound on each axis."""
        return self._lower

    @property
    def upper(self) -> tuple[int, ...]:
        """Inclusive upper bound on each axis."""
        return tuple(low + size - 1 for low, size in zip(self._lower, self._shape, strict=True))

    @property
    def ndim(self) -> int:
        """Number of dimensions."""
        return len(self._shape)

    @property
    def size(self) -> int:
        """Total number of elements."""
        return len(self._values)

    @property
    def dtype(self) -> ArrayDType:
        """Scalar type stored in the array."""
        return self._dtype

    @property
    def values(self) -> tuple[ArrayScalar, ...]:
        """Flat row-major values."""
        return tuple(self._values)

    def _coordinates(self, index: object) -> tuple[int, ...]:
        if self.ndim == 1:
            if isinstance(index, tuple):
                items = cast("tuple[object, ...]", index)
                if len(items) != 1:
                    raise IndexError(f"Array of dimension 1 expects one index, got {len(items)}.")
                raw_indices: tuple[object, ...] = (items[0],)
            else:
                raw_indices = (index,)
        else:
            if not isinstance(index, tuple):
                raise IndexError(
                    f"Array of dimension {self.ndim} expects a tuple of {self.ndim} indexes."
                )
            raw_indices = cast("tuple[object, ...]", index)
            if len(raw_indices) != self.ndim:
                raise IndexError(
                    f"Array of dimension {self.ndim} expects {self.ndim} indexes, "
                    f"got {len(raw_indices)}."
                )
        coordinates: list[int] = []
        for axis, raw_item in enumerate(raw_indices):
            raw: object = raw_item
            if isinstance(raw, IntEnum):
                raw = int(raw.value)
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise IndexError(f"Array index on axis {axis} must be an integer, got {raw!r}.")
            low = self._lower[axis]
            high = low + self._shape[axis] - 1
            if raw < low or raw > high:
                raise IndexError(
                    f"Array index {raw} out of bounds on axis {axis} (valid range {low}..{high})."
                )
            coordinates.append(raw - low)
        return tuple(coordinates)

    def _offset(self, coordinates: tuple[int, ...]) -> int:
        offset = 0
        for coordinate, size in zip(coordinates, self._shape, strict=True):
            offset = offset * size + coordinate
        return offset

    def __getitem__(self, index: object) -> ArrayScalar:
        return self._values[self._offset(self._coordinates(index))]

    def __setitem__(self, index: object, value: object) -> None:
        offset = self._offset(self._coordinates(index))
        self._values[offset] = _coerce_value(value, self._dtype, label="Array assignment")

    def fill(self, value: object) -> None:
        """Replace every element with ``value`` after dtype validation."""
        coerced = _coerce_value(value, self._dtype, label="Array fill value")
        for offset in range(len(self._values)):
            self._values[offset] = coerced

    def to_nested(self) -> list[object]:
        """Return a nested Python list representation in row-major order."""

        def build(axis: int, start: int) -> list[object]:
            size = self._shape[axis]
            if axis == self.ndim - 1:
                return cast("list[object]", self._values[start : start + size])
            stride = math.prod(self._shape[axis + 1 :])
            return [build(axis + 1, start + offset * stride) for offset in range(size)]

        return build(0, 0)

    def copy(self) -> Array:
        """Return an independent copy of the array."""
        return Array(
            self.to_nested(),
            lower=self._lower,
            dtype=self._dtype,
        )

    def __iter__(self) -> Iterator[ArrayScalar]:
        return iter(self._values)

    def __len__(self) -> int:
        return self._shape[0]

    def __repr__(self) -> str:
        dtype_name = getattr(self._dtype, "__name__", repr(self._dtype))
        return f"Array(shape={self._shape!r}, lower={self._lower!r}, dtype={dtype_name!r})"


__all__ = ["Array", "ArrayDType", "ArrayScalar"]
