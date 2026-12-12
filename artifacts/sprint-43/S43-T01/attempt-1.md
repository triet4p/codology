# Task Result: S43-T01

**Sprint:** Sprint 43
**Task and acceptance criterion:** S43-T01 — hợp đồng Action tạo đơn (route L): khai báo model đọc lại đơn + Action nhận đúng đối tượng/phạm vi, chỉ lượng dương, reads/writes khai báo rõ; handler đăng ký mutation qua context được cấp, không I/O ngoài, không tự mở SQL; graph load/link đúng Action và đích ghi; mô tả vectơ đề xuất `0` để T02 xác nhận từ chối/không tạo đơn.
**Attempt:** 1 (A1)
**Dispatch:** D-S43-T01-A1, parent ROOT; task_key `S43|T01|Action|1`

## Worker Result

### Route

- **Workflow and required gates:** light (route L); no commit/push (Main gom cuối sprint)
- **Assigned role:** worker
- **Selection reason:** implement khai báo model đơn + Action trong đúng 2 file được giao
- **Relevant history refs:** none (`routing_refs: none`)

### Outcome

- **Status:** implementation_complete trong phạm vi file T01, kèm một open finding về seam tạo row cho T02/owner (xem dưới)
- **Observable result:**
  - `model.py`: thêm `PurchaseOrder` (`replenishment.purchase_order@1.0.0`) — trường lượng `quantity: int` và ba Link `one/navigable/required` tới `Product`/`Warehouse`/`Supplier` (đúng cột `product_id`/`warehouse_id`/`supplier_id`/`quantity` của bảng `purchase_orders` trong fixture S41). Order được khai báo ở nhóm module riêng `PurchaseOrderCatalog` (`replenishment.purchase_order_catalog`, `PURCHASE_ORDER_GROUP`) thay vì nhồi vào `REPLENISHMENT_GROUP` cũ, nên binding/preflight của đường read S41 (chưa có ResourceBinding cho đơn) không bị phá trước khi T02/T03 enrol bảng đơn.
  - `action.py` (mới): `CreatePurchaseOrder` (`replenishment.create_purchase_order@1.0.0`, permission `replenishment.create_purchase_order.invoke`, `commitRequirement = ATOMIC`) nhận đúng đề xuất có kiểu S42 qua các tham số có kiểu: `order: ObjectRef[PurchaseOrder]`, `product: ObjectRef[Product]`, `warehouse: ObjectRef[Warehouse]`, `supplier: ObjectRef[Supplier]`, `quantity: int`, `reason: str`. Khai báo rõ `reads = (Product, Warehouse, Supplier, PurchaseOrder)`, `writes = (PurchaseOrder,)`. Handler chỉ qua context được cấp: `ctx.require(quantity > 0, reason="quantity_must_be_positive")` là phép kiểm đầu tiên; sau đó `register_guard` cho product/warehouse/supplier của đề xuất và đúng một `register_mutation` trên đơn với `product`/`warehouse`/`supplier` (key của các ref đã resolve), `quantity` và `expectedVersion`. Không I/O, không SQL, không tự mở kết nối; `reason` là provenance của đề xuất, không phải trường lưu trên đơn.
  - Graph: `load_order_model()` nạp ba nhóm (`REPLENISHMENT_GROUP`, `PURCHASE_ORDER_GROUP`, `ORDER_GROUP`), `link_order_model()`/`build_order_snapshot()` cho sẵn để T02 bind.
- **Remaining criteria/blocker:** không còn trong phạm vi 2 file. Việc tạo một row `purchase_orders` mới ở runtime nằm ở T02 — xem open finding.
- **Vectơ đề xuất `0` cho T02:** đề xuất của `product-2` (on_hand 12 / target_stock 10 → quantity `0`, reason `đã đủ`) đưa vào Action phải bị từ chối tại contract: `ctx.require(quantity > 0)` sai → `BusinessRejected("quantity_must_be_positive")` (ở tầng engine: outcome REJECTED) trước khi bất kỳ guard/mutation nào được đăng ký, tức không tạo đơn. Đã kiểm chứng trực tiếp trên handler thật với stub context (xem Verification): quantity `0` và `-3` đều bị từ chối và không đăng ký gì; quantity `7` đăng ký đúng một mutation. T02 cần xác nhận lại vectơ này trên runtime/engine invoke thật.

### Open finding (quan trọng, cho T02/owner)

Handler hiện đăng ký mutation trên một `PurchaseOrder` đã được resolve qua `ObjectRef` — tức hợp đồng Action này đổi một dòng đơn đã tồn tại thành đơn hoàn chỉnh. Engine hiện tại **không có seam tạo/insert business row**: `ScopedUoW` chỉ có `register_mutation`/`register_guard` trên `ResolvedObject` sẵn có (`src/codology/actions/uow_context.py`), `GuardedWrite` là UPDATE có guard theo khóa+version, và `SQLiteProvider.apply` chạy guarded UPDATE. Fixture S41 để bảng `purchase_orders` rỗng. Theo mục "Quyết định và blocker" trong `docs/sprint-plans/sprint-43.md`, đây là capability core/adapter cần owner quyết scope/route riêng nếu T02 không tự cấp được draft row trong cùng transaction qua seam đã có; không thay bằng INSERT trực tiếp từ CLI/runtime hay sidecar dedup.

### Changed files

- `examples/replenishment/model.py` — thêm `PURCHASE_ORDER`, `PurchaseOrder`, `PurchaseOrderCatalog`, `PURCHASE_ORDER_GROUP` + export (151 dòng)
- `examples/replenishment/action.py` — mới: `CreatePurchaseOrder` + module/group + `load/link/build_order_snapshot` (132 dòng)
- `artifacts/sprint-43/S43-T01/attempt-1.md` — record này

### Verification

- **Command or scenario and observed result:**
  - `uv run --locked ruff check examples/replenishment/model.py examples/replenishment/action.py` → All checks passed.
  - `uv run --locked ruff format --check examples/replenishment/model.py examples/replenishment/action.py` → 2 files already formatted.
  - `uv run --locked pyright examples/replenishment/model.py examples/replenishment/action.py` → 0 errors, 0 warnings.
  - Scratch verify trong `.tmp/s43-t01/verify_action.py` (đã xóa sau khi chạy): `load_order_model()`/`link_order_model()` chứa đúng 6 định nghĩa gồm `replenishment.create_purchase_order` và `replenishment.purchase_order`; Action `reads` = product/warehouse/supplier/purchase_order, `writes` = đúng `replenishment.purchase_order`, permission `replenishment.create_purchase_order.invoke`; `PurchaseOrder` có scalar `quantity` + ba link product/warehouse/supplier. Handler với stub ctx: quantity `0` → `BusinessRejected: quantity_must_be_positive`, guards/mutations rỗng; quantity `-3` → cùng lý do từ chối; quantity `7` → guards `[product-1, warehouse-1, supplier-1]`, đúng một mutation `{product: product-1, warehouse: warehouse-1, supplier: supplier-1, quantity: 7, expectedVersion: 1}` trên `order-1`. `VERIFY OK`.
  - Hồi quy S41/S42: fixture mới `.tmp/s43-t01/db/demo.sqlite`; `read` trả đúng product-1 (3/10) và product-2 (12/10) cùng warehouse-1/supplier-1; `decide` trả quantity `7`/`thiếu hàng` và `0`/`đã đủ` như trước — đường read không đổi vì nhóm đơn tách riêng.
- **Regression test:** Not added — assignment không yêu cầu test cố định; bằng chứng bằng scratch verify trên handler thật + load/link graph + hồi quy read/decide phủ trực tiếp tiêu chí T01. Runtime invoke thật thuộc T02.
- **Limitations:** chưa invoke Action qua engine/provider thật (ngoài phạm vi file T01; thuộc T02). Seam tạo row mới xem open finding ở trên.
- **Targets versus observations:** load/link chứa Action + đích ghi purchase_order → observed đủ 6 định nghĩa; writes đúng một đích `replenishment.purchase_order` → observed đúng; vectơ 0 bị từ chối, không đăng ký → observed `quantity_must_be_positive`, rỗng; vectơ dương 7 → một mutation đúng khóa/quantity.

### Doc-sync scan

- Không có file docs nào trong phạm vi được giao (`action.py`/`model.py` + artifact). Quickstart/README/CHANGELOG thuộc T04 và đợt gom cuối sprint của Main theo phân vùng file của plan; không tự sửa ngoài phạm vi.

### Commit Status

- **Authorization:** not authorized (Main gom commit cuối sprint; không commit/push trong attempt này)
- **Result:** not attempted

### Assigned Gate References

- **Evidence review:** not assigned in this dispatch (route L)
- **Frozen-snapshot manifest:** Not required (route L, không checkpoint)
- **Full-route checkpoint:** Not planned

### Separate Handoff File

- **Handoff path:** None

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
