"""Tests for legacy frequency-table flattening and multivariate distributions."""

from __future__ import annotations

from collections import Counter
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Distribution
from gliderx.kernel import RandomStreams


def test_flatten_frequency_table_matches_legacy_rand_example() -> None:
    weights = [
        [[1, 3], [4, 3], [3, 1]],
        [[3, 2], [2, 1], [3, 6]],
    ]
    values = [[0.1, 0.4], [2, 5, 10], [15, 18]]
    outcomes, flat_weights = gx.flatten_frequency_table(weights, values)

    assert len(outcomes) == 12
    assert outcomes[0] == (0.1, 2, 15)
    assert outcomes[1] == (0.1, 2, 18)
    assert outcomes[2] == (0.1, 5, 15)
    assert outcomes[-1] == (0.4, 10, 18)
    assert flat_weights == (1.0, 3.0, 4.0, 3.0, 3.0, 1.0, 3.0, 2.0, 2.0, 1.0, 3.0, 6.0)
    assert sum(flat_weights) == 32.0
    assert dict(zip(outcomes, flat_weights, strict=True))[(0.1, 5.0, 15.0)] == 4.0
    assert dict(zip(outcomes, flat_weights, strict=True))[(0.4, 10.0, 18.0)] == 6.0

    distribution = gx.Distribution("multivariate_discrete", outcomes=outcomes, weights=flat_weights)
    stream = RandomStreams(2026).stream("port.rand")
    counts = Counter(distribution.sample(stream) for _ in range(32_000))
    for outcome, weight in zip(outcomes, flat_weights, strict=True):
        assert counts[outcome] / 32_000 == pytest.approx(weight / 32.0, abs=0.015)


def test_flatten_frequency_table_accepts_arrays_and_row_major_order() -> None:
    table = gx.Array([[1, 2], [3, 4]])
    values = [["a", "b"], ["x", "y"]]
    outcomes, weights = gx.flatten_frequency_table(table, values)
    assert outcomes == (("a", "x"), ("a", "y"), ("b", "x"), ("b", "y"))
    assert weights == (1.0, 2.0, 3.0, 4.0)

    distribution = Distribution("multivariate_discrete", outcomes=outcomes, weights=weights)
    stream = RandomStreams(5).stream("table.array")
    result = distribution.sample(stream)
    assert result in outcomes
    assert isinstance(result, tuple)


def test_flatten_frequency_table_validation_errors() -> None:
    cases: list[tuple[object, object, str]] = [
        (cast("Any", 5), [[1]], "nested sequence"),
        ("ab", [[1, 2]], "nested sequence"),
        ([], [[1]], "must not be empty"),
        ([1, [2]], [[1], [2]], "mixes scalar and nested"),
        ([[1], [2, 3]], [[1], [2]], "ragged frequency table"),
        ([[1, 2], [3, 4]], cast("Any", 5), "one sequence of scalar values"),
        ([[1, 2], [3, 4]], [[1, 2]], "must have 2 dimension sequence"),
        ([[1, 2], [3, 4]], cast("Any", [5, [1, 2]]), r"values\[0\] must be a sequence"),
        ([[1, 2], [3, 4]], [["a"], ["x", "y"]], r"values\[0\] has length 1"),
        ([[1, 2], [3, 4]], [["a", "a"], ["x", "y"]], "frequency table: multivariate outcome"),
        ([[-1, 2], [3, 4]], [["a", "b"], ["x", "y"]], "frequency table: multivariate weight"),
        (
            [[0, 0], [0, 0]],
            [["a", "b"], ["x", "y"]],
            "frequency table: multivariate weights require a finite total",
        ),
        (
            [[1, 2], [3, 4]],
            [[["bad"], "b"], ["x", "y"]],
            "frequency table: multivariate outcome 0 value",
        ),
    ]
    for weights, values, message in cases:
        with pytest.raises(AuthoringError, match=message):
            gx.flatten_frequency_table(weights, values)


def test_multivariate_distribution_is_reproducible_from_table() -> None:
    outcomes, weights = gx.flatten_frequency_table(
        [[[1, 3], [4, 3]], [[3, 2], [2, 1]]],
        [["a", "b"], [1, 2], [10, 20]],
    )
    distribution = gx.Distribution("multivariate_discrete", outcomes=outcomes, weights=weights)
    left_stream = RandomStreams(17).stream("table")
    right_stream = RandomStreams(17).stream("table")
    left = [distribution.sample(left_stream) for _ in range(20)]
    right = [distribution.sample(right_stream) for _ in range(20)]
    assert left == right
    different = RandomStreams(18).stream("table")
    assert [distribution.sample(different) for _ in range(20)] != left
    assert all(value in outcomes for value in left)
