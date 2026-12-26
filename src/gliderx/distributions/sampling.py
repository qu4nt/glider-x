"""Distribution sampling helpers, including the positive Gaussian (GAUSS)."""

from __future__ import annotations

import math
from collections.abc import Iterable
from statistics import NormalDist
from typing import cast

from gliderx.distributions.spec import Distribution, DistributionSample
from gliderx.kernel.errors import DistributionParameterError
from gliderx.kernel.random import RandomStream

_STANDARD_NORMAL = NormalDist()


def _finite_real(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DistributionParameterError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise DistributionParameterError(f"{label} must be a finite real number, got {value!r}.")
    return result


def _non_negative(value: object, *, label: str) -> float:
    result = _finite_real(value, label=label)
    if result < 0.0:
        raise DistributionParameterError(f"{label} must be non-negative, got {value!r}.")
    return 0.0 if result == 0.0 else result


def positive_normal(
    stream: RandomStream,
    mean: float = 0.0,
    std_dev: float = 1.0,
) -> float:
    """Sample a Gaussian variate conditioned on being positive (legacy ``GAUSS``).

    The returned value follows ``Normal(mean, std_dev)`` truncated to
    ``(0, inf)``. Sampling uses the truncated-normal inverse CDF with the
    stream's uniform primitive, so antithetic views remain paired.
    """
    location = _finite_real(mean, label="positive_normal mean")
    scale = _non_negative(std_dev, label="positive_normal std_dev")
    if scale == 0.0:
        if location <= 0.0:
            raise DistributionParameterError(
                "positive_normal requires a positive mean when std_dev is zero."
            )
        return location
    tail_probability = _STANDARD_NORMAL.cdf(-location / scale)
    remaining = 1.0 - tail_probability
    for _ in range(10_000):
        probability = tail_probability + remaining * stream.uniform()
        if probability >= 1.0:
            probability = math.nextafter(1.0, 0.0)
        value = location + scale * _STANDARD_NORMAL.inv_cdf(probability)
        if value > 0.0:
            return value
    raise DistributionParameterError(
        "positive_normal could not sample a positive value for the given parameters."
    )


positive_gaussian = positive_normal


def sample(stream: RandomStream, distribution: Distribution) -> DistributionSample:
    """Draw one variate for ``distribution`` from ``stream``."""
    parameters = distribution.parameters
    match distribution.name:
        case "uniform":
            return stream.uniform(
                cast("float", parameters["low"]), cast("float", parameters["high"])
            )
        case "uniform_int":
            return stream.uniform_int(
                cast("int", parameters["low"]), cast("int", parameters["high"])
            )
        case "exponential":
            return stream.exponential(cast("float", parameters["mean"]))
        case "normal":
            return stream.normal(
                cast("float", parameters["mean"]), cast("float", parameters["std_dev"])
            )
        case "positive_normal":
            return positive_normal(
                stream,
                cast("float", parameters["mean"]),
                cast("float", parameters["std_dev"]),
            )
        case "triangular":
            return stream.triangular(
                cast("float", parameters["low"]),
                cast("float", parameters["mode"]),
                cast("float", parameters["high"]),
            )
        case "bernoulli":
            return stream.bernoulli(cast("float", parameters["probability"]))
        case "erlang":
            return stream.erlang(
                cast("int", parameters["shape"]), cast("float", parameters["scale"])
            )
        case "gamma":
            return stream.gamma(
                cast("float", parameters["shape"]), cast("float", parameters["scale"])
            )
        case "beta":
            return stream.beta(
                cast("float", parameters["alpha"]), cast("float", parameters["beta"])
            )
        case "binomial":
            return stream.binomial(
                cast("int", parameters["trials"]),
                cast("float", parameters["probability"]),
            )
        case "poisson":
            return stream.poisson(cast("float", parameters["mean"]))
        case "lognormal":
            return stream.lognormal(
                cast("float", parameters["mean"]), cast("float", parameters["std_dev"])
            )
        case "weibull":
            return stream.weibull(
                cast("float", parameters["shape"]), cast("float", parameters["scale"])
            )
        case "multivariate_discrete":
            return stream.multivariate_discrete(
                cast("Iterable[Iterable[object]]", parameters["outcomes"]),
                cast("Iterable[float]", parameters["weights"]),
            )
        case _:  # pragma: no cover - Distribution validates names
            raise DistributionParameterError(f"Unsupported distribution {distribution.name!r}.")


__all__ = ["positive_gaussian", "positive_normal", "sample"]
