# Task Result: S43-T02

**Sprint:** Sprint 43
**Task and acceptance criterion:** S43-T02 — nối Action vào giao dịch có guard (route F): `order` bind + gọi engine qua context in-process đáng tin, precondition/guard engine + 1 giao dịch cho business row + scoped ledger, `request_key` vào engine; review độc lập + operator checkpoint snapshot PASS trước T03.
**Attempt:** 1 (A1)
**Dispatch:** D-S43-T02-A1, parent ROOT; task_key `S43|T02|Guarded|1`

## Worker Result

### Route

- **Workflow and required gates:** full (route F); review R-S43-T02 + operator checkpoint chỉ áp dụng khi wiring xong — attempt này dừng ở bước 1 (seam check) nên chưa tới review/checkpoint
- **Assigned role:** worker
- **Selection reason:** seam-check CREATE trước mọi wiring theo dispatch; kết quả âm tính nên không wiring
- **Relevant history refs:** `artifacts/sprint-43/S43-T01/attempt-1.md` (open finding seam INSERT — attempt này kiểm chứng độc lập trên code hiện tại)

### Outcome

- **Status:** blocked — seam CREATE business row thiếu; không wiring, không đổi source nào
- **Observable result:** không có behavior mới. `order` command **không** được thêm; không INSERT SQL trực tiếp từ CLI/runtime; không mở `src/`; không hạ guard. Đúng ranh giới bước 1 trong dispatch và mục "Quyết định và blocker" của `docs/sprint-plans/sprint-43.md`.
- **Remaining criteria/blocker:** toàn bộ phần wiring T02 (bind Action/write trong `binding.py`, context sở hữu trong `runtime.py` mới, lệnh `order --db --request-key` trong `__main__.py`) chờ capability CREATE bên dưới được owner quyết scope/route.

## Bước 1 — Seam check: FAIL (capability thiếu)

Câu hỏi: binding/engine hiện có hỗ trợ CREATE một business row (`PurchaseOrder`) qua guarded UoW trong cùng transaction với scoped ledger + cấp identity hay không? **Không.** Chuỗi bằng chứng tĩnh trên code hiện tại (HEAD `3ac43ae`, worktree có thay đổi T01 chưa commit):

| # | Điểm kiểm | Bằng chứng |
|---|-----------|------------|
| 1 | UoW chỉ đăng ký mutation trên object đã resolve | `src/codology/actions/uow_context.py:79` `ScopedUoW` chỉ có `register_mutation` (`:114`) và `register_guard` (`:143`) — không có `register_create`/new-object. `register_mutation` đòi `ResolvedObject` (`:116-117`) và `expectedVersion` nguyên khớp `obj.version` (`:118-123`). |
| 2 | `ResolvedObject` chỉ do engine cấp từ row tồn tại | Seal `_SEAL` (`uow_context.py:17,36`); engine chỉ tạo khi resolve (`src/codology/actions/engine.py:699-707`). `_resolve_scoped` (`engine.py:685-703`): `provider.resolve(ref)` trả `None` → `InvokeDenied`. Một `PurchaseOrder` chưa tồn tại không resolve được → handler T01 (đăng ký mutation trên `order` đã resolve, `examples/replenishment/action.py:79-88`) không bao giờ chạy với đơn mới. |
| 3 | Provider `apply` là guarded UPDATE, không INSERT business row | `GuardedWrite` là conditional mutation theo khóa+version (`src/codology/actions/ports.py:57`); SQLite `apply` tự mô tả "Run one guarded ``UPDATE``" (`src/codology/adapters/sqlite/provider.py:456-457`), dựng `build_guarded_update`, `rowcount != 1` → `StalePlan` (`provider.py:493-501`). Typed provider cũng chỉ delegate (`typed_provider.py:876-893`). Row chưa tồn tại → 0 row → `StalePlan`, không tạo row. |
| 4 | Không có identity issuance cho row mới trong UoW/engine | Tìm `register_create|create_mutation|insert_row|new_object|mint/issue identity` trong `src/codology/actions` + SQLite providers: không có seam tạo row/cấp khóa. INSERT trong transaction hiện chỉ thuộc ledger (`provider.py:521`), audit, outbox — không có business-row insert. |
| 5 | Fixture đòi đúng thứ seam thiếu | `examples/replenishment/fixtures/inventory.sql`: `purchase_orders` trống, PK `(tenant, id)`, `request_key TEXT NOT NULL UNIQUE`, FK tới product/warehouse/supplier. Tạo đơn cần INSERT một id mới + `request_key` trong cùng tx với ledger — đúng capability không có. |

Nhất quán với open finding của T01 (handler "đổi một dòng đơn đã tồn tại thành đơn hoàn chỉnh").

### Ảnh hưởng và phương án đã bị cấm bởi dispatch (không thực hiện)

- INSERT trực tiếp từ runtime/CLI: tách khỏi guarded UoW transaction → mất tính nguyên tử business row + scoped ledger, và là đường ghi ngoài engine. **Không làm.**
- Pre-seed một draft `purchase_orders` row ngoài transaction rồi UPDATE qua guard: row tồn tại trước tx, phá vỡ "1 giao dịch cho business row + ledger" và anchor của `request_key`/identity nằm ngoài engine. **Không làm.**
- Hạ guard / bỏ `expectedVersion`: trái dispatch. **Không làm.**

### Capability cần owner quyết (ngoài phạm vi file T02, chạm `src/`)

Một seam CREATE trong chính guarded transaction, tối thiểu gồm:

1. `ScopedUoW` có đường đăng ký tạo mới (kiểu `register_create`) cho definition đã khai `writes`, kèm toàn bộ field NOT NULL của row; guard trên product/warehouse/supplier (đã có qua `register_guard`) giữ nguyên.
2. Port write có biến thể INSERT (hoặc `GuardedWrite` mở rộng có điều kiện tạo) để provider SQLite chạy INSERT với tenant/scope, `version = 1` và FK nguyên vẹn trong **cùng** transaction với `record` ledger — rollback chung khi abort ở điểm ghi.
3. Cấp identity xác định được cho intent replay: id đơn không được là giá trị ngẫu nhiên mới mỗi lần gửi (phương án thuộc quyết định owner — ví dụ suy ra từ `request_key` đã có sẵn cột UNIQUE trong fixture, hoặc engine cấp trong tx), để replay cùng key trả cùng ID và không tạo đơn thứ hai.
4. Handler T01 khi đó đăng ký create thay vì mutation trên đơn đã resolve; `ObjectRef[PurchaseOrder]` không còn cần resolve row chưa tồn tại.

Đây là thay đổi core/adapter (`actions/uow_context.py`, `actions/ports.py`, `actions/engine.py`, `adapters/sqlite/provider.py`/`typed_provider.py` + tests đi kèm) — dispatch T02 cấm mở `src/`, nên dừng tại đây và chuyển Main/owner.

## Changed files

- `artifacts/sprint-43/S43-T02/attempt-1.md` — record này (file duy nhất được tạo)
- Không sửa `binding.py`/`__main__.py`, không tạo `runtime.py`, không chạm `src/`, model/action T01, read/quickstart, plan. Thay đổi T01 đang có trong worktree (`model.py` sửa, `action.py` mới, `sprint-43.md` sửa) là của worker trước, giữ nguyên.

### Verification

- **Command or scenario and observed result:**
  - Đọc trực tiếp `uow_context.py`, `ports.py` (GuardedWrite), `engine.py` (`_resolve_scoped`/`_resolved`), `provider.py:456-505` (apply = guarded UPDATE + StalePlan), `typed_provider.py:876-893`, `inventory.sql` — kết quả như bảng trên.
  - `grep` trong `src/codology/actions;src/codology/adapters/sqlite` với `register_create|create_mutation|INSERT INTO|insert_row|new_object|mint.*key|issue.*identity`: chỉ có INSERT ledger/audit — không seam tạo business row.
  - `grep` toàn `tests;src;examples` cho `CreatePurchaseOrder|register_create|...`: Action chỉ xuất hiện trong `examples/replenishment/action.py` (khai báo T01), không có đường create nào khác.
- **Regression test:** Not added — không có thay đổi code để bảo vệ; bằng chứng là kiểm chứng tĩnh toàn chuỗi seam như dispatch bước 1 yêu cầu.
- **Lint/type checks:** không chạy ruff/format/pyright vì không có source nào bị chạm (chạy trên file không đổi không tạo bằng chứng mới). Áp dụng lại khi wiring thật được dispatch sau khi owner quyết capability.
- **Limitations:** chưa có runtime probe qua engine invoke thật cho PurchaseOrder mới — probe như vậy chính là wiring bị bước 1 chặn; chuỗi tĩnh đã quyết định (resolve `None` → `InvokeDenied` trước handler; UPDATE trên row vắng → `StalePlan`).
- **Targets versus observations:** mục tiêu seam = CREATE qua guarded UoW cùng tx với ledger + cấp identity → observed: không có `register_create`, không INSERT business row trong provider, không resolve được ref đơn chưa tồn tại, không identity issuance. FAIL như trên.

### Doc-sync scan

- Không có file docs/source nào trong phạm vi được sửa (chỉ tạo artifact attempt). Không cập nhật README/CHANGELOG/quickstart/plan — thuộc T04 và đợt gom của Main sau khi capability được quyết.

### Commit Status

- **Authorization:** not authorized (worker F không commit; checkpoint do operator riêng sau review PASS)
- **Result:** not attempted

### Assigned Gate References

- **Evidence review:** R-S43-T02 chưa bắt đầu — wiring chưa xong nên không gửi `ready_for_review` ở attempt này
- **Frozen-snapshot manifest:** Not required (chưa có snapshot PASS)
- **Full-route checkpoint:** Not planned cho tới khi review PASS trên snapshot wiring thật

### Separate Handoff File

- **Handoff path:** None (record này là attempt artifact duy nhất theo dispatch)

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
