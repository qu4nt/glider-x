# ADR-0002: Core and extension boundary

- Status: Accepted
- Date: 2026-12-25

## Context

The platform must support a web application, geospatial data, AI-agent tools,
and later research capabilities without turning the simulation kernel into a
large integration framework. The core must remain small, deterministic, and
usable as a library.

## Decision

The core package `gliderx` depends only on Python and NumPy and contains the
simulation kernel, model specification, authoring API, experiment engine,
statistics, comparison engine, and a minimal CLI.

Optional capabilities live in separately versioned packages or extras:

- `gliderx-web` and the web frontend for GLIDER-X Studio;
- `gliderx-geo` for geospatial data, routing, and spatial observers;
- `gliderx-agents` for agent tools, the MCP adapter, and copilot services.

The core exposes a small set of public extension seams: registered
specification types, runtime services on the execution context, observers, and
decision policies. Extensions declare identifiers and versions in the model
specification. Runs record those declarations. Missing extensions fail
validation. Extensions may not patch or import private kernel internals.

## Consequences

- Core installation stays lightweight, and core tests run without optional
  dependencies.
- Geospatial, web, and agent concerns cannot leak into kernel data structures.
- Extension contracts must be designed carefully and versioned like the core
  specification.
- Some cross-cutting features require an installed extension, which is
  reported explicitly during validation.
