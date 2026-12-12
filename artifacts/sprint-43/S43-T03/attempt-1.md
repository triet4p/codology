# Task Result: S43-T03

**Sprint:** Sprint 43
**Task and acceptance criterion:** S43-T03 — đọc lại đơn đã commit (route L): sau `order` commit, mở reader mới trên cùng file, lấy đơn đúng identity qua binding typed, trình bày toàn bộ field nghiệp vụ đã đọc (không echo action result, không báo readback thành công khi không đọc được); lỗi đọc sau commit → message phân biệt lỗi ghi. Bằng chứng: ID + toàn bộ field đối chiếu observer SQLite độc lập; output chỉ đúng 1 đơn tương ứng; ruff + format --check + pyright phạm vi chạm pass.
**Attempt:** 1 (A1)
**Dispatch:** D-S43-T03-A1, parent ROOT; task_key `S43|T03|Readback|1`

## Worker Result

### Route

- **Workflow and required gates:** light (route L); không evidence review/checkpoint được gán cho attempt này — Main sở hữu gate
- **Assigned role:** worker
- **Selection reason:** assigned route L của dispatch
- **Relevant history refs:** `artifacts/sprint-43/S43-T02/attempt-2.md` (T02-A2 PASS: `order` qua guarded create, outcome/ID đã commit); `artifacts/sprint-43/checkpoints/S43-T02-C1.md`. `routing_refs`: các ref trên

### Outcome

- **Status:** implementation_complete — mọi tiêu chí trong phạm vi đạt bằng bằng chứng quan sát trực tiếp bên dưới
- **Observable result:** `python -m examples.replenishment order --db <file> --request-key <key>` commit đơn qua engine như T02, rồi mở reader mới (binding + provider riêng) trên cùng file, lấy đơn theo đúng identity từ execution đã commit qua typed binding, và chỉ in dữ liệu đã đọc lại. Lệnh độc lập `read-order --db <file> --order-id <id>` đọc lại một đơn đã commit theo cùng đường. File DB trong mọi ca kiểm chứng có đúng 1 `purchase_orders` row tương ứng.
- **Remaining criteria:** không còn trong phạm vi T03. Replay hiển thị (cùng request key) thuộc T04; quickstart thuộc T04.

### Cách hoạt động

- `binding.py`: thêm `check_purchase_order_binding` (preflight REPLENISHMENT_GROUP + PURCHASE_ORDER_GROUP trên ORDER_BINDINGS) và `PurchaseOrderWiring`/`bind_purchase_order` — reader principal `lab-reader` với read grants cho cả 4 definitions, query `PurchaseOrder` theo `id` và traverse 3 links `product`/`warehouse`/`supplier` qua bound link graph. `_LabAuthority`/`_LabCapabilities` được tổng quát hoá theo bảng link được phép cho cả hai nguồn PRODUCT và PURCHASE_ORDER; phần traverse dùng chung chuyển vào `_traverse_link` (FixtureWiring delegate sang đó, hành vi `read` cũ không đổi — đã kiểm chứng hồi quy bằng lệnh `read`).
- `read.py`: thêm `PurchaseOrderReport` (id, quantity, request_key + product/warehouse/supplier dạng {id, name} từ traversal), `read_purchase_order` (bind reader mới trong mỗi lần gọi; field thiếu/sai kiểu → ValueError; không có đơn/link đích → LookupError), `render_purchase_order`, và `run_read_order` cho lệnh `read-order` (file thiếu/không phải file → 2; binding/đọc lỗi → 1 kèm message "could not be read").
- `__main__.py`: thêm subcommand `read-order --order-id`; nhánh `order` nay compose trong entry point: kiểm tra file → `place_order` (runtime T02, không sửa) → `read_purchase_order` trên cùng file bằng reader mới → in JSON readback. Output không còn là action result (`outcome`/`product_id` top-level của bản T02 bị bỏ khỏi đường CLI này). Lỗi ghi bị từ chối giữ nguyên message `order refused`; lỗi đọc sau commit dùng message riêng `order <id> was committed but could not be read back from <file>: ...`, exit 1, không in JSON thành công. `runtime.run_order` vẫn là public API nguyên vẹn (ngoài phạm vi sửa), đường CLI dùng `place_order` để lấy identity đã commit rồi đọc lại.

### Changed files

- `examples/replenishment/binding.py` — purchase-order read binding/wiring + tổng quát hoá authority/capabilities + `_traverse_link` dùng chung (381 → 539 dòng, dưới ngân sách 800)
- `examples/replenishment/read.py` — `PurchaseOrderReport`, `read_purchase_order`, `render_purchase_order`, `run_read_order`
- `examples/replenishment/__main__.py` — lệnh `read-order`; `order` compose place → fresh readback → in dữ liệu đã đọc
- `artifacts/sprint-43/S43-T03/attempt-1.md` — record này

Không chạm `src/`, T01–T02 (`model.py`/`action.py`/`runtime.py` chỉ đọc/tái dùng — thay đổi `model.py` và plan có sẵn trong worktree từ trước attempt này, giữ nguyên), quickstart, plan. Không commit/push.

## Verification

Mọi lệnh chạy bằng `.venv/Scripts/python.exe` từ repo root; DB kiểm chứng ở `.tmp/s43t03/` (scratch trong workspace, không thuộc phạm vi commit).

### Ca chính: order → fresh readback → observer đối chiếu

```
.venv\Scripts\python.exe -m examples.replenishment.fixture --db .tmp/s43t03/main.db
.venv\Scripts\python.exe -m examples.replenishment order --db .tmp/s43t03/main.db --request-key s43t03-readback-1
```

Output (exit 0), chỉ gồm dữ liệu đọc lại, không `outcome`/action echo:

```json
{
  "id": "240eac300ce190b5ed89211623176ae0",
  "quantity": 7,
  "request_key": "s43t03-readback-1",
  "product": { "id": "product-1", "name": "Sample Widget" },
  "warehouse": { "id": "warehouse-1", "name": "Central Warehouse" },
  "supplier": { "id": "supplier-1", "name": "Acme Supply Co." }
}
```

Observer SQLite độc lập (sqlite3 thuần, không qua codology) trên cùng file:

```
observer rows: [{"id": "240eac300ce190b5ed89211623176ae0", "product_id": "product-1", "warehouse_id": "warehouse-1", "supplier_id": "supplier-1", "quantity": 7, "request_key": "s43t03-readback-1"}]
```

Script đối chiếu khẳng định: đúng 1 row; `id`, `quantity`, `request_key` bằng nhau; `product.id`/`warehouse.id`/`supplier.id` bằng đúng FK `product_id`/`warehouse_id`/`supplier_id`; 3 tên traversed bằng tên trong bảng products/warehouses/suppliers. Kết quả: `OBSERVER MATCH`.

### Lệnh độc lập `read-order`

```
.venv\Scripts\python.exe -m examples.replenishment read-order --db .tmp/s43t03/main.db --order-id 240eac300ce190b5ed89211623176ae0
```
Exit 0, JSON trùng khớp toàn bộ field với output của `order` ở trên.

### Lỗi đọc sau commit (phân biệt lỗi ghi, không báo thành công giả)

Chạy composition với bước read-back bị thay bằng LookupError (chỉ trong script kiểm chứng tại `.tmp`, `place_order` thật vẫn commit):

```
exit: 1
stdout: ''
stderr: error: order 04a7e5fc59f7fc59c653acde941d5aec was committed but could not be read back from .tmp\s43t03\fail.db: purchase order '04a7e5fc59f7fc59c653acde941d5aec' is not readable in this fixture.
observer purchase_orders: [('04a7e5fc59f7fc59c653acde941d5aec', 7, 's43t03-fail-1')]
```

Row thật sự đã commit trong SQLite, nhưng CLI exit 1, stdout rỗng, message tách bạch "was committed but could not be read back" khỏi "order refused".

### Các ca lỗi/hồi quy khác (đều quan sát trực tiếp)

- `read-order` với `--order-id does-not-exist`: exit 1, `error: purchase order 'does-not-exist' could not be read from ...: purchase order 'does-not-exist' is not readable in this fixture.`
- Xoá warehouse đích (FK off, observer-side) rồi `read-order` cùng id: exit 1, không in JSON — chứng minh report đi qua traversal typed chứ không echo FK thô: `error: purchase order '...' could not be read from ...: the link edge state is inconsistent.`
- Lệnh `read` cũ trên `main.db`: exit 0, output products nguyên vẹn (hồi quy của refactor `_traverse_link`).
- Lệnh `decide`: exit 0.

### Tĩnh phạm vi chạm

```
.venv\Scripts\python.exe -m ruff check examples/replenishment/binding.py examples/replenishment/read.py examples/replenishment/__main__.py
.venv\Scripts\python.exe -m ruff format --check examples/replenishment/binding.py examples/replenishment/read.py examples/replenishment/__main__.py
.venv\Scripts\python.exe -m pyright examples/replenishment/binding.py examples/replenishment/read.py examples/replenishment/__main__.py
```

Kết quả: `All checks passed!` · `3 files already formatted` · `0 errors, 0 warnings, 0 informations`.

### Targets versus observations

| Tiêu chí dispatch | Quan sát |
|---|---|
| Reader mới trên cùng file sau commit, đúng identity qua binding typed | `bind_purchase_order` tạo provider/principal/grants mới trong `read_purchase_order`; query `PurchaseOrder` theo `id` từ execution đã commit |
| Toàn bộ field nghiệp vụ đã đọc, không echo action result | id + quantity + request_key + product/warehouse/supplier (id+name qua traversal); output không chứa `outcome` hay field suy từ `OrderReport` |
| Không báo readback thành công khi không đọc được | Ca sabotage read-back: exit 1, stdout rỗng dù row đã commit |
| Lỗi đọc sau commit phân biệt lỗi ghi | Message "was committed but could not be read back" ≠ "order refused" |
| ID + toàn bộ field đối chiếu observer; đúng 1 đơn | `OBSERVER MATCH` ở trên; đúng 1 row trong `purchase_orders` |
| ruff + format --check + pyright phạm vi chạm | Cả ba pass (trích dẫn ở trên) |

### Doc-sync scan

- Thay đổi user-visible thuộc phạm vi được gán chỉ gồm 3 file code + record này. Không cập nhật README/CHANGELOG/quickstart trong attempt này: dispatch giới hạn file và dành quickstart cho T04, Main gom commit/docs cuối sprint — đã ghi nhận để Main xử lý khi gom, không phải follow-up bị che giấu.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

- Không có finding mở trong phạm vi. Lưu ý để Main/reviewer biết: đường CLI `order` không còn dùng `runtime.run_order` (vẫn public API, không sửa theo phạm vi file); muốn dùng lại phải tự compose place + readback như `_run_order_with_readback` trong `__main__.py`.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
