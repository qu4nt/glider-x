# Model specification v0.1

The `gliderx.spec` package defines immutable data objects that describe a model
and the settings of an experiment. A specification can be constructed, inspected,
validated, and (when portable) serialized without running a simulation.

This is the accepted foundation for Milestone M1. The schema version is `0.1`,
separate from the package version. Project files, scenario definitions, JSON
Schema documents, safe JSON/YAML loading, and migrations are documented in
[Project and scenario schemas v0.1](project-schema.md); this v0.1 object model
provides the portable model and experiment round-trip hook used by tests and
tools.

## Object model

```mermaid
classDiagram
    ModelSpec "1" --> "*" MessageSpec
    MessageSpec "1" --> "*" FieldSpec
    ModelSpec "1" --> "*" ParameterSpec
    ModelSpec "1" --> "*" CurveSpec
    ModelSpec "1" --> "*" NodeSpec
    ModelSpec "1" --> "*" ConnectionSpec
    NodeSpec "1" --> "*" PortSpec
    NodeSpec "0..1" --> "0..1" NativeComponent
    ConnectionSpec --> NodeSpec : source / target by id
```

All specification classes are frozen dataclasses with tuple-valued collections.
A validated model can be reused across runs, and accidental mutation raises
`FrozenInstanceError`. Convenience lookup methods return `None` when a member is
absent.

| Object | Purpose | Key fields |
|---|---|---|
| `ModelSpec` | Complete network definition. | `id`, `name`, `description`, `messages`, `parameters`, `curves`, `nodes`, `connections`, `schema_version` |
| `NodeSpec` | One node in the network. | `id`, `kind`, `ports`, `config`, `native`, `description` |
| `PortSpec` | Named input or output on a node. | `name`, `direction`, `message_type` |
| `ConnectionSpec` | Directed link between nodes. | `source`, `target`, `source_port`, `target_port` |
| `MessageSpec` | Named message schema. | `name`, `fields`, `description` |
| `FieldSpec` | Typed field in a message. | `name`, `value_type`, `default`, `description` |
| `ParameterSpec` | Model-level parameter. | `name`, `value_type`, `default`, `description` |
| `CurveSpec` | Named empirical or frequency curve (`GFUNCTIONS`). | `name`, `mode`, `points`, `description` |
| `NativeComponent` | Non-portable Python behaviour boundary. | `name`, `handler`, `version` |
| `ExperimentSpec` | Run settings independent of a model version. | `name`, `horizon`, `replications`, `seed`, `schema_version` |

### Node kinds

`NodeKind` provides the core GLIDER-derived kinds: `input`, `line`, `gate`,
`resource`, `decision`, `exit`, `continuous`, `autonomous`, and `general`.
Runtime behaviour for each kind is implemented in the kernel; the specification
records only what the node is.

### Value types

Message fields and parameters use `ValueType`: `real`, `integer`, `boolean`, or
`string`. Defaults are optional scalars. `None` means "no default" in v0.1.
Integer defaults are rejected for boolean and real defaults must be finite.

Curves use `CurveMode`: `disc`, `stair`, `polyg`, `spline`, or `freq`. Each curve
carries a tuple of `(argument, value)` scalar points. Curve semantics, boundary
rules, and frequency sampling are documented in
[Curves and frequency functions](curves-and-frequencies.md).

Node `config` is an immutable tuple of key/value pairs. Values are JSON-compatible
scalars or nested tuples; lists and dictionaries are rejected so that specs stay
immutable. `NodeSpec.config_dict()` returns a plain copy for inspection.

## Identifiers and paths

Model ids, node ids, message names, parameter names, field names, port names, and
config keys are lowercase `snake_case` identifiers matching
`^[a-z][a-z0-9_]*$`. Native component names are dotted lowercase identifiers;
experiment names use the same `snake_case` form.

Validation diagnostics use paths to identify the offending element:

- `messages.passenger.fields.age.default`
- `parameters.capacity.default`
- `nodes.teller.ports.out.message_type`
- `nodes.teller.config.capacity`
- `curves.vessel_kind.points[1][1]`
- `connections[0].target_port`

Use `ModelSpec.get_node()`, `get_message()`, `get_parameter()`, and
`get_curve()` (and the corresponding node/message lookups) to inspect a model
after construction.

## Validation

`validate_model(model)` and `validate_experiment(experiment)` return a
`ValidationResult` containing immutable `Diagnostic` records. Each diagnostic
has a `code`, `message`, dotted `path`, `severity`, and optional hint.
`validate_spec(spec)` dispatches to the appropriate validator.

The v0.1 rules cover:

- schema version, model name, and identifier syntax;
- unique message, field, parameter, node, and port names;
- a model must contain at least one node;
- message/parameter defaults and value types;
- unique curve names, valid curve modes, and valid curve points for each mode
  (strictly increasing numeric arguments for interpolating modes, unique
  arguments for discrete/frequency curves, finite numeric values, non-negative
  frequency weights with a positive total);
- node kinds, port directions, and references to declared message schemas;
- connection endpoints, port existence, port direction, and message-type
  compatibility between a source output and target input;
- immutable JSON-compatible node configuration values;
- native component names, callability, and version strings;
- experiment name, horizon, replication count, and seed range
  (`0 <= seed <= 2**64 - 1`).

Use `result.is_valid`, `result.errors`, `result.warnings`, or
`result.raise_for_errors(context=...)`. Raising produces a
`SpecValidationError` carrying the error diagnostics.

```python
from gliderx.spec import (
    ConnectionSpec,
    MessageSpec,
    ModelSpec,
    NodeKind,
    NodeSpec,
    PortDirection,
    PortSpec,
    validate_model,
)

model = ModelSpec(
    id="toy",
    name="Toy network",
    messages=(MessageSpec("job"),),
    nodes=(
        NodeSpec("source", NodeKind.INPUT, ports=(PortSpec("out", PortDirection.OUTPUT, "job"),)),
        NodeSpec("sink", NodeKind.EXIT, ports=(PortSpec("in", PortDirection.INPUT, "job"),)),
    ),
    connections=(ConnectionSpec("source", "sink", "out", "in"),),
)

result = validate_model(model)
result.raise_for_errors(context="toy model")
```

## Native Python boundary

`NativeComponent` marks behaviour supplied by trusted Python code through a
callable `handler`. A node with a native component is valid for in-process use
and `ModelSpec.has_native_components()` returns `True`.

Native components are **not portable**. `to_dict()` raises
`PortableSerializationError` naming the node and component, and `from_dict()`
rejects documents that contain a `native` key. This boundary lets the Python
API support advanced models without weakening the guarantee that the future web
application executes only portable specifications.

## Serialization hook

`gliderx.spec.serialization` provides `to_dict()` and `from_dict()` for valid
model and experiment specs. Documents are JSON-compatible and include
`schema_version` and a `kind` discriminator (`"model"` or `"experiment"`).
Serialization validates first, rejects native components, rejects unknown keys
on decoding, checks the version explicitly, and re-runs semantic validation on
decoded objects. Unsupported versions raise `UnsupportedSchemaVersionError`.

The published JSON Schema for `model` and `experiment` documents, project
loading, migrations, and scenario documents are documented in
[Project and scenario schemas v0.1](project-schema.md). This v0.1 hook is not
yet the complete portable model schema: executing portable models, the
declarative expression and ODE layer, and the frozen v1 schema arrive in
milestone M6.
