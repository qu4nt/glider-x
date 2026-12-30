# Python API guide

The top-level `gliderx` package exposes an object-oriented authoring API.
Models are reusable definitions; every run creates a fresh isolated runtime and
returns an immutable `SimulationResult`.

## Quick start: Simple Teller

```python
from typing import Annotated

import gliderx as gx


class Customer(gx.Message):
    pass


@gx.parameters
class TellerParameters:
    mean_interarrival: Annotated[float, gx.Positive()] = 4.0
    mean_service: Annotated[float, gx.Positive()] = 3.8
    service_sd: Annotated[float, gx.NonNegative()] = 0.8


params = TellerParameters()
model = gx.Model("simple_teller")

arrivals = model.add(
    gx.Input(
        "arrivals",
        message=Customer,
        interarrival=gx.Distribution("exponential", mean=params.mean_interarrival),
    )
)
model.add(
    gx.Resource(
        "teller",
        capacity=1,
        service_time=gx.Distribution(
            "positive_normal", mean=params.mean_service, std_dev=params.service_sd
        ),
    )
)
model.add(gx.Exit("sink"))
model.activate(arrivals, at=0.0)

result = model.run(seed=42, until=1000.0)
print(result.format_text(title="Simple Teller"))
```

Input and Resource provide default activation/service behavior when given
distribution specifications, and `@gx.parameters` generates validation for
scenario parameters. With default successor wiring, `arrivals -> teller -> sink`
requires no explicit `connect` calls. The result includes automatically collected
metrics for the resource's entry and internal lists, resource utilisation, and
exit sojourn statistics.

## Defining models

`Model(name, description="")` owns an ordered list of nodes and optional explicit
connections.

- `model.add(node)` adds `Input`, `Line`, `Gate`, `Decision`, `Resource`, `Exit`,
  `General`, or `Autonomous` and returns it. Node names and model names must be
  lowercase snake_case identifiers. A node instance can belong to only one model.
- `model.add_indexed(prototype, count=..., indexes=..., start=0, name=None)` (or
  `model.add(gx.NodeCollection(...))`) adds a collection of independent indexed
  node instances; see [Indexed node collections](#indexed-node-collections).
- `model.add_curve(curve, name=None)` or `model.add_curve(name, curve)` attaches
  a named empirical or frequency curve (`GFUNCTIONS`) to the model; see
  [Curves and frequency functions](#curves-and-frequency-functions). Inspect
  attached curves with `model.curves`, `model.curve(name)`, `model.get_curve`,
  and `model.curve_specs`.
- `model.add_table(table)` or `model.add_table(name, table)` attaches a
  `FrequencyTable` definition (legacy `TABLES`); every run gets a fresh
  zero-count copy. See [List statistics, tabulation, and reset](#list-statistics-tabulation-and-reset).
- `model.add_input(name, default, constraint=..., description=...)` or
  `model.add_input(gx.ScenarioInput(...))` declares a validated scenario input
  (legacy `INTI`); see [Scenario inputs](#scenario-inputs).
- `model.add_trajectory(name, unit=None, description="")` and
  `model.add_table_recorder(name, columns, description="")` declare named
  trajectory and tabular recorders; `model.add_recorder(recorder)` attaches a
  prebuilt recorder definition. See
  [Recorders, reports, and exports](#recorders-reports-and-exports).
- `model.connect(source, *targets)` sets explicit successors for a source and
  returns the model for chaining. It may be called once per source. An empty
  target list explicitly removes successors. Targets may be node objects or node
  names in the model.
- Nodes without an explicit `connect` entry use the next node in declaration
  order as their default successor (the GLIDER sequence shorthand). The last
  unlisted node has no successors. `model.successors(node)` and
  `model.resolved_connections()` expose resolved names for validation and
  inspection.
- `model.activate(node, at=0.0, priority=0, label=None)` records an initial
  activation applied at the start of every run. It applies to `Input`, `Gate`,
  `General`, and `Autonomous` nodes and may be called multiple times.
- `model.validate()` checks structural validity without executing callbacks.

Configuration errors are raised early with `AuthoringError`: invalid names,
invalid capacities/service times, bad callback arguments, bad static payloads,
unknown connection targets, duplicate connections, or invalid run settings.

## Nodes

Every message-receiving node accepts an optional explicit list name (`entry_list`,
and `internal_list` where the node has one). Passing the same list name to
multiple nodes shares one kernel `MessageList` per run; for example
`gx.Resource(..., entry_list=line.internal_list)` explicitly connects a Line's
internal list to a Resource's entry list. Lists are never inferred from
successors or node types. Authoring node `.entry_list` / `.internal_list`
properties return the declared list names.

### Input

Declarative mode (the default behavior):

```python
gx.Input(
    "arrivals",
    message=Patient,
    payload=Patient(service=2.0),  # template, mapping, callable, or None
    interarrival=gx.Distribution("exponential", mean=4.0),
    # Also accepted: 4.0, ("exponential", {"mean": 4.0}), "exponential",
    # or callback ctx -> float.
    on_arrival=lambda ctx, patient: None,  # optional extension hook
)
```

On each activation the Input resolves the payload, resolves the interarrival,
creates a live typed message at the current time, increments
`<name>.generated`, calls `on_arrival(ctx, message)` if supplied, sends the
message through its resolved successors, and schedules its next activation. The
payload may be a message template, a mapping of field values, a callable
returning either, or `None` when all fields have defaults. Static payloads are
validated at construction. A missing interarrival executes the Input once per
scheduled activation.

Hook mode, `gx.Input("name", on_activate=handler)`, gives full control to
`handler(ctx)` and does not run the default generation/counting behavior.
Declarative options, including `on_arrival`, cannot be combined with
`on_activate`.

### Line

`gx.Line(name, discipline="fifo", priority_key=None, descending=False,
entry_list=None, internal_list=None, on_receive=None)` moves messages from its
entry list `EL_<name>` to its internal list `IL_<name>` during scans. An optional
`on_receive(ctx, message)` hook runs after removal from `EL`; if it routes the
message with `ctx.send(...)`, the message is not inserted into `IL`.

- `discipline="fifo"` preserves FIFO arrival order (default).
- `discipline="lifo"` inserts each newly scanned message at the front of the
  internal list.
- `discipline="priority"` requires `priority_key(message) -> number` and keeps
  the internal list stably sorted (ascending by default; `descending=True`
  reverses). Priority keys must be finite numbers.
- The Line never routes automatically. Share `line.internal_list` explicitly
  with a successor's `entry_list` to let that successor consume the queue.
- Both lists are exposed as `queue.EL_<name>.*` / `queue.IL_<name>.*` metrics
  unless sharing gives the list another explicit name.

### Gate

`gx.Gate(name, is_open=True, entry_list=None, on_route=None, on_activate=None)`
holds messages in `EL_<name>` while closed and routes them FIFO to successors
while open.

```python
gate = gx.Gate(
    "gate",
    is_open=False,
    on_route=lambda ctx, patient: patient.priority >= 2,
    on_activate=lambda ctx: ctx.toggle_gate(),
)
model.activate(gate, at=10.0)
```

- `on_route(ctx, message) -> bool` is an optional predicate; `False` holds the
  current and later messages for that scan.
- Gate state is per run. Inspect and change it from callbacks with
  `ctx.gate_is_open(node=None)`, `ctx.set_gate_open(bool, node=None)`, and
  `ctx.toggle_gate(node=None)`; `node=None` targets the current node.
- `Gate` supports scheduled activations; `on_activate(ctx)` runs first, then the
  gate is marked for scanning.

### Decision

`gx.Decision(name, selection="round_robin", on_route=None, entry_list=None,
input_lists=None)` routes selected messages to successors and has one entry list
per predecessor.

- Default list names are `EL_<name>` for one predecessor and
  `EL_<name>.<predecessor>` for multiple predecessors. Use `entry_list` to share
  a single-predecessor list or `input_lists={predecessor_node_or_name:
  list_name}` to share per-predecessor lists (for example with a Line's internal
  list).
- `selection="round_robin"` (default) takes one message per non-empty
  predecessor list in predecessor order until snapshots drain;
  `selection="fifo"` drains each predecessor list in predecessor order.
- `on_route(ctx, message)` returns an authoring node, a node name, an iterable of
  targets, or `None` for resolved successors. Multiple targets receive copies.
- Invalid return types raise `AuthoringError`; missing predecessors/targets are
  validated by `model.validate()` and the runtime.

### Resource

`gx.Resource(name, capacity=1.0, service_time=0.0, entry_list=None,
internal_list=None, position="last", on_release=None)` validates capacity as a
positive finite number or parametric capacity source (see
[Parametric resource capacities](#parametric-resource-capacities)) and service
time as a non-negative finite number, declarative `Distribution`, or callback.
When given a distribution, the default serve behavior samples it from the
resource's node-keyed RNG stream. In a callback `(ctx, message)` you may either
return the duration or call `ctx.stay(duration)`; doing both or neither is an
`AuthoringError`.

Messages wait in `EL_<name>`, are admitted while capacity remains, occupy
`IL_<name>`, and depart deterministically. Capacity can also be queried/updated
at runtime with `ctx.resource_capacity(node=None)` and
`ctx.set_resource_capacity(value, node=None)`; increasing capacity marks the
resource for rescanning, and decreasing it preserves active allocations while
blocking new admissions.

`on_release(ctx, message)` runs at scheduled departure while the allocation is
still counted in `ctx.resource_in_use()` (legacy `RELEASE`). The hook may adjust
message fields, inspect state (`ctx.resource_in_use()`,
`ctx.resource_available()`, `ctx.held_resource_capacity()`), and route via
`ctx.send(...)`; if it does not route, the message follows default successors
after the hook. Capacity is freed automatically after the hook unless the hook
calls `ctx.hold_resource_release()` (legacy `NOTFREE`). Held capacity remains in
`in_use` and blocks queued admissions until any node calls
`ctx.release_resource(node, amount=1.0)` (legacy `FREE`), which returns the
released amount and shares `ResourceStats` accounting consistently. Held unit
allocations are released FIFO as whole allocations; partial fractions raise
`NodeStateError`. See
[Core node runtime](../architecture/core-nodes.md) for kernel-level details.

### Exit

`gx.Exit(name, on_receive=None, entry_list=None)` receives typed messages in
FIFO order. Without
a hook messages are destroyed. A hook `(ctx, message)` may call
`ctx.send(message)` to forward the current live message, or create and route new
messages; otherwise the current message is dropped after the callback.

### General

`gx.General(name, entry_list=None, internal_list=None, on_scan=None,
on_activate=None)` is a user-programmed node executed during scans and scheduled
activations. It has no implicit lists: pass explicit list names for an entry
list and/or internal list, and sharing happens only when another node uses the
same name.

```python
def scan(ctx: gx.ModelContext) -> None:
    while (message := ctx.take_message("shared_buffer")) is not None:
        ctx.send(message)


general = gx.General(
    "handler",
    entry_list="shared_buffer",
    internal_list="private_pool",
    on_scan=scan,
)
```

- `on_scan(ctx)` runs when the node is marked dirty. Return `None` or `False` to
  finish; return `True` (or call `ctx.restart_scan()`) to request another scan of
  the node in the same reaction phase (bounded by the reaction guard). Other
  return values raise `AuthoringError`. Explicit `ctx.stop_scan()`,
  `ctx.restart_scan()`, and `ctx.once_per_event()` controls are documented below.
- `on_activate(ctx)` runs on scheduled activation, after which the node is
  marked for scanning.
- Message-list helpers on `ModelContext` (`list_length`, `list_messages`,
  `take_message`) provide explicit list access without private kernel imports.

### Autonomous

`gx.Autonomous(name, on_activate=None)` runs only when explicitly activated by
`model.activate(...)` or `ctx.schedule_after(...)` / `ctx.schedule_activation(...)`.
It has no entry list and cannot receive messages. Its default report behavior
records `<name>.reported_at` at the current time and calls `ctx.end_simulation()`;
providing `on_activate(ctx)` replaces that default behavior.

## Routing and message placement

`ctx.send(message, targets=None, *, position="last")` routes a live message:

- `targets=None` uses the source node's resolved successors; a node object or
  node name targets one destination; an iterable targets several destinations.
- With multiple destinations, GLIDER-X creates independent copies with new
  identities and traceable `root_id`/`parent_id`/`copy_index` lineage. The input
  message is not delivered itself.
- `position="last"` appends each delivery to the destination entry list
  (default); `position="first"` prepends it. This replaces legacy
  `SENDTO(LAST/FIRST, ...)` placement and works with multi-target copies.
  `Gate`, `Decision`, and `Resource` also accept `position="first" | "last"` in
  their constructors for automatic outbound routing.
- Invalid/unknown/empty/duplicate/non-accepting destinations raise
  `AuthoringError`/`RoutingError` before delivery; invalid `position` values are
  rejected.
- Line `on_receive`, Gate route hooks, Decision `on_route`, Exit `on_receive`,
  Input/Gate/General/Autonomous hooks, and Resource departures all route through
  the same successor/placement rules.

## Activation and scheduling controls

`model.activate(node, at=..., priority=..., label=...)` registers initial
activations for Input, Gate, General, and Autonomous nodes. Inside callbacks:

```python
handle = ctx.schedule_activation(12.0, gate)  # NT / ACT at absolute time
ctx.inter_activate(5.0)  # IT: schedule current node
ctx.activate_now(other_node)  # immediate synchronous activation
cancelled = ctx.deactivate(gate)  # DEACT: cancel pending activations
handle.cancel()  # explicit EventHandle cancellation
```

- `schedule_after(delay, node=None)` and `schedule_activation(at, node=None)`
  schedule future events (next batch at the same time for delay 0) and return a
  cancellable `EventHandle`.
- `inter_activate(delay)` schedules the current node's next activation; it is
  the explicit `IT` equivalent. Declarative Input `interarrival` uses the same
  scheduling path.
- `activate_now(node=None)` runs the target activation hook synchronously in the
  current event batch; the target must be schedulable.
- `deactivate(node=None)` cancels all pending scheduled activation events for
  the target and returns the number cancelled. Deactivating the current node in
  Input `on_arrival` also suppresses the automatic next schedule. Nodes remain
  attached and can still scan or be scheduled again.
- Gate state transitions remain explicit per run through `ctx.gate_is_open`,
  `ctx.set_gate_open`, and `ctx.toggle_gate`, and can be driven periodically by
  combining an activation callback with `ctx.inter_activate(delay)`.

## Scan controls and once-per-event hooks

Scan-sensitive legacy behaviour maps to explicit typed context operations:

```python
def scan(ctx: gx.ModelContext) -> None:
    if ctx.once_per_event("initialize"):
        ctx.increment_metric("first_pass")
    if ctx.list_length("buffer") == 0:
        ctx.stop_scan()  # STOPSCAN: stop now, keep remaining messages
    if ctx.first_scan:
        ctx.restart_scan()  # BEGINSCAN: rescan node in next reaction step
```

- `ctx.stop_scan()` stops the current node scan after the message or hook in
  progress. Remaining messages stay in their lists. Valid only while scanning;
  misuse during activation raises `NodeStateError`.
- `ctx.restart_scan()` marks the node dirty for the next reaction iteration,
  restarting from the beginning. Runaway restart loops are bounded by the
  reaction guard (`ReactionLimitError`); misuse during activation raises
  `NodeStateError`.
- `ctx.once_per_event(token="default")` returns `True` only on the first call for
  that node/token in the current scheduler event batch, resetting for each new
  batch. It is shared by activation and scan hooks in the same event (explicit
  `DOEVENT` equivalent). Putting code in `on_activate` versus scan hooks
  expresses legacy `DONODE`.
- `ctx.is_scanning`, `ctx.scan_number` (1-based node scan count within the event
  batch), `ctx.first_scan`, and `ctx.reaction_pass` (1-based reaction pass)
  expose typed scan metadata. Line, Gate, Decision, Resource, Exit, and General
  loops honour stop/restart controls.

## Indexed node collections

`gx.NodeCollection(prototype, count=..., indexes=..., start=0, name=None)`
creates concrete independent instances of a prototype node. `model.add(collection)`
or `model.add_indexed(prototype, ...)` adds the whole collection.

```python
gates = model.add_indexed(
    gx.Gate("gates", is_open=False, on_activate=toggle_gate),
    indexes=range(1, 5),  # legacy GLIDER [1..4]; count=4 defaults to 0..3
)
model.activate(gates[2], at=310.0)  # one specific instance
ctx.send(message, gates[ctx.index])  # route to the current/selected instance
```

- **Indexing rules:** `count=N` defaults to `start=0`, giving Pythonic indexes
  `0..N-1`. Pass `indexes=range(first, last + 1)` for legacy inclusive bounds
  such as `[1..4]`; collection membership tests use those exact integers with no
  offset or negative wraparound. Out-of-range indexes raise `IndexError`.
- **Instance identity:** instances are named `<collection>_<index>` (for example
  `gates_1`), belong to the model as ordinary concrete nodes, and expose
  `node.index`, `node.collection`, and `node.is_indexed`. `len(collection)`,
  iteration, `collection.nodes`, `collection.indexes`, `collection[index]`, and
  `collection.name` are available.
- **Behaviour and state:** all instances share the prototype callbacks while
  each kernel node keeps its own lists, Gate state, Resource capacity, RNG
  stream keyed by instance name, and metrics (for example `queue.EL_gates_1.*`,
  `resource.servers_2.*`). In callbacks `ctx.index` is the instance index
  (`None` for singleton nodes), `ctx.collection` is the collection name, and
  `ctx.node` / `ctx.node_name` identify the concrete instance.
- **Scheduling and routing:** use `collection[index]` (or its concrete name
  `"gates_1"`) in `model.activate`, `ctx.schedule_*`, `ctx.activate_now`,
  `ctx.deactivate`, and `ctx.send`. `model.activate(collection, at=...)`
  schedules every instance at the same time. `model.connect(collection, ...)`
  applies connections to every source instance; indexed target collections match
  by equal index, and a single-node target is shared by all instances.
- **Default successors:** a declaration group's default successor is the next
  declaration group: a single next node is the successor for every instance;
  indexed-to-indexed groups map instances with equal indexes. A non-indexed node
  followed by an indexed group, or mismatched index sets, is ambiguous and fails
  validation with `AuthoringError`; define explicit `connect(...)` calls.

## Parametric resource capacities

`Resource.capacity` accepts a fixed positive number or a parametric source for
indexed collections: a `gx.Array` indexed by the instance index, a mapping from
index to capacity, a sequence in collection order, or a callable `index -> value`.
Each instance resolves and stores an independent numeric capacity.

```python
capacities = gx.Array.from_bounds(1, 4, default=1.0)
capacities[1], capacities[2], capacities[3], capacities[4] = 5.0, 3.0, 2.0, 1.0
berths = model.add_indexed(
    gx.Resource("berth", capacity=capacities, service_time=1.0),
    indexes=range(1, 5),
)
```

Parametric capacities must match collection indexes/dimensions: array indexes,
mapping keys, and sequence length are validated; a standalone non-collection
Resource with parametric capacity raises `AuthoringError`. Capacity can be
updated while running with `ctx.set_resource_capacity(new_value, node)` (or
`ctx.resource_capacity(node)` to read it). Updates emit
`ResourceCapacityEvent` observers, mark the resource for rescanning, preserve
active allocations when capacity decreases, and update capacity/utilisation
metrics.

## List statistics, tabulation, and reset

In callbacks, list statistics reflect the current simulation time (legacy list
functions in parentheses):

```python
summary = ctx.list_statistics("EL_queue")  # complete QueueSummary snapshot
length = ctx.list_length("EL_queue")  # LL (live state, not cleared)
ctx.list_entries("EL_queue")  # ENTR (since last reset)
ctx.list_max_length("EL_queue")  # MAXL
ctx.list_min_length("EL_queue")  # MINL
ctx.list_mean_length("EL_queue")  # MEDL
ctx.list_length_std_dev("EL_queue")  # DMEDL
ctx.list_wait_mean("EL_queue")  # MSTL or None before first exit
ctx.list_wait_std_dev("EL_queue")  # DMSTL
ctx.list_empty_time("EL_queue")  # TFREE
```

`summary` fields map to `max_length`, `length_min`, `length_mean`,
`length_std_dev`, `wait_mean`, `wait_std_dev`, `empty_time`, and `entries`; wait
statistics are `None` until a message has left the list. Time-weighted length
standard deviation is population over elapsed time; wait standard deviation is
the unbiased sample standard deviation over completed stays.

Attach frequency tables to a model (legacy `TABLES`) and add values in callbacks
(legacy `TAB`):

```python
table = gx.FrequencyTable("durations", start=0.0, width=5.0, intervals=15)
model.add_table(table)  # or model.add_table("durations", table)


def on_exit(ctx, job):
    ctx.tabulate(ctx.now, "durations")  # returns class index
    current = ctx.frequency_table("durations")
    exported = current.to_dict()  # {"edges", "counts", "bins", ...}
```

- Uniform classes use `start`, `width`, `intervals`; non-uniform classes use
  `FrequencyTable.from_edges(name, edges)`. Values below the first edge go to
  underflow, values on an edge start the interval `[low, high)`, and values at or
  above the last edge go to overflow. Counts are ordered
  `(underflow, interval_0, ..., interval_N-1, overflow)`.
- `summary()`/`to_dict()` export bins (kind, low/high, count, relative frequency)
  and counts; empty tables report relative frequency `0.0`. Each run records
  `table.<name>.total`, `.underflow`, `.overflow`, `.interval_<i>.count`, and
  `.interval_<i>.relative_frequency` metrics. Model definitions are not mutated:
  each run uses a fresh zero-count copy.
- `ctx.tabulate(value, table)` accepts a table name or attached
  `FrequencyTable`; invalid values raise `StatisticsError`, unknown tables raise
  `AuthoringError`.

`ctx.clear_statistics(**selectors)` implements `CLRSTAT`:

```python
ctx.clear_statistics()  # all auto trackers + tables
ctx.clear_statistics(nodes=["clerk"])  # clerk resource/exit + its lists
ctx.clear_statistics(lists=["EL_queue"])  # one queue tracker
ctx.clear_statistics(tables=["durations"])  # one frequency table
```

Reset does not change simulation state: list contents, messages, active/held
allocations, schedules, and RNG streams remain untouched. Queue time-weighted
windows restart with the current length and full waits of pre-reset messages
are recorded on later exit; resource capacity/current in-use/active count are
preserved while counters and integrals restart; exit samples and table counts
clear. Custom metrics set with `ctx.set_metric`/`ctx.observe` are not automatic
statistics and are left untouched. See
[Statistics, results, and observers](../architecture/statistics-results-observers.md#clearing-statistics-legacy-clrstat)
for exact definitions. `SimulationSession.clear_statistics(...)` and
`session.frequency_table(name)` provide the same operations outside callbacks.

## Recorders, reports, and exports

Named recorders replace `GRAPH`, `FILE`, and formatted output calls with pure
data collection; reports and files are produced from the immutable result after
or outside callbacks. No kernel model logic calls `print` or writes files.

```python
model.add_trajectory("queue.length", unit="jobs", description="Queue length")
model.add_table_recorder("completions", ("time", "wait"), description="Exit events")


def on_exit(ctx, job):
    ctx.sample("queue.length", ctx.queue_length(clerk))  # event time
    ctx.sample("queue.length", 0.0, at_time=ctx.now + 0.5)  # explicit timestamp
    ctx.record_row("completions", time=ctx.now, wait=job.wait)
    # Sequence form also works: ctx.record_row("completions", [ctx.now, job.wait])
```

- Every run gets fresh zero-sample/zero-row recorder copies. Non-empty
  trajectory recorders appear in `result.trajectories`; declared table recorders
  and attached `FrequencyTable` bins appear in `result.tables`.
- `ctx.sample(name_or_recorder, value, at_time=None)`: sample event values at
  the current simulation time or pass an explicit non-decreasing timestamp.
  `ctx.trajectory_recorder(name)`, `session.trajectory_recorders`, and
  `ctx.record_row(name_or_recorder, values=None, **columns)` provide recorder
  access/row recording. Rows can be mappings, ordered sequences, or keyword
  arguments matching the declared columns.
- `ResultTable(name, columns, rows, description="")` is immutable; use
  `result.table(name)`, `to_records()`, `to_dict()`, `to_csv()`,
  `format_text()`, or `table.column_index(column)`. `SimulationResult.to_dict()`
  includes `"tables"` alongside metrics, trajectories, and metadata.
- Text reports: `result.format_text(title=..., include_metrics=...,
  include_tables=..., include_trajectories=..., include_metadata=...)` or
  `gx.render_report(...)`; write with `gx.write_report_text(result, path)`.
- Exports and round-trips (file helpers live in `gliderx.reporting`, re-exported
  at top level):
  - `gx.export_result_json(result, path=None)` / `gx.load_result_json(path)` and
    `result.to_json()` / `SimulationResult.from_json(text)` for the complete
    result;
  - `gx.export_table_csv(table, path=None)` / `gx.load_table_csv(path, ...)`;
  - `gx.export_trajectory_csv(trajectory, path=None)` /
    `gx.load_trajectory_csv(path, ...)`;
  - `gx.export_result_tables_csv(result, directory)` and
    `gx.export_result_trajectories_csv(result, directory)`.
- See the [legacy replacement patterns](../architecture/recorders-reports-exports.md#legacy-replacement-patterns)
  for mapping `GRAPH`, `FILE`, `OUTG`, `REPORT`, and `INTI` to recorders,
  reports, exports, and scenario inputs.

## Scenario inputs

`gx.ScenarioInput(name, default, value_type=None, constraint=None,
description="")` replaces legacy `INTI` interactive prompts with validated model
inputs and defaults. Attach definitions with `model.add_input(...)` (either a
`ScenarioInput` or `name, default` plus options):

```python
model.add_input(
    "mean_interarrival",
    4.0,
    constraint=gx.Positive(),
    description="Mean interarrival time",
)
model.add_input("service_label", "standard")
model.add_input(gx.ScenarioInput("capacity", 1, constraint=gx.Positive()))

result = model.run(
    seed=42,
    until=1000.0,
    inputs={"mean_interarrival": 5.0, "service_label": "priority"},
)
```

- Types are `real`, `integer`, `boolean`, and `string` (or Python `float`,
  `int`, `bool`, `str`). Omit `value_type` to infer it from the default. Defaults
  and run overrides are normalized and validated; overrides are checked before
  any callback runs. Unknown input names are rejected.
- `constraint` accepts a `FieldConstraint` such as `gx.Finite()`,
  `gx.Positive()`, `gx.PositiveInt()`, `gx.NonNegative()`, `gx.Probability()`,
  or a custom subclass; constraints apply to defaults and overrides after type
  coercion.
- `model.inputs`, `model.input(name)`, `model.get_input(name)`, and
  `model.resolve_inputs(overrides)` inspect/resolve definitions. Resolved values
  are recorded in result metadata as `input.<name>`.
- Callbacks read resolved values with `ctx.input("name")` or `ctx.inputs`
  (a mapping copy). `ScenarioInput.parse_text(text)` parses CLI/text overrides.
- CLI: pass repeatable `--input NAME=VALUE` flags to `glider-x run` to override
  scenario inputs non-interactively.

## Parameters and validation

`@gx.parameters` turns an annotated class into an immutable, slotted dataclass
whose generated `__post_init__` enforces `typing.Annotated` constraints before
running any existing `__post_init__`:

```python
from typing import Annotated

import gliderx as gx


@gx.parameters
class Scenario:
    mean: Annotated[float, gx.Positive()] = 4.0
    spread: Annotated[float, gx.NonNegative()] = 0.8
```

`gx.Finite()` accepts any finite real number and normalizes it to `float`;
`gx.Positive()` requires a finite number strictly greater than zero;
`gx.PositiveInt()` requires a positive integer (booleans and floats are
rejected); `gx.NonNegative()` requires a finite non-negative number;
`gx.Probability()` requires a finite number in `[0, 1]`.
`gx.TupleOf(length, constraint)` declaratively validates and normalizes
fixed-length tuples item by item, such as
`Annotated[tuple[float, float], gx.TupleOf(2, gx.Positive())]`. Booleans, NaN,
and infinities are rejected with `AuthoringError`; valid ints are normalised to
floats where a real-valued constraint applies. Use
`@gx.parameters(frozen=False, slots=False)` to opt out of either dataclass
default. `gliderx.utils.finite_number` is the shared finite-number validator
used by constraints and available for custom validation.

## Distributions

`gx.Distribution(name, parameters=None, **kwargs)` captures a validated
distribution specification accepted by `Input.interarrival` and
`Resource.service_time` (for scalar-valued distributions). Parameters can be
passed as a mapping or keywords:

```python
gx.Distribution("exponential", mean=4.0)
gx.Distribution("positive_normal", mean=3.8, std_dev=0.8)
gx.Distribution("uniform_int", {"low": 1, "high": 6})
gx.Distribution("gamma", shape=2.5, scale=2.0)
gx.Distribution("weibull", shape=2, scale=1.5)
```

Every distribution is also available as a method on `RandomStream`
(`ctx.rng`, `ctx.stream(...)`): for example `stream.gamma(shape=2.5, scale=2)`,
`stream.binomial(trials=10, probability=0.3)`, and
`stream.multivariate_discrete(outcomes, weights)`. `Distribution.sample(stream)`
and `gliderx.distributions.sample(stream, distribution)` draw one variate from
an explicit stream. All samplers are reproducible for a fixed seed/key and are
fully documented with algorithms and legacy conversions in
[Seeded random streams](../architecture/random-streams.md).

| Name | Parameters (defaults) | Convention, support, and moments |
|---|---|---|
| `uniform` | `low=0.0`, `high=1.0` | Continuous on `[low, high]`. |
| `uniform_int` | `low`, `high` required; integers | Integers uniformly on inclusive `[low, high]`, at most `2**53` values. |
| `exponential` | `mean=1.0` | Positive continuous, `mean >= 0`. |
| `normal` | `mean=0.0`, `std_dev=1.0` | Gaussian with mean and standard deviation; `std_dev >= 0`. |
| `positive_normal` (alias `positive_gaussian`) | `mean=0.0`, `std_dev=1.0` | Legacy `GAUSS`: Gaussian truncated to `(0, inf)`. |
| `triangular` | `low`, `mode`, `high` required | Continuous on `[low, high]`; `low <= mode <= high`. |
| `bernoulli` | `probability` required | Boolean `True` with `probability` in `[0, 1]`. |
| `erlang` | `shape` required, `scale=1.0` | `shape` positive integer phases, each exponential with mean `scale >= 0`. Mean `shape * scale`, variance `shape * scale**2`. |
| `gamma` | `shape` required, `scale=1.0` | `shape > 0`, `scale >= 0`. Mean `shape * scale`, variance `shape * scale**2`. |
| `beta` | `alpha`, `beta` required | `alpha > 0`, `beta > 0`; support `[0, 1]`. Mean `alpha / (alpha + beta)`, variance `alpha * beta / ((alpha + beta)**2 * (alpha + beta + 1))`. |
| `binomial` | `trials`, `probability` required | `trials` non-negative integer, `probability` in `[0, 1]`; returns integer in `0..trials`. Mean `trials * probability`, variance `trials * probability * (1 - probability)`. |
| `poisson` | `mean` required | Non-negative integer count; mean and variance both `mean >= 0`. |
| `lognormal` | `mean`, `std_dev` required | `mean > 0`, `std_dev >= 0`. **Moment parameterization** of the lognormal variable (not log-space `mu`/`sigma`); its mean is `mean` and variance is `std_dev**2`. |
| `weibull` | `shape` required, `scale=1.0` | `shape > 0`, `scale >= 0`; CDF `1 - exp(-(x / scale) ** shape)` for `x >= 0`. Mean `scale * Gamma(1 + 1 / shape)`. |
| `multivariate_discrete` | `outcomes`, `weights` required | Returns a tuple outcome weighted by non-negative `weights`; zero-weight outcomes are never selected. |

Parameter conventions are unambiguous by name: `gamma`, `erlang`, and `weibull`
use shape/scale parameters; `lognormal` uses the mean and standard deviation of
the variable itself. Invalid definitions raise `AuthoringError` at
`Distribution` construction and `DistributionParameterError` from direct stream
calls. Degenerate settings return constants without consuming randomness (for
example `gamma(shape, 0.0) == 0.0`, `lognormal(mean, 0.0) == mean`,
`binomial(n, 0) == 0`, `binomial(n, 1) == n`, and `poisson(0) == 0`).

Multivariate discrete distributions and legacy `RAND` frequency tables use
`outcomes` (equal-dimensional tuples of finite numbers, strings, or booleans)
and `weights`:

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
stream = RandomStreams(seed=42).stream("port.ship")
size_class, weight, length = ship.sample(stream)
```

`flatten_frequency_table(weights, values)` accepts a rectangular nested table
or `gx.Array` and one value sequence per dimension (row-major order); legacy
`RAND`/`VAL_<name>` declarations map to this helper.

## Curves and frequency functions

`gx.Curve` implements the legacy `GFUNCTIONS` empirical functions and frequency
tables. A curve is built from `(argument, value)` pairs in one of five modes:

```python
from gliderx import Curve

rain = Curve.polyg([(0, 23), (31, 24), (59, 23), (81, 37), (111, 42)], name="rain")
assert rain.evaluate(72) == 23 + (37 - 23) * (72 - 59) / (81 - 59)

tax = Curve.stair([(0, 0), (1000, 5), (3000, 18), (5000, 22), (12000, 35)])
assert tax(1000) == 5.0
assert tax(2999) == 5.0

costs = Curve.disc([(1, "small"), (2, "large")])
assert costs(2) == "large"

curve = Curve.spline([(0, 0), (1, 1), (2, 0)])
assert curve(0.5) == 0.6875

kind = Curve.freq([("stopping", 75), ("visit", 122), ("transfer", 15)], name="kind")
```

- Constructors: `Curve(mode, points, name=None)` and `Curve.disc(...)`,
  `Curve.stair(...)`, `Curve.polyg(...)`, `Curve.spline(...)`,
  `Curve.freq(...)`. Mode names are case-insensitive; canonical `CurveMode`
  values are `disc`, `stair`, `polyg`, `spline`, and `freq`.
- **Boundaries and errors:** `stair`, `polyg`, and `spline` are defined on the
  inclusive range `[first_argument, last_argument]`; `disc` is defined only at
  the listed arguments. Evaluating outside the domain raises
  `gx.CurveDomainError` with no silent extrapolation. `stair` is
  right-continuous (`xi <= x < xi+1` maps to the value at `xi`) and `spline`
  uses a natural cubic spline (zero second derivative at both endpoints).
  `freq` is not evaluable and raises `gx.CurveModeError`; see the
  [curve architecture reference](../architecture/curves-and-frequencies.md)
  for the full semantics table.
- **Frequency sampling:** `kind.sample(stream)` draws one argument value with
  probability proportional to its non-negative weight, consuming one uniform
  value from the supplied `RandomStream`. Use a named stream explicitly:

  ```python
  def sample_kind(ctx):
      curve = ctx.curve("kind")
      return curve.sample(ctx.stream("ship_type"))  # key: <node>.ship_type
  ```

  To sample by an explicit key instead, use
  `curve.sample(ctx.streams, "harbor.ship_type")`. Sampling is reproducible for
  a fixed seed and stream key, supports antithetic streams via
  `sample(streams, key, antithetic=True)`, and never selects a zero-weight
  outcome. `evaluate()` on a non-`freq` curve supports `curve(x)` call syntax.
- **Inspection and plotting:** `.points`, `.arguments`, `.values`, `.domain`,
  and for frequency curves `.weights`, `.probabilities`, and
  `.cumulative_probabilities` expose validated data. `.plot_data(samples=200)`
  returns a JSON-friendly mapping with declared points and, for interpolating
  curves, a sampled `x`/`y` grid over the domain.
- **Validation:** interpolation modes require at least two finite numeric points
  with strictly increasing arguments; `disc` and `freq` require unique
  arguments; `freq` weights must be finite, non-negative, and sum to more than
  zero. Invalid definitions raise `AuthoringError`. `gx.CurveError`,
  `gx.CurveDomainError`, and `gx.CurveModeError` are the typed runtime errors.
- **Model attachment and portable specs:** attach named curves with
  `model.add_curve(...)`, retrieve them in callbacks with `ctx.curve(name)`, and
  convert with `curve.to_spec(name, description=...)` /
  `Curve.from_spec(spec)` for `gliderx.spec.CurveSpec` and
  `ModelSpec.curves`. Portable serialization stores curves as scalar points
  (enum members serialize as their integer/string values).

## Arrays

`gx.Array` provides mutable homogeneous integer-indexed variables with explicit
bounds and one or more dimensions. Use it for model variables and parametric
capacity tables without losing index validation.

```python
from gliderx import Array

rates = Array([1.0, 2.0, 3.0])  # shape (3,), indexes 0..2
grid = Array((7, 5), default=0.0, lower=(1, 1))  # ARRAY[1..7, 1..5]
legacy = Array.from_bounds(1, 4, default=0.0)  # ARRAY[1..4]
enum_table = Array.for_enum(Status, default=0.0)  # indexes Status integer values

grid[1, 1] = 2.5
legacy[4] = 8.0
rates[0] = 4
```

- Construct from nested values (`Array([[1, 2], [3, 4]])`), from a shape with a
  default (`Array(shape=(3,), default=0.0)` or `Array((2, 3), default=0)`), or
  from inclusive legacy bounds with `Array.from_bounds(lower, upper,
  default=...)`. `Array.for_enum(enum_type, default=...)` creates an array over
  a contiguous integer enumeration's values.
- `shape`, `lower`, `upper`, `ndim`, `size`, `dtype`, `values`, and `to_nested()`
  expose structure; `fill(value)`, `copy()`, iteration, indexing, and assignment
  are supported. `dtype` may be `int`, `float`, `bool`, `str`, or an `IntEnum`
  subclass; omitted dtype is inferred and must be homogeneous.
- **Conversion rules:** Pythonic default arrays are 0-based (`lower=0`). Legacy
  GLIDER `ARRAY[1..N]` maps to `lower=1` (or `Array.from_bounds(1, N, ...)`),
  and `ARRAY[a..b, c..d]` maps to `lower=(a, c)` with shape `(b-a+1, d-c+1)`.
  GLIDER `A[i]` becomes `a[i]` with explicit `lower=...` or `a[i-1]` for 0-based
  arrays; 2D `A[i, j]` becomes `a[i, j]`. Negative bounds are allowed; indexes
  outside the declared inclusive bounds raise `IndexError`. Ragged nested
  values, dimension mismatches, and non-positive dimensions raise
  `AuthoringError`.
- Integer-backed `IntEnum` members can be used directly as 1D array indexes (for
  example `enum_table[Status.OPEN]`).

## Enumerations

`gx.Enum` is an integer-backed `enum.IntEnum` base (standard-library `IntEnum`
subclasses are also accepted). Use enumeration classes for switch-like values
in typed messages and arrays:

```python
class Status(gx.Enum):
    OPEN = 1
    CLOSED = 2


class Ticket(gx.Message):
    status: Status = Status.OPEN


ticket = Ticket(status=Status.CLOSED)
assert ticket.status is Status.CLOSED
assert ticket.status == Status.CLOSED
```

Enum message fields validate allowed members/defaults, serialize as their
integer `ValueType.INTEGER` value, and convert live views back to enum members
so comparisons and identity checks remain natural. `gx.Enum.names()`,
`values()`, `from_name()`, and `from_value()` are convenience helpers.
`Enum` values can also index arrays and drive `Array.for_enum`.

Enum message fields are also the recommended portable representation for
procedure-typed fields: store the procedure selector enum in the message, then
dispatch explicitly to native Python handler callbacks keyed by that enum in
model code. Callables stay out of serializable message payloads; see
[Example 4: Bank Teller with Two Functions](../examples/bank-teller.md) for a
worked handler-map pattern.

## Typed messages

Declare a message by subclassing `gx.Message` and annotating fields with
`float`, `int`, `bool`, or `str`:

```python
class Patient(gx.Message):
    service: float
    priority: int = 1


class Signal(gx.Message, name="custom_signal"):
    flag: bool = True
```

- The schema name defaults to the class name in snake_case; use the `name=`
  class keyword to override it. Names and field names must be lowercase
  snake_case.
- Annotate without a value for a required field; a class attribute provides a
  default. A default of `None` is not supported; omit the default instead.
- `Message` classes may only subclass `Message` directly. Reserved names such as
  `id`, `payload`, `message_type`, and method names cannot be fields.
- `Patient(service=3)` creates a **template** carrying validated payload values.
  Templates are not attached to a run: metadata properties such as `id` and
  `created_at` raise `AuthoringError` on them.
- In callbacks, live messages are instances of the same class. Field access and
  assignment proxy the kernel payload (`patient.service = 4.0` validates the
  value). `message["field"]` and `message.payload` are also available.
- Live metadata is read-only: `id`, `root_id`, `parent_id`, `copy_index`,
  `created_at`, `entered_at`, `exited_at`. Copies delivered to multiple targets
  have independent payloads and traceable lineage.
- A live message belongs to the run that created it; sending or using it in
  another run raises `AuthoringError`.

## Callback context

Every authoring callback receives `ModelContext`:

| Member | Purpose |
|---|---|
| `now` | Current simulation time. |
| `node`, `node_name` | Executing authoring node and its name. |
| `index`, `collection` | Indexed node instance index/collection name, or `None` for singleton nodes. |
| `rng` | Default `RandomStream` keyed by the current node name. |
| `streams` | The run's `RandomStreams` collection. |
| `stream(purpose="default", antithetic=False)` | Sub-stream keyed `<node>.<purpose>`. |
| `curve(name)` | Return a named curve attached to the model for evaluation or frequency sampling. |
| `inputs` / `input(name)` | Read-only copy of all resolved scenario inputs / one resolved input value. |
| `sample(trajectory, value, at_time=None)` | Append a value to a declared trajectory recorder at now or an explicit timestamp. |
| `trajectory_recorder(name)` | Return the current run's mutable trajectory recorder. |
| `record_row(table, values=None, **columns)` | Append a schema-validated row to a declared table recorder. |
| `table_recorder(name)` | Return the current run's mutable table recorder. |
| `create(MessageClass, **fields)` / `create(template)` | Create a live typed message at the current time. |
| `send(message, targets=None, position="last")` | Route a live message using successors or explicit targets; `position="first"` prepends at each destination; returns delivered live views (copies for multiple targets). |
| `schedule_after(delay, node=None, priority=0, label=None)` | Schedule an activation relative to now; default target is the current node; returns `EventHandle`. |
| `schedule_activation(at, node=None, priority=0, label=None)` | Schedule an activation at absolute simulation time; returns `EventHandle`. |
| `inter_activate(delay)` | Schedule this node's next activation after a delay (legacy `IT`); returns `EventHandle`. |
| `activate_now(node=None)` | Activate a schedulable node immediately and synchronously. |
| `deactivate(node=None)` | Cancel pending scheduled activations for a node (`DEACT`); returns count. |
| `is_scanning`, `scan_number`, `first_scan`, `reaction_pass` | Scan-phase metadata for the current callback. |
| `stop_scan()` / `restart_scan()` | Explicit `STOPSCAN` / `BEGINSCAN` controls valid during scans. |
| `once_per_event(token="default")` | True once per node/token in the current event batch (`DOEVENT` equivalent). |
| `stay(duration)` | Declare the service duration once inside a Resource `service_time` callback. |
| `queue_length(node)` | Current number of messages waiting in a node's entry list (for a Resource, its waiting queue `EL_<name>` excluding messages in service; for a Decision, the total across its per-predecessor lists). |
| `list_length(list_name)` | Current length of any kernel message list by explicit name (`LL`). |
| `list_statistics(list_name)` | Current immutable `QueueSummary` snapshot for a list. |
| `list_entries` / `list_max_length` / `list_min_length` / `list_mean_length` / `list_length_std_dev` | List statistics since reset (`ENTR`, `MAXL`, `MINL`, `MEDL`, `DMEDL`). |
| `list_wait_mean` / `list_wait_std_dev` / `list_empty_time` | Completed wait mean/std dev and empty time (`MSTL`, `DMSTL`, `TFREE`). |
| `tabulate(value, table)` / `frequency_table(name)` | Add to or inspect a model frequency table for the current run (`TAB`). |
| `clear_statistics(nodes=None, lists=None, tables=None)` | Reset all or selected automatic statistics/tables at the current time (`CLRSTAT`). |
| `list_messages(list_name)` | Live typed views of messages in a named list, in list order. |
| `take_message(list_name, index=0)` | Remove and return a live typed message from a named list, or `None` when empty. |
| `gate_is_open(node=None)` / `set_gate_open(bool, node=None)` / `toggle_gate(node=None)` | Inspect or change Gate state during a run; `node=None` targets the current node. |
| `resource_capacity(node=None)` / `set_resource_capacity(value, node=None)` | Read or update a Resource node's capacity at the current time. |
| `resource_in_use` / `resource_available` / `held_resource_capacity` | Inspect total allocated (active + held), available, and retained capacity on a Resource. |
| `hold_resource_release()` / `release_resource(node=None, amount=1.0)` | In a Resource `on_release` hook retain departing capacity (`NOTFREE`), or later free held capacity (`FREE`). |
| `set_metric(name, value, unit=None, description="")` | Add or replace a scalar result metric. |
| `get_metric(name, default=None)` | Read the current value of a result metric. |
| `increment_metric(name, amount=1, initial=0, unit=None, description=None)` | Increment a numeric metric (starting from `initial` if absent), preserving existing unit/description unless replaced. |
| `observe(name, value, at_time=None, unit=None, description="")` | Append a numeric trajectory point (default time: now). |
| `end_simulation()` | Request an orderly stop after the current event batch and scan; pending later events are not executed. |

Scheduling validates that the target is an `Input`, `Gate`, `General`, or
`Autonomous` node; Line, Decision, Resource, and Exit nodes are driven by
arrivals, scans, and departures. Unknown authoring node targets raise
`AuthoringError` before reaching the kernel.

## Running models and sessions

`model.run(seed=0, until=None, cleanup=True, observers=(), inputs=None)`
creates a fresh session, runs it once, and returns an immutable
`SimulationResult`.

- `seed`: root random seed in `[0, 2**64 - 1]`.
- `inputs`: optional mapping of scenario-input overrides validated against the
  model's `ScenarioInput` definitions before execution; resolved values appear
  in result metadata.
- `until`: optional positive, inclusive horizon. If omitted, the run ends when
  no scheduled event remains. Models with self-scheduling inputs should supply a
  horizon.
- `cleanup`: whether the session closes automatically after the snapshot
  (default `True`). `Model.session(...)` returns a single-use
  `SimulationSession`; with `cleanup=False` the caller may inspect state and must
  call `session.close()`. `close()` is idempotent and detaches observers. A
  session cannot be run twice.
- `observers`: additional read-only observers for kernel events; automatic
  statistics trackers still run.

Runs are isolated: the model definition is never mutated, each run has its own
runtime, message identities, random streams, frequency tables, and result
builder, and the same seed produces identical results. A run whose final
simulation time is zero cannot produce time-weighted metrics and raises
`AuthoringError`; set `until > 0` or schedule an event after time zero.
`session.frequency_tables` / `session.frequency_table(name)` expose run
frequency tables before closing; `session.trajectory_recorders` /
`session.table_recorders` expose run recorders, and
`session.clear_statistics(...)` resets selected automatic statistics at an
explicit or current time. Results include structured `tables` from recorders and
frequency tables and `trajectories` from trajectory recorders.

Automatic metrics use stable names:

- `<input>.generated` for messages generated by declarative Input nodes;
- `queue.<list_name>.*` for every unique entry/internal list across Line, Gate,
  Decision, Resource, Exit, and General nodes (Decision multi-input defaults are
  `EL_<decision>.<predecessor>`; shared lists are tracked once);
- `exit.<node>.*` for Exit sojourn statistics;
- `resource.<node>.*` for Resource metrics;
- `<autonomous>.reported_at` for the default Autonomous report behavior;
- `simulation.end_time` for the final horizon.

`SimulationResult` exposes `value(name)`, `metric(name)`, `metric_values()`,
`trajectory(name)`, `to_dict()`, and deterministic `format_text(title=...)`.
Metadata records `model` and `seed`. Invalid custom metric/trajectory names or
values raise `ResultError`.

A callback may request an orderly stop with `ctx.end_simulation()`. The current
batch and scan finish, later events are left unprocessed, and the effective end
time is the simulation time at the stop even if `until` was omitted or set
later. This allows a scheduled Result/finish node to terminate a model itself.
See [Example 1: Simple Teller](../examples/simple-teller.md) for a complete
worked model using declarative distributions, parameter validation, the
`on_arrival` extension hook, `queue_length`, metric counters, and the default
Autonomous report/stop behavior.

## Scenarios, replications, and provenance

`gliderx.experiments` provides content-addressed scenario definitions,
deterministic replication seed policies, serial/process execution, immutable
run manifests, and result references:

```python
from gliderx.experiments import (
    ReplicationDesign,
    Scenario,
    SeedPolicy,
    run_scenario,
)

scenario = Scenario(
    model,
    name="baseline",
    inputs={"mean_interarrival": 4.0},
    horizon=1000.0,
    design=ReplicationDesign(
        replications=5,
        seed_policy=SeedPolicy.derived(base_seed=42, namespace="study"),
    ),
    labels={"stage": "baseline"},
)
run = run_scenario(scenario, parallel=True, max_workers=2)

manifest = run.manifest
print(scenario.content_hash, scenario.model_hash, manifest.run_id)
for outcome in run.replications:
    print(outcome.index, outcome.seed, outcome.status, outcome.error)
    if outcome.result is not None:
        print(outcome.result.value("exit.exit.count"))
        print(outcome.result_reference.result_hash)
```

- `Scenario` resolves and snapshots model inputs, stores a canonical document,
  and hashes it with SHA-256 (`content_hash`/`scenario_hash`). It also records
  `model_hash` from `model_fingerprint(model)`. `scenario.verify()` detects
  content or model modification with `ScenarioModifiedError`; frozen scenario
  attributes reject assignment.
- `SeedPolicy.derived(base_seed=0, namespace="")` derives replication seeds with
  SHA-256; `SeedPolicy.sequential(base_seed=0, step=1)` uses arithmetic
  progression. `ReplicationDesign(replications=..., seed_policy=...)` validates
  the complete seed set and exposes `root_seeds()` / `seed_for(index)`.
- `run_scenario(scenario, parallel=False, max_workers=None, cancel_event=None)`
  or `scenario.run(...)` executes every replication in a fresh session. POSIX
  `parallel=True` uses forked worker processes that inherit native models;
  platforms without fork use spawned workers when the scenario/model are
  pickleable and otherwise fall back to serial execution
  (`ScenarioRun.executor` records `serial`, `process_fork`, `process_spawn`, or
  `serial_fallback`). Serial and parallel runs produce identical manifests and
  results for the same scenario.
- `cancel_event` is any object with `is_set()` (for example
  `threading.Event`). Cancellation is checked before dispatch; completed and
  in-flight results are preserved, while unstarted replications are reported as
  `cancelled`. Exceptions inside a replication are reported as `failed` with
  `error` and do not discard other results.
- `RunManifest` records engine version, hash/RNG algorithms, model/scenario
  names and hashes, inputs, horizon, labels, replication design, root seeds,
  resolved `StreamSeed` entries (including derived `spawn_key` or override
  seed), per-replication statuses/errors, and `ResultReference` entries whose
  `result_hash` is the canonical result content hash. `manifest.to_dict()` /
  `to_json()` and `run.to_dict()` / `to_json()` expose the complete provenance
  documents without file I/O.
- `StreamSeed` metadata is also available for a live run through
  `SimulationSession.resolved_stream_seeds`; `RandomStreams.resolve_stream_seed`
  and `RandomStreams.resolved_streams()` expose resolved seed parameters for
  stream keys directly.

See [Experiments, replications, and provenance](../architecture/experiments-provenance.md)
for the complete scenario, manifest, and result-reference schemas and the
process/cancellation semantics.

## Metric catalogue and result store

Models declare additional scalar metrics with units, definitions, and
aggregation levels; the engine supplies standard kernel metric definitions:

```python
import gliderx as gx

model = gx.Model("metric_demo")
model.add_metric("balance", description="Account balance.", unit="currency")
model.add_trajectory("queue_state", unit="messages", description="Queue samples")


def finish(ctx: gx.ModelContext) -> None:
    ctx.increment_metric("balance", 5, initial=0)
    ctx.set_metric("balance", 5)
    ctx.sample("queue_state", 2.0)


node = model.add(gx.Autonomous("finish", on_activate=finish))
model.activate(node, at=1.0)

# Scenario runs can be converted into a tidy replication-level result store.
from gliderx.experiments import Scenario, run_scenario
from gliderx.result_store import ResultStore

scenario = Scenario(model, name="baseline", horizon=2.0, replications=2)
run = run_scenario(scenario)
store = ResultStore.from_run(run, catalogue=model.metric_catalogue())
aligned = store.align_trajectories(grid=(0.0, 1.0, 2.0))
```

`model.metric_catalogue().verify_result(result)` validates duplicate, missing,
and undeclared metrics. `ResultStore` exposes stable long-form `replications`,
`metrics`, and `trajectories` tables with scenario/model/run/replication/seed
identifiers, plus merged model result tables. `align_trajectories(...)` keeps
missing cells as `None`/`observed=False` without interpolation.
`gliderx.reporting` exports and reloads stores as JSON, typed CSV directories,
or Parquet directories while preserving numeric values and metadata. See
[Metric catalogue and result store](../architecture/metrics-result-store.md)
for all standard metric definitions, alignment rules, and export details.

## Project and scenario schema documents

`gliderx.project` loads and validates versioned project files in JSON or YAML
through the same immutable object model:

```python
from gliderx.project import load_project, validate_project

project = load_project("clinic_project.yaml")
assert validate_project(project).is_valid
```

Project files contain portable model specifications, scenario definitions
(`kind: "scenario_definition"`, referencing a model id), experiment settings,
and result references. `glider-x validate` accepts project files and reports
success or diagnostics with exit codes. Packaged Draft 2020-12 schemas are
available through `gliderx.schemas.schema_document(...)` (`project`, `model`,
`scenario_definition`, `scenario`, `experiment`, and `result_reference`), and
future versions plug in through the migration hook in `gliderx.project`. See
[Project and scenario schemas v0.1](../architecture/project-schema.md) for the
document fields, examples, strict YAML rules, and migration API.

## Command-line interface

```text
glider-x validate TARGET [--format json|yaml]
glider-x run TARGET [--seed N] [--until HORIZON] [--cleanup/--no-cleanup] [--json]
                     [--input NAME=VALUE ...] [--output PATH] [--export-csv DIR]
```

For `validate`, `TARGET` may be:

- a local Python model file: `examples/simple_teller.py`;
- a Python file with an attribute: `examples/simple_teller.py:clinic`;
- an importable module: `my_models.clinic` (uses module attribute `model`);
- an importable module with an attribute: `my_models.clinic:clinic`;
- a JSON/YAML project or standalone document (`.json`, `.yaml`, `.yml`, or any
  path with `--format`).

For `run`, `TARGET` may be a Python file or importable module as above.
Local file loading adds the file's directory to `sys.path` for sibling imports
and registers the loaded module under a unique internal name so message
annotations resolve correctly. `validate` builds and checks a model without
running callbacks, or parses and validates a project document without executing
code; unsafe YAML tags and unknown fields are rejected. `run` executes
non-interactively and prints a text report or, with `--json`, the structured
result. Exit codes are `0` for success, `1` for loading/validation/run errors
(message on stderr), and `2` for command-line usage errors. `--input NAME=VALUE`
overrides a declared scenario input (repeatable); `--output PATH` also writes the
text or JSON output to a file; `--export-csv DIR` writes result tables to
`DIR/tables/*.csv` and trajectories to `DIR/trajectories/*.csv`. Legacy `.gld`
files are refused rather than executed.

## Current scope

The current core supports Input, Line, Gate, Decision, Resource, Exit, General,
and Autonomous nodes, typed messages, callbacks, RNG streams, declarative
distributions, automatic statistics, shared explicit message lists, routing
placement/copies, scheduled/immediate activation and deactivation, explicit scan
controls, indexed node collections, typed arrays, integer-backed enumerations,
parametric/dynamic resource capacities, empirical curves and frequency tables
in callbacks and portable specifications, the extended univariate and
multivariate discrete distributions, custom resource release hooks with held
capacity accounting, extended list statistics, frequency tables with
underflow/overflow classes, statistics reset, named trajectory/table recorders,
structured result tables, text/JSON/CSV reporting and exports, validated
scenario inputs, results, the metric catalogue, tidy replication-level result
stores with aligned trajectories and JSON/typed-CSV/Parquet exports, and the
basic CLI. Continuous nodes, portable JSON/YAML export of Python models,
preemption, ordering, and partial resource use arrive in later milestones.
