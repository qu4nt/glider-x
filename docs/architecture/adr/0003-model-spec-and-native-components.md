# ADR-0003: Versioned model specification and native components

- Status: Accepted
- Date: 2026-12-25

## Context

Models must be authorable in Python, portable as JSON or YAML, and editable in a
web application that does not execute user Python code. Arbitrary Python
callbacks are essential for advanced models, but they cannot be serialized or
executed safely in a browser-facing service.

## Decision

All runs execute a validated, versioned model specification. The Python
object-oriented API builds this specification and may attach **native**
components: Python callbacks whose behaviour is trusted and executed in-process.
Native components are explicitly marked and are not representable in portable
JSON or YAML. Portable models use only the declarative subset: typed nodes,
policies, a safe expression and rule language, and ODE definitions.

JSON is the canonical serialization; YAML uses the same schema. The schema has
its own version and migration mechanism independent of the package version.
Portable expressions are interpreted from the specification without `eval` or
`exec`.

## Consequences

- Python, JSON/YAML, and the web application share one execution engine.
- Advanced examples can rely on Python callbacks initially and gain portable
  versions only where the declarative subset suffices.
- Round-tripping a Python model to JSON/YAML must report native components
  rather than dropping them silently.
- The safe expression language must remain deliberately limited; it is not a
  general-purpose programming language.
