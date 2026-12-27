# Example 2: Bureaucratic System

This example migrates the legacy indexed four-type bureaucratic office model to
indexed `Line` and `Gate` collections, typed messages, scheduled gate
transitions, scan-safe gate holding/release, Bernoulli rejection, and
structured exit/gate result tables.

## GLIDER origin

The original model is preserved in
[`legacy/glider/glider_examples/GLIDERexamples.html`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/GLIDERexamples.html)
(Example 2) with the reference screenshot
[`legacy/glider/glider_examples/OutputExe2.jpg`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/OutputExe2.jpg).

![Legacy GLIDER Example 2 output screenshot](https://raw.githubusercontent.com/qu4nt/glider-x/main/legacy/glider/glider_examples/OutputExe2.jpg)

The legacy description: people arrive every 20 time units and take one of four
uniformly chosen types (`PeType := UNIFI(1,4)`). Each type has an inspection
line `Inspec[1..4]` and a matching gate `Gates[1..4]`. Inspection rejects 20% of
type-4 people (`BER(0.2)`), sending them directly to `Exit` with
`Rejected:=TRUE`. Gates start closed, open 310 time units after the first
arrival, and then toggle every 100 time units. While open they send their queued
people to the Bureau in type order (type 1, then 2, 3, 4); while closed they stop
scanning. The Bureau's Gaussian service time depends on person type, and every
exit reports its type, time in system (`TIME-GT`), and rejection indicator. The
run lasts `TSIM = 1000` time units.

Key legacy declarations:

```text
Arrivals :: IT:=20; PeType:=UNIFI(1,4); Rejected:=FALSE;
            SENDTO(Inspec[PeType]); WRITELN('Enter Someone of Type ',PeType);

Inspec (L) [1..4] Gates,E ::
            IF (PeType=4) AND BER(0.2)
            THEN BEGIN Rejected:=TRUE; SENDTO(E) END;

Gates (G) [1..4] ::
            STATE BEGIN IT:=100; OPEN:=NOT OPEN END;
            IF OPEN THEN BEGIN SENDTO(Bureau); BEGINSCAN END
                    ELSE STOPSCAN;

Bureau ::   STAY:=GAUSS(MeanWait[PeType], DeviWait[PeType]);

Exit ::     WRITE('Someone of Type ',PeType,' got out after ',
            TIME-GT:8:2,'sec. in the system');
            IF Rejected THEN WRITE(' (was rejected)'); WRITELN; PAUSE;

INIT ACT(Arrivals,0); TSIM:=1000; OPEN:=FALSE;
     FOR INO:=1 TO 4 DO ACT(Gates[INO],310);
     ASSI MeanWait[1..4]:=(40,39,12,62);
     ASSI DeviWait[1..4]:=(4,5,3,12);
```

## GLIDER-X model

The runnable implementation is
[`examples/bureaucratic_system.py`](https://github.com/qu4nt/glider-x/blob/main/examples/bureaucratic_system.py).

```mermaid
flowchart LR
    A["arrivals (Input hook)"] -->|"Person(type, rejected)"| I["inspec_1..4 (indexed Lines)"]
    I -->|"type 4, BER(0.2)"| E["exit (Exit)"]
    I -->|"accepted by type"| G["gates_1..4 (indexed Gates)"]
    G -->|"open: type order"| B["bureau (Resource, capacity 1)"]
    B --> E
    R["result (Autonomous, time=1000)"] -.->|"report time + ENDSIMUL"| A
```

- `Person` is a typed message with fields `person_type: int` and
  `rejected: bool = False`, mirroring the legacy `PeType` and `Rejected` message
  fields. Message creation time is tracked by the kernel, so
  `ctx.now - person.created_at` is the legacy `TIME-GT` time in system.
- `arrivals` uses Input hook mode (`IT:=20; ... SENDTO(Inspec[PeType])`): each
  activation draws `ctx.rng.uniform_int(1, 4)`, creates a `Person`, increments
  `arrivals.generated`, routes it to `inspec[person_type]`, and calls
  `ctx.inter_activate(20.0)`. This is the direct replacement for dynamic
  `SENDTO(Inspec[PeType])` and the legacy `WRITELN`.
- `inspec` is one shared indexed `gx.Line` definition with indexes `1..4`. Each
  line has its own entry/internal lists, RNG stream, and metrics. Its
  `on_receive` hook checks whether `person_type == 4` and
  `ctx.rng.bernoulli(0.2)` is true. Rejected people get `rejected = True`,
  increment `rejected.count`, and route directly to `exit`; everyone else routes
  to `gates[person_type]`.
- `gates` is one shared indexed `gx.Gate` definition with indexes `1..4`,
  initially closed. `on_activate` records the pre-toggle queue length, toggles
  only that gate with `ctx.toggle_gate()`, appends a row to `gate_events`, and
  schedules its next activation with `ctx.inter_activate(100.0)`. Gates are
  initially activated at `310` via a loop over the indexed collection (the
  legacy `FOR INO:=1 TO 4 DO ACT(Gates[INO],310)`). While a gate is closed its
  native Gate scan stops and holds messages; when opened, the Gate scan releases
  queued messages FIFO to the shared Bureau. Because the four gates are scanned
  in index order when they open together, their queues enter the shared Bureau
  in type order (type 1 first, then 2, 3, 4).
- `bureau` is a capacity-1 `gx.Resource` with a `service_time` callback that
  looks up the legacy global arrays `MeanWait[1..4]` and `DeviWait[1..4]` (built
  with `gx.Array.from_bounds(1, 4, ...)`) and samples `positive_normal` (legacy
  `GAUSS` conditioned positive).
- `exit` records every exiting person (served or rejected) to `exit_records`.
  There is no `PAUSE` or console `WRITE` in model logic.
- `result` is the default Autonomous report/stop node at the `horizon`
  (`1000.0`), recording `result.reported_at` and ending the run even when the
  CLI receives no `--until` option.

### Scenario parameters

`BureaucraticParameters` preserves the legacy `INIT` and array values:

| Field | Default | Legacy equivalent |
|---|---|---|
| `interarrival` | `20.0` | `IT:=20` |
| `rejection_probability` | `0.2` | `BER(0.2)` |
| `horizon` | `1000.0` | `TSIM:=1000` |
| `gate_first_opening` | `310.0` | `ACT(Gates[INO],310)` |
| `gate_toggle_interval` | `100.0` | `IT:=100` in `STATE` |
| `mean_wait` | `(40.0, 39.0, 12.0, 62.0)` | `MeanWait[1..4]` |
| `std_dev_wait` | `(4.0, 5.0, 3.0, 12.0)` | `DeviWait[1..4]` |

Declarative constraints validate every field: `gx.Positive()` for positive
durations and wait means, `gx.Probability()` for `rejection_probability` in
`[0, 1]`, `gx.TupleOf(4, gx.Positive())` for the four mean waits, and
`gx.TupleOf(4, gx.NonNegative())` for the four wait deviations.
`build_model(parameters)` creates a reusable model;
`run_example(parameters, seed=42)` builds and runs it.

### Note on the shared Bureau resource

Although the legacy prose speaks of "4 Bureaus", the preserved source declares
only one `Bureau` Resource (`Bureau :: STAY:=GAUSS(...)`) and all four gates
route to it. The reference screenshot likewise shows a single `BUREAU` statistics
row with capacity-1 in-service behaviour (`IL` max 1) and a large shared queue.
GLIDER-X preserves that source/screenshot behaviour: the four keyed structures
are the indexed `Inspec` Lines and indexed `Gates`, which each keep independent
state, queues, and metrics; they feed the one shared capacity-1 `bureau`
Resource. This is also why type-1-first ordering at each gate opening affects the
shared Bureau queue.

## Structured outputs

The example declares two result tables:

| Table | Columns | Meaning |
|---|---|---|
| `exit_records` | `exit_time`, `person_type`, `time_in_system`, `rejected` | One row per person leaving the system, replacing the legacy formatted `WRITE`/`WRITELN` exit lines. Rejected type-4 exits have `time_in_system == 0.0` and `rejected == True`. |
| `gate_events` | `time`, `gate`, `is_open`, `queued` | One row per gate toggle (indexed gate number, new state, and queue length just before the toggle). |

Standard kernel metrics plus example counters are available:

- `arrivals.generated` — people generated (legacy `Arrivals` count).
- `rejected.count` — type-4 people rejected at inspection (always present, `0`
  when rejection probability is zero).
- `exit.exit.count`, `exit.exit.sojourn.*` — all exited people, including
  rejected type-4 people; the sojourn sample includes zeros for rejected exits.
- `resource.bureau.*` — capacity-1 Bureau admission, departure, in-use, and
  utilisation statistics.
- `queue.EL_gates_1.*` … `queue.EL_gates_4.*` — independent per-gate queue
  statistics; `queue.EL_bureau.*` and `queue.IL_bureau.*` — shared Bureau queue
  and in-service statistics.
- `result.reported_at`, `simulation.end_time`.

## How to run

From the repository root:

```bash
uv run glider-x validate examples/bureaucratic_system.py
uv run glider-x run examples/bureaucratic_system.py --seed 42
uv run glider-x run examples/bureaucratic_system.py --seed 42 --json
uv run glider-x run examples/bureaucratic_system.py --seed 42 --export-csv exports/example2
```

Without `--until`, the run stops at the Result node at time `1000`. The
`--export-csv` option writes `tables/exit_records.csv` and
`tables/gate_events.csv` (plus nothing for trajectories, as this example uses
tables) alongside the text/JSON result.

From Python:

```python
from examples.bureaucratic_system import BureaucraticParameters, build_model, run_example

result = run_example(seed=42)
print(result.value("rejected.count"))
print(result.table("exit_records").to_records()[:3])

low_rejection = build_model(BureaucraticParameters(rejection_probability=0.1)).run(
    seed=42, until=1000.0
)
```

## Reported seed-42 regression

For the default parameters and `seed=42`, the deterministic run reports:

```text
arrivals.generated               = 51
rejected.count                   = 2
exit.exit.count                  = 21
resource.bureau.admitted         = 20
resource.bureau.departed         = 19
resource.bureau.active           = 1
queue.EL_bureau.length.final     = 29
queue.EL_bureau.length.peak      = 29
queue.EL_gates_1.entries         = 7
queue.EL_gates_2.entries         = 17
queue.EL_gates_3.entries         = 14
queue.EL_gates_4.entries         = 11
exit.exit.sojourn.mean           = 429.7835 (approx.)
result.reported_at               = 1000.0
```

The invariant totals hold:

```text
51 generated = 21 exited + 29 waiting at Bureau + 1 in service
51 generated = 2 rejected at inspection + (7+17+14+11) accepted by gates
21 exited    = 2 rejected + 19 served Bureau departures
```

Gate toggles occur at `310, 410, 510, 610, 710, 810, 910`; gates are open at
`310, 510, 710, 910` and closed at `410, 610, 810`. At the first opening, the
pre-toggle queues are `[5, 4, 5, 2]` for gates 1..4, so the first five served
exits are type 1 (gate 1's queue), followed by type 2, type 3, and type 4. A
small deterministic test fixture with queues `[2, 1, 1, 1]` verifies the release
order `1, 1, 2, 3, 4` directly. The two rejected seed-42 rows are
`(exit_time=820.0, person_type=4, time_in_system=0.0, rejected=True)` and
`(840.0, 4, 0.0, True)`.

### Comparison with the legacy screenshot

`OutputExe2.jpg` shows a 1000-time-unit run with 51 generated arrivals, a single
`BUREAU` statistics row (`EL` current 27 / max 29, `IL` max 1, mean in service
`0.69`), and 18 exits with mean time in system `~469.18`. The GLIDER-X seed-42
run has the same 51 generated arrivals, the same maximum Bureau queue (29), the
same capacity-1 in-service mean (`0.69`), 21 exits, and mean time in system
`~429.78`; the small differences come from GLIDER-X's keyed PCG64 streams and
positive-normal `GAUSS` implementation rather than legacy random streams. The
acceptance target is statistical/structural: throughput and Bureau occupation in
the same high-load regime, exact event-time and invariant checks, rejection-rate
statistics around 20% for type 4, and deterministic reproducibility—not exact
legacy integers.

## GLIDER-to-GLIDER-X replacements

| Legacy GLIDER | GLIDER-X replacement |
|---|---|
| `Arrivals :: IT:=20; PeType:=UNIFI(1,4); Rejected:=FALSE; SENDTO(Inspec[PeType]); WRITELN(...)` | `gx.Input("arrivals", on_activate=arrive)`: `ctx.rng.uniform_int(1, 4)`, `ctx.create(Person, ...)`, `ctx.send(person, inspec[person_type])`, `ctx.inter_activate(20.0)`; console log replaced by structured result tables/reports/JSON. |
| `Inspec (L) [1..4] Gates,E :: IF (PeType=4) AND BER(0.2) THEN ... SENDTO(E)` | `model.add_indexed(gx.Line("inspec", on_receive=inspect_person), indexes=range(1, 5))`; `ctx.rng.bernoulli(0.2)` marks `person.rejected = True`, increments `rejected.count`, and sends rejected type-4 people directly to `exit`; accepted people go to `gates[person_type]`. |
| `Gates (G) [1..4] :: STATE BEGIN IT:=100; OPEN:=NOT OPEN END; IF OPEN THEN SENDTO(Bureau); BEGINSCAN ELSE STOPSCAN;` | `model.add_indexed(gx.Gate("gates", is_open=False, on_activate=toggle_gate), indexes=range(1, 5))`; per-gate `ctx.toggle_gate()`, `ctx.inter_activate(100.0)`, `gate_events` rows; closed gate scans stop and hold, open gate scans release FIFO to `bureau` in type order. |
| `Bureau :: STAY:=GAUSS(MeanWait[PeType], DeviWait[PeType]);` | Shared capacity-1 `gx.Resource("bureau", service_time=serve_person)`; `gx.Array.from_bounds(1, 4, ...)` arrays for `MeanWait`/`DeviWait`; `positive_normal(ctx.rng, ...)` per person type. |
| `Exit :: WRITE(...TIME-GT...); IF Rejected THEN WRITE(...); WRITELN; PAUSE;` | `gx.Exit("exit", on_receive=record_exit)` records `(exit_time, person_type, time_in_system, rejected)` rows in `exit_records`; no console output or pause. |
| `INIT ACT(Arrivals,0); TSIM:=1000; ... FOR INO:=1 TO 4 DO ACT(Gates[INO],310); ASSI MeanWait...;` | `BureaucraticParameters` stores defaults; `model.activate(arrivals, at=0.0)`, loop over indexed gates activating at `gate_first_opening`, and an Autonomous `result` node at `horizon` for `ENDSIMUL`. |
| `STATISTICS ALLNODES` | Automatic observers: `queue.EL_gates_i.*`, `queue.EL_bureau.*`, `queue.IL_bureau.*`, `resource.bureau.*`, `exit.exit.*`, `simulation.end_time`, plus custom `arrivals.generated` and `rejected.count`. |

## Acceptance evidence

Tests live in
[`tests/authoring/test_bureaucratic_system.py`](https://github.com/qu4nt/glider-x/blob/main/tests/authoring/test_bureaucratic_system.py)
and verify:

- Legacy parameter defaults, tuple/array validation, and `Person` message
  fields.
- Seeded regression counts, gate entries/peaks, Bureau capacity/utilisation,
  conservation/throughput invariants, exit-record ordering/types/sojourns, and
  rejected-row details.
- Four indexed `inspec` Lines and four indexed `gates` with independent lists
  and metrics; documented 100-unit gate open/close schedules from `gate_events`.
- Closed gates holding all people with no exits, and the first opening releasing
  the queued people in non-decreasing type order.
- Rejection boundary cases (`probability=0` and `1`), type-4-only rejection, and
  a long seeded run whose rejection rate is statistically consistent with 20%.
- Deterministic same-seed reproducibility, different-seed variation, JSON/CSV
  export round-trips, and CLI `validate`/`run`/`--export-csv` behavior.

## Intentional differences from the legacy program

- `WRITELN`/`WRITE`/`PAUSE` console interaction becomes immutable result tables,
  deterministic text/JSON reports, and explicit CSV export; no model callback
  prints or opens files.
- Legacy omitted-stream `UNIFI`, `BER`, and `GAUSS` calls share the legacy
  default stream; GLIDER-X keys independent PCG64 streams by node (`arrivals`,
  `inspec_4`, `bureau`), so random paths differ while statistical checks and
  seeded reproducibility hold.
- `GAUSS(mean, deviation)` is implemented as `positive_normal` (truncated normal
  conditioned on positive values), matching the GLIDER-X Example 1 rationale.
- Legacy one global `OPEN` flag is replaced by independent per-gate state; all
  four gates still follow the same default schedule, and each gate can be
  scheduled/toggled independently through its indexed node.
- Gate `BEGINSCAN`/`STOPSCAN` is expressed by explicit Gate open-state scanning:
  a closed gate leaves its queue untouched, and an open gate scans/releases
  queued messages in FIFO order. `gate_events` and per-gate queue metrics expose
  the exact toggle times and queue states.
- The legacy source's single shared `Bureau` Resource is preserved, while the
  four inspection/gate lanes are modeled as shared indexed node definitions with
  independent instance state and metrics.
- `exit_records` preserves the required type/time-in-system/rejection fields and
  adds structured JSON/CSV interchange; standard `exit.exit.sojourn.*` includes
  rejected exits with zero sojourn.
