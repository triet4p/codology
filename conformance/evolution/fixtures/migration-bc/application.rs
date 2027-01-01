//! Application-owned B -> C mapping for replenishment.product:
//! replenishment.product@1.0.0 -> replenishment.product@2.0.0.
//!
//! Domain decisions:
//! - reorder_target is a pure rename of target_stock: exact value, no adjustment.
//! - safety_stock has no C field: absent stays absent; present values (including 0)
//!   are explicitly discarded and recorded as an application-owned loss.
//! - supplier/warehouse references are copied exactly by the generated skeleton.
//!
//! This file is checked in under conformance/evolution/fixtures/migration-bc/ and
//! copied into a generated skeleton's src/application.rs; regeneration never
//! overwrites it.

use crate::{
    MappingGap, ProductMapping, SafetyStockDisposition, SafetyStockPresence, SourceProduct,
};

pub struct ApplicationMapping;

/// Explicit loss record for the removed B `safety_stock` field.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SafetyStockLoss {
    Absent,
    DiscardedValue(i64),
}

/// Record what the B -> C mapping loses for one source presence state.
pub fn safety_stock_loss(presence: &SafetyStockPresence) -> SafetyStockLoss {
    match presence {
        SafetyStockPresence::Absent => SafetyStockLoss::Absent,
        SafetyStockPresence::PresentZero => SafetyStockLoss::DiscardedValue(0),
        SafetyStockPresence::PresentPositive(value)
        | SafetyStockPresence::PresentNegative(value) => SafetyStockLoss::DiscardedValue(*value),
    }
}

impl ProductMapping for ApplicationMapping {
    fn map_reorder_target(&self, source: &SourceProduct) -> Result<i64, MappingGap> {
        Ok(source.target_stock)
    }

    fn dispose_safety_stock(
        &self,
        presence: SafetyStockPresence,
    ) -> Result<SafetyStockDisposition, MappingGap> {
        let _loss = safety_stock_loss(&presence);
        match presence {
            SafetyStockPresence::Absent
            | SafetyStockPresence::PresentZero
            | SafetyStockPresence::PresentPositive(_)
            | SafetyStockPresence::PresentNegative(_) => Ok(SafetyStockDisposition::Discarded),
        }
    }
}
