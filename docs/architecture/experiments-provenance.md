# Experiments, replications, and provenance

GLIDER-X separates a reusable model definition from an experiment execution.
The `gliderx.experiments` package supplies immutable content-addressed
scenarios, deterministic replication seed policies, serial and process-based
execution, run manifests, and result references. Everything in this layer is
plain data; manifests and result references perform no file I/O and can be
embedded in reports, JSON, or a later result store.

## Scenario definitions

A `Scenario` binds an authoring `Model` to resolved scenario inputs, an optional
run horizon, a `ReplicationDesign`, and string labels. It is frozen and
content-addressed:

```python
import gliderx as gx
from gliderx.experiments import ReplicationDesign, Scenario, SeedPolicy

scenario = Scenario(
    model,
    name="baseline",
    inputs={"mean_interarrival": 4.0},
    horizon=1000.0,
    design=ReplicationDesign(
        replications=30,
        seed_policy=SeedPolicy.derived(base_seed=42, namespace="teller-study"),
    ),
    labels={"site": "main", "stage": "baseline"},
)
```

The constructor accepts either `design=ReplicationDesign(...)` or the
convenience keywords `replications=` and `seed_policy=`. All inputs are resolved
and validated against the model's `ScenarioInput` definitions at construction;
the scenario stores the complete resolved input snapshot. `scenario.inputs`
and `scenario.labels` return snapshot dictionaries. `horizon` is `None` or a
positive finite number. Scenario names are lowercase `snake_case`. Labels are a
mapping of bounded identifier-like keys to string values.

### Canonical scenario document

`scenario.to_dict()` returns the canonical JSON-compatible document; the
scenario hash is the lowercase SHA-256 hex digest of the compact, key-sorted
JSON rendering (`scenario.canonical_json()`) of that exact document:

```json
{
  "schema_version": "0.1",
  "kind": "scenario",
  "name": "baseline",
  "model": {
    "name": "scenario_test_model",
    "hash": "<model fingerprint sha256>"
  },
  "inputs": {
    "mean_interarrival": 4.0
  },
  "horizon": 1000.0,
  "replications": 30,
  "seed_policy": {
    "kind": "derived",
    "base_seed": 42,
    "namespace": "teller-study"
  },
  "labels": {
    "site": "main",
    "stage": "baseline"
  }
}
```

- `scenario.content_hash` (alias `scenario.scenario_hash`) is the content
  address used by manifests and result references.
- `scenario.model_hash` is the fingerprint of the bound model at scenario
  creation.
- Scenario equality and hashing use the immutable content fields; two scenarios
  built from equivalent models and the same configuration compare equal.
- `scenario.verify()` recomputes both the canonical content hash and the model
  fingerprint. `scenario.verify_model()` checks only the model. Either raises
  `ScenarioModifiedError` when the content or bound model has been modified.
- `run_scenario()` verifies the scenario before starting any replication, so an
  accidentally mutated model cannot produce provenance that claims the old
  model hash.

The canonical snapshot document is published as
`scenario.schema.json` (kind `"scenario"`, version `"0.1"`), and can be decoded
without a live model as a `ScenarioSnapshot`. Project authoring files use
separate `scenario_definition` documents that reference a model by identifier;
see [Project and scenario schemas v0.1](project-schema.md).

### Model fingerprints

`model_fingerprint(model)` returns a deterministic lowercase SHA-256 hex digest
for an authoring `Model`. The canonical content covers:

- model name and description;
- scenario input definitions (`name`, `value_type`, `default`, constraint,
  description);
- curve specifications (`name`, `mode`, points, description);
- frequency-table definitions, trajectory recorder definitions, and table
  recorder definitions;
- every node in declaration order, including node type, name, index,
  collection, list names, policies, capacities, service distributions, payload
  templates, and callback code;
- resolved connections and initial scheduled activations.

Native Python callbacks contribute their module/qualified name, compiled code
and constants, defaults, and captured immutable configuration (frozen parameter
dataclasses, distributions, curves, arrays, message templates, and references
to model nodes). Mutable containers and mutable dataclasses captured by a
closure contribute only their type, keeping the fingerprint stable across runs
when normal run state lives inside a closure. Captured `random.seed`-style
ambient state is never consulted.

The fingerprint is stable across processes for the same model definition and
changes when structural configuration, immutable parameter values, curve/table
data, or callback code changes. Python callback internals are native and
non-portable; the fingerprint is a change detector and provenance identifier,
not a cryptographic security boundary. Equivalent definitions must be built by
the same code/class definitions to share a fingerprint.

## Seed policies and replication designs

`SeedPolicy` is an immutable, validated seed policy with two modes:

| Kind | Factory | `seed_for(index)` | Use |
|---|---|---|---|
| `derived` (default) | `SeedPolicy.derived(base_seed=0, namespace="")` | First 8 bytes (big-endian) of `SHA-256("glider-x:seed-policy:derived:v1:{namespace}:{base_seed}:{index}")` | Independent, well-separated replication seeds |
| `sequential` | `SeedPolicy.sequential(base_seed=0, step=1)` | `base_seed + index * step` | Transparent arithmetic progression for reproducing numbered runs |

Validation requires `base_seed` in `[0, 2**64 - 1]`, a positive `step` for
sequential policies, a dotted lowercase `namespace` (or empty) for derived
policies, and rejects irrelevant fields (`step` on derived, `namespace` on
sequential). Sequential seeds that would exceed `2**64 - 1` raise
`ExperimentError`.

`ReplicationDesign(replications=1, seed_policy=SeedPolicy())` combines the
positive integer replication count with a `SeedPolicy`. It validates the count,
the policy, and that every designed seed is representable; `root_seeds()` returns
the complete tuple of root seeds and `seed_for(index)` returns one seed within
range. `Scenario` exposes `design`, `replications`, and `seed_policy`
properties.

Each replication root seed is passed to `RandomStreams` for that run. Stream
keys (`arrivals.interarrival`, `teller.service`, default node streams, and so
on) derive their PCG64 seed sequences from that root seed and the key's SHA-256
digest exactly as described in
[Seeded random streams](random-streams.md). `RandomStreams.resolve_stream_seed`
and `resolved_streams()` expose the resolved seed metadata (see below), and
`SimulationSession.resolved_stream_seeds` returns the metadata for every stream
view actually created during a run.

## Running replications

```python
from gliderx.experiments import run_scenario

run = run_scenario(scenario)  # serial replication execution
parallel_run = run_scenario(scenario, parallel=True, max_workers=4)
assert run.manifest == parallel_run.manifest
assert run.results == parallel_run.results
```

`scenario.run(...)` is a convenience wrapper around `run_scenario(...)`.
`run_scenario` accepts:

| Argument | Meaning |
|---|---|
| `scenario` | Immutable `Scenario` to verify and execute |
| `parallel` | Boolean; enable process-based execution when possible |
| `max_workers` | Positive integer limit for concurrent processes (default: available CPU count, capped at 32) |
| `cancel_event` | Optional object with `is_set()` such as `threading.Event` |

Every replication executes in a fresh `SimulationSession` with its own runtime,
message ids, random stream state, statistics trackers, recorders, and result
builder. Replication order in the returned run is always replication-index
order, independent of completion order.

### Execution backends

`ScenarioRun.executor` records how the run was performed:

- `serial`: serial execution in the calling process.
- `process_fork`: one or more forked worker processes on platforms that expose
  Python's `fork` start method. Forked workers inherit the scenario/model in
  memory, so native callbacks work without pickling. This is the default
  process backend on POSIX.
- `process_spawn`: spawned worker processes used when `fork` is unavailable and
  the complete scenario (including its model and callbacks) is pickleable.
  Portable/declarative models and models using only picklable top-level native
  functions can use this backend.
- `serial_fallback`: requested `parallel=True`, but neither fork nor a
  pickleable spawn scenario was available (for example, a model with local
  nested callback closures on Windows). Results and manifests are identical to
  serial execution; `ScenarioRun.executor` records the fallback explicitly.

Process workers communicate through pipes. Each worker catches exceptions per
replication, captures any stream seeds resolved before the failure, and returns
a structured payload; parent logic builds manifests and result references. A
hard worker exit (non-zero exit code or premature pipe EOF) is reported as a
per-replication `WorkerProcessError` failure without affecting other outcomes.
Fork execution uses a process-local inherited scenario and should not be started
concurrently from multiple threads in the same process; use separate worker
processes for concurrent independent scenarios.

### Failure and cancellation semantics

Each replication has one of three statuses:

- `completed`: the simulation returned an immutable `SimulationResult` and a
  result reference.
- `failed`: the callback/session or a worker process raised; `error` records
  `ExceptionType: message` (or `WorkerProcessError: ...`), `result` and
  `result_reference` are absent, and any resolved `stream_seeds` are retained.
- `cancelled`: the replication was not started because cancellation was
  requested; no result, result reference, error, or stream seeds are recorded.

`cancel_event` is checked before a replication is dispatched (and while waiting
for process workers). Replications already running when cancellation is noticed
are allowed to finish and their results are preserved; unstarted replications
are marked `cancelled`. A pre-set event therefore produces a run in which every
replication is cancelled and no simulation state is touched. Cancellation never
removes or corrupts completed results or manifests.

## Provenance schemas

All provenance objects are frozen dataclasses with tuple-valued collections and
`to_dict()` / `to_json()` methods. Manifest schema version is `"0.1"`; hash
algorithm is `"sha256"`; RNG algorithm is `"pcg64"`.

### `StreamSeed`

Resolved seed metadata for one stream view created during a run:

```json
{
  "key": "arrivals.interarrival",
  "antithetic": false,
  "algorithm": "pcg64",
  "root_seed": 42,
  "override_seed": null,
  "spawn_key": [462009545, 2167376692, 863820772, 1258521408]
}
```

For a derived stream (`override_seed: null`) the four-element `spawn_key` is
passed to `SeedSequence(root_seed, spawn_key=...)`; for an overridden stream
(`override_seed` is an integer) `spawn_key` is empty and
`SeedSequence(override_seed)` is used directly. Normal and antithetic views of
the same key share the same `root_seed`, `override_seed`, and `spawn_key` and
are distinguished by `antithetic`.

### `ResultReference`

Identifies and content-addresses one successful replication result:

```json
{
  "run_id": "<manifest run id>",
  "scenario_hash": "<scenario content hash>",
  "model_hash": "<model fingerprint>",
  "replication_index": 0,
  "seed": 123456789,
  "result_hash": "<sha256 of canonical SimulationResult JSON>"
}
```

`result_hash` is the SHA-256 digest of the canonical compact JSON rendering of
`SimulationResult.to_dict()` (`result_content_hash(result)`). The reference is
immutable and JSON-serializable; a result store can key or verify stored results
by `(run_id, replication_index)` or `result_hash` without changing this record.
Result references are metadata only in this milestone; they do not create files
or persistent storage.

`ResultReference.to_dict()` is the compact embedded representation used inside
manifests. `ResultReference.to_document()` wraps the same fields with
`schema_version: "0.1"` and `kind: "result_reference"` for standalone documents
and project `result_references` entries; `result-reference.schema.json` and the
project loader accept that standalone form. See
[Project and scenario schemas v0.1](project-schema.md).

### `ReplicationManifest`

One entry per designed replication:

```json
{
  "index": 0,
  "seed": 123456789,
  "status": "completed",
  "stream_seeds": [/* StreamSeed objects */],
  "result_reference": {/* ResultReference or null */},
  "error": null
}
```

Validation enforces: `completed` requires a result reference and no error;
`failed` requires a non-empty error and no result reference; `cancelled`
requires neither a result reference nor an error. `index`, `seed`, and
`stream_seeds` are always present.

### `RunManifest`

Complete provenance for a scenario run:

```json
{
  "schema_version": "0.1",
  "run_id": "<sha256>",
  "engine_version": "0.1.0.dev0",
  "hash_algorithm": "sha256",
  "rng_algorithm": "pcg64",
  "model": {"name": "model_name", "hash": "<model fingerprint>"},
  "scenario": {"name": "scenario_name", "hash": "<scenario content hash>"},
  "inputs": {"scenario_input": 1.0},
  "horizon": 1000.0,
  "labels": {"label": "value"},
  "replication_design": {
    "replications": 3,
    "seed_policy": {"kind": "derived", "base_seed": 42, "namespace": ""}
  },
  "replications": [/* ReplicationManifest objects in index order */]
}
```

`run_id` is the canonical SHA-256 of
`{"domain":"glider-x:run:v1","scenario_hash":...,"engine_version":...}`, so the
same scenario and engine version share a run id across serial/parallel
execution. The manifest records all seeds, resolved stream seeds, engine
version, model/scenario hashes, resolved inputs, horizon, labels, replication
design, per-replication statuses, and result references. Convenience properties
`seeds` and `result_references` return those tuples in replication-index order.
Aggregate manifest `status` is `failed` if any replication failed, otherwise
`cancelled` if any was cancelled, otherwise `completed`.

### `ScenarioRun` and `ReplicationOutcome`

`ScenarioRun` is the immutable execution result: `manifest`, a tuple of
`ReplicationOutcome` entries in replication-index order, and `executor`.
`ReplicationOutcome` pairs one `ReplicationManifest` with its
`SimulationResult | None`. Convenience views are read-only:

- `run.status`, `run.completed`, `run.failed`, `run.cancelled`;
- `run.results` — completed `SimulationResult` values in index order;
- `run.outcome(index)` — one outcome; `run.result(index)` — a completed result;
- `run.to_dict()` / `run.to_json()` include `manifest`, `executor`, and a
  `results` list keyed by `replication_index` with `None` for non-completed
  replications.

`ScenarioRun` equality ignores the executor mode so serial, forked, and spawned
runs with identical manifests/outcomes compare equal. All scenario, manifest,
reference, outcome, and run objects reject attribute assignment.

`gliderx.result_store.ResultStore` converts one or more `ScenarioRun` records
into tidy long-form tables while preserving scenario, model, run, replication,
and seed identifiers; see
[Metric catalogue and result store](metrics-result-store.md).

## Intentional differences from legacy GLIDER

Legacy GLIDER used numbered global random streams (`RN[1..10]`), interactive
experiment menus, and display-oriented runs without persistent provenance or
independent replication scheduling. GLIDER-X instead:

- derives every replication root seed deterministically from a declared
  `SeedPolicy` and derives per-key PCG64 stream seeds from the key and root
  seed; legacy `RN` sequence values are not reproduced (see
  [ADR-0005](adr/0005-random-streams-and-reproducibility.md));
- records complete immutable run manifests including engine version,
  model/scenario hashes, root seeds, resolved stream seeds, and result
  references rather than displaying unversioned console output;
- runs replications serially or in worker processes with deterministic outcome
  ordering and explicit cancellation/failure records, without mutating the
  model, scenario, or completed results;
- treats models with native Python callbacks as process-unsafe to pickle, using
  fork inheritance where available and an explicit serial fallback elsewhere;
- keeps result references as serializable metadata rather than legacy file
  paths; metric catalogues and tidy replication-level result stores are
  documented in
  [Metric catalogue and result store](metrics-result-store.md), while
  comparison reports are provided by later experiment and reporting issues.
