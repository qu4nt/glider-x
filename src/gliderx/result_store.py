"""Tidy replication-level result store and aligned time-series helpers.

A :class:`ResultStore` is an immutable collection of typed :class:`ResultTable`
objects built from one or more :class:`~gliderx.experiments.ScenarioRun`
records. Built-in tables use stable long-form columns that carry scenario,
model, run, replication, and seed identifiers:

- ``replications`` — one row per attempted or designed replication;
- ``metrics`` — one row per completed replication and scalar metric;
- ``trajectories`` — one row per observed trajectory sample.

Model result tables are merged across replications with the same identifier
columns plus ``row_index`` and their original columns. Missing trajectory
samples are never interpolated by alignment; missing grid cells are represented
explicitly with ``None``/``observed=False``.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from gliderx.experiments.errors import ExperimentError
from gliderx.experiments.provenance import ScenarioRun
from gliderx.experiments.seeds import ReplicationDesign, SeedPolicy
from gliderx.kernel.results import MetricValue, ResultTable
from gliderx.metrics import (
    MetricAggregation,
    MetricCatalogue,
    MetricCatalogueError,
)
from gliderx.spec.model import MAX_SEED, SpecScalar

RESULT_STORE_SCHEMA_VERSION = "0.1"
"""Version of the serialized result-store document schema."""

RESULT_STORE_KIND = "result_store"
"""Document kind for serialized result stores."""

ID_COLUMNS: tuple[str, ...] = (
    "scenario_name",
    "scenario_hash",
    "model_name",
    "model_hash",
    "run_id",
    "replication_index",
    "seed",
)
"""Stable identifier columns shared by tidy replication-level tables."""

REPLICATION_COLUMNS: tuple[str, ...] = (
    *ID_COLUMNS,
    "executor",
    "status",
    "result_hash",
    "error",
)
"""Stable columns of the built-in ``replications`` table."""

METRIC_COLUMNS: tuple[str, ...] = (
    *ID_COLUMNS,
    "metric",
    "value",
    "unit",
    "description",
    "aggregation_level",
    "origin",
)
"""Stable columns of the built-in ``metrics`` table."""

TRAJECTORY_COLUMNS: tuple[str, ...] = (
    *ID_COLUMNS,
    "trajectory",
    "time",
    "value",
    "unit",
    "description",
)
"""Stable columns of the built-in ``trajectories`` table."""

ALIGNED_TRAJECTORY_COLUMNS: tuple[str, ...] = (
    *ID_COLUMNS,
    "trajectory",
    "time",
    "value",
    "unit",
    "description",
    "observed",
)
"""Stable columns of an aligned long-form trajectory grid table."""

_METADATA_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
_LOWER_HEX_RE = re.compile(r"^[0-9a-f]+$")

_BUILTIN_DESCRIPTIONS: dict[str, str] = {
    "replications": (
        "Tidy replication-level table with provenance identifiers, status, executor, "
        "result hash, and error."
    ),
    "metrics": (
        "Tidy scalar metric table; one row per completed replication and metric with "
        "definition metadata."
    ),
    "trajectories": (
        "Tidy observed trajectory samples; one row per trajectory observation and replication."
    ),
}

BUILTIN_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "replications": REPLICATION_COLUMNS,
    "metrics": METRIC_COLUMNS,
    "trajectories": TRAJECTORY_COLUMNS,
}
"""Built-in table names and their fixed long-form column schemas."""


class ResultStoreError(ValueError):
    """Raised for invalid result stores, stores, or trajectory alignment requests."""


def _nonempty_text(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ResultStoreError(f"{label} must be a non-empty string, got {value!r}.")
    return value


def _hash_text(value: object, *, label: str) -> str:
    text = _nonempty_text(value, label=label)
    if _LOWER_HEX_RE.fullmatch(text) is None:
        raise ResultStoreError(f"{label} must be a lowercase hexadecimal string, got {value!r}.")
    return text


def _non_negative_int(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ResultStoreError(f"{label} must be a non-negative integer, got {value!r}.")
    return value


def _seed_value(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SEED:
        raise ResultStoreError(
            f"{label} must be an integer between 0 and {MAX_SEED}, got {value!r}."
        )
    return value


def _finite_real(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResultStoreError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise ResultStoreError(f"{label} must be a finite real number, got {value!r}.")
    return 0.0 if result == 0.0 else result


def _scalar_value(value: object, *, label: str) -> MetricValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultStoreError(f"{label} must not be NaN or infinite.")
        return 0.0 if value == 0.0 else value
    raise ResultStoreError(
        f"{label} must be a scalar metric value (float, int, bool, str, or None), "
        f"got {type(value).__name__}."
    )


def _metadata_value(value: object, *, label: str) -> object:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultStoreError(f"{label} must not be NaN or infinite.")
        return 0.0 if value == 0.0 else value
    if isinstance(value, (tuple, list)):
        return tuple(
            _metadata_value(item, label=f"{label}[{index}]")
            for index, item in enumerate(cast("Sequence[object]", value))
        )
    raise ResultStoreError(
        f"{label} must be a scalar or sequence of scalars, got {type(value).__name__}."
    )


def _metadata_pairs(mapping: Mapping[str, object] | None) -> tuple[tuple[str, object], ...]:
    if mapping is None:
        return ()
    items: list[tuple[str, object]] = []
    for key, value in mapping.items():
        if _METADATA_KEY_RE.fullmatch(key) is None:
            raise ResultStoreError(f"Invalid result store metadata key {key!r}.")
        items.append((key, _metadata_value(value, label=f"Metadata {key!r}")))
    items.sort(key=lambda item: item[0])
    return tuple(items)


def _json_metadata_value(value: object) -> object:
    if isinstance(value, tuple):
        return [_json_metadata_value(item) for item in cast("tuple[object, ...]", value)]
    return value


def _metadata_from_sequence(items: object) -> tuple[tuple[str, object], ...]:
    if not isinstance(items, tuple):
        raise ResultStoreError("Result store metadata must be a tuple of (key, value) pairs.")
    result: list[tuple[str, object]] = []
    for index, raw_item in enumerate(cast("tuple[object, ...]", items)):
        if not isinstance(raw_item, tuple):
            raise ResultStoreError(
                f"Result store metadata entry {index} must be a (key, value) pair."
            )
        pair = cast("tuple[object, ...]", raw_item)
        if len(pair) != 2:
            raise ResultStoreError(
                f"Result store metadata entry {index} must be a (key, value) pair."
            )
        key = pair[0]
        if not isinstance(key, str) or _METADATA_KEY_RE.fullmatch(key) is None:
            raise ResultStoreError(f"Invalid result store metadata key {key!r}.")
        result.append((key, _metadata_value(pair[1], label=f"Metadata {key!r}")))
    return _metadata_pairs(dict(result))


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ResultStoreError(f"{label} must be a mapping.")
    raw = cast("Mapping[object, object]", value)
    if any(not isinstance(key, str) for key in raw):
        raise ResultStoreError(f"{label} keys must be strings.")
    return cast("Mapping[str, object]", raw)


def _check_keys(
    data: Mapping[str, object],
    *,
    label: str,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
) -> None:
    keys = set(data)
    missing = sorted(required - keys)
    unknown = sorted(keys - required - optional)
    if missing or unknown:
        problems: list[str] = []
        if missing:
            problems.append(f"missing key(s): {', '.join(missing)}")
        if unknown:
            problems.append(f"unknown key(s): {', '.join(unknown)}")
        raise ResultStoreError(f"{label}: {'; '.join(problems)}.")


def _required_str(data: Mapping[str, object], key: str, *, label: str) -> str:
    if key not in data:
        raise ResultStoreError(f"{label}: missing key(s): {key}.")
    value = data[key]
    if not isinstance(value, str):
        raise ResultStoreError(f"{label}.{key} must be a string, got {value!r}.")
    return value


def _optional_scalar(value: object, *, label: str) -> SpecScalar:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultStoreError(f"{label} must be finite.")
        return 0.0 if value == 0.0 else value
    raise ResultStoreError(f"{label} must be a JSON scalar, got {value!r}.")


def _parse_design(raw: object, *, label: str) -> ReplicationDesign:
    data = _mapping(raw, label)
    _check_keys(
        data,
        label=label,
        required=frozenset({"replications", "seed_policy"}),
    )
    replications = _non_negative_int(data["replications"], label=f"{label}.replications")
    policy_raw = _mapping(data["seed_policy"], f"{label}.seed_policy")
    kind = _required_str(policy_raw, "kind", label=f"{label}.seed_policy")
    base_seed = _seed_value(
        policy_raw.get("base_seed", 0),
        label=f"{label}.seed_policy.base_seed",
    )
    try:
        if kind == "derived":
            _check_keys(
                policy_raw,
                label=f"{label}.seed_policy",
                required=frozenset({"kind", "base_seed", "namespace"}),
            )
            namespace = _required_str(policy_raw, "namespace", label=f"{label}.seed_policy")
            policy = SeedPolicy.derived(base_seed=base_seed, namespace=namespace)
        elif kind == "sequential":
            _check_keys(
                policy_raw,
                label=f"{label}.seed_policy",
                required=frozenset({"kind", "base_seed", "step"}),
            )
            step = _non_negative_int(policy_raw["step"], label=f"{label}.seed_policy.step")
            if step < 1:
                raise ResultStoreError(f"{label}.seed_policy.step must be positive.")
            policy = SeedPolicy.sequential(base_seed=base_seed, step=step)
        else:
            raise ResultStoreError(
                f"{label}.seed_policy.kind must be 'derived' or 'sequential', got {kind!r}."
            )
        return ReplicationDesign(replications=replications, seed_policy=policy)
    except ExperimentError as exc:
        raise ResultStoreError(f"{label}: {exc}") from exc


@dataclass(frozen=True, slots=True)
class StoreRun:
    """Serializable run-level provenance metadata retained by a result store."""

    run_id: str
    engine_version: str
    hash_algorithm: str
    rng_algorithm: str
    manifest_schema_version: str
    model_name: str
    model_hash: str
    scenario_name: str
    scenario_hash: str
    input_items: tuple[tuple[str, SpecScalar], ...]
    horizon: float | None
    label_items: tuple[tuple[str, str], ...]
    replication_design: ReplicationDesign
    executor: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _nonempty_text(self.run_id, label="run_id"))
        for field_name in (
            "engine_version",
            "hash_algorithm",
            "rng_algorithm",
            "manifest_schema_version",
            "model_name",
            "scenario_name",
            "executor",
        ):
            object.__setattr__(
                self,
                field_name,
                _nonempty_text(getattr(self, field_name), label=field_name),
            )
        object.__setattr__(self, "model_hash", _hash_text(self.model_hash, label="model_hash"))
        object.__setattr__(
            self, "scenario_hash", _hash_text(self.scenario_hash, label="scenario_hash")
        )
        inputs: list[tuple[str, SpecScalar]] = []
        for index, (name, value) in enumerate(self.input_items):
            inputs.append(
                (
                    _nonempty_text(name, label=f"StoreRun inputs[{index}].name"),
                    _optional_scalar(value, label=f"StoreRun inputs[{index}].value"),
                )
            )
        inputs.sort(key=lambda item: item[0])
        object.__setattr__(self, "input_items", tuple(inputs))
        if self.horizon is not None:
            horizon = _finite_real(self.horizon, label="StoreRun horizon")
            if horizon <= 0.0:
                raise ResultStoreError("StoreRun horizon must be positive or None.")
            object.__setattr__(self, "horizon", horizon)
        labels: list[tuple[str, str]] = []
        for index, (key, value) in enumerate(self.label_items):
            labels.append((_nonempty_text(key, label=f"StoreRun labels[{index}].key"), value))
        labels.sort(key=lambda item: item[0])
        object.__setattr__(self, "label_items", tuple(labels))
        object.__setattr__(
            self,
            "executor",
            _nonempty_text(self.executor, label="executor"),
        )

    @classmethod
    def from_scenario_run(cls, run: ScenarioRun) -> StoreRun:
        """Create run metadata from a scenario run and its manifest."""
        manifest = run.manifest
        return cls(
            run_id=manifest.run_id,
            engine_version=manifest.engine_version,
            hash_algorithm=manifest.hash_algorithm,
            rng_algorithm=manifest.rng_algorithm,
            manifest_schema_version=manifest.schema_version,
            model_name=manifest.model_name,
            model_hash=manifest.model_hash,
            scenario_name=manifest.scenario_name,
            scenario_hash=manifest.scenario_hash,
            input_items=manifest.input_items,
            horizon=manifest.horizon,
            label_items=manifest.label_items,
            replication_design=manifest.design,
            executor=run.executor,
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible run metadata document."""
        return {
            "run_id": self.run_id,
            "engine_version": self.engine_version,
            "hash_algorithm": self.hash_algorithm,
            "rng_algorithm": self.rng_algorithm,
            "manifest_schema_version": self.manifest_schema_version,
            "model": {"name": self.model_name, "hash": self.model_hash},
            "scenario": {"name": self.scenario_name, "hash": self.scenario_hash},
            "inputs": {name: value for name, value in self.input_items},
            "horizon": self.horizon,
            "labels": {key: value for key, value in self.label_items},
            "replication_design": self.replication_design.to_dict(),
            "executor": self.executor,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> StoreRun:
        """Decode run metadata from :meth:`to_dict` output."""
        values = _mapping(data, label="Run metadata")
        _check_keys(
            values,
            label="Run metadata",
            required=frozenset(
                {
                    "run_id",
                    "engine_version",
                    "hash_algorithm",
                    "rng_algorithm",
                    "manifest_schema_version",
                    "model",
                    "scenario",
                    "inputs",
                    "horizon",
                    "labels",
                    "replication_design",
                    "executor",
                }
            ),
        )
        model = _mapping(values["model"], label="Run metadata.model")
        scenario = _mapping(values["scenario"], label="Run metadata.scenario")
        _check_keys(
            model,
            label="Run metadata.model",
            required=frozenset({"name", "hash"}),
        )
        _check_keys(
            scenario,
            label="Run metadata.scenario",
            required=frozenset({"name", "hash"}),
        )
        inputs_raw = _mapping(values["inputs"], label="Run metadata.inputs")
        inputs = tuple(
            (
                name,
                _optional_scalar(value, label=f"Run metadata.inputs.{name}"),
            )
            for name, value in inputs_raw.items()
        )
        labels_raw = _mapping(values["labels"], label="Run metadata.labels")
        labels: list[tuple[str, str]] = []
        for key, value in labels_raw.items():
            if not isinstance(value, str):
                raise ResultStoreError(f"Run metadata.labels.{key} must be a string.")
            labels.append((key, value))
        raw_horizon = values["horizon"]
        if raw_horizon is None:
            horizon: float | None = None
        else:
            horizon = _finite_real(raw_horizon, label="Run metadata.horizon")
        return cls(
            run_id=_required_str(values, "run_id", label="Run metadata"),
            engine_version=_required_str(values, "engine_version", label="Run metadata"),
            hash_algorithm=_required_str(values, "hash_algorithm", label="Run metadata"),
            rng_algorithm=_required_str(values, "rng_algorithm", label="Run metadata"),
            manifest_schema_version=_required_str(
                values, "manifest_schema_version", label="Run metadata"
            ),
            model_name=_required_str(model, "name", label="Run metadata.model"),
            model_hash=_required_str(model, "hash", label="Run metadata.model"),
            scenario_name=_required_str(scenario, "name", label="Run metadata.scenario"),
            scenario_hash=_required_str(scenario, "hash", label="Run metadata.scenario"),
            input_items=inputs,
            horizon=horizon,
            label_items=tuple(labels),
            replication_design=_parse_design(
                values["replication_design"], label="Run metadata.replication_design"
            ),
            executor=_required_str(values, "executor", label="Run metadata"),
        )


def _parse_table_document(raw: object, *, label: str) -> ResultTable:
    data = _mapping(raw, label=label)
    _check_keys(
        data,
        label=label,
        required=frozenset({"name", "description", "columns", "rows"}),
    )
    name = _required_str(data, "name", label=label)
    description = _required_str(data, "description", label=label)
    columns_raw = data["columns"]
    rows_raw = data["rows"]
    if not isinstance(columns_raw, Sequence) or isinstance(columns_raw, (str, bytes, bytearray)):
        raise ResultStoreError(f"{label}.columns must be a list of column names.")
    columns = tuple(
        _required_str({"column": column}, "column", label=label)
        for column in cast("Sequence[object]", columns_raw)
    )
    if not isinstance(rows_raw, Sequence) or isinstance(rows_raw, (str, bytes, bytearray)):
        raise ResultStoreError(f"{label}.rows must be a list of rows.")
    rows: list[tuple[MetricValue, ...]] = []
    for row_index, raw_row in enumerate(cast("Sequence[object]", rows_raw)):
        if not isinstance(raw_row, Sequence) or isinstance(raw_row, (str, bytes, bytearray)):
            raise ResultStoreError(f"{label}.rows[{row_index}] must be a list of scalars.")
        rows.append(
            tuple(
                _scalar_value(cell, label=f"{label}.rows[{row_index}][{cell_index}]")
                for cell_index, cell in enumerate(cast("Sequence[object]", raw_row))
            )
        )
    try:
        return ResultTable(
            name=name,
            columns=columns,
            rows=tuple(rows),
            description=description,
        )
    except Exception as exc:
        raise ResultStoreError(f"{label}: {exc}") from exc


@dataclass(frozen=True, slots=True)
class AlignedSeries:
    """One replication trajectory aligned to a common time grid."""

    scenario_name: str
    scenario_hash: str
    model_name: str
    model_hash: str
    run_id: str
    replication_index: int
    seed: int
    trajectory: str
    unit: str | None
    description: str
    values: tuple[float | None, ...]

    @property
    def observed_count(self) -> int:
        """Number of grid points with an observed sample."""
        return sum(value is not None for value in self.values)

    @property
    def missing_count(self) -> int:
        """Number of grid points with no observed sample."""
        return sum(value is None for value in self.values)


@dataclass(frozen=True, slots=True)
class AlignedTimeSeries:
    """Immutable common-grid alignment of stored trajectories.

    Missing samples are represented as ``None`` in :attr:`AlignedSeries.values`
    and as null ``value`` with ``observed=False`` in :meth:`to_table`; no
    interpolation or forward-fill is performed.
    """

    times: tuple[float, ...]
    series: tuple[AlignedSeries, ...]

    def __post_init__(self) -> None:
        previous: float | None = None
        normalized_times: list[float] = []
        for index, raw_time in enumerate(self.times):
            point_time = _finite_real(raw_time, label=f"Aligned time[{index}]")
            if point_time < 0.0:
                raise ResultStoreError("Aligned grid times must be non-negative.")
            if previous is not None and point_time <= previous:
                raise ResultStoreError("Aligned grid times must be strictly increasing and unique.")
            normalized_times.append(point_time)
            previous = point_time
        object.__setattr__(self, "times", tuple(normalized_times))
        seen: set[tuple[str, str, int, str]] = set()
        normalized_series: list[AlignedSeries] = []
        for raw_item in self.series:
            if len(raw_item.values) != len(normalized_times):
                raise ResultStoreError(
                    f"Aligned series {raw_item.trajectory!r} has {len(raw_item.values)} "
                    f"values for {len(normalized_times)} grid times."
                )
            key = (
                raw_item.scenario_name,
                raw_item.run_id,
                raw_item.replication_index,
                raw_item.trajectory,
            )
            if key in seen:
                raise ResultStoreError(
                    f"Duplicate aligned series for scenario {raw_item.scenario_name!r}, "
                    f"run {raw_item.run_id!r}, replication {raw_item.replication_index}, "
                    f"trajectory {raw_item.trajectory!r}."
                )
            seen.add(key)
            normalized_series.append(raw_item)
        object.__setattr__(self, "series", tuple(normalized_series))

    @property
    def observed_count(self) -> int:
        """Number of observed cells in the aligned grid."""
        return sum(item.observed_count for item in self.series)

    @property
    def missing_count(self) -> int:
        """Number of missing cells in the aligned grid."""
        return sum(item.missing_count for item in self.series)

    def to_table(
        self,
        *,
        name: str = "aligned_trajectories",
        include_missing: bool = True,
    ) -> ResultTable:
        """Return a long-form result table with explicit observed/missing cells."""
        if type(include_missing) is not bool:
            raise ResultStoreError("include_missing must be a bool.")
        rows: list[tuple[MetricValue, ...]] = []
        for item in self.series:
            for time, value in zip(self.times, item.values, strict=True):
                if value is None and not include_missing:
                    continue
                rows.append(
                    (
                        item.scenario_name,
                        item.scenario_hash,
                        item.model_name,
                        item.model_hash,
                        item.run_id,
                        item.replication_index,
                        item.seed,
                        item.trajectory,
                        time,
                        value,
                        item.unit,
                        item.description,
                        value is not None,
                    )
                )
        return ResultTable(
            name=name,
            columns=ALIGNED_TRAJECTORY_COLUMNS,
            rows=tuple(rows),
            description=(
                "Aligned trajectories on a common grid; missing observations are null "
                "with observed=false."
            ),
        )


def _grid_times(grid: Sequence[float] | None) -> tuple[float, ...] | None:
    if grid is None:
        return None
    times: list[float] = []
    previous: float | None = None
    for index, raw_time in enumerate(grid):
        point_time = _finite_real(raw_time, label=f"Alignment grid[{index}]")
        if point_time < 0.0:
            raise ResultStoreError("Alignment grid times must be non-negative.")
        if previous is not None and point_time <= previous:
            raise ResultStoreError("Alignment grid times must be strictly increasing and unique.")
        times.append(point_time)
        previous = point_time
    return tuple(times)


def _trajectory_names(trajectories: str | Sequence[str] | None) -> tuple[str, ...] | None:
    if trajectories is None:
        return None
    if isinstance(trajectories, str):
        return (trajectories,)
    names: list[str] = []
    for index, raw_name in enumerate(cast("Sequence[object]", trajectories)):
        if not isinstance(raw_name, str) or not raw_name:
            raise ResultStoreError(f"trajectories filter entry {index} must be a non-empty string.")
        names.append(raw_name)
    if not names:
        raise ResultStoreError("trajectories filter must not be empty.")
    return tuple(names)


def align_trajectories(
    store: ResultStore,
    *,
    grid: Sequence[float] | None = None,
    trajectories: str | Sequence[str] | None = None,
) -> AlignedTimeSeries:
    """Align stored trajectories to a common exact-observation time grid.

    With ``grid=None`` the grid is the sorted union of observed times of the
    selected series. Grid cells without an observation at that exact time are
    left missing (``None`` / ``observed=False``); no interpolation or
    carry-forward is performed. If a trajectory contains multiple observations
    at the same timestamp, the last observation at that timestamp is used.
    """
    requested = _trajectory_names(trajectories)
    source = store.trajectories
    key_indices = {
        "scenario_name": source.column_index("scenario_name"),
        "scenario_hash": source.column_index("scenario_hash"),
        "model_name": source.column_index("model_name"),
        "model_hash": source.column_index("model_hash"),
        "run_id": source.column_index("run_id"),
        "replication_index": source.column_index("replication_index"),
        "seed": source.column_index("seed"),
        "trajectory": source.column_index("trajectory"),
        "time": source.column_index("time"),
        "value": source.column_index("value"),
        "unit": source.column_index("unit"),
        "description": source.column_index("description"),
    }
    grouped: dict[
        tuple[str, str, str, str, str, int, int, str],
        dict[str, object],
    ] = {}
    rows_by_key: dict[
        tuple[str, str, str, str, str, int, int, str],
        list[tuple[float, float]],
    ] = {}
    for row in source.rows:
        key = (
            cast("str", row[key_indices["scenario_name"]]),
            cast("str", row[key_indices["scenario_hash"]]),
            cast("str", row[key_indices["model_name"]]),
            cast("str", row[key_indices["model_hash"]]),
            cast("str", row[key_indices["run_id"]]),
            cast("int", row[key_indices["replication_index"]]),
            cast("int", row[key_indices["seed"]]),
            cast("str", row[key_indices["trajectory"]]),
        )
        if requested is not None and key[7] not in requested:
            continue
        grouped.setdefault(
            key,
            {
                "unit": row[key_indices["unit"]],
                "description": row[key_indices["description"]],
            },
        )
        rows_by_key.setdefault(key, []).append(
            (
                _finite_real(row[key_indices["time"]], label="Stored trajectory time"),
                _finite_real(row[key_indices["value"]], label="Stored trajectory value"),
            )
        )
    if requested is not None:
        observed_names = {key[7] for key in rows_by_key}
        missing_names = [name for name in requested if name not in observed_names]
        if missing_names:
            raise ResultStoreError(
                "Unknown stored trajectory name(s): "
                + ", ".join(repr(name) for name in missing_names)
                + "."
            )
    grid_times = _grid_times(grid)
    if grid_times is None:
        grid_times = tuple(sorted({time for values in rows_by_key.values() for time, _ in values}))

    aligned: list[AlignedSeries] = []
    for key in sorted(rows_by_key):
        metadata = grouped[key]
        by_time = {time: value for time, value in rows_by_key[key]}
        values = tuple(by_time.get(time) for time in grid_times)
        unit = metadata["unit"]
        description = metadata["description"]
        aligned.append(
            AlignedSeries(
                scenario_name=key[0],
                scenario_hash=key[1],
                model_name=key[2],
                model_hash=key[3],
                run_id=key[4],
                replication_index=key[5],
                seed=key[6],
                trajectory=key[7],
                unit=unit if isinstance(unit, str) else None,
                description=description if isinstance(description, str) else "",
                values=values,
            )
        )
    return AlignedTimeSeries(times=grid_times, series=tuple(aligned))


@dataclass(frozen=True, slots=True)
class ResultStore:
    """Immutable tidy replication-level result store."""

    tables: tuple[ResultTable, ...]
    catalogue: MetricCatalogue = field(default_factory=MetricCatalogue)
    runs: tuple[StoreRun, ...] = ()
    metadata: tuple[tuple[str, object], ...] = ()
    schema_version: str = RESULT_STORE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != RESULT_STORE_SCHEMA_VERSION:
            raise ResultStoreError(
                f"Unsupported result store schema version {self.schema_version!r}; "
                f"expected {RESULT_STORE_SCHEMA_VERSION!r}."
            )
        runs: list[StoreRun] = []
        seen_run_ids: set[str] = set()
        for run in self.runs:
            if run.run_id in seen_run_ids:
                raise ResultStoreError(f"Duplicate result store run_id {run.run_id!r}.")
            seen_run_ids.add(run.run_id)
            runs.append(run)
        runs.sort(key=lambda item: (item.scenario_name, item.run_id))
        object.__setattr__(self, "runs", tuple(runs))

        metadata = _metadata_from_sequence(self.metadata)
        object.__setattr__(self, "metadata", metadata)

        table_list: list[ResultTable] = []
        seen_names: set[str] = set()
        for raw_table in self.tables:
            if raw_table.name in seen_names:
                raise ResultStoreError(
                    f"ResultStore declares table {raw_table.name!r} more than once."
                )
            expected_columns = BUILTIN_TABLE_COLUMNS.get(raw_table.name)
            if expected_columns is not None and raw_table.columns != expected_columns:
                raise ResultStoreError(
                    f"Built-in result store table {raw_table.name!r} must have columns "
                    f"{expected_columns!r}, got {raw_table.columns!r}."
                )
            seen_names.add(raw_table.name)
            table_list.append(raw_table)
        missing_builtins = sorted(set(BUILTIN_TABLE_COLUMNS) - seen_names)
        if missing_builtins:
            raise ResultStoreError(
                "ResultStore is missing built-in table(s): " + ", ".join(missing_builtins) + "."
            )
        table_list.sort(key=lambda item: item.name)
        object.__setattr__(self, "tables", tuple(table_list))

    @property
    def replications(self) -> ResultTable:
        """Built-in table of replication statuses and provenance identifiers."""
        table = self.table("replications")
        if table is None:  # pragma: no cover - validated invariant
            raise ResultStoreError("Missing built-in table 'replications'.")
        return table

    @property
    def metrics(self) -> ResultTable:
        """Built-in long-form metric table."""
        table = self.table("metrics")
        if table is None:  # pragma: no cover - validated invariant
            raise ResultStoreError("Missing built-in table 'metrics'.")
        return table

    @property
    def trajectories(self) -> ResultTable:
        """Built-in long-form observed-trajectory table."""
        table = self.table("trajectories")
        if table is None:  # pragma: no cover - validated invariant
            raise ResultStoreError("Missing built-in table 'trajectories'.")
        return table

    @property
    def result_tables(self) -> tuple[ResultTable, ...]:
        """Model result tables merged with tidy identifier columns."""
        return tuple(table for table in self.tables if table.name not in BUILTIN_TABLE_COLUMNS)

    def table(self, name: str) -> ResultTable | None:
        """Return a store table by name, or ``None`` when absent."""
        for table in self.tables:
            if table.name == name:
                return table
        return None

    def with_table(self, table: ResultTable, /, *, replace: bool = False) -> ResultStore:
        """Return a new store with an additional (or replaced) table."""
        existing = self.table(table.name)
        if existing is not None and not replace:
            raise ResultStoreError(f"Result store already has a table named {table.name!r}.")
        remaining = [item for item in self.tables if item.name != table.name]
        remaining.append(table)
        tables = tuple(remaining)
        return ResultStore(
            tables=tables,
            catalogue=self.catalogue,
            runs=self.runs,
            metadata=self.metadata,
            schema_version=self.schema_version,
        )

    def align_trajectories(
        self,
        *,
        grid: Sequence[float] | None = None,
        trajectories: str | Sequence[str] | None = None,
    ) -> AlignedTimeSeries:
        """Align stored trajectories to a common exact-observation time grid."""
        return align_trajectories(self, grid=grid, trajectories=trajectories)

    @classmethod
    def from_run(
        cls,
        run: ScenarioRun,
        *,
        catalogue: MetricCatalogue | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> ResultStore:
        """Build a tidy store from one scenario run."""
        return cls.from_runs((run,), catalogue=catalogue, metadata=metadata)

    @classmethod
    def from_runs(
        cls,
        runs: Iterable[ScenarioRun] | ScenarioRun,
        *,
        catalogue: MetricCatalogue | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> ResultStore:
        """Build a tidy store from scenario runs, preserving all identifiers."""
        if isinstance(runs, ScenarioRun):
            raw_runs: tuple[ScenarioRun, ...] = (runs,)
        else:
            raw_runs = tuple(runs)
        effective_catalogue = MetricCatalogue() if catalogue is None else catalogue
        ordered_runs = sorted(
            raw_runs,
            key=lambda item: (item.manifest.scenario_name, item.manifest.run_id),
        )
        seen_run_ids: set[str] = set()
        run_records: list[StoreRun] = []
        replications_rows: list[tuple[MetricValue, ...]] = []
        metric_rows: list[tuple[MetricValue, ...]] = []
        trajectory_rows: list[tuple[MetricValue, ...]] = []
        result_table_state: dict[
            str, tuple[str, tuple[str, ...], list[tuple[MetricValue, ...]]]
        ] = {}

        for run in ordered_runs:
            manifest = run.manifest
            if manifest.run_id in seen_run_ids:
                raise ResultStoreError(
                    f"Duplicate scenario run_id {manifest.run_id!r} in result store."
                )
            seen_run_ids.add(manifest.run_id)
            run_records.append(StoreRun.from_scenario_run(run))
            for outcome in sorted(run.replications, key=lambda item: item.index):
                ids: tuple[MetricValue, ...] = (
                    manifest.scenario_name,
                    manifest.scenario_hash,
                    manifest.model_name,
                    manifest.model_hash,
                    manifest.run_id,
                    outcome.index,
                    outcome.seed,
                )
                reference = outcome.result_reference
                replications_rows.append(
                    (
                        *ids,
                        run.executor,
                        outcome.status.value,
                        None if reference is None else reference.result_hash,
                        outcome.error,
                    )
                )
                if outcome.result is None:
                    continue
                result = outcome.result
                try:
                    effective_catalogue.verify_result(
                        result, require_declared=False
                    ).raise_for_errors(
                        context=(
                            f"metric catalogue check for scenario "
                            f"{manifest.scenario_name!r} replication {outcome.index}"
                        )
                    )
                except MetricCatalogueError as exc:
                    raise ResultStoreError(str(exc)) from exc
                for metric in result.metrics:
                    definition = effective_catalogue.resolve(metric.name)
                    if definition is not None:
                        unit = metric.unit if metric.unit is not None else definition.unit
                        description = (
                            metric.description if metric.description else definition.description
                        )
                        aggregation = definition.aggregation_level
                        origin = definition.origin.value
                    else:
                        unit = metric.unit
                        description = metric.description
                        aggregation = MetricAggregation.REPLICATION
                        origin = "undeclared"
                    metric_rows.append(
                        (
                            *ids,
                            metric.name,
                            metric.value,
                            unit,
                            description,
                            aggregation.value,
                            origin,
                        )
                    )
                for trajectory in result.trajectories:
                    for time, value in zip(trajectory.times, trajectory.values, strict=True):
                        trajectory_rows.append(
                            (
                                *ids,
                                trajectory.name,
                                time,
                                value,
                                trajectory.unit,
                                trajectory.description,
                            )
                        )
                for table in result.tables:
                    if table.name in BUILTIN_TABLE_COLUMNS:
                        raise ResultStoreError(
                            f"Result table name {table.name!r} is reserved for a "
                            "built-in result store table."
                        )
                    overlapping = [
                        column
                        for column in table.columns
                        if column in ID_COLUMNS or column == "row_index"
                    ]
                    if overlapping:
                        raise ResultStoreError(
                            f"Result table {table.name!r} columns collide with tidy "
                            f"identifier columns: {', '.join(overlapping)}."
                        )
                    tidy_columns = (*ID_COLUMNS, "row_index", *table.columns)
                    state = result_table_state.get(table.name)
                    if state is None:
                        rows: list[tuple[MetricValue, ...]] = []
                        result_table_state[table.name] = (
                            table.description,
                            tidy_columns,
                            rows,
                        )
                    else:
                        existing_description, existing_columns, rows = state
                        if existing_columns != tidy_columns:
                            raise ResultStoreError(
                                f"Result table {table.name!r} has inconsistent columns "
                                "across replications."
                            )
                        if existing_description != table.description:
                            raise ResultStoreError(
                                f"Result table {table.name!r} has inconsistent descriptions "
                                "across replications."
                            )
                    for row_index, row in enumerate(table.rows):
                        rows.append((*ids, row_index, *row))

        tables: list[ResultTable] = [
            ResultTable(
                "replications",
                REPLICATION_COLUMNS,
                tuple(replications_rows),
                description=_BUILTIN_DESCRIPTIONS["replications"],
            ),
            ResultTable(
                "metrics",
                METRIC_COLUMNS,
                tuple(metric_rows),
                description=_BUILTIN_DESCRIPTIONS["metrics"],
            ),
            ResultTable(
                "trajectories",
                TRAJECTORY_COLUMNS,
                tuple(trajectory_rows),
                description=_BUILTIN_DESCRIPTIONS["trajectories"],
            ),
        ]
        for name in sorted(result_table_state):
            description, columns, rows = result_table_state[name]
            tables.append(
                ResultTable(
                    name=name,
                    columns=columns,
                    rows=tuple(rows),
                    description=description,
                )
            )
        return cls(
            tables=tuple(tables),
            catalogue=effective_catalogue,
            runs=tuple(run_records),
            metadata=_metadata_pairs(metadata),
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible complete result-store document."""
        return {
            "schema_version": self.schema_version,
            "kind": RESULT_STORE_KIND,
            "catalogue": self.catalogue.to_dict(),
            "runs": [run.to_dict() for run in self.runs],
            "tables": {table.name: table.to_dict() for table in self.tables},
            "metadata": {key: _json_metadata_value(value) for key, value in self.metadata},
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the complete result store to JSON without file I/O."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, allow_nan=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ResultStore:
        """Decode and validate a complete result-store document."""
        values = _mapping(data, label="Result store document")
        _check_keys(
            values,
            label="Result store document",
            required=frozenset(
                {"schema_version", "kind", "catalogue", "runs", "tables", "metadata"}
            ),
        )
        version = _required_str(values, "schema_version", label="Result store document")
        if version != RESULT_STORE_SCHEMA_VERSION:
            raise ResultStoreError(
                f"Unsupported result store schema version {version!r}; "
                f"expected {RESULT_STORE_SCHEMA_VERSION!r}."
            )
        kind = _required_str(values, "kind", label="Result store document")
        if kind != RESULT_STORE_KIND:
            raise ResultStoreError(
                f"Result store kind must be {RESULT_STORE_KIND!r}, got {kind!r}."
            )
        catalogue_raw = _mapping(values["catalogue"], label="Result store catalogue")
        try:
            catalogue = MetricCatalogue.from_dict(catalogue_raw)
        except MetricCatalogueError as exc:
            raise ResultStoreError(str(exc)) from exc
        runs_raw = values["runs"]
        if not isinstance(runs_raw, Sequence) or isinstance(runs_raw, (str, bytes, bytearray)):
            raise ResultStoreError("Result store runs must be a list.")
        runs = tuple(
            StoreRun.from_dict(_mapping(item, label=f"Result store runs[{index}]"))
            for index, item in enumerate(cast("Sequence[object]", runs_raw))
        )
        tables_raw = _mapping(values["tables"], label="Result store tables")
        tables_by_name: dict[str, ResultTable] = {}
        for name, raw_table in tables_raw.items():
            table_mapping = _mapping(raw_table, label=f"Result store tables.{name}")
            table = _parse_table_document(table_mapping, label=f"Result store tables.{name}")
            if table.name != name:
                raise ResultStoreError(
                    f"Result store table key {name!r} does not match its name {table.name!r}."
                )
            tables_by_name[name] = table
        metadata_raw = _mapping(values["metadata"], label="Result store metadata")
        return cls(
            tables=tuple(tables_by_name.values()),
            catalogue=catalogue,
            runs=runs,
            metadata=_metadata_pairs(metadata_raw),
            schema_version=version,
        )

    @classmethod
    def from_json(cls, text: str) -> ResultStore:
        """Decode a result store from JSON text."""
        try:
            decoded = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ResultStoreError(f"Invalid result store JSON: {exc}") from exc
        return cls.from_dict(_mapping(decoded, label="Result store document"))


__all__ = [
    "ALIGNED_TRAJECTORY_COLUMNS",
    "BUILTIN_TABLE_COLUMNS",
    "ID_COLUMNS",
    "METRIC_COLUMNS",
    "REPLICATION_COLUMNS",
    "RESULT_STORE_KIND",
    "RESULT_STORE_SCHEMA_VERSION",
    "TRAJECTORY_COLUMNS",
    "AlignedSeries",
    "AlignedTimeSeries",
    "ResultStore",
    "ResultStoreError",
    "StoreRun",
    "align_trajectories",
]
