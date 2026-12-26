"""Network runtime that binds nodes, routing, and the deterministic scheduler."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence

from gliderx.kernel.clock import SimulationClock, coerce_time
from gliderx.kernel.errors import (
    InvalidTimeError,
    MessageOwnershipError,
    NodeConfigurationError,
    NodeStateError,
    RoutingError,
)
from gliderx.kernel.messages import (
    ListEvent,
    ListEventKind,
    Message,
    MessageFactory,
    MessageList,
    RoutingPosition,
)
from gliderx.kernel.nodes import InputNode, Node, NodeContext
from gliderx.kernel.observers import Observation, Observer, ObserverHub
from gliderx.kernel.reaction import ReactionGuard, ReactionResult
from gliderx.kernel.scheduler import EventHandle, Scheduler
from gliderx.kernel.trace import TraceCallback
from gliderx.spec.model import MessageSpec

type ConnectionTargets = str | Iterable[str]
type ConnectionMap = Mapping[str, ConnectionTargets]


def _coerce_routing_position(value: object) -> RoutingPosition:
    if value == "first":
        return "first"
    if value == "last":
        return "last"
    raise RoutingError(f"Routing position must be 'first' or 'last', got {value!r}.")


def _normalize_connections(
    connections: ConnectionMap, nodes_by_id: dict[str, Node]
) -> dict[str, tuple[str, ...]]:
    normalized: dict[str, tuple[str, ...]] = {}
    for source, raw_targets in connections.items():
        if source not in nodes_by_id:
            raise NodeConfigurationError(
                f"Connection source {source!r} does not name a node in the network."
            )
        targets = (raw_targets,) if isinstance(raw_targets, str) else tuple(raw_targets)
        seen: set[str] = set()
        for target in targets:
            if target not in nodes_by_id:
                raise NodeConfigurationError(
                    f"Connection from {source!r} references unknown node {target!r}."
                )
            if target in seen:
                raise NodeConfigurationError(
                    f"Connection from {source!r} lists target {target!r} more than once."
                )
            seen.add(target)
        normalized[source] = targets
    return normalized


class NetworkRuntime:
    """A deterministic network of core nodes, messages, and scheduled events.

    Nodes supplied in declaration order receive default sequence successors: a
    node without an explicit entry in ``connections`` points to the next node in
    the sequence. An explicit entry overrides this for that source; an explicit
    empty collection removes successors.

    The runtime owns a :class:`Scheduler` and a :class:`MessageFactory` for one
    run. Delivery appends a message to the destination's entry list (or the
    source-specific entry list for Decision nodes) and marks the node for
    scanning. Explicitly shared message lists mark every consumer list node on
    entry. The scheduler's reaction phase scans marked nodes to a fixed point
    after every event batch.
    """

    __slots__ = (
        "_clock",
        "_dirty",
        "_event_batch",
        "_factory",
        "_hub",
        "_list_consumers",
        "_lists",
        "_lists_by_name",
        "_node_order",
        "_nodes_by_id",
        "_once_seen",
        "_pending_activations",
        "_predecessors",
        "_reaction_pass",
        "_reaction_phase_done",
        "_scan_counts",
        "_scheduler",
        "_stopped",
        "_successors",
    )

    def __init__(
        self,
        *,
        nodes: Sequence[Node],
        messages: Iterable[MessageSpec] = (),
        connections: ConnectionMap | None = None,
        clock: SimulationClock | None = None,
        reaction_guard: ReactionGuard | None = None,
        trace: TraceCallback | None = None,
        observers: Iterable[Observer] = (),
    ) -> None:
        node_order = tuple(nodes)
        if not node_order:
            raise NodeConfigurationError("A network requires at least one node.")

        nodes_by_id: dict[str, Node] = {}
        for node in node_order:
            if node.id in nodes_by_id:
                raise NodeConfigurationError(
                    f"Node id {node.id!r} is declared more than once in the network."
                )
            if node.is_attached:
                raise NodeConfigurationError(
                    f"Node {node.id!r} is already attached to a network and cannot be reused."
                )
            nodes_by_id[node.id] = node

        explicit = {} if connections is None else _normalize_connections(connections, nodes_by_id)
        factory = MessageFactory(messages)
        registered_types = factory.schemas()
        for node in node_order:
            if (
                isinstance(node, InputNode)
                and node.message_type is not None
                and node.message_type not in registered_types
            ):
                raise NodeConfigurationError(
                    f"Input node {node.id!r} uses unregistered message type {node.message_type!r}."
                )

        successors: dict[str, tuple[Node, ...]] = {}
        for index, node in enumerate(node_order):
            if node.id in explicit:
                target_ids = explicit[node.id]
            elif index + 1 < len(node_order):
                target_ids = (node_order[index + 1].id,)
            else:
                target_ids = ()
            successors[node.id] = tuple(nodes_by_id[target] for target in target_ids)

        predecessor_lists: dict[str, list[Node]] = {node.id: [] for node in node_order}
        for source in node_order:
            for target in successors[source.id]:
                predecessor_lists[target.id].append(source)
        predecessors: dict[str, tuple[Node, ...]] = {
            node_id: tuple(sources) for node_id, sources in predecessor_lists.items()
        }

        self._clock = clock if clock is not None else SimulationClock()
        self._factory = factory
        self._node_order = node_order
        self._nodes_by_id = nodes_by_id
        self._successors = successors
        self._predecessors = predecessors
        self._dirty: dict[str, None] = {}
        self._stopped = False
        self._hub = ObserverHub(observers)
        self._scheduler = Scheduler(
            clock=self._clock,
            reaction=self._reaction_step,
            reaction_guard=reaction_guard,
            trace=trace,
        )
        self._pending_activations: dict[str, list[EventHandle]] = {}
        self._event_batch = -1
        self._once_seen: set[tuple[str, str]] = set()
        self._scan_counts: dict[str, int] = {}
        self._reaction_pass = 0
        self._reaction_phase_done = True
        for node in node_order:
            node._configure_predecessors(  # pyright: ignore[reportPrivateUsage]
                predecessors[node.id]
            )

        unique_lists: dict[MessageList, None] = {}
        list_consumers: dict[MessageList, list[Node]] = {}
        for node in node_order:
            for message_list in node.entry_lists:
                unique_lists[message_list] = None
                consumers = list_consumers.setdefault(message_list, [])
                if node not in consumers:
                    consumers.append(node)
            for message_list in node.internal_lists:
                unique_lists[message_list] = None
        lists_by_name: dict[str, MessageList] = {}
        for message_list in unique_lists:
            existing = lists_by_name.get(message_list.name)
            if existing is not None and existing is not message_list:
                raise NodeConfigurationError(
                    f"Message list name {message_list.name!r} is used by more than one "
                    "MessageList object; share the same MessageList explicitly."
                )
            lists_by_name[message_list.name] = message_list
        self._lists = tuple(unique_lists)
        self._lists_by_name = lists_by_name
        self._list_consumers = {
            message_list: tuple(consumers) for message_list, consumers in list_consumers.items()
        }
        for node in node_order:
            node._bind(self)  # pyright: ignore[reportPrivateUsage]
        for message_list in unique_lists:
            message_list.add_listener(self._make_list_listener(message_list))

    @property
    def scheduler(self) -> Scheduler:
        """The scheduler executing this network."""
        return self._scheduler

    @property
    def messages(self) -> MessageFactory:
        """The message factory owning identities for this run."""
        return self._factory

    @property
    def lists(self) -> tuple[MessageList, ...]:
        """Unique message lists attached to nodes, in registration order."""
        return self._lists

    def get_list(self, name: str) -> MessageList:
        """Look up a message list by name, raising ``KeyError`` when absent."""
        try:
            return self._lists_by_name[name]
        except KeyError as exc:
            raise KeyError(f"Unknown message list {name!r}.") from exc

    def _make_list_listener(self, message_list: MessageList) -> Callable[[ListEvent], None]:
        consumers = self._list_consumers.get(message_list, ())

        def listen(event: ListEvent) -> None:
            self._hub.publish(event)
            if event.kind is ListEventKind.ENTERED:
                for consumer in consumers:
                    self._dirty[consumer.id] = None

        return listen

    @property
    def clock(self) -> SimulationClock:
        """The network's simulation clock."""
        return self._clock

    @property
    def now(self) -> float:
        """Current simulation time."""
        return self._clock.now

    @property
    def nodes(self) -> tuple[Node, ...]:
        """Nodes in declaration order."""
        return self._node_order

    @property
    def reaction_pass(self) -> int:
        """1-based scan pass within the current event batch (0 before scanning)."""
        self._ensure_event_state()
        return self._reaction_pass

    @property
    def observers(self) -> tuple[Observer, ...]:
        """Registered observers in dispatch order."""
        return self._hub.observers

    def add_observer(self, observer: Observer) -> None:
        """Register an observer after network construction."""
        self._hub.add_observer(observer)

    def remove_observer(self, observer: Observer) -> None:
        """Unregister an observer."""
        self._hub.remove_observer(observer)

    def get_node(self, node_id: str) -> Node:
        """Look up a node by id and return it.

        Raises:
            KeyError: If no node has that identifier.
        """
        try:
            return self._nodes_by_id[node_id]
        except KeyError as exc:
            raise KeyError(f"Unknown node {node_id!r}.") from exc

    def successors(self, node_id: str) -> tuple[Node, ...]:
        """Resolved successors of a node, including default sequence successors."""
        return self._successors[self.get_node(node_id).id]

    def predecessors(self, node_id: str) -> tuple[Node, ...]:
        """Resolved predecessor nodes in declaration order."""
        return self._predecessors[self.get_node(node_id).id]

    def schedule_activation(
        self,
        node_id: str,
        at: float = 0.0,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule a direct node activation at absolute time ``at``.

        Only nodes that allow scheduled activation (Input, Gate, General, and
        Autonomous) are accepted. Line, Decision, Resource, and Exit nodes
        operate through message arrivals and scans instead. Pending activation
        handles are tracked for :meth:`deactivate`.
        """
        self._require_schedulable(node_id)
        event_label = f"activate:{node_id}" if label is None else label
        holder, action = self._activation_action(node_id)
        handle = self._scheduler.schedule(
            at,
            action,
            priority=priority,
            label=event_label,
        )
        holder.append(handle)
        self._pending_activations.setdefault(node_id, []).append(handle)
        return handle

    def schedule_activation_after(
        self,
        delay: float,
        node_id: str,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule a direct node activation ``delay`` units from the clock now."""
        self._require_schedulable(node_id)
        event_label = f"activate:{node_id}" if label is None else label
        holder, action = self._activation_action(node_id)
        handle = self._scheduler.schedule_after(
            delay,
            action,
            priority=priority,
            label=event_label,
        )
        holder.append(handle)
        self._pending_activations.setdefault(node_id, []).append(handle)
        return handle

    def _activation_action(self, node_id: str) -> tuple[list[EventHandle], Callable[[], None]]:
        holder: list[EventHandle] = []

        def action() -> None:
            if holder:
                self._remove_pending_activation(node_id, holder[0])
            self._activate(node_id)

        return holder, action

    def _remove_pending_activation(self, node_id: str, handle: EventHandle) -> None:
        handles = self._pending_activations.get(node_id)
        if handles is None:
            return
        try:
            handles.remove(handle)
        except ValueError:
            return
        if not handles:
            self._pending_activations.pop(node_id, None)

    def deactivate(self, node_id: str) -> int:
        """Cancel all pending direct activations for ``node_id`` (legacy ``DEACT``).

        Returns the number of events cancelled. Nodes remain attached and can
        still scan and receive messages; future activations may be scheduled.
        """
        if node_id not in self._nodes_by_id:
            raise NodeConfigurationError(f"Unknown node {node_id!r}.")
        handles = self._pending_activations.pop(node_id, [])
        cancelled = 0
        for handle in handles:
            if handle.cancel():
                cancelled += 1
        return cancelled

    def activate_now(self, node_id: str) -> None:
        """Activate a schedulable node immediately in the current event batch.

        The activation hook runs synchronously. Unlike :meth:`schedule_activation`
        this does not create a future event; hooks that change scan state mark
        their node dirty for the reaction phase.
        """
        self._require_schedulable(node_id)
        self._ensure_event_state()
        self._activate(node_id)

    def _ensure_event_state(self) -> None:
        batch = self._scheduler.batch_count
        if batch != self._event_batch:
            self._event_batch = batch
            self._once_seen.clear()
            self._scan_counts.clear()
            self._reaction_pass = 0
            self._reaction_phase_done = True

    def _once_per_event(self, node_id: str, token: str) -> bool:
        self._ensure_event_state()
        key = (node_id, token)
        if key in self._once_seen:
            return False
        self._once_seen.add(key)
        return True

    @property
    def stopped(self) -> bool:
        """Whether simulation has been stopped through :meth:`stop`."""
        return self._stopped

    def stop(self) -> None:
        """Request an orderly stop after the current event batch and reaction phase.

        The method is idempotent. A stopped runtime processes no further batches;
        scheduled events remain pending in its scheduler but are not executed by
        :meth:`run`.
        """
        self._stopped = True

    def step(self) -> bool:
        """Process the next event batch and its reaction phase.

        Returns ``False`` when no pending event remains or the network has been
        stopped.
        """
        if self._stopped:
            return False
        return self._scheduler.step()

    def run(self, until: float | None = None) -> int:
        """Run batches up to ``until`` (inclusive), until no event remains, or until stopped."""
        if self._stopped:
            return 0
        limit = coerce_time(until, name="until") if until is not None else None
        if limit is not None and limit < self._clock.now:
            raise InvalidTimeError(
                f"Cannot run until {limit}; the simulation clock is already at {self._clock.now}."
            )
        batches = 0
        while not self._stopped:
            next_time = self._scheduler.peek_time()
            if next_time is None or (limit is not None and next_time > limit):
                break
            if not self.step():
                break
            batches += 1
        return batches

    def _require_schedulable(self, node_id: str) -> None:
        node = self._nodes_by_id.get(node_id)
        if node is None:
            raise NodeConfigurationError(f"Unknown node {node_id!r}.")
        if not node.allow_scheduled_activation:
            raise NodeStateError(
                f"Node {node_id!r} ({node.kind.value}) cannot be activated by a "
                "scheduled event; it is driven by message arrivals and scans."
            )

    def _activate(self, node_id: str) -> None:
        self._ensure_event_state()
        node = self._nodes_by_id[node_id]
        node._on_activation(NodeContext(self, node))  # pyright: ignore[reportPrivateUsage]

    def _route(
        self,
        source: Node,
        message: Message,
        targets: str | Iterable[str] | None,
        *,
        position: RoutingPosition = "last",
    ) -> tuple[Message, ...]:
        resolved_position = _coerce_routing_position(position)
        if targets is None:
            target_nodes = self._successors[source.id]
        elif isinstance(targets, str):
            target_nodes = (self._route_target(source, targets),)
        else:
            target_ids = tuple(targets)
            if not target_ids:
                raise RoutingError(f"Node {source.id!r} was given an empty set of routing targets.")
            target_nodes = tuple(self._route_target(source, target_id) for target_id in target_ids)

        if not target_nodes:
            raise RoutingError(
                f"Node {source.id!r} has no successor or routing target for message {message.id}."
            )

        seen: set[str] = set()
        target_lists: dict[str, MessageList] = {}
        for target in target_nodes:
            if target.id in seen:
                raise RoutingError(
                    f"Node {source.id!r} routing targets include {target.id!r} more than once."
                )
            seen.add(target.id)
            entry_list = target.entry_list_for(source)
            if not target.accepts_messages or entry_list is None:
                raise RoutingError(
                    f"Node {target.id!r} ({target.kind.value}) cannot receive messages "
                    f"from node {source.id!r}."
                )
            target_lists[target.id] = entry_list

        owner = message.owner
        if owner is not None:
            raise MessageOwnershipError(
                f"Message {message.id} is still owned by list {owner.name!r}; "
                "remove it from the list before sending."
            )

        if len(target_nodes) == 1:
            delivered = (message,)
        else:
            delivered = tuple(
                self._factory.copy(message, created_at=self._clock.now) for _ in target_nodes
            )

        time = self._clock.now
        for target, item in zip(target_nodes, delivered, strict=True):
            entry_list = target_lists[target.id]
            if resolved_position == "first":
                entry_list.prepend(item, at_time=time)
            else:
                entry_list.append(item, at_time=time)
            self._dirty[target.id] = None
        return delivered

    def _route_target(self, source: Node, node_id: str) -> Node:
        target = self._nodes_by_id.get(node_id)
        if target is None:
            raise RoutingError(f"Node {source.id!r} cannot route to unknown node {node_id!r}.")
        return target

    def _mark_dirty(self, node: Node) -> None:
        self._dirty[node.id] = None

    def _publish(self, event: Observation) -> None:
        self._hub.publish(event)

    def _reaction_step(self) -> ReactionResult:
        self._ensure_event_state()
        if self._reaction_phase_done:
            self._reaction_pass = 0
            self._reaction_phase_done = False
        if not self._dirty:
            self._reaction_phase_done = True
            return ReactionResult(False)
        current = tuple(self._dirty)
        self._dirty.clear()
        self._reaction_pass += 1
        changed = False
        for index, node_id in enumerate(current):
            node = self._nodes_by_id[node_id]
            scan_number = self._scan_counts.get(node_id, 0) + 1
            self._scan_counts[node_id] = scan_number
            ctx = NodeContext(self, node, scan_number=scan_number)
            try:
                if node._scan(ctx):  # pyright: ignore[reportPrivateUsage]
                    changed = True
                if ctx.restart_scan_requested:
                    self._dirty[node_id] = None
                    changed = True
            except Exception:
                existing = tuple(self._dirty)
                self._dirty = {remaining: None for remaining in current[index:]}
                for pending in existing:
                    self._dirty[pending] = None
                self._reaction_phase_done = True
                raise
        changed = changed or bool(self._dirty)
        self._reaction_phase_done = not changed
        return ReactionResult(changed)
