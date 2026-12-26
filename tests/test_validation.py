"""Tests for numeric utilities and validated parameter dataclasses."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Annotated, Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError
from gliderx.utils import finite_number


def test_finite_number_accepts_reals_and_rejects_bad_values() -> None:
    assert finite_number(3, name="count") == 3.0
    assert finite_number(1.5, name="rate") == 1.5
    assert finite_number(-0.0, name="zero") == 0.0
    assert isinstance(finite_number(3, name="count"), float)

    for value in (True, False, "4", None, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(AuthoringError, match="value must be a finite number"):
            finite_number(cast("Any", value), name="value")


def test_parameters_decorator_generates_validation_and_defaults() -> None:
    @gx.parameters
    class Scenario:
        rate: Annotated[float, gx.Positive()] = 4
        spread: Annotated[float, gx.NonNegative()] = 0.8
        label: str = "default"

    scenario = Scenario()
    assert scenario.rate == 4.0
    assert isinstance(scenario.rate, float)
    assert scenario.spread == 0.8
    assert scenario.label == "default"
    assert not hasattr(scenario, "__dict__")

    with pytest.raises(FrozenInstanceError):
        scenario.rate = 5.0  # type: ignore[misc]

    custom = Scenario(rate=2, spread=0.0)
    assert custom.rate == 2.0
    assert custom.spread == 0.0

    for kwargs, message in (
        ({"rate": 0.0}, "rate must be positive"),
        ({"rate": -1.0}, "rate must be positive"),
        ({"spread": -0.1}, "spread must be non-negative"),
        ({"rate": float("nan")}, "rate must be a finite number"),
        ({"spread": float("inf")}, "spread must be a finite number"),
        ({"rate": True}, "rate must be a finite number"),
        ({"spread": "1"}, "spread must be a finite number"),
    ):
        with pytest.raises(AuthoringError, match=message):
            Scenario(**cast("Any", kwargs))


def test_parameters_decorator_preserves_existing_post_init() -> None:
    @gx.parameters
    class Doubled:
        base: Annotated[int, gx.Positive()] = 1

        def __post_init__(self) -> None:
            object.__setattr__(self, "base", self.base * 2)

    assert Doubled(base=3).base == 6

    @gx.parameters(frozen=False, slots=False)
    class Mutable:
        value: Annotated[float, gx.NonNegative()] = 1.0

    instance = Mutable(value=2)
    instance.value = 3.0
    assert instance.value == 3.0
    with pytest.raises(AuthoringError, match="value must be non-negative"):
        Mutable(value=-1)
