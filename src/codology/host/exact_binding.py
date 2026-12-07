"""Host-internal pre-dispatch gate from an exact revision pin to live execution.

Artifact resolution proves that pinned bytes and their closure exist.  It does
not prove that the process about to run a handler is the installed candidate the
pin names, that the loaded declaration graph is that candidate's graph, or that
the opened provider and SQLite mapping are the binding the pin was admitted
against.  This module joins those independently observed facts to one
separately provisioned execution-binding trust record before a business
handler is allowed to run.

The trust record is lab/host configuration, not a public protocol.  It is
provisioned from verified candidate source and artifacts outside the call path;
the gate never derives an expected operation, graph digest, binding, provider
or runtime inventory from the values it is checking.  A refusal raises before a
handler, transaction or ledger write.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import zipfile
from collections.abc import Mapping, Sequence
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Final, NoReturn, cast

from codology.actions.binding import BoundAction, Capability
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.sqlite.storage import StorageBinding
from codology.adapters.value_codec import StorageProfile
from codology.artifacts.build import digest_path
from codology.artifacts.candidate import PACKAGE
from codology.artifacts.candidate_install import InstalledCandidate
from codology.artifacts.revision_resolution import (
    Compatibility,
    ResolvedRevision,
    RevisionCatalog,
    RevisionPin,
    decode_pin,
)
from codology.declarations import Action
from codology.host.execution_binding_records import (
    GRAPH_FORMAT,
    TRUST_FORMAT,
    BindingPin,
    ExecutionBindingReceipt,
    ExecutionBindingRefused,
    ExecutionBindingTrust,
    GraphPin,
    ProviderPin,
    RuntimePin,
    SessionBindingPin,
    SourcePin,
    definition_key_document,
)
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey, definition_kind
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding


class PinAuthority(StrEnum):
    """The authority source that selected a request's exact pin."""

    NEW_REQUEST = "new_request"
    EXPLICIT = "explicit"
    PENDING = "pending"
    REPLAY = "replay"


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _source_digest(declaration: type[object]) -> str:
    path = inspect.getsourcefile(declaration)
    if path is not None:
        return digest_path(Path(path))
    return "sha256:" + hashlib.sha256(inspect.getsource(declaration).encode("utf-8")).hexdigest()


def _graph_projection(
    linked: LinkedDeclarations,
) -> tuple[str, tuple[SourcePin, ...], tuple[dict[str, object], ...]]:
    definitions: list[dict[str, object]] = []
    by_module: dict[str, str] = {}
    for item in linked.all_definitions:
        definition = item.definition
        declaration = definition.declaration
        module = declaration.__module__
        source = _source_digest(declaration)
        previous = by_module.get(module)
        if previous is not None and previous != source:
            raise ValueError(f"module {module!r} resolved to more than one source file")
        by_module[module] = source
        identity = definition.identity
        references = sorted(
            (
                {
                    "owner": reference.owner,
                    "identity": reference.identity,
                    "field": reference.field,
                    "target": definition_key_document(
                        DefinitionKey(
                            reference.target.identity or "", reference.target.version or ""
                        )
                    ),
                }
                for reference in item.references
            ),
            key=lambda value: _canonical(value),
        )
        definitions.append(
            {
                "identity": identity,
                "version": definition.version,
                "owner": definition.owner,
                "kind": definition_kind(declaration),
                "module": module,
                "qualname": declaration.__qualname__,
                "source_digest": source,
                "references": references,
            }
        )
    definitions.sort(
        key=lambda value: (
            str(value["identity"]),
            str(value["version"]),
            str(value["module"]),
            str(value["qualname"]),
        )
    )
    sources = tuple(SourcePin(module, source) for module, source in sorted(by_module.items()))
    fingerprint = _digest({"format": GRAPH_FORMAT, "definitions": definitions})
    return fingerprint, sources, tuple(definitions)


def graph_fingerprint(linked: LinkedDeclarations) -> tuple[str, tuple[SourcePin, ...]]:
    """Return the exact graph digest and source-file digests for a linked graph."""
    digest, sources, _ = _graph_projection(linked)
    return digest, sources


def select_pin(
    catalog: RevisionCatalog,
    authority: PinAuthority | str,
    *,
    revision: str | None = None,
    stored: RevisionPin | str | None = None,
) -> RevisionPin:
    """Select an exact pin by the authority that produced the request.

    A new unpinned request alone may use the catalog default.  Explicit,
    pending and replay requests must supply their own authority source; a
    missing or malformed stored pin is refused rather than replaced by the
    default.
    """
    if not isinstance(cast(object, catalog), RevisionCatalog):
        raise TypeError("select_pin() expects a RevisionCatalog.")
    source = PinAuthority(authority)
    if source is PinAuthority.NEW_REQUEST:
        if revision is not None or stored is not None:
            raise ExecutionBindingRefused("authority", "a new request must not carry a pin")
        return catalog.new_request_pin()
    if source is PinAuthority.EXPLICIT:
        if not revision:
            raise ExecutionBindingRefused("authority", "an explicit request needs its revision")
        return catalog.pin_for(revision)
    if isinstance(stored, RevisionPin):
        pin: RevisionPin | None = stored
    elif isinstance(stored, str):
        pin = decode_pin(stored)
    else:
        pin = None
    if pin is None:
        raise ExecutionBindingRefused(
            "authority", f"{source.value} request has no exact stored pin"
        )
    if revision is not None and pin.revision != revision:
        raise ExecutionBindingRefused("authority", "stored pin disagrees with the request revision")
    return pin


def _refuse(reason: str, detail: str = "") -> NoReturn:
    raise ExecutionBindingRefused(reason, detail)


def _site_packages(environment: Path) -> Path:
    candidates = [environment / "Lib" / "site-packages"]
    candidates.extend(environment.glob("lib/python*/site-packages"))
    existing = [path for path in candidates if path.is_dir()]
    if len(existing) != 1:
        _refuse("runtime", "the installed environment has no single site-packages")
    return existing[0].resolve()


def _canonical_name(name: str) -> str:
    return name.lower().replace("_", "-")


def _installed_inventory(site_packages: Path) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for metadata in sorted(site_packages.glob("*.dist-info/METADATA")):
        name: str | None = None
        version: str | None = None
        for line in metadata.read_text(encoding="utf-8").splitlines():
            if line.startswith("Name:") and name is None:
                name = line.split(":", 1)[1].strip()
            elif line.startswith("Version:") and version is None:
                version = line.split(":", 1)[1].strip()
        if not name or not version:
            _refuse("runtime", f"{metadata.parent.name} has no name or version")
        found.append((_canonical_name(name), version))
    return tuple(sorted(found))


def _check_runtime(
    trust: RuntimePin,
    installed: InstalledCandidate,
    resolved: ResolvedRevision,
) -> tuple[tuple[tuple[str, str], ...], Path]:
    if resolved.wheel.digest != trust.root_wheel_digest:
        _refuse("runtime", "the resolved wheel is not the trusted root runtime")
    if installed.admission.provenance.digest != trust.root_wheel_digest:
        _refuse("runtime", "the admitted candidate names another root wheel")
    if installed.admission.ref != resolved.record.wheel:
        _refuse("runtime", "the admitted candidate names another root reference")
    if not installed.environment.is_dir() or not installed.python.is_file():
        _refuse("runtime", "the installed environment is absent")
    admitted = sorted(
        (write.kind, _canonical_name(write.name), write.version, write.digest, write.path)
        for write in installed.admission.inventory
    )
    expected_rows: list[tuple[str, tuple[str, str]]] = [
        (PACKAGE, (resolved.record.wheel.name, resolved.wheel.ref.version))
    ]
    expected_rows.extend(
        (item.kind, (item.name, item.version))
        for item in installed.admission.inventory
        if item.kind != PACKAGE
    )
    expected_admitted = tuple(
        sorted((kind, _canonical_name(name), version) for kind, (name, version) in expected_rows)
    )
    observed_admitted = tuple((kind, name, version) for kind, name, version, _, _ in admitted)
    if observed_admitted != expected_admitted:
        _refuse(
            "runtime",
            f"the admitted inventory does not cover the candidate closure: "
            f"{observed_admitted!r} != {expected_admitted!r}",
        )
    for kind, _, _, digest, path in admitted:
        if digest_path(path) != digest:
            _refuse("runtime", "an admitted wheel changed after admission")
        if kind == PACKAGE and digest != trust.root_wheel_digest:
            _refuse("runtime", "the admitted root wheel is not the trusted runtime")
    expected_inventory = tuple(sorted(trust.inventory))
    if tuple(sorted(installed.inventory)) != expected_inventory:
        _refuse("runtime", "the installed inventory field disagrees with the trusted runtime")
    site_packages = _site_packages(installed.environment)
    origin = installed.module_origin.resolve()
    if not origin.is_relative_to(site_packages) or origin.name != "__init__.py":
        _refuse("runtime", "the imported package did not originate from this environment")
    observed = _installed_inventory(site_packages)
    if observed != expected_inventory:
        _refuse("runtime", "the environment's installed distribution inventory changed")
    root_wheel = next(
        (path for kind, _, _, _, path in admitted if kind == PACKAGE),
        None,
    )
    if root_wheel is None:
        _refuse("runtime", "the admitted set has no root wheel")
    with zipfile.ZipFile(root_wheel) as archive:
        for entry in archive.infolist():
            name = PurePosixPath(entry.filename)
            if entry.is_dir() or ".dist-info/" in entry.filename or name.suffix == ".pyc":
                continue
            target = site_packages.joinpath(*name.parts)
            if not target.is_file() or target.read_bytes() != archive.read(entry):
                _refuse(
                    "runtime",
                    f"installed file {entry.filename!r} differs from the admitted wheel",
                )
    return observed, site_packages


def _check_graph(
    trust: ExecutionBindingTrust,
    resolved: ResolvedRevision,
    linked: LinkedDeclarations,
    bound: BoundAction,
) -> str:
    if bound.action != trust.operation:
        _refuse("operation", "the live binding names another operation")
    loaded = linked.definitions.get(trust.operation.identity)
    if (
        loaded is None
        or loaded.definition.version != trust.operation.version
        or not issubclass(loaded.definition.declaration, Action)
    ):
        _refuse("operation", "the live graph does not contain the pinned Action")
    digest, sources = graph_fingerprint(linked)
    if digest != trust.graph.digest:
        _refuse("graph", "the loaded declaration graph differs from the trusted graph")
    expected_sources = {item.module: item.digest for item in trust.graph.sources}
    observed_sources = {item.module: item.digest for item in sources}
    if observed_sources != expected_sources:
        _refuse("graph", "a loaded source file differs from its trusted digest")
    ontology_files = {item.path: item.digest for item in resolved.ontology.provenance.files}
    for source in sources:
        relative = source.module.replace(".", "/") + ".py"
        pinned = ontology_files.get(relative, ontology_files.get(f"examples/{relative}"))
        if pinned is not None and pinned != source.digest:
            _refuse("graph", "a loaded source differs from the resolved ontology artifact")
    keys = tuple(write.resource for write in bound.writes) + tuple(
        call.callee for call in bound.calls
    )
    for key in keys:
        present = linked.definitions.get(key.identity)
        if present is None or present.definition.version != key.version:
            _refuse("graph", "the bound closure names a definition absent from the graph")
    if resolved.record != trust.record:
        _refuse("revision", "the resolved record differs from the trusted record")
    return digest


def _check_binding(trust: BindingPin, bound: BoundAction) -> None:
    if not trust.matches(bound):
        _refuse("binding", "the live BoundAction differs from the trusted projection")


def _capability_set(values: Sequence[str]) -> frozenset[Capability]:
    try:
        return frozenset(Capability(value) for value in values)
    except ValueError as exc:
        raise ExecutionBindingRefused("provider", "the trusted capabilities are unknown") from exc


def _check_provider(
    trust: ExecutionBindingTrust,
    bound: BoundAction,
    provider: object,
    host: HostPreflight,
) -> str:
    provider_session = getattr(provider, "session", None)
    database = getattr(provider, "database", None)
    if provider_session != trust.provider.session:
        _refuse("provider", "the opened provider session differs from the trusted session")
    if not isinstance(database, Path):
        _refuse("provider", "the opened provider has no file-backed database")
    if database.resolve() != host.database.resolve():
        _refuse("database", "the preflight target is not the opened provider's file")
    if (
        host.provider.name != trust.provider.name
        or host.provider.kind != trust.provider.kind
        or host.provider.capabilities != _capability_set(trust.provider.capabilities)
    ):
        _refuse("provider", "the declared provider differs from the trusted provider")
    if bound.session is None or bound.session.provider != trust.provider.name:
        _refuse("binding", "the bound session names another provider")
    return cast(str, provider_session)


def _check_preflight(
    trust: ExecutionBindingTrust,
    bound: BoundAction,
    linked: LinkedDeclarations,
    validation: AuthorValidation,
    host: HostPreflight,
    provider: object,
) -> tuple[str, str]:
    validation_linked = validation.linked
    if validation_linked is None:
        _refuse("preflight", "static validation produced no linked graph")
    validation_digest, _ = graph_fingerprint(validation_linked)
    if validation_digest != trust.graph.digest:
        _refuse("preflight", "validation was performed on another graph")
    report = preflight_binding(validation, host)
    if not report.ok or report.proof is None or report.graph is None:
        code = report.diagnostics[0].code if report.diagnostics else "unknown"
        _refuse("preflight", code)
    proof = report.proof
    if Path(proof.storage.path).resolve() != host.database.resolve():
        _refuse("database", "the seal names another database file")
    bindings = cast(Mapping[str, ResourceBinding], getattr(provider, "resources", {}))
    storage_method = getattr(provider, "storage_binding", None)
    if not callable(storage_method):
        _refuse("mapping", "the provider cannot declare its storage mapping")
    for definition, resource in proof.graph.resources.items():
        live = bindings.get(definition.identity)
        if live is None or live.version != definition.version:
            _refuse("mapping", "the provider does not map the pinned resource")
        storage = storage_method(definition)
        if not isinstance(storage, StorageBinding) or storage.identity != proof.storage:
            _refuse("database", "the provider reads a different file for a pinned resource")
        mapping = storage.mapping
        if (
            mapping.table,
            mapping.tenant_column,
            mapping.key_column,
        ) != (resource.table, resource.tenant_column, resource.key_column):
            _refuse("mapping", "the provider's physical columns differ from preflight")
    for edge in proof.graph.edges:
        if not proof.binds(provider, edge):
            _refuse("mapping", "the provider does not read the preflighted link mapping")
    for write in bound.writes:
        if write.resource.identity not in bindings:
            _refuse("mapping", "a bound write has no provider mapping")
    identity = "sha256:" + hashlib.sha256(str(proof.storage.path).encode("utf-8")).hexdigest()
    return proof.ddl_digest, identity


def _check_row_revisions(
    row_revisions: Sequence[tuple[DefinitionKey, str, int]],
    linked: LinkedDeclarations,
) -> tuple[tuple[str, str, str, int], ...]:
    observed: list[tuple[str, str, str, int]] = []
    for definition, key, revision in row_revisions:
        if type(definition) is not DefinitionKey or not key:
            _refuse("row_revision", "row revisions need a definition and key")
        if type(revision) is not int or revision < 1:
            _refuse("row_revision", "a row revision must be a positive integer")
        loaded = linked.definitions.get(definition.identity)
        if loaded is None or loaded.definition.version != definition.version:
            _refuse("row_revision", "a row revision names a definition absent from the graph")
        observed.append((definition.identity, definition.version, key, revision))
    return tuple(sorted(observed))


def verify_execution_binding(
    trust: ExecutionBindingTrust,
    *,
    pin: RevisionPin,
    resolved: ResolvedRevision,
    installed: InstalledCandidate,
    linked: LinkedDeclarations,
    bound: BoundAction,
    provider: object,
    validation: AuthorValidation,
    host: HostPreflight,
    active: Compatibility,
    row_revisions: Sequence[tuple[DefinitionKey, str, int]] = (),
) -> ExecutionBindingReceipt:
    """Verify every execution axis against the trusted record, or refuse.

    The caller supplies only live observations (resolved revision, installed
    candidate, loaded graph, opened provider, validation and host scope).  The
    expected operation, graph, binding, provider, runtime and compatibility
    values come exclusively from ``trust``.
    """
    if not isinstance(cast(object, trust), ExecutionBindingTrust):
        raise TypeError("verify_execution_binding() expects an ExecutionBindingTrust.")
    if not isinstance(cast(object, pin), RevisionPin) or not isinstance(
        cast(object, resolved), ResolvedRevision
    ):
        raise TypeError("verify_execution_binding() expects a pin and resolved revision.")
    if not isinstance(cast(object, host), HostPreflight):
        raise TypeError("verify_execution_binding() expects a HostPreflight scope.")
    if host.backend is not StorageProfile.SQLITE:
        _refuse("database", "only the SQLite file scope is checked here")
    if trust.revision != pin.revision or resolved.revision != trust.revision:
        _refuse("revision", "the pin, resolved revision and trust record disagree")
    if resolved.pin != pin or resolved.record != trust.record:
        _refuse("revision", "the resolved revision is not the trusted record")
    if pin.compatibility != trust.record.compatibility:
        _refuse("compatibility", "the pin's compatibility differs from the trust record")
    drift = trust.record.compatibility.difference(active)
    if drift is not None:
        _refuse("compatibility", drift)
    if tuple(sorted(resolved.verified)) != tuple(sorted(trust.record.logic)):
        _refuse("revision", "the verified closure differs from the trusted closure")
    inventory, _ = _check_runtime(trust.runtime, installed, resolved)
    graph_digest = _check_graph(trust, resolved, linked, bound)
    _check_binding(trust.binding, bound)
    session = _check_provider(trust, bound, provider, host)
    ddl_digest, database_identity = _check_preflight(
        trust, bound, linked, validation, host, provider
    )
    row_axis = _check_row_revisions(row_revisions, linked)
    return ExecutionBindingReceipt(
        revision=trust.revision,
        logical_operation=trust.operation,
        graph_digest=graph_digest,
        wheel_digest=resolved.wheel.digest,
        ontology_digest=resolved.ontology.digest,
        closure=trust.record.logic,
        binding_action=bound.action,
        provider=trust.provider.name,
        session=session,
        mapping=trust.record.compatibility.mapping,
        schema=trust.record.compatibility.schema,
        codec=trust.record.compatibility.codec,
        database_identity=database_identity,
        ddl_digest=ddl_digest,
        inventory=inventory,
        row_revisions=row_axis,
    )


__all__: Final = [
    "BindingPin",
    "ExecutionBindingReceipt",
    "ExecutionBindingRefused",
    "ExecutionBindingTrust",
    "GraphPin",
    "PinAuthority",
    "ProviderPin",
    "RuntimePin",
    "SessionBindingPin",
    "SourcePin",
    "TRUST_FORMAT",
    "graph_fingerprint",
    "select_pin",
    "verify_execution_binding",
]
