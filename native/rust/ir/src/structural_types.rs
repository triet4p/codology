pub const STRUCTURAL_IR_FORMAT: &str = "codology.ir.minimal/2";
pub const DESCRIPTOR_IR_FORMAT_V1: &str = "codology.ir.descriptor/1";
pub const DESCRIPTOR_IR_FORMAT_V2: &str = "codology.ir.descriptor/2";
pub(super) const MAX_INLINE_VALUE_DEPTH: usize = 128;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DescriptorFormat {
    V1,
    V2,
}

impl DescriptorFormat {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::V1 => DESCRIPTOR_IR_FORMAT_V1,
            Self::V2 => DESCRIPTOR_IR_FORMAT_V2,
        }
    }

    pub(super) fn parse(value: &str) -> Option<Self> {
        match value {
            DESCRIPTOR_IR_FORMAT_V1 => Some(Self::V1),
            DESCRIPTOR_IR_FORMAT_V2 => Some(Self::V2),
            _ => None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct StructuralKey {
    pub identity: String,
    pub version: String,
}

impl StructuralKey {
    pub fn new(identity: impl Into<String>, version: impl Into<String>) -> Self {
        Self {
            identity: identity.into(),
            version: version.into(),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum StructuralKind {
    ObjectType,
    Value,
    Interface,
    Composition,
}

impl StructuralKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::ObjectType => "ObjectType",
            Self::Value => "Value",
            Self::Interface => "Interface",
            Self::Composition => "Composition",
        }
    }

    pub(super) fn parse(value: &str) -> Option<Self> {
        match value {
            "ObjectType" => Some(Self::ObjectType),
            "Value" => Some(Self::Value),
            "Interface" => Some(Self::Interface),
            "Composition" => Some(Self::Composition),
            _ => None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct StructuralReference {
    pub kind: StructuralKind,
    pub identity: String,
    pub version: String,
}

impl StructuralReference {
    pub fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity.clone(), self.version.clone())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ScalarName {
    Bool,
    Bytes,
    Float,
    Int,
    Str,
}

impl ScalarName {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Bool => "bool",
            Self::Bytes => "bytes",
            Self::Float => "float",
            Self::Int => "int",
            Self::Str => "str",
        }
    }

    pub(super) fn parse(value: &str) -> Option<Self> {
        match value {
            "bool" => Some(Self::Bool),
            "bytes" => Some(Self::Bytes),
            "float" => Some(Self::Float),
            "int" => Some(Self::Int),
            "str" => Some(Self::Str),
            _ => None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum StructuralFieldType {
    Scalar(ScalarName),
    Int64,
    Decimal {
        precision: u8,
        scale: u8,
    },
    Money {
        currency: String,
        minor_unit_scale: u8,
    },
    Date,
    Instant,
    Duration,
    Enum {
        open: bool,
        members: Vec<String>,
    },
    ValueRef(StructuralKey),
    InlineValue(Vec<StructuralField>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StructuralField {
    pub name: String,
    pub field_type: StructuralFieldType,
    pub required: Option<bool>,
    pub nullable: Option<bool>,
    pub unit: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cardinality {
    One,
    Many,
}

impl Cardinality {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::One => "one",
            Self::Many => "many",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Visibility {
    Exported,
    Internal,
}

impl Visibility {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Exported => "exported",
            Self::Internal => "internal",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StructuralLink {
    pub name: String,
    pub target: StructuralReference,
    pub cardinality: Cardinality,
    pub required: bool,
    pub navigable: bool,
    pub visibility: Visibility,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ObjectTypeDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub key_type: Option<String>,
    pub fields: Vec<StructuralField>,
    pub links: Vec<StructuralLink>,
    pub implements: Vec<StructuralKey>,
}

impl ObjectTypeDefinition {
    pub fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity.clone(), self.version.clone())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ValueDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub fields: Vec<StructuralField>,
}

impl ValueDefinition {
    pub fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity.clone(), self.version.clone())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct InterfaceDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub fields: Vec<StructuralField>,
}

impl InterfaceDefinition {
    pub fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity.clone(), self.version.clone())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CompositionDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub contract: StructuralKey,
    pub members: Vec<StructuralKey>,
}

impl CompositionDefinition {
    pub fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity.clone(), self.version.clone())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StructuralModule {
    pub identity: String,
    pub version: String,
    pub exports: Vec<StructuralReference>,
}

impl StructuralModule {
    pub fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity.clone(), self.version.clone())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StructuralDefinitionRef<'a> {
    ObjectType(&'a ObjectTypeDefinition),
    Value(&'a ValueDefinition),
    Interface(&'a InterfaceDefinition),
    Composition(&'a CompositionDefinition),
}

#[derive(Clone)]
pub(super) enum StructuralDefinition {
    ObjectType(ObjectTypeDefinition),
    Value(ValueDefinition),
    Interface(InterfaceDefinition),
    Composition(CompositionDefinition),
}

impl StructuralDefinition {
    pub(super) fn identity(&self) -> &str {
        match self {
            Self::ObjectType(value) => &value.identity,
            Self::Value(value) => &value.identity,
            Self::Interface(value) => &value.identity,
            Self::Composition(value) => &value.identity,
        }
    }

    pub(super) fn version(&self) -> &str {
        match self {
            Self::ObjectType(value) => &value.version,
            Self::Value(value) => &value.version,
            Self::Interface(value) => &value.version,
            Self::Composition(value) => &value.version,
        }
    }

    pub(super) fn owner(&self) -> &StructuralKey {
        match self {
            Self::ObjectType(value) => &value.owner,
            Self::Value(value) => &value.owner,
            Self::Interface(value) => &value.owner,
            Self::Composition(value) => &value.owner,
        }
    }

    pub(super) fn kind(&self) -> StructuralKind {
        match self {
            Self::ObjectType(_) => StructuralKind::ObjectType,
            Self::Value(_) => StructuralKind::Value,
            Self::Interface(_) => StructuralKind::Interface,
            Self::Composition(_) => StructuralKind::Composition,
        }
    }

    pub(super) fn key(&self) -> StructuralKey {
        StructuralKey::new(self.identity(), self.version())
    }
}
