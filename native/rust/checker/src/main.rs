//! Standalone native checker: read checked structural IR and one wire payload,
//! emit a value-free machine-readable verdict on stdout, and exit with a
//! four-class status code. No Python runtime or generated JSON Schema is used.

mod result;

use codology_ir::{
    canonical_wire_bytes, codec_definition_from_structural, decode_payload_str, encode_payload,
    BehaviorIrDocument, CodecKeyShape, CodecScalarType, StructuralIrDocument, StructuralKey,
};
use result::{safe_identity_token, CheckResult, Diagnostic};
use std::collections::BTreeMap;
use std::ffi::OsString;
use std::fs;
use std::path::PathBuf;
use std::process::ExitCode;

const BEHAVIOR_PREFIX: &str = "org.codology.behavior/";

struct Arguments {
    ir: PathBuf,
    definition: String,
    payload: PathBuf,
}

fn main() -> ExitCode {
    let result = run();
    println!("{}", result.to_json());
    ExitCode::from(result.exit_code)
}

fn run() -> CheckResult {
    let arguments = match parse_arguments(std::env::args_os().skip(1)) {
        Ok(arguments) => arguments,
        Err(()) => {
            return CheckResult::failure(
                "cannot_complete",
                Diagnostic::usage(),
                BTreeMap::new(),
            )
        }
    };
    let ir_bytes = match fs::read(&arguments.ir) {
        Ok(bytes) => bytes,
        Err(_) => {
            return CheckResult::failure(
                "cannot_complete",
                Diagnostic::input("/ir"),
                BTreeMap::new(),
            )
        }
    };
    let payload_bytes = match fs::read(&arguments.payload) {
        Ok(bytes) => bytes,
        Err(_) => {
            return CheckResult::failure(
                "cannot_complete",
                Diagnostic::input("/payload"),
                BTreeMap::new(),
            )
        }
    };
    let document = match load_ir(&ir_bytes) {
        Ok(document) => document,
        Err(diagnostic) => {
            return CheckResult::failure("invalid_ir", diagnostic, BTreeMap::new())
        }
    };
    let (identity, version) = match arguments.definition.rsplit_once('@') {
        Some((identity, version)) if !identity.trim().is_empty() && !version.trim().is_empty() => {
            (identity.trim(), version.trim())
        }
        _ => {
            return CheckResult::failure(
                "invalid_definition",
                Diagnostic::definition(
                    "invalid_definition",
                    "definition must be formatted as identity@version",
                    "identity@version",
                    "str",
                ),
                BTreeMap::new(),
            )
        }
    };
    let selected = match document.lookup(identity, version) {
        Some(selected) => selected,
        None => {
            return CheckResult::failure(
                "invalid_definition",
                Diagnostic::definition(
                    "missing_definition",
                    "selected definition is absent from the checked IR",
                    "exact identity@version in checked IR",
                    "missing",
                ),
                BTreeMap::new(),
            )
        }
    };
    if matches!(
        selected,
        codology_ir::StructuralDefinitionRef::Composition(_)
    ) {
        return CheckResult::failure(
            "invalid_definition",
            Diagnostic::definition(
                "unsupported_definition_kind",
                "selected definition has no instance payload fields",
                "ObjectType, Value or Interface",
                "Composition",
            ),
            BTreeMap::new(),
        );
    }
    let mut label = BTreeMap::new();
    label.insert("identity".to_owned(), safe_identity_token(Some(identity)));
    label.insert("version".to_owned(), safe_identity_token(Some(version)));

    let key_shapes: BTreeMap<StructuralKey, CodecKeyShape> = document
        .object_types()
        .iter()
        .filter(|item| item.key_type.is_some())
        .map(|item| {
            (
                StructuralKey {
                    identity: item.identity.clone(),
                    version: item.version.clone(),
                },
                CodecKeyShape::Scalar(CodecScalarType::Str),
            )
        })
        .collect();
    let codec_definition =
        match codec_definition_from_structural(selected, Some(&document), &key_shapes) {
            Ok(codec_definition) => codec_definition,
            Err(error) => {
                return CheckResult::failure(
                    "invalid_definition",
                    Diagnostic::reader(&error, "definition"),
                    label,
                )
            }
        };
    let text = match std::str::from_utf8(&payload_bytes) {
        Ok(text) => text,
        Err(_) => {
            return CheckResult::failure(
                "payload_invalid",
                Diagnostic::invalid_payload_json(),
                label,
            )
        }
    };
    let native = match decode_payload_str(text, &codec_definition) {
        Ok(native) => native,
        Err(error) => {
            return CheckResult::failure(
                "payload_invalid",
                Diagnostic::reader(&error, "payload"),
                label,
            )
        }
    };
    let wire = match encode_payload(&native, &codec_definition) {
        Ok(wire) => wire,
        Err(error) => {
            return CheckResult::failure(
                "payload_invalid",
                Diagnostic::reader(&error, "payload"),
                label,
            )
        }
    };
    // Canonical encoding enforces the round-trip/output-order guarantee; the
    // payload bytes are deliberately never emitted.
    let _canonical = canonical_wire_bytes(&wire);
    CheckResult::valid(label)
}

fn load_ir(bytes: &[u8]) -> Result<StructuralIrDocument, Diagnostic> {
    let document = StructuralIrDocument::load_bytes(bytes).map_err(|error| Diagnostic::ir(&error))?;
    let text = std::str::from_utf8(bytes).expect("strict IR reader validated UTF-8");
    if let Ok(root) = serde_json::from_str::<serde_json::Value>(text) {
        let has_behavior = root
            .get("extensions")
            .and_then(serde_json::Value::as_object)
            .is_some_and(|extensions| {
                extensions.keys().any(|key| key.starts_with(BEHAVIOR_PREFIX))
            });
        if has_behavior {
            BehaviorIrDocument::load_str(text).map_err(|error| Diagnostic::ir(&error))?;
        }
    }
    Ok(document)
}

fn parse_arguments(arguments: impl Iterator<Item = OsString>) -> Result<Arguments, ()> {
    let mut ir: Option<PathBuf> = None;
    let mut definition: Option<String> = None;
    let mut payload: Option<PathBuf> = None;
    let mut values = arguments;
    while let Some(argument) = values.next() {
        let (flag, inline_value) = match argument.to_str() {
            Some(raw) => match raw.split_once('=') {
                Some((flag, value)) if flag.starts_with("--") => (flag.to_owned(), Some(value.to_owned())),
                _ => (raw.to_owned(), None),
            },
            None => return Err(()),
        };
        let value = match inline_value {
            Some(value) => value,
            None => values
                .next()
                .and_then(|value| value.into_string().ok())
                .ok_or(())?,
        };
        if value.is_empty() {
            return Err(());
        }
        match flag.as_str() {
            "--ir" if ir.is_none() => ir = Some(PathBuf::from(value)),
            "--payload" if payload.is_none() => payload = Some(PathBuf::from(value)),
            "--definition" if definition.is_none() => definition = Some(value),
            _ => return Err(()),
        }
    }
    Ok(Arguments {
        ir: ir.ok_or(())?,
        definition: definition.ok_or(())?,
        payload: payload.ok_or(())?,
    })
}
