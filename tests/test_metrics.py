"""Tests for the metric catalogue, standard metrics, and model declarations."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import (
    STANDARD_METRICS,
    AuthoringError,
    MetricAggregation,
    MetricCatalogue,
    MetricCatalogueError,
    MetricDefinition,
    MetricOrigin,
    SimulationResult,
    standard_metric_definition,
)
from gliderx.experiments import model_fingerprint
from gliderx.kernel import Metric


def test_every_standard_metric_has_documented_metadata() -> None:
    assert len(STANDARD_METRICS) >= 40
    seen_templates: set[str] = set()
    for family in STANDARD_METRICS:
        assert family.name_template not in seen_templates
        seen_templates.add(family.name_template)
        assert family.description_template.strip()
        assert family.unit is not None
        assert family.unit.strip()
        assert isinstance(family.aggregation_level, MetricAggregation)

    examples = {
        "simulation.end_time": ("time", MetricAggregation.REPLICATION, "Simulation time"),
        "queue.EL_clerk.length.mean": (
            "messages",
            MetricAggregation.REPLICATION,
            "Time-weighted mean",
        ),
        "queue.qg.length.std_dev": (
            "messages",
            MetricAggregation.REPLICATION,
            "standard deviation",
        ),
        "resource.clerk.utilisation.max": (
            "ratio",
            MetricAggregation.REPLICATION,
            "Maximum utilisation",
        ),
        "exit.sink.sojourn.mean": ("time", MetricAggregation.REPLICATION, "Mean sojourn"),
        "table.hist.interval_2.count": (
            "observations",
            MetricAggregation.REPLICATION,
            "interval 2",
        ),
        "table.hist.interval_2.relative_frequency": (
            "ratio",
            MetricAggregation.REPLICATION,
            "Relative frequency",
        ),
        "source.generated": ("messages", MetricAggregation.REPLICATION, "Input node 'source'"),
        "result.reported_at": ("time", MetricAggregation.REPLICATION, "Autonomous node 'result'"),
    }
    for name, (unit, aggregation, description_part) in examples.items():
        definition = standard_metric_definition(name)
        assert definition is not None
        assert definition.name == name
        assert definition.unit == unit
        assert definition.aggregation_level is aggregation
        assert definition.origin is MetricOrigin.STANDARD
        assert description_part in definition.description

    assert standard_metric_definition("not a metric") is None
    assert standard_metric_definition("custom.counter") is None


def test_metric_definition_and_catalogue_serialization_and_duplicate_detection() -> None:
    definition = MetricDefinition(
        name="balance",
        description="Account balance.",
        unit="currency",
        aggregation_level=MetricAggregation.REPLICATION,
    )
    assert definition.origin is MetricOrigin.MODEL
    assert MetricDefinition.from_dict(definition.to_dict()) == definition

    with pytest.raises(MetricCatalogueError, match="dotted identifier"):
        MetricDefinition(name="bad name", description="Invalid")
    with pytest.raises(MetricCatalogueError, match="aggregation_level"):
        MetricDefinition(name="valid", description="", aggregation_level=cast("Any", "median"))

    catalogue = MetricCatalogue(
        definitions=(
            MetricDefinition("zeta", "Last alphabetically.", unit="items"),
            definition,
        ),
    )
    assert [item.name for item in catalogue.definitions] == ["balance", "zeta"]
    assert catalogue.resolve("balance") == definition
    assert catalogue.resolve("simulation.end_time") is not None
    assert catalogue.resolve("missing") is None
    assert catalogue.definition("balance") == definition
    with pytest.raises(MetricCatalogueError, match="not defined"):
        catalogue.definition("missing")

    document = catalogue.to_dict()
    assert document["schema_version"] == "0.1"
    assert document["kind"] == "metric_catalogue"
    assert MetricCatalogue.from_dict(document) == catalogue
    assert (
        MetricCatalogue.from_dict({**document, "include_standard": False}).resolve(
            "simulation.end_time"
        )
        is None
    )

    with pytest.raises(MetricCatalogueError, match="Duplicate metric definition"):
        MetricCatalogue(definitions=(definition, definition))
    with pytest.raises(MetricCatalogueError, match="conflicts with a standard"):
        MetricCatalogue(definitions=(MetricDefinition("exit.sink.count", "Override"),))
    with pytest.raises(MetricCatalogueError, match="Unsupported metric catalogue"):
        MetricCatalogue.from_dict({**document, "schema_version": "9.9"})
    with pytest.raises(MetricCatalogueError, match="unknown key"):
        MetricCatalogue.from_dict({**document, "extra": True})


def test_metric_catalogue_detects_duplicate_missing_and_undeclared_metrics() -> None:
    definition = MetricDefinition("custom", "Custom value.", unit="items")
    catalogue = MetricCatalogue(definitions=(definition,))
    complete = SimulationResult(
        metrics=(
            Metric("custom", 1, unit="items", description="Custom value."),
            Metric("simulation.end_time", 10.0, unit="time"),
        )
    )
    assert catalogue.verify_result(complete).is_valid
    with pytest.raises(MetricCatalogueError, match="undeclared_metric") as excinfo:
        MetricCatalogue().verify_result(
            SimulationResult(metrics=(Metric("mystery", 1),)),
            require_declared=True,
        ).raise_for_errors()
    assert "mystery" in str(excinfo.value)

    missing = SimulationResult(metrics=(Metric("simulation.end_time", 10.0),))
    report = catalogue.verify_result(missing)
    assert not report.is_valid
    assert report.missing_metrics == ("custom",)
    assert not report.duplicate_metrics
    with pytest.raises(MetricCatalogueError, match="missing_metric") as missing_exc:
        report.raise_for_errors(context="test result")
    assert "custom" in str(missing_exc.value)

    duplicate = SimulationResult(
        metrics=(
            Metric("custom", 1),
            Metric("custom", 2),
            Metric("simulation.end_time", 10.0),
        )
    )
    duplicate_report = catalogue.verify_result(duplicate)
    assert duplicate_report.duplicate_metrics == ("custom",)
    assert not duplicate_report.missing_metrics
    assert not duplicate_report.is_valid

    undeclared = catalogue.verify_result(
        SimulationResult(
            metrics=(Metric("custom", 1), Metric("mystery", 2)),
        ),
        require_declared=True,
    )
    assert undeclared.undeclared_metrics == ("mystery",)
    assert catalogue.verify_result(
        SimulationResult(metrics=(Metric("custom", 1), Metric("mystery", 2))),
        require_declared=False,
    ).is_valid

    expected = catalogue.verify_result(
        complete,
        expected_metrics=("also_required",),
    )
    assert expected.missing_metrics == ("also_required",)


def test_model_declared_metrics_validation_and_fingerprint() -> None:
    model = gx.Model("metric_declarations")
    definition = model.add_metric(
        "balance",
        description="Account balance.",
        unit="currency",
    )
    over_time = model.add_metric(
        "queued_estimate",
        description="Estimate sampled over time.",
        unit="items",
        aggregation_level="time_series",
    )
    assert model.metrics == {"balance": definition, "queued_estimate": over_time}
    assert model.get_metric("balance") is definition
    assert model.get_metric("missing") is None
    assert model.metric("balance") is definition
    with pytest.raises(AuthoringError, match="no metric named"):
        model.metric("missing")
    assert over_time.aggregation_level is MetricAggregation.TIME_SERIES

    with pytest.raises(AuthoringError, match="already declared"):
        model.add_metric("balance", description="Duplicate.")
    with pytest.raises(AuthoringError, match="conflicts with a standard"):
        model.add_metric("exit.sink.count", description="Reserved.")
    with pytest.raises(AuthoringError, match="dotted identifier"):
        model.add_metric("bad name", description="Invalid.")
    with pytest.raises(AuthoringError, match="aggregation_level"):
        model.add_metric(
            "bad_aggregation",
            description="Invalid.",
            aggregation_level=cast("Any", "median"),
        )
    with pytest.raises(AuthoringError, match="additional metric options"):
        model.add_metric(definition, unit="other")

    explicit = MetricDefinition("explicit", "Explicit definition.", unit="items")
    model.add_metric(explicit)
    assert model.metric("explicit") is explicit

    catalogue = model.metric_catalogue()
    assert catalogue.definition("balance") == definition
    assert catalogue.definition("simulation.end_time").unit == "time"
    without_standard = model.metric_catalogue(include_standard=False)
    assert without_standard.resolve("simulation.end_time") is None

    first = gx.Model("fingerprint_metrics")
    first.add(gx.Exit("sink"))
    first.add_metric("balance", description="One.", unit="currency")
    second = gx.Model("fingerprint_metrics")
    second.add(gx.Exit("sink"))
    second.add_metric("balance", description="Two.", unit="currency")
    assert model_fingerprint(first) != model_fingerprint(second)


def test_declared_metric_metadata_is_applied_and_conflicts_are_rejected() -> None:
    model = gx.Model("declared_metrics_runtime")
    model.add_metric("balance", description="Account balance.", unit="currency")
    model.add_metric("note", description="A note.", unit=None)
    model.add_metric("sample_metric", description="Sampled.", unit="items")
    model.add_trajectory("series", unit="items", description="Series")
    model.add_table_recorder("rows", ("kind", "value"), description="Rows")

    def finish(ctx: gx.ModelContext) -> None:
        ctx.increment_metric("balance", 3, initial=0)
        ctx.set_metric("note", "ok")
        ctx.set_metric("sample_metric", 2.5)
        ctx.sample("series", 4.0)
        ctx.record_row("rows", {"kind": "done", "value": 2.5})

    node = model.add(gx.Autonomous("finish", on_activate=finish))
    model.activate(node, at=1.0)
    result = model.run(seed=1, until=2.0)

    balance = result.metric("balance")
    assert balance is not None
    assert balance.value == 3
    assert balance.unit == "currency"
    assert balance.description == "Account balance."
    note = result.metric("note")
    assert note is not None
    assert note.value == "ok"
    assert note.description == "A note."
    standard = result.metric("simulation.end_time")
    assert standard is not None
    assert standard.unit == "time"
    assert standard.description == "Simulation time at which the run ended."
    assert model.metric_catalogue().verify_result(result).is_valid

    conflict_model = gx.Model("metric_metadata_conflict")
    conflict_model.add_metric("balance", description="Account balance.", unit="currency")
    conflict_model.add(
        gx.Autonomous(
            "finish",
            on_activate=lambda ctx: ctx.set_metric("balance", 1, unit="wrong unit"),
        )
    )
    conflict_model.activate(conflict_model.nodes[0], at=1.0)
    with pytest.raises(AuthoringError, match="declares unit"):
        conflict_model.run(seed=1, until=2.0)

    description_conflict = gx.Model("metric_description_conflict")
    description_conflict.add_metric("balance", description="Canonical description.")
    description_conflict.add(
        gx.Autonomous(
            "finish",
            on_activate=lambda ctx: ctx.increment_metric(
                "balance", 1, description="Different description."
            ),
        )
    )
    description_conflict.activate(description_conflict.nodes[0], at=1.0)
    with pytest.raises(AuthoringError, match="declares description"):
        description_conflict.run(seed=1, until=2.0)


def test_automatic_standard_metrics_record_catalogue_metadata() -> None:
    class Patient(gx.Message):
        pass

    model = gx.Model("standard_metadata")
    model.add_table(gx.FrequencyTable("hist", start=0.0, width=1.0, intervals=2))
    source = model.add(
        gx.Input(
            "source",
            message=Patient,
            payload=Patient(),
            interarrival=1.0,
        )
    )
    teller = model.add(gx.Resource("teller", capacity=1, service_time=0.5))
    sink = model.add(
        gx.Exit(
            "sink",
            on_receive=lambda ctx, _message: ctx.tabulate(0.5, "hist"),
        )
    )
    model.connect(source, teller).connect(teller, sink).connect(sink)
    model.activate(source, at=0.0)
    result = model.run(seed=1, until=3.0)

    assert result.metric("source.generated") is not None
    assert any(metric.name.startswith("queue.EL_") for metric in result.metrics)
    assert result.metric("resource.teller.utilisation.mean") is not None
    assert result.metric("exit.sink.sojourn.mean") is not None
    assert result.metric("table.hist.interval_0.count") is not None
    for metric in result.metrics:
        definition = standard_metric_definition(metric.name)
        assert definition is not None
        assert metric.unit == definition.unit
        assert metric.description == definition.description
        assert definition.description
        assert definition.unit
    assert MetricCatalogue().verify_result(result, require_declared=True).is_valid


def test_missing_declared_metric_is_reported_by_catalogue() -> None:
    model = gx.Model("missing_declared_metric")
    model.add_metric("required_value", description="Never emitted.", unit="items")
    node = model.add(gx.Autonomous("noop", on_activate=lambda ctx: None))
    model.activate(node, at=1.0)
    result = model.run(seed=0, until=2.0)

    report = model.metric_catalogue().verify_result(result)
    assert report.missing_metrics == ("required_value",)
    with pytest.raises(MetricCatalogueError, match="required_value"):
        report.raise_for_errors()
