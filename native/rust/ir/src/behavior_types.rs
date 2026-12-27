use serde_json::Number;

use super::structural_types::{ScalarName, StructuralKey, StructuralReference};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum BehaviorKind {
    Action,
    Effect,
    Function,
}

impl BehaviorKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Action => "Action",
            Self::Effect => "Effect",
            Self::Function => "Function",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct BehaviorReference {
    pub kind: BehaviorKind,
    pub identity: String,
    pub version: String,
}

impl BehaviorReference {
    pub fn new(
        kind: BehaviorKind,
        identity: impl Into<String>,
        version: impl Into<String>,
    ) -> Self {
        Self {
            kind,
            identity: identity.into(),
            version: version.into(),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BehaviorDescriptorKind {
    ValueRef,
    ObjectRef,
    ObjectType,
}

impl BehaviorDescriptorKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::ValueRef => "valueRef",
            Self::ObjectRef => "objectRef",
            Self::ObjectType => "objectType",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum BehaviorTypeDescriptor {
    Scalar(ScalarName),
    Reference {
        kind: BehaviorDescriptorKind,
        target: StructuralReference,
    },
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BehaviorParameter {
    pub name: String,
    pub type_descriptor: BehaviorTypeDescriptor,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ApprovalComparisonOperator {
    GreaterThan,
    GreaterThanOrEqual,
    LessThan,
    LessThanOrEqual,
    Equal,
    NotEqual,
}

impl ApprovalComparisonOperator {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::GreaterThan => ">",
            Self::GreaterThanOrEqual => ">=",
            Self::LessThan => "<",
            Self::LessThanOrEqual => "<=",
            Self::Equal => "==",
            Self::NotEqual => "!=",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ApprovalField {
    pub parameter: String,
    pub path: Vec<String>,
    pub scalar_type: ScalarName,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ApprovalLiteralValue {
    Bool(bool),
    Float(Number),
    Int(Number),
    Str(String),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ApprovalLiteral {
    pub scalar_type: ScalarName,
    pub value: ApprovalLiteralValue,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ApprovalOperand {
    Field(ApprovalField),
    Literal(ApprovalLiteral),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ApprovalComparison {
    pub operator: ApprovalComparisonOperator,
    pub left: ApprovalField,
    pub right: ApprovalOperand,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ApprovalPredicate {
    Compare(ApprovalComparison),
    All(Vec<ApprovalPredicate>),
    Any(Vec<ApprovalPredicate>),
    Not(Box<ApprovalPredicate>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ApprovalDefinition {
    pub role: String,
    pub self_approval: bool,
    pub when: ApprovalPredicate,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FunctionDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub params: Vec<BehaviorParameter>,
    pub result: BehaviorTypeDescriptor,
    pub reads: Vec<StructuralReference>,
    pub calls: Vec<BehaviorReference>,
    pub permission: String,
    pub dependency: Option<StructuralReference>,
    pub(crate) path: String,
}

impl FunctionDefinition {
    pub fn key(&self) -> BehaviorReference {
        BehaviorReference::new(BehaviorKind::Function, &self.identity, &self.version)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ActionDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub params: Vec<BehaviorParameter>,
    pub reads: Vec<StructuralReference>,
    pub writes: Vec<StructuralReference>,
    pub calls: Vec<BehaviorReference>,
    pub permission: String,
    pub commit_requirement: Option<CommitRequirement>,
    pub approval: Option<ApprovalDefinition>,
    pub effects: Vec<BehaviorReference>,
    pub(crate) path: String,
}

impl ActionDefinition {
    pub fn key(&self) -> BehaviorReference {
        BehaviorReference::new(BehaviorKind::Action, &self.identity, &self.version)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CommitRequirement {
    Atomic,
}

impl CommitRequirement {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Atomic => "ATOMIC",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EffectDefinition {
    pub identity: String,
    pub version: String,
    pub owner: StructuralKey,
    pub payload: StructuralReference,
    pub dedup_key: Vec<String>,
    pub(crate) path: String,
}

impl EffectDefinition {
    pub fn key(&self) -> BehaviorReference {
        BehaviorReference::new(BehaviorKind::Effect, &self.identity, &self.version)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BehaviorDefinitionRef<'a> {
    Function(&'a FunctionDefinition),
    Action(&'a ActionDefinition),
    Effect(&'a EffectDefinition),
}

impl BehaviorDefinitionRef<'_> {
    pub fn key(self) -> BehaviorReference {
        match self {
            Self::Function(item) => item.key(),
            Self::Action(item) => item.key(),
            Self::Effect(item) => item.key(),
        }
    }
}
