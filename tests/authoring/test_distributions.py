"""Tests for declarative distribution specifications and sampling."""

from __future__ import annotations

import pytest

import gliderx as gx
from gliderx import AuthoringError
from gliderx.distributions import (
    Distribution,
    coerce_distribution,
    flatten_frequency_table,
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
    assert gx.flatten_frequency_table is flatten_frequency_table
    assert gx.finite_number is not None
    assert hasattr(gx, "Positive")
    assert hasattr(gx, "NonNegative")
    assert callable(gx.parameters)


def test_extended_distribution_specs_defaults_and_normalization() -> None:
    assert dict(Distribution("erlang", shape=4, scale=750).parameters) == {
        "shape": 4,
        "scale": 750.0,
    }
    assert dict(Distribution("erlang", shape=4).parameters) == {"shape": 4, "scale": 1.0}
    assert dict(Distribution("gamma", shape=2.5, scale=2).parameters) == {
        "shape": 2.5,
        "scale": 2.0,
    }
    assert dict(Distribution("gamma", shape=2).parameters) == {"shape": 2.0, "scale": 1.0}
    assert dict(Distribution("beta", alpha=2, beta=5).parameters) == {
        "alpha": 2.0,
        "beta": 5.0,
    }
    assert dict(Distribution("binomial", trials=10, probability=0.3).parameters) == {
        "trials": 10,
        "probability": 0.3,
    }
    assert dict(Distribution("poisson", mean=4).parameters) == {"mean": 4.0}
    assert dict(Distribution("lognormal", mean=10, std_dev=2).parameters) == {
        "mean": 10.0,
        "std_dev": 2.0,
    }
    assert dict(Distribution("weibull", shape=2, scale=3).parameters) == {
        "shape": 2.0,
        "scale": 3.0,
    }
    assert dict(Distribution("weibull", shape=2).parameters) == {"shape": 2.0, "scale": 1.0}

    multivariate = Distribution(
        "multivariate_discrete",
        outcomes=[["a", 1], ["b", 2]],
        weights=[1, 3],
    )
    assert dict(multivariate.parameters) == {
        "outcomes": (("a", 1), ("b", 2)),
        "weights": (1.0, 3.0),
    }
    assert multivariate == Distribution(
        "multivariate_discrete",
        outcomes=(("a", 1), ("b", 2)),
        weights=(1.0, 3.0),
    )
    assert hash(multivariate) == hash(
        Distribution(
            "multivariate_discrete",
            outcomes=(("a", 1), ("b", 2)),
            weights=(1.0, 3.0),
        )
    )
    assert "multivariate_discrete" in repr(multivariate)
    with pytest.raises(TypeError):
        multivariate.parameters["weights"] = (1.0,)  # type: ignore[index]


def test_extended_distribution_validation_errors_are_clear() -> None:
    cases: list[tuple[tuple[object, dict[str, object]], str]] = [
        (("erlang", {}), "requires parameter 'shape'"),
        (("erlang", {"shape": 0}), "erlang.shape must be a positive integer"),
        (("erlang", {"shape": 1.5}), "erlang.shape must be an integer"),
        (("erlang", {"shape": True}), "erlang.shape must be an integer"),
        (("erlang", {"shape": 2, "scale": -1}), "erlang.scale must be non-negative"),
        (("erlang", {"shape": 2, "extra": 1}), "has no parameter"),
        (("gamma", {"shape": 0}), "gamma.shape must be positive"),
        (("gamma", {"shape": 1, "scale": -0.1}), "gamma.scale must be non-negative"),
        (("beta", {"alpha": 0, "beta": 1}), "beta.alpha must be positive"),
        (("beta", {"alpha": 1, "beta": 0}), "beta.beta must be positive"),
        (("binomial", {"trials": -1, "probability": 0.5}), "non-negative integer"),
        (("binomial", {"trials": 1.5, "probability": 0.5}), "must be an integer"),
        (("binomial", {"trials": 2, "probability": 1.2}), "between 0 and 1"),
        (("poisson", {"mean": -1}), "poisson.mean must be non-negative"),
        (("lognormal", {"mean": 0, "std_dev": 1}), "lognormal.mean must be positive"),
        (("lognormal", {"mean": 1, "std_dev": -1}), "lognormal.std_dev must be non-negative"),
        (("lognormal", {"mean": float("nan"), "std_dev": 1}), "must be a finite number"),
        (("weibull", {"shape": 0}), "weibull.shape must be positive"),
        (("weibull", {"shape": 1, "scale": -1}), "weibull.scale must be non-negative"),
        (
            ("multivariate_discrete", {"weights": [1]}),
            "requires parameter 'outcomes'",
        ),
        (
            ("multivariate_discrete", {"outcomes": [("a",)]}),
            "requires parameter 'weights'",
        ),
        (
            ("multivariate_discrete", {"outcomes": [], "weights": []}),
            "multivariate_discrete: multivariate outcomes",
        ),
        (
            ("multivariate_discrete", {"outcomes": [("a",)], "weights": [0]}),
            "total greater than zero",
        ),
        (
            ("multivariate_discrete", {"outcomes": [("a",)], "weights": [1], "extra": 1}),
            "has no parameter",
        ),
    ]
    for (name, parameters), message in cases:
        with pytest.raises(AuthoringError, match=message):
            Distribution(name, parameters)  # type: ignore[arg-type]


def test_extended_distribution_samples_match_stream_methods() -> None:
    multivariate_outcomes = (("a", 1), ("b", 2))
    multivariate_weights = (1.0, 3.0)
    cases: tuple[tuple[Distribution, str, tuple[object, ...]], ...] = (
        (Distribution("erlang", shape=3, scale=2), "erlang", (3, 2.0)),
        (Distribution("gamma", shape=2.5, scale=2), "gamma", (2.5, 2.0)),
        (Distribution("beta", alpha=2, beta=5), "beta", (2.0, 5.0)),
        (
            Distribution("binomial", trials=10, probability=0.3),
            "binomial",
            (10, 0.3),
        ),
        (Distribution("poisson", mean=4), "poisson", (4.0,)),
        (Distribution("lognormal", mean=10, std_dev=2), "lognormal", (10.0, 2.0)),
        (Distribution("weibull", shape=2, scale=3), "weibull", (2.0, 3.0)),
        (
            Distribution(
                "multivariate_discrete",
                outcomes=multivariate_outcomes,
                weights=multivariate_weights,
            ),
            "multivariate_discrete",
            (multivariate_outcomes, multivariate_weights),
        ),
    )
    for distribution, method, args in cases:
        left = RandomStreams(42).stream("dist.extended")
        right = RandomStreams(42).stream("dist.extended")
        expected = getattr(right, method)(*args)
        assert distribution.sample(left) == expected
        assert sample(RandomStreams(42).stream("dist.extended"), distribution) == expected


def test_authoring_nodes_run_with_extended_distributions() -> None:
    class Job(gx.Message):
        pass

    def build() -> gx.Model:
        model = gx.Model("extended_distributions")
        arrivals = model.add(
            gx.Input(
                "arrivals",
                message=Job,
                interarrival=Distribution("weibull", shape=2, scale=1.5),
            )
        )
        model.add(
            gx.Resource(
                "server",
                capacity=1,
                service_time=Distribution("gamma", shape=2, scale=1.0),
            )
        )
        model.add(gx.Exit("sink"))
        model.activate(arrivals, at=0.0)
        return model

    first = build().run(seed=7, until=20.0)
    second = build().run(seed=7, until=20.0)
    assert first.value("arrivals.generated") == second.value("arrivals.generated")
    generated = first.value("arrivals.generated")
    assert isinstance(generated, int)
    assert generated > 0
    assert first.value("exit.sink.count") == second.value("exit.sink.count")
