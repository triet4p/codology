// Independent TypeScript SDK codec probe over one IR /2 definition and one
// raw wire payload. Emits one JSON verdict on stdout; never prints payload
// values or raw diagnostic messages.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

function parseArgs(argv) {
  const args = {};
  for (let index = 0; index < argv.length; index += 1) {
    const key = argv[index].replace(/^--/, "");
    const next = argv[index + 1];
    if (!next || next.startsWith("--")) throw new Error(`missing value for --${key}`);
    args[key] = next;
    index += 1;
  }
  for (const key of ["ir", "definition", "payload", "module"]) {
    if (!args[key]) throw new Error(`missing required --${key}`);
  }
  return args;
}

function emit(result) {
  process.stdout.write(`${JSON.stringify(result)}\n`);
}

try {
  const args = parseArgs(process.argv.slice(2));
  const api = await import(pathToFileURL(args.module).href);
  const ir = api.parseStructuralIrDocument(readFileSync(args.ir, "utf8"));
  const at = args.definition.lastIndexOf("@");
  const identity = args.definition.slice(0, at);
  const version = args.definition.slice(at + 1);
  const definition = ir.objectType(identity, version);
  if (!definition) {
    emit({ status: "not_evaluated", reason: "missing_definition" });
    process.exit(0);
  }
  // Structural keyType facts are supplied to the codec via the object-identity
  // keyShapes map expected by codecDefinitionFromStructural.
  const shapes = new Map();
  for (const link of definition.links) {
    const target = ir.objectType(link.target.identity, link.target.version);
    if (target?.keyType) shapes.set(link.target, { kind: "scalar", name: "str" });
  }
  const codecDefinition = api.codecDefinitionFromStructural(definition, ir, shapes);
  try {
    api.decodePayloadText(readFileSync(args.payload, "utf8"), codecDefinition);
    emit({ status: "accept" });
  } catch (error) {
    if (error instanceof api.StructuralIrError) {
      emit({ status: "reject", code: error.code, path: error.path });
    } else {
      emit({ status: "not_evaluated", reason: "sdk_error" });
    }
  }
} catch (error) {
  emit({
    status: "not_evaluated",
    reason: error instanceof Error && error.name === "StructuralIrError" ? "invalid_ir" : "usage_error",
  });
}
