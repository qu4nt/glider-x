# Metric catalogue and tidy result store

Comparisons and reports need metrics with explicit meaning, replication-level
data that preserves identifiers, and time series that never silently invent
values. GLIDER-X provides these through `gliderx.metrics` and
`gliderx.result_store`.

## Metric catalogue

`MetricDefinition` records one metric's concrete dotted name, documented
definition, unit, aggregation level, and origin (`standard` or `model`).
`MetricCatalogue` combines optional model definitions with the built-in
standard kernel metric families and resolves concrete metric names.

```python
import gliderx as gx

model = gx.Model("clinic_metrics")
model.add_metric(
    "balance",
    description="Account balance at the end of the run.",
    unit="currency",
)
model.add_metric(
    "queue_estimate",
    description="Queue estimate sampled during the run.",
    unit="messages",
    aggregation_level="time_series",
)
catalogue = model.metric_catalogue()
definition = catalogue.definition("balance")
```

### Aggregation levels

| Level | Meaning |
|---|---|
| `replication` | One scalar observation per replication, suitable for across-replication aggregation and inference. |
| `time_series` | A value sampled within a replication; time points are not independent observations. |
| `table` | Structured row-level data within a replication. |

All standard kernel scalar metrics currently use `replication`. Model-declared
metrics default to `replication` and may declare `time_series` or `table`.

### Standard units

Standard metric units are descriptive strings: `time` (simulation-time units),
`messages` (message/count units), `messages^2` and `time^2` (variances),
`resource_units` (concurrent capacity units), `resource_units^2`,
`resource_units*time`, `ratio` (dimensionless fraction or utilisation), and
`observations` (tabulated frequency observations). User-declared metrics may
use any unit string or `None`.

### Standard kernel metric definitions

Placeholders such as `<list>`, `<node>`, `<table>`, `<input>`, and
`<autonomous>` are resolved to concrete model names; `<index>` is the zero-based
bounded frequency-table interval index. `STANDARD_METRICS` exposes the same
families programmatically, and `standard_metric_definition(name)` resolves one
concrete name.

| Metric name | Documented definition | Unit | Aggregation level |
|---|---|---|---|
| `simulation.end_time` | Simulation time at which the run ended. | `time` | `replication` |
| `queue.<list>.length.mean` | Time-weighted mean number of messages in list '<list>' over the active observation window. | `messages` | `replication` |
| `queue.<list>.length.variance` | Time-weighted population variance of the number of messages in list '<list>'. | `messages^2` | `replication` |
| `queue.<list>.length.std_dev` | Time-weighted population standard deviation of the number of messages in list '<list>'. | `messages` | `replication` |
| `queue.<list>.length.min` | Minimum number of messages observed in list '<list>'. | `messages` | `replication` |
| `queue.<list>.length.max` | Maximum number of messages observed in list '<list>'. | `messages` | `replication` |
| `queue.<list>.length.final` | Number of messages in list '<list>' at the end of the observation window. | `messages` | `replication` |
| `queue.<list>.length.peak` | Peak number of messages observed in list '<list>' since statistics were reset. | `messages` | `replication` |
| `queue.<list>.entries` | Total number of messages inserted into list '<list>' since statistics were reset. | `messages` | `replication` |
| `queue.<list>.exits` | Total number of messages removed from list '<list>' since statistics were reset. | `messages` | `replication` |
| `queue.<list>.empty_time` | Total time list '<list>' had length zero during the observation window. | `time` | `replication` |
| `queue.<list>.empty_fraction` | Fraction of the observation window during which list '<list>' was empty. | `ratio` | `replication` |
| `queue.<list>.wait.count` | Number of completed stays in list '<list>' since statistics were reset. | `messages` | `replication` |
| `queue.<list>.wait.mean` | Mean completed wait or residence time in list '<list>'. | `time` | `replication` |
| `queue.<list>.wait.variance` | Unbiased sample variance of completed wait or residence times in list '<list>'. | `time^2` | `replication` |
| `queue.<list>.wait.std_dev` | Unbiased sample standard deviation of completed wait or residence times in list '<list>'. | `time` | `replication` |
| `queue.<list>.wait.min` | Minimum completed wait or residence time in list '<list>'. | `time` | `replication` |
| `queue.<list>.wait.max` | Maximum completed wait or residence time in list '<list>'. | `time` | `replication` |
| `resource.<node>.capacity` | Current capacity of Resource node '<node>'. | `resource_units` | `replication` |
| `resource.<node>.admitted` | Number of admissions to Resource node '<node>' since statistics were reset. | `messages` | `replication` |
| `resource.<node>.departed` | Number of departures from Resource node '<node>' since statistics were reset. | `messages` | `replication` |
| `resource.<node>.active` | Number of currently active allocations at Resource node '<node>'. | `resource_units` | `replication` |
| `resource.<node>.in_use.mean` | Time-weighted mean capacity in use at Resource node '<node>'. | `resource_units` | `replication` |
| `resource.<node>.in_use.variance` | Time-weighted population variance of capacity in use at Resource node '<node>'. | `resource_units^2` | `replication` |
| `resource.<node>.in_use.std_dev` | Time-weighted population standard deviation of capacity in use at Resource node '<node>'. | `resource_units` | `replication` |
| `resource.<node>.in_use.min` | Minimum capacity in use observed at Resource node '<node>'. | `resource_units` | `replication` |
| `resource.<node>.in_use.max` | Maximum capacity in use observed at Resource node '<node>'. | `resource_units` | `replication` |
| `resource.<node>.in_use.final` | Capacity in use at Resource node '<node>' at the end of the observation window. | `resource_units` | `replication` |
| `resource.<node>.utilisation.mean` | Time-weighted mean utilisation ratio of Resource node '<node>'. | `ratio` | `replication` |
| `resource.<node>.utilisation.max` | Maximum utilisation ratio observed at Resource node '<node>'. | `ratio` | `replication` |
| `resource.<node>.allocated_time` | Integral of capacity in use over elapsed time at Resource node '<node>'. | `resource_units*time` | `replication` |
| `exit.<node>.count` | Number of messages processed by Exit node '<node>' since statistics were reset. | `messages` | `replication` |
| `exit.<node>.sojourn.mean` | Mean sojourn time of messages processed by Exit node '<node>'. | `time` | `replication` |
| `exit.<node>.sojourn.variance` | Unbiased sample variance of sojourn times at Exit node '<node>'. | `time^2` | `replication` |
| `exit.<node>.sojourn.std_dev` | Unbiased sample standard deviation of sojourn times at Exit node '<node>'. | `time` | `replication` |
| `exit.<node>.sojourn.min` | Minimum sojourn time of messages processed by Exit node '<node>'. | `time` | `replication` |
| `exit.<node>.sojourn.max` | Maximum sojourn time of messages processed by Exit node '<node>'. | `time` | `replication` |
| `table.<table>.total` | Total number of observations tabulated in frequency table '<table>'. | `observations` | `replication` |
| `table.<table>.underflow` | Number of observations strictly below the first edge of frequency table '<table>'. | `observations` | `replication` |
| `table.<table>.overflow` | Number of observations at or above the last edge of frequency table '<table>'. | `observations` | `replication` |
| `table.<table>.interval_<index>.count` | Number of observations in bounded interval <index> of frequency table '<table>'. | `observations` | `replication` |
| `table.<table>.interval_<index>.relative_frequency` | Relative frequency of observations in bounded interval <index> of frequency table '<table>'. | `ratio` | `replication` |
| `<input>.generated` | Messages generated by Input node '<input>'. | `messages` | `replication` |
| `<autonomous>.reported_at` | Time at which Autonomous node '<autonomous>' ran. | `time` | `replication` |

Queue, resource, exit, frequency-table, Input, Autonomous, and
`simulation.end_time` metrics are recorded with their standard unit and
description automatically. Model-declared metrics use their declared
unit/description when the callbacks do not override them; conflicting explicit
metadata raises `AuthoringError`. Declared metric definitions also participate
in the model fingerprint, so changing a metric's documentation changes the
model hash and scenario content hash.

### Model-declared metrics and validation

`model.add_metric(name, *, description="", unit=None,
aggregation_level=MetricAggregation.REPLICATION)` or
`model.add_metric(MetricDefinition(...))` declares a metric. Duplicate names and
names that conflict with standard kernel metric families are rejected.
`model.metrics`, `model.get_metric(name)`, and `model.metric(name)` inspect
declarations; `model.metric_catalogue()` returns the model definitions plus
standard definitions.

```python
report = model.metric_catalogue().verify_result(result)
if not report.is_valid:
    print(report.duplicate_metrics, report.missing_metrics)
report.raise_for_errors()
```

`MetricCatalogue.verify_result(result, require_declared=False,
expected_metrics=None)` reports:

- `duplicate_metric`: the same metric name appears more than once in a result;
- `missing_metric`: a declared catalogue metric (or an entry in
  `expected_metrics`) is absent from the result;
- `undeclared_metric`: when `require_declared=True`, an observed metric has no
  model or standard definition.

`report.is_valid`, `.duplicate_metrics`, `.missing_metrics`,
`.undeclared_metrics`, and `.raise_for_errors()` provide machine and
human-readable handling. Metric catalogue documents serialize with
`schema_version: "0.1"` and `kind: "metric_catalogue"`.

Portable JSON/YAML model specifications (`ModelSpec` v0.1) still contain the
kernel portable subset only; the M6 portable model schema will carry these
declarations into JSON/YAML and the web application. Python authoring models
and result stores already carry the complete metric definitions.

## Tidy result store

`ResultStore.from_run(run, catalogue=..., metadata=...)` or
`ResultStore.from_runs(runs, ...)` converts one or more
`ScenarioRun` records into an immutable store of `ResultTable` objects using
stable long-form columns. Every row carries the same leading identifier columns:

```text
scenario_name, scenario_hash, model_name, model_hash, run_id,
replication_index, seed
```

The built-in tables are:

| Table | Additional columns | Rows |
|---|---|---|
| `replications` | `executor`, `status`, `result_hash`, `error` | One row per designed replication, including completed, failed, and cancelled statuses. |
| `metrics` | `metric`, `value`, `unit`, `description`, `aggregation_level`, `origin` | One row per completed replication and scalar metric. `origin` is `standard`, `model`, or `undeclared`. |
| `trajectories` | `trajectory`, `time`, `value`, `unit`, `description` | One row per observed trajectory sample; missing samples are not inserted here. |

Model result tables (from `TableRecorder` and frequency tables) are merged by
table name across replications and runs. Each tidy result table has columns
`<identifier columns>, row_index, <original columns>` and retains its original
description. Model table names may not collide with the built-in table names or
the identifier/`row_index` columns; inconsistent columns or descriptions across
replications are rejected rather than silently merged.

`ResultStore` is frozen and validates its built-in column schemas. `store.runs`
holds serializable `StoreRun` metadata (run id, engine/algorithm versions,
model/scenario identities, inputs, horizon, labels, replication design, and
executor). `store.metadata` stores caller-supplied scalar/tuple metadata.
`store.table(name)`, `store.metrics`, `store.trajectories`,
`store.replications`, and `store.result_tables` inspect the tables;
`store.with_table(table)` adds another table (for example an aligned trajectory
grid).

If a catalogue is supplied, `ResultStore.from_run`/`from_runs` verifies each
completed result against it, rejects duplicate observed metrics, and reports
missing declared metrics before storing rows. A metric without a model or
standard definition is stored with origin `undeclared` rather than dropped.

## Aligned time series

`ResultStore.align_trajectories(grid=None, trajectories=None)` (module function
`align_trajectories(store, ...)`) aligns stored trajectories to a common grid:

- With `grid=None`, the grid is the sorted union of all observed times for the
  selected trajectories.
- An explicit grid must be a sequence of finite, non-negative, strictly
  increasing times.
- A grid cell takes the observed value only when the trajectory has a sample at
  that exact timestamp. Otherwise the cell is missing: `None` in
  `AlignedSeries.values`, and `value=null`, `observed=false` in
  `AlignedTimeSeries.to_table()`.
- No interpolation, forward-fill, or row dropping is performed by default.
  `to_table(include_missing=False)` is an explicit opt-in to omitting missing
  rows.
- If a trajectory has multiple observations at the same timestamp, the last
  observation at that timestamp is used.
- `trajectories` filters by one name or a sequence of names; an unknown name
  raises `ResultStoreError`.

`AlignedTimeSeries.series` contains `AlignedSeries` entries with scenario/model
identities, run id, replication index, seed, trajectory name, unit,
description, and aligned values. `missing_count` and `observed_count` expose
missingness explicitly. The long-form aligned table columns are:

```text
scenario_name, scenario_hash, model_name, model_hash, run_id,
replication_index, seed, trajectory, time, value, unit, description, observed
```

## JSON, CSV, and Parquet export

File I/O lives in `gliderx.reporting`; in-memory `ResultStore.to_dict()`,
`to_json()`, `from_dict()`, and `from_json()` remain pure. All formats preserve
float/int/bool/string/null values, table columns/descriptions, metric
definitions, run metadata, and store metadata.

- **JSON**: `export_result_store_json(store, path)` /
  `load_result_store_json(path)` write and reload a self-contained
  `kind: "result_store"`, `schema_version: "0.1"` document with all rows and
  metadata.
- **Typed CSV**: `export_result_store_csv(store, directory)` writes one CSV per
  table plus `manifest.json`. CSV cells encode each scalar as a JSON scalar
  (for example `"alpha"`, `2`, `1.5`, `true`, `null`), avoiding CSV type
  inference ambiguity for strings such as `"123"`. The manifest carries table
  schemas/descriptions, catalogue, run metadata, and store metadata.
  `load_result_store_csv(directory)` reloads exactly.
- **Parquet**: `export_result_store_parquet(store, directory)` writes one
  Parquet file per table plus `manifest.json`. Homogeneous columns use native
  Arrow types (`bool`, `int64`/`uint64`, `double`, `string`); mixed-type columns
  are JSON-encoded strings with the encoding recorded in the manifest and in
  Parquet schema metadata (`gliderx.table`) so reload reconstructs exact scalar
  types. `load_result_store_parquet(directory)` restores the store.
- **Unified helpers**: `export_result_store(store, path, format="json"|"csv"|"parquet")`
  and `load_result_store(path, format=None)` infer JSON files and CSV/Parquet
  directories when unambiguous.

The packaged Draft 2020-12 schema for result-store JSON documents is available
through `gliderx.schemas.schema_document("result_store")` and is validated in
tests.

```python
from gliderx.reporting import (
    export_result_store_parquet,
    load_result_store_parquet,
)
from gliderx.result_store import ResultStore

store = ResultStore.from_run(run, catalogue=model.metric_catalogue())
aligned = store.align_trajectories(grid=(0.0, 10.0, 20.0))
store = store.with_table(aligned.to_table())
export_result_store_parquet(store, "results/clinic")
restored = load_result_store_parquet("results/clinic")
assert restored == store
```

## Intentional differences from legacy GLIDER

- Legacy global variables and formatted `OUTG`/report output are replaced by
  named, declared scalar metrics with explicit units, definitions, and
  aggregation levels. Comparisons never infer metrics from text output.
- Duplicate metric observations and missing declared metrics are detected
  explicitly rather than overwriting or silently omitting values.
- Legacy per-run files and console tables become tidy long-form tables that
  preserve scenario, model, run, replication, and seed identifiers alongside
  model result rows.
- Time-series alignment keeps missing cells visible as null/`observed=false`
  and never interpolates or forward-fills implicitly.
- CSV export is type-preserving through JSON scalar cells plus a metadata
  manifest; Parquet export records mixed-column encodings and metadata so
  reload preserves numeric values and metadata instead of relying on lossy CSV
  inference.
