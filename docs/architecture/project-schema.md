# Project and scenario schemas v0.1

GLIDER-X project files are versioned JSON documents with a YAML-equivalent
syntax. The `gliderx.project` package loads both formats through strict parsers
into immutable objects, validates cross-document references, and exposes the
packaged Draft 2020-12 JSON Schema documents through `gliderx.schemas`.

The schema version is `0.1`, independent of the package version. Every document
declares an explicit `schema_version` and `kind`. Unknown fields, duplicate JSON
or YAML keys, non-finite numbers, and unsupported versions are rejected with a
dotted path in the error message.

## Document kinds

| Document | `kind` | `schema_version` | Packaged schema | Python object |
|---|---|---|---|---|
| Project | `project` | `0.1` | `project.schema.json` | `Project` |
| Model | `model` | `0.1` | `model.schema.json` | `ModelSpec` |
| Scenario definition | `scenario_definition` | `0.1` | `scenario-definition.schema.json` | `ScenarioDefinition` |
| Resolved scenario snapshot | `scenario` | `0.1` | `scenario.schema.json` | `ScenarioSnapshot` |
| Experiment | `experiment` | `0.1` | `experiment.schema.json` | `ExperimentSpec` |
| Result reference | `result_reference` | `0.1` | `result-reference.schema.json` | `ResultReference` |

The `common.schema.json` file holds shared definitions used by the other
schemas. Models embedded in projects use the existing portable
[`ModelSpec`](model-spec.md) subset serialized by
`gliderx.spec.serialization.to_dict()`. Native Python components are never
representable in project files. Full portable model behaviour, declarative
expressions, ODE definitions, and the frozen v1 schema remain scheduled for M6.

### Scenario definitions and resolved snapshots

A **scenario definition** is a portable authoring declaration. It names a model
by its project identifier and declares input overrides, an optional horizon,
replication count, seed policy, and labels. It uses `kind: "scenario_definition"`.

A **resolved scenario snapshot** is the content-addressed document produced by
`gliderx.experiments.Scenario.to_dict()`. It binds a model name and fingerprint
(`model: {name, hash}`) and is the input to scenario hashing and comparison. It
uses `kind: "scenario"` and is validated by `scenario.schema.json` or decoded as
a `ScenarioSnapshot`.

The two kinds are deliberately separate: a project definition references a
model by `id` and can be authored without executing Python, while a resolved
snapshot is an immutable execution record. Schema naming and versioning are a
review checkpoint before the M6 schema freeze.

A result reference has two equivalent representations:

- `ResultReference.to_dict()` is the compact reference embedded in a run
  manifest (no document envelope).
- `ResultReference.to_document()` adds `schema_version` and
  `kind: "result_reference"` for standalone documents and project
  `result_references` entries.

## Project example (YAML)

```yaml
schema_version: "0.1"
kind: project
id: clinic_project
name: Clinic project
description: Queueing study.
models:
  - schema_version: "0.1"
    kind: model
    id: clinic
    name: Clinic
    description: Minimal portable model.
    messages:
      - name: patient
        description: A patient.
        fields:
          - name: priority
            value_type: integer
            description: Priority.
            default: 1
    parameters:
      - name: capacity
        value_type: integer
        description: Number of consultation rooms.
        default: 1
    curves: []
    nodes:
      - id: arrivals
        kind: input
        description: Generate patients.
        ports:
          - name: out
            direction: output
            message_type: patient
        config:
          interarrival: 8.0
      - id: consultation
        kind: resource
        description: Consult patients.
        ports:
          - name: in
            direction: input
            message_type: patient
          - name: out
            direction: output
            message_type: patient
        config:
          capacity: 1
      - id: discharge
        kind: exit
        description: Leave the clinic.
        ports:
          - name: in
            direction: input
            message_type: patient
        config: {}
    connections:
      - source: arrivals
        target: consultation
        source_port: out
        target_port: in
      - source: consultation
        target: discharge
        source_port: out
        target_port: in
scenarios:
  - schema_version: "0.1"
    kind: scenario_definition
    name: baseline
    model: clinic
    inputs:
      capacity: 2
    horizon: 1000.0
    replications: 10
    seed_policy:
      kind: derived
      base_seed: 42
      namespace: clinic.study
    labels:
      site: main
      stage: baseline
experiments:
  - schema_version: "0.1"
    kind: experiment
    name: capacity_sweep
    horizon: 1000.0
    replications: 10
    seed: 42
result_references: []
```

## Project example (JSON)

The same schema accepts JSON. Optional project fields and scenario defaults may
be omitted; serialization writes canonical defaults such as `description: ""`,
`inputs: {}`, `horizon: null`, `replications: 1`, and the default derived seed
policy.

```json
{
  "schema_version": "0.1",
  "kind": "project",
  "id": "minimal_project",
  "name": "Minimal project",
  "models": [
    {
      "schema_version": "0.1",
      "kind": "model",
      "id": "minimal",
      "name": "Minimal",
      "description": "",
      "messages": [],
      "parameters": [],
      "curves": [],
      "nodes": [
        {
          "id": "arrivals",
          "kind": "input",
          "description": "",
          "ports": [],
          "config": {}
        }
      ],
      "connections": []
    }
  ],
  "scenarios": [
    {
      "schema_version": "0.1",
      "kind": "scenario_definition",
      "name": "baseline",
      "model": "minimal"
    }
  ]
}
```

## Standalone result reference example (JSON)

```json
{
  "schema_version": "0.1",
  "kind": "result_reference",
  "run_id": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "scenario_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "model_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "replication_index": 0,
  "seed": 42,
  "result_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
}
```

## Validation rules

Beyond JSON shape and unknown-field checks, project validation enforces:

- project ids, model ids, scenario names, experiment names, seed namespaces, and
  label keys follow their documented identifier patterns;
- a project contains at least one model and model ids are unique within the
  project;
- scenario names and experiment names are unique within the project;
- each scenario definition references a declared model id;
- scenario input names are identifiers, are unique, match declared model
  parameters, and match the parameter value type (`real`, `integer`,
  `boolean`, or `string`);
- scenario horizons are positive finite numbers or `null`, replication counts
  are positive integers, and seed policies produce every designed root seed
  without overflow;
- labels are string values, scenario inputs are finite non-null JSON scalars,
  and result references are unique by `(run_id, replication_index)`;
- embedded models and experiments satisfy all existing `gliderx.spec`
  validation rules and reject native components.

JSON and YAML decoders both reject duplicate object keys. JSON rejects `NaN`,
`Infinity`, and `-Infinity`. The YAML loader is a restricted `SafeLoader`: only
JSON-compatible tags (`null`, `bool`, `int`, `float`, `str`, sequences, and
mappings) are allowed, so `!!python/...`, `!!binary`, custom tags, and explicit
`!!timestamp` tags are rejected before any object construction. YAML aliases are
rejected, and plain date-like text is kept as a string. Diagnostics include the
source file and YAML line/column where available.

## Loading and validation API

```python
from gliderx.project import (
    ScenarioDefinition,
    load_document,
    load_project,
    loads_document,
    loads_project,
    validate_project,
)

project = load_project("clinic_project.yaml")
scenario = ScenarioDefinition(
    name="high_capacity",
    model="clinic",
    inputs=(("capacity", 4),),
    horizon=1000.0,
    replications=20,
)
validated = validate_project(project)
if not validated.is_valid:
    for diagnostic in validated.errors:
        print(diagnostic)
```

Key entry points:

- `load_project(path)` / `loads_project(text, format=...)` for project files;
- `load_document(path)` / `loads_document(text, format=...)` for any supported
  document kind, returning `Project`, `ScenarioDefinition`,
  `ScenarioSnapshot`, `ModelSpec`, `ExperimentSpec`, or `ResultReference`;
- `project_from_dict(...)`, `scenario_definition_from_dict(...)`,
  `scenario_snapshot_from_dict(...)`, and `result_reference_from_dict(...)` for
  mappings;
- `project_to_dict(...)` / `document_to_dict(...)` for canonical JSON-compatible
  output;
- `validate_project(...)`, `validate_scenario_definition(...)`, and
  `validate_scenario_snapshot(...)` returning `ValidationResult` diagnostics.

`load_project` and `load_document` infer JSON from `.json` and YAML from
`.yaml`/`.yml`; pass `format="json"` or `format="yaml"` to override. File
extension errors, unreadable files, invalid syntax, and unsafe YAML tags raise
`DocumentLoadError` (a `SerializationError`). Shape errors raise
`SerializationError`; semantic errors raise `SpecValidationError` with
diagnostics.

## CLI validation

```bash
glider-x validate clinic_project.yaml
glider-x validate clinic_project.json
glider-x validate path-without-standard-suffix --format yaml
```

`glider-x validate` still validates Python model modules. Paths ending in
`.json`, `.yaml`, or `.yml` (or any path with `--format`) are loaded as project
documents instead. Valid documents print a short confirmation such as
`Project 'clinic_project' is valid.`; invalid documents print diagnostics to
stderr and exit with status `1`. Successful validation exits `0`; malformed
command-line usage exits `2`. Validation never executes callbacks or model code,
and legacy `.gld` files are refused rather than executed.

## JSON Schema access

Schema documents are shipped as package resources under `gliderx.schemas` with
published identifiers under
`https://qu4nt.github.io/glider-x/schemas/v0.1/`.

```python
from gliderx.schemas import schema_document, schema_documents, schema_uri

project_schema = schema_document("project")
assert project_schema["$id"] == schema_uri("project")
all_schemas = schema_documents()
```

Each `schema_document()` call returns a fresh copy. The schemas use relative
`$ref` links between packaged files (for example `project.schema.json` refers to
`model.schema.json` and `common.schema.json`); resolve them against the
published `$id` values when using a JSON Schema validator in another language.
The packaged `result_store` schema (`result-store.schema.json`) is documented
with the [metric catalogue and result store](metrics-result-store.md).

## Migration hook

Schema versions are explicit and independent per document kind. When a future
version replaces `0.1`, register a migration keyed by `(kind, source_version)`
with `register_migration(kind, source_version, migration)` or pass an explicit
mapping to any loader via `migrations=`. A migration receives the complete
source mapping and must return a new mapping with the same `kind` and a newer
`schema_version`. Loaders repeatedly apply migrations until the kind's current
version is reached, including for models, scenario definitions, experiments,
and result references embedded in projects.

```python
from collections.abc import Mapping

from gliderx.project import register_migration


def upgrade_scenario_definition_v0_0(
    document: Mapping[str, object],
) -> Mapping[str, object]:
    migrated = dict(document)
    migrated["schema_version"] = "0.1"
    migrated.setdefault("labels", {})
    return migrated


register_migration("scenario_definition", "0.0", upgrade_scenario_definition_v0_0)
```

No migrations are registered for the current `0.1` version. If a document
declares an older or newer version without a registered path to the current
version, loading raises `UnsupportedSchemaVersionError` with the document kind
and version. Invalid migrations (non-mapping result, changed kind, unchanged
version, non-string keys, or a cycle) raise `MigrationError`. The module-level
registry is `MIGRATIONS`; tests and tools can pass a separate table to
`load_project(..., migrations={...})` or `migrate_document(...)` without
mutating global state.
