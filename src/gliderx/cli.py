"""Command-line interface for GLIDER-X."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from gliderx import __version__
from gliderx.authoring import Model
from gliderx.errors import AuthoringError
from gliderx.kernel.errors import KernelError

DESCRIPTION = "GLIDER-X: hybrid discrete-continuous simulation in Python."
DEFAULT_MODEL_ATTRIBUTE = "model"


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level command-line parser."""
    parser = argparse.ArgumentParser(prog="glider-x", description=DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    validate_parser = subparsers.add_parser(
        "validate", help="validate a local model module without running it"
    )
    validate_parser.add_argument(
        "target",
        help="model file or module, optionally with :attribute (default attribute: model)",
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


def _run_validate(target: str) -> int:
    model = load_model(target)
    model.validate()
    print(f"Model {model.name!r} is valid.")
    return 0


def _run_model(args: argparse.Namespace) -> int:
    model = load_model(args.target)
    result = model.run(
        seed=args.seed,
        until=args.until,
        cleanup=args.cleanup,
    )
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(result.format_text(title=model.name))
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
            return _run_validate(args.target)
        if args.command == "run":
            return _run_model(args)
    except (AuthoringError, KernelError) as exc:
        _print_error(str(exc))
        return 1
    except Exception as exc:
        _print_error(f"{type(exc).__name__}: {exc}")
        return 1
    parser.print_help()
    return 2
