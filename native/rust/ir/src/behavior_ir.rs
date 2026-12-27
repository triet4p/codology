use super::behavior_parser::parse_behavior;
use super::behavior_types::{
    ActionDefinition, BehaviorDefinitionRef, BehaviorKind, BehaviorReference, EffectDefinition,
    FunctionDefinition,
};
use super::behavior_validation::validate_catalog;
use super::structural_common::StructuralIrError;
use super::structural_ir::StructuralIrDocument;
use super::structural_json;

/// A complete, fail-closed behavior `/1` catalog validated against structural `/2`.
#[derive(Clone, Debug)]
pub struct BehaviorIrDocument {
    structural: StructuralIrDocument,
    behavior_exports: Vec<BehaviorReference>,
    functions: Vec<FunctionDefinition>,
    actions: Vec<ActionDefinition>,
    effects: Vec<EffectDefinition>,
}

impl BehaviorIrDocument {
    /// Parse and validate a complete behavior `/1` document without executing declarations.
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
        let structural = StructuralIrDocument::from_value(&root)?;
        let catalog = parse_behavior(&root, &structural)?;
        validate_catalog(&structural, &catalog)?;
        Ok(Self {
            structural,
            behavior_exports: catalog.behavior_exports,
            functions: catalog.functions,
            actions: catalog.actions,
            effects: catalog.effects,
        })
    }

    /// Parse UTF-8 document bytes and validate the complete behavior catalog.
    pub fn load_bytes(input: &[u8]) -> Result<Self, StructuralIrError> {
        let source = std::str::from_utf8(input).map_err(|error| {
            StructuralIrError::new(
                "invalid_json",
                "",
                format!("document bytes are not valid UTF-8: {error}"),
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

    /// Return the fully validated structural `/2` graph used by this catalog.
    pub fn structural(&self) -> &StructuralIrDocument {
        &self.structural
    }

    /// Return behavior exports in canonical exact-reference order.
    pub fn behavior_exports(&self) -> &[BehaviorReference] {
        &self.behavior_exports
    }

    /// Return all Function records in canonical identity/version order.
    pub fn functions(&self) -> &[FunctionDefinition] {
        &self.functions
    }

    /// Return all Action records in canonical identity/version order.
    pub fn actions(&self) -> &[ActionDefinition] {
        &self.actions
    }

    /// Return all Effect records in canonical identity/version order.
    pub fn effects(&self) -> &[EffectDefinition] {
        &self.effects
    }

    /// Resolve a behavior target by its exact kind, identity, and revision.
    pub fn lookup(&self, target: &BehaviorReference) -> Option<BehaviorDefinitionRef<'_>> {
        match target.kind {
            BehaviorKind::Function => self
                .function(&target.identity, &target.version)
                .map(BehaviorDefinitionRef::Function),
            BehaviorKind::Action => self
                .action(&target.identity, &target.version)
                .map(BehaviorDefinitionRef::Action),
            BehaviorKind::Effect => self
                .effect(&target.identity, &target.version)
                .map(BehaviorDefinitionRef::Effect),
        }
    }

    /// Resolve an exact Function revision without identity or version fallback.
    pub fn function(&self, identity: &str, version: &str) -> Option<&FunctionDefinition> {
        self.functions
            .iter()
            .find(|item| item.identity == identity && item.version == version)
    }

    /// Resolve an exact Action revision without identity or version fallback.
    pub fn action(&self, identity: &str, version: &str) -> Option<&ActionDefinition> {
        self.actions
            .iter()
            .find(|item| item.identity == identity && item.version == version)
    }

    /// Resolve an Action only when the supplied exact target reference is an Action.
    pub fn action_by_ref(&self, target: &BehaviorReference) -> Option<&ActionDefinition> {
        match self.lookup(target) {
            Some(BehaviorDefinitionRef::Action(action)) => Some(action),
            _ => None,
        }
    }

    /// Resolve an exact Effect revision without identity or version fallback.
    pub fn effect(&self, identity: &str, version: &str) -> Option<&EffectDefinition> {
        self.effects
            .iter()
            .find(|item| item.identity == identity && item.version == version)
    }
}
