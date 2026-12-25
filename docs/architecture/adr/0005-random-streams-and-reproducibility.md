# ADR-0005: Random streams and reproducibility

- Status: Proposed
- Date: 2026-12-25

## Context

GLIDER examples use several probability distributions, select random streams by
number, and include an antithetic-variation experiment. Reproducible runs,
replications, and fair scenario comparisons require isolated random streams
rather than a process-global generator. The legacy random generator is not
specified in the manuals, so exact historical sequences cannot be expected.

## Decision

- Randomness comes from engine-owned, seeded streams. A run never uses the
  process-global `random` or NumPy global state.
- Each stream is addressed by a stable key derived from a component/use
  identity and a replication. Keying allows common random numbers across related
  scenarios when component identities match.
- A scenario seed policy derives streams deterministically. Explicit stream
  seeds and antithetic streams can be declared for models such as GLIDER
  Example 17.
- The engine records the seed policy, resolved stream seeds, RNG algorithm, and
  engine version in the run manifest.
- Reproducibility is guaranteed for the same model specification, experiment,
  seeds, engine version, and relevant dependency versions. Statistical
  equivalence, not bit-for-bit parity with legacy GLIDER output, is the
  acceptance target for stochastic examples.

The exact generator construction and stream-derivation scheme are finalised in
Milestone M1 and documented here before 0.1.0.

## Consequences

- Adding an unrelated component with its own key does not perturb existing
  streams.
- Replications and comparison runs can be parallelised without losing
  determinism.
- RNG details are part of the public reproducibility contract and require
  regression tests.
