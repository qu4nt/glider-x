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
| `entries`, `exits` | Number of successful insertions and removals since reset. |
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

Legacy GLIDER list functions map directly to `QueueSummary` fields and the
authoring `ModelContext` helpers:

| Legacy function | `QueueSummary` field | `ModelContext` helper |
|---|---|---|
| `LL(list)` | live list length (state, not a tracker field) | `ctx.list_length(name)` |
| `MAXL(list)` | `max_length` (peak since reset) | `ctx.list_max_length(name)` |
| `MINL(list)` | `length_min` | `ctx.list_min_length(name)` |
| `MEDL(list)` | `length_mean` | `ctx.list_mean_length(name)` |
| `DMEDL(list)` | `length_std_dev` | `ctx.list_length_std_dev(name)` |
| `MSTL(list)` | `wait_mean` (`None` before first completed stay) | `ctx.list_wait_mean(name)` |
| `DMSTL(list)` | `wait_std_dev` | `ctx.list_wait_std_dev(name)` |
| `TFREE(list)` | `empty_time` | `ctx.list_empty_time(name)` |
| `ENTR(list)` | `entries` | `ctx.list_entries(name)` |

`ctx.list_statistics(name)` returns the complete immutable `QueueSummary` at the
current simulation time. Time-weighted length metrics use the population
time-weighted standard deviation; wait metrics use the unbiased sample standard
deviation over completed stays.

### `ResourceStats(node_id, capacity=None, start_time=0.0)`

Consumes `ResourceEvent` records for one Resource node. The `in_use` process is
time-weighted, starting from zero:

| Metric | Definition |
|---|---|
| `in_use.mean`, `.variance`, `.std_dev`, `.min`, `.max`, `.final` | Time-weighted capacity in use. |
| `utilisation.mean` | `in_use_mean / capacity`. |
| `utilisation.max` | `in_use_max / capacity`. |
| `allocated_time` | Integral of capacity in use over elapsed time (`in_use_mean * elapsed`). |
| `admitted`, `departed` | Number of admission and departure events since reset. |
| `active` | Current number of allocations still active (including held capacity); preserved as state across a statistics reset. |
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

## Clearing statistics (legacy `CLRSTAT`)

Each tracker supports `reset(at_time)` and each `FrequencyTable` supports
`reset()`. At the authoring layer:

- `ctx.clear_statistics()` resets every automatic queue/list, resource, and exit
  tracker and every model frequency table at the current simulation time;
- `ctx.clear_statistics(nodes=..., lists=..., tables=...)` resets only the
  selected categories: selected nodes reset their resource/exit trackers and
  associated message-list trackers, selected `lists` reset named `QueueStats`,
  and selected `tables` reset named `FrequencyTable` objects;
- `SimulationSession.clear_statistics(at_time=None, nodes=..., lists=..., tables=...)`
  provides the same operation outside callbacks (default time: current clock).

Reset semantics are explicit and preserve simulation state:

| Tracker/table | Preserved at reset | Restarted |
|---|---|---|
| `QueueStats` | Current list contents, ownership, message entry timestamps, and event sequence; live list length (`LL`) is unchanged. | Time-weighted length window starts at `at_time` with the current length as its initial value; `MAXL` and `MINL` restart from the current length; `entries`, `exits`, completed-wait sample, and `TFREE` reset. A message that entered before reset and exits later is counted as an exit after reset (its earlier entry was cleared) and records its full wait from original entry. |
| `ResourceStats` | Capacity, current `in_use` value, utilisation ratio, and current `active` allocation count (including held allocations). | Admission/departure counters, time-weighted in-use/utilisation integrals and extrema, and `allocated_time` restart at `at_time`. After a reset `active` is a state gauge and need not equal `admitted - departed`. |
| `ExitStats` | No message or model state. | Sojourn sample, count, and observation window restart at `at_time`. |
| `FrequencyTable` | Class edges/configuration and table name. | All class counts reset to zero. |

Clearing statistics never changes messages, list contents, active or held
resource allocations, scheduled events, random stream states, model variables, or
user-created result data: `ResultBuilder` metrics/trajectories, named trajectory
recorders, and table recorders are not touched. Resets must use a time not
earlier than the tracker's last observation (`InvalidTimeError`); summaries at a
reset instant before positive elapsed time still raise `StatisticsError` as
usual. A node's `ctx.clear_statistics()` is equivalent to the legacy global
`CLRSTAT` for GLIDER-X's automatic statistics and tabulations.

## Frequency tables (legacy `TABLES` / `TAB`)

`gliderx.kernel.FrequencyTable` counts finite observations in ordered classes.
The legacy uniform declaration `<start>, <intervals>, <width>` maps to
`FrequencyTable(name, start=..., width=..., intervals=...)`; explicit non-uniform
classes are created with `FrequencyTable.from_edges(name, edges)`.

Class boundaries are deterministic:

- **underflow**: values strictly below the first edge;
- **bounded intervals**: half-open `[low, high)` classes for each adjacent edge
  pair, so a value exactly on an edge belongs to the interval starting there;
- **overflow**: values greater than or equal to the last edge.

For example `FrequencyTable("wait", start=0, width=5, intervals=15)` has 15
intervals `[0, 5), ..., [70, 75)`, underflow `< 0`, and overflow `>= 75`.

- `add(value)` / `bin_index(value)` classify a finite real observation; `add`
  increments the count and returns its class index (`0` underflow, `1..N`
  intervals, `N+1` overflow).
- `counts` is `(underflow, interval_1, ..., interval_N, overflow)`;
  `underflow_count`, `overflow_count`, and `total` expose aggregate counts.
- `summary()` returns an immutable `FrequencyTableSummary` with `edges`, `bins`
  (`FrequencyBin` records with `index`, `kind`, `low`, `high`, `count`, and
  `relative_frequency`), and counts. Relative frequencies are `count / total`, or
  `0.0` for an empty table. `to_dict()` exports the same structure as
  JSON-compatible data (underflow has `low: null`; overflow has `high: null`).
- `reset()` clears counts while keeping classes; `fresh()` returns a new
  zero-count copy used by each simulation session so model definitions are never
  mutated by runs.

In authoring models, attach definitions with `model.add_table(table)` (or
`model.add_table(name, table)`) and use `ctx.tabulate(value, "table_name")`
inside any callback (legacy `TAB`). `ctx.frequency_table(name)` returns the
current run's mutable table for inspection/export. Each run records scalar
metrics `table.<name>.total`, `.underflow`, `.overflow`,
`.interval_<i>.count`, and `.interval_<i>.relative_frequency` using
`FrequencyTable.record_metrics(builder)`. A frequency table attached to a model
is a statistics definition; clearing statistics resets its counts when selected.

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
`FrequencyTable("wait")` records `table.wait.total`, `table.wait.underflow`,
`table.wait.overflow`, `table.wait.interval_0.count`, and
`table.wait.interval_0.relative_frequency` (and similarly for each interval).

Metric and trajectory names are dotted segments of letters, digits, and
underscores; segments may start with an uppercase letter, so list names such as
`EL_clerk` are valid.

Every standard kernel metric is registered in the metric catalogue with a
documented definition, unit, and aggregation level; automatic queue, resource,
exit, frequency-table, Input, Autonomous, and `simulation.end_time` metrics
record that metadata on their `Metric` objects. Models can declare additional
metrics with `model.add_metric(...)`. See
[Metric catalogue and result store](metrics-result-store.md) for the complete
definition table and result-store exports.

## Observer protocol

An observation is one of four immutable dataclasses:

- `ListEvent` — list entry/exit with list name/kind, message id, time, local
  sequence, and lengths before/after;
- `ResourceEvent` — admission or departure snapshot with node id, time, message
  id, amount, capacity, in-use/available values, admission time, and departure
  time; when a release hook holds capacity, the `departed` event is delayed until
  the held capacity is explicitly released;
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

## Recorders, result tables, and snapshots

`TrajectoryRecorder(name, unit=None, description="")` and
`TableRecorder(name, columns, description="")` are mutable run-local data
collectors. `sample(value, at_time)` enforces finite values and non-decreasing
times; `TableRecorder.record(values)` validates rows as exact-column mappings or
ordered sequences of scalar metric values. `fresh()` produces an empty copy with
the same metadata/schema, which is how authoring sessions isolate every run from
model definitions. `to_trajectory()` returns an immutable `Trajectory` or `None`
when empty; `to_result_table()` returns an immutable `ResultTable`.

`ResultTable(name, columns, rows, description="")` stores ordered columns and
scalar cells. It provides `to_records()`, `to_dict()`, `to_csv()` /
`ResultTable.from_csv(...)`, and an aligned `format_text()` block. Frequency
tables convert to the same representation through `FrequencyTable.to_result_table()`,
with columns `kind`, `index`, `low`, `high`, `count`, and `relative_frequency`.

`ResultBuilder` collects named values during or after a run:

- `set_metric(name, value, unit=None, description="")` adds or replaces a scalar
  metric (`float`, `int`, `bool`, `str`, or `None`; floats must be finite);
- `set_metrics(mapping)` sets several metrics;
- `observe(name, value, at_time, unit=None, description="")` appends a point to
  an ad-hoc numeric trajectory; times must be non-decreasing and values finite;
- `set_trajectory(trajectory)` adds a prebuilt `Trajectory` (duplicate names are
  rejected);
- `set_table(table)` adds a `ResultTable` (duplicate names are rejected);
- `snapshot()` returns an immutable, sorted `SimulationResult`.

A snapshot contains immutable `Metric` objects, immutable `Trajectory` objects
(times and values as tuples), immutable `ResultTable` objects, and metadata
pairs. Later builder changes do not affect earlier snapshots.
`SimulationResult.metric_values()` returns a plain `name -> value` mapping,
`value(name)` returns one metric value or raises `KeyError`, `trajectory(name)`
and `table(name)` return matching objects or `None`, `to_dict()` produces a
JSON-compatible structure including `tables`, `to_json()` / `from_json()` and
`from_dict()` round-trip complete results without I/O, and `format_text(...)`
renders deterministic text sections (Metrics, Tables, Trajectories, Metadata).

```python
from gliderx.kernel import ResultBuilder, ResultTable

result = ResultBuilder(metadata={"seed": 7})
result.set_metric("exit.sink.count", 3, unit="messages")
result.observe("queue.EL_clerk.length", 2.0, 1.5)
result.set_table(ResultTable("summary", ("name", "value"), (("exits", 3),)))
snapshot = result.snapshot()
print(snapshot.format_text(title="Clinic"))
```

`gliderx.reporting` owns file I/O for reports and exports: `render_report`,
`write_report_text`, `export_result_json` / `load_result_json`,
`export_table_csv` / `load_table_csv`, `export_trajectory_csv` /
`load_trajectory_csv`, and directory-batch CSV helpers. Kernel result methods
only produce/consume strings and data structures and never call `print` or open
files. See [Recorders, reports, and exports](recorders-reports-exports.md) for
legacy patterns and CSV/JSON details.

## Differences from legacy GLIDER

- Legacy statistics were printed or written directly by the simulation. GLIDER-X
  produces data and lets clients decide how to render or export it.
- Time-weighted variance is explicitly the population variance over time; sample
  variance is used for replicated observations/wait times. Both definitions and
  their names are documented and tested rather than inferred from formatting.
- Exit sojourn is computed from message creation time to Exit processing time,
  independent of console output.
- Statistics reset (`CLRSTAT`) maps to explicit tracker `reset(at_time)` calls
  and `ctx.clear_statistics(...)`; reset preserves current queue/resource state,
  restarts time-weighted windows at the reset time, and leaves custom user result
  metrics untouched. Per-replication aggregation remains for the experiment
  engine milestone.
- Legacy list functions (`LL`, `MAXL`, `MINL`, `MEDL`, `DMEDL`, `MSTL`, `DMSTL`,
  `TFREE`, `ENTR`) map to `QueueSummary` fields and `ModelContext` helpers; the
  standard deviation definitions are documented above.
- Legacy `TABLES`/`TAB` map to `FrequencyTable` and `ctx.tabulate`; bins are
  exported as structured `FrequencyTableSummary`/`FrequencyBin` data and
  JSON-compatible dictionaries rather than formatted histograms.
- Legacy `GRAPH`, `FILE`, `OUTG`, `REPORT`, and `INTI` map to named trajectory/
  table recorders, immutable structured result tables, deterministic text/JSON/
  CSV exports, and validated scenario inputs; interactive formatting and console
  writes inside model logic are intentionally absent.
