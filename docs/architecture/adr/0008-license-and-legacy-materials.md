# ADR-0008: License and legacy materials

- Status: Accepted
- Date: 2026-12-25

## Context

GLIDER-X is a new implementation of concepts documented in historical GLIDER
manuals and illustrated by legacy examples. Those historical materials were
created by the GLIDER group and do not carry a license permitting
redistribution. The maintainers also want to prevent the new source code from
being used to train or improve machine-learning systems.

## Decision

- New GLIDER-X code and original documentation are licensed under the
  **3-Clause BSD NON-AI License**, using the `NON-AI-BSD3` template from the
  `non-ai-licenses` project. The full text is in `LICENSE`; the package metadata
  identifies it as `LicenseRef-3-Clause-BSD-NON-AI` because it is not an SPDX
  license.
- Historical manuals, examples, and screenshots are kept in
  `legacy/glider/` as an unmodified reference. They are not relicensed by the
  GLIDER-X license.
- The repository remains private until the maintainers confirm redistribution
  permissions for the historical material or remove it from any public release.
- Attribution to the GLIDER group is retained in documentation and released
  material.

## Consequences

- Public package distribution can include only GLIDER-X code and original
  documentation unless legacy permissions are confirmed.
- Contributions are accepted under the project license.
- The custom license identifier may require special handling by package indexes
  and license-scanning tools; the `LICENSE` file is the authoritative text.
