"""Canonical JSON, hashing, and model fingerprint utilities for provenance."""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import inspect
import json
import math
import types
from collections.abc import Iterable, Mapping, Sequence
from enum import IntEnum, StrEnum
from typing import Any, cast

from gliderx.arrays import Array
from gliderx.authoring import Model, Node
from gliderx.curves import Curve
from gliderx.distributions.spec import Distribution
from gliderx.kernel.results import (
    SimulationResult,
    TableRecorder,
    TrajectoryRecorder,
)
from gliderx.kernel.tabulation import FrequencyTable
from gliderx.messages import Message

MODEL_FINGERPRINT_DOMAIN = "glider-x:model-fingerprint:v1"
"""Domain prefix included in canonical authoring-model fingerprints."""


def canonical_json_text(value: object) -> str:
    """Render a JSON-compatible value in canonical sorted, compact form."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_hash(value: object) -> str:
    """Return the SHA-256 hex digest of the canonical JSON representation."""
    return hashlib.sha256(canonical_json_text(value).encode("utf-8")).hexdigest()


def _type_key(value: object) -> str:
    cls = type(value)
    return f"{cls.__module__}.{cls.__qualname__}"


def _canonical_float(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Non-finite float cannot be hashed canonically: {value!r}.")
    return 0.0 if value == 0.0 else float(value)


def _canonical_constant(value: object, *, stack: set[int]) -> object:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return _canonical_float(value)
    if isinstance(value, complex):
        return {"$complex": [_canonical_float(value.real), _canonical_float(value.imag)]}
    if isinstance(value, bytes):
        return {"$bytes": value.hex()}
    if isinstance(value, types.CodeType):
        return _canonical_code(value, stack=stack)
    if isinstance(value, tuple):
        items = cast("tuple[object, ...]", value)
        return ["$tuple", *(_canonical_constant(item, stack=stack) for item in items)]
    if isinstance(value, frozenset):
        items = cast("frozenset[object]", value)
        rendered = [_canonical_constant(item, stack=stack) for item in items]
        rendered.sort(key=canonical_json_text)
        return ["$frozenset", *rendered]
    if value is Ellipsis:
        return {"$ellipsis": True}
    return {"$constant_type": _type_key(value)}


def _canonical_code(code: types.CodeType, *, stack: set[int]) -> object:
    code_id = id(code)
    if code_id in stack:
        return {"$code_ref": code.co_name}
    stack.add(code_id)
    try:
        constants = [
            _canonical_constant(item, stack=stack)
            for item in cast("tuple[object, ...]", code.co_consts)
        ]
        return {
            "$code": {
                "name": code.co_name,
                "qualname": getattr(code, "co_qualname", code.co_name),
                "argcount": code.co_argcount,
                "posonlyargcount": code.co_posonlyargcount,
                "kwonlyargcount": code.co_kwonlyargcount,
                "nlocals": code.co_nlocals,
                "stacksize": code.co_stacksize,
                "flags": code.co_flags,
                "code": hashlib.sha256(code.co_code).hexdigest(),
                "consts": constants,
                "names": list(code.co_names),
                "varnames": list(code.co_varnames),
                "freevars": list(code.co_freevars),
                "cellvars": list(code.co_cellvars),
                "exceptiontable": hashlib.sha256(
                    getattr(code, "co_exceptiontable", b"")
                ).hexdigest(),
            }
        }
    finally:
        stack.discard(code_id)


def _callable_label(value: object) -> str:
    module = getattr(value, "__module__", None)
    qualname = getattr(value, "__qualname__", None)
    if isinstance(module, str) and isinstance(qualname, str):
        return f"{module}.{qualname}"
    cls = type(value)
    return f"{cls.__module__}.{cls.__qualname__}"


class _Canonicalizer:
    """Convert authoring model content into deterministic JSON-compatible data."""

    def __init__(self, *, node_names: Mapping[int, str]) -> None:
        self._node_names = dict(node_names)
        self._stack: set[int] = set()

    def model_content(self, model: Model) -> dict[str, object]:
        """Return the canonical content representation of an authoring model."""
        inputs = [
            {
                "name": definition.name,
                "value_type": definition.value_type.value,
                "default": self.render(definition.default),
                "constraint": self.render(definition.constraint),
                "description": definition.description,
            }
            for definition in model.inputs.values()
        ]
        curves = [
            {
                "name": spec.name,
                "mode": spec.mode.value,
                "points": [
                    [self.render(argument), self.render(value)] for argument, value in spec.points
                ],
                "description": spec.description,
            }
            for spec in model.curve_specs()
        ]
        tables = [
            {
                "name": name,
                "edges": self.render(table.edges),
                "width": self.render(table.width),
                "intervals": table.intervals,
            }
            for name, table in model.tables.items()
        ]
        trajectories = [
            {
                "name": name,
                "unit": recorder.unit,
                "description": recorder.description,
            }
            for name, recorder in model.trajectory_recorders.items()
        ]
        recorders = [
            {
                "name": name,
                "columns": list(recorder.columns),
                "description": recorder.description,
            }
            for name, recorder in model.table_recorders.items()
        ]
        metrics = [
            {
                "name": definition.name,
                "description": definition.description,
                "unit": definition.unit,
                "aggregation_level": definition.aggregation_level.value,
                "origin": definition.origin.value,
            }
            for definition in model.metrics.values()
        ]
        nodes = [self._render_node(node) for node in model.nodes]
        resolved = model.resolved_connections()
        connections = {name: list(targets) for name, targets in resolved.items()}
        initial_activations = [
            {
                "node": activation.node_name,
                "at": _canonical_float(activation.at),
                "priority": activation.priority,
                "label": activation.label,
            }
            for activation in model._initial_activations  # pyright: ignore[reportPrivateUsage]
        ]
        return {
            "domain": MODEL_FINGERPRINT_DOMAIN,
            "name": model.name,
            "description": model.description,
            "inputs": inputs,
            "curves": curves,
            "tables": tables,
            "trajectories": trajectories,
            "table_recorders": recorders,
            "metrics": metrics,
            "nodes": nodes,
            "connections": connections,
            "initial_activations": initial_activations,
        }

    def _enter(self, value: object) -> bool:
        value_id = id(value)
        if value_id in self._stack:
            return False
        self._stack.add(value_id)
        return True

    def _leave(self, value: object) -> None:
        self._stack.discard(id(value))

    def render(self, value: object, *, safe_closures: bool = False) -> object:
        """Render a value canonically.

        When ``safe_closures`` is true, mutable containers and mutable
        dataclasses are represented by type only rather than their live
        contents. This keeps callback fingerprints stable when normal run state
        inside a closure changes.
        """
        if value is None or isinstance(value, (bool, str)):
            return value
        if isinstance(value, IntEnum):
            return {"$enum": [type(value).__module__, type(value).__qualname__, int(value)]}
        if isinstance(value, StrEnum):
            return {"$strenum": [type(value).__module__, type(value).__qualname__, str(value)]}
        if isinstance(value, int) and not isinstance(value, bool):
            return int(value)
        if isinstance(value, float):
            return _canonical_float(value)
        if isinstance(value, bytes):
            return {"$bytes": value.hex()}
        if value is Ellipsis:
            return {"$ellipsis": True}
        if isinstance(value, Node):
            node_name = self._node_names.get(id(value))
            if node_name is not None:
                return {"$node": node_name}
            return {"$external_node": value.name, "$type": _type_key(value)}
        if isinstance(value, Model):
            return {"$model": value.name}
        if isinstance(value, type):
            return self._render_type(value)
        if isinstance(value, Message):
            return self._render_message(value)
        if isinstance(value, Distribution):
            return {
                "$distribution": {
                    "name": value.name,
                    "parameters": self.render(dict(value.parameters)),
                }
            }
        if isinstance(value, Curve):
            return {
                "$curve": {
                    "name": value.name,
                    "mode": value.mode.value,
                    "points": [
                        [self.render(argument), self.render(curve_value)]
                        for argument, curve_value in value.points
                    ],
                }
            }
        if isinstance(value, Array):
            return {
                "$array": {
                    "shape": list(value.shape),
                    "lower": list(value.lower),
                    "dtype": self._render_dtype(value.dtype),
                    "values": [self.render(item) for item in value.values],
                }
            }
        if isinstance(value, FrequencyTable):
            return {
                "$frequency_table": {
                    "name": value.name,
                    "edges": self.render(value.edges),
                    "width": self.render(value.width),
                    "counts": list(value.counts),
                }
            }
        if isinstance(value, TrajectoryRecorder):
            return {
                "$trajectory_recorder": {
                    "name": value.name,
                    "unit": value.unit,
                    "description": value.description,
                    "times": list(value.times),
                    "values": list(value.values),
                }
            }
        if isinstance(value, TableRecorder):
            return {
                "$table_recorder": {
                    "name": value.name,
                    "columns": list(value.columns),
                    "description": value.description,
                    "rows": [list(row) for row in value.rows],
                }
            }
        if isinstance(value, types.CodeType):
            return _canonical_code(value, stack=set())
        if isinstance(value, functools.partial):
            return self._render_partial(
                cast("functools.partial[object]", value),
                safe_closures=safe_closures,
            )
        if inspect.isfunction(value):
            return self._render_function(value, safe_closures=safe_closures)
        if inspect.ismethod(value):
            return self._render_method(value, safe_closures=safe_closures)
        if inspect.isbuiltin(value):
            return {"$builtin": _callable_label(value)}
        if callable(value):
            return {"$callable_object": _type_key(value)}
        if isinstance(value, Mapping):
            mapping = cast("Mapping[object, object]", value)
            if safe_closures:
                return {"$mapping_type": _type_key(mapping)}
            return self._render_mapping(mapping)
        if isinstance(value, list):
            items = cast("list[object]", value)
            if safe_closures:
                return {"$list_type": _type_key(items)}
            return self._render_sequence(items)
        if isinstance(value, tuple):
            return self._render_sequence(cast("tuple[object, ...]", value))
        if isinstance(value, (set, frozenset)):
            if safe_closures and isinstance(value, set):
                return {"$set_type": _type_key(cast("set[object]", value))}
            return self._render_set(cast("set[object] | frozenset[object]", value))
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return self._render_dataclass(value, safe_closures=safe_closures)
        return {"$object": _type_key(value)}

    def _render_type(self, value: type) -> object:
        if issubclass(value, Message):
            schema = value.message_schema()
            return {
                "$message_class": {
                    "module": value.__module__,
                    "qualname": value.__qualname__,
                    "type": schema.name,
                    "fields": [
                        {
                            "name": field.name,
                            "value_type": field.value_type.value,
                            "default": self.render(field.default),
                            "description": field.description,
                        }
                        for field in schema.fields
                    ],
                }
            }
        if issubclass(value, IntEnum):
            return {
                "$enum_class": {
                    "module": value.__module__,
                    "qualname": value.__qualname__,
                    "members": [[name, int(member)] for name, member in value.__members__.items()],
                }
            }
        return {"$type": f"{value.__module__}.{value.__qualname__}"}

    def _render_dtype(self, value: object) -> object:
        if isinstance(value, type):
            return self._render_type(value)
        return {"$type": str(value)}

    def _render_message(self, value: Message) -> object:
        message_cls = type(value)
        return {
            "$message": self._render_type(message_cls),
            "payload": self.render(value.payload),
        }

    def _render_node(self, node: Node) -> object:
        if not self._enter(node):
            return {"$cycle": _type_key(node)}
        try:
            slot_names: list[str] = []
            for cls in type(node).__mro__:
                raw_slots = cls.__dict__.get("__slots__", ())
                slots = (raw_slots,) if isinstance(raw_slots, str) else raw_slots
                for slot in cast("Iterable[object]", slots):
                    if isinstance(slot, str) and slot not in slot_names:
                        slot_names.append(slot)
            slot_values: dict[str, object] = {}
            for slot in slot_names:
                if slot == "_model":
                    continue
                try:
                    slot_value: object = getattr(node, slot)
                except AttributeError:
                    continue
                slot_values[slot] = self.render(slot_value)
            return {
                "$node_definition": {
                    "type": _type_key(node),
                    "name": node.name,
                    "index": node.index,
                    "collection": node.collection,
                    "slots": slot_values,
                }
            }
        finally:
            self._leave(node)

    def _render_sequence(self, value: Sequence[object]) -> list[object]:
        if not self._enter(value):
            return ["$cycle", _type_key(value)]
        try:
            return ["$sequence", *(self.render(item) for item in value)]
        finally:
            self._leave(value)

    def _render_set(self, value: set[object] | frozenset[object]) -> object:
        if not self._enter(value):
            return {"$cycle": _type_key(value)}
        try:
            rendered = [self.render(item) for item in value]
            rendered.sort(key=canonical_json_text)
            return {"$set": rendered}
        finally:
            self._leave(value)

    def _render_mapping(self, value: Mapping[object, object]) -> dict[str, object] | object:
        if not self._enter(value):
            return {"$cycle": _type_key(value)}
        try:
            keys: list[tuple[str, object]] = []
            for raw_key, raw_value in value.items():
                if isinstance(raw_key, str):
                    key_text = raw_key
                elif isinstance(raw_key, Node):
                    key_text = self._node_names.get(id(raw_key), raw_key.name)
                else:
                    key_text = f"{raw_key!r}"
                keys.append((key_text, raw_value))
            keys.sort(key=lambda item: item[0])
            result: dict[str, object] = {}
            for key_text, raw_value in keys:
                result[key_text] = self.render(raw_value)
            return result
        finally:
            self._leave(value)

    def _render_dataclass(self, value: object, *, safe_closures: bool) -> object:
        params = getattr(type(value), "__dataclass_params__", None)
        is_frozen = bool(getattr(params, "frozen", False))
        if safe_closures and not is_frozen:
            return {"$dataclass_type": _type_key(value)}
        if not self._enter(value):
            return {"$cycle": _type_key(value)}
        try:
            dataclass_fields = dataclasses.fields(cast("Any", value))
            fields = {
                dataclass_field.name: self.render(
                    getattr(value, dataclass_field.name),
                    safe_closures=safe_closures,
                )
                for dataclass_field in dataclass_fields
            }
            return {
                "$dataclass": {
                    "type": _type_key(value),
                    "fields": fields,
                }
            }
        finally:
            self._leave(value)

    def _render_partial(
        self,
        value: functools.partial[object],
        *,
        safe_closures: bool,
    ) -> object:
        return {
            "$partial": {
                "func": self.render(value.func, safe_closures=safe_closures),
                "args": self.render(value.args, safe_closures=safe_closures),
                "keywords": self.render(value.keywords or {}, safe_closures=safe_closures),
            }
        }

    def _render_function(self, value: types.FunctionType, *, safe_closures: bool) -> object:
        if not self._enter(value):
            return {"$function_ref": _callable_label(value)}
        try:
            closure: list[object] = []
            for cell in value.__closure__ or ():
                try:
                    cell_value = cell.cell_contents
                except ValueError:
                    closure.append({"$empty_cell": True})
                else:
                    closure.append(self.render(cell_value, safe_closures=True))
            defaults = (
                None
                if value.__defaults__ is None
                else self.render(value.__defaults__, safe_closures=True)
            )
            kwdefaults = (
                None
                if value.__kwdefaults__ is None
                else self.render(value.__kwdefaults__, safe_closures=True)
            )
            return {
                "$function": {
                    "module": value.__module__,
                    "qualname": value.__qualname__,
                    "code": _canonical_code(value.__code__, stack=set()),
                    "defaults": defaults,
                    "kwdefaults": kwdefaults,
                    "closure": closure,
                }
            }
        finally:
            self._leave(value)

    def _render_method(
        self,
        value: types.MethodType,
        *,
        safe_closures: bool,
    ) -> object:
        return {
            "$method": {
                "function": self.render(value.__func__, safe_closures=safe_closures),
                "self": self.render(value.__self__, safe_closures=safe_closures),
            }
        }


def model_fingerprint(model: Model) -> str:
    """Return a deterministic SHA-256 fingerprint of an authoring model.

    The fingerprint covers the model's structural definition, inputs, curves,
    frequency tables, recorders, nodes, connections, scheduled activations,
    and native callbacks (including captured immutable configuration such as
    parameter dataclasses, distributions, curves, and arrays). Mutable
    container values captured by closures are represented by type only so
    normal run state does not change the model fingerprint.
    """
    raw_model: object = cast("object", model)
    if not isinstance(raw_model, Model):
        raise TypeError("model_fingerprint() requires a gliderx.Model instance.")
    node_names = {id(node): node.name for node in raw_model.nodes}
    content = _Canonicalizer(node_names=node_names).model_content(raw_model)
    return canonical_hash(content)


def result_content_hash(result: SimulationResult) -> str:
    """Return the canonical SHA-256 content hash of a simulation result."""
    raw_result: object = cast("object", result)
    if not isinstance(raw_result, SimulationResult):
        raise TypeError("result_content_hash() requires a SimulationResult instance.")
    return canonical_hash(raw_result.to_dict())


def canonical_model_content(model: Model) -> dict[str, object]:
    """Return the canonical fingerprint content for inspection and diffs."""
    raw_model: object = cast("object", model)
    if not isinstance(raw_model, Model):
        raise TypeError("canonical_model_content() requires a gliderx.Model instance.")
    node_names = {id(node): node.name for node in raw_model.nodes}
    return _Canonicalizer(node_names=node_names).model_content(raw_model)


def canonicalize_json_scalar(value: object, *, label: str) -> object:
    """Validate and canonicalize a scalar JSON-compatible value."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return _canonical_float(value)
    raise TypeError(f"{label} must be a JSON scalar value, got {type(value).__name__}.")
