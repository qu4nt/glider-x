"""Core node runtimes: Input, Line, Gate, Decision, Resource, Exit, General,
and Autonomous.

Node objects are defined before they are attached to a :class:`NetworkRuntime`.
The network binds nodes, resolves successors and predecessors, and supplies a
:class:`NodeContext` to hooks. Hooks can create and route messages, schedule
activations, and inspect simulation time without touching scheduler internals.
Explicitly supplied :class:`MessageList` objects may be shared between nodes;
list ownership is never inferred from node types or connections.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal, cast

from gliderx.kernel.clock import SimulationClock, coerce_time
from gliderx.kernel.errors import (
    InvalidCapacityError,
    NodeConfigurationError,
    NodeStateError,
)
from gliderx.kernel.messages import (
    ListKind,
    Message,
    MessageId,
    MessageList,
    RoutingPosition,
)
from gliderx.kernel.observers import (
    ExitEvent,
    ResourceCapacityEvent,
    ResourceEvent,
    ResourceEventKind,
)
from gliderx.kernel.scheduler import EventHandle
from gliderx.spec.model import NodeKind

if TYPE_CHECKING:
    from gliderx.kernel.runtime import NetworkRuntime

_NODE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_EPSILON = 1e-12


def _validate_node_id(node_id: object) -> str:
    if not isinstance(node_id, str) or _NODE_ID_RE.fullmatch(node_id) is None:
        raise NodeConfigurationError(
            f"Node id must be a lowercase snake_case identifier, got {node_id!r}."
        )
    return node_id


def _coerce_capacity(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidCapacityError(
            f"Resource capacity must be a positive finite number, got {value!r}."
        )
    capacity = float(value)
    if not math.isfinite(capacity) or capacity <= 0:
        raise InvalidCapacityError(
            f"Resource capacity must be a positive finite number, got {value!r}."
        )
    return capacity


def _coerce_fixed_duration(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NodeConfigurationError(
            f"{label} must be a non-negative finite number or a callable, got {value!r}."
        )
    duration = float(value)
    if not math.isfinite(duration) or duration < 0:
        raise NodeConfigurationError(
            f"{label} must be a non-negative finite number or a callable, got {value!r}."
        )
    return 0.0 if duration == 0 else duration


def _require_callback(value: object, *, label: str) -> Callable[..., object]:
    if not callable(value):
        raise NodeConfigurationError(f"{label} must be callable, got {value!r}.")
    return value


def _coerce_release_amount(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NodeStateError(f"Resource release amount must be positive, got {value!r}.")
    amount = float(value)
    if not math.isfinite(amount) or amount <= 0.0:
        raise NodeStateError(f"Resource release amount must be positive, got {value!r}.")
    return amount


def _require_mapping_payload(value: object, *, node_id: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise NodeConfigurationError(
            f"Input node {node_id!r} payload callback must return a mapping."
        )
    return cast("Mapping[str, object]", value)


def _validate_payload_source(value: object, *, node_id: str) -> PayloadSource:
    if not isinstance(value, Mapping) and not callable(value):
        raise NodeConfigurationError(
            f"Input node {node_id!r} payload must be a mapping or a callable returning a mapping."
        )
    return cast("PayloadSource", value)


def _require_message_list(value: object, *, label: str) -> MessageList:
    if not isinstance(value, MessageList):
        raise NodeConfigurationError(f"{label} must be a MessageList, got {type(value).__name__}.")
    return value


def _coerce_route_position(value: object, *, label: str) -> RoutingPosition:
    if value == "first":
        return "first"
    if value == "last":
        return "last"
    raise NodeConfigurationError(f"{label} must be 'first' or 'last', got {value!r}.")


@dataclass(frozen=True, slots=True)
class Allocation:
    """Immutable snapshot of an active resource allocation."""

    message_id: MessageId
    amount: float
    admitted_at: float
    departure_at: float


@dataclass(frozen=True, slots=True)
class HeldAllocation:
    """Immutable snapshot of capacity retained after service completion."""

    message_id: MessageId
    amount: float
    admitted_at: float
    scheduled_departure_at: float
    held_at: float


@dataclass(slots=True)
class _ActiveAllocation:
    message: Message
    amount: float
    admitted_at: float
    departure_at: float
    handle: EventHandle | None = None


@dataclass(slots=True)
class _HeldAllocation:
    message_id: MessageId
    amount: float
    admitted_at: float
    scheduled_departure_at: float
    held_at: float


class Node:
    """Base class for core node runtimes."""

    kind: ClassVar[NodeKind]
    _accepts_messages: ClassVar[bool] = False
    allow_scheduled_activation: ClassVar[bool] = False

    __slots__ = ("_entry_list", "_id", "_network")

    def __init__(self, node_id: str, *, entry_list: MessageList | None = None) -> None:
        self._id = _validate_node_id(node_id)
        self._network: NetworkRuntime | None = None
        self._entry_list = (
            None
            if entry_list is None
            else _require_message_list(entry_list, label=f"Node {self._id!r} entry_list")
        )

    @property
    def accepts_messages(self) -> bool:
        """Whether the node can receive messages into an entry list."""
        return self._accepts_messages

    @property
    def id(self) -> str:
        """Stable node identifier."""
        return self._id

    @property
    def is_attached(self) -> bool:
        """Whether this node has been bound to a network runtime."""
        return self._network is not None

    @property
    def network(self) -> NetworkRuntime:
        """The network this node belongs to."""
        if self._network is None:
            raise NodeStateError(f"Node {self._id!r} is not attached to a network.")
        return self._network

    @property
    def entry_list(self) -> MessageList | None:
        """The node's primary entry list, or ``None`` when it has none."""
        return self._entry_list

    @property
    def entry_lists(self) -> tuple[MessageList, ...]:
        """All entry lists scanned or filled by this node, in deterministic order."""
        return () if self._entry_list is None else (self._entry_list,)

    @property
    def internal_lists(self) -> tuple[MessageList, ...]:
        """All internal lists owned by or exposed through this node."""
        return ()

    @property
    def successors(self) -> tuple[Node, ...]:
        """Successor nodes resolved by the attached network."""
        return self.network.successors(self.id)

    def entry_list_for(self, source: Node) -> MessageList | None:
        """Entry list that accepts a message from ``source``, or ``None``.

        Single-input nodes return their entry list. Multi-input nodes such as
        :class:`DecisionNode` may return a source-specific list.
        """
        del source
        return self._entry_list

    def _configure_predecessors(self, predecessors: tuple[Node, ...]) -> None:
        """Configure per-predecessor state after the network resolves routing."""
        del predecessors

    def _bind(self, network: NetworkRuntime) -> None:
        if self._network is not None:
            raise NodeConfigurationError(f"Node {self._id!r} is already attached to a network.")
        self._network = network

    def _on_activation(self, ctx: NodeContext) -> None:
        raise NodeStateError(
            f"Node {self._id!r} ({self.kind.value}) does not support scheduled activation."
        )

    def _scan(self, ctx: NodeContext) -> bool:
        return False

    def __repr__(self) -> str:
        return f"{type(self).__name__}(id={self._id!r})"


class NodeContext:
    """Operations available to a node hook during an activation or scan."""

    __slots__ = (
        "_network",
        "_node",
        "_release_context",
        "_release_held",
        "_restart_scan",
        "_scan_number",
        "_self_deactivated",
        "_sent_ids",
        "_stop_scan",
    )

    def __init__(
        self,
        network: NetworkRuntime,
        node: Node,
        *,
        scan_number: int = 0,
        release_context: bool = False,
    ) -> None:
        self._network = network
        self._node = node
        self._scan_number = scan_number
        self._release_context = release_context
        self._release_held = False
        self._stop_scan = False
        self._restart_scan = False
        self._sent_ids: set[MessageId] = set()
        self._self_deactivated = False

    @property
    def network(self) -> NetworkRuntime:
        """The network executing the hook."""
        return self._network

    @property
    def node(self) -> Node:
        """The node whose hook is running."""
        return self._node

    @property
    def clock(self) -> SimulationClock:
        """The simulation clock of the network."""
        return self._network.clock

    @property
    def now(self) -> float:
        """Current simulation time."""
        return self._network.now

    @property
    def is_scanning(self) -> bool:
        """Whether this context belongs to a network scan rather than activation."""
        return self._scan_number > 0

    @property
    def scan_number(self) -> int:
        """1-based scan count of the current node in this event batch (0 for activations)."""
        return self._scan_number

    @property
    def first_scan(self) -> bool:
        """Whether this is the first scan of the current node in this event batch."""
        return self._scan_number == 1

    @property
    def reaction_pass(self) -> int:
        """1-based network scan pass within the current event batch (0 before scanning)."""
        return self._network.reaction_pass

    @property
    def scan_stopped(self) -> bool:
        """Whether ``stop_scan()`` was requested for the current scan."""
        return self._stop_scan

    @property
    def restart_scan_requested(self) -> bool:
        """Whether ``restart_scan()`` was requested for the current scan."""
        return self._restart_scan

    @property
    def self_deactivated(self) -> bool:
        """Whether the current node was deactivated during this activation."""
        return self._self_deactivated

    def stop_scan(self) -> None:
        """Stop the current node scan after the message or hook in progress.

        This is the explicit replacement for legacy ``STOPSCAN``. Valid only
        while the node is being scanned.
        """
        if not self.is_scanning:
            raise NodeStateError(
                "stop_scan() is only valid during a network scan, not node activation."
            )
        self._stop_scan = True

    def restart_scan(self) -> None:
        """Request rescanning this node from the beginning after the current scan.

        This is the explicit replacement for legacy ``BEGINSCAN``. The node is
        marked dirty for the next reaction iteration, where cycle limits apply.
        Valid only while the node is being scanned.
        """
        if not self.is_scanning:
            raise NodeStateError(
                "restart_scan() is only valid during a network scan, not node activation."
            )
        self._restart_scan = True

    def once_per_event(self, token: str = "default") -> bool:
        """Return ``True`` only on the first call for this node/token in this event.

        This is the explicit replacement for legacy ``DOEVENT``. The ledger is
        reset for every scheduler event batch and is shared between activation
        and scan hooks in that event.
        """
        if type(token) is not str or not token.strip():
            raise NodeStateError("once_per_event() token must be a non-empty string.")
        return self._network._once_per_event(  # pyright: ignore[reportPrivateUsage]
            self._node.id, token
        )

    def inter_activate(self, delay: float) -> EventHandle:
        """Schedule this node's next activation ``delay`` units from now (legacy ``IT``)."""
        return self.schedule_after(delay)

    def activate_now(self, node_id: str | None = None) -> None:
        """Activate a schedulable node immediately (synchronous, current event batch)."""
        target = self._node.id if node_id is None else node_id
        self._network.activate_now(target)

    def deactivate(self, node_id: str | None = None) -> int:
        """Cancel pending scheduled activations for a node (legacy ``DEACT``).

        Returns the number of cancelled events. Deactivating the current node
        also suppresses an implicit Input reschedule from the same activation.
        """
        target = self._node.id if node_id is None else node_id
        cancelled = self._network.deactivate(target)
        if target == self._node.id:
            self._self_deactivated = True
        return cancelled

    def _resource(self, node_id: str | None = None) -> ResourceNode:
        target = self._node if node_id is None else self._network.get_node(node_id)
        if not isinstance(target, ResourceNode):
            raise NodeStateError(f"Node {target.id!r} is not a Resource node.")
        return target

    def resource_capacity(self, node_id: str | None = None) -> float:
        """Return a Resource node's current capacity (default: current node)."""
        return self._resource(node_id).capacity

    def set_resource_capacity(self, capacity: float, node_id: str | None = None) -> None:
        """Update a Resource node's capacity and mark it for rescanning."""
        self._resource(node_id).set_capacity(capacity)

    def resource_in_use(self, node_id: str | None = None) -> float:
        """Return a Resource node's capacity in use, including held allocations."""
        return self._resource(node_id).in_use

    def resource_available(self, node_id: str | None = None) -> float:
        """Return a Resource node's currently available capacity."""
        return self._resource(node_id).available

    def held_resource_capacity(self, node_id: str | None = None) -> float:
        """Return a Resource node's capacity retained by held allocations."""
        return self._resource(node_id).held_in_use

    def hold_resource_release(self) -> None:
        """Retain the departing allocation's capacity instead of freeing it now.

        Valid only inside a Resource ``on_release`` callback (legacy ``NOTFREE``).
        Held capacity remains counted in ``in_use`` and can be released later
        with :meth:`release_resource`.
        """
        if not self._release_context:
            raise NodeStateError(
                "hold_resource_release() is only valid inside a Resource on_release callback."
            )
        self._release_held = True

    def release_resource(
        self,
        node_id: str | None = None,
        amount: float = 1.0,
    ) -> float:
        """Release held capacity on a Resource node (legacy ``FREE``).

        ``node_id=None`` targets the current node. Returns the released amount.
        Raises :class:`NodeStateError` when the target is not a Resource or has
        insufficient held capacity.
        """
        return self._resource(node_id).release_held(amount)

    def create(self, message_type: str, payload: Mapping[str, object] | None = None) -> Message:
        """Create a message at the current simulation time."""
        return self._network.messages.create(message_type, payload, created_at=self._network.now)

    def send(
        self,
        message: Message,
        targets: str | Iterable[str] | None = None,
        *,
        position: RoutingPosition = "last",
    ) -> tuple[Message, ...]:
        """Route ``message`` from the current node.

        ``targets=None`` uses the node's resolved successors. A string or
        iterable names explicit destination nodes. With multiple destinations,
        independent copies are created through the network's message factory and
        delivered to every destination; the input message is not delivered
        itself. ``position`` inserts delivered messages at the end (``"last"``,
        default) or front (``"first"``) of each destination entry list. The
        returned tuple contains the delivered message objects.
        """
        delivered = self._network._route(  # pyright: ignore[reportPrivateUsage]
            self._node, message, targets, position=position
        )
        self._sent_ids.add(message.id)
        return delivered

    def _was_sent(self, message: Message) -> bool:
        return message.id in self._sent_ids

    def schedule_activation(
        self,
        at: float,
        node_id: str | None = None,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule a node activation at absolute time ``at``.

        ``node_id=None`` schedules the current node. Only nodes that allow
        scheduled activation (Input, Gate, General, and Autonomous) are valid
        targets.
        """
        target = self._node.id if node_id is None else node_id
        return self._network.schedule_activation(target, at, priority=priority, label=label)

    def schedule_after(
        self,
        delay: float,
        node_id: str | None = None,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule a node activation ``delay`` time units from now."""
        target = self._node.id if node_id is None else node_id
        return self._network.schedule_activation_after(
            delay, target, priority=priority, label=label
        )


type ActivationHandler = Callable[[NodeContext], None]
type ReceiveHandler = Callable[[NodeContext, Message], None]
type PayloadSource = Mapping[str, object] | Callable[[NodeContext], Mapping[str, object]]
type InterarrivalSource = float | Callable[[NodeContext], float]
type ServiceTimeSource = float | Callable[[NodeContext, Message], float]
type ReleaseHandler = Callable[[NodeContext, Message], None]
type LineDiscipline = Literal["fifo", "lifo", "priority"]
type LinePriorityKey = Callable[[Message], float | int]
type GateRouteHandler = Callable[[NodeContext, Message], bool]
type DecisionSelection = Literal["round_robin", "fifo"]
type DecisionRouteHandler = Callable[[NodeContext, Message], str | Iterable[str] | None]
type GeneralScanHandler = Callable[[NodeContext], bool | None]


class InputNode(Node):
    """A scheduled source that creates messages for successor nodes.

    In declarative mode, an activation creates one message of ``message_type``,
    routes it through :meth:`NodeContext.send`, and optionally schedules the
    next activation using ``interarrival``. In hook mode, ``on_activate`` fully
    controls creation, routing, and self-scheduling.
    """

    kind = NodeKind.INPUT
    allow_scheduled_activation = True

    __slots__ = ("_interarrival", "_message_type", "_on_activate", "_payload")

    def __init__(
        self,
        node_id: str,
        *,
        message_type: str | None = None,
        payload: PayloadSource | None = None,
        interarrival: InterarrivalSource | None = None,
        on_activate: ActivationHandler | None = None,
    ) -> None:
        super().__init__(node_id)
        if on_activate is not None:
            handler = cast("ActivationHandler", _require_callback(on_activate, label="on_activate"))
            if message_type is not None or payload is not None or interarrival is not None:
                raise NodeConfigurationError(
                    "InputNode accepts either on_activate or declarative "
                    "message_type/payload/interarrival options, not both."
                )
            self._message_type: str | None = None
            self._payload: PayloadSource | None = None
            self._interarrival: InterarrivalSource | None = None
            self._on_activate: ActivationHandler | None = handler
            return

        if message_type is None or not message_type.strip():
            raise NodeConfigurationError(
                "InputNode requires message_type or an on_activate callback."
            )
        if interarrival is not None and not callable(interarrival):
            interarrival = _coerce_fixed_duration(interarrival, label="interarrival")
        self._message_type = message_type
        self._payload = (
            None if payload is None else _validate_payload_source(payload, node_id=self.id)
        )
        self._interarrival = interarrival
        self._on_activate = None

    @property
    def message_type(self) -> str | None:
        """Message type created in declarative mode, or ``None`` in hook mode."""
        return self._message_type

    def _on_activation(self, ctx: NodeContext) -> None:
        if self._on_activate is not None:
            self._on_activate(ctx)
            return
        if self._message_type is None:
            raise NodeStateError(f"Input node {self.id!r} has no message type configured.")
        payload: Mapping[str, object] | None
        if callable(self._payload):
            raw_payload: object = self._payload(ctx)
            payload = _require_mapping_payload(raw_payload, node_id=self.id)
        else:
            payload = self._payload
        delay: float | None = None
        if self._interarrival is not None:
            if callable(self._interarrival):
                raw_delay: object = self._interarrival(ctx)
                delay = coerce_time(raw_delay, name="interarrival")
            else:
                delay = self._interarrival
        message = ctx.create(self._message_type, payload)
        ctx.send(message)
        if delay is not None:
            ctx.schedule_after(delay)


class LineNode(Node):
    """A queue-discipline node with an entry list and an internal list.

    Messages arriving in ``EL_<id>`` are moved to ``IL_<id>`` during a scan in
    the configured order: ``fifo``, ``lifo``, or ``priority``. Priority order
    uses ``priority_key(message)`` (ascending by default; set ``descending`` to
    reverse equal-order comparisons). An optional ``on_receive(ctx, message)``
    hook may route the message explicitly with ``ctx.send(...)``; routed
    messages are not inserted into ``IL``. The two lists may be supplied
    explicitly to share them with other nodes; sharing is never inferred from
    successors.
    """

    kind = NodeKind.LINE
    _accepts_messages = True

    __slots__ = (
        "_descending",
        "_discipline",
        "_internal_list",
        "_on_receive",
        "_priority_key",
    )

    def __init__(
        self,
        node_id: str,
        *,
        discipline: LineDiscipline = "fifo",
        priority_key: LinePriorityKey | None = None,
        descending: bool = False,
        entry_list: MessageList | None = None,
        internal_list: MessageList | None = None,
        on_receive: ReceiveHandler | None = None,
    ) -> None:
        super().__init__(node_id)
        if discipline not in ("fifo", "lifo", "priority"):
            raise NodeConfigurationError(
                f"LineNode discipline must be 'fifo', 'lifo', or 'priority', got {discipline!r}."
            )
        if type(descending) is not bool:
            raise NodeConfigurationError(f"LineNode descending must be a bool, got {descending!r}.")
        if priority_key is not None and not callable(priority_key):
            raise NodeConfigurationError(
                f"LineNode priority_key must be callable, got {priority_key!r}."
            )
        if discipline == "priority" and priority_key is None:
            raise NodeConfigurationError(
                "LineNode priority discipline requires a priority_key callback."
            )
        self._discipline: LineDiscipline = discipline
        self._priority_key: LinePriorityKey | None = priority_key
        self._descending = descending
        self._entry_list = (
            MessageList(f"EL_{self.id}", kind=ListKind.ENTRY)
            if entry_list is None
            else _require_message_list(entry_list, label=f"LineNode {node_id!r} entry_list")
        )
        self._internal_list = (
            MessageList(f"IL_{self.id}", kind=ListKind.INTERNAL)
            if internal_list is None
            else _require_message_list(internal_list, label=f"LineNode {node_id!r} internal_list")
        )
        if self._entry_list is self._internal_list:
            raise NodeConfigurationError(
                f"LineNode {self.id!r} entry_list and internal_list must be distinct."
            )
        self._on_receive = (
            cast(
                "ReceiveHandler",
                _require_callback(on_receive, label=f"LineNode {node_id!r} on_receive"),
            )
            if on_receive is not None
            else None
        )

    @property
    def discipline(self) -> LineDiscipline:
        """Configured queue discipline."""
        return self._discipline

    @property
    def descending(self) -> bool:
        """Whether priority ordering is descending."""
        return self._descending

    @property
    def entry_list(self) -> MessageList:
        """Entry list receiving arriving messages."""
        return self._entry_list

    @property
    def internal_list(self) -> MessageList:
        """Internal list holding ordered messages."""
        return self._internal_list

    @property
    def internal_lists(self) -> tuple[MessageList, ...]:
        """Internal list exposed to observers and statistics."""
        return (self._internal_list,)

    def _priority_value(self, message: Message) -> float:
        if self._priority_key is None:  # pragma: no cover - constructor invariant
            raise NodeStateError(f"Line node {self.id!r} has no priority key.")
        raw: object = cast("object", self._priority_key(message))
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise NodeStateError(
                f"LineNode {self.id!r} priority_key must return a finite number, got {raw!r}."
            )
        value = float(raw)
        if not math.isfinite(value):
            raise NodeStateError(
                f"LineNode {self.id!r} priority_key must return a finite number, got {raw!r}."
            )
        return value

    def _insert_priority(self, ctx: NodeContext, internal: MessageList, message: Message) -> None:
        new_key = self._priority_value(message)
        insert_at = len(internal)
        for index, existing in enumerate(internal.messages()):
            existing_key = self._priority_value(existing)
            precedes = new_key > existing_key if self._descending else new_key < existing_key
            if precedes:
                insert_at = index
                break
        internal.insert(insert_at, message, at_time=ctx.now)

    def _scan(self, ctx: NodeContext) -> bool:
        entry = self.entry_list
        if not entry:
            return False
        internal = self.internal_list
        incoming = entry.messages()
        moved = 0
        if self._discipline == "priority" and self._on_receive is None:
            keys: dict[Message, float] = {}
            for message in (*internal.messages(), *incoming):
                keys[message] = self._priority_value(message)
            for message in incoming:
                if ctx.scan_stopped:
                    break
                if message.owner is not entry:
                    continue
                entry.remove(message, at_time=ctx.now)
                new_key = keys[message]
                insert_at = len(internal)
                for index, existing in enumerate(internal.messages()):
                    existing_key = keys[existing]
                    precedes = (
                        new_key > existing_key if self._descending else new_key < existing_key
                    )
                    if precedes:
                        insert_at = index
                        break
                internal.insert(insert_at, message, at_time=ctx.now)
                moved += 1
                if ctx.restart_scan_requested or ctx.scan_stopped:
                    break
            return moved > 0

        for message in incoming:
            if ctx.scan_stopped:
                break
            if message.owner is not entry:
                continue
            entry.remove(message, at_time=ctx.now)
            if self._on_receive is not None:
                self._on_receive(ctx, message)
            if not ctx._was_sent(message):  # pyright: ignore[reportPrivateUsage]
                if self._discipline == "lifo":
                    internal.prepend(message, at_time=ctx.now)
                elif self._discipline == "priority":
                    self._insert_priority(ctx, internal, message)
                else:
                    internal.append(message, at_time=ctx.now)
            moved += 1
            if ctx.restart_scan_requested or ctx.scan_stopped:
                break
        return moved > 0


class GateNode(Node):
    """A stateful gate that holds or passes messages from its entry list.

    When open, a scan removes messages from ``EL_<id>`` in FIFO order and routes
    them to successors; when closed, messages remain queued. An optional
    ``on_route(ctx, message)`` predicate can hold the current and later messages
    by returning ``False``. Scheduled activations run ``on_activate(ctx)`` (for
    example to toggle ``is_open``) and mark the gate for scanning.
    """

    kind = NodeKind.GATE
    _accepts_messages = True
    allow_scheduled_activation = True

    __slots__ = ("_is_open", "_on_activate", "_on_route", "_route_position")

    def __init__(
        self,
        node_id: str,
        *,
        is_open: bool = True,
        entry_list: MessageList | None = None,
        on_route: GateRouteHandler | None = None,
        on_activate: ActivationHandler | None = None,
        position: RoutingPosition = "last",
    ) -> None:
        super().__init__(node_id)
        if type(is_open) is not bool:
            raise NodeConfigurationError(f"GateNode is_open must be a bool, got {is_open!r}.")
        self._is_open = is_open
        self._route_position: RoutingPosition = _coerce_route_position(
            position, label=f"GateNode {node_id!r} position"
        )
        self._entry_list = (
            MessageList(f"EL_{self.id}", kind=ListKind.ENTRY)
            if entry_list is None
            else _require_message_list(entry_list, label=f"GateNode {node_id!r} entry_list")
        )
        self._on_route = (
            cast(
                "GateRouteHandler",
                _require_callback(on_route, label=f"GateNode {node_id!r} on_route"),
            )
            if on_route is not None
            else None
        )
        self._on_activate = (
            cast(
                "ActivationHandler",
                _require_callback(on_activate, label=f"GateNode {node_id!r} on_activate"),
            )
            if on_activate is not None
            else None
        )

    @property
    def entry_list(self) -> MessageList:
        """Entry list holding retained and pending messages."""
        return self._entry_list

    @property
    def is_open(self) -> bool:
        """Whether the gate passes messages on scan."""
        return self._is_open

    @is_open.setter
    def is_open(self, value: bool) -> None:
        if type(value) is not bool:
            raise NodeConfigurationError(
                f"GateNode {self.id!r} is_open must be a bool, got {value!r}."
            )
        self._is_open = value
        if self._network is not None:
            self._network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]

    def open(self) -> None:
        """Open the gate and mark it for scanning."""
        self.is_open = True

    def close(self) -> None:
        """Close the gate, retaining messages already in its entry list."""
        self.is_open = False

    def toggle(self) -> None:
        """Toggle the gate state and mark it for scanning."""
        self.is_open = not self._is_open

    def _scan(self, ctx: NodeContext) -> bool:
        if not self._is_open or not self.entry_list:
            return False
        passed = 0
        for message in self.entry_list.messages():
            if ctx.scan_stopped:
                break
            if message.owner is not self.entry_list:
                continue
            if self._on_route is not None:
                raw: object = self._on_route(ctx, message)
                if raw is False:
                    break
                if raw is not True:
                    raise NodeStateError(
                        f"GateNode {self.id!r} on_route must return a bool, got {raw!r}."
                    )
            self.entry_list.remove(message, at_time=ctx.now)
            ctx.send(message, position=self._route_position)
            passed += 1
            if ctx.restart_scan_requested or ctx.scan_stopped:
                break
        return passed > 0

    def _on_activation(self, ctx: NodeContext) -> None:
        if self._on_activate is not None:
            self._on_activate(ctx)
        self.network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]


class DecisionNode(Node):
    """A routing node with one entry list per predecessor.

    By default each predecessor receives its own entry list: ``EL_<id>`` when
    there is one predecessor, otherwise ``EL_<id>.<predecessor_id>``. Messages
    are selected in ``round_robin`` order across predecessor lists (default), or
    by processing each predecessor list fully in ``fifo`` selection mode. An
    optional ``on_route(ctx, message)`` callback returns target node ids, an
    iterable of ids, or ``None`` for the resolved successors.
    """

    kind = NodeKind.DECISION
    _accepts_messages = True

    __slots__ = (
        "_explicit_entry_list",
        "_explicit_input_lists",
        "_input_lists",
        "_on_route",
        "_route_position",
        "_selection",
    )

    def __init__(
        self,
        node_id: str,
        *,
        selection: DecisionSelection = "round_robin",
        on_route: DecisionRouteHandler | None = None,
        entry_list: MessageList | None = None,
        input_lists: Mapping[str, MessageList] | None = None,
        position: RoutingPosition = "last",
    ) -> None:
        super().__init__(node_id)
        if selection not in ("round_robin", "fifo"):
            raise NodeConfigurationError(
                f"DecisionNode selection must be 'round_robin' or 'fifo', got {selection!r}."
            )
        if entry_list is not None and input_lists is not None:
            raise NodeConfigurationError(
                "DecisionNode accepts either entry_list or input_lists, not both."
            )
        self._selection: DecisionSelection = selection
        self._route_position: RoutingPosition = _coerce_route_position(
            position, label=f"DecisionNode {node_id!r} position"
        )
        self._on_route = (
            cast(
                "DecisionRouteHandler",
                _require_callback(on_route, label=f"DecisionNode {node_id!r} on_route"),
            )
            if on_route is not None
            else None
        )
        self._explicit_entry_list: MessageList | None = (
            None
            if entry_list is None
            else _require_message_list(entry_list, label=f"DecisionNode {node_id!r} entry_list")
        )
        explicit_lists: dict[str, MessageList] = {}
        if input_lists is not None:
            raw_lists: object = cast("object", input_lists)
            if not isinstance(raw_lists, Mapping):
                raise NodeConfigurationError(
                    f"DecisionNode {node_id!r} input_lists must be a mapping."
                )
            mapping = cast("Mapping[object, object]", raw_lists)
            for source_id, message_list in mapping.items():
                if not isinstance(source_id, str):
                    raise NodeConfigurationError(
                        f"DecisionNode {node_id!r} input_lists keys must be source node ids."
                    )
                explicit_lists[source_id] = _require_message_list(
                    message_list, label=f"DecisionNode {node_id!r} input_lists[{source_id!r}]"
                )
        self._explicit_input_lists = explicit_lists
        self._input_lists: dict[str, MessageList] = {}

    @property
    def selection(self) -> DecisionSelection:
        """Configured multi-input selection policy."""
        return self._selection

    @property
    def entry_lists(self) -> tuple[MessageList, ...]:
        """Per-predecessor entry lists in selection order."""
        return tuple(self._input_lists.values())

    @property
    def input_lists(self) -> dict[str, MessageList]:
        """Mapping from predecessor node id to its entry list (copy)."""
        return dict(self._input_lists)

    def entry_list_for(self, source: Node) -> MessageList | None:
        """Return the source-specific entry list for ``source``."""
        return self._input_lists.get(source.id)

    def _configure_predecessors(self, predecessors: tuple[Node, ...]) -> None:
        if self._explicit_entry_list is not None and len(predecessors) != 1:
            raise NodeConfigurationError(
                f"DecisionNode {self.id!r} entry_list requires exactly one predecessor; "
                "use input_lists for multiple predecessors."
            )
        source_ids = [predecessor.id for predecessor in predecessors]
        for source_id in self._explicit_input_lists:
            if source_id not in source_ids:
                source_ids.append(source_id)
        configured: dict[str, MessageList] = {}
        for source_id in source_ids:
            explicit_list = self._explicit_input_lists.get(source_id)
            if explicit_list is not None:
                configured[source_id] = explicit_list
            elif self._explicit_entry_list is not None:
                configured[source_id] = self._explicit_entry_list
            else:
                name = f"EL_{self.id}" if len(source_ids) == 1 else f"EL_{self.id}.{source_id}"
                configured[source_id] = MessageList(name, kind=ListKind.ENTRY)
        self._input_lists = configured
        self._entry_list = next(iter(configured.values())) if len(configured) == 1 else None

    def _route_message(self, ctx: NodeContext, message: Message) -> None:
        if self._on_route is None:
            ctx.send(message, position=self._route_position)
            return
        result: object = self._on_route(ctx, message)
        if result is None:
            ctx.send(message, position=self._route_position)
            return
        if isinstance(result, str):
            ctx.send(message, result, position=self._route_position)
            return
        try:
            targets = tuple(cast("Iterable[object]", result))
        except TypeError as exc:
            raise NodeStateError(
                f"DecisionNode {self.id!r} on_route must return a target id, an iterable "
                f"of target ids, or None; got {result!r}."
            ) from exc
        if not targets or any(not isinstance(target, str) for target in targets):
            raise NodeStateError(
                f"DecisionNode {self.id!r} on_route must return a target id, an iterable "
                f"of target ids, or None; got {result!r}."
            )
        ctx.send(
            message,
            cast("tuple[str, ...]", targets),
            position=self._route_position,
        )

    def _scan(self, ctx: NodeContext) -> bool:
        lists = tuple(self._input_lists.items())
        if not lists:
            return False
        selected: list[tuple[str, Message]] = []
        if self._selection == "fifo":
            for source_id, entry in lists:
                selected.extend((source_id, message) for message in entry.messages())
        else:
            snapshots = {source_id: list(entry.messages()) for source_id, entry in lists}
            while any(snapshots.values()):
                for source_id, _entry in lists:
                    queue = snapshots[source_id]
                    if queue:
                        selected.append((source_id, queue.pop(0)))
        processed = 0
        for source_id, message in selected:
            if ctx.scan_stopped:
                break
            entry = self._input_lists[source_id]
            if message.owner is not entry:
                continue
            entry.remove(message, at_time=ctx.now)
            self._route_message(ctx, message)
            processed += 1
            if ctx.restart_scan_requested or ctx.scan_stopped:
                break
        return processed > 0


class AutonomousNode(Node):
    """A node that runs its hook only when explicitly scheduled."""

    kind = NodeKind.AUTONOMOUS
    allow_scheduled_activation = True

    __slots__ = ("_on_activate",)

    def __init__(self, node_id: str, *, on_activate: ActivationHandler | None = None) -> None:
        super().__init__(node_id)
        self._on_activate = (
            cast("ActivationHandler", _require_callback(on_activate, label="on_activate"))
            if on_activate is not None
            else None
        )

    def _on_activation(self, ctx: NodeContext) -> None:
        if self._on_activate is not None:
            self._on_activate(ctx)


class ExitNode(Node):
    """A node that processes and destroys arriving messages.

    An optional ``on_receive`` hook runs after the message is removed from the
    entry list. If the hook does not route the message (or a new message) with
    :meth:`NodeContext.send`, the current message is destroyed.
    """

    kind = NodeKind.EXIT
    _accepts_messages = True

    __slots__ = ("_on_receive",)

    def __init__(
        self,
        node_id: str,
        *,
        on_receive: ReceiveHandler | None = None,
        entry_list: MessageList | None = None,
    ) -> None:
        super().__init__(node_id)
        self._entry_list = (
            MessageList(f"EL_{self.id}", kind=ListKind.ENTRY)
            if entry_list is None
            else _require_message_list(entry_list, label=f"ExitNode {node_id!r} entry_list")
        )
        self._on_receive = (
            cast("ReceiveHandler", _require_callback(on_receive, label="on_receive"))
            if on_receive is not None
            else None
        )

    @property
    def entry_list(self) -> MessageList:
        """Entry list holding messages waiting for exit processing."""
        return self._entry_list

    def _scan(self, ctx: NodeContext) -> bool:
        processed = 0
        for message in self.entry_list.messages():
            if ctx.scan_stopped:
                break
            if message.owner is not self.entry_list:
                continue
            self.entry_list.remove(message, at_time=ctx.now)
            if self._on_receive is not None:
                self._on_receive(ctx, message)
            self.network._publish(  # pyright: ignore[reportPrivateUsage]
                ExitEvent(
                    node_id=self.id,
                    time=ctx.now,
                    message_id=message.id,
                    message_type=message.message_type,
                    root_id=message.root_id,
                    created_at=message.created_at,
                    sojourn_time=ctx.now - message.created_at,
                )
            )
            processed += 1
            if ctx.restart_scan_requested or ctx.scan_stopped:
                break
        return processed > 0


class GeneralNode(Node):
    """A user-programmed node activated during scans and scheduled events.

    General nodes have no implicit lists. Explicit ``entry_list`` and/or
    ``internal_list`` objects may be supplied, including lists shared with other
    nodes; no list is ever inferred from successors or node types. The optional
    ``on_scan(ctx)`` hook runs when the node is marked dirty; returning ``True``
    requests another scan of the same node. The optional ``on_activate(ctx)``
    hook runs on scheduled activation, after which the node is marked for scan.
    """

    kind = NodeKind.GENERAL
    allow_scheduled_activation = True

    __slots__ = ("_internal_list", "_on_activate", "_on_scan")

    def __init__(
        self,
        node_id: str,
        *,
        entry_list: MessageList | None = None,
        internal_list: MessageList | None = None,
        on_scan: GeneralScanHandler | None = None,
        on_activate: ActivationHandler | None = None,
    ) -> None:
        super().__init__(
            node_id,
            entry_list=(
                None
                if entry_list is None
                else _require_message_list(entry_list, label=f"GeneralNode {node_id!r} entry_list")
            ),
        )
        self._internal_list = (
            None
            if internal_list is None
            else _require_message_list(
                internal_list, label=f"GeneralNode {node_id!r} internal_list"
            )
        )
        if self._entry_list is not None and self._entry_list is self._internal_list:
            raise NodeConfigurationError(
                f"GeneralNode {self.id!r} entry_list and internal_list must be distinct."
            )
        self._on_scan = (
            cast(
                "GeneralScanHandler",
                _require_callback(on_scan, label=f"GeneralNode {node_id!r} on_scan"),
            )
            if on_scan is not None
            else None
        )
        self._on_activate = (
            cast(
                "ActivationHandler",
                _require_callback(on_activate, label=f"GeneralNode {node_id!r} on_activate"),
            )
            if on_activate is not None
            else None
        )

    @property
    def accepts_messages(self) -> bool:
        """Whether an explicit entry list was configured."""
        return self._entry_list is not None

    @property
    def internal_list(self) -> MessageList | None:
        """Explicit internal list, or ``None`` when not configured."""
        return self._internal_list

    @property
    def internal_lists(self) -> tuple[MessageList, ...]:
        """Explicit internal list exposed to observers and statistics."""
        return () if self._internal_list is None else (self._internal_list,)

    def _scan(self, ctx: NodeContext) -> bool:
        if self._on_scan is None:
            return False
        result: object = self._on_scan(ctx)
        if result is not None and result is not True and result is not False:
            raise NodeStateError(
                f"GeneralNode {self.id!r} on_scan must return bool or None, got {result!r}."
            )
        if ctx.restart_scan_requested:
            self.network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]
            return True
        if ctx.scan_stopped:
            return False
        if result is True:
            self.network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]
            return True
        return False

    def _on_activation(self, ctx: NodeContext) -> None:
        if self._on_activate is not None:
            self._on_activate(ctx)
        self.network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]


class ResourceNode(Node):
    """A resource with finite capacity, an entry queue, and an internal list.

    Pending requests wait in ``EL_<id>``. During a network scan, requests are
    admitted in FIFO order while capacity remains. Each admitted message uses one
    unit of capacity for its service time (``STAY``), occupies ``IL_<id>``, and
    has a deterministic departure event. Departure releases capacity, marks the
    resource for rescanning, and routes the message to its successors.

    ``service_time`` may be a fixed non-negative duration or a callable receiving
    ``(context, message)`` and returning a non-negative finite duration.
    """

    kind = NodeKind.RESOURCE
    _accepts_messages = True

    __slots__ = (
        "_allocations",
        "_capacity",
        "_held_allocations",
        "_in_use",
        "_internal_list",
        "_on_release",
        "_route_position",
        "_service_time",
    )

    def __init__(
        self,
        node_id: str,
        *,
        capacity: float = 1.0,
        service_time: ServiceTimeSource = 0.0,
        entry_list: MessageList | None = None,
        internal_list: MessageList | None = None,
        position: RoutingPosition = "last",
        on_release: ReleaseHandler | None = None,
    ) -> None:
        super().__init__(node_id)
        self._capacity = _coerce_capacity(capacity)
        self._route_position: RoutingPosition = _coerce_route_position(
            position, label=f"ResourceNode {node_id!r} position"
        )
        if callable(service_time):
            self._service_time: ServiceTimeSource = cast(
                "Callable[[NodeContext, Message], float]",
                _require_callback(service_time, label="service_time"),
            )
        else:
            self._service_time = _coerce_fixed_duration(service_time, label="service_time")
        self._on_release = (
            cast(
                "ReleaseHandler",
                _require_callback(on_release, label=f"ResourceNode {node_id!r} on_release"),
            )
            if on_release is not None
            else None
        )
        self._entry_list = (
            MessageList(f"EL_{self.id}", kind=ListKind.ENTRY)
            if entry_list is None
            else _require_message_list(entry_list, label=f"ResourceNode {node_id!r} entry_list")
        )
        self._internal_list = (
            MessageList(f"IL_{self.id}", kind=ListKind.INTERNAL)
            if internal_list is None
            else _require_message_list(
                internal_list, label=f"ResourceNode {node_id!r} internal_list"
            )
        )
        if self._entry_list is self._internal_list:
            raise NodeConfigurationError(
                f"ResourceNode {self.id!r} entry_list and internal_list must be distinct."
            )
        self._allocations: dict[Message, _ActiveAllocation] = {}
        self._held_allocations: list[_HeldAllocation] = []
        self._in_use = 0.0

    @property
    def capacity(self) -> float:
        """Total resource capacity."""
        return self._capacity

    @capacity.setter
    def capacity(self, value: float) -> None:
        self.set_capacity(value)

    def set_capacity(self, value: float) -> None:
        """Update resource capacity, preserving active allocations.

        Increasing capacity marks the resource dirty so queued requests can be
        admitted; decreasing it prevents new admissions until capacity frees.
        A ``ResourceCapacityEvent`` is published when the runtime is attached.
        """
        new_capacity = _coerce_capacity(value)
        old_capacity = self._capacity
        if new_capacity == old_capacity:
            return
        self._capacity = new_capacity
        if self._network is None:
            return
        self._network._publish(  # pyright: ignore[reportPrivateUsage]
            ResourceCapacityEvent(
                node_id=self.id,
                time=self._network.now,
                old_capacity=old_capacity,
                new_capacity=new_capacity,
                in_use=self._in_use,
                available=self.available,
            )
        )
        self._network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]

    @property
    def in_use(self) -> float:
        """Capacity currently allocated to admitted messages."""
        return self._in_use

    @property
    def available(self) -> float:
        """Unallocated capacity."""
        return max(0.0, self._capacity - self._in_use)

    @property
    def entry_list(self) -> MessageList:
        """FIFO list of messages waiting for capacity."""
        return self._entry_list

    @property
    def internal_list(self) -> MessageList:
        """FIFO list of currently admitted messages."""
        return self._internal_list

    @property
    def internal_lists(self) -> tuple[MessageList, ...]:
        """Internal list exposed to observers and statistics."""
        return (self._internal_list,)

    @property
    def allocations(self) -> tuple[Allocation, ...]:
        """Snapshots of active allocations in admission order."""
        return tuple(
            Allocation(
                message_id=active.message.id,
                amount=active.amount,
                admitted_at=active.admitted_at,
                departure_at=active.departure_at,
            )
            for active in self._allocations.values()
        )

    @property
    def held_allocations(self) -> tuple[HeldAllocation, ...]:
        """Snapshots of capacity retained after service completion."""
        return tuple(
            HeldAllocation(
                message_id=held.message_id,
                amount=held.amount,
                admitted_at=held.admitted_at,
                scheduled_departure_at=held.scheduled_departure_at,
                held_at=held.held_at,
            )
            for held in self._held_allocations
        )

    @property
    def held_in_use(self) -> float:
        """Capacity retained by held allocations after service completion."""
        return sum(held.amount for held in self._held_allocations)

    def release_held(self, amount: float = 1.0) -> float:
        """Release ``amount`` of retained capacity and return the freed amount.

        Held allocations are released in FIFO order as whole allocations (unit
        allocations in this milestone). ``amount`` must equal the sum of a
        non-empty prefix of held allocations; partial release of one held
        allocation raises ``NodeStateError``. A ``ResourceEvent`` of kind
        ``departed`` is published for each released allocation when attached to
        a runtime, and the resource is marked dirty so queued requests can be
        admitted.
        """
        requested = _coerce_release_amount(amount)
        available = self.held_in_use
        if requested > available + _EPSILON:
            raise NodeStateError(
                f"Resource {self.id!r} has {available} held capacity; cannot release {requested}."
            )
        release_count = 0
        covered = 0.0
        for held in self._held_allocations:
            if covered >= requested - _EPSILON:
                break
            if covered + held.amount > requested + _EPSILON:
                raise NodeStateError(
                    f"Resource {self.id!r} cannot partially release a held allocation "
                    f"of {held.amount}; release whole held allocations."
                )
            covered += held.amount
            release_count += 1
        if covered < requested - _EPSILON:  # pragma: no cover - covered by availability check
            raise NodeStateError(
                f"Resource {self.id!r} has insufficient held capacity for {requested}."
            )
        released = 0.0
        network = self._network
        now = 0.0 if network is None else network.now
        for _ in range(release_count):
            held = self._held_allocations.pop(0)
            released += held.amount
            self._in_use -= held.amount
            if self._in_use < _EPSILON:
                self._in_use = 0.0
            if network is not None:
                network._publish(  # pyright: ignore[reportPrivateUsage]
                    ResourceEvent(
                        kind=ResourceEventKind.DEPARTED,
                        node_id=self.id,
                        time=now,
                        message_id=held.message_id,
                        amount=held.amount,
                        capacity=self._capacity,
                        in_use=self._in_use,
                        available=self.available,
                        admitted_at=held.admitted_at,
                        departure_at=now,
                    )
                )
        if network is not None:
            network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]
        return released

    def _scan(self, ctx: NodeContext) -> bool:
        admitted = 0
        while True:
            message = self.entry_list.first
            if message is None:
                break
            if self._in_use + 1.0 > self._capacity:
                break
            stay = self._resolve_stay(ctx, message)
            departure_time = coerce_time(ctx.now + stay, name="departure time")
            self.entry_list.remove(message, at_time=ctx.now)
            self.internal_list.append(message, at_time=ctx.now)
            allocation = _ActiveAllocation(
                message=message,
                amount=1.0,
                admitted_at=ctx.now,
                departure_at=departure_time,
            )
            self._allocations[message] = allocation
            self._in_use += allocation.amount
            self._schedule_departure(ctx, allocation)
            self.network._publish(  # pyright: ignore[reportPrivateUsage]
                ResourceEvent(
                    kind=ResourceEventKind.ADMITTED,
                    node_id=self.id,
                    time=ctx.now,
                    message_id=message.id,
                    amount=allocation.amount,
                    capacity=self._capacity,
                    in_use=self._in_use,
                    available=self.available,
                    admitted_at=allocation.admitted_at,
                    departure_at=allocation.departure_at,
                )
            )
            admitted += 1
            if ctx.restart_scan_requested or ctx.scan_stopped:
                break
        return admitted > 0

    def _resolve_stay(self, ctx: NodeContext, message: Message) -> float:
        if callable(self._service_time):
            raw: object = self._service_time(ctx, message)
            return coerce_time(raw, name="service_time")
        return self._service_time

    def _schedule_departure(self, ctx: NodeContext, allocation: _ActiveAllocation) -> None:
        def depart() -> None:
            self.network._mark_dirty(self)  # pyright: ignore[reportPrivateUsage]
            self._handle_departure(allocation)

        allocation.handle = ctx.network.scheduler.schedule(
            allocation.departure_at,
            depart,
            label=f"departure:{self.id}:{allocation.message.id}",
        )

    def _handle_departure(self, allocation: _ActiveAllocation) -> None:
        current = self._allocations.get(allocation.message)
        if current is not allocation:
            raise NodeStateError(
                f"Departure fired for an inactive allocation of message "
                f"{allocation.message.id} on resource {self.id!r}."
            )
        now = self.network.now
        message = allocation.message
        self.internal_list.remove(message, at_time=now)
        ctx = NodeContext(self.network, self, release_context=True)
        if self._on_release is not None:
            self._on_release(ctx, message)
        held = ctx._release_held  # pyright: ignore[reportPrivateUsage]
        del self._allocations[message]
        if held:
            self._held_allocations.append(
                _HeldAllocation(
                    message_id=message.id,
                    amount=allocation.amount,
                    admitted_at=allocation.admitted_at,
                    scheduled_departure_at=allocation.departure_at,
                    held_at=now,
                )
            )
        else:
            self._in_use -= allocation.amount
            if self._in_use < _EPSILON:
                self._in_use = 0.0
            self.network._publish(  # pyright: ignore[reportPrivateUsage]
                ResourceEvent(
                    kind=ResourceEventKind.DEPARTED,
                    node_id=self.id,
                    time=now,
                    message_id=message.id,
                    amount=allocation.amount,
                    capacity=self._capacity,
                    in_use=self._in_use,
                    available=self.available,
                    admitted_at=allocation.admitted_at,
                    departure_at=now,
                )
            )
        if self._on_release is None or not ctx._was_sent(message):  # pyright: ignore[reportPrivateUsage]
            ctx.send(message, position=self._route_position)
