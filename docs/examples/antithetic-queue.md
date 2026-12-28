# Example 17: Normal and Antithetic Queue

This example migrates the legacy paired-teller experiment that runs a normal
queue and an antithetic queue simultaneously, records both waiting-queue
trajectories plus their combined mean, and clears automatic statistics after a
warm-up period. It exercises paired keyed antithetic streams, `TRIA` inverse-CDF
sampling, zero-delay event-triggered sampling, trajectory recording,
`CLRSTAT`-equivalent statistics reset, and post-warm-up summary metrics.

## GLIDER origin

The original model is preserved in
[`legacy/glider/glider_examples/GLIDERexamples.html`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/GLIDERexamples.html)
(Example 17) with the reference screenshot
[`legacy/glider/glider_examples/OutputExe17.jpg`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/OutputExe17.jpg).

![Legacy GLIDER Example 17 output screenshot](https://raw.githubusercontent.com/qu4nt/glider-x/main/legacy/glider/glider_examples/OutputExe17.jpg)

The legacy description: clients arrive to a teller with interarrival times
drawn from a triangular distribution `TRIA(2,4,6)` and receive a fixed service
time `TAT = 3.99`. Normal and antithetic experiments run simultaneously to
compare their graphs; the antithetic experiment uses the normal seed with the
reverse sign (`RN[1]:=111111`, `RN[2]:=-111111`). The mean length of both queues
is computed and plotted because it should have lower variance. A statistics
clear at `TIME = 6000` removes the initial transient, and the run ends at
`TSIM = 12000`.

Key legacy declarations:

```text
(* NORMAL      RN[1]:=111111 *)
ENT (I)  :: IT:=TRIA(2,4,6,1); ACT(GRA,0);
TEL (R)  :: STAY:=TAT;
EXT (E)  :: ACT(GRA,0);

(* ANTITHETICO RN[2]:=-111111 *)
ENTA (I) :: IT:=TRIA(2,4,6,2); ACT(GRA,0);
TELA (R) :: STAY:=TAT;
EXTA (E) :: ACT(GRA,0);

GRA (A)  :: RLN:=LL(EL_TEL); RLA:=LL(EL_TELA);
            RLM:=0.5*(RLN+RLA);
            GRAPH(0,12000,BLACK; TIME:6:0,WHITE;
                  RLT:6:0,QUENO,0,20,GREEN;
                  RLA:6:0,QUEAN,0,20,RED;
                  RLM:6:0,QUEAM,0,20,YELLOW);

ELIMTRA (A) :: CLRSTAT;

INIT TSIM:=12000.0; ACT(ENT,0); ACT(ENTA,0);
     ACT(ELIMTRA,6000);
     RN[1]:=111111; RN[2]:=-111111;
     RLN:=0.0; RLA:=0.0; TAT:=3.99;
     STATISTICS ENT,ENTA,TEL,TELA,EXT,EXTA,RLN,RLA,RLM;
```

## GLIDER-X model

The runnable implementation is
[`examples/antithetic_queue.py`](https://github.com/qu4nt/glider-x/blob/main/examples/antithetic_queue.py).

```mermaid
flowchart LR
    ENT["ent (Input, normal)"] -->|"Client"| TEL["tel (Resource, capacity 1, fixed 3.99)"]
    TEL -->|"Client"| EXT["ext (Exit)"]
    ENTA["enta (Input, antithetic)"] -->|"Client"| TELA["tela (Resource, capacity 1, fixed 3.99)"]
    TELA -->|"Client"| EXTA["exta (Exit)"]
    ENT -.->|"schedule_after(0, gra)"| GRA["gra (Autonomous sampler)"]
    ENTA -.->|"schedule_after(0, gra)"| GRA
    EXT -.->|"schedule_after(0, gra)"| GRA
    EXTA -.->|"schedule_after(0, gra)"| GRA
    GRA -.->|"trajectories: normal / antithetic / combined"| RES["result (Autonomous, 12000)"]
    ELIM["elimtra (Autonomous, 6000)"] -.->|"record warm-up state + clear_statistics"| RES
```

- `Client` is a fieldless typed message, matching the legacy client with only
  system metadata.
- `ent` and `enta` are hook-mode `gx.Input` nodes replacing `ENT`/`ENTA`. Each
  activation draws one `TRIA(2,4,6)` interarrival from the shared keyed stream
  `antithetic_queue.interarrival`, creates a `Client`, increments its own
  `<node>.generated` counter, sends the client to its teller, schedules `gra`
  with zero delay (`ctx.schedule_after(0.0, gra)`, legacy `ACT(GRA,0)`), and
  reschedules itself after the drawn interarrival. `ent` uses the normal stream
  view; `enta` uses `antithetic=True` on the same key.
- `tel` and `tela` are capacity-1 `gx.Resource` nodes with the same fixed
  `service_time` (`3.99` by default), replacing `TEL`/`TELA` with `STAY:=TAT`.
- `ext` and `exta` are `gx.Exit` nodes whose `on_receive` hook schedules `gra`
  with zero delay, replacing `ACT(GRA,0)` in `EXT`/`EXTA`.
- `gra` is an `Autonomous` node that samples the live waiting queue lengths
  `ctx.queue_length("tel")` (`LL(EL_TEL)`) and
  `ctx.queue_length("tela")` (`LL(EL_TELA)`) and their average
  `0.5 * (RLN + RLA)` into the named trajectory recorders
  `normal_queue_length`, `antithetic_queue_length`, and
  `combined_mean_queue_length`. Because `GRA` activations are scheduled as
  zero-delay events, samples observe the post-arrival/post-exit queue state.
- `elimtra` is an `Autonomous` node activated at `warmup_time` (`6000` by
  default when `warmup_time < horizon`). It records the queue state and clearing
  time as metrics, then calls `ctx.clear_statistics()`, the GLIDER-X equivalent
  of `CLRSTAT`.
- `result` is an `Autonomous` node activated at `horizon` (`12000`) with
  priority `1`. It computes time-weighted summary statistics of the combined
  mean trajectory over the post-warm-up window, records
  `result.reported_at`, and calls `ctx.end_simulation()`. It also uses
  `TimeWeightedStats` from the kernel for the combined series; individual queue
  metrics come from the kernel queue observers reset at warm-up.

### Scenario parameters

`AntitheticQueueParameters` replaces the legacy `INIT` values and exposes the
common fixed service time and triangular arrival parameters:

| Field | Default | Legacy equivalent |
|---|---|---|
| `horizon` | `12000.0` | `TSIM:=12000.0` / `ACT(ENT,0)`, `ACT(ENTA,0)` run end |
| `warmup_time` | `6000.0` | `ACT(ELIMTRA,6000)` warm-up clearing time |
| `service_time` | `3.99` | `TAT:=3.99` fixed service for both tellers |
| `arrival_min` | `2.0` | `TRIA(2,4,6)` lower bound |
| `arrival_mode` | `4.0` | `TRIA(2,4,6)` mode |
| `arrival_max` | `6.0` | `TRIA(2,4,6)` upper bound |

All numeric fields use declarative `typing.Annotated` constraints
(`gx.Positive`, `gx.NonNegative`) and the triangular ordering
`arrival_min <= arrival_mode <= arrival_max` is validated before a model is
built. `build_model(parameters)` creates a reusable model;
`run_example(parameters, seed=42)` builds and runs it with `until=horizon`.
Warm-up clearing is scheduled only when `warmup_time < horizon`; if it is equal
to or beyond `horizon`, the run completes without clearing and the summary
window begins at time `0`.

### Antithetic stream-pair representation

GLIDER-X replaces legacy numbered global streams and the negative-seed
convention with one keyed stream and two views:

| Legacy | GLIDER-X |
|---|---|
| `RN[1]:=111111` normal stream | `ctx.streams.stream("antithetic_queue.interarrival")` with root seed from `--seed` |
| `RN[2]:=-111111` reversed-sign antithetic stream | `ctx.streams.stream("antithetic_queue.interarrival", antithetic=True)` using the same key and derived seed sequence |

Both views share the same derived PCG64 seed sequence, and the antithetic view
replaces each uniform primitive `u` by `1 - u` before the inverse-CDF transform.
`TRIA(2,4,6)` is symmetric, so each paired normal/antithetic draw sums to `8.0`
(`arrival_min + arrival_max`) while preserving the marginal triangular
distribution. The streams are independent of other keys and of creation order.
Legacy `RN[1]:=111111` maps to running with `--seed 111111` / `seed=111111` (the
default example seed is `42`); GLIDER-X does not reproduce the legacy random
sequence.

Pairing holds while both streams consume the same number of draws in the same
order. Each system draws one interarrival at each activation, and the two
systems can differ by a final unpaired activation when one stream's next
arrival falls past the horizon. The stream-pair representation is the subject
of the human review checkpoint below.

### Warm-up statistics reset semantics

At `warmup_time`, `elimtra` records:

- `statistics.cleared_at` — simulation time of the clear;
- `warmup.normal_queue_length` — `LL(EL_tel)` at that instant;
- `warmup.antithetic_queue_length` — `LL(EL_tela)` at that instant;
- `warmup.combined_mean_queue_length` — their average.

It then calls `ctx.clear_statistics()`, which resets:

- every automatic `QueueStats` tracker (waiting and in-service lists) to start a
  new time-weighted window at the clear time, preserving current list contents
  and message wait entry times;
- every `ResourceStats` tracker (admission/departure counters and time-weighted
  utilisation window), preserving current capacity, in-use allocations, and
  active allocations;
- every `ExitStats` tracker (exit count and sojourn sample window).

It does **not** change simulation state: queues and their messages, in-service
allocations, scheduled events, random stream positions, `ent.generated` /
`enta.generated` counters, result metrics, or any trajectory recorder are
preserved. In particular, the trajectories still cover the entire run from `0`
to the horizon; only automatic statistics and the combined summary metrics use
the post-warm-up window. `clear_statistics` is also called at time `0` safely
when `warmup_time = 0`. The reset semantics are the second subject of the
human review checkpoint.

### Human review checkpoint

The maintainer review for Issue #28 must confirm:

1. **Stream-pair representation:** the two legacy numbered streams
   (`RN[1]:=111111` and reverse-sign `RN[2]:=-111111`) are represented by the
   normal and `antithetic=True` views of the single keyed stream
   `antithetic_queue.interarrival`, sharing one derived PCG64 seed sequence and
   complementing uniform primitives (`1 - u`); `--seed`/`seed=` selects the
   run seed, with `--seed 111111` as the legacy-seed mapping. Exact legacy
   random paths are intentionally not reproduced.
2. **Reset semantics:** `elimtra` at `warmup_time` (default `6000`) calls
   `ctx.clear_statistics()` while preserving queues, messages, in-service
   allocations, scheduled events, random streams, full-run trajectories, and
   `ent.generated`/`enta.generated`. Automatic queue/resource/exit metrics and
   `combined_mean_queue_length.*` start their window at the clear time;
   `warmup.*` and `statistics.cleared_at` expose the reset boundary, with
   `warmup_time=0` clearing at the origin and `warmup_time >= horizon` safely
   skipping clearing.

## Structured outputs

The model declares three full-run trajectories (all with unit `clients`):

| Trajectory | Meaning |
|---|---|
| `normal_queue_length` | Normal waiting queue `LL(EL_tel)` sampled after each arrival and exit (legacy `RLN`/graph normal series). |
| `antithetic_queue_length` | Antithetic waiting queue `LL(EL_tela)` sampled at the same event times (legacy `RLA`). |
| `combined_mean_queue_length` | Average `0.5 * (normal + antithetic)` sampled at the same event times (legacy `RLM`). |

Samples occur only on arrivals and exits of either teller (zero-delay `GRA`
activations), so multiple samples at the same timestamp are possible at time 0
and when events coincide. The combined trajectory is the arithmetic mean of the
two queue trajectories point by point.

The `result` node publishes post-warm-up time-weighted summary metrics for the
combined trajectory:

| Metric | Meaning |
|---|---|
| `combined_mean_queue_length.mean` | Time-weighted mean of the combined queue mean after warm-up |
| `combined_mean_queue_length.variance` | Time-weighted variance after warm-up |
| `combined_mean_queue_length.std_dev` | Square root of the variance |
| `combined_mean_queue_length.min` / `.max` | Extrema of the combined queue mean after warm-up |
| `combined_mean_queue_length.final` | Last sampled combined mean at the horizon |
| `result.reported_at` | Time the `result` node ran (`12000.0` by default) |

Standard kernel metrics are also present. Because `clear_statistics` resets the
automatic observers at `warmup_time`, their values cover the post-warm-up window
(default `[6000, 12000]`):

- `ent.generated`, `enta.generated` — full-run arrivals (custom counters are not
  cleared);
- `queue.EL_tel.length.*`, `queue.EL_tela.length.*` — waiting queue mean,
  variance, standard deviation, min/max, final length, peak, entries/exits,
  empty time/fraction, wait statistics;
- `queue.IL_tel.*`, `queue.IL_tela.*`, `queue.EL_ext.*`, `queue.EL_exta.*` —
  in-service and exit-list statistics;
- `resource.tel.*`, `resource.tela.*` — capacity, admitted/departed, active,
  in-use and utilisation statistics;
- `exit.ext.*`, `exit.exta.*` — exit counts and sojourn samples after warm-up;
- `simulation.end_time`, `statistics.cleared_at`, `warmup.*`.

The full-run trajectory arrays are retained unchanged; users can recompute
full-run statistics or export the samples for plotting and scenario comparison.

## How to run

From the repository root:

```bash
uv run glider-x validate examples/antithetic_queue.py
uv run glider-x run examples/antithetic_queue.py --seed 42
uv run glider-x run examples/antithetic_queue.py --seed 42 --json
uv run glider-x run examples/antithetic_queue.py --seed 111111 --until 120 --json
uv run glider-x run examples/antithetic_queue.py --seed 42 --export-csv exports/example17
```

Without `--until`, the run stops at the `result` node at time `12000`.
`--until 120` stops before the result node and omits `result.reported_at` and
the combined summary metrics while still recording trajectories and statistics;
`--export-csv` writes `trajectories/normal_queue_length.csv`,
`trajectories/antithetic_queue_length.csv`, and
`trajectories/combined_mean_queue_length.csv` (no tables are declared).

From Python:

```python
from examples.antithetic_queue import AntitheticQueueParameters, build_model, run_example

result = run_example(seed=42)
print(result.value("combined_mean_queue_length.mean"))
print(result.value("combined_mean_queue_length.std_dev"))
normal = result.trajectory("normal_queue_length")
combined = result.trajectory("combined_mean_queue_length")

shorter = build_model(
    AntitheticQueueParameters(
        horizon=120.0,
        warmup_time=60.0,
        service_time=1.5,
        arrival_min=1.0,
        arrival_mode=2.0,
        arrival_max=3.0,
    )
).run(seed=42)
```

## Reported seed-42 regression

For the default parameters and `seed=42`, the deterministic 12000-time-unit run
reports:

```text
ent.generated                              = 3002
enta.generated                             = 2998
statistics.cleared_at                     = 6000.0
warmup.normal_queue_length                 = 1.0
warmup.antithetic_queue_length             = 4.0
warmup.combined_mean_queue_length          = 2.5
queue.EL_tel.length.mean                  = 4.0815 (approx.)
queue.EL_tel.length.std_dev               = 3.4593 (approx.)
queue.EL_tel.length.variance              = 11.9667 (approx.)
queue.EL_tel.length.min                   = 0.0
queue.EL_tel.length.max                   = 12.0
queue.EL_tel.length.final                 = 11
queue.EL_tela.length.mean                 = 6.3044 (approx.)
queue.EL_tela.length.std_dev              = 3.5812 (approx.)
queue.EL_tela.length.variance             = 12.8252 (approx.)
queue.EL_tela.length.min                  = 0.0
queue.EL_tela.length.max                  = 13.0
queue.EL_tela.length.final                = 0
combined_mean_queue_length.mean           = 5.1929 (approx.)
combined_mean_queue_length.variance       = 0.6413 (approx.)
combined_mean_queue_length.std_dev        = 0.8008 (approx.)
combined_mean_queue_length.min            = 2.0
combined_mean_queue_length.max            = 7.5
combined_mean_queue_length.final          = 5.5
exit.ext.count (post-warm-up)              = 1493
exit.exta.count (post-warm-up)             = 1500
resource.tel.utilisation.mean              = 0.9927 (approx.)
resource.tela.utilisation.mean             = 0.9980 (approx.)
result.reported_at                         = 12000.0
```

Trajectory invariants for the default seed:

```text
normal_queue_length samples               = 11987
antithetic_queue_length samples           = 11987
combined_mean_queue_length samples        = 11987
combined[t] = 0.5 * (normal[t] + antithetic[t]) at every sample
full-run arrivals = 3002 + 2998 = 6000
full-run exits    = 5987; still in system at horizon = 13
  (11 waiting at normal teller, 0 waiting at antithetic teller, 1 active each)
```

The three trajectories use identical timestamps and include duplicate samples
at simultaneous events (two duplicate-time pairs in this run, at `0.0` and
`3.99`). The combined
standard deviation (`0.8008`) is less than either individual queue standard
deviation (`3.4593` and `3.5812`), matching the legacy variance-reduction goal.
The post-warm-up mean of the combined series equals the average of the two
individual queue means because the combined sample is their pointwise average.

### Comparison with the legacy screenshot

`OutputExe17.jpg` is a visual reference, not a machine-readable golden file. It
shows the normal, antithetic, and combined-mean queue curves on a `0–20` scale
over a run headed around simulation time `12000.2`, with the vector statistics
window displaying post-`CLRSTAT` queue variables: a normal queue with time
mean about `2.29` and deviation about `2.16`, an antithetic queue with mean
about `5.54` and deviation about `2.11`, and a combined mean with mean about
`3.92` and deviation about `0.635`. The visible graph and statistics confirm
the two antithetic queues fluctuate in opposite directions while the combined
mean has substantially smaller variance. GLIDER-X uses a different seeded
PCG64 generator and a keyed antithetic stream view, so exact path values and
near-critical queue means differ; the acceptance target is the same
qualitative/statistical relationship: paired negative correlation (`r = -0.484`
full run, `-0.890` post-warm-up for seed 42), rounded plateau-like combined
series, and much smaller combined variance (`0.6413` versus `11.9667`/
`12.8252`). The legacy screenshot stops slightly past `12000` due its run-end
event handling; GLIDER-X stops at its declared `horizon = 12000`.

## GLIDER-to-GLIDER-X replacements

| Legacy GLIDER | GLIDER-X replacement |
|---|---|
| `RN[1]:=111111; RN[2]:=-111111;` | Single keyed stream `antithetic_queue.interarrival` with normal and `antithetic=True` views sharing a seed sequence derived from the run `seed`; pass `--seed 111111` as the legacy-seed mapping. |
| `ENT (I) :: IT:=TRIA(2,4,6,1); ACT(GRA,0);` | `gx.Input("ent", on_activate=...)`: draws `ctx.streams.stream(KEY).triangular(2,4,6)`, creates `Client`, increments `ent.generated`, routes to `tel`, schedules `gra` with zero delay, and calls `ctx.inter_activate(IT)`. |
| `ENTA (I) :: IT:=TRIA(2,4,6,2); ACT(GRA,0);` | Same hook with `stream(..., antithetic=True)`, `enta.generated`, and `tela`. |
| `TEL (R) :: STAY:=TAT;` / `TELA (R) :: STAY:=TAT;` | `gx.Resource("tel", capacity=1, service_time=params.service_time)` and matching `tela`; capacity 1 fixed service. |
| `EXT (E) :: ACT(GRA,0);` / `EXTA (E) :: ACT(GRA,0);` | `gx.Exit("ext", on_receive=trigger_graph)` / `exta` scheduling zero-delay `gra`. |
| `GRA (A) :: RLN:=LL(EL_TEL); RLA:=LL(EL_TELA); RLM:=0.5*(RLN+RLA); GRAPH(...);` | `gx.Autonomous("gra")` samples `normal_queue_length`, `antithetic_queue_length`, and `combined_mean_queue_length` trajectory recorders at every arrival/exit; no interactive graphics. |
| `ELIMTRA (A) :: CLRSTAT;` | `gx.Autonomous("elimtra", on_activate=clear_warmup_statistics)` at `warmup_time`: records warm-up metrics and `statistics.cleared_at`, then calls `ctx.clear_statistics()`. |
| `INIT TSIM:=12000.0; ACT(ENT,0); ACT(ENTA,0); ACT(ELIMTRA,6000); RN...; RLN:=0; RLA:=0; TAT:=3.99;` | `AntitheticQueueParameters` defaults (`horizon`, `warmup_time`, `service_time`, triangular bounds); explicit `model.activate` calls. |
| `STATISTICS ENT,ENTA,TEL,TELA,EXT,EXTA,RLN,RLA,RLM;` | `ent.generated`/`enta.generated`; post-warm-up `queue.*`, `resource.*`, `exit.*` automatic metrics; full-run trajectories and `combined_mean_queue_length.*` summary metrics. |

## Acceptance evidence

Tests live in
[`tests/authoring/test_antithetic_queue.py`](https://github.com/qu4nt/glider-x/blob/main/tests/authoring/test_antithetic_queue.py)
and verify:

- Legacy parameter defaults, positive/non-negative/boolean/finiteness
  validation, triangular ordering validation, and typed default normalization.
- Fieldless `Client` message, model node types/connections, declared
  trajectories and units, singleton service capacities, and default metadata.
- Exact seeded reconstruction of both arrival streams from the shared key and
  its antithetic view: generated counts, `TRIA(2,4,6)` bounds, arrival times
  appearing in the trajectory times, paired draw sums of `8.0`, and different
  paths for a different seed.
- Combined trajectory pointwise arithmetic, identical sample timestamps, length
  and nonnegativity invariants, final queue/state agreement, post-warm-up
  time-weighted recomputation matching automatic queue metrics, combined
  metrics matching the trajectory computation, negative normal/antithetic
  correlation, and substantial variance reduction in the combined mean.
- Event-time invariants: trajectory samples occur only at arrival/exit events
  and cover every event timestamp in a short deterministic configuration.
- Warm-up reset semantics: clear time metric, warm-up state metrics, identical
  full-run trajectories and final states for different warm-up times, reset
  automatic counts/windows, post-warm-up recomputation agreement, zero warm-up,
  and safe skipping when warm-up is at or beyond the horizon.
- Parameter overrides (horizon, warm-up, service time, triangular bounds),
  fixed-service sensitivity, seeded reproducibility, model reuse, JSON
  round-trip, and invalid/non-finite parameter failures.
- Legacy-seed mapping through CLI `--seed 111111`, CLI `validate`, short-horizon
  `run --until 120 --json --export-csv`, trajectory JSON presence, and CSV
  round-trips for all three trajectories.

## Intentional differences from the legacy program

- The legacy reversed-sign numeric seed pair (`RN[1]:=111111`,
  `RN[2]:=-111111`) becomes one keyed PCG64 stream with normal and
  `antithetic=True` views. Pairing uses `1 - u` inverse-CDF complements; the
  generator is not legacy `RN`, so exact legacy paths and screenshot values are
  not reproduced. `--seed 111111` selects the documented seed mapping (the
  default example seed remains `42`).
- `GRAPH` and the interactive graphics window become three immutable
  `Trajectory` records and structured report/JSON/CSV output; no callback prints
  or opens files. The legacy source declares `RLN` for the normal queue but
  writes `RLT` in the `GRAPH` statement; GLIDER-X consistently treats the normal
  queue as `RLN` (`normal_queue_length`).
- The screenshot run header reaches `12000.2`; GLIDER-X stops at the declared
  result horizon `12000.0` with same-time events at the horizon handled before
  the result node.
- `CLRSTAT` becomes `ctx.clear_statistics()` with explicit preserved-state and
  reset-window semantics: trajectories and full-run input counters remain
  intact, while automatic queue/resource/exit statistics and the combined
  summary metrics cover the post-warm-up window. `warmup_time = 0` is valid and
  a warm-up at or beyond `horizon` skips clearing safely.
- Legacy variable statistics include event-sample moments (`Mean(v)`, `Dev.(v)`)
  and an actual value for `RLN`, `RLA`, and `RLM`; GLIDER-X publishes
  time-weighted automatic queue metrics, full-run trajectories (from which
  sample moments can be derived), and post-warm-up combined-mean time-weighted
  metrics. The `warmup.*` and `statistics.cleared_at` metrics make the reset
  boundary explicit.
- The legacy fixed service time `TAT` and triangular bounds are exposed as
  validated scenario parameters (`AntitheticQueueParameters`) instead of
  editable global variables, allowing later scenario comparison without code
  changes.
