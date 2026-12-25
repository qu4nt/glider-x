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
  GLIDER-X license and are excluded from all built packages and releases.
- Attribution to the GLIDER group is retained in documentation and released
  material.
- On 2026-12-25 the maintainer made the repository public. The historical
  material is included as attributed reference only; redistribution permissions
  are not separately recorded. If a rights holder requests removal or
  adjustment, maintainers will address it promptly. The GLIDER-X code license
  does not apply to the historical material.

## Consequences

- Public package distribution can include only GLIDER-X code and original
  documentation unless legacy permissions are confirmed.
- Contributions are accepted under the project license.
- The custom license identifier may require special handling by package indexes
  and license-scanning tools; the `LICENSE` file is the authoritative text.
