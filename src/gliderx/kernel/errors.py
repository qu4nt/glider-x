"""Kernel-level exceptions."""

from __future__ import annotations

from collections.abc import Hashable


class KernelError(Exception):
    """Base class for simulation kernel errors."""


class InvalidTimeError(KernelError):
    """Raised when a simulation time or delay is invalid or in the past."""


class InvalidPriorityError(KernelError):
    """Raised when an event priority is not an integer."""


class SchedulerError(KernelError):
    """Raised when the scheduler is used incorrectly or re-entered."""


class ReactionLoopError(KernelError):
    """Base class for failures to settle a reaction phase."""

    def __init__(
        self,
        message: str,
        *,
        at_time: float,
        iterations: int,
        max_iterations: int,
    ) -> None:
        self.at_time = at_time
        self.iterations = iterations
        self.max_iterations = max_iterations
        super().__init__(message)


class ReactionCycleError(ReactionLoopError):
    """Raised when the reaction phase returns to a previously seen state."""

    def __init__(
        self,
        *,
        at_time: float,
        iterations: int,
        max_iterations: int,
        repeated_state: Hashable,
    ) -> None:
        self.repeated_state = repeated_state
        super().__init__(
            f"Reaction phase entered a cycle at time {at_time} after {iterations} "
            f"iterations (repeated state: {repeated_state!r}).",
            at_time=at_time,
            iterations=iterations,
            max_iterations=max_iterations,
        )


class ReactionLimitError(ReactionLoopError):
    """Raised when the reaction phase exceeds its iteration guard."""


class ReactionStateError(KernelError):
    """Raised when a reaction state key cannot be hashed for cycle detection."""


class MessageError(KernelError):
    """Base class for message and message-list errors."""


class MessageSchemaError(MessageError):
    """Raised when a message schema cannot be registered."""


class MessageValidationError(MessageError):
    """Raised when a message payload or field value violates its schema."""

    def __init__(self, message: str, *, field: str | None = None) -> None:
        self.field = field
        super().__init__(message)


class UnknownMessageTypeError(MessageError):
    """Raised when creating a message with a type that is not registered."""


class DuplicateMessageTypeError(MessageError):
    """Raised when registering a message schema twice."""


class ForeignMessageError(MessageError):
    """Raised when copying a message through a different factory."""


class MessageOwnershipError(MessageError):
    """Raised when a message already belongs to a different live list."""


class MessageNotInListError(MessageError):
    """Raised when removing a message that is not present in a list."""


class NodeError(KernelError):
    """Base class for node configuration and runtime errors."""


class NodeConfigurationError(NodeError):
    """Raised when nodes, connections, or node callbacks are misconfigured."""


class InvalidCapacityError(NodeConfigurationError):
    """Raised when a resource capacity is not a positive finite number."""


class RoutingError(NodeError):
    """Raised when a message cannot be routed to a valid destination."""


class NodeStateError(NodeError):
    """Raised when an operation is invalid for a node's current role or state."""


class RandomError(KernelError):
    """Base class for random-stream and distribution errors."""


class StreamKeyError(RandomError):
    """Raised when a random stream key is not a valid dotted identifier."""


class RandomConfigurationError(RandomError):
    """Raised for invalid seeds or random-source configuration."""


class DistributionParameterError(RandomError):
    """Raised when a distribution parameter is outside its valid domain."""


class CurveError(KernelError):
    """Base class for curve and frequency evaluation errors."""


class CurveDomainError(CurveError):
    """Raised when a curve is evaluated outside its defined domain."""


class CurveModeError(CurveError):
    """Raised when an operation is not supported by the curve's mode."""


class StatisticsError(KernelError):
    """Raised when statistics are misconfigured or cannot be computed."""


class ResultError(KernelError):
    """Raised when a metric, trajectory, or result is invalid."""
