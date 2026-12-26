# Contributing to GLIDER-X

Thank you for considering a contribution. GLIDER-X is developed in small,
reviewable steps with a human maintainer in the loop.

## Workflow

1. Pick an issue from the backlog or open an issue to discuss a proposal first.
2. Create a branch from `main`, for example `issue/42-short-description`.
3. Make a focused change with tests and documentation.
4. Run the local checks:

   ```bash
   uv sync
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   uv run pytest
   uv run zensical build --strict
   ```

5. Open a pull request that links the issue and explains the behaviour changed.
6. Wait for review. Maintainers merge pull requests; do not push directly to
   `main`.

Pull requests must pass the required CI checks: linting, typing, docs/package
build, and tests on Ubuntu and Windows with Python 3.12 and 3.14. macOS tests
run in a separate, optional workflow on pushes to `main`, on a weekly schedule,
and on manual `workflow_dispatch` runs. They are not required for pull requests
because GitHub-hosted macOS runners are often unavailable for PR checks.

Architecture decisions that affect the kernel, model specification, statistics,
or extension contracts require an ADR under `docs/architecture/adr/` before or
alongside implementation.

## Design expectations

- Keep the core independent of web, geospatial, and AI-agent concerns.
- Preserve deterministic behaviour for a fixed model, experiment, seed, and
  engine version.
- Make statistical and numerical methods explicit and documented.
- Do not use `eval` or `exec` to evaluate portable model expressions.
- Record intentional differences from legacy GLIDER behaviour in the relevant
  issue, example documentation, or ADR.
- Add regression tests for every bug fix.

## Legacy material

Files under `legacy/glider/` are a preserved historical reference. Do not edit
or reformat them in code changes. Corrections and provenance notes belong in
`legacy/README.md` or the new documentation.

## Licensing

By contributing, you agree that your contributions are provided under the
project's [3-Clause BSD NON-AI License](LICENSE). Do not contribute material
that you do not have the right to submit under these terms.
