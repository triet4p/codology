# Chuẩn đối chiếu dùng chung — hành trình P0 (S45-T01)

**Phạm vi:** một chuẩn so sánh duy nhất cho hành trình P0
(fixture → read → decide `7/0` → order → readback → replay) trên
SQLite, và — khi có profile thật — PostgreSQL rồi Databricks.
Chuẩn này không tạo runner, không sửa model/Function/Action, không
đưa seed hay oracle vào runtime; nó chỉ định nghĩa *cái gì được so,
bằng cách nào, và khi nào được gọi là đạt*.

**Trạng thái tại revision `a09c19d` (main):**

| Backend | Trạng thái |
|---|---|
| SQLite (governed-lab fixture) | `verified` cho vector mẫu V0 — chạy khô thật ở §9 |
| PostgreSQL | `not evaluated` — chưa có profile lab thật trong task này; §8 là rà soát khả thi trên code hiện có, không phải bằng chứng chạy |
| Databricks | `not evaluated` — repo chưa có adapter/SDK Databricks nào; §8 chỉ chốt các điều kiện một profile thật phải chứng minh |

`not evaluated` không phải `pass` và không phải `refused`. Xem §7.

Thuật ngữ *verdict* trong tài liệu này chỉ có bốn giá trị:
`verified` (chạy thật, khớp chuẩn), `refused` (chỉ khi bind bị
từ chối trên một backend đã cấu hình đủ, §7 mục 2), `mismatch`
(chạy thật, lệch chuẩn), `not evaluated` (chưa chạy được vì thiếu
profile/quyền/driver thật — không bao giờ ghi là `refused`, §7).

## 1. Hành trình chuẩn và các vector

Hành trình P0 gồm đúng sáu bước, theo thứ tự, trên cùng một nguồn
dữ liệu đã seed ngoài binding:

1. **fixture** — tạo nguồn dữ liệu tương đương từ seed SQL của
   fixture governed-lab (`examples/replenishment/fixtures/inventory.sql`
   cho SQLite). Seed nằm *ngoài* bind; binding không bao giờ
   tạo/seed/reset/migrate nguồn.
2. **read** — đọc typed `Product` cùng hai Link đã traverse
   (`warehouse`, `supplier`).
3. **decide** — gọi Function đã khai báo
   `replenishment.replenishment_quantity@1.0.0` một lần trên mỗi
   product đã đọc, bằng đúng cặp `on_hand`/`target_stock` của bước 2.
4. **order** — tạo một `PurchaseOrder` từ đề xuất dương đầu tiên
   qua Action `replenishment.create_purchase_order@1.0.0`, dưới một
   `request_key` cố định ghi trong hồ sơ chạy.
5. **readback** — đọc lại đúng đơn vừa commit bằng một vòng bind
   mới (`read-order --order-id <id>` trên SQLite).
6. **replay** — chạy lại nguyên lệnh `order` ở process mới, cùng
   nguồn, cùng `request_key`, cùng intent; kỳ vọng trả kết quả đã
   lưu, không ghi thêm row.

Bước 4–6 chỉ thuộc SQLite trong S45. Với PostgreSQL, S45 chỉ yêu
cầu bước 1–3 (đọc); ghi thuộc S47. Với Databricks, S46 chỉ yêu cầu
đọc; quyết định ghi thuộc S48. Chuẩn này vẫn định nghĩa bước 4–6
để S47/S48 dùng nguyên văn, nhưng một profile chỉ-đọc đạt chuẩn
đọc thì các bước ghi của nó là `not evaluated`, không phải `verified`.

### 1.1 Vector chuẩn V0 (bắt buộc, mọi backend)

Nguồn V0 là đúng dữ liệu của `inventory.sql` hôm nay:

| Logical ID | Tên | Thuộc tính nghiệp vụ |
|---|---|---|
| `warehouse-1` | Central Warehouse | tenant `lab`, scope `lab` |
| `supplier-1` | Acme Supply Co. | tenant `lab`, scope `lab` |
| `product-1` | Sample Widget | `on_hand=3`, `target_stock=10`, warehouse `warehouse-1`, supplier `supplier-1` |
| `product-2` | Sample Gadget | `on_hand=12`, `target_stock=10`, warehouse `warehouse-1`, supplier `supplier-1` |

Oracle của V0:

| Bước | Kết quả chuẩn |
|---|---|
| read | đúng 2 product ở bảng trên, mỗi product kèm đúng warehouse/supplier đã traverse |
| decide | `product-1 → quantity 7, reason "thiếu hàng"` (`max(0,10-3)`); `product-2 → quantity 0, reason "đã đủ"` (`max(0,10-12)`) |
| order (key cố định trong hồ sơ) | một đơn: quantity `7`, `request_key` như hồ sơ, product `product-1`, warehouse `warehouse-1`, supplier `supplier-1` |
| readback | JSON trùng từng field nghiệp vụ với kết quả order |
| replay | cùng `id`, cùng mọi field; observer thấy số đơn và số ledger không tăng |

### 1.2 Vector đối chứng V1, V2 (bắt buộc khi có profile thật)

- **V1 — đổi một input:** trên một bản fixture đối chứng riêng,
  đổi `product-1.on_hand` `3 → 5` (mọi thứ khác giữ nguyên). Chuẩn:
  read báo `5`; decide báo `quantity 5` cho `product-1`, các field
  còn lại không đổi; `product-2` vẫn `12/10 → 0`. Ca này chứng minh
  output thật sự chạy theo input, không phải hằng số.
- **V2 — đổi một đích Link:** đổi `product-1.supplier_id` sang một
  supplier hợp lệ thứ hai đã seed trong cùng tenant/scope. Chuẩn:
  read và decide báo supplier thứ hai cho `product-1`; quantity
  không đổi (`7`). Ca này chứng minh traverse thật, không phải
  join cứng theo tên.
- **V3 — row ngoài scope (probe fail-closed, §6.4):** một row cùng
  loại nhưng tenant/scope khác phải vô hình với reader của vector;
  nếu phép đọc whole-set/page chạm row đó thì toàn thao tác bị từ
  chối, không trả một phần.

Đối chứng V1/V2 là seed tay ngoài binding (SQL trực tiếp bằng
observer/writer của lab), không phải đường ghi của demo.

## 2. Logical ID, scope và ma trận mapping

### 2.1 Định danh logic

Mỗi định danh nghiệp vụ gồm bộ bốn *không tách rời*:

```
(DefinitionKey identity@version, tenant, scope, id)
```

- `identity@version` là khóa khai báo, ví dụ
  `replenishment.product@1.0.0` (`examples/replenishment/model.py`).
  Tên bảng/cột vật lý không bao giờ thay định danh này.
- `tenant` và `scope` là cột vật lý mà binding gắn tường minh
  (`tenant_column="tenant"`, `scope_column="scope"` trong
  `examples/replenishment/binding.py`). Trên fixture: cả hai đều
  là `lab`. Hai row cùng `id` nhưng khác tenant là hai đối tượng
  khác nhau; so sánh chỉ theo `id` trơ là một lỗi chuẩn.
- `id` là khóa nghiệp vụ trong tenant (`PRIMARY KEY (tenant, id)`
  trên SQLite). Cột `version INTEGER DEFAULT 1` của từng bảng là
  revision của row vật lý, **không** phải version của declaration;
  không so cột này như một phần của định danh, và không được lẫn
  với `DefinitionKey.version`.
- `PurchaseOrder.id` do engine suy ra từ scope + intent +
  `request_key` của lượt gửi. Hệ quả cho đối chiếu: trong một
  backend, `id` của order phải bằng `id` của readback và của
  replay. Giữa hai backend độc lập, **không** dùng việc `id`
  trùng/khác làm bằng chứng; chỉ so `id` tuyệt đối giữa các backend
  khi profile đó đã công bố và chứng minh phép suy diễn tất định
  là một phần của claim (và kể cả lúc đó, trùng `id` không chứng
  minh chống trùng liên DB — xem tiêu chí S48 §6.4).

### 2.2 Ma trận mapping (SQLite đã xác minh; cột sau là đích phải chứng minh ở T02/T03 và S46)

| Logical identity | SQLite (hiện hành) | PostgreSQL (ứng viên, §8) | Databricks (ứng viên, §8) |
|---|---|---|---|
| `replenishment.warehouse@1.0.0` | `warehouses(tenant,id)`; field `name`; cột `tenant`,`scope`,`name`,`version` | `<schema>.warehouses`, cột cùng tên; chứng minh bằng catalog preflight | `catalog.schema.warehouses` (bảng hoặc view), cột cùng tên |
| `replenishment.supplier@1.0.0` | `suppliers(tenant,id)`; field `name` | tương tự | `catalog.schema.suppliers` |
| `replenishment.product@1.0.0` | `products(tenant,id)`; field `name`,`on_hand`,`target_stock`; Link `warehouse→warehouse_id`, `supplier→supplier_id` (cả hai `one`/`navigable`/`required`) | tương tự + FK composite `(tenant,warehouse_id)→warehouses(tenant,id)` | tương tự; FK có thể không enforce → cardinality phải chứng minh bằng truy vấn observer (§8.2) |
| `replenishment.purchase_order@1.0.0` | `purchase_orders(tenant,id)`; field `quantity`,`request_key`; Link `product→product_id`, `warehouse→warehouse_id`, `supplier→supplier_id` (đều `one`/`navigable`/`required`); ledger `request_ledger(tenant,principal,action,request_key)` | chỉ khi S47 claim ghi | chỉ khi S48 claim ghi |
| Function `replenishment_quantity@1.0.0` | tham số & kết quả `int` qua cổng Function có permission `replenishment.replenishment_quantity.invoke`; không có hình ảnh vật lý | dùng nguyên handler; backend chỉ khác ở typed read đầu vào | dùng nguyên handler |

Quy tắc đọc ma trận: cột PostgreSQL/Databricks là *đích thiết kế*,
không phải claim đã chạy. Mỗi task triển khai (S45-T02/T03, S46-T02/T03)
phải thay cột tương ứng bằng schema thật đã quan sát (tên
schema/catalog, kiểu cột, khóa) và ghi vào hồ sơ của sprint đó;
đổi tên vật lý không đổi định danh logic, nhưng làm đổi digest
của binding — hồ sơ chạy phải ghi đúng tên vật lý đã dùng.

## 3. Trường được so sánh và cách chuẩn hóa

So sánh diễn ra trên **giá trị logic đã decode**, không trên tên
cột, không trên SQL, không trên thứ tự trả về. Thứ tự của
`products`/`proposals` không thuộc hợp đồng: chuẩn hóa bằng cách
sắp xếp theo `(tenant, scope, id)` trước khi so từng field.
Bộ field so là khép kín — field ngoài bộ này không được dùng để
kết luận đạt, field trong bộ lệch thì `mismatch`:

| Bước | Field so (exact) | Field loại trừ có chủ đích |
|---|---|---|
| read | `id`, `name`, `on_hand`, `target_stock`, và với mỗi Link: `id`, `name` của đích đã traverse | `tenant`/`scope` (đã ở trong định danh §2.1), cột `version` của row, thứ tự |
| decide | toàn bộ field của read tương ứng + `quantity`, `reason`; quantity phải bằng `max(0, target_stock-on_hand)` của đúng cặp số bước read vừa báo | tên Function vật lý nếu có (`reason` vẫn so nguyên văn) |
| order | `quantity`, `request_key`, và `id`/`name` của product/warehouse/supplier; `id` của đơn theo quan hệ §2.1 | `execution_id`, payload/fingerprint ledger nội bộ, message biên ngoài JSON |
| readback | từng field nghiệp vụ của order (kể cả `id` trong cùng backend) | như order |
| replay | bằng readback của chính backend đó + điều kiện observer §5 (`purchase_orders` và ledger không tăng) | dòng chữ thông báo replay ở stdout không phải JSON |
| observer (trước/sau) | tập row nguồn theo định danh §2.1; số đơn; số ledger | row `version` vật lý trừ khi schema profile công bố dùng nó làm guard |

`reason` là nhãn tiếng Việt cố định của demo (`thiếu hàng` khi
quantity > 0, `đã đủ` khi bằng 0). So nguyên văn, kể cả dấu tiếng
Việt; không chuẩn hóa bỏ dấu, không dịch. Tên riêng (`name`) so
nguyên chuỗi Unicode đã decode, không trim, không gấp hoa thường.

## 4. Dung sai theo kiểu logic

**Dung sai bằng 0 trong không gian logic — cho mọi kiểu.**
Chuẩn đối chiếu này không có epsilon. Lý do: tầng codec hiện hành
(`src/codology/adapters/value_codec.py`) là codec exact:
giá trị đổi ra hệ số nguyên i64 theo pin (scale/đơn vị/tiền tệ/
exponent) và đổi ngược lại đúng nguyên vẹn; sai lệch là bị từ
chối, không được làm tròn. Một backend chỉ "đạt" khi giá trị logic
nó trả về **bằng đúng** giá trị của vector, không phải gần đúng.

Vector V0/V1/V2 chỉ dùng `TEXT` và `INTEGER`, nên các hàng
decimal/money/temporal dưới đây là hợp đồng chung cho các field
khác theo cùng `LogicalType`
(`src/codology/model/value_types.py`: `str,int,bool,decimal,money,
date,instant,duration`). Chúng ngủ yên trong P0 và chỉ được tuyên
bố `verified` khi một vector thật chứa đúng kiểu đó chạy qua.

| LogicalType | So sánh bắt buộc | Bị coi là `mismatch`/từ chối |
|---|---|---|
| `TEXT` (`str`) | nguyên chuỗi Unicode scalar (không NUL, không surrogate lẻ), không trim, không đổi case, không đổi định dạng số trong chuỗi | chuỗi bị cắt, bị chuẩn hóa âm thầm, hoặc `NULL` trên field không nullable |
| `INTEGER` (`int`) | đúng số nguyên trong miền i64 có dấu | float đến dù nguyên giá trị (`7.0`), chuỗi số, tràn i64 |
| `BOOLEAN` (`bool`) | đúng `true`/`false` theo biểu diễn vật lý đã pin của profile | `0`/`1`/chuỗi thay cho bool khi profile pin native bool (và ngược lại) |
| `DECIMAL` | đúng `Decimal` tại đúng scale (0–18) và unit đã pin (`unitless`/`percent_point`) của field; so hệ số i64 đã scale, không so bản in | giá trị không exact tại scale đã pin, khác unit, cột vật lý `float`/`double`/`real`, mất chữ số cuối do driver in lại |
| `MONEY` | đúng bộ ba (minor i64, currency 3 chữ hoa, exponent đã pin dùng chung trong resource) | khác currency/exponent, float, đổi đơn vị âm thầm; so số tiền chưa kèm currency là không hợp lệ |
| `DATE` | đúng ngày Gregorian, so dạng ngày logic (codec pin: số ngày tính từ epoch 1970-01-01) | lệch ngày do múi giờ, timestamp bị cắt xuống ngày, năm ngoài miền đã pin |
| `INSTANT` | đúng instant ở độ chính xác microsecond đã pin (UTC hoặc offset cố định tường minh); so dạng datetime logic đã decode | mất microsecond, đổi offset mà không ghi, naive datetime khi profile pin aware, truncation của cột timestamp có độ phân giải thô hơn |
| `DURATION` | đúng số microsecond i64 có dấu | làm tròn theo giây/phút, float giây |

Hình ảnh vật lý kỳ vọng của codec hiện hành (để T02/T03 và S46 đối
chiếu khi lập binding): SQLite lưu mọi kiểu số-hệ-số
(`INTEGER`/`DECIMAL`/`MONEY`/`DATE`/`INSTANT`/`DURATION`) thành
`INTEGER`; PostgreSQL pin chúng vào `bigint`, `TEXT` vào
`text`/`character varying`, `BOOLEAN` vào `boolean`
(`src/codology/adapters/postgres/binding.py`,
`_LOGICAL_TYPES`). Với Databricks chưa có pin nào tồn tại trong
repo: profile thật phải hoặc dùng `BIGINT` chứa hệ số i64 đúng
nghĩa trên, hoặc S46-T03 phải lập một storage profile mới tường
minh — không được mặc định rằng cột `DECIMAL(p,s)` ngoài kia tự
khớp codec.

## 5. Observer độc lập (mẫu cho mỗi backend)

Observer là một kết nối/session **riêng**, principal riêng với
reader/adapter đang bị kiểm, chỉ được cấp quyền đọc nguồn, không
dùng code adapter, không dùng Function, không dùng renderer của
demo. Nhiệm vụ của observer: đọc row nguồn trước khi chạy read/
decide, đọc lại sau khi chạy, đếm đơn và ledger, và đối chiếu tập
row đó với oracle của vector. Nếu observer và adapter cùng đọc
bằng một đường code thì đó không phải bằng chứng độc lập.

Quy tắc chung cho cả ba backend:

1. Observer chạy **trước** adapter và cho kết quả khớp vector
   V0 (hoặc V1/V2) thì mới được chạy adapter. Adapter khớp với
   một nguồn sai vẫn là `mismatch`.
2. Sau read/decide: tập row nguồn, số đơn, số ledger phải nguyên
   vẹn từng giá trị — read/decide chỉ được `verified` khi không
   mutate. Sau replay: số đơn và ledger không tăng so với trước
   replay.
3. Observer kết nối ở chế độ read-only thật ở tầng nguồn khi
   nguồn có cơ chế đó (SQLite: URI `mode=ro`; PostgreSQL: role chỉ
   có `SELECT` / transaction read-only; Databricks: SQL warehouse
   với principal chỉ có quyền đọc catalog/schema đã cấp).
4. Mọi truy vấn observer ghi lại nguyên văn (đã khử bí mật kết
   nối) trong hồ sơ chạy, kèm thời điểm tương đối so với lệnh demo.

Mẫu truy vấn nguồn (điều chỉnh tên vật lý theo §2.2 khi có profile
thật; mẫu là cấu trúc, không phải claim đã chạy ngoài SQLite):

```sql
-- nguồn product kèm đích Link, lọc tường minh tenant/scope của vector
SELECT p.id, p.name, p.on_hand, p.target_stock,
       w.id, w.name, s.id, s.name
FROM   products p
JOIN   warehouses w ON w.tenant = p.tenant AND w.scope = p.scope AND w.id = p.warehouse_id
JOIN   suppliers  s ON s.tenant = p.tenant AND s.scope = p.scope AND s.id = p.supplier_id
WHERE  p.tenant = 'lab' AND p.scope = 'lab'
ORDER  BY p.id;

-- bộ đếm không-mutate
SELECT (SELECT count(*) FROM purchase_orders) AS orders,
       (SELECT count(*) FROM request_ledger)  AS ledger;
```

Trên PostgreSQL thêm schema vào tên bảng; trên Databricks dùng
tên ba phần `catalog.schema.table` và chạy trên SQL warehouse đã
cấp. Đếm cardinality cho Link trên nguồn không enforce FK: các
truy vấn `LEFT JOIN` kiểm mỗi product có đúng một warehouse và
đúng một supplier, và không có đích Link trỏ ra ngoài tenant.

## 6. Giao diện CLI chung (selector profile)

### 6.1 Hình thức

SQLite giữ nguyên từng ký tự lệnh P0, chạy không cần extra:

```powershell
uv run --locked --no-dev python -m examples.replenishment read   --db .tmp/replenishment/demo.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/replenishment/demo.sqlite
uv run --locked --no-dev python -m examples.replenishment order  --db .tmp/replenishment/demo.sqlite --request-key <key>
uv run --locked --no-dev python -m examples.replenishment read-order --db .tmp/replenishment/demo.sqlite --order-id <id>
```

Các backend khác chọn bằng **một** selector profile duy nhất thay
cho `--db` (đích giao diện đã chốt trong kế hoạch S45/S46):

```powershell
uv run --locked --extra postgres python -m examples.replenishment read   --profile postgres-lab
uv run --locked --extra postgres python -m examples.replenishment decide --profile postgres-lab
uv run --locked python -m examples.replenishment read   --profile databricks-lab
uv run --locked python -m examples.replenishment decide --profile databricks-lab
```

`order`/`read-order` với `--profile` chỉ được quảng bá khi sprint
ghi tương ứng (S47/S48) chứng minh disposition; trước đó, gọi
`order --profile` trên profile chỉ-đọc phải bị từ chối tường minh
hoặc không được tài liệu hóa như khả dụng — không âm thầm rẽ sang
SQLite. Tên profile (`postgres-lab`, `databricks-lab`) là tên
cấu hình do host cấp, không chứa credential; cách profile
resolve ra kết nối là việc của entry/binding ở S45-T04/S46, không
phải của declaration, Function hay renderer. **T01 này chỉ chốt
hợp đồng selector; chưa có code selector nào tồn tại và chuẩn này
không tuyên bố nó đã chạy.**

### 6.2 Luật selector

1. `--db` và `--profile` là hai cách chọn nguồn loại trừ lẫn nhau:
   cho cả hai, hoặc không cho cái nào, là lỗi dùng lệnh ở tầng CLI
   (exit 2 như các lỗi usage của P0), không thử đoán và không
   fallback.
2. `--profile <tên>` không resolve được (chưa cấu hình, thiếu
   prerequisite, thiếu extra/driver, thiếu quyền tối thiểu cho
   chính phép đọc) thì fail-closed, exit khác 0, và verdict
   của ô đó là `not evaluated` theo §7 mục 2 — **không bao giờ**
   ghi `refused` cho một backend chưa cấu hình đủ. `refused`
   chỉ dành cho bind bị từ chối trên backend đã cấu hình đủ.
   **Không bao giờ** lặng lẽ quay về SQLite mặc định.
3. Profile đọc được không tự cấp quyền ghi. Một profile công bố
   chỉ capability đọc thì `order` trên nó bị từ chối trước khi
   chạm handler/UoW ghi; việc đọc vẫn chạy độc lập.
4. Import/package không chọn backend (đặc biệt `--no-dev` không
   extra) không được import SDK PostgreSQL/Databricks. Chọn
   profile là hành động của host qua entry, đúng quyết định
   binding tường minh đã có cho PostgreSQL.
5. Output đúng một JSON object như renderer P0 hiện tại
   (`{"products": …}`, `{"proposals": …}`, đơn đã đọc lại) bất kể
   backend. Không có renderer riêng theo backend; lệch hình dạng
   output là `mismatch` kể cả khi số liệu đúng.

### 6.3 Exit và lỗi giữ nguyên ngữ nghĩa P0

- `0`: thành công đúng nghĩa của bước đó. `read`/`decide` exit 0
  kèm output lệch oracle vẫn là `mismatch` ở tầng đối chiếu —
  exit 0 không tự chứng minh đạt chuẩn.
- `1`: trên một profile đã cấu hình đủ, binding bị từ chối,
  không đọc được nguồn, Function gate từ chối, hoặc (ở bước ghi)
  engine từ chối/`UNKNOWN`. (Profile chưa cấu hình đủ cũng exit
  khác 0 nhưng verdict là `not evaluated`, §6.2 mục 2 — exit code
  không tự quyết định verdict.) `UNKNOWN` không bao giờ được báo
  thành công và không retry bằng key mới — giữ nguyên luật P0.
- `2`: lỗi lựa chọn đầu vào ở biên CLI (thiếu file SQLite hiện
  hành; cho cả hai selector hoặc không selector nào; thiếu
  `--request-key`/`--order-id` bắt buộc).
- Thông điệp lỗi chỉ ra đúng bước và hướng xử lý, không lộ
  secret; phân biệt lỗi quyền nguồn với lỗi binding/mapping và
  lỗi kết nối trong hồ sơ.

### 6.4 Whole-set/page fail-closed

Phép đọc portable mặc định whole-set/page là fail-closed: nếu tập
ứng viên chứa row ngoài scope hoặc không được cấp quyền, toàn bộ
thao tác bị từ chối và không trả row, count, page hay token một
phần. Typed read/traverse đã được cấp quyền vẫn chạy. Đây là một
ca đối chứng bắt buộc (V3, §1.2) cho từng profile đọc trước khi
nó được gọi là `verified`; một profile trả partial page cho probe
ngoài scope là `mismatch`, không phải lưu ý.

## 7. Luật `not evaluated`

Một ô (backend × bước × vector) là `not evaluated` khi bất kỳ
điều kiện tiên quyết thật nào sau đây thiếu và không thể bù bằng
chứng khác:

- chưa có profile thật được cấp (endpoint/schema/catalog/
  warehouse/role) cho backend đó;
- chưa có quyền observer độc lập tách khỏi reader;
- chưa xác nhận version/runtime/driver/extra của profile;
- mapping vật lý chưa được quan sát trên catalog thật;
- thiếu cơ chế chứng minh tenant/scope/cardinality trên nguồn đó.

Hệ quả bắt buộc:

1. `not evaluated` không tính là đạt một phần và không được thay
   bằng SQLite thứ hai, file export, mock, hay bằng chứng
   conformance lịch sử (harness M2/M3 và các bằng chứng S8–S11 là
   đối chứng lịch sử, giữ nguyên, nhưng không phải profile hiện
   tại).
2. **Một quy tắc duy nhất cho verdict:** backend thiếu profile,
   quyền, driver/extra hay bất kỳ prerequisite nào kể trên thì
   ô đó là `not evaluated` — không bao giờ `refused`, ở mọi mục
   của tài liệu này. `refused` chỉ dành cho trường hợp bind bị
   từ chối trên một backend đã cấu hình đủ (ví dụ mapping lệch
   trên catalog thật, capability chỉ-đọc bị gọi ghi, hoặc phép
   đọc bị chặn fail-closed vì lý do quyền/capability của chính
   thao tác đó trên profile đã cấu hình đủ).
3. Báo cáo cho Main khi một nhiệm vụ phụ thuộc gặp
   `not evaluated`; nhiệm vụ đó dừng ở trạng thái này cho ô đó,
   các ô độc lập khác vẫn làm tiếp được.
4. Riêng trong T01: PostgreSQL và Databricks đều `not evaluated`
   cho mọi bước — §8 là rà soát khả thi để nhiệm vụ sau không
   phải đoán lại, không phải bằng chứng.

## 8. Rà soát khả thi PostgreSQL / Databricks (không cần kết nối thật)

### 8.1 PostgreSQL

Hiện có nền thật trong repo (`src/codology/adapters/postgres/`):
binding do host cấp tường minh, preflight catalog fail-closed,
`PostgresLink` khai báo tường minh cột FK phía nguồn/đích,
cardinality `one`/`many`, optional, unique target — không suy ra
từ một FK trần. Đối chiếu với fixture governed-lab:

- **Kiểu dữ liệu:** `TEXT→text|character varying`,
  `INTEGER` và mọi kiểu hệ số/temporal → `bigint` (đúng miền i64
  của cột `INTEGER` SQLite), `BOOLEAN→boolean`. `product-1/2` và
  quantity chỉ cần `TEXT`+`INTEGER`, nên vector P0 nằm trọn trong
  phần đã có pin. Rủi ro cần T02/T03 kiểm trên lab thật: driver có
  trả `bigint` thành `int` Python nguyên vẹn không (không qua
  float), `character varying` có độ dài đủ và không cắt, encoding
  UTF-8 khớp chuỗi tiếng Việt của `reason` (dù `reason` không nằm
  trong bảng).
- **FK composite:** `(tenant, warehouse_id) → warehouses(tenant,id)`
  và các FK tương tự đều biểu diễn được; preflight phải chứng minh
  khóa đích là duy nhất theo đúng bộ cột đã khai báo, và binding
  lệch (thiếu cột tenant, cột đổi tên, khóa không duy nhất) bị từ
  chối chứ không tự sửa. Tên định danh vật lý phải được quote để
  né gấp chữ thường mặc định của PostgreSQL.
- **Tenant/scope:** binding phải gắn `tenant_column`/`scope_column`
  như SQLite và tập đọc whole-set phải fail-closed khi chạm row
  ngoài scope (§6.4). Reader, writer (nếu có) và observer là ba
  role tách nhau; observer chỉ `SELECT`.
- **Pushdown:** chỉ phần lọc/join/order quan sát được trong
  SQL/plan của lệnh đã chạy mới được gọi là pushdown; lọc lại ở
  core phải ghi là xử lý ở core. Chuẩn đối chiếu này không đòi
  hỏi một mức pushdown tối thiểu; nó đòi phân loại trung thực.
- **Giới hạn đã biết:** chưa có gì trong số này được chạy trên
  lab thật trong T01 — verdict vẫn `not evaluated` đến khi
  S45-T02/T03 chứng minh trên profile được cấp.

### 8.2 Databricks (Unity Catalog + SQL warehouse)

Repo hiện **không có** code, dependency hay storage profile nào
cho Databricks (chỉ có `StorageProfile.SQLITE` và
`StorageProfile.POSTGRESQL`). Vì vậy mọi mục dưới đây là điều
kiện một profile thật phải thỏa, không phải tính năng sẵn có:

- **Nguồn:** bảng hoặc view ba phần `catalog.schema.table`;
  binding phải khai báo tường minh nguồn từng logical identity,
  không yêu cầu thêm DDL vào nguồn có sẵn của người dùng, và
  seed đối chứng nằm ngoài bind như §1.
- **Quyền:** Unity Catalog là thẩm quyền ở tầng nguồn. Profile
  công bố danh tính nào (service principal của ứng dụng hay
  user-context) phải ghi rõ; service principal là danh tính ứng
  dụng, không truyền quyền của caller và không suy ra quyền đặt
  đơn. Thiếu quyền tối thiểu để cấu hình profile là prerequisite
  còn thiếu → `not evaluated` (§7 mục 2); trên profile đã cấu
  hình đủ, thao tác bị UC chặn thì fail-closed (`refused` cho
  bind/thao tác đó), không đổi danh tính để lách, không trả
  partial row/page (§6.4). Phân biệt lỗi quyền UC với lỗi binding
  và lỗi warehouse trong hồ sơ.
- **Tenant/scope/cardinality khi FK không enforce:** Databricks
  không đảm bảo FK được thực thi như PostgreSQL, nên "có FK" không
  được dùng làm chứng minh quan hệ. Bắt buộc: observer kiểm bằng
  truy vấn đếm — mỗi product có đúng một warehouse và đúng một
  supplier trong cùng tenant/scope, không có đích trùng ngoài
  tenant, không thiếu đích. Binding thiếu khả năng chứng minh các
  điều kiện này thì ô đó là `not evaluated` (thiếu cơ chế chứng
  minh là prerequisite còn thiếu, §7 mục 2), không mặc định quan
  hệ đúng; chỉ khi profile đã cấu hình đủ mà chính bind kết luận
  không đủ bảo đảm thì bind đó mới bị `refused`.
- **Kiểu dữ liệu:** phải pin trước khi claim: `STRING` cho TEXT,
  `BIGINT` cho INTEGER và cho hệ số i64 của
  DECIMAL/MONEY/DATE/INSTANT/DURATION nếu dùng đường codec hiện
  hành. Cột `DECIMAL(p,s)`, `TIMESTAMP` độ phân giải thô, hay
  `DOUBLE` không tự động thỏa dung sai-zero ở §4 — profile nào
  dùng chúng phải chứng minh đường decode exact của riêng nó
  hoặc bị coi là `mismatch` cho các kiểu đó. Với vector P0
  (chỉ TEXT/INTEGER) rủi ro này chưa chạm, nhưng phải ghi lại
  quyết định pin trong S46-T03.
- **Pushdown:** chỉ truy vấn đã quan sát trên SQL warehouse
  (query history/plan của lệnh đã chạy) mới được phân loại;
  nhận toàn bộ tập row về core rồi lọc không được gọi là
  pushdown.
- **CLI:** lệnh đích `--profile databricks-lab` (§6.1) là mục tiêu
  của S46-T04; T01 không chứng minh nó tồn tại.

## 9. Bằng chứng chạy khô trên SQLite (revision a09c19d)

Chạy thật trên fixture governed-lab mới tạo (file scratch
`.tmp/s45t01oracle/demo.sqlite`, không phải artifact), bằng đúng
lệnh P0 của quickstart. Kết quả khớp oracle §1.1 từng field:

- `fixture` tạo file mới; observer đọc-xem-trước (sqlite3 chế độ
  read-only): hai product đúng tenant/scope/link/số như §1.1,
  `purchase_orders=0`, `request_ledger=0`.
- `read --db <file>` exit 0: `product-1 3/10`, `product-2 12/10`,
  cùng warehouse `warehouse-1` và supplier `supplier-1` đã traverse.
- `decide --db <file>` exit 0: `product-1 → 7/thiếu hàng`,
  `product-2 → 0/đã đủ`, cặp `on_hand`/`target_stock` trong từng
  proposal trùng đúng read.
- `order --db <file> --request-key s45t01-oracle-1` exit 0: JSON
  đơn quantity `7`, đúng `request_key`, đúng ba Link.
- `read-order` với đúng `id` đó exit 0 và trùng từng field
  nghiệp vụ với JSON của order.
- Chạy lại nguyên lệnh `order` (process mới) exit 0: dòng replay
  của engine, cùng `id` và cùng toàn bộ field; observer sau đó:
  đúng 1 row `purchase_orders`
  `(product-1, warehouse-1, supplier-1, 7, s45t01-oracle-1)` và
  đúng 1 ledger `COMMITTED` cho action
  `replenishment.create_purchase_order`.

Đây là một lần chạy khô của **một** vector mẫu theo yêu cầu của
T01 để chứng minh chuẩn áp được ngay lên SQLite P0. Nó không thay
các ca đối chứng V1/V2/V3 của từng profile thật.

## 10. Tiêu chí `đối chiếu đạt` cho S46 và S48

Một backend được ghi `đối chiếu đạt` cho một bước/vector khi
**tất cả** các điều kiện sau đúng cho ô đó; thiếu điều kiện nào
thì verdict là `mismatch`, `refused` hoặc `not evaluated` tương
ứng §7 — không có đạt một phần:

1. **Nguồn trước:** observer độc lập đọc trước khi adapter chạy
   và xác nhận nguồn khớp vector (tenant/scope/id, field nghiệp
   vụ, đích Link, cardinality với `one`/`many` đúng như quan hệ
   đã khai báo).
2. **Đầu ra:** output của lệnh, sau chuẩn hóa §3, bằng oracle của
   vector từng field trong bộ field khép kín; exit đúng §6.3.
3. **Không mutate trái phép:** read/decide không đổi tập row
   nguồn, số đơn, số ledger (observer sau). Với bước ghi được
   claim: order tạo đúng một đơn và một ledger; readback bằng
   order; replay không tăng số đếm.
4. **Đối chứng có tác dụng:** V1 làm đổi đúng quantity (`7→5`),
   V2 làm đổi đúng đích Link hiển thị, V3 fail-closed toàn bộ —
   trên chính profile đó, không mượn kết quả backend khác.
5. **Hồ sơ tái lập:** lệnh nguyên văn, exit, revision/candidate,
   profile đã khử bí mật, tên vật lý backend dùng, và truy vấn
   observer đều được ghi trong artifact của sprint; không chứa
   secret/token.
6. **Pushdown gắn bằng chứng:** nếu hồ sơ có claim pushdown thì
   kèm SQL/plan của lệnh đã chạy và phân loại phần còn ở core;
   không claim thì ghi rõ không yêu cầu mức pushdown nào. Thiếu
   phân loại trung thực thì claim pushdown là `mismatch`, dù số
   liệu đúng.
7. **Quyền giữ nguyên:** ca thiếu quyền đã thử trên profile đã
   cấu hình đủ cho kết quả fail-closed đúng §6.4/§8 và không lộ
   row/count/page; profile đọc không tự cấp ghi. (Thiếu quyền để
   cấu hình profile thì ô đó là `not evaluated` theo §7 mục 2 và
   điều kiện này chưa đạt.)

Áp dụng riêng theo sprint:

- **S46 (Databricks đọc):** đạt khi các điều kiện 1–7 đúng cho
  read và decide trên V0, V1, V2 (và V3 whole-set/page) bằng
  observer SQL trên warehouse thật. `order` trên Databricks
  trong S46 vẫn `not evaluated` — kết quả đọc, hay việc có thể
  `INSERT`/`MERGE`, không suy ra quyền ghi.
- **S48 (nghiệm thu ba backend):** ma trận P1 được coi là đạt
  khi từng backend bắt buộc (SQLite, PostgreSQL, Databricks)
  đạt các điều kiện trên cho bước thuộc claim của nó, trên cùng
  một candidate và cùng bộ vector: SQLite giữ lộ trình no-extra
  với write/readback/replay; các backend claim ghi phải thêm
  replay cùng target, intent mismatch, đề xuất `0` không tạo
  đơn, stale guard, mất quyền/deny và rollback đúng hợp đồng
  Action P0; backend chỉ-đọc ghi `refused` cho ghi thay vì giả
  thành công. Thiếu một backend bắt buộc ở trạng thái
  `not evaluated` thì P1 chưa đóng; trùng `id` giữa hai target
  không được dùng làm bằng chứng dedup liên DB.

## 11. Ngoài phạm vi của chuẩn này

Không mở lại P0; không quyết M4–M6; không tạo runner conformance
mới; không đưa seed/oracle vào runtime; không thay lệnh SQLite
`--db` hay harness M2/M3; không quyết định ghi cho PostgreSQL
(S47) hay Databricks (S48); không thêm ledger toàn cục hay yêu
cầu chống trùng liên DB. Mọi thay đổi selector/mapping thật thuộc
S45-T02…T04 và S46-T01…T04, phải dẫn chiếu chuẩn này và thay các
ô `not evaluated` bằng bằng chứng quan sát được.

