# Contributing

The development workflow and design expectations are described in
[`CONTRIBUTING.md`](https://github.com/qu4nt/glider-x/blob/main/CONTRIBUTING.md)
in the repository root.

## Local checks

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv run zensical build --strict
```

## Human review

Maintainers review and merge every pull request. Work starts from an issue, uses
a focused branch, and includes tests and documentation. Architectural changes
need an [architecture decision record](architecture/adr/index.md).
