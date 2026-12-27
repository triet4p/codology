import {
  StructuralIrDocument,
  type StructuralDefinition,
  type StructuralField,
  type StructuralFieldType,
} from "@codology/minimal-ir";

export function formatStructuralMetadata(input: string, identity: string, version: string): string {
  const document = StructuralIrDocument.parse(input);
  const definition = document.lookup(identity, version);
  if (definition === undefined) {
    throw new Error(`exact definition ${identity}@${version} is not present`);
  }
  return renderDefinition(definition);
}

function renderDefinition(definition: StructuralDefinition): string {
  const lines = [
    `definition ${definition.kind} ${definition.identity}@${definition.version}`,
    `owner ${definition.owner.identity}@${definition.owner.version}`,
  ];
  switch (definition.kind) {
    case "ObjectType":
      lines.push(`key-type ${definition.keyType ?? "absent"}`);
      lines.push(...renderFields(definition.fields));
      for (const link of definition.links) {
        lines.push(
          `link ${link.name} target=${link.target.kind}:${link.target.identity}@${link.target.version} cardinality=${link.cardinality} required=${link.required} navigable=${link.navigable} visibility=${link.visibility}`,
        );
      }
      for (const implementation of definition.implements) {
        lines.push(`implements ${implementation.identity}@${implementation.version}`);
      }
      break;
    case "Value":
    case "Interface":
      lines.push(...renderFields(definition.fields));
      break;
    case "Composition":
      lines.push(`contract ${definition.contract.identity}@${definition.contract.version}`);
      for (const member of definition.members) {
        lines.push(`member ${member.identity}@${member.version}`);
      }
      break;
  }
  return lines.join("\n");
}

function renderFields(fields: readonly StructuralField[]): string[] {
  return fields.map(
    (field) =>
      `field ${field.name} type=${fieldTypeSummary(field.type)} required=${optionalBoolean(field.required)} nullable=${optionalBoolean(field.nullable)} unit=${field.unit ?? "absent"}`,
  );
}

function fieldTypeSummary(fieldType: StructuralFieldType): string {
  switch (fieldType.kind) {
    case "scalar":
      return `scalar(${fieldType.name})`;
    case "valueRef":
      return `valueRef:${fieldType.target.identity}@${fieldType.target.version}`;
    case "inlineValue":
      return `inlineValue{${fieldType.fields
        .map(
          (field) =>
            `${field.name}:${fieldTypeSummary(field.type)}[required=${optionalBoolean(field.required)},nullable=${optionalBoolean(field.nullable)}]`,
        )
        .join(",")}}`;
  }
}

function optionalBoolean(value: boolean | undefined): string {
  if (value === undefined) return "absent";
  return value ? "true" : "false";
}
