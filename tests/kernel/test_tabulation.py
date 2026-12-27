"""Tests for frequency tables with underflow/overflow classes."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx.kernel import (
    FrequencyBinKind,
    FrequencyTable,
    FrequencyTableSummary,
    ResultBuilder,
    StatisticsError,
)


def test_frequency_table_uniform_classes_boundaries_and_export() -> None:
    table = FrequencyTable("wait_times", start=0.0, width=5.0, intervals=15)
    assert table.name == "wait_times"
    assert table.start == 0.0
    assert table.end == 75.0
    assert table.width == 5.0
    assert table.intervals == 15
    assert table.edges == pytest.approx(tuple(5.0 * index for index in range(16)))
    assert table.counts == (0,) * 17
    assert table.total == 0

    empty = table.summary()
    assert empty.total == 0
    assert empty.underflow == 0
    assert empty.overflow == 0
    assert len(empty.bins) == 17
    assert all(item.relative_frequency == 0.0 for item in empty.bins)

    values = [
        -0.001,
        -100.0,
        0.0,
        4.999,
        5.0,
        9.999,
        74.999,
        75.0,
        100.0,
    ]
    assert [table.add(value) for value in values] == [0, 0, 1, 1, 2, 2, 15, 16, 16]
    assert table.underflow_count == 2
    assert table.overflow_count == 2
    assert table.total == len(values)
    assert table.counts[0] == 2
    assert table.counts[1] == 2
    assert table.counts[2] == 2
    assert table.counts[15] == 1
    assert table.counts[16] == 2

    summary = table.summary()
    assert isinstance(summary, FrequencyTableSummary)
    assert summary.name == "wait_times"
    assert summary.edges == table.edges
    assert summary.total == 9
    assert summary.underflow == 2
    assert summary.overflow == 2
    assert summary.counts == table.counts
    assert summary.bins[0].kind is FrequencyBinKind.UNDERFLOW
    assert summary.bins[0].low is None
    assert summary.bins[0].high == 0.0
    assert summary.bins[0].count == 2
    assert summary.bins[1].kind is FrequencyBinKind.INTERVAL
    assert summary.bins[1].index == 1
    assert summary.bins[1].low == 0.0
    assert summary.bins[1].high == 5.0
    assert summary.bins[1].count == 2
    assert summary.bins[1].relative_frequency == pytest.approx(2.0 / 9.0)
    assert summary.bins[-1].kind is FrequencyBinKind.OVERFLOW
    assert summary.bins[-1].index == 16
    assert summary.bins[-1].low == 75.0
    assert summary.bins[-1].high is None
    assert summary.bins[-1].count == 2

    exported = table.to_dict()
    assert exported == summary.to_dict()
    assert exported["edges"] == list(table.edges)
    assert cast("list[dict[str, object]]", exported["bins"])[-1] == {
        "index": 16,
        "kind": "overflow",
        "low": 75.0,
        "high": None,
        "count": 2,
        "relative_frequency": 2.0 / 9.0,
    }
    json.dumps(exported, allow_nan=False)


def test_frequency_table_from_edges_reset_fresh_and_with_name() -> None:
    table = FrequencyTable.from_edges("custom_classes", (-1.0, 0.0, 10.0, 100.0))
    assert table.name == "custom_classes"
    assert table.width is None
    assert table.edges == (-1.0, 0.0, 10.0, 100.0)
    assert table.intervals == 3
    assert table.start == -1.0
    assert table.end == 100.0
    assert table.counts == (0, 0, 0, 0, 0)

    for value in (-2.0, -1.0, -0.1, 0.0, 9.999, 10.0, 99.999, 100.0):
        table.add(value)
    assert table.counts == (1, 2, 2, 2, 1)
    assert table.total == 8
    assert table.summary().bins[2].low == 0.0
    assert table.summary().bins[2].high == 10.0

    fresh = table.fresh()
    assert fresh is not table
    assert fresh.name == table.name
    assert fresh.edges == table.edges
    assert fresh.width is None
    assert fresh.counts == (0, 0, 0, 0, 0)
    assert table.total == 8

    renamed = table.with_name("renamed_classes")
    assert renamed.name == "renamed_classes"
    assert renamed.edges == table.edges
    assert renamed.counts == (0, 0, 0, 0, 0)

    uniform = FrequencyTable("uniform", start=2.0, width=1.5, intervals=2)
    uniform.add(2.0)
    renamed_uniform = uniform.with_name("uniform_renamed")
    assert renamed_uniform.name == "uniform_renamed"
    assert renamed_uniform.width == 1.5
    assert renamed_uniform.edges == (2.0, 3.5, 5.0)
    assert renamed_uniform.counts == (0, 0, 0, 0)
    assert uniform.total == 1

    table.reset()
    assert table.total == 0
    assert table.counts == (0, 0, 0, 0, 0)
    assert "FrequencyTable(name='custom_classes'" in repr(table)


def test_frequency_table_validation_errors() -> None:
    for name, message in (
        ("", "snake_case"),
        ("Bad-Name", "snake_case"),
        (cast("Any", 5), "snake_case"),
    ):
        with pytest.raises(StatisticsError, match=message):
            FrequencyTable(cast("Any", name))

    for start in (float("nan"), float("inf"), True, "0"):
        with pytest.raises(StatisticsError, match="start"):
            FrequencyTable("table", start=cast("Any", start))
    for width, message in (
        (-1.0, "positive"),
        (0.0, "positive"),
        (True, "width"),
        (float("nan"), "width"),
    ):
        with pytest.raises(StatisticsError, match=message):
            FrequencyTable("table", width=cast("Any", width))
    for intervals in (0, -1, 1.5, True, "5"):
        with pytest.raises(StatisticsError, match="intervals"):
            FrequencyTable("table", intervals=cast("Any", intervals))
    with pytest.raises(StatisticsError, match="Frequency table edge"):
        FrequencyTable("table", start=1e308, width=1e308, intervals=2)

    for edges, message in (
        (cast("Any", 5), "sequence"),
        ("ab", "sequence"),
        ((), "at least two"),
        ((0.0,), "at least two"),
        ((0.0, float("nan")), "edge"),
        ((0.0, True), "edge"),
        ((0.0, 0.0), "strictly increasing"),
        ((2.0, 1.0), "strictly increasing"),
    ):
        with pytest.raises(StatisticsError, match=message):
            FrequencyTable.from_edges("table", cast("Any", edges))

    table = FrequencyTable("table", start=0.0, width=1.0, intervals=1)
    for value in (float("nan"), float("inf"), True, "1", None):
        with pytest.raises(StatisticsError, match="Frequency table value"):
            table.add(cast("Any", value))
    assert table.total == 0
    with pytest.raises(StatisticsError, match="Frequency table value"):
        table.bin_index(cast("Any", float("nan")))
    with pytest.raises(StatisticsError, match="snake_case"):
        table.with_name("Bad Name")


def test_frequency_table_metrics_recording_and_exports() -> None:
    table = FrequencyTable("wait_times", start=0.0, width=5.0, intervals=2)
    for value in (-1.0, 1.0, 7.0, 12.0, 13.0):
        table.add(value)
    builder = ResultBuilder()
    summary = table.record_metrics(builder)
    result = builder.snapshot()
    assert summary.total == 5
    assert result.value("table.wait_times.total") == 5
    assert result.value("table.wait_times.underflow") == 1
    assert result.value("table.wait_times.overflow") == 2
    assert result.value("table.wait_times.interval_0.count") == 1
    assert result.value("table.wait_times.interval_0.relative_frequency") == pytest.approx(0.2)
    assert result.value("table.wait_times.interval_1.count") == 1
    assert result.value("table.wait_times.interval_1.relative_frequency") == pytest.approx(0.2)

    custom = ResultBuilder()
    table.record_metrics(custom, prefix="tab.custom")
    custom_result = custom.snapshot()
    assert custom_result.value("tab.custom.total") == 5
    assert custom_result.value("tab.custom.interval_1.count") == 1

    table.reset()
    empty = ResultBuilder()
    table.record_metrics(empty)
    empty_result = empty.snapshot()
    assert empty_result.value("table.wait_times.total") == 0
    assert empty_result.value("table.wait_times.interval_0.relative_frequency") == 0.0


def test_frequency_table_public_export() -> None:
    assert gx.FrequencyTable is FrequencyTable
