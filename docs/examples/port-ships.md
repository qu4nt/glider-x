# Example 6: Port with Four Kinds of Ships

This example migrates the legacy harbour model with empirical interarrival and
service curves, weighted ship and tourist subtypes, four pier capacities,
exit-class routing, and mean/deviation waiting-time reporting. It is the first
example that combines all curve modes (`POLYG`, `SPLINE`, `FREQ`, `DISC`),
enum-indexed arrays, runtime resource capacities, and list statistics.

## GLIDER origin

The original model is preserved in
[`legacy/glider/glider_examples/GLIDERexamples.html`](https://github.com/qu4nt/glider-x/blob/main/legacy/glider/glider_examples/GLIDERexamples.html)
(Example 6). No reference screenshot is available for Example 6 in the legacy
archive; the documented behaviour is the reference.

The legacy description: four kinds of ships arrive at a port — general
freighters (`FREIGHTER`), bulk freighters (`BULK`), touristic ships (`TOURIST`),
and ships to repair (`REPAIR`) — with empirical interarrival times given by the
polygonal inverse function `FTBArr`. Each ship type goes to its own pier
(`FreiBerth`, `BulkBerth`, `TourBerth`, `RepairBerth`), and each pier has a
configurable number of berths. Freighter, bulk, and repair service times are
sampled from empirical inverse distributions `TFreig` (spline), `TBulk`
(spline), and `TRepair` (polygonal). Tourist ships choose a subtype
(`Stopping`, `Visit`, `Transfer`) from the frequency function `FTypTur` and
draw a subtype-specific triangular service time from arrays `MI`, `MO`, `MA`.
After service, `DecExit` maps the ship type through the discrete function
`FClaExit` to exit class `A`, `B`, or `C` and sends the ship to `ExitA`,
`ExitB`, or `ExitC`. The Result node reports `MSTL` and `DMSTL` for each pier
entry list at `180*24 = 4320` hours, where one time unit is one hour.

Key legacy declarations:

```text
NETWORK
Harbor (I) FreiBerth,TourBerth,BulkBerth,RepairBerth::
   R:=RANDOM; IT:=FTBArr(R); ShipType:=FType;
   CASE ShipType OF
      Freighter: SENDTO(FreiBerth);
      Bulk:      SENDTO(BulkBerth);
      Tourist:   SENDTO(TourBerth);
      Repair:    SENDTO(RepairBerth);
   END;

FreiBerth  (R) DecExit:: STAY:=TFreig(RANDOM);
TourBerth  (R) DecExit:: TypTur:=FTypTur;
                         STAY:=TRIA(MI[TypTur],MO[TypTur],MA[TypTur]);
BulkBerth  (R) DecExit:: STAY:=TBulk(RANDOM);
RepairBerth (R) DecExit:: STAY:=TRepair(RANDOM);

DecExit (G) ExitA,ExitB,ExitC::
   ExitClass:=FClaExit(ShipType);
   CASE ExitClass OF A: SENDTO(ExitA); B: SENDTO(ExitB); C: SENDTO(ExitC); END;

RESUL (A) :: P:=MSTL(EL_FreiBerth); OUTG ... Mean Wait Freighter;
             P:=DMSTL(EL_FreiBerth); OUTG ... Deviation;
             ... repeated for TourBerth, BulkBerth, RepairBerth;
             PAUSE; ENDSIMUL;

INIT ACT(Harbor,0); ACT(RESUL,180*24);
     FTBArr:=0.0,0.5/0.2,1/0.3,2/0.35,2.5/0.40,3.5/0.45,3.9/
             0.50,4.1/0.55,4.8/0.60,5/0.70,5.5/0.80,6/0.90,6.25/1.0,6.5;
     FType:=Freighter,611/Bulk,423/Tourist,212/Repair,15;
     TFreig:=0.0,7/0.2,13/0.4,15/0.6,19/0.8,21/1.0,22;
     TBulk:=0.0,9/0.2,12/0.4,16/0.6,19.5/0.8,22/1.0,22.5;
     TRepair:=0.0,55/0.3,72/0.7,81/0.9,88/1.0,90;
     FTypTur:=Stopping,75/Visit,122/Transfer,15;
     FClaExit:=Freighter,A/Bulk,A/Tourist,B/Repair,C;
     MI[Stopping]:=5; MO[Stopping]:=6; MA[Stopping]:=8;
     MI[Visit]:=27; MO[Visit]:=40; MA[Visit]:=47;
     MI[Transfer]:=72; MO[Transfer]:=93; MA[Transfer]:=130;
     FreiBerth:=5; TourBerth:=3; BulkBerth:=2; RepairBerth:=1;
     INTI M_FreiBerth:4:0:Capacity of Freighter Berth;
     INTI M_TourBerth:4:0:Capacity of Tourist Berth;
     INTI M_BulkBerth:4:0:Capacity of Bulk Berth;
     INTI M_RepairBerth:4:0:Capacity of Repair Berth;
     F_FreiBerth:=M_FreiBerth; F_TourBerth:=M_TourBerth;
     F_BulkBerth:=M_BulkBerth; F_RepairBerth:=M_RepairBerth;

DECL TYPE TTypShip=(Freighter,Bulk,Tourist,Repair);
          TExit=(A,B,C);
          TTypTur=(Stopping,Visit,Transfer);
VAR MI,MO,MA:ARRAY[Stopping..Transfer] OF REAL;
MESSAGES Harbor(ShipType:TTypShip);
GFUNCTIONS
   FTBArr POLYG (REAL):REAL:13;
   FType FREQ (TTypShip):REAL:4;
   TFreig SPLINE (REAL):REAL:6;
   TBulk SPLINE (REAL):REAL:6;
   TRepair POLYG (REAL):REAL:5;
   FTypTur FREQ (TTypTur):REAL:4;
   FClaExit DISC (TTypShip):TExit:4;
STATISTICS
   Harbor,FreiBerth,BulkBerth,TourBerth,RepairBerth,Exit,ExitA,ExitB,ExitC;
END.
```

The preserved source maps `BulkBerth` to `TBulk(RANDOM)` and `RepairBerth` to
`TRepair(RANDOM)`; the prose sentence mentioning an inverse named `Trepair`
for Bulk is treated as a typographical slip. `FTypTur` declares a maximum of 4
points but supplies 3; GLIDER-X stores the three supplied points without
padding.

## GLIDER-X model

The runnable implementation is
[`examples/port_ships.py`](https://github.com/qu4nt/glider-x/blob/main/examples/port_ships.py).

```mermaid
flowchart LR
    H["harbor (Input)"] -->|"Ship(ship_type)"| F["frei_berth (Resource)"]
    H -->|"Ship"| T["tour_berth (Resource)"]
    H -->|"Ship"| B["bulk_berth (Resource)"]
    H -->|"Ship"| R["repair_berth (Resource)"]
    F --> D["dec_exit (Decision)"]
    T --> D
    B --> D
    R --> D
    D -->|"class A"| EA["exit_a (Exit)"]
    D -->|"class B"| EB["exit_b (Exit)"]
    D -->|"class C"| EC["exit_c (Exit)"]
    C["apply_berth_capacities (Autonomous, t=0, priority -1)"] -.->|"ctx.input + set_resource_capacity"| F
    C -.-> T
    C -.-> B
    C -.-> R
    RES["result (Autonomous, t=4320, priority 1)"] -.->|"mean_wait_* / wait_std_dev_* + ENDSIMUL"| H
```

- Three portable enums preserve the legacy declarations: `ShipType`
  (`FREIGHTER=1`, `BULK=2`, `TOURIST=3`, `REPAIR=4`), `TouristType`
  (`STOPPING=1`, `VISIT=2`, `TRANSFER=3`), and `ExitClass` (`A=1`, `B=2`,
  `C=3`).
- `Ship` is the typed message with the single required enum field
  `ship_type: ShipType`, matching the legacy `MESSAGES Harbor(ShipType:TTypShip)`.
  As in the legacy model, the tourist subtype is sampled at the Tourist pier,
  not carried as a message field; the `berth_services` table records it.
- `harbor` is an Input node in hook mode. Each activation samples a `ShipType`
  from `FType`, creates and routes a `Ship` to the matching pier, increments
  `harbor.generated`, samples the next empirical interarrival from `FTBArr`, and
  reschedules itself with `ctx.inter_activate`.
- Each pier is a `gx.Resource` with its own `service_time` callback. The
  callback samples a service duration, records one `berth_services` row, and
  returns the duration. `frei_berth`, `bulk_berth`, and `repair_berth` evaluate
  the empirical inverse curves `TFreig`, `TBulk`, and `TRepair` at a uniform
  draw. `tour_berth` samples `TouristType` from `FTypTur`, then draws a
  triangular service time from the enum-indexed `MI`, `MO`, `MA` arrays using
  `ctx.stream("service").triangular(...)`.
- `dec_exit` is a `gx.Decision` with `on_route=route_exit_class`: it looks up
  the ship's type in the exact `DISC` curve `FClaExit` and returns the matching
  `Exit` node (`A -> exit_a`, `B -> exit_b`, `C -> exit_c`).
- `result` is an Autonomous node activated at `horizon` (time 4320 by default)
  with priority 1 so same-time arrival/departure events complete first. Its
  callback publishes the eight `MSTL`/`DMSTL` wait metrics, records
  `result.reported_at`, and calls `ctx.end_simulation()`. No callback performs
  console output or file I/O.

### Scenario parameters

`PortParameters` replaces the legacy `INIT` horizon:

| Field | Default | Legacy equivalent |
|---|---|---|
| `horizon` | `4320.0` | `ACT(RESUL,180*24)`; 180 days at one hour per unit |

`PortParameters` is declared with `@gx.parameters` and
`Annotated[float, gx.Positive()]`; booleans, zero, negatives, NaN, and infinity
are rejected. `build_model(parameters)` creates a reusable model and
`run_example(parameters, seed=42, inputs=None)` builds and runs it.

### Scenario inputs for berth capacities

The four configuration-dependent pier capacities are model `ScenarioInput`
definitions, replacing the legacy interactive `INTI` prompts and
`F_*Berth:=M_*Berth` updates. They can be varied per run without editing code:

| Input | Default | Legacy equivalent | Applied to |
|---|---|---|---|
| `freighter_berths` | `5` | `M_FreiBerth` / `F_FreiBerth` | `frei_berth` |
| `tourist_berths` | `3` | `M_TourBerth` / `F_TourBerth` | `tour_berth` |
| `bulk_berths` | `2` | `M_BulkBerth` / `F_BulkBerth` | `bulk_berth` |
| `repair_berths` | `1` | `M_RepairBerth` / `F_RepairBerth` | `repair_berth` |

Each input uses declarative `gx.PositiveInt()` validation: booleans, floats,
zero, and negative values are rejected before execution. The Autonomous
`apply_berth_capacities` node is activated at time 0 with priority `-1`, before
`harbor` at priority `0`; it reads the resolved values with `ctx.input(...)` and
applies them through `ctx.set_resource_capacity(...)`. The Resource definitions
use static defaults `5/3/2/1`, and resolved values are recorded in result
metadata as `input.freighter_berths`, `input.tourist_berths`,
`input.bulk_berths`, and `input.repair_berths`. Run isolation is preserved: a
run with overrides never mutates the model, and a later run without overrides
uses the declared defaults again.

From the CLI, pass repeatable `--input NAME=VALUE` options:

```bash
uv run glider-x run examples/port_ships.py --seed 42 \
    --input freighter_berths=1 --input tourist_berths=1 \
    --input bulk_berths=1 --input repair_berths=1
```

From Python:

```python
result = run_example(
    seed=42,
    inputs={
        "freighter_berths": 1,
        "tourist_berths": 1,
        "bulk_berths": 1,
        "repair_berths": 1,
    },
)
```

### Curve initialization replacements

The legacy slash-separated `(argument, value)` pairs are declared as Python
`Curve` objects attached to the model:

```python
model.add_curve(
    gx.Curve.polyg(
        [
            (0.0, 0.5),
            (0.2, 1),
            (0.3, 2),
            (0.35, 2.5),
            (0.40, 3.5),
            (0.45, 3.9),
            (0.50, 4.1),
            (0.55, 4.8),
            (0.60, 5),
            (0.70, 5.5),
            (0.80, 6),
            (0.90, 6.25),
            (1.0, 6.5),
        ],
        name="ftbarr",
    )
)
model.add_curve(
    gx.Curve.freq(
        [
            (ShipType.FREIGHTER, 611),
            (ShipType.BULK, 423),
            (ShipType.TOURIST, 212),
            (ShipType.REPAIR, 15),
        ],
        name="ftype",
    )
)
model.add_curve(
    gx.Curve.spline(
        [(0, 7), (0.2, 13), (0.4, 15), (0.6, 19), (0.8, 21), (1, 22)],
        name="tfreig",
    )
)
model.add_curve(
    gx.Curve.spline(
        [(0, 9), (0.2, 12), (0.4, 16), (0.6, 19.5), (0.8, 22), (1, 22.5)],
        name="tbulk",
    )
)
model.add_curve(
    gx.Curve.polyg(
        [(0, 55), (0.3, 72), (0.7, 81), (0.9, 88), (1, 90)],
        name="trepair",
    )
)
model.add_curve(
    gx.Curve.freq(
        [(TouristType.STOPPING, 75), (TouristType.VISIT, 122), (TouristType.TRANSFER, 15)],
        name="ftyp_tur",
    )
)
model.add_curve(
    gx.Curve.disc(
        [
            (ShipType.FREIGHTER, ExitClass.A),
            (ShipType.BULK, ExitClass.A),
            (ShipType.TOURIST, ExitClass.B),
            (ShipType.REPAIR, ExitClass.C),
        ],
        name="fcla_exit",
    )
)
```

The legacy `MI`, `MO`, `MA` arrays are `Array.for_enum(TouristType, ...)`
instances populated from `TOURIST_TRIANGULAR_PARAMETERS`:

| Tourist subtype | `MI` (low) | `MO` (mode) | `MA` (high) |
|---|---|---|---|
| `Stopping` | `5.0` | `6.0` | `8.0` |
| `Visit` | `27.0` | `40.0` | `47.0` |
| `Transfer` | `72.0` | `93.0` | `130.0` |

#### Curve sampling conventions

The legacy program uses `FTBArr`, `TFreig`, `TBulk`, and `TRepair` as
**inverse** distribution functions (quantile functions), evaluating them at a
uniform `RANDOM` draw in `[0, 1]`; they are not probability densities or
direct CDFs. GLIDER-X preserves this convention:

| Legacy curve | GLIDER-X mode | Sampling / lookup convention | Stream key |
|---|---|---|---|
| `FTBArr` | `polyg` | Evaluate piecewise-linear inverse interarrival at one uniform draw in `[0, 1]`. | `harbor.interarrival` |
| `FType` | `freq` | `sample()` selects a `ShipType` with weights `611/423/212/15`, consuming exactly one uniform draw. | `harbor.ship_type` |
| `TFreig` | `spline` | Evaluate natural-cubic-spline inverse service time at one uniform draw in `[0, 1]`. | `frei_berth.service` |
| `TBulk` | `spline` | Evaluate natural-cubic-spline inverse service time at one uniform draw in `[0, 1]`. | `bulk_berth.service` |
| `TRepair` | `polyg` | Evaluate piecewise-linear inverse service time at one uniform draw in `[0, 1]`. | `repair_berth.service` |
| `FTypTur` | `freq` | `sample()` selects a `TouristType` with weights `75/122/15`, consuming exactly one uniform draw. | `tour_berth.tourist_type` |
| `FClaExit` | `disc` | Exact argument lookup `ShipType -> ExitClass`; no random draw; missing keys raise `CurveDomainError`. | none |
| `TRIA(MI,MO,MA)` | triangular stream draw | One uniform draw mapped through the inverse-CDF triangular distribution for the sampled subtype; no random draw for degenerate parameters. | `tour_berth.service` |

- All four inverse curves are bounded to `[0.0, 1.0]`. `Curve.evaluate()` uses
  piecewise-linear interpolation for `POLYG` and the documented natural cubic
  spline for `SPLINE`; it raises `CurveDomainError` outside the domain and never
  extrapolates or clamps. For example, a uniform draw `u = 0.5` into `FTBArr`
  evaluates to `4.1` time units between arrivals, and `u = 0.4` into `TFreig`
  evaluates to `15.0` hours of freighter service.
- `Curve.sample()` on `freq` curves accepts a supplied keyed stream and maps one
  uniform primitive through the cumulative weights; zero-weight outcomes are
  never sampled. Normalized `FType` probabilities are
  `(611, 423, 212, 15) / 1261`; `FTypTur` probabilities are
  `(75, 122, 15) / 212`.
- GLIDER-X does not reproduce legacy random sequences or legacy spline
  interpolation internals. Knot values and the inverse-CDF sampling convention
  are preserved; interior spline values follow the documented natural cubic
  spline definition, and all draws use keyed PCG64 streams.

### Random stream keys

The model uses explicit keyed streams (`<node>.<purpose>`) rather than a shared
global random stream:

| Stream key | Draw | Consumed by |
|---|---|---|
| `harbor.ship_type` | Uniform for weighted `FType` sampling | Harbor ship-type selection |
| `harbor.interarrival` | Uniform for `FTBArr` inverse-CDF evaluation | Harbor next-activation scheduling |
| `frei_berth.service` | Uniform for `TFreig` | Freighter service time |
| `bulk_berth.service` | Uniform for `TBulk` | Bulk service time |
| `repair_berth.service` | Uniform for `TRepair` | Repair service time |
| `tour_berth.tourist_type` | Uniform for weighted `FTypTur` sampling | Tourist subtype selection |
| `tour_berth.service` | Uniform for `RandomStream.triangular(low, mode, high)` | Tourist service time |

Every service start draws from its own pier's streams; tourist service starts
draw one subtype uniform and one triangular uniform. Streams are independent
and reproducible for a fixed seed, so consuming draws on one stream does not
shift another stream's sequence.

## Structured outputs

The model declares one result table recorder:

| Table | Columns | Meaning |
|---|---|---|
| `berth_services` | `arrived_at`, `started_at`, `berth`, `ship_type`, `tourist_type`, `service_time` | One row each time a pier admits a ship to service: ship creation/arrival time, service start time, pier node name, `ShipType` integer, tourist subtype integer (`1` stopping, `2` visit, `3` transfer; `0` for non-tourist), and sampled service duration. |

Ships still waiting in a pier's entry list at the horizon have no
`berth_services` row; rows correspond exactly to `resource.<berth>.admitted`
(service starts). The waiting time of a completed wait is
`started_at - arrived_at`, matching the pier's `EL_<berth>` wait statistics.

The Result node publishes the legacy `MSTL`/`DMSTL` outputs as result metrics:

| Metric | Legacy expression | Meaning |
|---|---|---|
| `mean_wait_freighter` | `MSTL(EL_FreiBerth)` | Mean completed wait in `EL_frei_berth` |
| `wait_std_dev_freighter` | `DMSTL(EL_FreiBerth)` | Sample standard deviation of completed waits |
| `mean_wait_tourist` | `MSTL(EL_TourBerth)` | Mean completed wait in `EL_tour_berth` |
| `wait_std_dev_tourist` | `DMSTL(EL_TourBerth)` | Sample standard deviation of completed waits |
| `mean_wait_bulk` | `MSTL(EL_BulkBerth)` | Mean completed wait in `EL_bulk_berth` |
| `wait_std_dev_bulk` | `DMSTL(EL_BulkBerth)` | Sample standard deviation of completed waits |
| `mean_wait_repair` | `MSTL(EL_RepairBerth)` | Mean completed wait in `EL_repair_berth` |
| `wait_std_dev_repair` | `DMSTL(EL_RepairBerth)` | Sample standard deviation of completed waits |

They are produced with `ctx.list_wait_mean(name)` and
`ctx.list_wait_std_dev(name)`: completed waits only, `None` until the first
completed wait, unbiased sample standard deviation (`n - 1`) when two or more
waits exist, and `0.0` for exactly one wait. `result.reported_at` records the
Result activation time.

Automatic kernel observers also report:

- `harbor.generated` — ships generated by the Harbor Input node.
- `resource.<berth>.capacity|admitted|departed|active|in_use.*|utilisation.*` —
  configured berth capacity and occupancy/utilisation statistics for the four
  piers.
- `queue.EL_<berth>.*`, `queue.IL_<berth>.*` — pier waiting queue and in-service
  statistics, including `wait.mean` and `wait.std_dev`.
- `exit.exit_a.*`, `exit.exit_b.*`, `exit.exit_c.*` — exit counts and sojourn
  statistics for the three exit classes.
- `simulation.end_time` — effective run horizon.

## How to run

From the repository root:

```bash
uv run glider-x validate examples/port_ships.py
uv run glider-x run examples/port_ships.py --seed 42
uv run glider-x run examples/port_ships.py --seed 42 --json
uv run glider-x run examples/port_ships.py --seed 42 --export-csv exports/example6
uv run glider-x run examples/port_ships.py --seed 42 \
    --input freighter_berths=1 --input tourist_berths=1 \
    --input bulk_berths=1 --input repair_berths=1
```

Without `--until`, the run stops at the Result node at time `4320`. A shorter
`--until` stops before the Result node (so the `mean_wait_*`/`wait_std_dev_*`
metrics and `result.reported_at` are absent); a horizon beyond `4320` still
stops at the Result node. `--export-csv` writes
`tables/berth_services.csv` alongside the text/JSON result. Export is an
explicit post-run operation; callbacks do no file I/O.

From Python:

```python
from examples.port_ships import PortParameters, build_model, run_example

result = run_example(seed=42)
print(result.value("mean_wait_freighter"))
print(result.value("wait_std_dev_freighter"))
print(result.table("berth_services").to_records()[:3])

model = build_model(PortParameters(horizon=100.0))
short_result = model.run(seed=42, inputs={"freighter_berths": 1})
```

## Reported seed-42 regression

For the default parameters and `seed=42`, the deterministic 4320-hour run
reports:

```text
harbor.generated                  = 1133
resource.frei_berth.capacity      = 5.0
resource.tour_berth.capacity      = 3.0
resource.bulk_berth.capacity      = 2.0
resource.repair_berth.capacity    = 1.0
berth_services rows               = 1133
  Freighter / frei_berth          = 557 (554 departed, 3 active)
  Bulk / bulk_berth               = 379 (379 departed, 0 active)
  Tourist / tour_berth            = 186 (183 departed, 3 active)
  Repair / repair_berth           = 11 (11 departed, 0 active)
exit.exit_a.count                 = 933
exit.exit_b.count                 = 183
exit.exit_c.count                 = 11
mean_wait_freighter               = 0.048474 (approx.)
wait_std_dev_freighter            = 0.407423 (approx.)
mean_wait_tourist                 = 6.069511 (approx.)
wait_std_dev_tourist              = 15.941447 (approx.)
mean_wait_bulk                    = 9.961899 (approx.)
wait_std_dev_bulk                 = 13.158051 (approx.)
mean_wait_repair                  = 12.066041 (approx.)
wait_std_dev_repair               = 21.195702 (approx.)
result.reported_at                = 4320.0
```

The conservation and routing invariants hold:

```text
1133 generated = 1127 exited + 0 waiting in EL_* + 6 in service in IL_*
1127 exited = 933 exit_a + 183 exit_b + 11 exit_c
933 exit_a = 554 frei_berth departed + 379 bulk_berth departed
183 exit_b = 183 tour_berth departed
11 exit_c = 11 repair_berth departed
1133 berth_services rows = 1133 service starts = 1127 exits + 6 active
```

The seed-42 tourist subtypes are 54 stopping, 113 visiting, and 19 transfer
among the 186 tourist ships. All `berth_services` waiting times
(`started_at - arrived_at`) reproduce the reported `MSTL`/`DMSTL` values when
recomputed with the documented mean and sample standard deviation.

### Capacity sensitivity

Changing only scenario inputs at `seed=42` changes queueing without changing
the ship arrival/type sequence (`harbor.generated` stays `1133`):

- With all four capacities set to `1`, only 649 ships start service by the
  horizon (646 exited, 3 in service) and 484 remain waiting in entry lists. The
  wait means change to about `1121.83` (Freighter), `693.75` (Tourist),
  `734.72` (Bulk), and `12.07` (Repair, unchanged because its default capacity
  is already `1`).
- With the high-capacity scenario `freighter_berths=20`,
  `tourist_berths=10`, `bulk_berths=10`, `repair_berths=5`, all pier wait
  means and standard deviations are `0.0`.
- With mixed overrides `freighter_berths=7`, `tourist_berths=2`,
  `bulk_berths=3`, `repair_berths=2`, the reported
  `resource.<berth>.capacity` values match the inputs exactly and each pier's
  in-service occupancy remains at or below its configured capacity.

### Statistical acceptance bands

A long-run deterministic check (`horizon=43200`, `seed=42`, about 11.5k service
starts and 1.9k tourist ships) compares observed `resource.<berth>.admitted`
shares and tourist subtype shares against the documented curve weights. Bands
are chosen at roughly 4–6 binomial standard deviations for that run length:

| Outcome | Expected | Accepted absolute band | Observed (seed 42, 43200 h) |
|---|---|---|---|
| Freighter share | `611/1261 = 0.4845` | `±0.025` | `5542/11531 = 0.4806` |
| Bulk share | `423/1261 = 0.3354` | `±0.025` | `3952/11531 = 0.3427` |
| Tourist share | `212/1261 = 0.1681` | `±0.020` | `1894/11531 = 0.1643` |
| Repair share | `15/1261 = 0.0119` | `±0.006` | `143/11531 = 0.0124` |
| Stopping share | `75/212 = 0.3538` | `±0.05` | `678/1894 = 0.3580` |
| Visit share | `122/212 = 0.5755` | `±0.05` | `1081/1894 = 0.5707` |
| Transfer share | `15/212 = 0.0708` | `±0.025` | `135/1894 = 0.0713` |

The long-run check uses service-start admissions (`11531`) rather than the
`11533` Harbor-generated ships because two bulk ships are still waiting in
`EL_bulk_berth` at the sampling horizon; the difference is negligible relative
to the bands. The bands are part of the human review checkpoint for this
example.

## GLIDER-to-GLIDER-X replacements

| Legacy GLIDER | GLIDER-X replacement |
|---|---|
| `MESSAGES Harbor(ShipType:TTypShip);` | `class Ship(gx.Message)` with required `ship_type: ShipType`; `gx.Enum` members preserve the legacy command values. |
| `Harbor (I) :: ... R:=RANDOM; IT:=FTBArr(R); ShipType:=FType; CASE ... SENDTO(...)` | `gx.Input("harbor", on_activate=harbor_arrival)` hook; samples `ShipType` via `FType.sample(ctx.stream("ship_type"))`, routes through a `dict[ShipType, Resource]`, increments `harbor.generated`, samples `FTBArr` from `ctx.stream("interarrival")`, and reschedules with `ctx.inter_activate`. |
| `FreiBerth (R) ... STAY:=TFreig(RANDOM);` and analogous `BulkBerth`/`RepairBerth` | `gx.Resource(..., service_time=serve_freighter)` callbacks; evaluate `TFreig`/`TBulk`/`TRepair` at `ctx.stream("service").uniform()`, record the service row, return the duration. |
| `TourBerth (R) :: TypTur:=FTypTur; STAY:=TRIA(MI[TypTur],MO[TypTur],MA[TypTur]);` | `serve_tourist` samples `TouristType` with `FTypTur.sample(ctx.stream("tourist_type"))`, indexes enum arrays `min_stay`, `mode_stay`, `max_stay` built with `gx.Array.for_enum(TouristType, ...)`, draws `ctx.stream("service").triangular(...)`, and records the subtype. |
| `DecExit (G) ExitA,ExitB,ExitC :: ExitClass:=FClaExit(ShipType); CASE ... SENDTO(...)` | `gx.Decision("dec_exit", on_route=route_exit_class)` performing exact `FClaExit.evaluate(ship.ship_type)` lookup and returning the mapped `gx.Exit`; explicit connections to `exit_a`, `exit_b`, `exit_c`. |
| `ExitA (E) ::`, `ExitB (E) ::`, `ExitC (E) ::` | `gx.Exit("exit_a")`, `gx.Exit("exit_b")`, `gx.Exit("exit_c")`; automatic exit count/sojourn statistics. |
| `RESUL (A) :: P:=MSTL(...); OUTG ...; P:=DMSTL(...); OUTG ...; PAUSE; ENDSIMUL;` | `gx.Autonomous("result", on_activate=report_wait_statistics)` activated at `params.horizon` with priority 1; publishes `mean_wait_*`/`wait_std_dev_*` via `ctx.list_wait_mean`/`ctx.list_wait_std_dev`, records `result.reported_at`, and calls `ctx.end_simulation()`. |
| `INIT ... FTBArr:=...; FType:=...; TFreig:=...; TBulk:=...; TRepair:=...; FTypTur:=...; FClaExit:=...;` | `model.add_curve(gx.Curve.polyg/spline/freq/disc(...))` declarations with the exact legacy points and enums; callback access via `ctx.curve(name)`. |
| `MI/MO/MA: ARRAY[Stopping..Transfer] OF REAL` | Three `gx.Array.for_enum(TouristType, default=0.0)` arrays populated from `TOURIST_TRIANGULAR_PARAMETERS`; enum members index the arrays. |
| `FreiBerth:=5; TourBerth:=3; BulkBerth:=2; RepairBerth:=1; INTI M_*...; F_*:=M_*` | Static Resource defaults `5/3/2/1` plus `ScenarioInput` definitions `freighter_berths`, `tourist_berths`, `bulk_berths`, `repair_berths` with `gx.PositiveInt()`; `apply_berth_capacities` applies overrides at time 0 before Harbor via `ctx.set_resource_capacity`. |
| `ACT(Harbor,0); ACT(RESUL,180*24);` | `model.activate(harbor, at=0.0)`, `model.activate(capacity_setup, at=0.0, priority=-1)`, and `model.activate(result_node, at=params.horizon, priority=1)`; `PortParameters.horizon = 4320.0`. |
| `OUTG` fixed-width output, `PAUSE`, `ENDSIMUL`, global `RANDOM` streams | Structured metrics/tables, text/JSON/CSV export, `ctx.end_simulation`, and explicit keyed PCG64 streams (`harbor.*`, `<berth>.service`, `tour_berth.tourist_type`). |
| `STATISTICS Harbor,FreiBerth,BulkBerth,TourBerth,RepairBerth,Exit,ExitA,ExitB,ExitC;` | Automatic kernel observers emit `harbor.generated`, `resource.*`, `queue.EL_*`/`queue.IL_*`, `exit.exit_*`, and `simulation.end_time`. |

## Acceptance evidence

Tests live in
[`tests/authoring/test_port_ships.py`](https://github.com/qu4nt/glider-x/blob/main/tests/authoring/test_port_ships.py)
and verify:

- Legacy `PortParameters` default (`4320.0`), positive-float normalization,
  validation failures, and the four scenario-input definitions with defaults
  `5/3/2/1`, legacy descriptions, unknown-name rejection, and positive-integer
  validation.
- `ShipType`, `TouristType`, and `ExitClass` enum values/names and the typed
  `Ship` message field, required-field enforcement, payload shape, and invalid
  values.
- All seven model curves: declared order, modes, exact legacy points, bounded
  domains, piecewise-linear interpolation checks, spline knot values, frequency
  probabilities, and exact `FClaExit` discrete lookup with `CurveDomainError`
  outside the declared arguments.
- Seed-42 default regression counts, table schema and tourist subtype counts,
  routing/conservation invariants, exit-class totals, capacity/occupancy bounds,
  service-time bounds, and wait mean/standard-deviation metrics recomputed from
  `berth_services` rows.
- Exact seeded stream reconstruction of every Harbor arrival time and ship
  type from `harbor.ship_type`/`harbor.interarrival`, every pier service time
  from `<berth>.service` curves, and every tourist subtype/triangular duration
  from `tour_berth.tourist_type`/`tour_berth.service`.
- Scenario-input capacity overrides applied through the time-0 Autonomous node
  without editing code, exact `resource.<berth>.capacity` mapping, low/high
  capacity sensitivity (including zero high-capacity waits and non-zero
  low-capacity waits), model reuse with default restoration, and invalid-input
  rejection.
- Long-run ship-type and tourist-subtype proportions against the documented
  curve weights within the stated 4–6 standard-deviation acceptance bands.
- Horizon reporting at `4320`, shorter `--until` stopping before Result metrics,
  longer `--until` still stopping at the Result node, and a custom horizon.
- Seeded reproducibility, different-seed variation, JSON round-trip,
  CLI `validate`, `run --json --export-csv`, CSV table round-trip, repeatable
  `--input` overrides, and invalid CLI override failure without code edits.

## Intentional differences from the legacy program

- Legacy `DecExit` is declared as a Gate `(G)` node with a `CASE` dispatch;
  GLIDER-X uses `gx.Decision` because this routing is payload-based multiway
  selection, while `gx.Gate` in GLIDER-X is an open/closed hold-and-route node.
- Legacy `Random` is one shared sequence; GLIDER-X uses independent keyed PCG64
  streams per node/purpose, preserving documented distributions and empirical
  curve semantics but not exact legacy random paths.
- Legacy spline interpolation internals are not reproduced. GLIDER-X uses the
  documented natural cubic spline through the same knots; piecewise-linear
  curves preserve both knots and interpolation values.
- Interactive `INTI` capacity prompts become validated scenario inputs applied
  at time 0 before the first arrival. There is no console interaction and no
  global `M_*`/`F_*` mutable variables.
- Legacy `OUTG`, `PAUSE`, `ENDSIMUL`, and `STATISTICS` become structured result
  metrics/tables, automatic observers, reports/exports, and
  `ctx.end_simulation()`; callbacks stay free of console/file I/O.
- The tourist subtype is not copied into the message payload (the legacy
  message field is only `ShipType`); it is sampled at the Tourist pier and
  recorded in `berth_services` for auditability.
