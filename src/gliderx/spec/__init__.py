"""Immutable model and experiment specifications and their validation."""

from gliderx.spec.diagnostics import (
    Diagnostic,
    DiagnosticCode,
    Severity,
    SpecValidationError,
    ValidationResult,
)
from gliderx.spec.model import (
    MAX_SEED,
    SPEC_VERSION,
    ConnectionSpec,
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
    ValueType,
)
from gliderx.spec.serialization import (
    PortableSerializationError,
    SerializationError,
    UnsupportedSchemaVersionError,
    from_dict,
    to_dict,
)
from gliderx.spec.validation import validate_experiment, validate_model, validate_spec

__all__ = [
    "MAX_SEED",
    "SPEC_VERSION",
    "ConnectionSpec",
    "Diagnostic",
    "DiagnosticCode",
    "ExperimentSpec",
    "FieldSpec",
    "MessageSpec",
    "ModelSpec",
    "NativeComponent",
    "NodeKind",
    "NodeSpec",
    "ParameterSpec",
    "PortDirection",
    "PortSpec",
    "PortableSerializationError",
    "SerializationError",
    "Severity",
    "SpecValidationError",
    "UnsupportedSchemaVersionError",
    "ValidationResult",
    "ValueType",
    "from_dict",
    "to_dict",
    "validate_experiment",
    "validate_model",
    "validate_spec",
]
