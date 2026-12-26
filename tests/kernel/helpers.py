"""Shared schema builders for message and list tests."""

from __future__ import annotations

from gliderx.kernel import MessageFactory
from gliderx.spec import FieldSpec, MessageSpec, ValueType


def job_schema() -> MessageSpec:
    return MessageSpec(
        "job",
        fields=(
            FieldSpec("priority", ValueType.INTEGER, default=1),
            FieldSpec("service", ValueType.REAL),
            FieldSpec("urgent", ValueType.BOOLEAN, default=False),
            FieldSpec("label", ValueType.STRING, default="standard"),
        ),
    )


def empty_schema() -> MessageSpec:
    return MessageSpec("signal")


def make_factory() -> MessageFactory:
    return MessageFactory((job_schema(), empty_schema()))
