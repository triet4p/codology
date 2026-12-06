# Link Relationship — Direction, Cardinality, Inverse and Referential Integrity (C05)

*Đề xuất ban đầu C05; §2.8 ghi nhận kết quả binding cục bộ của S9-T10, không phải bằng chứng traversal hay RI khi đọc. Các phân biệt Static/Local vẫn áp dụng; fixture ngoài kết quả đó vẫn là đề xuất hoặc chưa được kiểm chứng.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn không được gộp

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, source hoặc kiểm tra pha Link | Đã chạy đúng trên dữ liệu |
| **Local** | Test/source cụ thể trên host + SQLite, gọi hàm trong cùng process | Đúng trên backend, tenant hay mapping khác |
| **Chưa chứng minh** | Không có bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S8/S9 | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T14-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu này tự chọn công nghệ hay ngưỡng số cho owner |

Ba nguyên tắc đọc bắt buộc:

1. **Khai báo Link không phải traversal.** `Link` là metadata M2/M1 mô tả quan hệ; pha Link chỉ kiểm target, kind và export. Không có join, không có đọc đích, không có cardinality trên dữ liệu. Traversal là hành vi runtime thuộc C06/T15, hiện bị adapter từ chối.
2. **Cardinality khai báo không phải ràng buộc dữ liệu.** `one`/`many` hiện là chuỗi hợp lệ trong declaration; không có `required`, `min`, `max` hay inverse, và không có enforcement nào trên row.
3. **Link không cấp quyền.** Export, `navigable` và khai báo cạnh đều không thay `Principal`/`ReadGrant`; mọi traversal tương lai phải kiểm policy nguồn, cạnh và đích trước khi trả row/count/cursor ([trust model §4.2](trust-model.md#42-query-và-metadata), [consumer contract §2](consumer-contract.md)).

### 1.2 Phạm vi C05 và phần giao task khác

**Trong phạm vi:** bảng source/target của các cạnh được chọn; hướng và inverse; `one`/`many`, min/max/optionality; invariant referential integrity; ai enforce ở read/write; fixture 0/1/n, missing target, duplicate to-one; race ghi/commit và quan sát không che hỏng dữ liệu; tách static linking khỏi runtime traversal.

| Concern | Chủ sở hữu | Ràng buộc từ C05 |
| --- | --- | --- |
| Visibility `internal`/`navigable`, policy traversal, page/count/cursor | C06/T15 | C05 chỉ định nghĩa cardinality/RI mà traversal phải giữ; không mở đường đọc |
| Physical mapping: FK, association table, resolver | C12/T18, [adapter contrast](adapter-contrast.md) | C05 nêu invariant, không chốt DDL hay tên bảng |
| Canonical key và phạm vi instance | C04/T11, [instance identity](instance-identity.md) | Cạnh trỏ tới instance bằng canonical key; không suy key từ link |
| `ObjectRef`, resolve/invoke và lỗi không lộ tồn tại | C07/T12, [object ref](object-ref.md) | Traversal trả handle theo cùng cửa resolve; ref không cấp quyền |
| Definition identity/version, export | C03/T10, [definition identity](definition-identity.md) | Target đã khai báo phải phân giải và export được; inverse là definition riêng |
| Thay đổi required/cardinality/inverse qua version | C11/T19 | Thêm optional/inverse là additive; siết required/unique có thể breaking dữ liệu |
| Profile backend và capability traversal | T1/T2, [profile](product-scope-profile.md) | Chưa chọn công nghệ hay backend mới trong tài liệu này |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`; không thêm primitive, join, inverse tự sinh, FK hay migration. Mọi fixture ở §4 là đặc tả.
- Không tuyên bố traversal `navigable` chạy được, cardinality được enforce, duplicate to-one bị chặn, FK tồn tại, race liên kết đã kiểm hay inverse đã có.
- Không đánh PASS cho C05/C06, F01/F03/F10, runtime, production hay release; SQLite từ chối traversal là **hồi quy an toàn**, không thay ca traversal thành công.
- Không tự duyệt `T14-D*`, không đổi status plan.

## 2. Hiện trạng: bốn lớp rời nhau

<a id="current-runtime"></a>

### 2.1 `Link` giữ target, cardinality, traversal và optionality

[`Link`](../../../src/codology/declarations/primitives.py#L219-L252) là declaration bất biến, tạo bằng `Link[target, cardinality, traversal, optionality]`; cú pháp ba trường cũ vẫn static-loadable nhưng không có optionality để bind:

| Trường | Giá trị hiện tại | Kiểm tra | Không có |
| --- | --- | --- | --- |
| `target` | `ObjectType` hoặc forward-reference string | [`_validate_target`](../../../src/codology/declarations/primitives.py#L206-L216) chỉ nhận hai dạng này; rỗng/sai kiểu → `DeclarationError` | Target đã resolve tại thời điểm khai báo |
| `cardinality` | `"one"` hoặc `"many"` | Tập `_CARDINALITIES`; giá trị khác → `DeclarationError` | Min/max ngoài optionality |
| `traversal` | `"navigable"` hoặc `"internal"` | Tập `_TRAVERSALS`; giá trị khác → `DeclarationError` | Quyền, policy hay khả năng đọc đích |
| `optionality` | `"optional"` hoặc `"required"`; `None` chỉ từ cú pháp ba trường cũ | Bốn trường kiểm tra literal; binder từ chối nếu thiếu | Enforcement nếu thiếu DDL khớp |

`ObjectType` gom link từ class body và mapping `links`, làm phẳng vào `MappingProxyType` rồi freeze ([primitives.py:158–186](../../../src/codology/declarations/primitives.py#L158-L186)). Đây là **static integrity**: tên link là duy nhất trong một class, spec không đổi sau khi tạo, nhưng không có ràng buộc nào trên dữ liệu hay giữa hai đầu của cạnh.

### 2.2 Pha Link kiểm graph tĩnh, không kiểm dữ liệu

[`linking.py`](../../../src/codology/model/linking.py#L228-L235) resolve `spec.target`, yêu cầu target là `ObjectType`, phải export được, rồi thêm reference `links.<name>`. Vì vậy pha Link bắt được:

- target không phân giải, sai kind hoặc không export (`UnresolvedReference`, `WrongKind`, `NotExported`);
- reference graph dùng cho snapshot/manifest/diagnostics.

Pha Link **không** bắt được: thiếu target row, target ngoài tenant/scope, hai target cho `one`, inverse lệch, FK trỏ sai, hay DDL thiếu cột. Đây là ranh giới quan trọng: graph tĩnh đúng không chứng minh dữ liệu đúng và không chứng minh traversal chạy được.

### 2.3 `LinkBinding` là cấu hình host, chưa nối với declaration

[`LinkBinding`](../../../src/codology/read/query.py#L142-L155) có `name`, `target: DefinitionKey`, `traversal`, `foreign_key`. Nó nằm trong `ResourceBinding.links` ([adapter.py:177–217](../../../src/codology/adapters/sqlite/provider.py#L177-L217)) và chỉ được kiểm:

- `name`/`foreign_key` là text và là SQL identifier;
- không trùng `name` trong cùng resource.

Không có kiểm tra nào cho thấy `name` tồn tại trong `ObjectType.links`, `target` khớp `Link.target`, `traversal` khớp declaration, hay `foreign_key` tồn tại trong bảng/`columns`. Test hiện tại chứng minh khoảng trống này: `PurchaseOrder` trong [`test_query.py`](../../../tests/test_query.py#L44-L49) chỉ khai `status`/`approved_amount`, nhưng binding khai hai link `budget` (internal) và `budget_view` (navigable) với FK `budget_id` ([test_query.py:104–105](../../../tests/test_query.py#L104-L105)); không lớp nào báo lệch.

`foreign_key` cũng **không được đọc ở runtime**: nó chỉ được validate như identifier lúc tạo binding. Không có join, không có inverse, không có FK check.

### 2.4 Read: traversal bị từ chối trước khi chạm đích

[`SQLiteProvider.fetch`](../../../src/codology/adapters/sqlite/provider.py#L676-L706) xử lý `request.traverse` như sau:

1. không có binding cho definition → `UnsupportedSecureQuery`;
2. traverse không có trong `binding.links` → `UnsupportedSecureQuery`;
3. link `internal` → `UnsupportedSecureQuery`;
4. link `navigable` → **luôn** `UnsupportedSecureQuery` vì chưa có pushdown đạt conformance.

Vì vậy mọi traversal đều fail closed; không có page rỗng thay thế, không có postfilter client-side. [`resolve`](../../../src/codology/adapters/sqlite/provider.py#L787-L827) cũng chỉ đọc bảng của chính definition, lọc tenant/scope/key; nó không đi qua link, không đọc `LinkBinding`, và `.fetchone()` chỉ áp cho row của chính instance.

Hệ quả trung thực: **C05 chưa có read runtime**. Các hành vi 0/1/n, missing target, duplicate to-one chỉ là tiêu chí phải chứng minh khi traversal được mở ở S9.

### 2.5 Write: chỉ UPDATE cột đã map, không có RI

Handler ghi qua `ctx.uow.register_mutation`, engine dựng `GuardedWrite` từ các cột adapter đã map ([engine.py:223–248](../../../src/codology/engine.py#L223-L248), [engine.py:714–740](../../../src/codology/engine.py#L714-L740)). Adapter chạy một câu:

```sql
UPDATE <table> SET <changes>, version = version + 1
WHERE <key> = ? AND version = ? AND <guards>
```

([`apply`](../../../src/codology/adapters/sqlite/provider.py#L289-L341)). Các điểm liên quan C05:

- Cột FK chỉ ghi được nếu host đưa nó vào `ResourceBinding.columns`; khi đó nó là scalar bình thường, không phải link có kiểm target.
- Guard gồm key, version và mọi cột scalar đang có value; thay đổi đồng thời trên **cùng row** bị `StalePlan`.
- Không có `INSERT`, `DELETE`, join hay kiểm tồn tại target trong adapter.
- DDL mẫu không khai `FOREIGN KEY`, `UNIQUE` hay association table ([database.py:17–47](../../../examples/atomic_approval/database.py#L17-L47)); `budget_id` thậm chí không tồn tại trong DDL của test query.

Vì vậy referential integrity hiện **không do framework enforce**; nếu DB có FK/unique thì host/DB enforce, nhưng repo chưa có ca nào chứng minh.

### 2.6 Concurrency và commit: đúng cho cột được guard, chưa đúng cho quan hệ

- SQLite mở `BEGIN IMMEDIATE` cho một transaction ghi ([adapter.py:606–629](../../../src/codology/adapters/sqlite/provider.py#L606-L629)); mọi write, ledger và outbox nằm trong một unit.
- Guard/version sai → `StalePlan`; `commit_guarded_writes` rollback toàn bộ rồi re-raise ([uow.py:23–79](../../../src/codology/uow.py#L23-L79)).
- Test Local: hai connection tranh một budget, đúng một commit, bên thua `StalePlan` ([test_transaction.py:404–452](../../../tests/test_transaction.py#L404-L452)); thay đổi state giữa resolve và commit bị stale ([test_invoke.py:463–485](../../../tests/test_invoke.py#L463-L485)); lỗi sau write đầu rollback sạch ([test_transaction.py:349–362](../../../tests/test_transaction.py#L349-L362)).
- Commit không rõ kết quả → `UNKNOWN`, không tuyên bố rollback hay retry mù ([engine.py:597–601](../../../src/codology/engine.py#L597-L601), [ports.py](../../../src/codology/ports.py)).

Giới hạn C05: cơ chế trên bảo vệ **giá trị cột được guard**, không bảo vệ **sự tồn tại của target**. Nếu một connection khác xoá target hoặc đổi key target, source row không đổi version, nên guarded UPDATE vẫn có thể commit một FK treo. Ngoài ra, nếu thêm FK thật, `sqlite3.IntegrityError` từ `apply` hiện không được ánh xạ: `apply` chỉ bắt `OperationalError` ([adapter.py:322–327](../../../src/codology/adapters/sqlite/provider.py#L322-L327)), còn `invoke` chỉ bắt `ValueError`/`PermissionError` cùng các lỗi engine ([engine.py:567–601](../../../src/codology/engine.py#L567-L601)). S9 phải thêm ánh xạ lỗi ràng buộc; không được coi là đã có.

### 2.7 Kết luận hiện trạng trước Link preflight

| Câu hỏi C05 | Đi quan sát được | Hệ quả |
| --- | --- | --- |
| Source/target của cạnh | `Link.target` + reference `links.<name>` | Chỉ graph tĩnh; không có row |
| Hướng | Cạnh khai trên source, trỏ target | Không có reverse; `internal`/`navigable` không phải hướng |
| Inverse | Không có trường/primitive nào | Không suy được; phải khai riêng |
| `one`/`many` | Chuỗi hợp lệ trong declaration | Không enforce max; không có min/required |
| Optionality/min/max | Không có | `one` hiện không có nghĩa "bắt buộc" |
| RI khi đọc | Traversal bị từ chối | Chưa có read runtime |
| RI khi ghi | Không kiểm target; DDL không FK | Không enforce |
| Race trên link | Guard bảo vệ cột/row, không bảo vệ target | Có thể commit dangling nếu không thêm RI |
### 2.8 Kết quả binding S9-T10

`Link` lưu optionality tường minh (`optional`/`required`) cùng cardinality. Cú pháp ba trường còn dùng được cho mô hình cũ, nhưng không bind được cạnh vì optionality vắng mặt. `bind_link_graph()` ghép mỗi `LinkBinding` khai báo vào cạnh có hướng `source → target` theo `DefinitionKey` chính xác, kèm export, visibility, cardinality, optionality và mapping; graph giữ nhiều cạnh đi ra, không dò FK và không suy inverse.

SQLite `validate_link_bindings()` preflight checks mapped columns, distinct non-null tenant/scope/key columns, the unique `(tenant, key)` identity constraint at both endpoints and the composite FK. `LinkBinding.foreign_key_side` is explicit: source-FK binds only `one` and its nullability must match optionality; target-FK binds only `many`, checks the composite FK on the target table, and checks required/optional cardinality per source during reads. Direction is never inferred from schema, and association tables are outside this profile.
Preflight cũng từ chối tenant, scope hoặc key bị trùng cột hay nullable, nên không tạo proof cho identity vật lý không phân biệt được.

Preflight chỉ chứng minh mapping/DDL, không cấp authority. `SQLiteProvider.fetch(traverse=...)` tiếp tục từ chối generic traversal; `SQLiteLinkRouteAdapter` là capability riêng cho route đã plan, bound và proven trên file hiện tại. S9-T13 chạy multi-hop bằng một câu JOIN duy nhất, kiểm tenant/scope tại từng hop và đọc trong một SQLite statement snapshot; đây không phải claim PostgreSQL hay backend khác. T10 binding evidence: [worker](../../../artifacts/sprint-9/workers/S9-T10-A2.md), [review](../../../artifacts/sprint-9/reviews/S9-T10-C1.md).

S9-T11 bổ sung `LinkRoutePlan`, một chuỗi có thứ tự gồm các cạnh đã bind và có version; plan giữ nguyên cardinality, optionality và mapping của từng `Link`. Caller phải cung cấp chính xác tuyến cùng giới hạn hop; planner từ chối gián đoạn identity/version, định nghĩa lặp/chu trình, hướng chưa bind hoặc `internal`, policy node/edge bị từ chối và capability gate không hỗ trợ toàn tuyến. Đây chỉ là plan tĩnh: không đọc row, chứng minh RI hay bổ sung traversal, discovery hoặc inverse tự sinh. Xem [`link_plan.py`](../../../src/codology/read/link_plan.py) và [`test_link_plan.py`](../../../tests/test_link_plan.py).

S9 bổ sung `execute_link_edge()` cho đúng một cạnh đã plan và đã preflight: row đích thật được phát hành qua cửa query đã authorize, với RI-1 (đúng `DefinitionKey`), RI-2/RI-3 (`one` tối đa một, optional 0..1) và RI-4 (không `.fetchone()` bỏ đích thứ hai, không biến violation thành page rỗng hay count 0). FK null optional là absence; dangling, duplicate to-one và thiếu required là corruption có thông báo tách biệt nhưng không mang key hay giá trị đích. `unique_target` tiếp tục do DDL và preflight bảo đảm; executor không suy inverse, không cascade và không thực thi nhiều hop. Xem [`link_execution.py`](../../../src/codology/adapters/sqlite/link_execution.py) và [`test_link_execution.py`](../../../tests/test_link_execution.py).

`execute_link_route()` nhận một `LinkRoutePlan` cùng grant/policy riêng cho mọi definition; caller không lặp `query()` theo cạnh. SQLite nối chỉ các bảng/cột trong route đã chọn, không nạp graph để hậu lọc; source-FK `one` và target-FK `many` cho phép fan-out rồi fan-in. Các nhánh đến cùng `(DefinitionKey, tenant, key)` được hợp thành một target object; optional không có cạnh bỏ nhánh, còn dangling hoặc required-missing làm hỏng toàn kết quả.

`discover_link_route()` (S9-T15) tìm tuyến từ exact source/target version sau khi T11 chốt plan tường minh và T13 chốt execution có giới hạn. Engine chỉ xét cạnh có hướng đã bind, export, `navigable`; nhánh ẩn, bị từ chối hoặc không hỗ trợ không gây nhập nhằng. Chỉ một path được phép mới trả `LinkRoutePlan`; caller phải chọn tường minh nếu có nhiều path. Search có giới hạn riêng do caller cấp, không đọc dữ liệu hay lộ ứng viên; executor vẫn kiểm lại authority và capability hiện hành. Xem [Link visibility §S9 route discovery](link-visibility-traversal.md#s9-route-discovery-by-exact-endpoints).

S13 connects explicit selection and automatic discovery to `plan_link_route()` and the same governed route executor/adapter. A host-issued handle retains its exact route; direct resolve replans and re-executes that route under current node/edge authority, policies and capability before the provider's exact-row read, so a route denial cannot be bypassed through a ref. `query_link_route()` counts filtered distinct target identities before paging and binds its cursor to the route, live policy, mapping and query shape; page requests reauthorize, without claiming a cross-request database snapshot.

## 3. Đề xuất semantics cho C05

<a id="proposed-semantics"></a>

### 3.1 Hướng, inverse và quyền sở hữu

1. **Cạnh có hướng.** Link được khai trên source `ObjectType` và trỏ tới target; `navigable`/`internal` là visibility của cạnh, không phải hướng ngược. Một cạnh chỉ khai một phía không tạo khả năng đi ngược.
2. **Inverse là definition riêng, không tự sinh.** Đề xuất P0: muốn đi ngược phải khai một `Link` trên target trỏ lại source, do module sở hữu target khai và export. Không thêm cạnh ẩn, không sinh tên từ tên class/bảng.
3. **Hai phía có thể lệch có chủ đích.** Inverse không bắt buộc cho mọi cạnh; nếu không khai, truy vấn từ target là `UnsupportedSecureQuery`, **không** trả tập rỗng. Nếu khai, cả hai cạnh phải nhất quán theo invariant §3.4.
4. **Quyền sở hữu.** Source module sở hữu cạnh forward; target module sở hữu cạnh inverse. Export target là điều kiện static; policy đọc target vẫn do grant quyết định (T15).
5. **Cardinality của inverse không suy từ một phía.** `one` chỉ nói mỗi source có tối đa một target; nó không nói mỗi target có bao nhiêu source. `one` đối `one` mới là one-to-one, và chỉ khi cả hai phía cùng khai `one` cùng uniqueness tương ứng; `one` đối `many` là many-to-one. Min của inverse càng không suy được: mỗi order có một budget không có nghĩa mỗi budget phải có ít nhất một order.

### 3.2 Các cạnh được chọn

<a id="selected-edges"></a>

Chọn một cạnh thật trong repo và một inverse đề xuất; các cạnh minh hoạ khác không được chọn để tránh tuyên bố quá mức.

| ID | Source | Target | Hướng | Inverse | Cardinality / min-max | Traversal | Mapping đề xuất | Bằng chứng / trạng thái |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | `procurement.purchase_order` | `finance.budget` | forward | E2 (đề xuất) | `one`, **0..1** optional | `navigable` | FK phía source `purchase_orders.budget_id` | **Static**: [`procurement.py:36`](../../../examples/procurement_finance/procurement.py#L36), [`runtime.py:26`](../../../examples/procurement_finance/runtime.py#L26); binding test dùng `budget_id` ([test_query.py:104–105](../../../tests/test_query.py#L104-L105)); chưa có DDL/FK thật |
| E2 | `finance.budget` | `procurement.purchase_order` | inverse | E1 | `many`, **0..n**, không max | `navigable` (đề xuất) | Cùng FK `purchase_orders.budget_id`, đọc theo target | **Đề xuất**: không có declaration nào trong repo; cần owner chốt inverse model |

Cạnh được xem nhưng **không chọn**:

| Cạnh minh hoạ | Lý do không chọn |
| --- | --- |
| `PurchaseOrder.lines` → `PurchaseOrderLine` (`many`, navigable) trong [developer contract §2.2](developer-contract.md#22-objecttype-value-link) | Target không có declaration trong repo; không có bằng chứng static/local. Chỉ dùng làm ví dụ minh hoạ, không tính là fixture |
| `PurchaseOrder.approval_note` → `ApprovalNote` (`many`, internal) trong cùng contract | `internal` thuộc C06/T15; không phải cạnh runtime P0 và không có declaration |
| `PurchaseOrder.budget_view` trong binding test | Binding không có declaration tương ứng; là ca lệch cần bị từ chối, không phải cạnh được chọn |

### 3.3 `one`/`many`, min/max và optionality

| Khai báo | Max | Min | Optionality | Hành vi dữ liệu phải có |
| --- | --- | --- | --- | --- |
| `one` + `optional` | 1 target / source | 0 | Optional 0..1 | FK nullable; 0 → absent, 1 → đúng target, ≥2 → violation |
| `one` + `required` | 1 | 1 | Required 1..1 | FK `NOT NULL`; 0 → violation, 1 → đúng target, ≥2 → violation |
| `many` + `optional` | không giới hạn | 0 | Optional 0..n | Mapping FK phía nguồn hiện từ chối cardinality này |
| `many` + `required` | không giới hạn | 1 | Required 1..n | Mapping FK phía nguồn hiện từ chối cardinality này |

Quy tắc:

- **`one` không đồng nghĩa required.** Đây là sửa hiểu nhầm quan trọng: `one` hiện chỉ là max 1. Không được viết "mỗi order phải có budget" nếu chưa có `required` và dữ liệu chứng minh.
- **`many` không đồng nghĩa "ít nhất một".** Budget có 0 order là hợp lệ theo E2.
- **Optionality phải khai tường minh để bind.** `one` không đồng nghĩa required và `many` không đồng nghĩa optional; `min`/`max` ngoài `optional`/`required` vẫn chưa có trong API. FK phía nguồn hiện chỉ chứng minh cardinality `one`.
- **One-to-one cần cả hai phía `one` và uniqueness phía target.** Một `one` duy nhất chỉ là many-to-one.
- **Min của inverse độc lập.** Ví dụ nếu E1 là 1..1, E2 vẫn có thể 0..n; chỉ max suy được (`one` ↔ `many`), min thì không.

### 3.4 Invariant referential integrity

<a id="ri-invariants"></a>

Cho một cạnh E từ source S tới target T, với grant hiện hành:

| ID | Invariant | Phạm vi |
| --- | --- | --- |
| **RI-1 — Target tồn tại và đúng loại** | Mọi target được trả cho E phải resolve được thành row của đúng `DefinitionKey` (`identity` + `version`), dưới cùng tenant/scope policy; không trả row của type/version khác | Read + write |
| **RI-2 — Cardinality tối đa** | Với `one`: tối đa một target cho mỗi source. Với `many`: tập target không vượt `max` nếu có khai báo | Read + write |
| **RI-3 — Cardinality tối thiểu / optionality** | Với `required`/`min > 0`: phải có ít nhất min target. Với optional: 0 target là hợp lệ và phải quan sát như absent, không phải lỗi | Read + write |
| **RI-4 — Không chọn row tùy tiện** | Khi dữ liệu vi phạm RI-2/RI-3, không được trả row đầu tiên, không được lấy `.fetchone()` rồi bỏ qua row thứ hai, không được biến vi phạm thành page rỗng hay count 0 | Read |
| **RI-5 — Inverse nhất quán** | Nếu E và E′ là inverse của nhau, `t ∈ E(s)` khi và chỉ khi `s ∈ E′(t)`; không có cạnh một phía, không duplicate logic | Read + write |
| **RI-6 — Write nguyên tử** | Mọi thay đổi ảnh hưởng E (set/clear FK, tạo/xoá target, đổi key) phải để RI-1..RI-5 đúng tại thời điểm commit; vi phạm thì rollback toàn bộ unit, không ledger/outbox, không `COMMITTED` | Write + commit |

RI-1..RI-6 là hợp đồng **logic**. Cách map vật lý (FK, association table, resolver) do C12/T18 chốt; T14 chỉ nói kết quả phải quan sát được.

### 3.5 Ai enforce ở read/write

<a id="enforcement"></a>

| Lớp | Read | Write | Trạng thái |
| --- | --- | --- | --- |
| Declaration (`Link`) | Không; chỉ target/cardinality/traversal | Không | Static |
| Pha Link | Target kind/export/reference graph | Không | Static; không phải RI |
| Snapshot/manifest | Pin identity/version | Không | Static; không phải dữ liệu |
| `ResourceBinding`/`LinkBinding` | Đề xuất: bind phải đối chiếu `name`/`target`/`traversal` với declaration, và `foreign_key` với `columns`/DDL | Map FK column; đề xuất cùng đối chiếu | Hiện chỉ syntax/duplicate name; **gap** |
| Engine query/authorize | Grant, predicate, page/count | Không | Local; không biết link |
| Adapter read | Hiện từ chối mọi traverse; S9 phải kiểm policy + RI-1..RI-4 | Không | Refusal Local; traversal **chưa chứng minh** |
| Handler/`register_mutation` | Không | Chỉ cột đã map; guard scalar/version | Local; không biết target |
| Adapter write | Không | Guarded UPDATE; **không** FK/unique hiện tại | Local; **không RI** |
| DB/host | FK/unique nếu có; tenant/scope row | FK/unique/delete lifecycle; seed | Chỉ enforcer thật nếu host khai; repo chưa có |
| Engine commit | Không | Rollback/`StalePlan`/`UNKNOWN`; cần ánh xạ constraint error | Local; **chưa có nhánh `IntegrityError`** |
| Consumer | Không traverse raw; không tự sửa | Không | Contract |

**Đề xuất trách nhiệm:**

- **Read:** provider chịu RI-1..RI-4 trong cùng cửa policy; engine không postfilter và không "đoán" target. Với `one`, provider phải phát hiện >1 target (ví dụ giới hạn 2 row hoặc count) trước khi trả; với `many`, page/count phải nhất quán trong giới hạn isolation đã công bố.
- **Write:** DB constraint (FK, unique) là lớp ưu tiên khi backend hỗ trợ; nếu không, provider/engine phải kiểm trong **cùng transaction** với write và rollback khi vi phạm. Không kiểm trước transaction rồi commit sau.
- **Commit:** lỗi ràng buộc phải được ánh xạ thành mã ổn định (`StalePlan`, `DENIED` có kiểm soát, hoặc lỗi integrity riêng do owner chốt) và không được rò dữ liệu target. Commit mơ hồ → `UNKNOWN` + reconcile, không tuyên bố thành công.
- **Host:** sở hữu DDL/constraint, delete/retention và seed. Framework không tự xoá cascade hay "sửa" dữ liệu hỏng.

### 3.6 Không che dữ liệu hỏng

Các hành vi bị cấm, kể cả khi tiện:

- trả target đầu tiên khi `one` có hai target;
- trả `None`/tập rỗng cho FK không null trỏ target không tồn tại và gọi đó là "không có link";
- trả count/page đã lọc bỏ row lỗi mà không nêu violation;
- đổi `one` thành `many` hoặc ngược lại để tránh lỗi;
- coi lỗi constraint là `COMMITTED` hoặc retry mù sau commit mơ hồ;
- dùng `navigable` để bỏ qua grant target.

Khi có violation, kết quả phải nói **loại vi phạm** (cardinality, missing required, duplicate, inverse mismatch) ở mức không vượt quyền của caller; không kèm field/row/count của target ngoài grant.

### 3.7 Quy tắc C05 đề xuất

| ID | Quy tắc | Enforce đề xuất |
| --- | --- | --- |
| C05-R1 | Mỗi Link có source, target, hướng; target phải là `ObjectType` đã resolve và export | Static: Link |
| C05-R2 | `one` = tối đa 1; optional mặc định 0..1; required/min/max phải khai tường minh | Declaration + provider |
| C05-R3 | `many` = 0..n mặc định; chỉ chặn khi max/min được khai và dữ liệu vượt | Declaration + provider |
| C05-R4 | Inverse là cạnh khai riêng trên target, cùng owner/export; không tự sinh, không suy min | Static + owner |
| C05-R5 | Binding phải khớp declaration (name/target/traversal) và FK phải có trong mapping/DDL | Binding/conformance |
| C05-R6 | Read phải giữ RI-1..RI-4; không trả row đầu tiên, không page rỗng thay violation | Provider S9 |
| C05-R7 | Write phải giữ RI-1..RI-6 trong cùng transaction; constraint/guard thắng, rollback toàn bộ | Provider + engine |
| C05-R8 | Constraint failure có mã ổn định, rollback, không ledger/outbox; commit mơ hồ là `UNKNOWN` | Engine + provider |
| C05-R9 | Không dùng static link, export hay `navigable` làm bằng chứng authorization hay traversal thành công | Engine + host |
| C05-R10 | Thay required/inverse/unique/cardinality là thay đổi contract; phân loại compat ở C11/T19 | Owner + evolution |

## 4. Fixture C05

<a id="fixtures"></a>

Thiết lập chung (đề xuất S8/S9): declaration Procurement/Finance hiện có; E1 optional `one`; bảng `purchase_orders` có `budget_id TEXT NULL` và `budgets`; grant đọc cả hai definition cho tenant/scope; mọi quan sát state qua connection độc lập. **Không fixture nào ở đây được chạy trong Sprint 7.**

### 4.1 F-C05-ZERO — 0 target

| Biến thể | Dựng | Kết quả mong đợi | Trạng thái |
| --- | --- | --- | --- |
| Optional `one` | `PO-1.budget_id = NULL`; traversal E1 | Absent/`None`; không lỗi, không target giả, không count target | **Đề xuất** S9; hiện traversal bị từ chối toàn bộ |
| Required `one` (nếu owner chọn) | `PO-1.budget_id = NULL`; E1 required | Integrity violation có kiểu; không trả page rỗng; state không đổi | **Đề xuất** phụ thuộc `T14-D1` |
| `many` | Budget không có order nào; traversal E2 | Tập rỗng, count 0; phân biệt với "inverse chưa khai" (phải là unsupported, không phải rỗng) | **Đề xuất** S9 |
| FK null vs missing | `budget_id IS NULL` so với `budget_id='B-X'` không tồn tại | Null là hợp lệ optional; giá trị không tồn tại là violation RI-1 | **Đề xuất** S9 |

### 4.2 F-C05-ONE — đúng 1 target

| Bước | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| `PO-1.budget_id = B-1`, B-1 tồn tại cùng tenant/scope; query/traversal E1 | Trả đúng một handle/row của `finance.budget`; definition đúng version; target nằm trong grant | **Đề xuất** S9; **Local** cho resolve độc lập của chính instance ([test_invoke.py](../../../tests/test_invoke.py)) |
| Target ngoài scope | Không trả target; không xác nhận target tồn tại ở scope khác; lỗi/absent theo policy T15 | **Đề xuất** |
| E1 `one`, E2 `many` (many-to-one) | Hợp lệ: một budget có nhiều order; E1 vẫn tối đa một budget cho mỗi order | **Đề xuất**, `T14-D2` |
| Cả hai phía `one` (one-to-one nếu chọn) | Hai source cùng trỏ một target là violation uniqueness; commit/read phải chặn, không chọn một | **Đề xuất**, `T14-D2/D4` |

### 4.3 F-C05-N — nhiều target

| Biến thể | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| E2 có 3 order cùng budget | Trả đủ 3 (không trùng lặp), thứ tự xác định, count khớp tập đã lọc policy | **Đề xuất** S9 |
| Page limit 2 | Page 1 có 2, cursor/next page có 1; count (nếu yêu cầu) trên cùng tập policy; không lộ row ngoài grant | **Đề xuất**; cursor hiện có cho query thường, chưa cho link |
| Max khai báo nhỏ hơn n | Integrity violation tại read; không cắt bớt để vừa max | **Đề xuất**, `T14-D1` |
| Duplicate identical target row | Không tạo hai logical edge/count 2; mapping phải dedupe xác định hoặc reject là duplicate | **Đề xuất**, `T14-D5` |

### 4.4 F-C05-MISSING — thiếu target

| Biến thể | Dựng | Kết quả mong đợi | Trạng thái |
| --- | --- | --- | --- |
| Dangling FK | `budget_id = 'B-DELETED'`; không có row B-DELETED | Integrity violation RI-1; không trả `None` như optional, không trả target giả; không sửa dữ liệu | **Đề xuất** S9 |
| Target bị xoá sau khi đọc source | Source row còn, target biến mất | Read fail closed; write liên quan phải fail tại commit, không commit dangling | **Đề xuất** S9 |
| Target ngoài tenant/scope | Target tồn tại nhưng ngoài grant | Không trả target; không xác nhận tồn tại; phân biệt với dangling ở mức policy cho phép, không rò metadata | **Đề xuất** T15 |
| Inverse thiếu nhưng forward có | E1 có target nhưng E2 không trả source | Inverse mismatch RI-5; không tự thêm cạnh ảo | **Đề xuất**, `T14-D2` |

### 4.5 F-C05-DUP-TO-ONE — duplicate to-one

**Dựng:** E1 khai `one` nhưng mapping/association trả hai target khác nhau cho cùng `PO-1` (ví dụ join qua bảng phụ có hai dòng `B-1`, `B-2`; hoặc view trả lặp).

| Kết quả mong đợi | Trạng thái |
| --- | --- |
| Integrity violation RI-2; **không** trả `B-1`, không `.fetchone()` bỏ `B-2`, không chọn theo thứ tự DB | **Đề xuất** S9; đây là ca bắt buộc, không thay bằng "chọn một row" |
| Không trả count 2 như thể `one` có hai giá trị hợp lệ; lỗi có kiểu, không lộ field target ngoài grant | **Đề xuất** |
| Nếu dữ liệu hỏng đã tồn tại, read phát hiện thay vì im lặng; write sau đó không "sửa" bằng cách ghi đè target đầu | **Đề xuất** |
| Ghi mới tạo target thứ hai cho cùng source khi `one` | Commit bị chặn (unique/guard trong transaction), rollback, không ledger | **Đề xuất** S9; chưa có mapping unique |

### 4.6 F-C05-INVERSE — nhất quán hai phía

**Điều kiện:** cả E1 và E2 được khai và export. Nếu chỉ E1 tồn tại, traversal E2 là `UnsupportedSecureQuery`, không phải tập rỗng.

| Ca | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| `PO-1 ∈ E2(B-1)` | `B-1 ∈ E1(PO-1)`; cùng target definition/version, cùng policy | **Đề xuất** S9 |
| Gỡ E1 khỏi `PO-1` | E2 không còn `PO-1`; cả hai phía đổi trong một transaction | **Đề xuất** S9 |
| E2 trả source nhưng E1 không trả target | RI-5 violation; không che bằng cách lọc im lặng | **Đề xuất** |
| E2 chưa khai | Traversal từ budget bị từ chối; không giả là "0 order" | **Static/Local** theo refusal hiện tại |

### 4.7 F-C05-RACE — write/commit tranh chấp

<a id="race"></a>

Các ca dưới dùng **cùng khả năng ghi hiện có** (một transaction SQLite, guarded write) nhưng thêm điều kiện target bị thay đổi bởi connection độc lập. Chúng là đặc tả S8/S9; **chưa ca nào chạy cho link**.

| ID | Dựng | Kết quả mong đợi | Bằng chứng hiện trạng |
| --- | --- | --- | --- |
| **F-C05-RACE-FK** | W đọc `PO-1` (budget B-1), chuẩn bị set `budget_id = B-2`; giữa read và commit, connection khác xoá B-2 (hoặc đổi key) | Commit fail toàn bộ (FK/guard existence); `PO-1` giữ B-1; không ledger/outbox; không `COMMITTED`; đọc độc lập không thấy dangling | **Chưa chứng minh**; hiện không FK/guard target → có thể commit dangling. Đây là gap trung tâm |
| **F-C05-RACE-UNIQUE** | Hai writer cùng tạo cạnh target-side cho cùng một target dưới ràng buộc one-to-one (nếu chọn) | Đúng một commit; bên thua integrity/`StalePlan`; không overwrite; state có đúng một cạnh | **Chưa chứng minh**; không có unique mapping cho link |
| **F-C05-RACE-COLUMN** | Hai writer cùng set `PO-1.budget_id` từ cùng version | Đúng một commit; bên thua `StalePlan`; version +1 một lần; state đọc lại khớp bên thắng | **Local analog**: cơ chế guard/version được kiểm trên cột thường ([test_transaction.py:404–452](../../../tests/test_transaction.py#L404-L452)); chưa chạy với cột FK |
| **F-C05-RACE-COMMIT-UNKNOWN** | Commit ném lỗi không xác định sau khi write đã apply | `UNKNOWN` + reconcile; không tuyên bố rollback/committed; không retry mù; state được kiểm bằng kết nối độc lập | **Local** cho envelope ([engine.py:597–601](../../../src/codology/engine.py#L597-L601)); chưa cho RI |
| **F-C05-RACE-PREEXISTING** | Dữ liệu đã có dangling/duplicate trước khi chạy | Read/write phát hiện violation; không "chuẩn hoá" thành optional/empty; báo cáo để host sửa, không tự xoá | **Đề xuất** |

**Điều kiện không được nới:** không dùng `BEGIN IMMEDIATE` hay khóa writer làm bằng chứng RI. Khóa chỉ tuần tự hoá writer trên cùng file; target có thể bị host/connection khác sửa ngoài transaction, và backend khác có isolation khác. RI phải dựa trên constraint/guard trong transaction, không dựa vào may mắn thời điểm.

### 4.8 F-C05-NO-CONCEAL — quan sát không che hỏng

| Quan sát | Kết quả đúng | Kết quả sai bị cấm |
| --- | --- | --- |
| `one` có 2 target | Lỗi cardinality; không row | Trả target đầu tiên hoặc count 1 |
| FK non-null không có target | Lỗi RI-1 | `None`/page rỗng như optional |
| Target ngoài grant | Không target, không xác nhận tồn tại | Empty page kèm metadata/count của target |
| Write vi phạm | Rollback; state như trước; không ledger/outbox | `COMMITTED` với state nửa vời |
| Commit mơ hồ | `UNKNOWN`; reconcile | Báo rollback hoặc retry mù |
| Dữ liệu hỏng có sẵn | Violation được báo khi chạm | Im lặng lọc bỏ hoặc tự sửa |

### 4.9 S12-T06 — representative fixture and proof boundary

The product scenario remains the governed Procurement → Finance workflow: an authorized consumer finds a `PurchaseOrder`, follows its declared budget relationship when present, and invokes the Finance-owned action under current grants; relationship integrity does not replace Action authorization, atomic writes, or the Finance reservation invariant. The shipped `PurchaseOrder.budget` declaration is optional `one` (`examples/procurement_finance/procurement.py:27-37`, `runtime.py:20-48`). There is no declared inverse on `Budget`. The T06 conformance fixture makes the same optional source-FK shape concrete (`conformance/links.py:41-75,155-175`); a separate synthetic `LedgerAccount`/`BillingProfile` fixture exercises unique-target one-to-one and is not a new product relationship (`conformance/links.py:77-153,177-196`).

| Fixture / setup | Declared direction, bounds and physical proof | Expected public outcome | Independent observer / lane | Evidence status |
| --- | --- | --- | --- | --- |
| **E1 absent**: `PO-2.budget_id = NULL` | `PurchaseOrder → Budget`, source-FK `one`, optional, **0..1**; source reference column nullable; composite `(tenant, budget_id) → (tenant, id)` FK | A governed edge read yields `present = false` and no target; valid absence is not a dangling-reference error. | `LinkObserver` on a fresh SQLite connection; local `tests/test_link_execution.py::test_optional_null_reference_is_absence_not_a_failure` | **Local** |
| **E1 present**: `PO-1.budget_id = B-1`, both rows same tenant/scope | Same explicit source-FK proof; no inverse implied | Return exactly the authorized `finance.budget` target/ref; read does not mutate business rows or write a ledger entry. | Fresh `LinkObserver`; local `test_governed_edge_returns_the_real_target_and_leaves_state_unchanged` | **Local** |
| **Dangling / cross-tenant**: tamper `PO-1.budget_id` to nonexistent `B-MISSING` or other tenant's `B-9` with FK checks disabled for setup | Non-null reference is not optional absence; tenant is included in FK and in route join | Refuse as corrupt/inaccessible without target key, tenant, or target fields in the error; do not repair or silently return empty. | Fresh `LinkObserver` confirms stored source remains tampered and target rows unchanged; local `test_dangling_reference_is_corruption_without_target_details` and `test_target_only_in_another_tenant_is_not_visible_or_disclosed` | **Local**, setup intentionally bypasses FK to model legacy corruption |
| **Duplicate to-one**: violate tenant/key uniqueness in fixture data so the reference resolves to duplicate target rows | E1 max is one; `(tenant,key)` must be unique; duplicate is data corruption, not a choice rule | Refuse; never select first row, reduce count, or return empty. | Fresh SQLite observer plus `LinkStateCorruption`; local `test_duplicate_target_for_one_is_not_masked_by_first_row` | **Local** |
| **Unique-target one-to-one**: `AC-1.profile_id = BP-1`; attempt `AC-2.profile_id = BP-1` | Synthetic conformance-only `LedgerAccount → BillingProfile`, source-FK `one`, optional **0..1**, with unique `(tenant, profile_id)`; unique target proof is explicit | First edge can resolve; second assignment fails constraint and guarded commit, without overwriting the first relation. | `LinkObserver` and `ConstraintViolation`; local `test_one_to_one_mapping_executes_its_unique_target`; SQLite preflight in `validate_link_bindings` | **Local**, not a Procurement/Finance product declaration |
| **Required one null**: declare required and attempt a null reference (or present legacy data after proof) | Source-FK `one`, required **1..1**; host DDL column `NOT NULL` is required for SQLite preflight; query-time guard still detects stored null if constraints were bypassed | Preflight refuses nullable DDL; runtime treats a missing required target as corruption, not absent. | Preflight refusal in `tests/test_link_graph.py::test_sqlite_preflight_refuses_weak_link_schema`; source/runtime rule in `link_execution.py:369-373` and `sqlite_link_adapter.py:346-357` | **Local** for preflight and source behavior; no dedicated required-null execution fixture |
| **Required many**: source row has no referencing target rows | Target-FK `many`, required **1..n**; a non-null FK on every target row proves each target points to a source, **not** that every source has a target | Never certify this minimum from DDL alone. A route that can observe each relevant source must detect missing target and refuse as corruption; any binding/runtime unable to prove/check that condition must refuse required-many rather than weaken it to optional. | Candidate oracle: seed one source with no child, run the governed route, independently verify rows unchanged. Current SQLite route checks a missing target for required edges (`sqlite_link_adapter.py:341-357`), but no focused required-many test currently proves this case. | **Static/source only** for this exact scenario; not a runtime-test claim |
| **Legacy unbound / inverse absent**: retain three-field legacy `Link`, or add a physical FK without a matching declaration+binding | Legacy declaration has no optionality; FK alone is not an edge. The present E1 has no E2 inverse declaration | Binding refuses legacy optionality omission; an extra DDL FK does not add a graph edge. Traversal of undeclared reverse direction is refused, not an empty result or inferred relation. | `tests/test_link_graph.py::test_link_legacy_syntax_remains_static_but_cannot_bind_implicit_optionality`, `test_schema_foreign_key_does_not_create_an_undeclared_edge`, and `test_foreign_key_does_not_create_an_undeclared_inverse` | **Local** |
| **Delete target / race**: purge or change a referenced target while a writer changes the source reference | Relationship integrity must hold at transaction commit; retirement/purge policy is host-owned and explicit | No implicit cascade, nulling, retargeting, or framework repair. A constraint/guard failure rolls back the complete unit; a pre-transaction check is insufficient. | Independent observer checks source, target, ledger and outbox after refusal; provider-specific enforcement is an unimplemented oracle, not gated on a mandatory PostgreSQL lane. |

**DDL and execution are separate proofs.** SQLite conformance preflight matches an explicitly declared edge to exact endpoint versions, mapped columns, composite tenant FK, endpoint `(tenant,key)` uniqueness, and source-FK nullability for optional/required (`conformance/links.py:406-548`). Its validation path does not inspect rows for dangling references or prove that every source has a target for required-many. The sealed SQLite mapping proof is bound to that database and its mapped-table DDL; it is not authority or traversal (`src/codology/adapters/sqlite/link_execution.py:244-286`). At read time the governed edge executor distinguishes a null optional reference from non-null missing/unauthorized target and checks `one` without `.fetchone()` truncation (`src/codology/adapters/sqlite/link_execution.py:319-412`); the route executor performs one bounded statement and detects required-edge absence (`src/codology/adapters/sqlite/link_routes.py:231-384`). Neither read path turns a declaration or preflight into a write-time RI guarantee.

For writes, current SQLite guarded mutations protect mapped source-row values/revision, not existence of a separately mutable target; only a real FK/unique constraint or an equivalent check held in the same write transaction can protect the relationship through commit. An outside-transaction existence probe is race-prone. The S12-T06 design target is a constraint/transaction refusal with full rollback and observer-confirmed unchanged business/ledger/outbox state; this behavior is not established by the read conformance cases. PostgreSQL's **candidate** binding separately checks the host-declared FK columns, tenant columns, nullability, cardinality side and uniqueness in live-catalog preflight (`src/codology/postgres_binding.py:444-503`, `docs/dev/postgres-product-adapter.md:57-91`); it does not infer an edge from arbitrary catalog DDL, run a global required-many row proof, or make that candidate a product-support claim. Its transaction contract applies to writes it actually enlists, not automatically to a link update/delete it does not implement.

**Physical alternatives.** Each used Link explicitly declares its direction and cardinality/optionality; a physical FK alone does not create an ontology edge. A reverse relation is a separately declared Link and binding, never synthesized from the forward Link, FK, inheritance, or naming convention. Association semantics are explicit when a workload needs independent edge identity/attributes or a true many-to-many relation; the selected representation must include its own endpoint, duplicate, tenant and lifecycle proof. Exact declaration/binding API and association mapping are not yet implemented. A resolver/computed relation requires a separate bounded, authorized contract; none is inferred.

**Owner-approved semantics and open per-Link choices.** The owner selected explicit Link direction/cardinality, reverse declaration, and association semantics when needed, plus explicit host-owned retirement/purge with no implicit cascade. Per-relationship cardinality/optionality and whether a particular domain needs an association remain declared workload inputs; no universal required-many or mandatory association is imposed. The product PurchaseOrder → Budget fixture remains optional `one` as observed; that fixture is not the universal relationship rule.

**T06 trace:** the target cases above specify setup, public allow/refusal, independent observer and intended lane. Existing `Local` tests are evidence for only their named behaviors. The owner-approved design semantics do not create a runtime/production PASS; current tests, exact mapping and future observer oracles remain separately labeled. Focused interpretation and exact candidate hashes are recorded in [S12-T06 evidence](../../../artifacts/sprint-12/tasks/S12-T06.md).

**T06 trace:** the target cases above specify setup, public allow/refusal, independent observer and intended lane. Existing `Local` tests are evidence for only their named behaviors. Candidate design expectations, source inspection and future observer oracles remain separately labeled; no runtime/production PASS or owner approval is asserted. Focused interpretation and exact candidate hashes are recorded in [S12-T06 evidence](../../../artifacts/sprint-12/tasks/S12-T06.md).

## 5. Quyết định owner cần chốt

<a id="owner-decisions"></a>

The S7 owner-decision inventory below is historical; read its rows as unresolved API, per-relation and enforcement details where they do not conflict with the owner-approved S12 semantics in §4.9 and the [decision log](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts). No runtime behavior is implied.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T14-D1 | Optionality/min/max of `one`/`many` | Every used Link declares its cardinality/optionality explicitly; actual per-relation bounds remain in its contract | Exact author syntax and any broader min/max model | `one` automatically means optional |
| T14-D2 | Inverse model | A needed reverse is a separately declared Link on the other definition; no implicit inverse | Exact syntax/version and reverse binding | Infer an inverse from a Link, FK or name |
| T14-D3 | Mapping for each cardinality | A needed association relationship is modeled explicitly; the selected physical mapping needs endpoint/duplicate/tenant/lifecycle proof | Exact FK/association mapping and runtime support | Treat an FK as an ontology edge or assume association support |
| T14-D4 | RI enforcement for writes | Integrity must hold through commit; no check-then-commit outside the transaction | DB constraint versus an equivalent same-transaction guard per provider | `BEGIN IMMEDIATE` alone proves RI |
| T14-D5 | Duplicate/association-row semantics | Each logical relationship has explicit cardinality and duplicate behavior | Exact duplicate handling for each selected representation | Pick a row to conceal a violation |
| T14-D6 | Error code and redaction for violations | Whole-operation refusal must not leak target identity | Stable public error names/version remain unselected | Current messages prove complete redaction |
| T14-D7 | Target retirement/purge and dangling refs | Retirement and purge are distinct, explicit host-owned operations; no implicit cascade or repair | Exact lifecycle and retention timing; no fixed window is selected | Framework silently deletes, nulls or repairs related data |

The remaining T1-D*, T3-D*, T4-D5 and task-specific mapping/traversal/evolution implementation details remain with their owners; the S12 owner decision does not replace their runtime evidence or define a universal physical mapping.

## 6. Tự đối chiếu, non-claims và liên kết

<a id="traceability"></a>

| Tiêu chí C05 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Bảng source/target, hướng/inverse | §3.1–3.2 (E1/E2), bảng cạnh không chọn | Static cho E1; E2 là đề xuất |
| `one`/`many`, min/max/optionality | §3.3, C05-R2/R3 | Static syntax; semantics đề xuất |
| Invariant referential integrity và ai enforce | §3.4 RI-1..RI-6, §3.5 | Đề xuất; hiện không enforce |
| Fixture 0/1/n | F-C05-ZERO/ONE/N | Đặc tả S9 |
| Missing target | F-C05-MISSING | Đặc tả S9 |
| Duplicate to-one | F-C05-DUP-TO-ONE | Đặc tả S9; không chọn row |
| Write capability + race/commit | F-C05-RACE-FK/UNIQUE/COLUMN/UNKNOWN | Local analog cho guard; **link RI chưa chứng minh** |
| Không che hỏng dữ liệu | §3.6, F-C05-NO-CONCEAL | Đề xuất + gap `IntegrityError` |
| Không gộp static link với runtime traversal | §1.1, §2.2–2.4, §2.7, C05-R9 | Tuân thủ; traversal hiện bị từ chối |

**Non-claims cuối:**

 - No `LinkBinding`/DDL/FK, traversal `navigable`, inverse E2 or generalized min/max enforcement is established in this snapshot; these are runtime gaps, not unapproved design semantics.
- Không tuyên bố race link đã kiểm, constraint error đã ánh xạ, hay dữ liệu hỏng được phát hiện tự động.
 - Do not claim relationship race enforcement, constraint error mapping, automatic corruption detection, or implementation of the owner-approved Link semantics.

**Liên kết:** [Object model](object-model.md) · [Instance identity](instance-identity.md) · [ObjectRef](object-ref.md) · [Property/metadata](property-metadata-model.md) · [Adapter contrast](adapter-contrast.md) · [Trust model](trust-model.md) · [Developer contract §2.2](developer-contract.md#22-objecttype-value-link) · [Meta-model §22](../05-ontology-meta-model.md#sec-22) · [Source §22](../../research/init.md#L1959-L2005) · [Product readiness C05](../../product-readiness.md#ma-tran-core-ontology) · Worker record: [C05](../../../artifacts/sprint-7/s7-t14-worker.md)
