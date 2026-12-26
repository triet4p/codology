import { randomUUID } from "node:crypto";
import { open, readFile, rename, rm } from "node:fs/promises";
import type { FileHandle } from "node:fs/promises";
import { basename, dirname, join } from "node:path";
import {
  IrDocument,
  type ObjectType,
} from "@codology/minimal-ir";
import {
  decodeProduct,
  encodeProduct,
  PRODUCT_IDENTITY,
  PRODUCT_VERSION,
  SUPPLIER_IDENTITY,
  SUPPLIER_VERSION,
  WAREHOUSE_IDENTITY,
  WAREHOUSE_VERSION,
  type Product,
} from "@codology/replenishment-domain";

type ErrorCode = "USAGE" | "IO_ERROR" | "INVALID_IR" | "INVALID_PAYLOAD" | "OUTPUT_ERROR";

class ConsumerError extends Error {
  constructor(
    readonly code: ErrorCode,
    message: string,
    readonly exitCode = 1,
  ) {
    super(message);
    this.name = "ConsumerError";
  }
}

interface Arguments {
  ir: string;
  payload: string;
  out?: string;
}

function usage(message: string): ConsumerError {
  return new ConsumerError(
    "USAGE",
    `${message}\nusage: replenishment-consumer --ir PATH --payload PATH [--out PATH]`,
    2,
  );
}

function parseArguments(argv: string[]): Arguments {
  const parsed: { ir?: string; payload?: string; out?: string } = {};
  for (let index = 0; index < argv.length; index += 1) {
    const option = argv[index];
    if (option !== "--ir" && option !== "--payload" && option !== "--out") {
      throw usage(`unexpected argument ${JSON.stringify(option)}`);
    }
    const property = option.slice(2) as "ir" | "payload" | "out";
    if (parsed[property] !== undefined) {
      throw usage(`${option} may be provided only once`);
    }
    const value = argv[index + 1];
    if (value === undefined) {
      throw usage(`${option} requires a path`);
    }
    parsed[property] = value;
    index += 1;
  }
  if (parsed.ir === undefined) throw usage("missing required --ir path");
  if (parsed.payload === undefined) throw usage("missing required --payload path");
  return { ir: parsed.ir, payload: parsed.payload, ...(parsed.out === undefined ? {} : { out: parsed.out }) };
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}


function metadataLines(definition: ObjectType): string[] {
  return [
    `metadata: ${definition.identity}@${definition.version}`,
    `owner: ${definition.owner.identity}@${definition.owner.version}`,
    ...definition.fields.map((field) => `field ${field.name}: ${field.logicalType}`),
    ...definition.links.map(
      (link) =>
        `link ${link.name} -> ${link.target.identity}@${link.target.version} required=${link.required}`,
    ),
  ];
}

async function atomicWrite(target: string, content: string): Promise<void> {
  const fileName = basename(target);
  if (fileName === "" || fileName === "." || fileName === "..") {
    throw new Error(`output path ${JSON.stringify(target)} has no file name`);
  }
  const parent = dirname(target) || ".";
  let temporaryPath: string | undefined;
  let handle: FileHandle | undefined;
  for (let attempt = 0; attempt < 16; attempt += 1) {
    const candidate = join(parent, `.${fileName}.tmp.${process.pid}.${randomUUID()}.${attempt}`);
    try {
      handle = await open(candidate, "wx");
      temporaryPath = candidate;
      break;
    } catch (error) {
      if (
        typeof error === "object" &&
        error !== null &&
        "code" in error &&
        error.code === "EEXIST"
      ) {
        continue;
      }
      throw error;
    }
  }
  if (handle === undefined || temporaryPath === undefined) {
    throw new Error(`could not reserve a unique temporary payload path for ${target}`);
  }

  try {
    await handle.writeFile(content, { encoding: "utf8" });
    await handle.close();
    handle = undefined;
    await rename(temporaryPath, target);
    temporaryPath = undefined;
  } finally {
    if (handle !== undefined) await handle.close().catch(() => undefined);
    if (temporaryPath !== undefined) await rm(temporaryPath, { force: true }).catch(() => undefined);
  }
}

async function run(argv: string[]): Promise<string> {
  const args = parseArguments(argv);
  let irText: string;
  try {
    irText = await readFile(args.ir, "utf8");
  } catch (error) {
    throw new ConsumerError("IO_ERROR", `could not read IR ${args.ir}: ${errorMessage(error)}`);
  }

  let document: IrDocument;
  try {
    document = IrDocument.parse(irText);
  } catch (error) {
    throw new ConsumerError("INVALID_IR", `invalid IR: ${errorMessage(error)}`);
  }
  const definition = document.findObjectType(PRODUCT_IDENTITY, PRODUCT_VERSION);
  if (definition === undefined) {
    throw new ConsumerError(
      "INVALID_IR",
      `IR does not define ${PRODUCT_IDENTITY}@${PRODUCT_VERSION} for metadata`,
    );
  }

  let payloadText: string;
  try {
    payloadText = await readFile(args.payload, "utf8");
  } catch (error) {
    throw new ConsumerError(
      "IO_ERROR",
      `could not read payload ${args.payload}: ${errorMessage(error)}`,
    );
  }

  let product: Product;
  try {
    product = decodeProduct(document, payloadText);
  } catch (error) {
    throw new ConsumerError("INVALID_PAYLOAD", `invalid payload: ${errorMessage(error)}`);
  }

  const available = product.on_hand - product.reserved_stock;
  const shortage = product.target_stock - available;
  const lines = [
    ...metadataLines(definition),
    `product: ${product.name}`,
    `warehouse: ${WAREHOUSE_IDENTITY}@${WAREHOUSE_VERSION} key.name=${product.warehouse.name}`,
    `supplier: ${SUPPLIER_IDENTITY}@${SUPPLIER_VERSION} key.name=${product.supplier.name}`,
    `on_hand: ${product.on_hand.toString()}`,
    `reserved_stock: ${product.reserved_stock.toString()}`,
    `target_stock: ${product.target_stock.toString()}`,
    `available: ${available.toString()}`,
    `shortage: ${shortage > 0n ? shortage : 0n}`,
  ];

  if (args.out !== undefined) {
    let encoded: string;
    try {
      encoded = encodeProduct(document, product);
    } catch (error) {
      throw new ConsumerError("INVALID_PAYLOAD", `could not encode payload: ${errorMessage(error)}`);
    }
    try {
      await atomicWrite(args.out, encoded);
    } catch (error) {
      throw new ConsumerError(
        "OUTPUT_ERROR",
        `could not write payload ${args.out}: ${errorMessage(error)}`,
      );
    }
  }

  return lines.join("\n");
}

async function main(): Promise<void> {
  try {
    const output = await run(process.argv.slice(2));
    process.stdout.write(`${output}\n`);
  } catch (error) {
    const failure =
      error instanceof ConsumerError
        ? error
        : new ConsumerError("OUTPUT_ERROR", errorMessage(error));
    process.stderr.write(`error[${failure.code}]: ${failure.message}\n`);
    process.exitCode = failure.exitCode;
  }
}

void main();
