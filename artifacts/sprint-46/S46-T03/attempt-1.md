# Task Result: S46-T03

**Sprint:** Sprint 46
**Task and acceptance criterion:** S46-T03 — binding đọc Databricks
(route F): adapter/binding đọc tối thiểu cho typed read/traverse trên
bảng lab, mapping tường minh + capability read-only; codology không
import SDK khi không chọn backend. Không dựng grant/catalog song song,
không public wire, không ghi; không đổi behavior SQLite/PG đã checkpoint.
**Attempt:** 1 (A1)
**Dispatch:** D-S46-T03-A1, parent ROOT; task_key `S46|T03|Binding|1`
**Agent:** `S46T03Binding` (runtime id), assigned role: worker

## Worker Result

### Route

- **Workflow and required gates:** full (F) — worker không commit;
  kết thúc `ready_for_review` cho cycle R-S46-T03 round 1; checkpoint
  chỉ do operator chạy sau review PASS trên đúng snapshot đã review.
- **Selection reason:** assigned route F của dispatch.
  `routing_refs`: none

### Outcome

Có một binding đọc Databricks tối thiểu mới
(`src/codology/adapters/databricks/`): host khai báo tường minh nguồn
`catalog.schema.table` + warehouse + mapping version, preflight chứng
minh catalog và hàng dữ liệu thật rồi mới cho typed read và traverse
một liên kết đã khai báo. Chạy thật trên warehouse lab: cả sáu hàng
adapter (V0 `7/0`, V1 `5/0`, V2 đổi Link `7/0`) khớp từng field với
observer SQL độc lập chạy trước/sau; nguồn không bị mutate
(`purchase_orders=0`, `request_ledger=0` nguyên vẹn).

### Thiết kế

| Khía cạnh | Quyết định |
|---|---|
| Module mới | `adapters/databricks/declaration.py` (lỗi + cổng transport), `binding.py` (khai báo host, preflight, proof), `adapter.py` (`BoundDatabricks`, session, read provider, traverse) |
| Storage profile | Thêm `StorageProfile.DATABRICKS` tường minh (theo điều kiện contract: hoặc BIGINT đúng nghĩa i64, hoặc lập profile mới — đã lập profile mới); TEXT→`STRING`, BOOLEAN→boolean gốc, mọi kiểu i64 (INTEGER/DECIMAL/MONEY/DATE/INSTANT/DURATION)→`LONG`/`BIGINT`. Behavior SQLite/PG không đổi (nhánh boolean cũ giữ nguyên hai profile cũ) |
| Mapping | Mỗi definition một nguồn ba phần tường minh `catalog.schema.table` (host giữ catalog+schema, resource giữ bảng qua codec); proof ghi từng nguồn ba phần và digest trên mapping + catalog quan sát |
| Capability | Chỉ `read_ref` và `link` tồn tại trong enum; không có thành viên ghi/atomic/relay nào để chọn nhầm. `open_session(writable=True)` từ chối; `link` đòi kèm `read_ref` ở preflight |
| Transport / SDK lười | Binding không tự mở wire và không đọc credential/env: host cấp một `StatementExecutor` (hoặc factory). Đường SDK mặc định `connect_databricks_sql` import `databricks.sql` lười **bên trong** factory khi mở phiên; không chọn backend thì không import gì, và không cấp transport thì bind fail-closed. Không thêm dependency vào `pyproject.toml`/`uv.lock` trong task này (xem Open findings) |
| Tenant/scope/cardinality khi FK không enforce | Không suy từ khai báo ràng buộc (warehouse không enforce PK/FK): preflight chạy truy vấn đếm thật — không có khóa `(tenant, key)` trùng, tenant/scope/key không NULL, và mỗi hàng nguồn khớp **đúng một** đích liên kết theo `(tenant, scope, khóa đích)` (probe gom nhóm theo cả khóa nguồn). Thiếu bằng chứng thì ô quan hệ từ chối, không mặc định đúng |
| Traverse | `provider.traverse(source, name, grant)`: chỉ liên kết source-side `one` đã khai báo; tenant/scope lấy từ provenance của hàng nguồn đã phát hành; lookup đích được đẩy xuống warehouse kèm `LIMIT 2` để phát hiện trùng; đích vắng mặt/trùng/giá trị khóa NULL (link required) đều từ chối. `fetch(traverse=...)` bị từ chối tường minh thay vì giả lập đa nhảy |
| Phân loại lỗi | Ba lớp riêng, không đổi danh tính/lớp khi lỗi: quyền nguồn bị từ chối → `PermissionRefused` (transport phân loại); warehouse/transport hỏng → `WarehouseUnavailable`; mapping/catalog/rows lệch khai báo → `MappingDrift`/`CodecDrift`/`TenancyDrift`/`RelationDrift`; phiên sai danh tính hoặc catalog trôi → `SessionInvalid` |

### Mapping đã chứng minh trên lab

Định danh đích: `codology_lab.repl_lab_fixture.<table>` (theo pin của
S46-T02; warehouse `0ece8c3a3b000035`, caller qua profile `codology-lab`).

| Logical identity | Nguồn vật lý | Khóa logic | Liên kết |
|---|---|---|---|
| `replenishment.warehouse@1.0.0` | `codology_lab.repl_lab_fixture.warehouses` | `(tenant, id)` | — |
| `replenishment.supplier@1.0.0` | `codology_lab.repl_lab_fixture.suppliers` | `(tenant, id)` | — |
| `replenishment.product@1.0.0` | `codology_lab.repl_lab_fixture.products` | `(tenant, id)` | `warehouse→(tenant,warehouse_id)→(tenant,id)`, `supplier→(tenant,supplier_id)→(tenant,id)`; đều `one`/required/source-side |

`purchase_orders`/`request_ledger` không được map trong binding này:
read binding của task không mở đường ghi hay đọc lại đơn (đó là phạm
vi sau), và observer chỉ đếm để chứng minh không mutate.

### Pushdown quan sát được và phần xử lý ở core

Trên truy vấn thật đã chạy (log đầy đủ kèm `statement_id` trong
`lab-evidence.txt`, 96 statements):

- **Đẩy xuống warehouse:** lọc `tenant = ?` và `scope IN (?)` trong
  chính SELECT của governed read; đếm toàn tập đã lọc bằng
  `COUNT(*)` ở warehouse; `ORDER BY <field>, <key> LIMIT <n+1>` ở
  warehouse; probe trùng khóa có điều kiện tenant ở warehouse;
  lookup traverse lọc `(tenant, khóa đích, scope)` ở warehouse.
- **Bằng chứng plan:** `EXPLAIN` của đúng SELECT adapter đã phát hành
  cho thấy Photon `DataFilters: [(tenant = lab-cp2), (scope = lab-cp2)]`
  và `DictionaryFilters` tương ứng ngay trong lần quét bảng Delta,
  cùng `PhotonTopK` cho sort/limit — tức lọc và sắp xếp nằm trong
  warehouse, không phải kéo tập row về core rồi lọc lại.
- **Xử lý ở core:** giải mã typed values qua codec đã pin (từ chối
  toàn bộ read khi một giá trị lệch), phát hành `QueryRow` có
  provenance, phát cursor phân trang, đối chiếu grant/provenance
  trước traverse, và đếm kết quả đích (`LIMIT 2`) để từ chối trùng.

Giới hạn chưa chứng minh (ghi thẳng, không suy từ kết quả trên):
predicate tùy biến trên đường governed chưa chạy trực tiếp trên lab
trong lượt này (chỉ có test backend-free chứng minh SQL sinh ra);
phân trang qua cursor chưa kích hoạt trên lab (mỗi cặp chỉ 2 hàng,
dưới limit); `EXPLAIN` chỉ chạy cho một read mẫu.

### Bằng chứng chạy thật

Lệnh (từ repo root):

```bash
uv run python artifacts/sprint-46/S46-T03/run_binding_evidence.py
```

Kết quả: exit 0, `RESULT: PASS`, **24 PASS / 0 FAIL**, 96 statements
trong 152.3s; output đầy đủ ở `lab-evidence.txt` (đã khử bí mật; đường
lưu trữ trong dòng plan được thay bằng `<redacted-storage-path>`).

- Observer độc lập (SELECT viết tay, không qua adapter) chạy trước:
  6 hàng trong scope khớp field nguồn và quantity SQL
  `7/0` (V0), `5/0` (V1), `7/0` (V2); `purchase_orders=0`,
  `request_ledger=0`.
- Binding preflight thật: identity khớp caller của profile; 19 cột
  của 3 bảng đúng kiểu `STRING`/`LONG` và `NOT NULL`; cả 3 bảng
  `MANAGED`/`DELTA`; không khóa trùng; cả hai liên kết khớp đúng một
  đích cho mọi hàng nguồn (kể cả hàng ngoài scope của ba cặp).
- Typed read + traverse qua governed `query()` cho từng cặp
  tenant/scope: hàng adapter khớp observer từng field, gồm V2 trỏ
  `supplier-2` ("Second Supply Co.") với quantity giữ `7`.
- Observer sau: tập hàng và số đơn/ledger nguyên vẹn — đường đọc
  không mutate.

Ca fail-closed đã chạy thật trên lab (mỗi ca một lớp lỗi riêng):

| Ca | Lớp lỗi quan sát |
|---|---|
| Ánh xạ bảng `products_missing` | `MappingDrift` (nguồn vắng mặt trong Unity Catalog) |
| Ghim sai reader principal | `SessionInvalid` (phiên không phải principal đã khai báo) |
| Traverse liên kết chưa khai báo | `MappingDrift` (không có link khai báo với tên đó) |
| Warehouse id không tồn tại | `WarehouseUnavailable` (lớp warehouse/transport, không bị xếp thành lỗi quyền) |

Một lỗi thật đã được lượt chạy đầu phát hiện và sửa trong binding:
probe cardinality ban đầu gom nhóm thiếu khóa nguồn nên hai product
cùng một đích bị tính thành vi phạm giả; đã thêm khóa nguồn vào
`GROUP BY` và chạy lại toàn bộ bằng chứng từ đầu (kết quả trên là
lượt chạy lại đạt).

### Quyền Unity Catalog — phần còn lại chưa chứng minh

Ca bị UC từ chối trực tiếp trên nguồn lab **chưa được chứng minh
sống** trong task này, và hồ sơ không giả vờ khác đi: caller của
profile lab có quyền rộng (chính caller này đã `SELECT` thành công
trên bảng sẵn có ngoài schema lab khi thăm dò), không có principal
thứ hai được cấp (S46-T01), và việc đổi grant là quyền của host —
ngoài phạm vi worker. Theo quy tắc verdict của contract, thiếu
prerequisite quyền cho một principal phân biệt là `not evaluated`,
không phải `refused`. Phần đã chứng minh: kiểu lỗi quyền
`PermissionRefused` tách riêng trong code, test backend-free chứng
minh nó lan truyền fail-closed không trả hàng dở, và ba lớp lỗi
binding/warehouse/identity ở trên phân biệt được trên lab thật.
Observer dùng cùng caller của profile lab qua tiến trình CLI riêng
(độc lập về đường code/phiên như S46-T02 ghi), không phải principal
chỉ-đọc riêng — phân tách principal chưa có và không được khẳng định.

### Changed files (phạm vi duy nhất của worker)

- `src/codology/adapters/databricks/__init__.py` (mới)
- `src/codology/adapters/databricks/declaration.py` (mới)
- `src/codology/adapters/databricks/binding.py` (mới)
- `src/codology/adapters/databricks/adapter.py` (mới)
- `src/codology/adapters/value_codec.py` (thêm `StorageProfile.DATABRICKS` + nhánh boolean tương ứng; không đổi behavior hai profile cũ)
- `tests/test_databricks_binding.py` (mới, backend-free)
- `artifacts/sprint-46/S46-T03/run_binding_evidence.py` (mới, bằng chứng chạy thật)
- `artifacts/sprint-46/S46-T03/lab-evidence.txt` (mới, output lượt chạy đạt)
- `artifacts/sprint-46/S46-T03/attempt-1.md` (hồ sơ này)
- `README.md`, `CHANGELOG.md` (mục docs cho binding mới)

Plan không thuộc phạm vi worker (thay đổi plan hiện có trong worktree
là của Main). Không commit/push.

### Verification (đã chạy thật)

- `uv run pytest tests/test_databricks_binding.py tests/test_postgres_binding.py tests/test_import_boundaries.py -q` → **40 passed**
  (gồm 20 test backend-free mới: khai báo/mapping fail-closed,
  preflight drift theo từng lớp lỗi, pushdown qua fake executor ghi
  lại statement+params thật, traverse đủ/thiếu/trùng/NULL, resolve,
  phân biệt lỗi quyền vs warehouse, import không cần SDK).
- `uv run ruff check` + `ruff format --check` trên toàn bộ phạm vi
  chạm → sạch. `uv run pyright` trên phạm vi chạm → **0 errors**.
- Kích thước file: module lớn nhất 709 dòng (adapter), dưới ngân
  sách 800; không có định danh phase/sprint trong code mới.
- Bằng chứng sống: lệnh ở mục trên, exit 0, 24 PASS/0 FAIL (độc lập
  với test backend-free).
- Lane `test_value_codec.py`/`test_temporal_value_codec.py` hiện đỏ
  tại baseline `6789a8b` vì cùng một lỗi fixture có từ trước
  (`po_settlement_minor` đã có trong `FIELD_SCHEMA` ở HEAD trong khi
  hai test đó chèn thêm cột cùng tên — đã đối chiếu bằng
  `git show HEAD:conformance/field_fixture.py`); diff của task không
  chạm các file đó và không phải nguyên nhân. Không sửa trong task
  này vì ngoài phạm vi và đụng fixture SQLite đã checkpoint.

### Docs scan

Có thay đổi hành vi thư viện (module adapter mới): đã thêm một câu
vào đoạn mô tả backend của `README.md` và một mục `Added` vào
`CHANGELOG.md` (Unreleased, theo thuật ngữ người dùng, không ghi
lịch sử nội bộ). Không sửa quickstart/CLI: selector `--profile` cho
lệnh P0 dùng binding này thuộc task kế tiếp.

### Commit Status

- **Authorization:** not authorized — route F: worker không commit;
  checkpoint do operator chạy sau review PASS
- **Result:** not attempted

### Open findings

1. **Chưa có extra đóng gói cho connector:** `pyproject.toml` chưa
   khai báo dependency Databricks nào; đường SDK mặc định chỉ hoạt
   động khi host tự cài connector và cấp qua
   `connect_databricks_sql`. Thêm extra đóng gói là quyết định riêng
   cần Main/owner duyệt (ngoài phạm vi được giao); cho đến lúc đó
   binding chạy qua executor host cấp như bằng chứng này đã làm.
2. **Chưa có governed route executor đa nhảy:** traversal là một
   liên kết đã khai báo mỗi lần; `fetch(traverse=...)` từ chối.
   Liên kết target-side và `many` source-side bị từ chối ở preflight.
   Cả hai là giới hạn capability tường minh, không phải lỗi âm thầm.
3. **Ca UC-denied sống chưa chứng minh** (lý do ở mục Quyền): cần
   host cấp một principal/phần quyền bị từ chối riêng cho lab trước
   khi đóng được ô này; đến lúc đó verdict là `not evaluated`.
4. **Pushdown predicate/phân trang trên lab thật chưa kích hoạt**
   trong lượt bằng chứng này (xem mục Pushdown); SQL sinh ra đã có
   test backend-free bao phủ.
5. Lane codec temporal/value có lỗi fixture sẵn ở baseline (mục
   Verification) — cần owner của lane đó sửa fixture, không thuộc
   task này.

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S46-T03 round 1.
