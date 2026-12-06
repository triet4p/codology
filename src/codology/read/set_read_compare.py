"""Exact typed comparators for whole-set reads.

Ordering a global set is a host-contract decision, not a database collation
decision. These comparators order Python values of one exact logical type and
are the only value semantics a whole-set driver may push down. SQLite sees
canonical tokens produced from those values; it never decides string, instant
or canonical-key equality or order itself.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from json import dumps, loads

_UTC_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_MAX_KEY_LENGTH = 256


class ExactStringComparator:
    """Exact Unicode code-point order over ``str`` values."""

    revision = "text/codepoint/1"
    logical_type: type[object] = str

    def compare(self, left: object, right: object) -> int:
        if type(left) is not str or type(right) is not str:
            raise TypeError("an exact string comparator needs two str values.")
        if left < right:
            return -1
        return 1 if left > right else 0


class UtcInstantComparator:
    """Exact chronological order over timezone-aware UTC instants."""

    revision = "instant/utc/1"
    logical_type: type[object] = datetime

    def compare(self, left: object, right: object) -> int:
        earlier = require_utc_instant(left)
        later = require_utc_instant(right)
        if earlier < later:
            return -1
        return 1 if earlier > later else 0


class CanonicalKeyComparator:
    """Exact order over canonical host keys, independent of row identity."""

    revision = "key/canonical/1"
    logical_type: type[object] = str

    def compare(self, left: object, right: object) -> int:
        first = require_canonical_key(left)
        second = require_canonical_key(right)
        if first < second:
            return -1
        return 1 if first > second else 0


def require_utc_instant(value: object) -> datetime:
    """Return a normalized UTC instant, refusing naive or non-UTC values."""
    if type(value) is not datetime or value.utcoffset() != UTC.utcoffset(None):
        raise ValueError("a UTC instant must be a timezone-aware datetime at UTC.")
    return value.astimezone(UTC)


def decode_utc_instant(value: object) -> datetime:
    """Decode one canonical UTC instant token without locale or unit coercion."""
    if type(value) is not str or not _UTC_TEXT.fullmatch(value):
        raise ValueError("a UTC instant must use the canonical UTC text form.")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(text)
    if parsed.utcoffset() != UTC.utcoffset(None):
        raise ValueError("a UTC instant must be at UTC.")
    return parsed.astimezone(UTC)


def encode_utc_instant(value: object) -> str:
    """Encode one UTC instant as a token whose text equals its comparator order."""
    return require_utc_instant(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def require_canonical_key(value: object) -> str:
    """Return one bounded, canonical host key."""
    if (
        type(value) is not str
        or not value
        or len(value) > _MAX_KEY_LENGTH
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ValueError("a canonical key must be one bounded, explicit string.")
    return value


def encode_canonical_key(value: object) -> str:
    """Encode one canonical key as an exact, reversible token."""
    return "k:" + dumps(require_canonical_key(value), ensure_ascii=False, separators=(",", ":"))


def decode_canonical_key(token: object) -> str:
    """Decode a canonical-key token, refusing any other token shape."""
    if type(token) is not str or not token.startswith("k:"):
        raise ValueError("a canonical-key token is malformed.")
    return require_canonical_key(loads(token[2:]))


__all__ = [
    "CanonicalKeyComparator",
    "ExactStringComparator",
    "UtcInstantComparator",
    "decode_canonical_key",
    "decode_utc_instant",
    "encode_canonical_key",
    "encode_utc_instant",
    "require_canonical_key",
    "require_utc_instant",
]
