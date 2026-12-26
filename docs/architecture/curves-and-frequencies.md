# Curves and frequency functions

GLIDER `GFUNCTIONS` define functions of one variable from pairs of
`(argument, value)` points, or frequency tables where the second element is a
probability weight. GLIDER-X represents them with the immutable
`gliderx.curves.Curve` class and the portable `CurveSpec` specification object.

## Declaration and modes

Legacy declarations map to Python constructors:

| Legacy GLIDER | GLIDER-X |
|---|---|
| `Temp POLYG (REAL): REAL: 8;` | `Curve.polyg([(x, y), ...], name="temp")` |
| `Price STAIR (REAL): REAL: 9;` | `Curve.stair([(x, y), ...], name="price")` |
| `pH SPLINE (REAL): REAL: 12;` | `Curve.spline([(x, y), ...], name="ph")` |
| `Cost DISC (Size): REAL: 5;` | `Curve.disc([(size, cost), ...], name="cost")` |
| `FType FREQ (ShipType): REAL: 4;` | `Curve.freq([(ship_type, weight), ...], name="f_type")` |

`Curve(mode, points, name=None)` is equivalent to the class methods and accepts
mode names case-insensitively (`"POLYG"` or `"polyg"`). `CurveMode` enumerates
the canonical lowercase values `disc`, `stair`, `polyg`, `spline`, and `freq`.
Curve names are lowercase `snake_case` identifiers when attached to a model.
The legacy maximum-point count is not a truncation rule in GLIDER-X: curves are
validated as declared and never silently drop points.

## Boundary and interpolation semantics

All interpolation modes are **bounded**: evaluating outside the declared domain
raises `CurveDomainError` instead of silently extrapolating.

| Mode | Domain | Value inside domain | Outside domain |
|---|---|---|---|
| `disc` | Exactly the listed arguments | Value of the matching pair. Comparison uses normal scalar equality, so `1` and `1.0` match and an integer enumeration member matches its integer value. | `CurveDomainError`; intermediate values are never interpolated. |
| `stair` | Inclusive `[x₀, xₙ]` | Right-continuous piecewise constant: for `xᵢ <= x < xᵢ₊₁` the value is `yᵢ`; at `xₙ` the value is `yₙ`. | `CurveDomainError`. |
| `polyg` | Inclusive `[x₀, xₙ]` | Linear interpolation between adjacent pairs; exact values at knots. | `CurveDomainError`. |
| `spline` | Inclusive `[x₀, xₙ]` | Natural cubic spline through every pair, with zero second derivative at `x₀` and `xₙ`. Two points reduce to a straight line. | `CurveDomainError`. |
| `freq` | Not an interpolation domain | No `evaluate()` value; use `sample(stream)` to draw an argument value with probability proportional to its weight. | `evaluate()` raises `CurveModeError`. |

Example hand calculation for `polyg` with points `(0, 23), (31, 24),
(59, 23), (81, 37), (111, 42)`:

```text
rain(72) = 23 + (37 - 23) * (72 - 59) / (81 - 59)
         = 23 + 14 * 13 / 22
         = 31.2727...
```

`stair` at argument `1000` returns the value at `(1000, 5)`, not the previous
value `(0, 0)`; arguments strictly below the first or above the last point are
domain errors. `disc` accepts intermediate arguments only if that exact
argument appears in the points.

## Validation rules

Construction and specification validation reject malformed curves with a clear
message or structured diagnostic:

- points must be a non-empty iterable of `(argument, value)` pairs;
- `stair`, `polyg`, and `spline` require at least two numeric points with
  **strictly increasing** arguments; `disc` and `freq` require unique arguments
  but preserve declared order;
- numeric interpolation arguments and values must be finite real numbers;
  booleans, NaN, and infinities are rejected;
- `disc` arguments and values, and `freq` arguments, may be finite real numbers
  or strings; GLIDER-X `Enum` (`IntEnum`) and `StrEnum` members are accepted as
  scalar values and preserved in Python;
- `freq` weights must be finite, non-negative real numbers with a finite total
  weight greater than zero; zero-weight outcomes are allowed and are never
  sampled.

Authoring construction errors raise `AuthoringError`. Runtime misuse uses typed
kernel errors exported from `gliderx.kernel` and `gliderx`:

| Error | Meaning |
|---|---|
| `CurveDomainError` | Argument is outside the curve domain (or missing for `disc`). |
| `CurveModeError` | Operation does not apply to the mode, such as `evaluate()` on `freq` or `sample()` on an interpolation curve. |
| `CurveError` | Base curve error, also raised for invalid sampling-stream arguments. |

## Evaluation and sampling

```python
from gliderx import Curve, CurveDomainError

rain = Curve.polyg(
    [(0, 23), (31, 24), (59, 23), (81, 37), (111, 42)],
    name="rain",
)
rain.evaluate(72)  # 31.272727272727273
rain(72)  # __call__ is an alias for evaluate()

try:
    rain.evaluate(200)
except CurveDomainError as error:
    print(error)
```

Frequency curves sample from an explicitly supplied stream. The stream may be
a `RandomStream` or a `RandomStreams` collection plus a named key:

```python
from gliderx.kernel import RandomStreams

vessel = Curve.freq(
    [("stopping", 75), ("visit", 122), ("transfer", 15)],
    name="vessel_kind",
)

streams = RandomStreams(seed=42)
first = vessel.sample(streams.stream("harbor.vessel_kind"))
second = vessel.sample(streams, "harbor.vessel_kind")
```

Sampling consumes exactly one uniform primitive from the supplied stream and
maps it through the cumulative weights. A fixed seed and stream key therefore
reproduce the same outcome sequence, antithetic streams remain paired, and
inserting or consuming other stream keys does not perturb the sequence. The
`(RandomStreams, key)` form also accepts `antithetic=True`.

## Inspection data for plotting

Curves expose immutable inspection properties:

- `mode`, `name`, `points`, `arguments`, `values`;
- `domain` for `stair`, `polyg`, and `spline` (inclusive numeric bounds), and
  `None` for `disc` and `freq`;
- for `freq` only: `weights` (raw), `probabilities` (normalized), and
  `cumulative_probabilities`.

`curve.plot_data(samples=200)` returns a JSON-friendly mapping for plotting:

- interpolating curves include the original `points`, `domain`, and evenly
  sampled `x`/`y` arrays over the inclusive domain;
- `disc` includes `points`, `x`, and `y` at the declared arguments;
- `freq` includes `points`, `arguments`, raw `weights`, `probabilities`, and
  `cumulative_probabilities`.

## Attaching curves to models and portable serialization

Named curves can be attached to the authoring `Model` and accessed from
callbacks with `ctx.curve(name)`:

```python
kind = model.add_curve(
    Curve.freq([("stopping", 75), ("visit", 122), ("transfer", 15)], name="vessel_kind")
)
# Also accepted: model.add_curve("vessel_kind", curve)
# or model.add_curve(unnamed_curve, name="vessel_kind")


def arrival(ctx):
    return ctx.curve("vessel_kind").sample(ctx.stream("vessel_kind"))
```

`model.curves`, `model.curve(name)`, and `model.get_curve(name)` inspect attached
curves; `model.curve_specs()` returns their `CurveSpec` objects. Duplicate or
conflicting names raise `AuthoringError`.

In the portable `ModelSpec`, curves live in `curves: tuple[CurveSpec, ...]`.
`CurveSpec(name, mode, points, description="")` has the following JSON shape
inside a model document:

```json
{
  "curves": [
    {
      "name": "vessel_kind",
      "mode": "freq",
      "description": "",
      "points": [["stopping", 75], ["visit", 122], ["transfer", 15]]
    }
  ]
}
```

`Curve.to_spec(name=None)` and `Curve.from_spec(spec)` convert between the
runtime curve and the immutable specification. Portable documents store scalar
points only; Python enumeration members are serialized as their underlying
integer or string value. Serialization validates curves and round-trips them
through JSON/YAML-compatible dictionaries. Invalid definitions are reported with
`duplicate_curve`, `invalid_curve_mode`, or `invalid_curve_points` diagnostics at
paths such as `curves.vessel_kind.points[1][1]`.

## Legacy GLIDER conversion

- Pairs separated by `/` and `,` such as `0, 23 / 31, 24 / 59, 23` become
  `[(0, 23), (31, 24), (59, 23)]`.
- Legacy uppercase mode names map to lowercase `CurveMode` values.
- Legacy "not defined" behavior becomes an explicit `CurveDomainError`; there
  is no silent extrapolation.
- Legacy spline implementation details are not reproduced; GLIDER-X defines the
  natural cubic spline boundary condition explicitly so numeric results are
  portable and testable.
- In legacy declarations a `FREQ` function's type annotation can appear as
  `REAL` while the assigned pairs use enumeration arguments. GLIDER-X clarifies
  the result type: `freq.sample(stream)` returns one of the declared argument
  values, weighted by the second element of each pair.
