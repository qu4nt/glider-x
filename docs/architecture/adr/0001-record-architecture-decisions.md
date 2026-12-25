# ADR-0001: Record architecture decisions

- Status: Accepted
- Date: 2026-12-25

## Context

GLIDER-X reimplements concepts from a decades-old simulation language while
introducing new requirements: portable models, a web application, scenario
comparison, geospatial analysis, and AI-agent integration. Several legacy
behaviours are ambiguous or unsuitable for a modern library, so the reasoning
behind structural choices must remain visible to maintainers and users.

## Decision

Significant architectural decisions are recorded as ADRs under
`docs/architecture/adr/` using a lightweight context/decision/consequences
format. A decision is recorded when it changes the kernel, model
specification, statistical methods, extension contracts, or licensing and
provenance rules.

## Consequences

- Maintainers can trace why GLIDER-X matches or intentionally differs from
  GLIDER.
- Proposed decisions can be refined during implementation before becoming
  accepted.
- Superseded decisions remain available with an updated status.
