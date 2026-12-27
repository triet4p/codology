use super::structural_types::{StructuralKey, StructuralKind, StructuralReference};
use serde_json::{Map, Value};
use std::fmt;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StructuralIrError {
    pub code: String,
    pub path: String,
    pub identity: Option<String>,
    pub version: Option<String>,
    pub kind: Option<String>,
    pub owner: Option<StructuralKey>,
    pub expected: Option<String>,
    pub actual: Option<String>,
    pub message: String,
}

impl StructuralIrError {
    pub(super) fn new(
        code: impl Into<String>,
        path: impl Into<String>,
        message: impl Into<String>,
        identity: Option<String>,
        version: Option<String>,
        kind: Option<String>,
        owner: Option<StructuralKey>,
        expected: Option<String>,
        actual: Option<String>,
    ) -> Self {
        Self {
            code: code.into(),
            path: path.into(),
            identity,
            version,
            kind,
            owner,
            expected,
            actual,
            message: message.into(),
        }
    }
}

impl fmt::Display for StructuralIrError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            formatter,
            "{} at JSON Pointer {:?}: {}",
            self.code, self.path, self.message
        )?;
        if let Some(identity) = &self.identity {
            write!(formatter, " (identity {identity:?}")?;
            if let Some(version) = &self.version {
                write!(formatter, "@{version}")?;
            }
            if let Some(kind) = &self.kind {
                write!(formatter, ", kind {kind:?}")?;
            }
            if let Some(owner) = &self.owner {
                write!(formatter, ", owner {}@{}", owner.identity, owner.version)?;
            }
            write!(formatter, ")")?;
        }
        if self.expected.is_some() || self.actual.is_some() {
            write!(
                formatter,
                "; expected {}, got {}",
                self.expected.as_deref().unwrap_or("unspecified"),
                self.actual.as_deref().unwrap_or("unspecified")
            )?;
        }
        Ok(())
    }
}

impl std::error::Error for StructuralIrError {}

#[derive(Clone, Copy, Default)]
pub(super) struct Context<'a> {
    pub identity: Option<&'a str>,
    pub version: Option<&'a str>,
    pub kind: Option<&'a str>,
    pub owner: Option<&'a StructuralKey>,
}

impl<'a> Context<'a> {
    pub(super) fn definition(
        identity: &'a str,
        version: &'a str,
        kind: &'a str,
        owner: &'a StructuralKey,
    ) -> Self {
        Self {
            identity: Some(identity),
            version: Some(version),
            kind: Some(kind),
            owner: Some(owner),
        }
    }

    pub(super) fn module(identity: &'a str, version: &'a str) -> Self {
        Self {
            identity: Some(identity),
            version: Some(version),
            kind: Some("Module"),
            owner: None,
        }
    }
}

pub(super) fn diagnostic(
    code: &str,
    path: impl AsRef<str>,
    message: impl Into<String>,
    context: Context<'_>,
    expected: Option<String>,
    actual: Option<String>,
) -> StructuralIrError {
    StructuralIrError::new(
        code,
        path.as_ref().to_owned(),
        message,
        context.identity.map(str::to_owned),
        context.version.map(str::to_owned),
        context.kind.map(str::to_owned),
        context.owner.cloned(),
        expected,
        actual,
    )
}

pub(super) fn pointer(path: &str, part: impl ToString) -> String {
    let escaped = part.to_string().replace('~', "~0").replace('/', "~1");
    format!("{path}/{escaped}")
}

pub(super) fn object<'a>(
    value: &'a Value,
    path: &str,
    allowed: &[&str],
    required: &[&str],
    context: Context<'_>,
) -> Result<&'a Map<String, Value>, StructuralIrError> {
    let Some(item) = value.as_object() else {
        return Err(diagnostic(
            "invalid_document",
            path,
            "structural record must be a JSON object.",
            context,
            Some("object".to_owned()),
            Some(json_type(value).to_owned()),
        ));
    };
    if let Some(key) = item.keys().find(|key| !allowed.contains(&key.as_str())) {
        return Err(diagnostic(
            "invalid_document",
            pointer(path, key),
            "unknown core properties are not allowed.",
            context,
            Some(allowed.join(", ")),
            Some(key.clone()),
        ));
    }
    if let Some(key) = required
        .iter()
        .copied()
        .filter(|key| !item.contains_key(*key))
        .min()
    {
        return Err(diagnostic(
            "invalid_document",
            pointer(path, key),
            "required structural property is missing.",
            context,
            Some("present property".to_owned()),
            Some("missing".to_owned()),
        ));
    }
    Ok(item)
}

pub(super) fn array<'a>(
    value: &'a Value,
    path: &str,
    context: Context<'_>,
) -> Result<&'a [Value], StructuralIrError> {
    value.as_array().map(Vec::as_slice).ok_or_else(|| {
        diagnostic(
            "invalid_document",
            path,
            "structural collection must be a JSON array.",
            context,
            Some("array".to_owned()),
            Some(json_type(value).to_owned()),
        )
    })
}

pub(super) fn text<'a>(
    value: &'a Value,
    path: &str,
    context: Context<'_>,
) -> Result<&'a str, StructuralIrError> {
    value
        .as_str()
        .filter(|value| !value.trim().is_empty())
        .ok_or_else(|| {
            diagnostic(
                "invalid_document",
                path,
                "structural string must be non-empty.",
                context,
                Some("non-empty string".to_owned()),
                Some(if value.is_string() {
                    value.as_str().unwrap_or_default().to_owned()
                } else {
                    json_type(value).to_owned()
                }),
            )
        })
}

pub(super) fn boolean(
    value: &Value,
    path: &str,
    context: Context<'_>,
) -> Result<bool, StructuralIrError> {
    value.as_bool().ok_or_else(|| {
        diagnostic(
            "invalid_document",
            path,
            "structural presence metadata must be a boolean.",
            context,
            Some("boolean".to_owned()),
            Some(json_type(value).to_owned()),
        )
    })
}

pub(super) fn optional_bool(
    item: &Map<String, Value>,
    key: &str,
    path: &str,
    context: Context<'_>,
) -> Result<Option<bool>, StructuralIrError> {
    item.get(key)
        .map(|value| boolean(value, &pointer(path, key), context))
        .transpose()
}

pub(super) fn key(
    value: &Value,
    path: &str,
    context: Context<'_>,
) -> Result<StructuralKey, StructuralIrError> {
    let item = object(
        value,
        path,
        &["identity", "version"],
        &["identity", "version"],
        context,
    )?;
    Ok(StructuralKey::new(
        text(
            item.get("identity").expect("required key identity"),
            &pointer(path, "identity"),
            context,
        )?,
        text(
            item.get("version").expect("required key version"),
            &pointer(path, "version"),
            context,
        )?,
    ))
}

pub(super) fn reference(
    value: &Value,
    path: &str,
    context: Context<'_>,
    expected_kind: Option<StructuralKind>,
) -> Result<StructuralReference, StructuralIrError> {
    let item = object(
        value,
        path,
        &["kind", "identity", "version"],
        &["kind", "identity", "version"],
        context,
    )?;
    let kind_path = pointer(path, "kind");
    let raw_kind = text(
        item.get("kind").expect("required reference kind"),
        &kind_path,
        context,
    )?;
    let Some(kind) = StructuralKind::parse(raw_kind) else {
        return Err(diagnostic(
            "invalid_document",
            kind_path,
            "reference kind is not a structural definition kind.",
            context,
            Some("ObjectType, Value, Interface, or Composition".to_owned()),
            Some(raw_kind.to_owned()),
        ));
    };
    if let Some(expected) = expected_kind.filter(|expected| *expected != kind) {
        return Err(diagnostic(
            "wrong_kind",
            kind_path,
            "reference kind is not permitted for this edge.",
            Context {
                identity: context.identity,
                version: context.version,
                kind: Some(kind.as_str()),
                owner: context.owner,
            },
            Some(expected.as_str().to_owned()),
            Some(kind.as_str().to_owned()),
        ));
    }
    Ok(StructuralReference {
        kind,
        identity: text(
            item.get("identity").expect("required reference identity"),
            &pointer(path, "identity"),
            context,
        )?
        .to_owned(),
        version: text(
            item.get("version").expect("required reference version"),
            &pointer(path, "version"),
            context,
        )?
        .to_owned(),
    })
}

pub(super) fn definition_identity(
    item: &Map<String, Value>,
    path: &str,
    expected_kind: StructuralKind,
) -> Result<(String, String), StructuralIrError> {
    let identity = text(
        item.get("identity").expect("required definition identity"),
        &pointer(path, "identity"),
        Context::default(),
    )?
    .to_owned();
    let version = text(
        item.get("version").expect("required definition version"),
        &pointer(path, "version"),
        Context {
            identity: Some(&identity),
            ..Context::default()
        },
    )?
    .to_owned();
    let kind_value = item.get("kind").expect("required definition kind");
    let kind_path = pointer(path, "kind");
    let actual = kind_value.as_str();
    if actual != Some(expected_kind.as_str()) {
        return Err(diagnostic(
            "wrong_kind",
            kind_path,
            "definition kind does not match its structural collection.",
            Context {
                identity: Some(&identity),
                version: Some(&version),
                kind: actual,
                owner: None,
            },
            Some(expected_kind.as_str().to_owned()),
            Some(actual.map_or_else(|| json_type(kind_value).to_owned(), str::to_owned)),
        ));
    }
    Ok((identity, version))
}

pub(super) fn json_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}
