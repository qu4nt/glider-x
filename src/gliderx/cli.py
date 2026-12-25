"""Command-line interface for GLIDER-X."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from gliderx import __version__

DESCRIPTION = "GLIDER-X: hybrid discrete-continuous simulation in Python."


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level command-line parser."""
    parser = argparse.ArgumentParser(prog="glider-x", description=DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the GLIDER-X command-line interface."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
