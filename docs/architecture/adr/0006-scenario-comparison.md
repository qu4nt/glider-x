# ADR-0006: Experiments and scenario comparison

- Status: Proposed
- Date: 2026-12-25

## Context

Scenario comparison is a required core capability, not a reporting add-on.
Academic users need defensible uncertainty statements, and consulting users
need clear baseline-versus-variant evidence. Comparing raw outputs from separate
uncontrolled runs would be easy to misuse.

## Decision

- A **scenario** is content-addressed and contains the model version, parameter
  overrides, initial conditions, run controls, replications, seed policy, and
  labels.
- A **comparison** defines a baseline, variants, declared factors, selected
  named metrics, and an analysis design. Comparison results are saved entities
  with full provenance.
- Models declare named metrics through a metric catalogue. The engine supplies
  standard metrics for lists, resources, exits, variables, and continuous
  states. Comparisons never infer metrics from arbitrary text output.
- Structural and parameter diffs are shown before results. Unexpected structural
  differences and random-stream topology mismatches produce comparability
  warnings.
- Related scenarios use common random numbers where possible, yielding paired
  replications. Structurally unrelated scenarios use an unpaired design; the
  result records which design was used.
- Inference uses replication-level or batch-level observations. Steady-state
  designs handle warm-up and autocorrelation through deletion or batch means.
  Single deterministic runs report differences without inferential claims.
- Reports include uncertainty intervals, effect sizes, and probability of
  improvement where meaningful. Bootstrap procedures are seeded and recorded.

The statistical methods and defaults are finalised with tests and methodology
documentation in Milestone M3.

## Consequences

- The CLI, Python API, web workspace, and agent tools share one comparison
  engine and produce consistent results.
- Scenario and comparison records are stable inputs to reports, teaching
  material, and publications.
- The engine must prevent common mistakes such as treating correlated time
  points as independent samples.
