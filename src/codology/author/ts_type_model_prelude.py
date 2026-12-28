"""Shared TypeScript declarations emitted into every generated domain type model."""

from __future__ import annotations

from typing import Final

PRELUDE_TS: Final[str] = """\
/** Explicit three-state field presence; missing, null and value stay distinct. */
export type DomainFieldState<T> =
  | { readonly kind: "missing" }
  | { readonly kind: "null" }
  | { readonly kind: "value"; readonly value: T };

export const DOMAIN_MISSING: DomainFieldState<never> = { kind: "missing" };
export const DOMAIN_NULL: DomainFieldState<never> = { kind: "null" };

export function domainValue<T>(value: T): DomainFieldState<T> {
  return { kind: "value", value };
}

/** Exact Decimal text at declared precision and scale; no binary float. */
export interface DomainDecimal {
  asWire(): string;
}

/** Validated proleptic Gregorian calendar day, YYYY-MM-DD, no timezone. */
export interface DomainDate {
  asWire(): string;
}

/** Exact UTC-normalized instant at microsecond resolution. */
export interface DomainInstant {
  readonly utcMicros: bigint;
  asWire(): string;
}

/** Exact minor-unit count, uppercase ASCII currency and decimal quantum scale. */
export interface DomainMoney {
  readonly minorUnits: bigint;
  readonly currency: string;
  readonly minorUnitScale: number;
  asWire(): {
    readonly minor_units: string;
    readonly currency: string;
    readonly minor_unit_scale: string;
  };
}

/** Exact signed microsecond count with the fixed microsecond unit. */
export interface DomainDuration {
  readonly micros: bigint;
  readonly unit: "microsecond";
  asWire(): { readonly value: string; readonly unit: "microsecond" };
}

export interface DomainFieldMetadata {
  readonly name: string;
  readonly nativeName: string;
  readonly typeKind: string;
  readonly required: boolean | null;
  readonly nullable: boolean | null;
  readonly unit: string | null;
}

export interface DomainRelationshipMetadata {
  readonly name: string;
  readonly nativeName: string;
  readonly ownerIdentity: string;
  readonly ownerVersion: string;
  readonly targetIdentity: string;
  readonly targetVersion: string;
  readonly targetKind: string;
  readonly cardinality: string;
  readonly required: boolean;
  readonly navigable: boolean;
  readonly visibility: string;
}

export function domainRelationshipMetadata(
  ownerIdentity: string,
  ownerVersion: string,
  name: string,
): DomainRelationshipMetadata | undefined {
  return DOMAIN_RELATIONSHIPS.find(
    (item) =>
      item.ownerIdentity === ownerIdentity
      && item.ownerVersion === ownerVersion
      && item.name === name,
  );
}
"""

__all__ = ["PRELUDE_TS"]
