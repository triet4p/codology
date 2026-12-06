"""Trusted read-closure manifests for shared-contract Composition/Function roots.

The read manifest is a separate strict format from the Action manifest. The
tests exercise the exact root and full linked closure, actual-byte digest
verification, separate old/new deployments, no default fallback, and the
refusal families for missing, changed, duplicate, wrong-kind and unsupported
read-closure entries. Every fixture handler raises, so any accidental execution
during pinning or resolution fails the run.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from codology import (
    MANIFEST_FORMAT,
    READ_MANIFEST_FORMAT,
    ArtifactRevision,
    ClosureMismatch,
    DefinitionKey,
    DigestMismatch,
    InvalidManifest,
    KindMismatch,
    LinkedDeclarations,
    MissingArtifact,
    ModuleDeclarations,
    PinnedManifest,
    PinnedReadManifest,
    ReadClosureRefused,
    UnsupportedArtifact,
    decode_manifest,
    decode_read_manifest,
    encode_manifest,
    encode_read_manifest,
    link,
    load,
    pin_read_manifest,
    read_manifest_digest,
    resolve_read_closure,
    resolve_read_manifest,
)
from codology.declarations import Declaration, Module
from codology.model.linking import NotExported

_COMPOSITION = DefinitionKey("approval.inbox", "1.0.0")
_FUNCTION = DefinitionKey("approval.pending_review", "1.0.0")
_CONTRACT = DefinitionKey("workflow.reviewable", "1.0.0")
_ORDER = DefinitionKey("procurement.purchase_order", "1.0.0")
_EXPENSE = DefinitionKey("finance.expense_request", "1.0.0")
_MONEY = DefinitionKey("procurement.money", "1.0.0")
_AUDIT = DefinitionKey("audit.audit_event", "1.0.0")
_ZERO_DIGEST = "sha256:" + "0" * 64


def _interface_source() -> str:
    return """
from datetime import datetime

from codology.declarations import Field, Interface, Module


class Reviewable(Interface):
    identity = "workflow.reviewable"
    version = "1.0.0"
    status = Field(str, required=True, nullable=False)
    submitted_at = Field(datetime, required=True, nullable=False, unit="utc")


class Workflow(Module):
    identity = "workflow"
    version = "1.0.0"
    exports = (Reviewable,)
"""


def _purchase_source(member_version: str = "1.0.0", *, exported: bool = True) -> str:
    exports = "(PurchaseOrder, Money)" if exported else "()"
    return f"""
from datetime import datetime

from codology.declarations import Field, Module, ObjectType, Value


class Money(Value):
    identity = "procurement.money"
    version = "1.0.0"
    amount: int


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "{member_version}"
    keyType = "PO"
    implements = ("workflow.reviewable@1.0.0",)
    status = Field(str, required=True, nullable=False)
    submitted_at = Field(datetime, required=True, nullable=False, unit="utc")
    amount: Money


class ProcurementOwner(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = {exports}
"""


def _expense_source(member_version: str = "1.0.0", *, comment: str = "") -> str:
    return f"""
from datetime import datetime

from codology.declarations import Field, Module, ObjectType


class ExpenseRequest(ObjectType):
    identity = "finance.expense_request"
    version = "{member_version}"
    keyType = "EX"
    implements = ("workflow.reviewable@1.0.0",)
    status = Field(str, required=True, nullable=False)
    submitted_at = Field(datetime, required=True, nullable=False, unit="utc")


class FinanceOwner(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (ExpenseRequest,)
{comment}
"""


def _audit_source() -> str:
    return """
from codology.declarations import Module, ObjectType


class AuditEvent(ObjectType):
    identity = "audit.audit_event"
    version = "1.0.0"
    keyType = "A"


class AuditOwner(Module):
    identity = "audit"
    version = "1.0.0"
    exports = (AuditEvent,)
"""


def _composition_source(
    composition_version: str = "1.0.0",
    member_version: str = "1.0.0",
    *,
    exported: bool = True,
    comment: str = "",
) -> str:
    exports = "(ReviewInbox,)" if exported else "()"
    return f"""
from codology.declarations import Composition, Module


class ReviewInbox(Composition):
    identity = "approval.inbox"
    version = "{composition_version}"
    contract = "workflow.reviewable@1.0.0"
    members = (
        "procurement.purchase_order@{member_version}",
        "finance.expense_request@{member_version}",
    )


class InboxOwner(Module):
    identity = "approval"
    version = "1.0.0"
    exports = {exports}
{comment}
"""


def _function_source(
    composition_version: str = "1.0.0",
    function_version: str = "1.0.0",
    *,
    calls_action: bool = False,
    calls_function: bool = False,
    comment: str = "",
) -> str:
    if calls_action:
        calls = '    calls = ("procurement.refund",)\n'
    elif calls_function:
        calls = '    calls = ("approval.audit_view",)\n'
    else:
        calls = ""
    extra = ""
    if calls_function:
        extra = """

class AuditView(Function):
    identity = "approval.audit_view"
    version = "1.0.0"
    result = str
    reads = ("audit.audit_event",)
    permission = "inbox.read"

    def handler(self, ctx):
        raise AssertionError("read closure verification must never invoke a handler")
"""
    exports = "(PendingReview, AuditView)" if calls_function else "(PendingReview,)"
    return f"""
from codology.declarations import Function, Module


class PendingReview(Function):
    identity = "approval.pending_review"
    version = "{function_version}"
    dependency = "approval.inbox@{composition_version}"
    result = str
    reads = ("audit.audit_event",)
    permission = "inbox.read"
{calls}
    def handler(self, ctx):
        raise AssertionError("read closure verification must never invoke a handler")
{extra}

class InboxApi(Module):
    identity = "approval.api"
    version = "1.0.0"
    exports = {exports}
{comment}
"""


def _action_source() -> str:
    return """
from codology.declarations import Action, Module


class Refund(Action):
    identity = "procurement.refund"
    version = "1.0.0"
    permission = "refund.write"

    def handler(self, ctx):
        raise AssertionError("read closure verification must never invoke a handler")


class RefundOwner(Module):
    identity = "procurement.refunds"
    version = "1.0.0"
    exports = (Refund,)
"""


def _sources(
    *,
    member_version: str = "1.0.0",
    composition_version: str = "1.0.0",
    function_version: str = "1.0.0",
    composition_exported: bool = True,
    purchase_exported: bool = True,
    expense_comment: str = "",
    composition_comment: str = "",
    function_comment: str = "",
    calls_action: bool = False,
    calls_function: bool = False,
) -> dict[str, str]:
    sources = {
        "reviewable": _interface_source(),
        "purchase": _purchase_source(member_version, exported=purchase_exported),
        "expense": _expense_source(member_version, comment=expense_comment),
        "audit": _audit_source(),
        "inbox": _composition_source(
            composition_version,
            member_version,
            exported=composition_exported,
            comment=composition_comment,
        ),
        "api": _function_source(
            composition_version,
            function_version,
            calls_action=calls_action,
            calls_function=calls_function,
            comment=function_comment,
        ),
    }
    if calls_action:
        sources["refund"] = _action_source()
    return sources


def _write(
    write_module: Callable[[str, str], ModuleType], sources: dict[str, str]
) -> LinkedDeclarations:
    groups: list[ModuleDeclarations] = []
    for name, source in sources.items():
        module = write_module(name, source)
        owner: type[Module] | None = None
        definitions: list[type[Declaration]] = []
        for value in vars(module).values():
            if not isinstance(value, type) or value.__module__ != module.__name__:
                continue
            if not issubclass(value, Declaration):
                continue
            if issubclass(value, Module):
                owner = value
            else:
                definitions.append(value)
        assert owner is not None
        groups.append(ModuleDeclarations(owner, tuple(definitions)))
    return link(load(*groups))


def _graph(write_module: Callable[[str, str], ModuleType], **options: object) -> LinkedDeclarations:
    return _write(write_module, _sources(**options))  # pyright: ignore[reportArgumentType]


class Catalog:
    def __init__(self, records: dict[str, PinnedReadManifest]) -> None:
        self.records = records

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self.records.get(reference)


@pytest.fixture
def write_module(tmp_path: Path) -> Iterator[Callable[[str, str], ModuleType]]:
    names: list[str] = []
    counter = itertools.count()

    def write(name: str, source: str) -> ModuleType:
        unique = f"{name}_{next(counter)}"
        path = tmp_path / f"{unique}.py"
        path.write_bytes(source.encode("utf-8"))
        spec = importlib.util.spec_from_file_location(unique, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[unique] = module
        names.append(unique)
        spec.loader.exec_module(module)
        return module

    yield write
    for name in names:
        sys.modules.pop(name, None)


def test_pin_binds_the_exact_composition_root_and_full_closure(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _COMPOSITION)

    assert manifest.manifest_format == READ_MANIFEST_FORMAT
    assert manifest.root == ArtifactRevision(
        _COMPOSITION.identity, _COMPOSITION.version, "Composition", manifest.root.digest
    )
    assert manifest.contract == _CONTRACT
    assert [entry.key for entry in manifest.interfaces] == [_CONTRACT]
    assert manifest.compositions == ()
    assert manifest.functions == ()
    assert [entry.key for entry in manifest.members] == [_EXPENSE, _ORDER]
    assert all(entry.kind == "ObjectType" for entry in manifest.members)
    assert [entry.key for entry in manifest.ontology] == [_MONEY]
    for entry in manifest.entries:
        assert entry.digest.startswith("sha256:")
        assert len(entry.digest) == len("sha256:") + 64
    assert manifest.find(_ORDER.identity, _ORDER.version) is not None
    assert manifest.find(_ORDER.identity, "9.9.9") is None


def test_pin_function_root_includes_dependency_and_declared_reads(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)

    assert manifest.root.kind == "Function"
    assert manifest.contract == _CONTRACT
    assert [entry.key for entry in manifest.compositions] == [_COMPOSITION]
    assert [entry.key for entry in manifest.members] == [_EXPENSE, _ORDER]
    assert [entry.key for entry in manifest.ontology] == [_AUDIT, _MONEY]
    assert manifest.functions == ()


def test_resolution_returns_the_exact_linked_contract_and_members(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)
    resolved = resolve_read_manifest(manifest, linked)

    assert set(resolved.definitions) == {entry.key for entry in manifest.entries}
    assert resolved.root.definition.identity == _FUNCTION.identity
    assert resolved.interface.definition.identity == _CONTRACT.identity
    assert [item.definition.identity for item in resolved.members] == [
        _EXPENSE.identity,
        _ORDER.identity,
    ]
    assert resolved.manifest == manifest


def test_read_manifest_round_trip_is_canonical_and_order_independent(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)
    payload = encode_read_manifest(manifest)

    assert decode_read_manifest(payload) == manifest
    assert encode_read_manifest(decode_read_manifest(payload)) == payload
    assert read_manifest_digest(manifest).startswith("sha256:")

    reordered = PinnedReadManifest(
        root=manifest.root,
        contract=manifest.contract,
        interfaces=tuple(reversed(manifest.interfaces)),
        compositions=tuple(reversed(manifest.compositions)),
        members=tuple(reversed(manifest.members)),
        functions=tuple(reversed(manifest.functions)),
        ontology=tuple(reversed(manifest.ontology)),
    )
    assert encode_read_manifest(reordered) == payload


def test_retained_old_pin_resolves_only_against_its_own_deployment(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    old_linked = _graph(write_module)
    old_manifest = pin_read_manifest(old_linked, _COMPOSITION)
    new_linked = _graph(write_module, composition_version="2.0.0", function_version="2.0.0")

    resolved = resolve_read_manifest(old_manifest, (new_linked, old_linked))

    assert resolved.root.definition.version == "1.0.0"
    assert resolved.source is old_linked
    assert [item.definition.version for item in resolved.members] == ["1.0.0", "1.0.0"]

    with pytest.raises(MissingArtifact) as caught:
        resolve_read_manifest(old_manifest, new_linked)
    assert caught.value.identity == _COMPOSITION.identity
    assert caught.value.version == _COMPOSITION.version


def test_changed_member_bytes_are_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)
    tampered = _graph(write_module, expense_comment="# changed source bytes")

    with pytest.raises(DigestMismatch) as caught:
        resolve_read_manifest(manifest, tampered)

    assert caught.value.identity == _EXPENSE.identity
    assert caught.value.expected != caught.value.actual


def test_changed_root_bytes_are_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)
    tampered = _graph(write_module, function_comment="# changed root bytes")

    with pytest.raises(DigestMismatch) as caught:
        resolve_read_manifest(manifest, tampered)

    assert caught.value.identity == _FUNCTION.identity


def test_caller_supplied_digest_does_not_replace_actual_bytes(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _COMPOSITION)
    tampered = replace(
        manifest,
        members=(
            replace(manifest.members[0], digest=_ZERO_DIGEST),
            *manifest.members[1:],
        ),
    )

    with pytest.raises(DigestMismatch) as caught:
        resolve_read_manifest(tampered, linked)

    assert caught.value.identity == manifest.members[0].identity
    assert caught.value.expected == _ZERO_DIGEST
    assert caught.value.actual != _ZERO_DIGEST


def test_wrong_kind_revision_is_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)
    wrong = replace(manifest, root=replace(manifest.root, kind="Composition"))

    with pytest.raises(KindMismatch) as caught:
        resolve_read_manifest(wrong, linked)

    assert caught.value.identity == _FUNCTION.identity


def test_missing_closure_entry_is_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _FUNCTION)
    missing = replace(
        manifest,
        ontology=(
            *manifest.ontology,
            ArtifactRevision("audit.missing", "1.0.0", "ObjectType", _ZERO_DIGEST),
        ),
    )

    with pytest.raises(MissingArtifact) as caught:
        resolve_read_manifest(missing, linked)

    assert caught.value.identity == "audit.missing"


def test_closure_membership_drift_is_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    manifest = pin_read_manifest(linked, _COMPOSITION)
    drifted = replace(manifest, members=manifest.members[:1])

    with pytest.raises(ClosureMismatch) as caught:
        resolve_read_manifest(drifted, linked)

    assert "does not match the pinned manifest" in str(caught.value)


def test_duplicate_read_manifest_entries_are_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    payload = encode_read_manifest(pin_read_manifest(linked, _COMPOSITION))
    document = cast(dict[str, object], json.loads(payload))
    members = cast(list[object], document["members"])
    members.append(members[0])

    with pytest.raises(InvalidManifest):
        decode_read_manifest(json.dumps(document))

    document = cast(dict[str, object], json.loads(payload))
    ontology = cast(list[object], document["ontology"])
    ontology.append(document["root"])
    with pytest.raises(InvalidManifest):
        decode_read_manifest(json.dumps(document))


def test_read_manifest_rejects_unknown_missing_and_repeated_fields(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)
    payload = encode_read_manifest(pin_read_manifest(linked, _COMPOSITION))

    document = cast(dict[str, object], json.loads(payload))
    document["unknown"] = True
    with pytest.raises(InvalidManifest):
        decode_read_manifest(json.dumps(document))

    document = cast(dict[str, object], json.loads(payload))
    del document["functions"]
    with pytest.raises(InvalidManifest):
        decode_read_manifest(json.dumps(document))

    repeated = payload.replace(
        '"format":"codology.manifest/2",',
        '"format":"codology.manifest/2","format":"codology.manifest/2",',
        1,
    )
    with pytest.raises(InvalidManifest):
        decode_read_manifest(repeated)


def test_unsupported_root_and_unsupported_read_kind_are_refused(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module)

    with pytest.raises(UnsupportedArtifact):
        pin_read_manifest(linked, _ORDER)

    with pytest.raises(InvalidManifest):
        decode_read_manifest(
            encode_read_manifest(pin_read_manifest(linked, _COMPOSITION)).replace(
                READ_MANIFEST_FORMAT, "codology.manifest/3"
            )
        )


def test_function_calling_an_action_is_outside_the_read_closure(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module, calls_action=True)

    with pytest.raises(UnsupportedArtifact):
        pin_read_manifest(linked, _FUNCTION)


def test_function_call_is_part_of_the_read_closure(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    linked = _graph(write_module, calls_function=True)
    manifest = pin_read_manifest(linked, _FUNCTION)
    called = DefinitionKey("approval.audit_view", "1.0.0")

    assert [entry.key for entry in manifest.functions] == [called]
    resolved = resolve_read_manifest(manifest, linked)
    assert resolved.lookup(called).definition.declaration.__name__ == "AuditView"

    with pytest.raises(InvalidManifest):
        pin_read_manifest(linked, called)


def test_unexported_composition_dependency_never_reaches_pinning(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    with pytest.raises(NotExported):
        _graph(write_module, composition_exported=False)


def test_unexported_member_never_reaches_pinning(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    with pytest.raises(NotExported):
        _graph(write_module, purchase_exported=False)


def test_host_catalog_binds_an_exact_root_without_using_a_default(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    old_linked = _graph(write_module)
    old_manifest = pin_read_manifest(old_linked, _COMPOSITION)
    new_linked = _graph(write_module, composition_version="2.0.0", function_version="2.0.0")
    new_manifest = pin_read_manifest(new_linked, DefinitionKey("approval.inbox", "2.0.0"))

    resolved = resolve_read_closure(
        "old-pin",
        _COMPOSITION,
        Catalog({"old-pin": old_manifest, "default": new_manifest}),
        (new_linked, old_linked),
    )
    assert resolved.root.definition.version == "1.0.0"

    with pytest.raises(ReadClosureRefused) as missing:
        resolve_read_closure(
            "old-pin", _COMPOSITION, Catalog({"default": new_manifest}), new_linked
        )
    assert missing.value.reason == "missing_pin"

    with pytest.raises(ReadClosureRefused) as wrong:
        resolve_read_closure(
            "default",
            _COMPOSITION,
            Catalog({"default": new_manifest}),
            new_linked,
        )
    assert wrong.value.reason == "wrong_root"

    with pytest.raises(ReadClosureRefused) as invalid:
        resolve_read_closure("", _COMPOSITION, Catalog({}), old_linked)
    assert invalid.value.reason == "invalid_pin"


def test_action_manifest_format_is_unchanged_and_formats_stay_separate(
    write_module: Callable[[str, str], ModuleType],
) -> None:
    assert MANIFEST_FORMAT == "codology.manifest/1"
    assert READ_MANIFEST_FORMAT == "codology.manifest/2"

    action = PinnedManifest(
        root=ArtifactRevision("procurement.refund", "1.0.0", "Action", _ZERO_DIGEST)
    )
    with pytest.raises(InvalidManifest):
        decode_read_manifest(encode_manifest(action))

    linked = _graph(write_module)
    read_payload = encode_read_manifest(pin_read_manifest(linked, _COMPOSITION))
    with pytest.raises(InvalidManifest):
        decode_manifest(read_payload)
