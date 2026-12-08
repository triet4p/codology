"""Adversarial operation-pin variants for durable approval negative-path tests.

Byte-consistent pins whose digests or dependency bindings differ from the
loaded graph, so refusal paths can prove they never fall back to a default.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

from host_durable_approval_inputs import DispatchLab, _digest

from codology.host.read.operation_pin import TrustedOperationPin

__all__ = ["_swapped_pin", "_tampered_pin"]


def _tampered_pin(lab: DispatchLab) -> TrustedOperationPin:
    """A byte-consistent pin whose source digest differs from the loaded graph."""
    original = lab.trusted_pin
    changed = original.artifact_bytes + b" changed\n"
    manifest = cast(dict[str, object], json.loads(original.manifest_bytes))
    manifest["artifact_digest"] = _digest(changed)
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return replace(
        original,
        artifact_bytes=changed,
        artifact_digest=_digest(changed),
        manifest_bytes=manifest_bytes,
        manifest_digest=_digest(manifest_bytes),
    )


def _swapped_pin(lab: DispatchLab) -> TrustedOperationPin:
    """A byte-consistent pin whose two dependency digests were exchanged."""
    original = lab.trusted_pin
    pins = list(original.dependencies)
    first, last = pins[0], pins[-1]
    swapped_deps = tuple(
        sorted(
            [
                replace(first, digest=last.digest),
                *pins[1:-1],
                replace(last, digest=first.digest),
            ]
        )
    )
    contents = {identity: content for identity, _, content in original.dependency_artifacts}
    swapped_artifacts = tuple(
        sorted(
            (
                item.identity,
                item.version,
                contents[
                    last.identity
                    if item.identity == first.identity
                    else first.identity
                    if item.identity == last.identity
                    else item.identity
                ],
            )
            for item in swapped_deps
        )
    )
    manifest = cast(dict[str, object], json.loads(original.manifest_bytes))
    manifest["dependencies"] = [
        {"identity": item.identity, "version": item.version, "digest": item.digest}
        for item in swapped_deps
    ]
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return replace(
        original,
        manifest_bytes=manifest_bytes,
        manifest_digest=_digest(manifest_bytes),
        dependencies=swapped_deps,
        dependency_artifacts=swapped_artifacts,
    )
