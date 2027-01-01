//! Value-free, machine-readable checker results and diagnostic redaction.

use codology_ir::StructuralIrError;
use serde::Serialize;
use std::collections::BTreeMap;

pub const IR_FORMAT_V2: &str = "codology.ir.minimal/2";
const CODEC_SOURCE: &str = "codology_ir";

const MESSAGE_IR: &str = "checked IR rejected before payload evaluation";
const MESSAGE_CODEC: &str = "portable descriptor or payload rejected by the exact codec";
const MESSAGE_INPUT: &str = "required input could not be completed";

const SAFE_ACTUALS: &[&str] = &[
    "missing",
    "null",
    "UNDEFINED",
    "mismatch",
    "empty input",
    "trailing content",
    "end of input",
    "too many digits",
    "money value",
    "invalid_json",
    "str",
    "int",
    "float",
    "bool",
    "dict",
    "list",
    "tuple",
    "bytes",
    "NoneType",
    "object",
    "array",
    "string",
    "boolean",
    "number",
    "integer",
];

const CANONICAL_IR_SEGMENTS: &[&str] = &[
    "irFormat",
    "descriptorFormat",
    "modules",
    "objectTypes",
    "values",
    "interfaces",
    "compositions",
    "extensions",
    "definition",
    "wireFormat",
    "org.codology.behavior~11",
    "org.codology.behavior~12",
    "actions",
    "approval",
    "behaviorExports",
    "calls",
    "cardinality",
    "commitRequirement",
    "constraints",
    "contract",
    "currency",
    "dedupKey",
    "dependency",
    "effects",
    "exports",
    "fields",
    "format",
    "functions",
    "identity",
    "implements",
    "key",
    "keyType",
    "kind",
    "left",
    "links",
    "maxExclusive",
    "maxInclusive",
    "members",
    "minExclusive",
    "minInclusive",
    "minor_unit_scale",
    "name",
    "navigable",
    "nullable",
    "open",
    "op",
    "operand",
    "operator",
    "owner",
    "parameter",
    "params",
    "parts",
    "path",
    "payload",
    "permission",
    "precision",
    "scale",
    "reads",
    "required",
    "result",
    "right",
    "role",
    "selfApproval",
    "target",
    "type",
    "unit",
    "value",
    "version",
    "visibility",
    "when",
    "writes",
];

#[derive(Clone, Debug, Serialize)]
pub struct CheckResult {
    pub canonical: Option<String>,
    pub definition: BTreeMap<String, String>,
    pub diagnostic: Option<Diagnostic>,
    pub exit_code: u8,
    pub ok: bool,
    pub status: &'static str,
}

#[derive(Clone, Debug, Serialize)]
pub struct Diagnostic {
    pub actual: String,
    pub code: String,
    pub details: BTreeMap<String, String>,
    pub expected: String,
    pub message: &'static str,
    pub path: String,
    pub source: Option<&'static str>,
    pub stage: &'static str,
}

impl CheckResult {
    pub fn valid(definition: BTreeMap<String, String>) -> Self {
        Self {
            canonical: None,
            definition,
            diagnostic: None,
            exit_code: 0,
            ok: true,
            status: "valid",
        }
    }

    pub fn failure(
        status: &'static str,
        diagnostic: Diagnostic,
        definition: BTreeMap<String, String>,
    ) -> Self {
        let exit_code = match status {
            "payload_invalid" => 1,
            "invalid_ir" | "invalid_definition" => 2,
            "cannot_complete" => 3,
            _ => 3,
        };
        Self {
            canonical: None,
            definition,
            diagnostic: Some(diagnostic),
            exit_code,
            ok: false,
            status,
        }
    }

    pub fn to_json(&self) -> String {
        // Struct fields and BTreeMap keys are declared/ordered alphabetically.
        serde_json::to_string(self).expect("value-free result is JSON-serializable")
    }
}

impl Diagnostic {
    fn new(
        code: &str,
        message: &'static str,
        path: impl Into<String>,
        expected: impl Into<String>,
        actual: impl Into<String>,
        stage: &'static str,
        source: Option<&'static str>,
    ) -> Self {
        Self {
            actual: actual.into(),
            code: safe_code(code),
            details: BTreeMap::new(),
            expected: expected.into(),
            message,
            path: path.into(),
            source,
            stage,
        }
    }

    pub fn ir(error: &StructuralIrError) -> Self {
        let code = if error.code == "unsupported_ir_format" {
            "unsupported_ir_version"
        } else {
            "invalid_ir"
        };
        let expected = if code == "unsupported_ir_version" {
            IR_FORMAT_V2.to_owned()
        } else {
            safe_token(error.expected.as_deref())
        };
        let mut details = BTreeMap::new();
        details.insert("reader_code".to_owned(), safe_code(&error.code));
        let mut diagnostic = Self::new(
            code,
            MESSAGE_IR,
            safe_ir_path(&error.path),
            expected,
            safe_actual_token(error.actual.as_deref()),
            "ir",
            Some(CODEC_SOURCE),
        );
        diagnostic.details = details;
        diagnostic
    }

    pub fn reader(error: &StructuralIrError, stage: &'static str) -> Self {
        let path = if stage == "payload" {
            safe_path(&error.path)
        } else {
            safe_ir_path(&error.path)
        };
        let expected = match error.code.as_str() {
            "wrong_definition" | "wrong_ref_identity" | "wrong_ref_version" => {
                safe_identity_token(error.expected.as_deref())
            }
            _ => safe_token(error.expected.as_deref()),
        };
        Self::new(
            &error.code,
            MESSAGE_CODEC,
            path,
            expected,
            safe_actual_token(error.actual.as_deref()),
            stage,
            Some(CODEC_SOURCE),
        )
    }

    pub fn definition(code: &str, message: &'static str, expected: &str, actual: &str) -> Self {
        Self::new(
            code,
            message,
            "/definition".to_owned(),
            expected.to_owned(),
            safe_actual_token(Some(actual)),
            "definition",
            None,
        )
    }

    pub fn input(path: &'static str) -> Self {
        Self::new(
            "input_read_failed",
            MESSAGE_INPUT,
            path.to_owned(),
            "readable input file",
            "missing",
            "input",
            None,
        )
    }

    pub fn invalid_payload_json() -> Self {
        Self::new(
            "invalid_json",
            "payload has no exact portable JSON form",
            String::new(),
            "single JSON value",
            "invalid_json",
            "payload",
            Some(CODEC_SOURCE),
        )
    }

    pub fn usage() -> Self {
        Self::new(
            "invalid_arguments",
            "command line arguments could not be completed",
            String::new(),
            "--ir PATH --definition identity@version --payload PATH".to_owned(),
            "missing".to_owned(),
            "input",
            None,
        )
    }
}

/// Fixed lowercase identifier grammar for echoing validated identity/version metadata.
/// Sentinel-shaped values never pass, so no caller/IR secret can leak via a label.
pub fn safe_identity_token(raw: Option<&str>) -> String {
    match raw {
        Some(value)
            if !value.is_empty()
                && value.len() <= 128
                && value
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'.' | b'_' | b'-' | b'/')) =>
        {
            value.to_owned()
        }
        _ => "redacted-identity".to_owned(),
    }
}

fn safe_code(raw: &str) -> String {
    if !raw.is_empty()
        && raw.len() <= 128
        && raw.as_bytes()[0].is_ascii_lowercase()
        && raw
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    {
        raw.to_owned()
    } else {
        "portable_check_failed".to_owned()
    }
}

fn safe_text(raw: &str) -> bool {
    !raw.is_empty()
        && raw.chars().count() <= 128
        && raw.chars().all(|c| {
            c.is_ascii_alphanumeric()
                || matches!(
                    c,
                    ' ' | '.' | ',' | ':' | '/' | '<' | '>' | '_' | '-' | '{' | '}' | '[' | ']'
                        | '±'
                )
        })
}

fn safe_token(raw: Option<&str>) -> String {
    match raw {
        Some(value) if safe_text(value) => value.to_owned(),
        _ => "str".to_owned(),
    }
}

fn safe_actual_token(raw: Option<&str>) -> String {
    match raw {
        None => "NoneType".to_owned(),
        Some(value) if SAFE_ACTUALS.contains(&value) => (*value).to_owned(),
        _ => "str".to_owned(),
    }
}

fn pointer_segments(raw: &str) -> Option<Vec<&str>> {
    raw.strip_prefix('/').map(|rest| rest.split('/').collect())
}

/// Payload-stage pointer: keep oracle-contractual member names, drop unsafe text.
fn safe_path(raw: &str) -> String {
    let Some(segments) = pointer_segments(raw) else {
        return String::new();
    };
    let emitted: Vec<&str> = segments
        .into_iter()
        .map(|part| {
            if !part.is_empty()
                && part.bytes().all(|b| {
                    b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'~' | b'-')
                })
            {
                part
            } else {
                "redacted-member"
            }
        })
        .collect();
    format!("/{}", emitted.join("/"))
}

/// IR/definition-stage pointer: only canonical IR grammar segments survive.
fn safe_ir_path(raw: &str) -> String {
    let Some(segments) = pointer_segments(raw) else {
        return String::new();
    };
    let emitted: Vec<&str> = segments
        .into_iter()
        .map(|part| {
            if CANONICAL_IR_SEGMENTS.contains(&part) || is_index(part) {
                part
            } else {
                "redacted-member"
            }
        })
        .collect();
    format!("/{}", emitted.join("/"))
}

fn is_index(part: &str) -> bool {
    !part.is_empty()
        && part.bytes().all(|b| b.is_ascii_digit())
        && (part == "0" || !part.starts_with('0'))
}
