# GLIDER example catalogue

The first implementation target of GLIDER-X is to run the 21 examples preserved
in `legacy/glider/glider_examples/GLIDERexamples.html` and to grow the platform
from that verified base. The examples are acceptance scenarios, not files that
GLIDER-X parses or executes.

The catalogue records what each example exercises, what reference evidence is
available, and the milestone in which it is implemented. It is refined as
individual issues are designed.

## Acceptance approach

- **Deterministic continuous examples** are checked against analytic solutions
  and the legacy output screenshots where available.
- **Stochastic examples** are checked with invariants, conservation laws,
  analytical expectations, seed-reproducibility tests, and tolerance-based
  statistical checks. Exact agreement with legacy random sequences is not
  claimed because the legacy generator is not specified in the manuals.
- **Screenshots** are available for Examples 1, 2, 3, and 14–21 under
  `legacy/glider/glider_examples/OutputExe*.jpg`. They are visual reference, not
  machine-readable golden files. Examples 4–13 have no reference images and are
  checked from their documented behaviour and independently computed results.
- **Intentional adaptations** are documented per example. Examples include
  replacing `GRAPH`, `FILE`, `OUTG`, `REPORT`, and formatted writes with
  recorders and reports; replacing `INTI`, `PAUSE`, and `MENU` with scenario
  inputs and client controls; and expressing Example 12's internal 15-run loop
  as 15 normal replications.
- **Python first, portable where practical.** Initial implementations use the
  Python API, including native callbacks where needed. Portable JSON/YAML
  versions are added for the subset the declarative format can express.

## Catalogue

| # | Example | Group | Key constructs exercised | Reference | Milestone |
|---|---|---|---|---|---|
| 1 | [Simple Teller](simple-teller.md) | Basic discrete | Input, Resource, Exit, Autonomous; `IT`, `STAY`, `ACT`, `LL`, `OUTG`, `PAUSE`, `ENDSIMUL`; exponential and Gaussian variates; statistics | Screenshot 1; [GLIDER-X migration](simple-teller.md) | M1 (done) |
| 2 | [Bureaucratic System](bureaucratic-system.md) | Basic discrete | Indexed Line and Gate nodes, typed messages, `STATE`, `BEGINSCAN`, `STOPSCAN`, `BER`, `UNIFI`, indexed `ACT`, global arrays | Screenshot 2; [GLIDER-X migration](bureaucratic-system.md) | M2 (done) |
| 3 | [Graphing the Values of a Queue](queue-graph.md) | Basic discrete | Queue-length trajectory, `GRAPH`, `LL(EL)`, exponential variates, autonomous observer, statistical mean | Screenshot 3; [GLIDER-X migration](queue-graph.md) | M2 (done) |
| 4 | [Bank Teller with Two Functions](bank-teller.md) | Basic discrete | Typed procedure enum selector + explicit native handler dispatch, `ERLG`, `GAUSS`, `NORM`, `UNIF`, `BER`, conditional routing, balance ledger, result reporting | Documented behaviour; [GLIDER-X migration](bank-teller.md) | M2 (done) |
| 5 | [Filing the Values of a Queue](queue-file.md) | Basic discrete | Sampled time series recorded from Input and Exit, `FILE`, `LL`, exponential variates | Documented behaviour; [GLIDER-X migration](queue-file.md) | M2 (done) |
| 6 | [Port with Four Kinds of Ships](port-ships.md) | Basic discrete | `GFUNCTIONS` with `DISC`, `POLYG`, `SPLINE`, and `FREQ`; enums; arrays; parametric capacities; `MSTL` and `DMSTL`; multi-exit routing | Documented behaviour; [GLIDER-X migration](port-ships.md) | M2 (done) |
| 7 | [System with Three Queues](three-queues.md) | Basic discrete | Line, Gate, Decision, Resource; custom release routing; `TABLES`/`TAB`; `FILE`; `EXPER`; `GFUNCTIONS`; enum fields; stream seeds; priority-ready queue | Documented behaviour; [GLIDER-X migration](three-queues.md) | M2 (done) |
| 8 | Processing Parts with Temperature Adjusting | Advanced discrete | Preemption, custom `RELEASE`, list scans and mutation, `FIRST` insertion, `REPORT`, `ENTR`, `STOPSCAN`, stream selection | Documented behaviour | M4 |
| 9 | Cast from the Bottom System to Produce Steel Ingots | Advanced discrete | Two-dimensional arrays, `ASSEMBLE(ELIM, 2, TRUE)`, assembly counts, multi-stage resources, campaign loop | Documented behaviour | M4 |
| 10 | Machine with Faults | Advanced discrete | Resource extraction with `REL`, cancellation of a scheduled departure, fault event, remaining processing time, resume | Documented behaviour | M4 |
| 11 | Assemble Process with Synchronization | Advanced discrete | Indexed resources, `COPYMESS`, `SYNCHRONIZE(2, EQUFIELD)`, `ASSEMBLE` with group keys, indexed destinations | Documented behaviour | M4 |
| 12 | Critical Path | Advanced discrete | Assembly-based precedence, branching activities, repeated runs, network calculation in the exit node | Documented behaviour | M4 |
| 13 | Bus Route | Advanced discrete | Indexed stops and resources, `ASSEMBLE`, `DISASSEMBLE`, message `UPDATE`, loaded passenger groups, cyclic routing, detailed trace option | Documented behaviour | M4 |
| 14 | Prey–Predator System | Continuous / hybrid | Coupled ODEs, continuous states, phase-space and time plots, restartable continuous node, optional logistic variant | Screenshot 14 | M5 |
| 15 | Perturbed Ecological System | Continuous / hybrid | Multi-equation ODEs, `RETARD`, scheduled perturbation and deactivation, continuous states modified by autonomous nodes | Screenshot 15 | M5 |
| 16 | Dynamic System: Oscillating Gate | Continuous / hybrid | Second-order system rewritten as first-order ODEs, phase plot, time plot, step size | Screenshot 16 | M5 |
| 17 | [Normal and Antithetic Queue](antithetic-queue.md) | Basic discrete | Normal and antithetic random streams, stream selection, `CLRSTAT`, queue-length recording, variance reduction | Screenshot 17; [GLIDER-X migration](antithetic-queue.md) | M2 (done) |
| 18 | Tanker Port | Continuous / hybrid | Indexed continuous states, logic in continuous nodes, hybrid resource coupling, `REL`, `DOEVENT`, late state events, monitoring and reports | Screenshot 18 | M5 |
| 19 | Pilot Ejection from a Plane | Continuous / hybrid | `METHOD(RK4)`, conditional active equations, trigonometric functions, trajectory graph, scheduled completion | Screenshot 19 | M5 |
| 20 | Lorenz Attractor | Continuous / hybrid | Three coupled ODEs, phase-space projection, fixed integration step, chaos sensitivity | Screenshot 20 | M5 |
| 21 | Forrester World Model | Continuous / hybrid | Large coupled ODE system, many `GFUNCTIONS`, multiple `RETARD` delays, auxiliary variables, scaled trajectory plots | Screenshot 21 | M5 |

## Implementation notes and risks

- **Example 7** contains a commented-out `ORDER` instruction. GLIDER-X
  implements the active FIFO/gate/decision model first and keeps `qg` FIFO
  with the legacy `priority` field and ascending priority key ready, so priority
  ordering can be enabled in M4 by switching the Line discipline.
- **Example 17** pairs a normal and antithetic view of one keyed stream rather
  than using the legacy negative `RN` seed; trajectories cover the full run
  while `CLRSTAT` (at `warmup_time`) resets only automatic statistics and the
  post-warm-up summary window.
- **Example 8** uses `REPORT` blocks and direct list scanning; both need a
  clean object-oriented API rather than raw list surgery.
- **Example 10** removes a message from a resource and cancels its pending
  departure. Allocation tokens and cancellation handles are the direct
  GLIDER-X equivalents of the legacy `REL` operation.
- **Example 12** should not reset simulation time inside a run. The 15 legacy
  iterations become 15 replications handled by the experiment engine.
- **Example 13** uses assembly and disassembly to represent passengers inside a
  bus. Batch identity and message update rules are the critical semantics.
- **Example 18** is the hardest hybrid integration case and is scheduled after
  both the advanced discrete and continuous infrastructure.
- **Examples 15 and 21** combine continuous integration, delayed effects, and
  discrete events; numerical tolerances must be chosen with convergence tests
  rather than by matching screenshot values.
