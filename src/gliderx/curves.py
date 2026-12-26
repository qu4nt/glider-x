"""Empirical curves and frequency distributions (legacy ``GFUNCTIONS``).

A :class:`Curve` is defined by pairs ``(argument, value)`` and one of five
modes:

* ``disc`` — discrete lookup; defined only at the listed arguments.
* ``stair`` — right-continuous piecewise-constant interpolation.
* ``polyg`` — piecewise-linear interpolation.
* ``spline`` — natural cubic-spline interpolation.
* ``freq`` — frequency distribution; the second pair element is a
  non-negative weight and :meth:`Curve.sample` draws the argument value.

Interpolation modes never extrapolate: evaluating outside the declared domain
raises :class:`~gliderx.kernel.errors.CurveDomainError`. Frequency sampling
draws from an explicit supplied :class:`~gliderx.kernel.random.RandomStream`
(or a named stream from a :class:`~gliderx.kernel.random.RandomStreams`).
"""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from enum import IntEnum, StrEnum
from typing import cast

from gliderx.errors import AuthoringError
from gliderx.kernel.errors import CurveDomainError, CurveError, CurveModeError
from gliderx.kernel.random import RandomStream, RandomStreams
from gliderx.spec.model import CurveMode, CurveSpec, CurveValue

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _label(mode: CurveMode, name: str | None) -> str:
    if name is None:
        return f"Curve ({mode.value})"
    return f"Curve {name!r} ({mode.value})"


def _curve_name(value: object, *, label: str = "Curve name") -> str:
    if not isinstance(value, str) or _NAME_RE.fullmatch(value) is None:
        raise AuthoringError(f"{label} must be a lowercase snake_case identifier, got {value!r}.")
    return value


def _coerce_mode(mode: object) -> CurveMode:
    if isinstance(mode, CurveMode):
        return mode
    if isinstance(mode, str):
        try:
            return CurveMode(mode.strip().lower())
        except ValueError:
            pass
    allowed = ", ".join(item.value for item in CurveMode)
    raise AuthoringError(f"Curve mode must be one of {allowed}; got {mode!r}.")


def _real_value(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AuthoringError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise AuthoringError(f"{label} must be a finite real number, got {value!r}.")
    return 0.0 if result == 0 else result


def _scalar_value(value: object, *, label: str) -> CurveValue:
    if isinstance(value, bool):
        raise AuthoringError(f"{label} must be a real number or string, got {value!r}.")
    if isinstance(value, IntEnum):
        return value
    if isinstance(value, StrEnum):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AuthoringError(f"{label} must be finite, got {value!r}.")
        return 0.0 if not value else float(value)
    if isinstance(value, str):
        return str(value)
    raise AuthoringError(f"{label} must be a real number or string, got {value!r}.")


def _portable_scalar(value: CurveValue) -> CurveValue:
    if isinstance(value, IntEnum):
        return int(value)
    if isinstance(value, StrEnum):
        return str(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return 0.0 if not value else float(value)
    return str(value)


def _is_curve_spec(value: object) -> bool:
    return isinstance(value, CurveSpec)


def _is_disc_argument(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float, str))


def _is_plot_sample_count(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 2


def _is_random_stream(value: object) -> bool:
    return isinstance(value, RandomStream)


def _parse_pairs(points: object) -> list[tuple[object, object]]:
    if isinstance(points, (str, bytes, bytearray)) or not isinstance(points, Iterable):
        raise AuthoringError("Curve points must be an iterable of (argument, value) pairs.")
    items = cast("Iterable[object]", points)
    pairs: list[tuple[object, object]] = []
    for index, item in enumerate(items):
        if isinstance(item, (str, bytes, bytearray)) or not isinstance(item, Sequence):
            raise AuthoringError(
                f"Curve point {index} must be an (argument, value) pair, got {item!r}."
            )
        pair = cast("Sequence[object]", item)
        if len(pair) != 2:
            raise AuthoringError(
                f"Curve point {index} must be an (argument, value) pair, got {item!r}."
            )
        pairs.append((pair[0], pair[1]))
    if not pairs:
        raise AuthoringError("Curve requires at least one point.")
    return pairs


def _spline_second_derivatives(xs: tuple[float, ...], ys: tuple[float, ...]) -> tuple[float, ...]:
    """Return natural cubic-spline second derivatives at the knots."""
    count = len(xs)
    if count == 2:
        return (0.0, 0.0)
    widths = [xs[index + 1] - xs[index] for index in range(count - 1)]
    interior = count - 2
    lower = [0.0] * interior
    diagonal = [0.0] * interior
    upper = [0.0] * interior
    rhs = [0.0] * interior
    for row in range(interior):
        index = row + 1
        left_width = widths[index - 1]
        right_width = widths[index]
        lower[row] = left_width
        diagonal[row] = 2.0 * (left_width + right_width)
        upper[row] = right_width
        rhs[row] = 6.0 * (
            (ys[index + 1] - ys[index]) / right_width - (ys[index] - ys[index - 1]) / left_width
        )
    modified_upper = [0.0] * interior
    modified_rhs = [0.0] * interior
    for row in range(interior):
        previous = row - 1
        denominator = diagonal[row]
        if row > 0:
            denominator -= lower[row] * modified_upper[previous]
        modified_upper[row] = upper[row] / denominator if row < interior - 1 else 0.0
        numerator = rhs[row]
        if row > 0:
            numerator -= lower[row] * modified_rhs[previous]
        modified_rhs[row] = numerator / denominator
    second = [0.0] * count
    second[count - 2] = modified_rhs[interior - 1]
    for row in range(interior - 2, -1, -1):
        second[row + 1] = modified_rhs[row] - modified_upper[row] * second[row + 2]
    return tuple(second)


class Curve:
    """Validated empirical curve or frequency distribution.

    Args:
        mode: One of ``disc``, ``stair``, ``polyg``, ``spline``, or ``freq``
            (case-insensitive).
        points: Iterable of ``(argument, value)`` pairs. For ``freq`` the second
            element is a non-negative probability weight.
        name: Optional lowercase snake_case name, required when attaching the
            curve to a model.
    """

    __slots__ = (
        "_cumulative",
        "_mode",
        "_name",
        "_numeric_points",
        "_points",
        "_spline_second",
        "_total_weight",
        "_weights",
    )

    def __init__(
        self,
        mode: str | CurveMode,
        points: Iterable[tuple[object, object]],
        *,
        name: str | None = None,
    ) -> None:
        resolved_mode = _coerce_mode(mode)
        resolved_name = None if name is None else _curve_name(name)
        raw_pairs = _parse_pairs(points)

        normalized: list[tuple[CurveValue, CurveValue]] = []
        numeric: list[tuple[float, float]] = []
        weights: list[float] = []
        cumulative: list[float] = []
        total_weight = 0.0

        if resolved_mode in (CurveMode.STAIR, CurveMode.POLYG, CurveMode.SPLINE):
            if len(raw_pairs) < 2:
                raise AuthoringError(
                    f"Curve mode {resolved_mode.value!r} requires at least two points."
                )
            previous: float | None = None
            for index, (raw_argument, raw_value) in enumerate(raw_pairs):
                argument = _real_value(raw_argument, label=f"Curve point {index} argument")
                value = _real_value(raw_value, label=f"Curve point {index} value")
                if previous is not None and argument <= previous:
                    raise AuthoringError(
                        "Curve points must have strictly increasing arguments; "
                        f"point {index} argument {argument!r} follows {previous!r}."
                    )
                previous = argument
                normalized.append((argument, value))
                numeric.append((argument, value))
        elif resolved_mode is CurveMode.DISC:
            seen: set[CurveValue] = set()
            for index, (raw_argument, raw_value) in enumerate(raw_pairs):
                argument = _scalar_value(raw_argument, label=f"Curve point {index} argument")
                value = _scalar_value(raw_value, label=f"Curve point {index} value")
                if argument in seen:
                    raise AuthoringError(
                        f"Curve point {index} repeats argument {argument!r}; "
                        "DISC arguments must be unique."
                    )
                seen.add(argument)
                normalized.append((argument, value))
        else:
            seen = set()
            running = 0.0
            for index, (raw_argument, raw_weight) in enumerate(raw_pairs):
                argument = _scalar_value(raw_argument, label=f"Curve point {index} argument")
                weight = _real_value(raw_weight, label=f"Curve point {index} weight")
                if weight < 0:
                    raise AuthoringError(
                        f"Curve point {index} weight must be non-negative, got {weight!r}."
                    )
                if argument in seen:
                    raise AuthoringError(
                        f"Curve point {index} repeats argument {argument!r}; "
                        "FREQ arguments must be unique."
                    )
                seen.add(argument)
                weights.append(weight)
                normalized.append((argument, weight))
                running += weight
                cumulative.append(running)
            total_weight = running
            if not math.isfinite(total_weight) or total_weight <= 0:
                raise AuthoringError(
                    "FREQ curves require a finite total weight greater than zero, "
                    f"got {total_weight!r}."
                )

        self._name = resolved_name
        self._mode = resolved_mode
        self._points = tuple(normalized)
        self._numeric_points = tuple(numeric)
        self._weights = tuple(weights)
        self._cumulative = tuple(cumulative)
        self._total_weight = total_weight
        if resolved_mode is CurveMode.SPLINE:
            xs = tuple(pair[0] for pair in self._numeric_points)
            ys = tuple(pair[1] for pair in self._numeric_points)
            self._spline_second = _spline_second_derivatives(xs, ys)
        else:
            self._spline_second = ()

    @classmethod
    def disc(
        cls,
        points: Iterable[tuple[object, object]],
        *,
        name: str | None = None,
    ) -> Curve:
        """Create a discrete lookup curve defined only at the listed arguments."""
        return cls(CurveMode.DISC, points, name=name)

    @classmethod
    def stair(
        cls,
        points: Iterable[tuple[object, object]],
        *,
        name: str | None = None,
    ) -> Curve:
        """Create a right-continuous piecewise-constant curve."""
        return cls(CurveMode.STAIR, points, name=name)

    @classmethod
    def polyg(
        cls,
        points: Iterable[tuple[object, object]],
        *,
        name: str | None = None,
    ) -> Curve:
        """Create a piecewise-linear interpolation curve."""
        return cls(CurveMode.POLYG, points, name=name)

    @classmethod
    def spline(
        cls,
        points: Iterable[tuple[object, object]],
        *,
        name: str | None = None,
    ) -> Curve:
        """Create a natural cubic-spline interpolation curve."""
        return cls(CurveMode.SPLINE, points, name=name)

    @classmethod
    def freq(
        cls,
        points: Iterable[tuple[object, object]],
        *,
        name: str | None = None,
    ) -> Curve:
        """Create a frequency distribution weighted by the second pair element."""
        return cls(CurveMode.FREQ, points, name=name)

    @classmethod
    def from_spec(cls, spec: CurveSpec) -> Curve:
        """Build a curve from an immutable :class:`~gliderx.spec.CurveSpec`."""
        if not _is_curve_spec(spec):
            raise AuthoringError("Curve.from_spec() requires a CurveSpec.")
        return cls(spec.mode, spec.points, name=spec.name)

    @property
    def name(self) -> str | None:
        """Curve name, or ``None`` when unnamed."""
        return self._name

    @property
    def mode(self) -> CurveMode:
        """Interpolation or frequency mode."""
        return self._mode

    @property
    def points(self) -> tuple[tuple[CurveValue, CurveValue], ...]:
        """Normalized ``(argument, value)`` pairs."""
        return self._points

    @property
    def arguments(self) -> tuple[CurveValue, ...]:
        """Arguments (first pair elements) in declaration order."""
        return tuple(pair[0] for pair in self._points)

    @property
    def values(self) -> tuple[CurveValue, ...]:
        """Values (second pair elements) in declaration order.

        For ``freq`` curves these are the raw non-negative weights; use
        :attr:`probabilities` for normalized probabilities.
        """
        return tuple(pair[1] for pair in self._points)

    @property
    def domain(self) -> tuple[float, float] | None:
        """Inclusive numeric domain for interpolating curves, else ``None``."""
        if self._mode in (CurveMode.DISC, CurveMode.FREQ):
            return None
        return (self._numeric_points[0][0], self._numeric_points[-1][0])

    @property
    def weights(self) -> tuple[float, ...]:
        """Raw non-negative weights of a ``freq`` curve."""
        if self._mode is not CurveMode.FREQ:
            raise CurveModeError(
                f"{_label(self._mode, self._name)} does not have frequency weights; "
                "only freq curves do."
            )
        return self._weights

    @property
    def probabilities(self) -> tuple[float, ...]:
        """Normalized outcome probabilities of a ``freq`` curve."""
        if self._mode is not CurveMode.FREQ:
            raise CurveModeError(
                f"{_label(self._mode, self._name)} does not have probabilities; "
                "only freq curves do."
            )
        return tuple(weight / self._total_weight for weight in self._weights)

    @property
    def cumulative_probabilities(self) -> tuple[float, ...]:
        """Cumulative normalized probabilities of a ``freq`` curve."""
        probabilities = self.probabilities
        running = 0.0
        cumulative: list[float] = []
        for probability in probabilities:
            running += probability
            cumulative.append(running)
        cumulative[-1] = 1.0
        return tuple(cumulative)

    def with_name(self, name: str | None) -> Curve:
        """Return a copy of this curve with a different (or cleared) name."""
        return Curve(self._mode, self._points, name=name)

    def to_spec(self, name: str | None = None, *, description: str = "") -> CurveSpec:
        """Convert this curve to an immutable portable :class:`CurveSpec`."""
        resolved_name = self._name if name is None else _curve_name(name)
        if resolved_name is None:
            raise AuthoringError(
                "Curve.to_spec() requires a name; set name=... or pass name explicitly."
            )
        points = tuple(
            (_portable_scalar(argument), _portable_scalar(value))
            for argument, value in self._points
        )
        return CurveSpec(
            name=resolved_name,
            mode=self._mode,
            points=points,
            description=description,
        )

    def evaluate(self, argument: CurveValue) -> CurveValue:
        """Evaluate the curve at ``argument``.

        Raises:
            CurveDomainError: If ``argument`` is outside the curve's domain or,
                for ``disc``, not one of the declared arguments.
            CurveModeError: If called on a ``freq`` curve.
        """
        if self._mode is CurveMode.FREQ:
            raise CurveModeError(
                f"{_label(self._mode, self._name)} is a frequency distribution "
                "and cannot be evaluated; use sample(stream)."
            )
        if self._mode is CurveMode.DISC:
            raw_argument: object = argument
            if not _is_disc_argument(raw_argument):
                raise self._domain_error(argument)
            if isinstance(raw_argument, float) and not math.isfinite(raw_argument):
                raise self._domain_error(argument)
            for point_argument, point_value in self._points:
                if point_argument == raw_argument:
                    return point_value
            raise self._domain_error(argument)

        numeric_argument = _evaluation_real(argument)
        if numeric_argument is None:
            raise self._domain_error(argument)
        xs = tuple(pair[0] for pair in self._numeric_points)
        ys = tuple(pair[1] for pair in self._numeric_points)
        if numeric_argument < xs[0] or numeric_argument > xs[-1]:
            raise self._domain_error(argument)
        if numeric_argument == xs[-1]:
            return ys[-1]
        index = bisect_right(xs, numeric_argument) - 1
        if numeric_argument == xs[index]:
            return ys[index]
        if self._mode is CurveMode.STAIR:
            return ys[index]
        if self._mode is CurveMode.POLYG:
            x0, y0 = xs[index], ys[index]
            x1, y1 = xs[index + 1], ys[index + 1]
            return y0 + (y1 - y0) * (numeric_argument - x0) / (x1 - x0)
        width = xs[index + 1] - xs[index]
        left = (xs[index + 1] - numeric_argument) / width
        right = (numeric_argument - xs[index]) / width
        m0 = self._spline_second[index]
        m1 = self._spline_second[index + 1]
        return (
            ys[index] * left
            + ys[index + 1] * right
            + (m0 * (left**3 - left) + m1 * (right**3 - right)) * width * width / 6.0
        )

    def __call__(self, argument: CurveValue) -> CurveValue:
        """Alias for :meth:`evaluate`."""
        return self.evaluate(argument)

    def sample(
        self,
        stream: RandomStream | RandomStreams,
        key: str | None = None,
        *,
        antithetic: bool = False,
    ) -> CurveValue:
        """Draw one outcome from a ``freq`` curve.

        ``stream`` may be a configured :class:`RandomStream` or a
        :class:`RandomStreams` collection together with a stream ``key``.
        Sampling consumes exactly one uniform primitive from that stream and is
        therefore reproducible for a fixed stream state; antithetic streams
        remain paired.
        """
        if self._mode is not CurveMode.FREQ:
            raise CurveModeError(
                f"{_label(self._mode, self._name)} is not a frequency distribution; "
                "only freq curves support sample(stream)."
            )
        resolved_stream = self._resolve_stream(stream, key=key, antithetic=antithetic)
        target = resolved_stream.uniform() * self._total_weight
        for point, cumulative in zip(self._points, self._cumulative, strict=True):
            if cumulative > target:
                return point[0]
        return self._points[-1][0]

    def plot_data(self, samples: int = 200) -> dict[str, object]:
        """Return JSON-friendly inspection data for plotting the curve.

        For ``disc`` and ``freq`` the returned mapping includes the declared
        points; ``freq`` also includes raw weights, normalized probabilities,
        and cumulative probabilities. Interpolating curves include a sampled
        ``x``/``y`` grid over the inclusive domain and the original points.
        """
        if not _is_plot_sample_count(samples):
            raise AuthoringError(f"Plot samples must be an integer >= 2, got {samples!r}.")
        points = [
            [_portable_scalar(argument), _portable_scalar(value)]
            for argument, value in self._points
        ]
        data: dict[str, object] = {
            "name": self._name,
            "mode": self._mode.value,
            "points": points,
        }
        if self._mode is CurveMode.FREQ:
            data["arguments"] = [_portable_scalar(pair[0]) for pair in self._points]
            data["weights"] = list(self._weights)
            data["probabilities"] = list(self.probabilities)
            data["cumulative_probabilities"] = list(self.cumulative_probabilities)
            return data
        if self._mode is CurveMode.DISC:
            data["x"] = [_portable_scalar(pair[0]) for pair in self._points]
            data["y"] = [_portable_scalar(pair[1]) for pair in self._points]
            return data
        start = self._numeric_points[0][0]
        end = self._numeric_points[-1][0]
        grid_x: list[float] = []
        grid_y: list[float] = []
        for index in range(samples):
            argument = start + (end - start) * index / (samples - 1)
            grid_x.append(argument)
            grid_y.append(cast("float", self.evaluate(argument)))
        data["domain"] = [start, end]
        data["x"] = grid_x
        data["y"] = grid_y
        return data

    def _resolve_stream(
        self,
        stream: RandomStream | RandomStreams,
        *,
        key: str | None,
        antithetic: bool,
    ) -> RandomStream:
        raw_stream: object = stream
        if isinstance(raw_stream, RandomStreams):
            if key is None:
                raise CurveError("Curve.sample() with RandomStreams requires a stream key.")
            return raw_stream.stream(key, antithetic=antithetic)
        if _is_random_stream(raw_stream):
            if key is not None:
                raise CurveError("Curve.sample() with RandomStream does not accept a stream key.")
            if antithetic:
                raise CurveError(
                    "Curve.sample() antithetic=True requires a RandomStreams and stream key."
                )
            return raw_stream
        raise CurveError(
            f"Curve.sample() requires a RandomStream or RandomStreams, got {type(stream).__name__}."
        )

    def _domain_error(self, argument: object) -> CurveDomainError:
        label = _label(self._mode, self._name)
        if self._mode is CurveMode.DISC:
            return CurveDomainError(
                f"{label} is not defined for argument {argument!r}; "
                f"defined arguments are {self.arguments!r}."
            )
        return CurveDomainError(
            f"{label} is not defined for argument {argument!r}; "
            f"domain is [{self.domain[0]!r}, {self.domain[1]!r}]."
            if self.domain is not None
            else f"{label} is not defined for argument {argument!r}."
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Curve):
            return NotImplemented
        return (
            self._name == other._name
            and self._mode == other._mode
            and self._points == other._points
        )

    def __repr__(self) -> str:
        return f"Curve(name={self._name!r}, mode={self._mode.value!r}, points={self._points!r})"


def _evaluation_real(argument: object) -> float | None:
    if isinstance(argument, bool) or not isinstance(argument, (int, float)):
        return None
    value = float(argument)
    if not math.isfinite(value):
        return None
    return value


__all__ = ["Curve", "CurveMode"]
