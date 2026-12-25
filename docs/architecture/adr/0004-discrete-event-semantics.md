# ADR-0004: Discrete-event, scanning, and resource semantics

- Status: Proposed
- Date: 2026-12-25

## Context

GLIDER events are processed by activating a node and repeatedly scanning the
network while messages move and state changes until no further transitions are
possible. Legacy instructions such as `DOEVENT`, `DONODE`, `BEGINSCAN`, and
`STOPSCAN` expose details of that loop. The legacy implementation also relies
on global field variables, shared entry/internal lists, and matching a
departure by comparing `XT` with the current time.

These details are difficult to reason about and unsafe in a library that may run
models concurrently. At the same time, the 21 example models depend on much of
the documented network behaviour.

## Decision

1. **Scheduler.** The future-event list is ordered by simulation time, explicit
   priority, and a monotonically increasing insertion sequence. The clock never
   changes during a reaction phase. Simultaneous events are processed as a
   deterministic batch. Scheduled events return cancellation handles.
2. **Reaction phase.** After a discrete event, the network runs a reaction/scan
   phase to a fixed point with a deterministic order, cycle detection, and a
   configurable iteration guard. A guard failure is a diagnostic error, not an
   infinite loop.
3. **Explicit state.** Messages carry typed payloads and system metadata.
   Field variables and `O_*` variables are not exposed as ambient globals.
   Handlers receive the message and an execution context.
4. **Resources.** Allocations are first-class objects. Completion, cancellation,
   release, blocking, and preemption act on allocations rather than searching
   for `XT == TIME`. Sending a message to several destinations creates
   independent copies with traceable identities.
5. **Legacy parity.** Examples are expressed using the new API. Scan-sensitive
   legacy behaviours are supported through explicit operations where required
   by the example suite, documented as equivalents rather than as raw global
   instructions. Interactive legacy instructions (`PAUSE`, `INTI`, `MENU`) are
   adapted to scenario inputs and client controls.

The numeric and statistical semantics are refined with acceptance tests from
the example catalogue. Any deliberate difference from documented GLIDER
behaviour is recorded in the example notes or an amendment to this ADR.

## Consequences

- Runs are reproducible and can execute concurrently without shared mutable
  state.
- Some legacy programs would require restructuring rather than a literal
  translation; GLIDER-X does not execute legacy `.gld` files in any case.
- Tracking and debugging message copies, allocations, and cancellation are
  simpler and more reliable.
- The reaction loop must be tested carefully for termination and ordering.
