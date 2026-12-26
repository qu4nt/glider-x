"""Integer-backed enumeration values for GLIDER-X models.

The :class:`Enum` base class is an :class:`enum.IntEnum`: members compare and
interoperate with integers, serialize as their integer values, and can be used
directly as typed message fields and integer array indexes. Standard-library
``IntEnum`` subclasses are also accepted by the authoring layer.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Self


class Enum(IntEnum):
    """Base class for integer-backed GLIDER-X enumerations."""

    @classmethod
    def names(cls) -> tuple[str, ...]:
        """Return member names in declaration order."""
        return tuple(cls.__members__)

    @classmethod
    def values(cls) -> tuple[int, ...]:
        """Return integer member values in declaration order."""
        return tuple(int(member.value) for member in cls)

    @classmethod
    def from_name(cls, name: str) -> Self:
        """Return the member named ``name``, raising ``KeyError`` when absent."""
        try:
            return cls[name]
        except KeyError as exc:
            raise KeyError(f"{cls.__name__} has no member {name!r}.") from exc

    @classmethod
    def from_value(cls, value: int) -> Self:
        """Return the member with integer ``value``, raising ``ValueError`` when absent."""
        return cls(value)


__all__ = ["Enum"]
