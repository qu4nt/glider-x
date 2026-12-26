"""Validation for immutable model and experiment specifications."""

from __future__ import annotations

import math
import re
from typing import cast

from gliderx.spec.diagnostics import Diagnostic, DiagnosticCode, ValidationResult
from gliderx.spec.model import (
    SPEC_VERSION,
    ConnectionSpec,
    CurveMode,
    CurveValue,
    ExperimentSpec,
    FieldSpec,
    ModelSpec,
    NativeComponent,
    NodeKind,
    NodeSpec,
    PortDirection,
    PortSpec,
    SpecScalar,
    ValueType,
)

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DOTTED_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")


def _error(
    diagnostics: list[Diagnostic],
    code: DiagnosticCode,
    message: str,
    path: str,
    *,
    hint: str | None = None,
) -> None:
    diagnostics.append(Diagnostic(code=code, message=message, path=path, hint=hint))


def _is_identifier(value: str) -> bool:
    return _IDENTIFIER_RE.fullmatch(value) is not None


def _validate_identifier(
    diagnostics: list[Diagnostic],
    value: str,
    path: str,
    label: str,
    *,
    code: DiagnosticCode = DiagnosticCode.INVALID_IDENTIFIER,
) -> bool:
    if _is_identifier(value):
        return True
    _error(
        diagnostics,
        code,
        f"{label} must be a lowercase snake_case identifier, got {value!r}.",
        path,
        hint="Use letters, digits, and underscores, starting with a lowercase letter.",
    )
    return False


def _is_real(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _matches_value_type(value: object, value_type: ValueType) -> bool:
    if value_type is ValueType.REAL:
        return _is_real(value)
    if value_type is ValueType.INTEGER:
        return isinstance(value, int) and not isinstance(value, bool)
    if value_type is ValueType.BOOLEAN:
        return isinstance(value, bool)
    if value_type is ValueType.STRING:
        return isinstance(value, str)
    return False


def _value_type_hint(value_type: ValueType) -> str:
    return {
        ValueType.REAL: "a finite real number",
        ValueType.INTEGER: "an integer",
        ValueType.BOOLEAN: "a boolean",
        ValueType.STRING: "a string",
    }[value_type]


def _is_config_value(value: object) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, tuple):
        return all(_is_config_value(item) for item in cast("tuple[object, ...]", value))
    return False


def _validate_default(
    diagnostics: list[Diagnostic],
    *,
    name: str,
    owner_path: str,
    value_type: ValueType,
    default: SpecScalar,
    label: str,
) -> None:
    if default is None:
        return
    if _matches_value_type(default, value_type):
        return
    _error(
        diagnostics,
        DiagnosticCode.INVALID_DEFAULT,
        f"{label} {name!r} has default {default!r}, which is not of type {value_type.value!r}.",
        f"{owner_path}.{name}.default",
        hint=f"Default values must be {_value_type_hint(value_type)}.",
    )


def _validate_messages(model: ModelSpec, diagnostics: list[Diagnostic]) -> set[str]:
    names: set[str] = set()
    for index, message in enumerate(model.messages):
        message_path = f"messages.{message.name}"
        valid_name = _validate_identifier(
            diagnostics, message.name, f"messages[{index}].name", "Message name"
        )
        if valid_name:
            if message.name in names:
                _error(
                    diagnostics,
                    DiagnosticCode.DUPLICATE_MESSAGE,
                    f"Message {message.name!r} is declared more than once.",
                    f"messages[{index}].name",
                )
            names.add(message.name)

        seen_fields: set[str] = set()
        for field in message.fields:
            _validate_message_field(message_path, field, seen_fields, diagnostics)
    return names


def _validate_message_field(
    message_path: str,
    field: FieldSpec,
    seen_fields: set[str],
    diagnostics: list[Diagnostic],
) -> None:
    valid_name = _validate_identifier(
        diagnostics, field.name, f"{message_path}.fields.{field.name}", "Field name"
    )
    if valid_name:
        if field.name in seen_fields:
            _error(
                diagnostics,
                DiagnosticCode.DUPLICATE_FIELD,
                f"Field {field.name!r} is declared more than once in this message.",
                f"{message_path}.fields.{field.name}",
            )
        seen_fields.add(field.name)
    _validate_default(
        diagnostics,
        name=field.name,
        owner_path=f"{message_path}.fields",
        value_type=field.value_type,
        default=field.default,
        label="Field",
    )


def _validate_parameters(model: ModelSpec, diagnostics: list[Diagnostic]) -> None:
    seen: set[str] = set()
    for index, parameter in enumerate(model.parameters):
        valid_name = _validate_identifier(
            diagnostics,
            parameter.name,
            f"parameters[{index}].name",
            "Parameter name",
        )
        if valid_name:
            if parameter.name in seen:
                _error(
                    diagnostics,
                    DiagnosticCode.DUPLICATE_PARAMETER,
                    f"Parameter {parameter.name!r} is declared more than once.",
                    f"parameters[{index}].name",
                )
            seen.add(parameter.name)
        _validate_default(
            diagnostics,
            name=parameter.name,
            owner_path="parameters",
            value_type=parameter.value_type,
            default=parameter.default,
            label="Parameter",
        )


def _is_finite_curve_number(value: object, *, non_negative: bool = False) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    result = float(value)
    if not math.isfinite(result):
        return False
    return not non_negative or result >= 0.0


def _is_curve_scalar(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    return isinstance(value, str)


def _is_curve_mode(value: object) -> bool:
    return isinstance(value, CurveMode)


def _validate_curves(model: ModelSpec, diagnostics: list[Diagnostic]) -> None:
    seen: set[str] = set()
    for index, curve in enumerate(model.curves):
        name_path = f"curves[{index}].name"
        valid_name = _validate_identifier(diagnostics, curve.name, name_path, "Curve name")
        if valid_name:
            if curve.name in seen:
                _error(
                    diagnostics,
                    DiagnosticCode.DUPLICATE_CURVE,
                    f"Curve {curve.name!r} is declared more than once.",
                    name_path,
                )
            seen.add(curve.name)
        curve_path = f"curves.{curve.name}" if valid_name else f"curves[{index}]"
        if not _is_curve_mode(curve.mode):
            allowed = ", ".join(mode.value for mode in CurveMode)
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CURVE_MODE,
                f"Curve {curve.name!r} has invalid mode {curve.mode!r}; expected one of {allowed}.",
                f"{curve_path}.mode",
            )
            continue
        _validate_curve_points(curve_path, curve.mode, curve.points, diagnostics)


def _validate_curve_points(
    curve_path: str,
    mode: CurveMode,
    points: object,
    diagnostics: list[Diagnostic],
) -> None:
    points_path = f"{curve_path}.points"
    if not isinstance(points, tuple) or not points:
        _error(
            diagnostics,
            DiagnosticCode.INVALID_CURVE_POINTS,
            "Curve points must be a non-empty tuple of (argument, value) pairs.",
            points_path,
        )
        return
    raw_points = cast("tuple[object, ...]", points)
    if mode in (CurveMode.STAIR, CurveMode.POLYG, CurveMode.SPLINE) and len(raw_points) < 2:
        _error(
            diagnostics,
            DiagnosticCode.INVALID_CURVE_POINTS,
            f"Curve mode {mode.value!r} requires at least two points.",
            points_path,
        )
        return

    previous_argument: float | None = None
    seen_arguments: set[CurveValue] = set()
    seen_valid_arguments = True
    weights_valid = True
    total_weight = 0.0
    for point_index, raw_point in enumerate(raw_points):
        point_path = f"{points_path}[{point_index}]"
        if not isinstance(raw_point, tuple):
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CURVE_POINTS,
                "Curve point must be a tuple of exactly two scalars: (argument, value).",
                point_path,
            )
            seen_valid_arguments = False
            weights_valid = False
            continue
        point = cast("tuple[object, ...]", raw_point)
        if len(point) != 2:
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CURVE_POINTS,
                "Curve point must be a tuple of exactly two scalars: (argument, value).",
                point_path,
            )
            seen_valid_arguments = False
            weights_valid = False
            continue
        argument, value = point
        if mode in (CurveMode.STAIR, CurveMode.POLYG, CurveMode.SPLINE):
            if not _is_finite_curve_number(argument):
                _error(
                    diagnostics,
                    DiagnosticCode.INVALID_CURVE_POINTS,
                    "Interpolating curve arguments must be finite real numbers.",
                    f"{point_path}[0]",
                )
                seen_valid_arguments = False
                continue
            if not _is_finite_curve_number(value):
                _error(
                    diagnostics,
                    DiagnosticCode.INVALID_CURVE_POINTS,
                    "Interpolating curve values must be finite real numbers.",
                    f"{point_path}[1]",
                )
                seen_valid_arguments = False
                continue
            numeric_argument = float(cast("int | float", argument))
            if previous_argument is not None and numeric_argument <= previous_argument:
                _error(
                    diagnostics,
                    DiagnosticCode.INVALID_CURVE_POINTS,
                    "Curve points must have strictly increasing arguments; "
                    f"{numeric_argument!r} follows {previous_argument!r}.",
                    f"{point_path}[0]",
                )
            previous_argument = numeric_argument
            continue

        if not _is_curve_scalar(argument):
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CURVE_POINTS,
                "Curve arguments must be finite real numbers or strings.",
                f"{point_path}[0]",
            )
            seen_valid_arguments = False
        else:
            typed_argument = cast("CurveValue", argument)
            if typed_argument in seen_arguments:
                _error(
                    diagnostics,
                    DiagnosticCode.INVALID_CURVE_POINTS,
                    f"Curve argument {argument!r} is repeated; arguments must be unique.",
                    f"{point_path}[0]",
                )
            seen_arguments.add(typed_argument)
        if mode is CurveMode.DISC:
            if not _is_curve_scalar(value):
                _error(
                    diagnostics,
                    DiagnosticCode.INVALID_CURVE_POINTS,
                    "DISC curve values must be finite real numbers or strings.",
                    f"{point_path}[1]",
                )
            continue
        if not _is_finite_curve_number(value, non_negative=True):
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CURVE_POINTS,
                "FREQ curve weights must be finite non-negative real numbers.",
                f"{point_path}[1]",
            )
            weights_valid = False
            continue
        total_weight += float(cast("int | float", value))

    if (
        mode is CurveMode.FREQ
        and seen_valid_arguments
        and weights_valid
        and (not math.isfinite(total_weight) or total_weight <= 0.0)
    ):
        _error(
            diagnostics,
            DiagnosticCode.INVALID_CURVE_POINTS,
            "FREQ curves require a finite total weight greater than zero.",
            points_path,
        )


def _validate_native_component(
    diagnostics: list[Diagnostic], native: NativeComponent, path: str
) -> None:
    if _DOTTED_IDENTIFIER_RE.fullmatch(native.name) is None:
        _error(
            diagnostics,
            DiagnosticCode.INVALID_NATIVE_COMPONENT,
            f"Native component name must be a dotted lowercase identifier, got {native.name!r}.",
            f"{path}.name",
            hint="For example: acme.simulation.bank_teller.",
        )
    if not callable(native.handler):
        _error(
            diagnostics,
            DiagnosticCode.INVALID_NATIVE_COMPONENT,
            "Native component handler is not callable.",
            f"{path}.handler",
        )
    if native.version is not None and not native.version.strip():
        _error(
            diagnostics,
            DiagnosticCode.INVALID_NATIVE_COMPONENT,
            "Native component version must be a non-empty string when provided.",
            f"{path}.version",
        )


def _validate_ports(
    node: NodeSpec,
    node_path: str,
    message_names: set[str],
    diagnostics: list[Diagnostic],
) -> dict[str, PortSpec]:
    ports_by_name: dict[str, PortSpec] = {}
    for index, port in enumerate(node.ports):
        port_path = f"{node_path}.ports.{port.name}"
        valid_name = _validate_identifier(
            diagnostics, port.name, f"{node_path}.ports[{index}].name", "Port name"
        )
        if valid_name:
            if port.name in ports_by_name:
                _error(
                    diagnostics,
                    DiagnosticCode.DUPLICATE_PORT,
                    f"Port {port.name!r} is declared more than once on node {node.id!r}.",
                    f"{node_path}.ports[{index}].name",
                )
            else:
                ports_by_name[port.name] = port
        if port.direction not in (PortDirection.INPUT, PortDirection.OUTPUT):
            _error(
                diagnostics,
                DiagnosticCode.INVALID_PORT_DIRECTION,
                f"Port {port.name!r} has invalid direction {port.direction!r}.",
                f"{port_path}.direction",
                hint="Use 'input' or 'output'.",
            )
        if port.message_type is not None and port.message_type not in message_names:
            _error(
                diagnostics,
                DiagnosticCode.UNKNOWN_MESSAGE,
                f"Port {port.name!r} references unknown message schema {port.message_type!r}.",
                f"{port_path}.message_type",
            )
    return ports_by_name


def _validate_config(node: NodeSpec, node_path: str, diagnostics: list[Diagnostic]) -> None:
    seen: set[str] = set()
    for index, (key, value) in enumerate(node.config):
        key_path = f"{node_path}.config[{index}]"
        if _IDENTIFIER_RE.fullmatch(key) is None:
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CONFIG_KEY,
                f"Configuration key must be a lowercase snake_case identifier, got {key!r}.",
                f"{key_path}.key",
            )
        elif key in seen:
            _error(
                diagnostics,
                DiagnosticCode.DUPLICATE_CONFIG_KEY,
                f"Configuration key {key!r} is repeated on node {node.id!r}.",
                f"{node_path}.config.{key}",
            )
        else:
            seen.add(key)
        if not _is_config_value(value):
            _error(
                diagnostics,
                DiagnosticCode.INVALID_CONFIG_VALUE,
                f"Configuration value for {key!r} is not an immutable JSON-compatible value.",
                f"{node_path}.config.{key}",
                hint="Use scalars or nested tuples; floats must be finite.",
            )


def _validate_nodes(
    model: ModelSpec,
    message_names: set[str],
    diagnostics: list[Diagnostic],
) -> tuple[dict[str, NodeSpec], dict[str, dict[str, PortSpec]]]:
    nodes_by_id: dict[str, NodeSpec] = {}
    ports_by_node: dict[str, dict[str, PortSpec]] = {}
    if not model.nodes:
        _error(
            diagnostics,
            DiagnosticCode.EMPTY_MODEL,
            "A model must contain at least one node.",
            "nodes",
        )
        return nodes_by_id, ports_by_node

    for index, node in enumerate(model.nodes):
        node_path = f"nodes.{node.id}"
        valid_id = _validate_identifier(diagnostics, node.id, f"nodes[{index}].id", "Node id")
        if valid_id:
            if node.id in nodes_by_id:
                _error(
                    diagnostics,
                    DiagnosticCode.DUPLICATE_NODE,
                    f"Node id {node.id!r} is declared more than once.",
                    f"nodes[{index}].id",
                )
            else:
                nodes_by_id[node.id] = node
        if node.kind not in tuple(NodeKind):
            _error(
                diagnostics,
                DiagnosticCode.INVALID_NODE_KIND,
                f"Node {node.id!r} has an unsupported kind {node.kind!r}.",
                f"{node_path}.kind",
            )
        ports_by_name = _validate_ports(node, node_path, message_names, diagnostics)
        if valid_id:
            ports_by_node[node.id] = ports_by_name
        _validate_config(node, node_path, diagnostics)
        if node.native is not None:
            _validate_native_component(diagnostics, node.native, f"{node_path}.native")

    return nodes_by_id, ports_by_node


def _validate_connections(
    model: ModelSpec,
    nodes_by_id: dict[str, NodeSpec],
    ports_by_node: dict[str, dict[str, PortSpec]],
    diagnostics: list[Diagnostic],
) -> None:
    for index, connection in enumerate(model.connections):
        _validate_connection_endpoint(
            connection, index, "source", nodes_by_id, ports_by_node, diagnostics
        )
        _validate_connection_endpoint(
            connection, index, "target", nodes_by_id, ports_by_node, diagnostics
        )
        _validate_connection_message_types(
            connection, index, nodes_by_id, ports_by_node, diagnostics
        )


def _validate_connection_endpoint(
    connection: ConnectionSpec,
    index: int,
    side: str,
    nodes_by_id: dict[str, NodeSpec],
    ports_by_node: dict[str, dict[str, PortSpec]],
    diagnostics: list[Diagnostic],
) -> None:
    node_id = connection.source if side == "source" else connection.target
    port_name = connection.source_port if side == "source" else connection.target_port
    expected_direction = PortDirection.OUTPUT if side == "source" else PortDirection.INPUT
    path = f"connections[{index}]"

    node = nodes_by_id.get(node_id)
    if node is None:
        role = "source" if side == "source" else "target"
        _error(
            diagnostics,
            DiagnosticCode.UNKNOWN_NODE,
            f"Connection {role} {node_id!r} does not name an existing node.",
            f"{path}.{side}",
        )
        return
    if port_name is None:
        return

    port = ports_by_node.get(node_id, {}).get(port_name)
    if port is None:
        _error(
            diagnostics,
            DiagnosticCode.UNKNOWN_PORT,
            f"Node {node_id!r} has no {side} port named {port_name!r}.",
            f"{path}.{side}_port",
        )
    elif port.direction is not expected_direction:
        _error(
            diagnostics,
            DiagnosticCode.WRONG_PORT_DIRECTION,
            f"Port {node_id!r}.{port_name} is an {port.direction.value} port; "
            f"a connection {side} requires an {expected_direction.value} port.",
            f"{path}.{side}_port",
        )


def _validate_connection_message_types(
    connection: ConnectionSpec,
    index: int,
    nodes_by_id: dict[str, NodeSpec],
    ports_by_node: dict[str, dict[str, PortSpec]],
    diagnostics: list[Diagnostic],
) -> None:
    if connection.source_port is None or connection.target_port is None:
        return
    if connection.source not in nodes_by_id or connection.target not in nodes_by_id:
        return
    source_port = ports_by_node.get(connection.source, {}).get(connection.source_port)
    target_port = ports_by_node.get(connection.target, {}).get(connection.target_port)
    if source_port is None or target_port is None:
        return
    if (
        source_port.message_type is not None
        and target_port.message_type is not None
        and source_port.message_type != target_port.message_type
    ):
        _error(
            diagnostics,
            DiagnosticCode.INCOMPATIBLE_MESSAGE_TYPE,
            f"Connection sends message {source_port.message_type!r} from "
            f"{connection.source}.{connection.source_port} to "
            f"{connection.target}.{connection.target_port}, which expects "
            f"{target_port.message_type!r}.",
            f"connections[{index}]",
        )


def validate_model(model: ModelSpec) -> ValidationResult:
    """Validate a model specification and return all diagnostics.

    Validation is pure and never mutates the model. Errors identify the failing
    node, parameter, port, or connection through dotted paths.
    """
    diagnostics: list[Diagnostic] = []
    if model.schema_version != SPEC_VERSION:
        _error(
            diagnostics,
            DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION,
            f"Unsupported specification version {model.schema_version!r}; "
            f"expected {SPEC_VERSION!r}.",
            "schema_version",
        )
    _validate_identifier(diagnostics, model.id, "id", "Model id")
    if not model.name.strip():
        _error(
            diagnostics,
            DiagnosticCode.INVALID_NAME,
            "Model name must be a non-empty string.",
            "name",
        )
    message_names = _validate_messages(model, diagnostics)
    _validate_parameters(model, diagnostics)
    _validate_curves(model, diagnostics)
    nodes_by_id, ports_by_node = _validate_nodes(model, message_names, diagnostics)
    _validate_connections(model, nodes_by_id, ports_by_node, diagnostics)
    return ValidationResult(tuple(diagnostics))


def validate_experiment(experiment: ExperimentSpec) -> ValidationResult:
    """Validate experiment settings and return all diagnostics."""
    diagnostics: list[Diagnostic] = []
    if experiment.schema_version != SPEC_VERSION:
        _error(
            diagnostics,
            DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION,
            f"Unsupported specification version {experiment.schema_version!r}; "
            f"expected {SPEC_VERSION!r}.",
            "schema_version",
        )
    _validate_identifier(diagnostics, experiment.name, "name", "Experiment name")
    if experiment.horizon is not None and (
        not _is_real(experiment.horizon) or experiment.horizon < 0
    ):
        _error(
            diagnostics,
            DiagnosticCode.INVALID_HORIZON,
            f"Experiment horizon must be a finite non-negative number or None, "
            f"got {experiment.horizon!r}.",
            "horizon",
        )
    if isinstance(experiment.replications, bool) or experiment.replications < 1:
        _error(
            diagnostics,
            DiagnosticCode.INVALID_REPLICATIONS,
            f"Experiment replications must be an integer >= 1, got {experiment.replications!r}.",
            "replications",
        )
    if isinstance(experiment.seed, bool) or experiment.seed < 0 or experiment.seed > 2**64 - 1:
        _error(
            diagnostics,
            DiagnosticCode.INVALID_SEED,
            f"Experiment seed must be an integer between 0 and 2**64 - 1, got {experiment.seed!r}.",
            "seed",
        )
    return ValidationResult(tuple(diagnostics))


def validate_spec(spec: ModelSpec | ExperimentSpec) -> ValidationResult:
    """Validate a model or experiment specification."""
    if isinstance(spec, ModelSpec):
        return validate_model(spec)
    return validate_experiment(spec)


__all__ = [
    "validate_experiment",
    "validate_model",
    "validate_spec",
]
