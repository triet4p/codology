# Logical-to-Physical Mapping — Object, Property, Link, Identity and Codec Boundary (C12)

*Đề xuất cho S7-T18; phần lớn nội dung vẫn là thiết kế C12. S9-T10 bổ sung preflight graph/DDL Link cục bộ trên SQLite, không chứng minh traversal hay schema conformance trên backend khác. Tài liệu chốt phần nào của logical model map sang storage ở mức object/property/link, key/revision/tenant/scope, codec và capabilities; bổ sung fixture conformance S8 dùng nguyên declaration/handler trên SQLite và backend đối chứng với mapping vật lý khác; quy định sai/thiếu mapping bị chặn ở biên nào, cách kiểm state bằng kết nối độc lập và những chỗ hai backend **không** tương đương. Mọi fixture ở §4 là đặc tả sẽ chạy, không phải kết quả đã chạy.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn và bốn nguyên tắc

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, chữ ký class hoặc cấu hình mapping hiện có | Đã chạy đúng trên dữ liệu thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng trên backend, tenant, schema hay mapping khác |
| **Chưa chứng minh** | Không thấy bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng mapping định chốt cho S8/S9, kèm tiêu chí quan sát được | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T18-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu tự chọn công nghệ, schema hay ngưỡng số |

Bốn nguyên tắc bắt buộc khi đọc §2–§4:

1. **Logical model không chứa địa chỉ vật lý.** `ObjectType`, `Link`, `ObjectRef` chỉ có identity/version, annotation property và quan hệ ([primitives.py](../../../src/codology/declarations/primitives.py)); không có tên bảng, tên cột, khóa ngoại hay connection string. Mọi ánh xạ nằm ở adapter/deployment/host config.
2. **Mapping không phải quyền.** `ResourceBinding` cho biết dữ liệu nằm ở đâu; `Principal`/`ReadGrant` quyết định ai được đọc. Có mapping đầy đủ vẫn không đọc được nếu thiếu grant, và grant hợp lệ vẫn bị từ chối nếu thiếu mapping (§2.5).
3. **Mapping không phải capability hay conformance.** Provider khai `Capability` ở deployment artifact ([binding.py:28-32](../../../src/codology/binding.py#L28-L32)); mapping chỉ mô tả vị trí. Không có record conformance thì capability đã khai không chứng minh được hành vi ([adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite)).
4. **Một giá trị chỉ có một nguồn sự thật.** Ref/handle mang key logic và revision, không mang tên cột hay tên bảng ([object ref §2.2](object-ref.md#22-versionedref-handle-runtime-do-row-phát-hành)). Consumer không được suy mapping từ handle, và handler không được đọc cột vật lý ngoài declared property.

### 1.2 Phạm vi C12 và phần giao task khác

**Trong phạm vi:** bảng mapping logical → physical cho object/property/link; key/revision/tenant/scope; codec encode/decode; quan hệ giữa mapping và capability; điểm chặn lỗi preflight so với runtime; fixture conformance S8 dùng chung declaration/handler trên SQLite và backend đối chứng; cách kiểm state độc lập; danh sách non-equivalence; quyết định owner.

| Concern | Chủ sở hữu | Ràng buộc từ C12 |
| --- | --- | --- |
| Hình dạng Object/`ResolvedObject`/`QueryRow`, state mode | C01 / [object model](object-model.md) | C12 không đổi shape handle; `values` hiện key theo tên cột vật lý là giới hạn phải chốt |
| Property/type/metadata, field policy | C02 / [property model](property-metadata-model.md) | Mapping cột là điều kiện cần để enforce field policy, không thay policy |
| Definition identity/version, rename, duplicate | C03 / [definition identity](definition-identity.md#duplicate-identity) | Một provider map tối đa một version mỗi identity; identity không chứa tên bảng |
| Canonical key, uniqueness, tái dùng | C04 / [instance identity](instance-identity.md#rules) | Mapping key không được chọn row tùy tiện; trùng key fail closed |
| Hướng/inverse/cardinality/RI của Link | C05 / [link relationship](link-relationship.md#ri-invariants) | Mapping FK/association/resolver phải giữ RI-1..RI-6 |
| Visibility, traversal, policy đích | C06 / [link visibility](link-visibility-traversal.md) | `navigable` không traversal được nếu thiếu capability + conformance |
| `ObjectRef` in-process/wire, live auth | C07 / [object ref](object-ref.md) | Ref không chứa tên cột/bảng; wire (nếu có) là codec riêng |
| Tập `Value`, exactness, codec, FX | C08 / [value model](value-model.md) | Decode có kiểu là hợp đồng chung C08/C12; FX ngoài P0 |
| Query operator, page/cursor/count | C10 / [objectset query](objectset-query.md) | Order field là cột vật lý hiện tại; cursor chỉ nhận `str`/`int` |
| Versioning, migration, rollback | C11 / S7-T19 | Đổi mapping là thay đổi deployment/migration, có phân loại compat |
| Backend đối chứng và topology | C12 / [adapter contrast](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý) | Fixture S8 dùng nguyên declaration/handler; chỉ đổi provider/mapping/DDL |
| Trust boundary, redaction, error envelope | T3 / [trust model](trust-model.md#42-query-và-metadata) | Lỗi mapping không lộ SQL/cột/tenant; mã lỗi do owner chốt |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime; không thêm adapter, mapping layer, DDL hay dependency trong Sprint 7.
- Không fixture nào ở §4 được chạy. Cột **Local** trích test/source đã có; **Đề xuất S8/S9** là tiêu chí phải chứng minh sau.
- Không tuyên bố đã thay DB, đã có typed read (decode về `MinorMoney`), đã map field logic khác tên cột, đã traversal, đã multi-source, đã nhiều version đồng thời hay đã chứng minh tương đương SQLite ↔ backend đối chứng.
- Không tự duyệt `T18-D*`, không sửa status [sprint plan](../../sprint-plans/sprint-7.md), không đánh PASS cho C12, F01/F03/F10, runtime, production hay release.

## 2. Hiện trạng: mapping nằm ở đâu trong runtime

<a id="current-runtime"></a>

### 2.1 Bốn artifact tách rời

```text
logical declaration                     mapping artifact                          storage
ObjectType/PurchaseOrder       ──►   ResourceBinding(identity, version)     ──►  table
property status                ──►   columns (+ field map, chưa có)         ──►  column
link budget                    ──►   LinkBinding(name,target,traversal)     ──►  FK/association (chưa đọc)
key/rev/tenant/scope           ──►   key/version/tenant/scope column        ──►  columns
MinorMoney                     ──►   currency pin + int codec               ──►  INTEGER
Action writes/effects          ──►   Enlistment/Provider/Capability         ──►  one physical session
```

| Artifact | Ai sở hữu | Nó quyết định | Nó **không** quyết định |
| --- | --- | --- | --- |
| Declaration (`ObjectType`, `Link`, `Module.exports`) | Author | Identity/version, property annotation, quan hệ tĩnh | Bảng, cột, khóa, connection, quyền |
| `ResourceBinding` | Host/adapter config | Table, cột field, key/version/tenant/scope, currency, link binding | Grant, transaction, capability, conformance |
| `Deployment` (`Provider`/`Enlistment`) | Host | Provider nào giữ resource, session vật lý, capability khai báo | Tên bảng/cột; mapping nằm ở provider |
| Provider config (`SQLiteProvider`) | Host | File DB, bảng ledger/decision/audit/outbox, `effect_dedup`, timeout | Identity/version logic; unique constraint do DDL |

Bằng chứng **Local**: wiring của ví dụ thật khai hai `ResourceBinding` với bảng/cột/tenant/scope/currency nhưng không có tên class hay tên file ([wiring.py:38-68](../../../examples/atomic_approval/wiring.py#L38-L68)); schema tương ứng nằm trong fixture SQLite ([database.py:17-47](../../../examples/atomic_approval/database.py#L17-L47)); binding tests chứng minh deployment chặn thiếu capability, thiếu enlistment và tách session ([test_binding.py:179-272](../../../tests/test_binding.py#L179-L272)).

### 2.2 `ResourceBinding` — bảng mapping thực tế

`ResourceBinding` là frozen dataclass, validate identifier ngay khi khởi tạo ([adapter.py:176-217](../../../src/codology/adapter.py#L176-L217)).

| Trường | Ý nghĩa logical | Vị trí vật lý | Được đọc ở đâu | Giới hạn hiện tại |
| --- | --- | --- | --- | --- |
| `identity`, `version` | `DefinitionKey` của definition | Khóa tra cứu trong `provider.resources` (dict theo identity) | `fetch`, `resolve`, `begin` | `begin` chỉ kiểm identity, không kiểm version; một provider map tối đa một version mỗi identity |
| `table` | Resource được lưu | Một bảng/relation | `fetch`, `resolve`, `apply` (câu UPDATE) | Phải là identifier đơn (`^[A-Za-z_][A-Za-z0-9_]*$`); schema phải chọn qua connection/`search_path`, không nhúng `schema.table` |
| `columns` | Tập property được map | Tên cột **đồng thời** là tên field logic | `SELECT`, `readable` cho predicate, allow-list write, guard condition | Không có lớp đổi tên field; đổi tên cột làm đổi key trong `QueryRow.values`/`ResolvedObject` và làm hỏng handler đọc theo declared name |
| `key_column` (mặc định `id`) | Canonical key | Cột chứa key | `fetch`/`resolve` chọn; `apply` làm `WHERE`; cursor tie-break | Giá trị trả bằng `str(value)`; không kiểm uniqueness/định dạng |
| `version_column` (mặc định `version`) | Instance revision | Cột số nguyên | `fetch`/`resolve` trả `int(value)`; `apply` tăng `+1` | Cột NULL/text raise thô (`TypeError`/`ValueError`), chưa có mã framework |
| `currency` | Unit của money | Pin theo resource, không phải cột | `_encode` khi ghi/predicate | Chỉ encode; đọc lại trả `int` thô, không decode về `MinorMoney` |
| `tenant_column` | Ranh giới tenant | Cột tenant | `fetch`/`resolve` `WHERE tenant = ?` | Bắt buộc cho read; `fetch`/`resolve` từ chối nếu thiếu. **Không** có trong câu write |
| `scope_column` | Ranh giới scope | Cột scope | `fetch`/`resolve` `WHERE scope IN (...)` | Bắt buộc cho read; không có trong câu write |
| `links` (`LinkBinding`) | Cạnh được author khai | FK nguồn và target trong mapping | query đọc `traversal`; preflight SQLite kiểm declaration, exact version, tenant FK/key, cardinality/optionality và DDL | Mapping/preflight không phải grant hay traversal capability |

Bảng ledger/decision/audit/outbox là tham số constructor của `SQLiteProvider`, không nằm trong binding ([adapter.py:568-600](../../../src/codology/adapter.py#L568-L600)); tên cột của các bảng này hardcode theo hằng số module, nên S8 chỉ đổi được **tên bảng**, không đổi được tên cột ledger/outbox.

### 2.3 Sáu giới hạn của mapping một lớp

1. **Field logic trùng tên cột.** `fetch` trả `{name: record[index]}` theo `selected`, và `selected` lấy từ `binding.columns` ([adapter.py:741-785](../../../src/codology/adapter.py#L741-L785)). Vì vậy `QueryRow.values`/`ResolvedObject.values` mang đúng tên cột vật lý; handler `order.approved_amount` phụ thuộc trực tiếp vào tên cột. Đây là giới hạn đã ghi ở [C12 matrix](../../product-readiness.md#ma-tran-core-ontology) và [adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý), không phải tính năng đã hỗ trợ.
2. **`values` chứa cả cột policy.** `fetch` thêm tenant/scope/order vào `selected` và trả tất cả trong `values`, nên consumer thấy cột không phải declared property ([adapter.py:741-777](../../../src/codology/adapter.py#L741-L777)). `resolve` thì không chọn tenant/scope ([adapter.py:787-827](../../../src/codology/adapter.py#L787-L827)), nên hai đường đọc trả tập key khác nhau.
3. **Link mapping có preflight tường minh.** `LinkBinding` tự chỉ validate cấu trúc; `bind_link_graph()`/SQLite `validate_link_bindings()` kiểm name, target/version, visibility, hướng đã khai, optionality/cardinality, mapped columns, FK/unique tenant DDL. Preflight không được gọi tự động bởi `query()` hay mở traversal.
4. **Write không có tenant/scope.** `apply` dựng `WHERE key = ? AND version = ? AND <guards>` ([adapter.py:289-341](../../../src/codology/adapter.py#L289-L341)); guards lấy từ giá trị các cột đã map, không gồm tenant/scope. Nếu DDL cho phép cùng key ở hai tenant (`PRIMARY KEY (tenant, key)`), câu UPDATE theo key trần có thể khớp hai row; `rowcount != 1` sẽ ra `StalePlan` nên fail closed, nhưng **không** chứng minh được write đúng tenant — xem `T18-D4`.
5. **Version enforcement của write dựa vào resolve trước đó.** `apply` tra binding theo `write.resource` (identity) và không kiểm `binding.version`; `begin` cũng chỉ kiểm identity. Đường engine có `_resolve_scoped` kiểm `DefinitionKey`/grant/tenant/scope trước commit ([engine.py:690-707](../../../src/codology/engine.py#L690-L707)), nhưng bản thân biên write không tự bảo vệ — cần preflight `T18-D5`.
6. **Engine lấy write allow-list từ provider.** `columns = {identity: tuple(spec.columns) for identity, spec in provider.resources.items()}` ([engine.py:451](../../../src/codology/engine.py#L451), [engine.py:783](../../../src/codology/engine.py#L783)); `register_mutation` từ chối field ngoài tập đó ([engine.py:223-248](../../../src/codology/engine.py#L223-L248)). Mapping của adapter vì thế là một phần contract engine tiêu thụ, không chỉ là chi tiết provider.

### 2.4 Capability và mapping là hai artifact khác nhau

| Capability | Nơi khai | Cổng kiểm hiện tại | Mapping có thay thế được? |
| --- | --- | --- | --- |
| `ATOMIC_TRANSACTION` | `Provider.capabilities` trong `Deployment` | `bind_action` → `MissingCapability` khi action `ATOMIC` ([binding.py:480-483](../../../src/codology/binding.py#L480-L483)) | Không; mapping đủ vẫn bị chặn nếu provider không khai |
| `OUTBOX` | `Provider.capabilities` + `Provider.effect_dedup` | `_plan_effects` → `MissingCapability`/`EffectSessionMismatch` | Không; effect cần outbox cùng session |
| Một session vật lý | `Enlistment.session` | `NoSharedTransaction`/`InconsistentSession`/`SessionMismatch` | Không; mapping hai bảng cùng provider vẫn phải cùng session |
| Read mapping | `ResourceBinding` | `fetch`/`resolve` → `UnsupportedSecureQuery` khi thiếu/sai version hoặc thiếu tenant/scope | **Không có capability read**; đọc được quyết định bởi mapping + grant |
| Traversal | Không có capability | `fetch` từ chối mọi `traverse` | Không; `navigable` không phải capability ([link visibility §2.2](link-visibility-traversal.md)) |
| Typed codec | Không có capability | `_encode` chỉ chấp nhận `int/str/bytes/None/MinorMoney` | Không; decode chưa tồn tại |

Hệ quả: "provider khai đủ capability" và "provider map đúng" là hai điều kiện độc lập. S8 phải ghi cả hai; thiếu một điều kiện là refusal, không phải một lần chạy lỗi rồi bỏ qua.

### 2.5 Điểm chặn lỗi hiện tại

| Biên | Lỗi mapping/điều kiện | Mã hiện tại | Bằng chứng |
| --- | --- | --- | --- |
| Khởi tạo binding | identity/version rỗng, identifier sai, `columns` rỗng, link trùng tên | `ValueError` | Static: `__post_init__` ([adapter.py:176-217](../../../src/codology/adapter.py#L176-L217)) |
| Khởi tạo provider | hai binding cùng identity; timeout sai; `effect_dedup` rỗng | `ValueError`/`TypeError` | Static ([adapter.py:568-600](../../../src/codology/adapter.py#L568-L600)) |
| Bind deployment | thiếu capability, thiếu enlistment, hai session, trùng session | `MissingCapability`/`UnboundWrite`/`NoSharedTransaction`/`InconsistentSession` | Local ([test_binding.py:179-272](../../../tests/test_binding.py#L179-L272)) |
| `begin(plan)` | session khác, resource chưa map, read-only/không mở được transaction | `SessionMismatch`/`UnknownResource`/`TransactionUnavailable` | Static ([adapter.py:606-629](../../../src/codology/adapter.py#L606-L629)); read-only ca chưa chạy |
| `fetch` | không có binding hoặc sai version; thiếu tenant/scope; traverse bị chặn; field predicate ngoài `readable` | `UnsupportedSecureQuery` | Local ([test_query.py:336-371](../../../tests/test_query.py#L336-L371)) |
| `fetch` | order field không phải identifier hợp lệ | `ValueError` từ `_identifier` | Static; **chưa có** mã framework |
| `fetch`/`resolve` | bảng/cột không tồn tại, cột version NULL/text, lỗi driver | `sqlite3` error có thể thoát ra | **Chưa chứng minh**: không có bọc lỗi ([object model §7.2](object-model.md#fixtures)) |
| `resolve` | ref không issued/sai definition → `None`; thiếu mapping → `UnsupportedSecureQuery` | `None` → `InvokeDenied` ở engine | Local ([engine.py:690-707](../../../src/codology/engine.py#L690-L707)) |
| `apply` | resource/cột chưa map; currency lệch; kiểu không hỗ trợ; guard lệch | `UnknownResource`/`InvalidColumn`/`CurrencyMismatch`/`TypeError`/`StalePlan` | Static/Local ([adapter.py:289-341](../../../src/codology/adapter.py#L289-L341)) |
| `apply` | vi phạm FK/unique thật | `sqlite3.IntegrityError` không được ánh xạ | **Chưa chứng minh**; `apply` chỉ bắt `OperationalError` |
| `commit` | commit không xác nhận | `CommitOutcomeUnknown` | Local ([adapter.py:390-397](../../../src/codology/adapter.py#L390-L397)) |

Nguyên tắc đọc bảng này: **preflight** là lỗi cấu hình phát hiện trước khi có row/handler; **runtime** là lỗi dữ liệu/provider trong lúc đọc/ghi. Trộn hai loại làm caller không biết sửa cấu hình hay reconcile dữ liệu — đây là nội dung `T18-D6`.

## 3. Hợp đồng mapping đề xuất

<a id="proposed-semantics"></a>

### 3.1 Object layer

| Logical | Physical bắt buộc | Quy tắc |
| --- | --- | --- |
| `DefinitionKey(identity, version)` | Một resource trong provider, tra theo identity và kiểm version | Một provider map **tối đa một version** mỗi identity; hai version đồng thời cần cơ chế riêng ([definition identity §3.2](definition-identity.md#duplicate-identity), `T18-D5`) |
| Object instance | Một row trong `table`, định danh bởi `key_column` | Key logic là chuỗi bất biến; không suy từ rowid hay thứ tự |
| Instance revision | `version_column` số nguyên | Tăng đúng `+1` mỗi guarded write thắng; không phải definition version |
| Tenant/scope | `tenant_column`/`scope_column` | Là điều kiện policy, không phải declared property; không xuất hiện như field nghiệp vụ |

Object mapping chỉ hợp lệ khi cả bốn thành phần (bảng, key, revision, tenant/scope) cùng tồn tại. Thiếu bất kỳ thành phần nào thì **read refusal** tại `fetch`/`resolve`; write phải refusal tại preflight hoặc `apply` — không được "đọc được một phần rồi ghi".

### 3.2 Property layer

| Khía cạnh | Đề xuất |
| --- | --- |
| Tên | Một `PropertyMap` (hoặc mở rộng tương đương) map **tên property đã khai** → **cột vật lý**; `QueryRow.values`/`ResolvedObject.values` chỉ chứa tên property, không chứa tên cột |
| Projection | Chỉ cột được map **và** được phép đọc mới vào `selected`; cấm `SELECT *`; tenant/scope/order là metadata nội bộ, không trả như property |
| Filter/order | Predicate/order dùng tên property, adapter dịch sang cột qua cùng map; field chưa map → refusal trước `COUNT(*)`/page |
| Write | Allow-list theo property đã map; field read-only/không writable bị từ chối theo `T9-D5`; guard dựng từ value đã decode |
| Kiểu | Kiểu lưu trữ và codec thuộc ma trận `T18-D2`; value sai kiểu/không encode được → lỗi framework có mã, không ép kiểu ngầm |
| Required/nullable | Cột NULL chỉ hợp lệ nếu property nullable theo declaration; NULL trên required là lỗi dữ liệu có mã, không phải `None` im lặng |

Cho đến khi lớp field map tồn tại, "tên property = tên cột" phải được ghi là **giới hạn của P0**, và fixture S8 không được tuyên bố đã map field khác tên (xem §4.1).

### 3.3 Link layer

| Khía cạnh | Đề xuất | Trạng thái |
| --- | --- | --- |
| Đối chiếu declaration | `LinkBinding.name` phải tồn tại trong `ObjectType.links`; `target` khớp `DefinitionKey` đích; `traversal` khớp declaration | **Đề xuất**; hiện chỉ validate cú pháp |
| Kiểu vật lý | FK trên bảng nguồn, association table hoặc API resolver; chọn theo `T18-D3` | **Lựa chọn owner** |
| FK | `foreign_key` phải nằm trong cột đã map hoặc DDL; FK thật (nếu có) do host/DB enforce | **Đề xuất**; `foreign_key` chưa đọc runtime |
| Inverse | Cạnh inverse là declaration riêng trên target; mapping không tự sinh | Kế thừa C05 |
| RI | Mapping phải giữ RI-1..RI-6 tại read/write commit; vi phạm fail closed, không trả target đầu tiên | Đề xuất S9 ([link relationship §ri-invariants](link-relationship.md#ri-invariants)) |
| Traversal | Không mở nếu provider không có capability + conformance; SQLite refusal là hồi quy an toàn | Local refusal; success ca thuộc S9 |

Link mapping không được dùng để suy quyền đích, và không được trả row đích trước khi policy nguồn + cạnh + đích chạy xong ([link visibility](link-visibility-traversal.md)).

### 3.4 Key, revision, tenant, scope

| Quy tắc | Nội dung | Enforce đề xuất |
| --- | --- | --- |
| Key | Canonical key do host/upstream cấp, map từ `key_column`; so sánh chuỗi chính xác | Adapter; uniqueness do schema + provider fail closed (`T11-D7`) |
| Phạm vi duy nhất | `(identity, tenant, canonical_key)`; scope không phải identity | Schema unique + provider |
| Trùng key | Không chọn row đầu, không `.fetchone()` bỏ row thứ hai; refusal có mã | Provider; hiện là **gap** |
| Revision | `version_column` là revision state; tăng `+1` mỗi write thắng; không đổi khi đổi mapping/definition version | Adapter |
| Tenant/scope read | Điều kiện `WHERE` trước predicate, page và count | Local |
| Tenant/scope write | Đề xuất thêm điều kiện tenant vào `UPDATE` khi schema cho phép trùng key giữa tenant; nếu không, phải chứng minh key là duy nhất toàn cục | `T18-D4` |
| Version của resource | Preflight kiểm `binding.version == snapshot definition.version` cho mọi resource được enlist; không để `begin`/`apply` tự phát hiện muộn | `T18-D5` |

Ref không mang tenant/scope/cột; quyền đọc lại kiểm từ grant hiện hành tại resolve ([object ref §2.5](object-ref.md)). Vì thế mapping tenant/scope là điều kiện **vật lý** song song với điều kiện **policy**, không thay thế nhau.

### 3.5 Codec layer

| Logical | Encode khi ghi/predicate | Decode khi đọc (đề xuất) | Ca âm tính |
| --- | --- | --- | --- |
| `str` | bind nguyên văn | trả `str` | Cột BLOB/number đọc vào field `str` → lỗi kiểu |
| `int` | bind nguyên văn, chặn `bool` | trả `int`, chặn `bool` | text/number thập phân vào field `int` → lỗi |
| `None` | bind `NULL` | `None` | `NULL` trên required → lỗi |
| `MinorMoney` | `minor` là int, currency khớp `binding.currency`; lệch → `CurrencyMismatch` | `minor` + currency pin → `MinorMoney` | Không tự đổi currency/FX; text `"40000"` không được ép |
| `bytes` | write chấp nhận | chưa cam kết | Predicate từ chối → không được coi là đã hỗ trợ đọc |
| `Decimal`/`float` | từ chối | từ chối | Không dùng `Decimal` làm kiểu lưu trữ |
| `bool`, date/time, JSON | từ chối | từ chối | Deferred có trigger (`T18-D2`) |

Ba codec nội bộ (adapter, ledger/outbox, cursor) **không** phải public wire; cursor chỉ nhận order value `str`/`int`, nên cột order kiểu timestamp phải map sang epoch int hoặc bị từ chối ([query.py:308-316](../../../src/codology/query.py#L308-L316)). Decode có kiểu tại cửa đọc là điều kiện để "typed read" ở §4.2; hiện `QueryRow.values` trả raw record ([adapter.py:769-777](../../../src/codology/adapter.py#L769-L777)).

### 3.6 Capability layer

1. **Capability là lời khai của deployment, không phải thuộc tính của mapping.** `Provider.capabilities` do host cấu hình; `bind_action` chỉ kiểm lời khai, không kiểm hành vi.
2. **Conformance là record riêng.** S8 phải ghi adapter/driver/config + DDL + fixture + observed results; thiếu record thì capability chỉ là đề xuất ([adapter contrast §7](adapter-contrast.md#7-tiêu-chí-kiểm-cùng-transaction-vật-lý)).
3. **Vùng trùng mới được ghi.** Write chỉ được coi là đối chứng khi cả `ATOMIC_TRANSACTION` và (nếu có effect) `OUTBOX` cùng được khai **và** cùng được chứng minh trên cả hai backend.
4. **Thiếu capability là refusal, không phải lỗi dữ liệu.** `MissingCapability`/`EffectSessionMismatch` phải xảy ra trước handler và trước write; không "thử rồi mới biết".
5. **Read không có capability riêng.** Vì vậy "read được trên B" chỉ được kết luận từ record conformance của read mapping, không từ việc B mở được connection.

### 3.7 Preflight và runtime phải tách

| Loại | Ví dụ | Khi nào | Kết quả |
| --- | --- | --- | --- |
| Preflight cấu hình | identifier sai, thiếu bảng/cột, thiếu tenant/scope, trùng identity, link không khớp declaration, version binding lệch snapshot | Trước khi mở transaction/handler | Lỗi cấu hình có mã, không row, không ghi |
| Runtime dữ liệu | cột NULL/text sai kiểu, trùng key trong scope, FK/unique violation, lỗi driver | Trong fetch/resolve/apply | Refusal/rollback có mã, không page một phần, không commit |
| Runtime hạ tầng | không mở được transaction, read-only phát hiện muộn, commit không xác nhận | begin/commit | `TransactionUnavailable`/`UNKNOWN` + reconcile |

Không được đổi runtime data error thành "page rỗng", "count 0" hay "đã commit"; không được đổi preflight error thành lỗi 500 chứa SQL/cột/tenant. Mã cụ thể cho nhóm mapping là `T18-D6`, nối `T3-D6`/`T9-D7`.

### 3.8 Bảng quy tắc C12

| ID | Quy tắc | Trạng thái / enforce |
| --- | --- | --- |
| C12-R1 | Declaration không chứa địa chỉ vật lý; mapping chỉ ở adapter/deployment/host config | Static (đã tách) |
| C12-R2 | Mỗi property/cạnh map tới đúng một vị trí vật lý trong một `(identity, version, provider)`; không map mơ hồ | Đề xuất preflight |
| C12-R3 | Object mapping cần đủ table/key/revision/tenant/scope; thiếu → refusal tại biên đọc/ghi tương ứng | Local cho read; đề xuất cho preflight |
| C12-R4 | Tên property và tên cột là hai lớp; nếu chưa có lớp map, ghi rõ giới hạn và không tuyên bố remap | **Đề xuất** `T18-D1` |
| C12-R5 | Projection/filter/order/write/guard dùng cùng một map; field không map hoặc không cho phép bị từ chối theo từng thao tác | Một phần Local; field policy thuộc T9 |
| C12-R6 | Encode/decode đối xứng theo ma trận kiểu; không ép kiểu/làm tròn/đổi đơn vị ngầm | Local cho encode; decode là đề xuất |
| C12-R7 | Currency/unit pin ở binding; decode lấy unit từ binding, không từ row | Local encode; đề xuất decode |
| C12-R8 | `LinkBinding` phải khớp declaration; FK phải tồn tại trong mapping/DDL; traversal chỉ khi capability + conformance | Đề xuất; hiện là gap |
| C12-R9 | Lỗi mapping cấu hình là preflight; lỗi dữ liệu/provider là runtime; không trộn, không che bằng kết quả rỗng | Đề xuất |
| C12-R10 | Lỗi driver phải map sang mã framework ổn định trước khi tới consumer; không lộ SQL/cột/tenant/value | **Gap** hiện trạng |
| C12-R11 | Mọi write được chấp nhận phải được kiểm bằng kết nối độc lập (bảng nghiệp vụ, ledger, outbox), không bằng object engine trả về | Đề xuất S8 |
| C12-R12 | Capability khai báo, conformance record và mapping là ba lớp; thiếu một lớp thì refusal, không suy lớp còn lại | Đề xuất |
| C12-R13 | Một invoke chỉ dùng resource của một provider/session; không trộn mapping hai provider trong một transaction | Local (bind/begin) |
| C12-R14 | Đổi table/column/key/tenant/scope/codec là thay đổi deployment/migration có phân loại compat; ref và dữ liệu không mang tên vật lý | Static cho ref; phân loại thuộc C11/T19 |

## 4. Fixture conformance S8 — cùng declaration/handler, khác mapping vật lý

<a id="fixtures"></a>

Mọi ca dùng nguyên declaration/handler của `examples/procurement_finance/runtime.py` và wiring/consumer của `examples/atomic_approval` ([adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý)); không viết lại class, handler, predicate hay consumer. Khác nhau chỉ ở provider, `ResourceBinding`, DDL/seed và tên bảng hệ thống. Hai lần chạy tách biệt, không ghép transaction, không 2PC.

### 4.1 Hai biến thể mapping và giới hạn phải khai

| Biến thể | A — SQLite (baseline) | B — backend đối chứng (đề xuất PostgreSQL) | Điều kiện |
| --- | --- | --- | --- |
| Bảng nghiệp vụ | `purchase_orders`, `budgets` | `po`, `budget` trong schema riêng | Đổi được ngay |
| Key/version/tenant/scope | `id`, `version`, `tenant`, `scope` | `po_key`, `rev`, `tenant_id`, `scope_id` | Đổi được ngay |
| Cột property | `status`, `approved_amount`, `created_at` | **MIN:** giữ nguyên tên; **FIELD:** `po_status`, `approved_amt`, `created_epoch` | FIELD cần lớp map `T18-D1`; không có lớp map thì chỉ chạy MIN và phải ghi rõ |
| Bảng ledger/outbox/decision/audit | `request_ledger`, `outbox`, `approval_decisions`, `approval_audit` | tên khác, **cột giữ nguyên** | Đổi tên bảng được; cột hardcode |
| Schema | không có | chọn bằng `search_path`/connection, không nhúng `schema.table` | `table` phải là identifier đơn |
| Kiểu order/money | `INTEGER` epoch, integer minor | `BIGINT`, integer minor (đề xuất) | Timestamp/`numeric` cần codec `T18-D2` |

**Quy tắc trung thực:** S8 chỉ được ghi "đã map field khác tên cột" khi chạy biến thể FIELD và khi lớp mapping đã được duyệt/triển khai; nếu chỉ chạy MIN thì kết luận là "mapping vật lý khác ở bảng/key/revision/tenant/scope và bảng hệ thống, tên property vẫn trùng tên cột". Không được nới fixture để che khác biệt.

### 4.2 F-C12-CONFORMANCE — cùng đường đọc/resolve/ghi

| Bước | Hành vi | Kết quả mong đợi trên A và B | Bằng chứng hiện trạng |
| --- | --- | --- | --- |
| 1 | Deploy A và B từ cùng `Snapshot`, cùng bound action, cùng `Principal`/`ReadGrant`, cùng seed logic (hai tenant, scope thứ hai) | Bind thành công trên cả hai; capability khai báo và session vật lý đúng | **Local** cho A ([wiring.py](../../../examples/atomic_approval/wiring.py)); B **Chưa chứng minh** |
| 2 | `query(...)` predicate + order + limit + `count_requested=True` | Cùng expected set/order/count do fixture định; không row tenant/scope khác; cursor cùng scope | **Local** A ([test_query.py:161-207](../../../tests/test_query.py#L161-L207)); B đề xuất |
| 3 | `row.as_ref()` | Cùng bộ ba `(definition identity/version, key, revision)` trên cả hai; ref không chứa tên bảng/cột | **Local** A; B đề xuất |
| 4 | `invoke` với ref, resolve trong handler | `ResolvedObject` cùng key/revision; **typed read** trả value đúng kiểu đã khai (money có currency) | A hiện trả raw `int` → typed read **Chưa chứng minh**; cần decode `T18-D2` |
| 5 | Guarded write trên resource có `ATOMIC_TRANSACTION`, kèm effect nếu khai báo (vùng capability trùng) | Một transaction id; version `+1` đúng một lần; ledger/outbox cùng commit; guard lệch → `StalePlan`, rollback sạch | **Local** A; B đề xuất |
| 6 | Replay cùng `request_key` + intent | Trả kết quả đã lưu, không chạy lại handler; khác intent → `KEY_MISUSE`; mỗi backend có ledger riêng | **Local** A; B đề xuất |
| 7 | Đọc state bằng connection độc lập (§4.4) | Bảng nghiệp vụ, revision, ledger, outbox khớp nhau trên từng backend; outcome hai backend bằng nhau | Đề xuất S8 |

Ca này **không** so câu SQL, dialect, thời gian chạy hay interleaving; chỉ so expected outcome và state độc lập. Traversal `navigable` không nằm trong ca này (thuộc S9).

### 4.3 F-C12-MAP-DENY — sai/thiếu mapping bị chặn đúng biên

| ID | Dựng | Biên phải chặn | Kết quả mong đợi | Hiện trạng |
| --- | --- | --- | --- | --- |
| M1 | Bỏ `ResourceBinding` cho một identity | `fetch`/`resolve` | `UnsupportedSecureQuery`; không row/count; state không đổi | Local |
| M2 | Binding sai `version` so với snapshot | `fetch`/`resolve`; preflight đề xuất | `UnsupportedSecureQuery`; không row | Local read; write gap (§2.3 điểm 5) |
| M3 | Bỏ `tenant_column` hoặc `scope_column` | `fetch`/`resolve` | `UnsupportedSecureQuery`; không đọc row | Local |
| M4 | `table`/cột key/version/tenant/scope không tồn tại trong DDL | `fetch`/`resolve`/`apply` | Lỗi framework có mã; không page/ghi | **Chưa chứng minh**: lỗi driver có thể thoát |
| M5 | Cột field không nằm trong `columns` nhưng bị write | `apply`/`register_mutation` | `InvalidColumn`/`InvokeDenied`; không write | Local |
| M6 | Predicate/order trên field không map | `query`/`fetch` | `UnsupportedSecureQuery`; không page/count | Local predicate; order là gap |
| M7 | `LinkBinding` cho cạnh không khai, sai target hoặc sai traversal | Preflight (đề xuất) | Refusal vì **mismatch declaration**, không phải vì mọi traversal đều bị chặn; không đọc đích | **Gap**: chưa có bước đối chiếu declaration |
| M8 | Hai `ResourceBinding` cùng identity | Khởi tạo provider | `ValueError`; không chạy | Local |
| M9 | Enlistment thiếu cho resource trong write set | `bind_action` | `UnboundWrite`; không handler | Local |
| M10 | Provider không khai `ATOMIC_TRANSACTION`/`OUTBOX` | `bind_action` | `MissingCapability`; không ghi | Local |
| M11 | Currency value khác `binding.currency` | `_encode` (predicate/write) | `CurrencyMismatch`; state không đổi | Local |
| M12 | Session plan trỏ session provider không mở | `begin` | `SessionMismatch`; không unit | Local |

Mọi ca M1–M12 phải có observed result (mã + state độc lập không đổi), không chỉ là mô tả thiết kế. M4/M6-order/M7 là gap phải bổ sung ở S8/S9 trước khi tuyên bố mapping "đã chặn đủ".

### 4.4 F-C12-STATE-INDEPENDENT — kiểm state bằng kết nối độc lập

<a id="independent-state"></a>

1. Fixture giữ **connection riêng** cho việc kiểm chứng, không dùng connection/unit của engine và không đọc qua object engine trả về. Với SQLite là một `sqlite3.connect` mới mở `PRAGMA query_only = ON` (như các test hiện có); với backend đối chứng là connection riêng do host cấp, role read-only.
2. Trước ca, ghi snapshot: count và value/revision của các row liên quan, ledger row, outbox row, decision/audit row.
3. Sau write thắng: đọc độc lập thấy đúng value, revision `+1` đúng một lần, ledger row cùng `request_key`/intent, outbox row đúng dedup id/status; không có row thừa.
4. Sau ca bị từ chối/rollback: mọi bảng giữ nguyên count/value/revision; không ledger/outbox mới; không row một phần.
5. Ghi rõ backend, DDL digest, seed, principal/grant, capability record và các câu quan sát; không so sánh thời gian hay kế hoạch thực thi.
6. Không dùng "engine trả `COMMITTED`" làm bằng chứng state; envelope chỉ là tuyên bố, kết nối độc lập mới là quan sát.

Với SQLite, DDL hiện tại dùng `id TEXT PRIMARY KEY` nên **không** biểu diễn được cùng key hai tenant ([instance identity §4.2](instance-identity.md#fixtures)); ca tenant trùng key phải dùng DDL `(tenant, id)` và ghi là fixture mới, không sửa lặng lẽ.

### 4.5 Chỗ không tương đương — phải ghi, không được che

| # | Không tương đương | Ảnh hưởng | Xử lý đề xuất |
| --- | --- | --- | --- |
| N1 | Tên property trùng tên cột khi chưa có field map | Đổi tên cột phá handler; `values` lộ tên vật lý | `T18-D1`; S8 MIN ghi rõ giới hạn |
| N2 | Order/collation khác nhau giữa hai DB; cursor chỉ nhận `str`/`int` | Timestamp/`numeric` không làm order value; thứ tự text khác | Fixture định expected order; cột order map sang epoch int (`T18-D2`) |
| N3 | Money lưu integer minor + currency pin | Backend `numeric`/`decimal` không được dùng ngầm | Giữ integer; decode từ binding (`T18-D2`) |
| N4 | `rowcount` semantics khác khi có trigger/upsert | Guard/stale có thể báo sai | S8 đo; ánh xạ mã lỗi rõ |
| N5 | Khóa file (`BEGIN IMMEDIATE`) so với MVCC/row lock | Interleaving khác; không so hiệu năng | Chỉ so outcome; S8 ghi nhận |
| N6 | Read-only phát hiện ở `begin` hay lệnh write đầu | Envelope khác nhau | Chốt điểm fail trước khi viết test (`T2 §6`) |
| N7 | Lỗi driver khác (`sqlite3` vs psycopg), `IntegrityError` chưa ánh xạ | Consumer thấy lỗi khác nhau/lộ SQL | `T18-D6`; bọc lỗi ở adapter |
| N8 | Schema/`search_path`; `table` không chứa dấu chấm | Không dùng `schema.table` trong binding | Cấu hình connection |
| N9 | Bảng ledger/decision/audit/outbox chỉ đổi tên, cột cố định | Không thể remap cột hệ thống | Ghi là giới hạn; nếu cần, cơ chế mới |
| N10 | Một provider một version mỗi identity | Không phục vụ hai version đồng thời | `T18-D5`; multi-version là mục riêng |
| N11 | Write không có điều kiện tenant/scope | Cùng key hai tenant → `StalePlan` chứ không phân biệt | `T18-D4`; schema unique |
| N12 | Trùng key trong scope: `.fetchone()` chọn row đầu | Có thể che dữ liệu hỏng | `T11-D7`; provider fail closed |
| N13 | Traversal chưa có trên cả hai backend | Không phải ca thành công | S9; refusal là hồi quy an toàn |
| N14 | Multi-source/federation không tồn tại | Không suy từ hai lần chạy | C10/T17; R trong profile |

N1–N14 là **kết quả phải ghi**, không phải lỗi cần "sửa cho giống". Bất kỳ dòng nào chưa có quyết định owner phải giữ nhãn `Chưa chứng minh`/`Đề xuất`, không được chuyển thành "đã hỗ trợ".

### 4.6 Điều kiện ghi kết quả

Mỗi ca S8 ghi: profile/adapter/driver + version (do owner duyệt), cấu hình session/schema, DDL/seed digest, `Snapshot` identity/version, `Principal`/`ReadGrant`, capability claim + conformance record, expected set/order/count/value/revision, envelope quan sát được, state đọc từ connection độc lập, và danh sách non-equivalence áp dụng. Không ghi PASS cho C12/F10/runtime/production/release; không dùng kết quả A thay kết quả B.

## 5. Quyết định owner cần chốt

<a id="owner-decisions"></a>

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt và không dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T18-D1 | Mức mapping property ↔ cột: giữ một lớp (tên trùng) hay thêm lớp map | Đề xuất thêm lớp map trước S8 FIELD; MIN vẫn hợp lệ nếu owner chấp nhận giới hạn | Fixture S8 FIELD, API binding mới, migration tên cột | Đổi tên cột đã được hỗ trợ |
| T18-D2 | Ma trận kiểu vật lý và decode ở cửa đọc | `str/int/None/MinorMoney`; epoch int cho order; date/time/bool/JSON deferred có trigger | Typed read, lỗi kiểu, cursor order | `Decimal`/timestamp dùng được ngay |
| T18-D3 | Kiểu mapping Link: FK, association table hay resolver | Ưu tiên FK + unique theo backend; resolver là lựa chọn riêng | DDL/RI, traversal S9 | `foreign_key` hiện đã được đọc |
| T18-D4 | Tenant/scope trong câu write | Đề xuất thêm điều kiện tenant/scope khi schema cho phép trùng key; nếu không, yêu cầu unique toàn cục | An toàn write, schema, migration | Guard hiện tại đã đủ cho mọi schema |
| T18-D5 | Kiểm version binding ở preflight/begin; multi-version | Preflight kiểm mọi enlisted resource khớp snapshot; multi-version cần cơ chế riêng | Lỗi sớm, không phục vụ hai version | `begin`/`apply` đã kiểm version |
| T18-D6 | Mã lỗi mapping và mức redaction; preflight API | Một nhóm mã mapping chung, fail closed, không lộ SQL/cột/tenant | Envelope, test anti-oracle | Message driver hiện tại là hợp đồng |
| T18-D7 | Nơi decode và shape `values` | Adapter decode theo map; `values` chỉ chứa declared property | Typed surface, field policy | `values` hiện tại đã là typed |
| T18-D8 | Ai sở hữu conformance record/capability matrix | Host/adapter owner ký record; deployment chỉ khai capability | S8/S9 gate, vận hành | Capability khai báo là conformance |

Các quyết định T2/T4 (backend/support matrix), T3-D1/D6, T8-D3, T9-D1/D5/D7, T10-D3, T11-D7, T13-D1/D2, T14/T15 và T17 vẫn do task tương ứng sở hữu; T18 không thay thế.

## 6. Tự đối chiếu, non-claims và liên kết

| Tiêu chí S7-T18 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Phần nào map ở object/property/link | §2.1–2.3, §3.1–3.3 | Đề xuất; có bằng chứng Static/Local cho hiện trạng |
| Key/revision/tenant/scope | §2.2, §2.3, §3.4 | Đề xuất; gap trùng key và tenant write được ghi |
| Codec | §3.5 | Encode Local; decode là đề xuất |
| Capabilities | §2.4, §3.6 | Tách capability/mapping/conformance |
| Fixture S8 cùng declaration/handler, mapping khác | §4.1–4.2 | Đặc tả; MIN chạy được với hiện trạng, FIELD phụ thuộc `T18-D1` |
| Typed read/resolve và write nơi capability trùng | §4.2 bước 4–5 | Đặc tả; typed read **Chưa chứng minh** |
| Sai/thiếu mapping bị chặn ở biên tương ứng | §2.5, §4.3 | Có Local cho phần lớn; M4/order/M7 là gap |
| Kiểm state độc lập | §4.4 | Đề xuất S8; quy trình cụ thể |
| Ghi rõ chỗ không tương đương | §4.5 | Danh sách N1–N14 |
| Tách runtime / đề xuất / owner choice | §1.1, §2, §3, §5 | Tuân thủ |
| Không coi fixture là đã chạy | §1.3, §4 | Tuân thủ |

**Non-claims cuối**

- Không có adapter thứ hai, mapping layer, DDL, decode hay conformance record nào được tạo/chạy trong Sprint 7; mọi fixture §4 là tiêu chí.
- Không tuyên bố thay DB, typed read, field remap, traversal, multi-source, multi-version hay tương đương SQLite ↔ backend đối chứng.
- Không có ngưỡng số hay lựa chọn công nghệ chưa duyệt nào được dùng để đánh fail task khác; không sửa status plan, không đánh PASS cho C12/F01/F03/F10, runtime, production hay release.

**Liên kết:** [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận C12](../../product-readiness.md#ma-tran-core-ontology) · [Adapter contrast](adapter-contrast.md) · [Object model](object-model.md) · [Property model](property-metadata-model.md) · [Definition identity](definition-identity.md) · [Instance identity](instance-identity.md) · [ObjectRef](object-ref.md) · [Value model](value-model.md) · [Link relationship](link-relationship.md) · [Link visibility](link-visibility-traversal.md) · [ObjectSet/query](objectset-query.md) · [Trust model](trust-model.md) · [Consumer contract §2](consumer-contract.md) · Source: [adapter](../../../src/codology/adapter.py) · [query](../../../src/codology/query.py) · [engine](../../../src/codology/engine.py) · [binding](../../../src/codology/binding.py) · [uow](../../../src/codology/uow.py) · Example: [wiring](../../../examples/atomic_approval/wiring.py) · [database](../../../examples/atomic_approval/database.py)
