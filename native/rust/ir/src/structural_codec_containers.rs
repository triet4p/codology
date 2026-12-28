use super::structural_codec::{
    actual_member, check_unknown, decode_field_type, encode_field_type, recode_item,
};
use serde_json::{Map, Value};
use std::collections::BTreeMap;

use super::structural_codec_scalars::{decode_scalar, encode_scalar, native_type_name};
use super::structural_codec_types::{
    canonical_bytes, codec_error, json_type, CodecCollectionType, CodecFieldType, CodecKeyShape,
    CodecLinkType, CollectionKind, NativeKey, NativeValue, WireRef,
};
use super::structural_common::{pointer, StructuralIrError};
use super::structural_types::Cardinality;

const REF_KEYS: [&str; 4] = ["kind", "identity", "version", "key"];

fn check_collection<'a>(
    collection: &'a CodecCollectionType,
    path: &str,
) -> Result<(CollectionKind, &'a CodecFieldType), StructuralIrError> {
    match (collection.kind, collection.element.as_deref()) {
        (Some(kind), Some(element)) => Ok((kind, element)),
        _ => Err(codec_error(
            "unsupported_descriptor",
            path,
            "collection kind and element type are required",
            "sequence or set with element type",
            "missing",
        )),
    }
}

pub(super) fn decode_collection(
    collection: &CodecCollectionType,
    wire: &Value,
    path: &str,
) -> Result<NativeValue, StructuralIrError> {
    let (kind, element) = check_collection(collection, path)?;
    let Some(items) = wire.as_array() else {
        return Err(codec_error(
            "invalid_cardinality",
            path,
            "collection wire value must be an array",
            "array",
            json_type(wire),
        ));
    };
    let mut natives = Vec::with_capacity(items.len());
    let mut canonical = Vec::new();
    for (index, item) in items.iter().enumerate() {
        let item_path = pointer(path, index);
        let native = decode_field_type(element, item, &item_path).map_err(|error| {
            if matches!(error.code.as_str(), "payload_invalid" | "invalid_value") {
                recode_item(error, item_path.clone(), "array element", json_type(item))
            } else {
                error
            }
        })?;
        if kind == CollectionKind::Set {
            let normalized = encode_field_type(element, &native, &item_path)?;
            let digest = canonical_bytes(&normalized);
            if canonical.contains(&digest) {
                return Err(codec_error(
                    "duplicate_collection_item",
                    item_path,
                    "set contains duplicate exact wire values",
                    "distinct elements",
                    json_type(item),
                ));
            }
            canonical.push(digest);
        }
        natives.push(native);
    }
    if kind == CollectionKind::Set {
        let mut paired: Vec<(Vec<u8>, NativeValue)> = canonical.into_iter().zip(natives).collect();
        paired.sort_by(|left, right| left.0.cmp(&right.0));
        natives = paired.into_iter().map(|(_, value)| value).collect();
    }
    Ok(NativeValue::Collection {
        kind,
        items: natives,
    })
}

pub(super) fn encode_collection(
    collection: &CodecCollectionType,
    native: &NativeValue,
    path: &str,
) -> Result<Value, StructuralIrError> {
    let (kind, element) = check_collection(collection, path)?;
    let NativeValue::Collection {
        kind: native_kind,
        items,
    } = native
    else {
        return Err(codec_error(
            "invalid_cardinality",
            path,
            "collection native value must have the declared kind",
            kind.as_str(),
            native_type_name(native),
        ));
    };
    if *native_kind != kind {
        return Err(codec_error(
            "invalid_cardinality",
            path,
            "collection native value must have the declared kind",
            kind.as_str(),
            "array",
        ));
    }
    let mut wire_items = Vec::with_capacity(items.len());
    let mut canonical = Vec::new();
    for (index, item) in items.iter().enumerate() {
        let item_path = pointer(path, index);
        let wire_item = encode_field_type(element, item, &item_path).map_err(|error| {
            if matches!(error.code.as_str(), "payload_invalid" | "invalid_value") {
                recode_item(
                    error,
                    item_path.clone(),
                    "array element",
                    native_type_name(item),
                )
            } else {
                error
            }
        })?;
        if kind == CollectionKind::Set {
            let digest = canonical_bytes(&wire_item);
            if canonical.contains(&digest) {
                return Err(codec_error(
                    "duplicate_collection_item",
                    item_path,
                    "set contains duplicate exact wire values",
                    "distinct elements",
                    native_type_name(item),
                ));
            }
            canonical.push(digest);
        }
        wire_items.push(wire_item);
    }
    if kind == CollectionKind::Set {
        let mut paired: Vec<(Vec<u8>, Value)> = canonical.into_iter().zip(wire_items).collect();
        paired.sort_by(|left, right| left.0.cmp(&right.0));
        wire_items = paired.into_iter().map(|(_, value)| value).collect();
    }
    Ok(Value::Array(wire_items))
}

pub(super) fn decode_link(
    link: &CodecLinkType,
    wire: &Value,
    path: &str,
) -> Result<NativeValue, StructuralIrError> {
    let Some(cardinality) = link.cardinality else {
        return Err(codec_error(
            "unsupported_descriptor",
            path,
            "Link cardinality is required",
            "one or many",
            "missing",
        ));
    };
    match cardinality {
        Cardinality::One => {
            if !wire.is_object() {
                return Err(codec_error(
                    "invalid_cardinality",
                    path,
                    "Link with cardinality one requires one ref object",
                    "ref object",
                    json_type(wire),
                ));
            }
            Ok(NativeValue::Ref(decode_ref(link, wire, path)?))
        }
        Cardinality::Many => {
            let Some(items) = wire.as_array() else {
                return Err(codec_error(
                    "invalid_cardinality",
                    path,
                    "Link with cardinality many requires an array of refs",
                    "array of refs",
                    json_type(wire),
                ));
            };
            let mut refs = Vec::with_capacity(items.len());
            let mut canonical = Vec::new();
            for (index, item) in items.iter().enumerate() {
                let item_path = pointer(path, index);
                let native = decode_ref(link, item, &item_path)?;
                let normalized = encode_ref(link, &native, &item_path)?;
                let digest = canonical_bytes(&Value::Object(normalized));
                if canonical.contains(&digest) {
                    return Err(codec_error(
                        "duplicate_collection_item",
                        item_path,
                        "Link with cardinality many requires distinct refs",
                        "distinct refs",
                        json_type(item),
                    ));
                }
                canonical.push(digest);
                refs.push(NativeValue::Ref(native));
            }
            let mut paired: Vec<(Vec<u8>, NativeValue)> = canonical.into_iter().zip(refs).collect();
            paired.sort_by(|left, right| left.0.cmp(&right.0));
            Ok(NativeValue::Collection {
                kind: CollectionKind::Set,
                items: paired.into_iter().map(|(_, value)| value).collect(),
            })
        }
    }
}

pub(super) fn encode_link(
    link: &CodecLinkType,
    native: &NativeValue,
    path: &str,
) -> Result<Value, StructuralIrError> {
    let Some(cardinality) = link.cardinality else {
        return Err(codec_error(
            "unsupported_descriptor",
            path,
            "Link cardinality is required",
            "one or many",
            "missing",
        ));
    };
    match cardinality {
        Cardinality::One => {
            let NativeValue::Ref(reference) = native else {
                return Err(codec_error(
                    "invalid_value",
                    path,
                    "Link with cardinality one requires a WireRef",
                    "WireRef",
                    native_type_name(native),
                ));
            };
            Ok(Value::Object(encode_ref(link, reference, path)?))
        }
        Cardinality::Many => {
            let NativeValue::Collection {
                kind: CollectionKind::Set,
                items,
            } = native
            else {
                return Err(codec_error(
                    "invalid_cardinality",
                    path,
                    "Link with cardinality many requires a collection of refs",
                    "collection of WireRef",
                    native_type_name(native),
                ));
            };
            let mut wire_refs = Vec::with_capacity(items.len());
            let mut canonical = Vec::new();
            for (index, item) in items.iter().enumerate() {
                let item_path = pointer(path, index);
                let NativeValue::Ref(reference) = item else {
                    return Err(codec_error(
                        "invalid_value",
                        item_path,
                        "Link with cardinality many requires WireRef elements",
                        "WireRef",
                        native_type_name(item),
                    ));
                };
                let wire = encode_ref(link, reference, &item_path)?;
                let digest = canonical_bytes(&Value::Object(wire.clone()));
                if canonical.contains(&digest) {
                    return Err(codec_error(
                        "duplicate_collection_item",
                        item_path,
                        "Link with cardinality many requires distinct refs",
                        "distinct refs",
                        "WireRef",
                    ));
                }
                canonical.push(digest);
                wire_refs.push(wire);
            }
            let mut paired: Vec<(Vec<u8>, Map<String, Value>)> =
                canonical.into_iter().zip(wire_refs).collect();
            paired.sort_by(|left, right| left.0.cmp(&right.0));
            Ok(Value::Array(
                paired
                    .into_iter()
                    .map(|(_, value)| Value::Object(value))
                    .collect(),
            ))
        }
    }
}

fn check_ref_member(
    map: &Map<String, Value>,
    member: &str,
    expected: &str,
    code: &'static str,
    path: &str,
) -> Result<(), StructuralIrError> {
    let member_path = pointer(path, member);
    if map.get(member).and_then(Value::as_str) != Some(expected) {
        return Err(codec_error(
            code,
            member_path,
            "typed ref member does not match the exact target",
            expected.to_owned(),
            actual_member(map.get(member)),
        ));
    }
    Ok(())
}

fn decode_ref(
    link: &CodecLinkType,
    wire: &Value,
    path: &str,
) -> Result<WireRef, StructuralIrError> {
    let Some(record) = wire.as_object() else {
        return Err(codec_error(
            "invalid_value",
            path,
            "typed ref must be a JSON object",
            "ref object",
            json_type(wire),
        ));
    };
    check_unknown(record, &REF_KEYS, path)?;
    let target = &link.target;
    check_ref_member(record, "kind", target.kind.as_str(), "wrong_ref_kind", path)?;
    check_ref_member(
        record,
        "identity",
        &target.identity,
        "wrong_ref_identity",
        path,
    )?;
    check_ref_member(
        record,
        "version",
        &target.version,
        "wrong_ref_version",
        path,
    )?;
    let key_path = pointer(path, "key");
    let Some(wire_key) = record.get("key") else {
        return Err(codec_error(
            "invalid_key_shape",
            key_path,
            "typed ref key is required",
            "declared key shape",
            "missing",
        ));
    };
    let key = decode_key(link.key_shape.as_ref(), wire_key, &key_path)?;
    Ok(WireRef {
        kind: target.kind,
        identity: target.identity.clone(),
        version: target.version.clone(),
        key,
    })
}

fn encode_ref(
    link: &CodecLinkType,
    native: &WireRef,
    path: &str,
) -> Result<Map<String, Value>, StructuralIrError> {
    let target = &link.target;
    if native.kind != target.kind {
        return Err(codec_error(
            "wrong_ref_kind",
            pointer(path, "kind"),
            "native ref kind does not match the exact target",
            target.kind.as_str().to_owned(),
            "string",
        ));
    }
    if native.identity != target.identity {
        return Err(codec_error(
            "wrong_ref_identity",
            pointer(path, "identity"),
            "native ref identity does not match the exact target",
            target.identity.clone(),
            "string",
        ));
    }
    if native.version != target.version {
        return Err(codec_error(
            "wrong_ref_version",
            pointer(path, "version"),
            "native ref version does not match the exact target",
            target.version.clone(),
            "string",
        ));
    }
    let wire_key = encode_key(link.key_shape.as_ref(), &native.key, &pointer(path, "key"))?;
    let wire = serde_json::json!({
        "kind": target.kind.as_str(),
        "identity": target.identity,
        "version": target.version,
        "key": wire_key,
    });
    decode_ref(link, &wire, path)?;
    Ok(wire.as_object().expect("built ref object").clone())
}

fn decode_key(
    shape: Option<&CodecKeyShape>,
    wire: &Value,
    path: &str,
) -> Result<NativeKey, StructuralIrError> {
    let Some(shape) = shape else {
        return Err(codec_error(
            "unsupported_descriptor",
            path,
            "target key shape is required by the exact definition",
            "declared key shape",
            "missing",
        ));
    };
    match shape {
        CodecKeyShape::Scalar(scalar) => Ok(NativeKey::Scalar(Box::new(decode_scalar(
            scalar, wire, path,
        )?))),
        CodecKeyShape::Composite(members) => {
            let Some(record) = wire.as_object() else {
                return Err(codec_error(
                    "invalid_key_shape",
                    path,
                    "composite key must be a JSON object",
                    "declared key members",
                    json_type(wire),
                ));
            };
            let declared: Vec<&str> = members.iter().map(|(name, _)| name.as_str()).collect();
            if record.len() != declared.len()
                || declared.iter().any(|name| !record.contains_key(*name))
            {
                return Err(codec_error(
                    "invalid_key_shape",
                    path,
                    "composite key members must match the exact declared shape",
                    "exact key members",
                    "object",
                ));
            }
            let mut native = BTreeMap::new();
            for (name, scalar) in members {
                native.insert(
                    name.clone(),
                    decode_scalar(scalar, &record[name], &pointer(path, name))?,
                );
            }
            Ok(NativeKey::Composite(native))
        }
    }
}

fn encode_key(
    shape: Option<&CodecKeyShape>,
    native: &NativeKey,
    path: &str,
) -> Result<Value, StructuralIrError> {
    let Some(shape) = shape else {
        return Err(codec_error(
            "unsupported_descriptor",
            path,
            "target key shape is required by the exact definition",
            "declared key shape",
            "missing",
        ));
    };
    match (shape, native) {
        (CodecKeyShape::Scalar(scalar), NativeKey::Scalar(value)) => {
            encode_scalar(scalar, value, path)
        }
        (CodecKeyShape::Composite(members), NativeKey::Composite(record)) => {
            let declared: Vec<&str> = members.iter().map(|(name, _)| name.as_str()).collect();
            if record.len() != declared.len()
                || declared.iter().any(|name| !record.contains_key(*name))
            {
                return Err(codec_error(
                    "invalid_key_shape",
                    path,
                    "composite key members must match the exact declared shape",
                    "exact key members",
                    "object",
                ));
            }
            let mut wire = Map::new();
            for (name, scalar) in members {
                wire.insert(
                    name.clone(),
                    encode_scalar(scalar, &record[name], &pointer(path, name))?,
                );
            }
            Ok(Value::Object(wire))
        }
        (CodecKeyShape::Composite(_), NativeKey::Scalar(value)) => Err(codec_error(
            "invalid_key_shape",
            path,
            "composite key must be a native mapping",
            "declared key members",
            native_type_name(value),
        )),
        (CodecKeyShape::Scalar(_), NativeKey::Composite(_)) => Err(codec_error(
            "invalid_key_shape",
            path,
            "scalar key must be a native scalar value",
            "declared key scalar",
            "object",
        )),
    }
}
