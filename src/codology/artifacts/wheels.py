"""Wheel filename identity and host platform compatibility.

Wheel names follow PEP 427: ``distribution-version(-build)-python-abi-platform``.
The distribution part is escaped with underscores and the platform part may
carry several dot-separated tags. This module keeps those filename rules in one
place so lock digestion and candidate admission agree on which wheel belongs to
the running host.
"""

from __future__ import annotations

import platform
import re
import sys
from dataclasses import dataclass
from typing import Final

_CANONICAL_SEPARATORS: Final = re.compile(r"[-_.]+")


@dataclass(frozen=True, slots=True)
class WheelName:
    """One parsed wheel filename."""

    name: str
    version: str
    filename: str
    python_tag: str
    abi_tag: str
    platform_tag: str


def canonical_distribution_name(value: str) -> str:
    """Normalize a distribution name for exact comparisons."""
    return _CANONICAL_SEPARATORS.sub("-", value).strip().lower()


def parse_wheel_filename(filename: str) -> WheelName:
    """Parse a wheel filename, refusing anything outside the PEP 427 layout."""
    if not filename or "/" in filename or "\\" in filename or not filename.lower().endswith(".whl"):
        raise ValueError("not a plain wheel filename")
    parts = filename[: -len(".whl")].split("-")
    if len(parts) not in (5, 6):
        raise ValueError("wheel filename does not follow the PEP 427 layout")
    distribution, version = parts[0], parts[1]
    if not distribution or not version:
        raise ValueError("wheel filename has no distribution or version")
    if len(parts) == 6 and not parts[2]:
        raise ValueError("wheel filename has an empty build tag")
    python_tag, abi_tag, platform_tag = parts[-3:]
    if not python_tag or not abi_tag or not platform_tag:
        raise ValueError("wheel filename has an empty compatibility tag")
    return WheelName(
        name=canonical_distribution_name(distribution),
        version=version,
        filename=filename,
        python_tag=python_tag,
        abi_tag=abi_tag,
        platform_tag=platform_tag,
    )


def _platform_tokens() -> tuple[str, ...]:
    machine = platform.machine().lower()
    system = platform.system()
    if system == "Windows":
        if machine in ("amd64", "x86_64"):
            return ("win_amd64",)
        return ("win32",) if machine in ("x86", "i386") else ()
    if system == "Darwin":
        return ("macosx",)
    if machine in ("amd64", "x86_64"):
        return ("manylinux", "musllinux", "linux_x86_64")
    if machine in ("aarch64", "arm64"):
        return ("manylinux", "musllinux", "linux_aarch64")
    return ()


def wheel_matches_platform(filename: str) -> bool:
    """Return whether a wheel filename can run on the current host."""
    try:
        parsed = parse_wheel_filename(filename)
    except ValueError:
        return False
    python_tag = parsed.python_tag.lower()
    abi_tag = parsed.abi_tag.lower()
    wheel_platform = parsed.platform_tag.lower()
    if python_tag in ("py3", "py2.py3") and wheel_platform == "any":
        return True
    tokens = _platform_tokens()
    if not tokens or not any(token in wheel_platform for token in tokens):
        return False
    if python_tag in ("py3", "py2.py3") or "abi3" in abi_tag:
        return True
    current = sys.version_info.major * 100 + sys.version_info.minor
    if python_tag.startswith("cp") and python_tag[2:].isdigit():
        return int(python_tag[2:]) <= current
    return False


__all__ = [
    "WheelName",
    "canonical_distribution_name",
    "parse_wheel_filename",
    "wheel_matches_platform",
]
