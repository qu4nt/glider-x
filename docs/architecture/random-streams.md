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

## Base distributions

| Method | Domain and meaning |
|---|---|
| `uniform(low=0.0, high=1.0)` | Finite `low <= high`; continuous uniform. |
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

These base methods correspond to the legacy `UNIF`, `UNIFI`, `EXPO`, `NORM`,
`TRIA`, and `BER` families. Legacy `GAUSS` (a positive-only normal variant) is
provided at the authoring layer in `gliderx.distributions.positive_normal`,
together with declarative `Distribution` specifications used by Input and
Resource nodes. Erlang, gamma, beta, binomial, Poisson, lognormal, Weibull, and
multivariate generation are scheduled for the later distribution-expansion issue
and are not part of this milestone.

Frequency curves (`gliderx.curves.Curve` with mode `freq`) consume exactly one
uniform primitive from an explicitly supplied stream and map it through the
cumulative weights. Authors choose a named stream with `ctx.stream(purpose)` or
pass a `RandomStreams` collection and key directly, so frequency draws follow
the same reproducibility and antithetic guarantees as other variates. See
[Curves and frequency functions](curves-and-frequencies.md).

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
