# GLIDER-X

**Hybrid discrete–continuous simulation for Python.**

GLIDER-X reimplements the modelling concepts of the GLIDER simulation language
as a modern Python library. It is intended for academic research and teaching
first, and as a foundation for professional consulting applications second.

!!! warning "Pre-alpha"

    Milestone M1 is implemented: the deterministic discrete-event kernel, typed
    messages and lists, Input/Resource/Exit/Autonomous nodes, seeded random
    streams, statistics/observers, the Python authoring API, the CLI, and
    [Example 1: Simple Teller](examples/simple-teller.md) run end to end. Further
    nodes, continuous simulation, and experiment/comparison tooling are under
    development. Milestones and progress are tracked in the
    [roadmap](roadmap.md) and the GitHub issue tracker.

## What GLIDER-X aims to provide

- A deterministic hybrid simulation kernel for discrete-event and
  continuous-time models.
- An object-oriented Python API for writing reusable model components.
- Versioned JSON and YAML representations for portable models, scenarios, and
  experiments.
- Reproducible experiments and **scenario comparison** as a core capability.
- A web application, **GLIDER-X Studio**, for building and running models
  without programming.
- Optional geospatial and AI-agent extensions that do not complicate the core.

## Related material

- [Example catalogue](examples/catalogue.md) — the 21 GLIDER examples and how
  they drive the first implementation phase.
- [Architecture overview](architecture/index.md) — layers, boundaries, and
  extension seams.
- [Roadmap](roadmap.md) — milestones from foundation to 1.0.
- [Legacy GLIDER archive](https://github.com/qu4nt/glider-x/tree/main/legacy) —
  preserved manuals and examples used as historical reference.

GLIDER-X is a concept migration. It does not aim to execute legacy `.gld`
programs or reproduce the Turbo Pascal implementation.
