"""Run one exact-binding case inside the installed candidate environment."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import cast

from codology import MinorMoney, ReadDenied
from codology import __file__ as codology_file
from codology.actions.binding import bind_action
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.artifacts.build import ArtifactProvenance, verify_artifact
from codology.artifacts.candidate import AdmittedWheel, CandidateAdmission
from codology.artifacts.candidate_install import InstalledCandidate
from codology.artifacts.channel import ArtifactRef, PulledArtifact
from codology.artifacts.revision_resolution import (
    Compatibility,
    ResolutionPolicy,
    ResolutionRefusal,
    RevisionCatalog,
    resolve,
)
from codology.host.exact_binding import (
    ExecutionBindingRefused,
    ExecutionBindingTrust,
    PinAuthority,
    select_pin,
    verify_execution_binding,
)
from examples.atomic_approval import consumer, wiring
from examples.evolution_binding import lab


class _LocalSource:
    def __init__(self, root: Path, document: dict[str, object], record: dict[str, object]) -> None:
        self._root = root
        self._document = document
        self._record = record

    def pull(self, ref: ArtifactRef) -> PulledArtifact:
        root_record = cast(dict[str, object], self._document["root"])
        if ref.kind == "wheel":
            path = self._root / "wheelhouse" / str(root_record["filename"])
            provenance = ArtifactProvenance.from_dict(root_record["provenance"])
        else:
            path = self._root / str(self._record["domain_filename"])
            provenance = ArtifactProvenance.from_dict(self._record["domain_provenance"])
        verify_artifact(path, provenance, trusted_digest=provenance.digest)
        return PulledArtifact(
            ref,
            provenance.revision,
            path,
            provenance,
            provenance.digest,
            tuple(provenance.closure),
        )


def _record_ref(provenance: ArtifactProvenance) -> ArtifactRef:
    return ArtifactRef(provenance.kind, provenance.name, provenance.version)


def _admission(
    root: Path, document: dict[str, object], trust: ExecutionBindingTrust, admitted: Path
) -> CandidateAdmission:
    root_record = cast(dict[str, object], document["root"])
    provenance = ArtifactProvenance.from_dict(root_record["provenance"])
    wheels: list[AdmittedWheel] = []
    for item in cast(list[dict[str, object]], root_record["wheels"]):
        filename = str(item["filename"])
        wheels.append(
            AdmittedWheel(
                str(item["name"]),
                str(item["version"]),
                str(item["kind"]),
                filename,
                str(item["digest"]),
                admitted / "wheels" / filename,
            )
        )
    return CandidateAdmission(
        ref=_record_ref(provenance),
        revision=str(root_record["revision"]),
        provenance=provenance,
        inventory=tuple(wheels),
        directory=admitted,
        requirements_path=admitted / "requirements.txt",
    )


def _row_revisions(
    provider: SQLiteProvider,
    principal: object,
    grants: object,
) -> tuple[tuple[object, str, int], ...]:
    page = consumer.find_orders(provider, principal, grants)  # type: ignore[arg-type]
    order = next(row for row in page.rows if row.key == "PO-1")
    budget = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    limit = consumer.find_budget_limit(provider, principal, grants)  # type: ignore[arg-type]
    return (
        (order.definition, order.key, order.instance_version),
        (budget.definition, budget.key, budget.instance_version),
        (limit.definition, limit.key, limit.instance_version),
    )


def _run(payload: dict[str, object]) -> dict[str, object]:
    version = str(payload["version"])
    case = str(payload["case"])
    database = Path(str(payload["database"])).resolve()
    inputs = Path(str(payload["inputs"])).resolve()
    admitted = Path(str(payload["admitted"])).resolve()
    trust_path = Path(str(payload["trust"])).resolve()
    document = cast(dict[str, object], json.loads(trust_path.read_text(encoding="utf-8")))
    record = next(
        item
        for item in cast(list[dict[str, object]], document["records"])
        if str(item["candidate_version"]) == version
    )
    trust = ExecutionBindingTrust.from_document(record["trust"])
    catalog = RevisionCatalog((trust.record,), trust.revision)
    try:
        if case == "pin_missing":
            select_pin(catalog, PinAuthority.PENDING)
            raise AssertionError("a pending request without a stored pin must be refused")
        pin = select_pin(catalog, PinAuthority.EXPLICIT, revision=trust.revision)
        if case == "pin_drift":
            pin = replace(
                pin,
                compatibility=Compatibility(
                    "other-mapping", pin.compatibility.schema, pin.compatibility.codec
                ),
            )
        source = _LocalSource(inputs, document, record)
        resolved = resolve(
            ResolutionPolicy(catalog, trust.record.compatibility, source),
            pin,
        )
    except ResolutionRefusal as error:
        return {"status": "refused", "reason": error.code, "boundaries": 0}
    except ExecutionBindingRefused as error:
        return {
            "status": "refused",
            "reason": error.reason,
            "detail": error.detail,
            "boundaries": 0,
        }

    if case == "role":
        logic = list(resolved.record.logic)
        root_index = next(i for i, item in enumerate(logic) if item.role == "root")
        child_index = next(i for i, item in enumerate(logic) if item.role != "root")
        logic[root_index] = replace(logic[root_index], role="child")
        logic[child_index] = replace(logic[child_index], role="root")
        resolved = replace(resolved, record=replace(resolved.record, logic=tuple(logic)))
    elif case == "artifact":
        resolved = replace(resolved, wheel=replace(resolved.wheel, digest="sha256:" + "0" * 64))

    lab.build_database(database, drifted=case == "preflight")
    linked = lab.linked()
    if case == "operation":
        bound = bind_action(
            wiring.published_snapshot(),
            wiring.deployment(),
            wiring.RESERVE_KEY,
        )
    elif case == "binding":
        bound = lab.lookalike_bound()
    else:
        bound = lab.bound()
    if case == "provider":
        other = database.with_name("other.sqlite3")
        lab.build_database(other)
        provider: SQLiteProvider = SQLiteProvider(other, wiring.SESSION, lab.resources())
    elif case == "session":
        provider = SQLiteProvider(database, "sqlite:rogue-session", lab.resources())
    elif case == "map_mutation":
        resources = (
            replace(lab.resources()[0], table="purchase_orders_other"),
            *lab.resources()[1:],
        )
        provider = SQLiteProvider(database, wiring.SESSION, resources)
    else:
        provider = lab.provider(database)
    if case == "capability":
        host = lab.host(database, capabilities=frozenset())
    else:
        host = lab.host(database)
    active = trust.record.compatibility
    if case == "compatibility":
        active = Compatibility(active.mapping + "-drift", active.schema, active.codec)
    elif case == "codec":
        active = Compatibility(active.mapping, active.schema, active.codec + "-drift")
    elif case == "schema_axis":
        active = Compatibility(active.mapping, active.schema + "-drift", active.codec)
    installed = InstalledCandidate(
        admission=_admission(inputs, document, trust, admitted),
        environment=Path(sys.prefix).resolve(),
        python=Path(sys.executable).resolve(),
        module_origin=Path(codology_file).resolve(),
        inventory=trust.runtime.inventory,
    )
    principal = wiring.alice()
    grants = wiring.grants_for(principal)
    if case == "read_denied":
        try:
            consumer.find_orders(provider, wiring.outsider(), wiring.grants_for(wiring.outsider()))
        except ReadDenied:
            return {"status": "refused", "reason": "read", "boundaries": 0}
        raise AssertionError("an unauthorized read was not refused")
    if case in {
        "graph",
        "runtime",
        "root_bytes",
        "preflight",
        "capability",
        "compatibility",
        "codec",
        "schema_axis",
        "session",
        "role",
        "artifact",
        "map_mutation",
        "pin_drift",
        "pin_missing",
    }:
        rows: tuple[tuple[object, str, int], ...] = ()
    else:
        rows = _row_revisions(provider, principal, grants)
    boundaries = 0
    try:
        receipt = verify_execution_binding(
            trust,
            pin=pin,
            resolved=resolved,
            installed=installed,
            linked=linked,
            bound=bound,
            provider=provider,
            validation=lab.validation(),
            host=host,
            active=active,
            row_revisions=rows,  # type: ignore[arg-type]
        )
        if case != "exact":
            raise AssertionError(f"case {case!r} was not refused")
        page = consumer.find_orders(provider, principal, grants)
        order = next(row for row in page.rows if row.key == "PO-1")
        budget = consumer.find_budget(provider, principal, grants)
        limit = consumer.find_budget_limit(provider, principal, grants)
        boundaries += 1
        result = consumer.approve(
            provider=provider,
            linked=linked,
            bound=bound,
            principal=principal,
            grants=grants,
            order=order.as_ref(),
            budget=budget.as_ref(),
            limit=limit.as_ref(),
            reason="binding-lab",
            amount=MinorMoney("USD", 1_000),
            request_key="exact-binding-lab",
        )
        return {
            "status": "ok",
            "boundaries": boundaries,
            "attempt": result.attempt.code,
            "receipt": receipt.operator_receipt(),
            "codology_origin": str(Path(codology_file).resolve()),
            "python_prefix": str(Path(sys.prefix).resolve()),
        }
    except ResolutionRefusal as error:
        return {"status": "refused", "reason": error.code, "boundaries": boundaries}
    except ExecutionBindingRefused as error:
        return {
            "status": "refused",
            "reason": error.reason,
            "detail": error.detail,
            "boundaries": boundaries,
            "admitted": [
                [item.kind, item.name, item.version] for item in installed.admission.inventory
            ],
            "trust_inventory": [list(item) for item in trust.runtime.inventory],
        }


def main() -> None:
    payload = cast(dict[str, object], json.load(sys.stdin))
    try:
        print(json.dumps(_run(payload), sort_keys=True))
    except BaseException as error:
        print(json.dumps({"status": "error", "error": f"{type(error).__name__}: {error}"}))
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
