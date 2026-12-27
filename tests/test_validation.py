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


def test_probability_and_fixed_tuple_constraints_are_declarative() -> None:
    @gx.parameters
    class Scenario:
        chance: Annotated[float, gx.Probability()] = 0
        waits: Annotated[tuple[float, float], gx.TupleOf(2, gx.Positive())] = (1, 2)
        deviations: Annotated[tuple[float, float], gx.TupleOf(2, gx.NonNegative())] = (0, 0)

    scenario = Scenario()
    assert scenario.chance == 0.0
    assert scenario.waits == (1.0, 2.0)
    assert scenario.deviations == (0.0, 0.0)
    assert all(isinstance(value, float) for value in (scenario.waits + scenario.deviations))
    assert Scenario(chance=1).chance == 1.0

    for kwargs, message in (
        ({"chance": -0.01}, "chance must be between 0 and 1"),
        ({"chance": 1.01}, "chance must be between 0 and 1"),
        ({"chance": float("nan")}, "chance must be a finite number"),
        ({"chance": True}, "chance must be a finite number"),
        ({"waits": (1.0, 2.0, 3.0)}, "waits must be a tuple of 2 numbers"),
        ({"waits": [1.0, 2.0]}, "waits must be a tuple of 2 numbers"),
        ({"waits": (1.0, 0.0)}, r"waits\[2\] must be positive"),
        ({"waits": (True, 1.0)}, r"waits\[1\] must be a finite number"),
        ({"deviations": (1.0, -0.1)}, r"deviations\[2\] must be non-negative"),
    ):
        with pytest.raises(AuthoringError, match=message):
            Scenario(**cast("Any", kwargs))

    with pytest.raises(AuthoringError, match="TupleOf length must be a positive integer"):
        gx.TupleOf(0, gx.Positive())
    with pytest.raises(AuthoringError, match="TupleOf length must be a positive integer"):
        gx.TupleOf(cast("Any", True), gx.Positive())
    with pytest.raises(AuthoringError, match="TupleOf item must be a FieldConstraint"):
        gx.TupleOf(2, cast("Any", "positive"))


def test_finite_and_positive_int_constraints_validate_and_normalize() -> None:
    @gx.parameters
    class Scenario:
        balance: Annotated[float, gx.Finite()] = 0
        stages: Annotated[int, gx.PositiveInt()] = 4

    scenario = Scenario()
    assert scenario.balance == 0.0
    assert isinstance(scenario.balance, float)
    assert scenario.stages == 4
    assert Scenario(balance=-12.5, stages=1).balance == -12.5
    assert Scenario(balance=-0.0).balance == 0.0

    for kwargs, message in (
        ({"balance": float("nan")}, "balance must be a finite number"),
        ({"balance": float("inf")}, "balance must be a finite number"),
        ({"balance": True}, "balance must be a finite number"),
        ({"balance": "1"}, "balance must be a finite number"),
        ({"stages": 0}, "stages must be a positive integer"),
        ({"stages": -1}, "stages must be a positive integer"),
        ({"stages": 2.0}, "stages must be an integer"),
        ({"stages": True}, "stages must be an integer"),
        ({"stages": "2"}, "stages must be an integer"),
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
