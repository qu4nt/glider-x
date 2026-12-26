"""Property-based checks of online sample and time-weighted moments."""

from __future__ import annotations

import math
import statistics

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gliderx.kernel import RunningMoments, TimeWeightedStats

FINITE_VALUES = st.floats(
    min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False, width=64
)
POSITIVE_DURATIONS = st.floats(
    min_value=0.01, max_value=5.0, allow_nan=False, allow_infinity=False, width=64
)
STEPS = st.lists(
    st.tuples(POSITIVE_DURATIONS, FINITE_VALUES),
    min_size=0,
    max_size=20,
)


@settings(max_examples=100, deadline=None)
@given(st.lists(FINITE_VALUES, min_size=2, max_size=60))
def test_running_moments_match_standard_library(values: list[float]) -> None:
    moments = RunningMoments()
    for value in values:
        moments.observe(value)

    summary = moments.summary()

    assert summary.count == len(values)
    assert summary.total == pytest.approx(math.fsum(values), rel=1e-9, abs=1e-9)
    assert summary.mean == pytest.approx(statistics.fmean(values), rel=1e-9, abs=1e-9)
    assert summary.variance == pytest.approx(statistics.variance(values), rel=1e-8, abs=1e-8)
    assert summary.std_dev == pytest.approx(
        math.sqrt(statistics.variance(values)), rel=1e-8, abs=1e-8
    )
    assert summary.min == min(values)
    assert summary.max == max(values)


@settings(max_examples=100, deadline=None)
@given(FINITE_VALUES, STEPS, POSITIVE_DURATIONS)
def test_time_weighted_stats_match_direct_piecewise_integration(
    initial: float,
    steps: list[tuple[float, float]],
    tail: float,
) -> None:
    stats = TimeWeightedStats(initial, start_time=0.0)
    time = 0.0
    current = initial
    area = 0.0
    area_sq = 0.0
    minimum = initial
    maximum = initial

    for duration, value in steps:
        time += duration
        area += current * duration
        area_sq += current * current * duration
        stats.observe(value, at_time=time)
        current = value
        minimum = min(minimum, value)
        maximum = max(maximum, value)

    end_time = time + tail
    total_area = area + current * tail
    total_area_sq = area_sq + current * current * tail
    elapsed = end_time
    mean = total_area / elapsed
    variance = max(0.0, total_area_sq / elapsed - mean * mean)

    summary = stats.summary(end_time)

    assert summary.elapsed == pytest.approx(elapsed)
    assert summary.mean == pytest.approx(mean, rel=1e-10, abs=1e-10)
    assert summary.variance == pytest.approx(variance, rel=1e-8, abs=1e-8)
    assert summary.std_dev == pytest.approx(math.sqrt(summary.variance), rel=1e-12, abs=1e-12)
    assert summary.min == minimum
    assert summary.max == maximum
    assert summary.final == current
