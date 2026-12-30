# Architecture overview

GLIDER-X is a hybrid discrete-event and continuous-time simulation platform.
The design separates a small simulation kernel from authoring interfaces,
execution clients, and optional extensions.

```text
Python OO API ──┐
                ├──> validated, versioned model specification ──> simulation session ──> results
JSON / YAML ────┘                  (spec / IR)                         │
                                                                       ├──> observation stream
                                                                       └──> comparison engine
```

## Layers

| Layer | Responsibility |
|---|---|
| Portable specification | Nodes, connections, message schemas, policies, expressions, ODE definitions, experiments, and extension declarations. Versioned JSON Schema; YAML is an equivalent syntax. |
| Authoring API | `Model`, node classes, typed messages, reusable components, and validation. Produces the specification. Native Python components are explicitly marked. |
| Kernel | Clock, future-event list, reaction/scan phase, messages and lists, node runtime, resources, hybrid integrator coupling, random streams, statistics, observers. |
| Experiments and results | Scenarios, replications, seed policies, metric catalogue, result tables, comparison plans, comparison results, provenance. |
| Clients and extensions | CLI, GLIDER-X Studio, geospatial package, agent package. |

## Core and extensions

The core runtime depends on Python, NumPy, PyYAML (for safe YAML project
loading), and PyArrow (for Parquet result-store export), and has no knowledge of
HTTP, large language models, coordinate reference systems, geometry, or user
interfaces.

Extensions integrate through narrow public contracts:

- registered extension types and validators for the model specification;
- optional runtime services exposed through the execution context;
- observers for events, statistics, and extension outputs;
- decision-policy interfaces for simulated actors.

An extension declares its identifier and version in the model specification.
Runs record the extensions used. A missing extension fails validation rather
than silently changing behaviour. Extensions use public APIs and may not patch
kernel internals.

## Authoring paths

- **Python** supports the complete API, including trusted native Python
  callbacks for behaviour that cannot be expressed portably.
- **JSON** is the canonical portable representation.
- **YAML** is a human-friendly syntax for the same schema.
- **GLIDER-X Studio** edits and runs portable models only. It never executes
  Python model code.

Sequence, structure, and statistical validity matter more than reproducing
legacy implementation details. Intentional differences from GLIDER are recorded
in the example catalogue and relevant ADRs.

## Specification

The immutable model and experiment specification objects are documented in
[Model specification v0.1](model-spec.md). Versioned project files, scenario
definitions, JSON Schema documents, safe JSON/YAML loading, and the schema
migration hook are documented in
[Project and scenario schemas v0.1](project-schema.md). Empirical curve interpolation,
frequency sampling, and portable curve specifications are documented in
[Curves and frequency functions](curves-and-frequencies.md). The deterministic
clock, event
scheduler, and bounded reaction loop are documented in
[Kernel scheduler and reaction loop](kernel-scheduler.md). Message identity,
lineage, typed payloads, list ownership, and list events are documented in
[Messages, identity, and message lists](messages-and-lists.md). The Input,
Resource, Exit, and Autonomous runtimes and network routing are documented in
[Core node runtime](core-nodes.md). Keyed random streams, overrides,
antithetic sampling, and core/extended distributions are documented in
[Seeded random streams](random-streams.md). Online accumulators, queue, resource,
and exit metrics, observer events, result snapshots, and stable metric names are
documented in
[Statistics, results, and observers](statistics-results-observers.md). Named
trajectory/table recorders, structured result tables, report rendering, CSV/JSON
exports, and scenario inputs are documented in
[Recorders, reports, and exports](recorders-reports-exports.md). Content-addressed
scenarios, seed policies, replication execution, manifests, and result
references are documented in
[Experiments, replications, and provenance](experiments-provenance.md). Metric
definitions, model-declared metrics, tidy replication-level result tables,
aligned time series, and JSON/CSV/Parquet result-store exports are documented in
[Metric catalogue and result store](metrics-result-store.md).

## Related decisions

- [ADR-0002: Core and extension boundary](adr/0002-core-extension-boundary.md)
- [ADR-0003: Versioned model specification and native components](adr/0003-model-spec-and-native-components.md)
- [ADR-0004: Discrete-event and scanning semantics](adr/0004-discrete-event-semantics.md)
- [ADR-0005: Random streams and reproducibility](adr/0005-random-streams-and-reproducibility.md)
- [ADR-0006: Experiments and scenario comparison](adr/0006-scenario-comparison.md)
- [ADR-0007: Web platform and execution isolation](adr/0007-web-platform.md)
