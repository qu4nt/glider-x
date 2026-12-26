"""GLIDER-X: hybrid discrete-continuous simulation in Python.

The top-level package exposes the object-oriented authoring API. Kernel
primitives and result types are available from their public modules; the most
commonly used result types are re-exported here for convenience.
"""

from gliderx.authoring import (
    Autonomous,
    Exit,
    Input,
    Model,
    ModelContext,
    Node,
    Resource,
    SimulationSession,
)
from gliderx.errors import AuthoringError
from gliderx.kernel.results import Metric, MetricValue, SimulationResult, Trajectory
from gliderx.messages import Message

__all__ = [
    "AuthoringError",
    "Autonomous",
    "Exit",
    "Input",
    "Message",
    "Metric",
    "MetricValue",
    "Model",
    "ModelContext",
    "Node",
    "Resource",
    "SimulationResult",
    "SimulationSession",
    "Trajectory",
    "__version__",
]

__version__ = "0.1.0.dev0"
