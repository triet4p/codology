# Lessons learned

## [2026-11-29] Keep Link declaration validation orthogonal to FK direction

**Symptom:** Legacy `Link` declarations without explicit optionality passed `bind_link_graph` after adding target-side `many` mappings.
**Root cause:** The direction-specific mapping checks replaced the independent declaration-optionalness invariant.
**Fix / workaround:** Validate `spec.optionality` before branching on `foreign_key_side`; keep source-side nullability checks in SQLite preflight.
**Watch out for:** When adding storage orientations to `LinkBinding`, keep declaration-intrinsic checks independent of direction-specific mapping checks.
