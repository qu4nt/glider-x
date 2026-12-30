"""Metric catalogue, standard kernel metric definitions, and result validation.

A metric definition records the metric name, documented definition,
unit, aggregation level, and origin. Standard kernel metrics are supplied as
family templates (for example ``queue.<list>.length.mean``) and resolve to
concrete definitions for the actual list, node, table, input, or autonomous
node name. Models may declare additional named metrics with
``Model.add_metric(...)``.

Aggregation levels describe how a metric may be used statistically:

- ``replication``: one scalar observation per replication, suitable for
  across-replication aggregation and inference;
- ``time_series``: observations sampled within a replication and not
  independent across time points;
- ``table``: structured event/row output within a replication.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from gliderx.kernel.results import SimulationResult

METRIC_CATALOGUE_SCHEMA_VERSION = "0.1"
"""Version of the serialized metric-catalogue schema."""

METRIC_CATALOGUE_KIND = "metric_catalogue"
"""Document kind for serialized metric catalogues."""

_METRIC_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
_PLACEHOLDER_RE = re.compile(r"<([a-z_]+)>")
_IDENTIFIER = r"[a-z][a-z0-9_]*"
_DOTTED_IDENTIFIER = r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*"
_PLACEHOLDER_PATTERNS: dict[str, str] = {
    "list": _DOTTED_IDENTIFIER,
    "node": _IDENTIFIER,
    "table": _IDENTIFIER,
    "input": _IDENTIFIER,
    "autonomous": _IDENTIFIER,
    "index": r"\d+",
}


class MetricCatalogueError(ValueError):
    """Raised for invalid metric definitions, duplicate definitions, or failed checks."""


class MetricAggregation(StrEnum):
    """Statistical aggregation level of a metric."""

    REPLICATION = "replication"
    TIME_SERIES = "time_series"
    TABLE = "table"


class MetricOrigin(StrEnum):
    """Source of a metric definition."""

    STANDARD = "standard"
    MODEL = "model"


class MetricCatalogueIssueCode(StrEnum):
    """Machine-readable categories for metric-catalogue verification issues."""

    DUPLICATE_METRIC = "duplicate_metric"
    MISSING_METRIC = "missing_metric"
    UNDECLARED_METRIC = "undeclared_metric"


def _metric_name(value: object, *, label: str = "Metric name") -> str:
    if not isinstance(value, str) or _METRIC_NAME_RE.fullmatch(value) is None:
        raise MetricCatalogueError(
            f"{label} must be a dotted identifier of letters, digits, and underscores, "
            f"got {value!r}."
        )
    return value


def _document_mapping(data: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(data, Mapping):
        raise MetricCatalogueError(f"{label} must be a mapping.")
    raw = cast("Mapping[object, object]", data)
    if any(not isinstance(key, str) for key in raw):
        raise MetricCatalogueError(f"{label} keys must be strings.")
    return cast("Mapping[str, object]", raw)


def _description(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise MetricCatalogueError(f"{label} must be a string, got {value!r}.")
    return value


def _unit(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise MetricCatalogueError(f"{label} must be a string or None, got {value!r}.")
    return value


def _aggregation(value: object) -> MetricAggregation:
    if isinstance(value, MetricAggregation):
        return value
    if isinstance(value, str):
        try:
            return MetricAggregation(value)
        except ValueError as exc:
            raise MetricCatalogueError(
                f"Metric aggregation_level must be one of "
                f"{', '.join(repr(item.value) for item in MetricAggregation)}; got {value!r}."
            ) from exc
    raise MetricCatalogueError(
        f"Metric aggregation_level must be a MetricAggregation or string, got {value!r}."
    )


def _origin(value: object) -> MetricOrigin:
    if isinstance(value, MetricOrigin):
        return value
    if isinstance(value, str):
        try:
            return MetricOrigin(value)
        except ValueError as exc:
            raise MetricCatalogueError(
                f"Metric origin must be 'standard' or 'model', got {value!r}."
            ) from exc
    raise MetricCatalogueError(f"Metric origin must be a MetricOrigin or string, got {value!r}.")


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    """Documented metadata for one concrete metric name."""

    name: str
    description: str = ""
    unit: str | None = None
    aggregation_level: MetricAggregation = MetricAggregation.REPLICATION
    origin: MetricOrigin = MetricOrigin.MODEL

    def __post_init__(self) -> None:
        _metric_name(self.name)
        _description(self.description, label=f"Metric {self.name!r} description")
        _unit(self.unit, label=f"Metric {self.name!r} unit")
        object.__setattr__(self, "aggregation_level", _aggregation(self.aggregation_level))
        object.__setattr__(self, "origin", _origin(self.origin))

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation."""
        return {
            "name": self.name,
            "description": self.description,
            "unit": self.unit,
            "aggregation_level": self.aggregation_level.value,
            "origin": self.origin.value,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> MetricDefinition:
        """Decode a metric definition, rejecting missing and unknown keys."""
        values = _document_mapping(data, label="Metric definition")
        expected = {"name", "description", "unit", "aggregation_level", "origin"}
        missing = sorted(expected - set(values))
        unknown = sorted(set(values) - expected)
        if missing or unknown:
            problems: list[str] = []
            if missing:
                problems.append(f"missing key(s): {', '.join(missing)}")
            if unknown:
                problems.append(f"unknown key(s): {', '.join(unknown)}")
            raise MetricCatalogueError(f"Metric definition: {'; '.join(problems)}.")
        return cls(
            name=cast("str", values["name"]),
            description=cast("str", values["description"]),
            unit=cast("str | None", values["unit"]),
            aggregation_level=_aggregation(values["aggregation_level"]),
            origin=_origin(values["origin"]),
        )


@dataclass(frozen=True, slots=True)
class StandardMetricDefinition:
    """Template definition for a family of standard kernel metrics."""

    name_template: str
    description_template: str
    unit: str | None
    aggregation_level: MetricAggregation = MetricAggregation.REPLICATION
    pattern: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        template = self.name_template
        if not template:
            raise MetricCatalogueError("Standard metric name_template must be a non-empty string.")
        pieces: list[str] = []
        position = 0
        seen: set[str] = set()
        for match in _PLACEHOLDER_RE.finditer(template):
            pieces.append(re.escape(template[position : match.start()]))
            placeholder = match.group(1)
            if placeholder not in _PLACEHOLDER_PATTERNS:
                raise MetricCatalogueError(
                    f"Unknown standard metric placeholder <{placeholder}> in {template!r}."
                )
            if placeholder in seen:
                raise MetricCatalogueError(
                    f"Standard metric template {template!r} repeats placeholder <{placeholder}>."
                )
            seen.add(placeholder)
            pieces.append(f"(?P<{placeholder}>{_PLACEHOLDER_PATTERNS[placeholder]})")
            position = match.end()
        pieces.append(re.escape(template[position:]))
        object.__setattr__(self, "pattern", re.compile("^" + "".join(pieces) + "$"))
        _description(self.description_template, label=f"Standard metric {template!r} description")
        _unit(self.unit, label=f"Standard metric {template!r} unit")
        object.__setattr__(self, "aggregation_level", _aggregation(self.aggregation_level))

    def match(self, name: str) -> dict[str, str] | None:
        """Return placeholder values when ``name`` matches this family, else ``None``."""
        match = self.pattern.fullmatch(name)
        return None if match is None else match.groupdict()

    def concrete(
        self,
        name: str,
        groups: Mapping[str, str] | None = None,
    ) -> MetricDefinition:
        """Return a concrete metric definition for ``name``."""
        _metric_name(name)
        matched = self.match(name) if groups is None else dict(groups)
        if matched is None:
            raise MetricCatalogueError(
                f"Metric {name!r} does not match standard template {self.name_template!r}."
            )
        description = self.description_template
        for key, value in matched.items():
            description = description.replace(f"<{key}>", value)
        return MetricDefinition(
            name=name,
            description=description,
            unit=self.unit,
            aggregation_level=self.aggregation_level,
            origin=MetricOrigin.STANDARD,
        )


def _standard(
    name_template: str,
    unit: str | None,
    description_template: str,
    aggregation_level: MetricAggregation = MetricAggregation.REPLICATION,
) -> StandardMetricDefinition:
    return StandardMetricDefinition(
        name_template=name_template,
        description_template=description_template,
        unit=unit,
        aggregation_level=aggregation_level,
    )


STANDARD_METRICS: tuple[StandardMetricDefinition, ...] = (
    _standard(
        "simulation.end_time",
        "time",
        "Simulation time at which the run ended.",
    ),
    # Queue/list metrics
    _standard(
        "queue.<list>.length.mean",
        "messages",
        "Time-weighted mean number of messages in list '<list>' over the active observation window.",
    ),
    _standard(
        "queue.<list>.length.variance",
        "messages^2",
        "Time-weighted population variance of the number of messages in list '<list>'.",
    ),
    _standard(
        "queue.<list>.length.std_dev",
        "messages",
        "Time-weighted population standard deviation of the number of messages in list '<list>'.",
    ),
    _standard(
        "queue.<list>.length.min",
        "messages",
        "Minimum number of messages observed in list '<list>'.",
    ),
    _standard(
        "queue.<list>.length.max",
        "messages",
        "Maximum number of messages observed in list '<list>'.",
    ),
    _standard(
        "queue.<list>.length.final",
        "messages",
        "Number of messages in list '<list>' at the end of the observation window.",
    ),
    _standard(
        "queue.<list>.length.peak",
        "messages",
        "Peak number of messages observed in list '<list>' since statistics were reset.",
    ),
    _standard(
        "queue.<list>.entries",
        "messages",
        "Total number of messages inserted into list '<list>' since statistics were reset.",
    ),
    _standard(
        "queue.<list>.exits",
        "messages",
        "Total number of messages removed from list '<list>' since statistics were reset.",
    ),
    _standard(
        "queue.<list>.empty_time",
        "time",
        "Total time list '<list>' had length zero during the observation window.",
    ),
    _standard(
        "queue.<list>.empty_fraction",
        "ratio",
        "Fraction of the observation window during which list '<list>' was empty.",
    ),
    _standard(
        "queue.<list>.wait.count",
        "messages",
        "Number of completed stays in list '<list>' since statistics were reset.",
    ),
    _standard(
        "queue.<list>.wait.mean",
        "time",
        "Mean completed wait or residence time in list '<list>'.",
    ),
    _standard(
        "queue.<list>.wait.variance",
        "time^2",
        "Unbiased sample variance of completed wait or residence times in list '<list>'.",
    ),
    _standard(
        "queue.<list>.wait.std_dev",
        "time",
        "Unbiased sample standard deviation of completed wait or residence times in list '<list>'.",
    ),
    _standard(
        "queue.<list>.wait.min",
        "time",
        "Minimum completed wait or residence time in list '<list>'.",
    ),
    _standard(
        "queue.<list>.wait.max",
        "time",
        "Maximum completed wait or residence time in list '<list>'.",
    ),
    # Resource metrics
    _standard(
        "resource.<node>.capacity",
        "resource_units",
        "Current capacity of Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.admitted",
        "messages",
        "Number of admissions to Resource node '<node>' since statistics were reset.",
    ),
    _standard(
        "resource.<node>.departed",
        "messages",
        "Number of departures from Resource node '<node>' since statistics were reset.",
    ),
    _standard(
        "resource.<node>.active",
        "resource_units",
        "Number of currently active allocations at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.in_use.mean",
        "resource_units",
        "Time-weighted mean capacity in use at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.in_use.variance",
        "resource_units^2",
        "Time-weighted population variance of capacity in use at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.in_use.std_dev",
        "resource_units",
        "Time-weighted population standard deviation of capacity in use at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.in_use.min",
        "resource_units",
        "Minimum capacity in use observed at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.in_use.max",
        "resource_units",
        "Maximum capacity in use observed at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.in_use.final",
        "resource_units",
        "Capacity in use at Resource node '<node>' at the end of the observation window.",
    ),
    _standard(
        "resource.<node>.utilisation.mean",
        "ratio",
        "Time-weighted mean utilisation ratio of Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.utilisation.max",
        "ratio",
        "Maximum utilisation ratio observed at Resource node '<node>'.",
    ),
    _standard(
        "resource.<node>.allocated_time",
        "resource_units*time",
        "Integral of capacity in use over elapsed time at Resource node '<node>'.",
    ),
    # Exit metrics
    _standard(
        "exit.<node>.count",
        "messages",
        "Number of messages processed by Exit node '<node>' since statistics were reset.",
    ),
    _standard(
        "exit.<node>.sojourn.mean",
        "time",
        "Mean sojourn time of messages processed by Exit node '<node>'.",
    ),
    _standard(
        "exit.<node>.sojourn.variance",
        "time^2",
        "Unbiased sample variance of sojourn times at Exit node '<node>'.",
    ),
    _standard(
        "exit.<node>.sojourn.std_dev",
        "time",
        "Unbiased sample standard deviation of sojourn times at Exit node '<node>'.",
    ),
    _standard(
        "exit.<node>.sojourn.min",
        "time",
        "Minimum sojourn time of messages processed by Exit node '<node>'.",
    ),
    _standard(
        "exit.<node>.sojourn.max",
        "time",
        "Maximum sojourn time of messages processed by Exit node '<node>'.",
    ),
    # Frequency-table metrics
    _standard(
        "table.<table>.total",
        "observations",
        "Total number of observations tabulated in frequency table '<table>'.",
    ),
    _standard(
        "table.<table>.underflow",
        "observations",
        "Number of observations strictly below the first edge of frequency table '<table>'.",
    ),
    _standard(
        "table.<table>.overflow",
        "observations",
        "Number of observations at or above the last edge of frequency table '<table>'.",
    ),
    _standard(
        "table.<table>.interval_<index>.count",
        "observations",
        "Number of observations in bounded interval <index> of frequency table '<table>'.",
    ),
    _standard(
        "table.<table>.interval_<index>.relative_frequency",
        "ratio",
        "Relative frequency of observations in bounded interval <index> of frequency table '<table>'.",
    ),
    # Input and autonomous-node metrics
    _standard(
        "<input>.generated",
        "messages",
        "Messages generated by Input node '<input>'.",
    ),
    _standard(
        "<autonomous>.reported_at",
        "time",
        "Time at which Autonomous node '<autonomous>' ran.",
    ),
)
"""All standard kernel metric families with definition, unit, and aggregation level."""


@cache
def _match_standard(name: str) -> MetricDefinition | None:
    for family in STANDARD_METRICS:
        groups = family.match(name)
        if groups is not None:
            return family.concrete(name, groups)
    return None


def standard_metric_definition(name: str) -> MetricDefinition | None:
    """Return the concrete standard definition matching ``name``, or ``None``."""
    if _METRIC_NAME_RE.fullmatch(name) is None:
        return None
    return _match_standard(name)


@dataclass(frozen=True, slots=True)
class MetricCatalogueIssue:
    """One metric-catalogue verification finding."""

    code: MetricCatalogueIssueCode
    metric: str
    message: str
    path: str = ""

    def __str__(self) -> str:
        location = f" at {self.path}" if self.path else ""
        return f"{self.code.value}{location}: {self.message}"


@dataclass(frozen=True, slots=True)
class MetricCatalogueReport:
    """Immutable collection of metric-catalogue verification issues."""

    issues: tuple[MetricCatalogueIssue, ...] = ()

    @property
    def is_valid(self) -> bool:
        """Whether no duplicate, missing, or undeclared metric was reported."""
        return not self.issues

    @property
    def errors(self) -> tuple[MetricCatalogueIssue, ...]:
        """Alias for :attr:`issues`."""
        return self.issues

    def _metrics_for(self, code: MetricCatalogueIssueCode) -> tuple[str, ...]:
        seen: set[str] = set()
        names: list[str] = []
        for issue in self.issues:
            if issue.code is code and issue.metric not in seen:
                seen.add(issue.metric)
                names.append(issue.metric)
        return tuple(names)

    @property
    def duplicate_metrics(self) -> tuple[str, ...]:
        """Names that occurred more than once in the checked result."""
        return self._metrics_for(MetricCatalogueIssueCode.DUPLICATE_METRIC)

    @property
    def missing_metrics(self) -> tuple[str, ...]:
        """Required catalogue metric names absent from the checked result."""
        return self._metrics_for(MetricCatalogueIssueCode.MISSING_METRIC)

    @property
    def undeclared_metrics(self) -> tuple[str, ...]:
        """Observed metric names with no catalogue or standard definition."""
        return self._metrics_for(MetricCatalogueIssueCode.UNDECLARED_METRIC)

    def raise_for_errors(self, *, context: str = "metric catalogue check") -> None:
        """Raise :class:`MetricCatalogueError` if any issue was recorded."""
        if self.is_valid:
            return
        count = len(self.issues)
        lines = [f"{context} failed ({count} issue{'s' if count != 1 else ''}):"]
        lines.extend(f"- {issue}" for issue in self.issues)
        raise MetricCatalogueError("\n".join(lines))


@dataclass(frozen=True, slots=True)
class MetricCatalogue:
    """Immutable metric catalogue combining optional explicit definitions and standards."""

    definitions: tuple[MetricDefinition, ...] = ()
    include_standard: bool = True
    schema_version: str = METRIC_CATALOGUE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if type(self.include_standard) is not bool:
            raise MetricCatalogueError(
                f"MetricCatalogue include_standard must be a bool, got {self.include_standard!r}."
            )
        if not self.schema_version:
            raise MetricCatalogueError("MetricCatalogue schema_version must be a non-empty string.")
        raw_definitions: object = cast("object", self.definitions)
        if not isinstance(raw_definitions, tuple):
            raise MetricCatalogueError("MetricCatalogue definitions must be a tuple.")
        seen: set[str] = set()
        for definition in cast("tuple[object, ...]", raw_definitions):
            if not isinstance(definition, MetricDefinition):
                raise MetricCatalogueError(
                    "MetricCatalogue definitions must be MetricDefinition values."
                )
            if definition.name in seen:
                raise MetricCatalogueError(
                    f"Duplicate metric definition for {definition.name!r} in metric catalogue."
                )
            if self.include_standard and standard_metric_definition(definition.name) is not None:
                raise MetricCatalogueError(
                    f"Metric definition {definition.name!r} conflicts with a standard kernel metric."
                )
            seen.add(definition.name)
        ordered = tuple(
            sorted(
                cast("tuple[MetricDefinition, ...]", raw_definitions),
                key=lambda item: item.name,
            )
        )
        object.__setattr__(self, "definitions", ordered)

    def resolve(self, name: str) -> MetricDefinition | None:
        """Resolve an exact explicit or standard metric definition, or return ``None``."""
        if _METRIC_NAME_RE.fullmatch(name) is None:
            return None
        for definition in self.definitions:
            if definition.name == name:
                return definition
        if self.include_standard:
            return standard_metric_definition(name)
        return None

    def definition(self, name: str) -> MetricDefinition:
        """Return the resolved definition for ``name`` or raise when undefined."""
        resolved = self.resolve(name)
        if resolved is None:
            raise MetricCatalogueError(f"Metric {name!r} is not defined in this catalogue.")
        return resolved

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible catalogue document."""
        return {
            "schema_version": self.schema_version,
            "kind": METRIC_CATALOGUE_KIND,
            "include_standard": self.include_standard,
            "definitions": [definition.to_dict() for definition in self.definitions],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> MetricCatalogue:
        """Decode a metric-catalogue document."""
        values = _document_mapping(data, label="Metric catalogue")
        expected = {"schema_version", "kind", "include_standard", "definitions"}
        missing = sorted(expected - set(values))
        unknown = sorted(set(values) - expected)
        if missing or unknown:
            problems: list[str] = []
            if missing:
                problems.append(f"missing key(s): {', '.join(missing)}")
            if unknown:
                problems.append(f"unknown key(s): {', '.join(unknown)}")
            raise MetricCatalogueError(f"Metric catalogue: {'; '.join(problems)}.")
        version = values["schema_version"]
        if version != METRIC_CATALOGUE_SCHEMA_VERSION:
            raise MetricCatalogueError(
                f"Unsupported metric catalogue schema version {version!r}; "
                f"expected {METRIC_CATALOGUE_SCHEMA_VERSION!r}."
            )
        if values["kind"] != METRIC_CATALOGUE_KIND:
            raise MetricCatalogueError(
                f"Metric catalogue kind must be {METRIC_CATALOGUE_KIND!r}, got {values['kind']!r}."
            )
        include_standard = values["include_standard"]
        if type(include_standard) is not bool:
            raise MetricCatalogueError("Metric catalogue include_standard must be a bool.")
        raw_definitions = values["definitions"]
        if not isinstance(raw_definitions, Sequence) or isinstance(
            raw_definitions, (str, bytes, bytearray)
        ):
            raise MetricCatalogueError("Metric catalogue definitions must be a list.")
        definitions: list[MetricDefinition] = []
        for index, raw_definition in enumerate(cast("Sequence[object]", raw_definitions)):
            if not isinstance(raw_definition, Mapping):
                raise MetricCatalogueError(
                    f"Metric catalogue definitions[{index}] must be an object."
                )
            definitions.append(
                MetricDefinition.from_dict(cast("Mapping[str, object]", raw_definition))
            )
        return cls(
            definitions=tuple(definitions),
            include_standard=include_standard,
            schema_version=cast("str", version),
        )

    def verify_result(
        self,
        result: SimulationResult,
        *,
        require_declared: bool = False,
        expected_metrics: Sequence[str] | None = None,
    ) -> MetricCatalogueReport:
        """Check result metrics for duplicates, missing required metrics, and undeclared names."""
        raw_metrics = getattr(result, "metrics", None)
        if not isinstance(raw_metrics, tuple):
            raise MetricCatalogueError(
                "MetricCatalogue.verify_result() requires a SimulationResult with metrics."
            )
        metrics = cast("tuple[object, ...]", raw_metrics)
        issues: list[MetricCatalogueIssue] = []
        observed: dict[str, int] = {}
        metric_names: list[str] = []
        for index, metric in enumerate(metrics):
            name = getattr(metric, "name", None)
            if not isinstance(name, str) or _METRIC_NAME_RE.fullmatch(name) is None:
                raise MetricCatalogueError(
                    f"Result metric at index {index} has an invalid name {name!r}."
                )
            metric_names.append(name)
            if name in observed:
                issues.append(
                    MetricCatalogueIssue(
                        code=MetricCatalogueIssueCode.DUPLICATE_METRIC,
                        metric=name,
                        message=(
                            f"Metric {name!r} appears more than once in the result "
                            f"(first at index {observed[name]}, again at index {index})."
                        ),
                        path=f"metrics[{index}]",
                    )
                )
            else:
                observed[name] = index

        expected = {definition.name for definition in self.definitions}
        if expected_metrics is not None:
            for metric_name in expected_metrics:
                expected.add(_metric_name(metric_name))
        issues.extend(
            MetricCatalogueIssue(
                code=MetricCatalogueIssueCode.MISSING_METRIC,
                metric=name,
                message=f"Required metric {name!r} is missing from the result.",
                path="metrics",
            )
            for name in sorted(expected)
            if name not in observed
        )

        if require_declared:
            for index, name in enumerate(metric_names):
                if self.resolve(name) is None:
                    issues.append(
                        MetricCatalogueIssue(
                            code=MetricCatalogueIssueCode.UNDECLARED_METRIC,
                            metric=name,
                            message=(
                                f"Metric {name!r} is not declared by the catalogue or a "
                                "standard kernel metric."
                            ),
                            path=f"metrics[{index}]",
                        )
                    )
        return MetricCatalogueReport(tuple(issues))


__all__ = [
    "METRIC_CATALOGUE_KIND",
    "METRIC_CATALOGUE_SCHEMA_VERSION",
    "STANDARD_METRICS",
    "MetricAggregation",
    "MetricCatalogue",
    "MetricCatalogueError",
    "MetricCatalogueIssue",
    "MetricCatalogueIssueCode",
    "MetricCatalogueReport",
    "MetricDefinition",
    "MetricOrigin",
    "StandardMetricDefinition",
    "standard_metric_definition",
]
