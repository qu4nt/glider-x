# Example 5: Filing the Values of a Queue

This example migrates the legacy `FILE`-based queue data capture to a named
`TableRecorder`, an Autonomous event-triggered sampler, and a structured result
table suitable for plotting and CSV/JSON export. It complements
[Example 3: Graphing the Values of a Queue](queue-graph.md).

## GLIDER origin

The original model is preserved in
[`legacy/glider/glider_examples/GLIDERexamples.html`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/GLIDERexamples.html)
(Example 5). No screenshot is available for Example 5 in the legacy archive;
the documented behaviour is the reference.

The legacy description: the model is similar to Example 3, but the waiting
queue length is stored in `RL := LL(EL_TAQ)` and written to a text file `ARCOL`
with `TIME:5:1, RL:5:1` at arrival and exit events. The file can then be used
with the legacy GRAPHIC menu option. Parameters are `MarrT = 4`, `MserT = 3.8`,
and `TSIM = 300`.

Key legacy declarations:

```text
Arrivals (I) :: IT:=EXPO(MarrT);
                RL:=LL(EL_TAQ); FILE(Arc,TIME:5:1,RL:5:1);
Teller   (R) :: STAY:=EXPO(MserT,2);
Exit     (E) :: RL:=LL(EL_TAQ); FILE(Arc,TIME:5:1,RL:5:1);
INIT TSIM:=300; ACT(Arrivals,0); Arc:='ARCOL'; MarrT:=4; MserT:=3.8;
```

## GLIDER-X model

The runnable implementation is
[`examples/queue_file.py`](https://github.com/qu4nt/glider-x/blob/main/examples/queue_file.py).

```mermaid
flowchart LR
    A["arrivals (Input)"] -->|Client| T["teller (Resource, capacity 1)"]
    T -->|Client| E["exit (Exit)"]
    A -.->|"schedule_after(0, sampler)"| S["sampler (Autonomous)"]
    E -.->|"schedule_after(0, sampler)"| S
    S -.->|"record_row"| Q["queue_samples (TableRecorder)"]
    R["result (Autonomous, time=300)"] -.->|"report time + ENDSIMUL"| A
```

- `queue_samples` is a named `TableRecorder` with columns
  `("time", "queue_length")`. The legacy list name `EL_TAQ` maps to the
  Resource entry list `EL_teller`.
- `arrivals` uses the Input default behavior with an exponential
  `Distribution`; its `on_arrival` hook schedules the `sampler` with zero delay
  (`ctx.schedule_after(0.0, sampler)`), mirroring the legacy inline `FILE` call
  after the queue observation.
- `teller` is a capacity-1 Resource with exponential service from its node-keyed
  `teller` stream (legacy stream 2).
- `exit` schedules the same zero-delay sampler in its `on_receive` hook.
- The Autonomous `sampler` records one row per activation with
  `ctx.record_row(samples, time=ctx.now, queue_length=ctx.queue_length(teller))`.
  Because zero-delay events run after the arrival/exit update `EL_teller`, the
  row captures the post-event queue length at the event timestamp.
- `result` is the default Autonomous report/stop node at `horizon = 300`,
  recording `result.reported_at` and ending the run even when the CLI receives
  no `--until` option.

### Scenario parameters

`QueueFileParameters` preserves the legacy `INIT` values:

| Field | Default | Legacy equivalent |
|---|---|---|
| `mean_interarrival` | `4.0` | `MarrT` |
| `mean_service` | `3.8` | `MserT` |
| `horizon` | `300.0` | `TSIM` |

`build_model(parameters)` creates a reusable model;
`run_example(parameters, seed=42)` builds and runs it. Each run gets a fresh
zero-row recorder copy, and the immutable result contains the populated
`queue_samples` `ResultTable`.

## Recorded table and exports

The result table has columns `time` and `queue_length`, one row per arrival or
exit event. The model does not write files inside callbacks; export the
completed result outside the run:

```python
from gliderx import export_result_tables_csv, export_table_csv
from examples.queue_file import QueueFileParameters, build_model

result = build_model(QueueFileParameters()).run(seed=42, until=300.0)
table = result.table("queue_samples")
assert table is not None
csv_text = export_table_csv(table)  # "time,queue_length\n..."
paths = export_result_tables_csv(result, "exports/example5")
```

From the repository root, the CLI writes the table under
`exports/example5/tables/queue_samples.csv`:

```bash
uv run glider-x validate examples/queue_file.py
uv run glider-x run examples/queue_file.py --seed 42
uv run glider-x run examples/queue_file.py --seed 42 --json
uv run glider-x run examples/queue_file.py --seed 42 --export-csv exports/example5
```

The CSV has a normal header row and canonical numeric fields rather than the
legacy fixed-width text format with its `#` header terminator. Load it back with
`load_table_csv` (supplying the table name/description explicitly, since CSV
headers do not store metadata), or plot the `time`/`queue_length` columns with
external tools.

Standard kernel observers also report `arrivals.generated`, `exit.exit.count`,
`queue.EL_teller.length.mean`, `queue.EL_teller.length.peak`,
`queue.EL_teller.length.final`, `queue.IL_teller.*`, `exit.exit.sojourn.*`,
`result.reported_at`, and `simulation.end_time`.

## Reported seed-42 regression

For the default parameters and `seed=42`, the deterministic run reports:

```text
arrivals.generated               = 72
exit.exit.count                  = 71
queue.EL_teller.length.final     = 0
queue.IL_teller.length.final     = 1
queue.EL_teller.length.peak      = 10
queue.EL_teller.length.mean      = 3.0099 (approx.)
queue_samples rows               = 143
result.reported_at               = 300.0
```

The sample table has `72 arrivals + 71 exits = 143` rows, and the conservation
invariant holds: `72 generated = 71 exited + 0 waiting + 1 in service`.
The first sample is `(0.0, 0.0)`; the last sampled event occurs at about
`298.91` because the queue is empty while the final client is in service at the
horizon.

## GLIDER-to-GLIDER-X replacements

| Legacy GLIDER | GLIDER-X replacement |
|---|---|
| `Arrivals (I) :: IT:=EXPO(MarrT); RL:=LL(EL_TAQ); FILE(Arc,TIME:5:1,RL:5:1);` | Declarative `gx.Input` with exponential `Distribution`; `on_arrival` schedules a zero-delay Autonomous sampler that calls `ctx.record_row` on `queue_samples` with `time` and `queue_length` columns. |
| `Teller (R) :: STAY:=EXPO(MserT,2);` | `gx.Resource` with exponential `service_time`; node-keyed `teller` stream replaces numbered stream 2. |
| `Exit (E) :: RL:=LL(EL_TAQ); FILE(Arc,...);` | `gx.Exit(on_receive=...)` schedules the same sampler; `EL_TAQ` maps to `EL_teller`. |
| `FILE(Arc,TIME:5:1,RL:5:1);` | `model.add_table_recorder("queue_samples", ("time", "queue_length"))`; export with `--export-csv`, `export_table_csv`, or `export_result_tables_csv`; no model file I/O. |
| Legacy fixed-width text format with `#` heading | Structured `ResultTable` with exact scalar values, aligned text report, CSV, and JSON representations. |
| `Arc:='ARCOL'` file name and `TSIM:=300` | Result table name `queue_samples`, `QueueFileParameters.horizon = 300.0`, and an Autonomous `result` node for `ENDSIMUL`. |
| `STATISTICS ALLNODES` | Automatic kernel observers attached by `Model` (`queue.*`, `resource.*`, `exit.*`, `simulation.end_time`). |

## Acceptance evidence

Tests live in
[`tests/authoring/test_queue_examples.py`](https://github.com/qu4nt/glider-x/blob/main/tests/authoring/test_queue_examples.py)
and verify:

- Legacy parameter defaults and positive/finiteness validation.
- Seeded regression counts, conservation, queue statistics, table schema, row
  count, and non-negative queue values.
- Sample timestamps and queue-length changes occur only at documented
  arrival/exit events.
- Seeded reproducibility, different-seed variation, lower-load parameter
  sensitivity, table CSV round-trip, result JSON round-trip, and CLI
  `validate` / `run` / `--export-csv` behavior.

## Intentional differences from the legacy program

- `FILE` writes become a result table populated through a recorder; no callback
  opens or writes a file. CSV/JSON export is an explicit post-run operation.
- `EXPO(...,2)` stream selection becomes node-keyed random streams.
- Inline `FILE` calls become zero-delay Autonomous sampler activations so the
  sample timestamp and post-event queue length are explicit and testable.
- Legacy fixed-width formatting (`TIME:5:1, RL:5:1`) and the `#` file header
  become exact scalar cells in a structured table with a standard CSV header.
- The legacy GRAPHIC menu option becomes a separate external plotting step over
  CSV/JSON; GLIDER-X does not embed a graphics window.
