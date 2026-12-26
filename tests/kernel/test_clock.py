"""Tests for the simulation clock."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import InvalidTimeError, SimulationClock


def test_clock_starts_at_zero_by_default() -> None:
    clock = SimulationClock()
    assert clock.now == 0.0
    assert repr(clock) == "SimulationClock(now=0.0)"


def test_clock_accepts_positive_start_and_normalises_negative_zero() -> None:
    assert SimulationClock(5).now == 5.0
    clock = SimulationClock(-0.0)
    assert clock.now == 0.0
    assert str(clock.now) == "0.0"


def test_clock_advances_forward_and_accepts_same_time() -> None:
    clock = SimulationClock(1.5)
    clock.advance_to(2.0)
    clock.advance_to(2.0)
    assert clock.now == 2.0


def test_clock_rejects_backwards_movement() -> None:
    clock = SimulationClock(3.0)
    with pytest.raises(InvalidTimeError, match="backwards"):
        clock.advance_to(2.999)
    assert clock.now == 3.0


@pytest.mark.parametrize("value", [-0.1, float("inf"), float("-inf"), float("nan"), True, "1"])
def test_clock_rejects_invalid_start_and_target_values(value: Any) -> None:
    with pytest.raises(InvalidTimeError):
        SimulationClock(cast("Any", value))
    clock = SimulationClock()
    with pytest.raises(InvalidTimeError):
        clock.advance_to(cast("Any", value))
    assert clock.now == 0.0
