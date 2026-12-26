"""Helpers for multivariate discrete frequency distributions (legacy ``RAND``)."""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from typing import cast

from gliderx.arrays import Array
from gliderx.errors import AuthoringError
from gliderx.kernel.errors import DistributionParameterError
from gliderx.kernel.random import normalize_multivariate_inputs


def _is_sequence(value: object) -> bool:
    return not isinstance(value, (str, bytes, bytearray, Mapping)) and isinstance(value, Sequence)


def _flatten_weights(value: object, *, path: str) -> tuple[list[object], tuple[int, ...]]:
    if not _is_sequence(value):
        raise AuthoringError(f"{path} must be a non-empty nested sequence of probability weights.")
    sequence = cast("Sequence[object]", value)
    if not sequence:
        raise AuthoringError(f"{path} must not be empty.")
    if not _is_sequence(sequence[0]):
        flat: list[object] = []
        for index, item in enumerate(sequence):
            if _is_sequence(item):
                raise AuthoringError(
                    f"{path}[{index}] mixes scalar and nested table entries; "
                    "the frequency table must be rectangular."
                )
            flat.append(item)
        return flat, (len(sequence),)

    shape: tuple[int, ...] | None = None
    flattened: list[object] = []
    for index, item in enumerate(sequence):
        child_flat, child_shape = _flatten_weights(item, path=f"{path}[{index}]")
        if shape is None:
            shape = child_shape
        elif child_shape != shape:
            raise AuthoringError(
                f"{path}: ragged frequency table; entry {index} has dimensions "
                f"{child_shape}, expected {shape}."
            )
        flattened.extend(child_flat)
    return flattened, (len(sequence), *(shape or ()))


def flatten_frequency_table(
    weights: object,
    values: Sequence[Sequence[object]],
) -> tuple[tuple[tuple[object, ...], ...], tuple[float, ...]]:
    """Flatten a legacy n-dimensional frequency table into outcomes and weights.

    Args:
        weights: Rectangular nested sequence (or :class:`~gliderx.arrays.Array`)
            of non-negative cell weights. Dimensions correspond to variables.
        values: One sequence of possible values per table dimension, each with
            length equal to that dimension's size.

    Returns:
        ``(outcomes, flat_weights)`` suitable for
        :class:`~gliderx.distributions.Distribution` with name
        ``"multivariate_discrete"`` or :meth:`RandomStream.multivariate_discrete`.
        Rows are emitted in row-major table order; zero-weight cells are kept.

    Raises:
        AuthoringError: If the table is ragged, dimensions do not match, or the
            combined distribution is invalid.
    """
    if isinstance(weights, Array):
        nested_weights: object = weights.to_nested()
    else:
        nested_weights = weights
    flat_weights, shape = _flatten_weights(nested_weights, path="weights")
    if not _is_sequence(values):
        raise AuthoringError(
            "values must provide one sequence of scalar values per table dimension."
        )
    raw_values = list(cast("Sequence[object]", values))
    if len(raw_values) != len(shape):
        raise AuthoringError(
            f"values must have {len(shape)} dimension sequence(s) to match "
            f"the {len(shape)}-dimensional weight table, got {len(raw_values)}."
        )
    axis_values: list[tuple[object, ...]] = []
    for axis, raw_axis_values in enumerate(raw_values):
        if not _is_sequence(raw_axis_values):
            raise AuthoringError(
                f"values[{axis}] must be a sequence of scalar values, got {raw_axis_values!r}."
            )
        axis_sequence = cast("Sequence[object]", raw_axis_values)
        if len(axis_sequence) != shape[axis]:
            raise AuthoringError(
                f"values[{axis}] has length {len(axis_sequence)}, expected {shape[axis]} "
                "to match the frequency table dimension."
            )
        axis_values.append(tuple(axis_sequence))

    outcomes = [
        tuple(axis_values[axis][index] for axis, index in enumerate(indices))
        for indices in itertools.product(*(range(size) for size in shape))
    ]
    try:
        return normalize_multivariate_inputs(outcomes, flat_weights)
    except DistributionParameterError as exc:
        raise AuthoringError(f"frequency table: {exc}") from exc


__all__ = ["flatten_frequency_table"]
