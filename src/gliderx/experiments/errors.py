"""Public errors for experiment definitions, execution, and provenance."""

from __future__ import annotations

from gliderx.errors import AuthoringError
from gliderx.kernel.errors import KernelError


class ExperimentError(KernelError):
    """Base error for scenario definitions, seed policies, and experiment runs."""


class ScenarioError(ExperimentError, AuthoringError):
    """Raised when a scenario definition or run configuration is invalid."""


class ScenarioModifiedError(ScenarioError):
    """Raised when a model or scenario no longer matches its content hash."""
