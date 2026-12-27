"""Named metrics, numeric trajectories, and immutable result snapshots."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import InvalidTimeError, ResultError

_RESULT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
_COLUMN_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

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

    def to_csv(self) -> str:
        """Render the trajectory as CSV text with ``time,value`` columns."""
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(("time", "value"))
        for time, value in zip(self.times, self.values, strict=True):
            writer.writerow([_csv_cell(time), _csv_cell(value)])
        return buffer.getvalue()

    @classmethod
    def from_csv(
        cls,
        name: str,
        text: str,
        *,
        unit: str | None = None,
        description: str = "",
    ) -> Trajectory:
        """Parse ``time,value`` CSV text into a trajectory."""
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or rows[0] != ["time", "value"]:
            raise ResultError("Trajectory CSV must start with the header 'time,value'.")
        times: list[float] = []
        values: list[float] = []
        for row_index, row in enumerate(rows[1:], start=1):
            if len(row) != 2:
                raise ResultError(
                    f"Trajectory CSV row {row_index} has {len(row)} values, expected 2."
                )
            times.append(_csv_number(row[0], label=f"Trajectory CSV row {row_index} time"))
            values.append(_csv_number(row[1], label=f"Trajectory CSV row {row_index} value"))
        return cls(name, tuple(times), tuple(values), unit=unit, description=description)


def _validate_text(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise ResultError(f"{label} must be a string, got {value!r}.")
    return value


def _optional_text(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    return _validate_text(value, label=label)


def _tuple_row(value: object, *, label: str) -> tuple[object, ...]:
    if not isinstance(value, tuple):
        raise ResultError(f"{label} must be a tuple of scalar values.")
    return cast("tuple[object, ...]", value)


def _sequence_items(value: object, *, label: str) -> Sequence[object] | None:
    del label
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(value, Sequence):
        return None
    return cast("Sequence[object]", value)


def _result_mapping(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ResultError(f"{label} must be a mapping.")
    return cast("Mapping[str, object]", value)


def _validate_column_name(value: object, *, table_name: str) -> str:
    if not isinstance(value, str) or _COLUMN_NAME_RE.fullmatch(value) is None:
        raise ResultError(
            f"Table {table_name!r} column names must be identifiers of letters, digits, "
            f"and underscores starting with a letter, got {value!r}."
        )
    return value


def _csv_cell(value: MetricValue) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        normalized = 0.0 if value == 0.0 else value
        return repr(normalized)
    return value


def _parse_csv_cell(raw: str) -> MetricValue:
    if raw == "":
        return None
    if raw == "true":
        return True
    if raw == "false":
        return False
    if re.fullmatch(r"[+-]?\d+", raw) is not None:
        return int(raw)
    try:
        number = float(raw)
    except ValueError:
        return raw
    if not math.isfinite(number):
        return raw
    return 0.0 if number == 0.0 else number


def _csv_number(raw: str, *, label: str) -> float:
    parsed = _parse_csv_cell(raw)
    if isinstance(parsed, bool) or not isinstance(parsed, (int, float)):
        raise ResultError(f"{label} must be numeric, got {raw!r}.")
    return float(parsed)


@dataclass(frozen=True, slots=True)
class ResultTable:
    """Immutable named tabular result with ordered columns and scalar cells."""

    name: str
    columns: tuple[str, ...]
    rows: tuple[tuple[MetricValue, ...], ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        _validate_name(self.name, label="Table name")
        _validate_text(self.description, label=f"Table {self.name!r} description")
        if not self.columns:
            raise ResultError(f"Table {self.name!r} must declare at least one column.")
        seen: set[str] = set()
        for column in self.columns:
            validated = _validate_column_name(column, table_name=self.name)
            if validated in seen:
                raise ResultError(
                    f"Table {self.name!r} declares column {validated!r} more than once."
                )
            seen.add(validated)
        for row_index, raw_row in enumerate(self.rows):
            row = _tuple_row(raw_row, label=f"Table {self.name!r} row {row_index}")
            if len(row) != len(self.columns):
                raise ResultError(
                    f"Table {self.name!r} row {row_index} has {len(row)} values, "
                    f"expected {len(self.columns)}."
                )
            for column_index, cell in enumerate(row):
                _validate_metric_value(
                    cell,
                    label=(
                        f"Table {self.name!r} row {row_index} column {self.columns[column_index]!r}"
                    ),
                )

    @property
    def column_count(self) -> int:
        """Number of columns."""
        return len(self.columns)

    @property
    def row_count(self) -> int:
        """Number of rows."""
        return len(self.rows)

    def column_index(self, column: str) -> int:
        """Return the index of ``column`` or raise ``ResultError`` when absent."""
        validated = _validate_column_name(column, table_name=self.name)
        try:
            return self.columns.index(validated)
        except ValueError as exc:
            raise ResultError(f"Table {self.name!r} has no column named {column!r}.") from exc

    def to_records(self) -> tuple[dict[str, MetricValue], ...]:
        """Return rows as tuples of ``column -> value`` mappings."""
        return tuple(
            {column: cell for column, cell in zip(self.columns, row, strict=True)}
            for row in self.rows
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible structured table representation."""
        return {
            "name": self.name,
            "description": self.description,
            "columns": list(self.columns),
            "rows": [list(row) for row in self.rows],
        }

    def to_csv(self) -> str:
        """Render the table as CSV text with a header row.

        Numeric/boolean/null cells are canonicalized so :meth:`from_csv` can
        reconstruct ordinary scalar tables without external formatting.
        """
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(self.columns)
        for row in self.rows:
            writer.writerow([_csv_cell(cell) for cell in row])
        return buffer.getvalue()

    @classmethod
    def from_csv(
        cls,
        name: str,
        text: str,
        *,
        description: str = "",
    ) -> ResultTable:
        """Parse CSV text into a table, inferring int/float/bool/null cells."""
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or not rows[0]:
            raise ResultError("CSV table must contain a non-empty header row.")
        columns = tuple(rows[0])
        parsed_rows: list[tuple[MetricValue, ...]] = []
        for row_index, raw_row in enumerate(rows[1:], start=1):
            if len(raw_row) != len(columns):
                raise ResultError(
                    f"CSV row {row_index} has {len(raw_row)} values, expected {len(columns)}."
                )
            parsed_rows.append(tuple(_parse_csv_cell(cell) for cell in raw_row))
        return cls(name, columns, tuple(parsed_rows), description=description)

    def format_text(self) -> str:
        """Render this table as an aligned plain-text block without I/O."""
        text_cells = [["" if cell is None else str(cell) for cell in row] for row in self.rows]
        widths = [
            max(
                [len(column), *(len(row[index]) for row in text_cells)],
            )
            for index, column in enumerate(self.columns)
        ]
        header = " | ".join(
            column.ljust(width) for column, width in zip(self.columns, widths, strict=True)
        )
        separator = "-+-".join("-" * width for width in widths)
        lines = [header, separator]
        lines.extend(
            " | ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
            for row in text_cells
        )
        return "\n".join(lines)


class TrajectoryRecorder:
    """Mutable named numeric time-series recorder with metadata.

    A recorder accumulates finite values at non-decreasing simulation times.
    :meth:`fresh` returns a zero-point copy used per simulation session so model
    definitions remain reusable and isolated across runs.
    """

    __slots__ = ("_description", "_name", "_times", "_unit", "_values")

    def __init__(
        self,
        name: str,
        *,
        unit: str | None = None,
        description: str = "",
    ) -> None:
        self._name = _validate_name(name, label="Trajectory recorder name")
        self._unit = _optional_text(unit, label=f"Trajectory recorder {name!r} unit")
        self._description = _validate_text(
            description, label=f"Trajectory recorder {name!r} description"
        )
        self._times: list[float] = []
        self._values: list[float] = []

    @property
    def name(self) -> str:
        """Recorder/trajectory name."""
        return self._name

    @property
    def unit(self) -> str | None:
        """Optional unit label."""
        return self._unit

    @property
    def description(self) -> str:
        """Human-readable description."""
        return self._description

    @property
    def times(self) -> tuple[float, ...]:
        """Recorded times."""
        return tuple(self._times)

    @property
    def values(self) -> tuple[float, ...]:
        """Recorded values."""
        return tuple(self._values)

    def __len__(self) -> int:
        return len(self._times)

    def fresh(self) -> TrajectoryRecorder:
        """Return a new zero-sample recorder with the same metadata."""
        return TrajectoryRecorder(self._name, unit=self._unit, description=self._description)

    def sample(self, value: float, at_time: float) -> None:
        """Append one finite value at a non-decreasing simulation time."""
        point_time = _result_time(at_time, label=f"Recorder {self._name!r} time")
        point_value = _finite_real(value, label=f"Recorder {self._name!r} value")
        if self._times and point_time < self._times[-1]:
            raise ResultError(
                f"Recorder {self._name!r} time {point_time} precedes its last sample "
                f"at {self._times[-1]}."
            )
        self._times.append(point_time)
        self._values.append(point_value)

    def to_trajectory(self) -> Trajectory | None:
        """Return an immutable :class:`Trajectory`, or ``None`` when empty."""
        if not self._times:
            return None
        return Trajectory(
            name=self._name,
            times=tuple(self._times),
            values=tuple(self._values),
            unit=self._unit,
            description=self._description,
        )


class TableRecorder:
    """Mutable named row recorder with fixed columns.

    Rows may be supplied as mappings keyed by column name or as ordered
    sequences. Per-run :meth:`fresh` copies keep model definitions reusable.
    """

    __slots__ = ("_columns", "_description", "_name", "_rows")

    def __init__(
        self,
        name: str,
        columns: Sequence[str],
        *,
        description: str = "",
    ) -> None:
        self._name = _validate_name(name, label="Table recorder name")
        sequence = _sequence_items(columns, label="Table recorder columns")
        if sequence is None:
            raise ResultError("Table recorder columns must be a non-empty sequence of names.")
        raw_columns = sequence
        if not raw_columns:
            raise ResultError(f"Table recorder {self._name!r} requires at least one column.")
        validated_columns: list[str] = []
        seen: set[str] = set()
        for column in raw_columns:
            validated = _validate_column_name(column, table_name=self._name)
            if validated in seen:
                raise ResultError(
                    f"Table recorder {self._name!r} declares column {validated!r} more than once."
                )
            seen.add(validated)
            validated_columns.append(validated)
        self._columns = tuple(validated_columns)
        self._description = _validate_text(
            description, label=f"Table recorder {self._name!r} description"
        )
        self._rows: list[tuple[MetricValue, ...]] = []

    @property
    def name(self) -> str:
        """Recorder/table name."""
        return self._name

    @property
    def columns(self) -> tuple[str, ...]:
        """Declared column names in order."""
        return self._columns

    @property
    def description(self) -> str:
        """Human-readable description."""
        return self._description

    @property
    def rows(self) -> tuple[tuple[MetricValue, ...], ...]:
        """Recorded rows."""
        return tuple(self._rows)

    def __len__(self) -> int:
        return len(self._rows)

    def fresh(self) -> TableRecorder:
        """Return a new zero-row recorder with the same schema."""
        return TableRecorder(self._name, self._columns, description=self._description)

    def _coerce_row(self, values: object) -> tuple[MetricValue, ...]:
        if isinstance(values, Mapping):
            mapping = cast("Mapping[object, object]", values)
            if any(not isinstance(key, str) for key in mapping):
                raise ResultError(f"Table recorder {self._name!r} row keys must be strings.")
            string_mapping = cast("Mapping[str, object]", mapping)
            missing = [column for column in self._columns if column not in string_mapping]
            unknown = sorted(set(string_mapping) - set(self._columns))
            if missing or unknown:
                problems: list[str] = []
                if missing:
                    problems.append(f"missing column(s): {', '.join(missing)}")
                if unknown:
                    problems.append(f"unknown column(s): {', '.join(unknown)}")
                raise ResultError(
                    f"Table recorder {self._name!r} row does not match schema: "
                    f"{'; '.join(problems)}."
                )
            ordered = [string_mapping[column] for column in self._columns]
        elif isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
            raise ResultError(
                f"Table recorder {self._name!r} row must be a mapping or sequence of values."
            )
        else:
            ordered = list(cast("Sequence[object]", values))
            if len(ordered) != len(self._columns):
                raise ResultError(
                    f"Table recorder {self._name!r} row has {len(ordered)} values, "
                    f"expected {len(self._columns)}."
                )
        return tuple(
            _validate_metric_value(
                value,
                label=f"Table recorder {self._name!r} column {self._columns[index]!r}",
            )
            for index, value in enumerate(ordered)
        )

    def record(self, values: Mapping[str, object] | Sequence[object]) -> None:
        """Validate and append one row."""
        self._rows.append(self._coerce_row(values))

    def to_result_table(self) -> ResultTable:
        """Return an immutable :class:`ResultTable` snapshot."""
        return ResultTable(
            name=self._name,
            columns=self._columns,
            rows=tuple(self._rows),
            description=self._description,
        )


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Immutable, report-ready snapshot of named metrics, trajectories, tables, and metadata."""

    metrics: tuple[Metric, ...] = ()
    trajectories: tuple[Trajectory, ...] = ()
    metadata: tuple[tuple[str, object], ...] = ()
    tables: tuple[ResultTable, ...] = ()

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

    def table(self, name: str) -> ResultTable | None:
        """Return a structured table by name, or ``None`` when absent."""
        for table in self.tables:
            if table.name == name:
                return table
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
            "tables": {table.name: table.to_dict() for table in self.tables},
            "metadata": dict(self.metadata),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the result to a JSON string without performing file I/O."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, allow_nan=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> SimulationResult:
        """Build and validate an immutable result from :meth:`to_dict` data."""
        document = _result_mapping(data, label="SimulationResult document")

        raw_metrics = document.get("metrics", {})
        if not isinstance(raw_metrics, Mapping):
            raise ResultError("Result field 'metrics' must be an object.")
        metrics: list[Metric] = []
        for name, raw_metric in cast("Mapping[object, object]", raw_metrics).items():
            if not isinstance(name, str):
                raise ResultError("Result metric names must be strings.")
            if not isinstance(raw_metric, Mapping):
                raise ResultError(f"Result metric {name!r} must be an object.")
            entry = cast("Mapping[str, object]", raw_metric)
            if "value" not in entry:
                raise ResultError(f"Result metric {name!r} is missing 'value'.")
            unit = _optional_text(entry.get("unit"), label=f"Metric {name!r} unit")
            description = _validate_text(
                entry.get("description", ""), label=f"Metric {name!r} description"
            )
            metrics.append(
                Metric(
                    name=name,
                    value=cast("MetricValue", entry["value"]),
                    unit=unit,
                    description=description,
                )
            )

        raw_trajectories = document.get("trajectories", {})
        if not isinstance(raw_trajectories, Mapping):
            raise ResultError("Result field 'trajectories' must be an object.")
        trajectories: list[Trajectory] = []
        for name, raw_trajectory in cast("Mapping[object, object]", raw_trajectories).items():
            if not isinstance(name, str):
                raise ResultError("Result trajectory names must be strings.")
            if not isinstance(raw_trajectory, Mapping):
                raise ResultError(f"Result trajectory {name!r} must be an object.")
            entry = cast("Mapping[str, object]", raw_trajectory)
            times_raw = entry.get("times")
            values_raw = entry.get("values")
            if not isinstance(times_raw, Sequence) or isinstance(
                times_raw, (str, bytes, bytearray)
            ):
                raise ResultError(f"Result trajectory {name!r} 'times' must be a list.")
            if not isinstance(values_raw, Sequence) or isinstance(
                values_raw, (str, bytes, bytearray)
            ):
                raise ResultError(f"Result trajectory {name!r} 'values' must be a list.")
            times = tuple(cast("float", item) for item in cast("Sequence[object]", times_raw))
            values = tuple(cast("float", item) for item in cast("Sequence[object]", values_raw))
            trajectories.append(
                Trajectory(
                    name=name,
                    times=times,
                    values=values,
                    unit=_optional_text(entry.get("unit"), label=f"Trajectory {name!r} unit"),
                    description=_validate_text(
                        entry.get("description", ""),
                        label=f"Trajectory {name!r} description",
                    ),
                )
            )

        raw_tables = document.get("tables", {})
        if not isinstance(raw_tables, Mapping):
            raise ResultError("Result field 'tables' must be an object.")
        tables: list[ResultTable] = []
        for name, raw_table in cast("Mapping[object, object]", raw_tables).items():
            if not isinstance(name, str):
                raise ResultError("Result table names must be strings.")
            if not isinstance(raw_table, Mapping):
                raise ResultError(f"Result table {name!r} must be an object.")
            entry = cast("Mapping[str, object]", raw_table)
            columns_raw = entry.get("columns")
            rows_raw = entry.get("rows", [])
            if not isinstance(columns_raw, Sequence) or isinstance(
                columns_raw, (str, bytes, bytearray)
            ):
                raise ResultError(f"Result table {name!r} 'columns' must be a list.")
            if not isinstance(rows_raw, Sequence) or isinstance(rows_raw, (str, bytes, bytearray)):
                raise ResultError(f"Result table {name!r} 'rows' must be a list.")
            columns = tuple(cast("Sequence[object]", columns_raw))
            if any(not isinstance(column, str) for column in columns):
                raise ResultError(f"Result table {name!r} column names must be strings.")
            rows: list[tuple[MetricValue, ...]] = []
            for row in cast("Sequence[object]", rows_raw):
                if not isinstance(row, Sequence) or isinstance(row, (str, bytes, bytearray)):
                    raise ResultError(f"Result table {name!r} rows must be lists of scalars.")
                rows.append(
                    tuple(cast("MetricValue", cell) for cell in cast("Sequence[object]", row))
                )
            tables.append(
                ResultTable(
                    name=name,
                    columns=cast("tuple[str, ...]", columns),
                    rows=tuple(rows),
                    description=_validate_text(
                        entry.get("description", ""), label=f"Table {name!r} description"
                    ),
                )
            )

        raw_metadata = document.get("metadata", {})
        if not isinstance(raw_metadata, Mapping):
            raise ResultError("Result field 'metadata' must be an object.")
        metadata: list[tuple[str, object]] = []
        for key, value in cast("Mapping[object, object]", raw_metadata).items():
            if not isinstance(key, str):
                raise ResultError("Result metadata keys must be strings.")
            metadata.append(
                (
                    _validate_name(key, label="Metadata key"),
                    _metadata_input_value(value, label=f"Metadata {key!r}"),
                )
            )
        metadata.sort(key=lambda item: item[0])

        return cls(
            metrics=tuple(sorted(metrics, key=lambda item: item.name)),
            trajectories=tuple(sorted(trajectories, key=lambda item: item.name)),
            metadata=tuple(metadata),
            tables=tuple(sorted(tables, key=lambda item: item.name)),
        )

    @classmethod
    def from_json(cls, text: str) -> SimulationResult:
        """Decode a result from JSON text, raising :class:`ResultError` on failure."""
        try:
            decoded = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ResultError(f"Invalid result JSON: {exc}") from exc
        if not isinstance(decoded, Mapping):
            raise ResultError("Result JSON root must be an object.")
        return cls.from_dict(cast("Mapping[str, object]", decoded))

    def format_text(
        self,
        *,
        title: str | None = None,
        include_metrics: bool = True,
        include_tables: bool = True,
        include_trajectories: bool = True,
        include_metadata: bool = True,
    ) -> str:
        """Render a deterministic plain-text report without performing I/O."""
        lines = [title if title is not None else "Simulation result"]
        if include_metrics:
            lines.extend(["", "Metrics:"])
            if self.metrics:
                for metric in self.metrics:
                    unit = f" [{metric.unit}]" if metric.unit is not None else ""
                    description = f" - {metric.description}" if metric.description else ""
                    lines.append(f"  {metric.name} = {metric.value!r}{unit}{description}")
            else:
                lines.append("  (none)")

        if include_tables:
            lines.extend(["", "Tables:"])
            if self.tables:
                for table in self.tables:
                    header = f"  {table.name}"
                    if table.description:
                        header += f" - {table.description}"
                    lines.append(header)
                    lines.extend(f"    {line}" for line in table.format_text().splitlines())
            else:
                lines.append("  (none)")

        if include_trajectories:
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

        if include_metadata and self.metadata:
            lines.extend(["", "Metadata:"])
            for key, value in self.metadata:
                lines.append(f"  {key} = {value!r}")
        return "\n".join(lines)


def _metadata_input_value(value: object, *, label: str) -> object:
    if isinstance(value, (list, tuple)):
        items = cast("Sequence[object]", value)
        return tuple(
            _metadata_input_value(item, label=f"{label}[{index}]")
            for index, item in enumerate(items)
        )
    return _validate_metadata_value(value, label=label)


@dataclass(slots=True)
class _TrajectoryData:
    unit: str | None
    description: str
    times: list[float]
    values: list[float]


class ResultBuilder:
    """Mutable collector that produces immutable :class:`SimulationResult` snapshots."""

    __slots__ = ("_metadata", "_metrics", "_tables", "_trajectories")

    def __init__(self, *, metadata: Mapping[str, object] | None = None) -> None:
        self._metrics: dict[str, Metric] = {}
        self._trajectories: dict[str, _TrajectoryData] = {}
        self._tables: dict[str, ResultTable] = {}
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

    def set_trajectory(self, trajectory: Trajectory) -> None:
        """Add an immutable trajectory, rejecting a duplicate name."""
        if trajectory.name in self._trajectories:
            raise ResultError(f"Trajectory {trajectory.name!r} is already recorded.")
        self._trajectories[trajectory.name] = _TrajectoryData(
            unit=trajectory.unit,
            description=trajectory.description,
            times=list(trajectory.times),
            values=list(trajectory.values),
        )

    def set_table(self, table: ResultTable) -> None:
        """Add an immutable result table, rejecting a duplicate name."""
        if table.name in self._tables:
            raise ResultError(f"Table {table.name!r} is already recorded.")
        self._tables[table.name] = table

    def table(self, name: str) -> ResultTable | None:
        """Return a currently recorded table by name, or ``None``."""
        validated_name = _validate_name(name, label="Table name")
        return self._tables.get(validated_name)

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
        tables = tuple(self._tables[name] for name in sorted(self._tables))
        return SimulationResult(
            metrics=metrics,
            trajectories=trajectories,
            metadata=metadata,
            tables=tables,
        )
