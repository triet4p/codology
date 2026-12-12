# Task Result: S41-T04

**Sprint:** 41
**Task and acceptance criterion:** S41-T04 — lệnh `read` đọc typed `Product` + `Warehouse` và traverse product→warehouse/supplier qua binding T03 trên file mẫu governed-lab, không hardcode kết quả, không thay traversal bằng SQL nghiệp vụ; lỗi file/binding thiếu → exit≠0 + message đúng bước
**Attempt:** A1 (`attempt-1`, dispatch `D-S41-T04-A1`)
**Criterion reference:** assignment `S41|T04|Read|1`; tiêu chí T04 trong `docs/sprint-plans/sprint-41.md`

## Worker Result

### Route

- **Workflow and required gates:** `light` (route L); no review/checkpoint assigned; no commit/push (Main gom commit cuối sprint)
- **Task family and assignment basis:** `none`
- **Assigned role:** `worker`
- **Selection reason:** bounded implementation trong phạm vi file được giao
- **Relevant history refs:** `artifacts/sprint-41/S41-T01/attempt-2.md` (oracle governed-lab: product-1 3/10, product-2 12/10, warehouse-1/supplier-1), `artifacts/sprint-41/S41-T03/attempt-2.md` + `reviews/S41-T03-R1.md` PASS (binding `bind`/`check_binding`, `FixtureWiring.read_products`/`warehouse_of`/`supplier_of`)
- **Agent ID:** `S41T04Read`

### Outcome

- **Status:** `implementation_complete`
- **Observable result:** tạo mới `examples/replenishment/read.py` và `examples/replenishment/__main__.py`. Lệnh `python -m examples.replenishment read --db <file>` (và module trực tiếp `python -m examples.replenishment.read --db <file>`) in một JSON object `{"products": [...]}` gồm `id`, `name`, `on_hand`, `target_stock` và `warehouse`/`supplier` đã traverse (`id`, `name`). Đọc đi qua `bind()` của T03: `read_products()` trả typed `Product` rows, `warehouse_of()`/`supplier_of()` traverse link qua proof/bound graph của binding — file `read.py`/`__main__.py` không chứa SQL, không hardcode identity/giá trị nào của fixture. Giá trị được trích typed từ `QueryRow.values` (`name` dạng str, `on_hand`/`target_stock` đúng `int`, thiếu/sai kiểu → `ValueError` nêu rõ field). Xử lý lỗi theo từng bước, không catch-all: file không tồn tại → exit 2, stderr `error: database file does not exist: <path>` kèm hint tạo fixture; đường dẫn không phải file thường → exit 2; `BindingRefused` → exit 1 với nguyên văn diagnostic của engine (`error: binding refused for <path>: binding refused: mapping_drift: ...`); `LookupError` khi product/link không đọc được → exit 1 với message gốc. Lỗi engine khác không bị bắt nên giữ nguyên ngữ nghĩa/traceback. Đọc không tạo/sửa file nguồn.
- **Remaining criteria/blocker:** none trong phạm vi T04. Docs quickstart thuộc T05 (ngoài phạm vi file được giao); README/CHANGELOG không có mục replenishment thuộc phạm vi hiện tại — không sửa ở task này.
- **Changed files:**
  - `examples/replenishment/read.py` — file mới: `read_inventory` (typed read + traverse qua binding T03), `render_report`, `run_read` (exit code/message theo bước), `main` CLI `--db`
  - `examples/replenishment/__main__.py` — file mới: package entry point, subcommand `read --db` uỷ quyền cho `run_read`
  - `artifacts/sprint-41/S41-T04/attempt-1.md` — record này
  - Không chạm: `src/`, `examples/replenishment/model.py`/`binding.py`/`fixture.py`/`__init__.py`/`fixtures/inventory.sql` (chỉ đọc/tái dùng), plan, quickstart T05

### Verification

- **Command or scenario and observed result:**
  - Probe scratch dưới `.tmp/s41-t04-probe/` (đã xoá sau khi chạy, gồm cả lần chạy lại sau `ruff format`): tạo file mẫu thật bằng CLI `examples.replenishment.fixture`, rồi chạy CLI thật `examples.replenishment read --db <file>` qua subprocess:
    - File mẫu: exit 0; JSON khớp oracle T01-A2 — `product-1` Sample Widget 3/10, `product-2` Sample Gadget 12/10, cả hai `warehouse-1` Central Warehouse và `supplier-1` Acme Supply Co.; `on_hand`/`target_stock` là `int`
    - Observer read-only độc lập (`sqlite3` URI `mode=ro`, JOIN products/warehouses/suppliers theo tenant+FK): rows khớp oracle và khớp đúng thứ tự/giá trị với JSON của lệnh `read`; sha256 file mẫu không đổi sau khi đọc
    - Bản sao fixture gán Supplier hợp lệ khác (`supplier-2` Beta Supply Ltd. mới thêm đúng schema lab, FK bật) cho `product-1`: exit 0; kết quả Link đổi theo đúng — product-1 → `supplier-2`, product-2 vẫn `supplier-1` — và khớp observer trên bản sao. Đây là bằng chứng traversal đọc dữ liệu thật từ file, không hardcode
    - File không tồn tại: exit 2, stderr nêu bước thiếu file + hint lệnh tạo fixture, file không được tạo
    - Bản sao lệch binding (đổi cột `target_stock`→`target_qty`): exit 1, stderr `binding refused: mapping_drift: resource 'replenishment.product' maps columns absent from 'products': ['target_stock']`; sha256 bản sao không đổi, cột vẫn `target_qty` (không bị migrate)
    - `read` thiếu `--db`: argparse exit 2
    - Probe kết thúc `PROBE OK` (mọi check PASS) ở cả hai lần chạy; scratch đã xoá (`SCRATCH_REMOVED`)
  - `uv run --locked ruff check examples/replenishment/read.py examples/replenishment/__main__.py` → All checks passed; `uv run --locked ruff format --check ...` → 2 files already formatted (sau một lần `ruff format` trên file mới, chỉ gộp dòng hint); `uv run --locked pyright examples/replenishment/read.py examples/replenishment/__main__.py` → 0 errors, 0 warnings
  - `grep` trên hai file đã chạm: không có `sqlite`, `SELECT`/`INSERT`/`UPDATE`/`DELETE`/`CREATE TABLE`, không có phase/task ID — traversal và đọc hoàn toàn qua binding/model của T02–T03
  - File mới: `read.py` ~150 dòng, `__main__.py` 36 dòng (≤800), không chứa đường dẫn tuyệt đối trong code/comment/string
- **Regression test:** Not run — không có test nào được giao trong phạm vi file T04-A1 và không thêm test mới; hành vi chứng minh bằng CLI thật trên file mẫu + bản sao đã gán lại supplier + observer read-only ở trên (scratch đã xoá, lệnh/kết quả ghi trong record này để tái tạo)
- **Limitations:** Output JSON cố định một object `{"products": [...]}` theo thứ tự `id` do `read_products()` đã sắp; quickstart T05 sẽ dẫn expected output này. `read` đọc mọi product được grant (không có lọc theo key) vì demo journey chỉ cần liệt kê + traverse.
- **Targets versus observations:** oracle product-1 3/10 và product-2 12/10 — quan sát đúng, dạng `int`; warehouse-1/supplier-1 — quan sát đúng trên file mẫu, đổi theo khi bản sao gán `supplier-2` cho product-1; file thiếu target exit≠0 + message bước file — quan sát exit 2; binding lệch target exit≠0 + message bước binding kèm `mapping_drift` — quan sát exit 1

### Commit Status

- **Authorization:** không commit/push trong T04-A1 (Main gom commit cuối sprint)
- **Result:** not attempted; thay đổi để nguyên working tree (`read.py`, `__main__.py`, artifact này mới)

### Separate Handoff File

- **Handoff path:** `None`

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
