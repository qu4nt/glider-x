"""Named metrics, numeric trajectories, and immutable result snapshots."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import InvalidTimeError, ResultError

_RESULT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")

type MetricValue = float | int | bool | str | None


def _validate_name(name: object, *, label: str) -> str:
    if not isinstance(name, str) or _RESULT_NAME_RE.fullmatch(name) is None:
        raise ResultError(
            f"{label} must be a dotted identifier of letters, digits, and underscores, "
            f"got {name!r}."
        )
    return name


def _finite_real(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResultError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise ResultError(f"{label} must be a finite real number, got {value!r}.")
    return result


def _validate_metric_value(value: object, *, label: str) -> MetricValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultError(f"{label} must not be NaN or infinite.")
        return value
    raise ResultError(
        f"{label} must be a scalar metric value (float, int, bool, str, or None), "
        f"got {type(value).__name__}."
    )


def _validate_metadata_value(value: object, *, label: str) -> object:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultError(f"{label} must not be NaN or infinite.")
        return value
    if isinstance(value, tuple):
        items = cast("tuple[object, ...]", value)
        return tuple(
            _validate_metadata_value(item, label=f"{label}[{index}]")
            for index, item in enumerate(items)
        )
    raise ResultError(f"{label} must be a scalar or tuple of scalars, got {type(value).__name__}.")


def _result_time(value: object, *, label: str) -> float:
    try:
        return coerce_time(value, name=label)
    except InvalidTimeError as exc:
        raise ResultError(str(exc)) from exc


@dataclass(frozen=True, slots=True)
class Metric:
    """One named scalar metric value with optional unit and description."""

    name: str
    value: MetricValue
    unit: str | None = None
    description: str = ""

    def __post_init__(self) -> None:
        _validate_name(self.name, label="Metric name")
        _validate_metric_value(self.value, label=f"Metric {self.name!r}")


@dataclass(frozen=True, slots=True)
class Trajectory:
    """Named numeric time series with non-decreasing observation times."""

    name: str
    times: tuple[float, ...]
    values: tuple[float, ...]
    unit: str | None = None
    description: str = ""

    def __post_init__(self) -> None:
        _validate_name(self.name, label="Trajectory name")
        if not self.times:
            raise ResultError(f"Trajectory {self.name!r} must contain at least one point.")
        if len(self.times) != len(self.values):
            raise ResultError(
                f"Trajectory {self.name!r} has {len(self.times)} times and "
                f"{len(self.values)} values."
            )
        previous = -1.0
        for index, time in enumerate(self.times):
            point_time = _result_time(time, label=f"Trajectory {self.name!r} time[{index}]")
            if point_time < previous:
                raise ResultError(f"Trajectory {self.name!r} times must be non-decreasing.")
            previous = point_time
        for index, value in enumerate(self.values):
            _finite_real(value, label=f"Trajectory {self.name!r} value[{index}]")

    @property
    def last_time(self) -> float:
        """Time of the last recorded point."""
        return self.times[-1]

    @property
    def last_value(self) -> float:
        """Value of the last recorded point."""
        return self.values[-1]

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation."""
        return {
            "name": self.name,
            "unit": self.unit,
            "description": self.description,
            "times": list(self.times),
            "values": list(self.values),
        }


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Immutable, report-ready snapshot of named metrics and trajectories."""

    metrics: tuple[Metric, ...] = ()
    trajectories: tuple[Trajectory, ...] = ()
    metadata: tuple[tuple[str, object], ...] = ()

    def metric(self, name: str) -> Metric | None:
        """Return a metric by name, or ``None`` when absent."""
        for metric in self.metrics:
            if metric.name == name:
                return metric
        return None

    def value(self, name: str) -> MetricValue:
        """Return a metric value by name.

        Raises:
            KeyError: If no metric with that name is present.
        """
        metric = self.metric(name)
        if metric is None:
            raise KeyError(f"Unknown metric {name!r}.")
        return metric.value

    def metric_values(self) -> dict[str, MetricValue]:
        """Return all metric values keyed by metric name."""
        return {metric.name: metric.value for metric in self.metrics}

    def trajectory(self, name: str) -> Trajectory | None:
        """Return a trajectory by name, or ``None`` when absent."""
        for trajectory in self.trajectories:
            if trajectory.name == name:
                return trajectory
        return None

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible structured view of the result."""
        return {
            "metrics": {
                metric.name: {
                    "value": metric.value,
                    "unit": metric.unit,
                    "description": metric.description,
                }
                for metric in self.metrics
            },
            "trajectories": {
                trajectory.name: trajectory.to_dict() for trajectory in self.trajectories
            },
            "metadata": dict(self.metadata),
        }

    def format_text(self, *, title: str | None = None) -> str:
        """Render a deterministic plain-text report without performing I/O."""
        lines = [title if title is not None else "Simulation result", "", "Metrics:"]
        if self.metrics:
            for metric in self.metrics:
                unit = f" [{metric.unit}]" if metric.unit is not None else ""
                description = f" - {metric.description}" if metric.description else ""
                lines.append(f"  {metric.name} = {metric.value!r}{unit}{description}")
        else:
            lines.append("  (none)")

        lines.extend(["", "Trajectories:"])
        if self.trajectories:
            for trajectory in self.trajectories:
                unit = f" [{trajectory.unit}]" if trajectory.unit is not None else ""
                lines.append(
                    f"  {trajectory.name}: {len(trajectory.times)} points, "
                    f"last={trajectory.last_value!r} at t={trajectory.last_time!r}{unit}"
                )
        else:
            lines.append("  (none)")

        if self.metadata:
            lines.extend(["", "Metadata:"])
            for key, value in self.metadata:
                lines.append(f"  {key} = {value!r}")
        return "\n".join(lines)


@dataclass(slots=True)
class _TrajectoryData:
    unit: str | None
    description: str
    times: list[float]
    values: list[float]


class ResultBuilder:
    """Mutable collector that produces immutable :class:`SimulationResult` snapshots."""

    __slots__ = ("_metadata", "_metrics", "_trajectories")

    def __init__(self, *, metadata: Mapping[str, object] | None = None) -> None:
        self._metrics: dict[str, Metric] = {}
        self._trajectories: dict[str, _TrajectoryData] = {}
        self._metadata: dict[str, object] = {}
        if metadata is not None:
            for key, value in metadata.items():
                validated_key = _validate_name(key, label="Metadata key")
                self._metadata[validated_key] = _validate_metadata_value(
                    value, label=f"Metadata {key!r}"
                )

    def set_metric(
        self,
        name: str,
        value: MetricValue,
        *,
        unit: str | None = None,
        description: str = "",
    ) -> None:
        """Add or replace a named scalar metric."""
        validated_name = _validate_name(name, label="Metric name")
        validated_value = _validate_metric_value(value, label=f"Metric {name!r}")
        self._metrics[validated_name] = Metric(
            name=validated_name,
            value=validated_value,
            unit=unit,
            description=description,
        )

    def set_metrics(self, metrics: Mapping[str, MetricValue]) -> None:
        """Add or replace several named scalar metrics."""
        for name, value in metrics.items():
            self.set_metric(name, value)

    def metric(self, name: str) -> Metric | None:
        """Return a currently recorded metric by name, or ``None``."""
        validated_name = _validate_name(name, label="Metric name")
        return self._metrics.get(validated_name)

    def observe(
        self,
        name: str,
        value: float,
        at_time: float,
        *,
        unit: str | None = None,
        description: str = "",
    ) -> None:
        """Append one point to a named numeric trajectory.

        Times must be non-decreasing per trajectory. Units/descriptions may be
        filled in on later points but may not conflict with existing values.
        """
        validated_name = _validate_name(name, label="Trajectory name")
        point_time = _result_time(at_time, label=f"Trajectory {name!r} time")
        point_value = _finite_real(value, label=f"Trajectory {name!r} value")
        trajectory = self._trajectories.get(validated_name)
        if trajectory is None:
            self._trajectories[validated_name] = _TrajectoryData(
                unit=unit,
                description=description,
                times=[point_time],
                values=[point_value],
            )
            return
        if trajectory.times and point_time < trajectory.times[-1]:
            raise ResultError(
                f"Trajectory {validated_name!r} time {point_time} precedes its last "
                f"point at {trajectory.times[-1]}."
            )
        if unit is not None:
            if trajectory.unit is not None and trajectory.unit != unit:
                raise ResultError(
                    f"Trajectory {validated_name!r} unit conflicts with earlier points."
                )
            trajectory.unit = unit
        if description:
            if trajectory.description and trajectory.description != description:
                raise ResultError(
                    f"Trajectory {validated_name!r} description conflicts with earlier points."
                )
            trajectory.description = description
        trajectory.times.append(point_time)
        trajectory.values.append(point_value)

    def snapshot(self) -> SimulationResult:
        """Return an immutable snapshot; later builder changes do not affect it."""
        metrics = tuple(self._metrics[name] for name in sorted(self._metrics))
        trajectories = tuple(
            Trajectory(
                name=name,
                times=tuple(self._trajectories[name].times),
                values=tuple(self._trajectories[name].values),
                unit=self._trajectories[name].unit,
                description=self._trajectories[name].description,
            )
            for name in sorted(self._trajectories)
        )
        metadata = tuple((key, self._metadata[key]) for key in sorted(self._metadata))
        return SimulationResult(
            metrics=metrics,
            trajectories=trajectories,
            metadata=metadata,
        )
