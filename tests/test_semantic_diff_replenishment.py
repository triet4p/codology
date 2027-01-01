"""Directional read and source-impact evidence on pinned Replenishment variants."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.author.rust_domain_gen import generate as generate_rust
from codology.author.ts_domain_gen import generate as generate_typescript
from codology.evolution import (
    DiagnosticKind,
    DiffStatus,
    ExternalConsumerState,
    diff_ir,
)
from codology.model.wire_seed import (
    WireSeedError,
    decode_payload,
    encode_payload,
)
from conformance.evolution import build_experiment_fixtures

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
MANIFEST_PATH = PIN / "manifest.json"
CORPUS = ROOT / "conformance" / "corpus-a"
RUST_ROOT = ROOT / "native" / "rust"
TYPESCRIPT_ROOT = ROOT / "native" / "typescript"
RUST_CALLER = RUST_ROOT / "consumer" / "src" / "main.rs"
TYPESCRIPT_CALLER = TYPESCRIPT_ROOT / "consumer" / "src" / "main.ts"
NPM = "npm.cmd" if os.name == "nt" else "npm"
PRODUCT = "replenishment.product"
A_VERSION = "1.0.0"
B_VERSIONED = "1.1.0"
C_VERSION = "2.0.0"
PRODUCT_FIELD_ROOT = "/objectTypes/replenishment.catalog/replenishment.product/fields"

type _Object = dict[str, object]


@dataclass(frozen=True, slots=True)
class _ProvisionedReaders:
    rust_consumer: Path
    cargo_env: dict[str, str]
    tsc: Path
    ts_consumer_js: Path
    ts_root: Path


def _obj(value: object) -> _Object:
    return cast(_Object, value)


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict), f"expected a JSON object in {path}"
    return cast(_Object, value)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(
    command: list[str], cwd: Path, *, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def _assert_succeeded(result: subprocess.CompletedProcess[str], command: list[str]) -> None:
    assert result.returncode == 0, (
        f"command failed ({result.returncode}): {' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _toml_string(value: Path) -> str:
    return json.dumps(str(value))


@pytest.fixture(scope="session")
def provisioned_readers() -> Iterator[_ProvisionedReaders]:
    """Build the unchanged A readers from checked-in sources into scratch."""
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="replenishment-readers-", dir=scratch_root))
    try:
        cargo_target = work / "cargo-target"
        cargo_env = os.environ.copy()
        cargo_env["CARGO_TARGET_DIR"] = str(cargo_target)
        cargo_command = [
            "cargo",
            "build",
            "--locked",
            "--offline",
            "--manifest-path",
            str(RUST_ROOT / "Cargo.toml"),
            "-p",
            "replenishment-consumer",
            "--bin",
            "replenishment-consumer",
        ]
        rust_result = _run(cargo_command, RUST_ROOT, env=cargo_env)
        if rust_result.returncode != 0 and "offline" in (rust_result.stdout + rust_result.stderr):
            cargo_command.remove("--offline")
            rust_result = _run(cargo_command, RUST_ROOT, env=cargo_env)
        _assert_succeeded(rust_result, cargo_command)
        suffix = ".exe" if os.name == "nt" else ""
        rust_consumer = cargo_target / "debug" / f"replenishment-consumer{suffix}"
        assert rust_consumer.is_file()

        clean_copy = work / "clean-copy"
        tracked = _run(["git", "ls-files", "native/typescript"], ROOT)
        _assert_succeeded(tracked, ["git", "ls-files", "native/typescript"])
        for relative in tracked.stdout.splitlines():
            source = ROOT / relative
            destination = clean_copy / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        ts_root = clean_copy / "native/typescript"
        install = [NPM, "ci", "--offline", "--no-audit", "--no-fund"]
        install_result = _run(install, ts_root)
        if install_result.returncode != 0 and "ENOTCACHED" in (
            install_result.stdout + install_result.stderr
        ):
            install = [NPM, "ci", "--no-audit", "--no-fund"]
            install_result = _run(install, ts_root)
        _assert_succeeded(install_result, install)
        for workspace in (
            "@codology/minimal-ir",
            "@codology/wire-seed",
            "@codology/replenishment-domain",
        ):
            command = [NPM, "run", "build", "--workspace", workspace]
            _assert_succeeded(_run(command, ts_root), command)
        # Compile only the unchanged A consumer main.ts; other consumer workspace
        # sources are outside this task's contract and may not build at base.
        main_config = ts_root / "consumer" / "tsconfig.main.json"
        main_config.write_text(
            json.dumps(
                {
                    "extends": "../tsconfig.base.json",
                    "compilerOptions": {
                        "rootDir": "src",
                        "outDir": "dist",
                        "noEmitOnError": True,
                    },
                    "include": ["src/main.ts"],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        tsc = ts_root / "node_modules" / "typescript" / "bin" / "tsc"
        command = ["node", str(tsc), "--project", str(main_config)]
        _assert_succeeded(_run(command, ts_root), command)
        ts_consumer_js = ts_root / "consumer" / "dist" / "main.js"
        assert ts_consumer_js.is_file()
        yield _ProvisionedReaders(rust_consumer, cargo_env, tsc, ts_consumer_js, ts_root)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.fixture(scope="module")
def scratch() -> Iterator[Path]:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="replenishment-evidence-", dir=scratch_root) as name:
        yield Path(name)


def test_pinned_manifest_binds_fixtures_and_provenance() -> None:
    manifest = _read_object(MANIFEST_PATH)
    files = _obj(manifest["files"])
    on_disk = {path.relative_to(PIN).as_posix() for path in PIN.rglob("*") if path.is_file()}
    assert on_disk == set(files) | {"manifest.json", "README.md"}

    for relative, entry in files.items():
        record = _obj(entry)
        path = PIN / relative
        assert _sha256(path) == record["sha256"], relative
        document = _read_object(path) if record["format"] != "malformed-control" else None
        if document is not None:
            key = "wireFormat" if record["format"] == "codology.wire.seed/1" else "irFormat"
            assert document[key] == record["format"], relative

    provenance = _obj(manifest["provenance"])
    sources = {
        **_obj(_obj(provenance["historicalBaseline"])),
        **_obj(provenance["declarations"]),
        **_obj(_obj(provenance["experimentLane"])),
        **_obj(provenance["readersAndTools"]),
    }
    for record in sources.values():
        if not isinstance(record, dict):
            continue
        pin = cast(_Object, record)
        assert _sha256(ROOT / str(pin["path"])) == pin["sha256"], str(pin["path"])

    # Copied wire IRs and payloads are byte-identical to their historical origins.
    for relative, entry in files.items():
        record = _obj(entry)
        origin = str(record["origin"])
        if origin.startswith("conformance/"):
            assert (PIN / relative).read_bytes() == (ROOT / origin).read_bytes(), relative

    # The pinned /1 and payload bytes stay aligned with the existing experiment lane.
    generated = build_experiment_fixtures()
    for relative, source in {
        "b/wire.ir.json": "b/ir.json",
        "b/wire.versioned.ir.json": "b/versioned.ir.json",
        "b/payload-zero.json": "b/payload-zero.json",
        "b/payload-positive.json": "b/payload-positive.json",
        "b/payload-null.json": "b/payload-null.json",
        "b/malformed.payload.json": "b/malformed.payload.json",
        "c/wire.ir.json": "c/ir.json",
        "c/payload-valid.json": "c/payload-valid.json",
        "c/payload-old-name.json": "c/payload-old-name.json",
        "c/payload-missing-reorder.json": "c/payload-missing-reorder.json",
    }.items():
        assert (PIN / relative).read_bytes() == generated[source], relative


def _diff_fixture(
    before: str,
    after: str,
    before_revision: str,
    after_revision: str,
) -> None:
    before_doc = _read_object(PIN / before)
    after_doc = _read_object(PIN / after)
    result = diff_ir(
        before_doc,
        after_doc,
        before_revision=before_revision,
        after_revision=after_revision,
        external_consumer_state=ExternalConsumerState.UNKNOWN,
    )
    assert result.status is DiffStatus.CHANGED
    assert result.report.status.value == "evaluated"
    assert result.report.before_revision == before_revision
    assert result.report.after_revision == after_revision
    assert result.report.before_ir_format == "codology.ir.minimal/2"
    assert result.report.after_ir_format == "codology.ir.minimal/2"

    command = [
        "uv",
        "run",
        "python",
        "-m",
        "codology.evolution.cli",
        "diff",
        "--before-ir",
        str(PIN / before),
        "--after-ir",
        str(PIN / after),
        "--before-revision",
        before_revision,
        "--after-revision",
        after_revision,
        "--json",
    ]
    cli = _run(command, ROOT)
    assert cli.returncode == 1, cli.stderr
    assert json.loads(cli.stdout)["report"] == result.report.to_dict()

    human = _run(command[:-1], ROOT)
    assert human.returncode == 1
    assert "changed" in human.stdout
    assert before_revision in human.stdout and after_revision in human.stdout


def test_diff_api_and_cli_on_a_to_b_and_a_to_c_match_observed_directions() -> None:
    _diff_fixture("a/ir.json", "b/ir.json", A_VERSION, A_VERSION)
    _diff_fixture("a/ir.json", "b/ir.versioned.json", A_VERSION, B_VERSIONED)
    _diff_fixture("a/ir.json", "c/ir.json", A_VERSION, C_VERSION)

    ab = diff_ir(
        _read_object(PIN / "a/ir.json"),
        _read_object(PIN / "b/ir.json"),
        before_revision=A_VERSION,
        after_revision=A_VERSION,
    )
    added = [d for d in ab.structural_deltas if d.path == f"{PRODUCT_FIELD_ROOT}/safety_stock"]
    assert len(added) == 1
    assert added[0].delta_kind == "field_added"
    assert added[0].read_direction.value == "new_to_old"
    assert added[0].after_value == {
        "name": "safety_stock",
        "type": {"kind": "scalar", "name": "int"},
        "required": False,
        "nullable": False,
    }
    assert added[0].to_diagnostic(A_VERSION, A_VERSION).source_impact.value == "undetermined"

    ab_versioned = diff_ir(
        _read_object(PIN / "a/ir.json"),
        _read_object(PIN / "b/ir.versioned.json"),
        before_revision=A_VERSION,
        after_revision=B_VERSIONED,
    )
    export_pin = [
        d
        for d in ab_versioned.structural_deltas
        if d.path == "/modules/replenishment.catalog/exports/ObjectType/replenishment.product"
    ]
    assert len(export_pin) == 1
    assert export_pin[0].before_value == {"module": "replenishment.catalog", "version": A_VERSION}
    assert export_pin[0].after_value == {"module": "replenishment.catalog", "version": B_VERSIONED}

    ac = diff_ir(
        _read_object(PIN / "a/ir.json"),
        _read_object(PIN / "c/ir.json"),
        before_revision=A_VERSION,
        after_revision=C_VERSION,
    )
    by_kind = {d.delta_kind: d for d in ac.structural_deltas}
    assert set(by_kind) >= {"field_removed", "field_added", "module_export_pin_changed"}
    assert by_kind["field_removed"].path == f"{PRODUCT_FIELD_ROOT}/target_stock"
    assert by_kind["field_removed"].read_direction.value == "old_to_new"
    assert by_kind["field_added"].path == f"{PRODUCT_FIELD_ROOT}/reorder_target"
    assert by_kind["field_added"].read_direction.value == "new_to_old"
    # No automatic rename equivalence is asserted by the report.
    assert not any("rename mapping confirmed" in d.reason for d in ac.report.diagnostics)
    assert all(
        d.source_impact.value == "undetermined" and d.migration_need.value == "undetermined"
        for d in ac.report.diagnostics
    )

    impact = ac.impact
    assert impact is not None
    assert any(item.identity == PRODUCT for item in impact.changed)
    affected = {item.definition.identity: item for item in impact.affected}
    assert "replenishment.create_purchase_order" in affected
    assert "replenishment.place_purchase_order_from_proposal" in affected
    assert "replenishment.purchase_order" in affected
    assert all(item.direct for item in affected.values())
    assert all(item.paths for item in affected.values())
    assert any(d.diagnostic_kind is DiagnosticKind.OUT_OF_SCOPE for d in ac.report.diagnostics)


def test_b_reads_a_payload_and_distinguishes_absent_zero_positive_null() -> None:
    b_ir = _read_object(PIN / "b/wire.ir.json")
    cases = {
        "absent": (PIN / "a/payload-valid.json", None),
        "zero": (PIN / "b/payload-zero.json", 0),
        "positive": (PIN / "b/payload-positive.json", 7),
    }
    for path, expected in cases.values():
        payload = _read_object(path)
        instance = decode_payload(b_ir, payload)
        assert instance.identity == PRODUCT and instance.version == A_VERSION
        assert instance.values.get("target_stock") == 10
        if expected is None:
            assert "safety_stock" not in instance.values
        else:
            assert instance.values.get("safety_stock") == expected
        round_trip = encode_payload(b_ir, PRODUCT, A_VERSION, instance.values)
        assert round_trip["fields"] == _obj(payload["fields"])

    with pytest.raises(WireSeedError) as caught:
        decode_payload(b_ir, _read_object(PIN / "b/payload-null.json"))
    assert type(caught.value).__name__ == "NullNotAllowed"
    assert caught.value.path == "fields.safety_stock"


def test_unchanged_a_readers_record_field_or_version_reason_and_writeback(
    scratch: Path, provisioned_readers: _ProvisionedReaders
) -> None:
    b_ir_path = PIN / "b/wire.ir.json"
    cases = {
        "absent": (PIN / "a/payload-valid.json", None),
        "zero": (PIN / "b/payload-zero.json", "0"),
        "positive": (PIN / "b/payload-positive.json", "7"),
    }
    # Unchanged Rust A consumer reads B's dynamic IR and must not lose the new field.
    for label, (payload_path, expected) in cases.items():
        out = scratch / f"rust-a-writeback-{label}.json"
        command = [
            str(provisioned_readers.rust_consumer),
            "--ir",
            str(b_ir_path),
            "--payload",
            str(payload_path),
            "--out",
            str(out),
        ]
        _assert_succeeded(_run(command, RUST_ROOT, env=provisioned_readers.cargo_env), command)
        written = _obj(_read_object(out)["fields"])
        assert written.get("target_stock") == "10"
        if expected is None:
            assert "safety_stock" not in written
        else:
            assert written.get("safety_stock") == expected

        # Unchanged TypeScript A consumer uses generated A types and stops on field set.
        ts = _run(
            [
                "node",
                str(provisioned_readers.ts_consumer_js),
                "--ir",
                str(b_ir_path),
                "--payload",
                str(payload_path),
            ],
            provisioned_readers.ts_root,
        )
        assert ts.returncode != 0
        assert "GeneratedSchemaMismatch" in ts.stderr
        assert "expected 4 fields; found 5 fields" in ts.stderr

    # Version-only control: rejection happens before malformed payload parsing.
    version = _run(
        [
            "node",
            str(provisioned_readers.ts_consumer_js),
            "--ir",
            str(PIN / "b/wire.versioned.ir.json"),
            "--payload",
            str(PIN / "b/malformed.payload.json"),
        ],
        provisioned_readers.ts_root,
    )
    assert version.returncode != 0
    assert "IR does not define replenishment.product@1.0.0 for metadata" in version.stderr
    assert "invalid payload" not in version.stderr


def test_c_read_controls_reveal_version_and_field_loss_without_implicit_mapping() -> None:
    c_ir = _read_object(PIN / "c/wire.ir.json")
    valid = decode_payload(c_ir, _read_object(PIN / "c/payload-valid.json"))
    assert valid.version == C_VERSION
    assert valid.values.get("reorder_target") == 12
    assert "target_stock" not in valid.values

    controls = {
        "a/payload-valid.json": ("UnknownDefinition", "payload.identity/version"),
        "c/payload-old-name.json": ("UnknownField", "fields.target_stock"),
        "c/payload-missing-reorder.json": ("MissingRequired", "fields.reorder_target"),
    }
    for relative, (error_name, path) in controls.items():
        with pytest.raises(WireSeedError) as caught:
            decode_payload(c_ir, _read_object(PIN / relative))
        assert type(caught.value).__name__ == error_name, relative
        assert caught.value.path == path, relative


def _rust_source_probe(
    variant: str, scratch: Path, provisioned_readers: _ProvisionedReaders
) -> subprocess.CompletedProcess[str]:
    ir_doc = _read_object(PIN / variant / "wire.ir.json")
    generated = scratch / f"rust-generated-{variant}"
    (generated / "src").mkdir(parents=True)
    (generated / "Cargo.toml").write_text(
        '[package]\nname = "replenishment-domain"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (generated / "src" / "lib.rs").write_text(generate_rust(ir_doc), encoding="utf-8")
    manifest = scratch / f"rust-compat-{variant}" / "Cargo.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        "\n".join(
            [
                "[package]",
                'name = "replenishment-source-compat"',
                'version = "0.1.0"',
                'edition = "2021"',
                "",
                "[[bin]]",
                'name = "replenishment-consumer"',
                f"path = {_toml_string(RUST_CALLER)}",
                "",
                "[dependencies]",
                f"codology-ir = {{ path = {_toml_string(RUST_ROOT / 'ir')} }}",
                f"codology-wire = {{ path = {_toml_string(RUST_ROOT / 'wire')} }}",
                f"replenishment-domain = {{ path = {_toml_string(generated)} }}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return _run(
        ["cargo", "check", "--offline", "--manifest-path", str(manifest)],
        RUST_ROOT,
        env=provisioned_readers.cargo_env,
    )


def _typescript_source_probe(
    variant: str, scratch: Path, provisioned_readers: _ProvisionedReaders
) -> subprocess.CompletedProcess[str]:
    ir_doc = _read_object(PIN / variant / "wire.ir.json")
    generated = scratch / f"typescript-generated-{variant}.ts"
    generated.write_text(generate_typescript(ir_doc), encoding="utf-8")
    config = scratch / f"typescript-compat-{variant}.json"
    config.write_text(
        json.dumps(
            {
                "extends": str(provisioned_readers.ts_root / "tsconfig.base.json"),
                "compilerOptions": {
                    "noEmit": True,
                    "baseUrl": str(provisioned_readers.ts_root),
                    "typeRoots": [str(provisioned_readers.ts_root / "node_modules" / "@types")],
                    "paths": {
                        "@codology/replenishment-domain": [str(generated)],
                        "@codology/minimal-ir": [
                            str(provisioned_readers.ts_root / "ir" / "dist" / "index.d.ts")
                        ],
                        "@codology/wire-seed": [
                            str(
                                provisioned_readers.ts_root / "wire" / "dist" / "src" / "index.d.ts"
                            )
                        ],
                    },
                },
                "files": [str(TYPESCRIPT_CALLER)],
                "include": [],
            }
        ),
        encoding="utf-8",
    )
    return _run(
        ["node", str(provisioned_readers.tsc), "--project", str(config)],
        provisioned_readers.ts_root,
    )


def test_old_call_sites_built_against_generated_b_and_c_packages(
    scratch: Path, provisioned_readers: _ProvisionedReaders
) -> None:
    # B is wire-readable by A's Python codec, yet Rust A source no longer compiles.
    rust_b = _rust_source_probe("b", scratch, provisioned_readers)
    assert rust_b.returncode != 0
    assert "missing field `safety_stock`" in rust_b.stderr
    assert "main.rs:246" in rust_b.stderr
    _assert_succeeded(_typescript_source_probe("b", scratch, provisioned_readers), ["tsc", "b"])

    # C breaks both old call sites with diagnostics naming old and new field names.
    rust_c = _rust_source_probe("c", scratch, provisioned_readers)
    rust_output = rust_c.stdout + rust_c.stderr
    assert rust_c.returncode != 0
    assert "no field `target_stock`" in rust_output
    assert "available fields are:" in rust_output and "reorder_target" in rust_output

    ts_c = _typescript_source_probe("c", scratch, provisioned_readers)
    ts_output = ts_c.stdout + ts_c.stderr
    assert ts_c.returncode != 0
    assert "TS2339" in ts_output and "Property 'target_stock' does not exist" in ts_output


def test_pinned_wire_inputs_match_historical_experiment_sources() -> None:
    assert (PIN / "a/wire.ir.json").read_bytes() == (
        CORPUS / "ir/replenishment.ir.json"
    ).read_bytes()
    assert (PIN / "a/payload-valid.json").read_bytes() == (
        CORPUS / "payloads/valid-product.json"
    ).read_bytes()
    assert (PIN / "b/payload-absent.json").read_bytes() == (
        PIN / "a/payload-valid.json"
    ).read_bytes()
    assert (
        _sha256(RUST_CALLER) == "23dfc1b49f56c6d4d53e349571c35d6a345ef5cbe14b8ce74fb664c59d540494"
    )
    assert (
        _sha256(TYPESCRIPT_CALLER)
        == "0aabcc0d4a0a17e106eb52749646095fc28d4ce7a4ffa765ba460e455db26945"
    )
