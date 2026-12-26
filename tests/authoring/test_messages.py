"""Tests for user-declared typed message classes."""

from __future__ import annotations

from typing import ClassVar

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message
from gliderx.kernel import MessageFactory
from gliderx.messages import is_live_message, live_kernel_message, wrap_kernel_message
from gliderx.spec import ValueType


class Patient(Message):
    service: float
    priority: int = 1
    urgent: bool = False
    label: str = "standard"


class PatientRecord(Message):
    value: float = 0.0


class CustomSignal(Message, name="custom_signal"):
    flag: bool = True


class Empty(Message):
    pass


def test_message_class_derives_schema_and_type_name() -> None:
    schema = Patient.message_schema()
    assert Patient.message_type == "patient"
    assert schema.name == "patient"
    assert [(field.name, field.value_type, field.default) for field in schema.fields] == [
        ("service", ValueType.REAL, None),
        ("priority", ValueType.INTEGER, 1),
        ("urgent", ValueType.BOOLEAN, False),
        ("label", ValueType.STRING, "standard"),
    ]
    assert PatientRecord.message_type == "patient_record"
    assert CustomSignal.message_type == "custom_signal"
    assert Empty.message_type == "empty"
    assert Empty.message_schema().fields == ()
    with pytest.raises(AuthoringError, match="base class"):
        Message.message_schema()


def test_message_template_construction_defaults_access_and_updates() -> None:
    patient = Patient(service=3)
    assert patient.service == 3.0
    assert isinstance(patient.service, float)
    assert patient.priority == 1
    assert patient.urgent is False
    assert patient.label == "standard"
    assert patient.payload == {
        "service": 3.0,
        "priority": 1,
        "urgent": False,
        "label": "standard",
    }
    assert not is_live_message(patient)
    assert repr(patient) == ("Patient(service=3.0, priority=1, urgent=False, label='standard')")

    patient.service = 4
    patient["priority"] = 7
    patient.label = "urgent"
    assert patient.payload["service"] == 4.0
    assert patient.payload["priority"] == 7
    assert patient.payload["label"] == "urgent"

    payload_view = patient.payload
    payload_view["priority"] = 99
    assert patient.priority == 7

    empty = Empty()
    assert empty.payload == {}
    assert repr(empty) == "Empty()"


def test_template_validation_errors_are_clear() -> None:
    with pytest.raises(AuthoringError, match="missing required field 'service'"):
        Patient()
    with pytest.raises(AuthoringError, match="missing required field 'service'"):
        Patient(priority=2)
    with pytest.raises(AuthoringError, match="has no field"):
        Patient(service=1.0, bogus=2)
    with pytest.raises(AuthoringError, match="expects a real number"):
        Patient(service="slow")
    with pytest.raises(AuthoringError, match="expects a real number"):
        Patient(service=True)
    with pytest.raises(AuthoringError, match="finite real"):
        Patient(service=float("nan"))
    with pytest.raises(AuthoringError, match="expects an integer"):
        Patient(service=1.0, priority=1.5)
    with pytest.raises(AuthoringError, match="expects an integer"):
        Patient(service=1.0, priority=True)
    with pytest.raises(AuthoringError, match="expects a boolean"):
        Patient(service=1.0, urgent=1)
    with pytest.raises(AuthoringError, match="expects a string"):
        Patient(service=1.0, label=3)

    patient = Patient(service=1.0)
    with pytest.raises(AuthoringError, match="expects a real number"):
        patient.service = "bad"
    with pytest.raises(AuthoringError, match="expects a boolean"):
        patient.urgent = 1
    with pytest.raises(AttributeError, match="cannot set arbitrary attributes"):
        patient.something_else = 1
    with pytest.raises(AttributeError, match="no attribute"):
        _ = patient.something_else
    with pytest.raises(AuthoringError, match="base class"):
        Message(a=1)


def test_template_metadata_properties_require_a_live_message() -> None:
    patient = Patient(service=1.0)
    for attribute in (
        "id",
        "root_id",
        "parent_id",
        "copy_index",
        "created_at",
        "entered_at",
        "exited_at",
    ):
        with pytest.raises(AuthoringError, match="not attached to a simulation run"):
            getattr(patient, attribute)


def test_message_classvar_annotations_are_not_fields() -> None:
    class WithClassVar(Message):
        category: ClassVar[str] = "general"
        value: int = 1

    assert [field.name for field in WithClassVar.message_schema().fields] == ["value"]
    assert WithClassVar().value == 1


def test_message_declaration_errors() -> None:
    with pytest.raises(AuthoringError, match="lowercase snake_case"):

        class BadField(Message):
            BadFieldName: int = 1

    with pytest.raises(AuthoringError, match="must be annotated"):

        class BadType(Message):
            value: list[int] = []  # noqa: RUF012 - intentionally invalid default

    with pytest.raises(AuthoringError, match="cannot default to None"):

        class NoneDefault(Message):
            value: int = None  # type: ignore[assignment]

    with pytest.raises(AuthoringError, match="expects an integer"):

        class BadDefault(Message):
            value: int = "high"  # type: ignore[assignment]

    with pytest.raises(AuthoringError, match="reserved"):

        class ReservedField(Message):
            id: int = 1

    with pytest.raises(AuthoringError, match="reserved"):

        class ReservedMethod(Message):
            payload: str = "x"

    with pytest.raises(AuthoringError, match="snake_case identifier"):

        class BadName(Message, name="Bad-Name"):
            value: int = 0

    with pytest.raises(AuthoringError, match="only subclass Message directly"):

        class Child(Patient):
            extra: int = 0


def test_live_view_proxies_kernel_payload_and_metadata() -> None:
    factory = MessageFactory([Patient.message_schema()])
    kernel_message = factory.create(
        "patient", {"service": 2.0, "priority": 3, "urgent": True}, created_at=1.5
    )
    view = wrap_kernel_message(Patient, kernel_message, "session-token")

    assert is_live_message(view)
    assert view.id == 1
    assert view.root_id == 1
    assert view.parent_id is None
    assert view.copy_index is None
    assert view.created_at == 1.5
    assert view.entered_at is None
    assert view.exited_at is None
    assert view.service == 2.0
    assert view.priority == 3
    assert view.urgent is True
    assert "id=1" in repr(view)

    view.priority = 8
    view["service"] = 5
    assert kernel_message["priority"] == 8
    assert kernel_message["service"] == 5.0
    with pytest.raises(AuthoringError, match="expects an integer"):
        view.priority = True

    assert live_kernel_message(view, "session-token") is kernel_message
    with pytest.raises(AuthoringError, match="different simulation run"):
        live_kernel_message(view, "other-token")


def test_public_top_level_exports_include_authoring_api() -> None:
    for name in (
        "Model",
        "Input",
        "Resource",
        "Exit",
        "Autonomous",
        "Message",
        "ModelContext",
        "SimulationSession",
        "SimulationResult",
        "AuthoringError",
    ):
        assert hasattr(gx, name)


def test_future_annotations_resolution_in_message_class() -> None:
    class LocalMessage(Message):
        count: int = 2
        ratio: float = 0.5

    message = LocalMessage()
    assert message.count == 2
    assert message.ratio == 0.5
    assert LocalMessage.message_type == "local_message"
    assert LocalMessage.message_schema().fields[0].value_type is ValueType.INTEGER
