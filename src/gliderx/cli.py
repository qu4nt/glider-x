"""Command-line interface for GLIDER-X."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from gliderx import __version__
from gliderx.authoring import Model
from gliderx.errors import AuthoringError
from gliderx.kernel.errors import KernelError
from gliderx.project import (
    Document,
    Project,
    ScenarioDefinition,
    ScenarioSnapshot,
    load_document,
)
from gliderx.reporting import export_result_tables_csv, export_result_trajectories_csv
from gliderx.spec.diagnostics import SpecValidationError
from gliderx.spec.model import ExperimentSpec, ModelSpec
from gliderx.spec.serialization import SerializationError

DESCRIPTION = "GLIDER-X: hybrid discrete-continuous simulation in Python."
DEFAULT_MODEL_ATTRIBUTE = "model"


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level command-line parser."""
    parser = argparse.ArgumentParser(prog="glider-x", description=DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    validate_parser = subparsers.add_parser(
        "validate",
        help="validate a model module or JSON/YAML document without running it",
    )
    validate_parser.add_argument(
        "target",
        help=(
            "model file or module (optionally :attribute; default attribute: model) "
            "or a .json/.yaml/.yml document"
        ),
    )
    validate_parser.add_argument(
        "--format",
        choices=("json", "yaml"),
        default=None,
        help="treat TARGET as a JSON or YAML document instead of a Python model target",
    )

    run_parser = subparsers.add_parser(
        "run", help="load a local model module, run it, and print a result report"
    )
    run_parser.add_argument(
        "target",
        help="model file or module, optionally with :attribute (default attribute: model)",
    )
    run_parser.add_argument("--seed", type=int, default=0, help="root random seed (default: 0)")
    run_parser.add_argument(
        "--until",
        type=float,
        default=None,
        help="positive simulation horizon; omit to run until no events remain",
    )
    run_parser.add_argument(
        "--cleanup",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="close the simulation session automatically after the snapshot (default: yes)",
    )
    run_parser.add_argument(
        "--json",
        action="store_true",
        help="emit the result as JSON instead of a text report",
    )
    run_parser.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="override a scenario input value (repeatable)",
    )
    run_parser.add_argument(
        "--output",
        default=None,
        metavar="PATH",
        help="also write the text/JSON result output to PATH",
    )
    run_parser.add_argument(
        "--export-csv",
        default=None,
        metavar="DIR",
        help="export result tables and trajectories as CSV under DIR/tables and DIR/trajectories",
    )
    return parser


def _split_target(target: str) -> tuple[str, str]:
    location = target
    attribute = DEFAULT_MODEL_ATTRIBUTE
    if ":" in target:
        head, tail = target.rsplit(":", 1)
        if head and tail.isidentifier():
            location = head
            attribute = tail
    return location, attribute


def _load_file_module(location: str) -> tuple[ModuleType, str]:
    path = Path(location)
    if not path.is_file():
        raise AuthoringError(f"Model file not found: {location!r}.")
    suffix = path.suffix.lower()
    if suffix == ".gld":
        raise AuthoringError(
            f"Legacy GLIDER file {location!r} is reference material and is never executed; "
            "author a Python or JSON/YAML GLIDER-X model instead."
        )
    if suffix in {".json", ".yaml", ".yml"}:
        raise AuthoringError(
            f"Document file {location!r} is not an executable Python model module; "
            "use 'glider-x validate' to validate project documents."
        )
    resolved = path.resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    module_name = f"_gliderx_model_{digest}"
    spec = importlib.util.spec_from_file_location(module_name, resolved)
    if spec is None or spec.loader is None:
        raise AuthoringError(f"Cannot load Python module from {location!r}.")
    module = importlib.util.module_from_spec(spec)
    parent = str(resolved.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module, str(resolved)


def _load_module(location: str) -> tuple[ModuleType, str]:
    if location.endswith(".py") or Path(location).is_file():
        return _load_file_module(location)
    module = importlib.import_module(location)
    return module, location


def load_model(target: str) -> Model:
    """Load a Model from a file/module target, optionally with ``:attribute``."""
    location, attribute = _split_target(target)
    try:
        module, description = _load_module(location)
    except AuthoringError:
        raise
    except Exception as exc:
        raise AuthoringError(
            f"Cannot load model module {location!r}: {type(exc).__name__}: {exc}"
        ) from exc
    if not hasattr(module, attribute):
        raise AuthoringError(
            f"Model module {description!r} has no attribute {attribute!r}. "
            "Define a Model named 'model' or use module:attribute."
        )
    candidate = getattr(module, attribute)
    if not isinstance(candidate, Model):
        raise AuthoringError(
            f"Attribute {attribute!r} in {description!r} is not a gliderx.Model "
            f"(got {type(candidate).__name__})."
        )
    return candidate


def _print_error(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)


def _format_valid_document(document: Document) -> str:
    if isinstance(document, Project):
        return f"Project {document.id!r} is valid."
    if isinstance(document, ScenarioDefinition):
        return f"Scenario definition {document.name!r} is valid."
    if isinstance(document, ScenarioSnapshot):
        return f"Scenario snapshot {document.name!r} is valid."
    if isinstance(document, ExperimentSpec):
        return f"Experiment {document.name!r} is valid."
    if isinstance(document, ModelSpec):
        return f"Model specification {document.name!r} is valid."
    return f"Result reference {document.run_id!r}:{document.replication_index} is valid."


def _run_validate(target: str, *, format: str | None = None) -> int:
    suffix = Path(target).suffix.lower()
    if format is not None or suffix in {".json", ".yaml", ".yml"}:
        document = load_document(target, format=format)
        print(_format_valid_document(document))
        return 0
    model = load_model(target)
    model.validate()
    print(f"Model {model.name!r} is valid.")
    return 0


def _parse_input_overrides(model: Model, raw_inputs: Sequence[str]) -> dict[str, object]:
    overrides: dict[str, object] = {}
    for item in raw_inputs:
        if "=" not in item:
            raise AuthoringError(f"Input override must have the form NAME=VALUE, got {item!r}.")
        name, text = item.split("=", 1)
        name = name.strip()
        if not name:
            raise AuthoringError(f"Input override is missing a name in {item!r}.")
        if name in overrides:
            raise AuthoringError(f"Scenario input {name!r} was overridden more than once.")
        definition = model.get_input(name)
        if definition is None:
            raise AuthoringError(f"Model {model.name!r} has no scenario input named {name!r}.")
        overrides[name] = definition.parse_text(text)
    return overrides


def _run_model(args: argparse.Namespace) -> int:
    model = load_model(args.target)
    overrides = _parse_input_overrides(model, args.input)
    result = model.run(
        seed=args.seed,
        until=args.until,
        cleanup=args.cleanup,
        inputs=overrides or None,
    )
    output_text = result.to_json(indent=2) if args.json else result.format_text(title=model.name)
    if args.output is not None:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(output_text + "\n", encoding="utf-8")
    if args.export_csv is not None:
        directory = Path(args.export_csv)
        export_result_tables_csv(result, directory / "tables")
        export_result_trajectories_csv(result, directory / "trajectories")
    print(output_text)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the GLIDER-X command-line interface."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "validate":
            return _run_validate(args.target, format=args.format)
        if args.command == "run":
            return _run_model(args)
    except (AuthoringError, KernelError, SerializationError, SpecValidationError) as exc:
        _print_error(str(exc))
        return 1
    except Exception as exc:
        _print_error(f"{type(exc).__name__}: {exc}")
        return 1
    parser.print_help()
    return 2
