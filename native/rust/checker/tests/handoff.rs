//! Independent target-environment handoff check for the standalone checker.
//!
//! Builds the release executable, copies only the shipped files plus test
//! fixtures into an isolated scratch directory outside the checkout, and runs
//! acceptance cases from that directory with build tooling removed from PATH.

use serde_json::Value;
use std::env;
use std::ffi::OsString;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

const DEFINITION: &str = "domain.product@1.0.0";
const BINARY_NAME: &str = if cfg!(windows) {
    "codology-checker.exe"
} else {
    "codology-checker"
};
static NEXT_ID: AtomicU64 = AtomicU64::new(0);

struct Sandbox {
    path: PathBuf,
}

impl Sandbox {
    fn new() -> Self {
        let path = env::temp_dir().join(format!(
            "codology-checker-handoff-{}-{}",
            std::process::id(),
            NEXT_ID.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir_all(&path).expect("create isolated handoff directory");
        Self { path }
    }

    fn copy_from(&self, source: &Path, destination: &str) {
        fs::copy(source, self.path.join(destination))
            .unwrap_or_else(|error| panic!("copy {} -> {destination}: {error}", source.display()));
    }
}

impl Drop for Sandbox {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

fn workspace_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

fn release_binary() -> PathBuf {
    let configured = env::var_os("CARGO_TARGET_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| workspace_root().join("target"));
    let target = if configured.is_absolute() {
        configured
    } else {
        workspace_root().join(configured)
    };
    target.join("release").join(BINARY_NAME)
}

fn build_release() {
    let cargo = env::var_os("CARGO").unwrap_or_else(|| OsString::from("cargo"));
    let status = Command::new(cargo)
        .current_dir(workspace_root())
        .args(["build", "--release", "-p", "codology-checker"])
        .status()
        .expect("run cargo build --release -p codology-checker");
    assert!(status.success(), "release build failed: {status}");
}

fn stripped_path() -> String {
    let original = env::var_os("PATH").unwrap_or_default();
    let system_root = env::var("SystemRoot").unwrap_or_default();
    let kept: Vec<PathBuf> = env::split_paths(&original)
        .filter(|entry| {
            let text = entry.to_string_lossy().to_ascii_lowercase();
            let forbidden = [
                "python", "cargo", "rustc", ".rustup", ".cargo", "uv", "venv", "conda", "appdata",
            ];
            if forbidden.iter().any(|token| text.contains(token)) {
                return false;
            }
            if cfg!(windows) {
                !system_root.is_empty() && entry.starts_with(&system_root)
            } else {
                matches!(text.as_str(), "/bin" | "/usr/bin")
            }
        })
        .collect();
    env::join_paths(kept)
        .expect("join stripped PATH")
        .to_string_lossy()
        .into_owned()
}

fn os_environment(command: &mut Command) {
    let keys = [
        "SystemRoot",
        "SystemDrive",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "TMPDIR",
    ];
    for key in keys {
        if let Some(value) = env::var_os(key) {
            command.env(key, value);
        }
    }
}

fn target_command(sandbox: &Path, stripped: &str) -> Command {
    let mut command = Command::new(sandbox.join(BINARY_NAME));
    command
        .current_dir(sandbox)
        .env_clear()
        .env("PATH", stripped);
    os_environment(&mut command);
    command
}

fn assert_tooling_stripped(sandbox: &Path, stripped: &str) {
    for tool in ["python", "python3", "cargo", "rustc", "uv"] {
        let output = if cfg!(windows) {
            let mut command = Command::new("where.exe");
            command
                .arg(tool)
                .current_dir(sandbox)
                .env_clear()
                .env("PATH", stripped);
            os_environment(&mut command);
            command.output().expect("run where.exe probe")
        } else {
            let mut command = Command::new("/bin/sh");
            command
                .args(["-c", &format!("command -v {tool}")])
                .current_dir(sandbox)
                .env_clear()
                .env("PATH", stripped);
            os_environment(&mut command);
            command.output().expect("run command -v probe")
        };
        assert!(
            !output.status.success() && output.stdout.is_empty(),
            "tooling {tool} still discoverable on stripped PATH"
        );
        println!(
            "  probe {tool}: not found (exit {})",
            output.status.code().unwrap_or(-1)
        );
    }
}

fn sha256(path: &Path) -> String {
    let output = if cfg!(windows) {
        Command::new("certutil.exe")
            .args(["-hashfile"])
            .arg(path)
            .arg("SHA256")
            .output()
            .expect("run certutil -hashfile")
    } else {
        Command::new("sha256sum")
            .arg(path)
            .output()
            .expect("run sha256sum")
    };
    let text = String::from_utf8_lossy(&output.stdout);
    text.lines()
        .find_map(|line| {
            let token = line.trim();
            (token.len() == 64 && token.bytes().all(|byte| byte.is_ascii_hexdigit()))
                .then(|| token.to_ascii_lowercase())
        })
        .unwrap_or_else(|| panic!("no SHA-256 digest for {}", path.display()))
}

fn print_sandbox_listing(sandbox: &Path) {
    let mut entries: Vec<PathBuf> = fs::read_dir(sandbox)
        .expect("read sandbox")
        .map(|entry| entry.expect("sandbox entry").path())
        .collect();
    entries.sort();
    assert_eq!(
        entries.len(),
        5,
        "sandbox must hold only shipped files and fixtures"
    );
    for path in entries {
        assert!(path.is_file(), "unexpected non-file in sandbox");
        let name = path.file_name().expect("file name").to_string_lossy();
        assert!(
            name == BINARY_NAME || name == "README.md" || name.ends_with(".json"),
            "unexpected shipped file: {name}"
        );
        let size = fs::metadata(&path).expect("stat sandbox file").len();
        println!("  {name} | {size} bytes | sha256={}", sha256(&path));
    }
}

struct CaseOutput {
    exit: i32,
    stderr: String,
    result: Value,
}

fn run_case(sandbox: &Path, stripped: &str, name: &str, arguments: &[&str]) -> CaseOutput {
    let mut command = target_command(sandbox, stripped);
    command.args(arguments);
    let output = command.output().expect("spawn copied checker binary");
    let stdout = String::from_utf8(output.stdout).expect("stdout is UTF-8 JSON");
    let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
    let result: Value = serde_json::from_str(stdout.trim()).expect("one canonical JSON result");
    let exit = output.status.code().expect("process exited with a code");
    println!("--- {name} ---");
    println!("command: ./{BINARY_NAME} {}", arguments.join(" "));
    println!("exit: {exit}");
    println!("stdout: {stdout}");
    println!("stderr: {stderr:?}");
    CaseOutput {
        exit,
        stderr,
        result,
    }
}

#[test]
fn independent_target_handoff_cases() {
    let root = repo_root();
    let shipped_doc = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("README.md");
    let codec_ir = root.join("tests/fixtures/structural-ir-v2-codec.json");
    let fixture_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");

    println!("=== environment (build machine) ===");
    println!("os={} arch={}", env::consts::OS, env::consts::ARCH);
    println!(
        "path_before={}",
        env::var_os("PATH").unwrap_or_default().to_string_lossy()
    );
    build_release();
    let binary = release_binary();
    assert!(
        binary.is_file(),
        "missing release binary: {}",
        binary.display()
    );

    let sandbox = Sandbox::new();
    println!("=== sandbox: {} ===", sandbox.path.display());
    sandbox.copy_from(&binary, BINARY_NAME);
    sandbox.copy_from(&shipped_doc, "README.md");
    sandbox.copy_from(&codec_ir, "ir.json");
    sandbox.copy_from(
        &fixture_dir.join("valid-product.json"),
        "payload-valid.json",
    );
    sandbox.copy_from(
        &fixture_dir.join("invalid-product.json"),
        "payload-invalid.json",
    );
    print_sandbox_listing(&sandbox.path);

    let stripped = stripped_path();
    println!("=== target environment (stripped) ===");
    println!("path_after={stripped}");
    assert_tooling_stripped(&sandbox.path, &stripped);

    let valid = run_case(
        &sandbox.path,
        &stripped,
        "positive valid payload",
        &[
            "--ir",
            "ir.json",
            "--definition",
            DEFINITION,
            "--payload",
            "payload-valid.json",
        ],
    );
    assert_eq!(valid.exit, 0);
    assert_eq!(valid.stderr, "");
    assert_eq!(valid.result["ok"], true);
    assert_eq!(valid.result["status"], "valid");
    assert_eq!(valid.result["exit_code"], 0);
    assert_eq!(valid.result["definition"]["identity"], "domain.product");
    assert_eq!(valid.result["definition"]["version"], "1.0.0");
    assert!(valid.result["diagnostic"].is_null());
    assert!(valid.result["canonical"].is_null());

    let invalid = run_case(
        &sandbox.path,
        &stripped,
        "error payload_invalid exact path",
        &[
            "--ir",
            "ir.json",
            "--definition",
            DEFINITION,
            "--payload",
            "payload-invalid.json",
        ],
    );
    assert_eq!(invalid.exit, 1);
    assert_eq!(invalid.stderr, "");
    assert_eq!(invalid.result["ok"], false);
    assert_eq!(invalid.result["status"], "payload_invalid");
    assert_eq!(invalid.result["exit_code"], 1);
    assert_eq!(invalid.result["diagnostic"]["code"], "invalid_value");
    assert_eq!(invalid.result["diagnostic"]["path"], "/fields/seq");
    assert_eq!(invalid.result["diagnostic"]["stage"], "payload");
    assert!(invalid.result["canonical"].is_null());

    let missing = run_case(
        &sandbox.path,
        &stripped,
        "error missing payload",
        &[
            "--ir",
            "ir.json",
            "--definition",
            DEFINITION,
            "--payload",
            "absent.json",
        ],
    );
    assert_eq!(missing.exit, 3);
    assert_eq!(missing.stderr, "");
    assert_eq!(missing.result["ok"], false);
    assert_eq!(missing.result["status"], "cannot_complete");
    assert_eq!(missing.result["exit_code"], 3);
    assert_eq!(missing.result["diagnostic"]["code"], "input_read_failed");
    assert_eq!(missing.result["diagnostic"]["path"], "/payload");
    assert_eq!(missing.result["diagnostic"]["stage"], "input");

    let remaining = fs::read_dir(&sandbox.path)
        .expect("read sandbox after cases")
        .count();
    assert_eq!(
        remaining, 5,
        "cases must not create build artifacts in sandbox"
    );
    println!("=== post-case sandbox: still 5 files, no build artifacts ===");

    let sandbox_path = sandbox.path.clone();
    drop(sandbox);
    assert!(!sandbox_path.exists(), "sandbox was not cleaned up");
    println!("=== cleanup: removed {} ===", sandbox_path.display());
}
