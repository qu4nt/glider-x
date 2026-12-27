# Core node runtime

The core node runtimes are `InputNode`, `LineNode`, `GateNode`, `DecisionNode`,
`ResourceNode`, `ExitNode`, `GeneralNode`, and `AutonomousNode`. They operate
inside a `NetworkRuntime`, which binds nodes, resolves successors and
predecessors, exchanges typed messages, and runs scans in the scheduler's
reaction phase.

## Network, successors, and context

`NetworkRuntime` receives nodes in declaration order, message schemas, optional
explicit connections, and optional clock/guard/trace configuration. It creates
one `MessageFactory` and one `Scheduler` for the run. Nodes can be attached to
only one runtime.

**Explicit and default successors**

- A node listed in `connections` uses its explicit target list, in that order.
- An explicit empty target list means the node has no successors.
- A node not listed in `connections` gets the next node in declaration order as
  its default sequence successor. The last unlisted node has no successors.
- A string target is accepted as a single destination.
- Unknown sources/targets, duplicate targets, duplicate node ids, empty networks,
  reused nodes, invalid node ids, and Input nodes referencing unregistered
  message types fail at network construction with `NodeConfigurationError`.

`NodeContext` is passed to every hook and exposes:

| Member | Purpose |
|---|---|
| `now`, `clock`, `network`, `node` | Current time, clock, runtime, and executing node. |
| `create(message_type, payload=None)` | Create a message at the current time. |
| `send(message, targets=None, position="last")` | Route using successors (`None`) or explicit targets; `position` is `"last"` or `"first"` for each destination entry list. |
| `schedule_activation(at, node_id=None, ...)` | Schedule direct activation at an absolute time (`NT`/`ACT`). |
| `schedule_after(delay, node_id=None, ...)` | Schedule direct activation after a delay (`IT`/`ACT`). |
| `inter_activate(delay)` | Schedule this node's next activation after `delay` (legacy `IT`). |
| `activate_now(node_id=None)` | Activate a schedulable node synchronously in the current event batch. |
| `deactivate(node_id=None)` | Cancel pending scheduled activations for a node (`DEACT`); returns the number cancelled. |
| `is_scanning`, `scan_number`, `first_scan`, `reaction_pass` | Scan-phase metadata for the current node/hook. |
| `stop_scan()` / `restart_scan()` | Explicit typed `STOPSCAN` / `BEGINSCAN` scan controls (valid during scans only). |
| `once_per_event(token="default")` | Explicit typed `DOEVENT` equivalent: true once per node/token in the current event batch. |
| `resource_capacity(node_id=None)` / `set_resource_capacity(capacity, node_id=None)` | Read or update a Resource node's capacity at the current time. |
| `resource_in_use(node_id=None)` / `resource_available(node_id=None)` / `held_resource_capacity(node_id=None)` | Inspect total allocated (active plus held), available, and retained capacity on a Resource node. |
| `hold_resource_release()` / `release_resource(node_id=None, amount=1.0)` | Inside a Resource `on_release` hook, retain the departing allocation (`NOTFREE`) or later free held capacity (`FREE`), returning the released amount. |

`node_id=None` in the scheduling helpers targets the current node. Nodes with
`allow_scheduled_activation=True` (Input, Gate, General, and Autonomous) can be
activated directly. Scheduling Line, Decision, Resource, or Exit nodes raises
`NodeStateError`.

## Activation, routing, and scanning

Scheduled events invoke Input, Gate, General, and Autonomous hooks. Message
routing inserts into the destination's entry list (or the source-specific list
of a Decision node) at the end (default) or front (`position="first"`) and marks
the destination for scanning. After each event batch, the scheduler runs the
network reaction phase: marked nodes are scanned in marking order until no
further transitions are produced.

Messages sent to several destinations are copied before delivery:

- one target receives the original message object;
- two or more targets each receive an independent copy from the message factory,
  with a new id, the original `root_id`, `parent_id` set to the input message,
  and zero-based sibling copy indexes;
- the input message is not delivered itself when copies are created;
- all targets are validated before any copy is created or delivered.

A message must be unowned before it can be sent. Targets must accept messages
into an entry list (Line, Gate, Decision, Resource, Exit, or a General node with
an explicit entry list; Decision nodes select the list associated with the
sending predecessor). Unknown, empty, duplicate, or non-accepting targets raise
`RoutingError`. `send(..., position="first")` inserts at the front of each
destination list; the default `"last"` appends. Gate, Decision, and Resource
nodes accept a constructor `position` for their automatic outbound routing.

Registered entry and internal lists forward `ListEvent`s to observers once per
unique `MessageList` object. When an entry list receives a message, every node
that scans that list is marked for rescanning; this is how an explicitly shared
Line internal list / successor entry list triggers the successor. Distinct lists
with the same name are rejected at network construction.

Messages delivered while a reaction step is already running mark their target
for the next iteration. Zero-delay **scheduled events** (including resource
departures with zero service time and Input self-scheduling) are processed in a
later event batch at the same simulation time.

## Activation and scheduling controls

Direct scheduled activation is available for nodes with
`allow_scheduled_activation=True` (Input, Gate, General, and Autonomous).
`schedule_activation(at, node_id, priority=0, label=None)` and
`schedule_after(delay, node_id, priority=0, label=None)` return an
`EventHandle`; `handle.cancel()` is idempotent and cancels a pending event.
`inter_activate(delay)` schedules the current node after `delay` and is the
explicit `IT` equivalent.

`activate_now(node_id=None)` runs a schedulable node's activation hook
synchronously in the current event batch (an immediate activation distinct from
a zero-delay scheduled event, which runs in a later batch at the same time).
`deactivate(node_id=None)` cancels all pending direct activation events tracked
for a node and returns the count; it is the explicit `DEACT` equivalent.
Deactivating the current node during a declarative Input activation suppresses
its automatic next-activation schedule. Nodes remain attached, can still scan,
and may be scheduled again later.

Gate state transitions use `is_open` with `open()`, `close()`, and `toggle()`;
changing state marks the gate dirty for scanning. In authoring callbacks the
same operations are available through `ctx.gate_is_open`, `ctx.set_gate_open`,
and `ctx.toggle_gate`.

## Scan controls and once semantics

The reaction phase exposes explicit typed operations instead of legacy global
flags:

- `ctx.stop_scan()` stops the current node's scan after the message or hook in
  progress. It is valid only while scanning; calling it during activation raises
  `NodeStateError`. Remaining messages stay in their lists for a later scan.
  Gate's `on_route` returning `False` is an equivalent predicate-style hold.
- `ctx.restart_scan()` requests scanning the node again from the beginning in
  the next reaction iteration. It is bounded by `ReactionGuard.max_iterations`
  (raising `ReactionLimitError` for runaway restart loops) and `NodeStateError`
  outside scans.
- `ctx.once_per_event(token="default")` returns `True` only on the first call
  for that node and token in the current scheduler event batch, resetting for
  every new batch. This is the explicit `DOEVENT` equivalent and is shared
  between activation and scan hooks in the same event.
- `ctx.scan_number`, `ctx.first_scan`, `ctx.is_scanning`, and `ctx.reaction_pass`
  expose deterministic scan-phase metadata. `DONODE` maps naturally to code in
  activation hooks versus scanning hooks: activation hooks run only for
  scheduled/ immediate activations, while scan hooks run during network scans.

Scan loops in Line, Gate, Decision, Resource, Exit, and General stop promptly
when the stop/restart controls are set. General's `on_scan` return value remains
supported (`True` requests another scan) and is combined with these controls.

## InputNode

An Input node is a scheduled source with no entry list. It supports two
exclusive modes:

**Declarative mode**

```python
InputNode(
    "arrivals",
    message_type="job",
    payload={"service": 3.5},  # mapping or callable(ctx) -> mapping
    interarrival=4.0,  # number or callable(ctx) -> number
)
```

On each activation:

1. the payload is resolved if it is callable;
2. the next interarrival is resolved and validated if configured;
3. a message is created at the current time;
4. the message is routed through `ctx.send(message)` to resolved successors;
5. if configured, the next activation is scheduled after the interarrival.

Resolving the delay before creation means an invalid interarrival produces no
message. If routing fails, no next activation is scheduled. Interarrival zero
schedules a subsequent batch at the same time.

**Hook mode**

```python
InputNode("arrivals", on_activate=handler)
```

The handler fully controls `create`, `send`, and self-scheduling. Declarative
options may not be combined with `on_activate`. An Input node with neither a
message type nor a hook, an invalid payload source, an invalid fixed
interarrival, or an unregistered message type raises `NodeConfigurationError`.

## LineNode

A Line node models a queue discipline by moving messages from `EL_<id>` to
`IL_<id>` during a scan. Both lists are owned by the node and are registered
with statistics observers. Messages are never routed or aliased automatically;
to let a successor consume a Line's internal list, share the same explicit
`MessageList` object with that successor.

```python
line = LineNode(
    "queue",
    discipline="priority",  # "fifo" (default), "lifo", or "priority"
    priority_key=lambda message: message["priority"],
    descending=False,  # ascending priority by default
    entry_list=None,  # optional explicit MessageList
    internal_list=None,  # optional explicit MessageList shared with a successor
)
```

- `fifo`: move the current `EL` snapshot to the end of `IL` in FIFO order.
- `lifo`: move each message from `EL` to the front of `IL`, reversing newly
  arrived messages ahead of existing internal messages.
- `priority`: compute `priority_key(message)` for incoming and internal
  messages (finite real number required) and insert stably into sorted `IL`.
  Existing order is stable for equal keys; `descending=True` orders largest
  first. The key callback may be evaluated for existing `IL` messages on later
  scans, so it should be deterministic for the message payload.
- An optional `on_receive(ctx, message)` hook runs after the message leaves
  `EL`. Calling `ctx.send(...)` inside it routes the message out (not into
  `IL`); otherwise it is inserted according to the configured discipline. This
  enables explicit routing from Line nodes and first/last target insertion.
- An empty `EL` makes the scan a no-op. Scan snapshots the entry messages;
  messages arriving during a scan are handled by the next reaction iteration.

## GateNode

A Gate node holds messages in `EL_<id>` while closed and routes them in FIFO
order to successors while open.

```python
gate = GateNode(
    "gate",
    is_open=False,
    entry_list=None,  # optional explicit/shared MessageList
    on_route=lambda ctx, message: message["priority"] >= 2,
    on_activate=lambda ctx: gate.toggle(),
)
```

- State is exposed through `is_open` (bool) with `open()`, `close()`, and
  `toggle()`. Changing state marks the gate dirty so an open gate scans queued
  messages in the next reaction step.
- `on_route(ctx, message)` is an optional predicate. Returning `True` routes the
  current message; returning `False` stops the scan and leaves that message and
  all later messages in `EL` (the explicit equivalent of `STOPSCAN` for a gate).
- Scheduled activations are supported. The optional `on_activate(ctx)` hook runs
  during activation, for example to toggle `is_open`, after which the gate is
  marked for scanning.
- While closed, scans leave the entry list untouched. A gate with no successor
  raises `RoutingError` when a message is passed.

## DecisionNode

A Decision node routes selected messages to successors and has one entry list
per predecessor. With one predecessor the list is named `EL_<id>`; with multiple
predecessors the default lists are named `EL_<id>.<predecessor_id>`. Explicit
`entry_list` (single predecessor) or `input_lists` mapping (predecessor id to
`MessageList`) may provide shared lists instead.

```python
decision = DecisionNode(
    "choose",
    selection="round_robin",  # or "fifo"
    on_route=lambda ctx, message: "fast_lane" if message["priority"] > 5 else None,
)
```

Selection policies operate on snapshots of the predecessor lists taken at the
start of the scan; predecessor order follows node declaration order. Messages
that arrive during a scan are handled by the next scan.

- `round_robin` (default): repeatedly visit predecessor lists in order and take
  one message from each non-empty list until all snapshots are drained.
- `fifo`: drain each predecessor list completely in predecessor order.
- `on_route(ctx, message)` returns a target node id, an iterable of target ids,
  or `None` to route to resolved successors. Multiple targets follow the normal
  copy rules. The selected message is removed from its input list before
  routing; invalid return values raise `NodeStateError` (or `AuthoringError` in
  the authoring API).

Decision nodes cannot be activated directly; they scan whenever one of their
per-predecessor lists is marked dirty.

## GeneralNode

A General node is a user-programmed node that executes during scans and
scheduled activations. It has no implicit lists: pass explicit `entry_list`
and/or `internal_list` `MessageList` objects if it needs them. Lists are never
aliased with successors or other nodes unless the same explicit object is
supplied.

```python
general = GeneralNode(
    "inspector",
    entry_list=shared_list,
    internal_list=private_list,
    on_scan=lambda ctx: None,  # return True to request another scan
    on_activate=lambda ctx: None,
)
```

- `accepts_messages` is true only when an explicit `entry_list` is supplied.
- `entry_lists` and `internal_lists` expose the configured lists to observers
  and statistics.
- `on_scan(ctx)` runs whenever the node is marked dirty (by message arrival,
  an explicit list event on its entry list, or activation). Returning `None` or
  `False` finishes this scan; returning `True` marks the node for another scan
  in the same reaction phase (subject to the reaction iteration guard). All
  other return values raise `NodeStateError`.
- `on_activate(ctx)` runs on scheduled activation, after which the node is
  marked for scanning.
- The hook manages all list operations explicitly; the runtime publishes
  list events and tracks ownership normally.

## ResourceNode

A Resource node has:

- a finite positive `capacity` (validated; zero, negative, non-finite, boolean,
  or non-numeric capacities raise `InvalidCapacityError`); `capacity` may be
  updated through `set_capacity()`/the property setter, which publishes a
  `ResourceCapacityEvent` and marks the resource dirty so queued requests can be
  admitted when capacity increases;
- an entry list `EL_<id>` holding waiting requests in FIFO order;
- an internal list `IL_<id>` holding admitted messages;
- a `service_time` (legacy `STAY`), either a fixed non-negative finite duration
  or a callable receiving `(ctx, message)` and returning one;
- an optional `on_release(ctx, message)` hook (legacy `RELEASE`) run when a
  service completes before capacity is released;
- allocation snapshots exposed through `allocations`, held-capacity snapshots
  through `held_allocations`, and accounting through `in_use`, `available`, and
  `held_in_use`.

Admission happens during a network scan. The resource repeatedly looks at the
first waiting message while capacity remains. Each admitted message requests
**one unit** of capacity. Its service time is resolved and its departure time is
validated **before** any queue or allocation state changes. On admission the
message moves from `EL_<id>` to `IL_<id>`, capacity is consumed, a departure
event is scheduled, and an immutable `Allocation` snapshot is recorded. If the
first waiting message cannot fit, scanning stops; later messages do not bypass
it.

At departure time the message leaves `IL_<id>` and an optional `on_release`
hook runs while the allocation is still counted in `in_use` and `available` is
still reduced. The hook may inspect state, change message fields, and route the
message explicitly with `ctx.send(...)`. By default, after the hook returns the
allocation capacity is released, a `ResourceEvent` of kind `departed` is
published at the current time, the resource is marked for rescanning, and — if
the hook did not route the message — the message is routed through
`ctx.send(message)` to resolved successors. With multiple successors, the normal
copy rules apply. Default hooks may therefore adjust state without calling
`ctx.send` and still use normal successor routing.

For explicit delayed release (legacy `NOTFREE` followed later by `FREE`), a
release hook calls `ctx.hold_resource_release()`. The allocation is removed from
`allocations` and replaced by a `HeldAllocation` entry in `held_allocations`
while its amount remains in `in_use`; no `departed` event is published yet, so
`ResourceStats` continues to count the capacity as active/in use and queued
requests cannot use it. Any node may later call
`ctx.release_resource(node_id, amount=1.0)`; held allocations are released in
FIFO order as whole allocations, each released allocation publishes a `departed`
event at the release time, capacity decreases, and the resource is marked dirty
so waiting requests can be admitted at the same simulation time. Attempting to
release more than `held_in_use` or to release a partial fraction of a held
allocation raises `NodeStateError` (requests are unit allocations in this
milestone). Calling `hold_resource_release()` outside a release hook also raises
`NodeStateError`.

Important consequences:

- With capacity 1 and three arrivals while service takes 5 time units, they are
  admitted and depart at times 5, 10, and 15.
- With capacity 2, two messages can be in service together and depart in
  admission order if their service times produce that order.
- A zero service time still occupies capacity until its departure batch; the
  departure is processed in a subsequent batch at the same simulation time.
- An invalid service duration from a callback leaves the request queued and
  capacity unchanged.
- A resource with no successors raises `RoutingError` when a departure attempts
  to route its message; capacity and the internal list have already been
  released.
- Capacity below 1 is valid but, because requests are currently one unit, no
  request can be admitted. Fractional `USE` arrives in a later milestone.
- Reducing capacity below current `in_use` does not evict active allocations;
  new requests wait until departures bring usage below the new capacity.
- Resource nodes cannot be activated directly by `schedule_activation`.

## ExitNode

An Exit node owns an entry list `EL_<id>`. During a scan it snapshots the
messages currently in that list and processes them in FIFO order:

1. remove the message from `EL_<id>`;
2. call `on_receive(ctx, message)` if configured;
3. if the hook does not route the message (or another message created in the
   hook), the message is destroyed.

A hook may call `ctx.send(message)` to forward the current message, or
`ctx.send(ctx.create(...), "target")` to emit a new message and drop the
original. Messages arriving while a scan is in progress are left in the entry
list for the next reaction iteration. Exit nodes cannot be activated directly.
The entry list uses the same ownership, timestamp, and lifecycle-event rules as
all message lists.

## AutonomousNode

An Autonomous node executes only when a scheduled activation event refers to it.
It has no entry list, cannot receive messages, is never included in scan
targets, and has no automatic behaviour. Its optional `on_activate(ctx)` hook can
read simulation time, schedule other nodes, create or route messages explicitly,
or do nothing. A scheduled activation can be cancelled like any other event.

## Example

```python
from gliderx.kernel import ExitNode, InputNode, NetworkRuntime, NodeContext, ResourceNode
from gliderx.spec import FieldSpec, MessageSpec, ValueType

job = MessageSpec("job", fields=(FieldSpec("service", ValueType.REAL),))
exits: list[float] = []


def arrivals(ctx: NodeContext) -> None:
    ctx.send(ctx.create("job", {"service": 3.5}))
    ctx.schedule_after(4.0)


source = InputNode("arrivals", on_activate=arrivals)
teller = ResourceNode("teller", capacity=1, service_time=3.5)
sink = ExitNode("exit", on_receive=lambda ctx, message: exits.append(ctx.now))
network = NetworkRuntime(
    nodes=[source, teller, sink],
    messages=[job],
    connections={"exit": []},
)
network.schedule_activation("arrivals", 0.0)
network.run(until=4.0)
```

## Differences from legacy GLIDER

- No global field variables exist; handlers receive typed messages and a
  context.
- Input and Resource send to resolved successors by default. Exit destroys
  messages unless its hook explicitly routes them.
- Resource requests are one unit; fractional `USE`, preemption, and blocking are
  later features. Custom release hooks (`RELEASE`), `NOTFREE`, and `FREE` are
  implemented through `on_release`, `ctx.hold_resource_release()`, and
  `ctx.release_resource()`. Held capacity remains counted as in use until
  explicitly released.
- Line, Decision, Resource, and Exit nodes are driven by arrivals, scans, and
  departures, not by direct `ACT`-style activation. Gate and General nodes can
  be activated by scheduled events.
- Legacy Line IL / successor EL identification is explicit in GLIDER-X: pass
  the same `MessageList` object (or authoring list name) to both nodes. It is
  never inferred from node types, and General nodes start with no lists.
- Departure completion is tied to allocation objects and deterministic event
  handles rather than matching exit-time fields in message records.
- Legacy global scan flags map to explicit context operations: `STOPSCAN` →
  `ctx.stop_scan()`, `BEGINSCAN` → `ctx.restart_scan()`, `DOEVENT` →
  `ctx.once_per_event(token)`, and `DONODE` → activation-hook versus
  scan-hook separation. `IT`, `NT`, `ACT`, and `DEACT` map to `inter_activate`,
  `schedule_activation`, `schedule_after`/`activate_now`, and `deactivate`.
- Resource capacity can be fixed or updated at runtime. Reducing it preserves
  active allocations and blocks new admissions until space is released.
