use super::behavior_approval::parse_approval;
use super::behavior_common::{
    array, behavior_string, invalid_value, object_record, value_description,
};
use super::behavior_types::{
    ActionDefinition, BehaviorDescriptorKind, BehaviorKind, BehaviorParameter, BehaviorReference,
    BehaviorTypeDescriptor, CommitRequirement, EffectDefinition, FunctionDefinition,
};
use super::structural_common::{diagnostic, pointer, Context, StructuralIrError};
use super::structural_ir::StructuralIrDocument;
use super::structural_types::{ScalarName, StructuralKey, StructuralKind, StructuralReference};
use serde_json::{Map, Value};
use std::collections::HashSet;

const EXTENSION: &str = "org.codology.behavior/1";
const BEHAVIOR_PREFIX: &str = "org.codology.behavior/";

pub(super) struct ParsedBehavior {
    pub behavior_exports: Vec<BehaviorReference>,
    pub functions: Vec<FunctionDefinition>,
    pub actions: Vec<ActionDefinition>,
    pub effects: Vec<EffectDefinition>,
}

pub(super) fn parse_behavior(
    root: &Value,
    structural: &StructuralIrDocument,
) -> Result<ParsedBehavior, StructuralIrError> {
    let extensions = root.get("extensions").and_then(Value::as_object);
    if let Some(extensions) = extensions {
        if let Some(key) = extensions
            .keys()
            .find(|key| key.starts_with(BEHAVIOR_PREFIX) && key.as_str() != EXTENSION)
        {
            return Err(diagnostic(
                "unsupported_behavior_extension",
                pointer("/extensions", key),
                "the behavior reader accepts only the exact `/1` extension.",
                Context::default(),
                Some(EXTENSION.to_owned()),
                Some(key.clone()),
            ));
        }
    }
    let Some(extension) = extensions.and_then(|items| items.get(EXTENSION)) else {
        return Err(diagnostic(
            "behavior_extension_missing",
            "/extensions",
            "a behavior-aware read requires the exact behavior `/1` extension.",
            Context::default(),
            Some(EXTENSION.to_owned()),
            Some("missing".to_owned()),
        ));
    };
    let extension_path = pointer("/extensions", EXTENSION);
    let extension = object_record(
        extension,
        &extension_path,
        &["behaviorExports", "functions", "actions", "effects"],
        Context::default(),
        "behavior extension",
    )?;
    let behavior_exports = parse_behavior_exports(
        extension
            .get("behaviorExports")
            .expect("required behaviorExports"),
        &pointer(&extension_path, "behaviorExports"),
    )?;
    let functions = parse_functions(
        extension.get("functions").expect("required functions"),
        &pointer(&extension_path, "functions"),
    )?;
    let actions = parse_actions(
        extension.get("actions").expect("required actions"),
        &pointer(&extension_path, "actions"),
        structural,
    )?;
    let effects = parse_effects(
        extension.get("effects").expect("required effects"),
        &pointer(&extension_path, "effects"),
    )?;
    Ok(ParsedBehavior {
        behavior_exports,
        functions,
        actions,
        effects,
    })
}

fn parse_behavior_exports(
    raw: &Value,
    path: &str,
) -> Result<Vec<BehaviorReference>, StructuralIrError> {
    let values = array(raw, path, "behaviorExports", Context::default())?;
    let mut refs = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, value) in values.iter().enumerate() {
        let item_path = pointer(path, index);
        let reference = behavior_reference(value, &item_path, BEHAVIOR_KINDS, Context::default())?;
        if !seen.insert(reference.clone()) {
            return Err(diagnostic(
                "duplicate_behavior_reference",
                item_path,
                "behaviorExports is a set and cannot contain duplicate references.",
                reference_context(&reference, None),
                Some("unique exact behavior reference".to_owned()),
                Some(format!(
                    "{}:{}@{}",
                    reference.kind.as_str(),
                    reference.identity,
                    reference.version
                )),
            ));
        }
        refs.push(reference);
    }
    refs.sort();
    Ok(refs)
}

fn parse_functions(raw: &Value, path: &str) -> Result<Vec<FunctionDefinition>, StructuralIrError> {
    let values = array(raw, path, "functions", Context::default())?;
    let fields = [
        "identity",
        "version",
        "kind",
        "owner",
        "params",
        "result",
        "reads",
        "calls",
        "permission",
        "dependency",
    ];
    let mut records = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, raw_record) in values.iter().enumerate() {
        let record_path = pointer(path, index);
        let record = object_record(
            raw_record,
            &record_path,
            &fields,
            Context::default(),
            "Function",
        )?;
        let (identity, version, owner) =
            record_header(record, &record_path, BehaviorKind::Function)?;
        let context = Context::definition(&identity, &version, "Function", &owner);
        let params = parse_parameters(
            record.get("params").expect("required params"),
            &pointer(&record_path, "params"),
        )?;
        let result = parse_descriptor(
            record.get("result").expect("required result"),
            &pointer(&record_path, "result"),
            &["scalar", "valueRef", "objectType"],
            context,
        )?;
        let reads = parse_structural_set(
            record.get("reads").expect("required reads"),
            &pointer(&record_path, "reads"),
            &["ObjectType"],
            context,
        )?;
        let calls = parse_behavior_set(
            record.get("calls").expect("required calls"),
            &pointer(&record_path, "calls"),
            &["Action", "Function"],
            context,
        )?;
        let permission = behavior_string(
            record.get("permission").expect("required permission"),
            &pointer(&record_path, "permission"),
            context,
        )?;
        let dependency_raw = record.get("dependency").expect("required dependency");
        let dependency = if dependency_raw.is_null() {
            None
        } else {
            Some(structural_reference(
                dependency_raw,
                &pointer(&record_path, "dependency"),
                &["Composition"],
                context,
            )?)
        };
        let result = FunctionDefinition {
            identity,
            version,
            owner,
            params,
            result,
            reads,
            calls,
            permission,
            dependency,
            path: record_path.clone(),
        };
        let record_key = result.key();
        let record_context = Context {
            identity: Some(&result.identity),
            version: Some(&result.version),
            kind: Some(record_key.kind.as_str()),
            owner: Some(&result.owner),
        };
        unique_record(record_key, &mut seen, &record_path, record_context)?;
        records.push(result);
    }
    records.sort_by(|left, right| {
        (&left.identity, &left.version).cmp(&(&right.identity, &right.version))
    });
    Ok(records)
}

fn parse_actions(
    raw: &Value,
    path: &str,
    structural: &StructuralIrDocument,
) -> Result<Vec<ActionDefinition>, StructuralIrError> {
    let values = array(raw, path, "actions", Context::default())?;
    let fields = [
        "identity",
        "version",
        "kind",
        "owner",
        "params",
        "reads",
        "writes",
        "calls",
        "permission",
        "commitRequirement",
        "approval",
        "effects",
    ];
    let mut records = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, raw_record) in values.iter().enumerate() {
        let record_path = pointer(path, index);
        let record = object_record(
            raw_record,
            &record_path,
            &fields,
            Context::default(),
            "Action",
        )?;
        let (identity, version, owner) = record_header(record, &record_path, BehaviorKind::Action)?;
        let context = Context::definition(&identity, &version, "Action", &owner);
        let params = parse_parameters(
            record.get("params").expect("required params"),
            &pointer(&record_path, "params"),
        )?;
        let reads = parse_structural_set(
            record.get("reads").expect("required reads"),
            &pointer(&record_path, "reads"),
            &["ObjectType"],
            context,
        )?;
        let writes = parse_structural_set(
            record.get("writes").expect("required writes"),
            &pointer(&record_path, "writes"),
            &["ObjectType"],
            context,
        )?;
        let calls = parse_behavior_set(
            record.get("calls").expect("required calls"),
            &pointer(&record_path, "calls"),
            &["Action", "Function"],
            context,
        )?;
        let permission = behavior_string(
            record.get("permission").expect("required permission"),
            &pointer(&record_path, "permission"),
            context,
        )?;
        let commit_raw = record
            .get("commitRequirement")
            .expect("required commitRequirement");
        let commit_requirement = if commit_raw.is_null() {
            None
        } else if commit_raw.as_str() == Some("ATOMIC") {
            Some(CommitRequirement::Atomic)
        } else {
            return Err(invalid_value(
                "commitRequirement must be `ATOMIC` or explicit null.",
                &pointer(&record_path, "commitRequirement"),
                "ATOMIC or null",
                value_description(commit_raw),
                context,
            ));
        };
        let approval_raw = record.get("approval").expect("required approval");
        let approval = if approval_raw.is_null() {
            None
        } else {
            Some(parse_approval(
                approval_raw,
                &pointer(&record_path, "approval"),
                &params,
                structural,
                &identity,
                &version,
                &owner,
            )?)
        };
        let effects = parse_behavior_set(
            record.get("effects").expect("required effects"),
            &pointer(&record_path, "effects"),
            &["Effect"],
            context,
        )?;
        let result = ActionDefinition {
            identity,
            version,
            owner,
            params,
            reads,
            writes,
            calls,
            permission,
            commit_requirement,
            approval,
            effects,
            path: record_path.clone(),
        };
        let record_key = result.key();
        let record_context = Context {
            identity: Some(&result.identity),
            version: Some(&result.version),
            kind: Some(record_key.kind.as_str()),
            owner: Some(&result.owner),
        };
        unique_record(record_key, &mut seen, &record_path, record_context)?;
        records.push(result);
    }
    records.sort_by(|left, right| {
        (&left.identity, &left.version).cmp(&(&right.identity, &right.version))
    });
    Ok(records)
}

fn parse_effects(raw: &Value, path: &str) -> Result<Vec<EffectDefinition>, StructuralIrError> {
    let values = array(raw, path, "effects", Context::default())?;
    let fields = [
        "identity", "version", "kind", "owner", "payload", "dedupKey",
    ];
    let mut records = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, raw_record) in values.iter().enumerate() {
        let record_path = pointer(path, index);
        let record = object_record(
            raw_record,
            &record_path,
            &fields,
            Context::default(),
            "Effect",
        )?;
        let (identity, version, owner) = record_header(record, &record_path, BehaviorKind::Effect)?;
        let context = Context::definition(&identity, &version, "Effect", &owner);
        let payload = structural_reference(
            record.get("payload").expect("required payload"),
            &pointer(&record_path, "payload"),
            &["Value"],
            context,
        )?;
        let raw_dedup = record.get("dedupKey").expect("required dedupKey");
        let values = array(
            raw_dedup,
            &pointer(&record_path, "dedupKey"),
            "ordered string sequence",
            context,
        )?;
        let mut dedup_key = Vec::with_capacity(values.len());
        for (position, item) in values.iter().enumerate() {
            dedup_key.push(behavior_string(
                item,
                &pointer(&pointer(&record_path, "dedupKey"), position),
                context,
            )?);
        }
        let result = EffectDefinition {
            identity,
            version,
            owner,
            payload,
            dedup_key,
            path: record_path.clone(),
        };
        let record_key = result.key();
        let record_context = Context {
            identity: Some(&result.identity),
            version: Some(&result.version),
            kind: Some(record_key.kind.as_str()),
            owner: Some(&result.owner),
        };
        unique_record(record_key, &mut seen, &record_path, record_context)?;
        records.push(result);
    }
    records.sort_by(|left, right| {
        (&left.identity, &left.version).cmp(&(&right.identity, &right.version))
    });
    Ok(records)
}

fn parse_parameters(raw: &Value, path: &str) -> Result<Vec<BehaviorParameter>, StructuralIrError> {
    let values = array(raw, path, "params", Context::default())?;
    let mut params = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, raw_param) in values.iter().enumerate() {
        let param_path = pointer(path, index);
        let item = object_record(
            raw_param,
            &param_path,
            &["name", "type"],
            Context::default(),
            "behavior parameter",
        )?;
        let name = behavior_string(
            item.get("name").expect("required name"),
            &pointer(&param_path, "name"),
            Context::default(),
        )?;
        if !seen.insert(name.clone()) {
            return Err(diagnostic(
                "duplicate_parameter",
                pointer(&param_path, "name"),
                "parameter names must be unique within a signature.",
                Context::default(),
                Some("unique parameter name".to_owned()),
                Some(name),
            ));
        }
        let type_descriptor = parse_descriptor(
            item.get("type").expect("required type"),
            &pointer(&param_path, "type"),
            &["scalar", "valueRef", "objectRef"],
            Context::default(),
        )?;
        params.push(BehaviorParameter {
            name,
            type_descriptor,
        });
    }
    Ok(params)
}

fn parse_descriptor(
    raw: &Value,
    path: &str,
    allowed: &[&str],
    context: Context<'_>,
) -> Result<BehaviorTypeDescriptor, StructuralIrError> {
    let kind = raw.get("kind").and_then(Value::as_str);
    let fields: &[&str] = if kind == Some("scalar") {
        &["kind", "name"]
    } else {
        &["kind", "target"]
    };
    let item = object_record(raw, path, fields, context, "behavior type descriptor")?;
    let kind_raw = item.get("kind").expect("required descriptor kind");
    let Some(kind) = kind_raw.as_str().filter(|value| allowed.contains(value)) else {
        return Err(diagnostic(
            "unsupported_behavior_descriptor",
            pointer(path, "kind"),
            "the descriptor kind is not supported in this position.",
            context,
            Some(allowed.join(", ")),
            Some(value_description(kind_raw)),
        ));
    };
    if kind == "scalar" {
        let name_raw = item.get("name").expect("required scalar name");
        let Some(name) = name_raw.as_str().and_then(ScalarName::parse) else {
            return Err(diagnostic(
                "unsupported_scalar_type",
                pointer(path, "name"),
                "the scalar descriptor has an unknown name.",
                context,
                Some("bool, bytes, float, int, str".to_owned()),
                Some(value_description(name_raw)),
            ));
        };
        return Ok(BehaviorTypeDescriptor::Scalar(name));
    }
    let (descriptor_kind, target_kind) = match kind {
        "valueRef" => (BehaviorDescriptorKind::ValueRef, "Value"),
        "objectRef" => (BehaviorDescriptorKind::ObjectRef, "ObjectType"),
        "objectType" => (BehaviorDescriptorKind::ObjectType, "ObjectType"),
        _ => unreachable!("descriptor kind was checked against its position"),
    };
    let target = structural_reference(
        item.get("target").expect("required descriptor target"),
        &pointer(path, "target"),
        &[target_kind],
        context,
    )?;
    Ok(BehaviorTypeDescriptor::Reference {
        kind: descriptor_kind,
        target,
    })
}

fn record_header(
    record: &Map<String, Value>,
    path: &str,
    expected_kind: BehaviorKind,
) -> Result<(String, String, StructuralKey), StructuralIrError> {
    let identity = behavior_string(
        record.get("identity").expect("required identity"),
        &pointer(path, "identity"),
        Context::default(),
    )?;
    let version = behavior_string(
        record.get("version").expect("required version"),
        &pointer(path, "version"),
        Context::default(),
    )?;
    let kind = record.get("kind").expect("required kind");
    if kind.as_str() != Some(expected_kind.as_str()) {
        return Err(diagnostic(
            "invalid_behavior_kind",
            pointer(path, "kind"),
            "the record discriminator does not match its definition array.",
            Context {
                identity: Some(&identity),
                version: Some(&version),
                kind: Some(expected_kind.as_str()),
                owner: None,
            },
            Some(expected_kind.as_str().to_owned()),
            Some(value_description(kind)),
        ));
    }
    let owner_path = pointer(path, "owner");
    let owner_context = Context {
        identity: Some(&identity),
        version: Some(&version),
        kind: Some(expected_kind.as_str()),
        owner: None,
    };
    let owner = object_record(
        record.get("owner").expect("required owner"),
        &owner_path,
        &["identity", "version"],
        owner_context,
        "behavior owner",
    )?;
    let owner_identity = behavior_string(
        owner.get("identity").expect("required owner identity"),
        &pointer(&owner_path, "identity"),
        Context::default(),
    )?;
    let owner_version = behavior_string(
        owner.get("version").expect("required owner version"),
        &pointer(&owner_path, "version"),
        Context::default(),
    )?;
    Ok((
        identity,
        version,
        StructuralKey::new(owner_identity, owner_version),
    ))
}

fn structural_reference(
    raw: &Value,
    path: &str,
    allowed: &[&str],
    context: Context<'_>,
) -> Result<StructuralReference, StructuralIrError> {
    let item = object_record(
        raw,
        path,
        &["kind", "identity", "version"],
        context,
        "structural reference",
    )?;
    let kind_raw = item.get("kind").expect("required structural kind");
    let Some(kind_string) = kind_raw.as_str().filter(|value| allowed.contains(value)) else {
        return Err(diagnostic(
            "invalid_reference_kind",
            pointer(path, "kind"),
            "the structural reference kind is not allowed for this edge.",
            context,
            Some(allowed.join(", ")),
            Some(value_description(kind_raw)),
        ));
    };
    let kind = StructuralKind::parse(kind_string).expect("allowed structural kind is known");
    let identity = behavior_string(
        item.get("identity").expect("required identity"),
        &pointer(path, "identity"),
        context,
    )?;
    let version = behavior_string(
        item.get("version").expect("required version"),
        &pointer(path, "version"),
        context,
    )?;
    Ok(StructuralReference {
        kind,
        identity,
        version,
    })
}

fn behavior_reference(
    raw: &Value,
    path: &str,
    allowed: &[&str],
    context: Context<'_>,
) -> Result<BehaviorReference, StructuralIrError> {
    let item = object_record(
        raw,
        path,
        &["kind", "identity", "version"],
        context,
        "behavior reference",
    )?;
    let kind_raw = item.get("kind").expect("required behavior kind");
    let Some(kind_string) = kind_raw.as_str().filter(|value| allowed.contains(value)) else {
        return Err(diagnostic(
            "invalid_reference_kind",
            pointer(path, "kind"),
            "the behavior reference kind is not allowed for this edge.",
            context,
            Some(allowed.join(", ")),
            Some(value_description(kind_raw)),
        ));
    };
    let kind = match kind_string {
        "Action" => BehaviorKind::Action,
        "Effect" => BehaviorKind::Effect,
        "Function" => BehaviorKind::Function,
        _ => unreachable!("allowed behavior kind is known"),
    };
    let identity = behavior_string(
        item.get("identity").expect("required identity"),
        &pointer(path, "identity"),
        context,
    )?;
    let version = behavior_string(
        item.get("version").expect("required version"),
        &pointer(path, "version"),
        context,
    )?;
    Ok(BehaviorReference::new(kind, identity, version))
}

fn parse_structural_set(
    raw: &Value,
    path: &str,
    allowed: &[&str],
    context: Context<'_>,
) -> Result<Vec<StructuralReference>, StructuralIrError> {
    let values = array(raw, path, "structural set", context)?;
    let mut refs = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, value) in values.iter().enumerate() {
        let item_path = pointer(path, index);
        let reference = structural_reference(value, &item_path, allowed, context)?;
        if !seen.insert(reference.clone()) {
            return Err(diagnostic(
                "duplicate_behavior_reference",
                item_path,
                "behavior edge arrays are sets and cannot contain duplicate references.",
                reference_context_behavior(&reference, context),
                Some("unique exact reference".to_owned()),
                Some(format!(
                    "{}:{}@{}",
                    reference.kind.as_str(),
                    reference.identity,
                    reference.version
                )),
            ));
        }
        refs.push(reference);
    }
    refs.sort_by(|left, right| {
        (left.kind.as_str(), &left.identity, &left.version).cmp(&(
            right.kind.as_str(),
            &right.identity,
            &right.version,
        ))
    });
    Ok(refs)
}

fn parse_behavior_set(
    raw: &Value,
    path: &str,
    allowed: &[&str],
    context: Context<'_>,
) -> Result<Vec<BehaviorReference>, StructuralIrError> {
    let values = array(raw, path, "behavior set", context)?;
    let mut refs = Vec::with_capacity(values.len());
    let mut seen = HashSet::with_capacity(values.len());
    for (index, value) in values.iter().enumerate() {
        let item_path = pointer(path, index);
        let reference = behavior_reference(value, &item_path, allowed, context)?;
        if !seen.insert(reference.clone()) {
            return Err(diagnostic(
                "duplicate_behavior_reference",
                item_path,
                "behavior edge arrays are sets and cannot contain duplicate references.",
                reference_context(&reference, context.owner),
                Some("unique exact reference".to_owned()),
                Some(format!(
                    "{}:{}@{}",
                    reference.kind.as_str(),
                    reference.identity,
                    reference.version
                )),
            ));
        }
        refs.push(reference);
    }
    refs.sort();
    Ok(refs)
}

fn unique_record(
    reference: BehaviorReference,
    seen: &mut HashSet<BehaviorReference>,
    path: &str,
    context: Context<'_>,
) -> Result<(), StructuralIrError> {
    if !seen.insert(reference.clone()) {
        return Err(diagnostic(
            "duplicate_behavior_definition",
            path,
            "behavior definition arrays are sets and cannot contain duplicate records.",
            context,
            Some("unique definition key".to_owned()),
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

fn reference_context<'a>(
    reference: &'a BehaviorReference,
    owner: Option<&'a StructuralKey>,
) -> Context<'a> {
    Context {
        identity: Some(&reference.identity),
        version: Some(&reference.version),
        kind: Some(reference.kind.as_str()),
        owner,
    }
}

fn reference_context_behavior<'a>(
    reference: &StructuralReference,
    context: Context<'a>,
) -> Context<'a> {
    Context {
        identity: context.identity,
        version: context.version,
        kind: Some(reference.kind.as_str()),
        owner: context.owner,
    }
}

const BEHAVIOR_KINDS: &[&str] = &["Action", "Effect", "Function"];
