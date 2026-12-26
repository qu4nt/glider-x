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
from collections.abc import Mapping
from statistics import NormalDist
from typing import Final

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


def _as_bounded_int(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DistributionParameterError(f"{label} must be an integer, got {value!r}.")
    return value


def _derive_seed_sequence(key: str, root_seed: int, override: int | None) -> SeedSequence:
    if override is not None:
        return SeedSequence(override)
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    spawn_key = tuple(int.from_bytes(digest[index : index + 4], "big") for index in range(0, 16, 4))
    return SeedSequence(root_seed, spawn_key=spawn_key)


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

    def __repr__(self) -> str:
        return f"RandomStreams(root_seed={self._root_seed}, overrides={self._overrides!r})"


__all__ = [
    "RNG_ALGORITHM",
    "RandomStream",
    "RandomStreams",
]
