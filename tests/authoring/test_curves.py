"""Tests for attaching curves to authoring models and using named streams."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Curve, CurveMode, ModelContext
from gliderx.kernel import RandomStreams
from gliderx.spec import CurveSpec


def test_model_add_curve_overloads_lookup_and_specs() -> None:
    model = gx.Model("curves_model")
    model.add(gx.Exit("sink"))

    ramp = Curve.polyg([(0, 0), (10, 20)], name="ramp")
    assert model.add_curve(ramp) is ramp
    assert model.curves == {"ramp": ramp}
    assert model.get_curve("ramp") is ramp
    assert model.get_curve("missing") is None
    assert model.curve("ramp") is ramp

    unnamed = Curve.freq([("a", 1), ("b", 3)])
    attached = model.add_curve(unnamed, name="kind")
    assert attached.name == "kind"
    assert unnamed.name is None
    assert model.curve("kind") is attached

    steps = Curve.stair([(0, 0), (1, 1)])
    attached_steps = model.add_curve("steps", steps)
    assert attached_steps.name == "steps"
    assert steps.name is None
    assert list(model.curves) == ["ramp", "kind", "steps"]
    assert model.curve_specs() == (
        CurveSpec("ramp", CurveMode.POLYG, ((0.0, 0.0), (10.0, 20.0))),
        CurveSpec("kind", CurveMode.FREQ, (("a", 1.0), ("b", 3.0))),
        CurveSpec("steps", CurveMode.STAIR, ((0.0, 0.0), (1.0, 1.0))),
    )

    with pytest.raises(AuthoringError, match="already used"):
        model.add_curve(Curve.disc([(1, 2)], name="ramp"))
    with pytest.raises(AuthoringError, match="already named"):
        model.add_curve("other", ramp)
    with pytest.raises(AuthoringError, match="must have a name"):
        model.add_curve(Curve.disc([(1, 2)]))
    with pytest.raises(AuthoringError, match="requires a Curve"):
        model.add_curve("solo", cast("Any", 5))
    with pytest.raises(AuthoringError, match="requires a Curve"):
        model.add_curve("solo")
    with pytest.raises(AuthoringError, match="not both"):
        model.add_curve("alias", Curve.disc([(1, 2)]), name="alias")
    with pytest.raises(AuthoringError, match="more than one curve"):
        model.add_curve(Curve.disc([(1, 2)]), Curve.disc([(2, 3)]))
    with pytest.raises(AuthoringError, match="Curve instance"):
        model.add_curve(cast("Any", 5))
    with pytest.raises(AuthoringError, match="snake_case"):
        model.add_curve("Bad Name", Curve.disc([(1, 2)]))
    with pytest.raises(AuthoringError, match="no curve named"):
        model.curve("missing")
    model.validate()


def test_context_curve_access_and_named_stream_sampling() -> None:
    def run_once(seed: int) -> list[int]:
        observed: list[int] = []
        model = gx.Model("sampling_curves")
        model.add(gx.Exit("sink"))
        curve = Curve.freq([(1, 3), (2, 1)], name="kind")
        model.add_curve(curve)

        def sample(ctx: ModelContext) -> None:
            attached = ctx.curve("kind")
            assert attached is curve
            observed.extend(cast("int", attached.sample(ctx.stream("draw"))) for _ in range(25))

        model.add(gx.Autonomous("sampler", on_activate=sample))
        model.activate("sampler", at=0.0)
        model.run(seed=seed, until=1.0)
        return observed

    first = run_once(42)
    second = run_once(42)
    other = run_once(43)
    curve = Curve.freq([(1, 3), (2, 1)], name="kind")
    stream = RandomStreams(42).stream("sampler.draw")
    other_stream = RandomStreams(43).stream("sampler.draw")
    expected = [curve.sample(stream) for _ in range(25)]
    expected_other = [curve.sample(other_stream) for _ in range(25)]

    assert first == second == expected
    assert other == expected_other
    assert other != expected


def test_context_curve_missing_raises_authoring_error() -> None:
    model = gx.Model("missing_curve")
    model.add(gx.Exit("sink"))
    model.add(gx.Autonomous("sampler", on_activate=lambda ctx: ctx.curve("missing")))
    model.activate("sampler", at=0.0)

    with pytest.raises(AuthoringError, match="no curve named"):
        model.run(seed=1, until=1.0)
