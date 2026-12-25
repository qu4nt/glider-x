# Historical GLIDER material

This directory preserves the source materials of the original GLIDER project
that were available when GLIDER-X development started.

## Contents

- `glider/gliweb/` — GLIDER Simulation Language reference manual landing page.
- `glider/manual/` through `glider/manual12/` — reference manual chapters and
  references, including material revised in 1998 and 2001.
- `glider/glider_examples/GLIDERexamples.html` — 21 GLIDER example models with
  explanations, programming notes, and links to output screenshots.
- `glider/glider_examples/OutputExe*.jpg` — screenshots of legacy outputs for
  Examples 1, 2, 3, and 14–21.

The GLIDER language and manuals were developed by the GLIDER group at the
Universidad de Los Andes (Mérida, Venezuela), including Carlos Domingo, Marisela
Hernández, Giorgio Tonella, Marta Sananes, and others. See the manuals and the
references chapter for the full record.

## Purpose

These files are an immutable historical reference. They are not part of the
GLIDER-X runtime, are not parsed by GLIDER-X, and are excluded from the Python
package. The new project reimplements the documented modelling concepts in
Python and does not aim to run legacy `.gld` programs.

Do not edit or reformat files in this directory. Add provenance notes or
corrections in this README, and put new documentation under `docs/`.

## Licensing and redistribution

The historical manuals, examples, and images remain the work of their original
authors. They are included in this public repository as historical reference
for the migration, with attribution to the GLIDER group, and are **not**
relicensed by the [GLIDER-X license](../LICENSE). The GLIDER-X license applies
to the new code, documentation, and other original material created for
GLIDER-X.

Redistribution permissions for the historical material are not separately
recorded in this repository. If you are a rights holder and believe an item
should not be included here, please open an issue or contact the maintainers so
it can be addressed promptly. The material is excluded from all built packages
and releases.
