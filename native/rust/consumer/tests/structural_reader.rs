use std::path::{Path, PathBuf};
use std::process::Command;

fn repository_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .map(Path::to_path_buf)
        .expect("consumer manifest directory has a repository root")
}

#[test]
fn standalone_consumer_reads_shared_v2_fixture_without_python() {
    let fixture = repository_root().join("tests/fixtures/structural-ir-v2-reader.json");
    let output = Command::new(env!("CARGO_BIN_EXE_structural-ir-reader"))
        .args([
            "--ir",
            fixture.to_str().expect("fixture path is UTF-8"),
            "--identity",
            "inventory.product",
            "--version",
            "1.0.0",
        ])
        .output()
        .expect("standalone Rust consumer should start");
    assert!(
        output.status.success(),
        "consumer failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8(output.stdout).expect("consumer output should be UTF-8");
    assert!(stdout.contains("definition ObjectType inventory.product@1.0.0"));
    assert!(stdout.contains("owner inventory.catalog@1.0.0"));
    assert!(stdout.contains("field credit_limit type=valueRef:inventory.money@1.0.0"));
    assert!(stdout.contains(
        "link warehouse target=ObjectType:inventory.warehouse@1.0.0 cardinality=one required=true navigable=true visibility=exported"
    ));
}
