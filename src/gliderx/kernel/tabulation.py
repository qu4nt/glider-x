"""Frequency tables with underflow/overflow classes (legacy ``TABLES``/``TAB``).

A table classifies finite real observations into ordered contiguous intervals.
Values strictly below the first edge go to the underflow class; values greater
than or equal to the last edge go to the overflow class. Intervals are
half-open ``[low, high)`` so every value maps to exactly one class.
"""

from __future__ import annotations

import bisect
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from gliderx.kernel.errors import StatisticsError
from gliderx.kernel.results import MetricValue, ResultTable
from gliderx.metrics import standard_metric_definition

if TYPE_CHECKING:
    from gliderx.kernel.results import ResultBuilder

_TABLE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _table_name(value: object) -> str:
    if not isinstance(value, str) or _TABLE_NAME_RE.fullmatch(value) is None:
        raise StatisticsError(
            f"Frequency table name must be a lowercase snake_case identifier, got {value!r}."
        )
    return value


def _finite_value(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StatisticsError(f"{label} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise StatisticsError(f"{label} must be a finite real number, got {value!r}.")
    return 0.0 if result == 0 else result


def _positive_intervals(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StatisticsError(
            f"Frequency table intervals must be a positive integer, got {value!r}."
        )
    return value


def _edge_sequence(value: object) -> Sequence[object]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(value, Sequence):
        raise StatisticsError(
            "Frequency table edges must be a sequence of finite increasing numbers."
        )
    return cast("Sequence[object]", value)


def _record_standard_metric(
    builder: ResultBuilder,
    name: str,
    value: MetricValue,
) -> None:
    definition = standard_metric_definition(name)
    if definition is None:
        builder.set_metric(name, value)
        return
    builder.set_metric(name, value, unit=definition.unit, description=definition.description)


class FrequencyBinKind(StrEnum):
    """Kinds of frequency-table classes."""

    UNDERFLOW = "underflow"
    INTERVAL = "interval"
    OVERFLOW = "overflow"


@dataclass(frozen=True, slots=True)
class FrequencyBin:
    """Immutable snapshot of one frequency-table class."""

    index: int
    kind: FrequencyBinKind
    low: float | None
    high: float | None
    count: int
    relative_frequency: float

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation."""
        return {
            "index": self.index,
            "kind": self.kind.value,
            "low": self.low,
            "high": self.high,
            "count": self.count,
            "relative_frequency": self.relative_frequency,
        }


@dataclass(frozen=True, slots=True)
class FrequencyTableSummary:
    """Immutable snapshot of a frequency table's bins and counts."""

    name: str
    edges: tuple[float, ...]
    total: int
    underflow: int
    overflow: int
    counts: tuple[int, ...]
    bins: tuple[FrequencyBin, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation with bins and counts."""
        return {
            "name": self.name,
            "edges": list(self.edges),
            "total": self.total,
            "underflow": self.underflow,
            "overflow": self.overflow,
            "counts": list(self.counts),
            "bins": [item.to_dict() for item in self.bins],
        }


class FrequencyTable:
    """Mutable class-counter table with explicit interval edges.

    Uniform classes are constructed with ``start``, ``width``, and ``intervals``.
    For example ``FrequencyTable("wait", start=0, width=5, intervals=15)`` has
    underflow ``< 0``, intervals ``[0, 5), ..., [70, 75)``, and overflow
    ``>= 75``. Non-uniform classes are available through :meth:`from_edges`.
    """

    __slots__ = ("_counts", "_edges", "_name", "_width")

    def __init__(
        self,
        name: str,
        *,
        start: float = 0.0,
        width: float = 1.0,
        intervals: int = 10,
    ) -> None:
        self._name = _table_name(name)
        begin = _finite_value(start, label="Frequency table start")
        step = _finite_value(width, label="Frequency table width")
        if step <= 0.0:
            raise StatisticsError(f"Frequency table width must be positive, got {width!r}.")
        resolved_intervals = _positive_intervals(intervals)
        edges = [
            _finite_value(begin + index * step, label="Frequency table edge")
            for index in range(resolved_intervals + 1)
        ]
        self._name = self._name
        self._edges = tuple(edges)
        self._width: float | None = step
        self._counts = [0] * (resolved_intervals + 2)

    @classmethod
    def from_edges(cls, name: str, edges: Sequence[float]) -> FrequencyTable:
        """Create a table with explicit strictly increasing interval edges."""
        validated_name = _table_name(name)
        raw_edges = _edge_sequence(edges)
        if len(raw_edges) < 2:
            raise StatisticsError("Frequency table edges must contain at least two values.")
        normalized: list[float] = []
        previous: float | None = None
        for index, edge in enumerate(raw_edges):
            value = _finite_value(edge, label=f"Frequency table edge {index}")
            if previous is not None and value <= previous:
                raise StatisticsError(
                    "Frequency table edges must be strictly increasing; "
                    f"edge {index} value {value!r} follows {previous!r}."
                )
            normalized.append(value)
            previous = value
        table = cls.__new__(cls)
        table._name = validated_name
        table._edges = tuple(normalized)
        table._width = None
        table._counts = [0] * (len(normalized) + 1)
        return table

    @property
    def name(self) -> str:
        """Table identifier."""
        return self._name

    @property
    def edges(self) -> tuple[float, ...]:
        """Interval edges ``(e0, e1, ..., en)`` in ascending order."""
        return self._edges

    @property
    def intervals(self) -> int:
        """Number of bounded intervals (excluding underflow and overflow)."""
        return len(self._edges) - 1

    @property
    def start(self) -> float:
        """First interval edge; values below it are underflow."""
        return self._edges[0]

    @property
    def end(self) -> float:
        """Last interval edge; values at or above it are overflow."""
        return self._edges[-1]

    @property
    def width(self) -> float | None:
        """Uniform interval width, or ``None`` for explicit non-uniform edges."""
        return self._width

    @property
    def counts(self) -> tuple[int, ...]:
        """Counts in order: underflow, intervals 0..N-1, overflow."""
        return tuple(self._counts)

    @property
    def underflow_count(self) -> int:
        """Number of values strictly below the first edge."""
        return self._counts[0]

    @property
    def overflow_count(self) -> int:
        """Number of values greater than or equal to the last edge."""
        return self._counts[-1]

    @property
    def total(self) -> int:
        """Total number of tabulated observations including underflow/overflow."""
        return sum(self._counts)

    def bin_index(self, value: object) -> int:
        """Return the counts-array index for ``value`` without modifying counts.

        Index ``0`` is underflow, indexes ``1..intervals`` are bounded intervals,
        and index ``intervals + 1`` is overflow.
        """
        numeric = _finite_value(value, label="Frequency table value")
        if numeric < self._edges[0]:
            return 0
        if numeric >= self._edges[-1]:
            return len(self._edges)
        interval_index = bisect.bisect_right(self._edges, numeric) - 1
        return interval_index + 1

    def add(self, value: object) -> int:
        """Classify ``value``, increment its class count, and return the class index."""
        index = self.bin_index(value)
        self._counts[index] += 1
        return index

    def reset(self) -> None:
        """Reset all class counts to zero while preserving table structure."""
        self._counts = [0] * len(self._counts)

    def fresh(self) -> FrequencyTable:
        """Return a new zero-count table with the same name and class edges."""
        if self._width is not None:
            return FrequencyTable(
                self._name,
                start=self._edges[0],
                width=self._width,
                intervals=self.intervals,
            )
        return FrequencyTable.from_edges(self._name, self._edges)

    def with_name(self, name: str) -> FrequencyTable:
        """Return a new zero-count table with a different name."""
        validated_name = _table_name(name)
        if self._width is not None:
            return FrequencyTable(
                validated_name,
                start=self._edges[0],
                width=self._width,
                intervals=self.intervals,
            )
        return FrequencyTable.from_edges(validated_name, self._edges)

    def summary(self) -> FrequencyTableSummary:
        """Return an immutable snapshot of bins, counts, and relative frequencies."""
        total = self.total
        counts = self._counts
        bins: list[FrequencyBin] = [
            FrequencyBin(
                index=0,
                kind=FrequencyBinKind.UNDERFLOW,
                low=None,
                high=self._edges[0],
                count=counts[0],
                relative_frequency=counts[0] / total if total > 0 else 0.0,
            )
        ]
        for interval_index in range(self.intervals):
            count = counts[interval_index + 1]
            bins.append(
                FrequencyBin(
                    index=interval_index + 1,
                    kind=FrequencyBinKind.INTERVAL,
                    low=self._edges[interval_index],
                    high=self._edges[interval_index + 1],
                    count=count,
                    relative_frequency=count / total if total > 0 else 0.0,
                )
            )
        bins.append(
            FrequencyBin(
                index=len(counts) - 1,
                kind=FrequencyBinKind.OVERFLOW,
                low=self._edges[-1],
                high=None,
                count=counts[-1],
                relative_frequency=counts[-1] / total if total > 0 else 0.0,
            )
        )
        return FrequencyTableSummary(
            name=self._name,
            edges=self._edges,
            total=total,
            underflow=counts[0],
            overflow=counts[-1],
            counts=tuple(counts),
            bins=tuple(bins),
        )

    def to_dict(self) -> dict[str, object]:
        """Export bins, edges, counts, and relative frequencies as JSON-compatible data."""
        return self.summary().to_dict()

    def to_result_table(self) -> ResultTable:
        """Return a structured result table with one row per class."""
        summary = self.summary()
        rows = tuple(
            (
                item.kind.value,
                item.index,
                item.low,
                item.high,
                item.count,
                item.relative_frequency,
            )
            for item in summary.bins
        )
        return ResultTable(
            name=self._name,
            columns=("kind", "index", "low", "high", "count", "relative_frequency"),
            rows=rows,
            description=f"Frequency table {self._name!r}",
        )

    def record_metrics(
        self,
        builder: ResultBuilder,
        *,
        prefix: str | None = None,
    ) -> FrequencyTableSummary:
        """Record total, overflow/underflow, and interval counts into a result builder."""
        summary = self.summary()
        base = f"table.{self._name}" if prefix is None else prefix
        _record_standard_metric(builder, f"{base}.total", summary.total)
        _record_standard_metric(builder, f"{base}.underflow", summary.underflow)
        _record_standard_metric(builder, f"{base}.overflow", summary.overflow)
        for interval_index in range(self.intervals):
            bin_summary = summary.bins[interval_index + 1]
            _record_standard_metric(
                builder, f"{base}.interval_{interval_index}.count", bin_summary.count
            )
            _record_standard_metric(
                builder,
                f"{base}.interval_{interval_index}.relative_frequency",
                bin_summary.relative_frequency,
            )
        return summary

    def __repr__(self) -> str:
        return f"FrequencyTable(name={self._name!r}, edges={self._edges!r}, total={self.total})"


__all__ = [
    "FrequencyBin",
    "FrequencyBinKind",
    "FrequencyTable",
    "FrequencyTableSummary",
]
