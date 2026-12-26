# Core node runtime

The first core node runtimes are `InputNode`, `ResourceNode`, `ExitNode`, and
`AutonomousNode`. They operate inside a `NetworkRuntime`, which binds nodes,
resolves successors, exchanges typed messages, and runs scans in the scheduler's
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
| `send(message, targets=None)` | Route a message using successors (`None`) or explicit targets. |
| `schedule_activation(at, node_id=None, ...)` | Schedule direct activation at an absolute time. |
| `schedule_after(delay, node_id=None, ...)` | Schedule direct activation after a delay. |

`node_id=None` in the scheduling helpers targets the current node. Only nodes
with `allow_scheduled_activation=True` (Input and Autonomous) can be activated
directly. Scheduling Resource or Exit nodes raises `NodeStateError`.

## Activation, routing, and scanning

Scheduled events invoke Input and Autonomous hooks. Message routing appends to
the destination's entry list and marks the destination for scanning. After each
event batch, the scheduler runs the network reaction phase: marked nodes are
scanned in marking order until no further transitions are produced.

Messages sent to several destinations are copied before delivery:

- one target receives the original message object;
- two or more targets each receive an independent copy from the message factory,
  with a new id, the original `root_id`, `parent_id` set to the input message,
  and zero-based sibling copy indexes;
- the input message is not delivered itself when copies are created;
- all targets are validated before any copy is created or delivered.

A message must be unowned before it can be sent. Targets must accept messages;
in this milestone only Resource and Exit nodes do. Unknown, empty, duplicate, or
non-accepting targets raise `RoutingError`.

Messages delivered while a reaction step is already running mark their target
for the next iteration. Zero-delay **scheduled events** (including resource
departures with zero service time and Input self-scheduling) are processed in a
later event batch at the same simulation time.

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

## ResourceNode

A Resource node has:

- a finite positive `capacity` (validated; zero, negative, non-finite, boolean,
  or non-numeric capacities raise `InvalidCapacityError`);
- an entry list `EL_<id>` holding waiting requests in FIFO order;
- an internal list `IL_<id>` holding admitted messages;
- a `service_time` (legacy `STAY`), either a fixed non-negative finite duration
  or a callable receiving `(ctx, message)` and returning one;
- allocation snapshots exposed through `allocations`, plus `in_use` and
  `available`.

Admission happens during a network scan. The resource repeatedly looks at the
first waiting message while capacity remains. Each admitted message requests
**one unit** of capacity. Its service time is resolved and its departure time is
validated **before** any queue or allocation state changes. On admission the
message moves from `EL_<id>` to `IL_<id>`, capacity is consumed, a departure
event is scheduled, and an immutable `Allocation` snapshot is recorded. If the
first waiting message cannot fit, scanning stops; later messages do not bypass
it.

At departure time the message leaves `IL_<id>`, the allocation is removed and
capacity is released, the resource is marked for rescanning, and the message is
routed through `ctx.send(message)` to its successors. The rescan admits the next
waiting request at the same simulation time. With multiple successors, the
normal copy rules apply.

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
- Resource requests are one unit; `USE`, preemption, blocking, and dynamic
  capacity changes are later features.
- Resource and Exit nodes are driven by arrivals, scans, and departures, not by
  direct `ACT`-style activation.
- Departure completion is tied to allocation objects and deterministic event
  handles rather than matching exit-time fields in message records.
- Capacity remains fixed for the lifetime of a Resource node in this milestone.
