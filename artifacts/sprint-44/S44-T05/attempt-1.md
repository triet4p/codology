# Task Result: S44-T05

**Sprint:** 44
**Task and acceptance criterion:** Wire the 3 P0 test files outside every CI lane (`test_create_seam`, `test_portable_function_gate`, `test_replenishment_example_portable`) into the default lane, each in the lane matching its nature; full default lane green with the new counts.
**Attempt:** A1 (`task_key=S44|T05|Lanes|1`, `dispatch_id=D-S44-T05-A1`)
**Criterion reference:** Assignment S44-T05 route L (P0-DR1 MINOR, owner chose wire).

## Worker Result

### Route

- **Workflow and required gates:** `light`; no review/checkpoint gate assigned in this brief; no commit (Main collects at sprint end).
- **Task family and assignment basis:** dispatch-known `S44|T05|Lanes|1`.
- **Assigned role:** `worker`
- **Selection reason:** Single-concern tier-config wiring; no test logic, `src/`, or examples touched.
- **Relevant history refs:** `artifacts/sprint-43/S43-T02a/attempt-1.md` (create-seam origin), `artifacts/sprint-44/reviews/S44-T03b-R1.md` INFO (portable gate undeclared in tiers).

### Outcome

- **Status:** `implementation_complete`
- **Observable result:** All 3 files are now selected by the CI default composite with exact collected counts enforced by `tests/run_tiers.py`. Lane choice follows each file's documented nature:
  - `tests/test_portable_function_gate.py` (6) → **fast**: 5 in-memory gate tests (link/snapshot/bind/`call_function`, permission + codec refusal) are pure logic like the existing fast files; the 6th test is a fresh-interpreter import probe (`sys.executable -c`) asserting no host/sqlite/postgres module loads — no DB, no provisioning, no wheel install. Docs now state this as the only subprocess in the lane instead of the former blanket "no process" claim.
  - `tests/test_create_seam.py` (8) → **scoped**: module docstring — "Drives the real engine over a file-backed SQLite lab" with transactional insert/replay/rollback; matches the scoped definition (real gate/caller on test-owned file-backed SQLite) exactly. Not fast (DB).
  - `tests/test_replenishment_example_portable.py` (1) → **scoped**: fresh-interpreter subprocess running the real example caller over a SQLite fixture database; integration over file-backed SQLite, not pure unit logic. Not fast (process + DB), not import-boundary (that lane is the locked AST scan).
  - Alternative considered and rejected: splitting `test_portable_function_gate.py` node-wise (5 pure nodes to fast, import-probe node to scoped). No precedent for one module split across two required pytest lanes (the only per-node selector is the locked conformance-subset node); per-file assignment matches every other lane entry. Recorded here so Main/reviewer can override if preferred.
- **Remaining criteria/blocker:** none.
- **Changed files:**
  - `tests/test_tiers.json` — fast: `+test_portable_function_gate.py`, 14→20, `tests.test_portable_function_gate: 6`; scoped: `+test_create_seam.py` (8), `+test_replenishment_example_portable.py` (1), 235→244; `former` entries added for both lanes.
  - `docs/dev/testing.md` — lane table counts (fast 20, scoped 244, default 276), fast/scoped row contents, and the fast-lane paragraph's process carve-out.
  - `tests/run_tiers.py` — unchanged; existing selector mechanism already handles the additions (no code change needed).

### Counts (old → new)

| Lane | Old | New | Delta |
|---|---:|---:|---|
| fast | 14 | 20 | +6 portable gate |
| scoped | 235 | 244 | +8 create seam, +1 replenishment portable |
| import-boundary | 11 | 11 | — |
| conformance-subset | 1 | 1 | — |
| **default** | **261** | **276** | **+15** |

### Verification

- **Command or scenario and observed result:**
  - Baseline before edit: `uv run python tests/run_tiers.py --check` → exit 0 with old counts (fast 14, scoped 235, import-boundary 11, conformance-subset 1; proof lanes collected 1/9/12).
  - Standalone (pre-wiring sanity): `test_portable_function_gate.py` 6 passed in 1.12s; `test_create_seam.py` 8 passed in 1.35s; `test_replenishment_example_portable.py` 1 passed in 1.13s (`uv run pytest -q <file>`).
  - After edit: `uv run python tests/run_tiers.py --check` → exit 0; fast collected=20, scoped collected=244, import-boundary 11, conformance-subset 1 (proof lanes 1/9/12 unchanged), all `status=pass`.
  - After edit: `uv run python tests/run_tiers.py --lane default` → **exit 0**, `tier lane=default composite status=pass`, zero failures/errors/skips in every lane: fast 20 passed in 2.01s; scoped 244 passed in 116.09s; import-boundary 11 passed in 0.73s; conformance-subset 1 passed in 0.92s.
- **Regression test:** No new test written (assignment forbids touching test logic; the 3 wired files are the regression coverage). Counts are pinned in `test_tiers.json`, so dropping/adding a vector now fails the lane runner with a named reason.
- **Limitations:** Proof lanes (`proof-*`, opt-in) not executed — unchanged by this task and never part of default; `--check` only collected them. Bare full-tree `pytest` not run (documented as exploratory, not a gate).
- **Targets versus observations:** Target = default lane green at new counts (276). Observed exactly that (276 passed, 0 skipped).

### Commit Status

- **Authorization:** Not authorized for this worker; Main collects/commits at sprint end. Base ref `main` tip `0742513a` at start.
- **Result:** Not attempted. Worktree still shows the pre-existing unrelated modification `docs/sprint-plans/sprint-44.md` (not mine; untouched).

### Separate Handoff File

- **Handoff path:** `None`

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
