"""Portable JSON-compatible serialization for model and experiment specs.

This module implements the v0 serialization hook. It is intentionally strict:
unknown keys, unsupported versions, and native components are rejected rather
than silently dropped. Full project/JSON Schema support arrives with the
portable model schema in a later milestone.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import cast

from gliderx.spec.model import (
    SPEC_VERSION,
    ConnectionSpec,
    CurveMode,
    CurveSpec,
    CurveValue,
    ExperimentSpec,
    FieldSpec,
    MessageSpec,
    ModelSpec,
    NodeKind,
    NodeSpec,
    ParameterSpec,
    PortDirection,
    PortSpec,
    SpecScalar,
    SpecValue,
    ValueType,
)
from gliderx.spec.validation import validate_experiment, validate_model


class SerializationError(ValueError):
    """Raised when a specification document or value cannot be serialized."""


class PortableSerializationError(SerializationError):
    """Raised when a model containing native Python components is exported."""


class UnsupportedSchemaVersionError(SerializationError):
    """Raised when a document declares a different specification version."""


def _encode_value(value: SpecValue) -> object:
    if isinstance(value, tuple):
        return [_encode_value(item) for item in value]
    return value


def _field_to_dict(field: FieldSpec) -> dict[str, object]:
    result: dict[str, object] = {
        "name": field.name,
        "value_type": field.value_type.value,
        "description": field.description,
    }
    if field.default is not None:
        result["default"] = field.default
    return result


def _parameter_to_dict(parameter: ParameterSpec) -> dict[str, object]:
    result: dict[str, object] = {
        "name": parameter.name,
        "value_type": parameter.value_type.value,
        "description": parameter.description,
    }
    if parameter.default is not None:
        result["default"] = parameter.default
    return result


def _port_to_dict(port: PortSpec) -> dict[str, object]:
    return {
        "name": port.name,
        "direction": port.direction.value,
        "message_type": port.message_type,
    }


def _node_to_dict(node: NodeSpec) -> dict[str, object]:
    return {
        "id": node.id,
        "kind": node.kind.value,
        "description": node.description,
        "ports": [_port_to_dict(port) for port in node.ports],
        "config": {
            key: _encode_value(value)
            for key, value in sorted(node.config, key=lambda item: item[0])
        },
    }


def _connection_to_dict(connection: ConnectionSpec) -> dict[str, object]:
    return {
        "source": connection.source,
        "target": connection.target,
        "source_port": connection.source_port,
        "target_port": connection.target_port,
    }


def _curve_scalar_to_json(value: CurveValue) -> CurveValue:
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    return str(value)


def _curve_to_dict(curve: CurveSpec) -> dict[str, object]:
    return {
        "name": curve.name,
        "mode": curve.mode.value,
        "description": curve.description,
        "points": [
            [_curve_scalar_to_json(argument), _curve_scalar_to_json(value)]
            for argument, value in curve.points
        ],
    }


def _model_to_dict(model: ModelSpec) -> dict[str, object]:
    validation = validate_model(model)
    validation.raise_for_errors(context="model")
    for node in model.nodes:
        if node.native is not None:
            raise PortableSerializationError(
                f"nodes.{node.id}.native: node {node.id!r} uses native component "
                f"{node.native.name!r}, which cannot be represented in a portable specification."
            )
    return {
        "schema_version": model.schema_version,
        "kind": "model",
        "id": model.id,
        "name": model.name,
        "description": model.description,
        "messages": [
            {
                "name": message.name,
                "description": message.description,
                "fields": [_field_to_dict(field) for field in message.fields],
            }
            for message in model.messages
        ],
        "parameters": [_parameter_to_dict(parameter) for parameter in model.parameters],
        "curves": [_curve_to_dict(curve) for curve in model.curves],
        "nodes": [_node_to_dict(node) for node in model.nodes],
        "connections": [_connection_to_dict(connection) for connection in model.connections],
    }


def _experiment_to_dict(experiment: ExperimentSpec) -> dict[str, object]:
    validate_experiment(experiment).raise_for_errors(context="experiment")
    return {
        "schema_version": experiment.schema_version,
        "kind": "experiment",
        "name": experiment.name,
        "horizon": experiment.horizon,
        "replications": experiment.replications,
        "seed": experiment.seed,
    }


def to_dict(spec: ModelSpec | ExperimentSpec) -> dict[str, object]:
    """Convert a valid model or experiment specification to JSON-compatible data.

    Raises:
        SpecValidationError: If the specification is invalid.
        PortableSerializationError: If a model contains native components.
        TypeError: If ``spec`` is not a model or experiment specification.
    """
    if isinstance(spec, ModelSpec):
        return _model_to_dict(spec)
    return _experiment_to_dict(spec)


def _mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise SerializationError(f"{path}: expected a JSON object.")
    mapping = cast("Mapping[object, object]", value)
    for key in mapping:
        if not isinstance(key, str):
            raise SerializationError(f"{path}: object keys must be strings.")
    return cast("Mapping[str, object]", mapping)


def _sequence(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise SerializationError(f"{path}: expected a JSON array.")
    return cast("list[object]", value)


def _check_keys(
    data: Mapping[str, object],
    path: str,
    *,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
) -> None:
    keys = set(data)
    missing = sorted(required - keys)
    unknown = sorted(keys - required - optional)
    problems: list[str] = []
    if missing:
        problems.append(f"missing key(s): {', '.join(missing)}")
    if unknown:
        problems.append(f"unknown key(s): {', '.join(unknown)}")
    if problems:
        raise SerializationError(f"{path}: {'; '.join(problems)}.")


def _required_str(data: Mapping[str, object], key: str, path: str) -> str:
    value = data[key]
    if not isinstance(value, str):
        raise SerializationError(f"{path}.{key}: expected a string.")
    return value


def _optional_str(data: Mapping[str, object], key: str, path: str) -> str | None:
    value = data[key]
    if value is None:
        return None
    if not isinstance(value, str):
        raise SerializationError(f"{path}.{key}: expected a string or null.")
    return value


def _parse_enum[EnumT: StrEnum](enum_type: type[EnumT], raw: object, path: str) -> EnumT:
    if isinstance(raw, str):
        try:
            return enum_type(raw)
        except ValueError:
            pass
    allowed = ", ".join(repr(member.value) for member in enum_type)
    raise SerializationError(f"{path}: expected one of {allowed}; got {raw!r}.")


def _parse_scalar_value(raw: object, path: str) -> SpecScalar:
    if raw is None or isinstance(raw, (str, bool, int)):
        return raw
    if isinstance(raw, float):
        if raw != raw or raw in (float("inf"), float("-inf")):
            raise SerializationError(f"{path}: non-finite numbers are not allowed.")
        return raw
    raise SerializationError(f"{path}: expected a scalar JSON value.")


def _parse_value(raw: object, path: str) -> SpecValue:
    if isinstance(raw, list):
        items = cast("list[object]", raw)
        return tuple(_parse_value(item, f"{path}[{index}]") for index, item in enumerate(items))
    return _parse_scalar_value(raw, path)


def _parse_field(raw: object, path: str) -> FieldSpec:
    data = _mapping(raw, path)
    _check_keys(
        data,
        path,
        required=frozenset({"name", "value_type", "description"}),
        optional=frozenset({"default"}),
    )
    value_type = _parse_enum(ValueType, data["value_type"], f"{path}.value_type")
    default = _parse_scalar_value(data["default"], f"{path}.default") if "default" in data else None
    return FieldSpec(
        name=_required_str(data, "name", path),
        value_type=value_type,
        default=default,
        description=_required_str(data, "description", path),
    )


def _parse_parameter(raw: object, path: str) -> ParameterSpec:
    data = _mapping(raw, path)
    _check_keys(
        data,
        path,
        required=frozenset({"name", "value_type", "description"}),
        optional=frozenset({"default"}),
    )
    value_type = _parse_enum(ValueType, data["value_type"], f"{path}.value_type")
    default = _parse_scalar_value(data["default"], f"{path}.default") if "default" in data else None
    return ParameterSpec(
        name=_required_str(data, "name", path),
        value_type=value_type,
        default=default,
        description=_required_str(data, "description", path),
    )


def _parse_message(raw: object, path: str) -> MessageSpec:
    data = _mapping(raw, path)
    _check_keys(data, path, required=frozenset({"name", "description", "fields"}))
    fields = tuple(
        _parse_field(item, f"{path}.fields[{index}]")
        for index, item in enumerate(_sequence(data["fields"], f"{path}.fields"))
    )
    return MessageSpec(
        name=_required_str(data, "name", path),
        fields=fields,
        description=_required_str(data, "description", path),
    )


def _parse_port(raw: object, path: str) -> PortSpec:
    data = _mapping(raw, path)
    _check_keys(data, path, required=frozenset({"name", "direction", "message_type"}))
    return PortSpec(
        name=_required_str(data, "name", path),
        direction=_parse_enum(PortDirection, data["direction"], f"{path}.direction"),
        message_type=_optional_str(data, "message_type", path),
    )


def _parse_node(raw: object, path: str) -> NodeSpec:
    data = _mapping(raw, path)
    if "native" in data:
        raise SerializationError(
            f"{path}.native: native Python components are not portable and cannot be deserialized."
        )
    _check_keys(
        data,
        path,
        required=frozenset({"id", "kind", "description", "ports", "config"}),
    )
    ports = tuple(
        _parse_port(item, f"{path}.ports[{index}]")
        for index, item in enumerate(_sequence(data["ports"], f"{path}.ports"))
    )
    config_data = _mapping(data["config"], f"{path}.config")
    config = tuple(
        (key, _parse_value(value, f"{path}.config.{key}"))
        for key, value in sorted(config_data.items())
    )
    return NodeSpec(
        id=_required_str(data, "id", path),
        kind=_parse_enum(NodeKind, data["kind"], f"{path}.kind"),
        ports=ports,
        config=config,
        native=None,
        description=_required_str(data, "description", path),
    )


def _parse_connection(raw: object, path: str) -> ConnectionSpec:
    data = _mapping(raw, path)
    _check_keys(data, path, required=frozenset({"source", "target", "source_port", "target_port"}))
    return ConnectionSpec(
        source=_required_str(data, "source", path),
        target=_required_str(data, "target", path),
        source_port=_optional_str(data, "source_port", path),
        target_port=_optional_str(data, "target_port", path),
    )


def _parse_curve_scalar(raw: object, path: str) -> CurveValue:
    if isinstance(raw, bool):
        raise SerializationError(f"{path}: expected a finite real number or string.")
    if isinstance(raw, (int, str)):
        return raw
    if isinstance(raw, float):
        if raw != raw or raw in (float("inf"), float("-inf")):
            raise SerializationError(f"{path}: non-finite numbers are not allowed.")
        return raw
    raise SerializationError(f"{path}: expected a finite real number or string.")


def _parse_curve(raw: object, path: str) -> CurveSpec:
    data = _mapping(raw, path)
    _check_keys(
        data,
        path,
        required=frozenset({"name", "mode", "description", "points"}),
    )
    points: list[tuple[CurveValue, CurveValue]] = []
    for point_index, raw_point in enumerate(_sequence(data["points"], f"{path}.points")):
        point_path = f"{path}.points[{point_index}]"
        point = _sequence(raw_point, point_path)
        if len(point) != 2:
            raise SerializationError(f"{point_path}: expected exactly two values.")
        points.append(
            (
                _parse_curve_scalar(point[0], f"{point_path}[0]"),
                _parse_curve_scalar(point[1], f"{point_path}[1]"),
            )
        )
    return CurveSpec(
        name=_required_str(data, "name", path),
        mode=_parse_enum(CurveMode, data["mode"], f"{path}.mode"),
        points=tuple(points),
        description=_required_str(data, "description", path),
    )


def _parse_model(data: Mapping[str, object]) -> ModelSpec:
    _check_keys(
        data,
        "model",
        required=frozenset(
            {
                "schema_version",
                "kind",
                "id",
                "name",
                "description",
                "messages",
                "parameters",
                "curves",
                "nodes",
                "connections",
            }
        ),
    )
    model = ModelSpec(
        id=_required_str(data, "id", "model"),
        name=_required_str(data, "name", "model"),
        description=_required_str(data, "description", "model"),
        messages=tuple(
            _parse_message(item, f"model.messages[{index}]")
            for index, item in enumerate(_sequence(data["messages"], "model.messages"))
        ),
        parameters=tuple(
            _parse_parameter(item, f"model.parameters[{index}]")
            for index, item in enumerate(_sequence(data["parameters"], "model.parameters"))
        ),
        curves=tuple(
            _parse_curve(item, f"model.curves[{index}]")
            for index, item in enumerate(_sequence(data["curves"], "model.curves"))
        ),
        nodes=tuple(
            _parse_node(item, f"model.nodes[{index}]")
            for index, item in enumerate(_sequence(data["nodes"], "model.nodes"))
        ),
        connections=tuple(
            _parse_connection(item, f"model.connections[{index}]")
            for index, item in enumerate(_sequence(data["connections"], "model.connections"))
        ),
        schema_version=SPEC_VERSION,
    )
    validate_model(model).raise_for_errors(context="decoded model")
    return model


def _parse_experiment(data: Mapping[str, object]) -> ExperimentSpec:
    _check_keys(
        data,
        "experiment",
        required=frozenset({"schema_version", "kind", "name", "horizon", "replications", "seed"}),
    )
    raw_horizon = data["horizon"]
    if raw_horizon is None:
        horizon: float | None = None
    elif isinstance(raw_horizon, bool) or not isinstance(raw_horizon, (int, float)):
        raise SerializationError("experiment.horizon: expected a number or null.")
    else:
        horizon = float(raw_horizon)
    raw_replications = data["replications"]
    if isinstance(raw_replications, bool) or not isinstance(raw_replications, int):
        raise SerializationError("experiment.replications: expected an integer.")
    raw_seed = data["seed"]
    if isinstance(raw_seed, bool) or not isinstance(raw_seed, int):
        raise SerializationError("experiment.seed: expected an integer.")
    experiment = ExperimentSpec(
        name=_required_str(data, "name", "experiment"),
        horizon=horizon,
        replications=raw_replications,
        seed=raw_seed,
        schema_version=SPEC_VERSION,
    )
    validate_experiment(experiment).raise_for_errors(context="decoded experiment")
    return experiment


def from_dict(data: Mapping[str, object]) -> ModelSpec | ExperimentSpec:
    """Decode and validate a model or experiment document.

    Args:
        data: JSON-compatible mapping produced by :func:`to_dict` or an
            equivalent JSON/YAML document.

    Returns:
        A validated immutable :class:`ModelSpec` or :class:`ExperimentSpec`.

    Raises:
        UnsupportedSchemaVersionError: If the document uses another version.
        SerializationError: If the document shape or a value is invalid.
        SpecValidationError: If the decoded specification violates model rules.
    """
    document = _mapping(data, "document")
    version = document.get("schema_version")
    if not isinstance(version, str):
        raise SerializationError("document.schema_version: expected a string.")
    if version != SPEC_VERSION:
        raise UnsupportedSchemaVersionError(
            f"document.schema_version: unsupported specification version {version!r}; "
            f"expected {SPEC_VERSION!r}."
        )
    kind = document.get("kind")
    if kind == "model":
        return _parse_model(document)
    if kind == "experiment":
        return _parse_experiment(document)
    raise SerializationError(f"document.kind: expected 'model' or 'experiment'; got {kind!r}.")


__all__ = [
    "PortableSerializationError",
    "SerializationError",
    "UnsupportedSchemaVersionError",
    "from_dict",
    "to_dict",
]
