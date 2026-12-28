"""Immutable run manifests, result references, and experiment run records."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import cast

from gliderx.experiments.errors import ExperimentError
from gliderx.experiments.seeds import ReplicationDesign
from gliderx.kernel.random import RNG_ALGORITHM, StreamSeed
from gliderx.kernel.results import SimulationResult
from gliderx.spec.model import MAX_SEED, SpecScalar

MANIFEST_SCHEMA_VERSION = "0.1"
"""Version of the run manifest schema."""

RESULT_REFERENCE_SCHEMA_VERSION = "0.1"
"""Version of the standalone result-reference schema."""

RESULT_REFERENCE_KIND = "result_reference"
"""Document kind for serialized result references."""

HASH_ALGORITHM = "sha256"
"""Content hash algorithm used for model, scenario, and result hashes."""


class RunStatus(StrEnum):
    """Per-replication and aggregate execution status."""

    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


def _nonempty_text(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ExperimentError(f"{label} must be a non-empty string, got {value!r}.")
    return value


def _hash_text(value: object, *, label: str) -> str:
    text = _nonempty_text(value, label=label)
    if any(character not in "0123456789abcdef" for character in text):
        raise ExperimentError(f"{label} must be a lowercase hexadecimal hash, got {value!r}.")
    return text


def _replication_index(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ExperimentError(f"Replication index must be a non-negative integer, got {value!r}.")
    return value


def _seed_value(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SEED:
        raise ExperimentError(
            f"Replication seed must be an integer between 0 and {MAX_SEED}, got {value!r}."
        )
    return value


def _input_items(value: object) -> tuple[tuple[str, SpecScalar], ...]:
    if not isinstance(value, tuple):
        raise ExperimentError("Manifest inputs must be a tuple of (name, value) pairs.")
    items = cast("tuple[object, ...]", value)
    parsed: list[tuple[str, SpecScalar]] = []
    for raw_item in items:
        if not isinstance(raw_item, tuple):
            raise ExperimentError("Manifest inputs must be a tuple of (name, value) pairs.")
        pair = cast("tuple[object, object]", raw_item)
        if len(pair) != 2:
            raise ExperimentError("Manifest inputs must be a tuple of (name, value) pairs.")
        name = _nonempty_text(pair[0], label="Manifest input name")
        raw_value = pair[1]
        if raw_value is not None and not isinstance(raw_value, (str, int, float, bool)):
            raise ExperimentError(
                f"Manifest input {name!r} must be a JSON scalar, got {raw_value!r}."
            )
        parsed.append((name, raw_value))
    return tuple(parsed)


def _label_items(value: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, tuple):
        raise ExperimentError("Manifest labels must be a tuple of string pairs.")
    items = cast("tuple[object, ...]", value)
    parsed: list[tuple[str, str]] = []
    for raw_item in items:
        if not isinstance(raw_item, tuple):
            raise ExperimentError("Manifest labels must be a tuple of string pairs.")
        pair = cast("tuple[object, object]", raw_item)
        if len(pair) != 2:
            raise ExperimentError("Manifest labels must be a tuple of string pairs.")
        key = _nonempty_text(pair[0], label="Manifest label key")
        if not isinstance(pair[1], str):
            raise ExperimentError(f"Manifest label {key!r} must be a string.")
        parsed.append((key, pair[1]))
    return tuple(parsed)


def _run_status_value(value: object) -> RunStatus:
    if isinstance(value, RunStatus):
        return value
    if isinstance(value, str):
        try:
            return RunStatus(value)
        except ValueError as exc:
            raise ExperimentError(f"Unknown replication status {value!r}.") from exc
    raise ExperimentError(f"Replication status must be a RunStatus, got {value!r}.")


@dataclass(frozen=True, slots=True)
class ResultReference:
    """Immutable reference to one successful replication result."""

    run_id: str
    scenario_hash: str
    model_hash: str
    replication_index: int
    seed: int
    result_hash: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _nonempty_text(self.run_id, label="run_id"))
        object.__setattr__(
            self,
            "scenario_hash",
            _hash_text(self.scenario_hash, label="scenario_hash"),
        )
        object.__setattr__(
            self,
            "model_hash",
            _hash_text(self.model_hash, label="model_hash"),
        )
        object.__setattr__(self, "replication_index", _replication_index(self.replication_index))
        object.__setattr__(self, "seed", _seed_value(self.seed))
        object.__setattr__(self, "result_hash", _hash_text(self.result_hash, label="result_hash"))

    def to_dict(self) -> dict[str, object]:
        """Return the embedded JSON-compatible provenance reference."""
        return {
            "run_id": self.run_id,
            "scenario_hash": self.scenario_hash,
            "model_hash": self.model_hash,
            "replication_index": self.replication_index,
            "seed": self.seed,
            "result_hash": self.result_hash,
        }

    def to_document(self) -> dict[str, object]:
        """Return a standalone versioned result-reference document."""
        return {
            "schema_version": RESULT_REFERENCE_SCHEMA_VERSION,
            "kind": RESULT_REFERENCE_KIND,
            **self.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class ReplicationManifest:
    """Immutable provenance record for one replication attempt."""

    index: int
    seed: int
    status: RunStatus
    stream_seeds: tuple[StreamSeed, ...] = ()
    result_reference: ResultReference | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "index", _replication_index(self.index))
        object.__setattr__(self, "seed", _seed_value(self.seed))
        status = _run_status_value(self.status)
        object.__setattr__(self, "status", status)
        raw_streams: object = cast("object", self.stream_seeds)
        if not isinstance(raw_streams, tuple) or any(
            not isinstance(item, StreamSeed) for item in cast("tuple[object, ...]", raw_streams)
        ):
            raise ExperimentError("Replication stream_seeds must be a tuple of StreamSeed values.")
        raw_reference: object = cast("object", self.result_reference)
        if raw_reference is not None and not isinstance(raw_reference, ResultReference):
            raise ExperimentError("Replication result_reference must be a ResultReference or None.")
        raw_error: object = cast("object", self.error)
        if raw_error is not None and not isinstance(raw_error, str):
            raise ExperimentError("Replication error must be a string or None.")
        if self.status is RunStatus.COMPLETED:
            if self.result_reference is None:
                raise ExperimentError("Completed replication requires a result_reference.")
            if self.error is not None:
                raise ExperimentError("Completed replication cannot record an error.")
        elif self.status is RunStatus.FAILED:
            if self.result_reference is not None:
                raise ExperimentError("Failed replication cannot have a result_reference.")
            if not self.error:
                raise ExperimentError("Failed replication requires a non-empty error message.")
        else:
            if self.result_reference is not None:
                raise ExperimentError("Cancelled replication cannot have a result_reference.")
            if self.error is not None:
                raise ExperimentError("Cancelled replication cannot record an error.")

    @property
    def completed(self) -> bool:
        """Whether this replication completed successfully."""
        return self.status is RunStatus.COMPLETED

    @property
    def failed(self) -> bool:
        """Whether this replication failed."""
        return self.status is RunStatus.FAILED

    @property
    def cancelled(self) -> bool:
        """Whether this replication was cancelled."""
        return self.status is RunStatus.CANCELLED

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation."""
        return {
            "index": self.index,
            "seed": self.seed,
            "status": self.status.value,
            "stream_seeds": [item.to_dict() for item in self.stream_seeds],
            "result_reference": (
                None if self.result_reference is None else self.result_reference.to_dict()
            ),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class RunManifest:
    """Complete immutable provenance for one scenario run."""

    run_id: str
    engine_version: str
    model_name: str
    model_hash: str
    scenario_name: str
    scenario_hash: str
    input_items: tuple[tuple[str, SpecScalar], ...]
    horizon: float | None
    label_items: tuple[tuple[str, str], ...]
    design: ReplicationDesign
    replications: tuple[ReplicationManifest, ...]
    hash_algorithm: str = HASH_ALGORITHM
    rng_algorithm: str = RNG_ALGORITHM
    schema_version: str = MANIFEST_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _nonempty_text(self.run_id, label="run_id"))
        object.__setattr__(
            self,
            "engine_version",
            _nonempty_text(self.engine_version, label="engine_version"),
        )
        object.__setattr__(self, "model_name", _nonempty_text(self.model_name, label="model_name"))
        object.__setattr__(self, "model_hash", _hash_text(self.model_hash, label="model_hash"))
        object.__setattr__(
            self, "scenario_name", _nonempty_text(self.scenario_name, label="scenario_name")
        )
        object.__setattr__(
            self,
            "scenario_hash",
            _hash_text(self.scenario_hash, label="scenario_hash"),
        )
        object.__setattr__(self, "input_items", _input_items(cast("object", self.input_items)))
        raw_horizon: object = cast("object", self.horizon)
        if raw_horizon is not None and (
            isinstance(raw_horizon, bool)
            or not isinstance(raw_horizon, (int, float))
            or not math.isfinite(float(raw_horizon))
            or float(raw_horizon) <= 0
        ):
            raise ExperimentError(
                f"Manifest horizon must be a positive finite number or None, got {raw_horizon!r}."
            )
        object.__setattr__(self, "label_items", _label_items(cast("object", self.label_items)))
        raw_design: object = cast("object", self.design)
        if not isinstance(raw_design, ReplicationDesign):
            raise ExperimentError("Manifest design must be a ReplicationDesign.")
        raw_replications: object = cast("object", self.replications)
        if not isinstance(raw_replications, tuple) or any(
            not isinstance(item, ReplicationManifest)
            for item in cast("tuple[object, ...]", raw_replications)
        ):
            raise ExperimentError(
                "Manifest replications must be a tuple of ReplicationManifest values."
            )
        replications = cast("tuple[ReplicationManifest, ...]", raw_replications)
        if len(replications) != raw_design.replications:
            raise ExperimentError(
                f"Manifest has {len(replications)} replications, expected "
                f"{raw_design.replications}."
            )
        for index, replication in enumerate(replications):
            if replication.index != index:
                raise ExperimentError(
                    f"Manifest replication at position {index} has index {replication.index}."
                )
            expected_seed = raw_design.seed_for(index)
            if replication.seed != expected_seed:
                raise ExperimentError(
                    f"Manifest replication {index} has seed {replication.seed}, expected "
                    f"{expected_seed} from the seed policy."
                )
        object.__setattr__(
            self,
            "hash_algorithm",
            _nonempty_text(self.hash_algorithm, label="hash_algorithm"),
        )
        object.__setattr__(
            self,
            "rng_algorithm",
            _nonempty_text(self.rng_algorithm, label="rng_algorithm"),
        )
        object.__setattr__(
            self,
            "schema_version",
            _nonempty_text(self.schema_version, label="schema_version"),
        )

    @property
    def seeds(self) -> tuple[int, ...]:
        """Replication root seeds in replication-index order."""
        return tuple(item.seed for item in self.replications)

    @property
    def result_references(self) -> tuple[ResultReference, ...]:
        """Result references for completed replications in index order."""
        return tuple(
            item.result_reference for item in self.replications if item.result_reference is not None
        )

    @property
    def status(self) -> RunStatus:
        """Aggregate status: failed if any failed, cancelled if any cancelled, else completed."""
        if any(item.failed for item in self.replications):
            return RunStatus.FAILED
        if any(item.cancelled for item in self.replications):
            return RunStatus.CANCELLED
        return RunStatus.COMPLETED

    def to_dict(self) -> dict[str, object]:
        """Return the complete JSON-compatible manifest document."""
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "engine_version": self.engine_version,
            "hash_algorithm": self.hash_algorithm,
            "rng_algorithm": self.rng_algorithm,
            "model": {"name": self.model_name, "hash": self.model_hash},
            "scenario": {"name": self.scenario_name, "hash": self.scenario_hash},
            "inputs": {name: value for name, value in self.input_items},
            "horizon": self.horizon,
            "labels": {key: value for key, value in self.label_items},
            "replication_design": self.design.to_dict(),
            "replications": [item.to_dict() for item in self.replications],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the manifest to JSON without performing file I/O."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, allow_nan=False)


@dataclass(frozen=True, slots=True)
class ReplicationOutcome:
    """One immutable replication manifest paired with its result when completed."""

    manifest: ReplicationManifest
    result: SimulationResult | None = None

    def __post_init__(self) -> None:
        raw_manifest: object = cast("object", self.manifest)
        if not isinstance(raw_manifest, ReplicationManifest):
            raise ExperimentError("ReplicationOutcome manifest must be a ReplicationManifest.")
        raw_result: object = cast("object", self.result)
        if raw_result is not None and not isinstance(raw_result, SimulationResult):
            raise ExperimentError("ReplicationOutcome result must be a SimulationResult or None.")
        if self.manifest.completed:
            if self.result is None:
                raise ExperimentError("Completed replication outcome requires a result.")
        elif self.result is not None:
            raise ExperimentError(
                "Failed or cancelled replication outcome cannot contain a result."
            )

    @property
    def index(self) -> int:
        """Replication index."""
        return self.manifest.index

    @property
    def seed(self) -> int:
        """Replication root seed."""
        return self.manifest.seed

    @property
    def status(self) -> RunStatus:
        """Replication status."""
        return self.manifest.status

    @property
    def stream_seeds(self) -> tuple[StreamSeed, ...]:
        """Resolved stream seeds recorded for this replication."""
        return self.manifest.stream_seeds

    @property
    def result_reference(self) -> ResultReference | None:
        """Result reference for a completed replication, or ``None``."""
        return self.manifest.result_reference

    @property
    def error(self) -> str | None:
        """Failure message for a failed replication, or ``None``."""
        return self.manifest.error

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible representation."""
        return {
            "manifest": self.manifest.to_dict(),
            "result": None if self.result is None else self.result.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class ScenarioRun:
    """Immutable record of all replication outcomes for one scenario run."""

    manifest: RunManifest
    replications: tuple[ReplicationOutcome, ...]
    executor: str = field(default="serial", compare=False, hash=False)

    def __post_init__(self) -> None:
        raw_manifest: object = cast("object", self.manifest)
        if not isinstance(raw_manifest, RunManifest):
            raise ExperimentError("ScenarioRun manifest must be a RunManifest.")
        raw_replications: object = cast("object", self.replications)
        if not isinstance(raw_replications, tuple) or any(
            not isinstance(item, ReplicationOutcome)
            for item in cast("tuple[object, ...]", raw_replications)
        ):
            raise ExperimentError(
                "ScenarioRun replications must be a tuple of ReplicationOutcome values."
            )
        replications = cast("tuple[ReplicationOutcome, ...]", raw_replications)
        if len(replications) != len(raw_manifest.replications):
            raise ExperimentError("ScenarioRun replications do not match manifest length.")
        for index, outcome in enumerate(replications):
            if outcome.manifest != raw_manifest.replications[index]:
                raise ExperimentError(
                    f"ScenarioRun outcome {index} does not match its manifest record."
                )
        object.__setattr__(
            self,
            "executor",
            _nonempty_text(cast("object", self.executor), label="executor"),
        )

    @property
    def status(self) -> RunStatus:
        """Aggregate status of all replications."""
        return self.manifest.status

    @property
    def scenario_name(self) -> str:
        """Scenario name from the manifest."""
        return self.manifest.scenario_name

    @property
    def scenario_hash(self) -> str:
        """Scenario content hash from the manifest."""
        return self.manifest.scenario_hash

    @property
    def model_name(self) -> str:
        """Model name from the manifest."""
        return self.manifest.model_name

    @property
    def model_hash(self) -> str:
        """Model content hash from the manifest."""
        return self.manifest.model_hash

    @property
    def results(self) -> tuple[SimulationResult, ...]:
        """Completed replication results in replication-index order."""
        return tuple(item.result for item in self.replications if item.result is not None)

    @property
    def completed(self) -> tuple[ReplicationOutcome, ...]:
        """Completed replication outcomes in index order."""
        return tuple(item for item in self.replications if item.status is RunStatus.COMPLETED)

    @property
    def failed(self) -> tuple[ReplicationOutcome, ...]:
        """Failed replication outcomes in index order."""
        return tuple(item for item in self.replications if item.status is RunStatus.FAILED)

    @property
    def cancelled(self) -> tuple[ReplicationOutcome, ...]:
        """Cancelled replication outcomes in index order."""
        return tuple(item for item in self.replications if item.status is RunStatus.CANCELLED)

    def outcome(self, replication_index: int) -> ReplicationOutcome:
        """Return the outcome for ``replication_index``."""
        index = _replication_index(replication_index)
        for outcome in self.replications:
            if outcome.index == index:
                return outcome
        raise ExperimentError(f"Scenario run has no replication index {index}.")

    def result(self, replication_index: int) -> SimulationResult:
        """Return the completed result for ``replication_index``."""
        outcome = self.outcome(replication_index)
        if outcome.result is None:
            raise ExperimentError(
                f"Replication {replication_index} has status {outcome.status.value!r} "
                "and no result."
            )
        return outcome.result

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-compatible document with manifest, executor, and results."""
        return {
            "manifest": self.manifest.to_dict(),
            "executor": self.executor,
            "results": [
                {
                    "replication_index": outcome.index,
                    "result": None if outcome.result is None else outcome.result.to_dict(),
                }
                for outcome in self.replications
            ],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the complete run document to JSON without file I/O."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, allow_nan=False)


__all__ = [
    "HASH_ALGORITHM",
    "MANIFEST_SCHEMA_VERSION",
    "RESULT_REFERENCE_KIND",
    "RESULT_REFERENCE_SCHEMA_VERSION",
    "ReplicationManifest",
    "ReplicationOutcome",
    "ResultReference",
    "RunManifest",
    "RunStatus",
    "ScenarioRun",
]
