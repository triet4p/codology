import { validateScalarPayload, type ScalarProfileDescriptor } from "./structural-payload-validation.js";
import {
  codecFail,
  ExactDate,
  ExactDecimal,
  ExactDuration,
  ExactInstant,
  ExactMoney,
  INT64_MAX,
  INT64_MIN,
  jsonType,
  nativeTypeName,
  pointer,
  type NativeValue,
  type WireValue,
} from "./structural-codec-types.js";
import { wellFormedUnicode } from "./structural-parser.js";
import { StructuralIrError, isRecord } from "./structural-types.js";

const SCALAR_MESSAGE = "value violates its exact scalar domain";
const DECIMAL = /^(-?)(0|[1-9][0-9]*)(?:\.([0-9]+))?$/;
const INSTANT = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:[0-9]{2})$/;
const DAYS_PER_SECOND = 86_400n;
const MICROS_PER_SECOND = 1_000_000n;
const MICROS_PER_DAY = DAYS_PER_SECOND * MICROS_PER_SECOND;

const SCALAR_DOMAIN: Readonly<Record<ScalarProfileDescriptor["name"], string>> = {
  str: "string",
  bool: "boolean",
  int64: "Int64 string",
  decimal: "Decimal string",
  money: "{minor_units, currency, minor_unit_scale}",
  date: "YYYY-MM-DD",
  instant: "offset-qualified microsecond timestamp",
  duration: "{value, unit}",
};

export function decodeScalar(
  descriptor: ScalarProfileDescriptor,
  wire: unknown,
  path: string,
): NativeValue {
  checkObjectMembers(descriptor, wire, path);
  validateWireScalar(descriptor, wire, path);
  const text = typeof wire === "string" ? wire : "";
  switch (descriptor.name) {
    case "str":
    case "bool":
      return wire as string | boolean;
    case "int64":
      return BigInt(text);
    case "decimal": {
      const parts = decimalParts(text, path);
      return new ExactDecimal(text, parts.precision, parts.scale);
    }
    case "money": {
      const record = wire as Record<string, unknown>;
      return new ExactMoney(
        BigInt(String(record["minor_units"])),
        String(record["currency"]),
        Number(record["minor_unit_scale"]),
      );
    }
    case "date":
      return new ExactDate(text);
    case "instant":
      return normalizeInstant(text, path);
    case "duration": {
      const record = wire as Record<string, unknown>;
      return new ExactDuration(BigInt(String(record["value"])));
    }
  }
}

export function encodeScalar(
  descriptor: ScalarProfileDescriptor,
  native: unknown,
  path: string,
): WireValue {
  const domain = SCALAR_DOMAIN[descriptor.name];
  let wire: WireValue;
  switch (descriptor.name) {
    case "str":
      if (typeof native !== "string") {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native;
      break;
    case "bool":
      if (typeof native !== "boolean") {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native;
      break;
    case "int64":
      if (typeof native !== "bigint" || native < INT64_MIN || native > INT64_MAX) {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native.toString();
      break;
    case "decimal":
      if (!(native instanceof ExactDecimal)) {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native.asWire();
      break;
    case "money":
      if (!(native instanceof ExactMoney) || typeof native.minorUnits !== "bigint") {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native.asWire();
      break;
    case "date":
      if (!(native instanceof ExactDate)) {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native.asWire();
      break;
    case "instant":
      if (!(native instanceof ExactInstant) || typeof native.utcMicros !== "bigint") {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native.asWire();
      if (normalizeInstant(wire, path).utcMicros !== native.utcMicros) {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      break;
    case "duration":
      if (!(native instanceof ExactDuration) || typeof native.micros !== "bigint") {
        codecFail("invalid_value", path, SCALAR_MESSAGE, domain, nativeTypeName(native));
      }
      wire = native.asWire();
      break;
  }
  validateWireScalar(descriptor, wire, path, nativeTypeName(native));
  return wire;
}

export function validateWireScalar(
  descriptor: ScalarProfileDescriptor,
  wire: unknown,
  path: string,
  actualOverride?: string,
): void {
  if (descriptor.name === "str" && typeof wire === "string" && !wellFormedUnicode(wire)) {
    codecFail("invalid_value", path, SCALAR_MESSAGE, "well-formed Unicode string", actualOverride ?? jsonType(wire));
  }
  try {
    validateScalarPayload(descriptor, wire, path);
  } catch (error) {
    if (!(error instanceof StructuralIrError)) throw error;
    const expected = expectedFor(error.path || path, descriptor);
    const actual = actualOverride ?? jsonType(wire);
    codecFail("invalid_value", error.path || path, SCALAR_MESSAGE, expected, actual);
  }
}

function expectedFor(path: string, descriptor: ScalarProfileDescriptor): string {
  if (path.endsWith("/unit")) return "microsecond";
  if (path.endsWith("/minor_units") || path.endsWith("/value")) return "Int64 string";
  if (path.endsWith("/minor_unit_scale")) return "0..38";
  if (path.endsWith("/currency")) return "[A-Z]{3}";
  return SCALAR_DOMAIN[descriptor.name];
}

/** Reject host undefined and undeclared members before grammar validation. */
function checkObjectMembers(
  descriptor: ScalarProfileDescriptor,
  wire: unknown,
  path: string,
): void {
  const keys =
    descriptor.name === "money"
      ? ["minor_units", "currency", "minor_unit_scale"]
      : descriptor.name === "duration"
        ? ["value", "unit"]
        : undefined;
  if (keys === undefined) return;
  if (!isRecord(wire)) {
    codecFail("invalid_value", path, SCALAR_MESSAGE, SCALAR_DOMAIN[descriptor.name], jsonType(wire));
  }
  for (const key of keys) {
    if (Object.hasOwn(wire, key) && wire[key] === undefined) {
      codecFail("undefined_not_json", pointer(path, key), "undefined is not a JSON value", "JSON value", "undefined");
    }
  }
}

function decimalParts(text: string, path: string): { readonly precision: number; readonly scale: number } {
  const match = DECIMAL.exec(text);
  if (match === null) {
    codecFail("invalid_value", path, SCALAR_MESSAGE, "Decimal string", "string");
  }
  const integer = match[2] ?? "";
  const fraction = match[3] ?? "";
  const coefficient = `${integer}${fraction}`.replace(/^0+/, "") || "0";
  return { precision: coefficient.length, scale: fraction.length };
}

/** Exact integer-microsecond UTC normalization with no Date.parse truncation. */
function normalizeInstant(text: string, path: string): ExactInstant {
  const match = INSTANT.exec(text);
  if (match === null) {
    codecFail("invalid_value", path, SCALAR_MESSAGE, SCALAR_DOMAIN.instant, "string");
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6]);
  const fraction = (match[7] ?? "").padEnd(6, "0");
  const zone = match[8] ?? "Z";
  const offsetMinutes =
    zone === "Z"
      ? 0
      : (zone[0] === "+" ? 1 : -1) *
        (Number(zone.slice(1, 3)) * 60 + Number(zone.slice(4, 6)));
  const localDays = daysFromCivil(year, month, day);
  const utcMicros =
    (BigInt(localDays) * DAYS_PER_SECOND +
      BigInt(hour) * 3600n +
      BigInt(minute) * 60n +
      BigInt(second) -
      BigInt(offsetMinutes) * 60n) *
      MICROS_PER_SECOND +
    BigInt(fraction);
  const utcDays = floorDiv(utcMicros, MICROS_PER_DAY);
  if (utcDays < daysFromCivil(1, 1, 1) || utcDays > daysFromCivil(9999, 12, 31)) {
    codecFail("invalid_value", path, SCALAR_MESSAGE, "UTC year 0001..9999", "string");
  }
  const civil = civilFromDays(Number(utcDays));
  const dayMicros = utcMicros - utcDays * MICROS_PER_DAY;
  const utcHour = dayMicros / 3_600_000_000n;
  const utcMinute = (dayMicros % 3_600_000_000n) / 60_000_000n;
  const utcSecond = (dayMicros % 60_000_000n) / MICROS_PER_SECOND;
  const utcText =
    `${pad(civil.year, 4)}-${pad(civil.month, 2)}-${pad(civil.day, 2)}` +
    `T${pad(Number(utcHour), 2)}:${pad(Number(utcMinute), 2)}:${pad(Number(utcSecond), 2)}.${fraction}Z`;
  return new ExactInstant(utcMicros, utcText);
}

function floorDiv(value: bigint, divisor: bigint): bigint {
  const quotient = value / divisor;
  return value % divisor < 0n ? quotient - 1n : quotient;
}

function daysFromCivil(year: number, month: number, day: number): number {
  const shifted = year - (month <= 2 ? 1 : 0);
  const era = Math.floor(shifted / 400);
  const yearOfEra = shifted - era * 400;
  const dayOfYear = Math.floor((153 * (month + (month > 2 ? -3 : 9)) + 2) / 5) + day - 1;
  const dayOfEra =
    yearOfEra * 365 + Math.floor(yearOfEra / 4) - Math.floor(yearOfEra / 100) + dayOfYear;
  return era * 146097 + dayOfEra - 719468;
}

function civilFromDays(days: number): { readonly year: number; readonly month: number; readonly day: number } {
  const shifted = days + 719468;
  const era = Math.floor(shifted / 146097);
  const dayOfEra = shifted - era * 146097;
  const yearOfEra = Math.floor(
    (dayOfEra - Math.floor(dayOfEra / 1460) + Math.floor(dayOfEra / 36524) - Math.floor(dayOfEra / 146096)) / 365,
  );
  const year = yearOfEra + era * 400;
  const dayOfYear = dayOfEra - (365 * yearOfEra + Math.floor(yearOfEra / 4) - Math.floor(yearOfEra / 100));
  const monthPrime = Math.floor((5 * dayOfYear + 2) / 153);
  const day = dayOfYear - Math.floor((153 * monthPrime + 2) / 5) + 1;
  const month = monthPrime + (monthPrime < 10 ? 3 : -9);
  return { year: year + (month <= 2 ? 1 : 0), month, day };
}

function pad(value: number, width: number): string {
  return String(value).padStart(width, "0");
}
