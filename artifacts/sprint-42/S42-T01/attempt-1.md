# Task Result: S42-T01

**Sprint:** Sprint 42
**Task and acceptance criterion:** S42-T01 — khai báo Function bổ sung hàng trong model, gọi qua cơ chế link/execute Codology từ dữ liệu typed-read của S41, trả đề xuất có kiểu (identity + input + quantity + lý do); lệnh `decide` chỉ hiển thị, không ghi DB.
**Attempt:** 1 (A1)
**Review cycle / round:** R-S42-T01 round 1
**Criterion reference:** `docs/sprint-plans/sprint-42.md` tiêu chí nghiệm thu 1–2 và dòng task S42-T01 (route L+R)

## Worker Result

### Route

- **Workflow and required gates:** light + assigned evidence review R-S42-T01 round 1; no checkpoint; no commit/push (Main gom cuối sprint)
- **Task family and assignment basis:** dispatch D-S42-T01-A1, parent ROOT; scoped authority đã chốt, không hỏi lại role
- **Assigned role:** worker
- **Selection reason:** implement Function + decide trong phạm vi 3 file được giao
- **Relevant history refs:** none

### Outcome

- **Status:** ready_for_review
- **Observable result:** `ReplenishmentQuantity` Function (`replenishment.replenishment_quantity@1.0.0`, permission `replenishment.replenishment_quantity.invoke`, params `on_hand: int` + `target_stock: int`, `result = int`, handler `max(0, target_stock - on_hand)`) được khai báo trong `model.py` và export cùng module với Product/Warehouse/Supplier. `decision.py` đọc dữ liệu typed qua đường S41 (`read_inventory`), rồi gọi Function qua `bind_function` + `bind_function_contract` + `call_function` (snapshot/link từ `link_model()`/`snapshot()`) với principal cục bộ của demo chỉ mang đúng invoke permission đó — không gọi handler trực tiếp, không policy allow-all. Mỗi product cho một `ReplenishmentProposal` có kiểu: product/warehouse/supplier (id + name), on_hand, target_stock, quantity (kết quả Function), reason (`thiếu hàng` khi quantity > 0, `đã đủ` khi bằng 0). `decide` chỉ render JSON, không ghi DB. Công thức chỉ nằm trong handler của Function; `__main__.py` chỉ dispatch lệnh.
- **Remaining criteria/blocker:** none trong phạm vi T01. Giải thích trong quickstart thuộc S42-T02 theo phân vùng file của plan.
- **Changed files:**
  - `examples/replenishment/model.py` — thêm `ReplenishmentQuantity` Function, DefinitionKey + permission, export trong module/definitions (122 dòng sau)
  - `examples/replenishment/decision.py` — mới: gọi Function qua gate, `ReplenishmentProposal`, `decide_inventory`/`decide_database`/`run_decide` (187 dòng)
  - `examples/replenishment/__main__.py` — thêm subcommand `decide --db` (49 dòng)
  - `artifacts/sprint-42/S42-T01/attempt-1.md` — record này

### Verification

- **Command or scenario and observed result:**
  - DB mới: `uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/s42-t01/demo2.sqlite`, rồi read-only observer (`mode=ro`) trước khi decide: sha256 `d14518d5fc5ec7cf46daf5d5384fce82ca1ed76611728ea6e9836927ba9eeb44`, counts warehouses=1/suppliers=1/products=2/purchase_orders=0, products (3,10) và (12,10).
  - `uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/s42-t01/demo2.sqlite` → product-1: quantity **7**, reason `thiếu hàng` (3/10); product-2: quantity **0**, reason `đã đủ` (12/10); cả hai kèm đúng warehouse-1/supplier-1.
  - Observer read-only sau decide: sha256 không đổi (`d14518d5…b44`), số đơn vẫn **0**, products không đổi.
  - Ca biến đổi theo tiêu chí: copy fixture, `UPDATE products SET on_hand=8 WHERE id='product-1'` (sha `c8f77e7c…ebcc8` trước decide) → decide cho product-1 quantity **2**, reason `thiếu hàng`; sha sau decide không đổi, purchase_orders vẫn 0.
  - `uv run --locked --no-dev python -m examples.replenishment read --db …` trên DB mới vẫn chạy đúng sau khi thêm Function vào module (preflight/binding S41 không vỡ).
  - `uv run --locked ruff check` 3 file chạm: All checks passed. `ruff format --check`: 3 files already formatted. `pyright` 3 file: 0 errors, 0 warnings.
- **Regression test:** Not added — assignment không yêu cầu test cố định và bằng chứng runtime trên DB mới (2 ca seed + ca mutated 8→2 + observer sha/count trước-sau) phủ trực tiếp tiêu chí; không sửa `src/` hay contract nào của S41.
- **Limitations:** Quickstart (`docs/dev/replenishment-quickstart.md`) không thuộc phạm vi file T01; phần giải thích quyết định cho developer là deliverable S42-T02. Function dùng params nguyên thuần từ typed read (không `reads=`), đúng seam hiện có của `call_function`; handler không cần đọc lại DB.
- **Targets versus observations:** quantity ca 1 target 7 → observed 7; ca 2 target 0 → observed 0; ca mutated target 2 → observed 2; purchase_orders target 0 trước/sau → observed 0/0; sha256 DB không đổi qua decide ở cả DB seed và bản mutated.

### Commit Status

- **Authorization:** not authorized (Main gom commit cuối sprint; không commit/push trong attempt này)
- **Result:** not attempted

### Assigned Gate References

- **Evidence review:** assigned — R-S42-T01 round 1, criterion = tiêu chí T01 trong `docs/sprint-plans/sprint-42.md`; reviewer không phải worker này, report do reviewer sở hữu
- **Frozen-snapshot manifest:** Not required (route L+R, không checkpoint)
- **Full-route checkpoint:** Not planned
- **Round outcomes / continuation:** round 1 pending; worker freeze source từ `ready_for_review` đến khi reviewer/Main kết luận

### Separate Handoff File

- **Handoff path:** None

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
