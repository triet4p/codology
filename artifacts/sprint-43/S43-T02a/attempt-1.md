# Task Result: S43-T02a

**Sprint:** Sprint 43
**Task and acceptance criterion:** S43-T02a — seam CREATE có guard trong engine/provider (route F, owner direction A): (1) đường `register_create` cho object mới trong UoW; (2) biến thể INSERT có guard của port/provider chạy cùng transaction với scoped ledger (rowcount/guard vi phạm → từ chối, rollback sạch); (3) identity ổn định theo intent (cùng request_key+intent replay giữ ID, không random mỗi resubmit; key mismatch/intent khác bị từ chối không retarget). Additive-only, mọi behavior cũ giữ nguyên; review R-S43-T02a r1 + checkpoint operator riêng sau PASS.
**Attempt:** 1 (A1)
**Dispatch:** D-S43-T02a-A1, parent ROOT; task_key `S43|T02a|Seam|1`

## Worker Result

### Route

- **Workflow and required gates:** full (route F); review R-S43-T02a round 1 + operator checkpoint snapshot riêng sau PASS; worker không commit
- **Assigned role:** worker
- **Selection reason:** seam CREATE additive trong `src/codology/actions/` + `src/codology/adapters/sqlite/` + test hồi quy phạm vi chạm, đúng blocker `artifacts/sprint-43/S43-T02/attempt-1.md`
- **Relevant history refs:** `artifacts/sprint-43/S43-T02/attempt-1.md` (blocker gốc, bảng file:line điểm 1–5); `artifacts/sprint-43/S43-T01/attempt-1.md` (Action/model đã xong, open finding seam INSERT)

### Outcome

- **Status:** implementation_complete trong phạm vi được giao — sẵn sàng `ready_for_review` (cycle R-S43-T02a round 1)
- **Observable result:**
  - `ScopedUoW.register_create(definition, *, key=None, **fields) -> str` đăng ký một row mới cho definition thuộc declared write set; fields phải thuộc cột adapter đã map (đúng phép kiểm của `register_mutation`, gồm `write_authorizer`). Thiếu key tường minh thì identity suy ra từ seed của execution (tenant, principal, action+version, request_key, intent fingerprint) bằng SHA-256 rút gọn 32 hex — cùng request+intent suy ra cùng ID kể cả qua process mới, không random mỗi resubmit; không seed mà không key → `InvokeDenied`. Đăng ký trùng (identity, key) trong cùng execution bị từ chối sớm.
  - Port additive: `GuardedCreate` (resource, key, values toàn `set`, tenant+scopes bắt buộc cùng nhau như `GuardedWrite`) và protocol tùy chọn `CreatingUnitOfWork.create`. `commit_guarded_writes` nhận thêm `creates=` (mặc định rỗng — caller cũ không đổi): thiếu capability `create` trên unit đang mở → `TransactionUnavailable` + rollback/close trước mọi ghi; ngược lại creates được apply trước mutations, rồi ledger `record`, guards, audit, **một** commit vật lý — mọi lỗi giữa chừng rollback toàn unit kể cả row vừa insert và ledger đã ghi.
  - Engine: `_guarded_creates` pin mỗi create theo live `ReadGrant` của definition đích (authorize_read + có trong `provider.resources` + có trong bound write set, nếu không `WriteNotDeclared`/`InvokeDenied`); scope của row mới là scope đầu tiên đã sắp xếp của grant. Created change vào `ExecutionRecord.committed` với `version=1` và key đã cấp → nằm trong ledger payload → replay bằng cùng key+intent trả cùng ID **mà không chạy handler** (engine pin request trước handler như cũ, cộng đếm handler trong test xác nhận trực tiếp). Cùng key khác intent bị `_pin_request` từ chối `KEY_MISUSE` trước handler như cũ.
  - SQLite: `build_guarded_insert` (key/tenant/scope/version=1 + các cột nghiệp vụ, từ chối cột cấu trúc và write không tenant/scope) và `SQLiteUnitOfWork.create` (observer, `IntegrityError` → `ConstraintViolation`, `OperationalError` → `TransactionUnavailable`, rowcount≠1 → `StalePlan` expected 0) — đối xứng với `apply`. `TypedUnit.create` ủy quyền qua codec (`encode_value` + physical column khi resource thuộc physical-query set); unit bọc thiếu `create` → `TransactionUnavailable`.
  - Mọi đường cũ (mutation-only invoke, replay, approval/resume, outbox, audit) không đổi chữ ký kết quả; `creates` mặc định rỗng ở mọi điểm chạm mới.
- **Remaining criteria:** không còn trong phạm vi T02a. Ranh giới cố ý: (a) `recompute_action` (approval resume) **từ chối** create đã đăng ký bằng `InvokeDenied` thay vì âm thầm bỏ — resume một create là seam của đợt resume, ngoài tiêu chí T02a; (b) provider ngoài SQLite (Postgres, resume unit) không có `create` → fail-closed `TransactionUnavailable`, đúng additive-only và ngoài phạm vi file; (c) callback host `authorize_plan` chỉ nhận mutations như cũ — creates không đi qua callback đó (host ngoài phạm vi cấm chạm); (d) handler của ví dụ `CreatePurchaseOrder` chưa dùng seam này — thuộc T02.

### Changed files

- `src/codology/actions/ports.py` (+62) — `GuardedCreate`, `CreatingUnitOfWork`
- `src/codology/actions/uow_context.py` (+66) — `_CreateRegistration`, `ScopedUoW.register_create`/`create_registrations`, seed suy ra key
- `src/codology/actions/write_scope.py` (+26) — `scoped_create` pin theo live grant
- `src/codology/actions/engine.py` (+56/−?) — `_Execution.creates/create_seed`, seed từ scope+request_key+fingerprint trong `_resolve`, `_guarded_creates`, `_commit` gộp create changes + truyền `creates=`, recompute từ chối create
- `src/codology/actions/uow.py` (+22) — `commit_guarded_writes(creates=)`: enlisted-check, capability gate, apply creates trước writes trong cùng unit/ledger
- `src/codology/adapters/sqlite/guarded_sql.py` (+60) — `build_guarded_insert`
- `src/codology/adapters/sqlite/provider.py` (+52) — `SQLiteUnitOfWork.create`
- `src/codology/adapters/sqlite/typed_provider.py` (+30) — `TypedUnit.create`
- `tests/test_create_seam.py` (mới, 458 dòng) — 8 test qua engine thật trên SQLite lab
- `artifacts/sprint-43/S43-T02a/attempt-1.md` — record này

Không chạm: API/behavior cũ, host, postgres, conformance, examples, plan. Thay đổi T01 có sẵn trong worktree (`model.py` sửa, `action.py` mới, `sprint-43.md` sửa) giữ nguyên.

Ghi chú kích thước (theo quy tắc file budget): `engine.py` 840→890 và `provider.py` 1044→1094 đều là file grandfathered trên 800 dòng đã được plan T02a chỉ định đích danh ("dự kiến UoW context, ports, engine resolve, SQLite provider"); phần tăng được giữ tối thiểu, logic mới nằm ở file compliant (`ports`, `uow_context`, `write_scope`, `guarded_sql`, `uow`).

### Verification

- **Command or scenario and observed result:**
  - `uv run pytest -q tests/test_create_seam.py` → **8 passed**. Bao gồm: create commit đúng một row (tenant/scope/version=1, part/quantity/request_key) + một ledger row trong một transaction, `execution.committed[0].key` = id của row, `writes[0].rowcount == 1`; replay cùng key+intent giữ ID + `deduplicated` + **không chạy lại handler** (bộ đếm handler đứng ở 1 — bằng chứng trực tiếp, không suy luận); cùng key khác intent → `DENIED`/`KEY_MISUSE` trước handler, row gốc nguyên vẹn; key tường minh trùng với row đã có → `DENIED` ở commit, không ledger mới, row gốc nguyên; freshness-guard fail **sau** khi create+mutation+ledger đã ghi trong tx (handler tự mutate nguồn đã guard) → `StalePlan`, row/ledger/mutation đều rollback sạch; trigger `RAISE(ABORT)` trên INSERT → `DENIED`, không row không ledger; key suy ra ổn định theo seed / khác intent khác key / thiếu seed+key bị từ chối; create ngoài declared write set → `WriteNotDeclared`.
  - `uv run pytest -q tests/test_transaction.py tests/test_request_ledger.py tests/test_guarded_write_scope.py tests/test_handler.py` → 40 passed, **1 failed**: `test_guarded_write_scope.py::test_field_mapping_keeps_the_scope_guard_on_renamed_columns` fail ngay ở bước seed bằng raw SQL của chính harness (`NOT NULL constraint failed: po_doc.po_settlement_minor` tại `conformance/guarded_writes.py:247`), trước khi chạm bất kỳ đường code nào của attempt này; các file đó không bị chạm (`git status` chỉ liệt kê 8 file nguồn + test mới + thay đổi T01 có sẵn). Đánh giá: drift schema/seed có sẵn ngoài phạm vi, không phải hồi quy của seam; node này không thuộc lane `scoped` (lane xanh 235/235 ở dưới). Không sửa vì ngoài phạm vi file được giao.
  - `uv run ruff check` + `uv run ruff format --check` trên 8 file nguồn chạm + test mới → pass (đã format đúng các file vừa sửa).
  - `uv run pyright` trên cùng phạm vi → **0 errors**.
  - Lanes: `uv run python tests/run_tiers.py --lane fast` → 14/14 pass; `--lane scoped` → **235/235 pass**; `--lane import-boundary` → 11/11 pass; `--lane conformance-subset` → 1/1 pass. Không hồi quy.
- **Regression test:** Added — `tests/test_create_seam.py` như trên. Test mới không nằm trong selector lane nào (không đổi cấu hình `run_tiers`/số thu thập); chạy trực tiếp như bằng chứng T02a.
- **Limitations / suy luận:** create từ **child handler** dùng chung danh sách `_Execution.creates` theo thiết kế (cùng cơ chế với registrations/guards hiện có) nhưng chưa có test riêng cho đường child — đây là suy luận theo cấu trúc dùng chung, không phải quan sát runtime. Đường typed-provider `create` được triển khai đối xứng với `apply` nhưng chưa có test tích hợp riêng (lab typed dùng đường plain SQLite của provider). `authorize_plan` của host không nhìn thấy creates (xem Remaining criteria).
- **Targets versus observations:** mục tiêu = register_create + INSERT cùng tx với ledger + identity ổn định theo intent → observed: đủ ba điểm qua engine thật, đồng thời default cũ không đổi và bốn lane xanh.

### Doc-sync scan

- Phạm vi được giao chỉ gồm `src/codology/actions/`, `src/codology/adapters/sqlite/`, test và artifact — không có file docs nào trong phạm vi. README/CHANGELOG/quickstart thuộc T04/đợt gom của Main theo phân vùng plan; không tự sửa ngoài phạm vi. Không có doc path nào cần cập nhật trong attempt này.

### Commit Status

- **Authorization:** not authorized (worker F không commit; checkpoint do operator riêng trên snapshot PASS)
- **Result:** not attempted

### Assigned Gate References

- **Evidence review:** R-S43-T02a round 1 — sẵn sàng (`ready_for_review`); tiêu chí đối chiếu: tiêu chí T02a trong `docs/sprint-plans/sprint-43.md`
- **Frozen-snapshot manifest:** do reviewer/operator sở hữu khi PASS
- **Full-route checkpoint:** operator mới thực hiện sau review PASS trên đúng snapshot; worker không tự checkpoint

### Separate Handoff File

- **Handoff path:** None (record này là attempt artifact duy nhất theo dispatch)

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.

---

# Round 2 — Correction for R-S43-T02a r1 (changes_requested)

**Review:** `artifacts/sprint-43/reviews/S43-T02a-R1.md` (Finding 1 MEDIUM blocking: file budget; Finding 2: CHANGELOG). Attempt A1 tiếp tục, count không reset.

## Finding 1 — File budget: tách code mới khỏi file grandfathered

Mục tiêu đạt đúng baseline: `engine.py` 890 → **788 ≤ 840**, `sqlite/provider.py` 1094 → **1031 ≤ 1044**, `sqlite/typed_provider.py` 941 → **913 ≤ 913**. Không đổi behavior đã chứng minh ở round 1 (cùng 8 test seam giữ nguyên kết quả, xem Verification).

Cách tách:

- `src/codology/actions/uow_context.py`: registrations + seed gộp thành `_CreateBatch` (items + seed) — một field duy nhất trên `_Execution`; batch `None` (đường recompute) làm `register_create` từ chối ngay tại registration bằng `InvokeDenied`, thay cho refusal ở cuối `recompute_action` của round 1. Observable: vẫn `InvokeDenied`, không còn đường âm thầm bỏ create.
- `src/codology/actions/write_scope.py` (69 → 204 dòng): nhận các helper chuyển từ engine — `resolve_scoped` (gồm thân `_resolved`), `guarded_writes` (trước đây `_guarded`) — cùng helper mới `create_batch_for` (dựng seed từ scope/request_key/fingerprint/action version) và `plan_creates` (trước đây `_guarded_creates`, nhận batch thay vì tuple). Engine import lại và gọi đúng các tên này; logic không đổi một dòng ngữ nghĩa nào.
- `src/codology/actions/results.py`: thêm `created_changes(batch)` dựng `CommittedChange` cho row đã tạo (dùng `TYPE_CHECKING` import `_CreateBatch`, tránh cycle).
- `src/codology/adapters/sqlite/guard_check.py` (124 → 218 dòng): nhận ba exception `UnknownResource` / `InvalidColumn` / `ConstraintViolation` (nguyên văn docstring) và hai phương thức `create()` concrete trên hai Protocol base `SQLiteGuardCheck` / `TypedGuardCheck` — cùng mẫu với `check_guard` sẵn có. `SQLiteUnitOfWork` / `TypedUnit` kế thừa `create` như kế thừa `check_guard`.
- `provider.py`: bỏ ba class exception (import lại từ `guard_check`, vẫn export qua `provider` như cũ — các điểm import `codology.adapters.sqlite.provider` trong tests/conformance giữ nguyên hành vi), bỏ `SQLiteUnitOfWork.create` và các import chỉ phục vụ nó.
- `typed_provider.py`: bỏ `TypedUnit.create` (đã nằm ở `TypedGuardCheck`), import ports trở lại dạng một dòng như baseline.

## Finding 2 — CHANGELOG

Thêm một bullet dưới `## [Unreleased]` → `### Added` trong `CHANGELOG.md`, bằng thuật ngữ người dùng (tạo record mới trong cùng guarded transaction với ledger, identity ổn định khi resubmit, rollback sạch khi bị từ chối), không ghi chi tiết nội bộ. Docs grouping: giữ nguyên vị trí `engine.md` hiện có (reviewer không yêu cầu đổi) — xác nhận không có thay đổi docs nào khác trong round này.

## Nonblocking đã ghi nhận

- Fail `test_guarded_write_scope` ngoài phạm vi: pre-existing, reviewer đồng ý; không sửa.
- `tests/test_create_seam.py` chưa vào lane selector nào của `run_tiers`: giữ nguyên như round 1 — việc đưa vào lane để Main quyết ở sprint close; worker không tự sửa `tests/run_tiers.py`/`test_tiers.json` (ngoài scope chạm của attempt).

## Verification (round 2)

- `uv run pytest -q tests/test_create_seam.py` → **8 passed** (replay giữ ID, key-mismatch `KEY_MISUSE`, guard-fail rollback, trigger abort — nguyên vẹn; cập nhật nhỏ ở unit test seed dùng `create_batch_for` + thêm khẳng định batch-`None` từ chối).
- `uv run pytest -q tests/test_create_seam.py tests/test_transaction.py tests/test_request_ledger.py tests/test_handler.py` → 38 passed.
- `uv run ruff check src/codology/actions src/codology/adapters/sqlite tests/test_create_seam.py` → pass; `ruff format --check` cùng phạm vi → 39 files already formatted.
- `uv run pyright` trên 11 file chạm (kể cả `results.py`, `guard_check.py`) → **0 errors**.
- Lanes: `fast` 14/14, `scoped` **235/235**, `import-boundary` 11/11, `conformance-subset` 1/1 — tất cả `status=pass`, không hồi quy.
- `wc -l`: engine.py 788 ≤ 840 · provider.py 1031 ≤ 1044 · typed_provider.py 913 ≤ 913.

## Changed files (round 2, bổ sung cho danh sách round 1)

- `src/codology/actions/uow_context.py` — `_CreateBatch`, `ScopedUoW(create_batch=...)`
- `src/codology/actions/write_scope.py` — `resolve_scoped`, `guarded_writes`, `create_batch_for`, `plan_creates`
- `src/codology/actions/results.py` — `created_changes`
- `src/codology/actions/engine.py` — bỏ các def đã chuyển; delegate qua import; `_Execution.create_batch`
- `src/codology/adapters/sqlite/guard_check.py` — 3 exception + `create()` trên hai base
- `src/codology/adapters/sqlite/provider.py` — bỏ exception/`create`, import lại từ guard_check
- `src/codology/adapters/sqlite/typed_provider.py` — bỏ `TypedUnit.create`
- `tests/test_create_seam.py` — cập nhật unit test seed/batch
- `CHANGELOG.md` — một bullet Unreleased/Added

Commit: vẫn not attempted (worker F không commit; checkpoint operator sau PASS). Sẵn sàng `ready_for_review` — cycle R-S43-T02a round 2.
