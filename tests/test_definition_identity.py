"""Definition identity contract: logical ids, exact versions, owners and renames.

The fixtures here use identities outside the suggested ``<domain>.<snake_name>``
shape on purpose: the owner-selected contract only requires a non-empty string
and derives ownership from module metadata and exports, never from the string.
Every handler raises, so no case can pass by executing logic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from codology import (
    DefinitionKey,
    ModuleDeclarations,
    NotExported,
    Snapshot,
    UnknownDefinition,
    link,
    load,
    snapshot,
)
from codology.declarations import (
    Action,
    DeclarationError,
    DeclarationMeta,
    Module,
    ObjectRef,
    ObjectType,
)
from codology.read.mapping import ResourceBinding

_LEGACY_ORDER = "legacy:purchase-order/2024"
_INSPECT = "ops:inspect-legacy"
_PRIVATE_ORDER = "legacy:private-order"
_INSPECT_PRIVATE = "ops:inspect-private"
_JOB = "legacy:job"


class LegacyOrder(ObjectType):
    identity = _LEGACY_ORDER
    version = "1.0.0"
    keyType = "LPO"


class InspectLegacy(Action):
    identity = _INSPECT
    version = "1.0.0"
    order: ObjectRef[_LEGACY_ORDER]
    reads = (_LEGACY_ORDER,)
    permission = "legacy.inspect"

    def handler(self, ctx: object, order: LegacyOrder) -> None:
        raise AssertionError("identity checks must never run a handler")


class LegacyArchive(Module):
    identity = "legacy-owner"
    version = "1.0.0"
    exports = (LegacyOrder,)


class Operations(Module):
    identity = "operations"
    version = "1.0.0"
    exports = (InspectLegacy,)


class RenamedLegacyOrder(ObjectType):
    identity = _LEGACY_ORDER
    version = "1.0.0"
    keyType = "LPO"


class RenamedInspectLegacy(Action):
    identity = _INSPECT
    version = "1.0.0"
    order: ObjectRef[_LEGACY_ORDER]
    reads = (_LEGACY_ORDER,)
    permission = "legacy.inspect"

    def handler(self, ctx: object, order: RenamedLegacyOrder) -> None:
        raise AssertionError("identity checks must never run a handler")


class RenamedArchive(Module):
    identity = "legacy-owner"
    version = "1.0.0"
    exports = (RenamedLegacyOrder,)


class RenamedOperations(Module):
    identity = "operations"
    version = "1.0.0"
    exports = (RenamedInspectLegacy,)


class PrivateLegacyOrder(ObjectType):
    identity = _PRIVATE_ORDER
    version = "1.0.0"
    keyType = "LPO"


class InspectPrivate(Action):
    identity = _INSPECT_PRIVATE
    version = "1.0.0"
    reads = (_PRIVATE_ORDER,)
    permission = "legacy.inspect"

    def handler(self, ctx: object) -> None:
        raise AssertionError("identity checks must never run a handler")


class PrivateArchive(Module):
    identity = "legacy-owner"
    version = "1.0.0"
    exports = ()


class PrivateOperations(Module):
    identity = "operations"
    version = "1.0.0"
    exports = (InspectPrivate,)


class LegacyJobOne(Action):
    identity = _JOB
    version = "1.0.0"
    permission = "legacy.run"

    def handler(self, ctx: object) -> None:
        raise AssertionError("identity checks must never run a handler")


class LegacyJobTwo(Action):
    identity = _JOB
    version = "2.0.0"
    permission = "legacy.run"

    def handler(self, ctx: object) -> None:
        raise AssertionError("identity checks must never run a handler")


class JobOwnerOne(Module):
    identity = "legacy-owner"
    version = "1.0.0"
    exports = (LegacyJobOne,)


class JobOwnerTwo(Module):
    identity = "legacy-owner"
    version = "1.0.0"
    exports = (LegacyJobTwo,)


def _published(
    order: type[ObjectType],
    action: type[Action],
    archive: type[Module],
    operations: type[Module],
) -> Snapshot:
    return snapshot(
        link(
            load(
                ModuleDeclarations(archive, (order,)),
                ModuleDeclarations(operations, (action,)),
            )
        )
    )


def test_non_grammar_identity_resolves_owner_and_export_from_metadata() -> None:
    loaded = load(
        ModuleDeclarations(LegacyArchive, (LegacyOrder,)),
        ModuleDeclarations(Operations, (InspectLegacy,)),
    )

    assert loaded.definitions[_LEGACY_ORDER].owner == "legacy-owner"
    assert LegacyArchive.is_exported(RenamedLegacyOrder)
    assert not PrivateArchive.is_exported(LegacyOrder)

    published = _published(LegacyOrder, InspectLegacy, LegacyArchive, Operations)
    entry = published.lookup(_INSPECT, "1.0.0")
    edges = {
        (edge.field, edge.target_identity, edge.target_version, edge.target_owner)
        for edge in entry.dependencies
    }
    assert ("reads", _LEGACY_ORDER, "1.0.0", "legacy-owner") in edges


def test_unexported_cross_module_definition_is_refused_at_link() -> None:
    with pytest.raises(NotExported) as error:
        link(
            load(
                ModuleDeclarations(PrivateArchive, (PrivateLegacyOrder,)),
                ModuleDeclarations(PrivateOperations, (InspectPrivate,)),
            )
        )

    assert error.value.identity == _INSPECT_PRIVATE
    assert error.value.field == "reads"
    assert _PRIVATE_ORDER in str(error.value)


def test_blank_identity_or_version_is_rejected_at_declaration() -> None:
    with pytest.raises(DeclarationError, match="identity"):
        DeclarationMeta(
            "BlankIdentity",
            (ObjectType,),
            {"identity": "   ", "version": "1.0.0"},
        )
    with pytest.raises(DeclarationError, match="version"):
        DeclarationMeta(
            "BlankVersion",
            (ObjectType,),
            {"identity": "legacy:blank-version", "version": " "},
        )


def test_host_and_physical_renames_keep_the_published_identity() -> None:
    before = _published(LegacyOrder, InspectLegacy, LegacyArchive, Operations)
    after = _published(
        RenamedLegacyOrder,
        RenamedInspectLegacy,
        RenamedArchive,
        RenamedOperations,
    )

    assert before.entries == after.entries
    assert before.versions_of(_INSPECT) == after.versions_of(_INSPECT) == ("1.0.0",)
    assert (
        after.lookup(_INSPECT, "1.0.0").dependencies
        == before.lookup(_INSPECT, "1.0.0").dependencies
    )
    assert DefinitionKey(_LEGACY_ORDER, "1.0.0") in after.entries

    original_binding = ResourceBinding(
        identity=_LEGACY_ORDER,
        version="1.0.0",
        table="legacy_order",
        columns=("id", "version"),
    )
    renamed_binding = replace(original_binding, table="orders_v2")
    assert (renamed_binding.identity, renamed_binding.version) == (
        original_binding.identity,
        original_binding.version,
    )
    assert renamed_binding.table != original_binding.table


def test_two_published_versions_have_no_latest_fallback() -> None:
    older = snapshot(link(load(ModuleDeclarations(JobOwnerOne, (LegacyJobOne,)))))
    newer = snapshot(link(load(ModuleDeclarations(JobOwnerTwo, (LegacyJobTwo,)))))
    published = Snapshot(
        entries={**older.entries, **newer.entries},
        versions={_JOB: ("1.0.0", "2.0.0")},
    )

    assert published.lookup(_JOB, "1.0.0").version == "1.0.0"
    assert published.lookup(_JOB, "2.0.0").version == "2.0.0"
    assert not hasattr(published, "latest")

    for missing in ("", "9.9.9"):
        with pytest.raises(UnknownDefinition) as error:
            published.lookup(_JOB, missing)
        assert error.value.identity == _JOB
        assert error.value.version == missing
        assert error.value.available == ("1.0.0", "2.0.0")
