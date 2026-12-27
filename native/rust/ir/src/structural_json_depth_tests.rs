use super::StructuralIrDocument;

#[test]
fn json_container_depth_matches_shared_boundary_fixtures() {
    let cases = [
        (
            "array",
            1023,
            true,
            include_str!("../../../../tests/fixtures/structural-ir-v2-depth-array-1023.json"),
        ),
        (
            "array",
            1024,
            true,
            include_str!("../../../../tests/fixtures/structural-ir-v2-depth-array-1024.json"),
        ),
        (
            "array",
            1025,
            false,
            include_str!("../../../../tests/fixtures/structural-ir-v2-depth-array-1025.json"),
        ),
        (
            "object",
            1023,
            true,
            include_str!("../../../../tests/fixtures/structural-ir-v2-depth-object-1023.json"),
        ),
        (
            "object",
            1024,
            true,
            include_str!("../../../../tests/fixtures/structural-ir-v2-depth-object-1024.json"),
        ),
        (
            "object",
            1025,
            false,
            include_str!("../../../../tests/fixtures/structural-ir-v2-depth-object-1025.json"),
        ),
    ];

    for (shape, depth, accepted, input) in cases {
        let result = StructuralIrDocument::load_str(input);
        if accepted {
            assert!(result.is_ok(), "{shape} depth {depth}: {result:?}");
            continue;
        }

        let error = result.expect_err("depth above shared limit must be rejected");
        let segment = if shape == "array" { "/0" } else { "/next" };
        assert_eq!(error.code, "invalid_json");
        assert_eq!(
            error.path,
            format!(
                "/extensions/org.example.depth~11{}",
                segment.repeat(depth - 3)
            )
        );
        assert_eq!(
            error.expected.as_deref(),
            Some("at most 1024 JSON container levels")
        );
        assert_eq!(error.actual.as_deref(), Some("1025"));
    }
}

#[test]
fn extreme_mixed_json_depth_reports_first_excess_container() {
    let source = include_str!("../../../../tests/fixtures/structural-ir-v2-depth-mixed-4999.json");
    let error = StructuralIrDocument::load_str(source)
        .expect_err("extreme extension nesting must be rejected");
    assert_eq!(error.code, "invalid_json");
    assert_eq!(
        error.path,
        format!("/extensions/org.example.depth~11{}", "/0/next".repeat(511))
    );
    assert_eq!(
        error.expected.as_deref(),
        Some("at most 1024 JSON container levels")
    );
    assert_eq!(error.actual.as_deref(), Some("1025"));
}
