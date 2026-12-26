"""Tests for declarative distribution specifications and sampling."""

from __future__ import annotations

import pytest

import gliderx as gx
from gliderx import AuthoringError
from gliderx.distributions import (
    Distribution,
    coerce_distribution,
    positive_gaussian,
    positive_normal,
    sample,
)
from gliderx.kernel import DistributionParameterError, RandomStreams


def test_distribution_name_parameters_and_aliases() -> None:
    exponential = Distribution("exponential", mean=4)
    assert exponential.name == "exponential"
    assert dict(exponential.parameters) == {"mean": 4.0}
    assert repr(exponential) == "Distribution('exponential', mean=4.0)"
    assert exponential == Distribution("exponential", {"mean": 4.0})
    assert hash(exponential) == hash(Distribution("exponential", mean=4.0))

    uniform = Distribution("uniform", {"low": 0, "high": 2})
    assert dict(uniform.parameters) == {"low": 0.0, "high": 2.0}
    assert dict(Distribution("uniform").parameters) == {"low": 0.0, "high": 1.0}

    positive = Distribution("positive_gaussian", mean=3.8, std_dev=0.8)
    assert positive.name == "positive_normal"
    assert positive == Distribution("positive_normal", mean=3.8, std_dev=0.8)
    assert dict(Distribution("normal").parameters) == {"mean": 0.0, "std_dev": 1.0}
    assert dict(Distribution("exponential").parameters) == {"mean": 1.0}
    assert dict(Distribution("uniform_int", low=1, high=6).parameters) == {
        "low": 1,
        "high": 6,
    }
    assert dict(Distribution("triangular", low=1, mode=2, high=3).parameters) == {
        "low": 1.0,
        "mode": 2.0,
        "high": 3.0,
    }
    assert dict(Distribution("bernoulli", probability=0.25).parameters) == {"probability": 0.25}

    with pytest.raises(TypeError):
        exponential.parameters["mean"] = 5.0  # type: ignore[index]


def test_distribution_validation_errors_are_clear() -> None:
    cases: list[tuple[object, str]] = [
        (("Not-Valid", {}), "snake_case"),
        (("unknown", {}), "Unsupported distribution"),
        (("exponential", {"mean": -1}), "exponential.mean must be non-negative"),
        (("exponential", {"mean": True}), "exponential.mean must be a finite number"),
        (("exponential", {"median": 1}), "has no parameter"),
        (("normal", {"std_dev": -0.1}), "normal.std_dev must be non-negative"),
        (("positive_normal", {"mean": 0, "std_dev": 0}), "positive mean"),
        (("uniform", {"low": 2, "high": 1}), "uniform.low must not exceed"),
        (("uniform", {"low": float("nan")}), "uniform.low must be a finite number"),
        (("uniform_int", {"low": 1}), "requires parameter 'high'"),
        (("uniform_int", {"low": 1.5, "high": 2}), "uniform_int.low must be an integer"),
        (("uniform_int", {"low": True, "high": 2}), "uniform_int.low must be an integer"),
        (("uniform_int", {"low": 0, "high": 1 << 53}), "uniform_int range"),
        (("uniform_int", {"low": 5, "high": 1}), "uniform_int.low must not exceed"),
        (("triangular", {"low": 2, "mode": 1, "high": 3}), "low <= mode <= high"),
        (("triangular", {"low": 1, "mode": 2}), "requires parameter 'high'"),
        (("bernoulli", {"probability": 1.1}), "between 0 and 1"),
        (("bernoulli", {}), "requires parameter 'probability'"),
    ]
    for args, message in cases:
        name, parameters = args
        with pytest.raises(AuthoringError, match=message):
            Distribution(name, parameters)  # type: ignore[arg-type]

    with pytest.raises(AuthoringError, match="not both"):
        Distribution("exponential", {"mean": 1}, mean=2)
    with pytest.raises(AuthoringError, match="must be a mapping"):
        Distribution("exponential", [1, 2])  # type: ignore[arg-type]
    with pytest.raises(AuthoringError, match="parameter names must be strings"):
        Distribution("exponential", {1: 2})  # type: ignore[arg-type]


def test_distribution_coercion_accepts_names_tuples_and_objects() -> None:
    original = Distribution("exponential", mean=2)
    assert coerce_distribution(original, label="x") is original
    assert coerce_distribution("exponential", label="x") == Distribution("exponential", mean=1)
    assert coerce_distribution(("exponential", {"mean": 2}), label="x") == original

    for invalid in (42, ("exponential",), ("exponential", [1]), object()):
        with pytest.raises(AuthoringError, match="x must be a Distribution"):
            coerce_distribution(invalid, label="x")
    with pytest.raises(AuthoringError, match="x: Unsupported distribution"):
        coerce_distribution("missing", label="x")
    with pytest.raises(AuthoringError, match="x:"):
        coerce_distribution(("exponential", {1: 2}), label="x")


def test_distribution_samples_match_stream_methods() -> None:
    distributions = (
        Distribution("uniform", low=-1, high=2),
        Distribution("uniform_int", low=1, high=6),
        Distribution("exponential", mean=2.5),
        Distribution("normal", mean=3, std_dev=0.5),
        Distribution("triangular", low=1, mode=2, high=4),
        Distribution("bernoulli", probability=0.3),
    )
    direct_methods = ("uniform", "uniform_int", "exponential", "normal", "triangular", "bernoulli")
    for distribution, method in zip(distributions, direct_methods, strict=True):
        left_stream = RandomStreams(42).stream("dist.sample")
        right_stream = RandomStreams(42).stream("dist.sample")
        expected = getattr(right_stream, method)(**distribution.parameters)
        assert distribution.sample(left_stream) == expected
        assert sample(RandomStreams(42).stream("dist.sample"), distribution) == expected


def test_positive_gaussian_sampling_is_positive_reproducible_and_exact() -> None:
    assert positive_gaussian is positive_normal
    stream = RandomStreams(2026).stream("positive.normal")
    values = [positive_normal(stream, 0.5, 1.0) for _ in range(2000)]
    assert all(value > 0.0 for value in values)
    assert sum(values) / len(values) == pytest.approx(1.009, abs=0.08)

    left = RandomStreams(7).stream("positive.normal")
    right = RandomStreams(7).stream("positive.normal")
    assert [positive_normal(left, 3.8, 0.8) for _ in range(10)] == [
        positive_normal(right, 3.8, 0.8) for _ in range(10)
    ]

    via_distribution = Distribution("positive_normal", mean=1.5, std_dev=0.5)
    left_again = RandomStreams(7).stream("positive.normal")
    right_again = RandomStreams(7).stream("positive.normal")
    assert [sample(left_again, via_distribution) for _ in range(10)] == [
        positive_normal(right_again, 1.5, 0.5) for _ in range(10)
    ]
    assert positive_normal(RandomStreams(1).stream("x"), 3.5, 0.0) == 3.5

    for mean, std_dev, message in (
        (float("nan"), 1.0, "finite"),
        (0.0, -1.0, "non-negative"),
        (0.0, 0.0, "positive mean"),
        (True, 1.0, "finite"),
    ):
        with pytest.raises(DistributionParameterError, match=message):
            positive_normal(RandomStreams(1).stream("x"), mean, std_dev)


def test_top_level_distribution_exports() -> None:
    assert gx.Distribution is Distribution
    assert gx.finite_number is not None
    assert hasattr(gx, "Positive")
    assert hasattr(gx, "NonNegative")
    assert callable(gx.parameters)
