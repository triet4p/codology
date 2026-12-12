# Task Result: S41-T05

**Sprint:** 41
**Task and acceptance criterion:** S41-T05 — quickstart declare/bind/read (fixture governed-lab → khai báo Python → mapping → query), lệnh `uv sync --locked --no-dev` (UV_PROJECT_ENVIRONMENT), `fixture --db`, `read --db` + expected output/IDs thật (product-1 3/10, product-2 12/10, warehouse-1/supplier-1), cách làm lại trên file khác, giới hạn lab (governed-lab tenant/scope `lab`, không host/IAM/approval); link từ mục Bắt đầu của `docs/dev/README.md`
**Attempt:** A1 (`attempt-1`, dispatch `D-S41-T05-A1`)
**Criterion reference:** assignment `S41|T05|Quickstart|1`

## Worker Result

### Route

- **Workflow and required gates:** `light` (route L); no review/checkpoint assigned; no commit/push (Main gom commit cuối sprint)
- **Task family and assignment basis:** `none`
- **Assigned role:** `worker`
- **Selection reason:** bounded docs implementation trong phạm vi file được giao
- **Relevant history refs:** `artifacts/sprint-41/S41-T01/attempt-2.md` (seed governed-lab, oracle product-1 3/10, product-2 12/10, warehouse-1/supplier-1, hash file mẫu), `artifacts/sprint-41/S41-T02/attempt-1.md` (khai báo model), `artifacts/sprint-41/S41-T03/attempt-2.md` + `reviews/S41-T03-R1.md` (binding), `artifacts/sprint-41/S41-T04/attempt-1.md` (read CLI + JSON output)
- **Agent ID:** `S41T05Docs`

### Outcome

- **Status:** `implementation_complete`
- **Observable result:** tạo mới `docs/dev/replenishment-quickstart.md` (127 dòng) dẫn trọn lát cắt theo đúng bốn lớp tách riêng — seed DB (`fixture.py`/`inventory.sql`) vs khai báo Python (`model.py`, không tên bảng/cột) vs mapping (`binding.py`, ResourceBinding/LinkBinding + preflight từ chối lệch schema) vs query (`read.py`/`__main__.py`, governed read + traverse, không SQL nghiệp vụ). Guide chạy từ gốc repo: dựng venv tách bằng `UV_PROJECT_ENVIRONMENT` + `uv sync --locked --no-dev`, `fixture --db .tmp/quickstart/replenishment.sqlite`, `read --db` cùng đường dẫn và in JSON kỳ vọng nguyên văn (product-1 Sample Widget 3/10, product-2 Sample Gadget 12/10, cả hai `warehouse-1` Central Warehouse + `supplier-1` Acme Supply Co., số nguyên kiểu int) kèm checklist đối chiếu. Mục làm lại dùng đường dẫn file mới (`replenishment-2.sqlite`) vì fixture từ chối ghi đè. Bảng lỗi thường gặp (thiếu file exit 2, binding refused `mapping_drift` exit 1, ghi đè exit 2, thiếu `--db` exit 2) và mục giới hạn lab (tenant/scope `lab` + `lab-reader` là fixture wiring tin cậy trong `binding.py`; không host/IAM/bootstrap, không approval/Action/ghi, bind/read không seed/migrate, `purchase_orders` trống không được dùng) đều nằm trong guide. `docs/dev/README.md` thêm một link `[Quickstart replenishment](replenishment-quickstart.md)` trong mục Bắt đầu, ngay sau mục cài đặt.
- **Remaining criteria/blocker:** none trong phạm vi T05.
- **Changed files:**
  - `docs/dev/replenishment-quickstart.md` — tạo mới: guide bốn lớp, lệnh + expected output, làm lại trên file khác, lỗi thường gặp, giới hạn lab
  - `docs/dev/README.md` — thêm 1 link trong mục Bắt đầu tới `replenishment-quickstart.md` (cùng thư mục)
  - `artifacts/sprint-41/S41-T05/attempt-1.md` — record này
  - Không chạm: `src/`, `examples/` (chỉ đọc lệnh/model/binding/read/fixture hiện có), plan

### Verification

- **Command or scenario and observed result:** chạy lại từng lệnh của guide từ checkout trên scratch mới `.tmp/quickstart/` (đã xoá sau verify; lệnh/kết quả dưới đây tái tạo được), biến môi trường đặt bằng dạng bash `export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv` — cùng lệnh/đối số/đường dẫn như dòng PowerShell `$env:` trong guide:
  - `uv sync --locked --no-dev` → exit 0 (`Installed 1 package ... codology==0.1.0`), venv nằm trong scratch chứ không đụng `.venv`
  - `uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite` → exit 0, `created fixture database: .tmp\quickstart\replenishment.sqlite` (guide ghi biến thể dấu `/`; backslash là cách Windows in đường dẫn)
  - `uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite` → exit 0, JSON khớp nguyên văn khối expected trong guide: product-1 3/10, product-2 12/10, `warehouse-1`/Central Warehouse, `supplier-1`/Acme Supply Co. (đối chiếu từng field với checklist của guide — PASS)
  - Observer read-only độc lập (sqlite3 URI `mode=ro`, JOIN products/warehouses/suppliers theo tenant + FK, trên file vừa tạo): integrity `ok`, foreign_key_check rỗng, hai row khớp oracle và khớp JSON (3/10, 12/10, `lab`/`lab`, warehouse-1/supplier-1), `purchase_orders` count 0; sha256 file `d14518d5fc5ec7cf46daf5d5384fce82ca1ed76611728ea6e9836927ba9eeb44` không đổi trước/sau `read` (cùng hash đã ghi ở T01-A2)
  - Làm lại trên file khác: `fixture --db .tmp/quickstart/replenishment-2.sqlite` → exit 0; `read` trên file đó → exit 0; `diff` hai JSON output rỗng (`JSON_IDENTICAL`), sha256 file hai cũng cùng `d14518d5...` — PASS đúng mục 5 của guide
  - Hàng lỗi trong guide: `read` file thiếu → exit 2 + `error: database file does not exist: ...` kèm hint `fixture`, file không được tạo; `fixture` lại trên đường dẫn đã có → exit 2 `refusing to overwrite existing database ... (choose a new file)`, hash file không đổi; bản sao lệch cột (đổi tay `target_stock`→`target_qty` trên scratch) → `read` exit 1 `binding refused: mapping_drift: resource 'replenishment.product' maps columns absent from 'products': ['target_stock']`, cột vẫn `target_qty` (không migrate); thiếu `--db` → argparse exit 2
  - Link: cả sáu đường dẫn đích trong guide/README (`replenishment-quickstart.md`, `setup.md`, `declarations.md`, `engine.md`, `host-operations.md` trong `docs/dev/`) tồn tại (`test -f` đều OK); link mới trong `docs/dev/README.md:12` trỏ đúng `replenishment-quickstart.md` cùng thư mục; guide 127 dòng (≤800), grep không thấy phase/task ID hay đường dẫn tuyệt đối máy cục bộ / `F:` trong guide
  - Ruff/format: bỏ qua theo assignment (không áp cho `.md`); không chạy test suite — thay đổi chỉ là tài liệu, hành vi chứng minh bằng CLI thật + observer ở trên
- **Regression test:** Not run — task docs-only, không thêm test; verification là chạy lại lệnh guide + observer read-only như trên
- **Limitations:** dòng đặt biến môi trường trong guide viết dạng PowerShell `$env:UV_PROJECT_ENVIRONMENT` (repo chạy trên Windows); verify thực thi dạng bash `export` tương đương với cùng lệnh uv/đường dẫn — cú pháp `$env:` của PowerShell tự nó không được thực thi trong phiên bash này. Đường dẫn trong output `fixture` dùng `\` trên Windows; guide đã ghi đây là biến thể theo hệ điều hành.

### Commit Status

- **Authorization:** không commit/push trong T05-A1 (Main gom commit cuối sprint)
- **Result:** not attempted; thay đổi để nguyên working tree (2 file docs mới/sửa + artifact này)

### Separate Handoff File

- **Handoff path:** `None`

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
