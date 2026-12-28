use super::structural_common::{diagnostic, pointer, Context, StructuralIrError};
use super::structural_parser::{ParsedDefinition, ParsedModule, PendingEdge};
use super::structural_types::{
    StructuralDefinition, StructuralField, StructuralFieldType, StructuralKey, StructuralKind,
    StructuralReference, Visibility,
};
use std::collections::HashMap;
use std::collections::HashSet;

pub(super) fn validate_graph(
    modules: &[ParsedModule],
    definitions: &[ParsedDefinition],
    pending: &[PendingEdge],
) -> Result<(), StructuralIrError> {
    let mut module_keys = HashMap::with_capacity(modules.len());
    let mut module_identities = HashMap::with_capacity(modules.len());
    for (index, parsed) in modules.iter().enumerate() {
        let module = &parsed.module;
        if let Some(prior) = module_identities.get(&module.identity) {
            return Err(diagnostic(
                "duplicate_identity",
                pointer(&parsed.path, "identity"),
                "a structural document may contain only one revision of each module identity.",
                Context::module(&module.identity, &module.version),
                Some(format!("one revision; existing version {prior:?}")),
                Some(module.version.clone()),
            ));
        }
        module_identities.insert(module.identity.clone(), module.version.clone());
        module_keys.insert(module.key(), index);
    }

    let mut definition_keys = HashMap::with_capacity(definitions.len());
    let mut definition_identities = HashMap::with_capacity(definitions.len());
    for (index, parsed) in definitions.iter().enumerate() {
        let definition = &parsed.definition;
        if let Some(prior) = definition_identities.get(definition.identity()) {
            return Err(diagnostic(
                "duplicate_identity",
                pointer(&parsed.path, "identity"),
                "a structural document may contain only one definition revision per identity.",
                Context {
                    identity: Some(definition.identity()),
                    version: Some(definition.version()),
                    kind: Some(definition.kind().as_str()),
                    owner: Some(definition.owner()),
                },
                Some(format!("unique identity (existing version {prior:?})")),
                Some(definition.version().to_owned()),
            ));
        }
        definition_identities.insert(
            definition.identity().to_owned(),
            definition.version().to_owned(),
        );
        definition_keys.insert(definition.key(), index);
    }

    let mut exports = HashMap::with_capacity(modules.len());
    for parsed in modules {
        let module = &parsed.module;
        let mut module_exports = HashSet::with_capacity(module.exports.len());
        for export in &module.exports {
            let path = parsed
                .export_paths
                .get(export)
                .expect("each export retains its input path");
            let Some(target_index) = definition_keys.get(&export.key()) else {
                return Err(diagnostic(
                    "missing_target",
                    path,
                    "module export does not resolve to a definition in the document.",
                    Context {
                        identity: Some(&export.identity),
                        version: Some(&export.version),
                        kind: Some(export.kind.as_str()),
                        owner: Some(&module.key()),
                    },
                    Some(export.kind.as_str().to_owned()),
                    Some("missing definition".to_owned()),
                ));
            };
            let target = &definitions[*target_index].definition;
            if target.kind() != export.kind {
                return Err(diagnostic(
                    "wrong_kind",
                    pointer(path, "kind"),
                    "module export kind does not match its exact target definition.",
                    Context {
                        identity: Some(&export.identity),
                        version: Some(&export.version),
                        kind: Some(target.kind().as_str()),
                        owner: Some(target.owner()),
                    },
                    Some(export.kind.as_str().to_owned()),
                    Some(target.kind().as_str().to_owned()),
                ));
            }
            if target.owner() != &module.key() {
                return Err(diagnostic(
                    "invalid_document",
                    path,
                    "a module can export only definitions it owns.",
                    Context {
                        identity: Some(&export.identity),
                        version: Some(&export.version),
                        kind: Some(target.kind().as_str()),
                        owner: Some(target.owner()),
                    },
                    Some(format!("{}@{}", module.identity, module.version)),
                    Some(format!(
                        "{}@{}",
                        target.owner().identity,
                        target.owner().version
                    )),
                ));
            }
            module_exports.insert(export.clone());
        }
        exports.insert(module.key(), module_exports);
    }

    for parsed in definitions {
        let definition = &parsed.definition;
        if !module_keys.contains_key(definition.owner()) {
            return Err(diagnostic(
                "missing_target",
                pointer(&pointer(&parsed.path, "owner"), "version"),
                "definition owner does not resolve to an exact module revision in the document.",
                Context {
                    identity: Some(&definition.owner().identity),
                    version: Some(&definition.owner().version),
                    kind: Some(definition.kind().as_str()),
                    owner: Some(definition.owner()),
                },
                Some("module revision in document".to_owned()),
                Some("missing module".to_owned()),
            ));
        }
    }

    for edge in pending {
        let Some(target_index) = definition_keys.get(&edge.target) else {
            return Err(diagnostic(
                "missing_target",
                &edge.path,
                "structural dependency does not resolve to an exact definition revision.",
                Context {
                    identity: Some(&edge.target.identity),
                    version: Some(&edge.target.version),
                    kind: Some(edge.expected_kind.as_str()),
                    owner: Some(&edge.source_owner),
                },
                Some(edge.expected_kind.as_str().to_owned()),
                Some("missing definition".to_owned()),
            ));
        };
        let target = &definitions[*target_index].definition;
        if target.kind() != edge.expected_kind {
            return Err(diagnostic(
                "wrong_kind",
                &edge.path,
                "structural dependency resolves to a different definition kind.",
                Context {
                    identity: Some(&edge.target.identity),
                    version: Some(&edge.target.version),
                    kind: Some(target.kind().as_str()),
                    owner: Some(target.owner()),
                },
                Some(edge.expected_kind.as_str().to_owned()),
                Some(target.kind().as_str().to_owned()),
            ));
        }
        let target_reference = StructuralReference {
            kind: target.kind(),
            identity: target.identity().to_owned(),
            version: target.version().to_owned(),
        };
        let is_exported = exports
            .get(target.owner())
            .is_some_and(|module_exports| module_exports.contains(&target_reference));
        if &edge.source_owner != target.owner() && !is_exported {
            return Err(diagnostic(
                "not_exported",
                &edge.path,
                "cross-module structural dependencies must target an exact owner export.",
                Context {
                    identity: Some(&edge.target.identity),
                    version: Some(&edge.target.version),
                    kind: Some(target.kind().as_str()),
                    owner: Some(target.owner()),
                },
                Some("target in owner exports".to_owned()),
                Some("not exported".to_owned()),
            ));
        }
        if let Some(visibility) = edge.visibility {
            let expected = if is_exported {
                Visibility::Exported
            } else {
                Visibility::Internal
            };
            if visibility != expected {
                return Err(diagnostic(
                    "invalid_document",
                    edge.visibility_path.as_deref().unwrap_or(&edge.path),
                    "Link visibility must agree with the target owner's export set.",
                    Context {
                        identity: Some(&edge.target.identity),
                        version: Some(&edge.target.version),
                        kind: Some(target.kind().as_str()),
                        owner: Some(target.owner()),
                    },
                    Some(expected.as_str().to_owned()),
                    Some(visibility.as_str().to_owned()),
                ));
            }
        }
    }

    validate_interface_conformance(definitions, &definition_keys)?;
    validate_compositions(definitions, &definition_keys, pending)
}

fn same_field_type(left: &StructuralFieldType, right: &StructuralFieldType) -> bool {
    match (left, right) {
        (
            StructuralFieldType::Enum {
                open: left_open,
                members: left_members,
            },
            StructuralFieldType::Enum {
                open: right_open,
                members: right_members,
            },
        ) => {
            left_open == right_open
                && left_members.len() == right_members.len()
                && left_members
                    .iter()
                    .all(|member| right_members.contains(member))
        }
        (
            StructuralFieldType::InlineValue(left_fields),
            StructuralFieldType::InlineValue(right_fields),
        ) => {
            left_fields.len() == right_fields.len()
                && left_fields.iter().all(|left_field| {
                    right_fields
                        .iter()
                        .find(|right_field| right_field.name == left_field.name)
                        .is_some_and(|right_field| same_field_facts(left_field, right_field))
                })
        }
        _ => left == right,
    }
}

fn same_field_facts(left: &StructuralField, right: &StructuralField) -> bool {
    left.name == right.name
        && left.required == right.required
        && left.nullable == right.nullable
        && left.unit == right.unit
        && same_field_type(&left.field_type, &right.field_type)
}

fn validate_interface_conformance(
    definitions: &[ParsedDefinition],
    definition_keys: &HashMap<StructuralKey, usize>,
) -> Result<(), StructuralIrError> {
    for parsed in definitions {
        let StructuralDefinition::ObjectType(object_type) = &parsed.definition else {
            continue;
        };
        for interface_key in &object_type.implements {
            let interface_index = *definition_keys
                .get(interface_key)
                .expect("implements edges are resolved");
            let StructuralDefinition::Interface(interface) =
                &definitions[interface_index].definition
            else {
                unreachable!("implements edges have exact Interface kind")
            };
            for expected in &interface.fields {
                if let Some(link) = object_type
                    .links
                    .iter()
                    .find(|link| link.name == expected.name)
                {
                    return Err(diagnostic(
                        "invalid_document",
                        parsed.link_paths.get(&link.name).expect("parsed Link path"),
                        "an implemented Interface field conflicts with an ObjectType Link.",
                        Context::definition(
                            &object_type.identity,
                            &object_type.version,
                            "ObjectType",
                            &object_type.owner,
                        ),
                        Some("field declaration".to_owned()),
                        Some("Link".to_owned()),
                    ));
                }
                let Some(actual) = object_type
                    .fields
                    .iter()
                    .find(|field| field.name == expected.name)
                else {
                    return Err(diagnostic(
                        "invalid_document",
                        pointer(&parsed.path, "fields"),
                        "an ObjectType implementing an Interface must declare each contract field.",
                        Context::definition(
                            &object_type.identity,
                            &object_type.version,
                            "ObjectType",
                            &object_type.owner,
                        ),
                        Some(expected.name.clone()),
                        Some("missing field".to_owned()),
                    ));
                };
                if !same_field_facts(actual, expected) {
                    return Err(diagnostic(
                        "invalid_document",
                        parsed
                            .field_paths
                            .get(&actual.name)
                            .expect("parsed field path"),
                        "implemented Interface field type, requiredness, nullability, and unit must match exactly.",
                        Context::definition(
                            &object_type.identity,
                            &object_type.version,
                            "ObjectType",
                            &object_type.owner,
                        ),
                        Some(format!("{expected:?}")),
                        Some(format!("{actual:?}")),
                    ));
                }
            }
        }
    }
    Ok(())
}

fn validate_compositions(
    definitions: &[ParsedDefinition],
    definition_keys: &HashMap<StructuralKey, usize>,
    pending: &[PendingEdge],
) -> Result<(), StructuralIrError> {
    for parsed in definitions {
        let StructuralDefinition::Composition(composition) = &parsed.definition else {
            continue;
        };
        if composition.members.is_empty() {
            return Err(diagnostic(
                "invalid_document",
                pointer(&parsed.path, "members"),
                "a composition must declare a non-empty explicit member set.",
                Context::definition(
                    &composition.identity,
                    &composition.version,
                    "Composition",
                    &composition.owner,
                ),
                Some("one or more ObjectType members".to_owned()),
                Some("empty set".to_owned()),
            ));
        }
        for member_key in &composition.members {
            let member_index = *definition_keys
                .get(member_key)
                .expect("composition member edges are resolved");
            let StructuralDefinition::ObjectType(member) = &definitions[member_index].definition
            else {
                unreachable!("composition member edges have exact ObjectType kind")
            };
            if member.implements.contains(&composition.contract) {
                continue;
            }
            let edge_path = pending
                .iter()
                .find(|edge| {
                    edge.source_identity == composition.identity
                        && edge.source_version == composition.version
                        && edge.target == *member_key
                        && edge.expected_kind == StructuralKind::ObjectType
                })
                .map_or_else(
                    || pointer(&pointer(&parsed.path, "members"), 0),
                    |edge| edge.path.clone(),
                );
            return Err(diagnostic(
                "invalid_document",
                edge_path,
                "a composition member must explicitly implement its exact pinned Interface contract.",
                Context::definition(&member.identity, &member.version, "ObjectType", &member.owner),
                Some(format!(
                    "implements {}@{}",
                    composition.contract.identity, composition.contract.version
                )),
                Some(format!("implements {:?}", member.implements)),
            ));
        }
    }
    Ok(())
}
