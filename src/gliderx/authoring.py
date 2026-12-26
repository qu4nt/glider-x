"""Object-oriented authoring API for defining and running GLIDER-X models.

Public classes here wrap the deterministic kernel: models and nodes are
reusable definitions, each run creates a fresh network runtime, message
registry, random source, statistics trackers, and result builder, and returns
an immutable :class:`SimulationResult`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TypeVar, cast

from gliderx.distributions import Distribution, DistributionSource, coerce_distribution, sample
from gliderx.errors import AuthoringError
from gliderx.kernel import RandomStreams, SimulationResult
from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import InvalidTimeError
from gliderx.kernel.messages import Message as KernelMessage
from gliderx.kernel.nodes import (
    AutonomousNode as KernelAutonomousNode,
)
from gliderx.kernel.nodes import (
    ExitNode as KernelExitNode,
)
from gliderx.kernel.nodes import (
    InputNode as KernelInputNode,
)
from gliderx.kernel.nodes import (
    Node as KernelNode,
)
from gliderx.kernel.nodes import (
    NodeContext as KernelNodeContext,
)
from gliderx.kernel.nodes import (
    ResourceNode as KernelResourceNode,
)
from gliderx.kernel.observers import Observer
from gliderx.kernel.random import RandomStream
from gliderx.kernel.results import MetricValue, ResultBuilder
from gliderx.kernel.runtime import NetworkRuntime
from gliderx.kernel.scheduler import EventHandle
from gliderx.kernel.stats import ExitStats, QueueStats, ResourceStats
from gliderx.messages import (
    Message,
    is_live_message,
    live_kernel_message,
    wrap_kernel_message,
)
from gliderx.spec.model import MAX_SEED, MessageSpec

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")

MessageT = TypeVar("MessageT", bound=Message)
NodeT = TypeVar("NodeT", bound="Node")

type ActivationHook = Callable[[ModelContext], None]
type ReceiveHook = Callable[[ModelContext, Message], None]
type ArrivalHook = Callable[[ModelContext, Message], None]
type InterarrivalSource = float | DistributionSource | Callable[[ModelContext], float]
type PayloadSource = Mapping[str, object] | Message | Callable[[ModelContext], object]
type ServiceSource = float | DistributionSource | Callable[[ModelContext, Message], object]


def _identifier(value: object, *, label: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER_RE.fullmatch(value) is None:
        raise AuthoringError(f"{label} must be a lowercase snake_case identifier, got {value!r}.")
    return value


def _non_negative(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AuthoringError(f"{label} must be a finite non-negative number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise AuthoringError(f"{label} must be a finite non-negative number, got {value!r}.")
    return 0.0 if result == 0 else result


def _positive(value: object, *, label: str) -> float:
    result = _non_negative(value, label=label)
    if result <= 0:
        raise AuthoringError(f"{label} must be positive, got {value!r}.")
    return result


def _callback(value: object, *, label: str) -> Callable[..., object]:
    if not callable(value):
        raise AuthoringError(f"{label} must be callable, got {value!r}.")
    return value


def _as_message(value: object, *, label: str) -> Message:
    if not isinstance(value, Message):
        raise AuthoringError(f"{label} must be a Message instance.")
    return value


def _validated_seed(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SEED:
        raise AuthoringError(
            f"Run seed must be an integer between 0 and {MAX_SEED}, got {value!r}."
        )
    return value


def _bool_flag(value: object, *, label: str) -> bool:
    if not isinstance(value, bool):
        raise AuthoringError(f"{label} must be a bool, got {value!r}.")
    return value


def _priority(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AuthoringError(f"Activation priority must be an integer, got {value!r}.")
    return value


def _numeric_metric(value: object, *, label: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AuthoringError(f"{label} must be a finite number, got {value!r}.")
    if isinstance(value, float) and not math.isfinite(value):
        raise AuthoringError(f"{label} must be a finite number, got {value!r}.")
    return value


@dataclass(frozen=True, slots=True)
class _InitialActivation:
    node_name: str
    at: float
    priority: int
    label: str | None


def _message_class(value: object, *, label: str) -> type[Message]:
    if not isinstance(value, type) or not issubclass(value, Message) or value is Message:
        raise AuthoringError(f"{label} must be a Message subclass.")
    return value


class Node:
    """Base class for authoring-level node definitions."""

    __slots__ = ("_model", "_name")

    def __init__(self, name: str) -> None:
        self._name = _identifier(name, label="Node name")
        self._model: Model | None = None

    @property
    def name(self) -> str:
        """Node name, unique within its model."""
        return self._name

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        raise AuthoringError(
            f"{type(self).__name__} is an abstract node definition; use Input, Resource, "
            "Exit, or Autonomous."
        )

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self._name!r})"


class Input(Node):
    """A scheduled message source.

    Declarative mode (the default behavior) requires ``message=MessageSubclass``
    and may provide a static template/mapping or callable ``payload(ctx)`` and
    an ``interarrival`` duration, distribution, or callable. Each activation
    counts ``<name>.generated``, creates and routes a message, and schedules the
    next activation. An optional ``on_arrival(ctx, message)`` callback observes
    or updates each generated message before routing. Hook mode uses
    ``on_activate(ctx)`` for full control.
    """

    __slots__ = ("_interarrival", "_message", "_on_activate", "_on_arrival", "_payload")

    def __init__(
        self,
        name: str,
        *,
        message: type[Message] | None = None,
        payload: PayloadSource | None = None,
        interarrival: InterarrivalSource | None = None,
        on_arrival: ArrivalHook | None = None,
        on_activate: ActivationHook | None = None,
    ) -> None:
        super().__init__(name)
        if on_activate is not None:
            handler = cast(
                "ActivationHook", _callback(on_activate, label=f"Input {name!r} on_activate")
            )
            if (
                message is not None
                or payload is not None
                or interarrival is not None
                or on_arrival is not None
            ):
                raise AuthoringError(
                    f"Input {name!r} accepts either on_activate or declarative "
                    "message/payload/interarrival/on_arrival options, not both."
                )
            self._message: type[Message] | None = None
            self._payload: PayloadSource | None = None
            self._interarrival: InterarrivalSource | None = None
            self._on_arrival: ArrivalHook | None = None
            self._on_activate: ActivationHook | None = handler
            return

        if message is None:
            raise AuthoringError(f"Input {name!r} requires message=... or an on_activate callback.")
        message_cls = _message_class(message, label=f"Input {name!r} message")
        validated_payload: PayloadSource | None
        if payload is None:
            try:
                message_cls()
            except AuthoringError as exc:
                raise AuthoringError(
                    f"Input {name!r}: a payload is required for {message_cls.__name__}: {exc}"
                ) from exc
            validated_payload = None
        elif callable(payload):
            validated_payload = cast(
                "Callable[[ModelContext], object]",
                _callback(payload, label=f"Input {name!r} payload"),
            )
        elif isinstance(payload, Message):
            if type(payload) is not message_cls:
                raise AuthoringError(
                    f"Input {name!r} payload must be an instance of {message_cls.__name__}."
                )
            if is_live_message(payload):
                raise AuthoringError(
                    f"Input {name!r} payload must be a message template, not a live message."
                )
            validated_payload = payload
        else:
            validated_payload = _validated_payload_mapping(
                message_cls, payload, label=f"Input {name!r} payload"
            )

        validated_interarrival: InterarrivalSource | None
        if interarrival is None:
            validated_interarrival = None
        elif callable(interarrival):
            validated_interarrival = cast(
                "Callable[[ModelContext], float]",
                _callback(interarrival, label=f"Input {name!r} interarrival"),
            )
        elif isinstance(interarrival, (Distribution, str, tuple)):
            validated_interarrival = coerce_distribution(
                interarrival, label=f"Input {name!r} interarrival"
            )
        else:
            validated_interarrival = _non_negative(
                interarrival, label=f"Input {name!r} interarrival"
            )
        self._message = message_cls
        self._payload = validated_payload
        self._interarrival = validated_interarrival
        self._on_arrival = (
            cast(
                "ArrivalHook",
                _callback(on_arrival, label=f"Input {name!r} on_arrival"),
            )
            if on_arrival is not None
            else None
        )
        self._on_activate = None

    @property
    def message(self) -> type[Message] | None:
        """Declared message class in declarative mode, or ``None``."""
        return self._message

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        def activate(kernel_ctx: KernelNodeContext) -> None:
            ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
            if self._on_activate is not None:
                self._on_activate(ctx)
                return
            if self._message is None:  # pragma: no cover - constructor invariant
                raise AuthoringError(f"Input {self.name!r} has no message class.")
            raw_payload: object = self._payload(ctx) if callable(self._payload) else self._payload
            template = session._template_from_payload(  # pyright: ignore[reportPrivateUsage]
                self._message, raw_payload, node_name=self.name
            )
            delay: float | None = None
            if self._interarrival is not None:
                if isinstance(self._interarrival, Distribution):
                    raw_delay: object = sample(ctx.rng, self._interarrival)
                    delay = _non_negative(raw_delay, label=f"Input {self.name!r} interarrival")
                elif callable(self._interarrival):
                    raw_delay = self._interarrival(ctx)
                    delay = _non_negative(raw_delay, label=f"Input {self.name!r} interarrival")
                else:
                    delay = cast("float", self._interarrival)
            message = ctx.create(template)
            ctx.increment_metric(
                f"{self.name}.generated",
                description=f"Messages generated by Input node {self.name!r}.",
            )
            if self._on_arrival is not None:
                self._on_arrival(ctx, message)
            ctx.send(message)
            if delay is not None:
                ctx.schedule_after(delay)

        return KernelInputNode(self.name, on_activate=activate)


class Resource(Node):
    """A capacity-constrained resource node.

    ``service_time`` may be a fixed non-negative duration, a declarative
    :class:`~gliderx.distributions.Distribution` (the default service behavior
    samples it from the resource's RNG stream), or a callback
    ``(ctx, message)``. A callback may return a duration or call
    ``ctx.stay(duration)``; it must do exactly one of the two.
    """

    __slots__ = ("_capacity", "_service_distribution", "_service_time")

    def __init__(
        self,
        name: str,
        *,
        capacity: float = 1.0,
        service_time: ServiceSource = 0.0,
    ) -> None:
        super().__init__(name)
        self._capacity = _positive(capacity, label=f"Resource {name!r} capacity")
        self._service_distribution: Distribution | None = None
        self._service_time: float | Callable[[ModelContext, Message], object] | None
        if callable(service_time):
            self._service_time = cast(
                "Callable[[ModelContext, Message], object]",
                _callback(service_time, label=f"Resource {name!r} service_time"),
            )
        elif isinstance(service_time, (Distribution, str, tuple)):
            self._service_distribution = coerce_distribution(
                service_time, label=f"Resource {name!r} service_time"
            )
            self._service_time = None
        else:
            self._service_time = _non_negative(
                service_time, label=f"Resource {name!r} service_time"
            )

    @property
    def capacity(self) -> float:
        """Resource capacity."""
        return self._capacity

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        distribution = self._service_distribution
        if distribution is not None:

            def kernel_distribution_service(
                kernel_ctx: KernelNodeContext, kernel_message: KernelMessage
            ) -> float:
                del kernel_message
                ctx = session._context(  # pyright: ignore[reportPrivateUsage]
                    kernel_ctx, self
                )
                return _non_negative(
                    sample(ctx.rng, distribution),
                    label=f"Resource {self.name!r} service_time",
                )

            return KernelResourceNode(
                self.name,
                capacity=self._capacity,
                service_time=kernel_distribution_service,
            )

        service = self._service_time
        if not callable(service):
            return KernelResourceNode(
                self.name, capacity=self._capacity, service_time=cast("float", service)
            )

        user_callback = service

        def kernel_service(kernel_ctx: KernelNodeContext, kernel_message: KernelMessage) -> float:
            ctx = session._context(  # pyright: ignore[reportPrivateUsage]
                kernel_ctx, self, allow_stay=True
            )
            view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
            result = user_callback(ctx, view)
            stay = ctx._consume_stay()  # pyright: ignore[reportPrivateUsage]
            if result is None:
                if stay is None:
                    raise AuthoringError(
                        f"Resource {self.name!r} service callback must return a duration "
                        "or call ctx.stay(duration)."
                    )
                return stay
            if stay is not None:
                raise AuthoringError(
                    f"Resource {self.name!r} service callback cannot both return a "
                    "duration and call ctx.stay()."
                )
            return _non_negative(result, label=f"Resource {self.name!r} service_time return value")

        return KernelResourceNode(self.name, capacity=self._capacity, service_time=kernel_service)


class Exit(Node):
    """A node that processes messages and destroys them unless its hook routes them."""

    __slots__ = ("_on_receive",)

    def __init__(self, name: str, *, on_receive: ReceiveHook | None = None) -> None:
        super().__init__(name)
        self._on_receive = (
            cast("ReceiveHook", _callback(on_receive, label=f"Exit {name!r} on_receive"))
            if on_receive is not None
            else None
        )

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        if self._on_receive is None:
            return KernelExitNode(self.name)
        user_callback = self._on_receive

        def kernel_receive(kernel_ctx: KernelNodeContext, kernel_message: KernelMessage) -> None:
            ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
            view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
            user_callback(ctx, view)

        return KernelExitNode(self.name, on_receive=kernel_receive)


class Autonomous(Node):
    """A node that executes only on scheduled activations.

    The default activation behavior is a report/stop action: it records
    ``<name>.reported_at`` and requests an orderly simulation stop. Provide
    ``on_activate(ctx)`` to replace the default behavior.
    """

    __slots__ = ("_on_activate",)

    def __init__(self, name: str, *, on_activate: ActivationHook | None = None) -> None:
        super().__init__(name)
        self._on_activate = (
            cast(
                "ActivationHook",
                _callback(on_activate, label=f"Autonomous {name!r} on_activate"),
            )
            if on_activate is not None
            else None
        )

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        if self._on_activate is None:

            def report(kernel_ctx: KernelNodeContext) -> None:
                ctx = session._context(  # pyright: ignore[reportPrivateUsage]
                    kernel_ctx, self
                )
                ctx.set_metric(
                    f"{self.name}.reported_at",
                    ctx.now,
                    unit="time",
                    description=f"Time at which Autonomous node {self.name!r} ran.",
                )
                ctx.end_simulation()

            return KernelAutonomousNode(self.name, on_activate=report)
        user_callback = self._on_activate

        def activate(kernel_ctx: KernelNodeContext) -> None:
            ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
            user_callback(ctx)

        return KernelAutonomousNode(self.name, on_activate=activate)


class ModelContext:
    """Run context passed to authoring callbacks.

    Exposes simulation time, the current node's random stream, typed message
    creation and routing, activation scheduling, resource stay handling, and
    result metric/trajectory recording.
    """

    __slots__ = (
        "_kernel_ctx",
        "_node",
        "_session",
        "_stay_allowed",
        "_stay_value",
    )

    def __init__(
        self,
        session: SimulationSession,
        kernel_ctx: KernelNodeContext,
        node: Node,
        *,
        allow_stay: bool = False,
    ) -> None:
        self._session = session
        self._kernel_ctx = kernel_ctx
        self._node = node
        self._stay_allowed = allow_stay
        self._stay_value: float | None = None

    @property
    def node(self) -> Node:
        """Authoring node whose callback is executing."""
        return self._node

    @property
    def node_name(self) -> str:
        """Name of the executing node."""
        return self._node.name

    @property
    def now(self) -> float:
        """Current simulation time."""
        return self._kernel_ctx.now

    @property
    def streams(self) -> RandomStreams:
        """The run's engine-owned random stream collection."""
        return self._session._random  # pyright: ignore[reportPrivateUsage]

    @property
    def rng(self) -> RandomStream:
        """Default random stream keyed by the current node name."""
        return self._session._random.stream(self._node.name)  # pyright: ignore[reportPrivateUsage]

    def stream(self, purpose: str = "default", *, antithetic: bool = False) -> RandomStream:
        """Return a sub-stream keyed by ``<node>.<purpose>``."""
        if not purpose:
            raise AuthoringError("Stream purpose must be a non-empty identifier string.")
        key = f"{self._node.name}.{purpose}"
        return self._session._random.stream(key, antithetic=antithetic)  # pyright: ignore[reportPrivateUsage]

    def create(self, message: type[MessageT] | MessageT, /, **fields: object) -> MessageT:
        """Create a live typed message in the current run.

        Pass a Message subclass and optional field values, or a pre-built
        message template.
        """
        if isinstance(message, type):
            message_cls = _message_class(message, label="ctx.create() message")
            template: Message = message_cls(**fields)
        else:
            if fields:
                raise AuthoringError(
                    "ctx.create(template) does not accept extra field values; pass them "
                    "to the template constructor."
                )
            template = _as_message(message, label="ctx.create() message")
        return cast(
            "MessageT",
            self._session._create_from_kernel_context(  # pyright: ignore[reportPrivateUsage]
                self._kernel_ctx, template
            ),
        )

    def send(
        self,
        message: Message,
        targets: Node | str | Iterable[Node | str] | None = None,
    ) -> tuple[Message, ...]:
        """Route ``message`` using successors (``None``) or explicit node targets.

        Targets may be authoring node objects or node names. Multiple targets
        receive independent typed copies. The returned tuple contains the
        delivered live messages.
        """
        kernel_message = live_kernel_message(message, self._session)
        names: tuple[str, ...] | None
        if targets is None:
            names = None
        elif isinstance(targets, (Node, str)):
            names = (self._resolve_target(targets),)
        else:
            resolved = tuple(self._resolve_target(target) for target in targets)
            if not resolved:
                raise AuthoringError("ctx.send() requires at least one target or None.")
            names = resolved
        delivered = self._kernel_ctx.send(kernel_message, names)
        return tuple(
            self._session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
            for kernel_message in delivered
        )

    def schedule_after(
        self,
        delay: float,
        node: Node | str | None = None,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule a node activation ``delay`` time units from now."""
        target = self._node.name if node is None else self._resolve_target(node)
        return self._kernel_ctx.schedule_after(delay, target, priority=priority, label=label)

    def schedule_activation(
        self,
        at: float,
        node: Node | str | None = None,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> EventHandle:
        """Schedule a node activation at absolute simulation time ``at``."""
        target = self._node.name if node is None else self._resolve_target(node)
        return self._kernel_ctx.schedule_activation(at, target, priority=priority, label=label)

    def stay(self, duration: float) -> None:
        """Declare the resource service duration for the message being admitted.

        Valid only once inside a Resource ``service_time`` callback.
        """
        if not self._stay_allowed:
            raise AuthoringError(
                "ctx.stay() is only valid inside a Resource service_time callback."
            )
        if self._stay_value is not None:
            raise AuthoringError("ctx.stay() may only be called once per resource admission.")
        self._stay_value = _non_negative(
            duration, label=f"Resource {self._node.name!r} stay duration"
        )

    def _consume_stay(self) -> float | None:
        value = self._stay_value
        self._stay_value = None
        return value

    def set_metric(
        self,
        name: str,
        value: MetricValue,
        *,
        unit: str | None = None,
        description: str = "",
    ) -> None:
        """Add or replace a named scalar metric in the run result."""
        self._session._builder.set_metric(  # pyright: ignore[reportPrivateUsage]
            name, value, unit=unit, description=description
        )

    def observe(
        self,
        name: str,
        value: float,
        *,
        at_time: float | None = None,
        unit: str | None = None,
        description: str = "",
    ) -> None:
        """Append a trajectory observation at ``at_time`` (default: now)."""
        time = self.now if at_time is None else at_time
        self._session._builder.observe(  # pyright: ignore[reportPrivateUsage]
            name, value, time, unit=unit, description=description
        )

    def queue_length(self, node: Node | str) -> int:
        """Return the number of messages currently waiting in a node's entry list.

        For a Resource node this is its waiting queue (``EL_<name>``), excluding
        messages already in service. Exit nodes return their entry-list length.
        """
        name = self._resolve_target(node)
        runtime = self._session._runtime  # pyright: ignore[reportPrivateUsage]
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        kernel_node = runtime.get_node(name)
        entry_list = kernel_node.entry_list
        if entry_list is None:
            raise AuthoringError(f"Node {name!r} has no entry list.")
        return len(entry_list)

    def get_metric(self, name: str, default: MetricValue = None) -> MetricValue:
        """Return a current result metric value, or ``default`` when absent."""
        builder = self._session._builder  # pyright: ignore[reportPrivateUsage]
        metric = builder.metric(name)
        return default if metric is None else metric.value

    def increment_metric(
        self,
        name: str,
        amount: float | int = 1,
        *,
        initial: float | int = 0,
        unit: str | None = None,
        description: str | None = None,
    ) -> MetricValue:
        """Increment a numeric result metric and return its new value.

        Missing metrics start from ``initial``. Existing unit/description values
        are preserved unless explicitly replaced.
        """
        builder = self._session._builder  # pyright: ignore[reportPrivateUsage]
        existing = builder.metric(name)
        if existing is None:
            base: int | float = _numeric_metric(initial, label="Metric initial value")
            existing_unit: str | None = None
            existing_description = ""
        else:
            if isinstance(existing.value, bool) or not isinstance(existing.value, (int, float)):
                raise AuthoringError(f"Metric {name!r} is not numeric and cannot be incremented.")
            base = existing.value
            existing_unit = existing.unit
            existing_description = existing.description
        delta = _numeric_metric(amount, label="Metric increment")
        new_value = base + delta
        builder.set_metric(
            name,
            new_value,
            unit=existing_unit if unit is None else unit,
            description=existing_description if description is None else description,
        )
        return new_value

    def end_simulation(self) -> None:
        """Request an orderly stop of the run after the current batch and scan.

        Pending events later than the stop remain unprocessed. This is the
        authoring equivalent of ENDSIMUL for a scheduled result/finish node.
        """
        runtime = self._session._runtime  # pyright: ignore[reportPrivateUsage]
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        runtime.stop()

    def _resolve_target(self, target: Node | str) -> str:
        return self._session._resolve_node_name(  # pyright: ignore[reportPrivateUsage]
            target
        )


def _validated_payload_mapping(
    message_cls: type[Message],
    payload: object,
    *,
    label: str,
) -> Mapping[str, object]:
    if not isinstance(payload, Mapping):
        raise AuthoringError(
            f"{label} must be a {message_cls.__name__} template, a mapping, "
            "or a callable returning one."
        )
    mapping = cast("Mapping[object, object]", payload)
    if any(not isinstance(key, str) for key in mapping):
        raise AuthoringError(f"{label} keys must be strings.")
    string_payload = cast("Mapping[str, object]", mapping)
    try:
        message_cls(**string_payload)
    except AuthoringError as exc:
        raise AuthoringError(f"{label}: {exc}") from exc
    return dict(string_payload)


class Model:
    """Reusable object-oriented model definition."""

    __slots__ = (
        "_connections",
        "_description",
        "_initial_activations",
        "_name",
        "_nodes_by_name",
        "_nodes_order",
    )

    def __init__(self, name: str, *, description: str = "") -> None:
        self._name = _identifier(name, label="Model name")
        self._description = description
        self._nodes_order: list[Node] = []
        self._nodes_by_name: dict[str, Node] = {}
        self._connections: dict[str, tuple[str, ...]] = {}
        self._initial_activations: list[_InitialActivation] = []

    @property
    def name(self) -> str:
        """Model identifier."""
        return self._name

    @property
    def description(self) -> str:
        """Human-readable model description."""
        return self._description

    @property
    def nodes(self) -> tuple[Node, ...]:
        """Nodes in declaration order."""
        return tuple(self._nodes_order)

    @property
    def connections(self) -> dict[str, tuple[str, ...]]:
        """Explicit outgoing connections by source node name."""
        return dict(self._connections)

    def add(self, node: NodeT) -> NodeT:
        """Add a node definition and return it for inline use."""
        if not isinstance(node, (Input, Resource, Exit, Autonomous)):
            raise AuthoringError("Model.add() requires Input, Resource, Exit, or Autonomous.")
        if node._model is not None:  # pyright: ignore[reportPrivateUsage]
            raise AuthoringError(
                f"Node {node.name!r} already belongs to a model and cannot be reused."
            )
        if node.name in self._nodes_by_name:
            raise AuthoringError(
                f"Node name {node.name!r} is already used in model {self._name!r}."
            )
        node._model = self  # pyright: ignore[reportPrivateUsage]
        self._nodes_order.append(node)
        self._nodes_by_name[node.name] = node
        return node

    def connect(self, source: Node | str, *targets: Node | str) -> Model:
        """Define explicit successors for ``source`` and return the model for chaining.

        May be called once per source. With no targets, the source explicitly
        has no successors. Nodes without an explicit connection use the next
        node in declaration order as their default successor.
        """
        source_node = self._resolve_node_ref(source)
        if source_node.name in self._connections:
            raise AuthoringError(f"Successors for node {source_node.name!r} are already defined.")
        target_names: list[str] = []
        seen: set[str] = set()
        for target in targets:
            target_node = self._resolve_node_ref(target)
            if target_node.name in seen:
                raise AuthoringError(
                    f"Connection from {source_node.name!r} lists target "
                    f"{target_node.name!r} more than once."
                )
            seen.add(target_node.name)
            target_names.append(target_node.name)
        self._connections[source_node.name] = tuple(target_names)
        return self

    def activate(
        self,
        node: Node | str,
        at: float = 0.0,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> Model:
        """Schedule an initial activation applied at the start of every run.

        Only Input and Autonomous nodes can be activated this way. May be called
        multiple times for different nodes or times.
        """
        target = self._resolve_node_ref(node)
        if not isinstance(target, (Input, Autonomous)):
            raise AuthoringError(
                f"Node {target.name!r} cannot be activated by a scheduled event; only "
                "Input and Autonomous nodes accept initial activations."
            )
        try:
            activation_time = coerce_time(at, name="at")
        except InvalidTimeError as exc:
            raise AuthoringError(str(exc)) from exc
        validated_priority = _priority(priority)
        self._initial_activations.append(
            _InitialActivation(target.name, activation_time, validated_priority, label)
        )
        return self

    def _resolve_node_ref(self, ref: Node | str) -> Node:
        if isinstance(ref, Node):
            node = self._nodes_by_name.get(ref.name)
            if node is None or node is not ref:
                raise AuthoringError(f"Node {ref.name!r} does not belong to model {self._name!r}.")
            return node
        node = self._nodes_by_name.get(ref)
        if node is None:
            raise AuthoringError(f"Model {self._name!r} has no node named {ref!r}.")
        return node

    def _validate_structure(self) -> None:
        if not self._nodes_order:
            raise AuthoringError(f"Model {self._name!r} must contain at least one node.")
        seen_message_types: dict[str, type[Message]] = {}
        for node in self._nodes_order:
            if node._model is not self:  # pyright: ignore[reportPrivateUsage]
                raise AuthoringError(f"Node {node.name!r} does not belong to model {self._name!r}.")
            if isinstance(node, Input) and node.message is not None:
                message_cls = node.message
                existing = seen_message_types.get(message_cls.message_type)
                if existing is not None and existing is not message_cls:
                    raise AuthoringError(
                        f"Message type name {message_cls.message_type!r} is used by both "
                        f"{existing.__name__} and {message_cls.__name__}."
                    )
                seen_message_types[message_cls.message_type] = message_cls
        for source, targets in self._connections.items():
            if source not in self._nodes_by_name:
                raise AuthoringError(f"Connection source {source!r} is not in the model.")
            for target in targets:
                if target not in self._nodes_by_name:
                    raise AuthoringError(
                        f"Connection from {source!r} references unknown node {target!r}."
                    )
        for activation in self._initial_activations:
            node = self._nodes_by_name.get(activation.node_name)
            if node is None or not isinstance(node, (Input, Autonomous)):
                raise AuthoringError(
                    f"Initial activation target {activation.node_name!r} is not an "
                    "Input or Autonomous node in this model."
                )

    def validate(self) -> None:
        """Validate the structural model definition without running it.

        Raises:
            AuthoringError: If the model has no nodes, duplicate message type
                names from different classes, or inconsistent connections.
        """
        self._validate_structure()

    def session(
        self,
        *,
        seed: int = 0,
        until: float | None = None,
        cleanup: bool = True,
        observers: Iterable[Observer] = (),
    ) -> SimulationSession:
        """Create a single-use simulation session with the given run settings."""
        return SimulationSession(self, seed=seed, until=until, cleanup=cleanup, observers=observers)

    def run(
        self,
        *,
        seed: int = 0,
        until: float | None = None,
        cleanup: bool = True,
        observers: Iterable[Observer] = (),
    ) -> SimulationResult:
        """Run a fresh isolated simulation and return an immutable result.

        Args:
            seed: Root random seed in ``[0, 2**64 - 1]``.
            until: Optional positive simulation horizon (inclusive). When
                ``None``, the run ends when no scheduled event remains.
            cleanup: Whether the run session closes automatically after the
                snapshot is built. Sessions created explicitly can use
                ``cleanup=False`` and call ``close()`` themselves.
            observers: Additional read-only observers for kernel events.
        """
        return self.session(seed=seed, until=until, cleanup=cleanup, observers=observers).run()


class SimulationSession:
    """Single-use execution context binding a model to one isolated run."""

    __slots__ = (
        "_authoring_by_name",
        "_builder",
        "_cleanup",
        "_closed",
        "_message_classes",
        "_message_specs",
        "_model",
        "_ran",
        "_random",
        "_runtime",
        "_seed",
        "_trackers",
        "_until",
    )

    def __init__(
        self,
        model: Model,
        *,
        seed: int = 0,
        until: float | None = None,
        cleanup: bool = True,
        observers: Iterable[Observer] = (),
    ) -> None:
        validated_seed = _validated_seed(seed)
        validated_until: float | None
        if until is None:
            validated_until = None
        else:
            try:
                validated_until = coerce_time(until, name="until")
            except InvalidTimeError as exc:
                raise AuthoringError(str(exc)) from exc
            if validated_until <= 0.0:
                raise AuthoringError(f"Run horizon until must be positive, got {until!r}.")
        validated_cleanup = _bool_flag(cleanup, label="cleanup")
        user_observers = tuple(observers)
        for index, observer in enumerate(user_observers):
            if not callable(getattr(observer, "on_event", None)):
                raise AuthoringError(f"Observer at index {index} must implement on_event(event).")

        model.validate()
        self._model = model
        self._seed = validated_seed
        self._until = validated_until
        self._cleanup = validated_cleanup
        self._closed = False
        self._ran = False
        self._runtime: NetworkRuntime | None = None
        self._builder = ResultBuilder(metadata={"model": model.name, "seed": validated_seed})
        self._random = RandomStreams(validated_seed)
        self._authoring_by_name = {node.name: node for node in model.nodes}

        message_classes: dict[str, type[Message]] = {}
        message_specs: list[MessageSpec] = []
        for node in model.nodes:
            if isinstance(node, Input) and node.message is not None:
                message_cls = node.message
                existing = message_classes.get(message_cls.message_type)
                if existing is not None and existing is not message_cls:
                    raise AuthoringError(
                        f"Message type name {message_cls.message_type!r} is used by "
                        f"both {existing.__name__} and {message_cls.__name__}."
                    )
                if existing is None:
                    message_classes[message_cls.message_type] = message_cls
                    message_specs.append(message_cls.message_schema())
        self._message_classes = message_classes
        self._message_specs = message_specs

        kernel_nodes = tuple(
            node._build_kernel_node(self)  # pyright: ignore[reportPrivateUsage]
            for node in model.nodes
        )
        trackers: list[QueueStats | ResourceStats | ExitStats] = []
        for node in model.nodes:
            if isinstance(node, Resource):
                trackers.extend(
                    (
                        QueueStats(f"EL_{node.name}"),
                        QueueStats(f"IL_{node.name}"),
                        ResourceStats(node.name),
                    )
                )
            elif isinstance(node, Exit):
                trackers.extend(
                    (
                        QueueStats(f"EL_{node.name}"),
                        ExitStats(node.name),
                    )
                )
        self._trackers = trackers
        self._runtime = NetworkRuntime(
            nodes=kernel_nodes,
            messages=message_specs,
            connections=model.connections,
            observers=(*trackers, *user_observers),
        )
        for activation in model._initial_activations:  # pyright: ignore[reportPrivateUsage]
            self._runtime.schedule_activation(
                activation.node_name,
                activation.at,
                priority=activation.priority,
                label=activation.label,
            )

    @property
    def closed(self) -> bool:
        """Whether the session has been closed."""
        return self._closed

    def close(self) -> None:
        """Release session resources and detach observers; idempotent."""
        if self._closed:
            return
        self._closed = True
        runtime = self._runtime
        if runtime is not None:
            for observer in runtime.observers:
                runtime.remove_observer(observer)
        self._runtime = None
        self._trackers.clear()

    def run(self) -> SimulationResult:
        """Execute the session once and return an immutable result snapshot."""
        if self._closed:
            raise AuthoringError("Simulation session is closed.")
        if self._ran:
            raise AuthoringError(
                "Simulation session has already been run; create a new session for another run."
            )
        runtime = self._runtime
        if runtime is None:  # pragma: no cover - closed handles this
            raise AuthoringError("Simulation session is closed.")
        self._ran = True
        try:
            runtime.run(until=self._until)
            if runtime.stopped:
                end_time = runtime.now
            else:
                end_time = self._until if self._until is not None else runtime.now
            if end_time <= 0.0:
                raise AuthoringError(
                    "Run ended at simulation time 0; time-weighted metrics require "
                    "positive elapsed time. Set until > 0 or schedule later events."
                )
            self._builder.set_metric(
                "simulation.end_time", end_time, unit="time", description="Run horizon"
            )
            for tracker in self._trackers:
                tracker.record_metrics(self._builder, end_time)
            result = self._builder.snapshot()
        finally:
            if self._cleanup:
                self.close()
        return result

    def _context(
        self,
        kernel_ctx: KernelNodeContext,
        node: Node,
        *,
        allow_stay: bool = False,
    ) -> ModelContext:
        return ModelContext(self, kernel_ctx, node, allow_stay=allow_stay)

    def _wrap(self, kernel_message: KernelMessage) -> Message:
        message_cls = self._message_classes.get(kernel_message.message_type)
        if message_cls is None:
            raise AuthoringError(
                f"No authoring Message class is registered for type "
                f"{kernel_message.message_type!r}."
            )
        return wrap_kernel_message(message_cls, kernel_message, self)

    def _ensure_message_class(self, message_cls: type[Message]) -> None:
        existing = self._message_classes.get(message_cls.message_type)
        if existing is not None:
            if existing is not message_cls:
                raise AuthoringError(
                    f"Message type name {message_cls.message_type!r} is used by both "
                    f"{existing.__name__} and {message_cls.__name__}."
                )
            return
        runtime = self._runtime
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        runtime.messages.register(message_cls.message_schema())
        self._message_classes[message_cls.message_type] = message_cls

    def _create_from_kernel_context(
        self, kernel_ctx: KernelNodeContext, template: Message
    ) -> Message:
        if is_live_message(template):
            raise AuthoringError("ctx.create() requires a message template, not a live message.")
        self._ensure_message_class(type(template))
        kernel_message = kernel_ctx.create(template.message_type, template.payload)
        return self._wrap(kernel_message)

    def _template_from_payload(
        self, message_cls: type[Message], raw_payload: object, *, node_name: str
    ) -> Message:
        if raw_payload is None:
            return message_cls()
        if isinstance(raw_payload, message_cls):
            if is_live_message(raw_payload):
                raise AuthoringError(
                    f"Input {node_name!r} payload must be a template, not a live message."
                )
            return raw_payload
        if isinstance(raw_payload, Message):
            raise AuthoringError(
                f"Input {node_name!r} payload must be a {message_cls.__name__} instance "
                f"or mapping, got {type(raw_payload).__name__}."
            )
        if isinstance(raw_payload, Mapping):
            mapping = cast("Mapping[object, object]", raw_payload)
            if any(not isinstance(key, str) for key in mapping):
                raise AuthoringError(f"Input {node_name!r} payload keys must be strings.")
            return message_cls(**cast("Mapping[str, object]", mapping))
        raise AuthoringError(
            f"Input {node_name!r} payload callback must return {message_cls.__name__}, "
            f"a mapping, or None; got {type(raw_payload).__name__}."
        )

    def _resolve_node_name(self, ref: Node | str) -> str:
        if isinstance(ref, Node):
            node = self._authoring_by_name.get(ref.name)
            if node is not ref:
                raise AuthoringError(
                    f"Node {ref.name!r} does not belong to model {self._model.name!r}."
                )
            return ref.name
        if ref not in self._authoring_by_name:
            raise AuthoringError(f"Model {self._model.name!r} has no node named {ref!r}.")
        return ref
