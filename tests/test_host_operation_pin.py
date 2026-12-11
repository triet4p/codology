from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    OperationPinRefused,
    TrustedOperationPin,
    resolve_operation_pin,
)


def digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class Catalog:
    def __init__(self, records: dict[str, TrustedOperationPin]) -> None:
        self.records = records

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        return self.records.get(pin_reference)


def pin_fixture(kind: str = "Function") -> tuple[TrustedOperationPin, OperationIdentity]:
    operation = OperationIdentity("procurement.calculate", "3", kind)  # type: ignore[arg-type]
    artifact = b"actual handler module bytes"
    child = b"actual declared dependency bytes"
    dependency = DependencyPin("shared.money", "2", digest(child))
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": kind,
            },
            "artifact_digest": digest(artifact),
            "dependencies": [
                {
                    "identity": dependency.identity,
                    "version": dependency.version,
                    "digest": dependency.digest,
                }
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return (
        TrustedOperationPin(
            operation=operation,
            manifest_bytes=manifest,
            manifest_digest=digest(manifest),
            artifact_bytes=artifact,
            artifact_digest=digest(artifact),
            dependencies=(dependency,),
            dependency_artifacts=((dependency.identity, dependency.version, child),),
        ),
        operation,
    )


def test_exact_host_trusted_function_pin_accepts_real_artifact_and_closure() -> None:
    pin, operation = pin_fixture()

    resolved = resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": pin}))

    assert resolved is not None
    assert resolved.operation == operation
    assert resolved.artifact_digest == digest(b"actual handler module bytes")
    assert resolved.dependencies == pin.dependencies


def test_exact_host_trusted_action_pin_is_verified_without_invoking_it() -> None:
    pin, operation = pin_fixture("Action")

    resolved = resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": pin}))

    assert resolved is not None
    assert resolved.operation.kind == "Action"


@pytest.mark.parametrize("reference", [None, "missing"])
def test_required_missing_operation_pin_refuses(reference: str | None) -> None:
    pin, operation = pin_fixture()

    with pytest.raises(OperationPinRefused) as caught:
        resolve_operation_pin(reference, operation, Catalog({"stored-pin": pin}))

    assert caught.value.reason == "missing_pin"


def test_optional_pin_is_absent_only_when_operation_does_not_require_one() -> None:
    _, operation = pin_fixture()

    assert resolve_operation_pin(None, operation, Catalog({}), required=False) is None


def test_wrong_operation_definition_or_kind_refuses_exact_pin() -> None:
    pin, _ = pin_fixture()
    wrong = OperationIdentity("procurement.calculate", "4", "Function")

    with pytest.raises(OperationPinRefused) as caught:
        resolve_operation_pin("stored-pin", wrong, Catalog({"stored-pin": pin}))

    assert caught.value.reason == "wrong_operation"


def test_manifest_and_artifact_bytes_are_rehashed_against_host_trust() -> None:
    pin, operation = pin_fixture()
    changed = replace(pin, artifact_bytes=b"different handler bytes")

    with pytest.raises(OperationPinRefused) as caught:
        resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": changed}))

    assert caught.value.reason == "artifact_digest_mismatch"

    changed_manifest = replace(pin, manifest_bytes=b"different manifest bytes")
    with pytest.raises(OperationPinRefused) as manifest_caught:
        resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": changed_manifest}))
    assert manifest_caught.value.reason == "manifest_digest_mismatch"


def test_manifest_must_bind_the_exact_operation_and_dependency_closure() -> None:
    pin, operation = pin_fixture()
    manifest = json.loads(pin.manifest_bytes)
    manifest["operation"]["version"] = "4"
    changed_manifest = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    changed = replace(
        pin, manifest_bytes=changed_manifest, manifest_digest=digest(changed_manifest)
    )

    with pytest.raises(OperationPinRefused) as caught:
        resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": changed}))

    assert caught.value.reason == "manifest_contract_mismatch"


def test_actual_dependency_bytes_and_complete_closure_are_required() -> None:
    pin, operation = pin_fixture()
    wrong_bytes = replace(pin, dependency_artifacts=(("shared.money", "2", b"changed dependency"),))

    with pytest.raises(OperationPinRefused) as caught:
        resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": wrong_bytes}))

    assert caught.value.reason == "dependency_closure_mismatch"

    omitted = replace(pin, dependency_artifacts=())
    with pytest.raises(OperationPinRefused) as omitted_caught:
        resolve_operation_pin("stored-pin", operation, Catalog({"stored-pin": omitted}))
    assert omitted_caught.value.reason == "dependency_closure_mismatch"


def test_newer_default_does_not_replace_stored_exact_operation_pin() -> None:
    old_pin, operation = pin_fixture()
    default_pin, _ = pin_fixture()
    newer = replace(
        default_pin,
        operation=OperationIdentity(operation.identity, "4", "Function"),
    )

    resolved = resolve_operation_pin(
        "old-pin", operation, Catalog({"old-pin": old_pin, "default": newer})
    )

    assert resolved is not None
    assert resolved.operation.version == "3"
