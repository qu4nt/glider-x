"""GLIDER-X: hybrid discrete-continuous simulation in Python.

The top-level package exposes the object-oriented authoring API. Kernel
primitives and result types are available from their public modules; the most
commonly used result types are re-exported here for convenience.
"""

from gliderx.arrays import Array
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
    NodeCollection,
    Resource,
    SimulationSession,
)
from gliderx.distributions import Distribution
from gliderx.enums import Enum
from gliderx.errors import AuthoringError
from gliderx.kernel.results import Metric, MetricValue, SimulationResult, Trajectory
from gliderx.messages import Message
from gliderx.utils import finite_number
from gliderx.validation import NonNegative, Positive, parameters

__all__ = [
    "Array",
    "AuthoringError",
    "Autonomous",
    "Decision",
    "Distribution",
    "Enum",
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
    "NodeCollection",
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
