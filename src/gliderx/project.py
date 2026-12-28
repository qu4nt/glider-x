"""Versioned project, scenario, experiment, and result-reference documents.

This module defines the v0.1 JSON-compatible document layer for GLIDER-X
projects. It loads and validates JSON and YAML documents into immutable
objects, reuses the portable :class:`~gliderx.spec.ModelSpec` and
:class:`~gliderx.spec.ExperimentSpec` subset, and checks project cross-references.
Full portable model execution is deferred to M6.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

import yaml
from yaml.composer import ComposerError
from yaml.constructor import ConstructorError
from yaml.events import AliasEvent

from gliderx.experiments.errors import ExperimentError
from gliderx.experiments.provenance import (
    RESULT_REFERENCE_KIND,
    RESULT_REFERENCE_SCHEMA_VERSION,
    ResultReference,
)
from gliderx.experiments.scenario import SCENARIO_SCHEMA_VERSION
from gliderx.experiments.seeds import SeedPolicy
from gliderx.spec.diagnostics import (
    Diagnostic,
    DiagnosticCode,
    SpecValidationError,
    ValidationResult,
)
from gliderx.spec.model import (
    SPEC_VERSION,
    ExperimentSpec,
    ModelSpec,
    SpecScalar,
    ValueType,
)
from gliderx.spec.serialization import (
    SerializationError,
    UnsupportedSchemaVersionError,
)
from gliderx.spec.serialization import from_dict as _spec_from_dict
from gliderx.spec.serialization import to_dict as _spec_to_dict
from gliderx.spec.validation import validate_experiment, validate_model

PROJECT_SCHEMA_VERSION = "0.1"
"""Version of the project document schema."""

SCENARIO_DEFINITION_SCHEMA_VERSION = "0.1"
"""Version of the portable project scenario-definition schema."""

PROJECT_KIND = "project"
MODEL_KIND = "model"
SCENARIO_KIND = "scenario"
SCENARIO_DEFINITION_KIND = "scenario_definition"
EXPERIMENT_KIND = "experiment"

SUPPORTED_DOCUMENT_VERSIONS: dict[str, str] = {
    PROJECT_KIND: PROJECT_SCHEMA_VERSION,
    MODEL_KIND: SPEC_VERSION,
    SCENARIO_KIND: SCENARIO_SCHEMA_VERSION,
    SCENARIO_DEFINITION_KIND: SCENARIO_DEFINITION_SCHEMA_VERSION,
    EXPERIMENT_KIND: SPEC_VERSION,
    RESULT_REFERENCE_KIND: RESULT_REFERENCE_SCHEMA_VERSION,
}
"""Target schema version for every supported document kind."""

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_LABEL_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_DOCUMENT_VERSION_PATH = "document.schema_version"
_DOCUMENT_KIND_PATH = "document.kind"

type Document = (
    Project | ScenarioDefinition | ScenarioSnapshot | ExperimentSpec | ModelSpec | ResultReference
)
type Migration = Callable[[Mapping[str, object]], object]
type MigrationTable = Mapping[tuple[str, str], Migration]

MIGRATIONS: dict[tuple[str, str], Migration] = {}
"""Migration hook table keyed by ``(kind, source_schema_version)``.

A registered migration receives the complete source document mapping and must
return a mapping with the same ``kind`` and a newer explicit ``schema_version``.
Loaders repeatedly apply registered migrations until the kind's target version
is reached. No migrations are needed for version ``0.1`` yet; this table is the
extension point for later schema versions.
"""


class DocumentLoadError(SerializationError):
    """Raised for invalid JSON/YAML syntax, unsafe tags, or unreadable input."""


class MigrationError(SerializationError):
    """Raised when a registered migration produces an invalid next document."""


@dataclass(frozen=True, slots=True)
class ScenarioDefinition:
    """Portable scenario definition referencing a project model by identifier."""

    name: str
    model: str
    inputs: tuple[tuple[str, SpecScalar], ...] = ()
    horizon: float | None = None
    replications: int = 1
    seed_policy: SeedPolicy = field(default_factory=SeedPolicy)
    labels: tuple[tuple[str, str], ...] = ()
    schema_version: str = SCENARIO_DEFINITION_SCHEMA_VERSION

    def inputs_dict(self) -> dict[str, SpecScalar]:
        """Return scenario input overrides as a plain mapping copy."""
        return dict(self.inputs)

    def labels_dict(self) -> dict[str, str]:
        """Return labels as a plain mapping copy."""
        return dict(self.labels)

    def to_dict(self) -> dict[str, object]:
        """Return the canonical JSON-compatible scenario-definition document."""
        return scenario_definition_to_dict(self)


@dataclass(frozen=True, slots=True)
class ScenarioSnapshot:
    """Portable decoded form of a canonical resolved scenario document."""

    name: str
    model_name: str
    model_hash: str
    inputs: tuple[tuple[str, SpecScalar], ...] = ()
    horizon: float | None = None
    replications: int = 1
    seed_policy: SeedPolicy = field(default_factory=SeedPolicy)
    labels: tuple[tuple[str, str], ...] = ()
    schema_version: str = SCENARIO_SCHEMA_VERSION

    def inputs_dict(self) -> dict[str, SpecScalar]:
        """Return scenario input values as a plain mapping copy."""
        return dict(self.inputs)

    def labels_dict(self) -> dict[str, str]:
        """Return labels as a plain mapping copy."""
        return dict(self.labels)

    def to_dict(self) -> dict[str, object]:
        """Return the canonical content-addressed scenario document."""
        return scenario_snapshot_to_dict(self)


@dataclass(frozen=True, slots=True)
class Project:
    """Immutable portable project document containing models and experiments."""

    id: str
    name: str
    description: str = ""
    models: tuple[ModelSpec, ...] = ()
    scenarios: tuple[ScenarioDefinition, ...] = ()
    experiments: tuple[ExperimentSpec, ...] = ()
    result_references: tuple[ResultReference, ...] = ()
    schema_version: str = PROJECT_SCHEMA_VERSION

    def get_model(self, model_id: str) -> ModelSpec | None:
        """Return a model by identifier, or ``None`` when absent."""
        for model in self.models:
            if model.id == model_id:
                return model
        return None

    def get_scenario(self, name: str) -> ScenarioDefinition | None:
        """Return a scenario definition by name, or ``None`` when absent."""
        for scenario in self.scenarios:
            if scenario.name == name:
                return scenario
        return None

    def get_experiment(self, name: str) -> ExperimentSpec | None:
        """Return an experiment by name, or ``None`` when absent."""
        for experiment in self.experiments:
            if experiment.name == name:
                return experiment
        return None

    def to_dict(self) -> dict[str, object]:
        """Return the validated, JSON-compatible project document."""
        return project_to_dict(self)


def _is_real(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _is_lower_hex(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and all(character in "0123456789abcdef" for character in value)
    )


def _is_scalar_input(value: object) -> bool:
    if isinstance(value, (bool, str)):
        return True
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _matches_value_type(value: object, value_type: ValueType) -> bool:
    if value_type is ValueType.REAL:
        return _is_real(value)
    if value_type is ValueType.INTEGER:
        return isinstance(value, int) and not isinstance(value, bool)
    if value_type is ValueType.BOOLEAN:
        return isinstance(value, bool)
    if value_type is ValueType.STRING:
        return isinstance(value, str)
    return False


def _value_type_hint(value_type: ValueType) -> str:
    return {
        ValueType.REAL: "a finite real number",
        ValueType.INTEGER: "an integer",
        ValueType.BOOLEAN: "a boolean",
        ValueType.STRING: "a string",
    }[value_type]


def _diag_error(
    diagnostics: list[Diagnostic],
    code: DiagnosticCode,
    message: str,
    path: str,
    *,
    hint: str | None = None,
) -> None:
    diagnostics.append(Diagnostic(code=code, message=message, path=path, hint=hint))


def _validate_identifier(
    diagnostics: list[Diagnostic],
    value: object,
    path: str,
    label: str,
) -> bool:
    if isinstance(value, str) and _IDENTIFIER_RE.fullmatch(value) is not None:
        return True
    _diag_error(
        diagnostics,
        DiagnosticCode.INVALID_IDENTIFIER,
        f"{label} must be a lowercase snake_case identifier, got {value!r}.",
        path,
        hint="Use letters, digits, and underscores, starting with a lowercase letter.",
    )
    return False


def _validate_scenario_run_fields(
    diagnostics: list[Diagnostic],
    *,
    horizon: object,
    replications: object,
    seed_policy: object,
    inputs: object,
    labels: object,
    model: ModelSpec | None,
) -> None:
    seen_inputs: set[str] = set()
    if not isinstance(inputs, tuple):
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_PARAMETER_VALUE,
            "Scenario inputs must be a tuple of (name, value) pairs.",
            "inputs",
        )
    else:
        for index, raw_item in enumerate(cast("tuple[object, ...]", inputs)):
            if not isinstance(raw_item, tuple) or len(cast("tuple[object, ...]", raw_item)) != 2:
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_PARAMETER_VALUE,
                    "Scenario input entries must be (name, value) pairs.",
                    f"inputs[{index}]",
                )
                continue
            name, value = cast("tuple[object, object]", raw_item)
            valid_name = isinstance(name, str) and _IDENTIFIER_RE.fullmatch(name) is not None
            if not valid_name:
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_IDENTIFIER,
                    f"Scenario input name must be a lowercase snake_case identifier, got {name!r}.",
                    f"inputs[{index}].name",
                )
            else:
                assert isinstance(name, str)
                if name in seen_inputs:
                    _diag_error(
                        diagnostics,
                        DiagnosticCode.DUPLICATE_INPUT,
                        f"Scenario input {name!r} is declared more than once.",
                        f"inputs.{name}",
                    )
                seen_inputs.add(name)
            if not _is_scalar_input(value):
                path = f"inputs[{index}].value" if not isinstance(name, str) else f"inputs.{name}"
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_PARAMETER_VALUE,
                    f"Scenario input {name!r} must be a finite JSON scalar, got {value!r}.",
                    path,
                )
                continue
            if model is not None and valid_name:
                assert isinstance(name, str)
                parameter = next(
                    (item_ for item_ in model.parameters if item_.name == name),
                    None,
                )
                if parameter is None:
                    _diag_error(
                        diagnostics,
                        DiagnosticCode.UNKNOWN_PARAMETER,
                        f"Scenario input {name!r} is not declared by model {model.id!r}.",
                        f"inputs.{name}",
                    )
                elif not _matches_value_type(value, parameter.value_type):
                    _diag_error(
                        diagnostics,
                        DiagnosticCode.INVALID_PARAMETER_VALUE,
                        f"Scenario input {name!r} must be "
                        f"{_value_type_hint(parameter.value_type)}, got {value!r}.",
                        f"inputs.{name}",
                    )

    if horizon is not None and (
        not _is_real(horizon) or float(cast("int | float", horizon)) <= 0.0
    ):
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_HORIZON,
            f"Scenario horizon must be a positive finite number or None, got {horizon!r}.",
            "horizon",
        )
    if isinstance(replications, bool) or not isinstance(replications, int) or replications < 1:
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_REPLICATIONS,
            f"Scenario replications must be an integer >= 1, got {replications!r}.",
            "replications",
        )
    if not isinstance(seed_policy, SeedPolicy):
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_SEED_POLICY,
            f"Scenario seed_policy must be a SeedPolicy, got {seed_policy!r}.",
            "seed_policy",
        )
    elif not isinstance(replications, bool) and isinstance(replications, int) and replications >= 1:
        try:
            seed_policy.seed_for(replications - 1)
        except ExperimentError as exc:
            _diag_error(
                diagnostics,
                DiagnosticCode.INVALID_SEED_POLICY,
                str(exc),
                "seed_policy",
            )

    seen_labels: set[str] = set()
    if not isinstance(labels, tuple):
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_LABEL,
            "Scenario labels must be a tuple of (key, value) pairs.",
            "labels",
        )
    else:
        for index, raw_label in enumerate(cast("tuple[object, ...]", labels)):
            if not isinstance(raw_label, tuple) or len(cast("tuple[object, ...]", raw_label)) != 2:
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_LABEL,
                    "Scenario label entries must be (key, value) pairs.",
                    f"labels[{index}]",
                )
                continue
            key, label_value = cast("tuple[object, object]", raw_label)
            if not isinstance(key, str) or _LABEL_KEY_RE.fullmatch(key) is None:
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_LABEL,
                    "Scenario label keys must start with a letter and contain only letters, "
                    f"digits, '_', '.', or '-'; got {key!r}.",
                    f"labels[{index}].key",
                )
                continue
            if key in seen_labels:
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_LABEL,
                    f"Scenario label {key!r} is declared more than once.",
                    f"labels.{key}",
                )
            seen_labels.add(key)
            if not isinstance(label_value, str):
                _diag_error(
                    diagnostics,
                    DiagnosticCode.INVALID_LABEL,
                    f"Scenario label {key!r} must be a string, got {label_value!r}.",
                    f"labels.{key}",
                )


def validate_scenario_definition(
    scenario: ScenarioDefinition,
    *,
    model: ModelSpec | None = None,
) -> ValidationResult:
    """Validate a portable scenario definition, optionally against its model."""
    diagnostics: list[Diagnostic] = []
    if scenario.schema_version != SCENARIO_DEFINITION_SCHEMA_VERSION:
        _diag_error(
            diagnostics,
            DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION,
            f"Unsupported scenario definition schema version {scenario.schema_version!r}; "
            f"expected {SCENARIO_DEFINITION_SCHEMA_VERSION!r}.",
            "schema_version",
        )
    _validate_identifier(diagnostics, scenario.name, "name", "Scenario name")
    _validate_identifier(diagnostics, scenario.model, "model", "Scenario model")
    _validate_scenario_run_fields(
        diagnostics,
        horizon=scenario.horizon,
        replications=scenario.replications,
        seed_policy=scenario.seed_policy,
        inputs=scenario.inputs,
        labels=scenario.labels,
        model=model,
    )
    return ValidationResult(tuple(diagnostics))


def validate_scenario_snapshot(snapshot: ScenarioSnapshot) -> ValidationResult:
    """Validate a canonical resolved scenario snapshot."""
    diagnostics: list[Diagnostic] = []
    if snapshot.schema_version != SCENARIO_SCHEMA_VERSION:
        _diag_error(
            diagnostics,
            DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION,
            f"Unsupported scenario schema version {snapshot.schema_version!r}; "
            f"expected {SCENARIO_SCHEMA_VERSION!r}.",
            "schema_version",
        )
    _validate_identifier(diagnostics, snapshot.name, "name", "Scenario name")
    _validate_identifier(diagnostics, snapshot.model_name, "model.name", "Model name")
    if not _is_lower_hex(snapshot.model_hash):
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_HASH,
            "Scenario model hash must be a non-empty lowercase hexadecimal digest, got "
            f"{snapshot.model_hash!r}.",
            "model.hash",
        )
    _validate_scenario_run_fields(
        diagnostics,
        horizon=snapshot.horizon,
        replications=snapshot.replications,
        seed_policy=snapshot.seed_policy,
        inputs=snapshot.inputs,
        labels=snapshot.labels,
        model=None,
    )
    return ValidationResult(tuple(diagnostics))


def _prefix_diagnostics(
    diagnostics: tuple[Diagnostic, ...],
    prefix: str,
) -> list[Diagnostic]:
    return [
        Diagnostic(
            code=diagnostic.code,
            message=diagnostic.message,
            path=f"{prefix}.{diagnostic.path}" if diagnostic.path else prefix,
            severity=diagnostic.severity,
            hint=diagnostic.hint,
        )
        for diagnostic in diagnostics
    ]


def validate_project(project: Project) -> ValidationResult:
    """Validate a project and all of its models, definitions, and references."""
    diagnostics: list[Diagnostic] = []
    if project.schema_version != PROJECT_SCHEMA_VERSION:
        _diag_error(
            diagnostics,
            DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION,
            f"Unsupported project schema version {project.schema_version!r}; "
            f"expected {PROJECT_SCHEMA_VERSION!r}.",
            "schema_version",
        )
    _validate_identifier(diagnostics, project.id, "id", "Project id")
    if not project.name.strip():
        _diag_error(
            diagnostics,
            DiagnosticCode.INVALID_NAME,
            "Project name must be a non-empty string.",
            "name",
        )
    if not project.models:
        _diag_error(
            diagnostics,
            DiagnosticCode.EMPTY_PROJECT,
            "Project must contain at least one model.",
            "models",
        )

    models_by_id: dict[str, ModelSpec] = {}
    for index, model in enumerate(project.models):
        model_result = validate_model(model)
        diagnostics.extend(_prefix_diagnostics(model_result.diagnostics, f"models[{index}]"))
        if model.id in models_by_id:
            _diag_error(
                diagnostics,
                DiagnosticCode.DUPLICATE_MODEL,
                f"Model id {model.id!r} is declared more than once.",
                f"models[{index}].id",
            )
        else:
            models_by_id[model.id] = model

    seen_scenarios: set[str] = set()
    for index, scenario in enumerate(project.scenarios):
        scenario_model = models_by_id.get(scenario.model)
        scenario_result = validate_scenario_definition(scenario, model=scenario_model)
        diagnostics.extend(_prefix_diagnostics(scenario_result.diagnostics, f"scenarios[{index}]"))
        if scenario.model not in models_by_id:
            _diag_error(
                diagnostics,
                DiagnosticCode.UNKNOWN_MODEL,
                f"Scenario {scenario.name!r} references unknown model {scenario.model!r}.",
                f"scenarios[{index}].model",
            )
        if scenario.name in seen_scenarios:
            _diag_error(
                diagnostics,
                DiagnosticCode.DUPLICATE_SCENARIO,
                f"Scenario name {scenario.name!r} is declared more than once.",
                f"scenarios[{index}].name",
            )
        seen_scenarios.add(scenario.name)

    seen_experiments: set[str] = set()
    for index, experiment in enumerate(project.experiments):
        experiment_result = validate_experiment(experiment)
        diagnostics.extend(
            _prefix_diagnostics(experiment_result.diagnostics, f"experiments[{index}]")
        )
        if experiment.name in seen_experiments:
            _diag_error(
                diagnostics,
                DiagnosticCode.DUPLICATE_EXPERIMENT,
                f"Experiment name {experiment.name!r} is declared more than once.",
                f"experiments[{index}].name",
            )
        seen_experiments.add(experiment.name)

    seen_references: set[tuple[str, int]] = set()
    for index, reference in enumerate(project.result_references):
        key = (reference.run_id, reference.replication_index)
        if key in seen_references:
            _diag_error(
                diagnostics,
                DiagnosticCode.DUPLICATE_RESULT_REFERENCE,
                f"Result reference {reference.run_id!r}:{reference.replication_index} "
                "is declared more than once.",
                f"result_references[{index}]",
            )
        seen_references.add(key)
    return ValidationResult(tuple(diagnostics))


# ---------------------------------------------------------------------------
# Migration hook


def register_migration(
    kind: str,
    source_version: str,
    migration: Migration,
    *,
    replace: bool = False,
) -> None:
    """Register a migration for a document kind and source schema version.

    Raises:
        ValueError: If the kind/version is unknown, the source version is the
            current version, or the entry already exists without ``replace``.
    """
    if kind not in SUPPORTED_DOCUMENT_VERSIONS:
        known = ", ".join(sorted(SUPPORTED_DOCUMENT_VERSIONS))
        raise ValueError(f"Unknown document kind {kind!r}; expected one of {known}.")
    if not source_version:
        raise ValueError("Migration source_version must be non-empty.")
    if source_version == SUPPORTED_DOCUMENT_VERSIONS[kind]:
        raise ValueError(f"Document kind {kind!r} version {source_version!r} is already current.")
    key = (kind, source_version)
    if key in MIGRATIONS and not replace:
        raise ValueError(
            f"A migration from {kind!r} version {source_version!r} is already registered."
        )
    MIGRATIONS[key] = migration


def migrate_document(
    document: Mapping[str, object],
    *,
    target_version: str | None = None,
    migrations: MigrationTable | None = None,
) -> dict[str, object]:
    """Apply registered migrations until the target schema version is reached.

    ``migrations`` defaults to the module-level :data:`MIGRATIONS` table. Each
    migration is keyed by ``(kind, source_schema_version)`` and must return a
    mapping with the same ``kind`` and a newer explicit ``schema_version``.
    Missing paths raise :class:`UnsupportedSchemaVersionError`; migration cycles
    or invalid results raise :class:`MigrationError`.
    """
    source_map = _mapping(document, "document")
    kind = _required_str(source_map, "kind", "document")
    if kind not in SUPPORTED_DOCUMENT_VERSIONS:
        known = ", ".join(sorted(SUPPORTED_DOCUMENT_VERSIONS))
        raise SerializationError(f"{_DOCUMENT_KIND_PATH}: expected one of {known}; got {kind!r}.")
    target = target_version or SUPPORTED_DOCUMENT_VERSIONS[kind]
    version = _required_str(source_map, "schema_version", "document")
    table: MigrationTable = MIGRATIONS if migrations is None else migrations
    current_version = version
    migrated: dict[str, object] = dict(source_map)
    visited: set[str] = set()
    while current_version != target:
        if current_version in visited:
            raise MigrationError(
                f"Migration cycle detected for {kind!r} at schema version "
                f"{current_version!r} while targeting {target!r}."
            )
        visited.add(current_version)
        migration = table.get((kind, current_version))
        if migration is None:
            raise UnsupportedSchemaVersionError(
                f"{_DOCUMENT_VERSION_PATH}: unsupported schema version {current_version!r} "
                f"for document kind {kind!r}; expected {target!r}, and no migration is "
                f"registered for ({kind!r}, {current_version!r})."
            )
        produced = migration(migrated)
        if not isinstance(produced, Mapping):
            raise MigrationError(
                f"Migration from {kind!r} version {current_version!r} must return a mapping, "
                f"got {type(produced).__name__}."
            )
        produced_mapping = cast("Mapping[object, object]", produced)
        if any(not isinstance(key, str) for key in produced_mapping):
            raise MigrationError(
                f"Migration from {kind!r} version {current_version!r} produced non-string keys."
            )
        next_document = cast("Mapping[str, object]", produced_mapping)
        next_kind = next_document.get("kind")
        if next_kind != kind:
            raise MigrationError(
                f"Migration from {kind!r} version {current_version!r} changed document "
                f"kind to {next_kind!r}."
            )
        next_version = next_document.get("schema_version")
        if not isinstance(next_version, str) or next_version == current_version:
            raise MigrationError(
                f"Migration from {kind!r} version {current_version!r} must set a new string "
                "schema_version."
            )
        migrated = dict(next_document)
        current_version = next_version
    return migrated


# ---------------------------------------------------------------------------
# Strict document shape parsing


_ALLOWED_YAML_TAGS = frozenset(
    {
        "tag:yaml.org,2002:null",
        "tag:yaml.org,2002:bool",
        "tag:yaml.org,2002:int",
        "tag:yaml.org,2002:float",
        "tag:yaml.org,2002:str",
        "tag:yaml.org,2002:seq",
        "tag:yaml.org,2002:map",
    }
)


class _DocumentYamlLoader(yaml.SafeLoader):  # pyright: ignore[reportUntypedBaseClass]
    """SafeLoader limited to JSON-compatible tags with duplicate-key checks."""

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node:
        if self.check_event(AliasEvent):  # pyright: ignore[reportUnknownMemberType]
            event = cast(
                "AliasEvent",
                self.peek_event(),  # pyright: ignore[reportUnknownMemberType]
            )
            raise ComposerError(
                None,
                None,
                f"YAML aliases are not allowed (alias {event.anchor!r})",
                event.start_mark,
            )
        return cast(
            "yaml.Node",
            super().compose_node(parent, index),  # pyright: ignore[reportUnknownMemberType]
        )

    def construct_object(self, node: yaml.Node, deep: bool = False) -> object:
        tag = str(node.tag)
        if tag not in _ALLOWED_YAML_TAGS:
            raise ConstructorError(
                None,
                None,
                f"unsafe or unsupported YAML tag {tag!r}; only JSON-compatible YAML tags "
                "are allowed",
                node.start_mark,
            )
        return cast(
            "object",
            super().construct_object(node, deep=deep),  # pyright: ignore[reportUnknownMemberType]
        )

    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Hashable, object]:
        mapping: dict[Hashable, object] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                raise ConstructorError(
                    "while constructing a mapping",
                    getattr(node, "start_mark", None),
                    "found an unhashable mapping key",
                    getattr(key_node, "start_mark", None),
                )
            if key in mapping:
                raise ConstructorError(
                    "while constructing a mapping",
                    getattr(node, "start_mark", None),
                    f"duplicate mapping key {key!r}",
                    getattr(key_node, "start_mark", None),
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


# Interpret plain ISO-like text as strings rather than YAML timestamps so YAML
# and JSON documents decode to equivalent JSON-compatible values.
_DocumentYamlLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _format_yaml_error(source: str, exc: Exception) -> DocumentLoadError:
    mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
    location = source
    if mark is not None:
        location = f"{source}:{mark.line + 1}:{mark.column + 1}"
    problem = getattr(exc, "problem", None)
    message = str(problem) if problem else str(exc)
    return DocumentLoadError(f"{location}: {message}")


def _loads_json(text: str, *, source: str) -> object:
    def reject_constant(token: str) -> object:
        raise ValueError(f"non-finite JSON number {token!r} is not allowed")

    def reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON object key {key!r}")
            result[key] = value
        return result

    try:
        return cast(
            "object",
            json.loads(
                text,
                object_pairs_hook=reject_duplicates,
                parse_constant=reject_constant,
            ),
        )
    except json.JSONDecodeError as exc:
        raise DocumentLoadError(
            f"{source}:{exc.lineno}:{exc.colno}: invalid JSON: {exc.msg}"
        ) from exc
    except ValueError as exc:
        raise DocumentLoadError(f"{source}: invalid JSON: {exc}") from exc


def _loads_yaml(text: str, *, source: str) -> object:
    try:
        return cast("object", yaml.load(text, Loader=_DocumentYamlLoader))
    except yaml.YAMLError as exc:
        raise _format_yaml_error(source, exc) from exc


def _normalize_format(value: str) -> Literal["json", "yaml"]:
    normalized = value.lower()
    if normalized == "json":
        return "json"
    if normalized in {"yaml", "yml"}:
        return "yaml"
    raise DocumentLoadError(f"Document format must be 'json' or 'yaml', got {value!r}.")


def _mapping(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise SerializationError(f"{path}: expected a JSON object.")
    mapping = cast("Mapping[object, object]", value)
    for key in mapping:
        if not isinstance(key, str):
            raise SerializationError(f"{path}: object keys must be strings.")
    return cast("Mapping[str, object]", mapping)


def _sequence(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise SerializationError(f"{path}: expected a JSON array.")
    return cast("list[object]", value)


def _check_keys(
    data: Mapping[str, object],
    path: str,
    *,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
) -> None:
    keys = set(data)
    missing = sorted(required - keys)
    unknown = sorted(keys - required - optional)
    problems: list[str] = []
    if missing:
        problems.append(f"missing key(s): {', '.join(missing)}")
    if unknown:
        problems.append(f"unknown key(s): {', '.join(unknown)}")
    if problems:
        raise SerializationError(f"{path}: {'; '.join(problems)}.")


def _required_str(data: Mapping[str, object], key: str, path: str) -> str:
    if key not in data:
        raise SerializationError(f"{path}: missing key(s): {key}.")
    value = data[key]
    if not isinstance(value, str):
        raise SerializationError(f"{path}.{key}: expected a string.")
    return value


def _optional_str(
    data: Mapping[str, object],
    key: str,
    path: str,
    default: str,
) -> str:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, str):
        raise SerializationError(f"{path}.{key}: expected a string.")
    return value


def _parse_int(raw: object, path: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise SerializationError(f"{path}: expected an integer.")
    return raw


def _parse_scalar_value(raw: object, path: str) -> SpecScalar:
    if isinstance(raw, (bool, str)):
        return raw
    if isinstance(raw, int):
        return int(raw)
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise SerializationError(f"{path}: non-finite numbers are not allowed.")
        return raw
    raise SerializationError(f"{path}: expected a JSON scalar value.")


def _parse_input_value(raw: object, path: str) -> SpecScalar:
    if raw is None:
        raise SerializationError(f"{path}: expected a non-null JSON scalar value.")
    return _parse_scalar_value(raw, path)


def _parse_horizon(data: Mapping[str, object], path: str) -> float | None:
    if "horizon" not in data:
        return None
    raw = data["horizon"]
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise SerializationError(f"{path}.horizon: expected a number or null.")
    try:
        horizon = float(raw)
    except OverflowError as exc:
        raise SerializationError(f"{path}.horizon: number is too large.") from exc
    if not math.isfinite(horizon):
        raise SerializationError(f"{path}.horizon: expected a finite number or null.")
    return horizon


def _parse_seed_policy(raw: object, path: str) -> SeedPolicy:
    data = _mapping(raw, path)
    if "kind" not in data:
        raise SerializationError(f"{path}: missing key(s): kind.")
    kind = _required_str(data, "kind", path)
    if kind == "derived":
        _check_keys(
            data,
            path,
            required=frozenset({"kind"}),
            optional=frozenset({"base_seed", "namespace"}),
        )
        base_seed = _parse_int(data.get("base_seed", 0), f"{path}.base_seed")
        namespace = _optional_str(data, "namespace", path, "")
        try:
            return SeedPolicy.derived(base_seed=base_seed, namespace=namespace)
        except ExperimentError as exc:
            raise SerializationError(f"{path}: {exc}") from exc
    if kind == "sequential":
        _check_keys(
            data,
            path,
            required=frozenset({"kind"}),
            optional=frozenset({"base_seed", "step"}),
        )
        base_seed = _parse_int(data.get("base_seed", 0), f"{path}.base_seed")
        step = _parse_int(data.get("step", 1), f"{path}.step")
        try:
            return SeedPolicy.sequential(base_seed=base_seed, step=step)
        except ExperimentError as exc:
            raise SerializationError(f"{path}: {exc}") from exc
    raise SerializationError(f"{path}.kind: expected 'derived' or 'sequential', got {kind!r}.")


def _parse_labels(raw: object, path: str) -> tuple[tuple[str, str], ...]:
    data = _mapping(raw, path)
    items: list[tuple[str, str]] = []
    for key, value in data.items():
        if not isinstance(value, str):
            raise SerializationError(f"{path}.{key}: expected a string.")
        items.append((key, value))
    items.sort(key=lambda item: item[0])
    return tuple(items)


def _parse_inputs(raw: object, path: str) -> tuple[tuple[str, SpecScalar], ...]:
    data = _mapping(raw, path)
    items = [(key, _parse_input_value(value, f"{path}.{key}")) for key, value in data.items()]
    items.sort(key=lambda item: item[0])
    return tuple(items)


def _parse_scenario_definition_document(
    raw: object,
    path: str,
    migrations: MigrationTable | None,
) -> ScenarioDefinition:
    data = _prepare_embedded(raw, path, SCENARIO_DEFINITION_KIND, migrations)
    _check_keys(
        data,
        path,
        required=frozenset({"schema_version", "kind", "name", "model"}),
        optional=frozenset({"inputs", "horizon", "replications", "seed_policy", "labels"}),
    )
    inputs: tuple[tuple[str, SpecScalar], ...] = ()
    if "inputs" in data:
        inputs = _parse_inputs(data["inputs"], f"{path}.inputs")
    horizon = _parse_horizon(data, path)
    replications = 1
    if "replications" in data:
        replications = _parse_int(data["replications"], f"{path}.replications")
    seed_policy = SeedPolicy()
    if "seed_policy" in data:
        seed_policy = _parse_seed_policy(data["seed_policy"], f"{path}.seed_policy")
    labels: tuple[tuple[str, str], ...] = ()
    if "labels" in data:
        labels = _parse_labels(data["labels"], f"{path}.labels")
    return ScenarioDefinition(
        name=_required_str(data, "name", path),
        model=_required_str(data, "model", path),
        inputs=inputs,
        horizon=horizon,
        replications=replications,
        seed_policy=seed_policy,
        labels=labels,
        schema_version=SCENARIO_DEFINITION_SCHEMA_VERSION,
    )


def _parse_scenario_snapshot_document(
    raw: object,
    path: str,
    migrations: MigrationTable | None,
) -> ScenarioSnapshot:
    data = _prepare_embedded(raw, path, SCENARIO_KIND, migrations)
    _check_keys(
        data,
        path,
        required=frozenset(
            {
                "schema_version",
                "kind",
                "name",
                "model",
                "inputs",
                "horizon",
                "replications",
                "seed_policy",
                "labels",
            }
        ),
    )
    model_data = _mapping(data["model"], f"{path}.model")
    _check_keys(
        model_data,
        f"{path}.model",
        required=frozenset({"name", "hash"}),
    )
    return ScenarioSnapshot(
        name=_required_str(data, "name", path),
        model_name=_required_str(model_data, "name", f"{path}.model"),
        model_hash=_required_str(model_data, "hash", f"{path}.model"),
        inputs=_parse_inputs(data["inputs"], f"{path}.inputs"),
        horizon=_parse_horizon(data, path),
        replications=_parse_int(data["replications"], f"{path}.replications"),
        seed_policy=_parse_seed_policy(data["seed_policy"], f"{path}.seed_policy"),
        labels=_parse_labels(data["labels"], f"{path}.labels"),
        schema_version=SCENARIO_SCHEMA_VERSION,
    )


def _parse_result_reference_document(
    raw: object,
    path: str,
    migrations: MigrationTable | None,
) -> ResultReference:
    data = _prepare_embedded(raw, path, RESULT_REFERENCE_KIND, migrations)
    _check_keys(
        data,
        path,
        required=frozenset(
            {
                "schema_version",
                "kind",
                "run_id",
                "scenario_hash",
                "model_hash",
                "replication_index",
                "seed",
                "result_hash",
            }
        ),
    )
    try:
        return ResultReference(
            run_id=_required_str(data, "run_id", path),
            scenario_hash=_required_str(data, "scenario_hash", path),
            model_hash=_required_str(data, "model_hash", path),
            replication_index=_parse_int(data["replication_index"], f"{path}.replication_index"),
            seed=_parse_int(data["seed"], f"{path}.seed"),
            result_hash=_required_str(data, "result_hash", path),
        )
    except ExperimentError as exc:
        raise SerializationError(f"{path}: {exc}") from exc


def _prepare_embedded(
    raw: object,
    path: str,
    expected_kind: str,
    migrations: MigrationTable | None,
) -> Mapping[str, object]:
    data = _mapping(raw, path)
    kind = _required_str(data, "kind", path)
    if kind != expected_kind:
        raise SerializationError(f"{path}.kind: expected {expected_kind!r}, got {kind!r}.")
    _required_str(data, "schema_version", path)
    migrated = migrate_document(
        data,
        target_version=SUPPORTED_DOCUMENT_VERSIONS[expected_kind],
        migrations=migrations,
    )
    return migrated


def _prefix_serialization_error(exc: SerializationError, path: str) -> SerializationError:
    text = str(exc)
    for prefix in (MODEL_KIND, EXPERIMENT_KIND, "document"):
        if text == prefix or text.startswith((f"{prefix}.", f"{prefix}[", f"{prefix}:")):
            return SerializationError(f"{path}{text[len(prefix) :]}")
    return SerializationError(f"{path}: {text}")


def _prefixed_spec_error(exc: SpecValidationError, path: str) -> SpecValidationError:
    diagnostics = tuple(_prefix_diagnostics(exc.diagnostics, path))
    return SpecValidationError(diagnostics, context=path)


def _parse_model_document(
    raw: object,
    path: str,
    migrations: MigrationTable | None,
) -> ModelSpec:
    prepared = _prepare_embedded(raw, path, MODEL_KIND, migrations)
    try:
        model = _spec_from_dict(prepared)
    except SpecValidationError as exc:
        raise _prefixed_spec_error(exc, path) from exc
    except SerializationError as exc:
        raise _prefix_serialization_error(exc, path) from exc
    if not isinstance(model, ModelSpec):
        raise SerializationError(f"{path}.kind: expected {MODEL_KIND!r}.")
    return model


def _parse_experiment_document(
    raw: object,
    path: str,
    migrations: MigrationTable | None,
) -> ExperimentSpec:
    prepared = _prepare_embedded(raw, path, EXPERIMENT_KIND, migrations)
    try:
        experiment = _spec_from_dict(prepared)
    except SpecValidationError as exc:
        raise _prefixed_spec_error(exc, path) from exc
    except SerializationError as exc:
        raise _prefix_serialization_error(exc, path) from exc
    if not isinstance(experiment, ExperimentSpec):
        raise SerializationError(f"{path}.kind: expected {EXPERIMENT_KIND!r}.")
    return experiment


def _parse_project_document(
    raw: object,
    path: str,
    migrations: MigrationTable | None,
) -> Project:
    data = _prepare_embedded(raw, path, PROJECT_KIND, migrations)
    _check_keys(
        data,
        path,
        required=frozenset({"schema_version", "kind", "id", "name", "models"}),
        optional=frozenset({"description", "scenarios", "experiments", "result_references"}),
    )
    models = tuple(
        _parse_model_document(item, f"{path}.models[{index}]", migrations)
        for index, item in enumerate(_sequence(data["models"], f"{path}.models"))
    )
    scenarios: tuple[ScenarioDefinition, ...] = ()
    if "scenarios" in data:
        scenarios = tuple(
            _parse_scenario_definition_document(item, f"{path}.scenarios[{index}]", migrations)
            for index, item in enumerate(_sequence(data["scenarios"], f"{path}.scenarios"))
        )
    experiments: tuple[ExperimentSpec, ...] = ()
    if "experiments" in data:
        experiments = tuple(
            _parse_experiment_document(item, f"{path}.experiments[{index}]", migrations)
            for index, item in enumerate(_sequence(data["experiments"], f"{path}.experiments"))
        )
    result_references: tuple[ResultReference, ...] = ()
    if "result_references" in data:
        result_references = tuple(
            _parse_result_reference_document(item, f"{path}.result_references[{index}]", migrations)
            for index, item in enumerate(
                _sequence(data["result_references"], f"{path}.result_references")
            )
        )
    return Project(
        id=_required_str(data, "id", path),
        name=_required_str(data, "name", path),
        description=_optional_str(data, "description", path, ""),
        models=models,
        scenarios=scenarios,
        experiments=experiments,
        result_references=result_references,
        schema_version=PROJECT_SCHEMA_VERSION,
    )


def document_from_dict(
    data: Mapping[str, object],
    *,
    migrations: MigrationTable | None = None,
) -> Document:
    """Decode and validate a versioned GLIDER-X document mapping."""
    raw = _mapping(data, "document")
    kind = _required_str(raw, "kind", "document")
    if kind not in SUPPORTED_DOCUMENT_VERSIONS:
        known = ", ".join(sorted(SUPPORTED_DOCUMENT_VERSIONS))
        raise SerializationError(f"{_DOCUMENT_KIND_PATH}: expected one of {known}; got {kind!r}.")
    migrated = migrate_document(raw, migrations=migrations)
    if kind == PROJECT_KIND:
        project = _parse_project_document(migrated, "project", migrations)
        validate_project(project).raise_for_errors(context=f"project {project.id!r}")
        return project
    if kind == SCENARIO_DEFINITION_KIND:
        definition = _parse_scenario_definition_document(
            migrated, SCENARIO_DEFINITION_KIND, migrations
        )
        validate_scenario_definition(definition).raise_for_errors(
            context=f"scenario definition {definition.name!r}"
        )
        return definition
    if kind == SCENARIO_KIND:
        snapshot = _parse_scenario_snapshot_document(migrated, SCENARIO_KIND, migrations)
        validate_scenario_snapshot(snapshot).raise_for_errors(
            context=f"scenario snapshot {snapshot.name!r}"
        )
        return snapshot
    if kind == EXPERIMENT_KIND:
        return _parse_experiment_document(migrated, EXPERIMENT_KIND, migrations)
    if kind == MODEL_KIND:
        return _parse_model_document(migrated, MODEL_KIND, migrations)
    return _parse_result_reference_document(migrated, RESULT_REFERENCE_KIND, migrations)


def loads_document(
    text: str,
    *,
    format: str = "json",
    source: str = "<string>",
    migrations: MigrationTable | None = None,
) -> Document:
    """Load a JSON or YAML document string into a validated immutable object."""
    selected = _normalize_format(format)
    raw = (
        _loads_json(text, source=source) if selected == "json" else _loads_yaml(text, source=source)
    )
    return document_from_dict(_mapping(raw, "document"), migrations=migrations)


def load_document(
    path: str | Path,
    *,
    format: str | None = None,
    migrations: MigrationTable | None = None,
) -> Document:
    """Read and validate a JSON/YAML document file by suffix or explicit format."""
    source_path = Path(path)
    selected_format: Literal["json", "yaml"]
    if format is None:
        suffix = source_path.suffix.lower()
        if suffix == ".json":
            selected_format = "json"
        elif suffix in {".yaml", ".yml"}:
            selected_format = "yaml"
        else:
            raise DocumentLoadError(
                f"Cannot infer document format from {source_path.name!r}; "
                "use .json, .yaml, or .yml (or specify format explicitly)."
            )
    else:
        selected_format = _normalize_format(format)
    if not source_path.is_file():
        raise DocumentLoadError(f"Document file not found: {str(source_path)!r}.")
    try:
        text = source_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise DocumentLoadError(f"Cannot read document file {str(source_path)!r}: {exc}") from exc
    return loads_document(
        text,
        format=selected_format,
        source=str(source_path),
        migrations=migrations,
    )


def _expect_document[T](
    document: Document,
    expected: type[T],
    expected_kind: str,
    function: str,
) -> T:
    if not isinstance(document, expected):
        raise SerializationError(
            f"{function}: document.kind: expected {expected_kind!r}, got {type(document).__name__}."
        )
    return document


def project_from_dict(
    data: Mapping[str, object],
    *,
    migrations: MigrationTable | None = None,
) -> Project:
    """Decode and validate a project document mapping."""
    return _expect_document(
        document_from_dict(data, migrations=migrations),
        Project,
        PROJECT_KIND,
        "project_from_dict",
    )


def loads_project(
    text: str,
    *,
    format: str = "json",
    source: str = "<string>",
    migrations: MigrationTable | None = None,
) -> Project:
    """Load and validate a project JSON or YAML string."""
    return _expect_document(
        loads_document(text, format=format, source=source, migrations=migrations),
        Project,
        PROJECT_KIND,
        "loads_project",
    )


def load_project(
    path: str | Path,
    *,
    format: str | None = None,
    migrations: MigrationTable | None = None,
) -> Project:
    """Load and validate a project JSON/YAML file."""
    return _expect_document(
        load_document(path, format=format, migrations=migrations),
        Project,
        PROJECT_KIND,
        "load_project",
    )


def scenario_definition_from_dict(
    data: Mapping[str, object],
    *,
    migrations: MigrationTable | None = None,
) -> ScenarioDefinition:
    """Decode and validate a standalone scenario-definition mapping."""
    return _expect_document(
        document_from_dict(data, migrations=migrations),
        ScenarioDefinition,
        SCENARIO_DEFINITION_KIND,
        "scenario_definition_from_dict",
    )


def loads_scenario_definition(
    text: str,
    *,
    format: str = "json",
    source: str = "<string>",
    migrations: MigrationTable | None = None,
) -> ScenarioDefinition:
    """Load and validate a standalone scenario-definition JSON/YAML string."""
    return _expect_document(
        loads_document(text, format=format, source=source, migrations=migrations),
        ScenarioDefinition,
        SCENARIO_DEFINITION_KIND,
        "loads_scenario_definition",
    )


def load_scenario_definition(
    path: str | Path,
    *,
    format: str | None = None,
    migrations: MigrationTable | None = None,
) -> ScenarioDefinition:
    """Load and validate a standalone scenario-definition JSON/YAML file."""
    return _expect_document(
        load_document(path, format=format, migrations=migrations),
        ScenarioDefinition,
        SCENARIO_DEFINITION_KIND,
        "load_scenario_definition",
    )


def scenario_snapshot_from_dict(
    data: Mapping[str, object],
    *,
    migrations: MigrationTable | None = None,
) -> ScenarioSnapshot:
    """Decode and validate a standalone scenario-snapshot mapping."""
    return _expect_document(
        document_from_dict(data, migrations=migrations),
        ScenarioSnapshot,
        SCENARIO_KIND,
        "scenario_snapshot_from_dict",
    )


def loads_scenario_snapshot(
    text: str,
    *,
    format: str = "json",
    source: str = "<string>",
    migrations: MigrationTable | None = None,
) -> ScenarioSnapshot:
    """Load and validate a standalone scenario-snapshot JSON/YAML string."""
    return _expect_document(
        loads_document(text, format=format, source=source, migrations=migrations),
        ScenarioSnapshot,
        SCENARIO_KIND,
        "loads_scenario_snapshot",
    )


def load_scenario_snapshot(
    path: str | Path,
    *,
    format: str | None = None,
    migrations: MigrationTable | None = None,
) -> ScenarioSnapshot:
    """Load and validate a standalone scenario-snapshot JSON/YAML file."""
    return _expect_document(
        load_document(path, format=format, migrations=migrations),
        ScenarioSnapshot,
        SCENARIO_KIND,
        "load_scenario_snapshot",
    )


def result_reference_from_dict(
    data: Mapping[str, object],
    *,
    migrations: MigrationTable | None = None,
) -> ResultReference:
    """Decode and validate a standalone result-reference mapping."""
    return _expect_document(
        document_from_dict(data, migrations=migrations),
        ResultReference,
        RESULT_REFERENCE_KIND,
        "result_reference_from_dict",
    )


def loads_result_reference(
    text: str,
    *,
    format: str = "json",
    source: str = "<string>",
    migrations: MigrationTable | None = None,
) -> ResultReference:
    """Load and validate a standalone result-reference JSON/YAML string."""
    return _expect_document(
        loads_document(text, format=format, source=source, migrations=migrations),
        ResultReference,
        RESULT_REFERENCE_KIND,
        "loads_result_reference",
    )


def load_result_reference(
    path: str | Path,
    *,
    format: str | None = None,
    migrations: MigrationTable | None = None,
) -> ResultReference:
    """Load and validate a standalone result-reference JSON/YAML file."""
    return _expect_document(
        load_document(path, format=format, migrations=migrations),
        ResultReference,
        RESULT_REFERENCE_KIND,
        "load_result_reference",
    )


# ---------------------------------------------------------------------------
# Serialization


def scenario_definition_to_dict(scenario: ScenarioDefinition) -> dict[str, object]:
    """Validate and serialize a scenario definition to JSON-compatible data."""
    validate_scenario_definition(scenario).raise_for_errors(
        context=f"scenario definition {scenario.name!r}"
    )
    return {
        "schema_version": scenario.schema_version,
        "kind": SCENARIO_DEFINITION_KIND,
        "name": scenario.name,
        "model": scenario.model,
        "inputs": {
            name: value for name, value in sorted(scenario.inputs, key=lambda item: item[0])
        },
        "horizon": scenario.horizon,
        "replications": scenario.replications,
        "seed_policy": scenario.seed_policy.to_dict(),
        "labels": {key: value for key, value in sorted(scenario.labels, key=lambda item: item[0])},
    }


def scenario_snapshot_to_dict(snapshot: ScenarioSnapshot) -> dict[str, object]:
    """Validate and serialize a resolved scenario snapshot."""
    validate_scenario_snapshot(snapshot).raise_for_errors(
        context=f"scenario snapshot {snapshot.name!r}"
    )
    return {
        "schema_version": snapshot.schema_version,
        "kind": SCENARIO_KIND,
        "name": snapshot.name,
        "model": {
            "name": snapshot.model_name,
            "hash": snapshot.model_hash,
        },
        "inputs": {
            name: value for name, value in sorted(snapshot.inputs, key=lambda item: item[0])
        },
        "horizon": snapshot.horizon,
        "replications": snapshot.replications,
        "seed_policy": snapshot.seed_policy.to_dict(),
        "labels": {key: value for key, value in sorted(snapshot.labels, key=lambda item: item[0])},
    }


def result_reference_to_dict(reference: ResultReference) -> dict[str, object]:
    """Serialize a standalone versioned result-reference document."""
    return reference.to_document()


def project_to_dict(project: Project) -> dict[str, object]:
    """Validate and serialize a project to JSON-compatible data."""
    validate_project(project).raise_for_errors(context=f"project {project.id!r}")
    return {
        "schema_version": project.schema_version,
        "kind": PROJECT_KIND,
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "models": [_spec_to_dict(model) for model in project.models],
        "scenarios": [scenario_definition_to_dict(scenario) for scenario in project.scenarios],
        "experiments": [_spec_to_dict(experiment) for experiment in project.experiments],
        "result_references": [
            result_reference_to_dict(reference) for reference in project.result_references
        ],
    }


def document_to_dict(document: Document) -> dict[str, object]:
    """Serialize any supported validated document to JSON-compatible data."""
    if isinstance(document, Project):
        return project_to_dict(document)
    if isinstance(document, ScenarioDefinition):
        return scenario_definition_to_dict(document)
    if isinstance(document, ScenarioSnapshot):
        return scenario_snapshot_to_dict(document)
    if isinstance(document, (ModelSpec, ExperimentSpec)):
        return _spec_to_dict(document)
    return result_reference_to_dict(document)


__all__ = [
    "EXPERIMENT_KIND",
    "MIGRATIONS",
    "MODEL_KIND",
    "PROJECT_KIND",
    "PROJECT_SCHEMA_VERSION",
    "RESULT_REFERENCE_KIND",
    "SCENARIO_DEFINITION_KIND",
    "SCENARIO_DEFINITION_SCHEMA_VERSION",
    "SCENARIO_KIND",
    "SUPPORTED_DOCUMENT_VERSIONS",
    "Document",
    "DocumentLoadError",
    "Migration",
    "MigrationError",
    "MigrationTable",
    "Project",
    "ScenarioDefinition",
    "ScenarioSnapshot",
    "document_from_dict",
    "document_to_dict",
    "load_document",
    "load_project",
    "load_result_reference",
    "load_scenario_definition",
    "load_scenario_snapshot",
    "loads_document",
    "loads_project",
    "loads_result_reference",
    "loads_scenario_definition",
    "loads_scenario_snapshot",
    "migrate_document",
    "project_from_dict",
    "project_to_dict",
    "register_migration",
    "result_reference_from_dict",
    "result_reference_to_dict",
    "scenario_definition_from_dict",
    "scenario_definition_to_dict",
    "scenario_snapshot_from_dict",
    "scenario_snapshot_to_dict",
    "validate_project",
    "validate_scenario_definition",
    "validate_scenario_snapshot",
]
