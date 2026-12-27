# Example 3: Graphing the Values of a Queue

This example migrates the legacy GRAPH-based queue visualization to named
trajectory recorders, an Autonomous event-triggered sampler, and structured
outputs. It is the smallest end-to-end test of GLIDER-X trajectory recording
and queue-reference reporting.

## GLIDER origin

The original model is preserved in
[`legacy/glider/glider_examples/GLIDERexamples.html`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/GLIDERexamples.html)
(Example 3) with the reference screenshot
[`legacy/glider/glider_examples/OutputExe3.jpg`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/OutputExe3.jpg).

![Legacy GLIDER Example 3 output screenshot](https://raw.githubusercontent.com/qu4nt/glider-x/main/legacy/glider/glider_examples/OutputExe3.jpg)

The legacy description: clients arrive at a cashier with exponential
interarrival times of mean `MarrT = 4`, and the cash operation takes an
exponential time of mean `MeCashT = 3.8`. The example says the theoretical mean
queue length is `1 / (1 - 3.8/4) = 20`. An Autonomous node `Gra` is activated at
every arrival and exit and executes `GRAPH` to draw the waiting queue
`LL(EL_Teller)` together with the constant `20` mean reference line over
`TSIM = 50000` time units.

Key legacy declarations:

```text
Arrivals (I) :: IT:=EXPO(MarrT); ACT(Gra,0);
Teller   (R) :: STAY:=EXPO(MeCashT,2);
Exit     (E) :: ACT(Gra,0);
Gra      (A) :: GRAPH(0,50000,BLACK; TIME:6:0,WHITE;
                     LL(EL_Teller):6:0,Queue,0,100,GREEN;
                     20:6:0,Mean,0,100,RED);
INIT TSIM:=50000; ACT(Arrivals,0); MarrT:=4; MeCashT:=3.8;
```

## GLIDER-X model

The runnable implementation is
[`examples/queue_graph.py`](https://github.com/qu4nt/glider-x/blob/main/examples/queue_graph.py).

```mermaid
flowchart LR
    A["arrivals (Input)"] -->|Client| T["teller (Resource, capacity 1)"]
    T -->|Client| E["exit (Exit)"]
    A -.->|"schedule_after(0, graph)"| G["graph (Autonomous sampler)"]
    E -.->|"schedule_after(0, graph)"| G
    R["result (Autonomous, time=50000)"] -.->|"report time + ENDSIMUL"| A
```

- `arrivals` uses the Input default behavior with an exponential
  `Distribution` and an `on_arrival` hook that schedules the `graph` sampler
  with zero delay (`ctx.schedule_after(0.0, sampler)`), the GLIDER-X equivalent
  of `ACT(Gra,0)`.
- `teller` is a capacity-1 Resource with exponential service from its own
  node-keyed random stream. Legacy `EXPO(MeCashT,2)` selects stream 2; GLIDER-X
  uses keyed streams (`arrivals` and `teller`), so the two processes remain
  independent and reproducible without numbered streams.
- `exit` triggers the same zero-delay sampler in its `on_receive` hook.
- `graph` is an Autonomous node whose activation hook is the event-triggered
  sampler. Because zero-delay events run after the arrival or exit has updated
  `EL_teller`, it records the post-event waiting queue length
  `ctx.queue_length(teller)` at the same simulation timestamp, matching the
  legacy `LL(EL_Teller)` samples.
- `result` is the default Autonomous report/stop node at the horizon. Like
  Example 1, it records `result.reported_at` and ends the run, so
  `glider-x run examples/queue_graph.py` stops at `50000` without `--until`.

### Scenario parameters

`QueueGraphParameters` preserves the legacy `INIT` values and validates a stable
queue (`mean_interarrival > mean_service`):

| Field | Default | Legacy equivalent |
|---|---|---|
| `mean_interarrival` | `4.0` | `MarrT` |
| `mean_service` | `3.8` | `MeCashT` |
| `horizon` | `50000.0` | `TSIM` |
| `traffic_intensity` (property) | `0.95` | `3.8 / 4` |
| `theoretical_mean` (property) | `20.0` | `1 / (1 - 3.8/4)` reference line |

`build_model(parameters)` creates a reusable model;
`run_example(parameters, seed=42)` builds and runs it.

## Recorded trajectories and mean outputs

The example declares three named trajectory recorders:

| Trajectory | Meaning |
|---|---|
| `queue.length` | Waiting queue length `LL(EL_teller)` sampled at arrival and exit events. |
| `queue.mean_reference` | Constant theoretical reference mean sampled at the same event times, equivalent to the legacy plotted `Mean` red line (`20` by default). |
| `queue.statistical_mean` | Cumulative time-weighted statistical mean queue length (`MEDL`, `ctx.list_statistics("EL_teller").length_mean`) sampled after each post-zero event; this is the rolling/statistical mean output for comparing the simulated queue against the reference line. |

The resolved theoretical reference is also stored as the scalar metric
`queue.reference_mean`. Standard kernel observers provide
`queue.EL_teller.length.mean`, `queue.EL_teller.length.peak`,
`queue.EL_teller.length.final`, `queue.IL_teller.*`,
`exit.exit.sojourn.*`, `resource.teller.utilisation.*`, `result.reported_at`,
and `simulation.end_time`.

The trajectory values change only at documented arrival/exit events: the model
schedules the sampler only from those hooks, and tests verify that every sample
timestamp and every queue-length change timestamp belongs to the recorded event
timestamps.

## How to run

From the repository root:

```bash
uv run glider-x validate examples/queue_graph.py
uv run glider-x run examples/queue_graph.py --seed 42
uv run glider-x run examples/queue_graph.py --seed 42 --until 5000 --json
uv run glider-x run examples/queue_graph.py --seed 42 --export-csv exports/example3
```

Without `--until`, the run stops at the Result node at time `50000`. A shorter
`--until` horizon stops earlier and omits `result.reported_at`, while a longer
horizon still stops at the model's Result node. `--export-csv` writes
`trajectories/queue.length.csv`, `trajectories/queue.mean_reference.csv`, and
`trajectories/queue.statistical_mean.csv` alongside the text/JSON result.

From Python:

```python
from examples.queue_graph import QueueGraphParameters, build_model, run_example

result = run_example(seed=42)
queue = result.trajectory("queue.length")
reference = result.trajectory("queue.mean_reference")
rolling = result.trajectory("queue.statistical_mean")
print(result.value("queue.EL_teller.length.mean"), result.value("queue.reference_mean"))

shorter = build_model(QueueGraphParameters(horizon=5000.0)).run(seed=42, until=5000.0)
```

## Reported seed-42 regression

For the default parameters and `seed=42`, the deterministic run reports:

```text
arrivals.generated               = 12620
exit.exit.count                  = 12593
queue.EL_teller.length.final     = 26
queue.IL_teller.length.final     = 1
queue.EL_teller.length.peak      = 71
queue.EL_teller.length.mean      = 15.5576 (approx.)
queue.reference_mean             = 20.0 (approx.)
queue.length samples             = 25213
result.reported_at               = 50000.0
```

The conservation invariant holds:
`12620 generated = 12593 exited + 26 waiting + 1 in service`.
The rolling statistical mean trajectory ends near the time-weighted queue mean
(`~15.56`), while the reference line remains constant at the legacy theoretical
mean (`~20.0`); the difference reflects finite-horizon stochastic variation in
this high-load (`rho = 0.95`) queue.

### Comparison with the legacy screenshot

`OutputExe3.jpg` is a visual reference, not a machine-readable golden output.
It shows the green fluctuating queue length and the red constant mean line at
20; the legacy screenshot header displays a 5000-time-unit run while the
preserved source declares `TSIM:=50000`. GLIDER-X preserves the source
parameter default `50000` and supports shorter `--until` runs for teaching. As
with Example 1, GLIDER-X does not reproduce the legacy random generator or
screenshot integers; acceptance checks compare qualitative trajectory
behaviour, event-time invariants, seeded reproducibility, and queue statistics.

## GLIDER-to-GLIDER-X replacements

| Legacy GLIDER | GLIDER-X replacement |
|---|---|
| `Arrivals (I) :: IT:=EXPO(MarrT); ACT(Gra,0);` | Declarative `gx.Input` with exponential `Distribution`; `on_arrival` calls `ctx.schedule_after(0.0, sampler)`. |
| `Teller (R) :: STAY:=EXPO(MeCashT,2);` | `gx.Resource` with exponential `service_time`; node-keyed `teller` stream replaces numbered stream 2. |
| `Exit (E) :: ACT(Gra,0);` | `gx.Exit(on_receive=...)` schedules the same zero-delay sampler. |
| `Gra (A) :: GRAPH(..., LL(EL_Teller), 20, ...)` | Autonomous `graph` sampler calls `ctx.sample` on `TrajectoryRecorder`s `queue.length`, `queue.mean_reference`, and `queue.statistical_mean`. |
| `TIME` curve / interactive graphics window | Structured trajectories exported to CSV/JSON with `--export-csv` or `export_trajectory_csv`; plot with external tools. |
| `20` plotted `Mean` line | `queue.mean_reference` trajectory and `queue.reference_mean` metric from `QueueGraphParameters.theoretical_mean`; observed `queue.EL_teller.length.mean` and `queue.statistical_mean` provide statistics. |
| `INIT`/`TSIM` and `ENDSIMUL` | `QueueGraphParameters` plus an Autonomous `result` node at `horizon` recording `result.reported_at` and stopping the run. |
| `STATISTICS ALLNODES` | Automatic kernel observers attached by `Model` (`queue.*`, `resource.*`, `exit.*`, `simulation.end_time`). |

## Acceptance evidence

Tests live in
[`tests/authoring/test_queue_examples.py`](https://github.com/qu4nt/glider-x/blob/main/tests/authoring/test_queue_examples.py)
and verify:

- Legacy default parameters, validation of an unstable queue, traffic
  intensity, and theoretical reference mean.
- Seeded regression counts, conservation, queue peak/mean bounds, reference
  trajectory constancy, and rolling statistical-mean agreement with the
  time-weighted queue metric.
- Event-time invariants: all samples and queue-length changes occur only at
  arrival/exit event timestamps.
- Seeded reproducibility, different-seed variation, lower-load parameter
  sensitivity, trajectory CSV round-trip, result JSON round-trip, and CLI
  `validate` / `run` / `--export-csv` behavior.

## Intentional differences from the legacy program

- `GRAPH` and the DOS graphics window become immutable trajectory data and
  structured reports; no model callback prints or opens files.
- `ACT(Gra,0)` becomes a zero-delay scheduled activation of an Autonomous
  sampler, ensuring post-event queue samples at the same simulation time.
- Legacy `EXPO(...,2)` stream selection becomes node-keyed random streams.
- The plotted reference line is parameterized by the stable M/M/1 formula
  `1 / (1 - mean_service/mean_interarrival)` instead of a hardcoded `20`, while
  the default remains `20`.
- The cumulative time-weighted statistical mean trajectory is an additional
  teaching output; the legacy plot only displayed the instantaneous queue and
  constant reference line.
