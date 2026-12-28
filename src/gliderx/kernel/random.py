"""Engine-owned seeded random streams and base probability distributions.

Each :class:`RandomStreams` instance owns a root seed and a map of stream keys
to independent :class:`RandomStream` objects. Stream seeds are derived from the
key itself rather than from allocation order, so adding or consuming one stream
does not perturb another. Streams are backed by local NumPy PCG64 generators;
no process-global random state is read or modified.

Antithetic streams are requested with ``antithetic=True`` for a key. A normal
and an antithetic stream for the same key receive the same derived seed and
consume the same uniform primitives, with the antithetic view replacing each
uniform ``u`` by ``1 - u`` before applying the distribution transform.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from statistics import NormalDist
from typing import Final, cast

import numpy as np
from numpy.random import PCG64, Generator, SeedSequence

from gliderx.kernel.errors import (
    DistributionParameterError,
    RandomConfigurationError,
    StreamKeyError,
)
from gliderx.spec.model import MAX_SEED

RNG_ALGORITHM: Final = "pcg64"
"""Identifier of the stream generator algorithm recorded for reproducibility."""

_UNIFORM_GRID: Final = 1 << 53
_STREAM_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
_STANDARD_NORMAL: Final = NormalDist()


def _validate_stream_key(key: object) -> str:
    if not isinstance(key, str) or _STREAM_KEY_RE.fullmatch(key) is None:
        raise StreamKeyError(f"Stream key must be a dotted lowercase identifier, got {key!r}.")
    return key


def _validate_seed(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SEED:
        raise RandomConfigurationError(
            f"{label} must be an integer between 0 and {MAX_SEED}, got {value!r}."
        )
    return value


def _as_real(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DistributionParameterError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise DistributionParameterError(f"{label} must be a finite real number, got {value!r}.")
    return result


def _as_non_negative(value: object, *, label: str) -> float:
    result = _as_real(value, label=label)
    if result < 0:
        raise DistributionParameterError(f"{label} must be non-negative, got {value!r}.")
    return result


def _as_positive(value: object, *, label: str) -> float:
    result = _as_real(value, label=label)
    if result <= 0.0:
        raise DistributionParameterError(f"{label} must be positive, got {value!r}.")
    return result


def _as_bounded_int(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DistributionParameterError(f"{label} must be an integer, got {value!r}.")
    return value


def _as_positive_int(value: object, *, label: str) -> int:
    result = _as_bounded_int(value, label=label)
    if result < 1:
        raise DistributionParameterError(f"{label} must be a positive integer, got {value!r}.")
    return result


def _as_non_negative_int(value: object, *, label: str) -> int:
    result = _as_bounded_int(value, label=label)
    if result < 0:
        raise DistributionParameterError(f"{label} must be a non-negative integer, got {value!r}.")
    return result


type MultivariateScalar = bool | int | float | str


def _multivariate_scalar(value: object, *, label: str) -> MultivariateScalar:
    if isinstance(value, bool):
        return value
    if isinstance(value, IntEnum):
        return value
    if isinstance(value, StrEnum):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DistributionParameterError(
                f"{label} must be a finite real number, string, or boolean, got {value!r}."
            )
        return 0.0 if not value else float(value)
    if isinstance(value, str):
        return str(value)
    raise DistributionParameterError(
        f"{label} must be a finite real number, string, or boolean, got {value!r}."
    )


def _iterable_items(value: object, *, label: str) -> list[object]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(value, Iterable):
        raise DistributionParameterError(f"{label} must be an iterable of values.")
    return list(cast("Iterable[object]", value))


def normalize_multivariate_inputs(
    outcomes: object,
    weights: object,
) -> tuple[tuple[tuple[MultivariateScalar, ...], ...], tuple[float, ...]]:
    """Validate and normalize a multivariate discrete distribution.

    ``outcomes`` is a non-empty iterable of equal-dimensional tuples of scalar
    values and ``weights`` is a same-length iterable of finite non-negative
    numbers with a finite positive total. Raises ``DistributionParameterError``
    on invalid input.
    """
    raw_outcomes = _iterable_items(outcomes, label="multivariate outcomes")
    if not raw_outcomes:
        raise DistributionParameterError("multivariate outcomes must contain at least one outcome.")
    normalized_outcomes: list[tuple[MultivariateScalar, ...]] = []
    seen: set[tuple[MultivariateScalar, ...]] = set()
    dimension: int | None = None
    for outcome_index, raw_outcome in enumerate(raw_outcomes):
        values = _iterable_items(raw_outcome, label=f"multivariate outcome {outcome_index}")
        if not values:
            raise DistributionParameterError(
                f"multivariate outcome {outcome_index} must contain at least one value."
            )
        if dimension is None:
            dimension = len(values)
        elif len(values) != dimension:
            raise DistributionParameterError(
                "multivariate outcomes must all have the same dimension; "
                f"outcome {outcome_index} has {len(values)} values, expected {dimension}."
            )
        normalized = tuple(
            _multivariate_scalar(item, label=f"multivariate outcome {outcome_index} value")
            for item in values
        )
        if normalized in seen:
            raise DistributionParameterError(
                f"multivariate outcome {outcome_index} repeats an earlier outcome {normalized!r}."
            )
        seen.add(normalized)
        normalized_outcomes.append(normalized)

    raw_weights = _iterable_items(weights, label="multivariate weights")
    if len(raw_weights) != len(normalized_outcomes):
        raise DistributionParameterError(
            f"multivariate weights length {len(raw_weights)} does not match "
            f"outcomes length {len(normalized_outcomes)}."
        )
    normalized_weights: list[float] = []
    total = 0.0
    for weight_index, raw_weight in enumerate(raw_weights):
        label = f"multivariate weight {weight_index}"
        if isinstance(raw_weight, bool) or not isinstance(raw_weight, (int, float)):
            raise DistributionParameterError(
                f"{label} must be a non-negative finite real number, got {raw_weight!r}."
            )
        weight = float(raw_weight)
        if not math.isfinite(weight) or weight < 0.0:
            raise DistributionParameterError(
                f"{label} must be a non-negative finite real number, got {raw_weight!r}."
            )
        normalized_weight = weight if weight else 0.0
        normalized_weights.append(normalized_weight)
        total += normalized_weight
    if not math.isfinite(total) or total <= 0.0:
        raise DistributionParameterError(
            f"multivariate weights require a finite total greater than zero, got {total!r}."
        )
    return tuple(normalized_outcomes), tuple(normalized_weights)


def _derive_seed_sequence(key: str, root_seed: int, override: int | None) -> SeedSequence:
    if override is not None:
        return SeedSequence(override)
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    spawn_key = tuple(int.from_bytes(digest[index : index + 4], "big") for index in range(0, 16, 4))
    return SeedSequence(root_seed, spawn_key=spawn_key)


@dataclass(frozen=True, slots=True)
class StreamSeed:
    """Resolved seed metadata for one keyed random stream view.

    For a derived stream, ``override_seed`` is ``None`` and the four-element
    ``spawn_key`` is the SHA-256 key-derived word sequence passed to NumPy's
    ``SeedSequence(root_seed, spawn_key=spawn_key)``. For an overridden stream,
    ``override_seed`` is the explicit seed and ``spawn_key`` is empty because
    ``SeedSequence(override_seed)`` is used directly. ``root_seed`` always
    records the owning :class:`RandomStreams` root seed.
    """

    key: str
    antithetic: bool
    algorithm: str
    root_seed: int
    override_seed: int | None
    spawn_key: tuple[int, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation for manifests and provenance."""
        return {
            "key": self.key,
            "antithetic": self.antithetic,
            "algorithm": self.algorithm,
            "root_seed": self.root_seed,
            "override_seed": self.override_seed,
            "spawn_key": list(self.spawn_key),
        }


class RandomStream:
    """A single keyed random stream backed by a local PCG64 generator.

    Instances are created by :class:`RandomStreams`. Methods validate their
    parameters and draw from this stream only. ``antithetic=True`` replaces the
    uniform primitive ``u`` with ``1 - u`` for every variate, preserving the
    sequence of underlying generator states relative to the normal stream.
    """

    __slots__ = ("_antithetic", "_key", "_rng")

    def __init__(
        self,
        key: str,
        seed_sequence: SeedSequence,
        *,
        antithetic: bool,
    ) -> None:
        self._key = key
        self._antithetic = antithetic
        self._rng: Generator = Generator(PCG64(seed_sequence))

    @property
    def key(self) -> str:
        """Stable key identifying this stream."""
        return self._key

    @property
    def antithetic(self) -> bool:
        """Whether uniform primitives are replaced by their complements."""
        return self._antithetic

    @property
    def algorithm(self) -> str:
        """Identifier of the generator algorithm."""
        return RNG_ALGORITHM

    def _next_unit_int(self) -> int:
        """Draw one uniform integer from {1, ..., 2**53 - 1}."""
        raw = int(self._rng.integers(1, _UNIFORM_GRID, dtype=np.int64))
        return _UNIFORM_GRID - raw if self._antithetic else raw

    def _next_unit_float(self) -> float:
        """Draw one uniform value from {1/2**53, ..., 1 - 1/2**53}."""
        return self._next_unit_int() / float(_UNIFORM_GRID)

    def uniform(self, low: float = 0.0, high: float = 1.0) -> float:
        """Draw a continuous uniform variate on ``[low, high]``."""
        lower = _as_real(low, label="uniform low")
        upper = _as_real(high, label="uniform high")
        if lower > upper:
            raise DistributionParameterError(
                f"uniform low must not exceed high, got low={low!r}, high={high!r}."
            )
        if lower == upper:
            return lower
        return lower + (upper - lower) * self._next_unit_float()

    def uniform_int(self, low: int, high: int) -> int:
        """Draw an integer uniformly from ``low`` through ``high`` inclusive.

        The mapping uses the 53-bit uniform grid and therefore has a maximum
        probability deviation below 2**-53 for ranges up to ``2**53`` values.
        """
        lower = _as_bounded_int(low, label="uniform_int low")
        upper = _as_bounded_int(high, label="uniform_int high")
        if lower > upper:
            raise DistributionParameterError(
                f"uniform_int low must not exceed high, got low={low!r}, high={high!r}."
            )
        span = upper - lower + 1
        if span > _UNIFORM_GRID:
            raise DistributionParameterError(
                f"uniform_int range must contain at most {_UNIFORM_GRID} values, got span {span}."
            )
        unit = self._next_unit_int()
        offset = (unit * span) >> 53
        return lower + offset

    def exponential(self, mean: float = 1.0) -> float:
        """Draw an exponential variate with the given positive mean."""
        scale = _as_non_negative(mean, label="exponential mean")
        if scale == 0.0:
            return 0.0
        unit = self._next_unit_float()
        return -scale * math.log1p(-unit)

    def normal(self, mean: float = 0.0, std_dev: float = 1.0) -> float:
        """Draw a Gaussian variate with the given mean and standard deviation."""
        location = _as_real(mean, label="normal mean")
        scale = _as_non_negative(std_dev, label="normal std_dev")
        if scale == 0.0:
            return location
        unit = self._next_unit_float()
        return location + scale * _STANDARD_NORMAL.inv_cdf(unit)

    def triangular(self, low: float, mode: float, high: float) -> float:
        """Draw a triangular variate with ``low <= mode <= high``."""
        lower = _as_real(low, label="triangular low")
        peak = _as_real(mode, label="triangular mode")
        upper = _as_real(high, label="triangular high")
        if not lower <= peak <= upper:
            raise DistributionParameterError(
                "triangular parameters must satisfy low <= mode <= high, "
                f"got low={low!r}, mode={mode!r}, high={high!r}."
            )
        if lower == upper:
            return lower
        width = upper - lower
        unit = self._next_unit_float()
        split = (peak - lower) / width
        if unit <= split:
            return lower + math.sqrt(unit * width * (peak - lower))
        return upper - math.sqrt((1.0 - unit) * width * (upper - peak))

    def bernoulli(self, probability: float) -> bool:
        """Draw ``True`` with probability ``probability``."""
        chance = _as_real(probability, label="bernoulli probability")
        if chance < 0.0 or chance > 1.0:
            raise DistributionParameterError(
                f"bernoulli probability must be between 0 and 1, got {probability!r}."
            )
        if chance == 0.0:
            return False
        if chance == 1.0:
            return True
        return self._next_unit_float() < chance

    def gamma(self, shape: float, scale: float = 1.0) -> float:
        """Draw a Gamma variate with positive ``shape`` and non-negative ``scale``.

        The distribution has mean ``shape * scale`` and variance
        ``shape * scale**2``. Sampling uses the Marsaglia-Tsang method.
        A zero scale returns ``0.0`` without consuming randomness.
        """
        resolved_shape = _as_positive(shape, label="gamma shape")
        resolved_scale = _as_non_negative(scale, label="gamma scale")
        if resolved_scale == 0.0:
            return 0.0
        if resolved_shape == 1.0:
            return self.exponential(resolved_scale)
        return self._gamma_unit(resolved_shape) * resolved_scale

    def _gamma_unit(self, shape: float) -> float:
        if shape < 1.0:
            boost = self._next_unit_float()
            return self._gamma_unit(shape + 1.0) * (boost ** (1.0 / shape))
        d = shape - 1.0 / 3.0
        c = 1.0 / math.sqrt(9.0 * d)
        while True:
            x = self.normal(0.0, 1.0)
            base = 1.0 + c * x
            v = base * base * base
            if v <= 0.0:
                continue
            u = self._next_unit_float()
            if u < 1.0 - 0.0331 * (x**4):
                return d * v
            if math.log(u) < 0.5 * x * x + d * (1.0 - v + math.log(v)):
                return d * v

    def erlang(self, shape: int, scale: float = 1.0) -> float:
        """Draw an Erlang variate with positive integer ``shape`` and ``scale``.

        This is the sum of ``shape`` independent exponential variates each with
        mean ``scale``: total mean ``shape * scale`` and variance
        ``shape * scale**2``. A zero scale returns ``0.0``.
        """
        order = _as_positive_int(shape, label="erlang shape")
        resolved_scale = _as_non_negative(scale, label="erlang scale")
        if resolved_scale == 0.0:
            return 0.0
        if order == 1:
            return self.exponential(resolved_scale)
        return self.gamma(float(order), resolved_scale)

    def beta(self, alpha: float, beta: float) -> float:
        """Draw a Beta variate on ``(0, 1)`` with positive ``alpha`` and ``beta``.

        Mean is ``alpha / (alpha + beta)`` and variance is
        ``alpha * beta / ((alpha + beta)**2 * (alpha + beta + 1))``.
        """
        resolved_alpha = _as_positive(alpha, label="beta alpha")
        resolved_beta = _as_positive(beta, label="beta beta")
        if resolved_alpha <= 1.0 and resolved_beta <= 1.0:
            while True:
                u = self._next_unit_float()
                v = self._next_unit_float()
                log_x = math.log(u) / resolved_alpha
                log_y = math.log(v) / resolved_beta
                high = max(log_x, log_y)
                low = min(log_x, log_y)
                accepted = True if high < -745.0 else high + math.log1p(math.exp(low - high)) <= 0.0
                if not accepted:
                    continue
                difference = log_y - log_x
                if difference >= 710.0:
                    return 0.0
                if difference <= -710.0:
                    return 1.0
                return 1.0 / (1.0 + math.exp(difference))
        while True:
            left = self.gamma(resolved_alpha, 1.0)
            right = self.gamma(resolved_beta, 1.0)
            total = left + right
            if total > 0.0 and math.isfinite(total):
                return left / total

    def binomial(self, trials: int, probability: float) -> int:
        """Draw a Binomial count from ``trials`` independent Bernoulli trials.

        ``trials`` must be a non-negative integer and ``probability`` must be
        in ``[0, 1]``. Returns an integer in ``0..trials`` with mean
        ``trials * probability`` and variance ``trials * probability *
        (1 - probability)``.
        """
        count = _as_non_negative_int(trials, label="binomial trials")
        chance = _as_real(probability, label="binomial probability")
        if chance < 0.0 or chance > 1.0:
            raise DistributionParameterError(
                f"binomial probability must be between 0 and 1, got {probability!r}."
            )
        if count == 0 or chance == 0.0:
            return 0
        if chance == 1.0:
            return count
        successes = 0
        draw = self._next_unit_float
        for _ in range(count):
            if draw() < chance:
                successes += 1
        return successes

    def poisson(self, mean: float) -> int:
        """Draw a Poisson count with finite non-negative ``mean``.

        Returns an integer with mean and variance both equal to ``mean``.
        A zero mean returns ``0`` without consuming randomness.
        """
        rate = _as_non_negative(mean, label="poisson mean")
        if rate == 0.0:
            return 0
        threshold = -rate
        log_product = 0.0
        count = 0
        while True:
            log_product += math.log(self._next_unit_float())
            if log_product <= threshold:
                return count
            count += 1

    def lognormal(self, mean: float, std_dev: float) -> float:
        """Draw a lognormal variate parameterized by its mean and std dev.

        ``mean`` must be finite and strictly positive; ``std_dev`` must be
        finite and non-negative. These are the moments of the lognormal
        variable itself, not the log-space normal parameters. A zero standard
        deviation returns ``mean`` without consuming randomness.
        """
        location = _as_positive(mean, label="lognormal mean")
        deviation = _as_non_negative(std_dev, label="lognormal std_dev")
        if deviation == 0.0:
            return location
        log_ratio = math.log(deviation) - math.log(location)
        if log_ratio <= 0.0:
            sigma_squared = math.log1p(math.exp(2.0 * log_ratio))
        else:
            sigma_squared = 2.0 * log_ratio + math.log1p(math.exp(-2.0 * log_ratio))
        sigma = math.sqrt(sigma_squared)
        mu = math.log(location) - 0.5 * sigma_squared
        return math.exp(self.normal(mu, sigma))

    def weibull(self, shape: float, scale: float = 1.0) -> float:
        """Draw a Weibull variate with positive ``shape`` and ``scale``.

        The cumulative distribution is ``1 - exp(-(x / scale) ** shape)`` for
        ``x >= 0``. Mean is ``scale * Gamma(1 + 1 / shape)``. A zero scale
        returns ``0.0`` without consuming randomness.
        """
        resolved_shape = _as_positive(shape, label="weibull shape")
        resolved_scale = _as_non_negative(scale, label="weibull scale")
        if resolved_scale == 0.0:
            return 0.0
        unit = self._next_unit_float()
        return resolved_scale * ((-math.log1p(-unit)) ** (1.0 / resolved_shape))

    def multivariate_discrete(
        self,
        outcomes: Iterable[Iterable[object]],
        weights: Iterable[float],
    ) -> tuple[object, ...]:
        """Draw one outcome tuple from a multivariate discrete distribution.

        ``outcomes`` is a sequence of equal-dimensional value tuples and
        ``weights`` contains corresponding non-negative frequencies/weights.
        Sampling consumes exactly one uniform primitive and preserves outcome
        and weight order.
        """
        normalized_outcomes, normalized_weights = normalize_multivariate_inputs(outcomes, weights)
        total = sum(normalized_weights)
        target = self._next_unit_float() * total
        cumulative = 0.0
        for outcome, weight in zip(normalized_outcomes, normalized_weights, strict=True):
            cumulative += weight
            if cumulative > target:
                return cast("tuple[object, ...]", tuple(outcome))
        return cast("tuple[object, ...]", tuple(normalized_outcomes[-1]))

    def __repr__(self) -> str:
        return (
            f"RandomStream(key={self._key!r}, antithetic={self._antithetic}, "
            f"algorithm={RNG_ALGORITHM!r})"
        )


class RandomStreams:
    """Engine-owned collection of independent, keyed random streams.

    Args:
        seed: Root seed in ``[0, 2**64 - 1]``.
        overrides: Optional mapping from stream key to an explicit seed. An
            overridden key uses ``SeedSequence(override_seed)`` directly instead
            of deriving its seed from the root seed and key.
    """

    __slots__ = ("_overrides", "_root_seed", "_streams")

    def __init__(
        self,
        seed: int = 0,
        *,
        overrides: Mapping[str, int] | None = None,
    ) -> None:
        self._root_seed = _validate_seed(seed, label="root seed")
        validated: dict[str, int] = {}
        if overrides is not None:
            for key, value in overrides.items():
                validated[_validate_stream_key(key)] = _validate_seed(
                    value, label=f"seed override for {key!r}"
                )
        self._overrides = validated
        self._streams: dict[tuple[str, bool], RandomStream] = {}

    @property
    def root_seed(self) -> int:
        """Root seed used to derive streams without explicit overrides."""
        return self._root_seed

    @property
    def algorithm(self) -> str:
        """Identifier of the generator algorithm for every stream."""
        return RNG_ALGORITHM

    def overrides(self) -> dict[str, int]:
        """Return a copy of the explicit stream seed overrides."""
        return dict(self._overrides)

    def stream(self, key: str, *, antithetic: bool = False) -> RandomStream:
        """Return the cached stream for ``key`` and mode.

        A normal and an antithetic stream for the same key share the same seed
        sequence, so drawing the same number of variates from both produces
        paired antithetic samples. Different keys derive independent seed
        sequences from the root seed.
        """
        validated_key = _validate_stream_key(key)
        cache_key = (validated_key, bool(antithetic))
        stream = self._streams.get(cache_key)
        if stream is None:
            override = self._overrides.get(validated_key)
            seed_sequence = _derive_seed_sequence(validated_key, self._root_seed, override)
            stream = RandomStream(validated_key, seed_sequence, antithetic=bool(antithetic))
            self._streams[cache_key] = stream
        return stream

    def resolve_stream_seed(self, key: str, *, antithetic: bool = False) -> StreamSeed:
        """Return the resolved seed metadata for ``key`` without creating the stream."""
        validated_key = _validate_stream_key(key)
        override = self._overrides.get(validated_key)
        if override is None:
            digest = hashlib.sha256(validated_key.encode("utf-8")).digest()
            spawn_key = tuple(
                int.from_bytes(digest[index : index + 4], "big") for index in range(0, 16, 4)
            )
        else:
            spawn_key = ()
        return StreamSeed(
            key=validated_key,
            antithetic=bool(antithetic),
            algorithm=RNG_ALGORITHM,
            root_seed=self._root_seed,
            override_seed=override,
            spawn_key=spawn_key,
        )

    def resolved_streams(self) -> tuple[StreamSeed, ...]:
        """Return resolved seed metadata for stream views created in this collection.

        Results are ordered deterministically by ``(key, antithetic)`` regardless
        of the order in which components requested streams.
        """
        entries: list[StreamSeed] = []
        for key, antithetic in sorted(self._streams):
            entries.append(self.resolve_stream_seed(key, antithetic=antithetic))
        return tuple(entries)

    def __repr__(self) -> str:
        return f"RandomStreams(root_seed={self._root_seed}, overrides={self._overrides!r})"


__all__ = [
    "RNG_ALGORITHM",
    "MultivariateScalar",
    "RandomStream",
    "RandomStreams",
    "normalize_multivariate_inputs",
]
