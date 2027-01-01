"""Command-line interface for canonical semantic diff over two declared IR files.

The CLI renders the same canonical :class:`DiffResult` produced by
``codology.evolution.diff_ir`` for both machine (JSON) and human output. It
reports observed deltas only; compatibility and policy verdicts belong to a
separate evaluation layer.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn, cast

from codology.evolution.api import DiffResult, DiffStatus, diff_ir
from codology.evolution.report import (
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    ExternalConsumerState,
    ReportStatus,
)

EXIT_UNCHANGED = 0
EXIT_CHANGED = 1
EXIT_NOT_EVALUATED = 2
EXIT_POLICY_BLOCKED = 3

_EXIT_BY_STATUS = {
    DiffStatus.UNCHANGED: EXIT_UNCHANGED,
    DiffStatus.CHANGED: EXIT_CHANGED,
    DiffStatus.NOT_EVALUATED: EXIT_NOT_EVALUATED,
}

_STATUS_NOTE = {
    DiffStatus.UNCHANGED: "no observed delta; no policy verdict",
    DiffStatus.CHANGED: "observed deltas only; no policy verdict",
    DiffStatus.NOT_EVALUATED: "comparison did not complete; no success implied",
}

_EPILOG = (
    "Exit codes: 0 unchanged (no observed delta); 1 changed (observed deltas only, "
    "not a policy verdict); 2 not_evaluated, missing or invalid IR, undeclared revision "
    "or CLI usage; 3 reserved for a separate policy verdict and never emitted here. "
    "With --json, stdout carries only canonical JSON equal to "
    "codology.evolution.diff_ir(...).to_dict()."
)


class _DiffArgumentParser(argparse.ArgumentParser):
    """Emit a machine-readable not-evaluated result for usage errors in JSON mode."""

    def __init__(self, *args: Any, argv_tokens: Sequence[str] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.argv_tokens = tuple(argv_tokens)

    def error(self, message: str) -> NoReturn:
        if "--json" in self.argv_tokens:
            _emit(_input_failure("invalid CLI arguments"), json_mode=True)
            self.exit(EXIT_NOT_EVALUATED)
        super().error(message)


def _parser(argv_tokens: Sequence[str] = ()) -> argparse.ArgumentParser:
    parser = _DiffArgumentParser(
        prog="codology-diff",
        description="Compare two declared IR files using the canonical semantic diff API.",
        epilog=_EPILOG,
        argv_tokens=argv_tokens,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    diff_parser = commands.add_parser(
        "diff",
        help="diff two declared IR files",
        description="Compare two IR files with explicitly declared before/after revisions.",
        epilog=_EPILOG,
    )
    diff_parser.argv_tokens = tuple(argv_tokens)
    diff_parser.add_argument("--before-ir", type=Path, required=True, metavar="PATH")
    diff_parser.add_argument("--after-ir", type=Path, required=True, metavar="PATH")
    diff_parser.add_argument("--before-revision", metavar="REVISION")
    diff_parser.add_argument("--after-revision", metavar="REVISION")
    diff_parser.add_argument(
        "--external-consumer-state",
        choices=tuple(state.value for state in ExternalConsumerState),
        default=ExternalConsumerState.UNKNOWN.value,
    )
    diff_parser.add_argument("--json", dest="json_output", action="store_true")
    return parser


def _input_diagnostic(
    reason: str,
    *,
    path: str = "",
    before_revision: str | None = None,
    after_revision: str | None = None,
) -> Diagnostic:
    return Diagnostic(
        identity="",
        owner=None,
        definition_kind=None,
        declared_before_revision=before_revision,
        declared_after_revision=after_revision,
        diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
        path=path,
        reason=reason,
    )


def _input_failure(reason: str) -> DiffResult:
    report = DiffReport(
        status=ReportStatus.NOT_EVALUATED,
        before_revision=None,
        after_revision=None,
        before_ir_format=None,
        after_ir_format=None,
        diagnostics=(_input_diagnostic(reason),),
    )
    return DiffResult(status=DiffStatus.NOT_EVALUATED, report=report)


def _ir_format(document: dict[str, object] | None) -> str | None:
    if document is None:
        return None
    value = document.get("irFormat")
    return value if type(value) is str and value.strip() else None


def _load_ir(path: Path, side: str) -> tuple[dict[str, object] | None, str | None]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None, f"{side} IR file could not be read"
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None, f"{side} IR is not valid UTF-8 JSON"
    if not isinstance(value, dict):
        return None, f"{side} IR document must be a JSON object"
    return cast(dict[str, object], value), None


def _render_human(result: DiffResult) -> str:
    payload = result.to_dict()
    report = cast(dict[str, object], payload["report"])
    diagnostics = cast(list[dict[str, object]], report["diagnostics"])
    counts = Counter(str(item["diagnosticKind"]) for item in diagnostics)
    parts = [
        f"beforeRevision={report['beforeRevision']} afterRevision={report['afterRevision']}",
        f"pairedKeys={len(cast(list[object], report['pairedKeys']))}",
        *(
            f"{kind}={counts.get(kind, 0)}"
            for kind in (
                DiagnosticKind.STRUCTURAL_DELTA.value,
                DiagnosticKind.BEHAVIORAL_DELTA.value,
                DiagnosticKind.DEFINITION_ADDED.value,
                DiagnosticKind.DEFINITION_REMOVED.value,
                DiagnosticKind.NOT_EVALUATED.value,
                DiagnosticKind.PAIRING_REFUSED.value,
            )
        ),
    ]
    lines = [
        f"status: {result.status.value} ({_STATUS_NOTE[result.status]})",
        " ".join(parts),
    ]
    for item in diagnostics:
        identity = item["identity"]
        location = f"{identity} " if identity else ""
        lines.append(f"  {item['diagnosticKind']} {location}{item['path']}: {item['reason']}")
    return "\n".join(lines)


def _emit(result: DiffResult, *, json_mode: bool, to_stderr: bool = False) -> None:
    if json_mode:
        sys.stdout.buffer.write(result.canonical_bytes() + b"\n")
        sys.stdout.buffer.flush()
        return
    text = _render_human(result) + "\n"
    target = sys.stderr if to_stderr else sys.stdout
    target.write(text)
    target.flush()


def _run_diff(arguments: argparse.Namespace) -> int:
    if arguments.command != "diff":
        raise AssertionError(f"unexpected command: {arguments.command}")
    before_revision: str | None = arguments.before_revision
    after_revision: str | None = arguments.after_revision
    json_mode: bool = arguments.json_output

    before_doc, before_error = _load_ir(arguments.before_ir, "before")
    after_doc, after_error = _load_ir(arguments.after_ir, "after")
    if before_error is not None or after_error is not None:
        reasons = tuple(reason for reason in (before_error, after_error) if reason is not None)
        report = DiffReport(
            status=ReportStatus.NOT_EVALUATED,
            before_revision=before_revision,
            after_revision=after_revision,
            before_ir_format=_ir_format(before_doc),
            after_ir_format=_ir_format(after_doc),
            diagnostics=tuple(
                _input_diagnostic(
                    reason, before_revision=before_revision, after_revision=after_revision
                )
                for reason in reasons
            ),
        )
        result = DiffResult(status=DiffStatus.NOT_EVALUATED, report=report)
    else:
        assert before_doc is not None and after_doc is not None
        result = diff_ir(
            before_doc,
            after_doc,
            before_revision=before_revision,
            after_revision=after_revision,
            external_consumer_state=ExternalConsumerState(arguments.external_consumer_state),
        )

    exit_code = _EXIT_BY_STATUS[result.status]
    _emit(result, json_mode=json_mode, to_stderr=exit_code == EXIT_NOT_EVALUATED)
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    """Run the semantic diff CLI and return its process exit code."""
    tokens = tuple(argv) if argv is not None else tuple(sys.argv[1:])
    arguments = _parser(argv_tokens=tokens).parse_args(list(tokens))
    return _run_diff(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
