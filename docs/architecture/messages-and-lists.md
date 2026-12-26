# Messages, identity, and message lists

The `gliderx.kernel` message layer represents the entities that travel through
a model network. It provides typed payloads, deterministic identities and copy
lineage, immutable system metadata, FIFO lists, exclusive list ownership, and
immutable lifecycle events for statistics and tracing.

## Message schemas and payloads

Message types are defined by `MessageSpec` objects from `gliderx.spec`.
`MessageFactory` registers schemas and creates messages. Creation validates the
payload against the schema:

- fields without defaults are required;
- missing optional fields receive their schema defaults;
- unknown fields are rejected;
- integers supplied for `real` fields are normalised to `float`;
- booleans are never accepted as integers or reals;
- non-finite floats are rejected;
- `integer`, `boolean`, and `string` fields require the matching Python type.

Payload fields can be changed later with `message.set_field(name, value)` or
`message[name] = value`; both apply the same validation. `message.payload`
returns a copy, so mutating the returned dictionary cannot bypass validation.

```python
from gliderx.kernel import MessageFactory
from gliderx.spec import FieldSpec, MessageSpec, ValueType

jobs = MessageSpec(
    "job",
    fields=(
        FieldSpec("priority", ValueType.INTEGER, default=1),
        FieldSpec("service", ValueType.REAL),
    ),
)
factory = MessageFactory((jobs,))
job = factory.create("job", {"service": 3}, created_at=1.5)
job["priority"] = 2
assert job["service"] == 3.0
```

## Identity

Identity is deterministic and local to a `MessageFactory`, which is intended to
belong to one simulation run or replication. Identities are positive integers
starting at `1` and are never reused. Failed creations do not consume an
identity.

Every message exposes:

| Metadata | Meaning |
|---|---|
| `id` | Unique identity within its factory. |
| `message_type` | Name of the registered message schema. |
| `root_id` | Identity of the root message in this lineage. For a root, equal to `id`. |
| `parent_id` | Identity of the message this copy came from, or `None` for a root. |
| `copy_index` | Zero-based copy number among copies of the same parent, or `None` for a root. |
| `is_copy` | `True` when `parent_id` is not `None`. |
| `created_at` | Simulation time at which this message or copy was created. |
| `entered_at` | Time of the most recent list insertion, or `None`. |
| `exited_at` | Time of the most recent list removal, or `None`. |
| `owner` | The `MessageList` currently holding the message, or `None`. |
| `is_owned` | `True` when `owner` is not `None`. |

A full lineage identifier is the pair (`run_id`, `id`); message identities are
not globally unique across factories or replications. `parent_id` and
`root_id` make copy trees reconstructable for tracing and debugging.

All metadata properties are read-only. Only factory operations set creation and
lineage data, and only list operations set owner/entry/exit data.

## Copies

`factory.copy(message, created_at=...)` creates a new message:

- it receives a new `id`;
- it inherits the parent's `root_id`;
- its `parent_id` is the parent's `id`;
- its `copy_index` is the next zero-based index among copies of that parent;
- it gets an independent payload copied from the parent at copy time;
- it starts with no owner and with `entered_at`/`exited_at` cleared;
- copying does not alter the parent's ownership or timestamps;
- the copy time cannot be earlier than the parent's `created_at`.

Copying a copy is allowed and extends the same lineage tree. A message can only
be copied through the factory that created it; using another factory raises
`ForeignMessageError`.

## Message lists and ownership

`MessageList(name, kind=ListKind.ENTRY)` models an entry list (`EL_...`) or an
internal list (`IL_...`). `append` inserts at the end, `prepend` at the front,
and `insert(index, message, at_time=...)` at a specific position. Routing with
`ctx.send(..., position="first" | "last")` uses `prepend` or `append`
respectively, including for each independent copy in multi-target sends.
Messages are iterated in list order, and arbitrary removal is performed with the
message handle itself:

```python
from gliderx.kernel import ListKind, MessageList

entry = MessageList("EL_doctor", kind=ListKind.ENTRY)
entry.append(job, at_time=2.0)
first = entry.first  # job, or None when empty
removed = entry.remove(job, at_time=5.0)
```

A message belongs to at most one live list at a time:

- appending a message already owned by any list raises `MessageOwnershipError`;
- removing releases ownership, allowing insertion into another list;
- removing a message that is not in the named list raises
  `MessageNotInListError`, including whether another list owns it;
- failed operations do not change ownership, order, timestamps, or event
  sequences.

Legacy GLIDER could identify the IL of a Line node with the EL of its successor
as an implementation optimization. GLIDER-X keeps lists explicit: pass the same
`MessageList` object to both nodes (for example
`LineNode(..., internal_list=shared)` and `ResourceNode(..., entry_list=shared)`).
Sharing is never inferred from node types or connections, and distinct list
objects with the same name are rejected by `NetworkRuntime`. Authoring nodes
expose the same mechanism by passing explicit list names such as
`entry_list=line.internal_list`; each run creates a fresh shared list.

## List timestamps

`append(message, at_time=...)` uses the supplied simulation time, not a hidden
clock:

- the time must be non-negative and finite;
- it must not precede the message's `created_at`;
- it must not precede the message's previous `exited_at` when re-entering a
  list;
- a successful insertion sets `entered_at` to that time.

`remove(message, at_time=...)` requires a time not earlier than the message's
current `entered_at` and sets `exited_at` to that time. Validation completes
before any state changes. The kernel passes the scheduler's current time when
node operations call these methods in later milestones.

## List events

Each list emits an immutable `ListEvent` after every successful insertion or
removal. `add_listener(callback)` and `remove_listener(callback)` manage
listeners; listeners are called in registration order.

| Field | Meaning |
|---|---|
| `kind` | `ListEventKind.ENTERED` or `ListEventKind.EXITED`. |
| `list_name` | Name of the list. |
| `list_kind` | `ListKind.ENTRY` or `ListKind.INTERNAL`. |
| `message_id` | Identity of the message that moved. |
| `time` | Simulation time of the operation. |
| `sequence` | List-local event number, incremented only by successful operations. |
| `length_before` | Number of messages before the operation. |
| `length_after` | Number of messages after the operation. |

Events are the stable inputs for statistics collectors: they let future
statistics code track lengths, waiting times, and occupancy without reaching
into list internals. Failed operations emit nothing. If a listener raises an
exception, later listeners are not called for that event; the list operation
has already completed and remains consistent.

## Errors

All errors derive from `MessageError` (itself a `KernelError`):

- `MessageSchemaError` — invalid schema registration;
- `DuplicateMessageTypeError` / `UnknownMessageTypeError` — factory registration
  and lookup errors;
- `MessageValidationError` — invalid payload, missing/unknown field, or wrong
  type; exposes the offending `field` when applicable;
- `ForeignMessageError` — copying through another factory;
- `MessageOwnershipError` — inserting a message already owned by a list;
- `MessageNotInListError` — removing a message not in that list.
