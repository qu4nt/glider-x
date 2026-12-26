"""Tests for the extended probability distributions on seeded random streams."""

from __future__ import annotations

import math
from enum import IntEnum, StrEnum
from typing import Any, cast

import pytest

from gliderx.kernel import DistributionParameterError, RandomStreams


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _sample_variance(values: list[float]) -> float:
    average = _mean(values)
    return sum((value - average) ** 2 for value in values) / (len(values) - 1)


def _first_uniforms(seed: int, key: str, count: int = 3) -> tuple[float, ...]:
    stream = RandomStreams(seed).stream(key)
    return tuple(stream.uniform() for _ in range(count))


@pytest.mark.parametrize(
    ("method", "args", "message"),
    [
        ("gamma", (0.0,), "gamma shape must be positive"),
        ("gamma", (-1.0,), "gamma shape must be positive"),
        ("gamma", (True,), "gamma shape must be a finite real number"),
        ("gamma", (float("nan"),), "gamma shape must be a finite real number"),
        ("gamma", (float("inf"),), "gamma shape must be a finite real number"),
        ("gamma", (1.0, -0.1), "gamma scale must be non-negative"),
        ("gamma", (1.0, True), "gamma scale must be a finite real number"),
        ("gamma", (1.0, float("nan")), "gamma scale must be a finite real number"),
        ("erlang", (0,), "erlang shape must be a positive integer"),
        ("erlang", (-2,), "erlang shape must be a positive integer"),
        ("erlang", (1.5,), "erlang shape must be an integer"),
        ("erlang", (True,), "erlang shape must be an integer"),
        ("erlang", (2, -1.0), "erlang scale must be non-negative"),
        ("erlang", (2, float("inf")), "erlang scale must be a finite real number"),
        ("beta", (0.0, 1.0), "beta alpha must be positive"),
        ("beta", (1.0, 0.0), "beta beta must be positive"),
        ("beta", (-1.0, 1.0), "beta alpha must be positive"),
        ("beta", (float("inf"), 1.0), "beta alpha must be a finite real number"),
        ("beta", (True, 1.0), "beta alpha must be a finite real number"),
        ("binomial", (-1, 0.5), "binomial trials must be a non-negative integer"),
        ("binomial", (1.5, 0.5), "binomial trials must be an integer"),
        ("binomial", (True, 0.5), "binomial trials must be an integer"),
        ("binomial", (2, -0.01), "binomial probability must be between 0 and 1"),
        ("binomial", (2, 1.01), "binomial probability must be between 0 and 1"),
        ("binomial", (2, float("nan")), "binomial probability must be a finite real number"),
        ("binomial", (2, True), "binomial probability must be a finite real number"),
        ("poisson", (-0.1,), "poisson mean must be non-negative"),
        ("poisson", (float("nan"),), "poisson mean must be a finite real number"),
        ("poisson", (float("inf"),), "poisson mean must be a finite real number"),
        ("poisson", (True,), "poisson mean must be a finite real number"),
        ("lognormal", (0.0, 1.0), "lognormal mean must be positive"),
        ("lognormal", (-1.0, 1.0), "lognormal mean must be positive"),
        ("lognormal", (float("nan"), 1.0), "lognormal mean must be a finite real number"),
        ("lognormal", (1.0, -0.1), "lognormal std_dev must be non-negative"),
        ("lognormal", (1.0, float("inf")), "lognormal std_dev must be a finite real number"),
        ("lognormal", (1.0, True), "lognormal std_dev must be a finite real number"),
        ("weibull", (0.0,), "weibull shape must be positive"),
        ("weibull", (-1.0,), "weibull shape must be positive"),
        ("weibull", (True,), "weibull shape must be a finite real number"),
        ("weibull", (1.0, -0.1), "weibull scale must be non-negative"),
        ("weibull", (1.0, float("nan")), "weibull scale must be a finite real number"),
    ],
)
def test_extended_distribution_parameter_validation(
    method: str, args: tuple[object, ...], message: str
) -> None:
    stream = RandomStreams(1).stream("validation.extended")
    with pytest.raises(DistributionParameterError, match=message):
        getattr(stream, method)(*args)


def test_extended_distributions_are_reproducible_across_streams() -> None:
    calls: tuple[tuple[str, tuple[object, ...]], ...] = (
        ("gamma", (2.5, 2.0)),
        ("gamma", (0.5, 1.0)),
        ("erlang", (4, 2.0)),
        ("beta", (2.0, 5.0)),
        ("beta", (0.5, 0.5)),
        ("binomial", (20, 0.3)),
        ("poisson", (4.0,)),
        ("lognormal", (10.0, 2.0)),
        ("weibull", (2.0, 3.0)),
    )
    for method, args in calls:
        left = RandomStreams(4242).stream("regression.extended")
        right = RandomStreams(4242).stream("regression.extended")
        different = RandomStreams(4243).stream("regression.extended")
        left_values = [getattr(left, method)(*args) for _ in range(12)]
        right_values = [getattr(right, method)(*args) for _ in range(12)]
        different_values = [getattr(different, method)(*args) for _ in range(12)]
        assert left_values == right_values
        assert left_values != different_values


def test_gamma_and_erlang_statistics() -> None:
    gamma_stream = RandomStreams(2026).stream("stats.gamma")
    gamma_values = [gamma_stream.gamma(2.5, 2.0) for _ in range(20_000)]
    assert min(gamma_values) >= 0.0
    assert _mean(gamma_values) == pytest.approx(5.0, abs=0.15)
    assert _sample_variance(gamma_values) == pytest.approx(10.0, abs=0.8)

    small_stream = RandomStreams(2026).stream("stats.gamma.small")
    small_values = [small_stream.gamma(0.5, 2.0) for _ in range(20_000)]
    assert min(small_values) >= 0.0
    assert _mean(small_values) == pytest.approx(1.0, abs=0.15)
    assert _sample_variance(small_values) == pytest.approx(2.0, abs=0.6)

    erlang_stream = RandomStreams(2026).stream("stats.erlang")
    erlang_values = [erlang_stream.erlang(4, 2.0) for _ in range(20_000)]
    assert min(erlang_values) >= 0.0
    assert _mean(erlang_values) == pytest.approx(8.0, abs=0.2)
    assert _sample_variance(erlang_values) == pytest.approx(16.0, abs=1.2)


def test_beta_statistics_bounds_and_paths() -> None:
    stream = RandomStreams(2026).stream("stats.beta")
    values = [stream.beta(2.0, 5.0) for _ in range(20_000)]
    assert all(0.0 <= value <= 1.0 for value in values)
    assert _mean(values) == pytest.approx(2.0 / 7.0, abs=0.01)
    assert _sample_variance(values) == pytest.approx(10.0 / (49.0 * 8.0), abs=0.005)

    small_stream = RandomStreams(2026).stream("stats.beta.small")
    small_values = [small_stream.beta(0.5, 0.5) for _ in range(10_000)]
    assert all(0.0 <= value <= 1.0 for value in small_values)
    assert _mean(small_values) == pytest.approx(0.5, abs=0.02)
    assert _sample_variance(small_values) == pytest.approx(0.125, abs=0.015)

    uniform_stream = RandomStreams(2026).stream("stats.beta.uniform")
    uniform_values = [uniform_stream.beta(1.0, 1.0) for _ in range(10_000)]
    assert all(0.0 <= value <= 1.0 for value in uniform_values)
    assert _mean(uniform_values) == pytest.approx(0.5, abs=0.02)
    assert _sample_variance(uniform_values) == pytest.approx(1.0 / 12.0, abs=0.01)

    tiny_stream = RandomStreams(2026).stream("stats.beta.tiny")
    assert tiny_stream.beta(1e-9, 1e-9) in (0.0, 1.0)
    assert 0.0 <= tiny_stream.beta(1e-9, 2.0) <= 1.0


def test_binomial_statistics_bounds_and_degenerates() -> None:
    stream = RandomStreams(2026).stream("stats.binomial")
    values = [stream.binomial(20, 0.3) for _ in range(10_000)]
    assert all(isinstance(value, int) and 0 <= value <= 20 for value in values)
    assert _mean([float(value) for value in values]) == pytest.approx(6.0, abs=0.15)
    assert _sample_variance([float(value) for value in values]) == pytest.approx(4.2, abs=0.35)

    assert stream.binomial(10, 0.0) == 0
    assert stream.binomial(10, 1.0) == 10
    assert stream.binomial(0, 0.5) == 0


def test_poisson_statistics_and_edges() -> None:
    stream = RandomStreams(2026).stream("stats.poisson")
    values = [stream.poisson(4.0) for _ in range(10_000)]
    assert all(isinstance(value, int) and value >= 0 for value in values)
    assert _mean([float(value) for value in values]) == pytest.approx(4.0, abs=0.15)
    assert _sample_variance([float(value) for value in values]) == pytest.approx(4.0, abs=0.3)

    assert stream.poisson(0.0) == 0
    large = RandomStreams(2026).stream("stats.poisson.large").poisson(800.0)
    assert isinstance(large, int)
    assert 600 <= large <= 1000


def test_lognormal_statistics_and_log_space_properties() -> None:
    stream = RandomStreams(2026).stream("stats.lognormal")
    values = [stream.lognormal(10.0, 2.0) for _ in range(20_000)]
    assert all(value > 0.0 for value in values)
    assert _mean(values) == pytest.approx(10.0, abs=0.2)
    assert _sample_variance(values) == pytest.approx(4.0, abs=0.6)

    sigma_squared = math.log1p((2.0 / 10.0) ** 2)
    mu = math.log(10.0) - 0.5 * sigma_squared
    logs = [math.log(value) for value in values]
    assert _mean(logs) == pytest.approx(mu, abs=0.01)
    assert _sample_variance(logs) == pytest.approx(sigma_squared, abs=0.005)

    high_spread = RandomStreams(2026).stream("stats.lognormal.spread").lognormal(1.0, 2.0)
    assert high_spread > 0.0


def test_weibull_statistics_and_cdf_property() -> None:
    stream = RandomStreams(2026).stream("stats.weibull")
    values = [stream.weibull(2.0, 3.0) for _ in range(20_000)]
    mean = 3.0 * math.gamma(1.5)
    variance = 9.0 * (math.gamma(2.0) - math.gamma(1.5) ** 2)
    assert min(values) >= 0.0
    assert _mean(values) == pytest.approx(mean, abs=0.08)
    assert _sample_variance(values) == pytest.approx(variance, abs=0.12)
    probability_below_scale = sum(value <= 3.0 for value in values) / len(values)
    assert probability_below_scale == pytest.approx(1.0 - math.exp(-1.0), abs=0.02)


def test_inverse_cdf_distributions_match_exponential_when_shape_is_one() -> None:
    for method, args in (
        ("gamma", (1.0, 2.5)),
        ("erlang", (1, 2.5)),
        ("weibull", (1.0, 2.5)),
    ):
        left = RandomStreams(77).stream("shape.one")
        right = RandomStreams(77).stream("shape.one")
        expected = [right.exponential(2.5) for _ in range(8)]
        values = [getattr(left, method)(*args) for _ in range(8)]
        assert values == expected


def test_degenerate_extended_distributions_do_not_consume_randomness() -> None:
    cases: tuple[tuple[str, tuple[object, ...], object], ...] = (
        ("gamma", (2.0, 0.0), 0.0),
        ("erlang", (3, 0.0), 0.0),
        ("weibull", (2.0, 0.0), 0.0),
        ("lognormal", (3.0, 0.0), 3.0),
        ("binomial", (5, 0.0), 0),
        ("binomial", (5, 1.0), 5),
        ("binomial", (0, 0.5), 0),
        ("poisson", (0.0,), 0),
    )
    for method, args, expected in cases:
        modified = RandomStreams(123).stream("degenerate.extended")
        assert getattr(modified, method)(*args) == expected
        assert tuple(modified.uniform() for _ in range(3)) == _first_uniforms(
            123, "degenerate.extended"
        )


def test_multivariate_discrete_is_reproducible_and_uses_one_uniform() -> None:
    outcomes = (("a", 1), ("b", 2), ("c", 3))
    weights = (1.0, 3.0, 6.0)
    probe = RandomStreams(12345).stream("multivariate.draw").uniform()
    cumulative = 0.0
    target = probe * 10.0
    expected = outcomes[-1]
    for outcome, weight in zip(outcomes, weights, strict=True):
        cumulative += weight
        if cumulative > target:
            expected = outcome
            break

    first_stream = RandomStreams(12345).stream("multivariate.draw")
    first = first_stream.multivariate_discrete(outcomes, weights)
    second = (
        RandomStreams(12345).stream("multivariate.draw").multivariate_discrete(outcomes, weights)
    )
    assert first == second == expected
    assert first_stream.uniform() == _first_uniforms(12345, "multivariate.draw", 2)[1]

    left = RandomStreams(999).stream("multivariate.draw")
    right = RandomStreams(999).stream("multivariate.draw")
    assert [left.multivariate_discrete(outcomes, weights) for _ in range(25)] == [
        right.multivariate_discrete(outcomes, weights) for _ in range(25)
    ]
    assert [left.multivariate_discrete(outcomes, weights) for _ in range(25)] != [
        RandomStreams(1000).stream("multivariate.draw").multivariate_discrete(outcomes, weights)
        for _ in range(25)
    ]

    zero_weight_stream = RandomStreams(5).stream("multivariate.zero")
    assert {
        zero_weight_stream.multivariate_discrete((("never", 0), ("always", 1)), (0.0, 5.0))
        for _ in range(50)
    } == {("always", 1)}


class _Kind(IntEnum):
    LOW = 1
    HIGH = 2


class _Label(StrEnum):
    RED = "red"
    BLUE = "blue"


def test_multivariate_discrete_preserves_scalar_types_and_empirical_weights() -> None:
    stream = RandomStreams(2026).stream("multivariate.empirical")
    outcomes = ((_Kind.LOW, _Label.RED), (_Kind.HIGH, _Label.BLUE))
    weights = (2.0, 3.0)
    counts = {outcomes[0]: 0, outcomes[1]: 0}
    draws = 20_000
    for _ in range(draws):
        result = stream.multivariate_discrete(outcomes, weights)
        assert result in counts
        counts[result] += 1
    assert counts[outcomes[0]] / draws == pytest.approx(0.4, abs=0.015)
    assert counts[outcomes[1]] / draws == pytest.approx(0.6, abs=0.015)

    bool_stream = RandomStreams(3).stream("multivariate.bool")
    assert bool_stream.multivariate_discrete(((True,), (False,)), (1.0, 1.0)) in {
        (True,),
        (False,),
    }


@pytest.mark.parametrize(
    ("outcomes", "weights", "message"),
    [
        (cast("Any", 5), [1.0], "multivariate outcomes must be an iterable"),
        (cast("Any", "ab"), [1.0], "multivariate outcomes must be an iterable"),
        (cast("Any", {"a": 1}), [1.0], "multivariate outcomes must be an iterable"),
        ([], [], "multivariate outcomes must contain at least one outcome"),
        ([cast("Any", 1)], [1.0], "multivariate outcome 0 must be an iterable"),
        ([()], [1.0], "multivariate outcome 0 must contain at least one value"),
        ([(1,), (2, 3)], [1.0, 1.0], "same dimension"),
        ([(None,)], [1.0], "finite real number, string, or boolean"),
        ([(math.nan,)], [1.0], "finite real number, string, or boolean"),
        ([(1.0,), (1.0,)], [1.0, 1.0], "repeats an earlier outcome"),
        ([(1,), (2,)], [1.0], "does not match outcomes length"),
        ([(1,), (2,)], cast("Any", 5), "multivariate weights must be an iterable"),
        ([(1,), (2,)], cast("Any", "ab"), "multivariate weights must be an iterable"),
        ([(1,), (2,)], [1.0, -1.0], "multivariate weight 1 must be a non-negative finite"),
        ([(1,), (2,)], [1.0, math.nan], "multivariate weight 1 must be a non-negative finite"),
        ([(1,), (2,)], [1.0, math.inf], "multivariate weight 1 must be a non-negative finite"),
        ([(1,), (2,)], [1.0, True], "multivariate weight 1 must be a non-negative finite"),
        ([(1,), (2,)], [0.0, 0.0], "total greater than zero"),
        ([(1,), (2,)], [1e308, 1e308], "finite total greater than zero"),
    ],
)
def test_multivariate_discrete_validation(outcomes: object, weights: object, message: str) -> None:
    stream = RandomStreams(1).stream("validation.multivariate")
    with pytest.raises(DistributionParameterError, match=message):
        stream.multivariate_discrete(cast("Any", outcomes), cast("Any", weights))
