# Glossary

**Activation.** Execution of a node's behaviour, either because a scheduled
event refers to it or during a reaction/scan phase.

**Common random numbers (CRN).** A variance-reduction technique in which related
scenarios use the same underlying random draws for corresponding components.

**Comparison.** A saved analysis that contrasts a baseline scenario with one or
more variant scenarios using named metrics and a declared statistical design.

**Continuous node.** A node whose behaviour advances continuous state variables
by integrating differential equations between discrete events.

**Curve (GFUNCTION).** A validated function of one variable defined by pairs
of values, or a frequency distribution whose pairs carry probability weights.

**Entry list (EL).** Messages waiting to be examined by a node.

**Frequency table.** A mutable counter classifying finite observations into
underflow, ordered bounded intervals, and overflow classes (legacy
`TABLES`/`TAB`).

**Recorder.** A named run-local collector for numeric trajectory samples
(`TrajectoryRecorder`) or structured rows (`TableRecorder`), copied fresh from
model definitions for every simulation run.

**Result table.** An immutable named table of ordered columns and scalar rows
(`ResultTable`) included in a simulation result and exportable as CSV/JSON.

**Scenario input.** A validated named model input definition with type,
default, optional constraint, and description (`ScenarioInput`), replacing
interactive `INTI` prompts.

**Event.** A scheduled activation at a simulation time, stored in the
future-event list.

**Experiment.** The instructions for running a model: scenarios, parameters,
horizon, replications, seed policy, and analysis.

**Extension.** An optional package that adds specification types, runtime
services, or observers through public contracts.

**Future-event list (FEL).** The ordered collection of pending events.

**Hybrid simulation.** A simulation coupling discrete events with continuous
state integration.

**Internal list (IL).** Messages held by a node while being processed, for
example while using a resource or waiting in a delay.

**Metric.** A named scalar, time series, or distribution declared by a model or
supplied by the engine that can be reported and compared.

**Native component.** A Python component with arbitrary trusted callbacks. It is
supported by the Python library but is not portable to JSON/YAML or the web
application.

**Node.** A subsystem in the model network. GLIDER-X provides Input, Line,
Gate, Resource, Decision, Exit, Continuous, Autonomous, and General nodes, plus
reusable composite components.

**Portable model.** A model fully described by the versioned JSON/YAML
specification and runnable without native Python callbacks.

**Reaction/scan phase.** The phase after a discrete event in which the network
propagates messages and state changes until no further transitions are
possible. It has deterministic ordering and a cycle guard.

**Replication.** An independent run of a scenario with a different seed or seed
set, used to estimate variability.

**Scenario.** A content-addressed definition containing the model version,
parameter values, initial conditions, run controls, replications, and seed
policy.

**Simulation time.** The logical time of the model, advanced only by the
scheduler. It is unrelated to wall-clock execution time.

**Steady-state design.** An experiment design that handles initial transient
and autocorrelation through warm-up, replication/deletion, or batch means.
