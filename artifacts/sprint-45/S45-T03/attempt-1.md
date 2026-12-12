# Task Result: S45-T03

**Sprint:** Sprint 45
**Task and acceptance criterion:** S45-T03 — binding đọc PostgreSQL
(route F): mapping typed read/Link của model P0 vào schema lab T02 qua
host-facing entry PostgreSQL, khai báo connection/mapping/role/capability
tường minh; không bật ghi. Bằng chứng: query/traverse khớp observer độc lập
(V0 + V1/V2 + out-of-scope invisible); mapping/catalog/scope lệch bị từ chối
rõ; ghi mapping + SQL/plan thực thi để phân loại pushdown.
**Attempt:** 1 (A1)
**Dispatch:** D-S45-T03-A1, parent ROOT; task_key `S45|T03|Binding|1`;
agent `S45T03Binding`

## Worker Result

### Route

- **Workflow and required gates:** full route (F) theo dispatch; review
  R-S45-T03 round 1 + checkpoint operator sau PASS (Main/operator sở hữu,
  worker không commit). Kết thúc `ready_for_review`.
- **Assigned role:** worker (binding PG, route F)
- **Selection reason:** assigned route của dispatch
- **Relevant history refs:** card `docs/sprint-plans/sprint-45.md` (T03);
  quyết định binding tường minh
  `.agents/memory/decisions.md` (2026-11-30, *Bind PostgreSQL capability
  selection to an explicit host entry point*); contract đã PASS
  `artifacts/sprint-45/comparison-contract.md` (§1 vectors, §2 mapping,
  §4 pin kiểu, §5 observer, §8.1 PG); T02 PASS
  `artifacts/sprint-45/S45-T02/attempt-1.md` + `setup_lab.py` +
  `lab-evidence.txt`; entry hiện hành
  `src/codology/adapters/postgres/adapter.py::bind_postgres`;
  model P0 `examples/replenishment/model.py` (chỉ đọc, không chạm).
  `routing_refs`: none

### Outcome

Binding đọc tường minh cho 3 resource inventory P0 đã bind và chạy thật
trên lab (PostgreSQL `17.12`, psycopg `3.3.9`, Python `3.13.17`, direct
endpoint qua forwarder SOCKS như T02 vì host IPv6-only; không pooler).
Typed read và Link traversal khớp observer độc lập cho cả V0, V1, V2;
row ngoài tenant/scope của grant invisible; mọi khai báo lệch bị từ chối
bằng lỗi binding cụ thể; không capability ghi nào được chọn và lab kết
thúc nguyên vẹn (0 đơn, 0 ledger).

Một sửa chữa read-path tối thiểu trong adapter (xem dưới) là cần thiết để
đường đọc PG chạy được cùng system-field contract với core/SQLite.

### Host declaration (connection / mapping / role / capability)

Khai báo nằm trong `run_binding_evidence.py::make_request` và được truyền
cho `bind_postgres` (entry host-facing của product adapter; không dùng
conformance/observer làm runtime entry):

| Thành phần | Giá trị |
|---|---|
| Schema vật lý | `repl_lab` (schema lab T02) |
| Mapping version | `repl-lab-read-v1` |
| DSN preflight/bind | role `repl_writer` (preflight bắt buộc session role khớp `writer_role` và không read-only theo quyết định hiện hành) |
| DSN đọc | role `repl_reader` (`read_dsn` riêng; `open_session(writable=False)`) |
| Observer | role `repl_observer` — chỉ dùng trong evidence script bằng SQL thô, tách biệt adapter; không phải runtime entry |
| Capabilities | **chỉ** `READ_REF` + `LINK`. `ATOMIC`/`OUTBOX`/`APPROVAL`/`RELAY`/`FUNCTION` không chọn → bị `CapabilityUnavailable` khi gọi (đã kiểm); `session.begin` cần `ATOMIC` nên đường ghi đóng |
| Passwords | T02 setup không lưu password role; script chạy lại `setup_lab.py` (T02) trước, rồi owner connection trong evidence script `ALTER ROLE` sinh password trong tiến trình (không in, không ghi file) |

### Mapping typed read/Link (model P0 → schema lab T02)

| Logical identity | Bảng | Key / tenant / scope / revision | Field (codec pin PG) | Link |
|---|---|---|---|---|
| `replenishment.warehouse@1.0.0` | `warehouses` | `id` / `tenant` / `scope` / `version` | `name:text` | — |
| `replenishment.supplier@1.0.0` | `suppliers` | như trên | `name:text` | — |
| `replenishment.product@1.0.0` | `products` | như trên | `name:text`, `on_hand:bigint`, `target_stock:bigint`, `warehouse_id:text`, `supplier_id:text` | `warehouse`: FK `(tenant,warehouse_id)→warehouses(tenant,id)`, `one`/`required`/source-side; `supplier`: FK `(tenant,supplier_id)→suppliers(tenant,id)`, `one`/`required`/source-side |

- Pin khớp §4 contract: `TEXT→text`, `INTEGER→bigint` (i64 nguyên vẹn,
  driver trả Python `int` thật); khóa duy nhất chuẩn `(tenant,id)` được
  preflight chứng minh trong catalog.
- Proof secret-free từ lần chạy cuối: `server_version=17.12`,
  capabilities `(link, read_ref)`, catalog digest
  `0526e028e14e4eb533810d58a1a66cd82878c4bd4e63a12f26ccc85d485bd383`
  (resource digests trong `lab-evidence.txt`).
- `purchase_order`/`request_ledger` **không** đưa vào binding đọc này:
  role reader của lab chỉ được cấp `SELECT` trên 3 bảng inventory
  (T02), và đường ghi thuộc S47. Không suy rộng kết quả sang resource đó.

### Sửa chữa read-path trong adapter (phạm vi chạm)

`src/codology/adapters/postgres/adapter.py`
(`PostgresReadProvider._physical` / `_predicate`): core coi `id` là system
field (cùng `key`/`version`/`tenant`/`scope`) và wiring P0 hiện hành order
bằng `OrderBy("id")` / predicate `Comparison("id", …)`, nhưng PG provider
chỉ map `key` và để codec bác field lạ trước khi tới `_physical`
(`FieldValueRejected` / `UnsupportedSecureQuery` đã tái hiện bằng test
trước sửa). Sửa tối thiểu: thêm `"id" → key_column` và bỏ qua
codec-encode cho system fields trong `_predicate` (giá trị vẫn đi qua
parameter `%s`). Không đổi hành vi ghi (không có đường ghi nào được mở).

Regression test backend-free `test_read_fetch_resolves_system_id_to_physical_key_column`
trong `tests/test_postgres_binding.py` (fake connection ghi statement;
khẳng định `ORDER BY/physical key` và predicate `id` tới đúng cột vật lý
khi `key_column` khác tên field).

### Bằng chứng chạy thật (lab-evidence.txt, lần chạy cuối exit 0, 52 PASS)

Thứ tự: observer snapshot **trước** khi adapter bind → bind qua
`bind_postgres` → typed read + traverse trên reader session → đối chiếu
từng field với observer → negative declarations → SQL/EXPLAIN → observer
đọc lại cuối (không đổi). Lệnh tái lập (secret chỉ qua env):

```
# T02 reset trước (đã chạy, exit 0):
REPL_LAB_PG_URL=<redacted> uv run --locked --extra postgres python \
  artifacts/sprint-45/S45-T02/run_via_socks.py
# Evidence T03:
REPL_LAB_PG_URL=<redacted> uv run --locked --extra postgres python \
  artifacts/sprint-45/S45-T03/run_via_socks.py
```

- **V0 (`lab/lab`)**: typed products đúng `product-1 3/10`, `product-2
  12/10`, FK columns khớp observer; derived quantity `7`/`0` khớp
  contract; warehouse/supplier typed read đúng tên; traverse
  `warehouse→(warehouse-1, Central Warehouse)`,
  `supplier→(supplier-1, Acme Supply Co.)`; predicate `on_hand>5` chỉ
  `product-2`; predicate `id==product-1` cho `on_hand=3` (không lộ row
  ngoài scope `99`).
- **V1 (`lab-cp1`)**: chỉ `on_hand 3→5` → derived `5`; traverse warehouse
  ra tên counterpart V1. **V2 (`lab-cp2`)**: chỉ retarget
  `product-1.supplier_id→supplier-2` → traverse supplier ra cả
  `supplier-1` và `supplier-2` (distinct target set của route);
  attribution từng product lấy từ typed FK columns đối chiếu observer
  JOIN (route executor PG trả target set theo granted source set, không
  trả row theo từng source — ghi trung thực, không suy rộng).
- **Out-of-scope invisible**: grant `lab/lab` thấy đúng 2/8 product row,
  count=2; không thấy `product-scope-other`/`other`-tenant.
- **Negative (đều refuse đúng loại lỗi)**: bảng vật lý sai →
  `MappingDrift`; cột `on_hand` sai → `CodecDrift`; đổi tenant/scope
  columns → `TenancyDrift`; FK link thiếu cột tenant → `RelationDrift`;
  chọn `ATOMIC` không ledger aux → `CapabilityUnavailable`; preflight
  bằng reader-role session → `SessionInvalid`; `link_routes` khi thiếu
  `LINK` → `CapabilityUnavailable`; từng capability ghi/function chưa
  chọn → `CapabilityUnavailable`.
- **SQL/plan đã chạy (phân loại pushdown, chỉ shape đã quan sát)**:
  - Typed fetch: `SELECT … FROM "repl_lab"."products" WHERE "tenant"=%s
    AND "scope" IN (%s) [AND "on_hand" > %s] ORDER BY "id" ASC, "id" ASC
    LIMIT %s` (limit+1 lấy về, core cắt còn limit); plan: `Limit → Sort
    (Sort Key: id) → Bitmap Heap Scan`, Index Cond trên `products_pkey`
    theo `tenant`, Filter `scope` tại heap (PK lab là `(tenant,id)` nên
    scope không vào index). Count query cùng WHERE khi `count_requested`.
    Guard trùng khóa canonical là query backend riêng theo tenant
    (không phải predicate của người dùng) — không tính là pushdown của
    predicate.
  - Link route: `LEFT JOIN` đích với điều kiện tenant khớp hai đầu +
    tenant/scope của target grant + `key = FK`, WHERE nguồn
    tenant/scope, `ORDER BY` khóa đích, `LIMIT` theo ngân sách; plan:
    `Nested Loop Left Join`, index scan `products_pkey` (tenant) +
    `warehouses_pkey` (tenant, `id = warehouse_id`), Filter scope.
    Core vẫn kiểm tra/dedup row sau fetch theo thiết kế executor.
  - Không tuyên bố pushdown cho shape/order/predicate/cardinality khác
    chưa chạy.
- **Độ trễ lab**: lần chạy đầu với timeout traverse 10s bị
  `LinkTraversalLimitExceeded` do mỗi recheck catalog mở session mới qua
  tunnel chậm (giả thuyết đã kiểm); harness chỉ nới wall-clock lên 120s
  (expansions/rows/work limits giữ nguyên) — không đổi adapter.
- WARP đã khôi phục disconnected + mode warp sau khi chạy (như T02).

### Changed files

- `src/codology/adapters/postgres/adapter.py` — map system field `id`
  trong `_physical`/`_predicate` của read provider (6 dòng thực chất).
- `tests/test_postgres_binding.py` — regression test fetch +
  fake harness (backend-free).
- `artifacts/sprint-45/S45-T03/run_binding_evidence.py` — host
  declaration + observer + checks + SQL/EXPLAIN capture (evidence tool,
  không phải runtime entry).
- `artifacts/sprint-45/S45-T03/run_via_socks.py` — forwarder SOCKS cho
  endpoint IPv6-only (như T02), child là evidence script trên.
- `artifacts/sprint-45/S45-T03/lab-evidence.txt` — output chạy thật đã
  khử bí mật (52 PASS, exit 0; đã quét không có host/URL/password).
- `artifacts/sprint-45/S45-T03/attempt-1.md` — record này.

Không chạm `examples/`, `docs/`, plan, conformance. Thay đổi có sẵn của
người dùng (`docs/PLAN.md`, sprint plans 45–48) giữ nguyên.

## Verification

- Lab evidence (lệnh trên): **exit 0, 52 PASS**; observer cuối khẳng định
  `0` orders, `0` ledger, `8` products, V0 không đổi. Ba lần chạy đã
  xảy ra: (1) fail budget timeout harness ở V1 traverse — đã sửa harness;
  (2) exit 0 nhưng nhãn EXPLAIN products lấy nhầm statement suppliers —
  đã sửa cách chọn statement và chạy lại; (3) lần cuối ở trên.
- `uv run --locked pytest tests/test_postgres_binding.py
  tests/test_postgres_link_routes.py tests/test_postgres_transaction.py
  tests/test_postgres_approval_persistence.py -q` → **30 passed**.
- `uv run --locked pytest tests/test_link_traversal.py
  tests/test_link_execution.py tests/test_link_query.py -q` →
  **40 passed**.
- `uv run --locked pytest tests/test_replenishment_example_portable.py
  -q` → **1 passed**.
- `uv run --locked ruff check` + `ruff format --check` trên 2 file chạm
  (src adapter + test) → sạch. `uv run --locked pyright` trên 2 file
  chạm → `0 errors`.
- File budget: adapter 553 dòng, test 238 dòng (đều < 800); không có
  sprint/phase ID trong code/test (đặt ở artifact/record).

### Doc-sync scan

Dispatch cấm chạm `docs/`/`examples/`/plan trong T03, nên không cập nhật
README/CHANGELOG trong attempt này dù sửa chữa system-field là hành vi
adapter; ghi rõ để Main gom docs khi checkpoint/đóng sprint (như T02).
Không có thay đổi user-visible ở entry P0 trong phạm vi T03 (CLI chọn
profile thuộc T04).

### Commit Status

- **Authorization:** not authorized cho worker — checkpoint operator
  riêng sau PASS theo route F; không commit/push, không blanket-stage.
- **Result:** not attempted

### Unresolved findings

- `FUNCTION` chưa được chọn trong binding này; cổng Function trên PG
  thuộc T04/T05, không thuộc kết quả T03.
- Provenance từng product cho Link route là set-based (xem trên);
  entry P0 ở T04 cần lắp attribution từ typed FK nếu cần report theo
  từng product.
- Probe fail-closed whole-set/page có row ngoài scope qua đường Function
  là phạm vi T05; T03 chỉ chứng minh invisibility của granted typed
  read/traverse và refusal của declaration lệch.
- `purchase_order` read-back trên PG chưa bind (role reader lab thiếu
  quyền SELECT bảng đó; ghi thuộc S47).

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S45-T03 round 1.
