# ADR-0005: Random streams and reproducibility

- Status: Accepted
- Date: 2026-12-26

## Context

GLIDER examples use several probability distributions, select random streams by
number, and include an antithetic-variation experiment. Reproducible runs,
replications, and fair scenario comparisons require isolated random streams
rather than a process-global generator. The legacy random generator is not
specified in the manuals, so exact historical sequences cannot be expected.

## Decision

- Randomness comes from engine-owned, seeded streams. A run never uses the
  process-global `random` or NumPy global state.
- Streams are addressed by stable dotted keys derived from component/use
  identity. Seed sequences are derived from the root seed and a SHA-256 digest
  of the key, not from stream creation order, so streams for different keys do
  not perturb each other.
- A normal and an antithetic view of the same key share the same seed sequence
  and consume the same uniform primitives; the antithetic view uses `1 - u`.
- Per-stream seed overrides are configured by key. An overridden key uses
  `SeedSequence(override_seed)` directly instead of the root/key derivation.
- The generator is NumPy PCG64 with a local `Generator`, identified as
  `"pcg64"`. Reproducibility is guaranteed for the same model specification,
  experiment, seeds, engine version, and relevant dependency versions.
- Statistical equivalence, not bit-for-bit parity with legacy GLIDER output, is
  the acceptance target for stochastic examples.

## Implementation

`RandomStreams` and `RandomStream` in `gliderx.kernel` implement this decision.
The full keying, uniform-grid, antithetic, and distribution rules are documented
in [Seeded random streams and base distributions](../random-streams.md).

- Uniform primitive: `u = k / 2**53` with `k` drawn from `{1, ..., 2**53 - 1}`.
- Base variates: continuous/integer uniform, exponential, normal, triangular,
  and Bernoulli.
- Extended variates: Erlang, gamma, beta, binomial, Poisson, lognormal,
  Weibull, and multivariate discrete distributions using the same stream
  primitives and validation rules (issue #20).
- Regression vectors and antithetic-correlation tests pin the behaviour.

## Consequences

- Adding an unrelated stream key does not perturb existing streams.
- Replications and comparison runs can be parallelised without losing
  determinism.
- RNG details are part of the public reproducibility contract and require
  regression tests.
- Changing the generator, seed derivation, or uniform primitive requires an
  explicit compatibility decision and updated regression vectors.
