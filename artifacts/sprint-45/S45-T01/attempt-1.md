# Task Result: S45-T01

**Sprint:** Sprint 45
**Task and acceptance criterion:** S45-T01 — chuẩn đối chiếu dùng chung
(route L+R): contract so sánh SQLite↔PostgreSQL (↔Databricks sau) cho
hành trình P0, không tạo runner/luật mới, không sửa plan.
**Attempt:** 1 (A1)
**Dispatch:** D-S45-T01-A1, parent ROOT; task_key `S45|T01|Oracle|1`

## Worker Result

### Route

- **Workflow and required gates:** light + review (L+R); kết thúc
  `ready_for_review`, cycle R-S45-T01 round 1. Không checkpoint.
- **Assigned role:** worker
- **Selection reason:** assigned route L+R của dispatch
- **Relevant history refs:** P0 đã đóng (S41–S44), baseline `a09c19d`
  trên main; nguồn sự thật đọc trực tiếp: `docs/sprint-plans/sprint-45.md`
  (tiêu chí 1–4), `.md` sprint-46/48 cho đích dùng sau, và
  `examples/replenishment/` (model, fixture SQL, binding, decision,
  read, action, runtime, `__main__`), quickstart
  `docs/dev/replenishment-quickstart.md`, codec
  `src/codology/adapters/value_codec.py`, `model/value_types.py`,
  adapter PostgreSQL `adapters/postgres/binding.py`.
  `routing_refs`: none

### Outcome

Tạo `artifacts/sprint-45/comparison-contract.md` (538 dòng), gồm:
vector chuẩn V0 và đối chứng V1 (đổi input `3→5` ⇒ `5`), V2 (đổi
đích Supplier), V3 (probe ngoài scope); định danh logic
`(identity@version, tenant, scope, id)` tách khỏi cột `version`
vật lý của row; ma trận mapping logical↔vật lý cho
warehouse/supplier/product/purchase_order; bộ field so khép kín
theo từng bước và loại trừ có chủ đích; dung sai bằng 0 trong
không gian logic cho TEXT/INTEGER/BOOLEAN/DECIMAL/MONEY/DATE/
INSTANT/DURATION theo codec exact hiện hành (decimal/money/
temporal ngủ yên trong P0, chỉ là hợp đồng chung); giao diện CLI
chung với selector `--profile` loại trừ lẫn nhau với `--db`
(SQLite `--db` giữ nguyên, fail-closed không fallback, exit
0/1/2 và UNKNOWN giữ ngữ nghĩa P0, whole-set/page fail-closed);
mẫu observer độc lập riêng từng backend (SQLite mẫu SQL + đếm
không-mutate, PostgreSQL schema-qualified + role tách,
Databricks ba phần `catalog.schema.table` + warehouse); luật
verdict bốn giá trị và quy tắc `not evaluated`; rà soát khả thi
PG (kiểu bigint/text pin sẵn, FK composite, tenant/scope,
pushdown phân loại trung thực) và Databricks (chưa có adapter
nào trong repo: pin kiểu, UC, cardinality khi FK không enforce);
tiêu chí `đối chiếu đạt` 7 điều kiện cho S46 và S48.

### Changed files

- `artifacts/sprint-45/comparison-contract.md` — tạo mới, đầu ra chính.
- `artifacts/sprint-45/S45-T01/attempt-1.md` — record này.

Không chạm `src/`, `examples/`, `tests/`, `docs/`, plan. `docs/PLAN.md`
đang modified sẵn trong worktree trước attempt này (không thuộc
phạm vi, không đụng).

## Verification

Chạy khô thật một vector mẫu V0 trên fixture governed-lab mới,
đúng lệnh P0 (`uv run --locked --no-dev python -m …`), file scratch
`.tmp/s45t01oracle/demo.sqlite` trong workspace (không phải
artifact), revision `a09c19d` (= HEAD và main tại thời điểm chạy):

| Bước | Lệnh (rút gọn) | Kết quả quan sát |
|---|---|---|
| fixture | `python -m examples.replenishment.fixture --db .tmp/s45t01oracle/demo.sqlite` | tạo file mới |
| observer trước | sqlite3 URI `mode=ro` | 2 product đúng `lab/lab` + link + số; `purchase_orders=0`, `request_ledger=0` |
| read | `read --db …` | exit 0; `product-1 3/10`, `product-2 12/10`, cùng warehouse-1/supplier-1 |
| decide | `decide --db …` | exit 0; `7/thiếu hàng`, `0/đã đủ`, khớp oracle §1.1 của contract |
| order | `order --db … --request-key s45t01-oracle-1` | exit 0; JSON đơn quantity 7, đúng key và ba Link |
| readback | `read-order --db … --order-id <id>` | exit 0 (chạy lại bằng subprocess sạch sau một lỗi trích `id` từ shell do CRLF ở phía harness, không phải lỗi product); JSON trùng từng field nghiệp vụ với order |
| replay | nguyên lệnh order, process mới | exit 0, dòng replay của engine, cùng `id` |
| observer sau | sqlite3 `mode=ro` | đúng 1 `purchase_orders` (7, key trên) và đúng 1 ledger `COMMITTED` |

Không chạy pytest/lint/pyright: thay đổi chỉ gồm hai file
artifact Markdown (đúng phạm vi cấm chạm code của dispatch);
kiểm chứng tương xứng là đối chiếu cross-reference của contract
với plan/model/code đã đọc và lần chạy khô trên. Không có test
mới được thêm.

### Doc-sync scan

Thay đổi trong phạm vi không gồm README/CHANGELOG/quickstart:
dispatch giới hạn file ở contract + record và cấm chạm
`docs/`; contract tự ghi rõ selector `--profile` chưa được
implement (thuộc S45-T04/S46), nên không có hành vi user-visible
nào để docs cập nhật trong attempt này. Main xử lý docs khi gom
cuối sprint nếu cần.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

- PostgreSQL và Databricks đều `not evaluated` theo luật của
  chính contract: chưa có profile lab thật trong T01. §8 của
  contract là rà soát khả thi trên code hiện có, không phải
  bằng chứng chạy; không suy ra kết nối thật.
- Cơ chế resolve `--profile` ra kết nối (registry/env của host)
  chưa tồn tại; đây là việc của S45-T04 (và S46-T04 cho
  Databricks), không phải của T01. Contract chỉ chốt hợp đồng.
- Databricks chưa có storage profile: quyết định pin
  `DECIMAL`/`TIMESTAMP` vật lý thuộc S46-T03; contract ghi rõ
  điều kiện chứ không tự quyết thay.
- Pushdown, FK composite trên PG thật, tenant/scope trên lab, và
  các đối chứng V1/V2/V3 còn phải chứng minh ở T02/T03 và S46.

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S45-T01 round 1.

## Round 2 correction (R-S45-T01 r1: changes_requested, advance:false)

Attempt A1 tiếp tục; chỉ sửa `comparison-contract.md`, không chạy
lại bằng chứng V0 của round 1 (giữ nguyên ở §9 của contract và
bảng Verification ở trên).

1. **Finding 1 (MEDIUM) — một quy tắc verdict duy nhất.** §6.2 mục 2
   trước đây ghi profile không resolve được là `refused`, mâu thuẫn
   §7. Đã sửa: thiếu profile/quyền/driver/extra/prerequisite →
   `not evaluated`, không bao giờ `refused` (§6.2 mục 2, §7 mục 2
   viết lại thành "một quy tắc duy nhất", định nghĩa verdict đầu
   tài liệu, §6.3 exit 1 ghi rõ trên profile đã cấu hình đủ, §8.2
   Quyền và điều kiện 7 của §10 phân biệt rõ hai phía). `refused`
   chỉ còn cho bind bị từ chối trên backend đã cấu hình đủ (mapping
   lệch trên catalog thật, capability chỉ-đọc bị gọi ghi, thao tác
   bị chặn fail-closed trên profile đã cấu hình đủ). Ô cardinality
   ở §8.2 cũng căn lại: thiếu cơ chế chứng minh → `not evaluated`.
2. **Finding 2 (LOW) — tham chiếu V3.** Định nghĩa V3 ở §1.2 đổi
   trích dẫn §6.3 → §6.4 (mục whole-set/page fail-closed).
3. **Finding 3 (LOW) — observer join theo scope.** Mẫu SQL observer
   ở §5: cả hai JOIN Link target thêm `w.scope = p.scope` /
   `s.scope = p.scope` bên cạnh tenant, vì scope thuộc định danh
   logic (§2.1).

Verification round 2: đọc lại cả ba chỗ sửa (§6.2/§7, V3, mẫu SQL
§5) và các chỗ verdict liên quan (§6.3, §8.2, §10 điều kiện 7) —
khớp nhau, không còn chỗ nào ghi thiếu profile/quyền/driver là
`refused`. Không chạy lại journey V0; không chạm
src/examples/tests/docs/plan; không commit/push.

**State:** `ready_for_review` — cycle R-S45-T01 round 2.
