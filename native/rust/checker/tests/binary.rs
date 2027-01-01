//! End-to-end integration tests spawning the compiled standalone checker binary.

use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

const SECRET: &str = "SECRET_EXPECTED_9F3A";
const DEFINITION: &str = "domain.product@1.0.0";
static NEXT_ID: AtomicU64 = AtomicU64::new(0);

struct TestDir {
    path: PathBuf,
}

impl TestDir {
    fn new() -> Self {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../target")
            .join(format!(
                "checker-it-{}-{}",
                std::process::id(),
                NEXT_ID.fetch_add(1, Ordering::Relaxed)
            ));
        fs::create_dir_all(&root).expect("create workspace test scratch directory");
        Self { path: root }
    }

    fn write(&self, name: &str, content: &str) -> PathBuf {
        let path = self.path.join(name);
        fs::write(&path, content).expect("write fixture");
        path
    }
}

impl Drop for TestDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

fn codec_ir() -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../tests/fixtures/structural-ir-v2-codec.json");
    serde_json::from_slice(&fs::read(path).expect("read codec IR fixture"))
        .expect("parse codec IR fixture")
}

fn base_payload() -> Value {
    json!({
        "wireFormat": "codology.wire.structural/1",
        "identity": "domain.product",
        "version": "1.0.0",
        "fields": {
            "sku": "SKU-1",
            "seq": "1",
            "active_flag": true,
            "unit_price": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"},
            "on_hand": "12.50",
            "status": "active",
            "channel": "web",
            "note": null,
            "backorder_reason": null,
            "type": "box",
            "order-id": "o-1",
            "stock": {
                "reserved": "1.00",
                "backorder": "0.00",
                "updated_at": "2026-01-01T00:00:00Z"
            },
            "dimensions": {"size": "10", "label": {"type": "crate"}},
            "received_on": "2026-01-01",
            "lead_time": {"value": "1000000", "unit": "microsecond"},
            "warehouse": {
                "kind": "ObjectType",
                "identity": "domain.warehouse",
                "version": "1.0.0",
                "key": "WH-01"
            },
            "supplier": {
                "kind": "ObjectType",
                "identity": "domain.supplier",
                "version": "1.0.0",
                "key": "SU-01"
            },
            "backups": []
        }
    })
}

fn compact(value: &Value) -> String {
    serde_json::to_string(value).expect("serialize fixture")
}

fn spawn(arguments: &[&Path]) -> (u8, Value, String) {
    let output = Command::new(env!("CARGO_BIN_EXE_codology-checker"))
        .args(arguments)
        .output()
        .expect("spawn standalone checker binary");
    let body = String::from_utf8(output.stdout.clone()).expect("stdout is UTF-8 JSON");
    let parsed: Value = serde_json::from_str(&body).expect("stdout is one JSON result");
    let code = u8::try_from(output.status.code().expect("process exited with a code"))
        .expect("exit code fits u8");
    (code, parsed, String::from_utf8_lossy(&output.stderr).into_owned())
}

fn run(ir: &Path, definition: &str, payload: &Path) -> (u8, Value, String) {
    let definition = definition.to_owned();
    spawn(&[Path::new("--ir"), ir, Path::new("--definition"), Path::new(&definition), Path::new("--payload"), payload])
}

fn diagnostic(result: &Value) -> &Value {
    result.get("diagnostic").expect("diagnostic field")
}

fn assert_secret_absent(result: &Value, stderr: &str) {
    let combined = format!("{result}{stderr}");
    assert!(
        !combined.contains(SECRET),
        "diagnostic leaked secret sentinel: {combined}"
    );
}

#[test]
fn valid_payload_returns_metadata_without_echoing_payload() {
    let dir = TestDir::new();
    let ir = dir.write("ir.json", &compact(&codec_ir()));
    let payload = dir.write("payload.json", &compact(&base_payload()));
    let (code, result, stderr) = run(&ir, DEFINITION, &payload);
    assert_eq!(code, 0);
    assert_eq!(result["ok"], true);
    assert_eq!(result["status"], "valid");
    assert_eq!(result["exit_code"], 0);
    assert_eq!(result["definition"]["identity"], "domain.product");
    assert_eq!(result["definition"]["version"], "1.0.0");
    assert!(result["diagnostic"].is_null());
    assert!(result["canonical"].is_null());
    assert_eq!(stderr, "");
}

#[test]
fn payload_domain_errors_report_exact_pointer_and_expected_domain() {
    let dir = TestDir::new();
    let ir = dir.write("ir.json", &compact(&codec_ir()));
    fn overflow(v: &mut Value) {
        v["fields"]["seq"] = json!("9223372036854775808");
    }
    fn bad_date(v: &mut Value) {
        v["fields"]["received_on"] = json!("2026-02-30");
    }
    fn duplicate(v: &mut Value) {
        v["fields"]["seq"] = json!("1");
    }
    let cases: &[(&str, fn(&mut Value), &str, &str, &str)] = &[
        (
            "int64-overflow",
            overflow,
            "/fields/seq",
            "invalid_value",
            "64-bit integer",
        ),
        (
            "invalid-date",
            bad_date,
            "/fields/received_on",
            "invalid_value",
            "date",
        ),
        (
            "duplicate-member",
            duplicate,
            "/fields/seq",
            "duplicate_json_member",
            "unique member",
        ),
    ];
    for &(name, mutate, path, code, expected_hint) in cases {
        let mut payload = base_payload();
        mutate(&mut payload);
        let body = compact(&payload);
        let path_on_disk = if name == "duplicate-member" {
            dir.write(
                "duplicate.json",
                &body.replace("\"seq\":\"1\",", "\"seq\":\"1\",\"seq\":\"1\","),
            )
        } else {
            dir.write(&format!("{name}.json"), &body)
        };
        let (exit, result, stderr) = run(&ir, DEFINITION, &path_on_disk);
        assert_eq!(exit, 1, "{name}: {result}");
        assert_eq!(result["ok"], false, "{name}");
        assert_eq!(result["status"], "payload_invalid", "{name}");
        assert_eq!(result["exit_code"], 1, "{name}");
        assert_eq!(diagnostic(&result)["path"], path, "{name}");
        assert_eq!(diagnostic(&result)["code"], code, "{name}");
        assert!(
            diagnostic(&result)["expected"]
                .as_str()
                .unwrap_or("")
                .contains(expected_hint),
            "{name}: expected domain missing from {result}"
        );
        assert_eq!(result["definition"]["identity"], "domain.product", "{name}");
        assert!(result["canonical"].is_null(), "{name}");
        assert_eq!(stderr, "", "{name}");
    }
}

#[test]
fn ref_and_envelope_mismatch_errors_report_exact_pointer() {
    let dir = TestDir::new();
    let ir = dir.write("ir.json", &compact(&codec_ir()));
    let cases: &[(&str, fn(&mut Value), &str, &str)] = &[
        (
            "ref-version",
            |v| v["fields"]["warehouse"]["version"] = json!("1.1.0"),
            "/fields/warehouse/version",
            "wrong_ref_version",
        ),
        (
            "ref-kind",
            |v| v["fields"]["warehouse"]["kind"] = json!("Supplier"),
            "/fields/warehouse/kind",
            "wrong_ref_kind",
        ),
        (
            "ref-identity",
            |v| v["fields"]["warehouse"]["identity"] = json!("domain.other"),
            "/fields/warehouse/identity",
            "wrong_ref_identity",
        ),
        (
            "envelope-identity",
            |v| v["identity"] = json!("domain.other"),
            "/identity",
            "wrong_definition",
        ),
        (
            "envelope-version",
            |v| v["version"] = json!("1.1.0"),
            "/version",
            "wrong_definition",
        ),
    ];
    for (name, mutate, path, code) in cases {
        let mut payload = base_payload();
        mutate(&mut payload);
        let payload_path = dir.write(&format!("{name}.json"), &compact(&payload));
        let (exit, result, _) = run(&ir, DEFINITION, &payload_path);
        assert_eq!(exit, 1, "{name}: {result}");
        assert_eq!(result["status"], "payload_invalid", "{name}");
        assert_eq!(diagnostic(&result)["path"], *path, "{name}");
        assert_eq!(diagnostic(&result)["code"], *code, "{name}");
    }
}

#[test]
fn selection_failures_are_invalid_definition_and_never_valid() {
    let dir = TestDir::new();
    let ir = dir.write("ir.json", &compact(&codec_ir()));
    let payload = dir.write("payload.json", &compact(&base_payload()));
    for (selector, code) in [
        ("domain.product@9.9.9", "missing_definition"),
        ("domain.other@1.0.0", "missing_definition"),
        ("malformed-token", "invalid_definition"),
        ("@1.0.0", "invalid_definition"),
    ] {
        let (exit, result, _) = run(&ir, selector, &payload);
        assert_eq!(exit, 2, "{selector}: {result}");
        assert_eq!(result["status"], "invalid_definition", "{selector}");
        assert_eq!(diagnostic(&result)["code"], code, "{selector}");
        assert_eq!(diagnostic(&result)["path"], "/definition", "{selector}");
        assert_eq!(result["definition"], json!({}), "{selector}");
    }
}

#[test]
fn invalid_and_unsupported_ir_fail_closed() {
    let dir = TestDir::new();
    let payload = dir.write("payload.json", &compact(&base_payload()));

    let mut legacy = codec_ir();
    legacy["irFormat"] = json!("codology.ir.minimal/1");
    let legacy_path = dir.write("legacy.json", &compact(&legacy));
    let (exit, result, _) = run(&legacy_path, DEFINITION, &payload);
    assert_eq!(exit, 2, "{result}");
    assert_eq!(result["status"], "invalid_ir");
    assert_eq!(diagnostic(&result)["code"], "unsupported_ir_version");
    assert_eq!(diagnostic(&result)["path"], "/irFormat");
    assert_eq!(diagnostic(&result)["expected"], "codology.ir.minimal/2");
    assert_eq!(diagnostic(&result)["details"]["reader_code"], "unsupported_ir_format");

    let ir_text = compact(&codec_ir());
    let duplicate_ir = ir_text.replacen(
        "\"irFormat\":",
        "\"irFormat\":\"codology.ir.minimal/2\",\"irFormat\":",
        1,
    );
    let duplicate_path = dir.write("duplicate-ir.json", &duplicate_ir);
    let (exit, result, _) = run(&duplicate_path, DEFINITION, &payload);
    assert_eq!(exit, 2);
    assert_eq!(result["status"], "invalid_ir");
    assert_eq!(diagnostic(&result)["code"], "invalid_ir");
    assert_eq!(diagnostic(&result)["details"]["reader_code"], "invalid_json");
    assert_eq!(diagnostic(&result)["path"], "/irFormat");

    let broken_path = dir.write("broken.json", "{");
    let (exit, result, _) = run(&broken_path, DEFINITION, &payload);
    assert_eq!(exit, 2);
    assert_eq!(result["status"], "invalid_ir");
    assert_eq!(diagnostic(&result)["code"], "invalid_ir");

    let mut foreign = codec_ir();
    foreign["objectTypes"][0]["fields"][0]["type"]["constraints"] = json!({"minInclusive": 3});
    let foreign_path = dir.write("foreign.json", &compact(&foreign));
    let (exit, result, _) = run(&foreign_path, DEFINITION, &payload);
    assert_eq!(exit, 2);
    assert_eq!(result["status"], "invalid_ir");
    assert_eq!(diagnostic(&result)["details"]["reader_code"], "invalid_descriptor");

    let mut unknown_scalar = codec_ir();
    unknown_scalar["objectTypes"][0]["fields"][0]["type"] =
        json!({"kind": "scalar", "name": "bogus"});
    let unknown_path = dir.write("unknown-scalar.json", &compact(&unknown_scalar));
    let (exit, result, _) = run(&unknown_path, DEFINITION, &payload);
    assert_eq!(exit, 2);
    assert_eq!(result["status"], "invalid_ir");
    assert_eq!(diagnostic(&result)["details"]["reader_code"], "unsupported_fact");

    let mut unsupported_scalar = codec_ir();
    unsupported_scalar["objectTypes"][0]["fields"][0]["type"] =
        json!({"kind": "scalar", "name": "bytes"});
    let unsupported_path = dir.write("unsupported-scalar.json", &compact(&unsupported_scalar));
    let (exit, result, _) = run(&unsupported_path, DEFINITION, &payload);
    assert_eq!(exit, 2);
    assert_eq!(result["status"], "invalid_definition");
    assert_eq!(diagnostic(&result)["code"], "unsupported_descriptor");

    let mut behavior = codec_ir();
    behavior["extensions"] = json!({
        "org.codology.behavior/1": {
            "behaviorExports": [], "functions": [], "actions": [], "effects": [],
            "future": [SECRET]
        }
    });
    let behavior_path = dir.write("behavior.json", &compact(&behavior));
    let (exit, result, stderr) = run(&behavior_path, DEFINITION, &payload);
    assert_eq!(exit, 2);
    assert_eq!(result["status"], "invalid_ir");
    assert_eq!(diagnostic(&result)["code"], "invalid_ir");
    assert_eq!(diagnostic(&result)["details"]["reader_code"], "unknown_behavior_field");
    assert_eq!(
        diagnostic(&result)["path"],
        "/extensions/org.codology.behavior~11/redacted-member"
    );
    assert_eq!(diagnostic(&result)["actual"], "str");
    assert_secret_absent(&result, &stderr);
}

#[test]
fn missing_inputs_and_bad_arguments_are_cannot_complete() {
    let dir = TestDir::new();
    let ir = dir.write("ir.json", &compact(&codec_ir()));
    let payload = dir.write("payload.json", &compact(&base_payload()));
    let absent_ir = dir.path.join("absent-ir.json");
    let absent_payload = dir.path.join("absent-payload.json");

    let (exit, result, _) = run(&absent_ir, DEFINITION, &payload);
    assert_eq!(exit, 3);
    assert_eq!(result["status"], "cannot_complete");
    assert_eq!(result["ok"], false);
    assert_eq!(result["exit_code"], 3);
    assert_eq!(diagnostic(&result)["code"], "input_read_failed");
    assert_eq!(diagnostic(&result)["path"], "/ir");
    assert_eq!(result["definition"], json!({}));

    let (exit, result, _) = run(&ir, DEFINITION, &absent_payload);
    assert_eq!(exit, 3);
    assert_eq!(result["status"], "cannot_complete");
    assert_eq!(diagnostic(&result)["code"], "input_read_failed");
    assert_eq!(diagnostic(&result)["path"], "/payload");

    let (exit, result, _) = spawn(&[
        Path::new("--ir"),
        &ir,
        Path::new("--bogus"),
        Path::new(SECRET),
    ]);
    assert_eq!(exit, 3);
    assert_eq!(result["status"], "cannot_complete");
    assert_eq!(diagnostic(&result)["code"], "invalid_arguments");
    assert_eq!(result["definition"], json!({}));
}

#[test]
fn secret_sentinels_are_never_echoed_in_stdout_or_stderr() {
    let dir = TestDir::new();
    let ir = dir.write("ir.json", &compact(&codec_ir()));

    let mut payload = base_payload();
    payload["fields"]["future"] = json!(SECRET);
    let payload_path = dir.write("secret-payload.json", &compact(&payload));
    let (exit, result, stderr) = run(&ir, DEFINITION, &payload_path);
    assert_eq!(exit, 1);
    assert_eq!(diagnostic(&result)["code"], "unknown_field");
    assert_eq!(diagnostic(&result)["path"], "/fields/future");
    assert_secret_absent(&result, &stderr);

    let mut extension_ir = codec_ir();
    extension_ir["extensions"] = json!({
        format!("org.codology.behavior/{SECRET}"): {
            "behaviorExports": [], "functions": [], "actions": [], "effects": []
        }
    });
    let extension_path = dir.write("extension-secret.json", &compact(&extension_ir));
    let (exit, result, stderr) = run(&extension_path, DEFINITION, &payload_path);
    assert_eq!(exit, 2);
    assert_eq!(diagnostic(&result)["path"], "/extensions/redacted-member");
    assert_secret_absent(&result, &stderr);

    let mut owner_ir = codec_ir();
    owner_ir["objectTypes"][0]["owner"]["version"] = json!(SECRET);
    let owner_path = dir.write("owner-secret.json", &compact(&owner_ir));
    let (exit, result, stderr) = run(&owner_path, DEFINITION, &payload_path);
    assert_eq!(exit, 2);
    assert_eq!(diagnostic(&result)["path"], "/modules/0/exports/0");
    assert_secret_absent(&result, &stderr);

    let (exit, result, stderr) = run(&ir, "domain.product@SECRET", &payload_path);
    assert_eq!(exit, 2);
    assert_eq!(diagnostic(&result)["code"], "missing_definition");
    assert_eq!(diagnostic(&result)["path"], "/definition");
    assert_secret_absent(&result, &stderr);

    let mut identity_ir = codec_ir();
    identity_ir["modules"][0]["exports"][0]["identity"] = json!(SECRET);
    identity_ir["objectTypes"][0]["identity"] = json!(SECRET);
    let identity_path = dir.write("identity-secret.json", &compact(&identity_ir));
    let (exit, result, stderr) = run(&identity_path, &format!("{SECRET}@1.0.0"), &payload_path);
    assert_eq!(exit, 1);
    assert_eq!(diagnostic(&result)["code"], "wrong_definition");
    assert_eq!(diagnostic(&result)["expected"], "redacted-identity");
    assert_eq!(result["definition"]["identity"], "redacted-identity");
    assert_secret_absent(&result, &stderr);
}
