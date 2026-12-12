# Task Result: S41-T01

**Sprint:** 41
**Task and acceptance criterion:** S41-T01-A2 — chuyển fixture sang governed-lab SQLite để adapter hiện có bind được: schema lab thêm cột tenant/scope/version (NOT NULL, default lab) + unique(tenant,key) + FK composite theo tenant; giữ tạo mới từ SQL xác định, từ chối ghi đè, dọn file tự tạo khi seed lỗi, seed 2 ca (3/10 và 12/10) + purchase_orders rỗng, CLI `fixture --db` như cũ
**Attempt:** A2 (`attempt-2`, dispatch `D-S41-T01-A2`, owner direction A 2026-12-12; thay thế A1 về schema)
**Criterion reference:** assignment `S41|T01|Fixture|2`

## Worker Result

### Route

- **Workflow and required gates:** `light` (route L); no review/checkpoint assigned; no commit/push (Main gom commit cuối sprint)
- **Task family and assignment basis:** `none`
- **Assigned role:** `worker`
- **Selection reason:** bounded implementation trong phạm vi file được giao
- **Relevant history refs:** `attempt-1.md` (schema cũ), `artifacts/sprint-41/S41-T03/attempt-1.md` (blocker seam → direction A)
- **Agent ID:** `S41T01Redo`

### Lab values for T03-A2 (reuse exactly)

- **tenant = `lab`**, **scope = `lab`**, **row version = `1`** trên mọi row seed và mọi bảng.
- DDL defaults: `tenant TEXT NOT NULL DEFAULT 'lab'`, `scope TEXT NOT NULL DEFAULT 'lab'`, `version INTEGER NOT NULL DEFAULT 1` (version là row-version số nguyên — dạng `_read_plan`/`_page` đọc bằng `int(...)` và `preflight` yêu cầu NOT NULL).
- ResourceBinding đã chứng minh (T03-A2 tái dùng nguyên mapping này):
  - `replenishment.warehouse@1.0.0` → bảng `warehouses`, columns `("name",)`, `tenant_column="tenant"`, `scope_column="scope"`, key mặc định `id`, version mặc định `version`
  - `replenishment.supplier@1.0.0` → bảng `suppliers`, columns `("name",)`, tenant/scope như trên
  - `replenishment.product@1.0.0` → bảng `products`, columns `("name", "warehouse_id", "supplier_id", "on_hand", "target_stock")`, links `LinkBinding("warehouse", WAREHOUSE, "navigable", "warehouse_id")` và `LinkBinding("supplier", SUPPLIER, "navigable", "supplier_id")` (source-side, `unique_target=False` mặc định)
- Grant/read của T03-A2 phải dùng tenant `lab` và scope `lab` để khớp row seed.

### Outcome

- **Status:** `implementation_complete`
- **Observable result:** `examples/replenishment/fixtures/inventory.sql` nay là schema governed-lab cho cả 4 bảng `warehouses`/`suppliers`/`products`/`purchase_orders`: mỗi bảng có `tenant`/`scope`/`version` NOT NULL (default lab như trên), `PRIMARY KEY (tenant, id)` (unique(tenant,key), origin `pk`), FK composite theo tenant `products(tenant, warehouse_id)→warehouses(tenant, id)`, `products(tenant, supplier_id)→suppliers(tenant, id)`, `purchase_orders(tenant, product_id)→products(tenant, id)` và tương tự tới warehouses/suppliers. Seed giữ nguyên nghiệp vụ A1: `product-1` 3/10, `product-2` 12/10 (cùng `warehouse-1`/`supplier-1`), `purchase_orders` rỗng. `preflight_binding` trên resource T02 đạt `ok=True`.
- **Remaining criteria/blocker:** none trong phạm vi T01-A2. Governed wiring/read đầy đủ thuộc T03-A2. README/CHANGELOG/quickstart nằm ngoài phạm vi file của T01.
- **Changed files:**
  - `examples/replenishment/fixtures/inventory.sql` — schema governed-lab + seed mang tenant/scope/version tường minh (thay thế schema A1)
  - `artifacts/sprint-41/S41-T01/attempt-2.md` — record này
  - `examples/replenishment/fixture.py` — **không chạm**: refuse-overwrite (kiểm tra tồn tại + `touch(exist_ok=False)`), xoá file tự tạo khi seed lỗi (`except BaseException` → `unlink`), tạo thư mục cha, CLI `python -m examples.replenishment.fixture --db` đã thỏa toàn bộ mục "Giữ" của assignment; không có thay đổi behavior cần thiết
  - `examples/replenishment/__init__.py`, `model.py` — không chạm (không đổi export; model giữ nguyên theo contract)

### Verification

- **Command or scenario and observed result:**
  - `uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/replenishment-a2/demo.sqlite` → `created fixture database: ...`, exit 0
  - Observer SQLite `mode=ro` độc lập trên file mới: tables `[products, purchase_orders, suppliers, warehouses]`; cả 4 bảng đều có `id/tenant/scope/version` với notnull=1 (tenant/scope dflt `'lab'`, version dflt `1`, PK `(tenant,id)`); unique index `sqlite_autoindex_*` origin `pk` trên `[tenant, id]` ở cả 4 bảng (purchase_orders thêm unique `[request_key]`); FK products→`(tenant, warehouse_id)→warehouses(tenant,id)` + `(tenant, supplier_id)→suppliers(tenant,id)`, purchase_orders→products/warehouses/suppliers cùng dạng composite; warehouses `[('warehouse-1','lab','lab','Central Warehouse',1)]`, suppliers `[('supplier-1','lab','lab','Acme Supply Co.',1)]`, products `[('product-1',...,'warehouse-1','supplier-1',3,10,1), ('product-2',...,'warehouse-1','supplier-1',12,10,1)]`; `purchase_orders_count: 0`; `foreign_key_check: []`; `integrity_check: ok`
  - Chạy lại cùng `--db .tmp/replenishment-a2/demo.sqlite` → exit 2, `refusing to overwrite existing database ... (choose a new file)`; sha256 trước/sau đều `d14518d5fc5ec7cf46daf5d5384fce82ca1ed76611728ea6e9836927ba9eeb44`
  - `preflight_binding(validate_modules(REPLENISHMENT_GROUP), HostPreflight(SQLITE, db, bindings, Provider("replenishment-lab","sqlite")))` với đúng ResourceBinding ở mục Lab values → `validation.ok: True`, diagnostics `()`, `preflight.ok: True`, diagnostics `()`, graph có 2 edges (product→warehouse, product→supplier). Chứng minh seam đủ cho T03-A2 governed wiring đầy đủ
  - `uv run --locked ruff check examples/replenishment/fixture.py examples/replenishment/__init__.py` → All checks passed; `ruff format --check` cùng phạm vi → 2 files already formatted; `uv run --locked pyright` cùng phạm vi → 0 errors, 0 warnings (file chạm là SQL/artifact; gate Python chạy trên package file được giao)
- **Regression test:** Not run — không có test được giao trong phạm vi T01-A2 và không thêm test mới; hành vi chứng minh bằng CLI + observer read-only + preflight ở trên. Scratch verify dưới `.tmp/` đã xoá sau khi chạy
- **Limitations:** proof preflight dùng Provider khai báo tối thiểu (`kind="sqlite"`, không capability) vì T02 model không có Action nào đòi capability; T03-A2 governed wiring (grant/principal/provider thật) vẫn phải tự dựng. DB seed-failure cleanup giữ nguyên code A1, không có đường test mới trong phạm vi này
- **Targets versus observations:** seed targets 3/10 và 12/10 — quan sát đúng hai row; purchase_orders target 0 — quan sát 0; preflight target `ok=True` — quan sát đúng

### Commit Status

- **Authorization:** không commit/push trong T01-A2 (Main gom commit cuối sprint)
- **Result:** not attempted; thay đổi để nguyên working tree (`inventory.sql` sửa, artifact này mới)

### Separate Handoff File

- **Handoff path:** `None`

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization.
