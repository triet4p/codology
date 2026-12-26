import { readFileSync } from "node:fs";
import { decode, encode, WireSeedError } from "../../native/typescript/wire/dist/src/index.js";

function readJson(path) {
  return JSON.parse(readFileSync(path, "utf8"));
}

function nativeInstance(record, ir) {
  const definition = ir.objectTypes.find(
    (item) => item.identity === record.identity && item.version === record.version,
  );
  if (definition === undefined) throw new Error("record definition is absent from IR");
  const fields = new Map((definition.fields ?? []).map((field) => [field.name, field]));
  const values = {};
  for (const [name, value] of Object.entries(record.values)) {
    const field = fields.get(name);
    values[name] = field?.logicalType === "int" && typeof value === "string"
      ? BigInt(value)
      : value;
  }
  return { identity: record.identity, version: record.version, values };
}

function logicalValue(value) {
  if (typeof value === "bigint") return value.toString(10);
  if (Array.isArray(value)) return value.map(logicalValue);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, logicalValue(item)]),
    );
  }
  return value;
}

function main() {
  const [mode, irPath, dataPath, ...extra] = process.argv.slice(2);
  if (mode === undefined || irPath === undefined || dataPath === undefined || extra.length > 0) {
    throw new Error("usage: exchange.mjs encode|decode IR_PATH DATA_PATH");
  }
  const ir = readJson(irPath);
  const data = readFileSync(dataPath, "utf8");
  if (mode === "encode") {
    const record = JSON.parse(data);
    process.stdout.write(`${encode(nativeInstance(record, ir), ir)}\n`);
    return;
  }
  if (mode === "decode") {
    const instance = decode(data, ir);
    process.stdout.write(`${JSON.stringify(logicalValue(instance))}\n`);
    return;
  }
  throw new Error("mode must be encode or decode");
}

try {
  main();
} catch (error) {
  if (error instanceof WireSeedError) {
    process.stderr.write(`ERR|${error.code}|${error.path}\n`);
  } else {
    process.stderr.write(`ERR|Unexpected|${String(error)}\n`);
  }
  process.exitCode = 1;
}
