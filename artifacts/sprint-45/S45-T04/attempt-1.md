# Task Result: S45-T04

**Sprint:** Sprint 45
**Task and acceptance criterion:** S45-T04 — chọn binding đọc qua entry P0
(route L+R): `read`/`decide` chọn profile PostgreSQL qua CLI chung,
SQLite `--db` giữ nguyên, không handler/renderer riêng theo backend;
fail-closed khi profile thiếu/sai; bằng chứng PG (V0 + đối chứng) khớp
observer PG, song song SQLite khớp oracle P0 (hai observer độc lập),
không mutate.
**Attempt:** 1 (A1)
**Dispatch:** D-S45-T04-A1, parent ROOT; task_key `S45|T04|Profile|1`;
agent `S45T04Profile`

## Worker Result

### Route

- **Workflow and required gates:** route L+R theo dispatch (review
  R-S45-T04 round 1 sau worker; worker kết thúc `ready_for_review`,
  không commit/push — Main gom cuối sprint).
- **Assigned role:** worker
- **Selection reason:** assigned route của dispatch
- **Relevant history refs:** card `docs/sprint-plans/sprint-45.md` (T04,
  tiêu chí 1–2: đích giao diện `read/decide --profile postgres-lab`,
  SQLite `--db` không đổi); chuẩn đối chiếu
  `artifacts/sprint-45/comparison-contract.md` (§1 vectors, §7
  lựa chọn profile fail-closed); binding PG đã checkpoint
  `artifacts/sprint-45/S45-T03/attempt-1.md` + `run_binding_evidence.py`
  (khai báo host, route executor, harness SOCKS); lab roles/grants
  `artifacts/sprint-45/S45-T02/attempt-1.md`.
  `routing_refs`: none

### Outcome

`read`/`decide` nay chọn được một trong hai nguồn đọc qua cùng một CLI,
cùng một handler và cùng một renderer:

- `--db <file>` (SQLite, không đổi): đường P0 hiện hành, kể cả
  `read-order` và `order` (write) — hai lệnh sau không nhận `--profile`.
- `--profile postgres-lab` (chỉ `read`/`decide`): binding PostgreSQL lab
  qua entry `bind_postgres` hiện hành, capability chỉ `READ_REF` + `LINK`
  trên session reader (`repl_reader`, chỉ `SELECT` ở lab) — không cấp ghi,
  không đổi output (JSON `products`/`proposals` giống hệt đường SQLite).

Fail-closed, không fallback âm thầm sang backend khác:

| Tình huống | Kết quả |
|---|---|
| `--profile` tên lạ | argparse từ chối lựa chọn hợp lệ (exit 2, stdout rỗng); `bind_read_profile` cũng tự từ chối khi gọi lập trình |
| `--db` và `--profile` cùng lúc, hoặc không cái nào (`read`/`decide`) | exit 2, nêu `exactly one of --db or --profile` |
| Thiếu env `REPL_LAB_PG_URL` | exit 1, nêu tên biến môi trường còn thiếu |
| Thiếu postgres extra | `ProfileRefused` nêu cần extra (import psycopg chỉ xảy ra lười trong hàm bind PG); không thử SQLite |
| `order`/`read-order` nhận `--profile` | exit 2 (tham số không thuộc parser của lệnh ghi/đọc đơn) |
| Binding PG lệch catalog/mapping | `ProfileRefused` kèm diagnostic của binding; session đóng, không trả dữ liệu một phần |

### Thiết kế phạm vi chạm

- **`examples/replenishment/read_profile.py` (module mới):** toàn bộ
  binding đọc PG của lab — khai báo host tái dùng nguyên cấu trúc T03 đã
  checkpoint (schema `repl_lab`, mapping `repl-lab-read-v1`, role
  `repl_writer`/`repl_reader`, bảng/cột chính xác, hai Link FK composite
  `(tenant, warehouse_id|supplier_id) → (tenant, id)` cardinality `one`),
  `PostgresReadWiring` (reader session + `read_products`/`warehouse_of`/
  `supplier_of`/`close`), thực thi hai governed Link route một lần bằng
  route executor PG rồi gán đích cho từng product theo cột FK typed
  (route executor trả tập đích distinct của granted source set — như T03
  đã ghi trung thực), và registry `bind_read_profile`/`bind_postgres_lab_read`.
  Owner URL chỉ đến từ env `REPL_LAB_PG_URL`; trong process, nó chỉ reset
  password role lab (sinh tại chỗ, không in/lưu/echo) rồi binding chạy trên
  session role tách riêng như T03 — không dùng owner/superuser làm reader.
  Module mới vì `binding.py` (537 dòng) đặt khối PG vào sẽ vượt ngân sách
  800 dòng; `binding.py` chỉ thêm đoạn doc trỏ sang module này và hai alias
  công khai `LAB_DEFINITIONS`/`LabAuthority` cho wiring lab dùng chung.
- **`examples/replenishment/read.py` / `decision.py` (trích hàm chung):**
  vòng lặp lắp `ProductReport` tách thành `read_inventory_from_wiring`
  dùng chung cho cả hai wiring; `decide_wiring`/`run_read_wiring`/
  `run_decide_wiring` là cùng handler Function + cùng renderer với đường
  file. Không có renderer hay handler Function riêng theo backend; chữ ký
  và thông báo lỗi đường `--db` giữ nguyên (`read_inventory`,
  `decide_database`, `run_read`, `run_decide` không đổi hành vi).
- **`examples/replenishment/__main__.py`:** selector `--profile` cho
  `read`/`decide` (`--db` thành không-bắt-buộc trên riêng hai lệnh này để
  chọn một trong hai; `read-order`/`order` giữ `--db` bắt buộc như cũ),
  nhánh profile gọi `bind_read_profile` → `run_read_wiring`/
  `run_decide_wiring` → đóng session trong `finally`.
- **`runtime.py`:** không chạm — đường `order` giữ nguyên hoàn toàn; việc
  chọn binding đọc nằm ở `read_profile.py` + selector, không cần sửa
  context ghi.
- **Test thường trực** `tests/test_replenishment_read_profile.py`
  (backend-free, subprocess): profile lạ, xung đột `--db`+`--profile`,
  thiếu selector, thiếu env, và `order` nhận `--profile` đều bị từ chối
  đúng exit code với stdout rỗng — bảo vệ hành vi fail-closed không cần lab.

### Bằng chứng chạy thật (lab-evidence.txt)

Thứ tự: observer PG độc lập (`repl_observer`, raw SQL) snapshot V0/V1/V2 +
đếm bảng **trước** → CLI con thật `read/decide --profile postgres-lab`
(V0) → các ca từ chối của selector → cùng đường wiring dùng chung trên
scope đối chứng V1/V2 → fixture SQLite mới qua `read/decide --db` với
observer SQLite độc lập → observer PG chụp lại **sau**. Lệnh tái lập
(secret chỉ qua env của process; workstation không có IPv6 nên qua
forwarder SOCKS như T02/T03, WARP proxy bật lúc chạy và khôi phục
disconnected/mode warp ngay sau):

```
REPL_LAB_PG_URL=<redacted> uv run --locked --extra postgres python \
  artifacts/sprint-45/S45-T04/run_via_socks.py
```

Kết quả lần chạy đầy đủ cuối: **exit 0, 30 PASS, 0 FAIL** (`t+150.66s`);
file evidence đã khử bí mật (không URL/host/password).

- **CLI PG V0:** `read --profile postgres-lab` exit 0, stderr rỗng, JSON
  `products` khớp từng field với observer (product-1 3/10, product-2
  12/10, warehouse-1/supplier-1 đã traverse); `decide --profile
  postgres-lab` khớp observer + contract (`7` thiếu hàng / `0` đã đủ).
- **Đối chứng qua cùng code path CLI dùng** (`bind_read_profile` với
  tenant/scope host của vector — CLI công cộng cố định `lab/lab`):
  V1 (`lab-cp1`, on_hand 3→5) read/decide khớp observer (quantity `5`);
  V2 (`lab-cp2`, supplier-2) read/decide khớp observer (supplier thứ hai,
  quantity giữ `7`).
- **SQLite song song:** fixture mới, observer `mode=ro` trước/sau = 0/0;
  JSON của `read`/`decide --db` **bằng đúng** JSON PostgreSQL từng field.
- **Không mutate:** observer PG sau cả chuỗi chạy vẫn `0`
  purchase_orders, `0` request_ledger, `8` products, và snapshot cả ba
  vector không đổi; observer SQLite sau read/decide vẫn `0`/`0`.
- **Fail-closed đã chạy thật:** profile lạ → exit 2; `--db`+`--profile` →
  exit 2; thiếu env → exit 1 nêu `REPL_LAB_PG_URL`; tất cả stdout rỗng.
  (Hai lần chạy đầu không nối được lab — forwarder khi WARP tắt và DNS
  trực tiếp — không chạm dữ liệu; lần cuối ở trên nối qua đường của
  T02/T03 là lần bằng chứng duy nhất tính.)

### Changed files

- `examples/replenishment/read_profile.py` — module mới (456 dòng):
  binding đọc PG lab + registry profile fail-closed (ở trên).
- `examples/replenishment/__main__.py` — selector `--profile`, nhánh
  profile dùng chung renderer/handler, đóng session.
- `examples/replenishment/binding.py` — doc trỏ sang `read_profile`;
  alias công khai `LAB_DEFINITIONS`/`LabAuthority` (550 dòng).
- `examples/replenishment/read.py` — `read_inventory_from_wiring`,
  `run_read_wiring` (đường file giữ nguyên hành vi).
- `examples/replenishment/decision.py` — `decide_wiring`,
  `run_decide_wiring` (Function handler/render dùng chung).
- `tests/test_replenishment_read_profile.py` — test selector fail-closed.
- `docs/dev/replenishment-quickstart.md` — mục cách chạy profile trong
  cùng quickstart (mục 4), cùng ví dụ lệnh và bảng hành vi từ chối.
- `CHANGELOG.md` — entry Unreleased/Added (người dùng, không nhắc nội bộ).
- `artifacts/sprint-45/S45-T04/run_profile_evidence.py` +
  `run_via_socks.py` + `lab-evidence.txt` — harness bằng chứng (không phải
  runtime entry; không chứa bí mật).
- Không chạm `src/`, không chạm `runtime.py`, không đổi đường ghi
  `order`/`read-order`. (`docs/PLAN.md` trong worktree là thay đổi trạng
  thái của Main, không phải của worker này.)

## Verification

- Lab evidence: exit 0, **30 PASS** (lệnh ở trên); quan sát độc lập trước/
  sau trên cả PostgreSQL và SQLite, không mutate (0 orders/ledger).
- `uv run --locked pytest tests/test_postgres_binding.py
  tests/test_postgres_link_routes.py
  tests/test_replenishment_read_profile.py
  tests/test_replenishment_example_portable.py -q` → **21 passed**
  (lanes binding PG + selector + portable no-extra).
- `uv run --locked ruff check` + `ruff format --check` trên toàn bộ
  `examples/replenishment/` và test mới → sạch.
  `uv run --locked pyright` trên 5 file module chạm + test mới →
  `0 errors` (strict).
- Chạy tay đường SQLite không extra trước khi có lab:
  `fixture` + `read --db` (exit 0) + `decide --db` (quantity 7/0) và các
  ca selector thiếu env/sai profile — khớp hành vi ở bảng trên.
- File budget: binding 550, read_profile 456, read 283, decision 234,
  __main__ 373, test 75 dòng (đều ≤ 800); không sprint/phase ID trong
  code/doku người dùng của task này.

### Doc-sync scan

- Đã cập nhật `docs/dev/replenishment-quickstart.md` (cách chạy profile
  trong cùng quickstart, đúng phạm vi được giao) và entry
  `CHANGELOG.md` Unreleased/Added. README không mô tả CLI này ở mức lệnh
  nên không đổi.

### Commit Status

- **Authorization:** không được ủy quyền commit/push cho worker — Main
  gom ở cuối sprint; không blanket-stage, không amend.
- **Result:** not attempted

### Unresolved findings

- Không có finding mở cho tiêu chí của T04. Ghi chú trung thực cho review:
  profile CLI công cộng cố định tenant/scope `lab/lab` (host wiring của
  module); các scope đối chứng V1/V2 được chạy qua đúng entry
  `bind_read_profile(tenant=…, scope=…)` trong harness — cùng code path với
  CLI, chỉ khác lựa chọn wiring của host, đúng định nghĩa vector của
  contract. Việc reset password role lab trong process (kế thừa cơ chế
  T03, owner URL chỉ qua env) là thay đổi catalog của role lab, không
  phải dữ liệu nghiệp vụ; observer xác nhận dữ liệu không đổi.

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S45-T04 round 1.
