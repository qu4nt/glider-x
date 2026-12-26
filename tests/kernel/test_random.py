"""Tests for seeded random streams, keying, antithetic sampling, and distributions."""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from typing import Any, cast

import numpy as np
import pytest

from gliderx.kernel import (
    RNG_ALGORITHM,
    DistributionParameterError,
    RandomConfigurationError,
    RandomStreams,
    StreamKeyError,
)
from gliderx.spec import MAX_SEED


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _sample_variance(values: list[float]) -> float:
    average = _mean(values)
    return sum((value - average) ** 2 for value in values) / (len(values) - 1)


def _worker_draw(args: tuple[int, str, int, bool]) -> tuple[float, ...]:
    seed, key, count, antithetic = args
    stream = RandomStreams(seed).stream(key, antithetic=antithetic)
    return tuple(stream.normal(3.0, 0.5) for _ in range(count))


def _draw_sequence(seed: int) -> tuple[object, ...]:
    streams = RandomStreams(seed)
    arrivals = streams.stream("arrivals.interarrival")
    service = streams.stream("clerk.service")
    return (
        arrivals.exponential(4.0),
        arrivals.normal(3.0, 0.5),
        service.uniform(-1.0, 1.0),
        service.uniform_int(1, 6),
        service.triangular(1.0, 2.0, 4.0),
        service.bernoulli(0.3),
        arrivals.uniform(),
    )


def test_fixed_seed_reproduces_identical_variates() -> None:
    first = _draw_sequence(42)
    second = _draw_sequence(42)
    different = _draw_sequence(43)

    assert first == second
    assert first != different


def test_regression_vector_for_key_derived_streams() -> None:
    stream = RandomStreams(12345).stream("regression.vector")

    values = (
        stream.exponential(2.0),
        stream.normal(10.0, 2.0),
        stream.uniform(-1.0, 1.0),
        stream.uniform_int(1, 6),
        stream.triangular(2.0, 4.0, 6.0),
        stream.bernoulli(0.25),
    )

    assert values == (
        0.4477167641891482,
        11.809890248563487,
        -0.4745049895514739,
        5,
        5.19721038903908,
        True,
    )


def test_streams_are_cached_and_report_metadata() -> None:
    streams = RandomStreams(7)
    normal = streams.stream("clerk.service")
    antithetic = streams.stream("clerk.service", antithetic=True)

    assert streams.stream("clerk.service") is normal
    assert streams.stream("clerk.service", antithetic=True) is antithetic
    assert normal is not antithetic
    assert normal.key == antithetic.key == "clerk.service"
    assert normal.antithetic is False
    assert antithetic.antithetic is True
    assert normal.algorithm == streams.algorithm == RNG_ALGORITHM == "pcg64"
    assert streams.root_seed == 7
    assert "RandomStream(key='clerk.service'" in repr(normal)
    assert "RandomStreams(root_seed=7" in repr(streams)


def test_stream_keys_are_independent_of_other_streams_and_consumption() -> None:
    baseline = RandomStreams(99)
    baseline_a = baseline.stream("clerk.service")
    baseline_a_values = [baseline_a.normal(2.0, 0.5) for _ in range(10)]
    baseline_b = baseline.stream("arrivals.interarrival")
    baseline_b_values = [baseline_b.uniform() for _ in range(5)]

    fresh = RandomStreams(99)
    fresh_b = fresh.stream("arrivals.interarrival")
    assert [fresh_b.uniform() for _ in range(5)] == baseline_b_values
    fresh_a = fresh.stream("clerk.service")
    assert [fresh_a.normal(2.0, 0.5) for _ in range(10)] == baseline_a_values

    a_first = RandomStreams(99).stream("clerk.service")
    assert [a_first.normal(2.0, 0.5) for _ in range(10)] == baseline_a_values

    other_key = RandomStreams(99).stream("pharmacy.service")
    assert [other_key.normal(2.0, 0.5) for _ in range(10)] != baseline_a_values


def test_explicit_seed_overrides_are_independent_of_root_seed() -> None:
    first = RandomStreams(1, overrides={"clerk.service": 111111})
    second = RandomStreams(MAX_SEED, overrides={"clerk.service": 111111})
    first_stream = first.stream("clerk.service")
    second_stream = second.stream("clerk.service")

    values = [first_stream.normal() for _ in range(12)]
    assert values == [second_stream.normal() for _ in range(12)]
    assert values != [RandomStreams(1).stream("clerk.service").normal() for _ in range(12)]

    ordinary_a = first.stream("arrivals.interarrival")
    ordinary_b = RandomStreams(1).stream("arrivals.interarrival")
    assert [ordinary_a.uniform() for _ in range(5)] == [ordinary_b.uniform() for _ in range(5)]

    overrides = first.overrides()
    overrides["clerk.service"] = 5
    assert first.overrides() == {"clerk.service": 111111}


def test_antithetic_uniform_and_normal_pairs_are_complementary() -> None:
    streams = RandomStreams(2026)
    normal = streams.stream("paired")
    antithetic = streams.stream("paired", antithetic=True)

    for _ in range(100):
        u = normal.uniform()
        v = antithetic.uniform()
        assert math.isclose(u + v, 1.0, rel_tol=0.0, abs_tol=1e-15)

    for _ in range(200):
        left = normal.normal(5.0, 2.0)
        right = antithetic.normal(5.0, 2.0)
        assert math.isclose(left + right, 10.0, rel_tol=0.0, abs_tol=1e-12)


def test_antithetic_pair_for_same_key_matches_inverse_transform_expectations() -> None:
    streams = RandomStreams(2026)

    normal = streams.stream("corr.normal")
    anti_normal = streams.stream("corr.normal", antithetic=True)
    normal_values = [normal.normal() for _ in range(5000)]
    anti_normal_values = [anti_normal.normal() for _ in range(5000)]
    assert statistics.correlation(normal_values, anti_normal_values) == pytest.approx(
        -1.0, abs=1e-12
    )

    uniform = streams.stream("corr.uniform")
    anti_uniform = streams.stream("corr.uniform", antithetic=True)
    uniform_values = [uniform.uniform(-2.0, 3.0) for _ in range(5000)]
    anti_uniform_values = [anti_uniform.uniform(-2.0, 3.0) for _ in range(5000)]
    assert statistics.correlation(uniform_values, anti_uniform_values) == pytest.approx(
        -1.0, abs=1e-12
    )

    exponential = streams.stream("corr.exp")
    anti_exponential = streams.stream("corr.exp", antithetic=True)
    exponential_values = [exponential.exponential(2.0) for _ in range(5000)]
    anti_exponential_values = [anti_exponential.exponential(2.0) for _ in range(5000)]
    expected = 1.0 - math.pi**2 / 6.0
    assert statistics.correlation(exponential_values, anti_exponential_values) == pytest.approx(
        expected, abs=0.05
    )


def test_antithetic_override_pair_uses_the_same_override_seed() -> None:
    streams = RandomStreams(999, overrides={"clerk.service": 12345})
    normal = streams.stream("clerk.service")
    antithetic = streams.stream("clerk.service", antithetic=True)

    normal_values = [normal.uniform() for _ in range(5)]
    antithetic_values = [antithetic.uniform() for _ in range(5)]
    assert normal_values == [1.0 - value for value in antithetic_values]


def test_exponential_distribution_statistics() -> None:
    stream = RandomStreams(2026, overrides={"test.exp": 101}).stream("test.exp")
    values = [stream.exponential(3.5) for _ in range(20_000)]

    assert min(values) >= 0.0
    assert _mean(values) == pytest.approx(3.5, abs=0.15)
    assert _sample_variance(values) == pytest.approx(3.5**2, abs=0.6)


def test_normal_distribution_statistics() -> None:
    stream = RandomStreams(2026).stream("test.normal")
    values = [stream.normal(10.0, 2.0) for _ in range(20_000)]

    assert _mean(values) == pytest.approx(10.0, abs=0.08)
    assert math.sqrt(_sample_variance(values)) == pytest.approx(2.0, abs=0.06)


def test_uniform_distribution_statistics_and_bounds() -> None:
    stream = RandomStreams(2026).stream("test.uniform")
    values = [stream.uniform(-2.0, 6.0) for _ in range(20_000)]

    assert min(values) >= -2.0
    assert max(values) <= 6.0
    assert _mean(values) == pytest.approx(2.0, abs=0.08)
    assert _sample_variance(values) == pytest.approx(64.0 / 12.0, abs=0.25)


def test_uniform_int_distribution_statistics() -> None:
    stream = RandomStreams(2026).stream("test.uniform_int")
    values = [stream.uniform_int(1, 6) for _ in range(12_000)]

    counts = Counter(values)
    assert set(counts) == {1, 2, 3, 4, 5, 6}
    assert all(1850 <= count <= 2150 for count in counts.values())
    assert _mean([float(value) for value in values]) == pytest.approx(3.5, abs=0.08)
    assert stream.uniform_int(7, 7) == 7


def test_triangular_distribution_statistics_and_bounds() -> None:
    stream = RandomStreams(2026).stream("test.triangular")
    values = [stream.triangular(2.0, 4.0, 10.0) for _ in range(20_000)]

    assert min(values) >= 2.0
    assert max(values) <= 10.0
    assert _mean(values) == pytest.approx((2.0 + 4.0 + 10.0) / 3.0, abs=0.08)
    assert stream.triangular(3.5, 3.5, 3.5) == 3.5


def test_bernoulli_distribution_statistics_and_edges() -> None:
    stream = RandomStreams(2026).stream("test.bernoulli")
    values = [stream.bernoulli(0.3) for _ in range(20_000)]

    assert all(isinstance(value, bool) for value in values)
    assert _mean([float(value) for value in values]) == pytest.approx(0.3, abs=0.02)
    assert stream.bernoulli(0.0) is False
    assert stream.bernoulli(1.0) is True


def test_degenerate_distributions_return_constants() -> None:
    stream = RandomStreams(1).stream("degenerate")
    assert stream.exponential(0.0) == 0.0
    assert stream.normal(4.0, 0.0) == 4.0
    assert stream.uniform(2.0, 2.0) == 2.0
    assert stream.triangular(2.0, 2.0, 2.0) == 2.0


@pytest.mark.parametrize(
    ("method", "args", "message"),
    [
        ("exponential", (-0.1,), "exponential mean"),
        ("exponential", (True,), "exponential mean"),
        ("exponential", (float("nan"),), "exponential mean"),
        ("normal", (0.0, -1.0), "normal std_dev"),
        ("normal", (float("inf"), 1.0), "normal mean"),
        ("uniform", (2.0, 1.0), "uniform low"),
        ("uniform", (0.0, float("inf")), "uniform high"),
        ("uniform_int", (5, 1), "uniform_int low"),
        ("uniform_int", (1.5, 2), "uniform_int low"),
        ("uniform_int", (True, 2), "uniform_int low"),
        ("uniform_int", (0, 1 << 53), "uniform_int range"),
        ("triangular", (2.0, 1.0, 3.0), "triangular parameters"),
        ("triangular", (1.0, 2.0, float("inf")), "triangular high"),
        ("bernoulli", (-0.01,), "bernoulli probability"),
        ("bernoulli", (1.01,), "bernoulli probability"),
        ("bernoulli", (float("nan"),), "bernoulli probability"),
        ("bernoulli", (True,), "bernoulli probability"),
    ],
)
def test_distribution_parameter_validation(
    method: str, args: tuple[object, ...], message: str
) -> None:
    stream = RandomStreams(1).stream("validation")
    with pytest.raises(DistributionParameterError, match=message):
        getattr(stream, method)(*args)


@pytest.mark.parametrize(
    "key",
    ["", "Upper", "has space", "a..b", "a-b", ".leading", "trailing."],
)
def test_invalid_stream_keys_are_rejected(key: str) -> None:
    streams = RandomStreams(1)
    with pytest.raises(StreamKeyError, match="dotted lowercase"):
        streams.stream(key)
    with pytest.raises(StreamKeyError, match="dotted lowercase"):
        RandomStreams(1, overrides={key: 2})


@pytest.mark.parametrize("seed", [-1, MAX_SEED + 1, True, 1.5, "42"])
def test_invalid_seeds_are_rejected(seed: Any) -> None:
    with pytest.raises(RandomConfigurationError, match="root seed"):
        RandomStreams(cast("Any", seed))
    with pytest.raises(RandomConfigurationError, match="seed override"):
        RandomStreams(1, overrides={"valid.key": cast("Any", seed)})


def _np_state_equal(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    return left[0] == right[0] and np.array_equal(left[1], right[1]) and left[2:] == right[2:]


def test_random_streams_do_not_touch_process_global_random_state() -> None:
    random.seed(314159)
    np.random.seed(314159)
    python_state = random.getstate()
    numpy_state = np.random.get_state()

    streams = RandomStreams(42)
    stream = streams.stream("arrivals.interarrival")
    values = [stream.normal() for _ in range(10)]

    assert random.getstate() == python_state
    assert _np_state_equal(np.random.get_state(), numpy_state)
    fresh = RandomStreams(42).stream("arrivals.interarrival")
    assert values == [fresh.normal() for _ in range(10)]


def test_same_sequence_in_parallel_workers_and_main_process() -> None:
    args = (4242, "clerk.service", 5, False)
    antithetic_args = (4242, "clerk.service", 5, True)
    expected = _worker_draw(args)
    expected_antithetic = _worker_draw(antithetic_args)

    with ProcessPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(_worker_draw, [args, antithetic_args, args]))

    assert results[0] == expected
    assert results[1] == expected_antithetic
    assert results[2] == expected
