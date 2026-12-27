use super::structural_types::MAX_INLINE_VALUE_DEPTH;
use serde_json::{Map, Value};
use std::collections::{HashMap, HashSet};
use std::ops::Deref;

const MAX_JSON_DEPTH: usize = 1024;
const JCS_MAX_SAFE_INTEGER: &str = "9007199254740991";

#[derive(Debug)]
pub(super) struct JsonIssue {
    pub code: &'static str,
    pub path: String,
    pub message: String,
    pub identity: Option<String>,
    pub version: Option<String>,
    pub expected: Option<String>,
    pub actual: Option<String>,
}

pub(super) struct JsonDocument(Option<Value>);

impl Deref for JsonDocument {
    type Target = Value;

    fn deref(&self) -> &Self::Target {
        self.0.as_ref().expect("parsed JSON document is present")
    }
}

impl Drop for JsonDocument {
    fn drop(&mut self) {
        if let Some(value) = self.0.take() {
            drop_value_tree(value);
        }
    }
}

pub(super) fn parse(source: &str) -> Result<JsonDocument, JsonIssue> {
    scan_json(source)
}

#[derive(Clone, Copy)]
enum ScanState {
    ObjectFirstKey,
    ObjectKey,
    ObjectColon,
    ObjectValue,
    ObjectAfterValue,
    ArrayFirstValue,
    ArrayValue,
    ArrayAfterValue,
}

struct ScanFrame {
    path: String,
    state: ScanState,
    pending_key: Option<String>,
    next_index: usize,
    keys: HashSet<String>,
    identity: Option<String>,
    version: Option<String>,
    object: Option<Map<String, Value>>,
    array: Option<Vec<Value>>,
}

impl ScanFrame {
    fn object(path: String, build: bool) -> Self {
        Self {
            path,
            state: ScanState::ObjectFirstKey,
            pending_key: None,
            next_index: 0,
            keys: HashSet::new(),
            identity: None,
            version: None,
            object: build.then(Map::new),
            array: None,
        }
    }

    fn array(path: String, build: bool) -> Self {
        Self {
            path,
            state: ScanState::ArrayFirstValue,
            pending_key: None,
            next_index: 0,
            keys: HashSet::new(),
            identity: None,
            version: None,
            object: None,
            array: build.then(Vec::new),
        }
    }
}

impl Drop for ScanFrame {
    fn drop(&mut self) {
        if let Some(object) = self.object.take() {
            drop_values(object.into_values());
        }
        if let Some(array) = self.array.take() {
            drop_values(array);
        }
    }
}

struct DeepInlineValue {
    path: String,
    definition_path: String,
    depth: usize,
}

fn scan_json(source: &str) -> Result<JsonDocument, JsonIssue> {
    let mut cursor = 0;
    let mut stack = Vec::new();
    let mut root_started = false;
    let mut root_done = false;
    let mut root = JsonDocument(None);
    let mut definition_contexts: HashMap<String, (String, String)> = HashMap::new();
    let mut deep_inline: Option<DeepInlineValue> = None;
    let mut build = true;

    loop {
        skip_space(source, &mut cursor);
        if stack.is_empty() {
            if root_done {
                if cursor != source.len() {
                    return Err(invalid_json(
                        String::new(),
                        "trailing data after the JSON value",
                        None,
                    ));
                }
                if let Some(deep_inline) = deep_inline {
                    let (identity, version) = definition_contexts
                        .get(&deep_inline.definition_path)
                        .cloned()
                        .unwrap_or_default();
                    return Err(JsonIssue {
                        code: "invalid_document",
                        path: deep_inline.path,
                        message: "inlineValue nesting exceeds the reader safety limit".to_owned(),
                        identity: (!identity.is_empty()).then_some(identity),
                        version: (!version.is_empty()).then_some(version),
                        expected: Some(format!(
                            "at most {MAX_INLINE_VALUE_DEPTH} inlineValue levels"
                        )),
                        actual: Some(deep_inline.depth.to_string()),
                    });
                }
                return Ok(root);
            }
            if root_started {
                return Err(invalid_json(String::new(), "incomplete JSON value", None));
            }
            root_started = true;
            if !scan_value(
                source,
                &mut cursor,
                String::new(),
                &mut stack,
                None,
                &mut root,
                &mut build,
                &mut deep_inline,
            )? {
                root_done = true;
            }
            continue;
        }

        let state = stack.last().expect("scanner frame exists").state;
        match state {
            ScanState::ObjectFirstKey | ScanState::ObjectKey => {
                if source.as_bytes().get(cursor) == Some(&b'}')
                    && matches!(state, ScanState::ObjectFirstKey)
                {
                    cursor += 1;
                    close_frame(
                        &mut stack,
                        &mut root,
                        &mut root_done,
                        &mut definition_contexts,
                    );
                    continue;
                }
                let frame_path = stack.last().expect("object frame exists").path.clone();
                let key = scan_string(source, &mut cursor, &frame_path)?;
                let key_path = pointer(&frame_path, &key);
                let frame = stack.last_mut().expect("object frame exists");
                if !frame.keys.insert(key.clone()) {
                    return Err(invalid_json(key_path, "duplicate JSON property", Some(key)));
                }
                frame.pending_key = Some(key);
                frame.state = ScanState::ObjectColon;
            }
            ScanState::ObjectColon => {
                if source.as_bytes().get(cursor) != Some(&b':') {
                    return Err(invalid_json(
                        stack.last().expect("object frame exists").path.clone(),
                        "expected a colon after the object property",
                        None,
                    ));
                }
                cursor += 1;
                stack.last_mut().expect("object frame exists").state = ScanState::ObjectValue;
            }
            ScanState::ObjectValue => {
                let frame = stack.last_mut().expect("object frame exists");
                let key = frame
                    .pending_key
                    .as_ref()
                    .expect("object value has a property key")
                    .clone();
                let value_path = pointer(&frame.path, &key);
                frame.state = ScanState::ObjectAfterValue;
                scan_value(
                    source,
                    &mut cursor,
                    value_path,
                    &mut stack,
                    Some(key),
                    &mut root,
                    &mut build,
                    &mut deep_inline,
                )?;
            }
            ScanState::ObjectAfterValue => match source.as_bytes().get(cursor) {
                Some(b',') => {
                    cursor += 1;
                    stack.last_mut().expect("object frame exists").state = ScanState::ObjectKey;
                }
                Some(b'}') => {
                    cursor += 1;
                    close_frame(
                        &mut stack,
                        &mut root,
                        &mut root_done,
                        &mut definition_contexts,
                    );
                }
                _ => {
                    return Err(invalid_json(
                        stack.last().expect("object frame exists").path.clone(),
                        "expected a comma or closing brace",
                        None,
                    ));
                }
            },
            ScanState::ArrayFirstValue | ScanState::ArrayValue => {
                if source.as_bytes().get(cursor) == Some(&b']')
                    && matches!(state, ScanState::ArrayFirstValue)
                {
                    cursor += 1;
                    close_frame(
                        &mut stack,
                        &mut root,
                        &mut root_done,
                        &mut definition_contexts,
                    );
                    continue;
                }
                let frame = stack.last_mut().expect("array frame exists");
                let value_path = pointer(&frame.path, frame.next_index);
                frame.next_index += 1;
                frame.state = ScanState::ArrayAfterValue;
                scan_value(
                    source,
                    &mut cursor,
                    value_path,
                    &mut stack,
                    None,
                    &mut root,
                    &mut build,
                    &mut deep_inline,
                )?;
            }
            ScanState::ArrayAfterValue => match source.as_bytes().get(cursor) {
                Some(b',') => {
                    cursor += 1;
                    stack.last_mut().expect("array frame exists").state = ScanState::ArrayValue;
                }
                Some(b']') => {
                    cursor += 1;
                    close_frame(
                        &mut stack,
                        &mut root,
                        &mut root_done,
                        &mut definition_contexts,
                    );
                }
                _ => {
                    return Err(invalid_json(
                        stack.last().expect("array frame exists").path.clone(),
                        "expected a comma or closing bracket",
                        None,
                    ));
                }
            },
        }
    }
}

fn close_frame(
    stack: &mut Vec<ScanFrame>,
    root: &mut JsonDocument,
    root_done: &mut bool,
    definition_contexts: &mut HashMap<String, (String, String)>,
) {
    let mut frame = stack.pop().expect("scanner frame exists");
    if is_definition_path(&frame.path) {
        if let (Some(identity), Some(version)) = (frame.identity.take(), frame.version.take()) {
            definition_contexts.insert(frame.path.clone(), (identity, version));
        }
    }
    let value = frame
        .object
        .take()
        .map(Value::Object)
        .or_else(|| frame.array.take().map(Value::Array));
    drop(frame);
    if let Some(value) = value {
        attach_value(stack, root, value);
    }
    if stack.is_empty() {
        *root_done = true;
    }
}

fn scan_value(
    source: &str,
    cursor: &mut usize,
    path: String,
    stack: &mut Vec<ScanFrame>,
    parent_key: Option<String>,
    root: &mut JsonDocument,
    build: &mut bool,
    deep_inline: &mut Option<DeepInlineValue>,
) -> Result<bool, JsonIssue> {
    skip_space(source, cursor);
    match source.as_bytes().get(*cursor).copied() {
        Some(b'{') => {
            if stack.len() >= MAX_JSON_DEPTH {
                return Err(json_depth_exceeded(path, stack.len() + 1));
            }
            *cursor += 1;
            stack.push(ScanFrame::object(path, *build));
            Ok(true)
        }
        Some(b'[') => {
            if stack.len() >= MAX_JSON_DEPTH {
                return Err(json_depth_exceeded(path, stack.len() + 1));
            }
            *cursor += 1;
            stack.push(ScanFrame::array(path, *build));
            Ok(true)
        }
        Some(b'"') => {
            let value = scan_string(source, cursor, &path)?;
            let mut found_deep_value = None;
            if let (Some(frame), Some(key)) = (stack.last_mut(), parent_key.as_deref()) {
                if is_definition_path(&frame.path) {
                    match key {
                        "identity" => frame.identity = Some(value.clone()),
                        "version" => frame.version = Some(value.clone()),
                        _ => {}
                    }
                }
                if key == "kind" && value == "inlineValue" {
                    if let Some((depth, definition_path)) = field_type_path(&frame.path) {
                        if depth > MAX_INLINE_VALUE_DEPTH {
                            found_deep_value = Some(DeepInlineValue {
                                path: frame.path.clone(),
                                definition_path,
                                depth,
                            });
                        }
                    }
                }
            }
            if let Some(found_deep_value) = found_deep_value {
                deep_inline.get_or_insert(found_deep_value);
                if *build {
                    discard_built_values(stack, root);
                    *build = false;
                }
            }
            if *build {
                attach_value(stack, root, Value::String(value));
            }
            Ok(false)
        }
        Some(b't') => {
            scan_literal(source, cursor, &path, "true")?;
            if *build {
                attach_value(stack, root, Value::Bool(true));
            }
            Ok(false)
        }
        Some(b'f') => {
            scan_literal(source, cursor, &path, "false")?;
            if *build {
                attach_value(stack, root, Value::Bool(false));
            }
            Ok(false)
        }
        Some(b'n') => {
            scan_literal(source, cursor, &path, "null")?;
            if *build {
                attach_value(stack, root, Value::Null);
            }
            Ok(false)
        }
        Some(b'-' | b'0'..=b'9') => {
            let number = scan_number(source, cursor, &path)?;
            if *build {
                attach_value(stack, root, number);
            }
            Ok(false)
        }
        _ => Err(invalid_json(path, "expected a JSON value", None)),
    }
}

fn attach_value(stack: &mut [ScanFrame], root: &mut JsonDocument, value: Value) {
    if let Some(frame) = stack.last_mut() {
        if let Some(object) = &mut frame.object {
            let key = frame
                .pending_key
                .take()
                .expect("object value has a property key");
            object.insert(key, value);
        } else if let Some(array) = &mut frame.array {
            array.push(value);
        }
    } else {
        root.0 = Some(value);
    }
}

fn discard_built_values(stack: &mut [ScanFrame], root: &mut JsonDocument) {
    for frame in stack {
        if let Some(object) = frame.object.take() {
            drop_values(object.into_values());
        }
        if let Some(array) = frame.array.take() {
            drop_values(array);
        }
    }
    if let Some(value) = root.0.take() {
        drop_value_tree(value);
    }
}

fn scan_string(source: &str, cursor: &mut usize, path: &str) -> Result<String, JsonIssue> {
    let bytes = source.as_bytes();
    let start = *cursor;
    if bytes.get(start) != Some(&b'"') {
        return Err(invalid_json(
            path.to_owned(),
            "expected a JSON string",
            None,
        ));
    }
    let mut index = start + 1;
    while index < bytes.len() {
        match bytes[index] {
            92 => index += 2,
            b'"' => {
                index += 1;
                let token = &source[start..index];
                let value = serde_json::from_str::<String>(token)
                    .map_err(|error| invalid_json(path.to_owned(), error.to_string(), None))?;
                *cursor = index;
                return Ok(value);
            }
            _ => index += 1,
        }
    }
    Err(invalid_json(
        path.to_owned(),
        "unterminated JSON string",
        None,
    ))
}

fn scan_literal(
    source: &str,
    cursor: &mut usize,
    path: &str,
    literal: &str,
) -> Result<(), JsonIssue> {
    if source
        .get(*cursor..cursor.saturating_add(literal.len()))
        .is_some_and(|candidate| candidate == literal)
    {
        *cursor += literal.len();
        Ok(())
    } else {
        Err(invalid_json(path.to_owned(), "invalid JSON literal", None))
    }
}

fn scan_number(source: &str, cursor: &mut usize, path: &str) -> Result<Value, JsonIssue> {
    let start = *cursor;
    while let Some(byte) = source.as_bytes().get(*cursor) {
        if matches!(*byte, b' ' | 9 | 10 | 13 | b',' | b']' | b'}') {
            break;
        }
        *cursor += 1;
    }
    let token = &source[start..*cursor];
    match serde_json::from_str::<Value>(token) {
        Ok(Value::Number(_)) if integer_exceeds_jcs_safe_range(token) => Err(JsonIssue {
            code: "invalid_json",
            path: path.to_owned(),
            message: "JSON integers must be exactly representable by JCS.".to_owned(),
            identity: None,
            version: None,
            expected: Some(format!("integer magnitude at most {JCS_MAX_SAFE_INTEGER}")),
            actual: Some(token.to_owned()),
        }),
        Ok(value @ Value::Number(_)) => Ok(value),
        _ => Err(invalid_json(path.to_owned(), "invalid JSON number", None)),
    }
}

fn integer_exceeds_jcs_safe_range(token: &str) -> bool {
    if token.bytes().any(|byte| matches!(byte, b'.' | b'e' | b'E')) {
        return false;
    }
    let digits = token.strip_prefix('-').unwrap_or(token);
    digits.len() > JCS_MAX_SAFE_INTEGER.len()
        || (digits.len() == JCS_MAX_SAFE_INTEGER.len() && digits > JCS_MAX_SAFE_INTEGER)
}

fn skip_space(source: &str, cursor: &mut usize) {
    while source
        .as_bytes()
        .get(*cursor)
        .is_some_and(|byte| matches!(*byte, b' ' | 9 | 10 | 13))
    {
        *cursor += 1;
    }
}

fn field_type_path(path: &str) -> Option<(usize, String)> {
    let parts: Vec<&str> = path.split('/').collect();
    if parts.len() < 6
        || !parts[0].is_empty()
        || !matches!(parts[1], "objectTypes" | "values" | "interfaces")
        || !parts[2].bytes().all(|byte| byte.is_ascii_digit())
        || parts[3] != "fields"
        || !parts[4].bytes().all(|byte| byte.is_ascii_digit())
        || parts[5] != "type"
    {
        return None;
    }
    let mut depth = 1;
    let mut index = 6;
    while index < parts.len() {
        if parts.get(index) != Some(&"fields")
            || !parts
                .get(index + 1)?
                .bytes()
                .all(|byte| byte.is_ascii_digit())
            || parts.get(index + 2) != Some(&"type")
        {
            return None;
        }
        depth += 1;
        index += 3;
    }
    Some((depth, format!("/{}/{}", parts[1], parts[2])))
}

fn is_definition_path(path: &str) -> bool {
    let parts: Vec<&str> = path.split('/').collect();
    parts.len() == 3
        && parts[0].is_empty()
        && matches!(
            parts[1],
            "objectTypes" | "values" | "interfaces" | "compositions"
        )
        && parts[2].bytes().all(|byte| byte.is_ascii_digit())
}

fn json_depth_exceeded(path: String, depth: usize) -> JsonIssue {
    JsonIssue {
        code: "invalid_json",
        path,
        message: "JSON nesting exceeds the supported depth".to_owned(),
        identity: None,
        version: None,
        expected: Some(format!("at most {MAX_JSON_DEPTH} JSON container levels")),
        actual: Some(depth.to_string()),
    }
}

fn invalid_json(path: String, message: impl Into<String>, actual: Option<String>) -> JsonIssue {
    JsonIssue {
        code: "invalid_json",
        path,
        message: message.into(),
        identity: None,
        version: None,
        expected: None,
        actual,
    }
}

fn pointer(path: &str, part: impl ToString) -> String {
    let escaped = part.to_string().replace('~', "~0").replace('/', "~1");
    format!("{path}/{escaped}")
}

fn drop_value_tree(root: Value) {
    drop_values(std::iter::once(root));
}

fn drop_values(values: impl IntoIterator<Item = Value>) {
    let mut pending: Vec<Value> = values.into_iter().collect();
    while let Some(value) = pending.pop() {
        match value {
            Value::Array(values) => pending.extend(values),
            Value::Object(values) => pending.extend(values.into_values()),
            Value::Null | Value::Bool(_) | Value::Number(_) | Value::String(_) => {}
        }
    }
}
