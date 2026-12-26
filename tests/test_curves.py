"""Tests for empirical curve and frequency definitions (GFUNCTIONS)."""

from __future__ import annotations

import json
import math
from enum import StrEnum
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Curve, CurveDomainError, CurveError, CurveModeError
from gliderx.kernel import RandomStreams
from gliderx.spec import CurveMode, CurveSpec, SpecValidationError, to_dict, validate_model


class Fleet(gx.Enum):
    FREIGHTER = 1
    TANKER = 2


class Direction(StrEnum):
    UP = "up"
    DOWN = "down"


def test_curve_modes_constructors_names_and_properties() -> None:
    ramp = Curve.polyg([(0, 0), (10, 20), (20, 0)], name="ramp")
    assert ramp.name == "ramp"
    assert ramp.mode is CurveMode.POLYG
    assert ramp.mode == "polyg"
    assert ramp.points == ((0.0, 0.0), (10.0, 20.0), (20.0, 0.0))
    assert ramp.arguments == (0.0, 10.0, 20.0)
    assert ramp.values == (0.0, 20.0, 0.0)
    assert ramp.domain == (0.0, 20.0)
    assert ramp.evaluate(5) == 10.0
    assert ramp(15) == 10.0
    assert repr(ramp).startswith("Curve(name='ramp', mode='polyg'")

    assert Curve("POLYG", [(0, 0), (1, 1)]).mode is CurveMode.POLYG
    assert Curve(CurveMode.POLYG, [(0, 0), (1, 1)]).mode is CurveMode.POLYG
    assert Curve.polyg((x, x * x) for x in range(3)).points == (
        (0.0, 0.0),
        (1.0, 1.0),
        (2.0, 4.0),
    )
    assert Curve.stair([(0, 1), (1, 2)]).mode is CurveMode.STAIR
    assert Curve.spline([(0, 1), (1, 2)]).mode is CurveMode.SPLINE
    assert Curve.disc([(1, "a")]).mode is CurveMode.DISC
    assert Curve.freq([("a", 1)]).mode is CurveMode.FREQ

    renamed = ramp.with_name("other")
    assert renamed.name == "other"
    assert renamed.mode is ramp.mode
    assert renamed.points == ramp.points
    assert renamed != ramp
    assert ramp.with_name(None).name is None
    assert Curve(CurveMode.POLYG, ramp.points, name="ramp") == ramp
    assert ramp != object()

    with pytest.raises(AuthoringError, match="mode"):
        Curve("smooth", [(0, 0), (1, 1)])
    with pytest.raises(AuthoringError, match="snake_case"):
        Curve.polyg([(0, 0), (1, 1)], name="Bad Name")
    with pytest.raises(AuthoringError, match="snake_case"):
        Curve.polyg([(0, 0), (1, 1)], name=cast("Any", 5))


def test_disc_mode_exact_lookup_and_domain_errors() -> None:
    costs = Curve.disc(
        [(Fleet.FREIGHTER, 10), (Fleet.TANKER, 25.5), ("other", "unknown")],
        name="costs",
    )
    assert costs.domain is None
    assert costs.points[0][0] is Fleet.FREIGHTER
    assert costs.evaluate(Fleet.FREIGHTER) == 10
    assert costs(1) == 10
    assert costs(2) == 25.5
    assert costs("other") == "unknown"
    assert costs.evaluate(1.0) == 10

    for missing in (0, Fleet.TANKER.value + 1, 1.5, "missing", math.nan, True, None):
        with pytest.raises(CurveDomainError, match="defined arguments"):
            costs.evaluate(cast("Any", missing))

    with pytest.raises(AuthoringError, match="repeats argument"):
        Curve.disc([(1, "a"), (1, "b")])
    with pytest.raises(AuthoringError, match="at least one point"):
        Curve.disc([])
    with pytest.raises(AuthoringError, match="pair"):
        Curve.disc(cast("Any", [(1,)]))
    with pytest.raises(AuthoringError, match="pair"):
        Curve.disc(cast("Any", [1]))
    with pytest.raises(AuthoringError, match="real number or string"):
        Curve.disc([(True, "a")])
    with pytest.raises(AuthoringError, match="must be finite"):
        Curve.disc([(1, math.nan)])
    with pytest.raises(AuthoringError, match="real number or string"):
        Curve.disc([(1, cast("Any", []))])
    with pytest.raises(AuthoringError, match="iterable"):
        Curve.disc(cast("Any", 5))
    with pytest.raises(AuthoringError, match="iterable"):
        Curve.disc(cast("Any", "ab"))


def test_stair_mode_is_right_continuous_and_bounded() -> None:
    tax = Curve.stair(
        [(0, 0), (1000, 5), (3000, 18), (5000, 22), (12000, 35)],
        name="tax",
    )
    expected = [
        (0, 0.0),
        (514, 0.0),
        (999.999, 0.0),
        (1000, 5.0),
        (2999, 5.0),
        (3000, 18.0),
        (5000, 22.0),
        (11500, 22.0),
        (11999.999, 22.0),
        (12000, 35.0),
    ]
    for argument, value in expected:
        assert tax.evaluate(argument) == value

    for outside in (-0.001, 12000.001, math.inf, -math.inf, math.nan, True, "100"):
        with pytest.raises(CurveDomainError, match=r"domain is \[0\.0, 12000\.0\]"):
            tax.evaluate(cast("Any", outside))

    with pytest.raises(AuthoringError, match="at least two points"):
        Curve.stair([(0, 1)])
    with pytest.raises(AuthoringError, match="strictly increasing"):
        Curve.stair([(0, 1), (0, 2)])
    with pytest.raises(AuthoringError, match="strictly increasing"):
        Curve.stair([(0, 1), (2, 3), (1, 4)])
    with pytest.raises(AuthoringError, match="finite real number"):
        Curve.stair([(0, 1), (1, math.inf)])
    with pytest.raises(AuthoringError, match="finite real number"):
        Curve.stair([(0, True), (1, 2)])
    with pytest.raises(AuthoringError, match="finite real number"):
        Curve.stair([("a", 1), (1, 2)])


def test_polyg_mode_linear_interpolation_and_boundaries() -> None:
    rain = Curve.polyg(
        [(0, 23), (31, 24), (59, 23), (81, 37), (111, 42)],
        name="rain",
    )
    assert rain.evaluate(0) == 23.0
    assert rain.evaluate(31) == 24.0
    assert rain.evaluate(72) == pytest.approx(23.0 + (37.0 - 23.0) * (72.0 - 59.0) / 22.0)
    assert rain.evaluate(50) == pytest.approx(24.0 + (23.0 - 24.0) * (50.0 - 31.0) / 28.0)
    assert rain.evaluate(111) == 42.0

    line = Curve.polyg([(2, -3), (4, 5)])
    assert line.evaluate(3) == 1.0
    assert line.evaluate(2) == -3.0
    assert line.evaluate(4) == 5.0

    for outside in (1.999, 4.001, math.nan, math.inf, True, "3"):
        with pytest.raises(CurveDomainError, match=r"domain is \[2\.0, 4\.0\]"):
            line.evaluate(cast("Any", outside))

    with pytest.raises(AuthoringError, match="at least two points"):
        Curve.polyg([(0, 1)])
    with pytest.raises(AuthoringError, match="strictly increasing"):
        Curve.polyg([(0, 1), (1, 2), (1, 3)])
    with pytest.raises(AuthoringError, match="finite real number"):
        Curve.polyg([(0, 1), (1, "x")])
    with pytest.raises(AuthoringError, match="pair"):
        Curve.polyg([(0, 1, 2), (1, 2)])
    with pytest.raises(AuthoringError, match="pair"):
        Curve.polyg(cast("Any", ["ab", "cd"]))


def test_spline_mode_natural_cubic_hand_calculations() -> None:
    arch = Curve.spline([(0, 0), (1, 1), (2, 0)], name="arch")
    # Natural spline m0 = m2 = 0 and m1 = -3 on (0, 0), (1, 1), (2, 0):
    # on [0, 1], S(x) = 1.5*x - 0.5*x^3; symmetry gives the same on [1, 2].
    assert arch.evaluate(0) == 0.0
    assert arch.evaluate(0.25) == pytest.approx(0.3671875)
    assert arch.evaluate(0.5) == pytest.approx(0.6875)
    assert arch.evaluate(1) == 1.0
    assert arch.evaluate(1.5) == pytest.approx(0.6875)
    assert arch.evaluate(2) == 0.0

    squared = Curve.spline([(0, 0), (1, 1), (2, 4), (3, 9)])
    # Interior second derivatives solve 4*m1 + m2 = 12 and m1 + 4*m2 = 12.
    assert squared.evaluate(0.5) == pytest.approx(0.35)
    assert squared.evaluate(2.5) == pytest.approx(6.35)
    assert squared.evaluate(1) == 1.0
    assert squared.evaluate(2) == 4.0

    linear = Curve.spline([(0, 1), (1, 3), (2, 5), (3, 7)])
    for argument in (0.25, 0.5, 1.5, 2.75):
        assert linear.evaluate(argument) == pytest.approx(2.0 * argument + 1.0)

    two_points = Curve.spline([(0, 1), (2, 5)])
    assert two_points.evaluate(1) == 3.0

    with pytest.raises(CurveDomainError, match="domain"):
        arch.evaluate(-0.1)
    with pytest.raises(CurveDomainError, match="domain"):
        arch.evaluate(2.1)
    with pytest.raises(CurveDomainError, match="domain"):
        arch.evaluate(math.nan)
    with pytest.raises(AuthoringError, match="at least two points"):
        Curve.spline([(0, 1)])
    with pytest.raises(AuthoringError, match="strictly increasing"):
        Curve.spline([(0, 0), (1, 1), (1, 2)])


def test_freq_mode_validation_weights_and_inspection() -> None:
    vessel = Curve.freq(
        [("stopping", 75), ("visit", 122), ("transfer", 15)],
        name="vessel",
    )
    assert vessel.domain is None
    assert vessel.weights == (75.0, 122.0, 15.0)
    assert vessel.probabilities == pytest.approx((75.0 / 212.0, 122.0 / 212.0, 15.0 / 212.0))
    assert vessel.cumulative_probabilities == pytest.approx(
        (75.0 / 212.0, (75.0 + 122.0) / 212.0, 1.0)
    )
    assert vessel.cumulative_probabilities[-1] == 1.0
    assert vessel.plot_data() == {
        "name": "vessel",
        "mode": "freq",
        "points": [["stopping", 75.0], ["visit", 122.0], ["transfer", 15.0]],
        "arguments": ["stopping", "visit", "transfer"],
        "weights": [75.0, 122.0, 15.0],
        "probabilities": pytest.approx([75.0 / 212.0, 122.0 / 212.0, 15.0 / 212.0]),
        "cumulative_probabilities": pytest.approx([75.0 / 212.0, (75.0 + 122.0) / 212.0, 1.0]),
    }

    with pytest.raises(CurveModeError, match="cannot be evaluated"):
        vessel.evaluate("stopping")
    with pytest.raises(CurveModeError, match="only freq curves"):
        _ = Curve.polyg([(0, 0), (1, 1)]).weights
    with pytest.raises(CurveModeError, match="only freq curves"):
        _ = Curve.polyg([(0, 0), (1, 1)]).probabilities

    enum_freq = Curve.freq([(Fleet.FREIGHTER, 3), (Fleet.TANKER, 1)])
    assert enum_freq.points[0][0] is Fleet.FREIGHTER

    zero_weight = Curve.freq([("never", 0), ("always", 1)])
    assert zero_weight.probabilities == (0.0, 1.0)
    stream = RandomStreams(7).stream("zero")
    assert {zero_weight.sample(stream) for _ in range(50)} == {"always"}

    with pytest.raises(AuthoringError, match="non-negative"):
        Curve.freq([("a", -1), ("b", 1)])
    with pytest.raises(AuthoringError, match="total weight"):
        Curve.freq([("a", 0), ("b", 0)])
    with pytest.raises(AuthoringError, match="total weight"):
        Curve.freq([("a", 1e308), ("b", 1e308)])
    with pytest.raises(AuthoringError, match="repeats argument"):
        Curve.freq([("a", 1), ("a", 2)])
    with pytest.raises(AuthoringError, match="weight must be a finite real number"):
        Curve.freq([("a", True), ("b", 1)])
    with pytest.raises(AuthoringError, match="weight must be a finite real number"):
        Curve.freq([("a", "heavy")])
    with pytest.raises(AuthoringError, match="at least one point"):
        Curve.freq([])


def test_freq_sampling_is_reproducible_and_uses_supplied_stream() -> None:
    curve = Curve.freq([(1, 2), (2, 3), (3, 5)], name="bucket")
    weights = (2.0, 3.0, 5.0)
    total = 10.0

    probe_streams = RandomStreams(12345)
    unit = probe_streams.stream("bucket.draw").uniform()
    target = unit * total
    expected_first = 1
    running = 0.0
    for value, weight in zip((1, 2, 3), weights, strict=True):
        running += weight
        if running > target:
            expected_first = value
            break

    first = curve.sample(RandomStreams(12345).stream("bucket.draw"))
    second = curve.sample(RandomStreams(12345), "bucket.draw")
    assert first == expected_first
    assert second == expected_first

    left = RandomStreams(999).stream("bucket.draw")
    right = RandomStreams(999).stream("bucket.draw")
    assert [curve.sample(left) for _ in range(40)] == [curve.sample(right) for _ in range(40)]
    assert [curve.sample(left) for _ in range(40)] != [
        curve.sample(RandomStreams(1000).stream("bucket.draw")) for _ in range(40)
    ]

    antithetic = curve.sample(RandomStreams(12345), "bucket.draw", antithetic=True)
    anti_unit = RandomStreams(12345).stream("bucket.draw", antithetic=True).uniform()
    expected_anti = 1
    running = 0.0
    anti_target = anti_unit * total
    for value, weight in zip((1, 2, 3), weights, strict=True):
        running += weight
        if running > anti_target:
            expected_anti = value
            break
    assert antithetic == expected_anti

    with pytest.raises(CurveModeError, match="only freq curves"):
        Curve.polyg([(0, 0), (1, 1)]).sample(RandomStreams(1).stream("x"))
    with pytest.raises(CurveError, match="requires a stream key"):
        curve.sample(RandomStreams(1))
    with pytest.raises(CurveError, match="does not accept a stream key"):
        curve.sample(RandomStreams(1).stream("x"), "y")
    with pytest.raises(CurveError, match="antithetic=True"):
        curve.sample(RandomStreams(1).stream("x"), antithetic=True)
    with pytest.raises(CurveError, match="requires a RandomStream"):
        curve.sample(cast("Any", object()))


def test_freq_sampling_empirical_frequencies_match_weights() -> None:
    curve = Curve.freq([("car", 342), ("van", 87), ("truck", 21)], name="kind")
    stream = RandomStreams(2026).stream("empirical.kind")
    counts = {"car": 0, "van": 0, "truck": 0}
    draws = 20_000
    for _ in range(draws):
        counts[cast("str", curve.sample(stream))] += 1
    total = 342 + 87 + 21
    assert counts["car"] / draws == pytest.approx(342 / total, abs=0.015)
    assert counts["van"] / draws == pytest.approx(87 / total, abs=0.015)
    assert counts["truck"] / draws == pytest.approx(21 / total, abs=0.015)


def test_plot_data_for_interpolating_and_discrete_curves() -> None:
    stair = Curve.stair([(0, 0), (1, 1), (2, 0)], name="steps")
    data = stair.plot_data(samples=5)
    assert data["mode"] == "stair"
    assert data["domain"] == [0.0, 2.0]
    assert data["x"] == [0.0, 0.5, 1.0, 1.5, 2.0]
    assert data["y"] == [0.0, 0.0, 1.0, 1.0, 0.0]
    assert data["points"] == [[0.0, 0.0], [1.0, 1.0], [2.0, 0.0]]
    json.dumps(data, allow_nan=False)

    spline = Curve.spline([(0, 0), (1, 1), (2, 0)])
    spline_data = spline.plot_data(samples=3)
    assert spline_data["x"] == [0.0, 1.0, 2.0]
    assert spline_data["y"] == [0.0, 1.0, 0.0]

    disc = Curve.disc([(Fleet.FREIGHTER, 1.5), (Fleet.TANKER, 2.5)], name="fees")
    disc_data = disc.plot_data()
    assert disc_data == {
        "name": "fees",
        "mode": "disc",
        "points": [[1, 1.5], [2, 2.5]],
        "x": [1, 2],
        "y": [1.5, 2.5],
    }

    directions = Curve.disc([(Direction.UP, "north"), (Direction.DOWN, "south")])
    assert directions.points[0][0] is Direction.UP
    assert directions.evaluate("up") == "north"
    assert directions.plot_data()["points"] == [["up", "north"], ["down", "south"]]
    assert Curve.disc([(1, "one")]).plot_data()["points"] == [[1, "one"]]

    for invalid in (1, 0, -2, True, "5"):
        with pytest.raises(AuthoringError, match="integer >= 2"):
            stair.plot_data(cast("Any", invalid))


def test_curve_to_from_spec_and_public_exports() -> None:
    curve = Curve.polyg([(0, 0), (1, 2)], name="ramp")
    spec = curve.to_spec(description="a ramp")
    assert spec == CurveSpec(
        name="ramp",
        mode=CurveMode.POLYG,
        points=((0.0, 0.0), (1.0, 2.0)),
        description="a ramp",
    )
    assert Curve.from_spec(spec) == curve
    assert Curve.from_spec(spec).to_spec(description="a ramp") == spec

    unnamed = Curve.freq([(Fleet.FREIGHTER, 2), (Fleet.TANKER, 1)])
    assert unnamed.to_spec("fleet") == CurveSpec(
        name="fleet",
        mode=CurveMode.FREQ,
        points=((1, 2.0), (2, 1.0)),
    )
    with pytest.raises(AuthoringError, match="requires a name"):
        unnamed.to_spec()
    with pytest.raises(AuthoringError, match="snake_case"):
        unnamed.to_spec("Bad Name")
    with pytest.raises(AuthoringError, match="requires a CurveSpec"):
        Curve.from_spec(cast("Any", object()))

    model = gx.Model("curve_spec_model")
    model.add(gx.Exit("sink"))
    assert gx.Curve is Curve
    assert gx.CurveMode is CurveMode
    assert gx.CurveError is CurveError
    assert gx.CurveDomainError is CurveDomainError
    assert gx.CurveModeError is CurveModeError
    assert cast("Any", model) is not None


def test_curve_spec_validation_reports_curve_errors() -> None:
    with pytest.raises(SpecValidationError) as excinfo:
        to_dict(_model_with_curves(CurveSpec("bad", CurveMode.POLYG, ((0, 0), (1, math.inf)))))
    assert any("invalid_curve_points" in str(item) for item in excinfo.value.diagnostics)

    result = validate_model(
        _model_with_curves(
            CurveSpec("dup", CurveMode.DISC, ((1, "a"),)),
            CurveSpec("dup", CurveMode.DISC, ((2, "b"),)),
        )
    )
    assert any(code.value == "duplicate_curve" for code in (e.code for e in result.errors))


def _model_with_curves(*curves: CurveSpec) -> Any:
    from dataclasses import replace

    from tests.spec.helpers import make_model

    return replace(make_model(), curves=curves)
