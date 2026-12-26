import { readFileSync } from "node:fs";
import { deepEqual, equal, notDeepEqual, ok, throws } from "node:assert/strict";
import { test } from "node:test";
import { IrError, parseIrDocument, type IrErrorCode, type Link, type ObjectType } from "./index.js";

interface OracleLink {
  name: string;
  target: { kind: string; identity: string; version: string };
  cardinality: string;
  required: boolean;
  navigable: boolean;
  visibility: string;
}

interface OracleObservations {
  root: { identity: string; version: string; kind: string };
  owner: { identity: string; version: string };
  exported: boolean;
  fields: Array<{ name: string; logicalType: string }>;
  links: OracleLink[];
}

interface OracleSample {
  path: string;
  category: string;
  observations?: OracleObservations;
  error?: {
    group: string;
    location: string;
    missingFact?: string;
  };
}

interface OracleManifest {
  samples: OracleSample[];
}

function fixture(path: string): string {
  return readFileSync(new URL(`../../../../${path}`, import.meta.url), "utf8");
}

function handoverFixture(path: string): string {
  return fixture(`conformance/ir-minimal/${path}`);
}

const manifest = JSON.parse(fixture("conformance/ir-minimal/expected.json")) as OracleManifest;

function sample(category: string): OracleSample {
  const found = manifest.samples.find((item) => item.category === category);
  if (found === undefined) throw new Error(`oracle sample ${category} is missing`);
  return found;
}

function observationsOf(item: OracleSample): OracleObservations {
  if (item.observations === undefined) throw new Error(`${item.category} has no valid observations`);
  return item.observations;
}

function linkObservation(link: Link): OracleLink {
  return {
    name: link.name,
    target: {
      kind: link.target.kind,
      identity: link.target.identity,
      version: link.target.version,
    },
    cardinality: link.cardinality,
    required: link.required,
    navigable: link.navigable,
    visibility: link.visibility,
  };
}

function assertProductMatches(product: ObjectType, expected: OracleObservations): void {
  deepEqual(
    { identity: product.identity, version: product.version, kind: product.kind },
    expected.root,
  );
  deepEqual(product.owner, expected.owner);
  equal(product.exported, expected.exported);
  deepEqual(
    product.fields.map(({ name, logicalType }) => ({ name, logicalType })),
    expected.fields,
  );
  deepEqual(product.links.map(linkObservation), expected.links);
}

test("canonical Product reader facts match the independent oracle", () => {
  const valid = sample("valid");
  const expected = observationsOf(valid);
  const document = parseIrDocument(handoverFixture(valid.path));
  assertProductMatches(document.objectType(expected.root.identity, expected.root.version), expected);
});

test("a valid Warehouse revision variant changes the exact reader lookup", () => {
  const variant = sample("valid-variant");
  const expected = observationsOf(variant);
  const document = parseIrDocument(handoverFixture(variant.path));
  assertProductMatches(document.objectType(expected.root.identity, expected.root.version), expected);
  equal(document.findObjectType("replenishment.warehouse", "1.0.0"), undefined);
  ok(document.findObjectType("replenishment.warehouse", "1.1.0"));
});

test("hand-written invalid IR samples fail at their oracle locations", () => {
  const expectedCodes: Record<string, IrErrorCode> = {
    "unsupported-format": "WRONG_FORMAT",
    "missing-target": "UNKNOWN_DEFINITION",
    "wrong-kind": "WRONG_KIND",
  };
  for (const group of Object.keys(expectedCodes)) {
    const invalid = manifest.samples.find((item) => item.error?.group === group);
    if (invalid === undefined || invalid.error === undefined) {
      throw new Error(`oracle error sample ${group} is missing`);
    }
    throws(
      () => parseIrDocument(handoverFixture(invalid.path)),
      (error: unknown) => {
        ok(error instanceof IrError);
        equal(error.code, expectedCodes[group]);
        const location = invalid.error?.location;
        equal(error.path, group === "wrong-kind" ? location?.slice(0, -".kind".length) : location);
        return true;
      },
    );
  }
});

test("missing required Product fact is detected against the independent oracle", () => {
  const invalid = manifest.samples.find(
    (item) => item.error?.group === "missing-required-fact",
  );
  if (invalid === undefined || invalid.error === undefined || invalid.error.missingFact === undefined) {
    throw new Error("oracle missing-required-fact sample is incomplete");
  }
  const document = parseIrDocument(handoverFixture(invalid.path));
  const valid = observationsOf(sample("valid"));
  const product = document.objectType(valid.root.identity, valid.root.version);
  const actualFields = product.fields.map(({ name, logicalType }) => ({ name, logicalType }));
  equal(actualFields.some(({ name }) => name === invalid.error?.missingFact), false);
  notDeepEqual(actualFields, valid.fields);
});
