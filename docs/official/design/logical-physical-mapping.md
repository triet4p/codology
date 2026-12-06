# Logical-to-Physical Mapping — Object, Property, Link, Identity and Codec Boundary (C12)

*This C12 design preserves the S7-T18 baseline and the bounded S9/S10 evidence. The current Sprint 12 mapping/provider contract is §7; it supersedes older proposals where they differ, but remains a design candidate, not owner approval or new runtime proof. See [S12-T12 task evidence](../../../artifacts/sprint-12/tasks/S12-T12.md) for the task-scoped boundary and document checks.*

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

`ResourceBinding` là frozen dataclass, validate identifier ngay khi khởi tạo ([adapter.py:176-217](../../../src/codology/adapters/sqlite/provider.py#L176-L217)).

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

Bảng ledger/decision/audit/outbox là tham số constructor của `SQLiteProvider`, không nằm trong binding ([adapter.py:568-600](../../../src/codology/adapters/sqlite/provider.py#L568-L600)); tên cột của các bảng này hardcode theo hằng số module, nên S8 chỉ đổi được **tên bảng**, không đổi được tên cột ledger/outbox.

### 2.3 Sáu giới hạn của mapping một lớp

1. **Field logic trùng tên cột.** `fetch` trả `{name: record[index]}` theo `selected`, và `selected` lấy từ `binding.columns` ([adapter.py:741-785](../../../src/codology/adapters/sqlite/provider.py#L741-L785)). Vì vậy `QueryRow.values`/`ResolvedObject.values` mang đúng tên cột vật lý; handler `order.approved_amount` phụ thuộc trực tiếp vào tên cột. Đây là giới hạn đã ghi ở [C12 matrix](../../product-readiness.md#ma-tran-core-ontology) và [adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý), không phải tính năng đã hỗ trợ.
2. **`values` chứa cả cột policy.** `fetch` thêm tenant/scope/order vào `selected` và trả tất cả trong `values`, nên consumer thấy cột không phải declared property ([adapter.py:741-777](../../../src/codology/adapters/sqlite/provider.py#L741-L777)). `resolve` thì không chọn tenant/scope ([adapter.py:787-827](../../../src/codology/adapters/sqlite/provider.py#L787-L827)), nên hai đường đọc trả tập key khác nhau.
3. **Link mapping có preflight tường minh.** `LinkBinding` tự chỉ validate cấu trúc; `bind_link_graph()`/SQLite `validate_link_bindings()` kiểm name, target/version, visibility, hướng đã khai, optionality/cardinality, mapped columns, FK/unique tenant DDL. Preflight không được gọi tự động bởi `query()` hay mở traversal.
4. **Write không có tenant/scope.** `apply` dựng `WHERE key = ? AND version = ? AND <guards>` ([adapter.py:289-341](../../../src/codology/adapters/sqlite/provider.py#L289-L341)); guards lấy từ giá trị các cột đã map, không gồm tenant/scope. Nếu DDL cho phép cùng key ở hai tenant (`PRIMARY KEY (tenant, key)`), câu UPDATE theo key trần có thể khớp hai row; `rowcount != 1` sẽ ra `StalePlan` nên fail closed, nhưng **không** chứng minh được write đúng tenant — xem `T18-D4`.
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
| Khởi tạo binding | identity/version rỗng, identifier sai, `columns` rỗng, link trùng tên | `ValueError` | Static: `__post_init__` ([adapter.py:176-217](../../../src/codology/adapters/sqlite/provider.py#L176-L217)) |
| Khởi tạo provider | hai binding cùng identity; timeout sai; `effect_dedup` rỗng | `ValueError`/`TypeError` | Static ([adapter.py:568-600](../../../src/codology/adapters/sqlite/provider.py#L568-L600)) |
| Bind deployment | thiếu capability, thiếu enlistment, hai session, trùng session | `MissingCapability`/`UnboundWrite`/`NoSharedTransaction`/`InconsistentSession` | Local ([test_binding.py:179-272](../../../tests/test_binding.py#L179-L272)) |
| `begin(plan)` | session khác, resource chưa map, read-only/không mở được transaction | `SessionMismatch`/`UnknownResource`/`TransactionUnavailable` | Static ([adapter.py:606-629](../../../src/codology/adapters/sqlite/provider.py#L606-L629)); read-only ca chưa chạy |
| `fetch` | không có binding hoặc sai version; thiếu tenant/scope; traverse bị chặn; field predicate ngoài `readable` | `UnsupportedSecureQuery` | Local ([test_query.py:336-371](../../../tests/test_query.py#L336-L371)) |
| `fetch` | order field không phải identifier hợp lệ | `ValueError` từ `_identifier` | Static; **chưa có** mã framework |
| `fetch`/`resolve` | bảng/cột không tồn tại, cột version NULL/text, lỗi driver | `sqlite3` error có thể thoát ra | **Chưa chứng minh**: không có bọc lỗi ([object model §7.2](object-model.md#fixtures)) |
| `resolve` | ref không issued/sai definition → `None`; thiếu mapping → `UnsupportedSecureQuery` | `None` → `InvokeDenied` ở engine | Local ([engine.py:690-707](../../../src/codology/engine.py#L690-L707)) |
| `apply` | resource/cột chưa map; currency lệch; kiểu không hỗ trợ; guard lệch | `UnknownResource`/`InvalidColumn`/`CurrencyMismatch`/`TypeError`/`StalePlan` | Static/Local ([adapter.py:289-341](../../../src/codology/adapters/sqlite/provider.py#L289-L341)) |
| `apply` | vi phạm FK/unique thật | `sqlite3.IntegrityError` không được ánh xạ | **Chưa chứng minh**; `apply` chỉ bắt `OperationalError` |
| `commit` | commit không xác nhận | `CommitOutcomeUnknown` | Local ([adapter.py:390-397](../../../src/codology/adapters/sqlite/provider.py#L390-L397)) |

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

Ba codec nội bộ (adapter, ledger/outbox, cursor) **không** phải public wire; cursor chỉ nhận order value `str`/`int`, nên cột order kiểu timestamp phải map sang epoch int hoặc bị từ chối ([query.py:308-316](../../../src/codology/read/query.py#L308-L316)). Decode có kiểu tại cửa đọc là điều kiện để "typed read" ở §4.2; hiện `QueryRow.values` trả raw record ([adapter.py:769-777](../../../src/codology/adapters/sqlite/provider.py#L769-L777)).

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

The rows below retain the historical S7-T18 decision inventory. Read current owner dispositions from §7.9 and the [decision log](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts); the earlier D12-pending status is superseded for the semantics selected there. These records do not establish runtime support or a provider/API version.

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

**Liên kết:** [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận C12](../../product-readiness.md#ma-tran-core-ontology) · [Adapter contrast](adapter-contrast.md) · [Object model](object-model.md) · [Property model](property-metadata-model.md) · [Definition identity](definition-identity.md) · [Instance identity](instance-identity.md) · [ObjectRef](object-ref.md) · [Value model](value-model.md) · [Link relationship](link-relationship.md) · [Link visibility](link-visibility-traversal.md) · [ObjectSet/query](objectset-query.md) · [Trust model](trust-model.md) · [Consumer contract §2](consumer-contract.md) · Source: [adapter](../../../src/codology/adapters/sqlite/provider.py) · [query](../../../src/codology/read/query.py) · [engine](../../../src/codology/engine.py) · [binding](../../../src/codology/binding.py) · [uow](../../../src/codology/uow.py) · Example: [wiring](../../../examples/atomic_approval/wiring.py) · [database](../../../examples/atomic_approval/database.py)
## 7. S12-T12 — Mapping and provider contract (C12)

<a id="s12-t12-contract"></a>

This section integrates the C12 mapping boundary with the owner-approved S12-T05 identity, T06 Link, T07 traversal, T08 Value, T10 query, and T11 shared-contract semantics. It is the current M1 mapping contract; APIs, physical mappings and provider implementations remain design work, not runtime PASS. See [owner decisions](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts).

### 7.1 Claim, profile, and evidence boundary (A1)

T12 traces C12 and F01/F03/F10 through the already-defined author, host, engine, provider, and consumer seams. C04 identity (T05), C05/C06 Link (T06/T07), C08 codec (T08), C10 ObjectSet (T10), and C09 Composition (T11) remain their own contracts; mapping may preserve their semantics but cannot replace their policy, conformance, or owner.

| Label | Current evidence or target | What it does not establish |
| --- | --- | --- |
| Existing local evidence | SQLite has scoped host bindings, typed query/value and guarded-write tests, plus Link preflight/execution and query-route evidence cited in the dependent design docs and task artifacts. | Every SQLite schema, arbitrary mapping, full T11 multi-type query, or T12 acceptance. |
| Existing live PostgreSQL evidence | S10-T14 records a 48-check live binding/rename/guarded-write rehearsal; T15 a 44-check read/Link/Function rehearsal; T17 a 139-check approval/atomic/outbox rehearsal. These used synthetic schemas/roles and independent observers. | An installed artifact or support matrix for T14–T17 individually, production, or a blanket portability claim. |
| Existing installed-candidate evidence | S10-T20 records 260/260 checks on its pulled candidate and PostgreSQL 16.9/psycopg 3.3.9 lane. The same `examples.governed_read` consumer ran on SQLite-primary, SQLite-remapped, and PostgreSQL. The same `examples.conditional_approval` consumer ran on SQLite; the PostgreSQL approval leg exercised the corresponding public approval path. | T12's complete future case matrix, a PostgreSQL B1/B2 artifact-pair run, the T11 Composition Inbox on either backend, release/support, or a T12 review/checkpoint. |
| T12 target | Re-run one logical consumer/handler and its fixture-derived outcomes over primary SQLite, renamed SQLite, and the real PostgreSQL candidate lane selected for M3. | No lane is PASS until that exact candidate, schema, profile, and observer are run and recorded. |

The prior S10 outcomes are recorded in [T14](../../../artifacts/sprint-10/workers/S10-T14-A1.md), [T15](../../../artifacts/sprint-10/workers/S10-T15-A1.md), [T17](../../../artifacts/sprint-10/workers/S10-T17-A1.md), and [T20](../../../artifacts/sprint-10/workers/S10-T20-A1.md), with T20's [evidence JSON](../../../artifacts/sprint-10/artifacts/t20/evidence.json). They are historical scoped observations, not evidence generated by this design task. The PostgreSQL host boundary and evidence limits remain in the [candidate adapter guide](../../dev/postgres-product-adapter.md) and [profile/compatibility map](../../dev/profile-compatibility.md).

The owner selected embedded Python/SQLite as the initial profile and a design that permits multiple backends. The separately approved D5 PostgreSQL experiment is optional, not a required initial product lane or support claim. Exact public imports/errors and any provider support matrix remain open.

### 7.2 Owners, ports, and version boundary (A2)

| Participant / surface | Contract and responsibility |
| --- | --- |
| Author / Link | Declare exact logical definition identity/version, exported dependencies, logical property types/requiredness/units, and directed Link semantics. No table, column, schema, SQL, connection, role, tenant grant, or credential is declared in the ontology. Static Link errors may identify the logical definition/field mismatch, not storage rows. |
| Host / deployment | Own endpoint, schema, DDL/data, role and secret, tenant/scope assignment, exact resource mapping, codec specs, mapping revision, capability selection, and `Enlistment` session. Supply fresh authority separately from mapping. |
| Engine / Function / Action | Authorize exact definitions, operations, fields, route and current grant before provider access. Function receives read-only provider access. An Action's write set is validated and enlisted before the handler; query, Link, or ref success does not grant write authority. |
| Provider / adapter | Translate logical fields only through the host binding; encode/decode exact types; prove the bound physical catalog/session; push down every selected operation; enforce guarded writes and transaction requirements. It does not infer a Link from a foreign key, grant, capability, latest mapping, or class/table name. |
| Consumer | Uses the same logical query, concrete ref, Function, or Action contract regardless of physical names/provider. No consumer SQL, per-database field branch, hidden-field filter, or adapter-specific fallback. |

Surface labels for this contract:

| Surface | Label | Boundary |
| --- | --- | --- |
| Logical query/ref/Function/Action and handler | Design contract for the embedded profile; current behavior only where evidenced. | Exact public imports/version and stable errors remain unselected; PostgreSQL support is not implied. |
| `Deployment`/`Provider`/`Enlistment`/`Capability` and host mapping input | Host integration extension surface. | Exact public names/version and the selected provider matrix remain D12-01 choices. |
| Physical schema/table/column names, SQL, catalog/session proof, credentials, and provider codec internals | Host-owned/internal to consumers. | No consumer, handler, ref, cursor, or logical declaration depends on physical names or secrets. |
| PostgreSQL product binding | Experimental candidate for bounded evaluation. | Existing recorded evidence is scoped; no released support matrix or production claim follows. |

The logical query/ref/Action and handler behavior are the consumer-facing design contract. Field-to-column maps, schema names, SQL, codec revision, catalog/session proof and physical layouts are host/provider binding details. This design requires a durable host-resolvable identity for long-lived workflows but does not select a public wire/reference format (D12-05). The existing SQLite/host ports are bounded local evidence; PostgreSQL remains an optional experimental candidate.

Identity/version axes are separate: `DefinitionKey(identity, definition_version)` identifies the declared type; the host-issued canonical key and tenant identify an instance; the provider-issued integer revision identifies instance state; `mapping_version` and catalog fingerprint identify a host binding; `ValueCodec` revision/spec identifies storage encoding; artifact digest identifies code/declaration bytes. None is inferred from a table, column, rowid, session, or another version axis. Mapping is not permission; a ref, cursor, binding proof, or capability record is not authority.

### 7.3 Exact mapping, schema, and codec

The binding is explicit and exact for each `(logical DefinitionKey, provider, mapping_version, storage profile)`. It contains a host-selected schema/table, a one-to-one map from every supported logical property to its physical column, key/revision/tenant/scope columns, Link endpoint/key columns, and the exact `ValueCodec`/type/unit/nullability pins. A field omitted from the binding is unavailable; a physical column with no declared logical role is never surfaced. No name-based, annotation-based, row-value, or `SELECT *` inference is allowed.

| Logical element | Physical contract | Invariant |
| --- | --- | --- |
| Definition and resource | Exact identity and definition version bound to one resource/table and one mapping revision. | No implicit latest/version fallback. One provider binding must not silently resolve a different definition version. |
| Declared property | Logical property name → exactly one physical column, with its exact logical type, nullable/required rule, unit/scale, codec revision, and storage profile. | The same map drives projection, predicate, order, Link join keys, write allow-list and guards. Returned `QueryRow`/resolved values use logical names only. |
| Canonical instance key | Host-issued exact key stored through a deterministic, lossless codec; unique per `(logical type, tenant, key)`. | Key equality is exact; no case-fold, normalization, rowid, or scope namespace. A physical column rename preserves the logical key value. |
| Tenant and scope | Explicit host-mapped policy columns, not declared business properties. | Tenant and current allowed scope constrain reads, counts, links, resolution, and writes before page/commit. Scope is authorization, not instance identity. |
| State revision | Explicit non-null integer column, separate from definition version and key. | A successful guarded mutation increments it once; remapping alone does not rewrite it. |
| Link | Exact declared source/target DefinitionKeys, direction, cardinality/optionality, FK side and paired tenant/key columns. | A physical FK alone is not an ontology edge or traversal grant. See §7.5 and T06/T07. |
| Operational tables | Explicit logical roles for ledger, decision/audit/outcome, and outbox tables/columns required by selected operations. | Missing required table/unique constraint is a bind refusal; provider/system fields are not business properties. |

The codec contract is T08's exact typed matrix, not a new T12 codec:

| Logical value | SQLite representation | PostgreSQL representation | Exactness/unsupported input |
| --- | --- | --- | --- |
| `str` | `TEXT` | `TEXT` | Exact Unicode scalar string; no coercion. |
| `int` | signed-64 `INTEGER` | signed-64 `BIGINT` | Exact `int`, not `bool`. |
| `bool` | `INTEGER` 0 or 1 | `BOOLEAN` | Exact boolean; no integer coercion. |
| `Decimal` | signed-64 coefficient `INTEGER` | signed-64 coefficient `BIGINT` | Explicit scale/unit pin; finite, exact at scale, no rounding. |
| `MinorMoney` | signed-64 minor units `INTEGER` | signed-64 minor units `BIGINT` | Explicit currency/exponent pin; no FX, rescale, or row-inferred currency. |
| `date` | epoch-day `INTEGER` | epoch-day `BIGINT` | Exact calendar date, distinct from instant. |
| `datetime` | UTC epoch-microsecond `INTEGER` | UTC epoch-microsecond `BIGINT` | Aware UTC/fixed-offset only; normalized exactly to UTC. |
| `timedelta` | signed-microsecond `INTEGER` | signed-microsecond `BIGINT` | Exact duration, no float arithmetic. |
| `None` | SQL `NULL` | SQL `NULL` | Only for nullable fields; absent, null, and false stay distinct. |

The codec revision, concrete Python type, `StorageProfile`, schema type/nullability, and any `DecimalSpec`/`MoneySpec` are host-bound and validated together. A corrupt/out-of-range raw value or required-null fails the whole operation; never coerce or return a partial page. `float`, arbitrary bytes/objects, implicit nominal `Value` instances, public wire encoding, FX, and general unit conversion are not implied. T11's `status` is the exact logical string and `submitted_at` is the same required UTC instant in every member; their physical columns may differ, but the meaning and T08 codec may not.

For a cross-member query, T11's global sort is `submitted_at ASC`, then exact logical DefinitionKey identity/version, then canonical key ASC. To avoid backend-native collation drift, this candidate defines the string tie-break as unsigned lexicographic UTF-8 bytes of the exact logical identity, version, and canonical key; it does not normalize or change key identity. The provider must prove that comparator, typed predicate/order, `NULLS LAST`, count, and keyset continuation are pushed down identically for every member. If it cannot, it refuses the whole Composition query before returning a row/count/cursor. No cross-provider federation is added.

Illustrative FIELD fixture (names are examples, not existing runtime proof): one declaration maps `PurchaseOrder.status` to `status` in a primary layout and `po_status` in a renamed layout; `submitted_at` maps to a codec-pinned epoch-microsecond column in both; `id/version/tenant/scope` may map to `po_key/state_rev/tenant_id/scope_id`. The same mapping shape applies independently to `ExpenseRequest` and to the T11 Library domain. Only host mappings/DDL change; declarations, handler, query shape, identity, key, typed values, and consumer bytes do not.

### 7.4 Preflight proof, physical session, capability, and enlistment

Binding preflight is a host/provider operation over the live target, before any row is exposed or handler is entered. A successful proof is secret-free and specific to the exact provider artifact/driver profile, physical database/server, schema, mapping revision, definition versions, codec/storage schema, required constraints, role, and catalog fingerprint. It must attest that the check ran against the database and session later used; a `ResourceBinding`, a DDL file, an expected digest, or a session label alone is not that proof. No proof contains a DSN, credential, row value, or observer connection.

| Phase | Required check | Failure boundary |
| --- | --- | --- |
| Author/Load/Link | Exact exported definitions and property/link shapes; no physical access or handler execution. | Logical mismatch refuses at author/Link; no partial snapshot/member set. |
| Bind/preflight | Exact mapping key/version; tables/columns/types/nullability; tenant/key uniqueness; revision/key encoding; Link RI/cardinality; required operational-table keys; selected capability prerequisites; live server/schema/role/catalog. | Refuse before row, count, cursor, Function, or Action handler; no automatic default mapping. |
| Read/query/resolve | Re-authenticate current authority and operation/field gates before provider access; recheck the bound storage/session and codec/pushdown proof. | Unsupported operator, drift, denied field/member, unavailable capability, or corrupt row yields no rows/count/cursor or partial result. |
| Action begin/write/commit | Enlist exact write resources and required ledger/outbox/approval tables; use one provider and one physical transaction; verify target/role/schema and current guards. | Missing enlistment, cross-provider/session split, read-only role, drift, or missing capability refuses before handler/write when knowable; runtime failure rolls back the unit. |

`Enlistment.session` is a deployment binding, not proof that two independently opened connections share a transaction. Each backend must bind the logical session to the actual target server/database/schema/role and physical connection/session identity it uses. A transaction's business rows, ledger, and any selected outbox/approval rows must be on the same physical transaction. A provider may own/open its connection, but it cannot satisfy enlistment by matching a label while opening unrelated physical sessions. No cross-provider transaction, 2PC, or multi-source query is inferred.

Mapping, declared capabilities, and observed conformance are three separate gates:

| Operation | Binding prerequisites | Additional proof required |
| --- | --- | --- |
| Read/ref/query/Function | Exact typed field/key/tenant/scope mapping and read session. | Current authority plus each requested predicate/order/projection/count/cursor pushdown; Function dependencies use the same read-only gate. |
| Link/traversal | Exact endpoint mapping and RI/cardinality proof. | Selected Link capability and conformance for the explicit/unique-discovery executor, policy at each node/edge, and bounded no-partial execution. |
| `ATOMIC` | All writes and ledger resources enlisted on one writable physical transaction. | Guard/revision, replay, rollback, and independent-observer checks for that exact provider/layout. |
| `OUTBOX` / approval | Required outbox (and, for approval, decision/audit/outcome) mappings and uniqueness constraints enlisted with `ATOMIC`. | Same-transaction intent/dedup and selected approval stages are demonstrated; an outbox row is not delivery/relay. |
| T11 multi-type Inbox | Every exact Composition member has the same logical field contract and mapping on the selected provider. | Global comparator, all-member authority, pushdown, coherent page/count view, and cursor scope are proven as one operation; no member may be dropped. |

The host explicitly selects each capability. An advertised capability without a matching record for the exact adapter/driver/schema/fixture is not conformance; a mapping cannot create a capability or grant. Missing/unselected `READ_REF`, `LINK`, `FUNCTION`, `ATOMIC`, `OUTBOX`, `APPROVAL`, query-order/composition, or transaction support refuses the requested operation. Exact public codes/envelope are still D12-01/D12-03 choices; existing internal errors such as `CapabilityUnavailable`, `MissingCapability`, `UnboundWrite`, `NoSharedTransaction`, and `SessionMismatch` are evidence of bounded gates, not a universal public error schema.

### 7.5 Pushdown, Link DDL/RI, and guarded writes

**Read and Function.** The engine checks the exact live grant, operation and logical field permissions before provider access, per T03/T10/T11. The adapter pushes down authorized tenant/scope, predicate, order, projection, keyset/page, and exact count using the same field map and codec. A combined page/count uses one coherent request read view; cross-page cursors are live keyset positions, not a retained snapshot or authority. Provider-specific coercion, unbounded fetch-then-filter, post-page authorization, client merge, or silently omitted member is forbidden. If a selected filter/order/count/route/composition cannot be pushed down or otherwise proven bounded under T10/T11, refuse the complete operation before output. Internal tenant/scope/join columns never become consumer fields.

**Link DDL and execution.** DDL is checked against an explicit Link declaration/binding; it does not create a Link or grant traversal.

| Declared edge | Required physical proof | Refusal boundary |
| --- | --- | --- |
| Source-side `one`, optional | Nullable source FK plus composite tenant/target-key FK and unique target `(tenant,key)`; `NULL` means absent. | Missing target, wrong tenant, or duplicate target is corruption/refusal, not null/empty or “first row”. |
| Source-side `one`, required | Same exact FK/target proof and non-null source FK. | Null/missing target is not absence; preflight or runtime refuses. |
| Target-side `many`, optional | FK on each target row includes tenant and source key; each target FK is non-null. Zero target rows means no relationship. | FK proves each present target points to a source, not that every source has a target. |
| Target-side `many`, required minimum | In addition to the FK, a sound mechanism must prove each relevant source has at least one target. | DDL FK alone is insufficient; if the required minimum cannot be proven safely, refuse the binding/operation rather than weaken it. |
| One-to-one | Explicit FK direction and the unique constraint on the side that proves max-one. | Do not infer uniqueness from declaration or query shape. |

The T06 fixture currently declares the product `PurchaseOrder → Budget` edge as optional `one` (0..1). Owner-approved semantics require explicit Link direction/cardinality and explicit reverse or association representation when needed; no inverse, association table or cascade is inferred. Exact association mapping, relation-specific bounds and runtime enforcement remain unimplemented. For traversal, retain T07's explicit route and exact-endpoint unique discovery through one engine executor, with authority at every node/edge and no partial result.

**Guarded Action write.** A write is formed only for exact enlisted resources and mapped writable logical fields. Its predicate includes the authorized tenant, effective scope, canonical key, exact resource/definition binding, expected state revision, and declared business guards; assignments use the same field map and codec. Physical uniqueness/FK/NOT NULL constraints remain active in the transaction. Exactly one expected row may change; zero/stale or ambiguous/multiple matches refuse, never retarget or pick a row. A successful mutation advances state revision once.

The business write, scoped idempotency ledger transition, and any selected outbox intent (plus selected atomic approval records) commit together on the one physical session. A refusal/failure leaves business rows, revision, ledger, and outbox/approval state unchanged; independent observer connections, not an engine response, prove this. If commit acknowledgement is ambiguous, report `UNKNOWN`, reconcile by the original scoped request key, and never rerun the handler as a fallback. No delivery claim is made for a committed outbox intent.

### 7.6 Drift, fail-closed behavior, and compatibility

The host binds a new mapping revision after an intentional table/column/schema/codec change and preflights it against the new live catalog. A stale catalog fingerprint, wrong storage profile/type/nullability/constraint, unexpected role/server/schema/session, missing capability, or incomplete `Enlistment` refuses; no silent re-map, fallback to SQLite/mock/another provider, default/latest mapping, or “empty page/count 0” substitution is permitted. Recheck the binding/session at each operation and before commit; when drift is found, return no partial result and roll back any definitely uncommitted write.

The exact mapping/capability/catalog fingerprint is part of every query/route/Composition cursor scope (along with T07/T10/T11's exact definition, principal/tenant/scope, grant/policy, query and member-set inputs). A cursor from another mapping or after catalog/capability drift is refused before provider access; it cannot restore old authority. Refs contain logical type/version, key, and state revision, not physical names. After an explicit, lossless host migration and compatible new binding, an old ref may resolve only to the same exact logical target under live authority; stale/missing/ambiguous/wrong-target refs refuse. Mapping alone does not make an old cursor, pending Action, or consumer compatible.

| Failure class | Public behavior | State/observer invariant | Decision boundary |
| --- | --- | --- | --- |
| Missing/wrong binding, schema, codec, DDL RI, role, session, or catalog proof | Redacted configuration/provider refusal before exposure or handler when detected at preflight. | No row/count/cursor/handler/write; no durable state change. | Stable code/envelope and redaction class: D12-01/D12-03. |
| Denied authority/field/member or unsupported pushdown/capability | Whole requested operation refuses; no partial member/page/count/cursor or hidden-data hint. | Provider-call counter is zero for pre-provider gates; observer state unchanged. | Authority/freshness and public error policy: D12-03. |
| Corrupt value, duplicate key/target, dangling/wrong-tenant Link, constraint or stale guard | Whole read or transaction refuses; never mask as absence/empty success or return a partial page. | Independent observer sees no partial write, revision advance, ledger or outbox row. | Candidate errors only; owner still selects stable public codes. |
| Ambiguous commit acknowledgement | `UNKNOWN`, then reconcile original request identity; no blind retry. | Observer determines whether the single transaction committed; no second handler/outbox effect. | Existing Action semantics; no mapping-specific retry. |
| Mapping change B1→B2→B1 | New mapping/catalog proof and explicit host migration/cutover; old binding against new catalog refuses. Rollback changes default selection only. | Preserve exact logical keys, compatible decoded values, revisions and durable history; never silently rewrite/retarget pending refs/cursors. | Owner-approved exact pins, additive B1 behavior and default-only rollback apply; T13 still needs to define and prove compatible binding/migration/cutover details. |

Public runtime errors reveal no SQL, physical table/column/schema, DSN/role, tenant/key existence, hidden Link/member, raw value, or driver message. Trusted internal diagnostics may retain a bounded refusal class after cleanup, without credentials or row payload. Exact public codes, timing/redaction equivalence, and authority source remain owner-controlled, not approved by this document.

### 7.7 Case matrix and independent oracle (A2–A4)

For every row, the fixture manifest pins exact definition/member versions, host binding and DDL digest, codec revision/spec, tenant/scope, grants, selected capabilities, seed, consumer/handler bytes, and expected logical result. The oracle is computed from that manifest and policy fixture before invocation. Compare public logical outputs/refusal plus separate read-only observer state; do not compare SQL text or treat an engine result as durable-state proof.

| Case / setup | Expected public behavior | Independent observer and lane | Current boundary |
| --- | --- | --- | --- |
| Same `examples.governed_read` declaration/handler/consumer on SQLite-primary, renamed SQLite FIELD mapping, and real PG candidate; same logical seed/authority and query. | Same logical keys, refs, decoded values, authorized set/order/count/page and route outcome; only physical mapping/DDL differs. | Precomputed fixture oracle plus a separate read-only connection on each DB; report each provider/profile separately. M2 SQLite primary/remap; optional M3 PostgreSQL only under the bounded D5 evaluation scope, not as a mandatory initial-profile lane. | S10-T20 already recorded this consumer across those three; rerun for the T12 fixture/contract, not a new T12 pass. |
| T11 global Inbox over `PurchaseOrder` + `ExpenseRequest`, then the independent Library Composition, each with different table/column names. | Same consumer/query/Function semantics with the exact T11 global order, page/count/cursor and concrete refs; per-member mappings vary, no domain/provider branch. One denied/nonconforming member refuses all. | Fixture-derived authorized rows/order/count plus per-database observer; validate all member mappings and global comparator. M2 SQLite design lane; M3 selected installed provider lane. | T11 membership and mixed-query semantics are owner-approved design; no runtime or provider conformance evidence is claimed. |
| Deny projection/filter/order/count/cursor or omit a required mapped field/pushdown/capability. | Refuse before provider; no row, count, next cursor, member omission, post-filter, or hidden-field/existence clue. | Authority trace and provider-call counter; independent state unchanged. M2 negatives, repeat selected M3 provider. | T03/T10 local gates are bounded; the complete T11/provider matrix is future work. |
| Wrong storage type, required `NULL`, corrupt Decimal/Money/instant, wrong unit/currency, or unsupported codec. | Fail the complete read/write; no coercion, rounding, partial page, empty success, or raw value. | Exact codec vectors plus raw storage from independent observer; writes retain value/revision/ledger/outbox. M2 codec/value lane on each mapping. | T08 records exact scoped local/value-matrix evidence; T12 does not rerun it here. |
| Optional Link is `NULL`; then missing, dangling, cross-tenant, duplicate target, dropped tenant FK/unique, wrong target/version, legacy-unbound, or required-many without proof. | Valid optional `NULL` means absent; every malformed/unproven edge refuses at bind or runtime, never inferred from DDL or silently omitted. | Catalog proof and LinkObserver on a fresh connection; source/target/ledger/outbox unchanged on refusal. M2 T06/T07 lane; M3 actual provider. | SQLite optional Link cases are Local; required-many minimum and cross-backend write-race proofs are not established. |
| Bind a valid proof, then rename/drop a field or constraint, alter type/nullability, role, schema, server, or physical session; reuse an old cursor. | Stale binding/cursor refuses before data/handler; no automatic remap. A new explicit binding succeeds only after preflight and compatible migration. | Compare old/new catalog fingerprints and independent row/key/revision snapshots; failed write leaves all durable tables unchanged. M2 drift injection; M3 installed candidate. | S10 T14/T15/T20 contain bounded drift/rename evidence; exact T12 matrix remains to run. |
| Valid guarded Action with exact tenant/scope/key/revision and business guard, plus required `ATOMIC`/`OUTBOX` enlistment. | One logical outcome; successful guard increments revision once and reports the existing Action outcome. | Observer on a separate connection sees exactly the expected business row, ledger and `PENDING` outbox intent on one transaction; no duplicate rows. M2 SQLite Action lane; M3 selected provider. | Prior S10 candidate has scoped atomic/approval evidence; no new T12 Action run. |
| Stale revision, wrong tenant/scope/key/target, failed business guard, missing write/ledger/outbox enlistment, unselected capability, read-only role, split physical sessions, or dropped RI constraint. | Refuse before handler when preflightable, otherwise abort/rollback; no retarget, unsafe write, retry fallback, or partial commit. | Before/after independent fingerprint of business, revision, ledger, decisions/audit/outcome and outbox; handler/provider call counter at the correct gate. M2 negatives; M3 repeat against real selected profile. | Existing binding/PG evidence covers named subsets only; all mapped variants and T12 handoff remain future checks. |
| B1 consumer/mapping, explicit B2 remap/migration, then B1 default rollback with a pending exact pin. | Continue only when the exact pinned artifact and an explicitly compatible binding are available; otherwise refuse before handler. No latest mapping or cursor reinterpretation. | Compare B1/B2 mapping/catalog fingerprints, data/key/revision, pending ledger/outbox and callback state through an independent observer. M3/T13 implementation/evidence lane under the owner-approved subset. | SQLite B1/B2 and prior PG candidate legs are bounded; a PG B1/B2 immutable artifact pair was not run in S10-T20. |

### 7.8 A1–A5 trace and M2–M3 execution handoff

| Acceptance | T12 contribution | Next seam / proof |
| --- | --- | --- |
| A1 — Trace and profile | Keeps C12/F01/F03/F10 and dependent C04/C05/C06/C08/C09/C10 visible; separates SQLite Local, recorded S10 PostgreSQL candidate evidence, approved initial profile and not-established behavior. | The owner-approved design is in the decision log; no support claim or runtime PASS is inferred. |
| A2 — Core contract | §§7.2–7.6 specify author/host/engine/provider/consumer roles, exact mapping+codec+schema, session proof, query/write phases, transaction state, errors/refusals, redaction, and version boundaries. | M2.1 mapping/preflight; M2.2 query/Link/Function; M2.3 Action enlistment/guard. |
| A3 — Shared contract and two domains | One logical consumer/provider contract maps every T11 Composition member; same logical shape works for Procurement/Finance and Library without per-domain or per-database branches. All member grants/capabilities and counts remain exact. | T11 author/Link/Snapshot/Composition and T03/T10 gates; fixture oracle plus separate DB observer. A denied member or unavailable comparator refuses the entire query. |
| A4 — Fail closed and compatibility | §7.7 covers authority, wrong/missing mapping/codec/schema/RI/session/capability, corrupt data, stale ref/cursor, guarded-write failure, UNKNOWN/reconcile, and B1→B2→B1 without retarget or partial state. | T13 implements/proves the approved exact-pin, B1-additive and default-only rollback subset; compatibility/migration/cutover and retention details remain. T03 follows approved host-owned authorization semantics; concrete IAM, numeric freshness and error disclosure remain open. No unrun refusal is reported as observed `unsupported`. |
| A5 — Runnable handoff | M2/M3 steps name inputs, outputs, provider lanes, independent oracles, and stop conditions; the same consumer/handler bytes are the portability fixture. | M3 uses a pulled non-editable candidate outside the checkout; no conformance fixture in place of a product provider, fallback/mock DB, user-run provisioning, or real secret. |

**M2.1 — mapping and preflight:** input exact definitions, T05 key/revision expectations, T06 Link declarations, T08 `ValueCodec` specs, host `ResourceBinding`/DDL/roles and intended session. Output a secret-free proof tied to the live database/catalog/session plus per-operation capability prerequisites, or a pre-handler refusal. Cover primary and FIELD-renamed file-backed SQLite with independent schema/row oracle.

**M2.2 — governed reads and links:** feed the same logical query/Function/route and T11 Composition to each exact mapping. Reuse the current query/`QueryPolicy`, typed provider, Link graph/executor, T07 explicit/discovery, and T10 page/count/cursor seams. Compare fixture-derived authorized keys, values, distinctness/order/count/cursor to a second DB connection; include unsupported pushdown and all-member refusal before provider access. No unbounded post-filter, implicit JOIN, or cross-provider merge.

**M2.3 — guarded writes:** invoke the same concrete Action/handler through the public engine path with host-supplied live authority and exact refs. Enlist every write resource plus ledger/outbox/selected approval records to one physical transaction; inspect the result from an independent observer. Include valid guard/replay, stale/wrong-tenant/scope, capability/session split, constraint loss, definite rollback and ambiguous commit/reconcile.

**M3 — installed profile lane:** run the same declaration/consumer/handler outside the checkout on SQLite-primary and SQLite-FIELD-remapped first. PostgreSQL is an optional, separately selected evaluation/claim lane, not a mandatory initial-profile backend. Record exact wheel/dependency digest, Python/driver/server, mapping/catalog/DDL digest, role/session identity, capability record, expected/observed results and observer snapshots.

Named focused seams already identified by dependencies include the T05 identity/ref and rename cases, T06 `test_link_graph.py`/`test_link_execution.py`, T07 `test_link_plan.py`/`test_link_discovery.py`/`test_link_traversal.py`/`test_link_query.py`/`test_host_link_policy.py`, T08 `test_value_codec.py`/`test_temporal_value_codec.py`/`test_value_matrix_portability.py`, and T10 query/Function and T11 composition lanes. They are future verification targets, not test commands run for this documentation task.

### 7.9 Pending owner choices and stop conditions

| Decision | T12 boundary; work that may continue without approval |
| --- | --- |
| D12-01 — profile/API | Embedded Python/SQLite is the initial profile; provider contracts permit multiple backends and PostgreSQL is not mandatory. Exact imports/errors, target provider matrix and support claims remain open. |
| D12-02 — data/workload | Host keys are never reused after retirement; retirement/purge are explicit with no cascade; Link reverse/association is explicit when needed; writable derived data requires source/freshness; comparisons respect pinned units/currency. Per-relation metadata/API and runtime enforcement remain unimplemented. |
| D12-03 — security/host | One host-owned fail-closed identity/authority contract spans Function and Action with separate permissions, live checks, commit reauthorization and separately controlled audit export. Exact authority source/SLA and sandbox remain unselected; no `ctx` sandbox or real IAM claim. |
| D12-04 — shared contract | Explicit version-pinned structural membership, global mixed Inbox order/page/count/cursor, shared read-only Function and per-member authority are approved; refs/Actions remain concrete. Runtime/API surface is not established. |
| D12-05 — process/consumer | Durable exact host-resolvable identity across restart is required for long workflows; OMP handles remain short-lived/session-bound. Exact API/version, wire encoding and universal transport remain unselected. |
| D12-06 — compatibility/release/ops | Exact trusted artifact/dependency pins and preservation for pending workflows, additive B1 behavior, and default-only rollback with no schema/audit rewind are approved. No fixed retention/deprecation window, SLO, pilot, support or production authorization is selected. |

Stop a product or conformance claim when exact mapping/schema/codec, target storage/session, required DDL/RI, authority, pushdown/order capability, enlistment, or selected profile is missing or unproved. Correct the host binding or obtain the relevant owner decision; never lower the logical contract, substitute a provider, expose partial results, or label a design refusal as observed runtime `unsupported`.

**Related references:** [Sprint 12 T12 and A1–A5](../../sprint-plans/sprint-12.md#atomic-tasks) · [T05 identity](instance-identity.md) · [T06 Link integrity](link-relationship.md) · [T07 traversal](link-visibility-traversal.md) · [T08 Value](value-model.md) · [T10 query](objectset-query.md) · [T11 shared contract](interface-polymorphism.md) · [T12 section](#s12-t12-contract) · [PostgreSQL candidate](../../dev/postgres-product-adapter.md) · [T12 evidence](../../../artifacts/sprint-12/tasks/S12-T12.md)
