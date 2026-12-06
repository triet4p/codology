# Property, Type and Metadata — Supported, Descriptive, Enforced, Deferred (C02)

*Đề xuất cho S7-T9, **chưa được owner duyệt và chưa tạo bằng chứng runtime mới**. Tài liệu phân loại bốn mức supported/descriptive/enforced/deferred cho native/domain type, required/nullable/default, units, description, sensitivity, read-only/writable, derivation và freshness/provenance. Phần "hiện trạng" chỉ trích source và test đã có; phần "hợp đồng S9" là tiêu chí cần chứng minh, không phải kết quả đã chạy. Trọng tâm là fixture valid/missing/null/wrong type và ca field hạn chế bị deny ở projection/filter/order/count/metadata/error, hoặc bị từ chối toàn capability khi không enforce an toàn. Không cài đặt runtime, không thêm backend, không đánh PASS cho C02, runtime, production hay release.*

## 1. Cách đọc, phạm vi và non-claims

### 1.1 Bốn nhãn trạng thái và ba lớp bằng chứng

| Nhãn | Nghĩa | Không được suy ra |
| --- | --- | --- |
| **Supported** | Có bề mặt public hoặc khai báo được framework chấp nhận hôm nay, kể cả khi chỉ là metadata tĩnh | Có khai báo đồng nghĩa có enforcement runtime |
| **Descriptive** | Có nghĩa business được mô tả trong tài liệu/hợp đồng nhưng framework không dùng nó để quyết định hành vi | Mô tả đồng nghĩa contract kiểm được |
| **Enforced** | Có hành vi fail closed hoặc có giá trị bị kiểm tại runtime, kèm bằng chứng Local đọc được từ source/test | Kiểu của giá trị predicate đồng nghĩa kiểu property đã khai báo |
| **Deferred** | Chưa có cơ chế; cần trigger hoặc quyết định owner | Deferred đồng nghĩa non-goal hoặc đã bị loại khỏi mục tiêu gốc |

Bằng chứng dùng ở khắp tài liệu: **Static** (khai báo/source), **Local** (hành vi có test SQLite hiện có), **Chưa chứng minh** (đọc mã thấy gap, chưa có test), **Đề xuất S9** (hợp đồng sẽ kiểm).

Ba nguyên tắc khi đọc bảng ở §2–§5:

1. **Annotation map không phải schema runtime.** `ObjectType.properties` là mapping các annotation viết nguyên văn, không phải kiểu đã resolve, không mang required/nullable/default hay unit.
2. **"Cột nằm trong mapping" không phải "field được phép đọc".** `ResourceBinding.columns` quyết định cột được SELECT; grant hiện chỉ có definition-level permission và tenant/scope, không có policy theo field.
3. **Không fallback sang lọc client.** Khi provider không pushdown được policy field một cách an toàn, từ chối capability; không trả page đã lọc sau, count rỗng hay page một phần.

### 1.2 Phạm vi C02 và ranh giới với task khác

**Trong phạm vi:**

- Bảng Supported/Descriptive/Enforced/Deferred cho chín nhóm metadata của C02.
- Chỉ rõ chỗ hiện trạng dừng lại: annotation tĩnh, kiểu scalar của predicate, `MinorMoney` với currency pinned, mapping cột vật lý.
- Fixture valid/missing/null/wrong type cho value và property.
- Hợp đồng deny theo field cho projection, filter, order, count, metadata, error và cursor; phương án từ chối toàn capability.
- Quyết định owner cần chốt trước S9, kèm trigger cho phần defer.

**Ngoài phạm vi (task khác quyết định):**

| Concern | Task | Tài liệu này chỉ nêu ràng buộc |
| --- | --- | --- |
| Hình dạng Object đã resolve, `values` public, `issue()` | C01 / S7-T8 (`object-model.md`) | Không đổi shape handle; `values` đang key theo cột vật lý và chưa validate theo annotation |
| Tập `Value`/codec tối thiểu, FX và unit conversion | C08 / S7-T13 | `MinorMoney` codec hiện có là ca cụ thể, không phải generic codec hay đổi đơn vị |
| Identity/version definition và semantic diff | C03/C11 / S7-T10, S7-T19 | Metadata đổi có thể là breaking; không tự xếp hạng PATCH/MINOR/MAJOR |
| Mapping logical → physical hai lớp | C12 / S7-T18 | Tên field logic hiện bằng tên cột vật lý; field restriction cần mapping rõ trước khi enforce |
| Link traversal/cardinality | C05/C06 / S7-T14, S7-T15 | Không dùng traversal thành công để thay ca field deny; SQLite refusal là hồi quy an toàn |
| Query operator, aggregate và consistency | C10 / S7-T17 | Chỉ bàn field-level trong filter/order/count hiện có; aggregate mở rộng do T17 |
| Error envelope versioned, support matrix | T4, T3-D6 | Mã lỗi field-level là đề xuất; redaction chưa có cam kết |

Ràng buộc kế thừa: [profile sản phẩm](product-scope-profile.md) giữ property/type/metadata tối thiểu là nền tảng và giao bảng supported/enforced cho T9; [mô hình tin cậy](trust-model.md) ghi property-level access và error redaction là khoảng trống (T3-D6); [object model](object-model.md) giao riêng phần property validation cho C02 (T8-D7).

### 1.3 Non-claims

- Không thay đổi `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime trong Sprint 7.
- Không fixture nào được chạy mới. Cột **Local** trích test/source đã có; cột **Đề xuất S9** là tiêu chí phải chứng minh sau.
- Không tuyên bố property type đã validate, field-level policy đã enforce, metadata đã render có phân quyền, derived value đã tính hay provenance đã có.
- Không đánh PASS cho C02, F01/F02/F03, runtime, production hay release; không thay thế quyết định owner hay status của sprint plan.

## 2. Hiện trạng: annotation, value và field đi qua query thế nào

### 2.1 Annotation map là metadata tĩnh

`Declaration._freeze` ([primitives.py](../../../src/codology/declarations/primitives.py)) lấy `raw_annotations(cls)` rồi giữ lại các tên không nằm trong `DECLARATION_FIELDS`, bỏ các tên có giá trị là `Link` subclass, và đóng vào `MappingProxyType`. `raw_annotations` ([annotations.py](../../../src/codology/declarations/annotations.py)) trả annotation **viết nguyên văn**, không evaluate — nên `Budget.properties == {"limit": "Money", ...}` như [test declarations](../../../tests/test_declarations.py) ghi nhận.

| Hình dạng hôm nay | Bằng chứng | Điều chưa có |
| --- | --- | --- |
| `identity`/`version` bắt buộc, không suy từ tên class; `keyType` là chuỗi tùy chọn hoặc `None` | Static/Local: `_require_text`, `ObjectType.__init_subclass__`, test declarations | Grammar/namespace (C03), sinh key (C04) |
| `properties` là mapping tên → annotation thô; `Value` cho phép identity/version là `None` | Static/Local: `Declaration._freeze`, `Value` | Resolve kiểu runtime, required/nullable/default, unit, description, sensitivity |
| `DECLARATION_FIELDS` chỉ chứa khai báo điều khiển (identity, version, properties, links, exports, params, reads/writes/calls, permission, commitRequirement, approval, effects, result, payload, dedupKey) | Static: `primitives.py` | Không có namespace riêng cho metadata; tên metadata viết dạng annotation sẽ lọt vào `properties` như một property |
| `Link` kiểm target/cardinality/traversal; `ObjectRef[T]` kiểm target | Static/Local: `_validate_target`, test declarations | Không kiểu hóa value property |

Hệ quả: một câu như `amount: Money = ...` cho thấy **tên** kiểu, không tạo descriptor, không validate value và không cấp quyền đọc field đó. Việc thêm từ khóa dạng annotation (ví dụ `required: bool`) hiện cũng chỉ tạo thêm một mục trong `properties`; bảng §3 vì thế không suy trạng thái từ "có annotation".

### 2.2 Cái đang được kiểm ở cửa query/write — và cái không được kiểm

| Cửa | Kiểm có thật hôm nay (Local) | Không kiểm / gap |
| --- | --- | --- |
| `Comparison.__post_init__`, `_validate_predicate` ([query.py](../../../src/codology/read/query.py)) | `op` thuộc sáu phép so sánh; value là `None`/`str`/`int`/`MinorMoney`, loại `bool`; sai → `UnsupportedSecureQuery` | Không so với kiểu property đã khai; không biết required/nullable/units của field |
| `_is_scalar` | Kiểu của **giá trị predicate**, không phải kiểu cột hay kiểu declaration | `bytes` bị loại dù adapter `_encode` chấp nhận ở cửa write; không có kiểu domain tổng quát |
| `OrderBy.__post_init__` | `field` là text không rỗng, `direction` là `asc`/`desc` | Không kiểm field có khai báo hay field có được phép đọc; sai cột để lỗi driver thoát ra |
| `_pushdown_predicate`, `_encode` ([adapter.py](../../../src/codology/adapters/sqlite/provider.py)) | Field phải nằm trong `readable` (tập cột được SELECT); op có map SQL; write nhận `int/str/bytes/None/MinorMoney`, chặn `bool`, khóa currency bằng `CurrencyMismatch` | Không có policy theo field; không validate mọi cột đọc được |
| `SQL` fetch | Tenant/scope và predicate đi vào `WHERE` trước page và `COUNT(*)`; order column được SELECT và là tie-break cùng key; cursor gắn definition/grant/predicate/order/traverse | `QueryRow.values` chứa cả cột tenant/scope/order và mọi `binding.columns`; field hạn chế không bị loại |
| `QueryRow.issue` | Seal nội tiến trình; `key` ép `str`, `instance_version` ép `int`; values là mapping chỉ đọc | Values lấy nguyên record của SQLite, không ép theo annotation; `issue()` là classmethod public |
| Ghi qua UoW | Field phải nằm trong cột adapter đã map; guard + version trong một `UPDATE`; `rowcount` sai → `StalePlan` | Không phân biệt field read-only/writable; `expectedVersion` là state revision, không phải freshness |

Kết luận quan trọng: `MinorMoney` và `_is_scalar` là **kiểu của giá trị trong một ca cụ thể**, không phải property contract. Một cột `approved_amount` chứa text vẫn có thể đi vào `QueryRow.values` hôm nay; ngược lại một predicate `bool` bị từ chối dù logic domain có thể mong muốn boolean. Hai hướng sai này đều là gap cần chốt ở S9, không phải hành vi đã an toàn.

### 2.3 Đường field từ declaration tới physical row

`ResourceBinding` ([adapter.py](../../../src/codology/adapters/sqlite/provider.py)) giữ `identity`, `version`, `table`, `columns`, `key_column`, `version_column`, `currency`, `tenant_column`, `scope_column` và `links`. `fetch`:

1. Chọn `binding` theo identity + version; sai hoặc thiếu → `UnsupportedSecureQuery`.
2. Từ chối mọi `traverse`: link không map, link `internal`, và cả link `navigable` vì không có pushdown đạt conformance — [test query](../../../tests/test_query.py) kỳ vọng refusal, đây là hồi quy an toàn.
3. `selected = key, version, *columns, tenant, scope, order` (loại trùng). Đây là tập `readable` dùng cho predicate.
4. `WHERE tenant = ? AND scope IN (...)`, cộng predicate đã pushdown; `COUNT(*)` dùng cùng `filtered_where`; trang dùng `ORDER BY order, key` và cursor vị trí mờ.
5. `QueryRow.issue(..., {name: record[index] ...})` trả values theo **tên cột vật lý**.

Không có bước nào trong luồng trên đọc policy theo field. `ReadGrant` mang `principal`, `definition`, `tenant`, `scopes`, `permission`; một caller có grant hợp lệ có thể dùng bất kỳ cột nào nằm trong `binding.columns` làm filter/order/projection. Đây là mô tả hiện trạng, không phải tuyên bố an toàn — phần §4 định nghĩa hợp đồng phải bổ sung.

<a id="trang-thai"></a>

## 3. Bảng trạng thái C02: supported / descriptive / enforced / deferred

Cột **Enforced** chỉ ghi nhận bằng chứng Local có thật. Cột **Đề xuất S9 / trigger** là hợp đồng, không phải việc đã làm.

| Nhóm metadata | Supported (bề mặt hôm nay) | Descriptive (nghĩa business) | Enforced (Local) | Đề xuất S9 / trigger |
| --- | --- | --- | --- | --- |
| **Native/domain type** | Annotation thô trong `properties`; scalar `str/int/None/MinorMoney` ở predicate; `Value` subclass là shape tĩnh | `Money`, `EmailAddress`, `DateRange` trong thiết kế; property "luôn có kiểu" ([developer contract](developer-contract.md)) | Kiểu value predicate (`_is_scalar`), chặn `bool`; `MinorMoney.minor` là int, từ chối float/`Decimal` lossy qua `from_decimal`; currency pinned ở write | Chọn tập kiểu native tối thiểu và resolve annotation thành contract type; validate value khi read/write theo declaration; trigger: use case ngoài scalar/`MinorMoney` → C08/T13 |
| **Required / nullable / default** | Không có khai báo chuyên biệt; annotation tên bất kỳ lọt vào `properties` | "Required/Optional = nullability và required fields" ([meta-model §19](../05-ontology-meta-model.md#sec-19)); author contract nói khai `required` khi cần | Không có; `NULL` đọc nguyên vào values, write chấp nhận `None` qua `_encode` | Chốt grammar, nơi validate (load/link hay runtime) và kết quả `NULL` vi phạm; trigger: profile có field bắt buộc thực sự |
| **Units** | `MinorMoney(currency, minor)`; `ResourceBinding.currency` pin một currency; `Comparison` so đúng minor | Ngưỡng tiền phải nêu đơn vị; `comparisonUnit`/`normalized_amount` trong developer contract | `CurrencyMismatch` khi write/predicate sai currency; `from_decimal` từ chối scale lossy | Chỉ định units cho kiểu khác money và nơi gắn unit; FX/đổi đơn vị là lựa chọn riêng → C08/T13, không tự suy từ `ATOMIC` |
| **Description** | Không có field metadata; text trong docstring/hợp đồng | Business meaning cho human và AI ([meta-model §19](../05-ontology-meta-model.md#sec-19)) | Không có | Nếu export metadata, description phải đi theo field policy và bản quyền introspection; trigger: consumer/AI cần discovery → F02/S10, T1 AI discovery là D |
| **Sensitivity** | Không có khai báo framework; ví dụ domain dùng `sensitivity` trong predicate/payload của break-glass | Phân loại dữ liệu nhạy cảm là nhu cầu đã nêu trong trust model | Không có property-level access; error chưa redaction cam kết (T3-D6) | Chốt taxonomy, nguồn policy do host, và deny ở mọi bề mặt §4; trigger: field nhạy cảm thật cần chặn trước S9 |
| **Read-only / writable** | `reads`/`writes` ở Action là theo ObjectType; `Function` read-only theo thiết kế; UoW là theo resource | "writable/read-only" được nêu là metadata cần nghiên cứu ([meta-model §21](../05-ontology-meta-model.md#sec-21)) | Chỉ enforce mức resource: ghi ngoài `writes` → `DENIED`; field-level read-only không bị chặn | Chốt field-level writable/read-only và chỗ kiểm (`bind_action` hay mutation gate); trigger: action được phép ghi object nhưng không được ghi một số field |
| **Derivation** | Không có runtime derive; `Function` và `normalized_amount` là thiết kế | Derived property/computed view có nghĩa riêng; khác freshness của input | Không có | Chốt ai tính, khi nào, có đưa vào `QueryRow.values` không và policy của field nguồn; trigger: derived view cần đưa vào contract → C08/C10 |
| **Freshness** | `instance_version` là state revision, không phải freshness; ref/handle không tự refresh | Property từ ML model không cùng freshness với property ERP ([meta-model §21](../05-ontology-meta-model.md#sec-21)) | Optimistic concurrency (`StalePlan`) chỉ phát hiện state đổi giữa resolve và commit | Định nghĩa nguồn/thời điểm và cách consumer biết stale; trigger: yêu cầu temporal/realtime; không gọi revision là temporal history (T8-D5) |
| **Provenance** | Không có trong metadata declaration hay ledger field-level | Audit/provenance là mục tiêu F09 nhưng schema field-level chưa chốt | Ledger/decision/effect có record, không có provenance theo property | Chốt correlation actor–tenant–revision–field nếu cần giải thích quyết định; trigger: audit/AI giải thích → F09/S11 |

<a id="enforcement-layer"></a>

### 3.1 Ai enforce ở lớp nào

| Lớp | Vai trò đề xuất | Ca âm tính | Bằng chứng hiện trạng |
| --- | --- | --- | --- |
| Host | Cấp field policy gắn với `Principal`/`ReadGrant`; sở hữu taxonomy sensitivity và nguồn tươi | Host cấp policy sai, không thu hồi được | Static/Local: host dựng principal/grant; T3 §4.1 |
| Declaration/load | Chấp nhận grammar cho required/nullable/default/unit/description/sensitivity/read-only/derivation | Tên metadata trùng property, khai sai kiểu metadata | Static: `DECLARATION_FIELDS`; chưa có grammar |
| Engine query gate | Kiểm field policy **trước** adapter: projection, filter, order, count, cursor | Field bị hạn chế lọt vào `QueryRequest`/`QueryRow` | Local: authorize/target/predicate/cursor có kiểm, field policy không có |
| Adapter/provider | Pushdown policy trong cùng câu SQL đã lọc; nếu không được thì từ chối capability | Provider trả cột bị chặn, count ngoài policy, lỗi SQL lộ tên cột | Local: tenant/scope/predicate pushdown; field policy chưa có; SQLite traversal refusal làm tiền lệ |
| Author/handler | Dùng field đã resolve, không đọc raw `values` hay ghi field read-only | Handler đọc cột nhạy cảm qua `values` | Local một phần: `values` public, "không dùng raw row API" là quy ước (T8-D3) |
| Consumer/introspection | Chỉ thấy field được phép; error không xác nhận tồn tại | Metadata/count/error dùng để suy field bị chặn | Chưa chứng minh; T3-D6, F02 |

## 4. Hợp đồng field-restriction: deny từng thao tác hoặc từ chối capability

### 4.1 Trust boundary và nguồn policy

- Policy field do **host** cung cấp, gắn với `(principal, tenant, definition identity/version, field)`; engine kiểm giá trị nhận được tại cửa query và introspection, không tự refresh (T3-D1).
- `ReadGrant` hiện tại là definition-level. Đề xuất mở rộng hoặc bổ sung một field policy object; cho đến khi owner chốt, không được coi "có grant" là đủ để đọc mọi cột đã map.
- `QueryRow`/`VersionedRef` không mang quyền; deny ở query không được bù bằng resolve hay invoke (T8, C07).
- Adapter phải thực thi cùng policy trong câu SQL đã lọc. Không có pushdown đạt conformance thì từ chối capability, kể cả khi engine có thể lọc sau — nghiêm cấm client-side postfilter không có biên (product readiness §phương pháp 2, T3 §4.2).

### 4.2 Ca deny theo bề mặt

Kết quả "deny" dưới đây là **hợp đồng S9**. Mã cụ thể (`FieldDenied` mới hay dùng lại `ReadDenied`/`UnsupportedSecureQuery`) là quyết định T9-D7; điều bắt buộc là fail closed và không lộ thông tin field.

| Bề mặt | Ca field hạn chế | Kết quả mong đợi S9 | Hiện trạng đọc được |
| --- | --- | --- | --- |
| Projection | `tax_id` nằm trong `binding.columns` nhưng principal không có quyền đọc | Field không xuất hiện trong `QueryRow.values`, hoặc toàn query bị deny; adapter không được SELECT cột đó | Local: mọi `columns` đều vào `selected` và values |
| Filter | `Comparison("tax_id", "==", value)` | Từ chối trước pushdown; không page, không count, state không đổi | Local: field thuộc `readable` là đủ để pushdown |
| Order | `OrderBy("tax_id")` | Từ chối trước adapter; không cột order bị lộ qua `SELECT`/`ORDER BY`/cursor | Local: chỉ kiểm text + direction; adapter thêm cột vào `selected` |
| Count | `count_requested=True` với predicate/scope chạm field hạn chế | Không trả count; deny count hoặc cả query; không suy cardinality từ page/cursor | Local: `COUNT(*)` trên `filtered_where`, không có field policy |
| Metadata | Introspection liệt kê `properties`, description, unit, sensitivity của field bị chặn | Chỉ trả field được phép; không lộ tên/kiểu/đơn vị của field bị chặn | Static: `properties` là annotation map public; chưa có introspection phân quyền |
| Error | Deny do field bị chặn, sai kiểu hoặc cột thiếu | Envelope chung, không chứa tên cột, SQL, tenant, value hay xác nhận tồn tại; caller fail closed | Gap: lỗi `sqlite3` có thể thoát ra (T8 T4); `CurrencyMismatch` nêu cụ thể currency/policy |
| Cursor | Cursor mang scope có predicate/order trên field đã bị thu hồi quyền | `InvalidCursor` hoặc deny; không dùng cursor cũ để đọc lại field | Local: scope gồm predicate/order/traverse; grant đổi làm scope đổi, nhưng policy field chưa nằm trong scope |

### 4.3 Từ chối toàn capability

Khi provider không bảo đảm ba điều — (1) policy field được áp trong cùng `WHERE` trước `COUNT(*)` và pagination, (2) projection loại được cột bị chặn mà không use SELECT `*`, (3) error do adapter không lộ schema — thì từ chối **toàn capability đọc** của definition/field đó (`UnsupportedSecureQuery` hoặc mã tương đương đã chốt), không:

- trả page rỗng kèm count thật;
- trả row một phần rồi lọc ở client;
- mask value bằng `None` trong khi vẫn SELECT cột nhạy cảm;
- đổi sang definition khác, bỏ predicate hoặc coi ca deny là traversal thành công.

SQLite từ chối cả link `navigable` là tiền lệ: refusal là hồi quy an toàn. Ca field deny ở S9 cũng phải có observed result (`ReadDenied`/`UnsupportedSecureQuery`/mã mới, không row/count/metadata), không chỉ là nhận xét thiết kế.

### 4.4 Hợp đồng error và redaction

Đề xuất một mã field-level duy nhất cho mọi bề mặt trên để caller không phân biệt "field không tồn tại", "field tồn tại nhưng bị chặn" và "field sai kiểu". Chi tiết message do owner chốt cùng T3-D6 và [chính sách chất lượng](quality-compatibility-policy.md); version của envelope thuộc S10. Trước khi có mã mới, fail closed bằng `ReadDenied` hoặc `UnsupportedSecureQuery` đều được phép, miễn không lộ field. Không coi thông điệp `DENIED` chung hiện tại là redaction đã đầy đủ.

### 4.5 Lát cắt S9 đã chạy tại cửa query

Phần này mô tả hành vi đã có bằng chứng Local, không đổi các hợp đồng §4.1–§4.4. `issue_query_policy()` chụp authority hiện hành của host cho một `(principal, tenant, DefinitionKey)` và trả `QueryPolicy` có `revision` bắt nguồn từ các operation/field đang được phép. `query(policy=...)` kiểm policy trước khi gọi provider: projection dùng allow-list để loại field khỏi `QueryRow.values`; predicate và order dùng field phải nằm đúng operation của chúng; `count_requested` cần operation `count`; mọi request có thể phát hành hoặc tiếp tục cursor cần operation `cursor`. `aggregate` chỉ là operation được đặt tên trong hợp đồng, chưa có entry point công khai và không được suy từ `count`.

`query_projection()` dựng policy từ `FieldAuthority` đã có của T03, nên cùng một field grant tiếp tục áp cho filter/sort/projection, trong khi count/cursor đi theo grant đọc định nghĩa. Revision policy nằm trong scope cursor: thu hồi field hoặc operation làm cursor cũ `InvalidCursor` (hoặc deny trước decode). Mọi deny ở cửa `query` dùng một thông điệp tĩnh, không kèm tên field, giá trị canary, count hay cursor. Fixture SQLite trong `tests/test_query_policy.py` đối chiếu hai canary allowed/denied trên hai cơ sở dữ liệu chỉ khác field ẩn để quan sát set/thứ tự/count/cursor/error; authority thiếu, thu hồi hoặc ném lỗi đều dừng trước provider và state không đổi.

**Giới hạn đã quan sát:** SQLite file-backed và authority trong process; adapter vẫn chọn các cột đã map nên việc loại field diễn ra ở engine sau khi provider trả row, chưa phải suppress cột trong câu SQL; chưa có live host policy, aggregate mở rộng, cross-request snapshot hay bằng chứng PostgreSQL; `__repr__`/inspect chỉ an toàn với dữ liệu đã đi qua cửa có policy.

<a id="fixtures"></a>

## 5. Fixture C02: valid / missing / null / wrong type và field deny

Các fixture dưới là **đặc tả hành vi cần kiểm**, không phải test đã chạy. Cột **Local hiện có** trích test/source; cột **Đề xuất S9** là kết quả mong đợi.

### 5.1 Khai báo và thiết lập dùng chung

```python
class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"

    status: str
    approved_amount: MinorMoney
    note: str | None
    tax_id: str
```

`tax_id` là field hạn chế theo **field policy do host cấp**, không phải thuộc tính khai báo trong `ObjectType` hôm nay. Bảng `purchase_orders` map bằng `ResourceBinding` với `columns=("status", "approved_amount", "note", "tax_id", "created_at")`, `currency="USD"`, `tenant_column="tenant"`, `scope_column="scope"`. Principal `alice` tenant `A` có grant đọc definition và scope `team1`, nhưng policy không cho đọc `tax_id`.

### 5.2 Fixture F-C02-VALID — value hợp lệ đi được toàn đường

| Bước | Hành vi | Đề xuất S9 | Local hiện có |
| --- | --- | --- | --- |
| 1 | Query có `status == "APPROVED"`, order `created_at`, `count_requested=True`, field policy cho phép các field này | Page, count và cursor nhất quán trên cùng tập đã lọc | Có: pushdown tenant/scope/predicate trước count/page ([test query](../../../tests/test_query.py)) |
| 2 | Predicate `approved_amount == MinorMoney(..., "USD")` | So đúng minor unit, currency khớp binding | Có: `test_exact_money_predicate_is_pushed_down` |
| 3 | Handler đọc `order.status`, `order.approved_amount` qua tên property; ghi qua `register_mutation` với `expectedVersion` | Value đúng kiểu đã resolve; ghi guarded một commit | Local một phần: field đọc được theo tên, nhưng chưa validate theo annotation (T8-D7) |
| 4 | `tax_id` không được yêu cầu bởi policy | Không xuất hiện trong values, filter, order, count hay metadata | **Chưa có**: mọi `columns` đều vào values |

### 5.3 Fixture F-C02-VALUE-CASES — valid / missing / null / wrong type

| Case | Thiết lập | Đề xuất S9 | Hiện trạng đọc được |
| --- | --- | --- | --- |
| V1 — valid | `status="APPROVED"`, `approved_amount=MinorMoney("USD", 40000)`, `note=None`, `tax_id` có giá trị | Đọc/resolve thành công; field hạn chế vẫn bị deny | Local: scalar và `MinorMoney` đi qua query; field policy thiếu |
| M1 — property khai nhưng không map | `note` không nằm trong `binding.columns` | Từ chối có mã khi field được dùng trong filter/order/projection; không page rỗng giả thành công | Local: `_pushdown_predicate` chặn field ngoài `readable` → `UnsupportedSecureQuery`; projection chỉ trả cột đã map |
| M2 — cột mapping thiếu trong bảng | Binding khai `tax_id`, bảng không có cột đó | Lỗi framework có mã, không SQL/column/tenant; không page/count | **Chưa chứng minh**: `sqlite3` error có thể thoát (T8 T4) |
| N1 — `NULL` trên field nullable | `note IS NULL`, declaration cho phép null | `None` trong object đã resolve; write `None` được phép | Local: `_encode` chấp nhận `None`; values giữ `None` |
| N2 — `NULL` trên field required | `status IS NULL` khi contract là required | Từ chối có mã trước handler; không trả object/page một phần | **Chưa chứng minh**: không có khái niệm required ở runtime |
| W1 — text thay scalar number | `approved_amount` lưu `"40000"` | Typed mapping error, không page/handler; không ép kiểu ngầm | **Chưa chứng minh**: values trả text nguyên văn |
| W2 — `bool` thay `int` ở predicate | `Comparison("amount", "==", True)` | `UnsupportedSecureQuery`; state không đổi | Local: `_is_scalar` loại `bool` |
| W3 — sai currency | Predicate/write `MinorMoney("EUR", ...)` trên binding `USD` | `CurrencyMismatch`, không page/write | Local: `_encode` kiểm currency |
| W4 — value không scalar | `Comparison("status", "==", ["A"])` | `UnsupportedSecureQuery`, không fallback lọc client | Local: `_is_scalar` + `_validate_predicate` |
| W5 — version NULL/text | `version` column NULL hoặc text | Lỗi framework có mã; không trả object/ref | **Chưa chứng minh**: `int(record[...])` có thể raise thô (T8 T6) |

Quy tắc chung cho M2, N2, W1, W5: không biến lỗi mapping/type thành page rỗng, không trả row một phần, không để lỗi driver chứa SQL/column/tenant tới consumer. Nếu owner chọn không hỗ trợ một kiểu, ghi **deferred có trigger**, không đổi thành non-goal và không xóa C02.

### 5.4 Fixture F-C02-FIELD-DENY — deny trên mọi bề mặt

| Case | Ca | Kết quả mong đợi S9 | Local hiện có |
| --- | --- | --- | --- |
| P1 — projection | `tax_id` bị chặn nhưng nằm trong `columns` | `tax_id` vắng khỏi values hoặc cả query deny; adapter không SELECT cột | Không có policy; cột luôn được SELECT |
| P2 — filter | `Comparison("tax_id", "==", "...")` | Deny trước pushdown; không page/count | Field thuộc `readable` nên được pushdown |
| P3 — order | `OrderBy("tax_id")` | Deny trước adapter; không lộ cột qua `SELECT`/cursor | Chỉ kiểm text/direction |
| P4 — count | `count_requested=True` và predicate chạm `tax_id` | Không count; deny count hoặc cả query | `COUNT(*)` chạy trên filtered WHERE |
| P5 — metadata | Consumer hỏi properties/description/unit/sensitivity của `tax_id` | Không trả tên, kiểu hay unit của field bị chặn | `properties` là annotation map public; introspection chưa phân quyền |
| P6 — error | Deny do `tax_id`, hoặc driver lỗi khi SELECT cột đó | Envelope chung, không xác nhận tồn tại; caller fail closed | Lỗi SQLite có thể lộ tên cột; `CurrencyMismatch` lộ currency |
| P7 — cursor | Dùng cursor cũ sau khi policy thu hồi `tax_id` | `InvalidCursor` hoặc deny; không đọc lại field | Scope gồm predicate/order nhưng chưa gồm field policy |
| R1 — capability refusal | Provider không pushdown được policy field trong cùng `WHERE` | `UnsupportedSecureQuery` (hoặc mã đã chốt), không page/count, state không đổi | Chưa có cơ chế; SQLite refusal traversal là tiền lệ an toàn |
| R2 — cấm fallback | Engine định lọc values sau khi SELECT | Không cho phép; thiết kế bị từ chối, không phải ca PASS | Thiết kế hiện tại chọn pushdown, nhưng chưa có field policy |

Các ca P1–P7, R1 là hợp đồng S9; **không** được ghi là đã chạy. Khi chạy S9 phải lặp trên profile P0 (SQLite trước, backend đối chứng sau) với cùng declaration/handler và quan sát state từ connection độc lập.

## 6. Quyết định owner cần chốt cho C02

Đề xuất chờ owner; không tự coi là đã duyệt và không dùng để đánh fail task khác.

| ID | Quyết định | Lựa chọn hiện tại / đề xuất | Vì sao cần trước S9 | Không được suy ra |
| --- | --- | --- | --- | --- |
| T9-D1 | Tập kiểu native/domain tối thiểu | Giữ str/int/None/`MinorMoney` + `Value` tĩnh; mở rộng theo trigger C08/T13 | Xác định cái gì validate được và cái gì deferred | Mọi annotation là kiểu runtime đã hỗ trợ |
| T9-D2 | Grammar và nơi enforce required/nullable/default | Đề xuất khai báo rõ, kiểm ở load/link cho hình dạng và ở runtime cho value | `NULL`/thiếu value phải có kết quả quan sát được | `None` mặc định là nullable an toàn |
| T9-D3 | Đơn vị và conversion | `MinorMoney` + currency pinned như hiện tại; unit khác/FX deferred | Tránh tự suy FX từ `ATOMIC` hay outbox | Mọi số tiền có thể đổi tiền tố |
| T9-D4 | Nguồn và taxonomy sensitivity | Host cấp policy; framework chỉ kiểm; taxonomy cần use case | Field deny phụ thuộc nguồn policy và freshness (T3-D1) | Có `exports`/`reads` là có quyền field |
| T9-D5 | Read-only/writable ở mức field hay resource | Hiện enforce theo resource; đề xuất thêm field-level writable khi có action ghi một phần | Nếu không, action được phép ghi object sẽ ghi cả field nhạy cảm | `Function` read-only tự áp cho mọi field |
| T9-D6 | Derivation, freshness, provenance | Đề xuất chỉ descriptive cho đến khi có consumer; revision không phải freshness | Tránh tuyên bố temporal/ML provenance chưa có | `instance_version` là lịch sử state |
| T9-D7 | Hình thức deny và mã lỗi field-level | Mã field-level chung, fail closed, không lộ tồn tại; hoặc dùng lại `ReadDenied`/`UnsupportedSecureQuery` | Consumer cần xử lý thống nhất mà không suy metadata | `DENIED` chung hiện tại là redaction đầy đủ |
| T9-D8 | Mức từ chối capability khi thiếu pushdown | Toàn capability theo definition/field, không client-side postfilter | Ranh giới giữa engine và provider phải rõ trước S8/S9 | Page rỗng/count là thay thế an toàn |

Các quyết định T1-D1/D3/D5, T3-D3/D6, T4, T8-D1–D7 vẫn thuộc task tương ứng; tài liệu này không thay thế.

### 6.1 Quyết định owner đã duyệt cho lát cắt schema đọc (S9-T03)

Owner phê duyệt trực tiếp trong brief S9-T03 do Main chuyển tiếp ngày 2026-11-29; không có session URI ổn định và không suy thêm lý do hay mở rộng phạm vi. Các mục này chỉ áp cho schema logical dùng ở read projection/handler; phần còn lại của bảng §6 vẫn là đề xuất.

| ID | Quyết định đã duyệt | Phạm vi áp dụng | Không được suy ra |
| --- | --- | --- | --- |
| T9-D1a | `required`/`nullable`/validator là enforced; description/unit/sensitivity chỉ là descriptive, không cấp quyền và không thay enforcement. | `FieldSpec.accepts`, `required`, `nullable` so với `FieldSpec.descriptive`. | Không chốt tập kiểu được hỗ trợ; annotation hay descriptive không tự thành validator hoặc grant. |
| T9-D2a | Field không được chọn thì vắng mặt; `NULL` trên field nullable là `None` hợp lệ; field bị từ chối thì fail closed; không áp default ngầm khi đọc dữ liệu thiếu. | `LogicalSchema`/`project` trong [schema](../../../src/codology/read/schema.py); default chỉ là metadata đã khai. | Missing không đồng nghĩa `None`, deny không đồng nghĩa `NULL`, và có default không đồng nghĩa có giá trị khi đọc. |
| T9-D4a | Host cung cấp authority hiện hành cho mỗi request/page/resolve; thiếu authority thì fail closed; policy field áp cho cả projection lẫn filter/sort. | `FieldAuthority`/`FieldGrant` truyền vào từng lời gọi; `checked_fields` kiểm trước khi đọc value. | Không có tích hợp host thực tế trong lát cắt này; không suy quyền từ `exports`/`reads` và không cache grant. |
| T9-D7a | Field bị cấm trong projection làm **toàn bộ request** thất bại, không âm thầm bỏ field hay trả `NULL`; inspect/diagnostics không liệt kê field ẩn hoặc bị denied. | `project` nâng `ProjectionRefused`; `describe_projection`, `visible_fields` và `ReadProjection.describe()` chỉ trả field đã chọn và được phép. | Không trả projection một phần, không lộ tên/kiểu/đơn vị của field bị chặn qua lỗi, `dir` hay `repr`. |

Trên đường consumer công khai, `query_projection()` áp cùng authority cho mọi field của request lẫn các field thực tế của `order`/`predicate` **trước** khi `query()` chạm provider, nên field bị chặn không tạo ra page, count hay cursor — kể cả khi filter đó khớp rỗng. Kết quả chỉ gồm `ProjectedRow.ref` (ref phiên bản do `QueryRow` phát hành) và `ReadProjection` đã đỏ hóa; không đối tượng trả về giữ `QueryRow.values` thô. Đây vẫn là policy trong process, không phải policy field tại query gate của T07 hay live authority của T18.

S9-T03 did not select a type set, codec, FX, field-level writable policy, derived source/freshness, capability refusal of T9-D8 or complete error envelope. The owner subsequently selected only this derived-value rule: a writable persisted derived value requires an explicit source and freshness check; implementation details and other open items remain separate.
### 6.2 S12 owner-approved writable-derived contract

For any writable persisted derived field, the contract must identify its source/owner and compute phase and enforce source freshness/dependency revision at the relevant write or read gate. A missing or stale source refuses rather than silently persisting or returning an outdated value. `instance_version` is not itself a freshness proof.

This is a selected design rule, not a new field metadata/API, runtime computation or provenance implementation. Exact metadata/version, write-authority surface, per-domain source and operational retention remain unselected. See the [owner decision](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts) and [Object Model §8.1](object-model.md#81-s12-owner-approved-lifecycle-and-field-contract).

<a id="doi-chieu"></a>

## 7. Tự đối chiếu tiêu chí S7-T9

| Tiêu chí S7-T9 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Bảng supported/descriptive/enforced/deferred cho native/domain type, required/nullable/default, units, description, sensitivity, read-only/writable, derivation, freshness/provenance | §3 (bảng chín nhóm), §3.1 | Đề xuất; có bằng chứng Static/Local cho từng ô |
| Fixture valid/missing/null/wrong type | §5.2, §5.3 (V1, M1–M2, N1–N2, W1–W5) | Đặc tả; phần Local trích test, phần gap ghi rõ chưa chạy |
| Field hạn chế: deny projection/filter/order/count/metadata/error | §4.2, §5.4 (P1–P7) | Hợp đồng S9; hiện trạng ghi là không có field policy |
| Từ chối toàn capability khi không enforce an toàn | §4.3, §5.4 (R1–R2), T9-D8 | Đề xuất; có tiền lệ refusal traversal SQLite, không có field refusal đã chạy |
| Tách runtime hiện tại khỏi hợp đồng tương lai | §1.1, §2, cột "Hiện trạng" ở §4–§5, §8 | Tuân thủ; không ghi ca S9 là kết quả đã chạy |
| Không hạ scope sản phẩm | §1.2, §3, §5.3, §6 | Giữ C02 là nền tảng; deferred có trigger, không xóa C-ID |
| Không implementation/release claim | §1.3, §8 | Tuân thủ; không PASS cho C02/runtime/production/release |

## 8. Non-claims và liên kết

**Non-claims**

- Không property validation, field-level policy, metadata phân quyền, derived value, provenance hay capability refusal theo field được cài đặt hoặc chứng minh trong Sprint 7.
- Các fixture §5 là đặc tả; M2, N2, W1, W5 và P1–P7, R1 là hợp đồng S9 chưa chạy. Lỗi driver có thể thoát ra; đây là gap đã ghi, không phải hành vi được chấp nhận.
- Kiểu value của predicate và currency pinned của `MinorMoney` không phải property contract; `values` và `issue()` public là in-process convention, không phải sandbox hay authorization bypass đã chứng minh.
- Phần lớn T9-D1–D8 vẫn là đề xuất; chỉ T9-D1a/D2a/D4a/D7a trong §6.1 được owner duyệt cho lát cắt schema đọc. Không có ngưỡng số hay lựa chọn công nghệ chưa duyệt được dùng để đánh fail task khác.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận sẵn sàng F/C](../../product-readiness.md#ma-tran-core-ontology)
- [Profile sản phẩm](product-scope-profile.md) · [Mô hình tin cậy](trust-model.md) · [Object model](object-model.md) · [Đối chứng adapter](adapter-contrast.md) · [Chính sách chất lượng](quality-compatibility-policy.md)
- [Meta-model §§19, 21](../05-ontology-meta-model.md#sec-19) · [Developer Contract §2.2](developer-contract.md) · [Consumer Contract §2](consumer-contract.md)
- Source: [primitives](../../../src/codology/declarations/primitives.py) · [annotations](../../../src/codology/declarations/annotations.py) · [query](../../../src/codology/read/query.py) · [adapter](../../../src/codology/adapters/sqlite/provider.py) · [money](../../../src/codology/money.py)
- Test: [declarations](../../../tests/test_declarations.py) · [query](../../../tests/test_query.py)
- Lát cắt schema đọc đã có bằng chứng Local: [schema](../../../src/codology/read/schema.py) · [test](../../../tests/test_logical_schema.py) · [consumer query/handler trên SQLite](../../../tests/test_logical_schema_integration.py) và [runtime consumer](../../../examples/logical_projection/runtime.py); [quyết định gốc](../../../.agents/memory/decisions.md). Không thay thế policy field tại query gate (T07) hay live authority của host (T18).
- Worker record: [S7-T9](../../../artifacts/sprint-7/s7-t9-worker.md)
