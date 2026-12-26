"""Public authoring-layer errors."""

from __future__ import annotations

from gliderx.kernel.errors import KernelError


class AuthoringError(KernelError):
    """Raised when a model definition, hook, or run setting is invalid."""
