use super::behavior_common::{
    array, behavior_string, invalid_value, object_record, value_description,
};
use super::behavior_types::{
    ApprovalComparison, ApprovalComparisonOperator, ApprovalDefinition, ApprovalField,
    ApprovalLiteral, ApprovalLiteralValue, ApprovalOperand, ApprovalPredicate,
    BehaviorDescriptorKind, BehaviorParameter, BehaviorTypeDescriptor,
};
use super::structural_common::{diagnostic, pointer, Context, StructuralIrError};
use super::structural_ir::StructuralIrDocument;
use super::structural_types::{ScalarName, StructuralField, StructuralFieldType, StructuralKey};
use serde_json::{Number, Value};
use std::collections::HashMap;

const OPERATORS: &[&str] = &["!=", "<", "<=", "==", ">", ">="];
const LITERAL_TYPES: &[&str] = &["bool", "float", "int", "str"];

pub(super) fn parse_approval(
    raw: &Value,
    path: &str,
    params: &[BehaviorParameter],
    structural: &StructuralIrDocument,
    identity: &str,
    version: &str,
    owner: &StructuralKey,
) -> Result<ApprovalDefinition, StructuralIrError> {
    let context = Context::definition(identity, version, "Action", owner);
    let item = object_record(
        raw,
        path,
        &["role", "selfApproval", "when"],
        context,
        "approval record",
    )?;
    let role = behavior_string(
        item.get("role").expect("required role"),
        &pointer(path, "role"),
        context,
    )?;
    let self_approval_raw = item.get("selfApproval").expect("required selfApproval");
    let Some(self_approval) = self_approval_raw.as_bool() else {
        return Err(invalid_value(
            "selfApproval must be a boolean.",
            &pointer(path, "selfApproval"),
            "boolean",
            value_description(self_approval_raw),
            context,
        ));
    };
    let when = parse_predicate(
        item.get("when").expect("required when"),
        &pointer(path, "when"),
        params,
        structural,
        context,
    )?;
    Ok(ApprovalDefinition {
        role,
        self_approval,
        when,
    })
}

fn parse_predicate(
    root: &Value,
    root_path: &str,
    params: &[BehaviorParameter],
    structural: &StructuralIrDocument,
    context: Context<'_>,
) -> Result<ApprovalPredicate, StructuralIrError> {
    enum Step<'a> {
        Visit(&'a Value, String),
        BuildGroup { op: &'static str, count: usize },
        BuildNot,
    }

    let by_name: HashMap<&str, &BehaviorTypeDescriptor> = params
        .iter()
        .map(|param| (param.name.as_str(), &param.type_descriptor))
        .collect();
    let mut stack = vec![Step::Visit(root, root_path.to_owned())];
    let mut results = Vec::new();
    while let Some(step) = stack.pop() {
        match step {
            Step::BuildGroup { op, count } => {
                let start = results.len() - count;
                let parts = results.split_off(start);
                results.push(if op == "all" {
                    ApprovalPredicate::All(parts)
                } else {
                    ApprovalPredicate::Any(parts)
                });
            }
            Step::BuildNot => {
                let operand = results.pop().expect("not child was parsed");
                results.push(ApprovalPredicate::Not(Box::new(operand)));
            }
            Step::Visit(raw, path) => {
                let Some(node) = raw.as_object() else {
                    return Err(invalid_value(
                        "approval predicate must be an object.",
                        &path,
                        "object",
                        value_description(raw),
                        context,
                    ));
                };
                let Some(op_raw) = node.get("op") else {
                    return Err(diagnostic(
                        "missing_behavior_field",
                        pointer(&path, "op"),
                        "required property is missing from approval predicate.",
                        context,
                        Some("present property".to_owned()),
                        Some("missing".to_owned()),
                    ));
                };
                let Some(op) = op_raw.as_str() else {
                    return Err(invalid_value(
                        "approval op must be a string.",
                        &pointer(&path, "op"),
                        "predicate tag",
                        value_description(op_raw),
                        context,
                    ));
                };
                match op {
                    "compare" => {
                        let item = object_record(
                            raw,
                            &path,
                            &["op", "operator", "left", "right"],
                            context,
                            "approval comparison",
                        )?;
                        let operator_raw = item.get("operator").expect("required operator");
                        let Some(operator_text) = operator_raw
                            .as_str()
                            .filter(|value| OPERATORS.contains(value))
                        else {
                            return Err(invalid_value(
                                "unknown approval comparison operator.",
                                &pointer(&path, "operator"),
                                OPERATORS.join(", "),
                                value_description(operator_raw),
                                context,
                            ));
                        };
                        let operator = match operator_text {
                            ">" => ApprovalComparisonOperator::GreaterThan,
                            ">=" => ApprovalComparisonOperator::GreaterThanOrEqual,
                            "<" => ApprovalComparisonOperator::LessThan,
                            "<=" => ApprovalComparisonOperator::LessThanOrEqual,
                            "==" => ApprovalComparisonOperator::Equal,
                            "!=" => ApprovalComparisonOperator::NotEqual,
                            _ => unreachable!("operator was checked against the closed list"),
                        };
                        let left = parse_field(
                            item.get("left").expect("required left"),
                            &pointer(&path, "left"),
                            &by_name,
                            structural,
                            context,
                        )?;
                        let right_path = pointer(&path, "right");
                        let right_raw = item.get("right").expect("required right");
                        let right = match operand_kind(right_raw, &right_path, context)? {
                            "field" => ApprovalOperand::Field(parse_field(
                                right_raw,
                                &right_path,
                                &by_name,
                                structural,
                                context,
                            )?),
                            "literal" => ApprovalOperand::Literal(parse_literal(
                                right_raw,
                                &right_path,
                                context,
                            )?),
                            _ => unreachable!("operand kind was checked against the closed list"),
                        };
                        let right_scalar = match &right {
                            ApprovalOperand::Field(field) => field.scalar_type,
                            ApprovalOperand::Literal(literal) => literal.scalar_type,
                        };
                        if left.scalar_type != right_scalar {
                            return Err(invalid_value(
                                "approval operands must have the same exact scalar type.",
                                &right_path,
                                left.scalar_type.as_str(),
                                right_scalar.as_str(),
                                context,
                            ));
                        }
                        if matches!(
                            operator,
                            ApprovalComparisonOperator::GreaterThan
                                | ApprovalComparisonOperator::GreaterThanOrEqual
                                | ApprovalComparisonOperator::LessThan
                                | ApprovalComparisonOperator::LessThanOrEqual
                        ) && !matches!(left.scalar_type, ScalarName::Int | ScalarName::Float)
                        {
                            return Err(invalid_value(
                                "ordered approval operators require int or float operands.",
                                &pointer(&path, "operator"),
                                "float or int",
                                left.scalar_type.as_str(),
                                context,
                            ));
                        }
                        results.push(ApprovalPredicate::Compare(ApprovalComparison {
                            operator,
                            left,
                            right,
                        }));
                    }
                    "all" | "any" => {
                        let item = object_record(
                            raw,
                            &path,
                            &["op", "parts"],
                            context,
                            "approval predicate group",
                        )?;
                        let parts_path = pointer(&path, "parts");
                        let parts = array(
                            item.get("parts").expect("required parts"),
                            &parts_path,
                            "approval predicate parts",
                            context,
                        )?;
                        if parts.len() < 2 {
                            return Err(invalid_value(
                                "all and any require at least two predicate parts.",
                                &parts_path,
                                "at least two predicates",
                                parts.len().to_string(),
                                context,
                            ));
                        }
                        stack.push(Step::BuildGroup {
                            op: if op == "all" { "all" } else { "any" },
                            count: parts.len(),
                        });
                        for (index, child) in parts.iter().enumerate().rev() {
                            stack.push(Step::Visit(child, pointer(&parts_path, index)));
                        }
                    }
                    "not" => {
                        let item = object_record(
                            raw,
                            &path,
                            &["op", "operand"],
                            context,
                            "approval negation",
                        )?;
                        stack.push(Step::BuildNot);
                        stack.push(Step::Visit(
                            item.get("operand").expect("required operand"),
                            pointer(&path, "operand"),
                        ));
                    }
                    _ => {
                        return Err(invalid_value(
                            "unknown approval predicate operator.",
                            &pointer(&path, "op"),
                            "all, any, compare, or not",
                            op,
                            context,
                        ));
                    }
                }
            }
        }
    }
    Ok(results.pop().expect("one approval predicate was parsed"))
}

fn operand_kind<'a>(
    raw: &'a Value,
    path: &str,
    context: Context<'_>,
) -> Result<&'a str, StructuralIrError> {
    let Some(item) = raw.as_object() else {
        return Err(invalid_value(
            "approval operand must be an object.",
            path,
            "object",
            value_description(raw),
            context,
        ));
    };
    let Some(kind) = item.get("kind") else {
        return Err(diagnostic(
            "missing_behavior_field",
            pointer(path, "kind"),
            "required property is missing from approval operand.",
            context,
            Some("present property".to_owned()),
            Some("missing".to_owned()),
        ));
    };
    let Some(kind) = kind
        .as_str()
        .filter(|value| ["field", "literal"].contains(value))
    else {
        return Err(invalid_value(
            "unknown approval operand kind.",
            &pointer(path, "kind"),
            "field or literal",
            value_description(kind),
            context,
        ));
    };
    Ok(kind)
}

fn parse_field(
    raw: &Value,
    path: &str,
    params: &HashMap<&str, &BehaviorTypeDescriptor>,
    structural: &StructuralIrDocument,
    context: Context<'_>,
) -> Result<ApprovalField, StructuralIrError> {
    let item = object_record(
        raw,
        path,
        &["kind", "parameter", "path"],
        context,
        "approval field operand",
    )?;
    let kind = item.get("kind").expect("required field kind");
    if kind.as_str() != Some("field") {
        return Err(invalid_value(
            "approval left operand must be a field.",
            &pointer(path, "kind"),
            "field",
            value_description(kind),
            context,
        ));
    }
    let parameter = behavior_string(
        item.get("parameter").expect("required parameter"),
        &pointer(path, "parameter"),
        context,
    )?;
    let Some(descriptor) = params.get(parameter.as_str()) else {
        let mut expected: Vec<_> = params.keys().copied().collect();
        expected.sort_unstable();
        return Err(invalid_value(
            "approval field names an undeclared parameter.",
            &pointer(path, "parameter"),
            expected.join(", "),
            parameter,
            context,
        ));
    };
    let path_raw = item.get("path").expect("required field path");
    let path_parts = string_sequence(path_raw, &pointer(path, "path"), context)?;
    let scalar_type = resolve_parameter_scalar(descriptor, &path_parts, structural, path, context)?;
    Ok(ApprovalField {
        parameter,
        path: path_parts,
        scalar_type,
    })
}

fn parse_literal(
    raw: &Value,
    path: &str,
    context: Context<'_>,
) -> Result<ApprovalLiteral, StructuralIrError> {
    let item = object_record(
        raw,
        path,
        &["kind", "type", "value"],
        context,
        "approval literal operand",
    )?;
    let kind = item.get("kind").expect("required literal kind");
    if kind.as_str() != Some("literal") {
        return Err(invalid_value(
            "approval right operand kind is invalid.",
            &pointer(path, "kind"),
            "literal",
            value_description(kind),
            context,
        ));
    }
    let type_path = pointer(path, "type");
    let descriptor = object_record(
        item.get("type").expect("required literal type"),
        &type_path,
        &["kind", "name"],
        context,
        "approval literal type",
    )?;
    let kind_raw = descriptor.get("kind").expect("required literal type kind");
    let name_raw = descriptor.get("name").expect("required literal type name");
    let Some(name) = name_raw
        .as_str()
        .filter(|value| LITERAL_TYPES.contains(value))
    else {
        return Err(invalid_value(
            "approval literal type is unsupported.",
            &type_path,
            LITERAL_TYPES.join(", "),
            value_description(name_raw),
            context,
        ));
    };
    if kind_raw.as_str() != Some("scalar") {
        return Err(invalid_value(
            "approval literal type is unsupported.",
            &type_path,
            LITERAL_TYPES.join(", "),
            value_description(name_raw),
            context,
        ));
    }
    let scalar_type = ScalarName::parse(name).expect("literal scalar name was checked");
    let value = item.get("value").expect("required literal value");
    let literal_value = match scalar_type {
        ScalarName::Bool => value.as_bool().map(ApprovalLiteralValue::Bool),
        ScalarName::Int => value
            .as_number()
            .and_then(normalize_integer_number)
            .map(ApprovalLiteralValue::Int),
        ScalarName::Float => value
            .as_number()
            .and_then(normalize_float_number)
            .map(ApprovalLiteralValue::Float),
        ScalarName::Str => value
            .as_str()
            .map(|text| ApprovalLiteralValue::Str(text.to_owned())),
        ScalarName::Bytes => None,
    };
    let Some(literal_value) = literal_value else {
        return Err(invalid_value(
            "approval literal JSON value does not match its exact scalar type.",
            &pointer(path, "value"),
            scalar_type.as_str(),
            value_description(value),
            context,
        ));
    };
    Ok(ApprovalLiteral {
        scalar_type,
        value: literal_value,
    })
}

fn resolve_parameter_scalar(
    descriptor: &BehaviorTypeDescriptor,
    path_parts: &[String],
    structural: &StructuralIrDocument,
    field_path: &str,
    context: Context<'_>,
) -> Result<ScalarName, StructuralIrError> {
    let Some(mut fields) = fields_for_behavior_type(descriptor, structural) else {
        if let BehaviorTypeDescriptor::Scalar(scalar) = descriptor {
            if path_parts.is_empty() {
                return Ok(*scalar);
            }
            return Err(invalid_value(
                "approval field path continues through a scalar.",
                &pointer(field_path, "path"),
                "empty path for scalar parameter",
                path_parts.join("."),
                context,
            ));
        }
        return Err(invalid_value(
            "approval field path must resolve to a scalar.",
            &pointer(field_path, "path"),
            "non-empty scalar field path",
            path_parts.join("."),
            context,
        ));
    };
    for (index, segment) in path_parts.iter().enumerate() {
        let Some(field) = fields.iter().find(|field| field.name == *segment) else {
            let expected = fields
                .iter()
                .map(|field| field.name.as_str())
                .collect::<Vec<_>>()
                .join(", ");
            return Err(invalid_value(
                "approval field path names no declared field.",
                &pointer(field_path, "path"),
                expected,
                segment.clone(),
                context,
            ));
        };
        if index + 1 == path_parts.len() {
            if let StructuralFieldType::Scalar(scalar) = &field.field_type {
                return Ok(*scalar);
            }
            return Err(invalid_value(
                "approval field path must resolve to a scalar.",
                &pointer(field_path, "path"),
                "scalar field",
                field_type_name(&field.field_type),
                context,
            ));
        }
        let Some(next_fields) = fields_for_field_type(&field.field_type, structural) else {
            return Err(invalid_value(
                "approval field path continues through a scalar.",
                &pointer(field_path, "path"),
                "structured field",
                segment.clone(),
                context,
            ));
        };
        fields = next_fields;
    }
    Err(invalid_value(
        "approval field path must resolve to a scalar.",
        &pointer(field_path, "path"),
        "non-empty scalar field path",
        path_parts.join("."),
        context,
    ))
}

fn fields_for_behavior_type<'a>(
    descriptor: &BehaviorTypeDescriptor,
    structural: &'a StructuralIrDocument,
) -> Option<&'a [StructuralField]> {
    match descriptor {
        BehaviorTypeDescriptor::Scalar(_) => None,
        BehaviorTypeDescriptor::Reference { kind, target } => match kind {
            BehaviorDescriptorKind::ObjectRef | BehaviorDescriptorKind::ObjectType => structural
                .object_type(&target.identity, &target.version)
                .map(|definition| definition.fields.as_slice()),
            BehaviorDescriptorKind::ValueRef => structural
                .value(&target.identity, &target.version)
                .map(|definition| definition.fields.as_slice()),
        },
    }
}

fn fields_for_field_type<'a>(
    field_type: &'a StructuralFieldType,
    structural: &'a StructuralIrDocument,
) -> Option<&'a [StructuralField]> {
    match field_type {
        StructuralFieldType::Scalar(_)
        | StructuralFieldType::Int64
        | StructuralFieldType::Decimal { .. }
        | StructuralFieldType::Money { .. }
        | StructuralFieldType::Date
        | StructuralFieldType::Instant
        | StructuralFieldType::Duration
        | StructuralFieldType::Enum { .. } => None,
        StructuralFieldType::InlineValue(fields) => Some(fields),
        StructuralFieldType::ValueRef(key) => structural
            .value(&key.identity, &key.version)
            .map(|definition| definition.fields.as_slice()),
    }
}

fn string_sequence(
    raw: &Value,
    path: &str,
    context: Context<'_>,
) -> Result<Vec<String>, StructuralIrError> {
    let values = array(raw, path, "ordered string sequence", context)?;
    values
        .iter()
        .enumerate()
        .map(|(index, value)| behavior_string(value, &pointer(path, index), context))
        .collect()
}

fn normalize_integer_number(number: &Number) -> Option<Number> {
    const MAX_SAFE_INTEGER: f64 = 9_007_199_254_740_991.0;
    let value = number.as_f64()?;
    if !value.is_finite() || value.fract() != 0.0 || value.abs() > MAX_SAFE_INTEGER {
        return None;
    }
    Some(Number::from(value as i64))
}

fn normalize_float_number(number: &Number) -> Option<Number> {
    let value = number.as_f64()?;
    if !value.is_finite() {
        return None;
    }
    Number::from_f64(if value == 0.0 { 0.0 } else { value })
}

fn field_type_name(field_type: &StructuralFieldType) -> &'static str {
    match field_type {
        StructuralFieldType::Scalar(_) => "scalar",
        StructuralFieldType::Int64
        | StructuralFieldType::Decimal { .. }
        | StructuralFieldType::Money { .. }
        | StructuralFieldType::Date
        | StructuralFieldType::Instant
        | StructuralFieldType::Duration => "typed scalar",
        StructuralFieldType::Enum { .. } => "enum",
        StructuralFieldType::InlineValue(_) => "inline Value",
        StructuralFieldType::ValueRef(_) => "Value reference",
    }
}
