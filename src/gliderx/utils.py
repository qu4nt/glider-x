"""Small reusable utilities shared by the authoring layer."""

from __future__ import annotations

import math

from gliderx.errors import AuthoringError


def finite_number(value: object, *, name: str) -> float:
    """Validate ``value`` as a finite real number and return it as a float.

    Booleans, non-numeric values, NaN, and infinities are rejected with an
    :class:`~gliderx.errors.AuthoringError`. Negative zero is normalised to
    ``0.0``.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AuthoringError(f"{name} must be a finite number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise AuthoringError(f"{name} must be a finite number, got {value!r}.")
    return 0.0 if result == 0 else result


__all__ = ["finite_number"]
