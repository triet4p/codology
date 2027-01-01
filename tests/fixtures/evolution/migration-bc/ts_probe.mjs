import { readFileSync } from "node:fs";
import { parseIrDocument } from "@codology/minimal-ir";
import { decodeProduct as decodeSource } from "@codology/replenishment-domain-b";
import { encodeProduct as encodeDestination } from "@codology/replenishment-domain-c";
import { WireSeedError } from "@codology/wire-seed";
import { safetyStockLoss } from "./packages/replenishment-product-migration/dist/application.js";
import {
  migrate,
  migrateWith,
  safetyStockPresence,
} from "./packages/replenishment-product-migration/dist/index.js";

const [sourceIrPath, destinationIrPath, ...caseArgs] = process.argv.slice(2);
if (sourceIrPath === undefined || destinationIrPath === undefined) {
  console.error("usage: probe.mjs <source-ir> <destination-ir> <label=payload>...");
  process.exit(2);
}
const sourceIr = parseIrDocument(readFileSync(sourceIrPath, "utf8"));
const destinationIr = parseIrDocument(readFileSync(destinationIrPath, "utf8"));

function canonicalKind(code) {
  switch (code) {
    case "MissingRequired":
      return "missing_required";
    case "WrongValueType":
      return "wrong_type";
    case "BadInt64Value":
      return "integer_out_of_range";
    case "RefMismatch":
      return "reference_mismatch";
    case "UnknownField":
      return "unknown_field";
    case "NullNotAllowed":
      return "null_not_allowed";
    case "UnsupportedWireFormat":
      return "unsupported_wire_format";
    case "UnknownDefinition":
      return "unknown_definition";
    case "BadRefKey":
      return "bad_reference_key";
    case "UnsupportedLogicalType":
      return "unsupported_logical_type";
    default:
      return "other_wire_error";
  }
}

function emit(prefix, fields) {
  const parts = [prefix];
  for (const [key, value] of Object.entries(fields)) {
    parts.push(`${key}=${value}`);
  }
  console.log(parts.join("\t"));
}

function refSummary(value) {
  if (typeof value !== "object" || value === null) {
    throw new Error("encoded reference is missing");
  }
  const key = value.key;
  const name =
    typeof key === "object" && key !== null && typeof key.name === "string"
      ? key.name
      : "?";
  return `${String(value.kind)}:${String(value.identity)}@${String(value.version)}#${name}`;
}

let boundarySource;

for (const caseArg of caseArgs) {
  const separator = caseArg.indexOf("=");
  if (separator < 0) {
    console.error(`case argument must be label=path: ${caseArg}`);
    process.exit(2);
  }
  const label = caseArg.slice(0, separator);
  const payloadPath = caseArg.slice(separator + 1);
  const payload = readFileSync(payloadPath, "utf8");
  let source;
  try {
    source = decodeSource(sourceIr, payload);
  } catch (error) {
    if (error instanceof WireSeedError) {
      emit("CASE", {
        case: label,
        status: "rejected",
        stage: "source",
        raw_kind: error.code,
        kind: canonicalKind(error.code),
        missing_mapping: "false",
        has_destination: "false",
      });
      continue;
    }
    throw error;
  }
  const result = migrate(source);
  if (!result.ok) {
    emit("CASE", {
      case: label,
      status: "rejected",
      stage: "migration",
      raw_kind: result.error.kind,
      kind: result.error.kind,
      missing_mapping: String(result.error.kind === "missing_mapping"),
      has_destination: String("destination" in result),
    });
    continue;
  }
  if (boundarySource === undefined) {
    boundarySource = source;
  }
  const destination = result.destination;
  const available = destination.on_hand - destination.reserved_stock;
  const shortage =
    destination.reorder_target > available
      ? destination.reorder_target - available
      : 0n;
  const loss = safetyStockLoss(safetyStockPresence(source));
  const encoded = encodeDestination(destinationIr, destination);
  const fields = JSON.parse(encoded).fields;
  emit("CASE", {
    case: label,
    status: "ok",
    name: destination.name,
    on_hand: destination.on_hand.toString(),
    reserved_stock: destination.reserved_stock.toString(),
    reorder_target: destination.reorder_target.toString(),
    warehouse: destination.warehouse.name,
    supplier: destination.supplier.name,
    available: available.toString(),
    shortage: shortage.toString(),
    has_target_stock: String("target_stock" in destination),
    has_safety_stock: String("safety_stock" in destination),
    encoded_reorder: String(fields.reorder_target),
    encoded_has_target_stock: String("target_stock" in fields),
    encoded_has_safety_stock: String("safety_stock" in fields),
    encoded_supplier: refSummary(fields.supplier),
    encoded_warehouse: refSummary(fields.warehouse),
    safety_loss_kind: loss.kind,
    safety_loss_value:
      loss.kind === "discarded_value" ? loss.value.toString() : "none",
  });
}

if (boundarySource === undefined) {
  console.error("no valid source case available for boundary checks");
  process.exit(2);
}

const missingRequired = { ...boundarySource };
delete missingRequired.target_stock;
const boundaryCases = [
  ["boundary-safety-null", { ...boundarySource, safety_stock: null }],
  ["boundary-unknown-field", { ...boundarySource, unexpected_extra: "x" }],
  ["boundary-wrong-type-float", { ...boundarySource, on_hand: 9007199254740993 }],
  ["boundary-missing-required", missingRequired],
];
for (const [label, candidate] of boundaryCases) {
  const result = migrate(candidate);
  if (result.ok) {
    emit("BOUNDARY", {
      case: label,
      status: "unexpected_ok",
      stage: "none",
      raw_kind: "ok",
      kind: "ok",
      missing_mapping: "false",
      has_destination: "true",
    });
    process.exitCode = 1;
    continue;
  }
  emit("BOUNDARY", {
    case: label,
    status: "rejected",
    stage: "source-validation",
    raw_kind: result.error.kind,
    kind:
      result.error.kind === "invalid_source"
        ? "source_validation"
        : result.error.kind,
    missing_mapping: String(result.error.kind === "missing_mapping"),
    has_destination: String("destination" in result),
  });
}

class InvalidDestinationMapping {
  mapReorderTarget() {
    return { ok: true, value: 42 };
  }
  disposeSafetyStock() {
    return { ok: true, value: "discarded" };
  }
}
const destinationInvalid = migrateWith(
  boundarySource,
  new InvalidDestinationMapping(),
);
if (destinationInvalid.ok) {
  emit("BOUNDARY", {
    case: "boundary-destination-invalid",
    status: "unexpected_ok",
    stage: "none",
    raw_kind: "ok",
    kind: "ok",
    missing_mapping: "false",
    has_destination: "true",
  });
  process.exitCode = 1;
} else {
  emit("BOUNDARY", {
    case: "boundary-destination-invalid",
    status: "rejected",
    stage: "destination-validation",
    raw_kind: destinationInvalid.error.kind,
    kind:
      destinationInvalid.error.kind === "invalid_destination"
        ? "destination_validation"
        : destinationInvalid.error.kind,
    missing_mapping: String(destinationInvalid.error.kind === "missing_mapping"),
    has_destination: String("destination" in destinationInvalid),
  });
}
