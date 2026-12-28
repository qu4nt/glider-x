# Example 7: System with Three Queues

This example migrates the legacy administrative system with two time-varying
arrival streams, procedure-A and procedure-B windows, gate-limited routing,
abandonment, shortest-queue selection, and frequency tabulation of time in
system. It exercises `Line`, `Gate`, `Decision`, and `Resource` nodes together
with custom `RELEASE` routing, shared internal/entry lists, `GFUNCTIONS`,
`TABLES`/`TAB`, `EXPER` parameters, enum fields, and priority-ready queues.

## GLIDER origin

The original model is preserved in
[`legacy/glider/glider_examples/GLIDERexamples.html`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/GLIDERexamples.html)
(Example 7). No reference screenshot is available for Example 7 in the legacy
archive; the documented behaviour and preserved source are the reference.

The legacy description: people come to an administrative system for procedure
A only, procedure A followed by procedure B, or procedure B only. There is one
procedure-A window `WA` and two procedure-B windows `WB1` and `WB2`. Type `TYPA`
people arrive from `INA`, queue at `QA`, receive procedure A, then 20% abandon
and the other 80% join `QG` ahead of gate `G`; type `TYPB` people arrive from
`INB` and join the same `QG`. While the summed queues before `WB1` and `WB2`
are less than ten, the gate admits one person at a time and sends them to the
shorter of `QB1`/`QB2`. Procedure-A time is `TA +/- 10%` uniform; procedure-B
time is `TB + FTB(RANDOM) * TB` for `WB2` and `TB +/- 10%` uniform for `WB1`.
Interarrival means increase with simulation time (`TBA` and `TBB`). `EXIT`
tabulates each person's time in system in a frequency table, and the legacy
program asks for an interactive experiment over arrival times, `FTB`, stream
seed, simulation time, and table parameters.

Key legacy declarations:

```text
INA (I) QA:: IT:=EXPO(TBA); TA:=4; TB:=5; TYP:=TYPA;
            TBA:=3+0.02*TIME; PRIOR:=4; FILE(Arba,TIME,IT);

INB (I) QG:: IT:=EXPO(TBB); TB:=8; TYP:=TYPB;
            TBB:=3.5+0.01*TIME; PRIOR:=3;

QA (L)::
WA (R) DAB :: RELEASE SENDTO(DAB);
              STAY:=TA+UNIF(-0.1,0.1)*TA;
DAB (D) EXIT,QG :: IF BER(0.2) THEN SENDTO(EXIT) ELSE SENDTO(QG);
QG (L) :: {ORDER(PRIOR,A); (*Order by priority*)}
G  (G) :: IF LL(IL_QB1)+LL(IL_QB2)<10 THEN SENDTO(D12) ELSE STOPSCAN;
D12 (D) QB1,QB2 :: IF LL(IL_QB1)<LL(IL_QB2) THEN SENDTO(QB1) ELSE SENDTO(QB2);
QB1 (L) WB1 ::
QB2 (L) WB2 ::
WB1 (R) EXIT :: STAY:=TB+UNIF(-0.1,0.1)*TB;
WB2 (R) ::       STAY:=TB+FTB(RANDOM)*TB;
EXIT (E) :: TS:=TIME-GT; TAB(TS,TTS);

INIT ACT(INA,0); ACT(INB,0.2);
EXPER TSIM:=400; TBA:=3; TBB:=3.5;
      FTB:=0.0,-0.2/0.3,-0.1/0.5,0.0/0.8,0.2/1.0,0.2;
      RN[1]:=29871; TTS:=0.0,15,10;
ENDEXP;
DECL TYPE TT=(TYPA,TYPB);
     GFUNCTIONS FTB POLYG (REAL):REAL:5;
     MESSAGES INA(PRIOR:INTEGER; TYP:TT;TA,TB:REAL);
              INB(TYP:TT;TB:REAL; PRIOR:INTEGER);
     TABLES TS:TTS;
     STATISTICS TBA,TBB,ALLNODES;
```

## GLIDER-X model

The runnable implementation is
[`examples/three_queues.py`](https://github.com/qu4nt/glider-x/blob/main/examples/three_queues.py).

```mermaid
flowchart LR
    INA["ina (Input)"] -->|"Person(TYPA, prio=4, TA=4, TB=5)"| QA["qa (Line)"]
    QA -->|"IL_qa shared entry"| WA["wa (Resource, A window)"]
    WA -->|"RELEASE SENDTO(DAB)"| DAB["dab (Decision)"]
    DAB -->|"BER(0.2) abandon"| EXIT["exit (Exit, TAB ts)"]
    DAB -->|"0.8 continue"| QG["qg (Line, FIFO priority-ready)"]
    INB["inb (Input, starts t=0.2)"] -->|"Person(TYPB, prio=3, TB=8)"| QG
    QG -->|"IL_qg shared gate entry"| GATE["gate (Gate, downstream < 10)"]
    GATE -->|"pending-aware admit"| D12["d12 (Decision, shortest queue)"]
    D12 -->|"shorter / tie->qb2"| QB1["qb1 (Line)"]
    D12 -->|"shorter / tie->qb2"| QB2["qb2 (Line)"]
    QB1 -->|"IL_qb1 shared entry"| WB1["wb1 (Resource, B uniform)"]
    QB2 -->|"IL_qb2 shared entry"| WB2["wb2 (Resource, B FTB)"]
    WB1 --> EXIT
    WB2 --> EXIT
    START["startup (Autonomous, t=0, prio=-1)"] -.->|"reset TBA/TBB; schedule result"| INA
    START -.-> RES
    RES["result (Autonomous, horizon, prio=1)"] -.->|"result.reported_at / ENDSIMUL"| EXIT
```

- Three portable enums preserve the legacy declarations: `PersonType`
  (`TYPA=1`, `TYPB=2`) and the `Person` message fields `person_type`,
  `priority`, `tb`, and `ta` (default `0.0` for `TYPB`, which has no procedure-A
  duration). Legacy field order in `INB` (`TYP;TB;PRIOR`) and `INA`
  (`PRIOR;TYP;TA;TB`) is unified without changing values.
- `ina` and `inb` are hook-mode `Input` nodes replacing `INA`/`INB`. Each
  activation draws the next interarrival from its node-keyed stream
  (`ina.interarrival`, `inb.interarrival`) using the current `TBA`/`TBB`,
  creates a `Person`, updates the next mean to
  `tba_base + tba_growth * TIME` or `tbb_base + tbb_growth * TIME`, records the
  arrival, routes the person, and schedules the next activation with
  `ctx.inter_activate(IT)`. `ina` starts at time `0`; `inb` starts at
  `first_inb_arrival` (`0.2` by default). The order matches the legacy source:
  draw `IT` first with the current mean, then update the mean for the next
  activation.
- `startup` is an `Autonomous` node activated at time `0` with priority `-1`.
  It resets the mutable `TBA`/`TBB` run state from the resolved scenario inputs,
  samples the initial `tba`/`tbb` trajectories, ensures `abandoned.count`
  exists, and schedules the default `result` report/stop node at the resolved
  `horizon` with priority `1`. Resetting in the model makes reused model
  instances reproducible across runs.
- `qa`, `qg`, `qb1`, and `qb2` are `gx.Line` nodes. As in GLIDER, each line's
  internal list is explicitly shared with the next node's entry list:
  `qa.internal_list` (`IL_qa`) is `wa.entry_list`, `qg.internal_list` (`IL_qg`)
  is `gate.entry_list`, `qb1.internal_list` (`IL_qb1`) is `wb1.entry_list`, and
  `qb2.internal_list` (`IL_qb2`) is `wb2.entry_list`. No aliasing is implicit in
  GLIDER-X.
- `wa` is a capacity-1 `Resource` with `service_time=serve_wa` implementing
  `TA + UNIF(-0.1,0.1) * TA`. Its `on_release=release_wa` callback explicitly
  sends the departing person to `dab`, reproducing `RELEASE SENDTO(DAB)` and
  suppressing default automatic release routing.
- `dab` is a `Decision` replacing `IF BER(0.2) THEN SENDTO(EXIT) ELSE SENDTO(QG)`.
  It draws from `dab.abandon`; abandoned people increment `abandoned.count` and
  route to `exit`, otherwise they join `qg`.
- `gate` is a `Gate` replacing `G`. Its `on_route` returns whether the total
  pending/queued downstream procedure-B load is below `gate_limit` (legacy 10).
  The load includes `EL_d12`, `EL_qb1`, `IL_qb1`, `EL_qb2`, and `IL_qb2` so
  messages admitted earlier in the same Gate scan are not over-admitted before
  downstream scans run. Returning `False` holds the current and later messages,
  the GLIDER-X equivalent of `ELSE STOPSCAN`.
- `d12` is a `Decision` replacing `IF LL(IL_QB1)<LL(IL_QB2)` and returns `qb1`
  when strictly shorter, otherwise `qb2` (preserving the legacy tie rule). The
  comparison includes pending `EL_qb1`/`EL_qb2` messages as well as internal
  `IL_qb1`/`IL_qb2` queue lengths so a batch routed in one Decision scan
  balances across both queues rather than all reading stale internal lengths.
- `wb1` and `wb2` are capacity-1 `Resource` nodes implementing
  `TB + UNIF(-0.1,0.1) * TB` and `TB + FTB(RANDOM) * TB`. `wb2` evaluates
  the attached `polyg` curve `ftb` at a uniform draw from `wb2.service` and
  multiplies the resulting fraction by `person.tb`. Both service-time callbacks
  call `ctx.activate_now(gate)` on admission: because GLIDER-X list listeners
  mark consumers only on list entry, and the gate's queue is upstream, this
  explicit wakeup lets the gate resume when a downstream waiting slot frees.
- `exit` is an `Exit` node with `on_receive=record_exit`: for every person it
  computes `TIME-GT` as `ctx.now - person.created_at`, adds the value to the
  attached `ts` `FrequencyTable` (legacy `TAB(TS,TTS)`), and appends a row to
  `exit_records`.
- `qa`/`qg`/`qb1`/`qb2` remain FIFO. `Person` still carries the legacy
  `priority` field (`4` for `TYPA`, `3` for `TYPB`) and `qg` is constructed
  with `priority_key=person_priority`; the commented-out `ORDER(PRIOR,A)` is not
  enabled in this milestone. Enabling it in M4 is a one-line change to
  `gx.Line(..., discipline="priority", priority_key=person_priority)`.

### Scenario parameters

`ThreeQueuesParameters` preserves the legacy `EXPER` values and the model's
documented constants. All fields are validated declaratively with annotated
constraints; `build_model(parameters)` creates a reusable model and
`run_example(parameters, seed=42, inputs=...)` builds and runs it.

| Field | Default | Legacy equivalent |
|---|---|---|
| `horizon` | `400.0` | `EXPER TSIM:=400` |
| `tba_base` | `3.0` | `EXPER TBA:=3`; first `INA` mean and base of `3 + 0.02*TIME` |
| `tba_growth` | `0.02` | slope in `TBA:=3+0.02*TIME` |
| `tbb_base` | `3.5` | `EXPER TBB:=3.5`; first `INB` mean and base of `3.5 + 0.01*TIME` |
| `tbb_growth` | `0.01` | slope in `TBB:=3.5+0.01*TIME` |
| `ftb_points` | `0.0:-0.2, 0.3:-0.1, 0.5:0.0, 0.8:0.2, 1.0:0.2` | `EXPER FTB:=...` / `GFUNCTIONS FTB POLYG` |
| `table_start` | `0.0` | first value of `EXPER TTS:=0.0,15,10` |
| `table_intervals` | `15` | second value (number of intervals) of `TTS := 0.0, 15, 10` |
| `table_width` | `10.0` | third value (interval width) of `TTS := 0.0, 15, 10` |
| `service_a` | `4.0` | `INA TA:=4` |
| `service_b_after_a` | `5.0` | `INA TB:=5` |
| `service_b_direct` | `8.0` | `INB TB:=8` |
| `service_variation` | `0.1` | `UNIF(-0.1,0.1)` fraction for `WA`/`WB1` |
| `abandonment_probability` | `0.2` | `DAB BER(0.2)` |
| `gate_limit` | `10` | `G` strict `< 10` downstream queue threshold |
| `first_inb_arrival` | `0.2` | `INIT ACT(INB,0.2)` |

The legacy manual defines a table assignment as
`<start>, <number of intervals>, <width>`. Therefore `TTS := 0.0, 15, 10`
maps to `start=0.0`, `intervals=15`, and `width=10.0` (edges `0, 10, ...,
150`), not to width 15/intervals 10. This order is exercised by the seeded
regression test.

### Scenario inputs and runtime overrides

The scalar runtime-overridable experiment values are model `ScenarioInput`
definitions. They are recorded in result metadata as `input.<name>` and can be
overridden from Python or the CLI without editing code:

| Input | Default | Constraint | Legacy equivalent |
|---|---|---|---|
| `horizon` | `400.0` | `gx.Positive()` | `TSIM` |
| `tba_base` | `3.0` | `gx.Positive()` | `TBA` initial/base |
| `tba_growth` | `0.02` | `gx.NonNegative()` | slope in `TBA:=3+0.02*TIME` |
| `tbb_base` | `3.5` | `gx.Positive()` | `TBB` initial/base |
| `tbb_growth` | `0.01` | `gx.NonNegative()` | slope in `TBB:=3.5+0.01*TIME` |

Structured experiment settings (`ftb_points` and the frequency-table geometry)
are construction-time Python parameters, not scalar `ScenarioInput`s, because
curves and frequency-table class edges define model structure and are attached
when the model is built. Override them with
`ThreeQueuesParameters(...)` (or build a new model) rather than a run input.
Scalar inputs are validated before execution; invalid overrides fail without
running the model and do not mutate the model or its declared defaults.

The legacy `RN[1]:=29871` seed assignment maps to the GLIDER-X run seed:
`model.run(seed=...)` / `run_example(seed=...)` / CLI `--seed`. GLIDER-X uses
keyed PCG64 streams (`ina.interarrival`, `inb.interarrival`, `wa.service`,
`dab.abandon`, `wb1.service`, `wb2.service`) instead of numbered global
streams. Passing `--seed 29871` selects a reproducible stream keyed from that
seed; it does not reproduce the legacy random sequence.

### EXPER/ENDEXP replacement

The legacy `EXPER`/`ENDEXP` block is replaced as follows:

| Legacy `EXPER`/`ENDEXP` | GLIDER-X replacement |
|---|---|
| `TSIM:=400` | `ThreeQueuesParameters.horizon` and scenario input `horizon`; default `Autonomous` `result` at that time. |
| `TBA:=3` and `TBA:=3+0.02*TIME` | `tba_base` / `tba_growth` parameters and `tba_base` / `tba_growth` inputs; state reset by `startup` each run. |
| `TBB:=3.5` and `TBB:=3.5+0.01*TIME` | `tbb_base` / `tbb_growth` parameters and `tbb_base` / `tbb_growth` inputs. |
| `FTB:=0.0,-0.2/.../1.0,0.2` | `ftb_points` parameter attached as `gx.Curve.polyg(..., name="ftb")`; evaluated at uniform draws in `wb2.service`. |
| `RN[1]:=29871` | Run `--seed` / `seed=` argument; keyed PCG64 streams replace numbered legacy streams (documented above). |
| `TTS:=0.0,15,10` | `table_start`, `table_intervals`, `table_width` parameters attached as `FrequencyTable("ts", start=..., width=..., intervals=...)`. |
| `STATISTICS TBA,TBB,ALLNODES` | `tba`/`tbb` trajectories, `tba.final`/`tbb.final` metrics, and standard kernel queue/resource/exit metrics. |

## Structured outputs and tabulation format

No callback performs console or file I/O. The model declares these structured
outputs:

| Output | Shape / columns | Meaning |
|---|---|---|
| `arrivals` table | `time`, `stream`, `interarrival`, `next_mean` | One row per generated arrival from both streams, replacing legacy `FILE(Arba,TIME,IT)`. `stream` is `"ina"` or `"inb"`; `interarrival` is the drawn `IT` for the next activation; `next_mean` is the updated `TBA`/`TBB` used next. |
| `exit_records` table | `time`, `person_type`, `priority`, `time_in_system` | One row per exit, including abandonments; `time_in_system` is `TIME-GT`. |
| `ts` frequency table | `kind`, `index`, `low`, `high`, `count`, `relative_frequency` | One row per class: underflow, 15 intervals of width 10, and overflow. Counts are ordered `(underflow, interval_0..interval_14, overflow)` and available as `table.ts.*` metrics. |
| `tba`, `tbb` trajectories | time/value trajectory | Current arrival-mean values sampled at startup and after each arrival update. |
| `abandoned.count` metric | scalar integer | People abandoning after procedure A; always present (`0` when probability is zero). |
| `tba.final`, `tbb.final` metrics | scalar real | Current final arrival means. |

The frequency table `ts` uses the legacy variable/table relationship
`TABLES TS:TTS`: the observations are `TS := TIME-GT`, and the table
configuration is `TTS`. GLIDER-X names the attached `FrequencyTable` `ts`. Its
default edges are `(0.0, 10.0, ..., 150.0)`; values below `0.0` go to
`underflow` (index `0`), values in `[low, high)` go to the corresponding
interval (`index 1..15`), and values `>= 150.0` go to `overflow` (index `16`).
Each row carries the class count and `count / total` relative frequency. The
same data is exported as the `ts` result table and as JSON.

The result also includes explicit input counters (`ina.generated`,
`inb.generated`) and automatic kernel statistics: `queue.<list>.*` for every
shared/entry and internal list, `resource.wa/wb1/wb2.*`, and
`exit.exit.count`/`exit.exit.sojourn.*`.
The `result` node records `result.reported_at` and `simulation.end_time` records
the effective run horizon.

### Human review checkpoint

The maintainer review for this issue must confirm:

1. **Parameter exposure:** legacy `EXPER` scalar values are exposed as both
   `ThreeQueuesParameters` fields and the five runtime `ScenarioInput`s listed
   above; `FTB` points and frequency-table geometry are construction-time
   Python parameters because they define curve/table structure; other legacy
   node constants are also Python parameters for reproducible overrides; and
   `RN[1]` maps to the run `seed` argument with keyed PCG64 streams.
2. **Tabulation output format:** `ts` is a structured `FrequencyTable` result
   table with columns `(kind, index, low, high, count, relative_frequency)`,
   15 intervals of width 10 from `0.0` to `150.0` plus underflow/overflow, and
   matching `table.ts.*` metrics; `arrivals` and `exit_records` are structured
   table recorders with the columns documented above.

## How to run

From the repository root:

```bash
uv run glider-x validate examples/three_queues.py
uv run glider-x run examples/three_queues.py --seed 42
uv run glider-x run examples/three_queues.py --seed 42 --json
uv run glider-x run examples/three_queues.py --seed 42 --export-csv exports/example7
uv run glider-x run examples/three_queues.py --seed 42 \
    --input horizon=100 --input tba_base=6 --input tba_growth=0
```

Without `--until`, the run stops at the `result` node at time `400` (or at the
`horizon` input override). A shorter `--until` stops before the result node;
a horizon beyond 400 still stops at the result node. `--export-csv` writes
`tables/arrivals.csv`, `tables/exit_records.csv`, `tables/ts.csv`,
`trajectories/tba.csv`, and `trajectories/tbb.csv`.

From Python:

```python
from examples.three_queues import ThreeQueuesParameters, build_model, run_example

result = run_example(seed=42)
print(result.value("ina.generated"), result.value("inb.generated"))
print(result.table("exit_records").to_records()[:3])
print(result.table("ts").to_records())

shorter = build_model(ThreeQueuesParameters(table_width=20.0)).run(
    seed=42,
    inputs={"horizon": 100.0, "tba_base": 6.0, "tba_growth": 0.0},
)
```

## Reported seed-42 regression

For the default parameters and `seed=42`, the deterministic 400-time-unit run
reports:

```text
ina.generated                    = 69
inb.generated                    = 73
abandoned.count                  = 14
resource.wa.admitted             = 69
resource.wa.departed             = 69
queue.EL_qg.entries              = 128
queue.IL_qg.entries              = 128
queue.EL_d12.entries             = 128
queue.EL_qb1.entries             = 63
queue.EL_qb2.entries             = 65
resource.wb1.admitted            = 59 (58 departed, 1 active)
resource.wb2.admitted            = 60 (59 departed, 1 active)
exit.exit.count                  = 131
exit.exit.sojourn.mean           = 44.9791 (approx.)
exit.exit.sojourn.min            = 3.7233 (approx.)
exit.exit.sojourn.max            = 89.7940 (approx.)
table.ts.total                   = 131
table.ts.underflow               = 0
table.ts.overflow                = 0
tba.final                        = 10.7993 (approx.)
tbb.final                        = 7.4559 (approx.)
result.reported_at               = 400.0
```

The invariant totals hold:

```text
142 generated = 69 ina + 73 inb
142 generated = 131 exited + 11 still in system
  (4 waiting in IL_qb1 + 5 waiting in IL_qb2 + 1 active WB1 + 1 active WB2)
69 procedure-A departures = 14 abandoned + 55 continued to QG
128 QG entries = 73 direct INB + 55 continued from DAB
128 gate admissions = 63 routed to QB1 + 65 routed to QB2
131 exits = 14 abandoned + 58 WB1 departures + 59 WB2 departures
```

At the gate, default seed 42 reaches downstream queue length 10, blocks the
gate while the gate queue holds messages, and later admits again after
downstream admissions free slots. The first two gate routes tie at empty queues
and both go to `qb2`; every subsequent `d12` route satisfies the strict
shorter-queue rule with ties going to `qb2`. The frequency-table class counts
(underflow, intervals 0–14, overflow) are:

```text
(0, 11, 7, 6, 23, 33, 24, 12, 12, 3, 0, 0, 0, 0, 0, 0, 0)
```

### Arrival stream regression detail

The arrival table rows reproduce the exact seeded keyed-stream draws:
`ina` starts at time `0.0` with mean `3.0` and updates each next mean to
`3.0 + 0.02 * time`; `inb` starts at time `0.2` with mean `3.5` and updates to
`3.5 + 0.01 * time`. Each stream's `interarrival` column, `next_mean` column,
and event times are reproduced from `RandomStreams(42).stream("<node>.interarrival")`.
The `tba` and `tbb` trajectories contain the initial values at time `0.0` plus
one updated value per arrival and end at `tba.final`/`tbb.final`.

## Acceptance evidence

Tests live in
[`tests/authoring/test_three_queues.py`](https://github.com/qu4nt/glider-x/blob/main/tests/authoring/test_three_queues.py)
and verify:

- Legacy parameter defaults, declarative constraint validation, curve point
  validation, and the documented `TTS` start/intervals/width order.
- `PersonType` values, `Person` fields/defaults/schema errors, `person_priority`,
  the `ftb` curve evaluation and domain, `ts` table geometry, explicit shared
  list aliasing, and priority-ready FIFO structure.
- Seed-42 regression counts, route conservation through QA/WA/DAB/QG/gate/D12/
  QB/WB/EXIT, exit/arrival record contents, mean/min/max sojourns, and final
  arrival means.
- Exact seeded reconstruction of both arrival streams, time-varying mean
  updates, `tba`/`tbb` trajectories, and final metrics.
- Frequency-table totals, all class counts/relative frequencies, field
  classification against `exit_records`, metrics, and custom table geometry
  overrides.
- Gate cap dynamic checks: downstream load never exceeds 10, gate admissions
  only occur at load `< 10`, gate blocking is observed, and admissions resume
  after downstream slots free; low `gate_limit` override exercises the same
  invariant and wakeup path.
- Shortest-queue `d12` routing invariants on every route, pending-aware load
  comparison, and tie-to-`qb2` behavior.
- Abandonment boundary cases (`probability=0` and `1`) and a long-run
  abandonment fraction near the documented 20%.
- Scenario input overrides and metadata, horizon reporting, parameter overrides
  (including curve/table/service/gate/first-INB settings), model reuse without
  state leakage, seeded reproducibility, JSON round-trip, CLI `validate`/`run`/
  `--export-csv`, CSV table round-trips, and invalid override failures.

## GLIDER-to-GLIDER-X replacements

| Legacy GLIDER | GLIDER-X replacement |
|---|---|
| `TYPE TT=(TYPA,TYPB); MESSAGES INA(PRIOR;TYP;TA,TB); INB(TYP;TB;PRIOR);` | `PersonType(TYPA=1, TYPB=2)` and one `Person` message with `person_type`, `priority`, `ta=0.0`, `tb`; typed fields preserve payload values. |
| `INA (I) :: IT:=EXPO(TBA); ... FILE(Arba,TIME,IT);` | `gx.Input("ina", on_activate=arrive_a)`; `ina.interarrival` exponential draw, `ctx.create(Person, ...)`, state update `tba_base+tba_growth*TIME`, `arrivals` table row, `ctx.send(person, qa)`, `ctx.inter_activate(IT)`. |
| `INB (I) :: IT:=EXPO(TBB); ...` | `gx.Input("inb", on_activate=arrive_b)` activated at `first_inb_arrival`; `inb.interarrival` draw, `tbb_base+tbb_growth*TIME`, `arrivals` row, route to `qg`. |
| `QA (L)::`, `WA (R) DAB :: RELEASE SENDTO(DAB); STAY:=TA+UNIF(-0.1,0.1)*TA;` | `gx.Line("qa")` with `IL_qa` shared as `wa.entry_list`; capacity-1 `gx.Resource("wa", service_time=serve_wa, on_release=release_wa)`; explicit `ctx.send(message, dab)` suppresses default routing. |
| `DAB (D) EXIT,QG :: IF BER(0.2) THEN SENDTO(EXIT) ELSE SENDTO(QG);` | `gx.Decision("dab", on_route=route_after_a)` using `dab.abandon` Bernoulli draw; abandoned people count and route to `exit`, others to `qg`. |
| `QG (L) :: {ORDER(PRIOR,A);}` | `gx.Line("qg", priority_key=person_priority)` with active FIFO discipline; `Person.priority` and the key preserve the M4 priority-ordering path. |
| `G (G) :: IF LL(IL_QB1)+LL(IL_QB2)<10 THEN SENDTO(D12) ELSE STOPSCAN;` | `gx.Gate("gate", on_route=admit_through_gate)` with shared `IL_qg`; downstream load includes pending `EL_d12`/`EL_qb*` plus `IL_qb*`; `False` holds current/later messages; WB service callbacks wake the gate. |
| `D12 (D) QB1,QB2 :: IF LL(IL_QB1)<LL(IL_QB2) THEN SENDTO(QB1) ELSE SENDTO(QB2);` | `gx.Decision("d12", on_route=choose_queue)` comparing pending `EL_qb*` + `IL_qb*`; strict `<` sends to `qb1`, ties to `qb2`. |
| `QB1 (L) WB1 ::`, `QB2 (L) WB2 ::`, `WB1 (R) EXIT :: STAY:=TB+UNIF(-0.1,0.1)*TB;`, `WB2 (R) :: STAY:=TB+FTB(RANDOM)*TB;` | `gx.Line`/`gx.Resource` pairs with `IL_qb1`/`IL_qb2` shared as resource entry lists; `wb1` uniform service, `wb2` `ftb` curve evaluation; both explicit successors route to `exit`. |
| `EXIT (E) :: TS:=TIME-GT; TAB(TS,TTS);` | `gx.Exit("exit", on_receive=record_exit)` calls `ctx.tabulate(ctx.now - person.created_at, "ts")` and appends `exit_records`. |
| `INIT ACT(INA,0); ACT(INB,0.2);` | `startup` at `0` with priority `-1`, `model.activate(ina, at=0.0)`, `model.activate(inb, at=first_inb_arrival)`. |
| `EXPER TSIM/TBA/TBB/FTB/RN[1]/TTS` | `ThreeQueuesParameters` + five scalar `ScenarioInput`s; `gx.Curve.polyg` `ftb`; `FrequencyTable("ts", ...)`; run seed argument for `RN[1]`. |
| `FILE(Arba,TIME,IT)`, `TAB(TS,TTS)`, `STATISTICS TBA,TBB,ALLNODES` | Structured `arrivals`, `exit_records`, and `ts` result tables; `tba`/`tbb` trajectories and final metrics; automatic `queue.*`/`resource.*`/`exit.*` metrics. No callback I/O. |

## Intentional differences from the legacy program

- GLIDER-X uses keyed PCG64 streams instead of the legacy global stream state
  and `RN[1]` seed variable. Statistical distributions and event semantics are
  preserved, not legacy random paths; `--seed 29871` is the documented seed
  mapping for the legacy experiment seed.
- `FILE(Arba,TIME,IT)` and formatted console output become structured result
  tables, metrics, trajectories, reports, and JSON/CSV export. The `arrivals`
  table records both `ina` and `inb` streams (the legacy `FILE` was placed only
  in `INA`); this gives a complete structured arrival record without file I/O.
- The legacy `STOPSCAN` gate branch is expressed by returning `False` from the
  Gate route predicate, which holds the current and later messages. Because
  GLIDER-X reaction semantics do not implicitly wake the upstream gate when a
  downstream list drains, WB admission callbacks explicitly call
  `ctx.activate_now(gate)`.
- The gate threshold includes pending in-flight downstream messages in addition
  to `IL_QB1`/`IL_QB2`, and `D12` includes pending `EL_QB1`/`EL_QB2` messages in
  its queue-length comparison. This preserves the documented limiting rule
  under GLIDER-X's batch scan semantics instead of depending on stale reads
  within one scan; tie-to-`QB2` is unchanged.
- The legacy `TBA`/`TBB` update constants are exposed as configurable base and
  growth fields; defaults preserve `TBA:=3+0.02*TIME` and
  `TBB:=3.5+0.01*TIME`. Arrival-rate state is reset at `startup` on every run
  so reusable model instances are reproducible.
- `ORDER(PRIOR,A)` remains commented out: `qg` is FIFO in M2, with the
  priority field and key already in place for M4. `TA`, `TB`, `BER(0.2)`, gate
  threshold, service variation, and `ACT(INB,0.2)` are parameterized as model
  constants; only the legacy `EXPER` scalar values are also runtime
  `ScenarioInput`s.
- `STATISTICS TBA,TBB` time-weighted variable statistics are represented as
  explicit `tba`/`tbb` trajectories (initial plus post-arrival updates) and
  `tba.final`/`tbb.final` metrics, rather than fixed-width legacy statistics
  tables.
- The frequency table is exposed as a structured result table with explicit
  class boundaries and relative frequencies rather than a terminal histogram;
  legacy `TTS := 0.0,15,10` uses the documented start/intervals/width order.
