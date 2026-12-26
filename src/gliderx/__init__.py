"""GLIDER-X: hybrid discrete-continuous simulation in Python.

The top-level package exposes the object-oriented authoring API. Kernel
primitives and result types are available from their public modules; the most
commonly used result types are re-exported here for convenience.
"""

from gliderx.authoring import (
    Autonomous,
    Decision,
    Exit,
    Gate,
    General,
    Input,
    Line,
    Model,
    ModelContext,
    Node,
    Resource,
    SimulationSession,
)
from gliderx.distributions import Distribution
from gliderx.errors import AuthoringError
from gliderx.kernel.results import Metric, MetricValue, SimulationResult, Trajectory
from gliderx.messages import Message
from gliderx.utils import finite_number
from gliderx.validation import NonNegative, Positive, parameters

__all__ = [
    "AuthoringError",
    "Autonomous",
    "Decision",
    "Distribution",
    "Exit",
    "Gate",
    "General",
    "Input",
    "Line",
    "Message",
    "Metric",
    "MetricValue",
    "Model",
    "ModelContext",
    "Node",
    "NonNegative",
    "Positive",
    "Resource",
    "SimulationResult",
    "SimulationSession",
    "Trajectory",
    "__version__",
    "finite_number",
    "parameters",
]


__version__ = "0.1.0.dev0"
