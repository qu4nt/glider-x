"""Immutable, content-addressed scenario definitions."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import cast

from gliderx.authoring import Model
from gliderx.errors import AuthoringError
from gliderx.experiments.cancellation import CancelEvent
from gliderx.experiments.canonical import (
    canonical_hash,
    canonical_json_text,
    model_fingerprint,
)
from gliderx.experiments.errors import ExperimentError, ScenarioError, ScenarioModifiedError
from gliderx.experiments.provenance import ScenarioRun
from gliderx.experiments.seeds import ReplicationDesign, SeedPolicy
from gliderx.spec.model import SpecScalar

SCENARIO_SCHEMA_VERSION = "0.1"
"""Version of the canonical scenario document used for hashing."""

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_LABEL_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")


def _scenario_name(value: object) -> str:
    if not isinstance(value, str) or _IDENTIFIER_RE.fullmatch(value) is None:
        raise ScenarioError(
            f"Scenario name must be a lowercase snake_case identifier, got {value!r}."
        )
    return value


def _horizon_value(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScenarioError(
            f"Scenario horizon must be a positive finite number or None, got {value!r}."
        )
    horizon = float(value)
    if not math.isfinite(horizon) or horizon <= 0.0:
        raise ScenarioError(
            f"Scenario horizon must be a positive finite number or None, got {value!r}."
        )
    return horizon


def _label_items(value: object) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise ScenarioError(
            f"Scenario labels must be a mapping of strings to strings, got {value!r}."
        )
    mapping = cast("Mapping[object, object]", value)
    items: list[tuple[str, str]] = []
    for raw_key, raw_value in mapping.items():
        if not isinstance(raw_key, str) or _LABEL_KEY_RE.fullmatch(raw_key) is None:
            raise ScenarioError(
                "Scenario label keys must start with a letter and contain only letters, "
                f"digits, '_', '.', or '-'; got {raw_key!r}."
            )
        if not isinstance(raw_value, str):
            raise ScenarioError(f"Scenario label {raw_key!r} must be a string, got {raw_value!r}.")
        items.append((raw_key, raw_value))
    items.sort(key=lambda item: item[0])
    return tuple(items)


def _canonical_scalar(value: SpecScalar) -> SpecScalar:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ScenarioError(f"Scenario input value must be finite, got {value!r}.")
        return 0.0 if value == 0.0 else value
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    raise ScenarioError(f"Scenario input value must be a JSON scalar, got {value!r}.")


@dataclass(frozen=True, slots=True, init=False)
class Scenario:
    """Immutable, content-addressed model run configuration.

    A scenario binds an authoring :class:`~gliderx.authoring.Model` to resolved
    scenario inputs, an optional horizon, a :class:`ReplicationDesign`, and
    string labels. Its ``content_hash`` is the SHA-256 digest of the canonical
    JSON document returned by :meth:`to_dict`; ``model_hash`` covers the model
    definition at scenario creation. :meth:`verify` recomputes both and detects
    accidental model or scenario modification.
    """

    name: str
    model: Model = field(repr=False, compare=False, hash=False)
    content_hash: str
    model_hash: str
    input_items: tuple[tuple[str, SpecScalar], ...]
    horizon: float | None
    design: ReplicationDesign
    label_items: tuple[tuple[str, str], ...]

    def __init__(
        self,
        model: Model,
        *,
        name: str = "scenario",
        inputs: Mapping[str, object] | None = None,
        horizon: float | None = None,
        design: ReplicationDesign | None = None,
        replications: int | None = None,
        seed_policy: SeedPolicy | None = None,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        raw_model: object = cast("object", model)
        if not isinstance(raw_model, Model):
            raise ScenarioError(
                f"Scenario model must be a gliderx.Model, got {type(model).__name__}."
            )
        scenario_name = _scenario_name(name)
        scenario_horizon = _horizon_value(horizon)
        scenario_labels = _label_items(labels)

        if design is not None and (replications is not None or seed_policy is not None):
            raise ScenarioError(
                "Scenario accepts either design= or replications=/seed_policy=, not both."
            )
        resolved_design: ReplicationDesign
        if design is not None:
            raw_design: object = cast("object", design)
            if not isinstance(raw_design, ReplicationDesign):
                raise ScenarioError(f"Scenario design must be a ReplicationDesign, got {design!r}.")
            resolved_design = raw_design
        else:
            raw_policy: object = cast(
                "object", SeedPolicy() if seed_policy is None else seed_policy
            )
            if not isinstance(raw_policy, SeedPolicy):
                raise ScenarioError(
                    f"Scenario seed_policy must be a SeedPolicy, got {raw_policy!r}."
                )
            resolved_policy = raw_policy
            resolved_replications: object = cast(
                "object", 1 if replications is None else replications
            )
            if isinstance(resolved_replications, bool) or not isinstance(
                resolved_replications, int
            ):
                raise ScenarioError(
                    f"Scenario replications must be an integer >= 1, got {resolved_replications!r}."
                )
            try:
                resolved_design = ReplicationDesign(
                    replications=resolved_replications,
                    seed_policy=resolved_policy,
                )
            except ExperimentError as exc:
                raise ScenarioError(str(exc)) from exc

        try:
            model.validate()
        except AuthoringError as exc:
            raise ScenarioError(str(exc)) from exc
        try:
            resolved_inputs = model.resolve_inputs(inputs)
        except AuthoringError as exc:
            raise ScenarioError(str(exc)) from exc
        input_items = tuple(
            (input_name, _canonical_scalar(resolved_inputs[input_name]))
            for input_name in sorted(resolved_inputs)
        )
        model_hash = model_fingerprint(model)

        object.__setattr__(self, "name", scenario_name)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "input_items", input_items)
        object.__setattr__(self, "horizon", scenario_horizon)
        object.__setattr__(self, "design", resolved_design)
        object.__setattr__(self, "label_items", scenario_labels)
        object.__setattr__(self, "model_hash", model_hash)
        object.__setattr__(
            self,
            "content_hash",
            canonical_hash(self._content_document()),
        )

    def _content_document(self) -> dict[str, object]:
        return {
            "schema_version": SCENARIO_SCHEMA_VERSION,
            "kind": "scenario",
            "name": self.name,
            "model": {
                "name": self.model.name,
                "hash": self.model_hash,
            },
            "inputs": {name: value for name, value in self.input_items},
            "horizon": self.horizon,
            "replications": self.design.replications,
            "seed_policy": self.design.seed_policy.to_dict(),
            "labels": {key: value for key, value in self.label_items},
        }

    @property
    def inputs(self) -> dict[str, SpecScalar]:
        """Snapshot copy of resolved scenario inputs."""
        return dict(self.input_items)

    @property
    def labels(self) -> dict[str, str]:
        """Snapshot copy of scenario labels."""
        return dict(self.label_items)

    @property
    def replications(self) -> int:
        """Number of replications in the scenario design."""
        return self.design.replications

    @property
    def seed_policy(self) -> SeedPolicy:
        """Seed policy used to derive replication root seeds."""
        return self.design.seed_policy

    @property
    def scenario_hash(self) -> str:
        """Alias for :attr:`content_hash` used in manifests and references."""
        return self.content_hash

    def to_dict(self) -> dict[str, object]:
        """Return the canonical JSON-compatible scenario document."""
        return self._content_document()

    def canonical_json(self) -> str:
        """Return canonical compact JSON used to compute :attr:`content_hash`."""
        return canonical_json_text(self.to_dict())

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the scenario document without performing file I/O."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, allow_nan=False)

    def verify_model(self) -> None:
        """Raise :class:`ScenarioModifiedError` if the bound model changed."""
        current_hash = model_fingerprint(self.model)
        if current_hash != self.model_hash:
            raise ScenarioModifiedError(
                f"Model {self.model.name!r} has been modified since scenario "
                f"{self.name!r} was created: expected model hash {self.model_hash}, "
                f"got {current_hash}."
            )

    def verify(self) -> None:
        """Raise if scenario content or its bound model no longer matches its hash."""
        current_content_hash = canonical_hash(self._content_document())
        if current_content_hash != self.content_hash:
            raise ScenarioModifiedError(
                f"Scenario {self.name!r} content has been modified: expected content hash "
                f"{self.content_hash}, got {current_content_hash}."
            )
        self.verify_model()

    def run(
        self,
        *,
        parallel: bool = False,
        max_workers: int | None = None,
        cancel_event: CancelEvent | None = None,
    ) -> ScenarioRun:
        """Execute all designed replications and return an immutable run record."""
        from gliderx.experiments.runner import run_scenario

        return run_scenario(
            self,
            parallel=parallel,
            max_workers=max_workers,
            cancel_event=cancel_event,
        )


__all__ = ["SCENARIO_SCHEMA_VERSION", "Scenario"]
