"""Deterministic seed policies and replication designs for experiments."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import cast

from gliderx.experiments.errors import ExperimentError
from gliderx.spec.model import MAX_SEED

_NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
_DERIVED_DOMAIN = "glider-x:seed-policy:derived:v1"


class SeedPolicyKind(StrEnum):
    """Supported deterministic replication seed derivation policies."""

    DERIVED = "derived"
    SEQUENTIAL = "sequential"


def _seed_value(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SEED:
        raise ExperimentError(
            f"{label} must be an integer between 0 and {MAX_SEED}, got {value!r}."
        )
    return value


def _index_value(value: object, *, label: str = "replication index") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ExperimentError(f"{label} must be a non-negative integer, got {value!r}.")
    return value


def _namespace_value(value: object) -> str:
    if not isinstance(value, str):
        raise ExperimentError(f"Seed policy namespace must be a string, got {value!r}.")
    if value and _NAMESPACE_RE.fullmatch(value) is None:
        raise ExperimentError(
            f"Seed policy namespace must be empty or a dotted lowercase identifier, got {value!r}."
        )
    return value


def _seed_kind_value(value: object) -> SeedPolicyKind:
    if isinstance(value, SeedPolicyKind):
        return value
    if isinstance(value, str):
        try:
            return SeedPolicyKind(value)
        except ValueError as exc:
            raise ExperimentError(
                f"Seed policy kind must be 'derived' or 'sequential', got {value!r}."
            ) from exc
    raise ExperimentError(f"Seed policy kind must be a SeedPolicyKind, got {value!r}.")


def _step_value(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ExperimentError(f"Seed policy step must be a positive integer, got {value!r}.")
    return value


@dataclass(frozen=True, slots=True)
class SeedPolicy:
    """Deterministic mapping from a base seed and replication index to a root seed.

    Use :meth:`derived` (cryptographic SHA-256 derivation, recommended for
    independent replications) or :meth:`sequential` (explicit arithmetic
    progression, convenient for reproducing numbered legacy runs).
    """

    kind: SeedPolicyKind = SeedPolicyKind.DERIVED
    base_seed: int = 0
    namespace: str = ""
    step: int = 1

    def __post_init__(self) -> None:
        kind = _seed_kind_value(self.kind)
        base_seed = _seed_value(self.base_seed, label="base_seed")
        namespace = _namespace_value(self.namespace)
        step = _step_value(self.step)
        if kind is SeedPolicyKind.DERIVED:
            if step != 1:
                raise ExperimentError(
                    "Derived seed policies do not use a step; use sequential(...) instead."
                )
        elif namespace:
            raise ExperimentError(
                "Sequential seed policies do not use a namespace; use derived(...) instead."
            )
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "base_seed", base_seed)
        object.__setattr__(self, "namespace", namespace)
        object.__setattr__(self, "step", step)

    @classmethod
    def derived(cls, base_seed: int = 0, *, namespace: str = "") -> SeedPolicy:
        """Create a SHA-256-derived replication seed policy."""
        return cls(
            kind=SeedPolicyKind.DERIVED,
            base_seed=base_seed,
            namespace=namespace,
            step=1,
        )

    @classmethod
    def sequential(cls, base_seed: int = 0, *, step: int = 1) -> SeedPolicy:
        """Create an arithmetic replication seed policy ``base_seed + index*step``."""
        return cls(
            kind=SeedPolicyKind.SEQUENTIAL,
            base_seed=base_seed,
            namespace="",
            step=step,
        )

    @property
    def algorithm(self) -> str:
        """Identifier of the seed derivation algorithm."""
        return "sha256" if self.kind is SeedPolicyKind.DERIVED else "arithmetic"

    def seed_for(self, replication_index: int) -> int:
        """Return the root seed for ``replication_index`` (zero-based)."""
        index = _index_value(replication_index)
        if self.kind is SeedPolicyKind.DERIVED:
            material = f"{_DERIVED_DOMAIN}:{self.namespace}:{self.base_seed}:{index}".encode()
            digest = hashlib.sha256(material).digest()
            return int.from_bytes(digest[:8], "big")
        seed = self.base_seed + index * self.step
        if seed > MAX_SEED:
            raise ExperimentError(
                f"Sequential seed policy overflows the supported seed range at replication "
                f"{index}: {seed} > {MAX_SEED}."
            )
        return seed

    def to_dict(self) -> dict[str, object]:
        """Return a canonical JSON-compatible representation."""
        if self.kind is SeedPolicyKind.DERIVED:
            return {
                "kind": self.kind.value,
                "base_seed": self.base_seed,
                "namespace": self.namespace,
            }
        return {
            "kind": self.kind.value,
            "base_seed": self.base_seed,
            "step": self.step,
        }


@dataclass(frozen=True, slots=True)
class ReplicationDesign:
    """Immutable replication count and seed policy for a scenario."""

    replications: int = 1
    seed_policy: SeedPolicy = field(default_factory=SeedPolicy)

    def __post_init__(self) -> None:
        raw_replications: object = cast("object", self.replications)
        if (
            isinstance(raw_replications, bool)
            or not isinstance(raw_replications, int)
            or raw_replications < 1
        ):
            raise ExperimentError(
                f"Replication count must be an integer >= 1, got {self.replications!r}."
            )
        raw_policy: object = cast("object", self.seed_policy)
        if not isinstance(raw_policy, SeedPolicy):
            raise ExperimentError(
                f"Replication seed_policy must be a SeedPolicy, got {self.seed_policy!r}."
            )
        # Validate the final seed eagerly (catches sequential overflow).
        raw_policy.seed_for(raw_replications - 1)

    def seed_for(self, replication_index: int) -> int:
        """Return the root seed for one replication index within this design."""
        index = _index_value(replication_index)
        if index >= self.replications:
            raise ExperimentError(
                f"Replication index {index} is outside design count {self.replications}."
            )
        return self.seed_policy.seed_for(index)

    def root_seeds(self) -> tuple[int, ...]:
        """Return all replication root seeds in replication-index order."""
        return tuple(self.seed_policy.seed_for(index) for index in range(self.replications))

    def to_dict(self) -> dict[str, object]:
        """Return a canonical JSON-compatible representation."""
        return {
            "replications": self.replications,
            "seed_policy": self.seed_policy.to_dict(),
        }


__all__ = ["ReplicationDesign", "SeedPolicy", "SeedPolicyKind"]
