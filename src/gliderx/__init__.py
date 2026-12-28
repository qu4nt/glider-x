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
from gliderx.curves import Curve
from gliderx.distributions import Distribution, flatten_frequency_table
from gliderx.enums import Enum
from gliderx.errors import AuthoringError
from gliderx.experiments import (
    HASH_ALGORITHM,
    MANIFEST_SCHEMA_VERSION,
    SCENARIO_SCHEMA_VERSION,
    CancelEvent,
    ExperimentError,
    ReplicationDesign,
    ReplicationManifest,
    ReplicationOutcome,
    ResultReference,
    RunManifest,
    RunStatus,
    Scenario,
    ScenarioError,
    ScenarioModifiedError,
    ScenarioRun,
    SeedPolicy,
    SeedPolicyKind,
    StreamSeed,
    model_fingerprint,
    result_content_hash,
    run_scenario,
)
from gliderx.kernel.errors import CurveDomainError, CurveError, CurveModeError
from gliderx.kernel.results import (
    Metric,
    MetricValue,
    ResultTable,
    SimulationResult,
    TableRecorder,
    Trajectory,
    TrajectoryRecorder,
)
from gliderx.kernel.tabulation import FrequencyTable
from gliderx.messages import Message
from gliderx.reporting import (
    export_result_json,
    export_result_tables_csv,
    export_result_trajectories_csv,
    export_table_csv,
    export_trajectory_csv,
    load_result_json,
    load_table_csv,
    load_trajectory_csv,
    render_report,
    write_report_text,
)
from gliderx.scenario import ScenarioInput
from gliderx.spec.model import CurveMode
from gliderx.utils import finite_number
from gliderx.validation import (
    Finite,
    NonNegative,
    Positive,
    PositiveInt,
    Probability,
    TupleOf,
    parameters,
)

__all__ = [
    "HASH_ALGORITHM",
    "MANIFEST_SCHEMA_VERSION",
    "SCENARIO_SCHEMA_VERSION",
    "Array",
    "AuthoringError",
    "Autonomous",
    "CancelEvent",
    "Curve",
    "CurveDomainError",
    "CurveError",
    "CurveMode",
    "CurveModeError",
    "Decision",
    "Distribution",
    "Enum",
    "Exit",
    "ExperimentError",
    "Finite",
    "FrequencyTable",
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
    "PositiveInt",
    "Probability",
    "ReplicationDesign",
    "ReplicationManifest",
    "ReplicationOutcome",
    "Resource",
    "ResultReference",
    "ResultTable",
    "RunManifest",
    "RunStatus",
    "Scenario",
    "ScenarioError",
    "ScenarioInput",
    "ScenarioModifiedError",
    "ScenarioRun",
    "SeedPolicy",
    "SeedPolicyKind",
    "SimulationResult",
    "SimulationSession",
    "StreamSeed",
    "TableRecorder",
    "Trajectory",
    "TrajectoryRecorder",
    "TupleOf",
    "__version__",
    "export_result_json",
    "export_result_tables_csv",
    "export_result_trajectories_csv",
    "export_table_csv",
    "export_trajectory_csv",
    "finite_number",
    "flatten_frequency_table",
    "load_result_json",
    "load_table_csv",
    "load_trajectory_csv",
    "model_fingerprint",
    "parameters",
    "render_report",
    "result_content_hash",
    "run_scenario",
    "write_report_text",
]


__version__ = "0.1.0.dev0"
