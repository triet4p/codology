# Task Result: S46-T02

**Sprint:** Sprint 46
**Task and acceptance criterion:** S46-T02 — fixture và observer
Databricks lab (route L): bố trí cùng vector P0 trên bảng lab, seed
nằm ngoài bind, có bản đối chứng về input/Link/scope; observer SQL
độc lập (không qua adapter) kiểm field nguồn, mapping candidate,
cardinality và số đơn ban đầu; ghi cách đọc lại được bằng session
read-only. Không sửa plan, không seed từ adapter, không mutate ngoài
lab, không log bí mật.
**Attempt:** 1 (A1)
**Dispatch:** D-S46-T02-A1, parent ROOT; task_key `S46|T02|Fixture|1`
**Agent:** `S46T02Fixture` (runtime id), assigned role: worker

## Worker Result

### Route

- **Workflow and required gates:** light (L), Main tự xác minh trực
  tiếp, không có review gate gán riêng; kết thúc
  `ready_for_review` cho Main xác minh.
- **Selection reason:** assigned route L của dispatch.
  `routing_refs`: none

### Outcome

`ready_for_review` — schema lab `codology_lab.repl_lab_fixture`
(schema_id `c59af468-3574-403d-9a34-afd87324e50a`, owner/created_by
caller của profile `codology-lab`) đã được tạo qua SQL warehouse
`0ece8c3a3b000035`, chứa đủ năm bảng managed Delta với **cùng vector
P0** của fixture/Function SQLite và contract S45-T01: V0 cho
`7/0`, V1 đổi input cho `5/0`, V2 đổi Link cho `7/0`, kèm row ngoài
scope. Seed chạy ngoài binding bằng script dùng một lần ở
`artifacts/sprint-46/fixture/seed_lab.py` (chỉ stdlib + Databricks
CLI, không import SDK/adapter của codology). Observer SQL thuần
SELECT, chạy trước mọi probe adapter (task này không chạy adapter)
và đọc lại hai lần trong tiến trình seed cộng một lần bằng tiến
trình mới `--observe-only`, đều PASS toàn bộ (50 PASS trong lượt
seed gồm hai lượt observer; lượt `--observe-only` exit 0). Số đơn
và ledger ban đầu: `0/0` toàn cục và tại `lab/lab`. Lab được giữ
nguyên ở trạng thái đã seed V0+V1+V2+ngoài-scope để T03/T04 dùng.

### Mapping candidate (logic → vật lý, quan sát thật)

Định danh đích: `codology_lab.repl_lab_fixture.<table>` — đây là tên
vật lý T03 phải pin trong binding; đổi tên này là đổi digest của
binding (contract S45-T01 §2.2).

| Logical identity | Vật lý Databricks (đã quan sát) | Khóa logic | Liên kết logic |
|---|---|---|---|
| `replenishment.warehouse@1.0.0` | `codology_lab.repl_lab_fixture.warehouses` | `(tenant, id)` | — |
| `replenishment.supplier@1.0.0` | `codology_lab.repl_lab_fixture.suppliers` | `(tenant, id)` | — |
| `replenishment.product@1.0.0` | `codology_lab.repl_lab_fixture.products` | `(tenant, id)` | `warehouse→warehouse_id`, `supplier→supplier_id` (đều `one`/`required`) |
| `replenishment.purchase_order@1.0.0` | `codology_lab.repl_lab_fixture.purchase_orders` | `(tenant, id)` | `product→product_id`, `warehouse→warehouse_id`, `supplier→supplier_id` — bảng tồn tại **rỗng**, chỉ là mapping candidate cho S48; task này không claim ghi |
| ledger của Action order | `codology_lab.repl_lab_fixture.request_ledger` | `(tenant, principal, action, request_key)` | — rỗng, như trên |

Field vật lý (thứ tự cột quan sát qua `information_schema.columns`,
toàn bộ `is_nullable=NO`):

- `warehouses` / `suppliers`: `id, tenant, scope, name, version`
- `products`: `id, tenant, scope, name, warehouse_id, supplier_id, on_hand, target_stock, version`
- `purchase_orders`: `id, tenant, scope, product_id, warehouse_id, supplier_id, quantity, request_key, version`
- `request_ledger`: `tenant, principal, action, request_key, intent_fingerprint, execution_id, action_version, status, payload`

### Khác biệt schema vật lý có ý nghĩa so với SQLite

1. **Tên ba phần Unity Catalog** `catalog.schema.table` thay cho tên
   bảng trần của SQLite; schema lab có tiền tố `repl_` theo T01.
2. **Managed Delta** (`table_type=MANAGED`,
   `data_source_format=DELTA` quan sát qua
   `information_schema.tables` cho cả năm bảng), không phải bảng
   SQLite tại Sandy file.
3. **Kiểu vật lý theo pin contract §8/§4:** TEXT→`STRING`,
   INTEGER→`BIGINT` ở DDL. Lưu ý quan sát thật: `information_schema`
   báo `BIGINT` dưới tên kiểu Spark là `LONG` — T03 phải chấp nhận
   đúng tên này khi preflight, không tự suy từ DDL mong đợi.
4. **Không khai báo PRIMARY KEY / FOREIGN KEY / UNIQUE / CHECK.**
   Engine không enforce nên tính duy nhất của khóa logic và tính
   `one` của hai Link **không được suy từ schema**; observer chứng
   minh bằng truy vấn đếm (xem dưới). Đây là điểm T03 phải xử lý
   tường minh trong binding: thiếu cơ chế chứng minh cardinality
   thì ô quan hệ là `not evaluated`, không mặc định đúng.
5. `NOT NULL` được khai báo và quan sát đúng (`is_nullable=NO` cho
   cả 37 cột) — khác SQLite chỉ ở mức engine thực thi.

### Vector đã seed (ngoài bind, cùng một fixture)

Seed nằm trong script một lần, thực thi bằng Statement API qua
warehouse; không có đường seed nào đi qua adapter/binding/runtime.

| Cặp (tenant, scope) | Vector | Nội dung | Oracle decide (`max(0, target-on_hand)` tính trong SQL observer) |
|---|---|---|---|
| `lab/lab` | V0 | `product-1` Sample Widget `3/10` → `warehouse-1`/`supplier-1`; `product-2` Sample Gadget `12/10`, cùng đích | `7` / `0` |
| `lab-cp1/lab-cp1` | V1 đổi một input | giống V0 trừ `product-1.on_hand 3→5`; mọi field khác (kể cả `name` đích) giữ nguyên văn | `5` / `0` |
| `lab-cp2/lab-cp2` | V2 đổi một Link | giống V0 trừ `product-1.supplier_id supplier-1→supplier-2` (Second Supply Co. hợp lệ thứ hai trong cùng tenant); input `3/10` giữ nguyên | `7` / `0` |
| `other/lab`, `lab/other` | ngoài scope | `product-1` other/lab `99/10`; `product-scope-other` lab/other `88/10` với warehouse/supplier scope-other tương ứng | phải vô hình với reader của ba cặp trên |

Khác lựa chọn ở lab PostgreSQL S45-T02 (tên đích có hậu tố
counterpart), ở đây tên riêng giữ **nguyên văn** giữa các counterpart
để trường `name` so được với oracle V0 từng field nghiệp vụ.

### Observer độc lập (không qua adapter)

Cách chạy: `artifacts/sprint-46/fixture/seed_lab.py` — mỗi statement
là một tiến trình CLI mới
(`databricks api post /api/2.0/sql/statements --profile codology-lab`)
gửi SQL viết tay thuần SELECT tới warehouse
`0ece8c3a3b000035`; script không import codology, không gọi Function,
không dùng renderer của demo. Các kiểm tra đã chạy thật (output đầy
đủ kèm statement_id ở `lab-evidence.txt`):

1. **Định danh:** `SELECT current_user()` trả caller của profile
   (được ghi trong evidence; không có bí mật nào bị đọc/ghi).
2. **Metadata/mapping candidate:** đúng năm bảng MANAGED/DELTA;
   đúng tên và thứ tự cột, kiểu `STRING`/`LONG`, `NOT NULL` cho cả
   năm bảng (37 cột).
3. **Field nguồn + quantity oracle:** JOIN
   products→warehouses/suppliers trên `(tenant, id)` cho ba cặp
   tenant/scope, lọc theo **cặp** `(tenant, scope)` (không chỉ
   tenant — một lượt chạy đầu của chính observer này đã bị bắt vì
   thiếu lọc scope và kéo row `lab/other` vào; đã sửa predicate rồi
   chạy lại toàn bộ từ đầu, không vá tay dữ liệu). Sáu row khớp từng
   field với oracle trên, quantity SQL gồm `7/0`, `5/0`, `7/0`.
4. **Cardinality:** với cả 8 product đã seed (kể cả ngoài scope),
   mỗi Link có đúng 1 đích trong cùng tenant
   (`COUNT(DISTINCT ...)=1` qua LEFT JOIN/GROUP BY); không có nhóm
   khóa logic trùng `(tenant,id)` ở cả năm bảng (0 nhóm trùng).
5. **Phân bố scope:** đếm theo `(tenant, scope)` đúng
   `lab/lab=2, lab-cp1=2, lab-cp2=2, lab/other=1, other/lab=1`.
6. **Số đơn ban đầu:** `purchase_orders=0`, `request_ledger=0` (toàn
   cục và tại `lab`).

**Giới hạn độc lập phải ghi thẳng:** observer ở lượt này chạy bằng
chính caller của profile lab trong tiến trình CLI riêng và session
Statement API riêng, chỉ gồm SELECT, không dùng code adapter — độc
lập về đường code và về phiên. Principal **riêng** chỉ-đọc (khác
reader/adapter) chưa được chứng minh vì T01 ghi rõ chưa có principal
thứ hai được cấp/kiểm chứng; hồ sơ này không khẳng định phân tách
principal. Nếu T03/T04 cần observer principal riêng đúng nghĩa
contract §5 thì đó là prerequisite quyền mới, không phải thứ lượt
này đã có.

### Đọc lại bằng session read-only

- Chạy lại nguyên vẹn bằng tiến trình mới, không ghi:
  `python artifacts/sprint-46/fixture/seed_lab.py --observe-only`
  (chỉ SELECT; không DDL/DML) — đã chạy thật sau lượt seed, exit 0,
  mọi kiểm tra PASS, số đơn vẫn `0`. Kết quả nằm ở phần cuối
  `lab-evidence.txt` (`fresh-process observe-only re-read`).
- Trong lượt seed, observer chạy **hai lượt liên tiếp** (trước/sau)
  với cùng kỳ vọng và không đổi kết quả — bằng chứng đọc lặp lại
  không mutate nguồn.
- Script là idempotent: chạy lại lượt seed sẽ drop và tạo lại đúng
  schema `repl_lab_fixture` này (chỉ schema prefix `repl_` của lab),
  nên Main/T03 có thể tái lập trạng thái từ đầu bằng một lệnh.

### Changed files (phạm vi duy nhất của worker)

- `artifacts/sprint-46/fixture/seed_lab.py` (mới)
- `artifacts/sprint-46/S46-T02/lab-evidence.txt` (mới; output thật
  đã khử `storage_location` nội bộ của managed catalog)
- `artifacts/sprint-46/S46-T02/attempt-1.md` (mới, file này)

Không chạm `src/`, `examples/`, `tests/`, plan hay docs khác. Thay
đổi sẵn có trên `docs/sprint-plans/sprint-46.md` là của Main, worker
giữ nguyên. Không commit/push (Main gom cuối sprint).

### Verification (đã chạy thật)

| Lệnh | Kết quả |
|---|---|
| `python3 -m py_compile artifacts/sprint-46/fixture/seed_lab.py` | OK (394 dòng) |
| `python3 artifacts/sprint-46/fixture/seed_lab.py` (lượt 1) | FAIL tại preflight kiểu: engine báo `LONG` thay vì `BIGINT` — đã sửa kỳ vọng theo tên chuẩn của engine và ghi ở trên, chạy lại từ đầu |
| `python3 artifacts/sprint-46/fixture/seed_lab.py` (lượt 2) | FAIL tại joined query: thiếu lọc scope kéo row `lab/other` — đã sửa predicate theo cặp (tenant, scope), chạy lại từ đầu |
| `python3 artifacts/sprint-46/fixture/seed_lab.py` (lượt 3, evidence chính) | exit 0; seed 10 statement SUCCEEDED; hai lượt observer, 50 lượt `PASS`, 0 `FAIL` |
| `python3 artifacts/sprint-46/fixture/seed_lab.py --observe-only` | exit 0; mọi kiểm tra PASS trong tiến trình mới (đọc-lại read-only) |
| `databricks tables list codology_lab repl_lab_fixture --profile codology-lab` | liệt kê năm bảng lab (chi tiết đã khử storage path trong evidence) |
| `databricks schemas get codology_lab.repl_lab_fixture --profile codology-lab` | schema_id ở trên; owner/created_by là caller lab |

Không chạy test suite của repo: task chỉ thêm script lab ngoài
runtime dưới `artifacts/`, không đổi hành vi runtime/adapter nào;
Main nên kiểm lại bằng đúng hai lệnh seed/observe ở trên khi xác
minh (lượt seed sẽ tạo lại schema lab đúng thiết kế này).

### Docs scan

Không có thay đổi user-visible hay hành vi runtime: không sửa
README/CHANGELOG. Vật lý schema và mapping candidate cho T03 nằm ở
hồ sơ này và trong docstring của script; plan không thuộc phạm vi
worker.

### Open findings

1. **Principal observer riêng chưa có.** Observer lượt này phân
   tách bằng tiến trình/session và SQL SELECT thuần, dùng chung
   caller với mọi thao tác lab (theo T01, chưa xác minh được
   principal thứ hai). T03/T04 muốn đúng nghĩa principal riêng thì
   host phải cấp principal + grant SELECT rồi mới claim được.
2. **Không FK/PK enforce.** Mọi bảo đảm khóa và cardinality ở trên
   là trạng thái dữ liệu đã seed được observer đếm, không phải bất
   biến engine sẽ giữ khi có ghi sau này. Binding đọc ở T03 phải
   tự chứng minh (hoặc báo `not evaluated`) thay vì tin schema.
3. **`purchase_orders`/`request_ledger` chỉ là mapping candidate
   rỗng.** Sự tồn tại của chúng không phải bằng chứng ghi; claim
   ghi thuộc S48.
4. Warehouse tự dừng theo `auto_stop_mins: 10` của T01; lượt chạy
   thật cho thấy statement đầu sau khi dừng lại chịu cold start
   (một INSERT mất ~19 giây), không ảnh hưởng kết quả.

**State:** `ready_for_review` — route L, Main xác minh trực tiếp.
