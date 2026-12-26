# Kernel clock, scheduler, and reaction loop

The `gliderx.kernel` package provides the time and event machinery of GLIDER-X:
a monotonic simulation clock, a deterministic future-event scheduler, a bounded
reaction/scan phase, and structured trace hooks. Node and message semantics are
layered on top of these primitives in later M1 issues.

## Ordering contract

Pending events are ordered by the tuple:

```text
(time, priority, sequence)
```

- **time** is a finite, non-negative simulation time. Earlier times execute
  first. Events at the same simulation time are one simultaneous-event batch.
  Time equality is exact floating-point equality; models should compute a
  shared timestamp from one expression when they intend events to be
  simultaneous.
- **priority** is an integer; lower values execute earlier. The default is `0`,
  and negative priorities are allowed.
- **sequence** is a monotonically increasing integer assigned when an event is
  scheduled. It makes equal time and priority deterministic and preserves
  scheduling order.

## Simulation clock

`SimulationClock` starts at `0.0` by default or at a supplied non-negative
finite `start_time`. It only moves forward; moving backwards raises
`InvalidTimeError`. The scheduler advances the clock to the earliest pending
event time immediately before executing that event batch. The clock never
changes during event callbacks or during the reaction phase.

Callers normally read `scheduler.now` or `scheduler.clock.now`. Advancing the
clock manually while events are pending is not supported: if the clock is ahead
of the next pending event, `Scheduler.step()` raises `SchedulerError`.

## Events and cancellation

`Scheduler.schedule(at, action, priority=0, label=None)` returns a read-only
`EventHandle`. `schedule_after(delay, ...)` schedules relative to the current
clock. Event actions are zero-argument callables.

A handle exposes `sequence`, `time`, `priority`, `label`, `status`, `pending`,
`cancelled`, and `executed`. Its status is one of `pending`, `cancelled`, or
`executed`. `handle.cancel()` is idempotent:

- the first successful cancellation returns `True`;
- cancelling again, or cancelling an event whose execution has started,
  returns `False`;
- a handle from another scheduler raises `SchedulerError`.

Cancelling an event in the same batch from an earlier event in that batch is
supported: the cancelled event is skipped when its turn arrives. An executing
event cannot cancel itself, because its status becomes `executed` before its
action is called.

## Batches and zero-delay events

`Scheduler.step()` captures all pending events at the earliest time, advances
the clock once, executes the batch in ordering order, and then runs the
configured reaction phase. It returns `False` when no pending event exists.

Events scheduled during a batch or reaction, including those with zero delay,
are added to the future-event list. They execute in a later batch, possibly at
the same simulation time, rather than being appended to the batch that is
already running. This is the same conceptual behaviour as a GLIDER zero-delay
activation: the clock does not move, but a new event is processed.

`Scheduler.run(until=None)` processes pending batches until no events remain or
until the next pending event time is greater than `until` (inclusive). It
returns the number of batches processed. `until` cannot be in the past.

If an event action raises, the scheduler records the failure in the trace,
restores the remaining unexecuted events of that batch to the future-event
list, does not run the reaction phase, and propagates the original exception.
The failing event is marked executed; later events are still pending and can
be processed by a subsequent `step()`. The clock stays at the batch time.

The scheduler is not re-entrant: calling `step()` or `run()` from an event
callback or reaction step raises `SchedulerError`. `Scheduler.batch_count`
increments by one for each processed timestamp batch and is also used by the
network runtime to scope once-per-event hooks.

## Reaction/scan phase

A reaction phase models the repeated network scanning that follows a discrete
event. It is supplied as a zero-argument `ReactionStepFn` returning a
`ReactionResult`:

```python
@dataclass(frozen=True)
class ReactionResult:
    changed: bool
    state: Hashable | None = None
```

- `changed=False` means the network is quiescent; the phase finishes and
  returns the iteration count.
- `changed=True` means work was performed and another scan is required.
- If `state` is supplied on changing iterations, it must be hashable. A
  previously seen state indicates a cycle and raises `ReactionCycleError`.
  A non-changing result ends the phase without a cycle check.
  Unhashable states raise `ReactionStateError`.
- The phase is bounded by `ReactionGuard(max_iterations=...)`, default 10,000.
  Exceeding the guard raises `ReactionLimitError`. A cycle detected on the
  final allowed iteration is reported as a cycle.

`ReactionLoopError` subclasses expose `at_time`, `iterations`, and
`max_iterations`; `ReactionCycleError` also exposes `repeated_state`.

A reaction phase is optional. When configured on the scheduler, it runs after
every processed batch, including zero-delay batches. It can read the clock,
schedule zero-delay events, or fail. Scheduling another event during the
reaction keeps the clock fixed and creates a subsequent batch.

```python
from gliderx.kernel import ReactionResult, Scheduler

executed: list[str] = []
state = {"rounds": 0}


def react() -> ReactionResult:
    state["rounds"] += 1
    if state["rounds"] == 1:
        return ReactionResult(True, state="first pass")
    return ReactionResult(False)


scheduler = Scheduler(reaction=react)
scheduler.schedule(5.0, lambda: executed.append("event"), label="example")
scheduler.step()
# executed == ["event"]; scheduler.now == 5.0; reaction ran at time 5.0
```

## Trace hooks

`Scheduler(..., trace=callback)` and `ReactionLoop(..., trace=callback)` send
immutable `TraceRecord` objects to a `TraceCallback`. Tracing is disabled by
default and adds no records when no callback is supplied.

Record kinds cover scheduled events, cancellations, clock advances, batch
start/end, event start/finish/failure, and reaction start/step/finish/failure.
Records carry simulation time and, where relevant, event sequence, priority,
label, reaction iteration, changed flag, and message. Handles are not leaked
into trace records.

## Differences from legacy GLIDER

This layer deliberately does not expose global `DOEVENT`, `DONODE`,
`BEGINSCAN`, or `STOPSCAN` flags. The reaction callback is the single place
where a network scan policy is implemented, with an explicit guard and cycle
diagnostics. GLIDER's desktop implementation had no such guard. The scheduler
also uses explicit event handles rather than identifying pending events by
node and time.

Node and message operations that populate the reaction callback arrive in the
next M1 issues; this scheduler is independent of both.
