import {
  fail,
  isRecord,
  type StructuralDescriptorScalarName,
  type StructuralDescriptorScalarFieldType,
  type StructuralEnumFieldType,
} from "./structural-types.js";

export interface ScalarProfileDescriptor {
  readonly kind: "scalar";
  readonly name: StructuralDescriptorScalarName | "str" | "bool";
  readonly precision?: number | undefined;
  readonly scale?: number | undefined;
  readonly currency?: string | undefined;
  readonly minorUnitScale?: number | undefined;
}

export type PayloadScalarDescriptor = StructuralDescriptorScalarFieldType | ScalarProfileDescriptor;

const INT64 = /^(?:0|[1-9][0-9]*|-[1-9][0-9]*)$/;
const DECIMAL = /^(-?)(0|[1-9][0-9]*)(?:\.([0-9]+))?$/;
const DATE = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/;
const INSTANT = /^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:[0-9]{2})$/;
const INT64_MAX = "9223372036854775807";
const INT64_MIN_MAGNITUDE = "9223372036854775808";

export function validateScalarPayload(
  fieldType: PayloadScalarDescriptor | StructuralEnumFieldType,
  value: unknown,
  path: string,
): void {
  if (fieldType.kind === "enum") {
    if (typeof value !== "string") {
      invalid(path, "enum value must be a string", "string", kindOf(value));
    }
    if (!fieldType.open && !fieldType.members.includes(value)) {
      invalid(path, "closed enum value is not a declared member", fieldType.members.join(" or "), value);
    }
    return;
  }

  switch (fieldType.name) {
    case "str":
      if (typeof value !== "string") {
        invalid(path, "string scalar has the wrong JSON type", "string", kindOf(value));
      }
      return;
    case "bool":
      if (typeof value !== "boolean") {
        invalid(path, "boolean scalar has the wrong JSON type", "boolean", kindOf(value));
      }
      return;
    case "int64":
      validateInt64(value, path);
      return;
    case "decimal":
      validateDecimal(value, fieldType.precision, fieldType.scale, path);
      return;
    case "money":
      validateMoney(value, fieldType.currency, fieldType.minorUnitScale, path);
      return;
    case "date":
      validateDate(value, path);
      return;
    case "instant":
      validateInstant(value, path);
      return;
    case "duration":
      if (!isRecord(value) || !hasExactKeys(value, ["value", "unit"])) {
        invalid(path, "Duration requires value and unit members", "{value, unit}", kindOf(value));
      }
      if (value.unit !== "microsecond") {
        invalid(`${path}/unit`, "Duration unit is exact", "microsecond", kindOf(value.unit));
      }
      validateInt64(value.value, `${path}/value`);
      return;
  }
}

function validateInt64(value: unknown, path: string): void {
  if (typeof value !== "string" || !INT64.test(value)) {
    invalid(path, "Int64 requires canonical signed decimal text", "Int64 string", kindOf(value));
  }
  const negative = value.startsWith("-");
  const digits = negative ? value.slice(1) : value;
  const limit = negative ? INT64_MIN_MAGNITUDE : INT64_MAX;
  if (digits.length > limit.length || (digits.length === limit.length && digits > limit)) {
    invalid(path, "Int64 value is out of range", "signed 64-bit integer", value);
  }
}

function validateDecimal(
  value: unknown,
  precision: number | undefined,
  scale: number | undefined,
  path: string,
): void {
  if (typeof value !== "string") {
    invalid(path, "Decimal requires exact decimal text", "Decimal string", kindOf(value));
  }
  const match = DECIMAL.exec(value);
  if (match === null) {
    invalid(path, "Decimal text is not in the exact profile grammar", "plain decimal text", "invalid syntax");
  }
  const sign = match[1];
  const integer = match[2];
  const fraction = match[3] ?? "";
  if (sign === "-" && !/[1-9]/.test(integer + fraction)) {
    invalid(path, "negative zero is not an exact Decimal value", "non-negative zero spelling", value);
  }
  const coefficient = `${integer}${fraction}`.replace(/^0+/, "") || "0";
  const actualPrecision = coefficient.length;
  const actualScale = fraction.length;
  const maxPrecision = precision ?? 38;
  const scaleValid = scale === undefined ? actualScale <= 38 : actualScale === scale;
  if (actualPrecision > maxPrecision || !scaleValid) {
    invalid(
      path,
      "Decimal value violates its declared precision or scale",
      `precision <= ${maxPrecision}, ${scale === undefined ? "scale <= 38" : `exact scale ${scale}`}`,
      "decimal",
    );
  }
}

function validateMoney(
  value: unknown,
  currency: string | undefined,
  minorUnitScale: number | undefined,
  path: string,
): void {
  if (!isRecord(value) || !hasExactKeys(value, ["minor_units", "currency", "minor_unit_scale"])) {
    invalid(
      path,
      "Money requires exactly its three profile members",
      "{minor_units, currency, minor_unit_scale}",
      kindOf(value),
    );
  }
  validateInt64(value.minor_units, `${path}/minor_units`);
  if (typeof value.minor_unit_scale !== "string" || !/^(?:0|[1-9][0-9]*)$/.test(value.minor_unit_scale)) {
    invalid(`${path}/minor_unit_scale`, "Money scale is not canonical unsigned text", "0..38", kindOf(value.minor_unit_scale));
  }
  if (currency === undefined) {
    if (typeof value.currency !== "string" || !/^[A-Z]{3}$/.test(value.currency)) {
      invalid(`${path}/currency`, "Money currency is not a three-letter uppercase ASCII code", "[A-Z]{3}", "string");
    }
  } else if (value.currency !== currency) {
    invalid(path, "Money value does not match its exact currency", "declared currency", "string");
  }
  const scaleNumber = Number(value.minor_unit_scale);
  if (minorUnitScale === undefined) {
    if (scaleNumber > 38) {
      invalid(`${path}/minor_unit_scale`, "Money scale is out of range", "0..38", "number");
    }
  } else if (value.minor_unit_scale !== String(minorUnitScale)) {
    invalid(path, "Money value does not match its exact unit scale", "declared minor unit scale", "string");
  }
}

function validateDate(value: unknown, path: string): void {
  if (typeof value !== "string") {
    invalid(path, "Date requires exact YYYY-MM-DD text", "YYYY-MM-DD", kindOf(value));
  }
  const match = DATE.exec(value);
  if (match === null) {
    invalid(path, "Date text is outside the exact profile grammar", "YYYY-MM-DD", "invalid syntax");
  }
  if (!validCalendarDate(Number(match[1] ?? "0"), Number(match[2] ?? "0"), Number(match[3] ?? "0"))) {
    invalid(path, "Date is not a Gregorian calendar day", "valid YYYY-MM-DD", value);
  }
}

function validateInstant(value: unknown, path: string): void {
  if (typeof value !== "string") {
    invalid(path, "Instant requires offset-qualified timestamp text", "Instant string", kindOf(value));
  }
  const match = INSTANT.exec(value);
  if (match === null) {
    invalid(path, "Instant text is outside the exact profile grammar", "offset-qualified microsecond timestamp", "invalid syntax");
  }
  const dayText = match[1] ?? "";
  const day = DATE.exec(dayText);
  if (day === null || !validCalendarDate(Number(day[1] ?? "0"), Number(day[2] ?? "0"), Number(day[3] ?? "0"))) {
    invalid(path, "Instant date is not a Gregorian calendar day", "valid YYYY-MM-DD", dayText);
  }
  const hour = Number(match[2] ?? "0");
  const minute = Number(match[3] ?? "0");
  const second = Number(match[4] ?? "0");
  if (hour > 23 || minute > 59 || second > 59) {
    invalid(path, "Instant clock time is outside its supported range", "HH 00..23, mm/ss 00..59", value);
  }
  const zone = match[6];
  if (zone === undefined) {
    invalid(path, "Instant offset is missing", "Z or signed HH:MM", "missing");
  }
  let offsetMinutes = 0;
  if (zone !== "Z") {
    const zoneHour = Number(zone.slice(1, 3));
    const zoneMinute = Number(zone.slice(4, 6));
    if (zoneHour > 14 || zoneMinute > 59 || (zoneHour === 14 && zoneMinute !== 0) || zone === "-00:00") {
      invalid(path, "Instant offset is not a supported known offset", "offset up to ±14:00", zone);
    }
    const sign = zone[0] === "+" ? 1 : -1;
    offsetMinutes = sign * (zoneHour * 60 + zoneMinute);
  }
  const normalized = new Date(0);
  normalized.setUTCFullYear(Number(day[1]), Number(day[2]) - 1, Number(day[3]));
  normalized.setUTCHours(hour, minute - offsetMinutes, second, 0);
  const normalizedYear = normalized.getUTCFullYear();
  if (normalizedYear < 1 || normalizedYear > 9999) {
    invalid(path, "Instant normalization leaves the supported year range", "UTC year 0001..9999", value);
  }
}

function validCalendarDate(year: number, month: number, day: number): boolean {
  if (year < 1 || year > 9999 || month < 1 || month > 12 || day < 1) return false;
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day <= (days[month - 1] ?? 0);
}

function hasExactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}

function kindOf(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  return typeof value;
}

function invalid(path: string, message: string, expected: string, actual: string): never {
  return fail("payload_invalid", path, message, { expected, actual });
}
