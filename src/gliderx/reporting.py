"""Reporting and file-export helpers for immutable simulation results.

Kernel result objects remain pure data: they can render text, dictionaries,
JSON strings, and CSV strings without performing I/O. This module provides the
thin file-writing/reading layer used by scripts, CLI tools, and reports.
"""

from __future__ import annotations

from pathlib import Path

from gliderx.kernel.results import ResultTable, SimulationResult, Trajectory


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


__all__ = [
    "export_result_json",
    "export_result_tables_csv",
    "export_result_trajectories_csv",
    "export_table_csv",
    "export_trajectory_csv",
    "load_result_json",
    "load_table_csv",
    "load_trajectory_csv",
    "render_report",
    "write_report_text",
]
