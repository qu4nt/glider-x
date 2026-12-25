# ADR-0007: Web platform and execution isolation

- Status: Proposed
- Date: 2026-12-25

## Context

GLIDER-X Studio must let users without programming experience build models in a
browser. It also needs to run experiments, show live progress, and support
comparison workspaces. Executing untrusted Python inside the web service would
turn the platform into a remote-code-execution risk.

## Decision

- The backend is a FastAPI application that shares an application-service layer
  with the CLI and agent tools. OpenAPI generates the TypeScript client.
- The frontend is a React and TypeScript single-page application built with
  Vite. It uses a graph canvas for networks, schema-aware JSON/YAML editors,
  plotting libraries, and (with the geospatial extension) MapLibre and deck.gl.
- Simulations execute in separate worker processes, never inside the ASGI event
  loop. Jobs expose progress, logs, cancellation, and live observations, using
  server-sent events for one-way streams.
- Local-first deployments use SQLite and filesystem artifacts behind repository
  interfaces. A PostgreSQL and object-storage adapter can support consulting
  deployments later.
- The web service runs portable models only. It never executes uploaded Python
  code. Native Python components remain a local, trusted-user feature.

The detailed frontend stack and storage schema are confirmed in Milestone M7.

## Consequences

- The browser application is safe to expose to students and external users
  within configured resource limits.
- Native-component examples are bundled as trusted built-in models or remain
  local; they cannot be edited as Python through the web application.
- Long simulations do not block API requests, and progress can be streamed to
  the comparison and run-monitoring interfaces.
