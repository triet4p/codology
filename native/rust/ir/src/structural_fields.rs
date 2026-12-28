use super::structural_common::{
    array, diagnostic, json_type, key, object, optional_bool, pointer, text, Context,
    StructuralIrError,
};
use super::structural_parser::PendingEdge;
use super::structural_types::{
    DescriptorFormat, ScalarName, StructuralField, StructuralFieldType, StructuralKey,
    StructuralKind, MAX_INLINE_VALUE_DEPTH,
};
use serde_json::{Map, Value};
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
    descriptor_format: DescriptorFormat,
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
    let required = if descriptor_format == DescriptorFormat::V2 {
        Some(descriptor_boolean(
            item.get("required"),
            &pointer(path, "required"),
            context,
        )?)
    } else {
        optional_bool(item, "required", path, context)?
    };
    let nullable = if descriptor_format == DescriptorFormat::V2 {
        Some(descriptor_boolean(
            item.get("nullable"),
            &pointer(path, "nullable"),
            context,
        )?)
    } else {
        optional_bool(item, "nullable", path, context)?
    };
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

fn duplicate_field(path: &str, context: Context<'_>) -> StructuralIrError {
    diagnostic(
        "invalid_document",
        pointer(path, "name"),
        "field names must be unique within their definition.",
        context,
        Some("unique field name".to_owned()),
        Some("string".to_owned()),
    )
}

pub(super) fn parse_fields(
    value: &Value,
    path: &str,
    context: Context<'_>,
    owner: &StructuralKey,
    pending: &mut Vec<PendingEdge>,
    descriptor_format: DescriptorFormat,
    inline_depth: usize,
) -> Result<(Vec<StructuralField>, HashMap<String, String>), StructuralIrError> {
    let entries = array(value, path, context)?;
    let mut fields = Vec::with_capacity(entries.len());
    let mut field_paths = HashMap::with_capacity(entries.len());
    let mut names = HashSet::with_capacity(entries.len());
    for (index, raw) in entries.iter().enumerate() {
        let field_path = pointer(path, index);
        let parts = parse_field_parts(raw, &field_path, context, descriptor_format)?;
        if !names.insert(parts.name.clone()) {
            return Err(duplicate_field(&field_path, context));
        }
        let field_type = parse_field_type(
            parts.raw_type,
            &pointer(&field_path, "type"),
            context,
            owner,
            pending,
            descriptor_format,
            inline_depth,
        )?;
        if matches!(&field_type, StructuralFieldType::Duration)
            && parts.unit.as_deref() != Some("microsecond")
        {
            return Err(diagnostic(
                "invalid_descriptor",
                pointer(&field_path, "unit"),
                "Duration fields require the exact microsecond unit.",
                context,
                Some("microsecond".to_owned()),
                Some(
                    if parts.unit.is_some() {
                        "string"
                    } else {
                        "missing"
                    }
                    .to_owned(),
                ),
            ));
        }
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
    descriptor_format: DescriptorFormat,
    inline_depth: usize,
) -> Result<StructuralFieldType, StructuralIrError> {
    let mut frames = Vec::new();
    match parse_type_atom(
        value,
        path,
        context,
        owner,
        pending,
        descriptor_format,
        inline_depth,
    )? {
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
        let parts = parse_field_parts(raw_field, &field_path, context, descriptor_format)?;
        if !frames[frame_index].names.insert(parts.name.clone()) {
            return Err(duplicate_field(&field_path, context));
        }
        match parse_type_atom(
            parts.raw_type,
            &pointer(&field_path, "type"),
            context,
            owner,
            pending,
            descriptor_format,
            child_depth,
        )? {
            TypeAtom::Ready(field_type) => {
                if matches!(&field_type, StructuralFieldType::Duration)
                    && parts.unit.as_deref() != Some("microsecond")
                {
                    return Err(diagnostic(
                        "invalid_descriptor",
                        pointer(&field_path, "unit"),
                        "Duration fields require the exact microsecond unit.",
                        context,
                        Some("microsecond".to_owned()),
                        Some(
                            if parts.unit.is_some() {
                                "string"
                            } else {
                                "missing"
                            }
                            .to_owned(),
                        ),
                    ));
                }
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
    descriptor_format: DescriptorFormat,
    inline_depth: usize,
) -> Result<TypeAtom<'a>, StructuralIrError> {
    let item = object(
        value,
        path,
        &[
            "kind",
            "name",
            "target",
            "fields",
            "constraints",
            "open",
            "members",
        ],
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
            let scalar_fields = object(
                value,
                path,
                &["kind", "name", "constraints"],
                &["kind", "name"],
                context,
            )?;
            let scalar_raw = text(
                scalar_fields.get("name").expect("required scalar name"),
                &pointer(path, "name"),
                context,
            )?;
            if let Some(scalar) = ScalarName::parse(scalar_raw) {
                if scalar_fields.contains_key("constraints") {
                    return Err(diagnostic(
                        "invalid_descriptor",
                        pointer(path, "constraints"),
                        "legacy scalar descriptors do not accept v2 constraint metadata.",
                        context,
                        Some("no constraints property".to_owned()),
                        Some("present".to_owned()),
                    ));
                }
                return Ok(TypeAtom::Ready(StructuralFieldType::Scalar(scalar)));
            }
            let typed = if descriptor_format == DescriptorFormat::V2 {
                parse_typed_scalar(scalar_raw, scalar_fields.get("constraints"), path, context)?
            } else {
                return Err(diagnostic(
                    "invalid_descriptor",
                    "/descriptorFormat",
                    "typed scalar metadata requires descriptorFormat /2.",
                    context,
                    Some(super::structural_types::DESCRIPTOR_IR_FORMAT_V2.to_owned()),
                    Some(descriptor_format.as_str().to_owned()),
                ));
            };
            Ok(TypeAtom::Ready(typed))
        }
        "enum" => {
            if descriptor_format != DescriptorFormat::V2 {
                return Err(diagnostic(
                    "invalid_descriptor",
                    "/descriptorFormat",
                    "enum descriptors require descriptorFormat /2.",
                    context,
                    Some(super::structural_types::DESCRIPTOR_IR_FORMAT_V2.to_owned()),
                    Some(descriptor_format.as_str().to_owned()),
                ));
            }
            let enum_fields =
                descriptor_record(value, path, &["kind", "open", "members"], context)?;
            let open =
                descriptor_boolean(enum_fields.get("open"), &pointer(path, "open"), context)?;
            let members_path = pointer(path, "members");
            let raw_members = enum_fields
                .get("members")
                .expect("required enum members")
                .as_array()
                .ok_or_else(|| {
                    diagnostic(
                        "invalid_descriptor",
                        &members_path,
                        "enum members must be an array.",
                        context,
                        Some("array".to_owned()),
                        Some("non-array".to_owned()),
                    )
                })?;
            let mut members = Vec::with_capacity(raw_members.len());
            let mut seen = HashSet::with_capacity(raw_members.len());
            for (index, raw_member) in raw_members.iter().enumerate() {
                let member = raw_member.as_str().ok_or_else(|| {
                    diagnostic(
                        "invalid_descriptor",
                        pointer(&members_path, index),
                        "enum member token must be a string.",
                        context,
                        Some("string".to_owned()),
                        Some(json_type(raw_member).to_owned()),
                    )
                })?;
                if !seen.insert(member.to_owned()) {
                    return Err(diagnostic(
                        "invalid_descriptor",
                        pointer(&members_path, index),
                        "enum member tokens must be unique.",
                        context,
                        Some("unique member token".to_owned()),
                        Some("string".to_owned()),
                    ));
                }
                members.push(member.to_owned());
            }
            Ok(TypeAtom::Ready(StructuralFieldType::Enum { open, members }))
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
            "field type kind is not defined by the selected descriptor profile.",
            context,
            Some("scalar, enum, valueRef, or inlineValue".to_owned()),
            Some("string".to_owned()),
        )),
    }
}
fn parse_typed_scalar(
    name: &str,
    constraints: Option<&Value>,
    path: &str,
    context: Context<'_>,
) -> Result<StructuralFieldType, StructuralIrError> {
    match name {
        "int64" => {
            if constraints.is_some() {
                return Err(diagnostic(
                    "invalid_descriptor",
                    pointer(path, "constraints"),
                    "Int64 has no per-field constraint object.",
                    context,
                    Some("no constraints property".to_owned()),
                    Some("present".to_owned()),
                ));
            }
            Ok(StructuralFieldType::Int64)
        }
        "decimal" => {
            let empty = Value::Object(Map::new());
            let record = descriptor_record(
                constraints.unwrap_or(&empty),
                &pointer(path, "constraints"),
                &["precision", "scale"],
                context,
            )?;
            let precision = descriptor_integer(
                record.get("precision"),
                &pointer(&pointer(path, "constraints"), "precision"),
                context,
                1,
                38,
            )?;
            let scale = descriptor_integer(
                record.get("scale"),
                &pointer(&pointer(path, "constraints"), "scale"),
                context,
                0,
                38,
            )?;
            Ok(StructuralFieldType::Decimal { precision, scale })
        }
        "money" => {
            let empty = Value::Object(Map::new());
            let record = descriptor_record(
                constraints.unwrap_or(&empty),
                &pointer(path, "constraints"),
                &["currency", "minor_unit_scale"],
                context,
            )?;
            let currency_path = pointer(&pointer(path, "constraints"), "currency");
            let currency = record
                .get("currency")
                .and_then(Value::as_str)
                .ok_or_else(|| {
                    diagnostic(
                        "invalid_descriptor",
                        &currency_path,
                        "Money currency must be a string.",
                        context,
                        Some("[A-Z]{3}".to_owned()),
                        Some("non-string".to_owned()),
                    )
                })?;
            if currency.len() != 3
                || !currency
                    .bytes()
                    .all(|character| character.is_ascii_uppercase())
            {
                return Err(diagnostic(
                    "invalid_descriptor",
                    &currency_path,
                    "Money currency must be three uppercase ASCII letters.",
                    context,
                    Some("[A-Z]{3}".to_owned()),
                    Some("string".to_owned()),
                ));
            }
            let minor_unit_scale = descriptor_integer(
                record.get("minor_unit_scale"),
                &pointer(&pointer(path, "constraints"), "minor_unit_scale"),
                context,
                0,
                38,
            )?;
            Ok(StructuralFieldType::Money {
                currency: currency.to_owned(),
                minor_unit_scale,
            })
        }
        "date" => no_constraints(constraints, path, context, StructuralFieldType::Date),
        "instant" => no_constraints(constraints, path, context, StructuralFieldType::Instant),
        "duration" => no_constraints(constraints, path, context, StructuralFieldType::Duration),
        _ => Err(diagnostic(
            "unsupported_fact",
            pointer(path, "name"),
            "the field scalar has no faithful representation in descriptor v2.",
            context,
            Some("int64, decimal, money, date, instant, or duration".to_owned()),
            Some("string".to_owned()),
        )),
    }
}

fn no_constraints(
    constraints: Option<&Value>,
    path: &str,
    context: Context<'_>,
    field_type: StructuralFieldType,
) -> Result<StructuralFieldType, StructuralIrError> {
    if constraints.is_some() {
        return Err(diagnostic(
            "invalid_descriptor",
            pointer(path, "constraints"),
            "this scalar uses fixed profile constraints.",
            context,
            Some("no constraints property".to_owned()),
            Some("present".to_owned()),
        ));
    }
    Ok(field_type)
}

fn descriptor_record<'a>(
    value: &'a Value,
    path: &str,
    required: &[&str],
    context: Context<'_>,
) -> Result<&'a Map<String, Value>, StructuralIrError> {
    let record = value.as_object().ok_or_else(|| {
        diagnostic(
            "invalid_descriptor",
            path,
            "required descriptor metadata must be an object.",
            context,
            Some("object".to_owned()),
            Some(json_type(value).to_owned()),
        )
    })?;
    for property in record.keys() {
        if !required.contains(&property.as_str()) {
            return Err(diagnostic(
                "invalid_descriptor",
                pointer(path, property),
                "descriptor metadata contains an unknown property.",
                context,
                Some(required.join(", ")),
                Some("string".to_owned()),
            ));
        }
    }
    for property in required {
        if !record.contains_key(*property) {
            return Err(diagnostic(
                "invalid_descriptor",
                pointer(path, property),
                "required descriptor metadata is missing.",
                context,
                Some("present property".to_owned()),
                Some("missing".to_owned()),
            ));
        }
    }
    Ok(record)
}

fn descriptor_integer(
    value: Option<&Value>,
    path: &str,
    context: Context<'_>,
    minimum: u64,
    maximum: u64,
) -> Result<u8, StructuralIrError> {
    let number = value.and_then(Value::as_u64).ok_or_else(|| {
        diagnostic(
            "invalid_descriptor",
            path,
            "descriptor constraint must be an integer.",
            context,
            Some(format!("{minimum}..={maximum}")),
            Some(value.map_or("missing", json_type).to_owned()),
        )
    })?;
    if !(minimum..=maximum).contains(&number) {
        return Err(diagnostic(
            "invalid_descriptor",
            path,
            "descriptor constraint is outside its supported exact range.",
            context,
            Some(format!("{minimum}..={maximum}")),
            Some("number".to_owned()),
        ));
    }
    Ok(number as u8)
}

fn descriptor_boolean(
    value: Option<&Value>,
    path: &str,
    context: Context<'_>,
) -> Result<bool, StructuralIrError> {
    value.and_then(Value::as_bool).ok_or_else(|| {
        diagnostic(
            "invalid_descriptor",
            path,
            "descriptor presence metadata must be boolean and explicitly present.",
            context,
            Some("boolean".to_owned()),
            Some(value.map_or("missing", json_type).to_owned()),
        )
    })
}
