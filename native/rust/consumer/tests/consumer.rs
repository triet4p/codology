use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

static TEMP_ID: AtomicUsize = AtomicUsize::new(0);

fn repository_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .map(Path::to_path_buf)
        .unwrap_or_else(|| panic!("consumer manifest directory has no repository root"))
}

fn corpus_path(relative: &str) -> PathBuf {
    repository_root()
        .join("conformance")
        .join("corpus-a")
        .join(relative)
}

fn run(ir: &Path, payload: &Path) -> Output {
    run_with_out(ir, payload, None)
}

fn run_with_out(ir: &Path, payload: &Path, out: Option<&Path>) -> Output {
    let mut command = Command::new(env!("CARGO_BIN_EXE_replenishment-consumer"));
    command.arg("--ir").arg(ir).arg("--payload").arg(payload);
    if let Some(path) = out {
        command.arg("--out").arg(path);
    }
    command.output().expect("consumer process should start")
}

fn stdout(output: &Output) -> &str {
    std::str::from_utf8(&output.stdout).expect("consumer output should be UTF-8")
}

fn stderr(output: &Output) -> &str {
    std::str::from_utf8(&output.stderr).expect("consumer errors should be UTF-8")
}

struct TemporaryFile(PathBuf);

impl Drop for TemporaryFile {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

fn temporary_path(purpose: &str) -> PathBuf {
    let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
    let scratch = repository_root().join(".tmp");
    fs::create_dir_all(&scratch).expect("workspace scratch directory should be available");
    scratch.join(format!(
        "codology-consumer-{}-{id}-{purpose}.json",
        std::process::id()
    ))
}

fn temporary_payload(content: &str) -> TemporaryFile {
    let path = temporary_path("payload");
    fs::write(&path, content).expect("temporary payload should be writable");
    TemporaryFile(path)
}

struct TemporaryDirectory(PathBuf);

impl Drop for TemporaryDirectory {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn temporary_directory(purpose: &str) -> TemporaryDirectory {
    let scratch = repository_root().join(".tmp");
    fs::create_dir_all(&scratch).expect("workspace scratch directory should be available");
    loop {
        let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
        let directory = scratch.join(format!(
            "codology-consumer-{}-{id}-{purpose}",
            std::process::id()
        ));
        match fs::create_dir(&directory) {
            Ok(()) => return TemporaryDirectory(directory),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => panic!("could not create temporary test directory: {error}"),
        }
    }
}

fn directory_entries(directory: &Path) -> Vec<PathBuf> {
    let mut entries = fs::read_dir(directory)
        .expect("temporary test directory should be readable")
        .map(|entry| entry.expect("directory entry should be readable").path())
        .collect::<Vec<_>>();
    entries.sort();
    entries
}

fn append_suffix(path: &Path, suffix: &str) -> PathBuf {
    let mut path = path.as_os_str().to_os_string();
    path.push(suffix);
    PathBuf::from(path)
}

#[test]
fn valid_corpus_payload_prints_hand_computed_stock_values_and_dynamic_metadata() {
    let ir = corpus_path("ir/replenishment.ir.json");
    let payload = corpus_path("payloads/valid-product.json");
    let original_payload =
        fs::read_to_string(&payload).expect("valid corpus payload should be readable");
    let output_directory = temporary_directory("valid-output");
    let output_file = output_directory.0.join("product.json");
    let sibling = append_suffix(&output_file, ".tmp");
    fs::write(&output_file, "old output").expect("existing output should be writable");
    fs::write(&sibling, "sibling sentinel").expect("predictable sibling should be writable");
    let entries_before = directory_entries(&output_directory.0);
    let output = run_with_out(&ir, &payload, Some(&output_file));

    assert_eq!(output.status.code(), Some(0), "{}", stderr(&output));
    let original_value: serde_json::Value =
        serde_json::from_str(&original_payload).expect("original payload should parse as JSON");
    let written_bytes = fs::read(&output_file).expect("consumer should write output payload");
    let written_value: serde_json::Value =
        serde_json::from_slice(&written_bytes).expect("written payload should parse as JSON");
    assert_eq!(written_value, original_value);
    assert_eq!(
        fs::read_to_string(&sibling).expect("sibling should remain readable"),
        "sibling sentinel"
    );
    assert_eq!(directory_entries(&output_directory.0), entries_before);

    let output = stdout(&output);
    // 9007199254740993 - 3 = 9007199254740990 available; target 10 is below that, so shortage is 0.
    assert!(output.contains("product: Atlas"));
    assert!(output.contains("available: 9007199254740990"));
    assert!(output.contains("shortage: 0"));
    assert!(output.contains("metadata: replenishment.product@1.0.0"));
    assert!(output.contains("owner: replenishment.catalog@1.0.0"));
    assert!(output.contains("field on_hand: int"));
    assert!(output.contains("link warehouse -> replenishment.warehouse@1.0.0 required=true"));
}

#[test]
fn wrong_kind_reference_fails_without_stock_output() {
    let ir = corpus_path("ir/replenishment.ir.json");
    let payload = corpus_path("payloads/error-wrong-kind-ref.json");
    let output_directory = temporary_directory("wrong-kind-output");
    let output_file = output_directory.0.join("product.json");
    let entries_before = directory_entries(&output_directory.0);
    let output = run_with_out(&ir, &payload, Some(&output_file));

    assert_eq!(output.status.code(), Some(1));
    assert!(stderr(&output)
        .to_lowercase()
        .contains("reference does not match"));
    assert!(!stdout(&output).contains("shortage:"));
    assert!(!output_file.exists());
    assert_eq!(directory_entries(&output_directory.0), entries_before);

    fs::write(&output_file, "keep existing output").expect("existing output should be writable");
    let entries_with_output = directory_entries(&output_directory.0);
    let output = run_with_out(&ir, &payload, Some(&output_file));
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(
        fs::read_to_string(&output_file).expect("existing output should remain readable"),
        "keep existing output"
    );
    assert_eq!(directory_entries(&output_directory.0), entries_with_output);
}

#[test]
fn metadata_variant_changes_link_target_without_recompiling() {
    let root = repository_root();
    let ir = root.join("conformance/ir-minimal/samples/variant/warehouse-v1.1.0.ir.json");
    let valid_payload = fs::read_to_string(corpus_path("payloads/valid-product.json"))
        .expect("valid corpus payload should be readable");
    let old_reference = "\"identity\": \"replenishment.warehouse\",\n      \"version\": \"1.0.0\"";
    let new_reference = "\"identity\": \"replenishment.warehouse\",\n      \"version\": \"1.1.0\"";
    assert_eq!(valid_payload.matches(old_reference).count(), 1);
    let variant_payload = valid_payload.replacen(old_reference, new_reference, 1);
    let payload = temporary_payload(&variant_payload);
    let output_directory = temporary_directory("variant-output");
    let output_file = output_directory.0.join("product.json");
    let entries_before = directory_entries(&output_directory.0);
    let output = run_with_out(&ir, &payload.0, Some(&output_file));

    assert_eq!(output.status.code(), Some(0), "{}", stderr(&output));
    assert!(output_file.is_file());
    assert_eq!(
        directory_entries(&output_directory.0),
        vec![output_file.clone()]
    );
    assert_eq!(entries_before, Vec::<PathBuf>::new());
    assert!(
        stdout(&output).contains("link warehouse -> replenishment.warehouse@1.1.0 required=true")
    );
}

#[test]
fn bounds_payload_overflow_is_reported_without_partial_output_or_panic() {
    let ir = corpus_path("ir/replenishment.ir.json");
    let payload = corpus_path("payloads/valid-product-bounds.json");
    let output = run(&ir, &payload);

    assert_eq!(output.status.code(), Some(1));
    assert!(stderr(&output).to_lowercase().contains("overflow"));
    assert!(!stderr(&output).to_lowercase().contains("panicked"));
    assert!(!stdout(&output).contains("available:"));
    assert!(!stdout(&output).contains("shortage:"));
}
#[test]
fn output_path_in_missing_directory_fails_cleanly() {
    let ir = corpus_path("ir/replenishment.ir.json");
    let payload = corpus_path("payloads/valid-product.json");
    let scratch = temporary_directory("missing-output");
    let entries_before = directory_entries(&scratch.0);
    let out = scratch.0.join("not-created").join("payload.json");

    let output = run_with_out(&ir, &payload, Some(&out));

    assert_eq!(output.status.code(), Some(2));
    assert!(!stderr(&output).to_lowercase().contains("panicked"));
    assert!(!stdout(&output).contains("available:"));
    assert!(!stdout(&output).contains("shortage:"));
    assert!(!out.exists());
    assert_eq!(directory_entries(&scratch.0), entries_before);
}
