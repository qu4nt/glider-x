# Python API guide

The top-level `gliderx` package exposes an object-oriented authoring API.
Models are reusable definitions; every run creates a fresh isolated runtime and
returns an immutable `SimulationResult`.

## Quick start: Simple Teller

```python
import gliderx as gx


class Patient(gx.Message):
    service: float
    priority: int = 1


model = gx.Model("simple_teller")

arrivals = model.add(
    gx.Input(
        "arrivals",
        message=Patient,
        payload=lambda ctx: Patient(service=ctx.rng.normal(3.8, 0.8)),
        interarrival=lambda ctx: ctx.rng.exponential(4.0),
    )
)
model.add(
    gx.Resource(
        "teller",
        capacity=1,
        service_time=lambda ctx, patient: patient.service,
    )
)
model.add(gx.Exit("sink"))
model.activate(arrivals, at=0.0)

result = model.run(seed=42, until=1000.0)
print(result.format_text(title="Simple Teller"))
```

With default successor wiring, `arrivals -> teller -> sink` requires no explicit
`connect` calls. The result includes automatically collected metrics for the
resource's entry and internal lists, resource utilisation, and exit sojourn
statistics.

## Defining models

`Model(name, description="")` owns an ordered list of nodes and optional explicit
connections.

- `model.add(node)` adds `Input`, `Resource`, `Exit`, or `Autonomous` and returns
  it. Node names and model names must be lowercase snake_case identifiers. A node
  instance can belong to only one model.
- `model.connect(source, *targets)` sets explicit successors for a source and
  returns the model for chaining. It may be called once per source. An empty
  target list explicitly removes successors. Targets may be node objects or node
  names in the model.
- Nodes without an explicit `connect` entry use the next node in declaration
  order as their default successor. The last unlisted node has no successors.
- `model.activate(node, at=0.0, priority=0, label=None)` records an initial
  activation applied at the start of every run. It applies to `Input` and
  `Autonomous` nodes only and may be called multiple times.
- `model.validate()` checks structural validity without executing callbacks.

Configuration errors are raised early with `AuthoringError`: invalid names,
invalid capacities/service times, bad callback arguments, bad static payloads,
unknown connection targets, duplicate connections, or invalid run settings.

## Nodes

### Input

Declarative mode:

```python
gx.Input(
    "arrivals",
    message=Patient,
    payload=Patient(service=2.0),  # template, mapping, callable, or None
    interarrival=lambda ctx: ctx.rng.exponential(4.0),  # number, callable, or None
)
```

On each activation the Input resolves the payload, resolves the interarrival,
creates a live typed message at the current time, sends it through its resolved
successors, and schedules its next activation. The payload may be a message
template, a mapping of field values, a callable returning either, or `None` when
all fields have defaults. Static payloads are validated at construction. A
missing interarrival executes the Input once per scheduled activation.

Hook mode, `gx.Input("name", on_activate=handler)`, gives full control to
`handler(ctx)`. Declarative options cannot be combined with `on_activate`.

### Resource

`gx.Resource(name, capacity=1.0, service_time=0.0)` validates capacity as a
positive finite number and service time as a non-negative finite number or
callback. In a callback `(ctx, message)` you may either return the duration or
call `ctx.stay(duration)`; doing both or neither is an `AuthoringError`.

Messages wait in `EL_<name>`, are admitted while capacity remains, occupy
`IL_<name>`, and depart deterministically while releasing capacity. See
[Core node runtime](../architecture/core-nodes.md) for kernel-level details.

### Exit

`gx.Exit(name, on_receive=None)` receives typed messages in FIFO order. Without
a hook messages are destroyed. A hook `(ctx, message)` may call
`ctx.send(message)` to forward the current live message, or create and route new
messages; otherwise the current message is dropped after the callback.

### Autonomous

`gx.Autonomous(name, on_activate=None)` runs only when explicitly activated by
`model.activate(...)` or `ctx.schedule_after(...)` / `ctx.schedule_activation(...)`.
It has no entry list and cannot receive messages.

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
| `rng` | Default `RandomStream` keyed by the current node name. |
| `streams` | The run's `RandomStreams` collection. |
| `stream(purpose="default", antithetic=False)` | Sub-stream keyed `<node>.<purpose>`. |
| `create(MessageClass, **fields)` / `create(template)` | Create a live typed message at the current time. |
| `send(message, targets=None)` | Route a live message using successors or explicit node/node-name targets; returns delivered live views (copies for multiple targets). |
| `schedule_after(delay, node=None, priority=0, label=None)` | Schedule an activation relative to now; default target is the current node. |
| `schedule_activation(at, node=None, priority=0, label=None)` | Schedule an activation at absolute simulation time. |
| `stay(duration)` | Declare the service duration once inside a Resource `service_time` callback. |
| `queue_length(node)` | Current number of messages waiting in a node's entry list (for a Resource, its waiting queue `EL_<name>`; excludes messages in service). |
| `set_metric(name, value, unit=None, description="")` | Add or replace a scalar result metric. |
| `get_metric(name, default=None)` | Read the current value of a result metric. |
| `increment_metric(name, amount=1, initial=0, unit=None, description=None)` | Increment a numeric metric (starting from `initial` if absent), preserving existing unit/description unless replaced. |
| `observe(name, value, at_time=None, unit=None, description="")` | Append a numeric trajectory point (default time: now). |
| `end_simulation()` | Request an orderly stop after the current event batch and scan; pending later events are not executed. |

Scheduling validates that the target is an `Input` or `Autonomous` node;
Resource and Exit nodes are driven by arrivals, scans, and departures. Unknown
authoring node targets raise `AuthoringError` before reaching the kernel.

## Running models and sessions

`model.run(seed=0, until=None, cleanup=True, observers=())` creates a fresh
session, runs it once, and returns an immutable `SimulationResult`.

- `seed`: root random seed in `[0, 2**64 - 1]`.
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
runtime, message identities, random streams, and result builder, and the same
seed produces identical results. A run whose final simulation time is zero
cannot produce time-weighted metrics and raises `AuthoringError`; set `until > 0`
or schedule an event after time zero.

Automatic metrics use stable names:

- `queue.EL_<node>.*` and `queue.IL_<node>.*` for Resource lists;
- `queue.EL_<node>.*` and `exit.<node>.*` for Exit lists;
- `resource.<node>.*` for Resource metrics;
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
worked model using `queue_length`, metric counters, `end_simulation`, and
positive-only Gaussian service times.

## Command-line interface

```text
glider-x validate TARGET
glider-x run TARGET [--seed N] [--until HORIZON] [--cleanup/--no-cleanup] [--json]
```

`TARGET` may be:

- a local Python file: `examples/simple_teller.py`;
- a file with an attribute: `examples/simple_teller.py:clinic`;
- an importable module: `my_models.clinic` (uses module attribute `model`);
- an importable module with an attribute: `my_models.clinic:clinic`.

Local file loading adds the file's directory to `sys.path` for sibling imports
and registers the loaded module under a unique internal name so message
annotations resolve correctly. `validate` builds and checks the model without
running callbacks. `run` executes non-interactively and prints a text report or,
with `--json`, the structured result. Exit codes are `0` for success, `1` for
loading/validation/run errors (message on stderr), and `2` for command-line usage
errors.

## Current scope

This milestone supports Input, Resource, Exit, and Autonomous nodes, typed
messages, callbacks, RNG streams, automatic statistics, results, and the basic
CLI. Gate/Line/Decision nodes, continuous nodes, portable JSON/YAML export of
Python models, preemption, ordering, and partial resource use arrive in later
milestones.
