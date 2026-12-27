"""Tests for validated scenario-supplied input definitions (INTI replacement)."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message, ModelContext, ScenarioInput
from gliderx.spec import ParameterSpec, ValueType
from gliderx.validation import FieldConstraint


class _Even(FieldConstraint):
    def validate(self, name: str, value: object) -> object:
        if not isinstance(value, int) or isinstance(value, bool) or value % 2 != 0:
            raise AuthoringError(f"{name} must be an even integer, got {value!r}.")
        return value


class Job(Message):
    service: float = 1.0


def test_scenario_input_inference_types_constraints_and_parsing() -> None:
    real = ScenarioInput(
        "arrival_rate",
        4,
        value_type=float,
        constraint=gx.Positive(),
        description="Mean interarrival",
    )
    assert real.name == "arrival_rate"
    assert real.value_type is ValueType.REAL
    assert real.default == 4.0
    assert real.constraint == gx.Positive()
    assert real.description == "Mean interarrival"
    assert real.validate(3) == 3.0
    assert real.parse_text("2.5") == 2.5
    assert real.to_spec() == ParameterSpec(
        "arrival_rate",
        ValueType.REAL,
        default=4.0,
        description="Mean interarrival",
    )
    assert real == ScenarioInput(
        "arrival_rate",
        4.0,
        value_type="real",
        constraint=gx.Positive(),
        description="Mean interarrival",
    )
    assert "ScenarioInput(name='arrival_rate'" in repr(real)

    assert ScenarioInput("flag", True).value_type is ValueType.BOOLEAN
    assert ScenarioInput("count", 3).value_type is ValueType.INTEGER
    assert ScenarioInput("rate", 2.5).value_type is ValueType.REAL
    assert ScenarioInput("label", "x").value_type is ValueType.STRING
    assert ScenarioInput("x", 1, value_type=int).value_type is ValueType.INTEGER
    assert ScenarioInput("x", True, value_type=bool).value_type is ValueType.BOOLEAN
    assert ScenarioInput("x", "a", value_type=str).value_type is ValueType.STRING
    assert ScenarioInput("x", 1, value_type="INTEGER").default == 1

    count = ScenarioInput("count", 3, constraint=gx.Positive())
    assert count.default == 3
    assert isinstance(count.default, int)
    assert count.validate(5) == 5
    assert isinstance(count.validate(5), int)
    assert count.parse_text(" 7 ") == 7

    even = ScenarioInput("even", 2, constraint=_Even())
    assert even.validate(4) == 4
    with pytest.raises(AuthoringError, match="even integer"):
        even.validate(3)

    assert ScenarioInput("flag", True).parse_text(" TRUE ") is True
    assert ScenarioInput("flag", False).parse_text("false") is False
    assert ScenarioInput("label", "x").parse_text("  keep spaces ") == "  keep spaces "

    with pytest.raises(AuthoringError, match="must be positive"):
        real.validate(0)
    with pytest.raises(AuthoringError, match="must be a finite number"):
        real.validate(True)
    with pytest.raises(AuthoringError, match="expects a real number"):
        real.parse_text("many")
    with pytest.raises(AuthoringError, match="expects an integer"):
        count.parse_text("1.5")
    with pytest.raises(AuthoringError, match="expects a boolean"):
        ScenarioInput("flag", True).parse_text("1")
    with pytest.raises(AuthoringError, match="textual value must be a string"):
        real.parse_text(cast("Any", 5))


def test_scenario_input_validation_errors() -> None:
    for name in ("Bad Name", "1bad", "", cast("Any", 5)):
        with pytest.raises(AuthoringError, match="snake_case"):
            ScenarioInput(cast("Any", name), 1.0)
    for default in (None, [1], float("nan"), float("inf")):
        with pytest.raises(AuthoringError, match="default must be"):
            ScenarioInput("x", cast("Any", default))
    with pytest.raises(AuthoringError, match="must be an integer"):
        ScenarioInput("x", 1.5, value_type=int)
    with pytest.raises(AuthoringError, match="must be a boolean"):
        ScenarioInput("x", "yes", value_type=bool)
    with pytest.raises(AuthoringError, match="must be a string"):
        ScenarioInput("x", 1, value_type=str)
    with pytest.raises(AuthoringError, match="value_type must be one of"):
        ScenarioInput("x", 1, value_type=cast("Any", list))
    with pytest.raises(AuthoringError, match="value_type must be one of"):
        ScenarioInput("x", 1, value_type=cast("Any", "unknown"))
    with pytest.raises(AuthoringError, match="constraint must be a FieldConstraint"):
        ScenarioInput("x", 1, constraint=cast("Any", lambda name, value: value))
    with pytest.raises(AuthoringError, match="description must be a string"):
        ScenarioInput("x", 1, description=cast("Any", 5))
    with pytest.raises(AuthoringError, match="must be positive"):
        ScenarioInput("x", 0, constraint=gx.Positive())
    with pytest.raises(AuthoringError, match="must be non-negative"):
        ScenarioInput("x", -1, constraint=gx.NonNegative())


def test_model_inputs_resolution_and_run_integration() -> None:
    model = gx.Model("inputs")
    mean = model.add_input(
        "mean_service",
        2.0,
        constraint=gx.Positive(),
        description="Mean service time",
    )
    label = model.add_input(ScenarioInput("label", "standard"))
    count = model.add_input("count", 2, constraint=gx.Positive())
    assert model.inputs == {"mean_service": mean, "label": label, "count": count}
    assert model.get_input("mean_service") is mean
    assert model.get_input("missing") is None
    assert model.input("label") is label
    assert model.resolve_inputs() == {
        "mean_service": 2.0,
        "label": "standard",
        "count": 2,
    }
    assert model.resolve_inputs({"mean_service": 3, "label": "vip", "count": 4}) == {
        "mean_service": 3.0,
        "label": "vip",
        "count": 4,
    }

    with pytest.raises(AuthoringError, match="already used"):
        model.add_input("label", "other")
    with pytest.raises(AuthoringError, match="already used"):
        model.add_input(ScenarioInput("label", "other"))
    with pytest.raises(AuthoringError, match="requires a default"):
        model.add_input("missing")
    with pytest.raises(AuthoringError, match="either a ScenarioInput or name/default"):
        model.add_input(ScenarioInput("new_input", 1), 2)
    with pytest.raises(AuthoringError, match="ScenarioInput or name/default"):
        model.add_input(cast("Any", 5))
    with pytest.raises(AuthoringError, match="no scenario input named"):
        model.input("missing")
    with pytest.raises(AuthoringError, match="Unknown scenario input"):
        model.resolve_inputs({"missing": 1})
    with pytest.raises(AuthoringError, match="must be positive"):
        model.resolve_inputs({"mean_service": 0})
    with pytest.raises(AuthoringError, match="must be an integer"):
        model.resolve_inputs({"count": 2.5})
    with pytest.raises(AuthoringError, match="must be a mapping"):
        model.resolve_inputs(cast("Any", 5))
    with pytest.raises(AuthoringError, match="names must be strings"):
        model.resolve_inputs(cast("Any", {1: 2}))

    calls: list[tuple[float, object, object, object, dict[str, object]]] = []

    def activate(ctx: ModelContext) -> None:
        service = cast("float", ctx.input("mean_service"))
        calls.append(
            (
                ctx.now,
                service,
                ctx.input("label"),
                ctx.input("count"),
                dict(ctx.inputs),
            )
        )
        ctx.send(ctx.create(Job, service=service))

    def service_time(ctx: ModelContext, message: Message) -> float:
        del ctx
        return cast("Job", message).service

    source = model.add(gx.Input("source", on_activate=activate))
    model.add(gx.Resource("server", capacity=1, service_time=service_time))
    model.add(gx.Exit("sink"))
    model.activate(source, at=0.0)

    default_result = model.run(seed=1, until=3.0)
    assert calls[-1] == (
        0.0,
        2.0,
        "standard",
        2,
        {"mean_service": 2.0, "label": "standard", "count": 2},
    )
    default_metadata = dict(default_result.metadata)
    assert default_metadata == {
        "input.count": 2,
        "input.label": "standard",
        "input.mean_service": 2.0,
        "model": "inputs",
        "seed": 1,
    }
    assert default_result.value("exit.sink.count") == 1
    assert default_result.value("exit.sink.sojourn.mean") == 2.0

    calls.clear()
    override_result = model.run(
        seed=1,
        until=3.0,
        inputs={"mean_service": 1.5, "label": "vip", "count": 5},
    )
    assert calls[-1] == (
        0.0,
        1.5,
        "vip",
        5,
        {"mean_service": 1.5, "label": "vip", "count": 5},
    )
    assert dict(override_result.metadata)["input.mean_service"] == 1.5
    assert dict(override_result.metadata)["input.label"] == "vip"
    assert override_result.value("exit.sink.sojourn.mean") == 1.5
    # Model definitions are not mutated by run overrides.
    assert model.resolve_inputs()["mean_service"] == 2.0

    calls.clear()
    with pytest.raises(AuthoringError, match="must be positive"):
        model.run(seed=1, until=3.0, inputs={"mean_service": -1})
    assert calls == []
    with pytest.raises(AuthoringError, match="Unknown scenario input"):
        model.run(seed=1, until=3.0, inputs={"ghost": 1})

    session = model.session(seed=1, until=2.0, inputs={"label": "session"}, cleanup=False)
    assert session.inputs == {
        "mean_service": 2.0,
        "label": "session",
        "count": 2,
    }
    assert session.input("label") == "session"
    with pytest.raises(AuthoringError, match="no scenario input named"):
        session.input("missing")
    calls.clear()
    session_result = session.run()
    assert calls[-1][2] == "session"
    assert dict(session_result.metadata)["input.label"] == "session"
    session.close()


def test_context_input_missing_raises() -> None:
    model = gx.Model("missing_input")
    model.add(gx.Exit("sink"))
    model.add(gx.Autonomous("bad", on_activate=lambda ctx: ctx.input("missing")))
    model.activate("bad", at=0.0)
    with pytest.raises(AuthoringError, match="no scenario input named 'missing'"):
        model.run(seed=1, until=1.0)
