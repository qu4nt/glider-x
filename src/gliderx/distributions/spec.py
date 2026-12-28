"""Declarative probability distribution specifications.

A :class:`Distribution` pairs a supported distribution name with validated
parameters. It is used by authoring nodes to request random variates without
writing a callback; the actual sampling lives in
:mod:`gliderx.distributions.sampling`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

from gliderx.errors import AuthoringError
from gliderx.kernel.errors import DistributionParameterError
from gliderx.kernel.random import normalize_multivariate_inputs
from gliderx.utils import finite_number

if TYPE_CHECKING:
    from gliderx.kernel.random import RandomStream

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_ALIASES = {"positive_gaussian": "positive_normal"}
_SUPPORTED_NAMES = frozenset(
    {
        "uniform",
        "uniform_int",
        "exponential",
        "normal",
        "positive_normal",
        "triangular",
        "bernoulli",
        "erlang",
        "gamma",
        "beta",
        "binomial",
        "poisson",
        "lognormal",
        "weibull",
        "multivariate_discrete",
    }
)
type DistributionParameters = Mapping[str, object]
type DistributionSample = float | int | bool | tuple[object, ...]

_MAX_UNIFORM_INT_SPAN = 1 << 53


def _canonical_name(name: object) -> str:
    if not isinstance(name, str) or _NAME_RE.fullmatch(name) is None:
        raise AuthoringError(
            f"Distribution name must be a lowercase snake_case identifier, got {name!r}."
        )
    canonical = _ALIASES.get(name, name)
    if canonical not in _SUPPORTED_NAMES:
        supported = ", ".join(sorted(_SUPPORTED_NAMES))
        raise AuthoringError(f"Unsupported distribution {name!r}; expected one of: {supported}.")
    return canonical


def _raw_parameters(
    parameters: Mapping[str, object] | None, kwargs: Mapping[str, object]
) -> dict[str, object]:
    if parameters is not None and kwargs:
        raise AuthoringError(
            "Distribution parameters must be passed either as a mapping or as keyword "
            "arguments, not both."
        )
    raw = cast("object", kwargs if parameters is None else parameters)
    if not isinstance(raw, Mapping):
        raise AuthoringError(
            f"Distribution parameters must be a mapping, got {type(parameters).__name__}."
        )
    mapping = cast("Mapping[object, object]", raw)
    if any(not isinstance(key, str) for key in mapping):
        raise AuthoringError("Distribution parameter names must be strings.")
    return {cast("str", key): value for key, value in mapping.items()}


def _check_parameters(
    distribution: str, parameters: Mapping[str, object], allowed: frozenset[str]
) -> None:
    unknown = sorted(set(parameters) - allowed)
    if unknown:
        names = ", ".join(repr(name) for name in unknown)
        raise AuthoringError(f"Distribution {distribution!r} has no parameter(s): {names}.")


def _required_real(distribution: str, parameters: Mapping[str, object], key: str) -> float:
    if key not in parameters:
        raise AuthoringError(f"Distribution {distribution!r} requires parameter {key!r}.")
    return finite_number(parameters[key], name=f"{distribution}.{key}")


def _optional_real(
    distribution: str,
    parameters: Mapping[str, object],
    key: str,
    default: float,
) -> float:
    if key not in parameters:
        return default
    return finite_number(parameters[key], name=f"{distribution}.{key}")


def _optional_non_negative(
    distribution: str,
    parameters: Mapping[str, object],
    key: str,
    default: float,
) -> float:
    value = _optional_real(distribution, parameters, key, default)
    if value < 0.0:
        got = parameters.get(key, default)
        raise AuthoringError(f"{distribution}.{key} must be non-negative, got {got!r}.")
    return 0.0 if value == 0 else value


def _required_bounded_int(distribution: str, parameters: Mapping[str, object], key: str) -> int:
    if key not in parameters:
        raise AuthoringError(f"Distribution {distribution!r} requires parameter {key!r}.")
    raw = parameters[key]
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise AuthoringError(f"{distribution}.{key} must be an integer, got {raw!r}.")
    return raw


def _required_positive_real(distribution: str, parameters: Mapping[str, object], key: str) -> float:
    value = _required_real(distribution, parameters, key)
    if value <= 0.0:
        raise AuthoringError(f"{distribution}.{key} must be positive, got {parameters[key]!r}.")
    return value


def _required_non_negative_real(
    distribution: str, parameters: Mapping[str, object], key: str
) -> float:
    value = _required_real(distribution, parameters, key)
    if value < 0.0:
        raise AuthoringError(f"{distribution}.{key} must be non-negative, got {parameters[key]!r}.")
    return 0.0 if value == 0.0 else value


def _required_positive_int(distribution: str, parameters: Mapping[str, object], key: str) -> int:
    value = _required_bounded_int(distribution, parameters, key)
    if value < 1:
        raise AuthoringError(
            f"{distribution}.{key} must be a positive integer, got {parameters[key]!r}."
        )
    return value


def _required_non_negative_int(
    distribution: str, parameters: Mapping[str, object], key: str
) -> int:
    value = _required_bounded_int(distribution, parameters, key)
    if value < 0:
        raise AuthoringError(
            f"{distribution}.{key} must be a non-negative integer, got {parameters[key]!r}."
        )
    return value


def _normalize_parameters(distribution: str, parameters: Mapping[str, object]) -> dict[str, object]:
    match distribution:
        case "uniform":
            _check_parameters(distribution, parameters, frozenset({"low", "high"}))
            low = _optional_real(distribution, parameters, "low", 0.0)
            high = _optional_real(distribution, parameters, "high", 1.0)
            if low > high:
                raise AuthoringError(
                    f"uniform.low must not exceed uniform.high, got low={low!r}, high={high!r}."
                )
            return {"low": low, "high": high}
        case "uniform_int":
            _check_parameters(distribution, parameters, frozenset({"low", "high"}))
            low = _required_bounded_int(distribution, parameters, "low")
            high = _required_bounded_int(distribution, parameters, "high")
            if low > high:
                raise AuthoringError(
                    f"uniform_int.low must not exceed uniform_int.high, "
                    f"got low={low!r}, high={high!r}."
                )
            if high - low + 1 > _MAX_UNIFORM_INT_SPAN:
                raise AuthoringError(
                    "uniform_int range must contain at most "
                    f"{_MAX_UNIFORM_INT_SPAN} values, got span {high - low + 1}."
                )
            return {"low": low, "high": high}
        case "exponential":
            _check_parameters(distribution, parameters, frozenset({"mean"}))
            mean = _optional_non_negative(distribution, parameters, "mean", 1.0)
            return {"mean": mean}
        case "normal" | "positive_normal":
            _check_parameters(distribution, parameters, frozenset({"mean", "std_dev"}))
            mean = _optional_real(distribution, parameters, "mean", 0.0)
            std_dev = _optional_non_negative(distribution, parameters, "std_dev", 1.0)
            if distribution == "positive_normal" and std_dev == 0.0 and mean <= 0.0:
                raise AuthoringError(
                    "positive_normal requires a positive mean when std_dev is zero."
                )
            return {"mean": mean, "std_dev": std_dev}
        case "triangular":
            _check_parameters(distribution, parameters, frozenset({"low", "mode", "high"}))
            low = _required_real(distribution, parameters, "low")
            mode = _required_real(distribution, parameters, "mode")
            high = _required_real(distribution, parameters, "high")
            if not low <= mode <= high:
                raise AuthoringError(
                    "triangular parameters must satisfy low <= mode <= high, "
                    f"got low={low!r}, mode={mode!r}, high={high!r}."
                )
            return {"low": low, "mode": mode, "high": high}
        case "bernoulli":
            _check_parameters(distribution, parameters, frozenset({"probability"}))
            probability = _required_real(distribution, parameters, "probability")
            if not 0.0 <= probability <= 1.0:
                raise AuthoringError(
                    f"bernoulli.probability must be between 0 and 1, "
                    f"got {parameters['probability']!r}."
                )
            return {"probability": probability}
        case "erlang":
            _check_parameters(distribution, parameters, frozenset({"shape", "scale"}))
            shape = _required_positive_int(distribution, parameters, "shape")
            scale = _optional_non_negative(distribution, parameters, "scale", 1.0)
            return {"shape": shape, "scale": scale}
        case "gamma":
            _check_parameters(distribution, parameters, frozenset({"shape", "scale"}))
            shape = _required_positive_real(distribution, parameters, "shape")
            scale = _optional_non_negative(distribution, parameters, "scale", 1.0)
            return {"shape": shape, "scale": scale}
        case "beta":
            _check_parameters(distribution, parameters, frozenset({"alpha", "beta"}))
            alpha = _required_positive_real(distribution, parameters, "alpha")
            beta_parameter = _required_positive_real(distribution, parameters, "beta")
            return {"alpha": alpha, "beta": beta_parameter}
        case "binomial":
            _check_parameters(distribution, parameters, frozenset({"trials", "probability"}))
            trials = _required_non_negative_int(distribution, parameters, "trials")
            probability = _required_real(distribution, parameters, "probability")
            if not 0.0 <= probability <= 1.0:
                raise AuthoringError(
                    f"binomial.probability must be between 0 and 1, "
                    f"got {parameters['probability']!r}."
                )
            return {"trials": trials, "probability": probability}
        case "poisson":
            _check_parameters(distribution, parameters, frozenset({"mean"}))
            mean = _required_non_negative_real(distribution, parameters, "mean")
            return {"mean": mean}
        case "lognormal":
            _check_parameters(distribution, parameters, frozenset({"mean", "std_dev"}))
            mean = _required_positive_real(distribution, parameters, "mean")
            std_dev = _required_non_negative_real(distribution, parameters, "std_dev")
            return {"mean": mean, "std_dev": std_dev}
        case "weibull":
            _check_parameters(distribution, parameters, frozenset({"shape", "scale"}))
            shape = _required_positive_real(distribution, parameters, "shape")
            scale = _optional_non_negative(distribution, parameters, "scale", 1.0)
            return {"shape": shape, "scale": scale}
        case "multivariate_discrete":
            _check_parameters(distribution, parameters, frozenset({"outcomes", "weights"}))
            if "outcomes" not in parameters:
                raise AuthoringError(
                    "Distribution 'multivariate_discrete' requires parameter 'outcomes'."
                )
            if "weights" not in parameters:
                raise AuthoringError(
                    "Distribution 'multivariate_discrete' requires parameter 'weights'."
                )
            try:
                outcomes, weights = normalize_multivariate_inputs(
                    parameters["outcomes"], parameters["weights"]
                )
            except DistributionParameterError as exc:
                raise AuthoringError(f"multivariate_discrete: {exc}") from exc
            return {"outcomes": outcomes, "weights": weights}
        case _:  # pragma: no cover - name is validated before normalization
            raise AuthoringError(f"Unsupported distribution {distribution!r}.")


class Distribution:
    """Immutable distribution name and validated parameter mapping.

    Parameters may be passed as a mapping or as keyword arguments::

        Distribution("exponential", mean=4.0)
        Distribution("uniform", {"low": 0.0, "high": 1.0})
        Distribution("gamma", shape=2.5, scale=2.0)
        Distribution("lognormal", mean=10.0, std_dev=2.0)

    The positive Gaussian legacy ``GAUSS`` distribution is exposed as
    ``"positive_normal"`` (with ``"positive_gaussian"`` as an alias). ``gamma``,
    ``erlang``, and ``weibull`` use explicit shape/scale parameters;
    ``lognormal`` uses the mean and standard deviation of the variable itself.
    ``multivariate_discrete`` accepts ``outcomes`` and ``weights`` and returns
    outcome tuples.
    """

    __slots__ = ("_name", "_parameters")

    def __init__(
        self,
        name: str,
        parameters: DistributionParameters | None = None,
        **kwargs: object,
    ) -> None:
        canonical = _canonical_name(name)
        raw = _raw_parameters(parameters, kwargs)
        normalized = _normalize_parameters(canonical, raw)
        self._name = canonical
        self._parameters: DistributionParameters = MappingProxyType(normalized)

    @property
    def name(self) -> str:
        """Canonical distribution name."""
        return self._name

    @property
    def parameters(self) -> DistributionParameters:
        """Read-only mapping of validated distribution parameters."""
        return self._parameters

    def sample(self, stream: RandomStream) -> DistributionSample:
        """Draw one variate from ``stream`` according to this distribution."""
        from gliderx.distributions.sampling import sample

        return sample(stream, self)

    def __repr__(self) -> str:
        arguments = "".join(f", {name}={value!r}" for name, value in self.parameters.items())
        return f"Distribution({self.name!r}{arguments})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Distribution):
            return NotImplemented
        return self.name == other.name and dict(self.parameters) == dict(other.parameters)

    def __hash__(self) -> int:
        return hash((self.name, tuple(self.parameters.items())))

    def __reduce__(self) -> tuple[type[Distribution], tuple[str, dict[str, object]]]:
        return (type(self), (self._name, dict(self._parameters)))


type DistributionSource = Distribution | str | tuple[str, DistributionParameters]


def coerce_distribution(value: object, *, label: str) -> Distribution:
    """Coerce a distribution name, tuple, or :class:`Distribution` to an object."""
    if isinstance(value, Distribution):
        return value
    try:
        if isinstance(value, str):
            return Distribution(value)
        if isinstance(value, tuple):
            items = cast("tuple[object, ...]", value)
            if len(items) == 2:
                name, parameters = items
                if isinstance(name, str) and isinstance(parameters, Mapping):
                    return Distribution(name, cast("DistributionParameters", parameters))
    except AuthoringError as exc:
        raise AuthoringError(f"{label}: {exc}") from exc
    raise AuthoringError(
        f"{label} must be a Distribution, a distribution name, or a "
        f"(name, parameters) tuple, got {value!r}."
    )


__all__ = [
    "Distribution",
    "DistributionSample",
    "DistributionSource",
    "coerce_distribution",
]
