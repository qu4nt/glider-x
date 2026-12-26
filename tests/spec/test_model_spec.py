"""Tests for immutable specification objects and validation."""

from __future__ import annotations

import math
from dataclasses import FrozenInstanceError, replace
from typing import Any, cast

import pytest

from gliderx.spec import (
    MAX_SEED,
    SPEC_VERSION,
    ConnectionSpec,
    CurveMode,
    CurveSpec,
    DiagnosticCode,
    ExperimentSpec,
    FieldSpec,
    MessageSpec,
    ModelSpec,
    NativeComponent,
    NodeKind,
    NodeSpec,
    ParameterSpec,
    PortDirection,
    PortSpec,
    Severity,
    SpecValidationError,
    ValueType,
    validate_experiment,
    validate_model,
    validate_spec,
)
from tests.spec.helpers import make_model


def codes(model: ModelSpec) -> list[DiagnosticCode]:
    return [diagnostic.code for diagnostic in validate_model(model).diagnostics]


def test_valid_model_can_be_built_inspected_and_validated() -> None:
    model = make_model()
    result = validate_model(model)

    assert result.is_valid
    assert result.diagnostics == ()
    assert result.errors == ()
    assert result.warnings == ()
    result.raise_for_errors()

    assert model.get_node("arrivals") is not None
    assert model.get_node("missing") is None
    assert model.get_message("passenger") is not None
    assert model.get_message("missing") is None
    assert model.get_parameter("capacity") is not None
    assert model.get_parameter("missing") is None
    assert model.get_node("consultation") is not None
    node = model.get_node("consultation")
    assert node is not None
    assert node.get_port("in") == PortSpec("in", PortDirection.INPUT, "passenger")
    assert node.get_port("missing") is None
    assert node.config_dict() == {"capacity": 1}
    message = model.get_message("passenger")
    assert message is not None
    assert message.get_field("priority") == FieldSpec("priority", ValueType.INTEGER, 1)
    assert message.get_field("missing") is None
    assert not model.has_native_components()
    assert model.schema_version == SPEC_VERSION


def test_spec_objects_are_immutable_and_safe_to_reuse() -> None:
    model = make_model()
    first_run = validate_model(model)
    second_run = validate_model(model)

    with pytest.raises(FrozenInstanceError):
        model.name = "Changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        model.nodes[0].description = "Changed"  # type: ignore[misc]

    config_copy = model.nodes[0].config_dict()
    config_copy["interarrival"] = 1.0
    assert model.nodes[0].config_dict() == {"interarrival": 8.0}
    assert first_run == second_run


def test_invalid_identifiers_report_locations() -> None:
    bad = ModelSpec(
        id="Bad-Model",
        name="Bad",
        messages=(
            MessageSpec(
                "Passenger",
                fields=(FieldSpec("Arrival Time", ValueType.REAL),),
            ),
        ),
        parameters=(ParameterSpec("Bad Parameter", ValueType.REAL),),
        nodes=(
            NodeSpec(
                "Arrivals",
                NodeKind.INPUT,
                ports=(PortSpec("Out", PortDirection.OUTPUT, "Passenger"),),
            ),
        ),
        connections=(ConnectionSpec("Arrivals", "ghost"),),
    )
    result = validate_model(bad)
    invalid = [
        diagnostic
        for diagnostic in result.errors
        if diagnostic.code is DiagnosticCode.INVALID_IDENTIFIER
    ]

    assert not result.is_valid
    assert {diagnostic.path for diagnostic in invalid} == {
        "id",
        "messages[0].name",
        "messages.Passenger.fields.Arrival Time",
        "parameters[0].name",
        "nodes[0].id",
        "nodes.Arrivals.ports[0].name",
    }
    assert all(diagnostic.severity is Severity.ERROR for diagnostic in result.errors)


def test_duplicate_names_and_keys_are_reported() -> None:
    model = replace(
        make_model(),
        messages=(
            MessageSpec("passenger"),
            MessageSpec(
                "passenger",
                fields=(
                    FieldSpec("priority", ValueType.INTEGER),
                    FieldSpec("priority", ValueType.INTEGER, default=2),
                ),
            ),
        ),
        parameters=(
            ParameterSpec("capacity", ValueType.INTEGER),
            ParameterSpec("capacity", ValueType.INTEGER),
        ),
        nodes=(
            NodeSpec(
                "teller",
                NodeKind.RESOURCE,
                ports=(
                    PortSpec("in", PortDirection.INPUT),
                    PortSpec("in", PortDirection.OUTPUT),
                ),
                config=(("capacity", 1), ("capacity", 2)),
            ),
            NodeSpec("teller", NodeKind.EXIT),
        ),
        connections=(),
    )
    found = codes(model)

    assert DiagnosticCode.DUPLICATE_MESSAGE in found
    assert DiagnosticCode.DUPLICATE_FIELD in found
    assert DiagnosticCode.DUPLICATE_PARAMETER in found
    assert DiagnosticCode.DUPLICATE_PORT in found
    assert DiagnosticCode.DUPLICATE_CONFIG_KEY in found
    assert DiagnosticCode.DUPLICATE_NODE in found


def test_empty_model_is_invalid() -> None:
    result = validate_model(ModelSpec(id="empty", name="Empty"))
    assert [diagnostic.code for diagnostic in result.errors] == [DiagnosticCode.EMPTY_MODEL]
    assert result.errors[0].path == "nodes"


@pytest.mark.parametrize(
    ("value_type", "default"),
    [
        (ValueType.REAL, "not a number"),
        (ValueType.REAL, float("inf")),
        (ValueType.INTEGER, 1.5),
        (ValueType.INTEGER, True),
        (ValueType.BOOLEAN, 1),
        (ValueType.STRING, 5),
    ],
)
def test_parameter_and_field_defaults_are_type_checked(value_type: ValueType, default: Any) -> None:
    parameter_model = replace(
        make_model(),
        parameters=(ParameterSpec("bad_parameter", value_type, default=default),),
    )
    parameter_errors = [
        diagnostic
        for diagnostic in validate_model(parameter_model).errors
        if diagnostic.code is DiagnosticCode.INVALID_DEFAULT
    ]
    assert [diagnostic.path for diagnostic in parameter_errors] == [
        "parameters.bad_parameter.default"
    ]

    field_model = replace(
        make_model(),
        messages=(
            MessageSpec(
                "passenger",
                fields=(FieldSpec("bad_field", value_type, default=default),),
            ),
        ),
    )
    field_errors = [
        diagnostic
        for diagnostic in validate_model(field_model).errors
        if diagnostic.code is DiagnosticCode.INVALID_DEFAULT
    ]
    assert [diagnostic.path for diagnostic in field_errors] == [
        "messages.passenger.fields.bad_field.default"
    ]


def test_connection_errors_identify_nodes_and_ports() -> None:
    missing_target = replace(
        make_model(),
        connections=(ConnectionSpec("arrivals", "ghost", "out", "in"),),
    )
    result = validate_model(missing_target)
    assert [(d.code, d.path) for d in result.errors] == [
        (DiagnosticCode.UNKNOWN_NODE, "connections[0].target")
    ]

    missing_port = replace(
        make_model(),
        connections=(ConnectionSpec("arrivals", "consultation", "missing", "in"),),
    )
    result = validate_model(missing_port)
    assert [(d.code, d.path) for d in result.errors] == [
        (DiagnosticCode.UNKNOWN_PORT, "connections[0].source_port")
    ]

    wrong_direction = replace(
        make_model(),
        connections=(ConnectionSpec("consultation", "discharge", "in", "in"),),
    )
    result = validate_model(wrong_direction)
    assert [(d.code, d.path) for d in result.errors] == [
        (DiagnosticCode.WRONG_PORT_DIRECTION, "connections[0].source_port")
    ]


def test_incompatible_and_unknown_message_types_are_reported() -> None:
    shipment = MessageSpec("shipment")
    model = replace(
        make_model(),
        messages=(*make_model().messages, shipment),
        nodes=(
            *make_model().nodes[:2],
            NodeSpec(
                "discharge",
                NodeKind.EXIT,
                ports=(PortSpec("in", PortDirection.INPUT, "shipment"),),
            ),
        ),
    )
    result = validate_model(model)
    assert [(d.code, d.path) for d in result.errors] == [
        (DiagnosticCode.INCOMPATIBLE_MESSAGE_TYPE, "connections[1]")
    ]

    unknown = replace(
        make_model(),
        nodes=(
            *make_model().nodes[:2],
            NodeSpec(
                "discharge",
                NodeKind.EXIT,
                ports=(
                    PortSpec("in", PortDirection.INPUT, "ghost"),
                    PortSpec("out", PortDirection.OUTPUT, "ghost"),
                ),
            ),
        ),
    )
    unknown_errors = [
        diagnostic
        for diagnostic in validate_model(unknown).errors
        if diagnostic.code is DiagnosticCode.UNKNOWN_MESSAGE
    ]
    assert [diagnostic.path for diagnostic in unknown_errors] == [
        "nodes.discharge.ports.in.message_type",
        "nodes.discharge.ports.out.message_type",
    ]


def test_config_values_and_native_components_are_validated() -> None:
    def handler() -> None:
        return None

    node = NodeSpec(
        "custom",
        NodeKind.GENERAL,
        config=(
            ("Bad-Key", 1),
            ("duplicate", 1),
            ("duplicate", 2),
            ("infinite", float("inf")),
            ("mutable", [1, 2]),  # type: ignore[arg-type]
        ),
        native=NativeComponent("Bad Name", handler, version=" "),
    )
    model = replace(make_model(), nodes=(node,), connections=())
    result = validate_model(model)
    found = [(diagnostic.code, diagnostic.path) for diagnostic in result.errors]

    assert (DiagnosticCode.INVALID_CONFIG_KEY, "nodes.custom.config[0].key") in found
    assert (DiagnosticCode.DUPLICATE_CONFIG_KEY, "nodes.custom.config.duplicate") in found
    assert (DiagnosticCode.INVALID_CONFIG_VALUE, "nodes.custom.config.infinite") in found
    assert (DiagnosticCode.INVALID_CONFIG_VALUE, "nodes.custom.config.mutable") in found
    assert (DiagnosticCode.INVALID_NATIVE_COMPONENT, "nodes.custom.native.name") in found
    assert (DiagnosticCode.INVALID_NATIVE_COMPONENT, "nodes.custom.native.version") in found

    uncallable = replace(
        make_model(),
        nodes=(
            NodeSpec(
                "custom",
                NodeKind.GENERAL,
                native=NativeComponent("native.handler", cast("Any", "not callable")),
            ),
        ),
        connections=(),
    )
    errors = validate_model(uncallable).errors
    assert [(d.code, d.path) for d in errors] == [
        (DiagnosticCode.INVALID_NATIVE_COMPONENT, "nodes.custom.native.handler")
    ]

    native_model = replace(
        make_model(),
        nodes=(
            *make_model().nodes,
            NodeSpec(
                "custom",
                NodeKind.GENERAL,
                native=NativeComponent("acme.behaviour", handler, version="1.0"),
            ),
        ),
    )
    assert validate_model(native_model).is_valid
    assert native_model.has_native_components()


def test_unknown_node_kind_is_reported() -> None:
    bad_kind = replace(make_model(), nodes=(NodeSpec("odd", cast("Any", "robot")),), connections=())
    result = validate_model(bad_kind)
    assert [(d.code, d.path) for d in result.errors] == [
        (DiagnosticCode.INVALID_NODE_KIND, "nodes.odd.kind")
    ]


def test_validation_error_contains_diagnostics() -> None:
    result = validate_model(ModelSpec(id="Bad", name=""))
    with pytest.raises(SpecValidationError) as excinfo:
        result.raise_for_errors(context="clinic model")

    error = excinfo.value
    assert error.context == "clinic model"
    assert {diagnostic.code for diagnostic in error.diagnostics} == {
        DiagnosticCode.INVALID_IDENTIFIER,
        DiagnosticCode.INVALID_NAME,
        DiagnosticCode.EMPTY_MODEL,
    }
    text = str(error)
    assert "clinic model is invalid (3 errors)" in text
    assert "invalid_identifier" in text
    assert "at id" in text


@pytest.mark.parametrize(
    "experiment",
    [
        ExperimentSpec(),
        ExperimentSpec(name="long_run", horizon=0, replications=1, seed=0),
        ExperimentSpec(name="replicated", horizon=100.5, replications=30, seed=MAX_SEED),
    ],
)
def test_valid_experiments(experiment: ExperimentSpec) -> None:
    result = validate_experiment(experiment)
    assert result.is_valid
    assert validate_spec(experiment) == result


@pytest.mark.parametrize(
    ("experiment", "code", "path"),
    [
        (ExperimentSpec(name="Bad Name"), DiagnosticCode.INVALID_IDENTIFIER, "name"),
        (ExperimentSpec(horizon=-1.0), DiagnosticCode.INVALID_HORIZON, "horizon"),
        (ExperimentSpec(horizon=float("inf")), DiagnosticCode.INVALID_HORIZON, "horizon"),
        (ExperimentSpec(horizon=float("nan")), DiagnosticCode.INVALID_HORIZON, "horizon"),
        (
            ExperimentSpec(horizon=True),  # type: ignore[arg-type]
            DiagnosticCode.INVALID_HORIZON,
            "horizon",
        ),
        (ExperimentSpec(replications=0), DiagnosticCode.INVALID_REPLICATIONS, "replications"),
        (ExperimentSpec(replications=-2), DiagnosticCode.INVALID_REPLICATIONS, "replications"),
        (
            ExperimentSpec(replications=True),  # type: ignore[arg-type]
            DiagnosticCode.INVALID_REPLICATIONS,
            "replications",
        ),
        (ExperimentSpec(seed=-1), DiagnosticCode.INVALID_SEED, "seed"),
        (ExperimentSpec(seed=MAX_SEED + 1), DiagnosticCode.INVALID_SEED, "seed"),
        (
            ExperimentSpec(seed=False),  # type: ignore[arg-type]
            DiagnosticCode.INVALID_SEED,
            "seed",
        ),
    ],
)
def test_invalid_experiments(experiment: ExperimentSpec, code: DiagnosticCode, path: str) -> None:
    result = validate_experiment(experiment)
    assert [(diagnostic.code, diagnostic.path) for diagnostic in result.errors] == [(code, path)]
    assert validate_spec(experiment) == result


def test_schema_version_is_checked() -> None:
    model_result = validate_model(replace(make_model(), schema_version="9.9"))
    assert [(d.code, d.path) for d in model_result.errors] == [
        (DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION, "schema_version")
    ]
    experiment_result = validate_experiment(ExperimentSpec(schema_version="9.9"))
    assert [(d.code, d.path) for d in experiment_result.errors] == [
        (DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION, "schema_version")
    ]


def test_curves_are_inspected_and_validated() -> None:
    rate = CurveSpec(
        "arrival_rate",
        CurveMode.POLYG,
        ((0, 1.0), (1, 2.0)),
        description="Piecewise-linear arrival rate.",
    )
    vessel = CurveSpec("vessel_kind", CurveMode.FREQ, (("car", 3), ("van", 1)))
    model = replace(make_model(), curves=(rate, vessel))
    result = validate_model(model)

    assert result.is_valid
    assert model.get_curve("arrival_rate") is rate
    assert model.get_curve("vessel_kind") is vessel
    assert model.get_curve("missing") is None


@pytest.mark.parametrize(
    ("curve", "path", "code"),
    [
        (
            CurveSpec("Bad-Name", CurveMode.DISC, ((1, 1),)),
            "curves[0].name",
            DiagnosticCode.INVALID_IDENTIFIER,
        ),
        (
            CurveSpec("smooth", cast("Any", "smooth"), ((0, 0), (1, 1))),
            "curves.smooth.mode",
            DiagnosticCode.INVALID_CURVE_MODE,
        ),
        (
            CurveSpec("empty", CurveMode.DISC, ()),
            "curves.empty.points",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("list_points", CurveMode.DISC, cast("Any", [[1, 2]])),
            "curves.list_points.points",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("one_point", CurveMode.POLYG, ((0, 0),)),
            "curves.one_point.points",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bad_point", CurveMode.DISC, cast("Any", ((1, 2), [3, 4]))),
            "curves.bad_point.points[1]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("short_point", CurveMode.DISC, cast("Any", ((1, 2, 3),))),
            "curves.short_point.points[0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("nonfinite", CurveMode.POLYG, cast("Any", ((0, 0), (math.inf, 1)))),
            "curves.nonfinite.points[1][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bad_argument", CurveMode.POLYG, cast("Any", ((0, 0), ("x", 1)))),
            "curves.bad_argument.points[1][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bad_value", CurveMode.SPLINE, cast("Any", ((0, 0), (1, None)))),
            "curves.bad_value.points[1][1]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("unsorted", CurveMode.STAIR, ((0, 0), (2, 2), (2, 3))),
            "curves.unsorted.points[2][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bool_argument", CurveMode.DISC, cast("Any", ((True, 1),))),
            "curves.bool_argument.points[0][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bool_value", CurveMode.DISC, cast("Any", ((1, True),))),
            "curves.bool_value.points[0][1]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("duplicate_argument", CurveMode.DISC, ((1, "a"), (1, "b"))),
            "curves.duplicate_argument.points[1][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("negative_weight", CurveMode.FREQ, (("a", -1), ("b", 2))),
            "curves.negative_weight.points[0][1]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("zero_weight", CurveMode.FREQ, (("a", 0), ("b", 0))),
            "curves.zero_weight.points",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bad_weight", CurveMode.FREQ, cast("Any", (("a", math.inf),))),
            "curves.bad_weight.points[0][1]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("bad_key", CurveMode.FREQ, cast("Any", ((None, 1),))),
            "curves.bad_key.points[0][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
        (
            CurveSpec("float_argument", CurveMode.FREQ, cast("Any", ((math.nan, 1),))),
            "curves.float_argument.points[0][0]",
            DiagnosticCode.INVALID_CURVE_POINTS,
        ),
    ],
)
def test_invalid_curves_report_locations(curve: CurveSpec, path: str, code: DiagnosticCode) -> None:
    model = replace(make_model(), curves=(curve,))
    result = validate_model(model)

    matching = [
        diagnostic
        for diagnostic in result.errors
        if diagnostic.code is code and diagnostic.path == path
    ]
    assert matching, [(d.code, d.path, d.message) for d in result.errors]


def test_duplicate_curve_names_are_reported() -> None:
    model = replace(
        make_model(),
        curves=(
            CurveSpec("rate", CurveMode.DISC, ((1, "a"),)),
            CurveSpec("rate", CurveMode.DISC, ((2, "b"),)),
        ),
    )
    result = validate_model(model)
    duplicates = [
        diagnostic
        for diagnostic in result.errors
        if diagnostic.code is DiagnosticCode.DUPLICATE_CURVE
    ]
    assert [diagnostic.path for diagnostic in duplicates] == ["curves[1].name"]
