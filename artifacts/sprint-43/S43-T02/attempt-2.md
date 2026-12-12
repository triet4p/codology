# Task Result: S43-T02

**Sprint:** Sprint 43
**Task and acceptance criterion:** S43-T02 attempt A2 trên seam T02a đã checkpoint (base dc275b49): lệnh `order` bind + gọi engine qua context in-process đáng tin của demo; precondition/guard của engine + 1 transaction cho business row + scoped ledger; `request_key` vào engine; không cho caller tự cấp grants, không `INSERT` trực tiếp từ CLI, không gán success sau exception, không cache/dedup ở CLI; review R-S43-T02 + checkpoint operator sau PASS trước T03.
**Attempt:** 2 (A2)
**Dispatch:** D-S43-T02-A2, parent ROOT; task_key `S43|T02|Guarded|2`

## Worker Result

### Route

- **Workflow and required gates:** full (route F); evidence review R-S43-T02 round 1 khi wiring xong; checkpoint operator chỉ sau PASS; worker không commit
- **Assigned role:** worker
- **Selection reason:** seam `register_create`/`GuardedCreate` + identity theo intent đã checkpoint ở dc275b49 (T02a), T01 handler/model đã có trong worktree
- **Relevant history refs:** `artifacts/sprint-43/S43-T02/attempt-1.md` (blocker gốc, đã được T02a giải quyết); `artifacts/sprint-43/S43-T02a/attempt-1.md` (seam spec); `artifacts/sprint-43/S43-T01/attempt-1.md` (hợp đồng Action). `routing_refs`: các ref trên + checkpoint dc275b49

### Outcome

- **Status:** implementation_complete — sẵn sàng `ready_for_review` (cycle R-S43-T02 round 1)
- **Observable result:** lệnh mới `python -m examples.replenishment order --db <file> --request-key <key>` tạo đúng một `purchase_orders` row cho đề xuất thiếu hàng đầu tiên (product-1, quantity 7 từ Function đã khai báo qua `decide`) trong cùng transaction với scoped ledger, key quyết định bởi engine; in JSON `{order_id, request_key, product_id, quantity, outcome: "COMMITTED"}` chỉ khi engine trả COMMITTED với execution chứa create. Mọi outcome khác (DENIED/REJECTED/StalePlan/UNKNOWN), refusal của binding, thiếu đề xuất hay exception đều exit 1 (2 khi file thiếu/không phải regular file) và không in success.
- **Remaining criteria:** không còn trong phạm vi T02. Giới hạn cố ý: (a) replay hiển thị đầy đủ thuộc T04 — attempt này chỉ chứng minh cùng key+intent giữ cùng identity/một row qua engine ledger, CLI không tự cache/dedup; (b) đọc lại đơn thuộc T03.

### Cách wiring hoạt động

- **Handler qua seam mới** (`examples/replenishment/action.py`): `CreatePurchaseOrder` không còn nhận `ObjectRef[PurchaseOrder]` (row chưa tồn tại không resolve được); nhận `product`/`warehouse`/`supplier` refs, `quantity`, `reason`, `request_key`. Handler vẫn `ctx.require(quantity > 0)` trước mọi đăng ký, pin ba guard trên product/warehouse/supplier, rồi `ctx.uow.register_create(PURCHASE_ORDER, product_id=…, warehouse_id=…, supplier_id=…, quantity=…, request_key=…)` không kèm key tường minh — identity suy từ scoped seed (tenant, principal, action, version, request_key, fingerprint) của engine.
- **Binding** (`binding.py`): thêm `PURCHASE_ORDER_BINDING` (bảng `purchase_orders`, cột `product_id`/`warehouse_id`/`supplier_id`/`quantity`/`request_key`, ba LinkBinding navigable), `ORDER_BINDINGS = BINDINGS + (PURCHASE_ORDER_BINDING,)` (BINDINGS/read path giữ nguyên), `check_order_binding` preflight graph order đầy đủ với Provider claim `ATOMIC_TRANSACTION`, `order_deployment()` enlist duy nhất write target vào `SESSION`, và `bind_order()` trả `OrderWiring{provider, linked, published, bound}` sau khi preflight đạt — từ chối file lệch schema trước khi tạo provider, không seed/reset/migrate.
- **Runtime** (`runtime.py`, mới): `create_order_context()` là nơi duy nhất sở hữu principal `lab-orderer` (quyền read 4 definition + permission invoke của Action) và các `ReadGrant` cục bộ cho Warehouse/Supplier/Product/PurchaseOrder dưới tenant/scope `lab`; caller chỉ truyền `--db`/`--request-key`. `place_order()` lấy đề xuất qua `decide_database` (Function gate, không tự tính lại công thức), chọn ca quantity > 0 đầu tiên, đọc lại refs bằng chính grants của context, gọi engine `invoke(..., request_key=<key>)` — key vừa vào ledger/fingerprint/seed vừa là tham số `request_key` mà handler lưu vào cột của row. Kết quả COMMITTED thiếu create change trong execution bị coi là `OrderRefused` (fail-closed).
- **CLI** (`__main__.py`): subparser `order --db --request-key` (cả hai required) ủy quyền `run_order`; không INSERT trực tiếp, không cache/dedup, không gán success sau exception.
- **Fixture** (`fixtures/inventory.sql`): thêm bảng `request_ledger` đúng cột engine/provider yêu cầu — fixture trước đó thiếu bảng này nên mọi invoke có request_key đều không thể ghi ledger trên DB tạo từ fixture. Đây là thay đổi schema govern sẵn có của engine, không phải dữ liệu ghi bởi lệnh `order`.

### Sai lệch phạm vi cần reviewer/Main xác nhận

Hai file ngoài danh sách chính trong dispatch bị chạm tối thiểu vì đầu ra yêu cầu không thể đạt cách khác; ghi rõ để Main/reviewer phán xét thay vì lặng lẽ mở rộng:

1. `examples/replenishment/action.py` (file T01): chỉ đổi cơ chế đăng ký write trong handler từ `register_mutation` trên đơn đã resolve sang `register_create` qua seam mới, bỏ tham số `order`, thêm tham số `request_key`, `reads` bỏ `PurchaseOrder`. Không đổi model, permission, commit requirement hay ý nghĩa nghiệp vụ. Đầu ra dispatch ghi rõ "handler T01 đăng ký create qua seam mới" — không có cách đạt bằng binding/runtime thuần.
2. `examples/replenishment/fixtures/inventory.sql`: thêm DDL `request_ledger` (13 dòng) như trên.

Không chạm `src/`, `model.py`, `read.py`, quickstart/README/CHANGELOG, plan. Thay đổi sẵn có trong worktree (`docs/sprint-plans/sprint-43.md`, `model.py` của T01) giữ nguyên của worker trước.

## Changed files

- `examples/replenishment/binding.py` — PURCHASE_ORDER_BINDING, ORDER_BINDINGS, check_order_binding, order_deployment, OrderWiring, bind_order (+95/-…)
- `examples/replenishment/runtime.py` — mới (274 dòng): context đáng tin sở hữu grants, invoke qua engine, place_order/run_order
- `examples/replenishment/__main__.py` — subparser `order --db --request-key`
- `examples/replenishment/action.py` — handler đăng ký create qua seam (file T01 có sẵn chưa commit; xem sai lệch trên)
- `examples/replenishment/fixtures/inventory.sql` — thêm bảng request_ledger (xem sai lệch trên)
- `artifacts/sprint-43/S43-T02/attempt-2.md` — record này

### Verification

Probe throwaway (đã xóa sau khi chạy) tạo DB riêng qua `examples.replenishment.fixture`, chạy CLI thật bằng subprocess và đọc lại bằng kết nối sqlite3 độc lập:

| Ca | Cách làm | Quan sát |
|----|----------|----------|
| Key mới | `order --db happy.db --request-key req-happy` | exit 0, COMMITTED; observer: đúng 1 row `(5f35ba0b…, product-1, warehouse-1, supplier-1, 7, req-happy, version 1)` + đúng 1 ledger `(lab, lab-orderer, replenishment.create_purchase_order, req-happy, COMMITTED)` |
| Replay cùng key+intent | chạy lại cùng lệnh | exit 0, cùng `order_id` 5f35ba0b…, vẫn 1 row + 1 ledger (engine replay từ ledger, CLI không cache) |
| Sai intent cùng key | UPDATE `target_stock` 10→20 (đổi quantity intent) rồi chạy lại cùng key | exit 1, `DENIED: the request key and intent do not match the stored result.`; row gốc và ledger không đổi — không retarget |
| Trigger abort tại điểm ghi | DB riêng + `CREATE TRIGGER abort_order_insert BEFORE INSERT ON purchase_orders BEGIN SELECT RAISE(ABORT,'insert aborted'); END`, chạy `order --request-key req-abort` | exit 1 (DENIED), không in success; observer: 0 row, 0 ledger — rollback của cả insert lẫn ledger trong transaction |
| Quantity 0 | gọi trực tiếp `invoke_create_order` của runtime với quantity=0 trên DB mới | outcome `REJECTED: quantity_must_be_positive`; 0 row, 0 ledger |
| Guard stale | đọc refs, UPDATE `on_hand`+`version` của product-1 bằng kết nối độc lập, rồi invoke | outcome `StalePlan`; 0 row, 0 ledger — guard engine thực sự được kiểm, không chỉ đếm ở happy path |

- **Lint/type:** `uv run ruff check` 4 file chạm → All checks passed; `ruff format --check` → 4 files already formatted (sau 1 lần `ruff format` binding.py); `uv run pyright` trên 4 file → 0 errors.
- **Regression sát phạm vi:** `read` và `decide` trên DB fixture mới vẫn exit 0 (binding cũ không đổi hành vi); seam tests không bị chạm (`src/` không sửa).
- **File budget:** binding.py 381, runtime.py 274, __main__.py 67, action.py 135 dòng — đều ≤ 800; không phase/sprint ID trong code, không absolute path.
- **Limitations:** số lần handler chạy khi replay không đo trực tiếp ở ca này (suy ra từ engine `_pin_request` trả stored result trước khi chạy handler, đã chứng minh bằng count ở seam test T02a); trigger abort đi qua đường map lỗi của provider thành DENIED thay vì UNKNOWN — cả hai đều non-success và rollback đã quan sát trực tiếp.
- **Targets versus observations:** mọi tiêu chí trong bằng chứng dispatch đều đạt như bảng trên.

### Doc-sync scan

Theo phân vùng file của dispatch và plan (quickstart/README thuộc T04), attempt này không sửa docs; lệnh `order` mới được ghi trong record này và mô tả lệnh trong `--help`. Nếu reviewer áp `docs-sync.md` nghiêm ngặt cho candidate này thì đây là điểm cần Main quyết (T04 sở hữu việc ghi guide), không tự mở rộng phạm vi.

### Commit Status

- **Authorization:** not authorized (worker F không commit; checkpoint do operator riêng sau review PASS)
- **Result:** not attempted

### Assigned Gate References

- **Evidence review:** R-S43-T02 round 1 — sẵn sàng `ready_for_review`; tiêu chí đối chiếu: dòng S43-T02 trong `docs/sprint-plans/sprint-43.md` + dispatch D-S43-T02-A2
- **Frozen-snapshot manifest:** do reviewer/operator sở hữu khi PASS
- **Full-route checkpoint:** operator mới thực hiện sau review PASS trên đúng snapshot; worker không tự checkpoint

### Separate Handoff File

- **Handoff path:** None (record này là attempt artifact duy nhất theo dispatch)

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
