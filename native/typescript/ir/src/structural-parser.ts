import {
  DESCRIPTOR_FORMAT_V1,
  DESCRIPTOR_FORMAT_V2,
  EXTENSION_KEY,
  MAX_INLINE_VALUE_DEPTH,
  SCALAR_NAMES,
  STRUCTURAL_IR_FORMAT,
  StructuralIrError,
  array,
  boolean,
  fail,
  hasOwn,
  isRecord,
  isScalarName,
  optionalBoolean,
  optionalText,
  object,
  parseKey,
  parseReference,
  pointer,
  text,
  type DescriptorFormat,
  type ErrorDetails,
  type PendingEdge,
  type StructuralComposition,
  type StructuralField,
  type StructuralFieldType,
  type StructuralInterface,
  type StructuralIrShape,
  type StructuralKey,
  type StructuralLink,
  type StructuralModule,
  type StructuralObjectType,
  type StructuralReference,
  type StructuralValue,
} from "./structural-types.js";
import {
  descriptorBoolean,
  parseDescriptorScalar,
  parseEnumDescriptor,
} from "./structural-descriptor.js";

function parseModule(value: unknown, index: number): StructuralModule {
  const path = pointer("/modules", index);
  const record = object(value, path, ["identity", "version", "exports"]);
  const identity = text(record.identity, pointer(path, "identity"));
  const version = text(record.version, pointer(path, "version"));
  const owner = { identity, version };
  const exports: StructuralReference[] = [];
  const seen = new Set<string>();
  for (const [exportIndex, raw] of array(record.exports, pointer(path, "exports")).entries()) {
    const exportPath = pointer(pointer(path, "exports"), exportIndex);
    const exported = parseReference(raw, exportPath, { owner });
    const referenceKey = JSON.stringify([exported.kind, exported.identity, exported.version]);
    if (seen.has(referenceKey)) {
      fail("invalid_document", exportPath, "module export set contains a duplicate reference", {
        identity: exported.identity,
        version: exported.version,
        kind: exported.kind,
        owner,
        expected: "unique export reference",
        actual: `${exported.kind} ${exported.identity}@${exported.version}`,
      });
    }
    seen.add(referenceKey);
    exports.push(exported);
  }
  return Object.freeze({ identity, version, exports: Object.freeze(exports) });
}

function parseFieldType(
  value: unknown,
  path: string,
  details: ErrorDetails,
  depth: number,
  pending: PendingEdge[],
  sourceOwner: StructuralKey,
  descriptorFormat: DescriptorFormat,
): StructuralFieldType {
  const discriminator = object(
    value,
    path,
    ["kind"],
    ["name", "target", "fields", "constraints", "open", "members"],
    details,
  );
  const kind = text(discriminator.kind, pointer(path, "kind"), details);
  if (kind === "scalar") {
    const record = object(value, path, ["kind", "name"], ["constraints"], details);
    const name = text(record.name, pointer(path, "name"), details);
    if (isScalarName(name)) {
      if (hasOwn(record, "constraints")) {
        return fail(
          "invalid_descriptor",
          pointer(path, "constraints"),
          "legacy scalar descriptors do not accept v2 constraint metadata",
          { ...details, expected: "no constraints property", actual: "present" },
        );
      }
      return Object.freeze({ kind, name });
    }
    return parseDescriptorScalar(name, record, path, details, descriptorFormat);
  }
  if (kind === "enum") return parseEnumDescriptor(value, path, details, descriptorFormat);
  if (kind === "valueRef") {
    const record = object(value, path, ["kind", "target"], [], details);
    const target = parseKey(record.target, pointer(path, "target"), details);
    pending.push({ sourceOwner, target, expectedKind: "Value", path: pointer(path, "target") });
    return Object.freeze({ kind, target });
  }
  if (kind === "inlineValue") {
    const record = object(value, path, ["kind", "fields"], [], details);
    if (depth >= MAX_INLINE_VALUE_DEPTH) {
      return fail("invalid_document", path, "inlineValue nesting exceeds the supported depth", {
        ...details,
        expected: `at most ${MAX_INLINE_VALUE_DEPTH} inlineValue levels`,
        actual: String(depth + 1),
      });
    }
    const fields = parseFields(
      record.fields,
      pointer(path, "fields"),
      details,
      depth + 1,
      pending,
      sourceOwner,
      descriptorFormat,
    );
    return Object.freeze({ kind, fields: Object.freeze(fields) });
  }
  return fail("invalid_document", pointer(path, "kind"), "unsupported field type kind", {
    ...details,
    expected: "scalar, enum, valueRef, or inlineValue",
    actual: kind,
  });
}

function parseFields(
  value: unknown,
  path: string,
  details: ErrorDetails,
  depth: number,
  pending: PendingEdge[],
  sourceOwner: StructuralKey,
  descriptorFormat: DescriptorFormat,
): StructuralField[] {
  const result: StructuralField[] = [];
  const names = new Set<string>();
  for (const [index, raw] of array(value, path, details).entries()) {
    const fieldPath = pointer(path, index);
    const record = object(raw, fieldPath, ["name", "type"], ["required", "nullable", "unit"], details);
    const name = text(record.name, pointer(fieldPath, "name"), details);
    if (names.has(name)) {
      fail("invalid_document", pointer(fieldPath, "name"), "field set contains a duplicate name", {
        ...details,
        expected: "unique field name",
        actual: name,
      });
    }
    names.add(name);
    const fieldType = parseFieldType(
      record.type,
      pointer(fieldPath, "type"),
      details,
      depth,
      pending,
      sourceOwner,
      descriptorFormat,
    );
    const required =
      descriptorFormat === DESCRIPTOR_FORMAT_V2
        ? descriptorBoolean(record.required, pointer(fieldPath, "required"), details)
        : optionalBoolean(record, "required", fieldPath, details);
    const nullable =
      descriptorFormat === DESCRIPTOR_FORMAT_V2
        ? descriptorBoolean(record.nullable, pointer(fieldPath, "nullable"), details)
        : optionalBoolean(record, "nullable", fieldPath, details);
    const unit = optionalText(record, "unit", fieldPath, details);
    if (fieldType.kind === "scalar" && fieldType.name === "duration" && unit !== "microsecond") {
      fail(
        "invalid_descriptor",
        pointer(fieldPath, "unit"),
        "Duration fields require the exact microsecond unit",
        { ...details, expected: "microsecond", actual: unit ?? "missing" },
      );
    }
    result.push(Object.freeze({
      name,
      type: fieldType,
      ...(required === undefined ? {} : { required }),
      ...(nullable === undefined ? {} : { nullable }),
      ...(unit === undefined ? {} : { unit }),
    }));
  }
  return result;
}

function parseLink(
  value: unknown,
  path: string,
  details: ErrorDetails,
  pending: PendingEdge[],
  sourceOwner: StructuralKey,
): StructuralLink {
  const record = object(
    value,
    path,
    ["name", "target", "cardinality", "required", "navigable", "visibility"],
    [],
    details,
  );
  const name = text(record.name, pointer(path, "name"), details);
  const targetPath = pointer(path, "target");
  const target = parseReference(record.target, targetPath, details);
  const cardinality = text(record.cardinality, pointer(path, "cardinality"), details);
  if (cardinality !== "one" && cardinality !== "many") {
    return fail("invalid_document", pointer(path, "cardinality"), "unsupported Link cardinality", {
      ...details,
      expected: "one or many",
      actual: cardinality,
    });
  }
  const visibility = text(record.visibility, pointer(path, "visibility"), details);
  if (visibility !== "exported" && visibility !== "internal") {
    return fail("invalid_document", pointer(path, "visibility"), "unsupported Link visibility", {
      ...details,
      expected: "exported or internal",
      actual: visibility,
    });
  }
  pending.push({
    sourceOwner,
    target,
    declaredKind: target.kind,
    expectedKind: "ObjectType",
    path: targetPath,
    kindPath: pointer(targetPath, "kind"),
    visibility,
    visibilityPath: pointer(path, "visibility"),
  });
  return Object.freeze({
    name,
    target,
    cardinality,
    required: boolean(record.required, pointer(path, "required"), details),
    navigable: boolean(record.navigable, pointer(path, "navigable"), details),
    visibility,
  });
}

function uniqueKeys(value: unknown, path: string, details: ErrorDetails): { identity: string; version: string }[] {
  const result: { identity: string; version: string }[] = [];
  const seen = new Set<string>();
  for (const [index, raw] of array(value, path, details).entries()) {
    const itemPath = pointer(path, index);
    const parsed = parseKey(raw, itemPath, details);
    const exact = JSON.stringify([parsed.identity, parsed.version]);
    if (seen.has(exact)) {
      fail("invalid_document", itemPath, "reference set contains a duplicate entry", {
        ...details,
        identity: parsed.identity,
        version: parsed.version,
        expected: "unique exact reference",
        actual: `${parsed.identity}@${parsed.version}`,
      });
    }
    seen.add(exact);
    result.push(parsed);
  }
  return result;
}

function parseObjectType(
  value: unknown,
  index: number,
  pending: PendingEdge[],
  descriptorFormat: DescriptorFormat,
): StructuralObjectType {
  const path = pointer("/objectTypes", index);
  const record = object(
    value,
    path,
    ["identity", "version", "kind", "owner", "fields", "links", "implements"],
    ["keyType"],
  );
  const identity = text(record.identity, pointer(path, "identity"));
  const version = text(record.version, pointer(path, "version"));
  const details = { identity, version, kind: "ObjectType" };
  const foundKind = text(record.kind, pointer(path, "kind"), details);
  if (foundKind !== "ObjectType") {
    return fail("wrong_kind", pointer(path, "kind"), "definition kind does not match its collection", {
      ...details,
      expected: "ObjectType",
      actual: foundKind,
    });
  }
  const owner = parseKey(record.owner, pointer(path, "owner"), details);
  const keyType = optionalText(record, "keyType", path, details);
  const fields = parseFields(record.fields, pointer(path, "fields"), details, 0, pending, owner, descriptorFormat);
  const links: StructuralLink[] = [];
  const linkNames = new Set<string>();
  for (const [linkIndex, rawLink] of array(record.links, pointer(path, "links"), details).entries()) {
    const linkPath = pointer(pointer(path, "links"), linkIndex);
    const link = parseLink(rawLink, linkPath, details, pending, owner);
    if (linkNames.has(link.name)) {
      fail("invalid_document", pointer(linkPath, "name"), "Link set contains a duplicate name", {
        ...details,
        expected: "unique Link name",
        actual: link.name,
      });
    }
    linkNames.add(link.name);
    links.push(link);
  }
  return Object.freeze({
    kind: "ObjectType",
    identity,
    version,
    owner,
    ...(keyType === undefined ? {} : { keyType }),
    fields: Object.freeze(fields),
    links: Object.freeze(links),
    implements: Object.freeze(uniqueKeys(record.implements, pointer(path, "implements"), details)),
  });
}

function parseValue(
  value: unknown,
  index: number,
  pending: PendingEdge[],
  descriptorFormat: DescriptorFormat,
): StructuralValue {
  const path = pointer("/values", index);
  const record = object(value, path, ["identity", "version", "kind", "owner", "fields"]);
  const identity = text(record.identity, pointer(path, "identity"));
  const version = text(record.version, pointer(path, "version"));
  const details = { identity, version, kind: "Value" };
  const foundKind = text(record.kind, pointer(path, "kind"), details);
  if (foundKind !== "Value") {
    return fail("wrong_kind", pointer(path, "kind"), "definition kind does not match its collection", {
      ...details,
      expected: "Value",
      actual: foundKind,
    });
  }
  const owner = parseKey(record.owner, pointer(path, "owner"), details);
  return Object.freeze({
    kind: "Value",
    identity,
    version,
    owner,
    fields: Object.freeze(parseFields(record.fields, pointer(path, "fields"), details, 0, pending, owner, descriptorFormat)),
  });
}

function parseInterface(
  value: unknown,
  index: number,
  pending: PendingEdge[],
  descriptorFormat: DescriptorFormat,
): StructuralInterface {
  const path = pointer("/interfaces", index);
  const record = object(value, path, ["identity", "version", "kind", "owner", "fields"]);
  const identity = text(record.identity, pointer(path, "identity"));
  const version = text(record.version, pointer(path, "version"));
  const details = { identity, version, kind: "Interface" };
  const foundKind = text(record.kind, pointer(path, "kind"), details);
  if (foundKind !== "Interface") {
    return fail("wrong_kind", pointer(path, "kind"), "definition kind does not match its collection", {
      ...details,
      expected: "Interface",
      actual: foundKind,
    });
  }
  const owner = parseKey(record.owner, pointer(path, "owner"), details);
  return Object.freeze({
    kind: "Interface",
    identity,
    version,
    owner,
    fields: Object.freeze(parseFields(record.fields, pointer(path, "fields"), details, 0, pending, owner, descriptorFormat)),
  });
}

function parseComposition(value: unknown, index: number): StructuralComposition {
  const path = pointer("/compositions", index);
  const record = object(value, path, ["identity", "version", "kind", "owner", "contract", "members"]);
  const identity = text(record.identity, pointer(path, "identity"));
  const version = text(record.version, pointer(path, "version"));
  const details = { identity, version, kind: "Composition" };
  const foundKind = text(record.kind, pointer(path, "kind"), details);
  if (foundKind !== "Composition") {
    return fail("wrong_kind", pointer(path, "kind"), "definition kind does not match its collection", {
      ...details,
      expected: "Composition",
      actual: foundKind,
    });
  }
  return Object.freeze({
    kind: "Composition",
    identity,
    version,
    owner: parseKey(record.owner, pointer(path, "owner"), details),
    contract: parseKey(record.contract, pointer(path, "contract"), details),
    members: Object.freeze(uniqueKeys(record.members, pointer(path, "members"), details)),
  });
}

type JsonScanFrame =
  | { kind: "object"; path: string; state: "key-or-end" | "key" | "separator"; seen: Set<string> }
  | { kind: "array"; path: string; state: "value-or-end" | "value" | "separator"; index: number };

const MAX_JSON_DEPTH = 1024;

export function scanJsonSource(source: string): void {
  let offset = 0;
  let nextPath: string | undefined = "";
  const frames: JsonScanFrame[] = [];
  const skipWhitespace = (): void => {
    while (offset < source.length && /\s/.test(source[offset] ?? "")) offset += 1;
  };
  const readString = (path: string): string => {
    const start = offset;
    offset += 1;
    while (offset < source.length) {
      const character = source[offset];
      if (character === "\\") {
        offset += 2;
      } else if (character === '"') {
        offset += 1;
        const decoded: unknown = JSON.parse(source.slice(start, offset));
        if (typeof decoded !== "string" || !wellFormedUnicode(decoded)) {
          fail("invalid_json", path, "invalid JSON string token");
        }
        return decoded;
      } else {
        offset += 1;
      }
    }
    return fail("invalid_json", path, "unterminated JSON string");
  };
  const validateNumberToken = (token: string, path: string): void => {
    if (!Number.isFinite(Number(token))) {
      fail("invalid_json", path, "JSON numbers must have finite JCS representations", {
        expected: "finite JSON number",
        actual: token,
      });
    }
  };

  while (nextPath !== undefined || frames.length > 0) {
    if (nextPath !== undefined) {
      skipWhitespace();
      const valuePath = nextPath;
      nextPath = undefined;
      if (offset >= source.length) {
        fail("invalid_json", valuePath, "JSON value is missing");
      }
      const character = source[offset];
      if (character === "{" || character === "[") {
        if (frames.length >= MAX_JSON_DEPTH) {
          fail("invalid_json", valuePath, "JSON nesting exceeds the supported depth", {
            expected: `at most ${MAX_JSON_DEPTH} JSON container levels`,
            actual: String(frames.length + 1),
          });
        }
        offset += 1;
        skipWhitespace();
        if (character === "{" && source[offset] === "}") {
          offset += 1;
          continue;
        }
        if (character === "[" && source[offset] === "]") {
          offset += 1;
          continue;
        }
        frames.push(
          character === "{"
            ? { kind: "object", path: valuePath, state: "key-or-end", seen: new Set<string>() }
            : { kind: "array", path: valuePath, state: "value-or-end", index: 0 },
        );
        continue;
      }
      if (character === '"') {
        readString(valuePath);
        continue;
      }
      const start = offset;
      while (offset < source.length) {
        const next = source[offset];
        if (next === "," || next === "]" || next === "}" || (next !== undefined && /\s/.test(next))) break;
        offset += 1;
      }
      const token = source.slice(start, offset);
      const first = token[0];
      if (first === "-" || (first !== undefined && first >= "0" && first <= "9")) {
        validateNumberToken(token, valuePath);
      }
      continue;
    }

    const frame = frames[frames.length - 1];
    if (frame === undefined) continue;
    skipWhitespace();
    if (offset >= source.length) {
      fail("invalid_json", frame.path, "JSON container is unterminated");
    }
    if (frame.kind === "object") {
      if (frame.state === "key-or-end" || frame.state === "key") {
        if (frame.state === "key-or-end" && source[offset] === "}") {
          offset += 1;
          frames.pop();
          continue;
        }
        const property = readString(frame.path);
        const propertyPath = pointer(frame.path, property);
        if (frame.seen.has(property)) {
          fail("invalid_json", propertyPath, "duplicate JSON object property", { actual: property });
        }
        frame.seen.add(property);
        skipWhitespace();
        offset += 1;
        frame.state = "separator";
        nextPath = propertyPath;
        continue;
      }
      if (source[offset] === "}") {
        offset += 1;
        frames.pop();
      } else {
        offset += 1;
        frame.state = "key";
      }
      continue;
    }

    if (frame.state === "value-or-end" || frame.state === "value") {
      if (frame.state === "value-or-end" && source[offset] === "]") {
        offset += 1;
        frames.pop();
        continue;
      }
      nextPath = pointer(frame.path, frame.index);
      frame.index += 1;
      frame.state = "separator";
      continue;
    }
    if (source[offset] === "]") {
      offset += 1;
      frames.pop();
    } else {
      offset += 1;
      frame.state = "value";
    }
  }
}

export function wellFormedUnicode(value: string): boolean {
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) return false;
      index += 1;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      return false;
    }
  }
  return true;
}

function validateJsonTree(root: unknown, rootPath: string): void {
  const pending: Array<{ value: unknown; path: string }> = [{ value: root, path: rootPath }];
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === undefined) continue;
    const { value, path } = current;
    if (typeof value === "string") {
      if (!wellFormedUnicode(value)) fail("invalid_json", path, "JSON string contains an unpaired surrogate");
    } else if (typeof value === "number") {
      if (!Number.isFinite(value)) fail("invalid_json", path, "JSON number is outside the finite JCS range");
    } else if (Array.isArray(value)) {
      for (let index = value.length - 1; index >= 0; index -= 1) {
        pending.push({ value: value[index], path: pointer(path, index) });
      }
    } else if (isRecord(value)) {
      const entries = Object.entries(value);
      for (let index = entries.length - 1; index >= 0; index -= 1) {
        const entry = entries[index];
        if (entry === undefined) continue;
        const [property, item] = entry;
        const childPath = pointer(path, property);
        if (!wellFormedUnicode(property)) fail("invalid_json", childPath, "JSON property contains an unpaired surrogate");
        pending.push({ value: item, path: childPath });
      }
    }
  }
}

function parseExtensions(value: unknown): void {
  if (!isRecord(value)) {
    fail("invalid_document", "/extensions", "extensions must be an object", {
      expected: "object",
      actual: value === null ? "null" : Array.isArray(value) ? "array" : typeof value,
    });
  }
  for (const property of Object.keys(value)) {
    if (!EXTENSION_KEY.test(property)) {
      fail("invalid_document", pointer("/extensions", property), "extension key must be a versioned reverse-DNS namespace", {
        expected: "reverse-DNS namespace/version",
        actual: property,
      });
    }
  }
}

function addDefinitionEdges(document: StructuralIrShape, pending: PendingEdge[]): void {
  for (const [objectIndex, objectType] of document.objectTypes.entries()) {
    const path = pointer("/objectTypes", objectIndex);
    for (const [referenceIndex, target] of objectType.implements.entries()) {
      pending.push({
        sourceOwner: objectType.owner,
        target,
        expectedKind: "Interface",
        path: pointer(pointer(path, "implements"), referenceIndex),
      });
    }
  }
  for (const [compositionIndex, composition] of document.compositions.entries()) {
    const path = pointer("/compositions", compositionIndex);
    pending.push({
      sourceOwner: composition.owner,
      target: composition.contract,
      expectedKind: "Interface",
      path: pointer(path, "contract"),
    });
    for (const [memberIndex, target] of composition.members.entries()) {
      pending.push({
        sourceOwner: composition.owner,
        target,
        expectedKind: "ObjectType",
        path: pointer(pointer(path, "members"), memberIndex),
      });
    }
  }
}

export function parseStructuralShape(input: string): { shape: StructuralIrShape; pending: PendingEdge[] } {
  try {
    scanJsonSource(input);
  } catch (error) {
    if (error instanceof StructuralIrError) throw error;
    const message = error instanceof Error ? error.message : String(error);
    return fail("invalid_json", "", `document is not valid JSON: ${message}`);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(input);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return fail("invalid_json", "", `document is not valid JSON: ${message}`);
  }
  validateJsonTree(parsed, "");
  const root = object(
    parsed,
    "",
    ["irFormat", "modules", "objectTypes", "values", "interfaces", "compositions"],
    ["descriptorFormat", "extensions"],
  );
  const format = text(root.irFormat, "/irFormat", { expected: STRUCTURAL_IR_FORMAT });
  if (format !== STRUCTURAL_IR_FORMAT) {
    return fail("unsupported_ir_format", "/irFormat", "reader accepts only the exact structural IR v2 profile", {
      expected: STRUCTURAL_IR_FORMAT,
      actual: format,
    });
  }
  const descriptorValue = hasOwn(root, "descriptorFormat") ? root.descriptorFormat : DESCRIPTOR_FORMAT_V1;
  if (typeof descriptorValue !== "string") {
    return fail("invalid_descriptor", "/descriptorFormat", "descriptorFormat must be a string", {
      expected: `${DESCRIPTOR_FORMAT_V1} or ${DESCRIPTOR_FORMAT_V2}`,
      actual: descriptorValue === null ? "null" : typeof descriptorValue,
    });
  }
  if (descriptorValue !== DESCRIPTOR_FORMAT_V1 && descriptorValue !== DESCRIPTOR_FORMAT_V2) {
    return fail(
      "unsupported_descriptor_format",
      "/descriptorFormat",
      "reader accepts only the supported descriptor format profiles",
      { expected: `${DESCRIPTOR_FORMAT_V1} or ${DESCRIPTOR_FORMAT_V2}`, actual: descriptorValue },
    );
  }
  const descriptorFormat: DescriptorFormat = descriptorValue;
  if (hasOwn(root, "extensions")) parseExtensions(root.extensions);

  const pending: PendingEdge[] = [];
  const shape: StructuralIrShape = {
    descriptorFormat,
    modules: Object.freeze(array(root.modules, "/modules").map(parseModule)),
    objectTypes: Object.freeze(
      array(root.objectTypes, "/objectTypes").map((item, index) => parseObjectType(item, index, pending, descriptorFormat)),
    ),
    values: Object.freeze(
      array(root.values, "/values").map((item, index) => parseValue(item, index, pending, descriptorFormat)),
    ),
    interfaces: Object.freeze(
      array(root.interfaces, "/interfaces").map((item, index) => parseInterface(item, index, pending, descriptorFormat)),
    ),
    compositions: Object.freeze(array(root.compositions, "/compositions").map(parseComposition)),
  };
  addDefinitionEdges(shape, pending);
  return { shape, pending };
}
