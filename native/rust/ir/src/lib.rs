//! Reads the `codology.ir.minimal/1` document shape without embedding metadata in the crate.
//!
//! Unknown top-level keys are tolerated for forward-compatible reading. Object type ownership is
//! taken from each object's `owner.identity` fact. A field whose `required` fact is absent stays
//! `None`: minimal IR v1 does not emit that fact for Product fields, and a downstream wire codec,
//! not this reader, owns any defaulting policy.
//!
//! Interface conformance checks require declared field names and logical types. Required/nullable
//! conformance is not inferred because object type fields may omit those facts in minimal IR v1.
//! Object types, interfaces, and compositions all carry an owner and are checked against that
//! owner's exact module export inventory. Absent `links` means an empty list: the corpus omits it
//! for linkless types. Corpus/IR digest pins provide tamper evidence for omissions; codecs and
//! consumers must still reject payload references to undeclared links. `implements` may be absent.

mod behavior_approval;
mod behavior_common;
mod behavior_ir;
mod behavior_parser;
mod behavior_types;
mod behavior_validation;
mod structural_codec;
mod structural_codec_containers;
mod structural_codec_scalars;
mod structural_codec_types;
mod structural_common;
mod structural_fields;
mod structural_graph;
mod structural_ir;
mod structural_json;
mod structural_parser;
mod structural_payload_validation;
mod structural_types;

pub use behavior_ir::BehaviorIrDocument;
pub use behavior_types::{
    ActionDefinition, ApprovalComparison, ApprovalComparisonOperator, ApprovalDefinition,
    ApprovalField, ApprovalLiteral, ApprovalLiteralValue, ApprovalOperand, ApprovalPredicate,
    BehaviorDefinitionRef, BehaviorDescriptorKind, BehaviorKind, BehaviorParameter,
    BehaviorReference, BehaviorTypeDescriptor, CommitRequirement, EffectDefinition,
    FunctionDefinition,
};
pub use structural_codec::{
    canonical_wire_bytes, decode_payload, decode_payload_str, encode_payload,
};
pub use structural_codec_types::{
    codec_definition_from_structural, CodecCollectionType, CodecDefinition, CodecEnumType,
    CodecField, CodecFieldType, CodecKeyShape, CodecLinkType, CodecScalarType, CodecValueType,
    CollectionKind, Duration, ExactDate, ExactDecimal, ExactInstant, FieldState, Money, NativeKey,
    NativeRecord, NativeValue, WireRef, WIRE_FORMAT,
};
pub use structural_common::StructuralIrError;
pub use structural_ir::StructuralIrDocument;
pub use structural_payload_validation::validate_scalar_payload;
pub use structural_types::{
    Cardinality, CompositionDefinition, DescriptorFormat, InterfaceDefinition,
    ObjectTypeDefinition, ScalarName, StructuralDefinitionRef, StructuralField,
    StructuralFieldType, StructuralKey, StructuralKind, StructuralLink, StructuralModule,
    StructuralReference, ValueDefinition, Visibility, DESCRIPTOR_IR_FORMAT_V1,
    DESCRIPTOR_IR_FORMAT_V2, STRUCTURAL_IR_FORMAT,
};

use std::collections::HashSet;
use std::fmt;

use serde::Deserialize;
use serde_json::{Map, Value};

const IR_FORMAT: &str = "codology.ir.minimal/1";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum IrError {
    Parse(String),
    WrongFormat {
        found: String,
    },
    DuplicateIdentity {
        identity: String,
        version: String,
        path: String,
    },
    MissingTarget {
        path: String,
        identity: String,
        version: String,
    },
    WrongKindTarget {
        path: String,
        expected: String,
        found: String,
    },
    MissingFact {
        path: String,
        fact: String,
    },
}

impl fmt::Display for IrError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Parse(message) => write!(formatter, "{message}"),
            Self::WrongFormat { found } => {
                write!(formatter, "$.irFormat: expected {IR_FORMAT}, found {found}")
            }
            Self::DuplicateIdentity {
                identity,
                version,
                path,
            } => write!(
                formatter,
                "{path}: duplicate definition identity {identity}@{version}"
            ),
            Self::MissingTarget {
                path,
                identity,
                version,
            } => write!(formatter, "{path}: missing target {identity}@{version}"),
            Self::WrongKindTarget {
                path,
                expected,
                found,
            } => write!(
                formatter,
                "{path}: expected target kind {expected}, found {found}"
            ),
            Self::MissingFact { path, fact } => write!(formatter, "{path}: missing fact {fact}"),
        }
    }
}

impl std::error::Error for IrError {}

#[derive(Debug, Clone, Deserialize)]
pub struct IrDocument {
    #[serde(rename = "irFormat")]
    pub ir_format: String,
    #[serde(rename = "objectTypes")]
    pub object_types: Vec<ObjectType>,
    pub modules: Vec<Module>,
    pub interfaces: Vec<Interface>,
    pub compositions: Vec<Composition>,
}

impl IrDocument {
    pub fn load_str(input: &str) -> Result<Self, IrError> {
        let value: Value = serde_json::from_str(input)
            .map_err(|error| IrError::Parse(format!("$: invalid JSON: {error}")))?;
        Self::from_value(value)
    }

    pub fn load_bytes(input: &[u8]) -> Result<Self, IrError> {
        let value: Value = serde_json::from_slice(input)
            .map_err(|error| IrError::Parse(format!("$: invalid JSON: {error}")))?;
        Self::from_value(value)
    }

    pub fn object_type(&self, identity: &str, version: &str) -> Option<&ObjectType> {
        self.object_types
            .iter()
            .find(|object_type| object_type.identity == identity && object_type.version == version)
    }

    pub fn owner(&self, identity: &str, version: &str) -> Option<&str> {
        self.object_type(identity, version)
            .map(|object_type| object_type.owner.identity.as_str())
    }

    fn from_value(value: Value) -> Result<Self, IrError> {
        let Value::Object(root) = value else {
            return Err(IrError::Parse("$: expected a JSON object".to_owned()));
        };

        let found_format = root
            .get("irFormat")
            .map(format_json_value)
            .unwrap_or_else(|| "<missing>".to_owned());
        if root.get("irFormat").and_then(Value::as_str) != Some(IR_FORMAT) {
            return Err(IrError::WrongFormat {
                found: found_format,
            });
        }

        validate_object_type_facts(&root)?;
        let document: Self = serde_json::from_value(Value::Object(root))
            .map_err(|error| IrError::Parse(format!("$: invalid document structure: {error}")))?;
        document.validate()?;
        Ok(document)
    }

    fn validate(&self) -> Result<(), IrError> {
        let mut object_type_identities = HashSet::with_capacity(self.object_types.len());
        for (index, object_type) in self.object_types.iter().enumerate() {
            if !object_type_identities
                .insert((object_type.identity.as_str(), object_type.version.as_str()))
            {
                return Err(IrError::DuplicateIdentity {
                    identity: object_type.identity.clone(),
                    version: object_type.version.clone(),
                    path: format!("$.objectTypes[{index}]"),
                });
            }
        }

        let mut interface_identities = HashSet::with_capacity(self.interfaces.len());
        for (index, interface) in self.interfaces.iter().enumerate() {
            if !interface_identities
                .insert((interface.identity.as_str(), interface.version.as_str()))
            {
                return Err(IrError::DuplicateIdentity {
                    identity: interface.identity.clone(),
                    version: interface.version.clone(),
                    path: format!("$.interfaces[{index}]"),
                });
            }
        }

        let mut composition_identities = HashSet::with_capacity(self.compositions.len());
        for (index, composition) in self.compositions.iter().enumerate() {
            if !composition_identities
                .insert((composition.identity.as_str(), composition.version.as_str()))
            {
                return Err(IrError::DuplicateIdentity {
                    identity: composition.identity.clone(),
                    version: composition.version.clone(),
                    path: format!("$.compositions[{index}]"),
                });
            }
        }

        for (index, object_type) in self.object_types.iter().enumerate() {
            self.validate_owner_export(
                "ObjectType",
                &object_type.identity,
                &object_type.version,
                &object_type.owner,
                &format!("$.objectTypes[{index}]"),
            )?;
            for (link_index, link) in object_type.links.iter().enumerate() {
                self.validate_link(
                    link,
                    &format!("$.objectTypes[{index}].links[{link_index}].target"),
                )?;
            }

            for (implementation_index, implementation) in object_type.implements.iter().enumerate()
            {
                let implementation_path =
                    format!("$.objectTypes[{index}].implements[{implementation_index}]");
                let Some(interface) = self.interfaces.iter().find(|interface| {
                    interface.identity == implementation.identity
                        && interface.version == implementation.version
                }) else {
                    return Err(IrError::MissingTarget {
                        path: implementation_path,
                        identity: implementation.identity.clone(),
                        version: implementation.version.clone(),
                    });
                };
                self.validate_interface_conformance(object_type, interface, index)?;
            }
        }

        for (index, interface) in self.interfaces.iter().enumerate() {
            self.validate_owner_export(
                "Interface",
                &interface.identity,
                &interface.version,
                &interface.owner,
                &format!("$.interfaces[{index}]"),
            )?;
        }

        for (index, composition) in self.compositions.iter().enumerate() {
            self.validate_owner_export(
                "Composition",
                &composition.identity,
                &composition.version,
                &composition.owner,
                &format!("$.compositions[{index}]"),
            )?;

            let contract_exists = self.interfaces.iter().any(|interface| {
                interface.identity == composition.contract.identity
                    && interface.version == composition.contract.version
            });
            if !contract_exists {
                return Err(IrError::MissingTarget {
                    path: format!("$.compositions[{index}].contract"),
                    identity: composition.contract.identity.clone(),
                    version: composition.contract.version.clone(),
                });
            }

            for (member_index, member) in composition.members.iter().enumerate() {
                let member_path = format!("$.compositions[{index}].members[{member_index}]");
                let Some(object_type) = self.object_types.iter().find(|object_type| {
                    object_type.identity == member.identity && object_type.version == member.version
                }) else {
                    if self.interfaces.iter().any(|interface| {
                        interface.identity == member.identity && interface.version == member.version
                    }) {
                        return Err(IrError::WrongKindTarget {
                            path: member_path,
                            expected: "ObjectType".to_owned(),
                            found: "Interface".to_owned(),
                        });
                    }
                    return Err(IrError::MissingTarget {
                        path: member_path,
                        identity: member.identity.clone(),
                        version: member.version.clone(),
                    });
                };
                let implements_contract = object_type.implements.iter().any(|implementation| {
                    implementation.identity == composition.contract.identity
                        && implementation.version == composition.contract.version
                });
                if !implements_contract {
                    return Err(IrError::MissingFact {
                        path: member_path,
                        fact: format!(
                            "member implements {}@{}",
                            composition.contract.identity, composition.contract.version
                        ),
                    });
                }
            }
        }

        Ok(())
    }

    fn validate_owner_export(
        &self,
        kind: &str,
        identity: &str,
        version: &str,
        owner: &Owner,
        entity_path: &str,
    ) -> Result<(), IrError> {
        let Some((module_index, module)) = self.modules.iter().enumerate().find(|(_, module)| {
            module.identity == owner.identity && module.version == owner.version
        }) else {
            return Err(IrError::MissingTarget {
                path: format!("{entity_path}.owner"),
                identity: owner.identity.clone(),
                version: owner.version.clone(),
            });
        };

        let Some((export_index, export)) = module
            .exports
            .iter()
            .enumerate()
            .find(|(_, export)| export.identity == identity && export.version == version)
        else {
            return Err(IrError::MissingTarget {
                path: format!("$.modules[{module_index}].exports"),
                identity: identity.to_owned(),
                version: version.to_owned(),
            });
        };

        if export.kind != kind {
            return Err(IrError::WrongKindTarget {
                path: format!("$.modules[{module_index}].exports[{export_index}].kind"),
                expected: kind.to_owned(),
                found: export.kind.clone(),
            });
        }

        Ok(())
    }

    fn validate_interface_conformance(
        &self,
        object_type: &ObjectType,
        interface: &Interface,
        object_type_index: usize,
    ) -> Result<(), IrError> {
        for interface_field in &interface.field_specs {
            let Some((field_index, object_field)) = object_type
                .fields
                .iter()
                .enumerate()
                .find(|(_, field)| field.name == interface_field.name)
            else {
                return Err(IrError::MissingFact {
                    path: format!("$.objectTypes[{object_type_index}].fields"),
                    fact: format!(
                        "interface field {} with logicalType {}",
                        interface_field.name, interface_field.logical_type
                    ),
                });
            };

            if object_field.logical_type != interface_field.logical_type {
                return Err(IrError::MissingFact {
                    path: format!(
                        "$.objectTypes[{object_type_index}].fields[{field_index}].logicalType"
                    ),
                    fact: format!(
                        "{} for interface field {}",
                        interface_field.logical_type, interface_field.name
                    ),
                });
            }
        }

        Ok(())
    }

    fn validate_link(&self, link: &Link, path: &str) -> Result<(), IrError> {
        let object_type_exists = self.object_types.iter().any(|object_type| {
            object_type.identity == link.target.identity
                && object_type.version == link.target.version
        });
        let interface_exists = self.interfaces.iter().any(|interface| {
            interface.identity == link.target.identity && interface.version == link.target.version
        });

        let matching_kind_exists = match link.target.kind.as_str() {
            "ObjectType" => object_type_exists,
            "Interface" => interface_exists,
            _ => false,
        };
        if matching_kind_exists {
            return Ok(());
        }

        let found_kind = match link.target.kind.as_str() {
            "ObjectType" if interface_exists => Some("Interface"),
            "Interface" if object_type_exists => Some("ObjectType"),
            _ if object_type_exists => Some("ObjectType"),
            _ if interface_exists => Some("Interface"),
            _ => None,
        };
        if let Some(found) = found_kind {
            return Err(IrError::WrongKindTarget {
                path: path.to_owned(),
                expected: link.target.kind.clone(),
                found: found.to_owned(),
            });
        }

        Err(IrError::MissingTarget {
            path: path.to_owned(),
            identity: link.target.identity.clone(),
            version: link.target.version.clone(),
        })
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct ObjectType {
    pub identity: String,
    pub version: String,
    pub kind: String,
    pub owner: Owner,
    pub exported: bool,
    pub fields: Vec<Field>,
    #[serde(default)]
    pub links: Vec<Link>,
    #[serde(default)]
    pub implements: Vec<Reference>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Owner {
    pub identity: String,
    pub version: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Field {
    pub name: String,
    #[serde(rename = "logicalType")]
    pub logical_type: String,
    pub required: Option<bool>,
    pub nullable: Option<bool>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Link {
    pub name: String,
    pub cardinality: String,
    pub required: bool,
    pub navigable: bool,
    pub visibility: String,
    pub target: LinkTarget,
}

#[derive(Debug, Clone, Deserialize)]
pub struct LinkTarget {
    pub kind: String,
    pub identity: String,
    pub version: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Reference {
    pub identity: String,
    pub version: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Module {
    pub identity: String,
    pub version: String,
    pub exports: Vec<Export>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Export {
    pub identity: String,
    pub version: String,
    pub kind: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Interface {
    pub identity: String,
    pub version: String,
    pub kind: String,
    pub owner: Owner,
    pub exported: bool,
    #[serde(rename = "fieldSpecs")]
    pub field_specs: Vec<Field>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Composition {
    pub identity: String,
    pub version: String,
    pub kind: String,
    pub owner: Owner,
    pub exported: bool,
    pub contract: Reference,
    pub members: Vec<Reference>,
}

fn validate_object_type_facts(root: &Map<String, Value>) -> Result<(), IrError> {
    let Some(object_types) = root.get("objectTypes").and_then(Value::as_array) else {
        return Err(IrError::Parse(
            "$.objectTypes: expected an array".to_owned(),
        ));
    };

    for (index, value) in object_types.iter().enumerate() {
        let path = format!("$.objectTypes[{index}]");
        let Some(object_type) = value.as_object() else {
            return Err(IrError::Parse(format!("{path}: expected an object")));
        };
        require_nonempty_string(object_type, "identity", &path)?;
        require_nonempty_string(object_type, "version", &path)?;
        if !object_type
            .get("fields")
            .is_some_and(|fields| fields.is_array())
        {
            return Err(IrError::MissingFact {
                path: format!("{path}.fields"),
                fact: "fields".to_owned(),
            });
        }

        let owner_path = format!("{path}.owner");
        let Some(owner) = object_type.get("owner").and_then(Value::as_object) else {
            return Err(IrError::MissingFact {
                path: owner_path,
                fact: "owner".to_owned(),
            });
        };
        require_nonempty_string(owner, "identity", &owner_path)?;
        require_nonempty_string(owner, "version", &owner_path)?;
    }

    Ok(())
}

fn require_nonempty_string(
    object: &Map<String, Value>,
    key: &str,
    parent_path: &str,
) -> Result<(), IrError> {
    if object
        .get(key)
        .and_then(Value::as_str)
        .is_some_and(|value| !value.is_empty())
    {
        return Ok(());
    }

    let path = format!("{parent_path}.{key}");
    Err(IrError::MissingFact {
        path,
        fact: key.to_owned(),
    })
}

fn format_json_value(value: &Value) -> String {
    value
        .as_str()
        .map_or_else(|| value.to_string(), ToOwned::to_owned)
}

#[cfg(test)]
mod tests;

#[cfg(test)]
mod structural_json_depth_tests;
#[cfg(test)]
#[path = "structural_tests.rs"]
mod structural_tests;
