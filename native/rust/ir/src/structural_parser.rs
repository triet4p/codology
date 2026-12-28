use super::structural_common::{
    array, boolean, definition_identity, diagnostic, key, object, pointer, reference, text,
    Context, StructuralIrError,
};
use super::structural_fields::parse_fields;
use super::structural_types::{
    Cardinality, CompositionDefinition, DescriptorFormat, InterfaceDefinition,
    ObjectTypeDefinition, StructuralDefinition, StructuralKey, StructuralKind, StructuralLink,
    StructuralModule, StructuralReference, ValueDefinition, Visibility,
};
use serde_json::Value;
use std::collections::{HashMap, HashSet};

#[derive(Clone)]
pub(super) struct ParsedModule {
    pub module: StructuralModule,
    pub path: String,
    pub export_paths: HashMap<StructuralReference, String>,
}

#[derive(Clone)]
pub(super) struct ParsedDefinition {
    pub definition: StructuralDefinition,
    pub path: String,
    pub field_paths: HashMap<String, String>,
    pub link_paths: HashMap<String, String>,
}

#[derive(Clone)]
pub(super) struct PendingEdge {
    pub target: StructuralKey,
    pub expected_kind: StructuralKind,
    pub source_owner: StructuralKey,
    pub path: String,
    pub source_identity: String,
    pub source_version: String,
    pub visibility: Option<Visibility>,
    pub visibility_path: Option<String>,
}

pub(super) fn parse_extensions(value: &Value) -> Result<(), StructuralIrError> {
    let Some(extensions) = value.as_object() else {
        return Err(diagnostic(
            "invalid_document",
            "/extensions",
            "extensions must be an object when present.",
            Context::default(),
            Some("object".to_owned()),
            Some(super::structural_common::json_type(value).to_owned()),
        ));
    };
    for key in extensions.keys() {
        if !valid_extension_key(key) {
            return Err(diagnostic(
                "invalid_document",
                pointer("/extensions", key),
                "extension keys must be reverse-DNS namespaces with a numeric version.",
                Context::default(),
                Some("reverse-DNS namespace/version".to_owned()),
                Some(key.clone()),
            ));
        }
    }
    Ok(())
}

fn valid_extension_key(value: &str) -> bool {
    let Some((namespace, version)) = value.rsplit_once('/') else {
        return false;
    };
    if version.is_empty() || !version.bytes().all(|byte| byte.is_ascii_digit()) {
        return false;
    }
    let labels: Vec<&str> = namespace.split('.').collect();
    labels.len() >= 2
        && labels.iter().all(|label| {
            !label.is_empty()
                && label
                    .as_bytes()
                    .first()
                    .is_some_and(u8::is_ascii_alphanumeric)
                && label
                    .as_bytes()
                    .last()
                    .is_some_and(u8::is_ascii_alphanumeric)
                && label
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-')
        })
}

pub(super) fn parse_modules(value: &Value) -> Result<Vec<ParsedModule>, StructuralIrError> {
    let entries = array(value, "/modules", Context::default())?;
    let mut result = Vec::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let path = pointer("/modules", index);
        let item = object(
            raw,
            &path,
            &["identity", "version", "exports"],
            &["identity", "version", "exports"],
            Context::default(),
        )?;
        let identity = text(
            item.get("identity").expect("required module identity"),
            &pointer(&path, "identity"),
            Context::default(),
        )?
        .to_owned();
        let version = text(
            item.get("version").expect("required module version"),
            &pointer(&path, "version"),
            Context {
                identity: Some(&identity),
                ..Context::default()
            },
        )?
        .to_owned();
        let context = Context::module(&identity, &version);
        let exports_raw = array(
            item.get("exports").expect("required exports"),
            &pointer(&path, "exports"),
            context,
        )?;
        let mut exports = Vec::with_capacity(exports_raw.len());
        let mut export_paths = HashMap::with_capacity(exports_raw.len());
        for (export_index, export_raw) in exports_raw.iter().enumerate() {
            let export_path = pointer(&pointer(&path, "exports"), export_index);
            let export = reference(export_raw, &export_path, context, None)?;
            if export_paths.contains_key(&export) {
                return Err(diagnostic(
                    "invalid_document",
                    export_path,
                    "module export sets must not contain duplicate references.",
                    Context {
                        identity: Some(&export.identity),
                        version: Some(&export.version),
                        kind: Some(export.kind.as_str()),
                        owner: None,
                    },
                    Some("unique export reference".to_owned()),
                    Some(format!("{}@{}", export.identity, export.version)),
                ));
            }
            export_paths.insert(export.clone(), export_path);
            exports.push(export);
        }
        exports.sort_by(|left, right| {
            (
                left.kind.as_str(),
                left.identity.as_str(),
                left.version.as_str(),
            )
                .cmp(&(
                    right.kind.as_str(),
                    right.identity.as_str(),
                    right.version.as_str(),
                ))
        });
        result.push(ParsedModule {
            module: StructuralModule {
                identity,
                version,
                exports,
            },
            path,
            export_paths,
        });
    }
    Ok(result)
}

pub(super) fn parse_object_types(
    value: &Value,
    pending: &mut Vec<PendingEdge>,
    descriptor_format: DescriptorFormat,
) -> Result<Vec<ParsedDefinition>, StructuralIrError> {
    let entries = array(value, "/objectTypes", Context::default())?;
    let mut result = Vec::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let path = pointer("/objectTypes", index);
        let item = object(
            raw,
            &path,
            &[
                "identity",
                "version",
                "kind",
                "owner",
                "keyType",
                "fields",
                "links",
                "implements",
            ],
            &[
                "identity",
                "version",
                "kind",
                "owner",
                "fields",
                "links",
                "implements",
            ],
            Context::default(),
        )?;
        let (identity, version) = definition_identity(item, &path, StructuralKind::ObjectType)?;
        let owner = key(
            item.get("owner").expect("required object owner"),
            &pointer(&path, "owner"),
            Context {
                identity: Some(&identity),
                version: Some(&version),
                kind: Some("ObjectType"),
                owner: None,
            },
        )?;
        let context = Context::definition(&identity, &version, "ObjectType", &owner);
        let key_type = item
            .get("keyType")
            .map(|value| text(value, &pointer(&path, "keyType"), context).map(str::to_owned))
            .transpose()?;
        let (fields, field_paths) = parse_fields(
            item.get("fields").expect("required object fields"),
            &pointer(&path, "fields"),
            context,
            &owner,
            pending,
            descriptor_format,
            0,
        )?;
        let links_raw = array(
            item.get("links").expect("required object links"),
            &pointer(&path, "links"),
            context,
        )?;
        let mut links = Vec::with_capacity(links_raw.len());
        let mut link_paths = HashMap::with_capacity(links_raw.len());
        for (link_index, link_raw) in links_raw.iter().enumerate() {
            let link_path = pointer(&pointer(&path, "links"), link_index);
            let link = parse_link(link_raw, &link_path, context, &owner, pending)?;
            if link_paths.contains_key(&link.name) {
                return Err(diagnostic(
                    "invalid_document",
                    pointer(&link_path, "name"),
                    "Link names must be unique within an ObjectType.",
                    context,
                    Some("unique Link name".to_owned()),
                    Some(link.name),
                ));
            }
            link_paths.insert(link.name.clone(), link_path);
            links.push(link);
        }
        links.sort_by(|left, right| left.name.cmp(&right.name));
        let implements = parse_key_set(
            item.get("implements").expect("required implements"),
            &pointer(&path, "implements"),
            context,
            &owner,
            StructuralKind::Interface,
            pending,
        )?;
        result.push(ParsedDefinition {
            definition: StructuralDefinition::ObjectType(ObjectTypeDefinition {
                identity,
                version,
                owner,
                key_type,
                fields,
                links,
                implements,
            }),
            path,
            field_paths,
            link_paths,
        });
    }
    Ok(result)
}

pub(super) fn parse_values(
    value: &Value,
    pending: &mut Vec<PendingEdge>,
    descriptor_format: DescriptorFormat,
) -> Result<Vec<ParsedDefinition>, StructuralIrError> {
    let entries = array(value, "/values", Context::default())?;
    let mut result = Vec::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let path = pointer("/values", index);
        let item = object(
            raw,
            &path,
            &["identity", "version", "kind", "owner", "fields"],
            &["identity", "version", "kind", "owner", "fields"],
            Context::default(),
        )?;
        let (identity, version) = definition_identity(item, &path, StructuralKind::Value)?;
        let owner = key(
            item.get("owner").expect("required value owner"),
            &pointer(&path, "owner"),
            Context {
                identity: Some(&identity),
                version: Some(&version),
                kind: Some("Value"),
                owner: None,
            },
        )?;
        let context = Context::definition(&identity, &version, "Value", &owner);
        let (fields, field_paths) = parse_fields(
            item.get("fields").expect("required value fields"),
            &pointer(&path, "fields"),
            context,
            &owner,
            pending,
            descriptor_format,
            0,
        )?;
        result.push(ParsedDefinition {
            definition: StructuralDefinition::Value(ValueDefinition {
                identity,
                version,
                owner,
                fields,
            }),
            path,
            field_paths,
            link_paths: HashMap::new(),
        });
    }
    Ok(result)
}

pub(super) fn parse_interfaces(
    value: &Value,
    pending: &mut Vec<PendingEdge>,
    descriptor_format: DescriptorFormat,
) -> Result<Vec<ParsedDefinition>, StructuralIrError> {
    let entries = array(value, "/interfaces", Context::default())?;
    let mut result = Vec::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let path = pointer("/interfaces", index);
        let item = object(
            raw,
            &path,
            &["identity", "version", "kind", "owner", "fields"],
            &["identity", "version", "kind", "owner", "fields"],
            Context::default(),
        )?;
        let (identity, version) = definition_identity(item, &path, StructuralKind::Interface)?;
        let owner = key(
            item.get("owner").expect("required interface owner"),
            &pointer(&path, "owner"),
            Context {
                identity: Some(&identity),
                version: Some(&version),
                kind: Some("Interface"),
                owner: None,
            },
        )?;
        let context = Context::definition(&identity, &version, "Interface", &owner);
        let (fields, field_paths) = parse_fields(
            item.get("fields").expect("required interface fields"),
            &pointer(&path, "fields"),
            context,
            &owner,
            pending,
            descriptor_format,
            0,
        )?;
        result.push(ParsedDefinition {
            definition: StructuralDefinition::Interface(InterfaceDefinition {
                identity,
                version,
                owner,
                fields,
            }),
            path,
            field_paths,
            link_paths: HashMap::new(),
        });
    }
    Ok(result)
}

pub(super) fn parse_compositions(
    value: &Value,
    pending: &mut Vec<PendingEdge>,
) -> Result<Vec<ParsedDefinition>, StructuralIrError> {
    let entries = array(value, "/compositions", Context::default())?;
    let mut result = Vec::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let path = pointer("/compositions", index);
        let item = object(
            raw,
            &path,
            &[
                "identity", "version", "kind", "owner", "contract", "members",
            ],
            &[
                "identity", "version", "kind", "owner", "contract", "members",
            ],
            Context::default(),
        )?;
        let (identity, version) = definition_identity(item, &path, StructuralKind::Composition)?;
        let owner = key(
            item.get("owner").expect("required composition owner"),
            &pointer(&path, "owner"),
            Context {
                identity: Some(&identity),
                version: Some(&version),
                kind: Some("Composition"),
                owner: None,
            },
        )?;
        let context = Context::definition(&identity, &version, "Composition", &owner);
        let contract_path = pointer(&path, "contract");
        let contract = key(
            item.get("contract").expect("required contract"),
            &contract_path,
            context,
        )?;
        pending.push(PendingEdge {
            target: contract.clone(),
            expected_kind: StructuralKind::Interface,
            source_owner: owner.clone(),
            path: pointer(&contract_path, "version"),
            source_identity: identity.clone(),
            source_version: version.clone(),
            visibility: None,
            visibility_path: None,
        });
        let members = parse_key_set(
            item.get("members").expect("required members"),
            &pointer(&path, "members"),
            context,
            &owner,
            StructuralKind::ObjectType,
            pending,
        )?;
        result.push(ParsedDefinition {
            definition: StructuralDefinition::Composition(CompositionDefinition {
                identity,
                version,
                owner,
                contract,
                members,
            }),
            path,
            field_paths: HashMap::new(),
            link_paths: HashMap::new(),
        });
    }
    Ok(result)
}

fn parse_link(
    value: &Value,
    path: &str,
    context: Context<'_>,
    owner: &StructuralKey,
    pending: &mut Vec<PendingEdge>,
) -> Result<StructuralLink, StructuralIrError> {
    let item = object(
        value,
        path,
        &[
            "name",
            "target",
            "cardinality",
            "required",
            "navigable",
            "visibility",
        ],
        &[
            "name",
            "target",
            "cardinality",
            "required",
            "navigable",
            "visibility",
        ],
        context,
    )?;
    let name = text(
        item.get("name").expect("required Link name"),
        &pointer(path, "name"),
        context,
    )?
    .to_owned();
    let target_path = pointer(path, "target");
    let target = reference(
        item.get("target").expect("required Link target"),
        &target_path,
        context,
        Some(StructuralKind::ObjectType),
    )?;
    let cardinality_path = pointer(path, "cardinality");
    let cardinality_raw = text(
        item.get("cardinality").expect("required cardinality"),
        &cardinality_path,
        context,
    )?;
    let cardinality = match cardinality_raw {
        "one" => Cardinality::One,
        "many" => Cardinality::Many,
        _ => {
            return Err(diagnostic(
                "invalid_document",
                cardinality_path,
                "Link cardinality must be one or many.",
                context,
                Some("one or many".to_owned()),
                Some(cardinality_raw.to_owned()),
            ));
        }
    };
    let required = boolean(
        item.get("required").expect("required Link requiredness"),
        &pointer(path, "required"),
        context,
    )?;
    let navigable = boolean(
        item.get("navigable").expect("required navigability"),
        &pointer(path, "navigable"),
        context,
    )?;
    let visibility_path = pointer(path, "visibility");
    let visibility_raw = text(
        item.get("visibility").expect("required visibility"),
        &visibility_path,
        context,
    )?;
    let visibility = match visibility_raw {
        "exported" => Visibility::Exported,
        "internal" => Visibility::Internal,
        _ => {
            return Err(diagnostic(
                "invalid_document",
                visibility_path.clone(),
                "Link visibility must be exported or internal.",
                context,
                Some("exported or internal".to_owned()),
                Some(visibility_raw.to_owned()),
            ));
        }
    };
    pending.push(PendingEdge {
        target: target.key(),
        expected_kind: StructuralKind::ObjectType,
        source_owner: owner.clone(),
        path: pointer(&target_path, "version"),
        source_identity: context.identity.unwrap_or_default().to_owned(),
        source_version: context.version.unwrap_or_default().to_owned(),
        visibility: Some(visibility),
        visibility_path: Some(visibility_path),
    });
    Ok(StructuralLink {
        name,
        target,
        cardinality,
        required,
        navigable,
        visibility,
    })
}

fn parse_key_set(
    value: &Value,
    path: &str,
    context: Context<'_>,
    owner: &StructuralKey,
    expected_kind: StructuralKind,
    pending: &mut Vec<PendingEdge>,
) -> Result<Vec<StructuralKey>, StructuralIrError> {
    let entries = array(value, path, context)?;
    let mut result = Vec::with_capacity(entries.len());
    let mut seen = HashSet::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let entry_path = pointer(path, index);
        let target = key(raw, &entry_path, context)?;
        if !seen.insert(target.clone()) {
            return Err(diagnostic(
                "invalid_document",
                entry_path,
                "reference sets must not contain duplicate identity/version pairs.",
                Context {
                    identity: Some(&target.identity),
                    version: Some(&target.version),
                    kind: Some(expected_kind.as_str()),
                    owner: Some(owner),
                },
                Some("unique reference".to_owned()),
                Some(format!("{}@{}", target.identity, target.version)),
            ));
        }
        pending.push(PendingEdge {
            target: target.clone(),
            expected_kind,
            source_owner: owner.clone(),
            path: pointer(&entry_path, "version"),
            source_identity: context.identity.unwrap_or_default().to_owned(),
            source_version: context.version.unwrap_or_default().to_owned(),
            visibility: None,
            visibility_path: None,
        });
        result.push(target);
    }
    result.sort();
    Ok(result)
}
