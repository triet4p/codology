use super::behavior_parser::ParsedBehavior;
use super::behavior_types::{
    ActionDefinition, BehaviorDefinitionRef, BehaviorReference, BehaviorTypeDescriptor,
    EffectDefinition, FunctionDefinition,
};
use super::structural_common::{diagnostic, pointer, Context, StructuralIrError};
use super::structural_ir::StructuralIrDocument;
use super::structural_types::{StructuralDefinitionRef, StructuralKind, StructuralReference};
use std::collections::HashSet;

pub(super) fn validate_catalog(
    structural: &StructuralIrDocument,
    catalog: &ParsedBehavior,
) -> Result<(), StructuralIrError> {
    let exports: HashSet<_> = catalog.behavior_exports.iter().cloned().collect();
    for record in catalog
        .functions
        .iter()
        .map(BehaviorDefinitionRef::Function)
        .chain(catalog.actions.iter().map(BehaviorDefinitionRef::Action))
        .chain(catalog.effects.iter().map(BehaviorDefinitionRef::Effect))
    {
        let key = record.key();
        let (path, owner) = record_path_owner(record);
        let context = context_for(record);
        if !exports.contains(&key) {
            return Err(diagnostic(
                "behavior_export_mismatch",
                path,
                "every behavior definition must appear in behaviorExports.",
                context,
                Some("exact behaviorExports member".to_owned()),
                Some("missing".to_owned()),
            ));
        }
        if structural.module(&owner.identity, &owner.version).is_none() {
            return Err(diagnostic(
                "missing_behavior_owner",
                pointer(path, "owner"),
                "behavior owner must be an exact module revision in the structural document.",
                context,
                Some("existing module revision".to_owned()),
                Some(format!("{}@{}", owner.identity, owner.version)),
            ));
        }
    }
    for reference in &catalog.behavior_exports {
        if find_behavior(catalog, reference).is_none() {
            return Err(diagnostic(
                "missing_behavior_definition",
                "/extensions/org.codology.behavior/1/behaviorExports",
                "every behaviorExports member must have exactly one behavior record.",
                Context {
                    identity: Some(&reference.identity),
                    version: Some(&reference.version),
                    kind: Some(reference.kind.as_str()),
                    owner: None,
                },
                Some("exact behavior definition".to_owned()),
                Some("missing".to_owned()),
            ));
        }
    }

    for record in &catalog.functions {
        let context = function_context(record);
        for (index, param) in record.params.iter().enumerate() {
            validate_descriptor(
                &param.type_descriptor,
                structural,
                &record.owner,
                &pointer(&pointer(&pointer(&record.path, "params"), index), "type"),
                context,
            )?;
        }
        validate_descriptor(
            &record.result,
            structural,
            &record.owner,
            &pointer(&record.path, "result"),
            context,
        )?;
        for reference in &record.reads {
            validate_structural_reference(
                reference,
                &record.owner,
                structural,
                &pointer(&record.path, "reads"),
                context,
            )?;
        }
        for reference in &record.calls {
            validate_behavior_reference(
                reference,
                &record.owner,
                &record.path,
                "calls",
                catalog,
                &exports,
                BehaviorDefinitionRef::Function(record),
            )?;
        }
        if let Some(reference) = &record.dependency {
            validate_structural_reference(
                reference,
                &record.owner,
                structural,
                &pointer(&record.path, "dependency"),
                context,
            )?;
        }
    }

    for record in &catalog.actions {
        let context = action_context(record);
        for (index, param) in record.params.iter().enumerate() {
            validate_descriptor(
                &param.type_descriptor,
                structural,
                &record.owner,
                &pointer(&pointer(&pointer(&record.path, "params"), index), "type"),
                context,
            )?;
        }
        for (field, refs) in [("reads", &record.reads), ("writes", &record.writes)] {
            for reference in refs {
                validate_structural_reference(
                    reference,
                    &record.owner,
                    structural,
                    &pointer(&record.path, field),
                    context,
                )?;
            }
        }
        for reference in &record.calls {
            validate_behavior_reference(
                reference,
                &record.owner,
                &record.path,
                "calls",
                catalog,
                &exports,
                BehaviorDefinitionRef::Action(record),
            )?;
        }
        for reference in &record.effects {
            validate_behavior_reference(
                reference,
                &record.owner,
                &record.path,
                "effects",
                catalog,
                &exports,
                BehaviorDefinitionRef::Action(record),
            )?;
        }
    }

    for record in &catalog.effects {
        validate_structural_reference(
            &record.payload,
            &record.owner,
            structural,
            &pointer(&record.path, "payload"),
            effect_context(record),
        )?;
        let Some(payload) = structural.value(&record.payload.identity, &record.payload.version)
        else {
            continue;
        };
        for (index, name) in record.dedup_key.iter().enumerate() {
            if !payload.fields.iter().any(|field| field.name == *name) {
                let expected = payload
                    .fields
                    .iter()
                    .map(|field| field.name.as_str())
                    .collect::<Vec<_>>()
                    .join(", ");
                return Err(diagnostic(
                    "invalid_dedup_key",
                    pointer(&pointer(&record.path, "dedupKey"), index),
                    "dedupKey entries must name direct fields of the exact payload Value.",
                    effect_context(record),
                    Some(expected),
                    Some(name.clone()),
                ));
            }
        }
    }
    Ok(())
}

fn validate_descriptor(
    descriptor: &BehaviorTypeDescriptor,
    structural: &StructuralIrDocument,
    owner: &super::structural_types::StructuralKey,
    path: &str,
    context: Context<'_>,
) -> Result<(), StructuralIrError> {
    if let BehaviorTypeDescriptor::Reference { target, .. } = descriptor {
        validate_structural_reference(
            target,
            owner,
            structural,
            &pointer(path, "target"),
            context,
        )?;
    }
    Ok(())
}

fn validate_structural_reference(
    reference: &StructuralReference,
    owner: &super::structural_types::StructuralKey,
    structural: &StructuralIrDocument,
    path: &str,
    context: Context<'_>,
) -> Result<(), StructuralIrError> {
    let Some(definition) = structural.lookup(&reference.identity, &reference.version) else {
        return Err(diagnostic(
            "missing_structural_reference",
            path,
            "behavior edge must target an exact structural definition revision.",
            context,
            Some(format!("{:?}", reference)),
            Some("missing exact target".to_owned()),
        ));
    };
    let (actual_kind, target_owner) = structural_definition_parts(definition);
    if actual_kind != reference.kind {
        return Err(diagnostic(
            "wrong_structural_reference_kind",
            path,
            "behavior edge target kind does not match the exact definition.",
            context,
            Some(reference.kind.as_str().to_owned()),
            Some(actual_kind.as_str().to_owned()),
        ));
    }
    if target_owner != owner {
        let visible = structural
            .module(&target_owner.identity, &target_owner.version)
            .is_some_and(|module| module.exports.contains(reference));
        if !visible {
            return Err(diagnostic(
                "structural_target_not_exported",
                path,
                "cross-module structural targets must be exported by their owner module.",
                context,
                Some("exported exact structural target".to_owned()),
                Some(format!(
                    "{}:{}@{}",
                    reference.kind.as_str(),
                    reference.identity,
                    reference.version
                )),
            ));
        }
    }
    Ok(())
}

fn validate_behavior_reference(
    reference: &BehaviorReference,
    owner: &super::structural_types::StructuralKey,
    record_path: &str,
    field: &str,
    catalog: &ParsedBehavior,
    exports: &HashSet<BehaviorReference>,
    source: BehaviorDefinitionRef<'_>,
) -> Result<(), StructuralIrError> {
    let path = pointer(record_path, field);
    let context = context_for(source);
    let Some(target) = find_behavior(catalog, reference) else {
        let same_revision = catalog
            .functions
            .iter()
            .map(BehaviorDefinitionRef::Function)
            .chain(catalog.actions.iter().map(BehaviorDefinitionRef::Action))
            .chain(catalog.effects.iter().map(BehaviorDefinitionRef::Effect))
            .find(|item| {
                let key = item.key();
                key.identity == reference.identity && key.version == reference.version
            });
        if let Some(actual) = same_revision {
            return Err(diagnostic(
                "wrong_behavior_reference_kind",
                path,
                "behavior edge target kind does not match the exact definition.",
                context,
                Some(reference.kind.as_str().to_owned()),
                Some(actual.key().kind.as_str().to_owned()),
            ));
        }
        return Err(diagnostic(
            "missing_behavior_reference",
            path,
            "behavior edge must target an exact behavior definition revision.",
            context,
            Some(format!(
                "{}:{}@{}",
                reference.kind.as_str(),
                reference.identity,
                reference.version
            )),
            Some("missing exact target".to_owned()),
        ));
    };
    let target_owner = definition_owner(target);
    if target_owner != owner && !exports.contains(reference) {
        return Err(diagnostic(
            "behavior_target_not_exported",
            path,
            "cross-module behavior targets must be listed in behaviorExports.",
            context,
            Some("exported behavior target".to_owned()),
            Some(format!(
                "{}:{}@{}",
                reference.kind.as_str(),
                reference.identity,
                reference.version
            )),
        ));
    }
    Ok(())
}

fn find_behavior<'a>(
    catalog: &'a ParsedBehavior,
    reference: &BehaviorReference,
) -> Option<BehaviorDefinitionRef<'a>> {
    match reference.kind {
        super::behavior_types::BehaviorKind::Function => catalog
            .functions
            .iter()
            .find(|item| item.identity == reference.identity && item.version == reference.version)
            .map(BehaviorDefinitionRef::Function),
        super::behavior_types::BehaviorKind::Action => catalog
            .actions
            .iter()
            .find(|item| item.identity == reference.identity && item.version == reference.version)
            .map(BehaviorDefinitionRef::Action),
        super::behavior_types::BehaviorKind::Effect => catalog
            .effects
            .iter()
            .find(|item| item.identity == reference.identity && item.version == reference.version)
            .map(BehaviorDefinitionRef::Effect),
    }
}

fn structural_definition_parts<'a>(
    definition: StructuralDefinitionRef<'a>,
) -> (StructuralKind, &'a super::structural_types::StructuralKey) {
    match definition {
        StructuralDefinitionRef::ObjectType(item) => (StructuralKind::ObjectType, &item.owner),
        StructuralDefinitionRef::Value(item) => (StructuralKind::Value, &item.owner),
        StructuralDefinitionRef::Interface(item) => (StructuralKind::Interface, &item.owner),
        StructuralDefinitionRef::Composition(item) => (StructuralKind::Composition, &item.owner),
    }
}

fn definition_owner<'a>(
    record: BehaviorDefinitionRef<'a>,
) -> &'a super::structural_types::StructuralKey {
    match record {
        BehaviorDefinitionRef::Function(item) => &item.owner,
        BehaviorDefinitionRef::Action(item) => &item.owner,
        BehaviorDefinitionRef::Effect(item) => &item.owner,
    }
}

fn record_path_owner<'a>(
    record: BehaviorDefinitionRef<'a>,
) -> (&'a str, &'a super::structural_types::StructuralKey) {
    match record {
        BehaviorDefinitionRef::Function(item) => (&item.path, &item.owner),
        BehaviorDefinitionRef::Action(item) => (&item.path, &item.owner),
        BehaviorDefinitionRef::Effect(item) => (&item.path, &item.owner),
    }
}

fn context_for(record: BehaviorDefinitionRef<'_>) -> Context<'_> {
    match record {
        BehaviorDefinitionRef::Function(item) => function_context(item),
        BehaviorDefinitionRef::Action(item) => action_context(item),
        BehaviorDefinitionRef::Effect(item) => effect_context(item),
    }
}

fn function_context(record: &FunctionDefinition) -> Context<'_> {
    Context::definition(&record.identity, &record.version, "Function", &record.owner)
}

fn action_context(record: &ActionDefinition) -> Context<'_> {
    Context::definition(&record.identity, &record.version, "Action", &record.owner)
}

fn effect_context(record: &EffectDefinition) -> Context<'_> {
    Context::definition(&record.identity, &record.version, "Effect", &record.owner)
}
