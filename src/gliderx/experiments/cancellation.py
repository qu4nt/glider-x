"""Cancellation protocol shared by scenario definitions and experiment runners."""

from __future__ import annotations

from typing import Protocol


class CancelEvent(Protocol):
    """Protocol for cancellation signals checked by the experiment runner."""

    def is_set(self) -> bool:
        """Return whether cancellation has been requested."""
        ...


__all__ = ["CancelEvent"]
