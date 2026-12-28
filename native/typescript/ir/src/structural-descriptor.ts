import {
  DESCRIPTOR_FORMAT_V2,
  fail,
  isRecord,
  pointer,
  type DescriptorFormat,
  type ErrorDetails,
  type StructuralDescriptorScalarFieldType,
  type StructuralEnumFieldType,
} from "./structural-types.js";

export function descriptorBoolean(
  value: unknown,
  path: string,
  details: ErrorDetails,
): boolean {
  if (typeof value !== "boolean") {
    return fail("invalid_descriptor", path, "descriptor presence metadata must be an explicit boolean", {
      ...details,
      expected: "boolean",
      actual: value === undefined ? "missing" : typeof value,
    });
  }
  return value;
}

export function parseDescriptorScalar(
  name: string,
  record: Record<string, unknown>,
  path: string,
  details: ErrorDetails,
  descriptorFormat: DescriptorFormat,
): StructuralDescriptorScalarFieldType {
  if (descriptorFormat !== DESCRIPTOR_FORMAT_V2) {
    return fail("invalid_descriptor", "/descriptorFormat", "typed scalar metadata requires descriptorFormat /2", {
      ...details,
      expected: DESCRIPTOR_FORMAT_V2,
      actual: descriptorFormat,
    });
  }
  if (name === "int64") {
    noConstraints(record, path, details, name);
    return Object.freeze({ kind: "scalar", name });
  }
  if (name === "decimal") {
    const constraints = descriptorRecord(record.constraints, pointer(path, "constraints"), ["precision", "scale"], details);
    const precision = descriptorInteger(constraints.precision, pointer(pointer(path, "constraints"), "precision"), details, 1, 38);
    const scale = descriptorInteger(constraints.scale, pointer(pointer(path, "constraints"), "scale"), details, 0, 38);
    return Object.freeze({ kind: "scalar", name, precision, scale });
  }
  if (name === "money") {
    const constraints = descriptorRecord(
      record.constraints,
      pointer(path, "constraints"),
      ["currency", "minor_unit_scale"],
      details,
    );
    if (typeof constraints.currency !== "string" || !/^[A-Z]{3}$/.test(constraints.currency)) {
      return fail(
        "invalid_descriptor",
        pointer(pointer(path, "constraints"), "currency"),
        "Money currency must be three uppercase ASCII letters",
        { ...details, expected: "[A-Z]{3}", actual: typeof constraints.currency },
      );
    }
    const minorUnitScale = descriptorInteger(
      constraints.minor_unit_scale,
      pointer(pointer(path, "constraints"), "minor_unit_scale"),
      details,
      0,
      38,
    );
    return Object.freeze({ kind: "scalar", name, currency: constraints.currency, minorUnitScale });
  }
  if (name === "date" || name === "instant" || name === "duration") {
    noConstraints(record, path, details, name);
    return Object.freeze({ kind: "scalar", name });
  }
  return fail("unsupported_fact", pointer(path, "name"), "unsupported structural scalar descriptor", {
    ...details,
    expected: "int64, decimal, money, date, instant, or duration",
    actual: name,
  });
}

export function parseEnumDescriptor(
  value: unknown,
  path: string,
  details: ErrorDetails,
  descriptorFormat: DescriptorFormat,
): StructuralEnumFieldType {
  if (descriptorFormat !== DESCRIPTOR_FORMAT_V2) {
    return fail("invalid_descriptor", "/descriptorFormat", "enum descriptors require descriptorFormat /2", {
      ...details,
      expected: DESCRIPTOR_FORMAT_V2,
      actual: descriptorFormat,
    });
  }
  const record = descriptorRecord(value, path, ["kind", "open", "members"], details);
  const open = descriptorBoolean(record.open, pointer(path, "open"), details);
  if (!Array.isArray(record.members)) {
    return fail("invalid_descriptor", pointer(path, "members"), "enum members must be an array", {
      ...details,
      expected: "array",
      actual: record.members === undefined ? "missing" : typeof record.members,
    });
  }
  const members = record.members.map((member, index) => {
    if (typeof member !== "string") {
      return fail("invalid_descriptor", pointer(pointer(path, "members"), index), "enum member token must be a string", {
        ...details,
        expected: "string",
        actual: typeof member,
      });
    }
    return member;
  });
  if (new Set(members).size !== members.length) {
    return fail("invalid_descriptor", pointer(path, "members"), "enum member tokens must be unique", {
      ...details,
      expected: "unique member tokens",
      actual: "duplicate token",
    });
  }
  return Object.freeze({ kind: "enum", open, members: Object.freeze(members) });
}

function noConstraints(
  record: Record<string, unknown>,
  path: string,
  details: ErrorDetails,
  name: string,
): void {
  if (Object.hasOwn(record, "constraints")) {
    fail("invalid_descriptor", pointer(path, "constraints"), `${name} uses fixed profile constraints`, {
      ...details,
      expected: "no constraints property",
      actual: "present",
    });
  }
}

function descriptorRecord(
  value: unknown,
  path: string,
  required: readonly string[],
  details: ErrorDetails,
): Record<string, unknown> {
  if (!isRecord(value)) {
    return fail("invalid_descriptor", path, "required descriptor metadata must be an object", {
      ...details,
      expected: "object",
      actual: value === undefined ? "missing" : value === null ? "null" : typeof value,
    });
  }
  for (const property of Object.keys(value)) {
    if (!required.includes(property)) {
      fail("invalid_descriptor", pointer(path, property), "unknown descriptor metadata property", {
        ...details,
        expected: required.join(", "),
        actual: property,
      });
    }
  }
  for (const property of required) {
    if (!Object.hasOwn(value, property)) {
      fail("invalid_descriptor", pointer(path, property), "required descriptor metadata is missing", {
        ...details,
        expected: "present property",
        actual: "missing",
      });
    }
  }
  return value;
}

function descriptorInteger(
  value: unknown,
  path: string,
  details: ErrorDetails,
  minimum: number,
  maximum: number,
): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < minimum || value > maximum) {
    return fail("invalid_descriptor", path, "descriptor constraint is outside its exact supported range", {
      ...details,
      expected: `integer ${minimum}..${maximum}`,
      actual: value === undefined ? "missing" : typeof value,
    });
  }
  return value;
}
