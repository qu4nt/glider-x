"""Object-oriented authoring API for defining and running GLIDER-X models.

Public classes here wrap the deterministic kernel: models and nodes are
reusable definitions, each run creates a fresh network runtime, message
registry, random source, statistics trackers, and result builder, and returns
an immutable :class:`SimulationResult`.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TypeVar, cast, overload

from gliderx.arrays import Array
from gliderx.curves import Curve
from gliderx.distributions import Distribution, DistributionSource, coerce_distribution, sample
from gliderx.errors import AuthoringError
from gliderx.kernel import (
    FrequencyTable,
    QueueSummary,
    RandomStreams,
    SimulationResult,
    StreamSeed,
    TableRecorder,
    TrajectoryRecorder,
)
from gliderx.kernel.clock import coerce_time
from gliderx.kernel.errors import InvalidTimeError, ResultError
from gliderx.kernel.messages import ListKind, MessageList, RoutingPosition
from gliderx.kernel.messages import Message as KernelMessage
from gliderx.kernel.nodes import (
    AutonomousNode as KernelAutonomousNode,
)
from gliderx.kernel.nodes import (
    DecisionNode as KernelDecisionNode,
)
from gliderx.kernel.nodes import (
    ExitNode as KernelExitNode,
)
from gliderx.kernel.nodes import (
    GateNode as KernelGateNode,
)
from gliderx.kernel.nodes import (
    GeneralNode as KernelGeneralNode,
)
from gliderx.kernel.nodes import (
    InputNode as KernelInputNode,
)
from gliderx.kernel.nodes import (
    LineNode as KernelLineNode,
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
from gliderx.metrics import (
    MetricAggregation,
    MetricCatalogue,
    MetricCatalogueError,
    MetricDefinition,
    standard_metric_definition,
)
from gliderx.scenario import ScenarioInput
from gliderx.spec.model import MAX_SEED, CurveSpec, MessageSpec, SpecScalar, ValueType
from gliderx.validation import FieldConstraint

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_LIST_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
_MISSING = object()

MessageT = TypeVar("MessageT", bound=Message)
NodeT = TypeVar("NodeT", bound="Node")

type ActivationHook = Callable[[ModelContext], None]
type ReceiveHook = Callable[[ModelContext, Message], None]
type ArrivalHook = Callable[[ModelContext, Message], None]
type ReleaseHook = Callable[[ModelContext, Message], None]
type GateRouteHook = Callable[[ModelContext, Message], bool]
type DecisionRouteResult = Node | str | Iterable[Node | str] | None
type DecisionRouteHook = Callable[[ModelContext, Message], DecisionRouteResult]
type GeneralScanHook = Callable[[ModelContext], bool | None]
type LineDiscipline = Literal["fifo", "lifo", "priority"]
type LinePriorityKey = Callable[[Message], object]
type DecisionSelection = Literal["round_robin", "fifo"]
type InterarrivalSource = float | DistributionSource | Callable[[ModelContext], float]
type PayloadSource = Mapping[str, object] | Message | Callable[[ModelContext], object]
type ServiceSource = float | DistributionSource | Callable[[ModelContext, Message], object]
type CapacitySource = float | Array | Sequence[float] | Mapping[int, float] | Callable[[int], float]


def _clone_list_name(
    current: str,
    *,
    prefix: str,
    prototype_name: str,
    clone_name: str,
) -> str:
    if current == f"{prefix}_{prototype_name}":
        return f"{prefix}_{clone_name}"
    return current


def _identifier(value: object, *, label: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER_RE.fullmatch(value) is None:
        raise AuthoringError(f"{label} must be a lowercase snake_case identifier, got {value!r}.")
    return value


def _list_name(value: object, *, label: str) -> str:
    if not isinstance(value, str) or _LIST_NAME_RE.fullmatch(value) is None:
        raise AuthoringError(
            f"{label} must be a dotted identifier of letters, digits, and underscores, "
            f"got {value!r}."
        )
    return value


def _routing_position(value: object) -> RoutingPosition:
    if value == "first":
        return "first"
    if value == "last":
        return "last"
    raise AuthoringError(f"Routing position must be 'first' or 'last', got {value!r}.")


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


def _selection_items(value: object, *, label: str) -> tuple[object, ...] | None:
    if value is None:
        return None
    if isinstance(value, (str, Node)):
        return (value,)
    if isinstance(value, (bytes, bytearray, Mapping)):
        raise AuthoringError(
            f"clear_statistics() {label} must be a name, node, or iterable of names/nodes."
        )
    try:
        return tuple(cast("Iterable[object]", value))
    except TypeError as exc:
        raise AuthoringError(
            f"clear_statistics() {label} must be a name, node, or iterable of names/nodes."
        ) from exc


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


def _resolve_metric_metadata(
    model: Model,
    name: str,
    *,
    unit: str | None,
    description: str | None,
    existing_unit: str | None = None,
    existing_description: str = "",
    first_observation: bool = True,
) -> tuple[str | None, str]:
    declared = model.get_metric(name)
    standard = standard_metric_definition(name) if declared is None else None
    proposed_unit = existing_unit if unit is None else unit
    proposed_description = existing_description if description is None else description
    if declared is not None:
        if (
            proposed_unit is not None
            and declared.unit is not None
            and proposed_unit != declared.unit
        ):
            raise AuthoringError(
                f"Metric {name!r} declares unit {declared.unit!r}, got {proposed_unit!r}."
            )
        if (
            proposed_description
            and declared.description
            and proposed_description != declared.description
        ):
            raise AuthoringError(
                f"Metric {name!r} declares description {declared.description!r}, "
                f"got {proposed_description!r}."
            )
        if proposed_unit is None:
            proposed_unit = declared.unit
        if not proposed_description:
            proposed_description = declared.description
        return proposed_unit, proposed_description
    if first_observation and standard is not None:
        if proposed_unit is None:
            proposed_unit = standard.unit
        if not proposed_description:
            proposed_description = standard.description
    return proposed_unit, proposed_description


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


def _is_curve_instance(value: object) -> bool:
    return isinstance(value, Curve)


def _is_frequency_table_instance(value: object) -> bool:
    return isinstance(value, FrequencyTable)


def _is_scenario_input_instance(value: object) -> bool:
    return isinstance(value, ScenarioInput)


def _is_trajectory_recorder(value: object) -> bool:
    return isinstance(value, TrajectoryRecorder)


def _is_table_recorder(value: object) -> bool:
    return isinstance(value, TableRecorder)


def _input_overrides(value: object) -> Mapping[str, object] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise AuthoringError("Run inputs must be a mapping of scenario input names to values.")
    mapping = cast("Mapping[object, object]", value)
    if any(not isinstance(key, str) for key in mapping):
        raise AuthoringError("Run input names must be strings.")
    return cast("Mapping[str, object]", mapping)


class Node:
    """Base class for authoring-level node definitions."""

    __slots__ = ("_collection_name", "_index", "_model", "_name")

    def __init__(self, name: str) -> None:
        self._name = _identifier(name, label="Node name")
        self._model: Model | None = None
        self._index: int | None = None
        self._collection_name: str | None = None

    @property
    def name(self) -> str:
        """Node name, unique within its model."""
        return self._name

    @property
    def index(self) -> int | None:
        """Collection index of this node instance, or ``None`` for singleton nodes."""
        return self._index

    @property
    def collection(self) -> str | None:
        """Name of the indexed node collection, or ``None`` for singleton nodes."""
        return self._collection_name

    @property
    def is_indexed(self) -> bool:
        """Whether this node is an instance of an indexed node collection."""
        return self._index is not None

    def _clone_for_collection(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_name: str,
        prototype_name: str,
        collection_indexes: tuple[int, ...],
    ) -> Node:
        clone = copy.copy(self)
        clone._name = name
        clone._model = None
        clone._index = index
        clone._collection_name = collection_name
        clone._configure_collection_clone(
            name=name,
            index=index,
            position=position,
            collection_name=collection_name,
            prototype_name=prototype_name,
            collection_indexes=collection_indexes,
        )
        return clone

    def _configure_collection_clone(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_name: str,
        prototype_name: str,
        collection_indexes: tuple[int, ...],
    ) -> None:
        del name, index, position, collection_name, prototype_name, collection_indexes

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        raise AuthoringError(
            f"{type(self).__name__} is an abstract node definition; use Input, Line, Gate, "
            "Decision, Resource, Exit, General, or Autonomous."
        )

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        return ()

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
            if delay is not None and not ctx.self_deactivated:
                ctx.schedule_after(delay)

        return KernelInputNode(self.name, on_activate=activate)


class Line(Node):
    """A queue-discipline node moving messages from its entry to internal list.

    ``discipline`` is ``"fifo"`` (default), ``"lifo"``, or ``"priority"``.
    Priority ordering uses ``priority_key(message)`` (ascending unless
    ``descending=True``). ``entry_list`` and ``internal_list`` are explicit list
    names; passing the same name to another node shares that kernel list for
    every run without implicit aliasing.
    """

    __slots__ = (
        "_descending",
        "_discipline",
        "_entry_list_name",
        "_internal_list_name",
        "_on_receive",
        "_priority_key",
    )

    def __init__(
        self,
        name: str,
        *,
        discipline: LineDiscipline = "fifo",
        priority_key: LinePriorityKey | None = None,
        descending: bool = False,
        entry_list: str | None = None,
        internal_list: str | None = None,
        on_receive: ReceiveHook | None = None,
    ) -> None:
        super().__init__(name)
        if discipline not in ("fifo", "lifo", "priority"):
            raise AuthoringError(
                f"Line {name!r} discipline must be 'fifo', 'lifo', or 'priority', "
                f"got {discipline!r}."
            )
        self._discipline: LineDiscipline = discipline
        self._descending = _bool_flag(descending, label=f"Line {name!r} descending")
        if priority_key is not None and not callable(priority_key):
            raise AuthoringError(f"Line {name!r} priority_key must be callable.")
        if discipline == "priority" and priority_key is None:
            raise AuthoringError(
                f"Line {name!r} priority discipline requires a priority_key callback."
            )
        self._priority_key = (
            cast(
                "LinePriorityKey",
                _callback(priority_key, label=f"Line {name!r} priority_key"),
            )
            if priority_key is not None
            else None
        )
        self._entry_list_name = (
            _list_name(f"EL_{name}", label=f"Line {name!r} entry_list")
            if entry_list is None
            else _list_name(entry_list, label=f"Line {name!r} entry_list")
        )
        self._internal_list_name = (
            _list_name(f"IL_{name}", label=f"Line {name!r} internal_list")
            if internal_list is None
            else _list_name(internal_list, label=f"Line {name!r} internal_list")
        )
        if self._entry_list_name == self._internal_list_name:
            raise AuthoringError(
                f"Line {name!r} entry_list and internal_list must have distinct names."
            )
        self._on_receive = (
            cast("ReceiveHook", _callback(on_receive, label=f"Line {name!r} on_receive"))
            if on_receive is not None
            else None
        )

    @property
    def discipline(self) -> LineDiscipline:
        """Configured queue discipline."""
        return self._discipline

    @property
    def entry_list(self) -> str:
        """Declared entry-list name."""
        return self._entry_list_name

    @property
    def internal_list(self) -> str:
        """Declared internal-list name."""
        return self._internal_list_name

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        return (
            (self._entry_list_name, ListKind.ENTRY),
            (self._internal_list_name, ListKind.INTERNAL),
        )

    def _configure_collection_clone(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_name: str,
        prototype_name: str,
        collection_indexes: tuple[int, ...],
    ) -> None:
        del index, position, collection_name, collection_indexes
        self._entry_list_name = _clone_list_name(
            self._entry_list_name,
            prefix="EL",
            prototype_name=prototype_name,
            clone_name=name,
        )
        self._internal_list_name = _clone_list_name(
            self._internal_list_name,
            prefix="IL",
            prototype_name=prototype_name,
            clone_name=name,
        )

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        kernel_key: Callable[[KernelMessage], float | int] | None = None
        if self._priority_key is not None:
            user_key = self._priority_key

            def key(kernel_message: KernelMessage) -> float | int:
                view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
                raw: object = user_key(view)
                if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                    raise AuthoringError(
                        f"Line {self.name!r} priority_key must return a finite number, got {raw!r}."
                    )
                value = float(raw)
                if not math.isfinite(value):
                    raise AuthoringError(
                        f"Line {self.name!r} priority_key must return a finite number, got {raw!r}."
                    )
                return value

            kernel_key = key
        kernel_receive: Callable[[KernelNodeContext, KernelMessage], None] | None = None
        if self._on_receive is not None:
            user_receive = self._on_receive

            def receive(kernel_ctx: KernelNodeContext, kernel_message: KernelMessage) -> None:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
                user_receive(ctx, view)

            kernel_receive = receive
        return KernelLineNode(
            self.name,
            discipline=self._discipline,
            priority_key=kernel_key,
            descending=self._descending,
            entry_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._entry_list_name, kind=ListKind.ENTRY
            ),
            internal_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._internal_list_name, kind=ListKind.INTERNAL
            ),
            on_receive=kernel_receive,
        )


class Gate(Node):
    """A stateful gate holding or passing messages in its entry list.

    When open (default), scans route queued messages to successors. The optional
    ``on_route(ctx, message)`` predicate can return ``False`` to hold the current
    and later messages. Scheduled activation runs ``on_activate(ctx)`` and marks
    the gate for scanning; use ``ctx.set_gate_open(...)``,
    ``ctx.toggle_gate(...)``, or ``ctx.gate_is_open(...)`` to inspect or change
    its state during a run.
    """

    __slots__ = (
        "_entry_list_name",
        "_initial_is_open",
        "_on_activate",
        "_on_route",
        "_position",
    )

    def __init__(
        self,
        name: str,
        *,
        is_open: bool = True,
        entry_list: str | None = None,
        on_route: GateRouteHook | None = None,
        on_activate: ActivationHook | None = None,
        position: RoutingPosition = "last",
    ) -> None:
        super().__init__(name)
        self._initial_is_open = _bool_flag(is_open, label=f"Gate {name!r} is_open")
        self._position: RoutingPosition = _routing_position(position)
        self._entry_list_name = (
            _list_name(f"EL_{name}", label=f"Gate {name!r} entry_list")
            if entry_list is None
            else _list_name(entry_list, label=f"Gate {name!r} entry_list")
        )
        self._on_route = (
            cast("GateRouteHook", _callback(on_route, label=f"Gate {name!r} on_route"))
            if on_route is not None
            else None
        )
        self._on_activate = (
            cast(
                "ActivationHook",
                _callback(on_activate, label=f"Gate {name!r} on_activate"),
            )
            if on_activate is not None
            else None
        )

    @property
    def entry_list(self) -> str:
        """Declared entry-list name."""
        return self._entry_list_name

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        return ((self._entry_list_name, ListKind.ENTRY),)

    def _configure_collection_clone(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_name: str,
        prototype_name: str,
        collection_indexes: tuple[int, ...],
    ) -> None:
        del index, position, collection_name, collection_indexes
        self._entry_list_name = _clone_list_name(
            self._entry_list_name,
            prefix="EL",
            prototype_name=prototype_name,
            clone_name=name,
        )

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        kernel_route: Callable[[KernelNodeContext, KernelMessage], bool] | None = None
        if self._on_route is not None:
            user_route = self._on_route

            def route(kernel_ctx: KernelNodeContext, kernel_message: KernelMessage) -> bool:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
                result: object = cast("object", user_route(ctx, view))
                if type(result) is not bool:
                    raise AuthoringError(f"Gate {self.name!r} on_route must return a bool.")
                return result

            kernel_route = route
        kernel_activate: Callable[[KernelNodeContext], None] | None = None
        if self._on_activate is not None:
            user_activate = self._on_activate

            def activate(kernel_ctx: KernelNodeContext) -> None:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                user_activate(ctx)

            kernel_activate = activate
        return KernelGateNode(
            self.name,
            is_open=self._initial_is_open,
            entry_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._entry_list_name, kind=ListKind.ENTRY
            ),
            on_route=kernel_route,
            on_activate=kernel_activate,
            position=self._position,
        )


class Decision(Node):
    """A routing node with one entry list per predecessor.

    Multi-input selection uses ``"round_robin"`` (default) or ``"fifo"`` (process
    each predecessor list fully in predecessor order). ``on_route(ctx, message)``
    may return an authoring node, a node name, an iterable of either, or ``None``
    to use resolved successors. ``entry_list`` overrides the single-predecessor
    list name; ``input_lists`` maps predecessor nodes/names to explicit list
    names (for sharing with Line internal lists or other nodes).
    """

    __slots__ = (
        "_entry_list_name",
        "_input_list_names",
        "_on_route",
        "_position",
        "_selection",
    )

    def __init__(
        self,
        name: str,
        *,
        selection: DecisionSelection = "round_robin",
        on_route: DecisionRouteHook | None = None,
        entry_list: str | None = None,
        input_lists: Mapping[Node | str, str] | None = None,
        position: RoutingPosition = "last",
    ) -> None:
        super().__init__(name)
        if selection not in ("round_robin", "fifo"):
            raise AuthoringError(
                f"Decision {name!r} selection must be 'round_robin' or 'fifo', got {selection!r}."
            )
        if entry_list is not None and input_lists is not None:
            raise AuthoringError(
                f"Decision {name!r} accepts either entry_list or input_lists, not both."
            )
        self._selection: DecisionSelection = selection
        self._position: RoutingPosition = _routing_position(position)
        self._entry_list_name = (
            None
            if entry_list is None
            else _list_name(entry_list, label=f"Decision {name!r} entry_list")
        )
        parsed_inputs: dict[Node | str, str] | None = None
        if input_lists is not None:
            raw_lists: object = cast("object", input_lists)
            if not isinstance(raw_lists, Mapping):
                raise AuthoringError(f"Decision {name!r} input_lists must be a mapping.")
            parsed_inputs = {}
            for source, list_name in cast("Mapping[object, object]", raw_lists).items():
                if not isinstance(source, (Node, str)):
                    raise AuthoringError(
                        f"Decision {name!r} input_lists keys must be node objects or node names."
                    )
                if isinstance(source, str):
                    _identifier(source, label=f"Decision {name!r} predecessor")
                parsed_inputs[source] = _list_name(
                    list_name, label=f"Decision {name!r} input_lists[{source!r}]"
                )
        self._input_list_names = parsed_inputs
        self._on_route = (
            cast("DecisionRouteHook", _callback(on_route, label=f"Decision {name!r} on_route"))
            if on_route is not None
            else None
        )

    @property
    def selection(self) -> DecisionSelection:
        """Configured multi-input selection policy."""
        return self._selection

    @property
    def entry_list(self) -> str | None:
        """Explicit single-predecessor entry-list name, or ``None``."""
        return self._entry_list_name

    @property
    def input_lists(self) -> Mapping[Node | str, str]:
        """Explicit predecessor-to-list-name mapping (copy)."""
        return {} if self._input_list_names is None else dict(self._input_list_names)

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        requirements: list[tuple[str, ListKind]] = []
        if self._entry_list_name is not None:
            requirements.append((self._entry_list_name, ListKind.ENTRY))
        if self._input_list_names is not None:
            requirements.extend(
                (list_name, ListKind.ENTRY) for list_name in self._input_list_names.values()
            )
        return tuple(requirements)

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        kernel_entry_list: MessageList | None = None
        if self._entry_list_name is not None:
            kernel_entry_list = session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._entry_list_name, kind=ListKind.ENTRY
            )
        kernel_input_lists: dict[str, MessageList] | None = None
        if self._input_list_names is not None:
            kernel_input_lists = {}
            for source_ref, list_name in self._input_list_names.items():
                source_id = session._resolve_node_name(  # pyright: ignore[reportPrivateUsage]
                    source_ref
                )
                kernel_input_lists[source_id] = session._message_list(  # pyright: ignore[reportPrivateUsage]
                    list_name, kind=ListKind.ENTRY
                )
        kernel_route: (
            Callable[[KernelNodeContext, KernelMessage], str | Iterable[str] | None] | None
        ) = None
        if self._on_route is not None:
            user_route = self._on_route

            def route(
                kernel_ctx: KernelNodeContext, kernel_message: KernelMessage
            ) -> str | Iterable[str] | None:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
                result: object = cast("object", user_route(ctx, view))
                if result is None:
                    return None
                if isinstance(result, (Node, str)):
                    return session._resolve_node_name(  # pyright: ignore[reportPrivateUsage]
                        result
                    )
                if isinstance(result, Iterable):
                    targets: list[str] = []
                    for target in cast("Iterable[object]", result):
                        if not isinstance(target, (Node, str)):
                            raise AuthoringError(
                                f"Decision {self.name!r} on_route targets must be nodes "
                                "or node names."
                            )
                        targets.append(
                            session._resolve_node_name(  # pyright: ignore[reportPrivateUsage]
                                target
                            )
                        )
                    if not targets:
                        raise AuthoringError(
                            f"Decision {self.name!r} on_route must return at least one target "
                            "or None."
                        )
                    return tuple(targets)
                raise AuthoringError(
                    f"Decision {self.name!r} on_route must return a node, node name, "
                    f"iterable of targets, or None; got {result!r}."
                )

            kernel_route = route
        return KernelDecisionNode(
            self.name,
            selection=self._selection,
            on_route=kernel_route,
            entry_list=kernel_entry_list,
            input_lists=kernel_input_lists,
            position=self._position,
        )


class Resource(Node):
    """A capacity-constrained resource node.

    ``service_time`` may be a fixed non-negative duration, a declarative
    :class:`~gliderx.distributions.Distribution` (the default service behavior
    samples it from the resource's RNG stream), or a callback
    ``(ctx, message)``. A callback may return a duration or call
    ``ctx.stay(duration)``; it must do exactly one of the two.

    ``on_release(ctx, message)`` runs when a scheduled service completes while
    the allocation is still counted in ``in_use``. It may modify the message,
    route it explicitly with ``ctx.send(...)``, or suppress automatic capacity
    release with ``ctx.hold_resource_release()`` for later release with
    ``ctx.release_resource(...)``. Without an explicit route the message is
    routed to resolved successors after the hook.
    """

    __slots__ = (
        "_capacity",
        "_entry_list_name",
        "_internal_list_name",
        "_on_release",
        "_position",
        "_service_distribution",
        "_service_time",
    )

    def __init__(
        self,
        name: str,
        *,
        capacity: CapacitySource = 1.0,
        service_time: ServiceSource = 0.0,
        entry_list: str | None = None,
        internal_list: str | None = None,
        position: RoutingPosition = "last",
        on_release: ReleaseHook | None = None,
    ) -> None:
        super().__init__(name)
        capacity_label = f"Resource {name!r} capacity"
        raw_capacity: object = cast("object", capacity)
        if isinstance(raw_capacity, Array):
            if raw_capacity.ndim != 1:
                raise AuthoringError(f"{capacity_label} array must be one-dimensional.")
            if raw_capacity.dtype is not int and raw_capacity.dtype is not float:
                raise AuthoringError(f"{capacity_label} array must have numeric dtype.")
            self._capacity: (
                float | Array | tuple[float, ...] | dict[int, float] | Callable[[int], float]
            ) = raw_capacity
        elif isinstance(raw_capacity, Mapping):
            capacity_mapping = cast("Mapping[object, object]", raw_capacity)
            parsed: dict[int, float] = {}
            for raw_key, raw_value in capacity_mapping.items():
                if isinstance(raw_key, bool) or not isinstance(raw_key, int):
                    raise AuthoringError(
                        f"{capacity_label} mapping keys must be integers, got {raw_key!r}."
                    )
                parsed[raw_key] = _positive(raw_value, label=f"{capacity_label}[{raw_key}]")
            if not parsed:
                raise AuthoringError(f"{capacity_label} mapping must not be empty.")
            self._capacity = parsed
        elif callable(raw_capacity):
            self._capacity = cast(
                "Callable[[int], float]",
                _callback(raw_capacity, label=capacity_label),
            )
        elif isinstance(raw_capacity, Sequence) and not isinstance(
            raw_capacity, (str, bytes, bytearray)
        ):
            sequence = cast("Sequence[object]", raw_capacity)
            if not sequence:
                raise AuthoringError(f"{capacity_label} sequence must not be empty.")
            self._capacity = tuple(
                _positive(item, label=f"{capacity_label}[{index}]")
                for index, item in enumerate(sequence)
            )
        else:
            self._capacity = _positive(raw_capacity, label=capacity_label)
        self._position: RoutingPosition = _routing_position(position)
        self._entry_list_name = (
            _list_name(f"EL_{name}", label=f"Resource {name!r} entry_list")
            if entry_list is None
            else _list_name(entry_list, label=f"Resource {name!r} entry_list")
        )
        self._internal_list_name = (
            _list_name(f"IL_{name}", label=f"Resource {name!r} internal_list")
            if internal_list is None
            else _list_name(internal_list, label=f"Resource {name!r} internal_list")
        )
        if self._entry_list_name == self._internal_list_name:
            raise AuthoringError(
                f"Resource {name!r} entry_list and internal_list must have distinct names."
            )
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
        self._on_release = (
            cast(
                "ReleaseHook",
                _callback(on_release, label=f"Resource {name!r} on_release"),
            )
            if on_release is not None
            else None
        )

    @property
    def capacity(self) -> float:
        """Static resource capacity, or an error when capacity is parametric."""
        if isinstance(self._capacity, float):
            return self._capacity
        raise AuthoringError(
            f"Resource {self.name!r} capacity is parametric and resolves per indexed "
            "instance or run."
        )

    @property
    def entry_list(self) -> str:
        """Declared entry-list name (share by passing it to another node)."""
        return self._entry_list_name

    @property
    def internal_list(self) -> str:
        """Declared internal-list name (share by passing it to another node)."""
        return self._internal_list_name

    def _resolve_collection_capacity(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_indexes: tuple[int, ...],
    ) -> float:
        label = f"Resource {name!r} capacity"
        source = self._capacity
        if isinstance(source, (int, float)) and not isinstance(source, bool):
            return _positive(source, label=label)
        if isinstance(source, Array):
            try:
                array_value: object = source[index]
            except IndexError as exc:
                raise AuthoringError(f"{label} array: {exc}") from exc
            return _positive(array_value, label=label)
        if isinstance(source, Mapping):
            capacity_mapping = cast("Mapping[int, float]", source)
            if set(capacity_mapping) != set(collection_indexes):
                raise AuthoringError(
                    f"{label} mapping keys must match collection indexes "
                    f"{collection_indexes!r}, got {tuple(sorted(capacity_mapping))!r}."
                )
            return _positive(capacity_mapping[index], label=label)
        if callable(source):
            return _positive(source(index), label=f"{label} for index {index}")
        capacity_sequence = cast("Sequence[float]", source)
        if len(capacity_sequence) != len(collection_indexes):
            raise AuthoringError(
                f"{label} sequence length {len(capacity_sequence)} does not match "
                f"collection size {len(collection_indexes)}."
            )
        return _positive(capacity_sequence[position], label=label)

    def _configure_collection_clone(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_name: str,
        prototype_name: str,
        collection_indexes: tuple[int, ...],
    ) -> None:
        del collection_name
        self._entry_list_name = _clone_list_name(
            self._entry_list_name,
            prefix="EL",
            prototype_name=prototype_name,
            clone_name=name,
        )
        self._internal_list_name = _clone_list_name(
            self._internal_list_name,
            prefix="IL",
            prototype_name=prototype_name,
            clone_name=name,
        )
        self._capacity = self._resolve_collection_capacity(
            name=name,
            index=index,
            position=position,
            collection_indexes=collection_indexes,
        )

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        return (
            (self._entry_list_name, ListKind.ENTRY),
            (self._internal_list_name, ListKind.INTERNAL),
        )

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        if not isinstance(self._capacity, float):
            raise AuthoringError(
                f"Resource {self.name!r} capacity is parametric; add it through a NodeCollection."
            )
        capacity = self._capacity
        distribution = self._service_distribution
        kernel_release: Callable[[KernelNodeContext, KernelMessage], None] | None = None
        if self._on_release is not None:
            user_release = self._on_release

            def release(kernel_ctx: KernelNodeContext, kernel_message: KernelMessage) -> None:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
                user_release(ctx, view)

            kernel_release = release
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
                capacity=capacity,
                service_time=kernel_distribution_service,
                entry_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                    self._entry_list_name, kind=ListKind.ENTRY
                ),
                internal_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                    self._internal_list_name, kind=ListKind.INTERNAL
                ),
                position=self._position,
                on_release=kernel_release,
            )

        service = self._service_time
        if not callable(service):
            return KernelResourceNode(
                self.name,
                capacity=capacity,
                service_time=cast("float", service),
                entry_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                    self._entry_list_name, kind=ListKind.ENTRY
                ),
                internal_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                    self._internal_list_name, kind=ListKind.INTERNAL
                ),
                position=self._position,
                on_release=kernel_release,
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

        return KernelResourceNode(
            self.name,
            capacity=capacity,
            service_time=kernel_service,
            entry_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._entry_list_name, kind=ListKind.ENTRY
            ),
            internal_list=session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._internal_list_name, kind=ListKind.INTERNAL
            ),
            position=self._position,
            on_release=kernel_release,
        )


class Exit(Node):
    """A node that processes messages and destroys them unless its hook routes them."""

    __slots__ = ("_entry_list_name", "_on_receive")

    def __init__(
        self,
        name: str,
        *,
        on_receive: ReceiveHook | None = None,
        entry_list: str | None = None,
    ) -> None:
        super().__init__(name)
        self._entry_list_name = (
            _list_name(f"EL_{name}", label=f"Exit {name!r} entry_list")
            if entry_list is None
            else _list_name(entry_list, label=f"Exit {name!r} entry_list")
        )
        self._on_receive = (
            cast("ReceiveHook", _callback(on_receive, label=f"Exit {name!r} on_receive"))
            if on_receive is not None
            else None
        )

    @property
    def entry_list(self) -> str:
        """Declared entry-list name (share by passing it to another node)."""
        return self._entry_list_name

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        return ((self._entry_list_name, ListKind.ENTRY),)

    def _configure_collection_clone(
        self,
        *,
        name: str,
        index: int,
        position: int,
        collection_name: str,
        prototype_name: str,
        collection_indexes: tuple[int, ...],
    ) -> None:
        del index, position, collection_name, collection_indexes
        self._entry_list_name = _clone_list_name(
            self._entry_list_name,
            prefix="EL",
            prototype_name=prototype_name,
            clone_name=name,
        )

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        entry_list = session._message_list(  # pyright: ignore[reportPrivateUsage]
            self._entry_list_name, kind=ListKind.ENTRY
        )
        if self._on_receive is None:
            return KernelExitNode(self.name, entry_list=entry_list)
        user_callback = self._on_receive

        def kernel_receive(kernel_ctx: KernelNodeContext, kernel_message: KernelMessage) -> None:
            ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
            view = session._wrap(kernel_message)  # pyright: ignore[reportPrivateUsage]
            user_callback(ctx, view)

        return KernelExitNode(self.name, on_receive=kernel_receive, entry_list=entry_list)


class General(Node):
    """A user-programmed node with explicit optional lists.

    General nodes receive no implicit entry or internal list and never alias
    lists with successors. Pass explicit list names to ``entry_list`` and/or
    ``internal_list``; using the same name on another node shares that list
    explicitly. ``on_scan(ctx)`` runs when the node is marked dirty (returning
    ``True`` requests another scan of this node); ``on_activate(ctx)`` runs on
    scheduled activation.
    """

    __slots__ = ("_entry_list_name", "_internal_list_name", "_on_activate", "_on_scan")

    def __init__(
        self,
        name: str,
        *,
        entry_list: str | None = None,
        internal_list: str | None = None,
        on_scan: GeneralScanHook | None = None,
        on_activate: ActivationHook | None = None,
    ) -> None:
        super().__init__(name)
        self._entry_list_name = (
            None
            if entry_list is None
            else _list_name(entry_list, label=f"General {name!r} entry_list")
        )
        self._internal_list_name = (
            None
            if internal_list is None
            else _list_name(internal_list, label=f"General {name!r} internal_list")
        )
        if self._entry_list_name is not None and self._entry_list_name == self._internal_list_name:
            raise AuthoringError(
                f"General {name!r} entry_list and internal_list must have distinct names."
            )
        self._on_scan = (
            cast("GeneralScanHook", _callback(on_scan, label=f"General {name!r} on_scan"))
            if on_scan is not None
            else None
        )
        self._on_activate = (
            cast(
                "ActivationHook",
                _callback(on_activate, label=f"General {name!r} on_activate"),
            )
            if on_activate is not None
            else None
        )

    @property
    def entry_list(self) -> str | None:
        """Explicit entry-list name, or ``None``."""
        return self._entry_list_name

    @property
    def internal_list(self) -> str | None:
        """Explicit internal-list name, or ``None``."""
        return self._internal_list_name

    def _list_requirements(self) -> tuple[tuple[str, ListKind], ...]:
        requirements: list[tuple[str, ListKind]] = []
        if self._entry_list_name is not None:
            requirements.append((self._entry_list_name, ListKind.ENTRY))
        if self._internal_list_name is not None:
            requirements.append((self._internal_list_name, ListKind.INTERNAL))
        return tuple(requirements)

    def _build_kernel_node(self, session: SimulationSession) -> KernelNode:
        entry_list = (
            None
            if self._entry_list_name is None
            else session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._entry_list_name, kind=ListKind.ENTRY
            )
        )
        internal_list = (
            None
            if self._internal_list_name is None
            else session._message_list(  # pyright: ignore[reportPrivateUsage]
                self._internal_list_name, kind=ListKind.INTERNAL
            )
        )
        kernel_scan: Callable[[KernelNodeContext], bool | None] | None = None
        if self._on_scan is not None:
            user_scan = self._on_scan

            def scan(kernel_ctx: KernelNodeContext) -> bool | None:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                result: object = cast("object", user_scan(ctx))
                if result is not None and type(result) is not bool:
                    raise AuthoringError(f"General {self.name!r} on_scan must return bool or None.")
                return result

            kernel_scan = scan
        kernel_activate: Callable[[KernelNodeContext], None] | None = None
        if self._on_activate is not None:
            user_activate = self._on_activate

            def activate(kernel_ctx: KernelNodeContext) -> None:
                ctx = session._context(kernel_ctx, self)  # pyright: ignore[reportPrivateUsage]
                user_activate(ctx)

            kernel_activate = activate
        return KernelGeneralNode(
            self.name,
            entry_list=entry_list,
            internal_list=internal_list,
            on_scan=kernel_scan,
            on_activate=kernel_activate,
        )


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
    def index(self) -> int | None:
        """Index of the executing node instance, or ``None`` for singleton nodes."""
        return self._node.index

    @property
    def collection(self) -> str | None:
        """Indexed collection name of the executing node, or ``None``."""
        return self._node.collection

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

    def curve(self, name: str) -> Curve:
        """Return a named curve attached to the model being run."""
        return self._session._model.curve(name)  # pyright: ignore[reportPrivateUsage]

    @property
    def inputs(self) -> dict[str, SpecScalar]:
        """Resolved scenario-input values for the current run."""
        return self._session.inputs

    def input(self, name: str) -> SpecScalar:
        """Return one resolved scenario-input value by name."""
        return self._session.input(name)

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
        *,
        position: RoutingPosition = "last",
    ) -> tuple[Message, ...]:
        """Route ``message`` using successors (``None``) or explicit node targets.

        Targets may be authoring node objects or node names. Multiple targets
        receive independent typed copies. ``position`` inserts at the end of
        each entry list (``"last"``, default) or at the front (``"first"``). The
        returned tuple contains the delivered live messages.
        """
        resolved_position = _routing_position(position)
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
        delivered = self._kernel_ctx.send(kernel_message, names, position=resolved_position)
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

    def inter_activate(self, delay: float) -> EventHandle:
        """Schedule this node's next activation after ``delay`` (legacy ``IT``)."""
        return self._kernel_ctx.inter_activate(delay)

    def activate_now(self, node: Node | str | None = None) -> None:
        """Activate a schedulable node immediately in the current event batch."""
        target = self._node.name if node is None else self._resolve_target(node)
        self._kernel_ctx.activate_now(target)

    def deactivate(self, node: Node | str | None = None) -> int:
        """Cancel pending scheduled activations for a node (legacy ``DEACT``).

        Returns the number of cancelled events. Deactivating the current node
        also suppresses an implicit Input reschedule from the same activation.
        """
        target = self._node.name if node is None else self._resolve_target(node)
        return self._kernel_ctx.deactivate(target)

    @property
    def is_scanning(self) -> bool:
        """Whether the current callback is executing during a node scan."""
        return self._kernel_ctx.is_scanning

    @property
    def scan_number(self) -> int:
        """1-based scan count of the current node in the current event batch."""
        return self._kernel_ctx.scan_number

    @property
    def first_scan(self) -> bool:
        """Whether this is the first scan of the current node in the event batch."""
        return self._kernel_ctx.first_scan

    @property
    def reaction_pass(self) -> int:
        """1-based network scan pass within the current event batch."""
        return self._kernel_ctx.reaction_pass

    @property
    def scan_stopped(self) -> bool:
        """Whether the current scan has been stopped by ``ctx.stop_scan()``."""
        return self._kernel_ctx.scan_stopped

    @property
    def self_deactivated(self) -> bool:
        """Whether the current node was deactivated during this activation."""
        return self._kernel_ctx.self_deactivated

    def stop_scan(self) -> None:
        """Stop the current scan after the message/hook in progress (legacy ``STOPSCAN``)."""
        self._kernel_ctx.stop_scan()

    def restart_scan(self) -> None:
        """Request another scan from the start after this one (legacy ``BEGINSCAN``)."""
        self._kernel_ctx.restart_scan()

    def once_per_event(self, token: str = "default") -> bool:
        """Return ``True`` only once for this node/token in the current event batch."""
        return self._kernel_ctx.once_per_event(token)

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
        resolved_unit, resolved_description = _resolve_metric_metadata(
            self._session._model,  # pyright: ignore[reportPrivateUsage]
            name,
            unit=unit,
            description=description,
        )
        self._session._builder.set_metric(  # pyright: ignore[reportPrivateUsage]
            name,
            value,
            unit=resolved_unit,
            description=resolved_description,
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
        """Append an ad-hoc trajectory observation at ``at_time`` (default: now)."""
        time = self.now if at_time is None else at_time
        self._session._builder.observe(  # pyright: ignore[reportPrivateUsage]
            name, value, time, unit=unit, description=description
        )

    def sample(
        self,
        trajectory: str | TrajectoryRecorder,
        value: float,
        *,
        at_time: float | None = None,
    ) -> None:
        """Sample a value into a declared trajectory recorder.

        With ``at_time=None`` the sample is timestamped at the current event
        time; an explicit simulation time can be supplied to record a sample for
        that time. Times must be non-decreasing per recorder.
        """
        if isinstance(trajectory, str):
            name = trajectory
        elif _is_trajectory_recorder(trajectory):
            name = trajectory.name
        else:
            raise AuthoringError(
                "ctx.sample() trajectory must be a recorder name or TrajectoryRecorder."
            )
        recorder = self._session.trajectory_recorder(name)
        recorder.sample(value, self.now if at_time is None else at_time)

    def trajectory_recorder(self, name: str) -> TrajectoryRecorder:
        """Return the current run's mutable trajectory recorder by name."""
        return self._session.trajectory_recorder(name)

    def record_row(
        self,
        table: str | TableRecorder,
        values: Mapping[str, object] | Sequence[object] | None = None,
        /,
        **columns: object,
    ) -> None:
        """Append one row to a declared table recorder.

        Pass a mapping or ordered sequence as ``values``, or keyword arguments
        named after the table columns (but not both).
        """
        if isinstance(table, str):
            name = table
        elif _is_table_recorder(table):
            name = table.name
        else:
            raise AuthoringError("ctx.record_row() table must be a recorder name or TableRecorder.")
        if values is None:
            if not columns:
                raise AuthoringError(
                    "ctx.record_row() requires a values mapping/sequence or keyword columns."
                )
            row: object = columns
        else:
            if columns:
                raise AuthoringError(
                    "ctx.record_row() accepts values mapping/sequence or keyword columns, not both."
                )
            row = values
        recorder = self._session.table_recorder(name)
        recorder.record(cast("Mapping[str, object] | Sequence[object]", row))

    def table_recorder(self, name: str) -> TableRecorder:
        """Return the current run's mutable table recorder by name."""
        return self._session.table_recorder(name)

    def queue_length(self, node: Node | str) -> int:
        """Return the number of messages waiting in a node's entry list(s).

        For a Resource node this is its waiting queue (``EL_<name>``), excluding
        messages already in service. Line, Gate, Exit, and General nodes return
        their entry-list length; a Decision node returns the sum across its
        per-predecessor lists. Use :meth:`list_length` for internal or shared
        lists by name.
        """
        name = self._resolve_target(node)
        runtime = self._session._runtime  # pyright: ignore[reportPrivateUsage]
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        kernel_node = runtime.get_node(name)
        entry_lists = kernel_node.entry_lists
        if not entry_lists:
            raise AuthoringError(f"Node {name!r} has no entry list.")
        return sum(len(entry_list) for entry_list in entry_lists)

    def list_length(self, list_name: str) -> int:
        """Return the current length of a kernel message list by name."""
        return len(self._session._get_list(list_name))  # pyright: ignore[reportPrivateUsage]

    def list_statistics(self, list_name: str) -> QueueSummary:
        """Return the current statistics snapshot for a message list."""
        tracker = self._session._queue_tracker(list_name)  # pyright: ignore[reportPrivateUsage]
        return tracker.summary(self.now)

    def list_entries(self, list_name: str) -> int:
        """Return entries into the list since the last statistics reset (legacy ``ENTR``)."""
        return self.list_statistics(list_name).entries

    def list_max_length(self, list_name: str) -> int:
        """Return peak list length since the last statistics reset (legacy ``MAXL``)."""
        return self.list_statistics(list_name).max_length

    def list_min_length(self, list_name: str) -> float:
        """Return minimum time-weighted length since reset (legacy ``MINL``)."""
        return self.list_statistics(list_name).length_min

    def list_mean_length(self, list_name: str) -> float:
        """Return time-weighted mean length since reset (legacy ``MEDL``)."""
        return self.list_statistics(list_name).length_mean

    def list_length_std_dev(self, list_name: str) -> float:
        """Return time-weighted length standard deviation (legacy ``DMEDL``)."""
        return self.list_statistics(list_name).length_std_dev

    def list_wait_mean(self, list_name: str) -> float | None:
        """Return mean completed stay/wait since reset (legacy ``MSTL``)."""
        return self.list_statistics(list_name).wait_mean

    def list_wait_std_dev(self, list_name: str) -> float | None:
        """Return standard deviation of completed waits since reset (legacy ``DMSTL``)."""
        return self.list_statistics(list_name).wait_std_dev

    def list_empty_time(self, list_name: str) -> float:
        """Return total empty-list time since reset (legacy ``TFREE``)."""
        return self.list_statistics(list_name).empty_time

    def list_messages(self, list_name: str) -> tuple[Message, ...]:
        """Return live typed views of messages in a kernel list, in list order."""
        message_list = self._session._get_list(list_name)  # pyright: ignore[reportPrivateUsage]
        return tuple(
            self._session._wrap(message)  # pyright: ignore[reportPrivateUsage]
            for message in message_list.messages()
        )

    def take_message(self, list_name: str, index: int = 0) -> Message | None:
        """Remove and return a live message from a kernel list, or ``None`` if empty.

        The list is resolved by its explicit name (for example ``EL_batch`` or a
        shared list). ``index`` addresses messages in current list order.
        """
        raw_index: object = cast("object", index)
        if isinstance(raw_index, bool) or not isinstance(raw_index, int):
            raise AuthoringError(f"Message index must be an integer, got {index!r}.")
        message_list = self._session._get_list(list_name)  # pyright: ignore[reportPrivateUsage]
        messages = message_list.messages()
        if not messages:
            return None
        if index < 0 or index >= len(messages):
            raise AuthoringError(
                f"Message index {index} is out of range for list {list_name!r} "
                f"with {len(messages)} message(s)."
            )
        message = message_list.remove(messages[index], at_time=self.now)
        return self._session._wrap(message)  # pyright: ignore[reportPrivateUsage]

    def _runtime_node(self, node: Node | str | None) -> KernelNode:
        target = self._node.name if node is None else self._resolve_target(node)
        runtime = self._session._runtime  # pyright: ignore[reportPrivateUsage]
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        return runtime.get_node(target)

    def _gate_node(self, node: Node | str | None) -> KernelGateNode:
        kernel_node = self._runtime_node(node)
        if not isinstance(kernel_node, KernelGateNode):
            raise AuthoringError(f"Node {kernel_node.id!r} is not a Gate node.")
        return kernel_node

    def _resource_node(self, node: Node | str | None = None) -> KernelResourceNode:
        kernel_node = self._runtime_node(node)
        if not isinstance(kernel_node, KernelResourceNode):
            raise AuthoringError(f"Node {kernel_node.id!r} is not a Resource node.")
        return kernel_node

    def gate_is_open(self, node: Node | str | None = None) -> bool:
        """Return the current open state of a Gate node (default: current node)."""
        return self._gate_node(node).is_open

    def set_gate_open(self, is_open: bool, node: Node | str | None = None) -> None:
        """Set a Gate node's open state and mark it for scanning."""
        validated = _bool_flag(is_open, label="Gate is_open")
        self._gate_node(node).is_open = validated

    def toggle_gate(self, node: Node | str | None = None) -> bool:
        """Toggle a Gate node's state and return the new state."""
        gate = self._gate_node(node)
        gate.toggle()
        return gate.is_open

    def resource_capacity(self, node: Node | str | None = None) -> float:
        """Return a Resource node's current capacity (default: current node)."""
        target = self._node.name if node is None else self._resolve_target(node)
        return self._kernel_ctx.resource_capacity(target)

    def set_resource_capacity(self, capacity: float, node: Node | str | None = None) -> None:
        """Update a Resource node's capacity at the current simulation time."""
        validated = _positive(capacity, label="Resource capacity")
        target = self._node.name if node is None else self._resolve_target(node)
        self._kernel_ctx.set_resource_capacity(validated, target)

    def resource_in_use(self, node: Node | str | None = None) -> float:
        """Return total capacity currently counted as in use (active plus held)."""
        return self._resource_node(node).in_use

    def resource_available(self, node: Node | str | None = None) -> float:
        """Return Resource capacity currently available for admission."""
        return self._resource_node(node).available

    def held_resource_capacity(self, node: Node | str | None = None) -> float:
        """Return retained capacity held after service completion."""
        return self._resource_node(node).held_in_use

    def hold_resource_release(self) -> None:
        """Retain the departing allocation's capacity for later release (legacy ``NOTFREE``)."""
        self._kernel_ctx.hold_resource_release()

    def release_resource(
        self,
        node: Node | str | None = None,
        amount: float = 1.0,
    ) -> float:
        """Release held Resource capacity and return the freed amount (legacy ``FREE``)."""
        validated = _positive(amount, label="Resource release amount")
        target = self._node.name if node is None else self._resolve_target(node)
        return self._kernel_ctx.release_resource(target, validated)

    def tabulate(self, value: float, table: str | FrequencyTable) -> int:
        """Add one observation to a run frequency table and return its class index."""
        if isinstance(table, str):
            table_name = table
        elif _is_frequency_table_instance(table):
            table_name = table.name
        else:
            raise AuthoringError(
                "ctx.tabulate() table must be a frequency table name or FrequencyTable."
            )
        return self._session.frequency_table(table_name).add(value)

    def frequency_table(self, name: str) -> FrequencyTable:
        """Return the current run's frequency table by name."""
        return self._session.frequency_table(name)

    def clear_statistics(
        self,
        *,
        nodes: Node | str | Iterable[Node | str] | None = None,
        lists: str | Iterable[str] | None = None,
        tables: str | Iterable[str] | None = None,
    ) -> None:
        """Reset selected automatic statistics at the current time (legacy ``CLRSTAT``).

        With no selectors, resets all queue/list, resource, and exit statistics
        as well as all frequency tables. ``nodes`` resets trackers associated
        with the specified nodes, ``lists`` resets named queue trackers, and
        ``tables`` resets named frequency tables. Simulation state (list
        contents, active/held allocations, messages, schedules, RNG streams) is
        not modified.
        """
        self._session.clear_statistics(
            self.now,
            nodes=nodes,
            lists=lists,
            tables=tables,
        )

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
            first_observation = True
        else:
            if isinstance(existing.value, bool) or not isinstance(existing.value, (int, float)):
                raise AuthoringError(f"Metric {name!r} is not numeric and cannot be incremented.")
            base = existing.value
            existing_unit = existing.unit
            existing_description = existing.description
            first_observation = False
        delta = _numeric_metric(amount, label="Metric increment")
        new_value = base + delta
        resolved_unit, resolved_description = _resolve_metric_metadata(
            self._session._model,  # pyright: ignore[reportPrivateUsage]
            name,
            unit=unit,
            description=description,
            existing_unit=existing_unit,
            existing_description=existing_description,
            first_observation=first_observation,
        )
        builder.set_metric(
            name,
            new_value,
            unit=resolved_unit,
            description=resolved_description,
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


class NodeCollection[NodeT: Node]:
    """Ordered collection of independent indexed node instances.

    ``indexes`` gives explicit integer indexes (for example ``range(1, 5)`` for
    legacy GLIDER ``[1..4]``); alternatively ``count`` and ``start`` create
    ``range(start, start + count)`` (Pythonic 0-based by default). Indexing the
    collection uses those exact integer indexes and never wraps or offsets them.
    """

    __slots__ = (
        "_indexes",
        "_model",
        "_name",
        "_nodes",
        "_nodes_by_index",
        "_prototype",
    )

    def __init__(
        self,
        prototype: NodeT,
        *,
        count: int | None = None,
        indexes: Iterable[int] | None = None,
        start: int = 0,
        name: str | None = None,
    ) -> None:
        if prototype._model is not None:  # pyright: ignore[reportPrivateUsage]
            raise AuthoringError(
                f"NodeCollection prototype {prototype.name!r} already belongs to a model."
            )
        if prototype.index is not None:
            raise AuthoringError(
                f"NodeCollection prototype {prototype.name!r} must not already be indexed."
            )
        if count is not None and indexes is not None:
            raise AuthoringError("NodeCollection accepts either count or indexes, not both.")
        if indexes is not None:
            if isinstance(indexes, (str, bytes, bytearray)):
                raise AuthoringError("NodeCollection indexes must be an iterable of integers.")
            try:
                raw_indexes: tuple[object, ...] = tuple(cast("Iterable[object]", indexes))
            except TypeError as exc:
                raise AuthoringError(
                    "NodeCollection indexes must be an iterable of integers."
                ) from exc
            if not raw_indexes:
                raise AuthoringError("NodeCollection indexes must not be empty.")
        else:
            if count is None:
                raise AuthoringError("NodeCollection requires count=... or indexes=...")
            if type(count) is not int or count <= 0:
                raise AuthoringError(
                    f"NodeCollection count must be a positive integer, got {count!r}."
                )
            if type(start) is not int or start < 0:
                raise AuthoringError(
                    f"NodeCollection start must be a non-negative integer, got {start!r}."
                )
            raw_indexes = tuple(range(start, start + count))

        resolved_indexes: list[int] = []
        seen: set[int] = set()
        for raw_index in raw_indexes:
            if isinstance(raw_index, bool) or not isinstance(raw_index, int):
                raise AuthoringError(f"NodeCollection indexes must be integers, got {raw_index!r}.")
            if raw_index < 0:
                raise AuthoringError(
                    f"NodeCollection indexes must be non-negative, got {raw_index!r}."
                )
            if raw_index in seen:
                raise AuthoringError(f"NodeCollection index {raw_index} is listed more than once.")
            seen.add(raw_index)
            resolved_indexes.append(raw_index)
        index_values = tuple(resolved_indexes)
        collection_name = (
            prototype.name if name is None else _identifier(name, label="NodeCollection name")
        )
        nodes = tuple(
            cast(
                "NodeT",
                prototype._clone_for_collection(  # pyright: ignore[reportPrivateUsage]
                    name=f"{collection_name}_{index}",
                    index=index,
                    position=position,
                    collection_name=collection_name,
                    prototype_name=prototype.name,
                    collection_indexes=index_values,
                ),
            )
            for position, index in enumerate(index_values)
        )
        self._prototype = prototype
        self._name = collection_name
        self._indexes = index_values
        self._nodes = nodes
        self._nodes_by_index = dict(zip(index_values, nodes, strict=True))
        self._model: Model | None = None

    @property
    def name(self) -> str:
        """Collection base name."""
        return self._name

    @property
    def prototype(self) -> NodeT:
        """Template node used to create the instances."""
        return self._prototype

    @property
    def indexes(self) -> tuple[int, ...]:
        """Explicit instance indexes in declaration order."""
        return self._indexes

    @property
    def nodes(self) -> tuple[NodeT, ...]:
        """Concrete node instances in declaration order."""
        return self._nodes

    def __len__(self) -> int:
        return len(self._nodes)

    def __iter__(self) -> Iterator[NodeT]:
        return iter(self._nodes)

    def __getitem__(self, index: int) -> NodeT:
        if type(index) is not int:
            raise TypeError(f"NodeCollection indexes must be integers, got {index!r}.")
        node = self._nodes_by_index.get(index)
        if node is None:
            raise IndexError(
                f"NodeCollection {self._name!r} has no index {index}; "
                f"available indexes: {self._indexes!r}."
            )
        return node

    def __repr__(self) -> str:
        return (
            f"NodeCollection(name={self._name!r}, indexes={self._indexes!r}, "
            f"node_type={type(self._prototype).__name__})"
        )


class Model:
    """Reusable object-oriented model definition."""

    __slots__ = (
        "_connections",
        "_curves",
        "_description",
        "_groups",
        "_initial_activations",
        "_inputs",
        "_metrics",
        "_name",
        "_nodes_by_name",
        "_nodes_order",
        "_table_recorders",
        "_tables",
        "_trajectory_recorders",
    )

    def __init__(self, name: str, *, description: str = "") -> None:
        self._name = _identifier(name, label="Model name")
        self._description = description
        self._nodes_order: list[Node] = []
        self._nodes_by_name: dict[str, Node] = {}
        self._groups: list[tuple[Node, ...]] = []
        self._connections: dict[str, tuple[str, ...]] = {}
        self._initial_activations: list[_InitialActivation] = []
        self._curves: dict[str, Curve] = {}
        self._tables: dict[str, FrequencyTable] = {}
        self._inputs: dict[str, ScenarioInput] = {}
        self._metrics: dict[str, MetricDefinition] = {}
        self._trajectory_recorders: dict[str, TrajectoryRecorder] = {}
        self._table_recorders: dict[str, TableRecorder] = {}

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

    @property
    def curves(self) -> dict[str, Curve]:
        """Named curves attached to this model, in declaration order."""
        return dict(self._curves)

    def get_curve(self, name: str) -> Curve | None:
        """Return an attached curve by name, or ``None`` when absent."""
        return self._curves.get(name)

    def curve(self, name: str) -> Curve:
        """Return an attached curve by name, raising ``AuthoringError`` when absent."""
        curve = self._curves.get(name)
        if curve is None:
            raise AuthoringError(f"Model {self._name!r} has no curve named {name!r}.")
        return curve

    @overload
    def add_curve(self, curve: Curve, /, *, name: str | None = None) -> Curve: ...

    @overload
    def add_curve(self, name: str, curve: Curve, /) -> Curve: ...

    def add_curve(
        self,
        curve_or_name: Curve | str,
        curve: Curve | None = None,
        /,
        *,
        name: str | None = None,
    ) -> Curve:
        """Attach a named curve to this model and return the named curve.

        Pass ``add_curve(curve)`` when the curve already has a name (or supply
        ``name=...``), or ``add_curve(name, curve)`` for an explicit model name.
        """
        if isinstance(curve_or_name, str):
            if curve is None:
                raise AuthoringError("model.add_curve(name, curve) requires a Curve.")
            if name is not None:
                raise AuthoringError(
                    "Pass the curve name either positionally or as name=..., not both."
                )
            resolved_name = _identifier(curve_or_name, label="Curve name")
            if not _is_curve_instance(curve):
                raise AuthoringError("model.add_curve() requires a Curve instance.")
            candidate = curve
        else:
            if curve is not None:
                raise AuthoringError("model.add_curve() received more than one curve.")
            if not _is_curve_instance(curve_or_name):
                raise AuthoringError("model.add_curve() requires a Curve instance.")
            candidate = curve_or_name
            resolved_name = (
                _identifier(name, label="Curve name") if name is not None else candidate.name
            )
            if resolved_name is None:
                raise AuthoringError(
                    f"Curve {candidate.mode.value!r} must have a name before it can be added; "
                    "set name=... or pass model.add_curve(name, curve)."
                )
        if candidate.name is not None and candidate.name != resolved_name:
            raise AuthoringError(
                f"Curve is already named {candidate.name!r} and cannot be attached as "
                f"{resolved_name!r}."
            )
        if resolved_name in self._curves:
            raise AuthoringError(
                f"Curve name {resolved_name!r} is already used in model {self._name!r}."
            )
        named_curve = (
            candidate if candidate.name == resolved_name else candidate.with_name(resolved_name)
        )
        self._curves[resolved_name] = named_curve
        return named_curve

    def curve_specs(self) -> tuple[CurveSpec, ...]:
        """Return portable curve specifications in model declaration order."""
        return tuple(curve.to_spec(curve_name) for curve_name, curve in self._curves.items())

    @property
    def tables(self) -> dict[str, FrequencyTable]:
        """Frequency-table definitions attached to this model, in declaration order."""
        return dict(self._tables)

    def get_table(self, name: str) -> FrequencyTable | None:
        """Return an attached frequency-table definition by name, or ``None``."""
        return self._tables.get(name)

    def table(self, name: str) -> FrequencyTable:
        """Return an attached frequency-table definition, raising when absent."""
        table = self._tables.get(name)
        if table is None:
            raise AuthoringError(f"Model {self._name!r} has no frequency table named {name!r}.")
        return table

    @overload
    def add_table(self, table: FrequencyTable, /, *, name: str | None = None) -> FrequencyTable: ...

    @overload
    def add_table(self, name: str, table: FrequencyTable, /) -> FrequencyTable: ...

    def add_table(
        self,
        table_or_name: FrequencyTable | str,
        table: FrequencyTable | None = None,
        /,
        *,
        name: str | None = None,
    ) -> FrequencyTable:
        """Attach a frequency-table definition to this model and return it.

        Every run creates a fresh zero-count copy of each attached table. Pass
        ``add_table(table)`` when the table is already named (or supply
        ``name=...``), or ``add_table(name, table)`` for an explicit model name.
        """
        if isinstance(table_or_name, str):
            if table is None:
                raise AuthoringError("model.add_table(name, table) requires a FrequencyTable.")
            if name is not None:
                raise AuthoringError(
                    "Pass the table name either positionally or as name=..., not both."
                )
            resolved_name = _identifier(table_or_name, label="Frequency table name")
            if not _is_frequency_table_instance(table):
                raise AuthoringError("model.add_table() requires a FrequencyTable instance.")
            candidate = table
        else:
            if table is not None:
                raise AuthoringError("model.add_table() received more than one table.")
            if not _is_frequency_table_instance(table_or_name):
                raise AuthoringError("model.add_table() requires a FrequencyTable instance.")
            candidate = table_or_name
            resolved_name = (
                _identifier(name, label="Frequency table name")
                if name is not None
                else candidate.name
            )
        if candidate.name != resolved_name:
            raise AuthoringError(
                f"Frequency table is already named {candidate.name!r} and cannot be attached "
                f"as {resolved_name!r}."
            )
        if (
            resolved_name in self._tables
            or resolved_name in self._trajectory_recorders
            or resolved_name in self._table_recorders
        ):
            raise AuthoringError(
                f"Table or recorder name {resolved_name!r} is already used in model {self._name!r}."
            )
        self._tables[resolved_name] = candidate
        return candidate

    @property
    def inputs(self) -> dict[str, ScenarioInput]:
        """Scenario-input definitions attached to this model, in declaration order."""
        return dict(self._inputs)

    def get_input(self, name: str) -> ScenarioInput | None:
        """Return an attached scenario-input definition by name, or ``None``."""
        return self._inputs.get(name)

    def input(self, name: str) -> ScenarioInput:
        """Return an attached scenario-input definition, raising when absent."""
        definition = self._inputs.get(name)
        if definition is None:
            raise AuthoringError(f"Model {self._name!r} has no scenario input named {name!r}.")
        return definition

    @overload
    def add_input(self, input: ScenarioInput, /) -> ScenarioInput: ...

    @overload
    def add_input(
        self,
        name: str,
        default: object,
        /,
        *,
        value_type: ValueType
        | str
        | type[float]
        | type[int]
        | type[bool]
        | type[str]
        | None = None,
        constraint: FieldConstraint | None = None,
        description: str = "",
    ) -> ScenarioInput: ...

    def add_input(
        self,
        input_or_name: ScenarioInput | str,
        default: object = _MISSING,
        /,
        *,
        value_type: ValueType
        | str
        | type[float]
        | type[int]
        | type[bool]
        | type[str]
        | None = None,
        constraint: FieldConstraint | None = None,
        description: str = "",
    ) -> ScenarioInput:
        """Attach and return a validated scenario-input definition (legacy ``INTI``)."""
        if isinstance(input_or_name, str):
            if default is _MISSING:
                raise AuthoringError(
                    "model.add_input(name, default, ...) requires a default value."
                )
            candidate = ScenarioInput(
                input_or_name,
                default,
                value_type=value_type,
                constraint=constraint,
                description=description,
            )
        else:
            if (
                default is not _MISSING
                or value_type is not None
                or constraint is not None
                or description
            ):
                raise AuthoringError(
                    "model.add_input() accepts either a ScenarioInput or name/default options."
                )
            if not _is_scenario_input_instance(input_or_name):
                raise AuthoringError(
                    "model.add_input() requires a ScenarioInput or name/default value."
                )
            candidate = input_or_name
        if candidate.name in self._inputs:
            raise AuthoringError(
                f"Scenario input name {candidate.name!r} is already used in model {self._name!r}."
            )
        self._inputs[candidate.name] = candidate
        return candidate

    def resolve_inputs(
        self, overrides: Mapping[str, object] | None = None
    ) -> dict[str, SpecScalar]:
        """Resolve defaults plus validated scenario overrides before a run."""
        raw_overrides = _input_overrides(overrides)
        if raw_overrides is not None:
            unknown = sorted(set(raw_overrides) - set(self._inputs))
            if unknown:
                names = ", ".join(repr(name) for name in unknown)
                raise AuthoringError(
                    f"Unknown scenario input(s) for model {self._name!r}: {names}."
                )
        resolved: dict[str, SpecScalar] = {}
        for name, definition in self._inputs.items():
            value: object
            if raw_overrides is not None and name in raw_overrides:
                value = raw_overrides[name]
            else:
                value = definition.default
            resolved[name] = definition.validate(value)
        return resolved

    @property
    def trajectory_recorders(self) -> dict[str, TrajectoryRecorder]:
        """Named trajectory recorder definitions attached to this model."""
        return dict(self._trajectory_recorders)

    @property
    def table_recorders(self) -> dict[str, TableRecorder]:
        """Named table recorder definitions attached to this model."""
        return dict(self._table_recorders)

    def get_trajectory_recorder(self, name: str) -> TrajectoryRecorder | None:
        """Return an attached trajectory recorder definition, or ``None``."""
        return self._trajectory_recorders.get(name)

    def trajectory_recorder(self, name: str) -> TrajectoryRecorder:
        """Return an attached trajectory recorder definition, raising when absent."""
        recorder = self._trajectory_recorders.get(name)
        if recorder is None:
            raise AuthoringError(f"Model {self._name!r} has no trajectory recorder named {name!r}.")
        return recorder

    def get_table_recorder(self, name: str) -> TableRecorder | None:
        """Return an attached table recorder definition, or ``None``."""
        return self._table_recorders.get(name)

    def table_recorder(self, name: str) -> TableRecorder:
        """Return an attached table recorder definition, raising when absent."""
        recorder = self._table_recorders.get(name)
        if recorder is None:
            raise AuthoringError(f"Model {self._name!r} has no table recorder named {name!r}.")
        return recorder

    @overload
    def add_recorder(self, recorder: TrajectoryRecorder, /) -> TrajectoryRecorder: ...

    @overload
    def add_recorder(self, recorder: TableRecorder, /) -> TableRecorder: ...

    def add_recorder(
        self, recorder: TrajectoryRecorder | TableRecorder, /
    ) -> TrajectoryRecorder | TableRecorder:
        """Attach a named trajectory or table recorder definition to this model."""
        if _is_trajectory_recorder(recorder):
            trajectory_recorder = cast("TrajectoryRecorder", recorder)
            name = trajectory_recorder.name
            if (
                name in self._trajectory_recorders
                or name in self._table_recorders
                or name in self._tables
            ):
                raise AuthoringError(
                    f"Table or recorder name {name!r} is already used in model {self._name!r}."
                )
            self._trajectory_recorders[name] = trajectory_recorder
            return trajectory_recorder
        if _is_table_recorder(recorder):
            table_recorder = cast("TableRecorder", recorder)
            name = table_recorder.name
            if (
                name in self._trajectory_recorders
                or name in self._table_recorders
                or name in self._tables
            ):
                raise AuthoringError(
                    f"Table or recorder name {name!r} is already used in model {self._name!r}."
                )
            self._table_recorders[name] = table_recorder
            return table_recorder
        raise AuthoringError(
            "model.add_recorder() requires a TrajectoryRecorder or TableRecorder instance."
        )

    @property
    def metrics(self) -> dict[str, MetricDefinition]:
        """Declared model metric definitions, in declaration order."""
        return dict(self._metrics)

    def get_metric(self, name: str) -> MetricDefinition | None:
        """Return a declared model metric definition by name, or ``None``."""
        return self._metrics.get(name)

    def metric(self, name: str) -> MetricDefinition:
        """Return a declared model metric definition, raising when absent."""
        definition = self._metrics.get(name)
        if definition is None:
            raise AuthoringError(f"Model {self._name!r} has no metric named {name!r}.")
        return definition

    @overload
    def add_metric(self, metric: MetricDefinition, /) -> MetricDefinition: ...

    @overload
    def add_metric(
        self,
        name: str,
        /,
        *,
        description: str = "",
        unit: str | None = None,
        aggregation_level: MetricAggregation | str = MetricAggregation.REPLICATION,
    ) -> MetricDefinition: ...

    def add_metric(
        self,
        metric_or_name: MetricDefinition | str,
        /,
        *,
        description: str = "",
        unit: str | None = None,
        aggregation_level: MetricAggregation | str = MetricAggregation.REPLICATION,
    ) -> MetricDefinition:
        """Declare a named metric with documented definition, unit, and aggregation level."""
        if isinstance(metric_or_name, str):
            try:
                candidate = MetricDefinition(
                    name=metric_or_name,
                    description=description,
                    unit=unit,
                    aggregation_level=cast("MetricAggregation", aggregation_level),
                )
            except MetricCatalogueError as exc:
                raise AuthoringError(str(exc)) from exc
        else:
            if (
                description
                or unit is not None
                or aggregation_level != MetricAggregation.REPLICATION
            ):
                raise AuthoringError(
                    "model.add_metric(definition) does not accept additional metric options."
                )
            candidate = metric_or_name
        if standard_metric_definition(candidate.name) is not None:
            raise AuthoringError(
                f"Metric {candidate.name!r} conflicts with a standard kernel metric."
            )
        if candidate.name in self._metrics:
            raise AuthoringError(
                f"Metric {candidate.name!r} is already declared in model {self._name!r}."
            )
        self._metrics[candidate.name] = candidate
        return candidate

    def metric_catalogue(self, *, include_standard: bool = True) -> MetricCatalogue:
        """Return the model's declared metrics combined with standard definitions."""
        try:
            return MetricCatalogue(
                definitions=tuple(self._metrics.values()),
                include_standard=include_standard,
            )
        except MetricCatalogueError as exc:
            raise AuthoringError(str(exc)) from exc

    def add_trajectory(
        self,
        name: str,
        *,
        unit: str | None = None,
        description: str = "",
    ) -> TrajectoryRecorder:
        """Create and attach a named numeric trajectory recorder definition."""
        try:
            recorder = TrajectoryRecorder(name, unit=unit, description=description)
        except ResultError as exc:
            raise AuthoringError(str(exc)) from exc
        return self.add_recorder(recorder)

    def add_table_recorder(
        self,
        name: str,
        columns: Sequence[str],
        *,
        description: str = "",
    ) -> TableRecorder:
        """Create and attach a named tabular row recorder definition."""
        try:
            recorder = TableRecorder(name, columns, description=description)
        except ResultError as exc:
            raise AuthoringError(str(exc)) from exc
        return self.add_recorder(recorder)

    @overload
    def add(self, node: NodeCollection[NodeT], /) -> NodeCollection[NodeT]: ...

    @overload
    def add(self, node: NodeT, /) -> NodeT: ...

    def add(self, node: NodeT | NodeCollection[NodeT], /) -> NodeT | NodeCollection[NodeT]:
        """Add a node or node collection and return it for inline use."""
        if isinstance(node, NodeCollection):
            if node._model is not None:  # pyright: ignore[reportPrivateUsage]
                raise AuthoringError(
                    f"NodeCollection {node.name!r} already belongs to a model and cannot be reused."
                )
            for instance in node.nodes:
                if instance._model is not None:  # pyright: ignore[reportPrivateUsage]
                    raise AuthoringError(
                        f"Node {instance.name!r} already belongs to a model and cannot be reused."
                    )
                if instance.name in self._nodes_by_name:
                    raise AuthoringError(
                        f"Node name {instance.name!r} is already used in model {self._name!r}."
                    )
            node._model = self  # pyright: ignore[reportPrivateUsage]
            for instance in node.nodes:
                instance._model = self  # pyright: ignore[reportPrivateUsage]
                self._nodes_order.append(instance)
                self._nodes_by_name[instance.name] = instance
            self._groups.append(node.nodes)
            return node
        if not isinstance(
            node,
            (Input, Line, Gate, Decision, Resource, Exit, General, Autonomous),
        ):
            raise AuthoringError(
                "Model.add() requires Input, Line, Gate, Decision, Resource, Exit, "
                "General, or Autonomous."
            )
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
        self._groups.append((node,))
        return node

    def add_indexed(
        self,
        prototype: NodeT,
        *,
        count: int | None = None,
        indexes: Iterable[int] | None = None,
        start: int = 0,
        name: str | None = None,
    ) -> NodeCollection[NodeT]:
        """Create, add, and return a :class:`NodeCollection` in this model."""
        collection = NodeCollection(
            prototype,
            count=count,
            indexes=indexes,
            start=start,
            name=name,
        )
        return self.add(collection)

    def connect(
        self,
        source: Node | str | NodeCollection[Node],
        *targets: Node | str | NodeCollection[Node],
    ) -> Model:
        """Define explicit successors for ``source`` and return the model for chaining.

        May be called once per concrete source node. Indexed collections may be
        used as sources to connect every instance, and as targets to match
        instances by equal index. With no targets, the source explicitly has no
        successors. Nodes without an explicit connection use the next
        declaration group as their default successor.
        """
        if isinstance(source, NodeCollection):
            self._require_collection(source)
            source_nodes = source.nodes
        else:
            source_nodes = (self._resolve_node_ref(source),)
        pending: list[tuple[Node, tuple[str, ...]]] = []
        for source_node in source_nodes:
            if source_node.name in self._connections:
                raise AuthoringError(
                    f"Successors for node {source_node.name!r} are already defined."
                )
            target_names: list[str] = []
            seen: set[str] = set()
            for target in targets:
                for target_node in self._resolve_connection_targets(source_node, target):
                    if target_node.name in seen:
                        raise AuthoringError(
                            f"Connection from {source_node.name!r} lists target "
                            f"{target_node.name!r} more than once."
                        )
                    seen.add(target_node.name)
                    target_names.append(target_node.name)
            pending.append((source_node, tuple(target_names)))
        for source_node, resolved_targets in pending:
            self._connections[source_node.name] = resolved_targets
        return self

    def _require_collection(self, collection: NodeCollection[Node]) -> None:
        if collection._model is not self:  # pyright: ignore[reportPrivateUsage]
            raise AuthoringError(
                f"NodeCollection {collection.name!r} does not belong to model {self._name!r}."
            )

    def _resolve_connection_targets(
        self,
        source_node: Node,
        target: Node | str | NodeCollection[Node],
    ) -> tuple[Node, ...]:
        if isinstance(target, NodeCollection):
            self._require_collection(target)
            if source_node.index is not None:
                try:
                    return (target[source_node.index],)
                except IndexError as exc:
                    raise AuthoringError(
                        f"Target collection {target.name!r} has no instance matching "
                        f"index {source_node.index} for source {source_node.name!r}."
                    ) from exc
            if len(target.nodes) == 1:
                return target.nodes
            raise AuthoringError(
                f"Connection from non-indexed node {source_node.name!r} to indexed "
                f"collection {target.name!r} is ambiguous; connect individual instances."
            )
        return (self._resolve_node_ref(target),)

    def activate(
        self,
        node: Node | str | NodeCollection[Node],
        at: float = 0.0,
        *,
        priority: int = 0,
        label: str | None = None,
    ) -> Model:
        """Schedule initial activation(s) applied at the start of every run.

        Only Input, Gate, General, and Autonomous nodes can be activated this way.
        Passing a NodeCollection schedules every instance at ``at``.
        """
        if isinstance(node, NodeCollection):
            self._require_collection(node)
            targets = node.nodes
        else:
            targets = (self._resolve_node_ref(node),)
        for target in targets:
            if not isinstance(target, (Input, Gate, General, Autonomous)):
                raise AuthoringError(
                    f"Node {target.name!r} cannot be activated by a scheduled event; only "
                    "Input, Gate, General, and Autonomous nodes accept initial activations."
                )
        try:
            activation_time = coerce_time(at, name="at")
        except InvalidTimeError as exc:
            raise AuthoringError(str(exc)) from exc
        validated_priority = _priority(priority)
        for target in targets:
            self._initial_activations.append(
                _InitialActivation(target.name, activation_time, validated_priority, label)
            )
        return self

    def resolved_connections(self) -> dict[str, tuple[str, ...]]:
        """Return resolved successors for every node, including default sequence links.

        Default links connect a declaration group to the next group: a single
        next node is the successor for every instance; indexed-to-indexed groups
        match instances by equal index. Other ambiguous combinations require
        explicit ``connect(...)`` calls and raise ``AuthoringError``.
        """
        resolved: dict[str, tuple[str, ...]] = {}
        for group_index, group in enumerate(self._groups):
            next_group = (
                self._groups[group_index + 1] if group_index + 1 < len(self._groups) else ()
            )
            for node in group:
                explicit = self._connections.get(node.name)
                if explicit is not None:
                    resolved[node.name] = explicit
                    continue
                if not next_group:
                    resolved[node.name] = ()
                    continue
                if len(next_group) == 1:
                    resolved[node.name] = (next_group[0].name,)
                    continue
                if node.index is not None:
                    match = next(
                        (candidate for candidate in next_group if candidate.index == node.index),
                        None,
                    )
                    if match is not None:
                        resolved[node.name] = (match.name,)
                        continue
                    raise AuthoringError(
                        f"Indexed node {node.name!r} has no default successor matching "
                        f"index {node.index} in the next declaration group; define explicit "
                        "connections."
                    )
                raise AuthoringError(
                    f"Default successor for node {node.name!r} is ambiguous because the "
                    "next declaration group is indexed; define explicit connections."
                )
        return resolved

    def successors(self, node: Node | str) -> tuple[str, ...]:
        """Return resolved successor node names for ``node``."""
        target = self._resolve_node_ref(node)
        return self.resolved_connections()[target.name]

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
        predecessor_counts = {node.name: 0 for node in self._nodes_order}
        for targets in self.resolved_connections().values():
            for target in targets:
                if target in predecessor_counts:
                    predecessor_counts[target] += 1
        for node in self._nodes_order:
            if isinstance(node, Decision):
                if node._entry_list_name is not None and predecessor_counts[node.name] != 1:  # pyright: ignore[reportPrivateUsage]
                    raise AuthoringError(
                        f"Decision {node.name!r} entry_list requires exactly one predecessor; "
                        "use input_lists for multiple predecessors."
                    )
                if node._input_list_names is not None:  # pyright: ignore[reportPrivateUsage]
                    for source_ref in node._input_list_names:  # pyright: ignore[reportPrivateUsage]
                        self._resolve_node_ref(source_ref)
        for activation in self._initial_activations:
            node = self._nodes_by_name.get(activation.node_name)
            if node is None or not isinstance(node, (Input, Gate, General, Autonomous)):
                raise AuthoringError(
                    f"Initial activation target {activation.node_name!r} is not an "
                    "Input, Gate, General, or Autonomous node in this model."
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
        inputs: Mapping[str, object] | None = None,
    ) -> SimulationSession:
        """Create a single-use simulation session with the given run settings."""
        return SimulationSession(
            self,
            seed=seed,
            until=until,
            cleanup=cleanup,
            observers=observers,
            inputs=inputs,
        )

    def run(
        self,
        *,
        seed: int = 0,
        until: float | None = None,
        cleanup: bool = True,
        observers: Iterable[Observer] = (),
        inputs: Mapping[str, object] | None = None,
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
            inputs: Optional scenario input overrides validated against the
                model's ``ScenarioInput`` definitions.
        """
        return self.session(
            seed=seed,
            until=until,
            cleanup=cleanup,
            observers=observers,
            inputs=inputs,
        ).run()


class SimulationSession:
    """Single-use execution context binding a model to one isolated run."""

    __slots__ = (
        "_authoring_by_name",
        "_builder",
        "_cleanup",
        "_closed",
        "_exit_stats",
        "_inputs",
        "_list_kinds",
        "_message_classes",
        "_message_lists",
        "_message_specs",
        "_model",
        "_queue_stats",
        "_ran",
        "_random",
        "_resource_stats",
        "_runtime",
        "_seed",
        "_table_recorders",
        "_tables",
        "_trackers",
        "_trajectory_recorders",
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
        inputs: Mapping[str, object] | None = None,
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
        self._inputs = model.resolve_inputs(inputs)
        self._seed = validated_seed
        self._until = validated_until
        self._cleanup = validated_cleanup
        self._closed = False
        self._ran = False
        self._runtime: NetworkRuntime | None = None
        metadata: dict[str, object] = {"model": model.name, "seed": validated_seed}
        for input_name, input_value in self._inputs.items():
            metadata[f"input.{input_name}"] = input_value
        self._builder = ResultBuilder(metadata=metadata)
        self._random = RandomStreams(validated_seed)
        self._tables: dict[str, FrequencyTable] = {
            name: table.fresh()
            for name, table in model._tables.items()  # pyright: ignore[reportPrivateUsage]
        }
        self._trajectory_recorders: dict[str, TrajectoryRecorder] = {
            name: recorder.fresh()
            for name, recorder in model._trajectory_recorders.items()  # pyright: ignore[reportPrivateUsage]
        }
        self._table_recorders: dict[str, TableRecorder] = {
            name: recorder.fresh()
            for name, recorder in model._table_recorders.items()  # pyright: ignore[reportPrivateUsage]
        }
        self._queue_stats: dict[str, QueueStats] = {}
        self._resource_stats: dict[str, ResourceStats] = {}
        self._exit_stats: dict[str, ExitStats] = {}
        self._authoring_by_name = {node.name: node for node in model.nodes}
        list_kinds: dict[str, ListKind] = {}
        for node in model.nodes:
            for list_name, kind in node._list_requirements():  # pyright: ignore[reportPrivateUsage]
                existing_kind = list_kinds.get(list_name)
                if existing_kind is None or kind is ListKind.ENTRY:
                    list_kinds[list_name] = kind
        self._list_kinds = list_kinds
        self._message_lists: dict[str, MessageList] = {}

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
        self._trackers: list[QueueStats | ResourceStats | ExitStats] = []
        self._runtime = NetworkRuntime(
            nodes=kernel_nodes,
            messages=message_specs,
            connections=model.resolved_connections(),
        )
        trackers: list[QueueStats | ResourceStats | ExitStats] = []
        seen_lists: set[int] = set()
        for kernel_node in kernel_nodes:
            for message_list in (
                *kernel_node.entry_lists,
                *kernel_node.internal_lists,
            ):
                if id(message_list) in seen_lists:
                    continue
                seen_lists.add(id(message_list))
                queue_tracker = QueueStats(message_list.name)
                trackers.append(queue_tracker)
                self._queue_stats[message_list.name] = queue_tracker
            if isinstance(kernel_node, KernelResourceNode):
                resource_tracker = ResourceStats(kernel_node.id)
                trackers.append(resource_tracker)
                self._resource_stats[kernel_node.id] = resource_tracker
            elif isinstance(kernel_node, KernelExitNode):
                exit_tracker = ExitStats(kernel_node.id)
                trackers.append(exit_tracker)
                self._exit_stats[kernel_node.id] = exit_tracker
        self._trackers = trackers
        for tracker in trackers:
            self._runtime.add_observer(tracker)
        for observer in user_observers:
            self._runtime.add_observer(observer)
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
        self._queue_stats.clear()
        self._resource_stats.clear()
        self._exit_stats.clear()
        self._tables.clear()
        self._trajectory_recorders.clear()
        self._table_recorders.clear()
        self._inputs.clear()

    @property
    def inputs(self) -> dict[str, SpecScalar]:
        """Resolved scenario-input values for this run."""
        return dict(self._inputs)

    @property
    def resolved_stream_seeds(self) -> tuple[StreamSeed, ...]:
        """Resolved seed metadata for every stream view created in this run."""
        return self._random.resolved_streams()

    def input(self, name: str) -> SpecScalar:
        """Return one resolved scenario-input value by name."""
        if name not in self._inputs:
            raise AuthoringError(
                f"Model {self._model.name!r} has no scenario input named {name!r}."
            )
        return self._inputs[name]

    @property
    def trajectory_recorders(self) -> dict[str, TrajectoryRecorder]:
        """Current run trajectory recorders in model declaration order."""
        return dict(self._trajectory_recorders)

    def trajectory_recorder(self, name: str) -> TrajectoryRecorder:
        """Return the current run's trajectory recorder by name."""
        if self._closed:
            raise AuthoringError("Simulation session is closed.")
        recorder = self._trajectory_recorders.get(name)
        if recorder is None:
            raise AuthoringError(
                f"Model {self._model.name!r} has no trajectory recorder named {name!r}."
            )
        return recorder

    @property
    def table_recorders(self) -> dict[str, TableRecorder]:
        """Current run table recorders in model declaration order."""
        return dict(self._table_recorders)

    def table_recorder(self, name: str) -> TableRecorder:
        """Return the current run's table recorder by name."""
        if self._closed:
            raise AuthoringError("Simulation session is closed.")
        recorder = self._table_recorders.get(name)
        if recorder is None:
            raise AuthoringError(
                f"Model {self._model.name!r} has no table recorder named {name!r}."
            )
        return recorder

    @property
    def frequency_tables(self) -> dict[str, FrequencyTable]:
        """Current run frequency tables in model declaration order."""
        return dict(self._tables)

    def frequency_table(self, name: str) -> FrequencyTable:
        """Return the current run's frequency table by name."""
        if self._closed:
            raise AuthoringError("Simulation session is closed.")
        if not name:
            raise AuthoringError(f"Frequency table name must be a non-empty string, got {name!r}.")
        table = self._tables.get(name)
        if table is None:
            raise AuthoringError(
                f"Model {self._model.name!r} has no frequency table named {name!r}."
            )
        return table

    def _queue_tracker(self, list_name: str) -> QueueStats:
        if self._closed:
            raise AuthoringError("Simulation session is closed.")
        tracker = self._queue_stats.get(list_name)
        if tracker is None:
            raise AuthoringError(
                f"Unknown message list {list_name!r} or no statistics tracker for it."
            )
        return tracker

    def clear_statistics(
        self,
        at_time: float | None = None,
        *,
        nodes: Node | str | Iterable[Node | str] | None = None,
        lists: str | Iterable[str] | None = None,
        tables: str | Iterable[str] | None = None,
    ) -> None:
        """Reset selected automatic statistics at ``at_time`` (default: current time)."""
        if self._closed:
            raise AuthoringError("Simulation session is closed.")
        runtime = self._runtime
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        if at_time is None:
            reset_time = runtime.now
        else:
            try:
                reset_time = coerce_time(at_time, name="at_time")
            except InvalidTimeError as exc:
                raise AuthoringError(str(exc)) from exc

        node_items = _selection_items(nodes, label="nodes")
        list_items = _selection_items(lists, label="lists")
        table_items = _selection_items(tables, label="tables")

        selected_queues: dict[int, QueueStats] = {}
        selected_resources: dict[int, ResourceStats] = {}
        selected_exits: dict[int, ExitStats] = {}
        selected_tables: dict[int, FrequencyTable] = {}

        def add_queue(tracker: QueueStats) -> None:
            selected_queues[id(tracker)] = tracker

        def add_resource(tracker: ResourceStats) -> None:
            selected_resources[id(tracker)] = tracker

        def add_exit(tracker: ExitStats) -> None:
            selected_exits[id(tracker)] = tracker

        def add_table(table: FrequencyTable) -> None:
            selected_tables[id(table)] = table

        if node_items is None and list_items is None and table_items is None:
            for tracker in self._queue_stats.values():
                add_queue(tracker)
            for resource_tracker in self._resource_stats.values():
                add_resource(resource_tracker)
            for exit_tracker in self._exit_stats.values():
                add_exit(exit_tracker)
            for table in self._tables.values():
                add_table(table)
        else:
            if node_items is not None:
                for item in node_items:
                    if not isinstance(item, (Node, str)):
                        raise AuthoringError(
                            "clear_statistics() nodes must contain node objects or node names."
                        )
                    name = self._resolve_node_name(item)
                    kernel_node = runtime.get_node(name)
                    for message_list in (
                        *kernel_node.entry_lists,
                        *kernel_node.internal_lists,
                    ):
                        queue_tracker = self._queue_stats.get(message_list.name)
                        if queue_tracker is not None:
                            add_queue(queue_tracker)
                    if isinstance(kernel_node, KernelResourceNode):
                        resource_tracker = self._resource_stats.get(name)
                        if resource_tracker is not None:
                            add_resource(resource_tracker)
                    elif isinstance(kernel_node, KernelExitNode):
                        exit_tracker = self._exit_stats.get(name)
                        if exit_tracker is not None:
                            add_exit(exit_tracker)
            if list_items is not None:
                for item in list_items:
                    if not isinstance(item, str):
                        raise AuthoringError(
                            "clear_statistics() lists must contain message-list names."
                        )
                    queue_tracker = self._queue_stats.get(item)
                    if queue_tracker is None:
                        raise AuthoringError(
                            f"Unknown message list {item!r} or no statistics tracker for it."
                        )
                    add_queue(queue_tracker)
            if table_items is not None:
                for item in table_items:
                    if not isinstance(item, str):
                        raise AuthoringError(
                            "clear_statistics() tables must contain frequency-table names."
                        )
                    table = self._tables.get(item)
                    if table is None:
                        raise AuthoringError(f"Unknown frequency table {item!r}.")
                    add_table(table)

        for queue_tracker in selected_queues.values():
            queue_tracker.reset(reset_time)
        for resource_tracker in selected_resources.values():
            resource_tracker.reset(reset_time)
        for exit_tracker in selected_exits.values():
            exit_tracker.reset(reset_time)
        for table in selected_tables.values():
            table.reset()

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
            end_time_definition = standard_metric_definition("simulation.end_time")
            if end_time_definition is None:  # pragma: no cover - standard catalogue invariant
                raise AuthoringError("Missing standard definition for simulation.end_time.")
            self._builder.set_metric(
                "simulation.end_time",
                end_time,
                unit=end_time_definition.unit,
                description=end_time_definition.description,
            )
            for tracker in self._trackers:
                tracker.record_metrics(self._builder, end_time)
            for trajectory_recorder in self._trajectory_recorders.values():
                trajectory = trajectory_recorder.to_trajectory()
                if trajectory is not None:
                    self._builder.set_trajectory(trajectory)
            for table_recorder in self._table_recorders.values():
                self._builder.set_table(table_recorder.to_result_table())
            for table in self._tables.values():
                table.record_metrics(self._builder)
                self._builder.set_table(table.to_result_table())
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

    def _message_list(self, name: str, *, kind: ListKind) -> MessageList:
        existing = self._message_lists.get(name)
        if existing is not None:
            return existing
        resolved_kind = self._list_kinds.get(name, kind)
        message_list = MessageList(name, kind=resolved_kind)
        self._message_lists[name] = message_list
        return message_list

    def _get_list(self, name: str) -> MessageList:
        runtime = self._runtime
        if runtime is None:
            raise AuthoringError("Simulation session is closed.")
        try:
            return runtime.get_list(name)
        except KeyError as exc:
            raise AuthoringError(f"Unknown message list {name!r}.") from exc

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
