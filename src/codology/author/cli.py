"""Command-line entry point for static model checks and canonical IR export."""

from __future__ import annotations

import argparse
import importlib.util
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from codology.author.compiler_api import (
    CompilerExportError,
    Diagnostic,
    check,
    export,
    export_structural_ir,
)
from codology.declarations import Module
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey


def _empty_roots() -> list[DefinitionKey]:
    return []


@dataclass
class _Arguments(argparse.Namespace):
    command: str = ""
    model: Path | None = None
    roots: list[DefinitionKey] = field(default_factory=_empty_roots)
    out: Path | None = None


class _ModelLoadError(Exception):
    """A model file could not be imported or did not define an ownership group."""


def _parse_root(value: str) -> DefinitionKey:
    identity, separator, version = value.rpartition("@")
    if not separator or not identity or not version:
        raise argparse.ArgumentTypeError("root must be formatted as identity@version")
    return DefinitionKey(identity, version)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codology")
    commands = parser.add_subparsers(dest="command", required=True)

    check_parser = commands.add_parser("check", help="validate a model")
    check_parser.add_argument("--model", type=Path, required=True, metavar="PATH")

    export_parser = commands.add_parser("export", help="export canonical IR")
    export_parser.add_argument("--model", type=Path, required=True, metavar="PATH")
    export_parser.add_argument(
        "--root",
        dest="roots",
        action="append",
        required=True,
        type=_parse_root,
        metavar="IDENTITY@VERSION",
    )
    export_parser.add_argument("--out", type=Path, metavar="PATH")

    structural_export_parser = commands.add_parser(
        "export-structural",
        help="export canonical structural IR v2",
    )
    structural_export_parser.add_argument("--model", type=Path, required=True, metavar="PATH")
    structural_export_parser.add_argument(
        "--root",
        dest="roots",
        action="append",
        required=True,
        type=_parse_root,
        metavar="IDENTITY@VERSION",
    )
    structural_export_parser.add_argument("--out", type=Path, metavar="PATH")
    return parser


def _load_model(path: Path) -> tuple[ModuleDeclarations, ...]:
    if not path.is_file():
        raise _ModelLoadError(f"model file does not exist: {path}")

    module_name = f"_codology_model_{uuid.uuid4().hex}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise _ModelLoadError(f"cannot load model file: {path}")
        model = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = model
        spec.loader.exec_module(model)
    except _ModelLoadError:
        sys.modules.pop(module_name, None)
        raise
    except Exception as error:
        sys.modules.pop(module_name, None)
        raise _ModelLoadError(f"could not import model {path}: {error}") from None

    groups = tuple(value for value in vars(model).values() if isinstance(value, ModuleDeclarations))
    if groups:
        return groups

    module_classes: list[type[Module]] = []
    for value in vars(model).values():
        if (
            isinstance(value, type)
            and value is not Module
            and issubclass(value, Module)
            and value.__module__ == model.__name__
        ):
            module_classes.append(value)
    if not module_classes:
        raise _ModelLoadError(f"model file has no Module declaration: {path}")
    return tuple(
        ModuleDeclarations(module_class, module_class.exports) for module_class in module_classes
    )


def _format_diagnostic(group: str, message: str, location: str | None) -> str:
    text = f"{group}: {message}"
    return f"{text} ({location})" if location is not None else text


def _print_diagnostics(diagnostics: Sequence[Diagnostic], stream: TextIO) -> None:
    for diagnostic in diagnostics:
        print(
            _format_diagnostic(diagnostic.group, diagnostic.message, diagnostic.location),
            file=stream,
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its slice-level process exit code."""
    arguments = _parser().parse_args(
        list(argv) if argv is not None else None,
        namespace=_Arguments(),
    )
    if arguments.model is None:
        raise AssertionError("argparse accepted a command without --model")
    try:
        modules = _load_model(arguments.model)
    except _ModelLoadError as error:
        print(f"codology: {error}", file=sys.stderr)
        return 2

    if arguments.command == "check":
        report = check(modules)
        if not report.ok:
            _print_diagnostics(report.diagnostics, sys.stdout)
            return 1
        print("ok")
        return 0

    if arguments.command in ("export", "export-structural"):
        try:
            payload = (
                export_structural_ir(modules, arguments.roots)
                if arguments.command == "export-structural"
                else export(modules, arguments.roots)
            )
        except CompilerExportError as error:
            _print_diagnostics(error.diagnostics, sys.stderr)
            return 1
        try:
            if arguments.out is None:
                sys.stdout.buffer.write(payload)
            else:
                arguments.out.write_bytes(payload)
        except OSError as error:
            print(f"codology: could not write output: {error}", file=sys.stderr)
            return 2
        return 0

    raise AssertionError(f"unexpected command: {arguments.command}")


if __name__ == "__main__":
    raise SystemExit(main())
