"""Tests for model structure, node configuration, and early authoring errors."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message


class Job(Message):
    service: float
    priority: int = 1


class OtherJob(Message, name="job"):
    service: float


def test_model_add_connect_activate_and_validate() -> None:
    model = gx.Model("clinic", description="Test clinic")
    arrivals = gx.Input("arrivals", message=Job, payload={"service": 1.0}, interarrival=2.0)
    teller = gx.Resource("teller", capacity=2, service_time=1.5)
    sink = gx.Exit("sink")
    finish = gx.Autonomous("finish")

    assert model.add(arrivals) is arrivals
    assert model.add(teller) is teller
    assert model.add(sink) is sink
    assert model.add(finish) is finish
    assert model.connect(arrivals, teller) is model
    assert model.connect(teller, sink, finish) is model
    assert model.connect(sink) is model
    assert model.connect(finish) is model
    assert model.activate(arrivals, 0.0) is model
    assert model.activate(finish, 10.0, priority=2, label="finish") is model

    assert model.name == "clinic"
    assert model.description == "Test clinic"
    assert model.nodes == (arrivals, teller, sink, finish)
    assert model.connections == {
        "arrivals": ("teller",),
        "teller": ("sink", "finish"),
        "sink": (),
        "finish": (),
    }
    model.validate()

    connections = model.connections
    connections["arrivals"] = ()
    assert model.connections["arrivals"] == ("teller",)


def test_model_accepts_string_node_references_and_duplicate_activation() -> None:
    model = gx.Model("strings")
    source = model.add(gx.Input("source", message=Job, payload={"service": 1.0}))
    sink = model.add(gx.Exit("sink"))
    model.connect("source", "sink")
    model.activate("source", 0.0)
    model.activate(source, 5.0)
    assert model.connections == {"source": ("sink",)}
    assert model.nodes == (source, sink)


def test_model_add_errors() -> None:
    model = gx.Model("errors")
    node = gx.Exit("exit")
    model.add(node)
    with pytest.raises(AuthoringError, match="already used"):
        model.add(gx.Exit("exit"))
    with pytest.raises(AuthoringError, match="already belongs"):
        gx.Model("other").add(node)
    with pytest.raises(
        AuthoringError,
        match="requires Input, Line, Gate, Decision, Resource, Exit, General, or Autonomous",
    ):
        model.add(cast("Any", gx.Node("abstract")))
    with pytest.raises(AuthoringError, match="snake_case"):
        gx.Model("Bad-Name")
    with pytest.raises(AuthoringError, match="snake_case"):
        gx.Exit("Bad-Name")


def test_model_connect_and_activate_errors() -> None:
    model = gx.Model("errors")
    source = model.add(gx.Input("source", message=Job, payload={"service": 1.0}))
    resource = model.add(gx.Resource("resource"))
    sink = model.add(gx.Exit("sink"))
    outsider = gx.Exit("outsider")

    with pytest.raises(AuthoringError, match="does not belong"):
        model.connect(source, outsider)
    with pytest.raises(AuthoringError, match="has no node named 'ghost'"):
        model.connect("ghost", sink)
    with pytest.raises(AuthoringError, match="more than once"):
        model.connect(source, sink, "sink")
    model.connect(source, sink)
    with pytest.raises(AuthoringError, match="already defined"):
        model.connect(source, resource)
    with pytest.raises(AuthoringError, match="cannot be activated"):
        model.activate(resource, 0.0)
    with pytest.raises(AuthoringError, match="cannot be activated"):
        model.activate(sink, 0.0)
    with pytest.raises(AuthoringError, match="non-negative"):
        model.activate(source, -1.0)
    with pytest.raises(AuthoringError, match="priority"):
        model.activate(source, 0.0, priority=cast("Any", True))
    with pytest.raises(AuthoringError, match="priority"):
        model.activate(source, 0.0, priority=cast("Any", 1.5))


def test_empty_model_and_duplicate_message_type_validation() -> None:
    with pytest.raises(AuthoringError, match="at least one node"):
        gx.Model("empty").validate()

    model = gx.Model("duplicate_messages")
    model.add(gx.Input("first", message=Job, payload={"service": 1.0}))
    model.add(gx.Input("second", message=OtherJob, payload={"service": 2.0}))
    with pytest.raises(AuthoringError, match="used by both Job and OtherJob"):
        model.validate()


def test_input_configuration_errors_are_early() -> None:
    with pytest.raises(AuthoringError, match="requires message"):
        gx.Input("source")
    with pytest.raises(AuthoringError, match="on_activate"):
        gx.Input("source", on_activate=cast("Any", "not callable"))
    with pytest.raises(AuthoringError, match="not both"):
        gx.Input(
            "source",
            message=Job,
            payload={"service": 1.0},
            on_activate=lambda ctx: None,
        )
    with pytest.raises(AuthoringError, match="Message subclass"):
        gx.Input("source", message=cast("Any", object))
    with pytest.raises(AuthoringError, match="Message subclass"):
        gx.Input("source", message=Message)  # type: ignore[arg-type]
    with pytest.raises(AuthoringError, match="payload"):
        gx.Input("source", message=Job)
    with pytest.raises(AuthoringError, match="missing required field"):
        gx.Input("source", message=Job, payload={})
    with pytest.raises(AuthoringError, match="has no field"):
        gx.Input("source", message=Job, payload={"service": 1.0, "extra": 2})
    with pytest.raises(AuthoringError, match="keys must be strings"):
        gx.Input(
            "source",
            message=Job,
            payload=cast("Any", {"service": 1.0, 1: 2}),
        )
    with pytest.raises(AuthoringError, match="must be an instance of Job"):
        gx.Input("source", message=Job, payload=OtherJob(service=1.0))
    with pytest.raises(AuthoringError, match="payload must be"):
        gx.Input("source", message=Job, payload=cast("Any", 42))
    with pytest.raises(AuthoringError, match="interarrival"):
        gx.Input("source", message=Job, payload={"service": 1.0}, interarrival=-1.0)
    with pytest.raises(AuthoringError, match="interarrival"):
        gx.Input(
            "source",
            message=Job,
            payload={"service": 1.0},
            interarrival=cast("Any", float("nan")),
        )
    with pytest.raises(AuthoringError, match="interarrival"):
        gx.Input(
            "source",
            message=Job,
            payload={"service": 1.0},
            interarrival=cast("Any", True),
        )
    with pytest.raises(AuthoringError, match="interarrival"):
        gx.Input(
            "source",
            message=Job,
            payload={"service": 1.0},
            interarrival=cast("Any", "soon"),
        )
    with pytest.raises(AuthoringError, match="callable"):
        gx.Input("source", on_activate=cast("Any", 42))


def test_resource_exit_and_autonomous_configuration_errors() -> None:
    for capacity in (0, -1, float("nan"), float("inf"), True, "1"):
        with pytest.raises(AuthoringError, match="capacity"):
            gx.Resource("clerk", capacity=cast("Any", capacity))
    for service in (-0.1, float("nan"), float("inf"), True, "soon"):
        with pytest.raises(AuthoringError, match="service_time"):
            gx.Resource("clerk", service_time=cast("Any", service))
    with pytest.raises(AuthoringError, match="service_time"):
        gx.Resource("clerk", service_time=cast("Any", "not callable"))
    with pytest.raises(AuthoringError, match="callable"):
        gx.Exit("sink", on_receive=cast("Any", 123))
    with pytest.raises(AuthoringError, match="callable"):
        gx.Autonomous("observer", on_activate=cast("Any", 123))


def test_model_context_and_live_messages_are_not_created_outside_runs() -> None:
    # Template payload objects cannot be routed or inspected as live messages.
    template = Job(service=1.0)
    with pytest.raises(AuthoringError, match="not attached"):
        _ = template.id
    assert hasattr(gx, "ModelContext")
    assert hasattr(gx, "SimulationSession")
    assert cast("Any", gx.Node) is not None
