use super::structural_common::{Context, StructuralIrError};
use super::structural_graph::validate_graph;
use super::structural_parser::{
    parse_compositions, parse_extensions, parse_interfaces, parse_modules, parse_object_types,
    parse_values,
};
use super::structural_types::{
    CompositionDefinition, DescriptorFormat, InterfaceDefinition, ObjectTypeDefinition,
    StructuralDefinition, StructuralDefinitionRef, StructuralModule, ValueDefinition,
    DESCRIPTOR_IR_FORMAT_V1, DESCRIPTOR_IR_FORMAT_V2, STRUCTURAL_IR_FORMAT,
};
use crate::structural_json;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StructuralIrDocument {
    descriptor_format: DescriptorFormat,
    modules: Vec<StructuralModule>,
    object_types: Vec<ObjectTypeDefinition>,
    values: Vec<ValueDefinition>,
    interfaces: Vec<InterfaceDefinition>,
    compositions: Vec<CompositionDefinition>,
}

impl StructuralIrDocument {
    pub fn load_str(input: &str) -> Result<Self, StructuralIrError> {
        let root = structural_json::parse(input).map_err(|issue| {
            StructuralIrError::new(
                issue.code,
                issue.path,
                issue.message,
                issue.identity,
                issue.version,
                None,
                None,
                issue.expected,
                issue.actual,
            )
        })?;
        Self::from_value(&root)
    }

    pub(super) fn from_value(value: &serde_json::Value) -> Result<Self, StructuralIrError> {
        let root = super::structural_common::object(
            value,
            "",
            &[
                "irFormat",
                "descriptorFormat",
                "modules",
                "objectTypes",
                "values",
                "interfaces",
                "compositions",
                "extensions",
            ],
            &[
                "irFormat",
                "modules",
                "objectTypes",
                "values",
                "interfaces",
                "compositions",
            ],
            Context::default(),
        )?;
        let format = super::structural_common::text(
            root.get("irFormat").expect("required root format"),
            "/irFormat",
            Context::default(),
        )?;
        if format != STRUCTURAL_IR_FORMAT {
            return Err(super::structural_common::diagnostic(
                "unsupported_ir_format",
                "/irFormat",
                "reader accepts only the exact structural IR /2 profile.",
                Context::default(),
                Some(STRUCTURAL_IR_FORMAT.to_owned()),
                Some("string".to_owned()),
            ));
        }
        let descriptor_format = match root.get("descriptorFormat") {
            None => DescriptorFormat::V1,
            Some(value) => {
                let raw = value.as_str().ok_or_else(|| {
                    super::structural_common::diagnostic(
                        "invalid_descriptor",
                        "/descriptorFormat",
                        "descriptorFormat must be a string.",
                        Context::default(),
                        Some(format!(
                            "{DESCRIPTOR_IR_FORMAT_V1} or {DESCRIPTOR_IR_FORMAT_V2}"
                        )),
                        Some(super::structural_common::json_type(value).to_owned()),
                    )
                })?;
                DescriptorFormat::parse(raw).ok_or_else(|| {
                    super::structural_common::diagnostic(
                        "unsupported_descriptor_format",
                        "/descriptorFormat",
                        "reader accepts only the exact descriptor profiles it defines.",
                        Context::default(),
                        Some(format!(
                            "{DESCRIPTOR_IR_FORMAT_V1} or {DESCRIPTOR_IR_FORMAT_V2}"
                        )),
                        Some("string".to_owned()),
                    )
                })?
            }
        };
        if let Some(extensions) = root.get("extensions") {
            parse_extensions(extensions)?;
        }

        let modules = parse_modules(root.get("modules").expect("required modules"))?;
        let mut pending = Vec::new();
        let mut definitions = Vec::new();
        definitions.extend(parse_object_types(
            root.get("objectTypes").expect("required objectTypes"),
            &mut pending,
            descriptor_format,
        )?);
        definitions.extend(parse_values(
            root.get("values").expect("required values"),
            &mut pending,
            descriptor_format,
        )?);
        definitions.extend(parse_interfaces(
            root.get("interfaces").expect("required interfaces"),
            &mut pending,
            descriptor_format,
        )?);
        definitions.extend(parse_compositions(
            root.get("compositions").expect("required compositions"),
            &mut pending,
        )?);
        validate_graph(&modules, &definitions, &pending)?;

        let mut document = Self {
            descriptor_format,
            modules: modules.into_iter().map(|parsed| parsed.module).collect(),
            object_types: Vec::new(),
            values: Vec::new(),
            interfaces: Vec::new(),
            compositions: Vec::new(),
        };
        for parsed in definitions {
            match parsed.definition {
                StructuralDefinition::ObjectType(definition) => {
                    document.object_types.push(definition)
                }
                StructuralDefinition::Value(definition) => document.values.push(definition),
                StructuralDefinition::Interface(definition) => document.interfaces.push(definition),
                StructuralDefinition::Composition(definition) => {
                    document.compositions.push(definition)
                }
            }
        }
        document.modules.sort_by_key(StructuralModule::key);
        document.object_types.sort_by_key(ObjectTypeDefinition::key);
        document.values.sort_by_key(ValueDefinition::key);
        document.interfaces.sort_by_key(InterfaceDefinition::key);
        document
            .compositions
            .sort_by_key(CompositionDefinition::key);
        Ok(document)
    }

    pub fn load_bytes(input: &[u8]) -> Result<Self, StructuralIrError> {
        let source = std::str::from_utf8(input).map_err(|_| {
            StructuralIrError::new(
                "invalid_json",
                "",
                "document bytes are not valid UTF-8.",
                None,
                None,
                None,
                None,
                Some("UTF-8".to_owned()),
                Some("invalid UTF-8".to_owned()),
            )
        })?;
        Self::load_str(source)
    }

    pub fn descriptor_format(&self) -> DescriptorFormat {
        self.descriptor_format
    }

    pub fn modules(&self) -> &[StructuralModule] {
        &self.modules
    }

    pub fn object_types(&self) -> &[ObjectTypeDefinition] {
        &self.object_types
    }

    pub fn values(&self) -> &[ValueDefinition] {
        &self.values
    }

    pub fn interfaces(&self) -> &[InterfaceDefinition] {
        &self.interfaces
    }

    pub fn compositions(&self) -> &[CompositionDefinition] {
        &self.compositions
    }

    pub fn lookup(&self, identity: &str, version: &str) -> Option<StructuralDefinitionRef<'_>> {
        if let Some(definition) = self.object_type(identity, version) {
            return Some(StructuralDefinitionRef::ObjectType(definition));
        }
        if let Some(definition) = self.value(identity, version) {
            return Some(StructuralDefinitionRef::Value(definition));
        }
        if let Some(definition) = self.interface(identity, version) {
            return Some(StructuralDefinitionRef::Interface(definition));
        }
        self.composition(identity, version)
            .map(StructuralDefinitionRef::Composition)
    }

    pub fn object_type(&self, identity: &str, version: &str) -> Option<&ObjectTypeDefinition> {
        self.object_types
            .iter()
            .find(|definition| definition.identity == identity && definition.version == version)
    }

    pub fn value(&self, identity: &str, version: &str) -> Option<&ValueDefinition> {
        self.values
            .iter()
            .find(|definition| definition.identity == identity && definition.version == version)
    }

    pub fn interface(&self, identity: &str, version: &str) -> Option<&InterfaceDefinition> {
        self.interfaces
            .iter()
            .find(|definition| definition.identity == identity && definition.version == version)
    }

    pub fn composition(&self, identity: &str, version: &str) -> Option<&CompositionDefinition> {
        self.compositions
            .iter()
            .find(|definition| definition.identity == identity && definition.version == version)
    }

    pub fn module(&self, identity: &str, version: &str) -> Option<&StructuralModule> {
        self.modules
            .iter()
            .find(|module| module.identity == identity && module.version == version)
    }
}
