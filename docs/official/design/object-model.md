# Object Model — `ObjectType`, Resolved Object and State Boundary (C01)

*Đề xuất cho S7-T8, **chưa được owner duyệt và chưa tạo bằng chứng runtime mới**. Tài liệu chốt cách phân tầng primitive/definition/instance cho Object, hình dạng object đã resolve so với `QueryRow` và physical row, state mode và read/write boundary, kèm fixture thành công và ca bị từ chối cho dữ liệu không khớp type hoặc resource không có mapping. Bằng chứng hiện trạng là Static/Local đọc từ source và test đã có; các hành vi S9 được ghi là **hợp đồng cần chứng minh**, không phải kết quả đã chạy. Không cài đặt thêm API, không đổi lõi, không đánh PASS cho runtime, production hay release.*

## 1. Cách đọc, phạm vi và non-claims

### 1.1 Ba trục không được gộp

| Trục | Nhãn dùng trong tài liệu | Nghĩa | Không được suy ra |
| --- | --- | --- | --- |
| Tầng | Primitive / Definition / Instance | Vị trí của khái niệm trong meta-model: framework, domain model, operational world | Có primitive là có instance runtime đúng semantics |
| Bằng chứng | Static / Local / Chưa chứng minh / Đề xuất | Mức bằng chứng đọc được từ source, test, review | "Chưa chứng minh" đồng nghĩa không thể làm hoặc non-goal |
| Cam kết | Đề xuất / Owner đã duyệt | Trạng thái quyết định | Tài liệu này là approval của owner |

Ba cấp trong [meta-model §§17, 19, 20](../05-ontology-meta-model.md#sec-17) là M2 — primitive do framework định nghĩa, M1 — definition do author khai báo, M0 — dữ liệu và execution thực tế. Tài liệu này ánh xạ ba cấp đó vào source hiện có, chỉ rõ chỗ nào chỉ là **khai báo**, chỗ nào có **hành vi local trên SQLite**, và chỗ nào còn là **hợp đồng cho S9**.

### 1.2 Phạm vi C01 và phần giao cho task khác

**Trong phạm vi:**

- Phân tầng primitive `ObjectType` → definition có identity/version → instance row/ref/resolved.
- Hình dạng `ResolvedObject` so với `QueryRow` và physical row; object nào được đưa vào handler.
- State mode: live, snapshot giới hạn, materialized; ý nghĩa `instance_version` là revision của state, không phải definition version.
- Read/write boundary: query → row → ref → invoke; resolved object → mutation plan → commit.
- Fixture Object đọc và đưa vào handler không dùng raw row API; ca dữ liệu không khớp type hoặc resource bị từ chối với kết quả mong đợi.

**Ngoài phạm vi (do task khác quyết định):**

| Concern | Task | Tài liệu này chỉ nêu ràng buộc |
| --- | --- | --- |
| Property/type/metadata đầy đủ (C02) | S7-T9 | Shape hiện tại chưa kiểm type của value; không được coi là property contract |
| Definition identity/version (C03) | S7-T10 | Dùng `DefinitionKey(identity, version)`; không chốt grammar/namespace |
| Canonical key/instance identity (C04) | S7-T11 | `key` là chuỗi từ adapter; chưa chốt uniqueness/mapping |
| Link relationship/cardinality (C05) | S7-T14 | `ResolvedObject` không materialize link; chưa có traversal thành công |
| Link visibility/traversal (C06) | S7-T15 | SQLite từ chối cả `navigable`; refusal là hồi quy an toàn, không phải ca thành công |
| `ObjectRef`/wire (C07) | S7-T12 | Chỉ chốt shape in-process; wire là lựa chọn riêng |
| Logical-to-physical mapping (C12) | S7-T18 | `ResourceBinding` hiện dùng tên cột vật lý làm tên field logic; chưa có mapping hai lớp |

Ràng buộc kế thừa từ [profile sản phẩm](product-scope-profile.md): Object có kiểu tại read/handler boundary thuộc profile; không đổi thành raw row API. Từ [trust model](trust-model.md): host cấp `Principal`/`ReadGrant`; ref không cấp quyền; `ctx` không phải sandbox; lỗi phải fail closed và không lộ row ngoài grant.

### 1.3 Non-claims

- Không thay đổi `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime trong Sprint 7.
- Không có fixture nào trong tài liệu này được chạy mới. Cột **Local** chỉ trích test/source đã có; cột **Hợp đồng S9** là tiêu chí phải chứng minh sau.
- Không tuyên bố property type được kiểm, traversal chạy được, snapshot nhất quán, materialized object tồn tại, public wire ref ổn định hay backend thứ hai đã được chứng minh.
- Không đánh PASS cho C01, F01/F03, runtime, production hoặc release; không thay thế quyết định owner.

## 2. Phân tầng primitive, definition và instance

<a id="phan-tang"></a>

### 2.1 Bảng phân tầng theo source hiện có

| Tầng | Artifact trong repo hôm nay | Ai sở hữu | Nó là gì | Nó **không** phải |
| --- | --- | --- | --- | --- |
| M2 — Primitive | `Declaration`, `ObjectType`, `Value`, `Link`, `ObjectRef` trong [`declarations/primitives.py`](../../../src/codology/declarations/primitives.py) | Framework | Metadata bất biến định nghĩa một loại thực thể, value, quan hệ hoặc tham chiếu | Entity đã load, row, table schema hoặc instance runtime |
| M1 — Definition | `class PurchaseOrder(ObjectType)` với `identity`, `version`, `keyType`, properties và links | Author của domain | Definition có identity/version tường minh, được freeze và lookup bằng `DefinitionKey` | Tên class Python, tên file, tên bảng hay object đang sống |
| M1 — Metadata instance | `declaration()` mà engine truyền làm `self` cho handler ([`engine.py`](../../../src/codology/engine.py)) | Engine | Vật mang metadata cho một class declaration; không có state execution | Domain object, instance nghiệp vụ hay nơi chứa dữ liệu |
| M0 — Physical row | Row/column trong bảng SQLite, ánh xạ bởi `ResourceBinding` ([`adapter.py`](../../../src/codology/adapters/sqlite/provider.py)) | Adapter/host | Sự thật vật lý tại một thời điểm, kèm tenant/scope/version | Public contract, `ObjectType`, object đã authorize |
| M0 — Authorized read | `QueryRow` ([`query.py`](../../../src/codology/read/query.py)) | Engine/adapter | Một row đã qua policy, mang key + instance version + values | Object có kiểu, quyền, hay handle bền |
| M0 — Reference | `VersionedRef` ([`query.py`](../../../src/codology/read/query.py)) | Engine | Handle có kiểu tới `(definition, key, instance_version)` | Quyền truy cập, object đã resolve, hay chữ ký tin cậy |
| M0 — Resolved object | `ResolvedObject` ([`engine.py`](../../../src/codology/engine.py)) | Engine | Handle đã resolve trong một execution, mang definition/key/version/values | Entity bền, mutable object, table row API hoặc instance của class declaration |

### 2.2 Ba quy tắc phân tầng

1. **Class Python không phải Object.** `PurchaseOrder` là definition; `PurchaseOrder()` chỉ là một metadata instance rỗng nếu ai đó gọi trực tiếp. Engine dùng `declaration()` làm `self` của handler, không dùng nó làm dữ liệu nghiệp vụ. Một Object ở M0 là `ResolvedObject` do engine phát hành, không phải instance của `PurchaseOrder`.
2. **Definition version và instance revision là hai trục khác nhau.** `DefinitionKey(identity, version)` định danh logic trong M1. `instance_version` trong row/ref/resolved object là revision trạng thái của M0, lấy từ cột version vật lý và được adapter tăng khi ghi. Đổi definition version không làm đổi key; đổi state làm tăng revision nhưng không đổi definition identity.
3. **Instance identity không phải row identity vật lý.** Key logic (`key`) và definition là một phần của contract; cột khóa, bảng và cách map là chi tiết adapter (C12). Tài liệu này không chốt canonical key; chỉ dùng key như handle do adapter trả về.

### 2.3 Hệ quả cho consumer và handler

- Consumer thấy `QueryRow` sau `query`, lấy `row.as_ref()` để có `VersionedRef`, rồi đưa ref vào `invoke`. Consumer không nhận physical row.
- Handler chỉ nhận `ResolvedObject` qua tham số đã resolve hoặc `ctx.resolve(ref)`; handler không nhận `QueryRow`, connection, cursor hay SQL.
- Không có lớp `Object` tổng quát hay object registry trong tiến trình; `ResolvedObject` chỉ có ý nghĩa trong phạm vi một lần chạy handler và engine không giữ/refresh nó như handle bền.

## 3. Definition: hình dạng `ObjectType` hôm nay

<a id="definition"></a>

### 3.1 Metadata được chấp nhận

`ObjectType` kế thừa `Declaration` và freeze ngay khi class được tạo ([`primitives.py`](../../../src/codology/declarations/primitives.py), `ObjectType` và `_freeze`):

| Trường | Bắt buộc | Hành vi hiện tại | Điều chưa có |
| --- | --- | --- | --- |
| `identity` | Có, chuỗi không rỗng | Không suy từ tên class/file; dùng trong `DefinitionKey` và lookup | Grammar/namespace/owner do C03/T10 chốt |
| `version` | Có, chuỗi không rỗng | Tách khỏi identity; lookup version chính xác | SemVer/deprecation/compat do C11/T19 chốt |
| `keyType` | Không | Chuỗi metadata tùy chọn; không sinh/validate key | Canonical key và uniqueness do C04/T11 chốt |
| `properties` | Không | Lấy từ annotation thô, trừ các trường declaration; giữ dạng annotation chưa resolve | Required/nullable/default/units/derived/security metadata do C02/T9 chốt |
| `links` | Không | Mapping tên → `Link` spec; giữ target/cardinality/traversal | Runtime join, inverse, cardinality enforcement do C05/C06/T14/T15 chốt |
| Module ownership | Không | `Module.exports` quyết định reference ngoài module | Quyền runtime không do export cấp; C03/T10 và T3 |

Definition được freeze bằng metaclass: set/delete attribute sau khi tạo class bị từ chối; `properties` và `links` là mapping chỉ đọc. Đây là **static integrity**, không phải schema runtime hay quyền truy cập.

### 3.2 Điều `ObjectType` không làm

- Không kiểm tra physical schema, không mở DB, không phụ thuộc adapter.
- Không resolve annotation thành type runtime cho value; Link mới resolve annotation của declaration và handler.
- Không cung cấp instance nghiệp vụ, không sinh key, không giữ state, không có method đọc/ghi.
- Không biến subclass thành Python dataclass hay class có property descriptor. Property chỉ là tên trong mapping và là annotation.

Vì vậy, câu "Object có kiểu" trong phạm vi C01 hiện có nghĩa là: definition có identity/version và danh sách property/link; object runtime được engine gắn `DefinitionKey` và trả các value theo tên. Nó **chưa** có nghĩa là mọi value được validate theo annotation hay mọi field được materialize thành attribute có descriptor.

### 3.3 Quan hệ với các C-ID khác

`ObjectType` là nơi gặp nhau của C01–C09, nhưng tài liệu này không quyết định thay:

- C02 quyết định property nào supported/enforced/deferred và policy field.
- C03/C04 quyết định identity definition/instance và canonical key.
- C05/C06 quyết định link semantics và traversal.
- C07 quyết định shape `ObjectRef` in-process/wire.
- C09 quyết định interface/polymorphism; Python inheritance không tự tạo ontology contract.

## 4. Instance: bốn hình dạng và ranh giới

<a id="hinh-dang"></a>

### 4.1 Physical row

Physical row là kết quả của một câu SQL trên bảng do `ResourceBinding` chỉ định. `ResourceBinding` giữ `identity`, `version`, `table`, `columns`, `key_column` (mặc định `id`), `version_column` (mặc định `version`), `currency`, `tenant_column`, `scope_column` và `links` ([`adapter.py`](../../../src/codology/adapters/sqlite/provider.py)).

Các điểm cần nhớ:

- Tên cột vật lý hiện được dùng luôn làm tên field logic trong `QueryRow.values` và `ResolvedObject.values`. Chưa có lớp mapping logic → physical độc lập; đổi tên cột là việc của C12/T18, không được tuyên bố trong C01.
- Physical row không phải public contract; consumer/handler không được nhận nó. Adapter là nơi duy nhất đọc nó.
- Tenant/scope là điều kiện đọc, không phải property nghiệp vụ; chúng vẫn có thể xuất hiện trong `QueryRow.values` vì `fetch` chọn thêm cột tenant/scope/order để phục vụ policy và phân trang.

### 4.2 `QueryRow`

`QueryRow` là một row đã authorize, do adapter phát hành qua `QueryRow.issue` ([`query.py`](../../../src/codology/read/query.py)):

| Field | Kiểu / nguồn | Ý nghĩa | Không được suy ra |
| --- | --- | --- | --- |
| `definition` | `DefinitionKey` | Definition identity + version của row | Không phải tên bảng; không đổi theo instance |
| `key` | `str` | Key instance do adapter đọc từ key column | Chưa chứng minh canonical/unique toàn cục (C04) |
| `instance_version` | `int` | Revision trạng thái tại thời điểm đọc | Không phải definition version, không phải lịch sử |
| `values` | `Mapping[str, object]` (read-only) | Các cột đã chọn, key theo tên cột vật lý | Không phải object có type; không validate theo annotation |
| `_seal` | token nội tiến trình | Chặn khởi tạo dataclass trực tiếp | Không phải chữ ký, không phải capability boundary |

`QueryRow.as_ref()` là đường duy nhất từ một row đã authorize để lấy `VersionedRef` trong contract. Row không có method ghi, không có connection, không có quyền tự thân. Tuy nhiên `QueryRow.issue` là classmethod public: code trong cùng process có thể gọi nó để tạo row với seal hợp lệ. Đây là **quy ước in-process**, không phải ranh giới bảo mật; engine không dùng row do caller dựng làm bằng chứng authorize.

### 4.3 `VersionedRef`

`VersionedRef` mang `definition`, `key`, `instance_version`, seal và một dấu vân tay nội tiến trình ([`query.py`](../../../src/codology/read/query.py)). Ref là handle có kiểu, không cấp quyền. Bề mặt consumer trong profile này là `row.as_ref()` rồi đưa ref vào `resolve`/`invoke`; `issue()` là cửa dựng trong process cho adapter/host, không phải cách consumer tự cấp quyền:

- `ctx.resolve(ref)` kiểm `is_issued_ref`, kiểm definition nằm trong `reads`, rồi authorize lại grant hiện hành và resolve lại row. Ref không mang grant. `is_issued_ref` yêu cầu đúng `type(ref) is VersionedRef`, provenance có tenant/scope không rỗng và dấu vân tay khớp đúng `(definition, key, instance_version, tenant, scopes)` của seal.
- `invoke` nhận tham số `ObjectRef[T]`, kiểm ref đã issued, kiểm definition khớp target, rồi resolve dưới grant hiện tại ([`engine.py`](../../../src/codology/engine.py)); definition version và state revision là hai trục riêng.
- Ref sai type, tự dựng, đã chỉnh sửa (đổi key/definition/revision/seal), ngoài read set, ngoài tenant/scope hoặc stale bị từ chối; lỗi không trả object.
- Resolve đọc đúng tenant và scope của row đã phát hành dù grant hiện hành rộng hơn; provider có field map từ chối ref không issued hoặc definition version lệch trước khi mở đọc. Cùng key ở tenant/type khác và đổi tên cột vật lý không làm ref trỏ sang row khác.
- Dấu vân tay chỉ là tamper guard trong cùng process: không phải chữ ký tin cậy có thể serialize, không phải grant, sandbox hay bằng chứng row đã được đọc bởi một policy live. `VersionedRef.issue` tự gọi không vượt qua grant, read set, tenant/scope hay version guard.

Wire shape, serialization và version của ref nằm ngoài C01; xem C07/T12.

### 4.4 `ResolvedObject`

`ResolvedObject` là object đã resolve trong một execution, do engine phát hành qua `_resolved(row)` ([`engine.py`](../../../src/codology/engine.py)):

| Field / hành vi | Ý nghĩa | Giới hạn |
| --- | --- | --- |
| `definition` | `DefinitionKey` của object | Không phải class Python; không materialize subclass |
| `key` | Key instance | Không cấp quyền; không phải canonical key đã chốt |
| `version` | Instance revision của row lúc resolve | Không phải definition version; không tự refresh |
| `instance_version` | Alias của `version` | Chỉ để đọc; không có setter |
| `values` | Mapping cột → value, read-only | Đang public và key theo tên cột vật lý; chưa phải typed property surface |
| `ref` | Tái tạo `VersionedRef` cùng definition/key/version | Ref tái tạo không cấp quyền; resolve lại vẫn cần grant |
| `__getattr__` | Trả value theo tên field nếu có | Không kiểm annotation, không kiểm required/optional, không materialize link |
| `_seal` | Token engine | Chặn dataclass construction trực tiếp; không phải sandbox |

**Hình dạng đã resolve theo hợp đồng C01:** một handle có `DefinitionKey`, key, state revision và các value đọc được theo tên property. Nó **không** phải instance của class declaration, không có method nghiệp vụ, không tự commit, không tự đọc link, và không có vòng đời được engine bảo đảm ngoài execution. Annotation `order: PurchaseOrder` trên handler là kiểu contract để Link kiểm tra; runtime truyền `ResolvedObject`. Vì vậy `isinstance(order, PurchaseOrder)` là false và không được dùng làm kiểm tra runtime.

### 4.5 Bảng so sánh nhanh

| Thuộc tính | Physical row | `QueryRow` | `VersionedRef` | `ResolvedObject` |
| --- | --- | --- | --- | --- |
| Ai phát hành | Adapter/SQLite | Adapter qua `QueryRow.issue` | Row qua `as_ref`, engine/ledger qua `issue` | Engine qua `_resolved` |
| Định danh | Bảng + cột | `DefinitionKey` + key + revision | `DefinitionKey` + key + revision | `DefinitionKey` + key + revision |
| Dữ liệu | Cột thô | `values` theo cột đã chọn | Không có value | `values` theo cột đã resolve |
| Quyền | Không; do DB/role | Không tự thân; đã qua policy khi tạo | Không | Không; resolve lại theo grant |
| Vòng đời | Bền trong DB | Một page/response | Có thể truyền trong process | Một execution/handler |
| Handler thấy | Không | Không theo contract | Chỉ qua tham số/`ctx.resolve` | Có, như handle đã resolve |
| Ghi được | Qua adapter/UoW | Không | Không | Chỉ `ctx.uow.register_mutation` với `expectedVersion` |

## 5. Read boundary: `query → row → ref → invoke`

### 5.1 Thứ tự kiểm soát

1. **Authorize**: `_authorize` yêu cầu grant khớp principal, tenant, `DefinitionKey` và permission nằm trong `principal.permissions` ([`query.py`](../../../src/codology/read/query.py)).
2. **Target type check**: `target.identity/version` phải khớp `from_`; sai → `UnsupportedSecureQuery` trước khi gọi adapter.
3. **Predicate/cursor validation**: predicate chỉ gồm phép so sánh có pushdown; cursor được bind vào definition, grant, predicate, order và traverse; cursor khác scope → `InvalidCursor`.
4. **Adapter fetch**: provider từ chối resource không map/không đúng version, thiếu tenant/scope, link `internal` và cả link `navigable` khi chưa có pushdown đạt conformance; không trả page thay thế.
5. **Page/count**: count chỉ trên tập đã lọc policy; row là `QueryRow`; cursor là vị trí mờ, không phải snapshot.
6. **Ref**: consumer gọi `row.as_ref()`; ref mang definition/key/revision.
7. **Invoke**: engine kiểm permission, kiểm ref đã issued và đúng `ObjectRef[T]`, resolve dưới grant hiện hành, rồi chạy handler với `ResolvedObject`.

### 5.2 Bề mặt handler được phép và bị cấm

`HandlerCtx` chỉ mở `principal`, `reads`, `writes`, `calls`, `uow`, `require`, `resolve`, `call` ([`engine.py`](../../../src/codology/engine.py)). Nó không có connection, cursor, commit/rollback, credential hay SQL. Handler nhận tham số đã resolve; `ctx.resolve` chỉ nhận ref đã issued và nằm trong `reads`; `ctx.call` chỉ gọi child đã khai báo.

Các điều **không** được bảo đảm bởi `ctx`:

- Handler vẫn là mã Python chạy cùng process, có thể import module, mở connection riêng, đọc file hoặc sửa global. `ctx` là bề mặt API thu hẹp, **không phải sandbox** (T3).
- Các slot private như `_execution`/`_uow` vẫn truy cập được bằng Python; dấu `_` chỉ là quy ước, không phải access control. Review/deploy của host là biên còn lại, không phải engine.
- `ResolvedObject.values` đang public; handler có thể đọc mapping cột vật lý. Vì vậy "handler không dùng raw row API" hiện là **quy ước contract + kiểm tra review/test**, chưa phải enforcement runtime. T8-D3 đề xuất thu hẹp bề mặt này ở S9.
- `QueryRow.issue`/`VersionedRef.issue` public cho phép dựng handle trong process; không cấp quyền nhưng làm suy yếu tuyên bố "chỉ row đã authorize mới tạo được ref". Cần chốt cách đóng bề mặt này.

### 5.3 Vì sao handler không nhận `QueryRow`

- `QueryRow` đại diện cho một row đã authorize tại thời điểm query; nó không phải object của một execution và không có `reads`/`writes`/`require`/`uow`.
- `invoke` chỉ resolve tham số `ObjectRef[T]`; một `QueryRow` không phải ref nên bị `InvokeDenied` trước handler.
- `ctx.resolve(row)` bị `InvokeDenied` vì `is_issued_ref(row)` false; `ctx.resolve(ref)` mới resolve lại dưới grant.
- Nếu handler nhận row, nó sẽ thấy shape read (kể cả cột tenant/scope/order trong `fetch`) và có thể dùng nó như object bền, phá ranh giới state mode.

Đây là lý do fixture ở §7 kiểm cả ba đường: handler chỉ nhận `ResolvedObject`, `QueryRow` không được truyền vào `ctx.resolve`, và một dict/row tự dựng không được nhận làm tham số `ObjectRef`.

## 6. Write boundary và state mode

<a id="state-mode"></a>

### 6.1 Từ resolved object tới mutation

Handler ghi bằng `ctx.uow.register_mutation(obj, **fields, expectedVersion=...)` ([`engine.py`](../../../src/codology/engine.py)):

- `obj` phải là `ResolvedObject` do execution này resolve; object khác → `InvokeDenied`.
- `expectedVersion` bắt buộc là `int` và phải bằng `obj.version`, nếu không → stale/`InvokeDenied` tùy đường.
- Field phải nằm trong cột adapter đã map; field ngoài mapping → `InvokeDenied`.
- Guard được dựng từ value hiện có của object cho các cột scalar; guard và version được dùng trong một câu `UPDATE` có điều kiện.
- Engine re-resolve object trước commit; nếu version đã đổi → `StalePlan`; nếu `rowcount != 1` → `StalePlan`; rollback sạch, không ghi ledger/outbox.
- Adapter tăng cột version thêm 1 trong cùng câu update ([`adapter.py`](../../../src/codology/adapters/sqlite/provider.py)). Đây là revision kỹ thuật phục vụ optimistic concurrency, không phải lịch sử state.

Read và write là hai biên khác nhau: quyền đọc không cấp quyền ghi; ref không cấp quyền ghi; chỉ Action đã khai báo `writes` và `permission` mới đi qua `invoke`. `ctx.uow` không có commit/rollback; commit là quyết định của engine sau revalidate.

### 6.2 Ba state mode

| Mode | Định nghĩa | Hiện trạng | Đề xuất C01 | Điều kiện/trigger |
| --- | --- | --- | --- | --- |
| **Live** | Mỗi lần đọc/resolve đọc provider hiện tại; không cache object | Local: `query` và `provider.resolve` mở connection read-only và đọc lại; `invoke` re-resolve trước commit | Mode mặc định cho P0; ref/handle không được coi là ảnh chụp bền | Giữ đến khi có nhu cầu offline/remote; xem T8-D1 |
| **Snapshot giới hạn** | Value của một object/ref được cố định trong phạm vi một page hoặc một handler run | Local một phần: `QueryRow`/`ResolvedObject` giữ value tại thời điểm đọc; không có isolation guarantee giữa count và page, giữa nhiều lần resolve, hoặc giữa handler và commit | Chỉ gọi là "bounded working set", không gọi là snapshot nhất quán | Nếu cần đọc nhất quán nhiều bước, phải chốt semantics/isolation ở S9/S8; T8-D6 |
| **Materialized** | Object/handle bền ngoài handler, có cache hoặc registry | Chưa có; chỉ có `ResolvedObject` trong execution | Hoãn có trigger; không thêm object cache trong S9 nếu chưa có use case | Trigger: workload cần đọc lặp, remote/offline, hoặc cross-process; T8-D3 |

### 6.3 `instance_version` và freshness

- `instance_version` là revision của state tại row; nó không phải definition version và không phải lịch sử. Không có API đọc revision cũ, không có temporal query.
- Ref/handle không tự refresh. Nếu state đổi giữa resolve và commit, guard/version phát hiện và trả `StalePlan`; nếu state đổi sau commit, caller phải đọc lại.
- `ResolvedObject.values` là ảnh chụp tại thời điểm resolve; handler đọc lại cùng ref có thể thấy giá trị mới, nhưng object đã nhận không tự đổi.
- Không có snapshot nhất quán giữa count và page: `fetch` chạy count và page trên cùng connection read-only nhưng không mở transaction bao quanh; đây là giới hạn cần ghi, không phải cam kết isolation.
- Definition version trong `DefinitionKey` là version logic; row `version` là revision state. Hai version này không được dùng thay nhau trong lỗi hay trong ref.

## 7. Fixture C01: thành công, dữ liệu sai type và resource bị từ chối

<a id="fixtures"></a>

Các fixture dưới đây là **đặc tả hành vi cần kiểm**, không phải test mới đã chạy trong S7. Cột **Local hiện có** chỉ ra test/source đã có; cột **Hợp đồng S9** là kết quả mong đợi phải chứng minh trên profile P0 (SQLite trước, backend đối chứng sau).

### 7.1 Fixture F-C01-READ — đọc Object và đưa vào handler không dùng raw row API

**Khai báo dùng chung:**

```python
class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"

    status: str
    approved_amount: int


class ApprovePurchaseOrder(Action):
    identity = "procurement.approve_purchase_order"
    version = "1.0.0"

    order: ObjectRef[PurchaseOrder]
    reason: str

    reads = (PurchaseOrder,)
    writes = (PurchaseOrder,)
    permission = "purchase_order.approve"

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, reason: str) -> None:
        ctx.require(order.status == "PENDING_APPROVAL", reason="order_not_pending")
        ctx.require(bool(reason.strip()), reason="reason_required")
        ctx.uow.register_mutation(
            order,
            status="APPROVED",
            approved_amount=40_000,
            expectedVersion=cast(ResolvedObject[PurchaseOrder], order).version,
        )
```

`cast` chỉ để type checker hiểu runtime handle; nó không cấp quyền. Handler không import `QueryRow`, không dùng `.values`, không có SQL/connection/cursor/commit.

**Thiết lập:** bảng `purchase_orders` map `PurchaseOrder`; seed `PO-1` thuộc tenant `A`, scope `team1`, `status=PENDING_APPROVAL`, `approved_amount=NULL`, `version=1`; principal `alice` tenant `A` có permission đọc và `purchase_order.approve`; grant đọc `PurchaseOrder` cho tenant/scope trên.

**Bước và kết quả mong đợi:**

| Bước | Hành vi | Kết quả mong đợi | Bằng chứng |
| --- | --- | --- | --- |
| 1 | `query(principal, grant, from_=DefinitionKey(...), target=PurchaseOrder, order=..., predicate=..., limit=...)` | `QueryPage`; mỗi phần tử là `QueryRow`; count chỉ trên tập đã lọc | Local: [test query](../../../tests/test_query.py) |
| 2 | `row.as_ref()` | `VersionedRef` đúng definition/key/revision; dựng trực tiếp bằng constructor bị `ValueError` | Local: `test_row_ref_is_versioned_and_cannot_be_rebuilt_from_an_id` |
| 3 | `invoke(action=..., parameters={"order": ref, "reason": ...}, ...)` | Engine resolve ref dưới grant; handler nhận `ResolvedObject`; tham số annotation là `PurchaseOrder` nhưng `type(order) is ResolvedObject` | Local: [test invoke](../../../tests/test_invoke.py) |
| 4 | Trong handler đọc `order.status`, `order.version` | Giá trị đọc được theo field; không có `as_ref`/row API; `ctx` không có raw capability | Local một phần: `test_context_exposes_no_raw_capability_or_undeclared_call` |
| 5 | `register_mutation(..., expectedVersion=order.version)` | Một guarded write; commit một lần; version row tăng 1; ledger cùng transaction nếu có key | Local: `test_authorized_invoke_commits_resolved_ref_once` |
| 6 | Đọc lại bằng connection độc lập | Thấy `status=APPROVED`, `approved_amount=40000`, `version=2`; không phụ thuộc object cache | Local: test đọc lại DB; S9 lặp trên backend đối chứng |

**Kiểm tra âm trong cùng fixture:**

- `ctx.resolve(row)` với một `QueryRow` → `InvokeDenied`; `QueryRow` không phải ref.
- `invoke(parameters={"order": {"key": "PO-1"}})` → `DENIED` trước handler; dict không phải ref đã issued.
- `ctx.uow.register_mutation(object(), ...)` → `InvokeDenied`; mutation cần `ResolvedObject`.
- Handler nhận object ngoài `reads` qua `ctx.resolve` → `InvokeDenied`, không trả object.

**Điều fixture này chưa chứng minh:** property type được validate; link được materialize; snapshot nhất quán; handler bị cô lập khỏi Python. Những điểm đó thuộc §7.2 và S9.

### 7.2 Fixture F-C01-TYPE-DENY — dữ liệu không khớp type hoặc resource bị từ chối

| Case | Thiết lập | Kết quả mong đợi (hợp đồng S9) | Hiện trạng theo đọc mã |
| --- | --- | --- | --- |
| T1 — target sai definition | `query(from_=PO-1.0.0, target=Budget)` | `UnsupportedSecureQuery`, không page/count, adapter không được gọi | Source: kiểm target trước `fetch`; cần test riêng cho mismatch |
| T2 — resource không map hoặc sai version | Provider không có `ResourceBinding` cho identity/version | `UnsupportedSecureQuery`, không row/count; state không đổi | Source: `SQLiteProvider.fetch` từ chối mapping thiếu/sai version |
| T3 — thiếu tenant/scope mapping | Binding không có `tenant_column`/`scope_column` | `UnsupportedSecureQuery`, không đọc row | Source: `fetch`/`resolve` từ chối |
| T4 — cột vật lý thiếu | Binding khai cột không tồn tại trong bảng | Lỗi framework có mã, không lộ SQL/row; không page | **Chưa chứng minh:** `fetch` không bọc lỗi `sqlite3`; lỗi driver có thể thoát ra ngoài |
| T5 — value sai type so với declaration | Cột `approved_amount` chứa text/`NULL` trái contract | Từ chối trước handler hoặc báo typed mapping error; không page/handler | **Chưa chứng minh:** `QueryRow`/`ResolvedObject` không validate value theo annotation |
| T6 — version không phải int/NULL | Row có `version` NULL hoặc text | Từ chối có kiểm soát; không trả object | **Chưa chứng minh:** `int(record[...])` có thể raise `TypeError`/`ValueError` thô |
| T7 — ref sai declared type | `invoke` với `Budget` ref cho tham số `ObjectRef[PurchaseOrder]` | `DENIED`, không execution, state không đổi | Local: `test_ref_of_wrong_declared_type_is_denied` |
| T8 — ref ngoài tenant/scope | Ref đúng type nhưng grant scope khác | `DENIED`, không row/object, không lộ tồn tại | Local: `test_ref_outside_current_scope_is_denied` |
| T9 — ref stale | Row version tăng sau query | `StalePlan`, không write, state giữ nguyên | Local: `test_stale_ref_is_rejected_without_write` |
| T10 — quyền đọc mất sau query | Principal không còn grant/permission | `DENIED`/`ReadDenied`; không lộ key/row | Local: `test_permission_lost_after_query_is_denied`, `test_read_denial_does_not_leak_row_detail` |

**Quy tắc chung cho T4–T6:** không được biến lỗi mapping/type thành page rỗng, không được trả row một phần, không được để driver error chứa SQL/column/tenant ra consumer. Đây là hợp đồng fail closed; hiện trạng chưa có bọc lỗi và chưa có test, nên S9 phải bổ sung. Nếu owner chọn "không hỗ trợ" một kiểu dữ liệu, phải ghi là deferred có trigger, không được coi là đã hỗ trợ.

### 7.3 Fixture F-C01-WRITE-DENY — ghi ngoài biên

| Case | Thiết lập | Kết quả mong đợi | Bằng chứng |
| --- | --- | --- | --- |
| W1 — ghi resource không khai báo | Handler resolve resource ngoài `writes` rồi register | `DENIED`; không execution; state cả hai resource không đổi | Local: `test_write_on_undeclared_resource_is_denied` |
| W2 — thiếu/sai `expectedVersion` | Register không có hoặc sai kiểu | `DENIED`; không write | Source: `register_mutation`; cần test riêng |
| W3 — world đổi giữa resolve và commit | Connection khác tăng version trước commit | `StalePlan`; rollback; state giữ giá trị mới của connection kia | Local: `test_world_change_between_resolve_and_commit_is_stale` |
| W4 — ghi bằng row/ref thay object | `register_mutation(row, ...)` hoặc dict | `InvokeDenied`; không write | Source: `register_mutation` chỉ nhận `ResolvedObject`; cần test row/dict |
| W5 — commit mơ hồ | Provider không xác nhận commit | `UNKNOWN`, caller reconcile; không tự coi là rollback | Local: `tests/test_outbox.py`, `tests/test_decision.py`, `tests/test_request_ledger.py`; S11 cho crash/restart |

Fixture thành công và các ca W1/W3/W5 đã có bằng chứng Local trên SQLite. Các ca T4–T6, W2, W4 là hợp đồng cần bổ sung ở S9; không được ghi là đã chạy.

## Bề mặt Object có kiểu trong runtime S9

Đây là diện runtime hiện có trong `codology.read.typed_object`, tách khỏi các đề xuất C01 ở trên và khỏi tiện ích conformance. `ObjectMaterializer` ở `codology.adapters.sqlite.typed_provider` ghép `LogicalSchema` với `ValueCodec` cùng ghim một `DefinitionKey`, rồi phát hành `TypedObject` bất biến từ một trong ba nguồn: `QueryRow` đã authorize và đã decode, `ReadProjection` kèm ref của chính row nguồn, hoặc `ResolvedObject` mà engine trao cho handler. Cả ba đường cùng một `LogicalKey(definition, tenant, key)`, cùng revision `instance_version` lấy từ row và cùng kiểu value đã decode; definition version không đóng vai trò state revision. `ReadProjection` mang identity của row nguồn (key, tenant, revision), nên ghép projection của row này với ref của row khác bị từ chối.

Key logic, field authority và bằng chứng ràng buộc `UNIQUE` toàn phần trên `(tenant, key)` do host gắn khi dựng materializer/`ObjectReadGate`; trong profile typed-read SQLite, host cấp key authority bền vững qua `HostKeyRegistry` và truyền registry vào gate (`keys = provision_typed_keys(provider)` rồi `typed_read_gate(provider, keys=keys)`). Consumer công khai nhận gate từ host, không tự cấp authority hay ledger. `inspect_unique_key()` chỉ cấp bằng chứng sau khi đọc DDL SQLite thật và bỏ qua index partial/expression; thiếu ràng buộc thì fail closed, không suy uniqueness từ một tập `seen` trong process hay từ quét trùng lặp lúc đọc. Bằng chứng mang digest DDL và được đối chiếu lại với DDL hiện hành mỗi lần materialize, nên DDL đổi sau khi dựng gate không được coi là bằng chứng hiện hành. Bằng chứng còn gắn định danh tệp chính xác (device/inode sau khi resolve alias/symlink) và ánh xạ vật lý table/tenant/key do chính provider khai báo; trước mỗi truy vấn, `query_objects()` đối chiếu định danh và ánh xạ của provider hiện tại, nên bằng chứng của SQLite A không chứng minh được provider B dù DDL giống hệt và B chưa có duplicate. Đường dẫn do consumer đưa không được tin; alias cùng một tệp vẫn khớp, tệp khác, mapping khác hoặc provider không chứng minh được định danh thì fail closed. Host lấy bằng chứng từ đúng storage khi dựng gate bằng `typed_read_gate(provider, keys=keys)`. Vì vậy loại trừ key trùng được bảo đảm xuyên trang, xuyên request và xuyên process bởi DB, không phải bởi trạng thái runtime. Key thiếu, key chưa được cấp hoặc key trùng trong cùng definition và tenant bị từ chối trước khi phát Object/ref; cùng một chuỗi key ở tenant hay object type khác là identity khác và không resolve chéo. Giá trị được decode eagerly và chỉ bởi codec đã pin; field bị deny, field thiếu, `NULL` hợp lệ và default đã khai không bị gộp vào nhau. `TypedObject` không có provider, cache hay refresh: đọc field không mở I/O, không có snapshot xuyên request. Seal/provenance là misuse guard trong process, **không** phải sandbox, chữ ký hay grant — một handle tự dựng vẫn bị cửa resolve/invoke từ chối khi thiếu grant sống; biên enforcement là grant hiện hành, tenant/scope của provider và ràng buộc DB. `TypedObject.ref` là handle có kiểu, không cấp quyền.

Đây không phải generated per-type class, wire value, object registry, traversal, Function hay policy field live; các phần đó vẫn do task riêng quyết. Tài liệu này cũng không tuyên bố consumer trong process không thể tự dựng gate: đó là trách nhiệm cấu hình của host, nằm ngoài mô hình tin cậy của consumer. Field map đổi tên cột trong `conformance/` là tiện ích kiểm chứng, không phải capability runtime. Bằng chứng chạy được nằm ở `tests/test_typed_object.py` và đường consumer công khai `examples/atomic_approval/consumer.py::typed_objects()`.

## 8. Quyết định owner cần chốt cho C01

Các mục dưới là **đề xuất chờ owner**, không được tự coi là đã duyệt và không dùng để đánh fail task khác.


| ID | Quyết định | Lựa chọn hiện tại / đề xuất | Vì sao cần trước S9 | Không được suy ra |
| --- | --- | --- | --- | --- |
| T8-D1 | State mode mặc định cho P0: live, bounded snapshot hay materialized | Đề xuất live + bounded working set trong một execution; materialized là deferred | Quyết định shape handle, freshness và test isolation | Handle bền/cache đã có |
| T8-D2 | Shape object đã resolve: generic `ResolvedObject` hay generated per-type class/descriptor | Đề xuất giữ generic handle; hiển thị property theo tên declared; per-type class là nghiên cứu | Ảnh hưởng API handler, type checking, C09 | Python annotation đã là runtime class |
| T8-D3 | Bề mặt `values`/`issue()`: thu hẹp hay giữ in-process convention | Đề xuất làm `values` private và đóng `issue` ở S9; handler chỉ dùng property declared | Ngăn handler đọc raw row API và dựng handle | Seal hiện là sandbox/chữ ký |
| T8-D4 | Mã lỗi cho data/type/resource mismatch | Đề xuất lỗi framework có mã (ví dụ resource/type mismatch) thay vì để driver error; không lộ SQL/tenant/column | Consumer cần xử lý fail closed; S9 phải test | Có thể tiếp tục trả page rỗng |
| T8-D5 | Ai cấp state revision và có lịch sử không | Đề xuất adapter tăng revision như hiện tại; lịch sử/audit state là deferred | Ảnh hưởng optimistic concurrency, C04/C11 | `instance_version` là temporal history |
| T8-D6 | Có cam kết read snapshot giữa count/page hoặc nhiều resolve không | Đề xuất không cam kết trong P0; chỉ per-call live read | Tránh tuyên bố isolation chưa chứng minh | Count và page luôn nhất quán |
| T8-D7 | Property value validation thuộc C01 hay C02 | Đề xuất C01 chỉ chốt boundary/handle; validation typed thuộc C02/T9 | Tránh C01 giả định schema runtime | Mọi value đã validate |

Các quyết định T1-D1/D3/D5 và T3-D3/D6 vẫn thuộc task tương ứng; tài liệu này không thay thế.

### 8.1 S12 owner-approved lifecycle and field contract

This section carries the S12-T04 instance/property lifecycle contract into the existing C01 design rather than creating a competing Object model. The owner-approved design semantics are recorded in the [decision log](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts); the [T04 evidence record](../../../artifacts/sprint-12/tasks/S12-T04.md) remains the source trace and fixture oracle. Approval selects semantics, not runtime implementation or support.

| Concern | Owner-approved design semantics | Boundary / non-claim |
| --- | --- | --- |
| Create and transition | The host/data owner provisions a stable key; domain state transitions use governed Actions with declared writes, permission, business guard and expected revision. | Consumers do not receive raw-row CRUD. Initial creation/default application is explicit; no generic creation API is implied. |
| Retire and purge | Retirement is a distinct revisioned lifecycle transition and is excluded from ordinary active reads. Physical purge is explicit and host-owned; it never cascades implicitly. A key is not reused after retirement, even if the row is purged. | The host must preserve the no-reuse invariant. No tombstone implementation, purge API, retention duration or archive-read rule is established. Link-dependent deletion behavior must be explicit. |
| Request state and consistency | Each read/resolve uses current supplied authority and provider state; returned Object/projection is an immutable bounded working set at its issuance revision. | No refresh, persistent object cache or cross-page/count/resolve snapshot is promised. |
| Revision and history | A successful guarded mutation increments the instance revision once with the business write. Stale expected revision refuses and leaves no partial write. | Revision detects stale state; it is neither definition version nor temporal history. Ledger/audit records do not imply historical-state reconstruction. |
| Field values | Required, nullable, absent, denied and default remain distinct: nullable `NULL` is `None`; unselected is absent; denied requested field refuses the whole read; defaults are never synthesized on read. | Existing approved T9-D1a/D2a semantics cover the read-projection slice only. Create-time defaulting must be explicit and observable. |
| Metadata | Validators, requiredness, nullability and applicable host authority are enforced at their declared gates; description/unit/sensitivity remain descriptive unless an explicit policy consumes them. | An annotation or descriptive label grants neither access nor field writeability. Resource-level Action `writes` is not field-level authorization. |
| Derived values | A writable persisted derived value requires a named source/owner, compute phase, dependency revision/freshness and stale-source refusal enforced at the applicable write/read gate. | `instance_version` is not freshness. No derived-value API, metadata shape, computation or runtime enforcement is claimed. |

The host owns key issuance and non-reuse, retirement/purge and their relationship to host data. Per-domain creation rules, exact metadata/API forms, field-level write authority and any temporal history remain open. No fixed retention or purge window is selected; the complete allow/refuse cases and observer oracles remain in the T04 evidence record.

## 9. Tự đối chiếu tiêu chí S7-T8

| Tiêu chí S7-T8 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Phân tầng primitive/definition/instance | §2, §3, §4 | Đề xuất, có bảng source hiện tại |
| Hình dạng Object đã resolve so với `QueryRow` và physical row | §4.1–§4.5 | Đề xuất, so sánh field/vòng đời/quyền |
| State mode | §6.2, §6.3 | Đề xuất live/bounded snapshot/materialized; T8-D1 |
| Read/write boundary | §5, §6.1 | Mô tả hành vi local và hợp đồng S9 |
| Fixture Object đọc, đưa vào handler không dùng raw row API | §7.1 | Đặc tả fixture; phần lớn có Local, phần typed surface là gap |
| Ca dữ liệu không khớp type hoặc resource bị từ chối | §7.2, §7.3 | Có ca Local và ca hợp đồng S9 chưa chạy |
| Không tuyên bố runtime implementation | §1.3, §7, §9 | Tuân thủ; không PASS runtime |
| Không hạ scope sản phẩm | §1.2, §3.3, §8 | Giữ C01 nền tảng; deferred có trigger, không xóa C-ID |

## 10. Non-claims và liên kết

**Non-claims**

- Tài liệu này không chứng nhận C01 đã đạt, không chứng nhận runtime/production/release và không thay review S6.
- Không có property validation, typed materialization, link traversal, snapshot isolation, materialized object, public wire ref hay backend thứ hai được cài đặt hoặc chứng minh.
- Các fixture §7 là đặc tả; các ca T4–T6, W2, W4 chưa chạy. Lỗi driver hiện tại có thể thoát ra ngoài; đây là gap đã ghi, không phải hành vi được chấp nhận.
- Các quyết định T8-D1–D7 là đề xuất, không phải approval. Không có ngưỡng số hay lựa chọn công nghệ chưa duyệt nào được dùng để đánh fail task khác.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận sẵn sàng F/C](../../product-readiness.md#ma-tran-core-ontology)
- [Profile sản phẩm](product-scope-profile.md) · [Mô hình tin cậy](trust-model.md) · [Đối chứng adapter](adapter-contrast.md) · [Chính sách chất lượng](quality-compatibility-policy.md)
- [Meta-model §§17, 19, 20](../05-ontology-meta-model.md#sec-17) · [Architecture Direction](architecture-direction.md) · [Implementation Baseline](implementation-baseline.md)
- [Developer Contract §2, §5](developer-contract.md) · [Consumer Contract §2](consumer-contract.md)
- Source: [primitives](../../../src/codology/declarations/primitives.py) · [query](../../../src/codology/read/query.py) · [engine](../../../src/codology/engine.py) · [adapter](../../../src/codology/adapters/sqlite/provider.py) · [snapshot/DefinitionKey](../../../src/codology/model/snapshot.py) · [uow](../../../src/codology/uow.py)
- Test: [query](../../../tests/test_query.py) · [invoke](../../../tests/test_invoke.py)
