# Statistics, results, and observers

The kernel reports named metrics and numeric trajectories without writing to
stdout or files from model logic. Statistics are computed by online accumulators
and read-only observers; results are immutable structured snapshots that a
client, CLI report, or future web application can render.

## Statistical definitions

### Sample moments: `RunningMoments`

`RunningMoments` uses Welford's online algorithm. Add observations with
`observe(value)` and call `summary()` to get an immutable `SampleSummary`:

| Field | Definition |
|---|---|
| `count` | Number of observations. |
| `mean` | Arithmetic mean. |
| `variance` | Unbiased sample variance with denominator `n - 1`; defined as `0.0` for one observation. |
| `std_dev` | Square root of the sample variance. |
| `min`, `max` | Smallest and largest observation. |
| `total` | Sum of observations. |

An empty accumulator cannot be summarized and raises `StatisticsError`.
Non-finite, boolean, or non-numeric observations raise `StatisticsError` without
changing state.

### Time-weighted moments: `TimeWeightedStats`

`TimeWeightedStats(initial_value, start_time=0.0)` describes a
piecewise-constant process. The initial value holds from `start_time` until the
first `observe(value, at_time)`; each observation closes the preceding interval
and makes the new value current.

For elapsed time `T = end - start`:

- `mean = (1/T) * integral(x(t) dt)`
- `variance = (1/T) * integral(x(t)^2 dt) - mean^2` (population definition)
- `std_dev = sqrt(variance)`
- `min` / `max` are extrema over all values taken, including instantaneous
  values at zero-duration changes
- `final` is the current value at the summary time

`summary(at_time)` is pure: it includes the open interval from the last
observation to `at_time` without mutating the accumulator. A positive elapsed
time is required; otherwise `StatisticsError` is raised. Observations and
summaries earlier than the last recorded time raise `InvalidTimeError`.

Hand-computed check: initial value `2` at `t=0`, then `5` at `4`, `4` at `5`,
`7` at `8`, summarized at `12`:

```text
area      = 2*4 + 5*1 + 4*3 + 7*4 = 53
mean      = 53/12              ~= 4.4167
area_sq   = 4*4 + 25*1 + 16*3 + 49*4 = 285
variance  = 285/12 - (53/12)^2 ~= 4.2431
```

## Queue, resource, and exit metrics

These trackers are observers. Pass them to `NetworkRuntime(..., observers=[...])`
before starting a simulation, then call `summary(at_time)` or
`record_metrics(builder, at_time)` at the horizon.

### `QueueStats(list_name, start_time=0.0)`

Consumes `ListEvent` records for one list name. For an entry list, wait time is
time waiting in that list; for an internal list it is time residing in that
list.

| Metric | Definition |
|---|---|
| `length.mean`, `.variance`, `.std_dev`, `.min`, `.max` | Time-weighted list length over `[start_time, end_time]`. |
| `final_length` | Number of messages in the list at the summary time. |
| `max_length` | Maximum observed length (peak occupancy). |
| `entries`, `exits` | Number of successful insertions and removals. |
| `empty_time` | Total time the list had length zero. |
| `empty_fraction` | `empty_time / elapsed`. |
| `wait.count` | Number of completed stays (insertions that were later removed). |
| `wait.mean`, `.variance`, `.std_dev`, `.min`, `.max` | Sample statistics of completed wait/residence times; `None` when `wait.count` is zero. |

Trackers must observe the list from an empty initial state. Out-of-order event
times/sequences, conflicting list kinds, duplicate entries, or exits without a
recorded entry raise `StatisticsError`. Events for other lists are ignored.
The authoring session creates one `QueueStats` tracker for every unique entry and
internal list of every node (Line, Gate, Decision, Resource, Exit, and General
with explicit lists), deduplicating explicitly shared `MessageList` objects.

### `ResourceStats(node_id, capacity=None, start_time=0.0)`

Consumes `ResourceEvent` records for one Resource node. The `in_use` process is
time-weighted, starting from zero:

| Metric | Definition |
|---|---|
| `in_use.mean`, `.variance`, `.std_dev`, `.min`, `.max`, `.final` | Time-weighted capacity in use. |
| `utilisation.mean` | `in_use_mean / capacity`. |
| `utilisation.max` | `in_use_max / capacity`. |
| `allocated_time` | Integral of capacity in use over elapsed time (`in_use_mean * elapsed`). |
| `admitted`, `departed` | Number of admission and departure events. |
| `active` | `admitted - departed`, allocations still active at summary time. |
| `capacity` | Current Resource capacity, or `None` when no event and no constructor capacity was supplied. |

Capacity updates are supported through `ResourceCapacityEvent`: the tracker
updates its capacity and records a new time-weighted utilisation ratio
(`in_use / capacity`) at each admission, departure, or capacity-change event.
`utilisation.mean` and `.max` are time-weighted ratios; they are `None` when
capacity has never been known. `in_use` statistics remain independent of
capacity changes.

### `ExitStats(node_id, start_time=0.0)`

Consumes `ExitEvent` records for one Exit node. Sojourn time is processing time
at the Exit node minus message creation time, i.e. the message's time in the
model up to exit processing.

| Metric | Definition |
|---|---|
| `count` | Number of processed exit events. |
| `sojourn.mean`, `.variance`, `.std_dev`, `.min`, `.max` | Sample statistics over sojourn times; `None` when `count` is zero. |

## Stable metric names

`record_metrics(builder, at_time, prefix=None)` records a tracker snapshot into
a `ResultBuilder` using stable dotted names. Default prefixes:

| Tracker | Default prefix | Example names |
|---|---|---|
| `QueueStats("EL_clerk")` | `queue.EL_clerk` | `queue.EL_clerk.length.mean`, `queue.EL_clerk.wait.mean`, `queue.EL_clerk.length.peak` |
| `ResourceStats("clerk")` | `resource.clerk` | `resource.clerk.utilisation.mean`, `resource.clerk.in_use.mean`, `resource.clerk.allocated_time` |
| `ExitStats("sink")` | `exit.sink` | `exit.sink.count`, `exit.sink.sojourn.mean`, `exit.sink.sojourn.max` |

A custom `prefix` replaces the default prefix. `QueueStats` records
`.length.mean`, `.length.variance`, `.length.std_dev`, `.length.min`,
`.length.max`, `.length.final`, `.length.peak`, `.entries`, `.exits`,
`.empty_time`, `.empty_fraction`, `.wait.count`, `.wait.mean`,
`.wait.variance`, `.wait.std_dev`, `.wait.min`, and `.wait.max`.
`ResourceStats` records `.capacity`, `.admitted`, `.departed`, `.active`,
`.in_use.mean`, `.in_use.variance`, `.in_use.std_dev`, `.in_use.min`,
`.in_use.max`, `.in_use.final`, `.utilisation.mean`, `.utilisation.max`, and
`.allocated_time`. `ExitStats` records `.count` and `.sojourn.mean`,
`.sojourn.variance`, `.sojourn.std_dev`, `.sojourn.min`, `.sojourn.max`.

Metric and trajectory names are dotted segments of letters, digits, and
underscores; segments may start with an uppercase letter, so list names such as
`EL_clerk` are valid.

## Observer protocol

An observation is one of three immutable dataclasses:

- `ListEvent` — list entry/exit with list name/kind, message id, time, local
  sequence, and lengths before/after;
- `ResourceEvent` — admission or departure snapshot with node id, time, message
  id, amount, capacity, in-use/available values, admission time, and departure
  time;
- `ResourceCapacityEvent` — capacity change snapshot with node id, time, old/new
  capacity, in-use, and available values;
- `ExitEvent` — processing snapshot with node id, time, message id, message
  type, root id, creation time, and sojourn time.

Observers implement:

```python
class Observer(Protocol):
    def on_event(self, event: Observation) -> None: ...
```

`ObserverHub` dispatches events synchronously in registration order. Duplicate
registration is rejected; unregistering an unknown observer raises
`ValueError`. Observer exceptions propagate to the caller, so observers must be
read-only and should not raise during normal runs. Events contain snapshots of
values only: no mutable messages, nodes, lists, or scheduler internals are
exposed, and frozen events cannot be altered.

`NetworkRuntime(..., observers=[...])` registers an `ObserverHub`, forwards all
list events from entry and internal lists to it, and publishes resource and exit
events at the corresponding operations. `network.add_observer()` and
`network.remove_observer()` manage observers after construction. Observers see
events in kernel operation order with non-decreasing simulation times; for any
single event, observers are called in registration order.

Direct `MessageList.add_listener()` callbacks remain available for low-level use;
the runtime hub listens to those events and forwards them to observers.

## Result containers and snapshots

`ResultBuilder` collects named values during or after a run:

- `set_metric(name, value, unit=None, description="")` adds or replaces a scalar
  metric (`float`, `int`, `bool`, `str`, or `None`; floats must be finite);
- `set_metrics(mapping)` sets several metrics;
- `observe(name, value, at_time, unit=None, description="")` appends a point to
  a numeric trajectory; times must be non-decreasing and values finite;
- `snapshot()` returns an immutable, sorted `SimulationResult`.

A snapshot contains immutable `Metric` objects, immutable `Trajectory` objects
(times and values as tuples), and metadata pairs. Later builder changes do not
affect earlier snapshots. `SimulationResult.metric_values()` returns a plain
`name -> value` mapping, `value(name)` returns one value or raises `KeyError`,
`trajectory(name)` returns a trajectory or `None`, `to_dict()` produces a
JSON-compatible structure, and `format_text(title=...)` renders a deterministic
plain-text report without performing I/O.

```python
from gliderx.kernel import ResultBuilder

result = ResultBuilder(metadata={"seed": 7})
result.set_metric("exit.sink.count", 3, unit="messages")
result.observe("queue.EL_clerk.length", 2.0, 1.5)
snapshot = result.snapshot()
print(snapshot.format_text(title="Clinic"))
```

## Differences from legacy GLIDER

- Legacy statistics were printed or written directly by the simulation. GLIDER-X
  produces data and lets clients decide how to render or export it.
- Time-weighted variance is explicitly the population variance over time; sample
  variance is used for replicated observations/wait times. Both definitions and
  their names are documented and tested rather than inferred from formatting.
- Exit sojourn is computed from message creation time to Exit processing time,
  independent of console output.
- Statistics reset (`CLRSTAT`) and per-replication aggregation are not part of
  this milestone; trackers accumulate from their `start_time`.
