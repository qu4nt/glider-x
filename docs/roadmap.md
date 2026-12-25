# Roadmap

Development is incremental and organised around milestones. Each issue is
implemented on a branch and merged after human review. Scenario comparison is
part of the core and is completed before advanced examples and the web
application.

| Milestone | Outcome |
|---|---|
| **M0 — Foundation** | Repository, tooling, CI, documentation scaffold, architecture decisions, and example catalogue. |
| **M1 — Walking skeleton** | A deterministic kernel slice capable of running Example 1 (Simple Teller) from Python. |
| **M2 — Discrete network core** | Queues, gates, decisions, indexed nodes, curve functions, statistics, recorders, and Examples 2–7 and 17. |
| **M3 — Experiments and scenario comparison** | Replications, seed policies, JSON/YAML experiments, metric catalogue, paired/unpaired statistical comparison, CLI reports, and comparison packs for early examples. |
| **M4 — Advanced discrete capabilities** | Ordering, preemption, extraction, copying, assembly/synchronisation, and Examples 8–13. |
| **M5 — Continuous and hybrid simulation** | ODE state/rate API, Euler/RK4/RKF45, hybrid scheduling, delayed signals, and Examples 14–16 and 18–21. |
| **M6 — Portable models and 0.1.0** | Portable model schema v1, safe rule language, extension contracts, all-example acceptance harness, complete documentation, and the 0.1.0 release. |
| **M7 — GLIDER-X Studio** | FastAPI backend, worker execution, React/TypeScript interface, visual model editor, specification editors, run monitoring, and comparison workspace. |
| **M8 — Geospatial extension** | Optional spatial data, CRS handling, queries, routing, spatial metrics, maps, and a case study. |
| **M9 — Agent extension** | Typed tools, MCP server, audited copilot workflow, evaluation suite, and a research preview for in-model agents. |
| **M10 — Academic and consulting 1.0** | Performance, API stability, validation dossier, citable release, consulting server profile, and 1.0. |

The issue tracker contains the full breakdown. Milestone contents are refined
with the maintainer as work approaches each milestone.
