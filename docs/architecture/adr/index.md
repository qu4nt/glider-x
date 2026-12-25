# Architecture decision records

Architecture decision records (ADRs) capture decisions that shape the kernel,
model format, statistical methods, or extension contracts. Each record states
its context, decision, consequences, and status.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-core-extension-boundary.md) | Core and extension boundary | Accepted |
| [0003](0003-model-spec-and-native-components.md) | Versioned model specification and native components | Accepted |
| [0004](0004-discrete-event-semantics.md) | Discrete-event, scanning, and resource semantics | Proposed |
| [0005](0005-random-streams-and-reproducibility.md) | Random streams and reproducibility | Proposed |
| [0006](0006-scenario-comparison.md) | Experiments and scenario comparison | Proposed |
| [0007](0007-web-platform.md) | Web platform and execution isolation | Proposed |
| [0008](0008-license-and-legacy-materials.md) | License and legacy materials | Accepted |

Records marked **Proposed** are refined while implementing the corresponding
milestone. Superseding a decision means adding a new ADR and updating the older
record's status; accepted records are not rewritten to hide history.
