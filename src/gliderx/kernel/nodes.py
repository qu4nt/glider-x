"""Core node runtimes: Input, Resource, Exit, and Autonomous.

Node objects are defined before they are attached to a :class:`NetworkRuntime`.
The network binds nodes, resolves successors, and supplies a :class:`NodeContext`
to hooks. Hooks can create and route messages, schedule activations, and inspect
simulation time without touching scheduler internals.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, cast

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
)
from gliderx.kernel.observers import ExitEvent, ResourceEvent, ResourceEventKind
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


@dataclass(frozen=True, slots=True)
class Allocation:
    """Immutable snapshot of an active resource allocation."""

    message_id: MessageId
    amount: float
    admitted_at: float
    departure_at: float


@dataclass(slots=True)
class _ActiveAllocation:
    message: Message
    amount: float
    admitted_at: float
    departure_at: float
    handle: EventHandle | None = None


class Node:
    """Base class for core node runtimes."""

    kind: ClassVar[NodeKind]
    accepts_messages: ClassVar[bool] = False
    allow_scheduled_activation: ClassVar[bool] = False

    __slots__ = ("_entry_list", "_id", "_network")

    def __init__(self, node_id: str, *, entry_list: MessageList | None = None) -> None:
        self._id = _validate_node_id(node_id)
        self._network: NetworkRuntime | None = None
        self._entry_list = entry_list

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
        """The node's entry list, or ``None`` when it does not accept messages."""
        return self._entry_list

    @property
    def successors(self) -> tuple[Node, ...]:
        """Successor nodes resolved by the attached network."""
        return self.network.successors(self.id)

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

    __slots__ = ("_network", "_node")

    def __init__(self, network: NetworkRuntime, node: Node) -> None:
        self._network = network
        self._node = node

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

    def create(self, message_type: str, payload: Mapping[str, object] | None = None) -> Message:
        """Create a message at the current simulation time."""
        return self._network.messages.create(message_type, payload, created_at=self._network.now)

    def send(
        self,
        message: Message,
        targets: str | Iterable[str] | None = None,
    ) -> tuple[Message, ...]:
        """Route ``message`` from the current node.

        ``targets=None`` uses the node's resolved successors. A string or
        iterable names explicit destination nodes. With multiple destinations,
        independent copies are created through the network's message factory and
        delivered to every destination; the input message is not delivered
        itself. The returned tuple contains the delivered message objects.
        """
        return self._network._route(self._node, message, targets)  # pyright: ignore[reportPrivateUsage]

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
        scheduled activation (Input and Autonomous) are valid targets.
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
    accepts_messages = True

    __slots__ = ("_on_receive",)

    def __init__(self, node_id: str, *, on_receive: ReceiveHandler | None = None) -> None:
        super().__init__(node_id)
        self._entry_list = MessageList(f"EL_{self.id}", kind=ListKind.ENTRY)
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
        return processed > 0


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
    accepts_messages = True

    __slots__ = (
        "_allocations",
        "_capacity",
        "_in_use",
        "_internal_list",
        "_service_time",
    )

    def __init__(
        self,
        node_id: str,
        *,
        capacity: float = 1.0,
        service_time: ServiceTimeSource = 0.0,
    ) -> None:
        super().__init__(node_id)
        self._capacity = _coerce_capacity(capacity)
        if callable(service_time):
            self._service_time: ServiceTimeSource = cast(
                "Callable[[NodeContext, Message], float]",
                _require_callback(service_time, label="service_time"),
            )
        else:
            self._service_time = _coerce_fixed_duration(service_time, label="service_time")
        self._entry_list = MessageList(f"EL_{self.id}", kind=ListKind.ENTRY)
        self._internal_list = MessageList(f"IL_{self.id}", kind=ListKind.INTERNAL)
        self._allocations: dict[Message, _ActiveAllocation] = {}
        self._in_use = 0.0

    @property
    def capacity(self) -> float:
        """Total resource capacity."""
        return self._capacity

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
        self.internal_list.remove(allocation.message, at_time=now)
        del self._allocations[allocation.message]
        self._in_use -= allocation.amount
        if self._in_use < _EPSILON:
            self._in_use = 0.0
        self.network._publish(  # pyright: ignore[reportPrivateUsage]
            ResourceEvent(
                kind=ResourceEventKind.DEPARTED,
                node_id=self.id,
                time=now,
                message_id=allocation.message.id,
                amount=allocation.amount,
                capacity=self._capacity,
                in_use=self._in_use,
                available=self.available,
                admitted_at=allocation.admitted_at,
                departure_at=now,
            )
        )
        ctx = NodeContext(self.network, self)
        ctx.send(allocation.message)
