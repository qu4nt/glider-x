# Seeded random streams and base distributions

The `gliderx.kernel` random layer provides engine-owned, keyed, reproducible
streams and the base distributions required by the first example models. It
uses local NumPy PCG64 generators; no process-global random state is read or
modified.

## Creating streams

```python
from gliderx.kernel import RandomStreams

streams = RandomStreams(
    seed=2026,
    overrides={"clerk.service": 111111},  # optional per-key seed override
)
arrivals = streams.stream("arrivals.interarrival")
service = streams.stream("clerk.service")
service_antithetic = streams.stream("clerk.service", antithetic=True)

mean_wait = arrivals.exponential(4.0)
service_time = service.normal(10.0, 2.0)
```

`RandomStreams(seed, overrides=None)` owns a root seed in
`[0, 2**64 - 1]`. `stream(key, antithetic=False)` returns a cached
`RandomStream` for that key and mode. Repeated calls return the same object, so
consuming the stream advances a single sequence.

## Stream keys

Stream keys are stable dotted lowercase identifiers matching
`^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$`, for example:

- `arrivals.interarrival`
- `clerk.service`
- `triage.priority`
- `experiment.seed`

Invalid keys raise `StreamKeyError`.

A stream's seed is derived from its **key**, not from creation order, a global
counter, or other streams:

1. compute `SHA-256(key UTF-8)`;
2. take the first 128 bits as four big-endian 32-bit words;
3. initialise `numpy.random.SeedSequence(root_seed, spawn_key=words)`;
4. construct a local `numpy.random.Generator(PCG64(seed_sequence))`.

As a result, streams keyed by different components are independent:
consuming one stream does not perturb another, and adding a new key does not
change the draws of existing keys. Keys longer than 128 bits rely on SHA-256
collision resistance; a 128-bit collision between distinct stream keys is
computationally negligible.

## Seed overrides

The optional `overrides` mapping assigns an explicit seed to specific keys:

- an overridden key uses `SeedSequence(override_seed)` directly instead of
  deriving from the root seed and key;
- changing the root seed does not affect the overridden stream;
- two keys with the same override seed produce the same sequence, by design;
- normal and antithetic views of the same overridden key still share the
  override seed and remain paired;
- override seeds must also be integers in `[0, 2**64 - 1]`.

Invalid seeds raise `RandomConfigurationError`. `streams.overrides()` returns a
copy of the configured overrides.

## Uniform primitive

Every distribution consumes the same primitive: a uniform integer `k` drawn
from `{1, 2, ..., 2**53 - 1}` by the local generator. The normal stream uses
`u = k / 2**53`, lying in `(0, 1)` on a 53-bit grid. This avoids zero and one
boundaries for inverse-CDF transforms. The uniform integer distribution maps
the grid with integer arithmetic; its maximum probability deviation is below
`2**-53` for ranges up to `2**53` values.

## Antithetic streams

`stream(key, antithetic=True)` uses the same derived seed sequence as the normal
stream for the same key. Both streams consume generator draws in lockstep, but
the antithetic view replaces each uniform primitive `u` by `1 - u` before
applying the distribution transform.

Therefore, with the same call sequence and parameters:

- uniform continuous pairs sum to `low + high`;
- normal pairs are mirror images around the mean, with correlation `-1`;
- triangular and other inverse-CDF variates are negatively correlated;
- exponential pairs have theoretical correlation `1 - pi^2 / 6 ~= -0.645`,
  not `-1`, because the inverse transform is nonlinear.

Antithetic pairing requires both streams to be drawn the same number of times
and in the same distribution/parameter order. If one side stops early or uses
different parameters, subsequent draws no longer pair. Antithetic mode is a view
of a key, not a separate key: `stream("x")` and `stream("x", antithetic=True)`
pair, while `stream("y", antithetic=True)` is an independent stream.

Single-uniform inverse-CDF methods (`exponential`, `weibull`, `lognormal`, and
frequency curves) preserve pairing across draws. Methods that use rejection or
a variable number of uniform draws (`gamma`, `erlang`, `beta`, `poisson`) use
the same `1 - u` primitive in the antithetic view, but the two views may
accept/reject at different iterations and therefore consume different numbers
of primitives; do not assume continued lockstep pairing after the first such
draw. `binomial` consumes exactly `trials` primitives on both views, but its
antithetic pairing is nonlinear (not simply `trials - k` unless
`probability = 0.5`).

## Core distributions

| Method | Parameters and meaning |
|---|---|
| `uniform(low=0.0, high=1.0)` | Finite `low <= high`; continuous uniform on `[low, high]`. |
| `uniform_int(low, high)` | Integer bounds, `low <= high`, at most `2**53` inclusive values. |
| `exponential(mean=1.0)` | Finite `mean >= 0`; inverse-CDF exponential. |
| `normal(mean=0.0, std_dev=1.0)` | Finite mean, `std_dev >= 0`; Gaussian via standard inverse CDF. |
| `triangular(low, mode, high)` | Finite `low <= mode <= high`; inverse-CDF triangular. |
| `bernoulli(probability)` | Finite `0 <= probability <= 1`; returns `True`/`False`. |

Invalid parameters raise `DistributionParameterError`. Booleans are not
accepted as numeric parameters. Degenerate cases return their constant without
consuming randomness: exponential with mean 0 returns `0.0`, normal with
standard deviation 0 returns the mean, and uniform/triangular with equal
endpoints return that endpoint. `bernoulli(0)` and `bernoulli(1)` return
`False` and `True` directly.

These core methods correspond to the legacy `UNIF`, `UNIFI`, `EXPO`, `NORM`,
`TRIA`, and `BER` families. Legacy `GAUSS` (a positive-only normal variant) is
provided at the authoring layer in `gliderx.distributions.positive_normal`,
together with declarative `Distribution` specifications used by Input and
Resource nodes.

## Extended distributions

Every method below is available on `RandomStream`, as a validated
`gliderx.distributions.Distribution` name, and through
`gliderx.distributions.sample(stream, distribution)`. Parameter conventions are
listed explicitly because legacy manuals and statistical libraries use several
different Gamma, Beta, and Weibull parameterizations.

| Method / `Distribution` name | Parameters | Result and moments |
|---|---|---|
| `erlang(shape, scale=1.0)` | `shape`: positive integer; `scale >= 0` (mean of each exponential phase) | Continuous on `[0, inf)`; sum of `shape` iid exponential(`scale`) phases. Mean `shape * scale`, variance `shape * scale**2`. |
| `gamma(shape, scale=1.0)` | `shape > 0` finite real; `scale >= 0` | Continuous Gamma with shape `shape` and scale `scale`. Mean `shape * scale`, variance `shape * scale**2`. |
| `beta(alpha, beta)` | `alpha > 0`, `beta > 0` finite reals | Continuous on `[0, 1]`. Mean `alpha / (alpha + beta)`, variance `alpha * beta / ((alpha + beta)**2 * (alpha + beta + 1))`. |
| `binomial(trials, probability)` | `trials`: non-negative integer; `probability` in `[0, 1]` | Integer in `0..trials`; mean `trials * probability`, variance `trials * probability * (1 - probability)`. |
| `poisson(mean)` | `mean >= 0` finite real | Non-negative integer; mean and variance both equal `mean`. |
| `lognormal(mean, std_dev)` | `mean > 0`, `std_dev >= 0` finite reals | Positive continuous lognormal parameterized by the **moments of the variable**, not log-space `mu`/`sigma`. Mean is `mean`, variance is `std_dev**2`. |
| `weibull(shape, scale=1.0)` | `shape > 0`, `scale >= 0` finite reals | Continuous on `[0, inf)` with CDF `1 - exp(-(x / scale) ** shape)` for `x >= 0`. Mean `scale * Gamma(1 + 1 / shape)`, variance `scale**2 * (Gamma(1 + 2 / shape) - Gamma(1 + 1 / shape)**2)`. |
| `multivariate_discrete(outcomes, weights)` | `outcomes`: non-empty equal-dimensional tuples of finite real, string, or boolean values; `weights`: same-length non-negative finite frequencies with positive finite total | Returns one outcome tuple. Outcome probabilities are `weight / sum(weights)`; zero-weight outcomes are never selected. |

Parameter validation and edge behaviour:

- `Distribution` constructors normalize parameters and raise `AuthoringError`;
  `RandomStream` methods and `sample(stream, distribution)` raise
  `DistributionParameterError`.
- `erlang` and `gamma` accept `scale=0` and return `0.0` without consuming
  randomness; `weibull` with `scale=0` returns `0.0`; `lognormal` with
  `std_dev=0` returns `mean`; `binomial` with `trials=0`, `probability=0`, or
  `probability=1` returns `0` or `trials`; `poisson` with `mean=0` returns `0`.
- `gamma(shape=1, scale)`, `erlang(shape=1, scale)`, and
  `weibull(shape=1, scale)` all consume the same exponential primitive and equal
  `exponential(scale)`.
- `lognormal(mean, std_dev)` converts moment parameters to log-space parameters
  with `sigma**2 = ln(1 + (std_dev / mean)**2)` and
  `mu = ln(mean) - sigma**2 / 2`, then samples `exp(normal(mu, sigma))`.
- `beta` uses Johnk's algorithm when both parameters are at most 1 and a
  Gamma-ratio algorithm otherwise.
- `binomial` sums `trials` Bernoulli draws using the stream's uniform primitive;
  `poisson` uses Knuth's product algorithm in log space so moderate/large means
  do not underflow at `exp(-mean)`.
- `gamma` uses Marsaglia-Tsang sampling for shape at least 1 and a
  `U**(1 / shape)` boost for shape below 1.
- `weibull` uses inverse-CDF sampling
  `scale * (-ln(1 - u))**(1 / shape)`.
- `multivariate_discrete` consumes exactly one uniform primitive and preserves
  outcome order; duplicate outcomes are rejected.

## Multivariate frequency tables

`gliderx.distributions.flatten_frequency_table(weights, values)` converts a
legacy rectangular n-dimensional frequency table plus one value sequence per
dimension into `(outcomes, flat_weights)` suitable for
`Distribution("multivariate_discrete", outcomes=..., weights=...)`.
`weights` may be a nested sequence or a `gliderx.Array`; rows are emitted in
row-major order. Zero-weight cells are retained, and shape mismatches, ragged
tables, duplicate outcomes, or invalid values/weights raise `AuthoringError`.

```python
from gliderx import Distribution, flatten_frequency_table
from gliderx.kernel import RandomStreams

outcomes, weights = flatten_frequency_table(
    [
        [[1, 3], [4, 3], [3, 1]],
        [[3, 2], [2, 1], [3, 6]],
    ],
    [[0.1, 0.4], [2, 5, 10], [15, 18]],
)
ship = Distribution("multivariate_discrete", outcomes=outcomes, weights=weights)
draw = ship.sample(RandomStreams(2026).stream("port.ship"))
```

This is the GLIDER-X equivalent of legacy `RAND(Mul, stream)` with `VAL_Mul`:
the number of rows of `VAL_Mul` equals the table dimension and each row's active
length matches that axis size (legacy unused zero-padding cells are omitted).
Unlike legacy `RAND`, the result is returned directly as a tuple rather than
written to a global `RANDV_<name>` array.

Frequency curves (`gliderx.curves.Curve` with mode `freq`) also consume exactly
one uniform primitive from an explicitly supplied stream and map it through
cumulative weights. Authors choose a named stream with `ctx.stream(purpose)` or
pass a `RandomStreams` collection and key directly. See
[Curves and frequency functions](curves-and-frequencies.md).

## Stream seed provenance

`RandomStreams.resolve_stream_seed(key, antithetic=False)` returns an immutable
`StreamSeed` describing how a stream's PCG64 seed sequence is resolved without
creating the stream: `key`, `antithetic`, `algorithm`, `root_seed`,
`override_seed`, and `spawn_key`. `RandomStreams.resolved_streams()` returns
`StreamSeed` entries for all stream views created in the collection, sorted by
`(key, antithetic)`, and `SimulationSession.resolved_stream_seeds` exposes the
same metadata for the streams created during a session. Experiment run
manifests record these resolved stream seeds per replication for provenance;
they do not alter seed derivation or consumption.

## Reproducibility guarantees

A stream's variates are reproducible when the following are held fixed:

- implementation and version of GLIDER-X and NumPy's PCG64/SeedSequence;
- root seed, key, override, and antithetic mode;
- order and parameters of distribution calls on that stream.

The algorithm identifier is `"pcg64"` (`RNG_ALGORITHM`). Regression vectors in
the test suite pin actual draw values. There is no shared generator state, so
independent `RandomStreams` instances with the same configuration produce the
same results in the same process, in threads, and in separate worker processes.
Reproducibility across different NumPy versions or a future generator change
requires a compatibility guarantee and is not assumed silently.

No process-global state is used: the Python `random` module and NumPy's global
`np.random` state are neither read nor modified.

## Relationship to legacy GLIDER

Legacy models accessed a global array `RN[i]` of stream seeds and selected a
stream number inside random calls. GLIDER-X replaces that with named keys,
explicit overrides, and a per-key antithetic view. Historical GLIDER random
sequences were not specified in the manuals and are not reproduced; GLIDER-X
defines its own reproducible streams and statistical validation instead.

| Legacy GLIDER | GLIDER-X convention |
|---|---|
| `ERLG(mean, order)` | `erlang(shape=order, scale=mean)`. Following the manual's wording, `scale` is the mean of each exponential phase, so the total mean is `order * mean`; if a model intended `mean` as the total mean, pass `scale=mean / order`. |
| `GAMMA(mean, deviation)` | `gamma(shape, scale)` uses standard shape/scale. Convert legacy moments with `shape = (mean / deviation)**2` and `scale = deviation**2 / mean` (for `deviation > 0`). |
| `BETA(a, b)` | `beta(alpha=a, beta=b)`; both parameters are positive. |
| `BIN(n, p)` | `binomial(trials=n, probability=p)`. The manual lists both arguments as integer expressions; GLIDER-X validates the second as a real probability in `[0, 1]`, an intentional correction. |
| `POISSON(mean)` | `poisson(mean=...)`; returns an integer. |
| `LOGNORM(mean, deviation)` | `lognormal(mean=..., std_dev=...)`; both are moments of the lognormal variable, not log-space parameters. |
| `WEIBULL(a, b)` | `weibull(shape=a, scale=b)`; the manual did not define the parameter meanings, so GLIDER-X names the standard shape and scale explicitly. |
| `RAND(table)` + `VAL_<table>` | `flatten_frequency_table(table, values)` then `multivariate_discrete` or `Distribution("multivariate_discrete", ...)`. |
