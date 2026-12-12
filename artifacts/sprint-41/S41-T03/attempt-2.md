# Task Result: S41-T03

**Sprint:** 41
**Task and acceptance criterion:** S41-T03-A2 — binding governed-lab SQLite theo owner direction A: nối identity + field (`name`, `on_hand`, `target_stock`) + Link warehouse/supplier vào đúng cột/FK composite bằng adapter hiện có; local wiring sở hữu scope tin cậy giới hạn fixture/demo; binding không seed/reset/đổi schema nguồn
**Attempt:** A2 (`attempt-2`, dispatch `D-S41-T03-A2`; A1 blocked superseded, giữ `attempt-1.md` làm vết blocker)
**Review cycle / round:** `R-S41-T03` round 1 — worker done, chờ evidence-reviewer gate
**Criterion reference:** assignment `S41|T03|Binding|2`; tiêu chí T03 trong `docs/sprint-plans/sprint-41.md` (direction A 2026-12-12)

## Worker Result

### Route

- **Workflow and required gates:** `light` + review (route L+R); evidence-reviewer gate `R-S41-T03` round 1 sau worker done; không commit/push (Main gom commit cuối sprint)
- **Task family and assignment basis:** `none`
- **Assigned role:** `worker`
- **Selection reason:** bounded implementation trong phạm vi file được giao
- **Relevant history refs:** `artifacts/sprint-41/S41-T03/attempt-1.md` (A1 blocked — seam thiếu → direction A), `artifacts/sprint-41/S41-T01/attempt-2.md` (schema governed-lab + ResourceBinding đã chứng minh: tenant/scope=`lab`, version=1)
- **Agent ID:** `S41T03Retry`

### Outcome

- **Status:** `ready_for_review`
- **Observable result:** tạo mới `examples/replenishment/binding.py` (288 dòng) bind đúng mapping T01-A2 đã chứng minh: `replenishment.warehouse@1.0.0`→`warehouses`/`("name",)`, `replenishment.supplier@1.0.0`→`suppliers`/`("name",)`, `replenishment.product@1.0.0`→`products`/`("name","warehouse_id","supplier_id","on_hand","target_stock")`, tenant/scope column tường minh, key/version mặc định `id`/`version`, hai `LinkBinding` source-side (`warehouse`→`warehouse_id`, `supplier`→`supplier_id`). `check_binding(database)` chạy `validate_modules(REPLENISHMENT_GROUP)` + `preflight_binding` với `HostPreflight(SQLITE, database, BINDINGS, Provider("replenishment-lab","sqlite"))` như proof T01-A2. `bind(database)` từ chối bằng `BindingRefused` (kèm diagnostics) trước khi tạo provider nếu preflight không đạt; khi đạt thì dựng `FixtureWiring` sở hữu toàn bộ scope tin cậy cục bộ: principal `lab-reader` (tenant `lab`), `ReadGrant` riêng cho 3 definition (scope `lab`, permission `<identity>.read`), authority chỉ cho phép 3 definition lab + 2 link product, capabilities chỉ cho route 1 hop product→warehouse/supplier — caller không cấp quyền. Typed read qua `query()` của adapter (`read_products`/`read_product`); traverse qua `execute_link_edge` với proof từ preflight (`warehouse_of`/`supplier_of`) — seam governed hiện có; `SQLiteProvider.fetch(traverse=...)` tự từ chối pushdown theo thiết kế adapter (ghi nhận từ A1), nên không dùng đường đó. Binding không chứa lệnh tạo/seed/reset/migrate nào: preflight mở file `mode=ro`, read mở `query_only`; cả hai file probe (hợp lệ và không tương thích) đều giữ nguyên sha256 sau preflight/read/traverse/refusal.
- **Remaining criteria/blocker:** none trong phạm vi T03-A2. `R-S41-T03` round 1 chưa chạy (reviewer chưa được giao kết quả này). Docs: đã quét `README.md`/`CHANGELOG.md`/package — chưa có mục replenishment nào thuộc phạm vi file này; quickstart/guide là phạm vi T05, không sửa ở đây.
- **Changed files:**
  - `examples/replenishment/binding.py` — file mới: mapping lab, `check_binding`, `bind`/`FixtureWiring` (typed read + governed traverse), `BindingRefused`
  - `artifacts/sprint-41/S41-T03/attempt-2.md` — record này
  - Không chạm: `src/`, `examples/replenishment/model.py`/`fixture.py`/`__init__.py`/`fixtures/inventory.sql` (chỉ đọc/tái dùng), plan, T04–T05

### Verification

- **Command or scenario and observed result:**
  - Probe scratch dưới `.tmp/replenishment-binding-probe/` (đã xoá sau khi chạy): tạo file mẫu thật bằng `create_fixture_database`, rồi:
    - `binding.check_binding(db)` → `preflight_ok=True`, `diagnostics=()`
    - `wiring.read_products()` → `[('product-1','Sample Widget',3,10), ('product-2','Sample Gadget',12,10)]`; `read_product('product-1')` values gồm `name='Sample Widget'`, `on_hand=3` (int), `target_stock=10`, `warehouse_id/supplier_id` đúng seed, `tenant/scope='lab'`, `version=1`
    - `wiring.warehouse_of(product_1)` → key `warehouse-1`, `name='Central Warehouse'`; `wiring.supplier_of(product_1)` → key `supplier-1`, `name='Acme Supply Co.'`
    - sha256 file mẫu trước/sau preflight+read+traverse: không đổi (`valid_file_sha256_unchanged=True`)
    - Bản sao không tương thích (đổi tên cột bắt buộc `target_stock`→`target_qty` trên bản sao): `check_binding` → `ok=False`, diagnostic `mapping_drift: resource 'replenishment.product' maps columns absent from 'products': ['target_stock']`; `bind()` → `BindingRefused` với đúng diagnostic đó; cột trên bản sao vẫn là `target_qty` (không bị migrate về), sha256 bản sao không đổi (`incompatible_file_sha256_unchanged=True`)
    - Probe kết thúc `PROBE OK`
  - `uv run --locked ruff check examples/replenishment/binding.py` → All checks passed; `uv run --locked ruff format --check examples/replenishment/binding.py` → 1 file already formatted (sau một lần `ruff format` trên file mới); `uv run --locked pyright examples/replenishment/binding.py` → 0 errors, 0 warnings
  - File mới 288 dòng (≤800), không chứa phase/task ID hay đường dẫn tuyệt đối trong code/comment/string (grep kiểm chứng)
- **Regression test:** Not run — không có test nào được giao trong phạm vi file T03-A2 và không thêm test mới; hành vi chứng minh bằng probe trên file mẫu thật ở trên (scratch đã xoá, lệnh/kết quả ghi trong record này để reviewer tái tạo)
- **Limitations:** traverse đi qua `execute_link_edge`+proof+authority/capabilities cục bộ chứ không qua `fetch(traverse=...)` (adapter từ chối pushdown theo thiết kế); read chưa gắn `QueryPolicy` nên row trả về đủ cột đã map cho lab reader (mẫu `test_link_execution` hiện có cũng đọc không policy) — policy/redaction chi tiết thuộc tầng đọc T04 nếu cần. Chưa probe file không tồn tại.
- **Targets versus observations:** preflight file mẫu target `ok=True` — quan sát `True`, diagnostics rỗng; typed read target 3/10 và 12/10 — quan sát đúng; traverse target warehouse-1/supplier-1 theo oracle seed — quan sát đúng tên; cột bắt buộc lệch target bị từ chối rõ + không migrate — quan sát `mapping_drift` tường minh, `BindingRefused`, sha256 không đổi

### Commit Status

- **Authorization:** không commit/push trong T03-A2 (Main gom commit cuối sprint)
- **Result:** not attempted; thay đổi để nguyên working tree (`binding.py` mới, artifact này mới)

### Assigned Gate References

- **Evidence review:** assigned (`R-S41-T03` round 1); worker `ready_for_review`, reviewer viết report riêng khi Main giao
- **Frozen-snapshot manifest:** Not required
- **Full-route checkpoint:** Not planned
- **Round outcomes / continuation:** A1 blocked superseded bởi owner direction A (schema governed-lab); vòng review đầu tiên áp dụng lên implementation A2 này. Source đóng băng từ record này tới khi có PASS.

### Separate Handoff File

- **Handoff path:** `None`

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
