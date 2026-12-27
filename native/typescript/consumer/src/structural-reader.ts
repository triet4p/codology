import { readFile } from "node:fs/promises";
import { formatStructuralMetadata } from "./structural-consumer.js";

interface Arguments {
  readonly ir: string;
  readonly identity: string;
  readonly version: string;
}

function parseArguments(argv: readonly string[]): Arguments {
  const values = new Map<string, string>();
  for (let index = 0; index < argv.length; index += 1) {
    const option = argv[index];
    if (option !== "--ir" && option !== "--identity" && option !== "--version") {
      throw new Error(`unexpected argument ${option ?? "<missing>"}`);
    }
    const value = argv[index + 1];
    if (value === undefined || value.length === 0 || value.startsWith("--")) {
      throw new Error(`${option} requires a value`);
    }
    if (values.has(option)) throw new Error(`${option} may be provided only once`);
    values.set(option, value);
    index += 1;
  }
  const ir = values.get("--ir");
  const identity = values.get("--identity");
  const version = values.get("--version");
  if (ir === undefined) throw new Error("missing required --ir path");
  if (identity === undefined) throw new Error("missing required --identity");
  if (version === undefined) throw new Error("missing required --version");
  return { ir, identity, version };
}

async function run(argv: readonly string[]): Promise<string> {
  const args = parseArguments(argv);
  const source = await readFile(args.ir, "utf8");
  return formatStructuralMetadata(source, args.identity, args.version);
}

async function main(): Promise<void> {
  try {
    process.stdout.write(`${await run(process.argv.slice(2))}\n`);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    process.stderr.write(`error: ${message}\n`);
    process.exitCode = 1;
  }
}

void main();
