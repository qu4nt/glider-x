"""Reporting and file-export helpers for immutable simulation results.

Kernel result objects remain pure data: they can render text, dictionaries,
JSON strings, and CSV strings without performing I/O. This module provides the
thin file-writing/reading layer used by scripts, CLI tools, and reports.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, cast

import pyarrow as pa  # pyright: ignore[reportMissingTypeStubs]
import pyarrow.parquet as pq  # pyright: ignore[reportMissingTypeStubs]

from gliderx.kernel.results import MetricValue, ResultTable, SimulationResult, Trajectory
from gliderx.result_store import (
    RESULT_STORE_KIND,
    ResultStore,
    ResultStoreError,
)

_PA: Any = pa
_PQ: Any = pq


def _write_text(path: str | Path, text: str) -> Path:
    destination = Path(path)
    if destination.parent != Path(""):
        destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8")
    return destination


def _read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def render_report(
    result: SimulationResult,
    *,
    title: str | None = None,
    include_metrics: bool = True,
    include_tables: bool = True,
    include_trajectories: bool = True,
    include_metadata: bool = True,
) -> str:
    """Render a deterministic structured end-of-run text report."""
    return result.format_text(
        title=title,
        include_metrics=include_metrics,
        include_tables=include_tables,
        include_trajectories=include_trajectories,
        include_metadata=include_metadata,
    )


def write_report_text(
    result: SimulationResult,
    path: str | Path,
    *,
    title: str | None = None,
    include_metrics: bool = True,
    include_tables: bool = True,
    include_trajectories: bool = True,
    include_metadata: bool = True,
) -> str:
    """Write a formatted report to ``path`` and return the rendered text."""
    text = render_report(
        result,
        title=title,
        include_metrics=include_metrics,
        include_tables=include_tables,
        include_trajectories=include_trajectories,
        include_metadata=include_metadata,
    )
    _write_text(path, text + "\n")
    return text


def export_result_json(
    result: SimulationResult,
    path: str | Path | None = None,
    *,
    indent: int | None = 2,
) -> str:
    """Export a full result as JSON text and optionally write it to ``path``."""
    text = result.to_json(indent=indent)
    if path is not None:
        _write_text(path, text + "\n")
    return text


def load_result_json(path: str | Path) -> SimulationResult:
    """Load a :class:`SimulationResult` previously written by result JSON export."""
    return SimulationResult.from_json(_read_text(path))


def export_table_csv(table: ResultTable, path: str | Path | None = None) -> str:
    """Export a structured result table as CSV text and optionally write ``path``."""
    text = table.to_csv()
    if path is not None:
        _write_text(path, text)
    return text


def load_table_csv(
    path: str | Path,
    *,
    name: str | None = None,
    description: str = "",
) -> ResultTable:
    """Load a :class:`ResultTable` from CSV, using the file stem as default name."""
    source = Path(path)
    table_name = source.stem if name is None else name
    return ResultTable.from_csv(table_name, _read_text(source), description=description)


def export_trajectory_csv(trajectory: Trajectory, path: str | Path | None = None) -> str:
    """Export a trajectory as ``time,value`` CSV text and optionally write ``path``."""
    text = trajectory.to_csv()
    if path is not None:
        _write_text(path, text)
    return text


def load_trajectory_csv(
    path: str | Path,
    *,
    name: str | None = None,
    unit: str | None = None,
    description: str = "",
) -> Trajectory:
    """Load a :class:`Trajectory` from CSV, using the file stem as default name."""
    source = Path(path)
    trajectory_name = source.stem if name is None else name
    return Trajectory.from_csv(
        trajectory_name,
        _read_text(source),
        unit=unit,
        description=description,
    )


def export_result_tables_csv(
    result: SimulationResult,
    directory: str | Path,
) -> dict[str, Path]:
    """Write every result table to ``<directory>/<table-name>.csv``."""
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for table in result.tables:
        path = destination / f"{table.name}.csv"
        _write_text(path, table.to_csv())
        written[table.name] = path
    return written


def export_result_trajectories_csv(
    result: SimulationResult,
    directory: str | Path,
) -> dict[str, Path]:
    """Write every trajectory to ``<directory>/<trajectory-name>.csv``."""
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for trajectory in result.trajectories:
        path = destination / f"{trajectory.name}.csv"
        _write_text(path, trajectory.to_csv())
        written[trajectory.name] = path
    return written


_STORE_MANIFEST_NAME = "manifest.json"
_STORE_RESULT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_UINT64_MAX = 2**64 - 1


def _store_manifest(
    store: ResultStore,
    *,
    encodings: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, object]:
    tables: list[dict[str, object]] = []
    for table in store.tables:
        entry: dict[str, object] = {
            "name": table.name,
            "description": table.description,
            "columns": list(table.columns),
        }
        if encodings is not None:
            entry["encodings"] = dict(encodings[table.name])
        tables.append(entry)
    return {
        "schema_version": store.schema_version,
        "kind": RESULT_STORE_KIND,
        "catalogue": store.catalogue.to_dict(),
        "runs": [run.to_dict() for run in store.runs],
        "metadata": {key: value for key, value in store.metadata},
        "tables": tables,
    }


def _read_store_manifest(directory: Path) -> Mapping[str, object]:
    manifest_path = directory / _STORE_MANIFEST_NAME
    if not manifest_path.is_file():
        raise ResultStoreError(f"Result store manifest not found: {str(manifest_path)!r}.")
    try:
        decoded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ResultStoreError(f"Cannot read result store manifest: {exc}") from exc
    if not isinstance(decoded, Mapping):
        raise ResultStoreError("Result store manifest must be a JSON object.")
    return cast("Mapping[str, object]", decoded)


def _manifest_tables(
    manifest: Mapping[str, object],
) -> tuple[tuple[str, str, tuple[str, ...], dict[str, str] | None], ...]:
    raw_tables = manifest.get("tables")
    if not isinstance(raw_tables, Sequence) or isinstance(raw_tables, (str, bytes, bytearray)):
        raise ResultStoreError("Result store manifest 'tables' must be a list.")
    seen: set[str] = set()
    result: list[tuple[str, str, tuple[str, ...], dict[str, str] | None]] = []
    for index, raw_entry in enumerate(cast("Sequence[object]", raw_tables)):
        if not isinstance(raw_entry, Mapping):
            raise ResultStoreError(f"Result store manifest tables[{index}] must be an object.")
        entry = cast("Mapping[str, object]", raw_entry)
        name = entry.get("name")
        if not isinstance(name, str) or _STORE_RESULT_NAME_RE.fullmatch(name) is None:
            raise ResultStoreError(
                f"Result store manifest tables[{index}].name is invalid: {name!r}."
            )
        if name in seen:
            raise ResultStoreError(f"Duplicate table {name!r} in result store manifest.")
        seen.add(name)
        description = entry.get("description", "")
        if not isinstance(description, str):
            raise ResultStoreError(
                f"Result store manifest tables[{index}].description must be a string."
            )
        raw_columns = entry.get("columns")
        if not isinstance(raw_columns, Sequence) or isinstance(
            raw_columns, (str, bytes, bytearray)
        ):
            raise ResultStoreError(f"Result store manifest tables[{index}].columns must be a list.")
        columns_list: list[str] = []
        for column in cast("Sequence[object]", raw_columns):
            if not isinstance(column, str) or not column:
                raise ResultStoreError(
                    f"Result store manifest tables[{index}] has an invalid column name."
                )
            columns_list.append(column)
        encodings_raw = entry.get("encodings")
        encodings: dict[str, str] | None = None
        if encodings_raw is not None:
            if not isinstance(encodings_raw, Mapping):
                raise ResultStoreError(
                    f"Result store manifest tables[{index}].encodings must be an object."
                )
            encodings_mapping = cast("Mapping[object, object]", encodings_raw)
            if any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in encodings_mapping.items()
            ):
                raise ResultStoreError(
                    f"Result store manifest tables[{index}].encodings must map strings to strings."
                )
            encodings = cast("dict[str, str]", dict(encodings_mapping))
        result.append((name, description, tuple(columns_list), encodings))
    return tuple(result)


def _store_document_from_manifest(
    manifest: Mapping[str, object],
    table_documents: Mapping[str, Mapping[str, object]],
) -> dict[str, object]:
    document = dict(manifest)
    document["tables"] = {name: dict(table) for name, table in table_documents.items()}
    return document


def _validate_store_scalar(value: object, *, label: str) -> MetricValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultStoreError(f"{label} must not be NaN or infinite.")
        return 0.0 if value == 0.0 else value
    raise ResultStoreError(f"{label} must be a scalar metric value, got {type(value).__name__}.")


def _json_scalar_text(value: MetricValue) -> str:
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def _parse_json_scalar_text(raw: str, *, label: str) -> MetricValue:
    def reject_constant(token: str) -> object:
        raise ValueError(f"non-finite number {token!r} is not allowed")

    try:
        decoded = json.loads(raw, parse_constant=reject_constant)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ResultStoreError(f"{label}: invalid scalar {raw!r}: {exc}") from exc
    return _validate_store_scalar(decoded, label=label)


def export_result_store_json(
    store: ResultStore,
    path: str | Path | None = None,
    *,
    indent: int | None = 2,
) -> str:
    """Export a full result store as JSON text and optionally write ``path``."""
    text = store.to_json(indent=indent)
    if path is not None:
        _write_text(path, text + "\n")
    return text


def load_result_store_json(path: str | Path) -> ResultStore:
    """Load a :class:`ResultStore` from a complete JSON document."""
    try:
        text = _read_text(path)
    except (OSError, UnicodeError) as exc:
        raise ResultStoreError(f"Cannot read result store JSON: {exc}") from exc
    return ResultStore.from_json(text)


def export_result_store_csv(
    store: ResultStore,
    directory: str | Path,
) -> dict[str, Path]:
    """Export a result store as typed CSV tables plus ``manifest.json``.

    Each CSV cell is encoded as a JSON scalar so integers, floats, booleans,
    strings, and nulls round-trip without type inference ambiguity. Table
    descriptions, identifiers, catalogue definitions, runs, and store metadata
    live in ``manifest.json``.
    """
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for table in store.tables:
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(table.columns)
        for row in table.rows:
            writer.writerow([_json_scalar_text(cell) for cell in row])
        path = destination / f"{table.name}.csv"
        _write_text(path, buffer.getvalue())
        written[table.name] = path
    manifest = _store_manifest(store)
    _write_text(
        destination / _STORE_MANIFEST_NAME,
        json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n",
    )
    return written


def load_result_store_csv(directory: str | Path) -> ResultStore:
    """Reload a result store from :func:`export_result_store_csv` output."""
    source = Path(directory)
    manifest = _read_store_manifest(source)
    table_documents: dict[str, dict[str, object]] = {}
    for name, description, columns, _encodings in _manifest_tables(manifest):
        path = source / f"{name}.csv"
        if not path.is_file():
            raise ResultStoreError(f"Result store CSV table not found: {str(path)!r}.")
        try:
            rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
        except (OSError, UnicodeError) as exc:
            raise ResultStoreError(f"Cannot read result store CSV {str(path)!r}: {exc}") from exc
        if not rows:
            raise ResultStoreError(f"Result store CSV table {name!r} has no header row.")
        if tuple(rows[0]) != columns:
            raise ResultStoreError(
                f"Result store CSV table {name!r} header {rows[0]!r} does not match "
                f"manifest columns {list(columns)!r}."
            )
        parsed_rows: list[list[MetricValue]] = []
        for row_index, row in enumerate(rows[1:], start=1):
            if len(row) != len(columns):
                raise ResultStoreError(
                    f"Result store CSV table {name!r} row {row_index} has {len(row)} "
                    f"values, expected {len(columns)}."
                )
            parsed_rows.append(
                [
                    _parse_json_scalar_text(
                        cell,
                        label=f"CSV table {name!r} row {row_index} column {columns[i]!r}",
                    )
                    for i, cell in enumerate(row)
                ]
            )
        table_documents[name] = {
            "name": name,
            "description": description,
            "columns": list(columns),
            "rows": parsed_rows,
        }
    return ResultStore.from_dict(_store_document_from_manifest(manifest, table_documents))


def _encode_arrow_column(
    values: Sequence[MetricValue],
) -> tuple[str, Any, list[object]]:
    if not values:
        return "empty", _PA.string(), []
    non_null = [value for value in values if value is not None]
    if not non_null:
        return "null", _PA.string(), list(values)
    value_types = {type(value) for value in non_null}
    if value_types == {bool}:
        return "native", _PA.bool_(), list(values)
    if value_types == {int}:
        integers = [value for value in non_null if isinstance(value, int)]
        if all(_INT64_MIN <= value <= _INT64_MAX for value in integers):
            return "native", _PA.int64(), list(values)
        if all(0 <= value <= _UINT64_MAX for value in integers):
            return "native", _PA.uint64(), list(values)
    elif value_types == {float}:
        return "native", _PA.float64(), list(values)
    elif value_types == {str}:
        return "native", _PA.string(), list(values)
    encoded: list[object] = [_json_scalar_text(value) for value in values]
    return "json", _PA.string(), encoded


def export_result_store_parquet(
    store: ResultStore,
    directory: str | Path,
) -> dict[str, Path]:
    """Export a result store as Parquet tables plus ``manifest.json``.

    Homogeneous columns use native Arrow types (boolean, int64/uint64, double,
    or string). Mixed-type columns are stored as JSON-encoded strings with an
    encoding entry in the manifest so values and types round-trip exactly.
    """
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    encodings_by_table: dict[str, dict[str, str]] = {}
    for table in store.tables:
        fields: list[Any] = []
        arrays: list[Any] = []
        encodings: dict[str, str] = {}
        for column_index, column in enumerate(table.columns):
            values = [row[column_index] for row in table.rows]
            encoding, arrow_type, converted = _encode_arrow_column(values)
            encodings[column] = encoding
            fields.append(_PA.field(column, arrow_type))
            arrays.append(_PA.array(converted, type=arrow_type))
        table_metadata = {
            b"gliderx.table": json.dumps(
                {
                    "name": table.name,
                    "description": table.description,
                    "encodings": encodings,
                },
                sort_keys=True,
            ).encode("utf-8")
        }
        schema = _PA.schema(fields, metadata=table_metadata)
        arrow_table = _PA.Table.from_arrays(arrays, schema=schema)
        path = destination / f"{table.name}.parquet"
        try:
            _PQ.write_table(arrow_table, path)
        except Exception as exc:
            raise ResultStoreError(
                f"Cannot write result store Parquet {str(path)!r}: {exc}"
            ) from exc
        written[table.name] = path
        encodings_by_table[table.name] = encodings
    manifest = _store_manifest(store, encodings=encodings_by_table)
    _write_text(
        destination / _STORE_MANIFEST_NAME,
        json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n",
    )
    return written


def load_result_store_parquet(directory: str | Path) -> ResultStore:
    """Reload a result store from :func:`export_result_store_parquet` output."""
    source = Path(directory)
    manifest = _read_store_manifest(source)
    table_documents: dict[str, dict[str, object]] = {}
    for name, description, columns, encodings in _manifest_tables(manifest):
        if encodings is None:
            raise ResultStoreError(
                f"Result store Parquet manifest table {name!r} has no encodings metadata."
            )
        if set(encodings) != set(columns):
            raise ResultStoreError(
                f"Result store Parquet manifest table {name!r} encodings do not match columns."
            )
        path = source / f"{name}.parquet"
        if not path.is_file():
            raise ResultStoreError(f"Result store Parquet table not found: {str(path)!r}.")
        try:
            arrow_table = _PQ.read_table(path)
        except Exception as exc:
            raise ResultStoreError(
                f"Cannot read result store Parquet {str(path)!r}: {exc}"
            ) from exc
        if tuple(arrow_table.column_names) != columns:
            raise ResultStoreError(
                f"Result store Parquet table {name!r} columns {arrow_table.column_names!r} "
                f"do not match manifest columns {list(columns)!r}."
            )
        row_count = arrow_table.num_rows
        decoded_columns: dict[str, list[MetricValue]] = {}
        for column in columns:
            raw_values = cast("list[object]", arrow_table.column(column).to_pylist())
            if len(raw_values) != row_count:
                raise ResultStoreError(
                    f"Result store Parquet table {name!r} column {column!r} has an "
                    "inconsistent row count."
                )
            encoding = encodings[column]
            if encoding == "native":
                decoded_columns[column] = [
                    _validate_store_scalar(
                        value,
                        label=f"Parquet table {name!r} column {column!r}",
                    )
                    for value in raw_values
                ]
            elif encoding == "null":
                if any(value is not None for value in raw_values):
                    raise ResultStoreError(
                        f"Parquet table {name!r} column {column!r} is marked null but has values."
                    )
                decoded_columns[column] = [None] * row_count
            elif encoding == "json":
                decoded_columns[column] = [
                    (
                        None
                        if raw is None
                        else _parse_json_scalar_text(
                            raw if isinstance(raw, str) else json.dumps(raw, allow_nan=False),
                            label=f"Parquet table {name!r} column {column!r}",
                        )
                    )
                    for raw in raw_values
                ]
            elif encoding == "empty":
                if row_count != 0:
                    raise ResultStoreError(
                        f"Parquet table {name!r} column {column!r} is marked empty but table "
                        "has rows."
                    )
                decoded_columns[column] = []
            else:
                raise ResultStoreError(
                    f"Unknown Parquet encoding {encoding!r} for table {name!r} column {column!r}."
                )
        rows = [
            [decoded_columns[column][row_index] for column in columns]
            for row_index in range(row_count)
        ]
        table_documents[name] = {
            "name": name,
            "description": description,
            "columns": list(columns),
            "rows": rows,
        }
    return ResultStore.from_dict(_store_document_from_manifest(manifest, table_documents))


def export_result_store(
    store: ResultStore,
    path: str | Path,
    *,
    format: Literal["json", "csv", "parquet"] = "json",
) -> str | dict[str, Path]:
    """Export a result store using JSON, typed CSV, or Parquet format."""
    if format == "json":
        return export_result_store_json(store, path)
    if format == "csv":
        return export_result_store_csv(store, path)
    if format == "parquet":
        return export_result_store_parquet(store, path)
    raise ResultStoreError(f"Unsupported result store export format {format!r}.")


def load_result_store(
    path: str | Path,
    *,
    format: Literal["json", "csv", "parquet"] | None = None,
) -> ResultStore:
    """Load a result store, inferring JSON files or CSV/Parquet directories."""
    source = Path(path)
    selected = format
    if selected is None:
        if source.is_file():
            selected = "json"
        elif source.is_dir():
            manifest = _read_store_manifest(source)
            tables = _manifest_tables(manifest)
            if not tables:
                raise ResultStoreError("Result store directory has no tables.")
            first_name = tables[0][0]
            has_parquet = (source / f"{first_name}.parquet").is_file()
            has_csv = (source / f"{first_name}.csv").is_file()
            if has_parquet and not has_csv:
                selected = "parquet"
            elif has_csv and not has_parquet:
                selected = "csv"
            else:
                raise ResultStoreError(
                    "Cannot infer result store directory format; pass format='csv' or "
                    "format='parquet'."
                )
        else:
            raise ResultStoreError(f"Result store path not found: {str(source)!r}.")
    if selected == "json":
        return load_result_store_json(source)
    if selected == "csv":
        return load_result_store_csv(source)
    return load_result_store_parquet(source)


__all__ = [
    "export_result_json",
    "export_result_store",
    "export_result_store_csv",
    "export_result_store_json",
    "export_result_store_parquet",
    "export_result_tables_csv",
    "export_result_trajectories_csv",
    "export_table_csv",
    "export_trajectory_csv",
    "load_result_json",
    "load_result_store",
    "load_result_store_csv",
    "load_result_store_json",
    "load_result_store_parquet",
    "load_table_csv",
    "load_trajectory_csv",
    "render_report",
    "write_report_text",
]
