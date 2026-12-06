from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from codology import (
    Capability,
    DefinitionKey,
    LinkBinding,
    Provider,
    ValidationPhase,
    validate_modules,
)
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.value_codec import StorageProfile
from codology.declarations import (
    Action,
    CommitRequirement,
    Function,
    Link,
    Module,
    ObjectRef,
    ObjectType,
)
from codology.model.loading import ModuleDeclarations
from codology.read.mapping import ResourceBinding

MEMBER_KEY = DefinitionKey("guide.member", "1.0.0")
LOAN_KEY = DefinitionKey("guide.loan", "1.0.0")
SUMMARY_KEY = DefinitionKey("guide.member_summary", "1.0.0")
SAMPLE_KEY = DefinitionKey("guide.sample", "1.0.0")
ALIQUOT_KEY = DefinitionKey("guide.aliquot", "1.0.0")


class Member(ObjectType):
    identity = MEMBER_KEY.identity
    version = MEMBER_KEY.version
    label: str


class Loan(ObjectType):
    identity = LOAN_KEY.identity
    version = LOAN_KEY.version
    owner = Link["guide.member", "one", "navigable", "optional"]


class MemberSummary(Function):
    identity = SUMMARY_KEY.identity
    version = SUMMARY_KEY.version
    permission = "guide.summary"
    member: ObjectRef[Member]
    result = str
    reads = (Member,)

    def handler(self, ctx: object, member: Member) -> str:
        raise AssertionError("static validation must not execute a handler")


class Library(Module):
    identity = "guide.library"
    version = "1.0.0"
    exports = (Member, Loan, MemberSummary)


class Sample(ObjectType):
    identity = SAMPLE_KEY.identity
    version = SAMPLE_KEY.version
    label: str


class Aliquot(ObjectType):
    identity = ALIQUOT_KEY.identity
    version = ALIQUOT_KEY.version
    sample = Link["guide.sample", "one", "navigable", "optional"]


class Clinic(Module):
    identity = "guide.clinic"
    version = "1.0.0"
    exports = (Sample, Aliquot)


class MemberOnly(Module):
    identity = "guide.member_only"
    version = "1.0.0"
    exports = (Member,)


_SCHEMA = """
CREATE TABLE guide_members (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
CREATE TABLE guide_loans (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label INTEGER NOT NULL, version INTEGER NOT NULL, owner TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, owner) REFERENCES guide_members (tenant, id));
CREATE TABLE guide_samples (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
CREATE TABLE guide_aliquots (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label INTEGER NOT NULL, version INTEGER NOT NULL, sample_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, sample_id) REFERENCES guide_samples (tenant, id));
"""


def _groups() -> tuple[ModuleDeclarations, ...]:
    return (
        ModuleDeclarations(Library, (Member, Loan, MemberSummary)),
        ModuleDeclarations(Clinic, (Sample, Aliquot)),
    )


def _database(root: Path, *, with_foreign_keys: bool = True) -> Path:
    path = root / "author.sqlite3"
    schema = _SCHEMA
    if not with_foreign_keys:
        schema = schema.replace(
            "FOREIGN KEY (tenant, owner) REFERENCES guide_members (tenant, id)",
            "CHECK (1)",
        ).replace(
            "FOREIGN KEY (tenant, sample_id) REFERENCES guide_samples (tenant, id)",
            "CHECK (1)",
        )
    with sqlite3.connect(path) as connection:
        connection.executescript(schema)
    return path


def _member_binding() -> ResourceBinding:
    return ResourceBinding(
        MEMBER_KEY.identity,
        MEMBER_KEY.version,
        "guide_members",
        ("label",),
        tenant_column="tenant",
        scope_column="scope",
    )


def _bindings() -> tuple[ResourceBinding, ...]:
    return (
        _member_binding(),
        ResourceBinding(
            LOAN_KEY.identity,
            LOAN_KEY.version,
            "guide_loans",
            ("owner",),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding(
                    "owner",
                    MEMBER_KEY,
                    "navigable",
                    "owner",
                ),
            ),
        ),
        ResourceBinding(
            SAMPLE_KEY.identity,
            SAMPLE_KEY.version,
            "guide_samples",
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
        ),
        ResourceBinding(
            ALIQUOT_KEY.identity,
            ALIQUOT_KEY.version,
            "guide_aliquots",
            ("sample_id",),
            tenant_column="tenant",
            scope_column="scope",
            links=(
                LinkBinding(
                    "sample",
                    SAMPLE_KEY,
                    "navigable",
                    "sample_id",
                ),
            ),
        ),
    )


def _host(
    database: Path,
    bindings: tuple[ResourceBinding, ...] | None = None,
    capabilities: frozenset[Capability] = frozenset[Capability](),
) -> HostPreflight:
    return HostPreflight(
        StorageProfile.SQLITE,
        database,
        _bindings() if bindings is None else bindings,
        Provider("author-db", "sqlite", capabilities),
    )


def test_validate_modules_publishes_two_domains_without_handlers_or_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _refuse_backend(*args: object, **kwargs: object) -> None:
        raise AssertionError("static validation opened a backend")

    monkeypatch.setattr(sqlite3, "connect", _refuse_backend)
    result = validate_modules(*_groups())
    monkeypatch.undo()

    assert result.ok
    assert result.snapshot is not None
    assert result.snapshot.lookup(MEMBER_KEY.identity, MEMBER_KEY.version).exported is True
    assert result.snapshot.lookup(SAMPLE_KEY.identity, SAMPLE_KEY.version).owner == "guide.clinic"
    assert (
        result.snapshot.lookup(LOAN_KEY.identity, LOAN_KEY.version).dependencies[0].target_identity
        == MEMBER_KEY.identity
    )


def test_validate_modules_reports_duplicate_identity_at_load_phase() -> None:
    class First(ObjectType):
        identity = "guide.duplicate"
        version = "1.0.0"

    class Second(ObjectType):
        identity = "guide.duplicate"
        version = "1.0.0"

    class FirstModule(Module):
        identity = "guide.first"
        version = "1.0.0"
        exports = (First,)

    class SecondModule(Module):
        identity = "guide.second"
        version = "1.0.0"
        exports = (Second,)

    result = validate_modules(
        ModuleDeclarations(FirstModule, (First,)),
        ModuleDeclarations(SecondModule, (Second,)),
    )

    assert [item.phase for item in result.diagnostics] == [ValidationPhase.LOAD]
    assert result.diagnostics[0].code == "duplicate_identity"
    assert result.diagnostics[0].identity == "guide.duplicate"
    assert result.snapshot is None


def test_validate_modules_reports_unknown_schema_field_at_load_phase() -> None:
    class Typo(Function):
        identity = "guide.typo"
        version = "1.0.0"
        permission = "guide.read"
        result = str
        permision = "guide.read"

        def handler(self, ctx: object) -> str:
            raise AssertionError("static validation must not execute a handler")

    class TypoModule(Module):
        identity = "guide.typo_module"
        version = "1.0.0"
        exports = (Typo,)

    result = validate_modules(ModuleDeclarations(TypoModule, (Typo,)))

    assert [item.phase for item in result.diagnostics] == [ValidationPhase.LOAD]
    assert result.diagnostics[0].code == "unknown_declaration_field"
    assert result.diagnostics[0].field == "permision"


def test_validate_modules_reports_broken_link_at_link_phase() -> None:
    class Orphan(ObjectType):
        identity = "guide.orphan"
        version = "1.0.0"
        missing = Link["guide.absent", "one", "navigable", "optional"]

    class OrphanModule(Module):
        identity = "guide.orphan_module"
        version = "1.0.0"
        exports = (Orphan,)

    result = validate_modules(ModuleDeclarations(OrphanModule, (Orphan,)))

    assert [item.phase for item in result.diagnostics] == [ValidationPhase.LINK]
    assert result.diagnostics[0].code == "unresolved_reference"
    assert result.diagnostics[0].field == "links.missing"


def test_validate_modules_reports_unexported_dependency_at_link_phase() -> None:
    class Hidden(ObjectType):
        identity = "guide.hidden"
        version = "1.0.0"

    class HiddenModule(Module):
        identity = "guide.hidden_module"
        version = "1.0.0"
        exports = ()

    class Consumer(Action):
        identity = "guide.consumer"
        version = "1.0.0"
        permission = "guide.consume"
        reads = (Hidden,)

        def handler(self, ctx: object) -> None:
            raise AssertionError("static validation must not execute a handler")

    class ConsumerModule(Module):
        identity = "guide.consumer_module"
        version = "1.0.0"
        exports = (Consumer,)

    result = validate_modules(
        ModuleDeclarations(HiddenModule, (Hidden,)),
        ModuleDeclarations(ConsumerModule, (Consumer,)),
    )

    assert [item.phase for item in result.diagnostics] == [ValidationPhase.LINK]
    assert result.diagnostics[0].code == "not_exported"
    assert result.diagnostics[0].field == "reads"


def test_validate_modules_reports_wrong_dependency_kind_at_link_phase() -> None:
    class InvalidCall(Action):
        identity = "guide.invalid_call"
        version = "1.0.0"
        permission = "guide.call"
        calls = (MEMBER_KEY.identity,)

        def handler(self, ctx: object) -> None:
            raise AssertionError("static validation must not execute a handler")

    class InvalidCallModule(Module):
        identity = "guide.invalid_call_module"
        version = "1.0.0"
        exports = (InvalidCall,)

    result = validate_modules(
        ModuleDeclarations(Library, (Member,)),
        ModuleDeclarations(InvalidCallModule, (InvalidCall,)),
    )

    assert [item.phase for item in result.diagnostics] == [ValidationPhase.LINK]
    assert result.diagnostics[0].code == "wrong_kind"
    assert result.diagnostics[0].field == "calls"


def test_validate_modules_reports_signature_mismatch_at_link_phase() -> None:
    class WrongHandler(Action):
        identity = "guide.wrong_handler"
        version = "1.0.0"
        permission = "guide.write"
        reason: str

        def handler(self, ctx: object, other: str) -> None:
            raise AssertionError("static validation must not execute a handler")

    class WrongHandlerModule(Module):
        identity = "guide.wrong_handler_module"
        version = "1.0.0"
        exports = (WrongHandler,)

    result = validate_modules(ModuleDeclarations(WrongHandlerModule, (WrongHandler,)))

    assert [item.phase for item in result.diagnostics] == [ValidationPhase.LINK]
    assert result.diagnostics[0].code == "handler_mismatch"
    assert result.diagnostics[0].field == "handler"


def test_preflight_seals_a_two_domain_scope_without_reading_rows(tmp_path: Path) -> None:
    database = _database(tmp_path)
    validation = validate_modules(*_groups())
    report = preflight_binding(validation, _host(database))

    assert validation.ok
    assert report.ok
    assert report.graph is not None
    assert report.proof is not None
    assert len(report.graph.edges) == 2
    assert all(report.proof.proves(edge) for edge in report.graph.edges)
    assert report.proof.storage.path.endswith("author.sqlite3")


def test_preflight_rejects_a_version_drifted_mapping(tmp_path: Path) -> None:
    database = _database(tmp_path)
    bindings = tuple(
        replace(binding, version="9.9.9") if binding.identity == LOAN_KEY.identity else binding
        for binding in _bindings()
    )
    report = preflight_binding(validate_modules(*_groups()), _host(database, bindings))

    assert not report.ok
    assert any(item.code == "mapping_drift" for item in report.diagnostics)
    assert report.proof is None


def test_preflight_rejects_missing_tenant_key_constraint(tmp_path: Path) -> None:
    database = tmp_path / "drift.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE guide_members (id TEXT, tenant TEXT, scope TEXT, "
            "label TEXT, version INTEGER, PRIMARY KEY (id))"
        )
    validation = validate_modules(ModuleDeclarations(MemberOnly, (Member,)))
    report = preflight_binding(validation, _host(database, (_member_binding(),)))

    assert not report.ok
    assert any(item.code in ("key_drift", "tenant_drift") for item in report.diagnostics)
    assert report.proof is None


def test_preflight_rejects_missing_foreign_key(tmp_path: Path) -> None:
    database = _database(tmp_path, with_foreign_keys=False)
    bindings = tuple(
        binding
        for binding in _bindings()
        if binding.identity in (MEMBER_KEY.identity, LOAN_KEY.identity)
    )
    report = preflight_binding(validate_modules(*_groups()), _host(database, bindings))

    assert not report.ok
    assert any(item.code == "foreign_key_drift" for item in report.diagnostics)
    assert report.proof is None


def test_preflight_requires_the_capability_a_declaration_needs(tmp_path: Path) -> None:
    class AtomicWrite(Action):
        identity = "guide.atomic_write"
        version = "1.0.0"
        permission = "guide.atomic"
        commitRequirement = CommitRequirement.ATOMIC
        reads = (Member,)
        writes = (Member,)

        def handler(self, ctx: object) -> None:
            raise AssertionError("static validation must not execute a handler")

    class AtomicModule(Module):
        identity = "guide.atomic_module"
        version = "1.0.0"
        exports = (AtomicWrite,)

    validation = validate_modules(
        ModuleDeclarations(MemberOnly, (Member,)),
        ModuleDeclarations(AtomicModule, (AtomicWrite,)),
    )
    database = _database(tmp_path)
    report = preflight_binding(validation, _host(database, (_member_binding(),)))

    assert validation.ok
    assert any(item.code == "capability_missing" for item in report.diagnostics)
    assert report.proof is None


def test_preflight_refuses_to_run_before_static_validation(tmp_path: Path) -> None:
    class Duplicated(ObjectType):
        identity = "guide.member"
        version = "1.0.0"

    class DuplicatedModule(Module):
        identity = "guide.duplicated_module"
        version = "1.0.0"
        exports = (Duplicated,)

    invalid = validate_modules(
        ModuleDeclarations(MemberOnly, (Member,)),
        ModuleDeclarations(DuplicatedModule, (Duplicated,)),
    )
    report = preflight_binding(invalid, _host(_database(tmp_path)))

    assert any(item.code == "static_validation_required" for item in report.diagnostics)
    assert report.proof is None


def test_preflight_rejects_an_unsupported_backend(tmp_path: Path) -> None:
    host = HostPreflight(
        StorageProfile.POSTGRESQL,
        _database(tmp_path),
        _bindings(),
        Provider("author-db", "postgres"),
    )
    report = preflight_binding(validate_modules(*_groups()), host)

    assert any(item.code == "unsupported_backend" for item in report.diagnostics)
    assert report.proof is None
