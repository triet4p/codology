use super::structural_common::{
    array, diagnostic, key, object, optional_bool, pointer, text, Context, StructuralIrError,
};
use super::structural_parser::PendingEdge;
use super::structural_types::{
    ScalarName, StructuralField, StructuralFieldType, StructuralKey, StructuralKind,
    MAX_INLINE_VALUE_DEPTH,
};
use serde_json::Value;
use std::collections::{HashMap, HashSet};

struct FieldParts<'a> {
    name: String,
    raw_type: &'a Value,
    required: Option<bool>,
    nullable: Option<bool>,
    unit: Option<String>,
}

impl FieldParts<'_> {
    fn finish(self, field_type: StructuralFieldType) -> StructuralField {
        StructuralField {
            name: self.name,
            field_type,
            required: self.required,
            nullable: self.nullable,
            unit: self.unit,
        }
    }
}

struct InlineFrame<'a> {
    path: String,
    raw_fields: &'a [Value],
    next_index: usize,
    child_depth: usize,
    fields: Vec<StructuralField>,
    names: HashSet<String>,
    waiting: Option<FieldParts<'a>>,
}

fn parse_field_parts<'a>(
    raw: &'a Value,
    path: &str,
    context: Context<'_>,
) -> Result<FieldParts<'a>, StructuralIrError> {
    let item = object(
        raw,
        path,
        &["name", "type", "required", "nullable", "unit"],
        &["name", "type"],
        context,
    )?;
    let name = text(
        item.get("name").expect("required field name"),
        &pointer(path, "name"),
        context,
    )?
    .to_owned();
    let required = optional_bool(item, "required", path, context)?;
    let nullable = optional_bool(item, "nullable", path, context)?;
    let unit = item
        .get("unit")
        .map(|value| text(value, &pointer(path, "unit"), context).map(str::to_owned))
        .transpose()?;
    Ok(FieldParts {
        name,
        raw_type: item.get("type").expect("required field type"),
        required,
        nullable,
        unit,
    })
}

fn duplicate_field(path: &str, name: &str, context: Context<'_>) -> StructuralIrError {
    diagnostic(
        "invalid_document",
        pointer(path, "name"),
        "field names must be unique within their definition.",
        context,
        Some("unique field name".to_owned()),
        Some(name.to_owned()),
    )
}

pub(super) fn parse_fields(
    value: &Value,
    path: &str,
    context: Context<'_>,
    owner: &StructuralKey,
    pending: &mut Vec<PendingEdge>,
    inline_depth: usize,
) -> Result<(Vec<StructuralField>, HashMap<String, String>), StructuralIrError> {
    let entries = array(value, path, context)?;
    let mut fields = Vec::with_capacity(entries.len());
    let mut field_paths = HashMap::with_capacity(entries.len());
    let mut names = HashSet::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let field_path = pointer(path, index);
        let parts = parse_field_parts(raw, &field_path, context)?;
        if !names.insert(parts.name.clone()) {
            return Err(duplicate_field(&field_path, &parts.name, context));
        }
        let field_type = parse_field_type(
            parts.raw_type,
            &pointer(&field_path, "type"),
            context,
            owner,
            pending,
            inline_depth,
        )?;
        field_paths.insert(parts.name.clone(), field_path);
        fields.push(parts.finish(field_type));
    }
    fields.sort_by(|left, right| left.name.cmp(&right.name));
    Ok((fields, field_paths))
}

fn parse_field_type(
    value: &Value,
    path: &str,
    context: Context<'_>,
    owner: &StructuralKey,
    pending: &mut Vec<PendingEdge>,
    inline_depth: usize,
) -> Result<StructuralFieldType, StructuralIrError> {
    let mut frames = Vec::new();
    match parse_type_atom(value, path, context, owner, pending, inline_depth)? {
        TypeAtom::Ready(field_type) => return Ok(field_type),
        TypeAtom::Inline(frame) => frames.push(frame),
    }

    loop {
        let frame_index = frames.len() - 1;
        if frames[frame_index].next_index == frames[frame_index].raw_fields.len() {
            let mut frame = frames.pop().expect("inline frame exists");
            frame
                .fields
                .sort_by(|left, right| left.name.cmp(&right.name));
            let completed = StructuralFieldType::InlineValue(frame.fields);
            if let Some(parent) = frames.last_mut() {
                let parts = parent.waiting.take().expect("parent awaits inline field");
                parent.fields.push(parts.finish(completed));
            } else {
                return Ok(completed);
            }
            continue;
        }

        let (raw_field, field_path, child_depth) = {
            let frame = &mut frames[frame_index];
            let index = frame.next_index;
            frame.next_index += 1;
            let field_path = pointer(&pointer(&frame.path, "fields"), index);
            (&frame.raw_fields[index], field_path, frame.child_depth)
        };
        let parts = parse_field_parts(raw_field, &field_path, context)?;
        if !frames[frame_index].names.insert(parts.name.clone()) {
            return Err(duplicate_field(&field_path, &parts.name, context));
        }
        match parse_type_atom(
            parts.raw_type,
            &pointer(&field_path, "type"),
            context,
            owner,
            pending,
            child_depth,
        )? {
            TypeAtom::Ready(field_type) => {
                frames[frame_index].fields.push(parts.finish(field_type));
            }
            TypeAtom::Inline(child) => {
                frames[frame_index].waiting = Some(parts);
                frames.push(child);
            }
        }
    }
}

enum TypeAtom<'a> {
    Ready(StructuralFieldType),
    Inline(InlineFrame<'a>),
}

fn parse_type_atom<'a>(
    value: &'a Value,
    path: &str,
    context: Context<'_>,
    owner: &StructuralKey,
    pending: &mut Vec<PendingEdge>,
    inline_depth: usize,
) -> Result<TypeAtom<'a>, StructuralIrError> {
    let item = object(
        value,
        path,
        &["kind", "name", "target", "fields"],
        &["kind"],
        context,
    )?;
    let raw_kind = text(
        item.get("kind").expect("required type kind"),
        &pointer(path, "kind"),
        context,
    )?;
    match raw_kind {
        "scalar" => {
            let scalar_fields = object(value, path, &["kind", "name"], &["kind", "name"], context)?;
            let scalar_raw = text(
                scalar_fields.get("name").expect("required scalar name"),
                &pointer(path, "name"),
                context,
            )?;
            let Some(scalar) = ScalarName::parse(scalar_raw) else {
                return Err(diagnostic(
                    "unsupported_fact",
                    pointer(path, "name"),
                    "the field scalar has no faithful representation in structural IR /2.",
                    context,
                    Some("bool, bytes, float, int, or str".to_owned()),
                    Some(scalar_raw.to_owned()),
                ));
            };
            Ok(TypeAtom::Ready(StructuralFieldType::Scalar(scalar)))
        }
        "valueRef" => {
            let value_ref = object(
                value,
                path,
                &["kind", "target"],
                &["kind", "target"],
                context,
            )?;
            let target_path = pointer(path, "target");
            let target = key(
                value_ref.get("target").expect("required Value target"),
                &target_path,
                context,
            )?;
            pending.push(PendingEdge {
                target: target.clone(),
                expected_kind: StructuralKind::Value,
                source_owner: owner.clone(),
                path: pointer(&target_path, "version"),
                source_identity: context.identity.unwrap_or_default().to_owned(),
                source_version: context.version.unwrap_or_default().to_owned(),
                visibility: None,
                visibility_path: None,
            });
            Ok(TypeAtom::Ready(StructuralFieldType::ValueRef(target)))
        }
        "inlineValue" => {
            if inline_depth >= MAX_INLINE_VALUE_DEPTH {
                return Err(diagnostic(
                    "invalid_document",
                    path,
                    "inlineValue nesting exceeds the reader safety limit.",
                    context,
                    Some(format!(
                        "at most {MAX_INLINE_VALUE_DEPTH} inlineValue levels"
                    )),
                    Some((inline_depth + 1).to_string()),
                ));
            }
            let inline = object(
                value,
                path,
                &["kind", "fields"],
                &["kind", "fields"],
                context,
            )?;
            let raw_fields = array(
                inline.get("fields").expect("required inline fields"),
                &pointer(path, "fields"),
                context,
            )?;
            Ok(TypeAtom::Inline(InlineFrame {
                path: path.to_owned(),
                raw_fields,
                next_index: 0,
                child_depth: inline_depth + 1,
                fields: Vec::with_capacity(raw_fields.len()),
                names: HashSet::with_capacity(raw_fields.len()),
                waiting: None,
            }))
        }
        _ => Err(diagnostic(
            "invalid_document",
            pointer(path, "kind"),
            "field type kind is not defined by structural IR /2.",
            context,
            Some("scalar, valueRef, or inlineValue".to_owned()),
            Some(raw_kind.to_owned()),
        )),
    }
}
