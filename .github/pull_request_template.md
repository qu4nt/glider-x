## Summary

<!-- Describe the change and why it is needed. -->

Closes #

## What changed

-

## Verification

- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run pyright`
- [ ] `uv run pytest`
- [ ] `uv run zensical build --strict` (when docs or public API changed)

## Human review checklist

- [ ] Behaviour matches the linked issue and acceptance criteria.
- [ ] Any intentional difference from legacy GLIDER behaviour is documented.
- [ ] No private kernel internals are imported by extensions or clients.
- [ ] Tests cover the important success and failure paths.
