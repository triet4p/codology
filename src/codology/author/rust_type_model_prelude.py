"""Shared Rust declarations emitted into every generated domain type model."""

from __future__ import annotations

from typing import Final

PRELUDE_RUST: Final[str] = """\
/// Explicit three-state field presence, never collapsed into `Option`.
/// Mirrors the portable structural payload codec's `FieldState<T>` so missing,
/// explicit null and present values stay distinguishable for checked IR.
#[derive(Clone, Debug, PartialEq)]
pub enum DomainFieldState<T> {
    Missing,
    Null,
    Value(T),
}

impl<T> DomainFieldState<T> {
    pub fn is_missing(&self) -> bool {
        matches!(self, Self::Missing)
    }

    pub fn is_null(&self) -> bool {
        matches!(self, Self::Null)
    }

    pub fn value(&self) -> Option<&T> {
        match self {
            Self::Value(value) => Some(value),
            Self::Missing | Self::Null => None,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DomainFieldMetadata {
    pub name: &'static str,
    pub native_name: &'static str,
    pub type_kind: &'static str,
    pub required: Option<bool>,
    pub nullable: Option<bool>,
    pub unit: Option<&'static str>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DomainRelationshipMetadata {
    pub name: &'static str,
    pub native_name: &'static str,
    pub owner_identity: &'static str,
    pub owner_version: &'static str,
    pub target_identity: &'static str,
    pub target_version: &'static str,
    pub target_kind: &'static str,
    pub cardinality: &'static str,
    pub required: bool,
    pub navigable: bool,
    pub visibility: &'static str,
}

pub fn domain_relationship_metadata(
    owner_identity: &str, owner_version: &str, name: &str
) -> Option<&'static DomainRelationshipMetadata> {
    DOMAIN_RELATIONSHIPS.iter().find(|item| {
        item.owner_identity == owner_identity
            && item.owner_version == owner_version
            && item.name == name
    })
}
"""

__all__ = ["PRELUDE_RUST"]
