"""Command-line entry point for static model checks, IR export and package generation."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, NoReturn, TextIO

from codology.author.compiler_api import (
    CompilerExportError,
    Diagnostic,
    check,
    export,
    export_structural_ir,
)
from codology.author.generate_api import (
    GENERATE_ERROR_CODES,
    GENERATE_TARGETS,
    GenerateDiagnostic,
    GenerateError,
    contains_absolute_path_text,
    generate_package,
    scrub_absolute_path_message,
    starts_with_absolute_root,
)
from codology.declarations import Module
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey

_INVALID_INPUT_CODES = (GENERATE_ERROR_CODES - {"generation_failed"}) | {"invalid_arguments"}

_GENERATE_EPILOG = (
    "Exit codes: 0 success; 1 invalid input (target, options, IR or malformed --option); "
    "2 cannot-complete (generation or filesystem failure) or CLI usage. "
    "With --json, stdout carries only canonical JSON: GeneratedPackage on success, "
    "GenerateDiagnostic on failure. Without --json, human text goes to stdout "
    "(success) or stderr (failure)."
)


def _empty_roots() -> list[DefinitionKey]:
    return []


def _empty_options() -> list[str]:
    return []


@dataclass
class _Arguments(argparse.Namespace):
    command: str = ""
    model: Path | None = None
    roots: list[DefinitionKey] = field(default_factory=_empty_roots)
    out: Path | None = None
    ir: Path | None = None
    target: str | None = None
    options: list[str] = field(default_factory=_empty_options)
    json_output: bool = False


def _argv_element_is_path_like(element: str) -> bool:
    if contains_absolute_path_text(element):
        return True
    key, separator, value = element.partition("=")
    return bool(separator) and key.startswith("-") and starts_with_absolute_root(value)


def _scrub_usage_message(message: str, argv: Sequence[str] = ()) -> str:
    """Replace verbatim path-like argv elements, then apply text-layer scrubbing."""
    safe = message
    path_elements = sorted(
        {element for element in argv if element and _argv_element_is_path_like(element)},
        key=len,
        reverse=True,
    )
    for element in path_elements:
        safe = safe.replace(element, "absolute-path-string")
    return scrub_absolute_path_message(safe)


class _CliParser(argparse.ArgumentParser):
    machine_json: ClassVar[bool] = False
    argv_tokens: ClassVar[tuple[str, ...]] = ()

    def error(self, message: str) -> NoReturn:
        safe_message = _scrub_usage_message(message, _CliParser.argv_tokens)
        if _CliParser.machine_json:
            _write_machine(
                GenerateDiagnostic(
                    code="usage_error",
                    message=safe_message,
                    path="arguments",
                    stage="input",
                ).to_json()
            )
            self.exit(2)
        super().error(safe_message)


class _ModelLoadError(Exception):
    """A model file could not be imported or did not define an ownership group."""


def _parse_root(value: str) -> DefinitionKey:
    identity, separator, version = value.rpartition("@")
    if not separator or not identity or not version:
        raise argparse.ArgumentTypeError("root must be formatted as identity@version")
    return DefinitionKey(identity, version)


def _parser() -> argparse.ArgumentParser:
    parser = _CliParser(prog="codology")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_CliParser)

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

    generate_parser = commands.add_parser(
        "generate",
        help="generate a domain package from checked structural IR /2",
        description="Write the complete Rust or TypeScript package from the Python generate API.",
        epilog=_GENERATE_EPILOG,
    )
    generate_parser.add_argument("--ir", type=Path, required=True, metavar="PATH")
    generate_parser.add_argument(
        "--target",
        required=True,
        metavar="TARGET",
        help=f"package target: {', '.join(sorted(GENERATE_TARGETS))}",
    )
    generate_parser.add_argument("--out", type=Path, required=True, metavar="DIR")
    generate_parser.add_argument("--json", dest="json_output", action="store_true")
    generate_parser.add_argument(
        "--option",
        dest="options",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="typed GenerateOptions entry (JSON literal or plain string); repeatable",
    )
    return parser


def _write_machine(payload: bytes) -> None:
    sys.stdout.buffer.write(payload + b"\n")
    sys.stdout.buffer.flush()


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.name


def _finish_failure(diagnostic: GenerateDiagnostic, json_mode: bool) -> int:
    if json_mode:
        _write_machine(diagnostic.to_json())
    else:
        print(f"codology: {GenerateError(diagnostic)}", file=sys.stderr)
    return 1 if diagnostic.code in _INVALID_INPUT_CODES else 2


def _parse_cli_options(
    items: Sequence[str],
) -> tuple[dict[str, object], GenerateDiagnostic | None]:
    mapping: dict[str, object] = {}
    for item in items:
        name, separator, raw = item.partition("=")
        if not separator or not name:
            return {}, GenerateDiagnostic(
                code="invalid_arguments",
                message="option must be formatted as NAME=VALUE",
                path="options",
                stage="input",
            )
        try:
            mapping[name] = json.loads(raw)
        except (ValueError, RecursionError):
            mapping[name] = raw
    return mapping, None


def _ensure_dir(directory: Path, created: list[Path]) -> None:
    missing: list[Path] = []
    cursor = directory
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    for item in reversed(missing):
        item.mkdir()
        created.append(item)


def _write_package(output_dir: Path, files: Mapping[str, bytes]) -> None:
    """Stage the complete package, then commit with backup/rollback on any I/O failure."""
    created_dirs: list[Path] = []
    try:
        _ensure_dir(output_dir.parent, created_dirs)
        with tempfile.TemporaryDirectory(
            prefix=".codology-generate-", dir=output_dir.parent
        ) as temp_name:
            temp = Path(temp_name)
            stage = temp / "package"
            backups = temp / "backup"
            stage.mkdir()
            backups.mkdir()

            prepared: list[tuple[Path, Path, Path | None]] = []
            for index, (relative, content) in enumerate(files.items()):
                staged = stage / relative
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(content)
                target = output_dir / relative
                backup: Path | None = None
                if target.is_symlink() or target.exists():
                    if target.is_symlink() or not target.is_file():
                        raise OSError(f"output path is not a regular file: {relative}")
                    backup = backups / str(index)
                    shutil.copy2(target, backup)
                prepared.append((target, staged, backup))

            committed: list[tuple[Path, Path | None]] = []
            try:
                for target, staged, backup in prepared:
                    _ensure_dir(target.parent, created_dirs)
                    os.replace(staged, target)
                    committed.append((target, backup))
            except OSError:
                for target, backup in reversed(committed):
                    if backup is not None:
                        os.replace(backup, target)
                    else:
                        target.unlink(missing_ok=True)
                raise
    except OSError:
        for directory in reversed(created_dirs):
            with contextlib.suppress(OSError):
                directory.rmdir()
        raise


def _run_generate(arguments: _Arguments, json_mode: bool) -> int:
    if arguments.ir is None or arguments.target is None or arguments.out is None:
        raise AssertionError("argparse accepted generate without --ir/--target/--out")

    try:
        raw_ir = arguments.ir.read_bytes()
    except OSError as error:
        return _finish_failure(
            GenerateDiagnostic(
                code="input_read_failed",
                message=f"could not read IR file: {error.strerror or type(error).__name__}",
                path=_display_path(arguments.ir),
                stage="input",
            ),
            json_mode,
        )

    options, parse_error = _parse_cli_options(arguments.options)
    if parse_error is not None:
        return _finish_failure(parse_error, json_mode)

    try:
        package = generate_package(raw_ir, target=arguments.target, options=options)
    except GenerateError as error:
        return _finish_failure(error.diagnostic, json_mode)

    try:
        _write_package(arguments.out, package.files)
    except OSError as error:
        return _finish_failure(
            GenerateDiagnostic(
                code="output_write_failed",
                message=(
                    f"could not write generated package: {error.strerror or type(error).__name__}"
                ),
                path=_display_path(arguments.out),
                stage="generation",
            ),
            json_mode,
        )

    if json_mode:
        _write_machine(package.to_json())
    else:
        print(
            f"generated {package.target} package: {len(package.files)} files, "
            f"digest {package.digest} -> {_display_path(arguments.out)}"
        )
    return 0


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
    tokens = tuple(argv) if argv is not None else tuple(sys.argv[1:])
    _CliParser.machine_json = "--json" in tokens and "generate" in tokens
    _CliParser.argv_tokens = tokens
    try:
        arguments = _parser().parse_args(list(tokens), namespace=_Arguments())
        if arguments.command == "generate":
            return _run_generate(arguments, arguments.json_output)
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
    finally:
        _CliParser.machine_json = False
        _CliParser.argv_tokens = ()


if __name__ == "__main__":
    raise SystemExit(main())
