use super::structural_common::{diagnostic, pointer, Context, StructuralIrError};
use serde_json::{Map, Value};

pub(super) fn object_record<'a>(
    raw: &'a Value,
    path: &str,
    fields: &[&str],
    context: Context<'_>,
    description: &str,
) -> Result<&'a Map<String, Value>, StructuralIrError> {
    let Some(item) = raw.as_object() else {
        return Err(diagnostic(
            "invalid_behavior_document",
            path,
            format!("{description} must be an object."),
            context,
            Some("object".to_owned()),
            Some(python_type_name(raw).to_owned()),
        ));
    };
    if let Some(unknown) = item.keys().find(|key| !fields.contains(&key.as_str())) {
        return Err(diagnostic(
            "unknown_behavior_field",
            pointer(path, unknown),
            format!("unknown property in {description}."),
            context,
            Some(fields.join(", ")),
            Some(unknown.clone()),
        ));
    }
    if let Some(missing) = fields
        .iter()
        .copied()
        .filter(|field| !item.contains_key(*field))
        .min()
    {
        return Err(diagnostic(
            "missing_behavior_field",
            pointer(path, missing),
            format!("required property is missing from {description}."),
            context,
            Some("present property".to_owned()),
            Some("missing".to_owned()),
        ));
    }
    Ok(item)
}

pub(super) fn array<'a>(
    raw: &'a Value,
    path: &str,
    description: &str,
    context: Context<'_>,
) -> Result<&'a [Value], StructuralIrError> {
    raw.as_array().map(Vec::as_slice).ok_or_else(|| {
        diagnostic(
            "invalid_behavior_document",
            path,
            format!("{description} must be an array."),
            context,
            Some("array".to_owned()),
            Some(python_type_name(raw).to_owned()),
        )
    })
}

pub(super) fn behavior_string(
    raw: &Value,
    path: &str,
    context: Context<'_>,
) -> Result<String, StructuralIrError> {
    raw.as_str()
        .filter(|value| !value.trim().is_empty())
        .map(str::to_owned)
        .ok_or_else(|| {
            diagnostic(
                "invalid_behavior_value",
                path,
                "behavior strings must be non-empty.",
                context,
                Some("non-empty string".to_owned()),
                Some(value_description(raw)),
            )
        })
}

pub(super) fn invalid_value(
    message: &str,
    path: &str,
    expected: impl Into<String>,
    actual: impl Into<String>,
    context: Context<'_>,
) -> StructuralIrError {
    diagnostic(
        "invalid_behavior_value",
        path,
        message,
        context,
        Some(expected.into()),
        Some(actual.into()),
    )
}

fn python_type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

pub(super) fn value_description(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => "None".to_owned(),
        other => other.to_string(),
    }
}
