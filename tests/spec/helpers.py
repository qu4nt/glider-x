"""Shared model builders for specification tests."""

from __future__ import annotations

from gliderx.spec import (
    ConnectionSpec,
    FieldSpec,
    MessageSpec,
    ModelSpec,
    NodeKind,
    NodeSpec,
    ParameterSpec,
    PortDirection,
    PortSpec,
    ValueType,
)


def make_model() -> ModelSpec:
    """Return a small valid model used by several tests."""
    passenger = MessageSpec(
        name="passenger",
        fields=(
            FieldSpec("priority", ValueType.INTEGER, default=1),
            FieldSpec("arrival_time", ValueType.REAL),
            FieldSpec("insured", ValueType.BOOLEAN, default=False),
        ),
        description="A person moving through the clinic.",
    )
    return ModelSpec(
        id="clinic",
        name="Clinic",
        description="A minimal queueing model.",
        messages=(passenger,),
        parameters=(ParameterSpec("capacity", ValueType.INTEGER, default=1),),
        nodes=(
            NodeSpec(
                id="arrivals",
                kind=NodeKind.INPUT,
                ports=(PortSpec("out", PortDirection.OUTPUT, "passenger"),),
                config=(("interarrival", 8.0),),
                description="Generate patients.",
            ),
            NodeSpec(
                id="consultation",
                kind=NodeKind.RESOURCE,
                ports=(
                    PortSpec("in", PortDirection.INPUT, "passenger"),
                    PortSpec("out", PortDirection.OUTPUT, "passenger"),
                ),
                config=(("capacity", 1),),
            ),
            NodeSpec(
                id="discharge",
                kind=NodeKind.EXIT,
                ports=(PortSpec("in", PortDirection.INPUT, "passenger"),),
            ),
        ),
        connections=(
            ConnectionSpec("arrivals", "consultation", "out", "in"),
            ConnectionSpec("consultation", "discharge", "out", "in"),
        ),
    )
