"""Packaged JSON Schema documents for GLIDER-X project and spec versions.

The schema files are Draft 2020-12 documents. They are shipped as package
resources so tools can inspect or validate them without reading repository
files. Runtime project validation uses the same rules and additionally checks
semantic constraints such as unique names and cross-document references.
"""

from __future__ import annotations

import json
from functools import cache
from importlib.resources import files
from typing import cast

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
"""JSON Schema dialect used by the packaged schemas."""

SCHEMA_VERSION = "0.1"
"""Document schema version currently published in ``v0.1``."""

SCHEMA_BASE_URI = f"https://qu4nt.github.io/glider-x/schemas/v{SCHEMA_VERSION}/"
"""Base URI for published schema identifiers."""

SCHEMA_FILES: dict[str, str] = {
    "common": "common.schema.json",
    "experiment": "experiment.schema.json",
    "model": "model.schema.json",
    "project": "project.schema.json",
    "result_reference": "result-reference.schema.json",
    "result_store": "result-store.schema.json",
    "scenario": "scenario.schema.json",
    "scenario_definition": "scenario-definition.schema.json",
}
"""Packaged schema kind to file-name mapping."""


def _schema_file_name(kind: str) -> str:
    try:
        return SCHEMA_FILES[kind]
    except KeyError as exc:
        known = ", ".join(sorted(SCHEMA_FILES))
        raise ValueError(f"Unknown schema kind {kind!r}; expected one of {known}.") from exc


@cache
def _schema_text(kind: str) -> str:
    resource = files("gliderx.schemas").joinpath(f"v{SCHEMA_VERSION}", _schema_file_name(kind))
    return resource.read_text(encoding="utf-8")


def schema_document(kind: str) -> dict[str, object]:
    """Return a fresh copy of a packaged JSON Schema document.

    Args:
        kind: One of ``common``, ``project``, ``model``, ``scenario``,
            ``scenario_definition``, ``experiment``, or ``result_reference``.

    Raises:
        ValueError: If ``kind`` is not a packaged schema.
    """
    document = json.loads(_schema_text(kind))
    if not isinstance(document, dict):
        raise ValueError(f"Packaged schema {kind!r} is not a JSON object.")
    return cast("dict[str, object]", document)


def schema_uri(kind: str) -> str:
    """Return the published ``$id`` URI for a packaged schema."""
    schema_id = schema_document(kind).get("$id")
    if not isinstance(schema_id, str):
        raise ValueError(f"Packaged schema {kind!r} has no string $id.")
    return schema_id


def schema_documents() -> dict[str, dict[str, object]]:
    """Return fresh copies of every packaged schema keyed by schema kind."""
    return {kind: schema_document(kind) for kind in sorted(SCHEMA_FILES)}


__all__ = [
    "SCHEMA_BASE_URI",
    "SCHEMA_DRAFT",
    "SCHEMA_FILES",
    "SCHEMA_VERSION",
    "schema_document",
    "schema_documents",
    "schema_uri",
]
