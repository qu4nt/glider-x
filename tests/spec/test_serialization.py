"""Tests for the v0 portable serialization hook."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, cast

import pytest

from gliderx.spec import (
    SPEC_VERSION,
    CurveMode,
    CurveSpec,
    ExperimentSpec,
    FieldSpec,
    MessageSpec,
    ModelSpec,
    NativeComponent,
    NodeKind,
    NodeSpec,
    ParameterSpec,
    PortableSerializationError,
    SerializationError,
    SpecValidationError,
    UnsupportedSchemaVersionError,
    ValueType,
    from_dict,
    to_dict,
)
from tests.spec.helpers import make_model


def roundtrip_json(document: dict[str, object]) -> dict[str, object]:
    return cast("dict[str, object]", json.loads(json.dumps(document)))


def test_model_roundtrip_through_json() -> None:
    model = replace(
        make_model(),
        nodes=(
            replace(
                make_model().nodes[0],
                config=(("matrix", ((1, 2), (3, 4))), ("rate", 0.5)),
            ),
            *make_model().nodes[1:],
        ),
    )
    document = to_dict(model)

    assert document["schema_version"] == SPEC_VERSION
    assert document["kind"] == "model"
    decoded = from_dict(roundtrip_json(document))

    assert isinstance(decoded, ModelSpec)
    assert decoded == model
    assert to_dict(decoded) == document
    assert validate_serialized_types(document) is None


def validate_serialized_types(document: dict[str, object]) -> None:
    """Assert that the document contains only JSON-compatible containers."""
    json.dumps(document, allow_nan=False)


def test_configuration_arrays_roundtrip_as_tuples() -> None:
    document = to_dict(make_model())
    nodes = cast("list[dict[str, object]]", document["nodes"])
    nodes[0]["config"] = {"matrix": [[1, 2], [3, 4]]}

    decoded = from_dict(document)

    assert isinstance(decoded, ModelSpec)
    assert decoded.nodes[0].config == (("matrix", ((1, 2), (3, 4))),)


def test_experiment_roundtrip() -> None:
    for experiment in (
        ExperimentSpec(),
        ExperimentSpec(name="capacity_sweep", horizon=180.0, replications=30, seed=42),
    ):
        document = to_dict(experiment)
        assert document["schema_version"] == SPEC_VERSION
        assert document["kind"] == "experiment"
        decoded = from_dict(roundtrip_json(document))
        assert isinstance(decoded, ExperimentSpec)
        assert decoded == experiment
        assert to_dict(decoded) == document

    default_document = to_dict(ExperimentSpec())
    assert default_document["horizon"] is None


def test_native_components_are_rejected_for_portable_export() -> None:
    def handler() -> None:
        return None

    model = replace(
        make_model(),
        nodes=(
            *make_model().nodes,
            NodeSpec(
                "native_rule",
                NodeKind.GENERAL,
                native=NativeComponent("acme.rules.priority", handler, version="1.0"),
            ),
        ),
    )

    with pytest.raises(PortableSerializationError) as excinfo:
        to_dict(model)
    text = str(excinfo.value)
    assert "nodes.native_rule.native" in text
    assert "acme.rules.priority" in text
    assert "cannot be represented" in text


def test_to_dict_requires_a_valid_specification() -> None:
    with pytest.raises(SpecValidationError):
        to_dict(ModelSpec(id="empty", name="Empty"))
    with pytest.raises(SpecValidationError):
        to_dict(ExperimentSpec(replications=0))


def test_from_dict_rejects_unsupported_schema_version() -> None:
    document = to_dict(make_model())
    document["schema_version"] = "99.0"

    with pytest.raises(UnsupportedSchemaVersionError) as excinfo:
        from_dict(document)
    assert "99.0" in str(excinfo.value)
    assert "schema_version" in str(excinfo.value)


def test_from_dict_rejects_missing_or_wrong_envelope() -> None:
    with pytest.raises(SerializationError, match="schema_version"):
        from_dict({"kind": "model"})
    with pytest.raises(SerializationError, match="expected 'model' or 'experiment'"):
        from_dict({"schema_version": SPEC_VERSION, "kind": "scenario"})
    with pytest.raises(SerializationError, match="expected a JSON object"):
        from_dict(cast("Mapping[str, object]", []))


def test_from_dict_rejects_unknown_and_missing_keys() -> None:
    document = to_dict(make_model())
    document["extra"] = True
    with pytest.raises(SerializationError, match="unknown key\\(s\\): extra"):
        from_dict(document)

    document = to_dict(make_model())
    del document["connections"]
    with pytest.raises(SerializationError, match="missing key\\(s\\): connections"):
        from_dict(document)

    document = to_dict(make_model())
    nodes = cast("list[dict[str, object]]", document["nodes"])
    ports = cast("list[dict[str, object]]", nodes[0]["ports"])
    ports[0]["unexpected"] = 1
    with pytest.raises(SerializationError, match=r"model\.nodes\[0\]\.ports\[0\]"):
        from_dict(document)


def test_from_dict_rejects_native_component_key() -> None:
    document = to_dict(make_model())
    nodes = cast("list[dict[str, object]]", document["nodes"])
    nodes[0]["native"] = {"name": "acme.rule", "handler": "func"}

    with pytest.raises(SerializationError, match="native Python components are not portable"):
        from_dict(document)


def test_from_dict_rejects_malformed_values() -> None:
    document = to_dict(make_model())
    nodes = cast("list[dict[str, object]]", document["nodes"])
    ports = cast("list[dict[str, object]]", nodes[0]["ports"])
    ports[0]["direction"] = "sideways"
    with pytest.raises(SerializationError, match="direction"):
        from_dict(document)

    document = to_dict(make_model())
    messages = cast("list[dict[str, object]]", document["messages"])
    fields = cast("list[dict[str, object]]", messages[0]["fields"])
    fields[0]["default"] = [1, 2]
    with pytest.raises(SerializationError, match="default"):
        from_dict(document)

    document = to_dict(make_model())
    nodes = cast("list[dict[str, object]]", document["nodes"])
    config = cast("dict[str, object]", nodes[0]["config"])
    config["rate"] = float("nan")
    with pytest.raises(SerializationError, match="non-finite"):
        from_dict(document)

    document = to_dict(ExperimentSpec())
    document["horizon"] = "soon"
    with pytest.raises(SerializationError, match="horizon"):
        from_dict(document)


def test_from_dict_runs_semantic_validation() -> None:
    document = to_dict(make_model())
    nodes = cast("list[dict[str, object]]", document["nodes"])
    nodes[1]["id"] = nodes[0]["id"]

    with pytest.raises(SpecValidationError) as excinfo:
        from_dict(document)
    assert any("duplicate_node" in str(diagnostic) for diagnostic in excinfo.value.diagnostics)


def test_serialized_shape_contains_expected_sections() -> None:
    document: dict[str, Any] = to_dict(make_model())

    assert set(document) == {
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
    assert set(cast("dict[str, object]", document["messages"][0])) == {
        "name",
        "description",
        "fields",
    }
    assert set(cast("dict[str, object]", document["parameters"][0])) == {
        "name",
        "value_type",
        "description",
        "default",
    }
    assert set(cast("dict[str, object]", document["nodes"][0])) == {
        "id",
        "kind",
        "description",
        "ports",
        "config",
    }
    assert set(cast("dict[str, object]", document["connections"][0])) == {
        "source",
        "target",
        "source_port",
        "target_port",
    }


def test_serialization_preserves_message_and_parameter_defaults() -> None:
    model = replace(
        make_model(),
        messages=(
            MessageSpec(
                "payload",
                fields=(
                    FieldSpec("count", ValueType.INTEGER, default=3),
                    FieldSpec("label", ValueType.STRING, default="x"),
                    FieldSpec("flag", ValueType.BOOLEAN, default=False),
                    FieldSpec("required_value", ValueType.REAL),
                ),
            ),
        ),
        parameters=(
            ParameterSpec("rate", ValueType.REAL, default=0),
            ParameterSpec("required_parameter", ValueType.STRING),
        ),
        nodes=(NodeSpec("source", NodeKind.INPUT),),
        connections=(),
    )
    decoded = from_dict(roundtrip_json(to_dict(model)))

    assert decoded == model


def _model_with_curve(curve: CurveSpec) -> ModelSpec:
    return replace(make_model(), curves=(curve,))


def test_curves_roundtrip_through_json() -> None:
    curves = (
        CurveSpec(
            "arrival_rate",
            CurveMode.POLYG,
            ((0, 1), (1.5, 2.5), (3, 2)),
            description="Piecewise-linear arrival rate.",
        ),
        CurveSpec("ship_kind", CurveMode.FREQ, (("freighter", 611), ("tanker", 423))),
        CurveSpec("exit_class", CurveMode.DISC, ((1, "a"), (2, "b"))),
        CurveSpec("threshold", CurveMode.STAIR, ((0, 0.0), (10, 1.0))),
        CurveSpec("repair", CurveMode.SPLINE, ((0, 55.0), (80, 88.0), (90, 90.0))),
    )
    model = replace(make_model(), curves=curves)
    document = to_dict(model)

    curves_document = cast("list[dict[str, object]]", document["curves"])
    assert set(curves_document[0]) == {"name", "mode", "description", "points"}
    assert curves_document[0] == {
        "name": "arrival_rate",
        "mode": "polyg",
        "description": "Piecewise-linear arrival rate.",
        "points": [[0, 1], [1.5, 2.5], [3, 2]],
    }
    validate_serialized_types(document)

    decoded = from_dict(roundtrip_json(document))
    assert isinstance(decoded, ModelSpec)
    assert decoded == model
    assert to_dict(decoded) == document


def test_from_dict_rejects_malformed_curves() -> None:
    document = to_dict(make_model())
    del document["curves"]
    with pytest.raises(SerializationError, match="missing key"):
        from_dict(document)

    document = to_dict(_model_with_curve(CurveSpec("rate", CurveMode.POLYG, ((0, 0), (1, 1)))))
    curves = cast("list[dict[str, object]]", document["curves"])
    curves[0]["mode"] = "smooth"
    with pytest.raises(SerializationError, match=r"model\.curves\[0\]\.mode"):
        from_dict(document)

    document = to_dict(_model_with_curve(CurveSpec("rate", CurveMode.POLYG, ((0, 0), (1, 1)))))
    curves = cast("list[dict[str, object]]", document["curves"])
    curves[0]["points"] = [[0, 0, 1]]
    with pytest.raises(SerializationError, match=r"model\.curves\[0\]\.points\[0\]"):
        from_dict(document)

    document = to_dict(_model_with_curve(CurveSpec("rate", CurveMode.POLYG, ((0, 0), (1, 1)))))
    curves = cast("list[dict[str, object]]", document["curves"])
    curves[0]["points"] = [[True, 1]]
    with pytest.raises(SerializationError, match="expected a finite real number or string"):
        from_dict(document)

    document = to_dict(_model_with_curve(CurveSpec("rate", CurveMode.POLYG, ((0, 0), (1, 1)))))
    curves = cast("list[dict[str, object]]", document["curves"])
    curves[0]["unexpected"] = True
    with pytest.raises(SerializationError, match=r"model\.curves\[0\]"):
        from_dict(document)

    document = to_dict(_model_with_curve(CurveSpec("rate", CurveMode.POLYG, ((0, 0), (1, 1)))))
    curves = cast("list[dict[str, object]]", document["curves"])
    curves[0]["points"] = [[0, float("nan")]]
    with pytest.raises(SerializationError, match="non-finite"):
        from_dict(document)

    document = to_dict(_model_with_curve(CurveSpec("rate", CurveMode.POLYG, ((0, 0), (1, 1)))))
    curves = cast("list[dict[str, object]]", document["curves"])
    curves[0]["points"] = "not a list"
    with pytest.raises(SerializationError, match="expected a JSON array"):
        from_dict(document)


def test_from_dict_runs_curve_semantic_validation() -> None:
    document = to_dict(make_model())
    curves = cast("list[dict[str, object]]", document["curves"])
    curves.append({"name": "kind", "mode": "freq", "description": "", "points": [["a", -1]]})
    with pytest.raises(SpecValidationError) as excinfo:
        from_dict(document)
    assert any("invalid_curve_points" in str(item) for item in excinfo.value.diagnostics)
