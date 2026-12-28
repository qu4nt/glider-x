"""Validation diagnostics and errors for model specifications."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class Severity(StrEnum):
    """Severity of a validation diagnostic."""

    ERROR = "error"
    WARNING = "warning"


class DiagnosticCode(StrEnum):
    """Machine-readable categories for specification diagnostics."""

    INVALID_IDENTIFIER = "invalid_identifier"
    INVALID_NAME = "invalid_name"
    INVALID_DESCRIPTION = "invalid_description"
    INVALID_NODE_KIND = "invalid_node_kind"
    INVALID_PORT_DIRECTION = "invalid_port_direction"
    DUPLICATE_NODE = "duplicate_node"
    DUPLICATE_MESSAGE = "duplicate_message"
    DUPLICATE_PARAMETER = "duplicate_parameter"
    DUPLICATE_CURVE = "duplicate_curve"
    DUPLICATE_PORT = "duplicate_port"
    DUPLICATE_FIELD = "duplicate_field"
    DUPLICATE_CONFIG_KEY = "duplicate_config_key"
    EMPTY_MODEL = "empty_model"
    UNKNOWN_NODE = "unknown_node"
    UNKNOWN_PORT = "unknown_port"
    WRONG_PORT_DIRECTION = "wrong_port_direction"
    UNKNOWN_MESSAGE = "unknown_message"
    INCOMPATIBLE_MESSAGE_TYPE = "incompatible_message_type"
    INVALID_CONFIG_KEY = "invalid_config_key"
    INVALID_CONFIG_VALUE = "invalid_config_value"
    INVALID_DEFAULT = "invalid_default"
    INVALID_CURVE_MODE = "invalid_curve_mode"
    INVALID_CURVE_POINTS = "invalid_curve_points"
    INVALID_NATIVE_COMPONENT = "invalid_native_component"
    UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
    INVALID_HORIZON = "invalid_horizon"
    INVALID_REPLICATIONS = "invalid_replications"
    INVALID_SEED = "invalid_seed"
    EMPTY_PROJECT = "empty_project"
    DUPLICATE_MODEL = "duplicate_model"
    DUPLICATE_SCENARIO = "duplicate_scenario"
    DUPLICATE_EXPERIMENT = "duplicate_experiment"
    DUPLICATE_RESULT_REFERENCE = "duplicate_result_reference"
    UNKNOWN_MODEL = "unknown_model"
    UNKNOWN_PARAMETER = "unknown_parameter"
    DUPLICATE_INPUT = "duplicate_input"
    INVALID_PARAMETER_VALUE = "invalid_parameter_value"
    INVALID_LABEL = "invalid_label"
    INVALID_SEED_POLICY = "invalid_seed_policy"
    INVALID_HASH = "invalid_hash"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A single validation finding with a machine code and location path.

    Paths use dotted notation for named members and bracketed indexes for
    repeated members, for example ``nodes.teller.ports.in`` or
    ``connections[0].target``.
    """

    code: DiagnosticCode
    message: str
    path: str = ""
    severity: Severity = Severity.ERROR
    hint: str | None = None

    def __str__(self) -> str:
        location = f" at {self.path}" if self.path else ""
        hint = f" Hint: {self.hint}" if self.hint else ""
        return f"{self.severity.value.upper()} [{self.code.value}]{location}: {self.message}{hint}"


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Immutable collection of diagnostics returned by validation."""

    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def is_valid(self) -> bool:
        """Return whether no error-level diagnostics were found."""
        return not any(diagnostic.severity is Severity.ERROR for diagnostic in self.diagnostics)

    @property
    def errors(self) -> tuple[Diagnostic, ...]:
        """Return error-level diagnostics in reporting order."""
        return tuple(
            diagnostic for diagnostic in self.diagnostics if diagnostic.severity is Severity.ERROR
        )

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        """Return warning-level diagnostics in reporting order."""
        return tuple(
            diagnostic for diagnostic in self.diagnostics if diagnostic.severity is Severity.WARNING
        )

    def raise_for_errors(self, *, context: str = "specification") -> None:
        """Raise :class:`SpecValidationError` if any error was recorded."""
        if self.is_valid:
            return
        raise SpecValidationError(self.errors, context=context)


class SpecValidationError(ValueError):
    """Raised when a specification contains one or more validation errors."""

    def __init__(
        self, diagnostics: Iterable[Diagnostic], *, context: str = "specification"
    ) -> None:
        self.diagnostics = tuple(
            diagnostic for diagnostic in diagnostics if diagnostic.severity is Severity.ERROR
        )
        self.context = context
        count = len(self.diagnostics)
        lines = [f"{context} is invalid ({count} error{'s' if count != 1 else ''}):"]
        lines.extend(f"- {diagnostic}" for diagnostic in self.diagnostics)
        super().__init__("\n".join(lines))
