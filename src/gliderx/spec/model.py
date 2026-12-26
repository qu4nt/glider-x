"""Immutable specification objects for GLIDER-X models and experiments.

The objects in this module are plain data. They describe *what* a model is,
not how it is executed. Validation lives in :mod:`gliderx.spec.validation`,
and portable serialization lives in :mod:`gliderx.spec.serialization`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

SPEC_VERSION: Final = "0.1"
"""Version of the model and experiment specification schema."""

MAX_SEED: Final = 2**64 - 1
"""Largest supported experiment seed."""

type SpecScalar = str | int | float | bool | None
type SpecValue = SpecScalar | tuple[SpecValue, ...]
"""Immutable JSON-compatible value used for configuration and defaults."""

type CurveValue = str | int | float
"""Scalar argument or value used by a curve specification point."""


class NodeKind(StrEnum):
    """Kinds of nodes in a GLIDER-X model network."""

    INPUT = "input"
    LINE = "line"
    GATE = "gate"
    RESOURCE = "resource"
    DECISION = "decision"
    EXIT = "exit"
    CONTINUOUS = "continuous"
    AUTONOMOUS = "autonomous"
    GENERAL = "general"


class PortDirection(StrEnum):
    """Direction of a node port."""

    INPUT = "input"
    OUTPUT = "output"


class ValueType(StrEnum):
    """Scalar value types for message fields and model parameters."""

    REAL = "real"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    STRING = "string"


class CurveMode(StrEnum):
    """Interpolation or frequency modes for model curves (legacy GFUNCTIONS)."""

    DISC = "disc"
    STAIR = "stair"
    POLYG = "polyg"
    SPLINE = "spline"
    FREQ = "freq"


@dataclass(frozen=True, slots=True)
class PortSpec:
    """A named input or output port on a node."""

    name: str
    direction: PortDirection
    message_type: str | None = None


@dataclass(frozen=True, slots=True)
class NativeComponent:
    """Boundary object for trusted, non-portable Python behaviour.

    A native component marks a node as having behaviour supplied by Python
    code. It is usable in-process but cannot be represented in portable
    JSON/YAML specifications, and serialization rejects it explicitly.
    """

    name: str
    handler: Callable[..., object]
    version: str | None = None


@dataclass(frozen=True, slots=True)
class NodeSpec:
    """An immutable node definition in a model network.

    Attributes:
        id: Stable snake_case identifier, unique within the model.
        kind: Core node kind.
        ports: Named input and output ports.
        config: Immutable key/value configuration pairs. Values are scalars or
            tuples of JSON-compatible values.
        native: Optional native Python component attached to this node.
        description: Human-readable explanation, not used by the engine.
    """

    id: str
    kind: NodeKind
    ports: tuple[PortSpec, ...] = ()
    config: tuple[tuple[str, SpecValue], ...] = ()
    native: NativeComponent | None = None
    description: str = ""

    def config_dict(self) -> dict[str, SpecValue]:
        """Return the configuration as a plain dictionary for inspection."""
        return dict(self.config)

    def get_port(self, name: str) -> PortSpec | None:
        """Return a port by name, or ``None`` when absent."""
        for port in self.ports:
            if port.name == name:
                return port
        return None


@dataclass(frozen=True, slots=True)
class ConnectionSpec:
    """A directed connection between two nodes, optionally through named ports."""

    source: str
    target: str
    source_port: str | None = None
    target_port: str | None = None


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """A custom field in a message schema."""

    name: str
    value_type: ValueType
    default: SpecScalar = None
    description: str = ""

    @property
    def has_default(self) -> bool:
        """Return whether the field declares a default value."""
        return self.default is not None


@dataclass(frozen=True, slots=True)
class MessageSpec:
    """A named message schema carried between nodes."""

    name: str
    fields: tuple[FieldSpec, ...] = ()
    description: str = ""

    def get_field(self, name: str) -> FieldSpec | None:
        """Return a field by name, or ``None`` when absent."""
        for field in self.fields:
            if field.name == name:
                return field
        return None


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    """A model-level parameter declaration."""

    name: str
    value_type: ValueType
    default: SpecScalar = None
    description: str = ""

    @property
    def has_default(self) -> bool:
        """Return whether the parameter declares a default value."""
        return self.default is not None


@dataclass(frozen=True, slots=True)
class CurveSpec:
    """A named empirical or frequency curve (legacy ``GFUNCTIONS``)."""

    name: str
    mode: CurveMode
    points: tuple[tuple[CurveValue, CurveValue], ...] = ()
    description: str = ""


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """An immutable, self-contained description of a model network."""

    id: str
    name: str
    description: str = ""
    messages: tuple[MessageSpec, ...] = ()
    parameters: tuple[ParameterSpec, ...] = ()
    curves: tuple[CurveSpec, ...] = ()
    nodes: tuple[NodeSpec, ...] = ()
    connections: tuple[ConnectionSpec, ...] = ()
    schema_version: str = SPEC_VERSION

    def get_curve(self, name: str) -> CurveSpec | None:
        """Return a curve by name, or ``None`` when absent."""
        for curve in self.curves:
            if curve.name == name:
                return curve
        return None

    def get_node(self, node_id: str) -> NodeSpec | None:
        """Return a node by identifier, or ``None`` when absent."""
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    def get_message(self, name: str) -> MessageSpec | None:
        """Return a message schema by name, or ``None`` when absent."""
        for message in self.messages:
            if message.name == name:
                return message
        return None

    def get_parameter(self, name: str) -> ParameterSpec | None:
        """Return a parameter declaration by name, or ``None`` when absent."""
        for parameter in self.parameters:
            if parameter.name == name:
                return parameter
        return None

    def has_native_components(self) -> bool:
        """Return whether any node carries a native Python component."""
        return any(node.native is not None for node in self.nodes)


@dataclass(frozen=True, slots=True)
class ExperimentSpec:
    """Settings for running a model without binding them to one model version."""

    name: str = "baseline"
    horizon: float | None = None
    replications: int = 1
    seed: int = 0
    schema_version: str = SPEC_VERSION
