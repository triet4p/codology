"""Pin preservation across B->C migration generation, read and conversion.

Covers exact reference preservation (kind/identity/revision/key) through the
pinned B->C migration, fail-closed refusal of ambiguous contract pins and
reference retargeting, keys-equal reference traps, and byte-identical pending
request pins across migration operations. Runtime continuation of a pending
request under its pin and authority is out of scope.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import copy
import hashlib
import json
import re
import sqlite3
import sys
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from codology.artifacts.revision_resolution import Compatibility, LogicComponent, RevisionPin
from codology.evolution import (
    MigrationGenerationError,
    TsMigrationGenerationError,
    generate_rust_migration,
    generate_ts_migration,
)
from codology.model.ir import canonical_ir_bytes
from codology.model.wire_seed import RefMismatch, SeedInstance, SeedRef, decode_payload
from examples.evolution_binding import lab as binding_lab
from examples.evolution_pending import replay_pin
from tests import test_evolution_migration_bc_oracle as oracle
from tests import test_evolution_migration_rust as rust_skeleton
from tests import test_evolution_migration_typescript as ts_skeleton

ROOT = Path(__file__).resolve().parents[1]
PIN = rust_skeleton.PIN
BC_FIXTURES = ROOT / "conformance" / "evolution" / "fixtures" / "migration-bc"
REGISTRY = ROOT / "conformance" / "evolution" / "registry.json"
PRODUCT = "replenishment.product"
RUST_DOMAIN_GEN = "src/codology/author/rust_domain_gen.py"
TS_DOMAIN_GEN = "src/codology/author/ts_domain_gen.py"

_PINNED_FILES = (
    PIN / "b" / "wire.ir.json",
    PIN / "b" / "wire.versioned.ir.json",
    PIN / "b" / "payload-absent.json",
    PIN / "b" / "payload-zero.json",
    PIN / "b" / "payload-positive.json",
    PIN / "c" / "wire.ir.json",
    PIN / "c" / "payload-valid.json",
    BC_FIXTURES / "application.rs",
    BC_FIXTURES / "application.ts",
    REGISTRY,
)

type _Object = dict[str, object]
type _Fields = dict[str, object]

_POSITIVE_PIN_CASES: dict[str, tuple[str, str]] = {
    "pinned-b-absent": ("absent", "none"),
    "pinned-b-zero": ("discarded_value", "0"),
    "pinned-b-positive": ("discarded_value", "7"),
}

_AMBIGUOUS_SOURCE_RUST = (
    "source pinned IR must contain exactly one replenishment.product definition."
)
_AMBIGUOUS_SOURCE_TS = (
    "source pinned IR maps multiple identities to the TypeScript type name Product."
)
_AMBIGUOUS_DESTINATION_RUST = (
    "destination pinned IR must contain exactly one replenishment.product definition."
)
_AMBIGUOUS_DESTINATION_TS = (
    "destination pinned IR maps multiple identities to the TypeScript type name Product."
)
_DUPLICATE_SOURCE = "source pinned IR contains duplicate definition replenishment.product@1.0.0."
_PIN_DIGEST_MISMATCH = "is not generated from the pinned source contract IR digest"
_RETARGET_WAREHOUSE = (
    "reference 'warehouse' targets different pinned contracts; "
    "reference retargeting is not synthesized."
)
_RETARGET_SUPPLIER = (
    "reference 'supplier' targets different pinned contracts; "
    "reference retargeting is not synthesized."
)
_RENAMED_LINK = (
    "destination reference 'vendor' has no pinned source reference; "
    "reference mapping is application-owned and not synthesized."
)

_NEGATIVE_PIN_CASES: dict[str, str] = {
    "supplier-higher-revision": "reference_mismatch",
    "warehouse-higher-revision": "reference_mismatch",
    "warehouse-different-kind": "reference_mismatch",
    "supplier-different-kind": "reference_mismatch",
    "supplier-keys-equal-to-warehouse": "reference_mismatch",
    "reorder-target-in-b-source": "unknown_field",
}


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(_Object, value)


def _fields(payload: _Object) -> _Fields:
    fields = payload["fields"]
    assert isinstance(fields, dict)
    return cast(_Fields, fields)


def _ref(fields: _Fields, name: str) -> _Fields:
    value = fields[name]
    assert isinstance(value, dict)
    return cast(_Fields, value)


def _write_json(path: Path, payload: _Object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical_sha256(path: Path) -> str:
    return _sha256_bytes(canonical_ir_bytes(_read_object(path)))


def _ref_summary(value: object) -> str:
    assert isinstance(value, dict)
    ref = cast(_Object, value)
    key = ref["key"]
    assert isinstance(key, dict)
    name = cast(_Fields, key)["name"]
    assert isinstance(name, str)
    return f"{ref['kind']}:{ref['identity']}@{ref['version']}#{name}"


def _object_types(document: _Object) -> list[_Object]:
    raw = document["objectTypes"]
    assert isinstance(raw, list)
    return cast(list[_Object], raw)


def _object_type(document: _Object, identity: str, version: str | None = None) -> _Object:
    matches = [
        item
        for item in _object_types(document)
        if item.get("identity") == identity and (version is None or item.get("version") == version)
    ]
    assert len(matches) == 1, (identity, version, len(matches))
    return matches[0]


def _product_links(document: _Object) -> list[_Object]:
    raw = _object_type(document, PRODUCT)["links"]
    assert isinstance(raw, list)
    return cast(list[_Object], raw)


def _link(document: _Object, name: str) -> _Object:
    matches = [link for link in _product_links(document) if link.get("name") == name]
    assert len(matches) == 1, (name, len(matches))
    return matches[0]


def _target(link: _Object) -> _Object:
    target = link["target"]
    assert isinstance(target, dict)
    return cast(_Object, target)


def _set_version(document: _Object, identity: str, version: str) -> None:
    _object_type(document, identity)["version"] = version


def _domain_source(module_path: str, document: _Object) -> str:
    bundle = _read_object(PIN / "a-full" / "frozen-a-declarations.json")
    files = bundle["files"]
    assert isinstance(files, dict)
    record = cast(dict[str, object], files)[module_path]
    assert isinstance(record, dict)
    text = cast(_Object, record)["text"]
    assert isinstance(text, str)
    module = ModuleType("_pinned_domain_gen")
    sys.modules[module.__name__] = module
    try:
        exec(compile(text, "<pinned-domain-gen>", "exec"), module.__dict__)
        generate = cast(Callable[[Mapping[str, object]], str], vars(module)["generate"])
        return generate(document)
    finally:
        sys.modules.pop(module.__name__, None)


def _derived_rust_crate(base: Path, package: str, document: _Object) -> Path:
    return rust_skeleton._write_domain_crate(
        base, package, _domain_source(RUST_DOMAIN_GEN, document)
    )


def _derived_ts_package(base: Path, package: str, document: _Object) -> Path:
    return ts_skeleton._write_domain_package(base, package, _domain_source(TS_DOMAIN_GEN, document))


def _mutated_b_payload(mutate: Callable[[_Fields], None]) -> _Object:
    payload = _read_object(PIN / "b" / "payload-absent.json")
    mutate(_fields(payload))
    return payload


def _set_supplier_higher_revision(fields: _Fields) -> None:
    _ref(fields, "supplier")["version"] = "1.1.0"


def _set_warehouse_higher_revision(fields: _Fields) -> None:
    _ref(fields, "warehouse")["version"] = "1.1.0"


def _set_warehouse_different_kind(fields: _Fields) -> None:
    _ref(fields, "warehouse")["kind"] = "Composition"


def _set_supplier_different_kind(fields: _Fields) -> None:
    _ref(fields, "supplier")["kind"] = "Interface"


def _substitute_supplier_with_warehouse_key(fields: _Fields) -> None:
    fields["supplier"] = {
        "kind": "ObjectType",
        "identity": "replenishment.warehouse",
        "version": "1.0.0",
        "key": {"name": "WH-01"},
    }


def _put_reorder_target_into_b_source(fields: _Fields) -> None:
    del fields["target_stock"]
    fields["reorder_target"] = "10"


def _write_pin_cases(cases_dir: Path) -> dict[str, Path]:
    cases_dir.mkdir(parents=True)
    cases: dict[str, Path] = {
        "pinned-b-absent": PIN / "b" / "payload-absent.json",
        "pinned-b-zero": PIN / "b" / "payload-zero.json",
        "pinned-b-positive": PIN / "b" / "payload-positive.json",
    }
    derived = {
        "supplier-higher-revision": _set_supplier_higher_revision,
        "warehouse-higher-revision": _set_warehouse_higher_revision,
        "warehouse-different-kind": _set_warehouse_different_kind,
        "supplier-different-kind": _set_supplier_different_kind,
        "supplier-keys-equal-to-warehouse": _substitute_supplier_with_warehouse_key,
        "reorder-target-in-b-source": _put_reorder_target_into_b_source,
    }
    for label, mutate in derived.items():
        cases[label] = _write_json(cases_dir / f"{label}.json", _mutated_b_payload(mutate))
    return cases


def _pending_pin_text(b_canonical: str) -> str:
    pin = RevisionPin(
        revision="1.0.0",
        compatibility=Compatibility(
            "sqlite/replenishment-product",
            "schema/replenishment-product/1.0.0",
            "codec/product-v1",
        ),
        logic=(LogicComponent("replenishment-product", "0.1.0", "root", f"sha256:{b_canonical}"),),
    )
    return json.dumps(pin.document(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _pending_pin_database(tmp_path: Path, pin_text: str) -> tuple[Path, Path]:
    database = tmp_path / "pending.sqlite3"
    backup = tmp_path / "pending-before-pin.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TABLE request_ledger ("
            "tenant TEXT NOT NULL, principal TEXT NOT NULL, action TEXT NOT NULL, "
            "request_key TEXT NOT NULL, intent_fingerprint TEXT NOT NULL, "
            "execution_id TEXT NOT NULL, action_version TEXT NOT NULL, "
            "status TEXT NOT NULL, payload TEXT NOT NULL, "
            "PRIMARY KEY (tenant, principal, action, request_key))"
        )
        connection.executemany(
            "INSERT INTO request_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ("t", "p", "a", "legacy", "f", "e-legacy", "v1", "COMMITTED", "{}"),
                (
                    "tenant-a",
                    "procurement-requester",
                    "procurement.approve_purchase_order",
                    "evolution-b1-pending",
                    "fp-b1",
                    "exec-b1",
                    "1.0.0",
                    "AWAITING_APPROVAL",
                    '{"order_id":"PO-1","warehouse":"WH-01","supplier":"SU-01"}',
                ),
            ),
        )
        connection.commit()
    replay_pin.migrate(database, backup)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE request_ledger SET candidate_pin = ? WHERE status = 'AWAITING_APPROVAL'",
            (pin_text,),
        )
        connection.commit()
    return database, backup


def _pending_pin_snapshot(database: Path) -> tuple[str, list[tuple[object, ...]]]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            "SELECT tenant, principal, action, request_key, status, payload, candidate_pin, "
            "hex(CAST(candidate_pin AS BLOB)), hex(CAST(payload AS BLOB)) "
            "FROM request_ledger ORDER BY tenant, principal, action, request_key"
        ).fetchall()
    return _sha256_file(database), [cast(tuple[object, ...], row) for row in rows]


def _seed_ref(value: object) -> SeedRef:
    assert isinstance(value, SeedRef)
    return value


def _decoded_values(instance: SeedInstance) -> dict[str, object]:
    return dict(instance.values)


def test_generation_pins_exact_contracts_and_ignores_higher_revision(tmp_path: Path) -> None:
    registry = _read_object(REGISTRY)
    baselines = registry["baselines"]
    assert isinstance(baselines, dict)
    versioned = cast(dict[str, object], baselines)["B-versioned-control"]
    assert isinstance(versioned, dict)
    versioned_record = cast(_Object, versioned)
    assert versioned_record["revision"] == "1.1.0"
    wire_rel = versioned_record["wireIr"]
    assert isinstance(wire_rel, str)
    versioned_path = ROOT / wire_rel
    assert any(
        item.get("identity") == PRODUCT and item.get("version") == "1.1.0"
        for item in _object_types(_read_object(versioned_path))
    )
    higher_ref_payload = _read_object(PIN / "a-full" / "payloads" / "error-wrong-ref-version.json")
    supplier_negative = _ref(_fields(higher_ref_payload), "supplier")
    assert _ref_summary(supplier_negative) == "ObjectType:replenishment.supplier@1.1.0#SU-01"

    b_canonical = _canonical_sha256(PIN / "b" / "wire.ir.json")
    c_canonical = _canonical_sha256(PIN / "c" / "wire.ir.json")
    versioned_canonical = _canonical_sha256(versioned_path)
    assert len({b_canonical, c_canonical, versioned_canonical}) == 3

    rust_work, rust_crates, _ = rust_skeleton._prepare_workspace(tmp_path / "rust")
    ts_work, ts_packages = ts_skeleton._prepare_workspace(tmp_path / "ts")
    rust_generation = rust_skeleton._generate(rust_work, rust_crates)
    ts_generation = ts_skeleton._generate(ts_work, ts_packages)

    for generation in (rust_generation, ts_generation):
        assert generation.source.identity == PRODUCT
        assert generation.source.version == "1.0.0"
        assert generation.source.canonical_sha256 == b_canonical
        assert generation.source.canonical_sha256 != versioned_canonical
        assert generation.source.pin == f"codology.ir.minimal/1 sha256:{b_canonical}"
        assert generation.destination.identity == PRODUCT
        assert generation.destination.version == "2.0.0"
        assert generation.destination.canonical_sha256 == c_canonical
        assert generation.destination.pin == f"codology.ir.minimal/1 sha256:{c_canonical}"
        assert generation.source.pin != generation.destination.pin
        assert generation.migration_ready is False
        assert {(item.requirement, item.field) for item in generation.outstanding_mappings} == {
            ("destination_field", "reorder_target"),
            ("removed_field_disposition", "safety_stock"),
        }
    assert rust_generation.created_app_files == ("src/application.rs",)
    assert ts_generation.created_app_files == ("src/application.ts",)

    rust_regenerated = rust_skeleton._generate(rust_work, rust_crates)
    ts_regenerated = ts_skeleton._generate(ts_work, ts_packages)
    for regenerated, original in (
        (rust_regenerated, rust_generation),
        (ts_regenerated, ts_generation),
    ):
        assert regenerated.source == original.source
        assert regenerated.destination == original.destination
        assert regenerated.source.pin == original.source.pin
        assert regenerated.source.pin == f"codology.ir.minimal/1 sha256:{b_canonical}"
        assert regenerated.created_app_files == ()
        assert regenerated.preserved_app_files != ()
    assert rust_regenerated.preserved_app_files == ("src/application.rs",)
    assert ts_regenerated.preserved_app_files == ("src/application.ts",)

    b_ir = _read_object(PIN / "b" / "wire.ir.json")
    c_ir = _read_object(PIN / "c" / "wire.ir.json")
    b_values = _decoded_values(
        decode_payload(b_ir, _read_object(PIN / "b" / "payload-absent.json"))
    )
    c_values = _decoded_values(decode_payload(c_ir, _read_object(PIN / "c" / "payload-valid.json")))
    for name in ("warehouse", "supplier"):
        assert _seed_ref(b_values[name]) == _seed_ref(c_values[name])
    warehouse = _seed_ref(b_values["warehouse"])
    assert (warehouse.kind, warehouse.identity, warehouse.version) == (
        "ObjectType",
        "replenishment.warehouse",
        "1.0.0",
    )
    assert dict(warehouse.key) == {"name": "WH-01"}
    supplier = _seed_ref(b_values["supplier"])
    assert (supplier.kind, supplier.identity, supplier.version) == (
        "ObjectType",
        "replenishment.supplier",
        "1.0.0",
    )
    assert dict(supplier.key) == {"name": "SU-01"}

    with pytest.raises(RefMismatch):
        decode_payload(b_ir, _mutated_b_payload(_set_supplier_higher_revision))
    with pytest.raises(RefMismatch):
        decode_payload(b_ir, _mutated_b_payload(_set_warehouse_different_kind))
    c_with_higher_supplier = _read_object(PIN / "c" / "payload-valid.json")
    _ref(_fields(c_with_higher_supplier), "supplier")["version"] = "1.1.0"
    with pytest.raises(RefMismatch):
        decode_payload(c_ir, c_with_higher_supplier)


def test_bc_migration_preserves_refs_and_pending_pin_across_implementations(
    tmp_path: Path,
) -> None:
    b_canonical = _canonical_sha256(PIN / "b" / "wire.ir.json")
    c_canonical = _canonical_sha256(PIN / "c" / "wire.ir.json")
    pin_text = _pending_pin_text(b_canonical)
    database, backup = _pending_pin_database(tmp_path, pin_text)
    snapshot_before = _pending_pin_snapshot(database)
    backup_before = _sha256_file(backup)
    pinned_before = {path: _sha256_file(path) for path in _PINNED_FILES}
    binding_before = binding_lab.bound()
    assert replay_pin.read_committed_pin(
        database,
        "tenant-a",
        "procurement-requester",
        "procurement.approve_purchase_order",
        "evolution-b1-pending",
    ) == ("AWAITING_APPROVAL", pin_text)

    cases = _write_pin_cases(tmp_path / "cases")
    rust_cases, rust_boundaries = oracle._parse_probe(oracle._rust_side(tmp_path / "rust", cases))
    ts_cases, _ = oracle._parse_probe(oracle._ts_side(tmp_path / "ts", cases))
    assert rust_boundaries == {}
    assert set(rust_cases) == set(cases)
    assert set(ts_cases) == set(cases)

    for label, safety_loss in _POSITIVE_PIN_CASES.items():
        expected_safety_kind, expected_safety_value = safety_loss
        source_payload = _read_object(cases[label])
        source_fields = _fields(source_payload)
        expected_refs = {
            "encoded_supplier": _ref_summary(source_fields["supplier"]),
            "encoded_warehouse": _ref_summary(source_fields["warehouse"]),
        }
        assert expected_refs == {
            "encoded_supplier": "ObjectType:replenishment.supplier@1.0.0#SU-01",
            "encoded_warehouse": "ObjectType:replenishment.warehouse@1.0.0#WH-01",
        }
        source_target = source_fields["target_stock"]
        assert isinstance(source_target, str)
        rust = rust_cases[label]
        typescript = ts_cases[label]
        assert rust == typescript, label
        assert rust["status"] == "ok"
        assert rust["name"] == "Atlas"
        assert rust["warehouse"] == "WH-01"
        assert rust["supplier"] == "SU-01"
        assert rust["encoded_supplier"] == expected_refs["encoded_supplier"]
        assert rust["encoded_warehouse"] == expected_refs["encoded_warehouse"]
        assert rust["reorder_target"] == source_target
        assert rust["encoded_reorder"] == source_target
        assert rust["has_target_stock"] == "false"
        assert rust["has_safety_stock"] == "false"
        assert rust["encoded_has_target_stock"] == "false"
        assert rust["encoded_has_safety_stock"] == "false"
        assert rust["safety_loss_kind"] == expected_safety_kind
        assert rust["safety_loss_value"] == expected_safety_value

    for label, expected_kind in _NEGATIVE_PIN_CASES.items():
        rust = rust_cases[label]
        typescript = ts_cases[label]
        assert rust["status"] == typescript["status"] == "rejected", label
        assert rust["stage"] == typescript["stage"] == "source", label
        assert rust["kind"] == typescript["kind"] == expected_kind, label
        assert rust["missing_mapping"] == typescript["missing_mapping"] == "false"
        assert rust["has_destination"] == typescript["has_destination"] == "false"
        assert rust["raw_kind"] != "missing_mapping"
        assert typescript["raw_kind"] != "missing_mapping"
        assert {key: value for key, value in rust.items() if key != "raw_kind"} == {
            key: value for key, value in typescript.items() if key != "raw_kind"
        }, label

    assert _pending_pin_snapshot(database) == snapshot_before
    assert _sha256_file(backup) == backup_before
    assert {path: _sha256_file(path) for path in _PINNED_FILES} == pinned_before
    assert binding_lab.bound() == binding_before
    assert replay_pin.read_committed_pin(
        database,
        "tenant-a",
        "procurement-requester",
        "procurement.approve_purchase_order",
        "evolution-b1-pending",
    ) == ("AWAITING_APPROVAL", pin_text)
    pin_document = json.loads(pin_text)
    assert isinstance(pin_document, dict)
    logic = cast(list[dict[str, object]], pin_document["logic"])
    assert logic[0]["digest"] == f"sha256:{b_canonical}"
    assert b_canonical != c_canonical


def test_generators_refuse_ambiguous_pins_and_reference_retargeting(tmp_path: Path) -> None:
    b = _read_object(PIN / "b" / "wire.ir.json")
    c = _read_object(PIN / "c" / "wire.ir.json")
    versioned = _read_object(PIN / "b" / "wire.versioned.ir.json")
    product_b = copy.deepcopy(_object_type(b, PRODUCT, "1.0.0"))
    product_versioned = copy.deepcopy(_object_type(versioned, PRODUCT, "1.1.0"))

    ambiguous_source = copy.deepcopy(b)
    _object_types(ambiguous_source).append(copy.deepcopy(product_versioned))
    ambiguous_destination = copy.deepcopy(c)
    _object_types(ambiguous_destination).append(copy.deepcopy(product_b))
    duplicate_source = copy.deepcopy(b)
    _object_types(duplicate_source).append(copy.deepcopy(product_b))

    retarget_source = copy.deepcopy(b)
    _set_version(retarget_source, "replenishment.warehouse", "1.1.0")
    _target(_link(retarget_source, "warehouse"))["version"] = "1.1.0"

    retarget_destination = copy.deepcopy(c)
    _set_version(retarget_destination, "replenishment.warehouse", "1.1.0")
    _target(_link(retarget_destination, "warehouse"))["version"] = "1.1.0"

    renamed_link_destination = copy.deepcopy(c)
    _link(renamed_link_destination, "supplier")["name"] = "vendor"

    renamed_retarget_destination = copy.deepcopy(c)
    _target(_link(renamed_retarget_destination, "supplier"))["identity"] = "replenishment.warehouse"

    ir_dir = tmp_path / "ir"
    ambiguous_source_path = _write_json(ir_dir / "ambiguous-source.ir.json", ambiguous_source)
    ambiguous_destination_path = _write_json(
        ir_dir / "ambiguous-destination.ir.json", ambiguous_destination
    )
    duplicate_source_path = _write_json(ir_dir / "duplicate-source.ir.json", duplicate_source)
    retarget_source_path = _write_json(ir_dir / "retarget-source.ir.json", retarget_source)
    retarget_destination_path = _write_json(
        ir_dir / "retarget-destination.ir.json", retarget_destination
    )
    renamed_link_path = _write_json(
        ir_dir / "renamed-link-destination.ir.json", renamed_link_destination
    )
    renamed_retarget_path = _write_json(
        ir_dir / "renamed-retarget-destination.ir.json", renamed_retarget_destination
    )

    _, rust_crates, _ = rust_skeleton._prepare_workspace(tmp_path / "rust")
    _, ts_packages = ts_skeleton._prepare_workspace(tmp_path / "ts")
    retarget_source_rust = _derived_rust_crate(
        tmp_path / "derived" / "rust-source", "replenishment-domain-b", retarget_source
    )
    retarget_source_ts = _derived_ts_package(
        tmp_path / "derived" / "ts-source", "@codology/replenishment-domain-b", retarget_source
    )
    destination_derived = {
        "retarget": retarget_destination,
        "renamed-link": renamed_link_destination,
        "renamed-retarget": renamed_retarget_destination,
    }
    derived_destination_rust: dict[str, Path] = {}
    derived_destination_ts: dict[str, Path] = {}
    for label, document in destination_derived.items():
        derived_destination_rust[label] = _derived_rust_crate(
            tmp_path / "derived" / f"rust-{label}", "replenishment-domain-c", document
        )
        derived_destination_ts[label] = _derived_ts_package(
            tmp_path / "derived" / f"ts-{label}", "@codology/replenishment-domain-c", document
        )

    refused = tmp_path / "refused"

    def refuse_rust(
        label: str,
        *,
        source_ir: Path,
        destination_ir: Path,
        source_crate: Path,
        destination_crate: Path,
        message: str,
    ) -> None:
        output = refused / f"rust-{label}"
        with pytest.raises(MigrationGenerationError, match=re.escape(message)):
            generate_rust_migration(
                source_ir=source_ir,
                destination_ir=destination_ir,
                source_domain_crate=source_crate,
                destination_domain_crate=destination_crate,
                object_identity=PRODUCT,
                output_dir=output,
            )
        assert not output.exists(), label

    def refuse_ts(
        label: str,
        *,
        source_ir: Path,
        destination_ir: Path,
        source_package: Path,
        destination_package: Path,
        message: str,
    ) -> None:
        output = refused / f"ts-{label}"
        with pytest.raises(TsMigrationGenerationError, match=re.escape(message)):
            generate_ts_migration(
                source_ir=source_ir,
                destination_ir=destination_ir,
                source_domain_package=source_package,
                destination_domain_package=destination_package,
                object_identity=PRODUCT,
                output_dir=output,
            )
        assert not output.exists(), label

    pinned_b = PIN / "b" / "wire.ir.json"
    pinned_c = PIN / "c" / "wire.ir.json"
    pinned_versioned = PIN / "b" / "wire.versioned.ir.json"

    refuse_rust(
        "ambiguous-source",
        source_ir=ambiguous_source_path,
        destination_ir=pinned_c,
        source_crate=rust_crates["b"],
        destination_crate=rust_crates["c"],
        message=_AMBIGUOUS_SOURCE_RUST,
    )
    refuse_rust(
        "ambiguous-destination",
        source_ir=pinned_b,
        destination_ir=ambiguous_destination_path,
        source_crate=rust_crates["b"],
        destination_crate=rust_crates["c"],
        message=_AMBIGUOUS_DESTINATION_RUST,
    )
    refuse_rust(
        "duplicate-source",
        source_ir=duplicate_source_path,
        destination_ir=pinned_c,
        source_crate=rust_crates["b"],
        destination_crate=rust_crates["c"],
        message=_DUPLICATE_SOURCE,
    )
    refuse_rust(
        "versioned-source-with-b-pin",
        source_ir=pinned_versioned,
        destination_ir=pinned_c,
        source_crate=rust_crates["b"],
        destination_crate=rust_crates["c"],
        message=_PIN_DIGEST_MISMATCH,
    )
    refuse_rust(
        "retarget-source",
        source_ir=retarget_source_path,
        destination_ir=pinned_c,
        source_crate=retarget_source_rust,
        destination_crate=rust_crates["c"],
        message=_RETARGET_WAREHOUSE,
    )
    refuse_rust(
        "retarget-destination",
        source_ir=pinned_b,
        destination_ir=retarget_destination_path,
        source_crate=rust_crates["b"],
        destination_crate=derived_destination_rust["retarget"],
        message=_RETARGET_WAREHOUSE,
    )
    refuse_rust(
        "renamed-link-destination",
        source_ir=pinned_b,
        destination_ir=renamed_link_path,
        source_crate=rust_crates["b"],
        destination_crate=derived_destination_rust["renamed-link"],
        message=_RENAMED_LINK,
    )
    refuse_rust(
        "renamed-retarget-destination",
        source_ir=pinned_b,
        destination_ir=renamed_retarget_path,
        source_crate=rust_crates["b"],
        destination_crate=derived_destination_rust["renamed-retarget"],
        message=_RETARGET_SUPPLIER,
    )

    refuse_ts(
        "ambiguous-source",
        source_ir=ambiguous_source_path,
        destination_ir=pinned_c,
        source_package=ts_packages["b"],
        destination_package=ts_packages["c"],
        message=_AMBIGUOUS_SOURCE_TS,
    )
    refuse_ts(
        "ambiguous-destination",
        source_ir=pinned_b,
        destination_ir=ambiguous_destination_path,
        source_package=ts_packages["b"],
        destination_package=ts_packages["c"],
        message=_AMBIGUOUS_DESTINATION_TS,
    )
    refuse_ts(
        "duplicate-source",
        source_ir=duplicate_source_path,
        destination_ir=pinned_c,
        source_package=ts_packages["b"],
        destination_package=ts_packages["c"],
        message=_DUPLICATE_SOURCE,
    )
    refuse_ts(
        "versioned-source-with-b-pin",
        source_ir=pinned_versioned,
        destination_ir=pinned_c,
        source_package=ts_packages["b"],
        destination_package=ts_packages["c"],
        message=_PIN_DIGEST_MISMATCH,
    )
    refuse_ts(
        "retarget-source",
        source_ir=retarget_source_path,
        destination_ir=pinned_c,
        source_package=retarget_source_ts,
        destination_package=ts_packages["c"],
        message=_RETARGET_WAREHOUSE,
    )
    refuse_ts(
        "retarget-destination",
        source_ir=pinned_b,
        destination_ir=retarget_destination_path,
        source_package=ts_packages["b"],
        destination_package=derived_destination_ts["retarget"],
        message=_RETARGET_WAREHOUSE,
    )
    refuse_ts(
        "renamed-link-destination",
        source_ir=pinned_b,
        destination_ir=renamed_link_path,
        source_package=ts_packages["b"],
        destination_package=derived_destination_ts["renamed-link"],
        message=_RENAMED_LINK,
    )
    refuse_ts(
        "renamed-retarget-destination",
        source_ir=pinned_b,
        destination_ir=renamed_retarget_path,
        source_package=ts_packages["b"],
        destination_package=derived_destination_ts["renamed-retarget"],
        message=_RETARGET_SUPPLIER,
    )
    assert not refused.exists()
