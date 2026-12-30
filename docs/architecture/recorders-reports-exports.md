# Recorders, reports, and exports

GLIDER's `GRAPH`, `FILE`, `OUTG`, `REPORT`, and `INTI` constructs mixed model
logic with console prompts, fixed-width text files, and interactive graphics.
GLIDER-X separates those concerns into pure data recorders, immutable result
tables/reports, file export helpers, and validated scenario inputs. Kernel
simulation logic never writes files or prints to the console; `gliderx.reporting`
owns the optional file I/O layer.

## Named trajectory recorders

A :class:`gliderx.kernel.TrajectoryRecorder` is a named numeric time series with
optional `unit` and `description` metadata. Declare it on a model with
`model.add_trajectory(name, unit=None, description="")` or attach a prebuilt
recorder with `model.add_recorder(recorder)`:

```python
model.add_trajectory("queue.length", unit="jobs", description="Queue length at exits")


def on_event(ctx):
    ctx.sample("queue.length", ctx.list_length("EL_clerk"))
    # Explicit timestamp form:
    ctx.sample("queue.length", 3.0, at_time=ctx.now)


def periodic(ctx):
    ctx.sample("queue.length", ctx.queue_length(clerk))
    ctx.inter_activate(1.0)
```

- In callbacks, `ctx.sample(name_or_recorder, value, at_time=None)` appends to
  the current run's recorder. `at_time=None` timestamps the sample at the
  current event time; explicit times allow aligning samples with a chosen
  schedule. Times must be non-decreasing per recorder and values finite reals.
- A node samples "upon events" by calling `ctx.sample` in any receive/release/
  arrival/activation hook, and "at explicit times" by passing `at_time` or by
  scheduling an Autonomous/Input/Gate/General activation (for example
  `model.activate(sampler, at=10.0)` or `ctx.inter_activate(delay)`).
- Each run gets a fresh zero-sample recorder copy. Declared recorders never
  mutate the model definition, and `session.trajectory_recorders` /
  `ctx.trajectory_recorder(name)` expose the run copy.
- At snapshot time, non-empty recorders become immutable
  `SimulationResult.trajectories`. An empty declared trajectory recorder is
  omitted from the result (existing `Trajectory` objects require at least one
  point).
- Existing ad-hoc `ctx.observe(name, value, at_time=...)` remains available for
  undeclared trajectories. Declared recorder names and ad-hoc trajectory names
  share the result trajectory namespace; recording both with the same name in
  one run raises a `ResultError`.

## Named tabular recorders

A :class:`gliderx.kernel.TableRecorder` records rows with a fixed column schema.
Declare it with `model.add_table_recorder(name, columns, description="")` or
attach a prebuilt recorder with `model.add_recorder(recorder)`:

```python
model.add_table_recorder("completions", ("time", "wait"), description="Exited jobs")


def on_exit(ctx, job):
    ctx.record_row("completions", time=ctx.now, wait=job.wait)
    # Equivalent sequence form:
    ctx.record_row("completions", [ctx.now, job.wait])
```

- Every recorded row must match the declared schema exactly: a mapping with all
  columns (no missing/unknown keys) or an ordered sequence of the right length.
  Cell values are scalar metric values (`float`, `int`, `bool`, `str`, or
  `None`; finite floats only). Keyword arguments to `ctx.record_row` are
  shorthand for a mapping and cannot be combined with `values`.
- Each run uses a fresh zero-row copy; model definitions remain untouched.
  Declared table recorders appear in `SimulationResult.tables` even when empty,
  preserving column metadata for exports.
- Frequency tables attached with `model.add_table(FrequencyTable(...))` are
  also exported into `SimulationResult.tables` with one row per class and
  columns `kind`, `index`, `low`, `high`, `count`, and `relative_frequency`.
  Table names share one model namespace across frequency tables, table
  recorders, and trajectory recorders; duplicate names are rejected.

## Structured results and text reports

`SimulationResult` now contains immutable `metrics`, `trajectories`, `tables`,
and `metadata`. `ResultTable(name, columns, rows, description="")` stores
ordered columns and scalar rows and provides:

- `to_records()` — rows as `column -> value` mappings;
- `to_dict()` — JSON-compatible `name`/`description`/`columns`/`rows` mapping;
- `to_csv()` / `ResultTable.from_csv(name, text, description="")` — CSV
  round-trip with numeric/boolean/null type inference;
- `format_text()` — aligned plain-text grid without performing I/O.

`SimulationResult.table(name)` looks up a structured table.
`SimulationResult.to_dict()` includes a `tables` mapping alongside `metrics`,
`trajectories`, and `metadata`; `to_json()` / `from_json()` and
`from_dict()` round-trip the complete result as pure string/data operations
without file or console I/O.

`SimulationResult.format_text(title=None, include_metrics=True,
include_tables=True, include_trajectories=True, include_metadata=True)` renders
a deterministic report with sections in the order Metrics, Tables, Trajectories,
Metadata. Tables are rendered from their structured rows, not from formatted
console strings. No kernel code calls `print` or writes files.

`gliderx.reporting` provides the optional I/O and rendering helpers:

- `render_report(result, ...)` / `write_report_text(result, path, ...)`;
- `export_result_json(result, path=None, indent=2)` /
  `load_result_json(path)` — complete result JSON round-trip;
- `export_table_csv(table, path=None)` / `load_table_csv(path, name=None,
  description="")` — table CSV round-trip;
- `export_trajectory_csv(trajectory, path=None)` /
  `load_trajectory_csv(path, name=None, unit=None, description="")` —
  `time,value` trajectory CSV round-trip;
- `export_result_tables_csv(result, directory)` and
  `export_result_trajectories_csv(result, directory)` — write every named table
  or trajectory to `<directory>/<name>.csv`.

CSV cells use canonical plain text: integers/floats via decimal/repr, booleans
as `true`/`false`, and `None` as an empty field. CSV import infers integers,
finite floats, booleans, `None`, and otherwise strings; JSON preserves exact
scalar types. Metadata such as table descriptions and trajectory units is not
stored in CSV headers; pass it explicitly when loading CSV if needed.

For replication-level tidy tables, aligned trajectories, and metadata-preserving
JSON/typed-CSV/Parquet exports, use `gliderx.result_store.ResultStore` and the
`export_result_store_*` / `load_result_store_*` helpers in
`gliderx.reporting`; see
[Metric catalogue and result store](metrics-result-store.md).

## Scenario input definitions

`ScenarioInput(name, default, value_type=None, constraint=None,
description="")` replaces legacy `INTI` prompts with immutable validated model
inputs:

```python
model.add_input(
    "mean_interarrival", 4.0, constraint=gx.Positive(), description="Mean interarrival time"
)
model.add_input("service_label", "standard")
model.add_input(gx.ScenarioInput("capacity", 1, constraint=gx.Positive()))

result = model.run(seed=42, until=1000.0, inputs={"mean_interarrival": 5.0})
```

- Value types are `real`, `integer`, `boolean`, and `string` (or `float`,
  `int`, `bool`, `str`). When `value_type` is omitted it is inferred from the
  default; defaults and overrides are normalized and validated at construction
  and before each run.
- `constraint` accepts a `FieldConstraint` such as `gx.Finite()`,
  `gx.Positive()`, `gx.PositiveInt()`, `gx.NonNegative()`, `gx.Probability()`,
  or a custom subclass; constraints run after type validation on both defaults
  and overrides.
- `model.inputs`, `model.input(name)`, and `model.resolve_inputs(overrides)`
  inspect/resolve definitions. `Model.run(..., inputs=...)` and
  `Model.session(..., inputs=...)` validate overrides (unknown or invalid
  inputs raise `AuthoringError` before callbacks execute) and record resolved
  values in result metadata under `input.<name>`.
- In callbacks, `ctx.input(name)` returns one resolved value and `ctx.inputs`
  returns a copy of all resolved values. `ScenarioInput.parse_text(text)` and
  the CLI `--input NAME=VALUE` option (repeatable) parse textual overrides for
  real/integer/boolean/string inputs.
- Scenario inputs are immutable run configuration; they do not replace Python
  variables or mutate globals during execution.

## Legacy replacement patterns

| Legacy construct | GLIDER-X replacement |
|---|---|
| `GRAPH(0, final_time, ...; TIME: ..., expr: name, ...)` | Declare `model.add_trajectory("name", unit=...)` and call `ctx.sample("name", expr)` in periodic or event hooks (or with an explicit `at_time`). Read `result.trajectory("name")` or export CSV/JSON and plot with external tools. |
| `FILE(file_name, expressions /formats/)` | Declare `model.add_table_recorder("table_name", columns)` and call `ctx.record_row(...)` on each event; export with `export_result_tables_csv` or `export_table_csv`. Use `export_trajectory_csv` for two-column time series. |
| `OUTG variable: file: format: title` | Use `ctx.set_metric(name, value, unit=..., description=...)` for scalar report values or a named table/trajectory for indexed data; render with `render_report`/`write_report_text`. No formatted console output from model logic. |
| `REPORT ... ENDREPORT` / `WRITE(LN)` | Produce immutable result data during the run, then render a deterministic text report with `SimulationResult.format_text` / `render_report` / `write_report_text`; structured tables and JSON are available without writing inside callbacks. |
| `INTI variable: format: title` / `INTI curve` | Declare `model.add_input(...)` definitions with defaults/constraints/descriptions; override with `model.run(inputs={...})`, `session(..., inputs={...})`, or repeated CLI `--input NAME=VALUE`. No interactive prompt replaces model state implicitly. |
| `TABLES`/`TAB` histogram output | Keep `FrequencyTable`/`ctx.tabulate`; inspect `ctx.frequency_table(name).to_dict()` or `result.table(name)` and export CSV/JSON. |

Worked migrations are available for
[Example 2: Bureaucratic System](../examples/bureaucratic-system.md),
[Example 3: Graphing the Values of a Queue](../examples/queue-graph.md), and
[Example 5: Filing the Values of a Queue](../examples/queue-file.md):

- Example 2 uses `exit_records` and `gate_events` `TableRecorder`s to replace
  console exit logging and gate-state reporting; result tables expose each
  person's type, time in system, rejection flag, and gate open/close schedule.
- Example 3 (`GRAPH`) becomes named `TrajectoryRecorder`s sampled by an
  Autonomous observer scheduled with zero delay from arrival and exit hooks,
  with `queue.length`, constant `queue.mean_reference`, and rolling
  `queue.statistical_mean` trajectories exported as CSV/JSON.
- Example 5 (`FILE`) becomes a `TableRecorder` with `("time", "queue_length")`
  columns and a structured `queue_samples` result table exported with
  `export_result_tables_csv` or `--export-csv`.
- Example 1's `INTI` values become scenario parameters; models can also declare
  `ScenarioInput` definitions passed through `inputs=` or repeated CLI
  `--input NAME=VALUE` flags.
