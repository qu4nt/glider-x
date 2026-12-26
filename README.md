# GLIDER-X

[![CI](https://github.com/qu4nt/glider-x/actions/workflows/ci.yml/badge.svg)](https://github.com/qu4nt/glider-x/actions/workflows/ci.yml)
[![Docs](https://github.com/qu4nt/glider-x/actions/workflows/docs.yml/badge.svg)](https://github.com/qu4nt/glider-x/actions/workflows/docs.yml)

**Hybrid discrete–continuous simulation for Python.**

Documentation: <https://qu4nt.github.io/glider-x/>

GLIDER-X is a Python-native reimplementation of the modelling concepts introduced
by the GLIDER simulation language. It is designed as a library first, with a
versioned portable model format, reproducible experiments and scenario
comparison, a web application for no-code modelling, and optional geospatial and
AI-agent extensions.

> **Status:** pre-alpha. The M1 walking skeleton is implemented: deterministic
> event scheduling, typed messages and lists, Input/Resource/Exit/Autonomous
> nodes, seeded random streams, statistics/observers, the Python authoring API,
> the `glider-x validate`/`run` CLI, and GLIDER Example 1 (Simple Teller).
> Further nodes, continuous simulation, and comparison/experiment tooling are
> under development.

## Design goals

- Hybrid discrete-event and continuous-time simulation.
- A small, deterministic, UI-agnostic core with no global simulation state.
- Python, JSON, and YAML authoring paths.
- Reproducible experiments and first-class scenario comparison.
- An academic-first workflow, with a professional deployment profile.
- Optional geospatial and AI-agent extensions without burdening the core.

GLIDER-X is a concept migration. It does not read or execute legacy `.gld`
files, and it does not reproduce the Turbo Pascal implementation.

## Repository layout

```text
src/gliderx/       Python package and CLI
tests/             Automated tests
docs/              Zensical documentation source
legacy/            Historical GLIDER manuals, examples, and screenshots
.github/           CI, issue templates, and pull-request template
```

The historical GLIDER material lives under [`legacy/glider/`](legacy/glider/).
See [`legacy/README.md`](legacy/README.md) for provenance and licensing details.

## Roadmap

Work is organised into milestones M0–M10 on the public
[GLIDER-X Roadmap](https://github.com/orgs/qu4nt/projects/9) project board.
Issues carry a priority label mirrored in the board's **Priority** field, and
each issue belongs to a milestone. The milestone summary is in
[`docs/roadmap.md`](docs/roadmap.md).

## Development

[`uv`](https://docs.astral.sh/uv/) manages the environment, dependencies, and
builds.

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run zensical build --strict
uv run glider-x --version
```

The documentation source is in `docs/` and uses
[Zensical](https://zensical.org/). To preview it locally:

```bash
uv run zensical serve
```

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the contribution workflow. Work is
tracked in [GitHub issues](https://github.com/qu4nt/glider-x/issues) and
organised by milestones.

## License

GLIDER-X is distributed under the **3-Clause BSD NON-AI License**. The full
terms are in [`LICENSE`](LICENSE). The license text follows the
[NON-AI-BSD3 template](https://github.com/non-ai-licenses/non-ai-licenses/blob/main/NON-AI-BSD3).

The historical GLIDER manuals, examples, and screenshots included for reference
retain the authorship and status of the original material. They are not
automatically relicensed by the GLIDER-X license; see
[`legacy/README.md`](legacy/README.md).
