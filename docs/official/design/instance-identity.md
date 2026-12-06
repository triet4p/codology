# Instance Identity — Canonical Key, Uniqueness Scope and State Revision (C04)

*Đề xuất cho S7-T11, **chưa được owner duyệt và không tạo bằng chứng runtime mới**. Tài liệu quy định canonical key của instance, phạm vi duy nhất, nơi cấp và ánh xạ, tái dùng khóa, ranh giới với definition version và instance revision; kèm fixture cùng key ở tenant/type khác, key thiếu/trùng trong phạm vi và đổi mapping vật lý, cùng các quyết định/trigger cho composite/global key, multi-source identity và upstream resolution. Bằng chứng hiện trạng là **Static/Local** đọc từ source, test và [ma trận sản phẩm](../../product-readiness.md#ma-tran-core-ontology); mọi kết quả S8/S9 là **hợp đồng cần chứng minh**, không phải kết quả đã chạy. Không đánh PASS cho runtime, production hay release.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Bốn trục không được gộp

| Trục | Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- | --- |
| Hiện trạng | **Static** | Hành vi đọc được từ khai báo, source hoặc chữ ký hiện có | Đã chạy đúng trên dữ liệu thật |
| Hiện trạng | **Local** | Test/source cụ thể trên host + SQLite/in-process có trong repo | Đúng trên backend, tenant hay mapping khác |
| Khoảng trống | **Chưa chứng minh** | Không thấy bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, bị owner loại hay là non-goal |
| Hợp đồng | **S8 conformance / S9 runtime** | Tiêu chí sẽ quan sát được, kèm kết quả mong đợi | Kết quả đã đạt |
| Quyết định | **Đề xuất / Owner đã duyệt** | `T11-D*` là đề xuất chờ owner | Đề xuất là cam kết hỗ trợ |

Ba câu đọc bắt buộc:

1. **Definition identity không phải instance key.** `DefinitionKey(identity, version)` định danh *definition* M1; canonical key định danh *instance* M0 của definition đó. Quy tắc definition là [C03/T10](definition-identity.md); tài liệu này không sửa nó.
2. **Instance revision không phải key hay definition version.** `instance_version` là revision trạng thái do adapter tăng khi ghi; nó đổi khi state đổi, không đổi khi key giữ nguyên. Xem [object model §6](object-model.md#62-ba-state-mode) và [T10 §3.2](definition-identity.md#32-version-bốn-nghĩa-phải-tách).
3. **Key không cấp quyền.** Host cấp `Principal`/`ReadGrant`; grant và mapping tenant/scope mới là ranh giới. Ref do query phát hành mang key, nhưng seal của ref chỉ là provenance trong tiến trình ([trust model §1](trust-model.md#1-cách-đọc-và-bốn-nguyên-tắc)).

### 1.2 Phạm vi C04 và phần giao task khác

**Trong phạm vi:** nguồn và hình dạng canonical key; phạm vi duy nhất; ai cấp, ai ánh xạ; tái dùng khóa; ranh giới với bốn loại version; author/consumer rule và trust boundary; năm fixture (cùng key khác tenant, cùng key khác type, key thiếu, key trùng trong phạm vi, đổi physical key mapping) cộng đường `query → row → ref → resolve/invoke`; quyết định và trigger cho composite/global key, multi-source identity và upstream resolution.

**Ngoài phạm vi (chỉ nêu ràng buộc):**

| Concern | Chủ sở hữu | Ràng buộc từ C04 |
| --- | --- | --- |
| Hình dạng `ObjectType`, `QueryRow`, `ResolvedObject`, state mode | T8/C01, [object model](object-model.md) | Key là handle M0; không chốt shape object hay wire ref |
| Logical ID/version, namespace/owner/export, rename identity | T10/C03, [definition identity](definition-identity.md) | Uniqueness tính theo identity, không theo class/file/bảng |
| `ObjectRef` in-process/wire và lỗi không lộ tồn tại | T12/C07 | Key nằm trong ref; wire shape và tamper policy do T12 chốt |
| Cardinality, referential integrity, traversal Link | T14/T15, C05/C06 | Trùng key không được che bằng "chọn một row" hay traversal thay resolve |
| Mức logical-to-physical mapping, codec, đổi tên cột field | T18/C12, [adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite) | `key_column`/`version_column` tách khỏi `columns`; field column remap chưa hỗ trợ |
| Semantic diff, migration, rollback, publish registry | T19/C11, [evolution §2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) | Đổi giá trị key và tái dùng key là hợp đồng migration, không phải rename host |
| Profile, backend đối chứng, policy/grant, field policy | T1/T2/T3, [profile](product-scope-profile.md), [đối chứng](adapter-contrast.md), [tin cậy](trust-model.md) | Không tự chọn công nghệ hay ngưỡng số chưa duyệt |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`, không sinh fixture chạy được trong Sprint 7; mọi fixture ở §4 là đặc tả.
- Không tuyên bố canonical key grammar, unique constraint đa tenant, duplicate detection, alias/remap giá trị key, tombstone hay upstream resolver đã tồn tại.
- Không đổi status plan, không tự duyệt `T11-D*`, không đánh PASS cho C04, F01/F03/F10, runtime, production hay release.

## 2. Hiện trạng: key và revision trong runtime hôm nay

<a id="current-runtime"></a>

### 2.1 `keyType` là metadata khai báo, không phải sinh/resolve key

`ObjectType.__init_subclass__` đọc `keyType`, chấp nhận `None` hoặc chuỗi khác rỗng sau `strip()`, rồi ghi lại bằng `type.__setattr__` trước khi `_freeze(require_identity=True)` ([primitives.py:158–187](../../../src/codology/declarations/primitives.py#L158-L187)). Các fixture hiện có khai giá trị ngắn như `"PO"`/`"B"` làm gợi ý tiền tố, nhưng **không có consumer runtime nào khác đọc `keyType`** trong `src/codology`: không sinh key, không validate key, không suy tenant/scope, không map sang cột vật lý. Vì vậy `keyType` là **descriptive**, không phải enforced contract; phần đề xuất ở §3 phải phân biệt rõ hai trạng thái này.

### 2.2 Key đi qua đâu

| Bề mặt | Dữ liệu mang theo | Hành vi hiện trạng | Không phải |
| --- | --- | --- | --- |
| `VersionedRef` | `DefinitionKey`, `key: str`, `instance_version: int`, seal | `issue` kiểm kiểu key/revision và token nội tiến trình; tự dựng bằng constructor bị `ValueError` ([query.py:229–299](../../../src/codology/read/query.py#L229-L299)) | Chữ ký, quyền, hay bằng chứng row đã đọc |
| `QueryRow` / `as_ref` | Cùng bộ ba, cộng `values` read-only | Chỉ adapter phát hành; `as_ref` chép definition/key/revision sang ref ([query.py:229–299](../../../src/codology/read/query.py#L229-L299)) | Object bền hay typed property đã validate |
| `ResolvedObject` | `definition`, `key`, `version`, `values` | Engine phát hành sau resolve có grant; `ref` tái tạo cùng bộ ba ([engine.py:147–176](../../../src/codology/engine.py#L147-L176)) | Instance của class declaration, có method nghiệp vụ |
| `ResourceBinding` | `identity`, `version`, `table`, `key_column="id"`, `version_column="version"`, `tenant_column`, `scope_column`, `columns` | Provider tra resource theo identity, kiểm `binding.version == request.definition.version`; **tên cột vừa là field logic vừa là identifier SQL** cho `columns` ([adapter.py:176–217](../../../src/codology/adapters/sqlite/provider.py#L176-L217)) | Schema public hay contract key toàn cục |
| `fetch` | Tenant + scope + predicate trước page/count | Đọc `key_column`/`version_column`, trả `QueryRow` với `str(key)`/`int(version)`; cursor order+key; dò trùng theo tenant trước page/count ([adapter.py:725–839](../../../src/codology/adapters/sqlite/provider.py#L725-L839)) | Bằng chứng key là duy nhất trên mọi tenant/backend hay có dạng cố định |
| `resolve` | `ref` + `ReadGrant` | Kiểm issued ref/`DefinitionKey`, tenant+key phải đếm đúng một trước scoped fetch ([adapter.py:841–899](../../../src/codology/adapters/sqlite/provider.py#L841-L899)) | Kiểm `instance_version` trong SQL; revision do engine so sau |
| `apply` / `GuardedWrite` | `resource=identity`, `key`, `expected_version`, changes, guards | `UPDATE ... WHERE key = ? AND version = ? AND <guards>`, tăng version thêm 1, `rowcount != 1` → `StalePlan` ([adapter.py:289–341](../../../src/codology/adapters/sqlite/provider.py#L289-L341)) | Điều kiện tenant/scope trong câu write; khóa tự sinh |
| Ledger/execution | `RequestScope`, `request_key`, `intent_fingerprint` | `serialize` gắn ref dạng `[definition, key, instance_version]` ([ledger.py:116](../../../src/codology/ledger.py#L116)) | Business canonical key; đây là khóa replay của execution |

Kết luận hiện trạng: provider vẫn đọc key dạng chuỗi và revision nguyên cho optimistic concurrency; SQLite từ chối duplicate ở `fetch`/`resolve`. Đường typed-read host bind `HostKeyRegistry` bền vững vào cùng file SQLite, cấp theo `(logical type, tenant, key)` và không tạo namespace theo scope, definition version, revision hay tên cột vật lý. `retire` chặn đọc; chỉ `purge` tường minh sau retirement mới xóa row target qua mapping hiện hành, không bật FK cascade, còn tombstone ngăn reissue/retarget. Đây là lát cắt cục bộ, không phải resolver liên host hay cam kết xuyên backend.

### 2.3 Câu trả lời hiện trạng cho năm câu hỏi C04

| Câu hỏi | Đi quan sát được hôm nay | Hệ quả trung thực |
| --- | --- | --- |
| Same key, khác tenant? | Fixture seed `PO-1` ở tenant A và `PO-9` ở tenant B; DDL dùng `id TEXT PRIMARY KEY` nên **không thể** seed cùng `id` ở hai tenant ([database.py:17–33](../../../examples/atomic_approval/database.py#L17-L33)). `fetch`/`resolve` lọc tenant/scope ([adapter.py:725–839](../../../src/codology/adapters/sqlite/provider.py#L725-L839), [adapter.py:841–899](../../../src/codology/adapters/sqlite/provider.py#L841-L899)) | Hành vi lọc có bằng chứng local, nhưng ca *cùng key* chưa có schema để chạy; không được suy đã hỗ trợ |
| Same key, khác type? | Provider key resource theo identity; hai `ResourceBinding` tới hai bảng khác nhau; resolve so `ref.definition != grant.definition` → `None` ([adapter.py:841–899](../../../src/codology/adapters/sqlite/provider.py#L841-L899)) | Khác definition identity là hai instance khác nhau theo cấu trúc hiện tại; chưa có ca chạy với cùng giá trị key |
| Key thiếu trong scope? | `resolve` trả `None`, engine ném `InvokeDenied` "outside the current tenant or scope" ([engine.py:690–707](../../../src/codology/engine.py#L690-L707)) | Fail closed có sẵn; thông điệp gộp cả "không có" và "ngoài scope" nên không tạo oracle tồn tại |
| Key trùng trong tenant/resource? | `fetch` chủ động dò `GROUP BY key HAVING COUNT(*) > 1` theo tenant trước count/page và ném `DuplicateKey`; `resolve` đếm theo tenant+key và trả `None` nếu số row khác 1 ([adapter.py:799–806](../../../src/codology/adapters/sqlite/provider.py#L799-L806), [adapter.py:877–884](../../../src/codology/adapters/sqlite/provider.py#L877-L884)) | **Local fail-closed đã có** cho SQLite; chưa chứng minh DDL unique, cùng key qua hai tenant/type, hay backend khác. `DuplicateKey` là nội bộ; public error mapping thuộc profile/API. |
| Đổi physical key mapping? | `key_column`, `version_column`, `table` nằm riêng trong `ResourceBinding`; ref mang key logic, không mang tên cột ([adapter.py:176–189](../../../src/codology/adapters/sqlite/provider.py#L176-L189)) | Đổi tên cột/key_column có cơ chế; đổi *giá trị* key làm ref cũ không resolve và chưa có alias/migration |

### 2.4 Instance revision — revision của state, không phải version của contract

Bốn loại version phải đứng riêng, kế thừa [T10 §3.2](definition-identity.md#32-version-bốn-nghĩa-phải-tách):

| Loại | Nơi sống | Đổi khi nào | Không đổi theo |
| --- | --- | --- | --- |
| Definition version | `DefinitionKey`, `ResourceBinding.version`, `ReadGrant.definition` | Semantic contract của definition đổi (C03/C11) | State của một row; key của instance |
| Module version | `Module.version` | Nhóm sở hữu đổi | Từng definition trong module |
| Instance revision | Cột `version` → `QueryRow`/`Ref`/`ResolvedObject` | Mỗi guarded write thành công, `+1` trong cùng câu update | Definition version; thay tên cột hay bảng |
| Artifact revision/digest | `ArtifactRevision` trong manifest | Byte source đã pin đổi | Key hay revision của dữ liệu |

`register_mutation` bắt `expectedVersion` bằng đúng revision đang có; engine re-resolve trước commit rồi so sánh; lệch thì `StalePlan`, rollback không ledger/outbox ([engine.py:223–248](../../../src/codology/engine.py#L223-L248), [engine.py:690–739](../../../src/codology/engine.py#L690-L739)). `resume` có cờ nội bộ `allow_version_change=True` để chạy lại sau checkpoint đã commit ([resume.py:653](../../../src/codology/resume.py#L653)); đây là đường nội bộ, **không** phải quyền công khai bỏ qua stale. Không có API đọc revision cũ, temporal query hay lịch sử state ([object-model §6.3](object-model.md#63-instance_version-và-freshness)).

### 2.5 Author/consumer rule và trust boundary

| Vai trò | Rule hiện trạng | Ca âm tính / fail closed |
| --- | --- | --- |
| Author | Khai `ObjectType` có `identity`, `version`, tùy chọn `keyType`；không tự sinh key trong handler | `keyType` rỗng hoặc sai kiểu → `DeclarationError` lúc tạo class; không có kiểm grammar key |
| Host / data owner | Seed giá trị key, cấp tenant/scope trong DB và `Principal`/`ReadGrant`; cấu hình `ResourceBinding` | Host cấp grant sai hoặc seed trùng là rủi ro do host enforce ([trust model §4.1](trust-model.md#41-ai-enforce-cái-gì)) |
| Adapter | Đọc key/revision từ `key_column`/`version_column`; lọc tenant/scope trước trả row; guard `key + version` khi ghi | Thiếu mapping → `UnsupportedSecureQuery`/`UnknownResource`; sai version → `StalePlan`. SQLite fail closed bằng guard ứng dụng: `fetch` dò duplicate theo tenant và ném `DuplicateKey` trước count/page; `resolve` chỉ trả row khi `COUNT(*)` theo tenant+key bằng 1, nếu không trả `None` ([adapter.py:799–806](../../../src/codology/adapters/sqlite/provider.py#L799-L806), [adapter.py:877–884](../../../src/codology/adapters/sqlite/provider.py#L877-L884)); guarded write có `rowcount != 1` → `StalePlan` ([adapter.py:351–358](../../../src/codology/adapters/sqlite/provider.py#L351-L358)). Đây không phải bằng chứng uniqueness ở schema: ví dụ SQLite dùng `id TEXT PRIMARY KEY`, ràng buộc key mạnh hơn phạm vi tenant trong mỗi bảng và không cho seed cùng id ở hai tenant ([database.py:17–33](../../../examples/atomic_approval/database.py#L17-L33)); schema uniqueness theo `(logical type, tenant, key)`, policy DDL và public error mapping vẫn cần chốt ở `T11-D7`, không suy rộng qua backend |
| Consumer | Chỉ nhận key qua `row.as_ref()` trong một query đã authorize; gọi `ctx.resolve(ref)` trong read set đã khai | Dict do caller dựng bị `DENIED` trước handler; ref sai definition/tenant/scope/stale → `InvokeDenied`, không trả object ([test_invoke.py:348–448](../../../tests/test_invoke.py#L348-L448)) |

`ctx` không phải sandbox và seal của ref không phải chữ ký; kẻ gọi có thể tự gọi `VersionedRef.issue`, nhưng điều đó không vượt qua grant, read set hay guard ([trust model §4.4](trust-model.md#44-handler-adapter-và-ctx-không-phải-sandbox)). Vì vậy mọi quy tắc §3 được enforce ở **cửa query/invoke và provider**, không tin key do caller tự khai.

## 3. Đề xuất semantics cho canonical key

<a id="proposed-semantics"></a>

### 3.1 Định nghĩa và phạm vi duy nhất

Đề xuất gọi **canonical key** là chuỗi do host/upstream cấp, bất biến trong vòng đời instance, được adapter ánh xạ từ `key_column`. Định danh instance đầy đủ là bộ ba:

```text
(DefinitionKey.identity, tenant, canonical_key)
```

| Thành phần | Có trong identity không | Lý do |
| --- | --- | --- |
| `identity` của definition | **Có** | Cùng key ở `procurement.purchase_order` và `finance.budget` là hai instance khác nhau |
| Definition `version` | **Không** | PATCH/upgrade contract không tạo instance mới; provider hiện cũng từ chối hai binding cùng identity ([T10 B8](definition-identity.md#duplicate-identity)) |
| `tenant` | **Có** | Cùng key ở tenant A/B là hai instance riêng; resolve luôn lọc tenant |
| `scope` | **Không** (mặc định) | Scope là entitlement của `ReadGrant`, có thể đổi mà không đổi thực thể; đưa vào identity làm đổi key khi tổ chức đổi team |
| `canonical_key` | **Có** | Giá trị bất biến do host/upstream sở hữu |

Hệ quả trực tiếp: cùng key ở **khác type** hoặc **khác tenant** là hợp lệ; cùng key trong **cùng `(identity, tenant)`** là vi phạm uniqueness và phải bị chặn trước khi phát page/ref. Nếu owner muốn scope là một phần identity (data partition theo team, key có thể trùng giữa hai scope của cùng tenant), đó là `T11-D2`, không phải mặc định và cần đổi cả câu lọc của provider.

### 3.2 Ai cấp, ai ánh xạ, ai enforce

| Hành động | Chủ sở hữu đề xuất | Trạng thái / enforce |
| --- | --- | --- |
| Sinh giá trị key | Host hoặc upstream data integration | P0 không sinh key trong framework; `keyType` chỉ là gợi ý descriptive (`T11-D1`) |
| Gán tenant/scope cho row | Host (DB/seed + `ReadGrant`) | Provider lọc ở `fetch`/`resolve`; engine kiểm grant khớp principal |
| Map key logic ↔ cột vật lý | Host cấu hình `ResourceBinding.key_column` | Adapter đọc `str(value)`; đề xuất yêu cầu encode lossless, tất định (`T11-D6`) |
| Kiểm uniqueness | Provider + schema | Unique theo `(identity, tenant, key)` do schema bảo đảm; provider phải fail closed nếu schema không chặn được (`T11-D7`) |
| Kiểm quyền với key | Engine | Chỉ ref issued + grant hiện hành mới resolve; key không tự cấp quyền |
| Đổi giá trị key / tái dùng | Owner migration, qua hợp đồng riêng | Không alias ngầm; xử lý execution/ref đang pending (`T11-D8`) |

### 3.3 Tái dùng và vòng đời

- Khi instance bị xoá, canonical key của nó **không** được cấp cho instance khác trong cùng `(identity, tenant)` theo đề xuất P0; nếu cần tái dùng, cần tombstone/registry và migration note (`T11-D8`). Hiện không có registry nào trong source.
- Không có transform, normalize hay casefold key: so sánh chính xác chuỗi, giống identity ([T10 §3.1](definition-identity.md#31-grammar-identity-đề-xuất-và-hiện-trạng)). Key là opaque string ở P0; `keyType` không tự thành regex hay codec.
- Definition version đổi (PATCH/MINOR/MAJOR theo C03/C11) giữ nguyên key revision vật lý; nếu migration tạo row mới cho definition version mới, đó là hợp đồng migration của T19, không phải hệ quả tự động của C04.
- Instance revision tăng mỗi lần guarded write; **không** tăng khi chỉ đổi mapping vật lý hay đổi definition version; ref cũ trở stale đúng theo rule đã có, không tự refresh.

### 3.4 Composite/global key, multi-source identity và upstream resolution

Các mục dưới là **đề xuất + trigger**, không phải tính năng đã chọn; `research/init.md §20` nêu rõ framework cung cấp abstraction nhưng **không tự giải quyết entity matching/record linkage** — developer hoặc upstream process cung cấp canonical identity ([init.md §20](../../research/init.md#L1777-L1907)).

| Chủ đề | Đề xuất P0 | Trigger xem xét lại | Ai quyết / hợp đồng mới cần gì |
| --- | --- | --- | --- |
| Composite key | Không hỗ trợ; key là một chuỗi duy nhất | Natural key gồm nhiều trường (ví dụ mã gồm tenant + mã + số thứ tự) cần được tra cứu như một đơn vị; một cột không biểu diễn được trung thực | `T11-D4`: owner chọn encoded canonical string (kèm codec/escape) hay structured key (đổi `VersionedRef.key`/API/C07); không được ghép chuỗi tùy tiện trong handler |
| Global key | Không hỗ trợ; identity luôn kèm tenant | Có upstream canonical directory/ID dùng chung cho nhiều tenant và consumer cần resolve theo ID đó | `T11-D4`: owner chọn phạm vi global và cách vẫn enforce tenant grant; global key không được phép bypass lọc tenant |
| Multi-source identity | Framework không merge; mỗi `DefinitionKey` + tenant có một key space | Một entity xuất hiện ở nhiều source/type với key khác nhau và cần một handle chung | `T11-D5`: owner chỉ định resolver (developer/upstream), nguồn sự thật, trust boundary và failure mode; source key không tự là canonical key |
| Upstream resolution | Host/upstream cung cấp key đã resolve trước khi seed; framework chỉ lưu và lọc | Cần tra cứu upstream lúc runtime, có độ trễ/thu hồi/chu kỳ refresh | `T11-D5`/`T3-D1`: hợp đồng freshness/revocation, fail closed khi resolver unavailable; không gọi upstream từ handler qua `ctx` |

Ba mục này không được dùng để hạ C04 xuống "chỉ lưu key": C04 vẫn là semantics nền tảng cho phép định danh instance trên profile đã chọn; phần mở rộng có lý do và trigger riêng.

## 4. Fixture C04 — cùng đường `query → row → ref → resolve/invoke`

<a id="fixtures"></a>

Mọi fixture dưới dùng chung declaration/handler của `examples/procurement_finance/runtime.py` và wiring của `examples/atomic_approval/wiring.py`, chạy trên profile P0 SQLite trước, sau đó lặp trên backend đối chứng S8 với `ResourceBinding`/DDL riêng ([adapter contrast §5](adapter-contrast.md#5-fixture-chung-nguyên-declaration-và-handler-khác-mapping-vật-lý)). Không serialize ref giữa hai deployment: seal của ref là nội tiến trình; ca đối chứng phát lại ref từ query trong từng deployment rồi so sánh **bộ ba logic** `(definition, key, instance_version)` và outcome. Wire ref thuộc T12.

### 4.1 F-C04-RESOLVE — ca thành công trên một đường

| Bước | Hành vi quan sát được | Bằng chứng hiện trạng | Hợp đồng S8/S9 |
| --- | --- | --- | --- |
| 1. `query` với grant đúng | Page chứa row của `procurement.purchase_order`, key logic `PO-1`, revision `1`; không có row tenant khác ở page/count | **Local:** tenant/scope pushdown trước count/page ([adapter.py:676–785](../../../src/codology/adapters/sqlite/provider.py#L676-L785)) | Lặp trên backend đối chứng; expected set/order do fixture định |
| 2. `row.as_ref()` | Ref mang `DefinitionKey`, key `PO-1`, revision `1`; tự dựng bằng constructor bị từ chối | **Local:** [test_query.py](../../../tests/test_query.py) ref tests | Ref tái phát hành ở mỗi deployment, không chuyển process |
| 3. `ctx.resolve(ref)` trong action có read set | `ResolvedObject` cùng definition/key/revision; grant hiện hành được kiểm lại | **Local:** [engine.py:690–711](../../../src/codology/engine.py#L690-L711) | Ref sai type/scope/stale → `InvokeDenied`, không trả object |
| 4. `register_mutation(..., expectedVersion=1)` → commit | Một guarded write, version thành `2`, key không đổi, ledger/outbox cùng transaction nếu có | **Local:** [test_invoke.py:348–448](../../../tests/test_invoke.py#L348-L448) | Một unit, một transaction id; replay cùng request_key không chạy lại handler |
| 5. Resolve lại ref cũ | `StalePlan`/từ chối do revision đã đổi; ref mới lấy từ query mới có revision `2` | **Local:** stale tests | Không tự refresh, không ghi đè giá trị cũ |

### 4.2 F-C04-TENANT — cùng key ở hai tenant

**Dựng:** DDL cho phép `(tenant, id)` là khóa chính thay vì `id` đơn lẻ; seed `PO-1` ở tenant A và `PO-1` ở tenant B, cùng type, cùng scope, giá trị nghiệp vụ khác nhau. Đây là **đặc tả fixture S8**, không phải schema hiện có.

| Bước | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| Query tenant A | Chỉ thấy row A; count của tenant A không tính row B | **Chưa chứng minh** schema; lọc tenant là **Local** |
| Query tenant B | Chỉ thấy row B; không lộ tồn tại của row A qua cursor/count/error | Hợp đồng S8 |
| Ref A dùng dưới grant B | `InvokeDenied`; không trả object, không ghi | **Static/Local** cho so grant + lọc; ca cụ thể S8 |
| Mutation A | Chỉ sửa row A; row B giữ nguyên key/revision/value | Hợp đồng S8 |

Ca này phân biệt "cùng giá trị key" với "cùng instance": tenant là một phần identity (§3.1), nhưng không được phép truy cập chéo. DDL hiện tại (`id TEXT PRIMARY KEY`) **không đại diện được ca này**; nếu owner không chọn uniqueness theo tenant, fixture phải được thay bằng ca từ chối tường minh và ghi lý do, không được âm thầm bỏ ca.

### 4.3 F-C04-TYPE — cùng key ở hai type

**Dựng:** `PurchaseOrder` và `Budget` đều có bản ghi `PO-1` trong hai bảng/`ResourceBinding` khác nhau, cùng tenant/scope.

| Bước | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| Query từng definition | Mỗi câu trả đúng row của definition đó, kèm `DefinitionKey` tương ứng | **Static:** provider tra resource theo identity |
| Ref order dùng để resolve budget | `InvokeDenied` vì `ref.definition != grant.definition` / ngoài read set | **Static/Local:** [engine.py:698–704](../../../src/codology/engine.py#L698-L704) |
| Hai guarded write cùng key | Mỗi câu đánh đúng bảng của nó; `rowcount == 1`; revision tăng độc lập | Hợp đồng S8 |

### 4.4 F-C04-MISSING — key thiếu trong phạm vi

| Bước | Kết quả quan sát được | Trạng thái |
| --- | --- | --- |
| Ref issued cho key không có row (đã xoá/chưa seed) | `provider.resolve` → `None`; `InvokeDenied` chung, không có row/page/count | **Local:** [engine.py:702–704](../../../src/codology/engine.py#L702-L704) |
| Ref đúng key nhưng grant sai tenant/scope | Cùng envelope `InvokeDenied`; caller không phân biệt được "thiếu" và "ngoài scope" | **Local**; giữ là thuộc tính anti-oracle |
| Handler cố ghi sau khi resolve hỏng | Không có unit/commit/ledger/outbox; state không đổi | Hợp đồng S8/S9 |

Không được thay ca này bằng "trả page rỗng", "dựng ref tay rồi resolve thử", hay thông điệp xác nhận key tồn tại ở tenant khác.

### 4.5 F-C04-DUPLICATE — key trùng trong phạm vi

**Dựng:** hai row cùng `(identity, tenant, key)` trong một scope; chạy hai biến thể: (a) schema có unique constraint, (b) schema cố tình không có để kiểm provider có fail closed hay không.

| Biến thể | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| (a) Có unique constraint | INSERT thứ hai bị chặn ở seed; fixture ghi mã lỗi và dừng trước invoke | **Chưa chứng minh** trên S8; attribute của schema, không phải framework |
| (b) Không có constraint | `fetch` phải từ chối trước count/page/ref khi phát hiện trùng; `resolve` không trả row/ref nếu không đúng một row. | **Local trên SQLite:** `fetch` ném `DuplicateKey` trước count/page (`adapter.py:799–806`); `resolve` kiểm `COUNT(*)` tenant+key và trả `None` khi khác một (`adapter.py:877–884`). Fixture/backend conformance chưa chạy trong task này; `T11-D7` còn chốt error identifier/schema policy, không còn là khoảng trống fail-closed của SQLite. |
| Guarded write khi trùng | `rowcount != 1` → `StalePlan`; rollback sạch, không ghi đè và không ledger/outbox mới | **Static/local seam** (`adapter.py:351–358`); ca fixture trùng cụ thể chưa chạy ở T05 |

Đây là ca bác bỏ bắt buộc; không được tính là thành công chỉ vì một row được chọn. SQLite hiện đã có fail-closed check ở fetch/resolve, nhưng DDL unique constraint và mã lỗi public cụ thể vẫn cần chốt/kiểm theo profile (`T11-D7`); không suy rộng sang backend khác.

### 4.6 F-C04-MAPPING — đổi physical key mapping mà key logic sống

**Dựng:** cùng declaration/handler, cùng key logic `PO-1`, cùng definition identity/version. Lần A: `table="purchase_orders"`, `key_column="id"`. Lần B (fixture mới S8): đổi tên bảng và `key_column="canonical_key"` (cùng kiểu giá trị), cập nhật DDL/seed; giữ tenant/scope/version mapping.

| Bước | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| Query A và B | Cùng bộ ba `(definition, PO-1, revision)`; values đọc theo cột mới ở B | **Static:** `key_column` nằm riêng trong binding; **chưa chạy** |
| Ref A → resolve trong A; ref B → resolve trong B | Cùng outcome; ref **không** mang tên cột/bảng | Hợp đồng S8; không chuyển ref giữa process |
| Đổi *giá trị* key `PO-1 → PO-2` | Ref cũ không resolve; cần migration/alias tường minh, không tự đổi | **Gap hiện trạng**; `T11-D8` |
| Sai/thiếu `key_column` hoặc mapping identity | `UnknownResource`/`InvalidColumn`/`UnsupportedSecureQuery`; không trả row, không ghi | **Static/Local** cho base error; ca mapping S8 |

Chỉ đổi tên cột key/version/tenant/scope và bảng là phần được phép của fixture chung T2; đổi tên cột trong `columns` (field logic) vẫn là giới hạn đã biết của `ResourceBinding`, thuộc T18 — không ngụ ý đã hỗ trợ ở đây.

## S12-T05 — Identity across host and layout changes (C04)

This section is the current M1 contract for S12-T05 and incorporates owner-approved identity semantics. It refines the earlier S7 proposal below. Approval is a design decision, **not** runtime evidence or a claim that a durable resolver exists.

### Identity and ownership contract (A1–A2)

Three identities remain separate:

| Concern | Definition / source of truth | Change meaning |
| --- | --- | --- |
| Logical definition | Author declares explicit logical type identity and definition version. The owning module is explicit metadata; its `exports` declares cross-module availability. Class name, import path, table and column are not identity or owner. | Host class/file/table rename or physical remap does not rename the logical type. Changing logical type identity is a breaking definition migration; no implicit alias or fallback. |
| Instance | Host/data owner provisions one canonical opaque key for the instance under the selected logical type and tenant. Author `keyType` is descriptive only; framework/adapter does not mint or normalize the key. | The key remains stable for the instance lifecycle and is never reused after retirement, including after physical purge; it is not a storage row number or business revision. |
| State revision | Provider-managed integer revision belongs to the instance state and is carried alongside the key in a ref. | A successful guarded mutation increments revision; changing definition version or physical mapping does not. Stale revisions refuse, never retarget. |

The logical type component is the definition's logical identity (not its version). The owner-approved uniqueness/lookup scope is exactly `(logical type, tenant, canonical key)`. Scope is an authorization/filtering constraint, **not a second namespace** and not part of instance identity. Therefore identical key strings are valid under different logical types or tenants; they collide only for the same type and tenant. Definition version is not added to uniqueness: a contract version does not create a new instance namespace. A ref still pins its exact definition version and state revision.

The author owns the definition declaration and explicit module ownership/export metadata. The host/data owner owns tenant assignment, canonical key issuance, storage mapping, uniqueness enforcement, and physical migration/restore. The adapter maps logical type/key/revision/tenant/scope to physical storage and must reject ambiguous or incompatible mappings; it cannot infer the logical type from a class/table name. Consumers receive refs through authorized reads; a key is not authority. Exact public error names/envelope depend on D12-01, but the public behavior below is required.

### Case table and negative invariants (A2–A4)

Every case is designed for the same `query → row → ref → resolve` boundary and, where applicable, a guarded write. `Observer` is an independent storage read plus relevant ledger/outbox check. “Target” means the exact logical type, tenant, key, definition version, and revision expected by the operation.

| Case / setup | Expected public outcome | Observer and negative invariant | Status / next lane |
| --- | --- | --- | --- |
| Host class/module/file rename; update class-based export entry as needed, preserve logical identity/version and data | Same logical definition lookup and same scoped instance resolve. If a declaration uses a class-name forward reference, it must be updated; otherwise Link refuses. | No duplicate instance, key rewrite, revision bump, permission increase, or target change. | Static/Local evidence exists for parts of identity/ref plumbing; this full scenario is a design oracle, not newly run. M2 author/link + M3 SQLite. |
| Physical table/key/revision/tenant/scope column remap with same logical definition, key values and data | Query/ref in the new binding resolves the same target; ref carries no physical names. | No key/revision rewrite solely for remap; no fallback to old binding; no cross-target read/write. | Mapping separation is static; rename/remap conformance is not newly run here. M2.2/M3 selected layout, then separately selected provider lane. |
| Same key in different logical types, same tenant | Both exact types resolve their own row through their own definition-bound mapping. A ref for type A presented to a type B operation is refused. | Neither query nor write returns/modifies the other type's row; independent revisions. | Current resource/ref structure supports separation, but same-value two-type scenario is not evidenced as run. M3 two-type fixture. |
| Same key in different tenants, same logical type | Each tenant sees only its own row; using tenant A's ref/grant in tenant B context is a non-revealing refusal. | No cross-tenant row/count/cursor/error oracle; neither row changes on refusal. | Tenant filtering exists locally; same-key schema fixture is not evidenced as run. M3 schema + observer. |
| Two rows with same `(logical type, tenant, key)`; include schema-enforced and deliberately unconstrained setup | Schema-enforced insert is rejected. If duplicates are discovered in an unconstrained store, query/resolve refuses; never choose first row or issue a ref. | No partial page/count/ref, no write, no ledger/outbox success. | **SQLite Local:** `fetch` raises `DuplicateKey` before count/page; `resolve` returns `None` unless tenant+key count is exactly one (`adapter.py:799–806`, `877–884`). This is bounded implementation evidence, not a newly run T05 scenario or cross-backend conformance. `T11-D7` still owns public error mapping and schema policy. |
| Retire an instance, purge its row, then attempt to issue its key to a new instance within the same `(type, tenant)` | Retirement is a distinct lifecycle transition; physical purge is explicit and host-owned, with no implicit cascade. The host rejects key reuse after retirement, even after purge. A ref to the retired/purged target refuses. | No stale identity resolves to a replacement; purge/rejection cannot mutate a replacement or advance its revision. | **Owner-selected semantics;** no tombstone/registry, purge API, retention schedule or reuse enforcement is implemented or evidenced. T04/T06 define the affected runtime cases. |
| Migrate definition or storage; old ref carries old exact type/version/key/revision | Migration runs as an explicit host-owned operation with an exact source and destination mapping. Ref resolves only if its exact target remains valid under the selected compatibility rule; otherwise refuse and require a fresh authorized query/ref. No identity/key alias is inferred. | Wrong/missing source, duplicate destination, incompatible mapping or partial migration leaves no retargeted ref and no partial committed state; verify old/new rows and execution records independently. | Existing revision/artifact-resolution evidence is bounded and not proof of this product-level migration. T13/M3 must specify compatibility and cutover. |
| Restore backup into a host/environment; then use pre-restore ref or ref aimed at another tenant/type | Restore must validate exact logical type, tenant, key uniqueness and mapping before serving. A stale/wrong-target ref is refused; client re-queries for a newly issued ref. | Restore cannot map a missing/duplicate target to “first match”, widen tenant/scope, rewind state silently, or write to another type. No partial live target after failed restore. | Restore is a planned case, not current C04 implementation evidence; M3 runner/observer and T13 compatibility contract. |
| Wrong target, missing target or stale revision at resolve/write | Refusal is non-revealing for absent/out-of-scope/wrong-type target; stale expected revision refuses. | No handler/write on failed resolution, no revision advance, no partial business row/ledger/outbox; never retry against another target. | Existing local ref/grant/revision seams exist, but the combined cases are not newly run. M3 focused negative lane. |

**Key invariants:** exact equality for canonical key (no casefold/normalization); unique key within exactly `(logical type, tenant)`; version and scope do not create additional key spaces; no key reuse after retirement, even after purge; mapping changes alone preserve logical identity and key; revision changes only on successful state mutation; exact target failure is refusal, not row selection, retargeting, empty-success masking, or partial commit.

### Trace to S12 acceptance and implementation handoff (A1, A3, A5)

| Acceptance | T05 contribution and boundary |
| --- | --- |
| A1 — trace/profile | C03/C04 and F01/F03/F10/F12 stay in the product trace. Definition ownership/export, host-issued instance identity, and adapter mapping have separate owners and seams. This narrows none of the original operational business-layer goals. |
| A2 — contract | Author declares logical type/version and module export; host issues key and tenant; adapter binds logical target and enforces uniqueness/read/write guards; consumer resolves exact ref under current grant. Error identifiers and support profile remain D12-01 decisions. |
| A3 — shared contract/two domains | Concrete types in a shared contract remain distinct logical types even when key values coincide. Same runtime/contract must handle both without type-specific consumer branching; per-type and per-tenant grants remain enforced. T05 does not decide T11 membership/composition. |
| A4 — fail closed/compatibility | Collision, stale/wrong type/tenant, duplicate, missing, incompatible migration/restore all refuse without state mutation or target substitution. Distinguish exact observed existing local behavior from these target cases; none of the proposed composite cases earns runtime PASS. |
| A5 — M2/M3 handoff | M2.1 authors and exports explicit definitions; M2.2 maps `(identity, version)` to storage and queries/resolves exact `(type, tenant, key, revision)`; M3 runs same-key cross-type/tenant, duplicate, remap, retire/purge-recreate, migrate/restore, stale/wrong-target cases with an independent observer. Use synthetic SQLite first; other provider lanes are optional, separately selected evidence. Exact APIs and no-reuse mechanism are host implementation choices, not blockers to the approved semantic contract. |

The broader product goal remains a governed, reusable business layer for applications, people, automation and AI on host infrastructure—not a key registry, CRUD surface, database replacement, or claim that design documents implement runtime semantics.

### Owner choices and existing evidence boundary

The owner-approved contract is host-provisioned canonical keys that are never reused after retirement, with scope as authorization and mapping owned by the host. The host must maintain that invariant; this does not select a tombstone/registry design. The initial profile is embedded Python with SQLite and the design must permit other backends; PostgreSQL is not required for the first profile. Public API/error names remain unsettled. D12-06's exact pin/compatibility obligations are in [Schema Evolution §9](schema-evolution.md#s12-t13-contract). Composite/global keys, multi-source entity matching and runtime upstream resolution remain unselected extensions with the triggers recorded in §3.4, not removed product goals or substitutes for the base contract.

Source/tests establish the bounded facts in §§2.1–2.4 and, for the file-backed typed-read SQLite path, durable host issuance, exact `(logical type, tenant, key)` uniqueness, refusal after retirement/purge, non-cascading explicit purge, and identity preservation through a physical key mapping change ([S13-T02 evidence](../../../artifacts/sprint-13/tasks/S13-T02-A2.md)). They do **not** establish durable locator resolution across restart/hosts, other-backend conformance, or migration/restore semantics. No runtime behavior is changed or newly claimed by this S12 design.

### Focused document checks

- Cross-reference S12-T05 and A1–A5 in `docs/sprint-plans/sprint-12.md` and record the corresponding trace above; the sprint table's `[~]` status remains Main-owned.
- Reconcile the owner-approved triple with the legacy S7 text: definition version stays outside uniqueness; scope is an authorization filter, not a second namespace; duplicate rejection exists in the current SQLite adapter, while cross-backend conformance and non-reuse remain unproven runtime behavior.
+ Cross-reference S12-T05 and A1–A5 in `docs/sprint-plans/sprint-12.md` and retain Main-owned plan status.
+ Keep the owner-approved triple consistent with the legacy S7 text: definition version stays outside uniqueness and scope remains an authorization filter. Verify links and keep existing SQLite duplicate refusal separate from durable issuance, non-reuse, and cross-backend runtime evidence.
- Verify relevant links to definition identity, mapping, sprint plan and source files against the existing file paths; check table rows cover rename/remap, type/tenant collisions, delete/recreate, migrate/restore and stale/wrong target.
- No automated runtime/test/build was run: documentation-only contract work; no new executable behavior or test assertion is warranted.

**Related references:** [Sprint 12 T05/A1–A5](../../sprint-plans/sprint-12.md#atomic-tasks) · [Definition identity](definition-identity.md) · [Logical-to-physical mapping](logical-physical-mapping.md) · [ObjectRef](object-ref.md) · [T05 task evidence](../../../artifacts/sprint-12/tasks/S12-T05.md)
## 5. Bảng quy tắc C04

<a id="rules"></a>

| ID | Quy tắc | Hiện trạng | Đề xuất | Ai enforce | Sprint |
| --- | --- | --- | --- | --- | --- |
| C04-R1 | Key là chuỗi do adapter đọc, không do class/file/bảng suy ra | Enforced ở ref (`str`, không rỗng) | Giữ; không sinh key trong framework | Adapter/query | S8 |
| C04-R2 | `keyType` là descriptive, không enforce grammar | Enforced (chỉ kiểu/chuỗi khác rỗng) | Giữ trừ khi owner chọn grammar (`T11-D1`) | Declaration/Load nếu chọn | S9 |
| C04-R3 | Uniqueness theo `(identity, tenant, key)`, không theo definition version | Chưa có hợp đồng; unique do DDL mẫu | Enforce ở schema + provider fail closed | Host schema + adapter | S8 |
| C04-R4 | Khác type hoặc khác tenant thì cùng key là hợp lệ | Cấu trúc tách identity/tenant; chưa có fixture | Giữ; fixture F-C04-TENANT/TYPE | Provider + engine | S8 |
| C04-R5 | Scope là policy, không phải identity mặc định | Scope nằm trong lọc read | Giữ; nếu đổi là `T11-D2` | Host grant + query | S8 |
| C04-R6 | Key do host/upstream cấp; adapter map sang cột vật lý | Seed/host config | Giữ; cấm caller tự khai key làm authority | Host/upstream + adapter | S8 |
| C04-R7 | Ref carries key + revision and grants no authority; resolve checks current grant | Enforced for in-process refs | Keep live authorization; long-lived workflows require a separate durable host-resolvable identity; no public wire shape selected | Engine/query + host |
| C04-R8 | Instance revision tăng khi ghi, không đổi theo definition version/mapping | Enforced | Giữ; stale → `StalePlan`, không ghi đè | Adapter/engine | S8 |
| C04-R9 | Key trùng trong scope phải fail closed, không chọn row đầu | **SQLite Local:** `fetch` raises `DuplicateKey`; `resolve` returns `None` unless tenant+key count is one | Keep fail-closed; confirm DDL uniqueness and map stable public error per profile (`T11-D7`) | Adapter | S8/M3 |
| C04-R10 | Never reuse a host-provisioned key in `(identity, tenant)` after retirement, including after purge | Not enforced by current source | Host must maintain no-reuse; exact tombstone/registry or equivalent mechanism is not selected | Host/migration |

## 6. Quyết định owner cần chốt

<a id="owner-decisions"></a>

The following T11-D* rows are a historical S7 decision inventory. Current S12 identity semantics are recorded in §S12-T05 and the decision log; a remaining implementation/API detail is not a reason to treat the approved non-reuse rule as pending.

| ID | Quyết định | Đề xuất / trạng thái | Trigger / lý do cần chốt | Không được suy ra |
| --- | --- | --- | --- | --- |
| T11-D1 | `keyType` có thành grammar được enforce không | P0 descriptive; nếu chọn thì validate dạng ở Load/adapter | Cần format ổn định giữa nhiều host/upstream | Các giá trị `"PO"`/`"B"` hiện có đã là contract |
| T11-D2 | Phạm vi duy nhất: `(identity, tenant, key)` hay có thêm `scope` | Đề xuất không gồm scope | Chốt trước fixture F-C04-TENANT; đổi scope không đổi thực thể | Scope của `ReadGrant` tự định nghĩa instance |
| T11-D3 | Nguồn cấp key: host/upstream hay framework sinh | P0 host/upstream, framework không sinh | Cần owner dữ liệu chịu trách nhiệm bất biến key | `keyType` tự sinh key |
| T11-D4 | Composite/global key | P0 không; trigger ở §3.4 | Có natural key nhiều trường hoặc upstream canonical ID dùng chung cho nhiều tenant | Ghép chuỗi trong handler là đủ |
| T11-D5 | Multi-source identity và upstream resolution | P0 không merge; developer/upstream resolve trước khi seed | Nhiều source cùng một thực thể; cần freshness/revocation lúc runtime | Framework tự entity matching hay gọi upstream từ `ctx` |
| T11-D6 | Encoding key logic ↔ cột vật lý và đổi tên cột | `str(value)` tất định; đổi tên cột key/version/tenant/scope được, field column remap do T18 | Fixture F-C04-MAPPING/S8 | Đổi giá trị key là rename host |
| T11-D7 | Điểm phát hiện trùng key và mã lỗi | SQLite đã fail-closed trước page/ref; schema unique + provider fail closed vẫn là target chung | Public error identifier/envelope, schema policy và cross-backend conformance | Chọn một row là "xử lý" trùng |
| T11-D8 | Tái dùng/đổi giá trị key, tombstone và pending ref | P0 không tái dùng; đổi giá trị là migration có hợp đồng | Cần xử lý execution/ref đang pending ở S10 | Alias ngầm hay ref cũ tự follow |
| T11-D9 | Chính sách stale cho ref sau migration definition version | Ref gắn definition version; migrate sang ref mới do query phát hành | S10 compat consumer cũ | `allow_version_change` nội bộ là public license |

The remaining T1-D*, T2, T3-D*, T4-D*, T8-D*, T9-D*, T10-D* choices remain with their task owners; C04 does not choose key grammar, public wire ref, general mapping API or migration implementation.

## 7. Tự đối chiếu S7-T11

<a id="traceability"></a>

| Tiêu chí S7-T11 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Canonical key, phạm vi duy nhất, ai cấp/ánh xạ | §2.2, §2.3, §3.1–3.2, C04-R1–R6 | Hiện trạng + đề xuất; chưa có owner duyệt |
| Reuse và ranh giới với definition version/instance revision | §2.4, §3.3, C04-R8/R10, T11-D8/D9 | Bốn version tách rõ; reuse chưa enforce |
| Fixture cùng key khác tenant/type | §4.2, §4.3 | Đặc tả S8; DDL hiện tại chưa đại diện ca tenant |
| Fixture key thiếu/trùng trong phạm vi | §4.4, §4.5 | Local cho fail closed/guard; trùng là gap đã ghi |
| Fixture đổi physical key mapping | §4.6 | Static + hợp đồng S8; đổi giá trị key là migration |
| Quyết định/trigger composite, global, multi-source, upstream | §3.4, T11-D4/D5 | Đề xuất + trigger, không tự chọn công nghệ |
| Tách hiện trạng/hợp đồng/quyết định owner | §1.1, cột trạng thái §2/§4, §6 | Tuân thủ; không ca S8/S9 nào ghi đã chạy |
| Không hạ C04, không implementation/release claim | §1.3, §8 | C04 giữ là nền tảng; không PASS |

## 8. Non-claims và liên kết

<a id="non-claims"></a>

**Non-claims**

- Không có canonical key grammar, unique constraint đa tenant, duplicate detection, composite/global key, upstream resolver, alias hay tombstone nào được cài đặt/chứng minh trong Sprint 7.
- Các fixture §4 là đặc tả; bằng chứng Local chỉ là source/test đã có. F-C04-TENANT cần DDL mới; F-C04-DUPLICATE (b) có fail-closed guard trong SQLite nhưng fixture cụ thể và backend conformance chưa chạy; F-C04-MAPPING chưa chạy ở hai deployment.
- SQLite từ chối traversal `navigable` vẫn là hồi quy an toàn, không thay ca `query → row → ref → resolve/invoke` và không dùng để suy cardinality ([adapter-contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite)).
- Không đổi profile P0, không thêm capability, không xoá mục tiêu F/C, không sửa status plan, không commit/push/checkpoint; không đánh PASS cho C04, F01/F03/F10, runtime, production hay release.
- Không dùng ngưỡng số hay lựa chọn công nghệ chưa duyệt để đánh fail; mọi `T11-D*` là đề xuất.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận F/C](../../product-readiness.md#ma-tran-core-ontology)
- [Profile sản phẩm](product-scope-profile.md) · [Đối chứng adapter](adapter-contrast.md) · [Mô hình tin cậy](trust-model.md) · [Object model](object-model.md) · [Definition identity](definition-identity.md) · [Evolution & cross-domain](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning)
- [Nguồn §20](../../research/init.md#L1777-L1907) · [Developer contract](developer-contract.md) · [Consumer contract](consumer-contract.md)
- Source: [primitives](../../../src/codology/declarations/primitives.py) · [query](../../../src/codology/read/query.py) · [engine](../../../src/codology/engine.py) · [adapter](../../../src/codology/adapters/sqlite/provider.py) · [ledger](../../../src/codology/ledger.py) · [resume](../../../src/codology/resume.py)
- Test/fixture: [test_invoke](../../../tests/test_invoke.py) · [test_query](../../../tests/test_query.py) · [wiring](../../../examples/atomic_approval/wiring.py) · [database](../../../examples/atomic_approval/database.py) · Worker record: [S7-T11](../../../artifacts/sprint-7/s7-t11-worker.md)
