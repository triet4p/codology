# ObjectSet and Query — Logical Set, Provider Operations and Page/Cursor/Count Contract (C10)

*Đề xuất cho S7-T17, **chưa được owner duyệt và không tạo bằng chứng runtime mới**. Tài liệu định nghĩa tập logic và các operation theo provider cho C10, khẳng định API `ObjectSet` riêng **không bắt buộc**, và đặt hợp đồng expected set/order/cursor/count trước và sau mỗi page cùng policy. Nó phân biệt ba nhánh trả lời — pushdown đã chứng minh, bounded pre-authorized có biên được chứng minh, và refusal — đồng thời cấm client-side postfilter không có biên. Nhãn **Static/Local/Chưa chứng minh/Đề xuất/Lựa chọn owner** chỉ mô tả bằng chứng hiện có trong source, test và [ma trận sản phẩm](../../product-readiness.md#ma-tran-core-ontology); mọi fixture ở §4 là đặc tả sẽ chạy ở S8/S9, không phải kết quả đã đo.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn và bốn nguyên tắc

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ source, chữ ký class hay cấu trúc query hiện có | Đã chạy đúng trên dữ liệu thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng trên backend, tenant, process hay workload khác |
| **Chưa chứng minh** | Không thấy bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S8/S9 | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T17-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu tự chọn công nghệ, API hay ngưỡng số |

Bốn nguyên tắc bắt buộc khi đọc §2–§4:

1. **Tập logic không phải Python list đã load.** [§24](../05-ontology-meta-model.md#sec-24) mô tả Object Set có thể rất lớn và được biểu diễn bằng query specification đẩy cho provider; [§39](../07-governance-and-security-model.md#sec-39) cấm mặc định load toàn bộ rồi lọc bằng Python. "Tập" ở đây là tập kết quả đã authorize mà provider trả theo từng request, không phải materialization bắt buộc.
2. **API `ObjectSet` riêng không bắt buộc.** [Profile C10](product-scope-profile.md) xếp `QueryRequest`/`QueryPage` + `query` là bề mặt nền tảng và ghi rõ first-class ObjectSet không phải yêu cầu. Chứng minh semantics tập logic bằng bề mặt hiện có là đủ; thêm một builder class chỉ là lựa chọn API (`T17-D1`), không phải điều kiện để C10 đạt.
3. **Policy đi trước kết quả, count và cursor.** Thứ tự là hợp đồng, không phải tối ưu ([consumer contract §2.1](consumer-contract.md#21-chữ-ký-query-và-thứ-tự-áp-policy)): authorize → predicate/filter → traversal đã authorize (nếu có) → sort → page/cursor → count. `count` đếm trên **cùng tập đã lọc policy** với page; không có `count_unfiltered` hay đường lấy row rồi mới quyết định quyền.
4. **Chỉ ba nhánh trả lời.** Pushdown, bounded pre-authorized có biên được chứng minh, hoặc `UnsupportedSecureQuery` ([consumer contract §2.2](consumer-contract.md#22-ba-nhánh-trả-lời-của-query)). Không có nhánh thứ tư: postfilter ngầm trên luồng unbounded, page rỗng giả thành công, hay count thật kèm page đã lọc sau.

<a id="scope"></a>

### 1.2 Phạm vi C10 và phần giao task khác

**Trong phạm vi:** semantics tập logic (filter/sort/limit/page/count), expected set/order/cursor/count trước và sau paging với policy, ca sai cursor scope và sai operator, thay đổi dữ liệu giữa các page/count, thiếu capability, phân biệt pushdown/bounded/refusal, và lựa chọn aggregate nếu có.

| Concern | Chủ sở hữu | Ràng buộc từ C10 |
| --- | --- | --- |
| Hình dạng `QueryRow`, `ResolvedObject`, state mode | C01 / S7-T8, [object model](object-model.md) | C10 trả row/handle đã authorize; không định nghĩa lại vòng đời Object |
| Field policy, required/nullable, unit | C02 / S7-T9, [property model](property-metadata-model.md) | Predicate/order/count/projection trên field hạn chế phải deny theo T9; field policy chưa nằm trong cursor scope hiện tại |
| Definition identity/version | C03 / S7-T10 | Cursor gắn `DefinitionKey`; rename host giữ contract thì cursor scope không đổi identity |
| Canonical key, instance revision | C04 / S7-T11 | Key là tie-break của order và nằm trong cursor position; revision không phải definition version |
| Link relationship, cardinality | C05 / S7-T14 | C10 không định nghĩa lại `one`/`many`; page trả đích traversal phải giữ RI của C05 |
| `navigable` traversal, policy nguồn/cạnh/đích | C06 / S7-T15, [link visibility](link-visibility-traversal.md) | Policy đích phải vào cursor scope trước khi phát cursor; SQLite refusal là hồi quy an toàn, không thay ca success |
| `ObjectRef`, resolve/invoke, live auth | C07 / S7-T12, [object ref](object-ref.md) | `row.as_ref()` chỉ phát handle; ref không cấp quyền và không gia hạn quyền đọc |
| Value/codec của value predicate | C08 / S7-T13 | `MinorMoney` và scalar hiện có là ca cụ thể; codec tổng quát là lựa chọn riêng |
| Interface / multi-type query | C09 / S7-T16, [interface](interface-polymorphism.md) | C09 hoãn là đề xuất; nếu chọn, từng type cần grant riêng và cursor scope mở rộng — không merge client |
| Versioning, artifact, consumer cũ | C11 / S7-T19 | Đổi operator/order/cursor scope là đổi contract, phải phân loại semantic diff |
| Logical → physical mapping | C12 / S7-T18 | Tên field predicate hiện là tên cột vật lý; mapping tùy ý cần chốt trước khi pushdown tổng quát |
| Trust boundary, redaction | T3, [trust model](trust-model.md#42-query-và-metadata) | Host cấp principal/grant; engine không tự refresh; denial không được lộ row, count hay tồn tại |
| Backend đối chứng, capability | T2/T4, [adapter contrast](adapter-contrast.md) | PostgreSQL là đề xuất chưa duyệt; fixture lặp trên hai adapter nhưng so expected set/order, không so SQL hay thời gian |

<a id="non-claims"></a>

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime trong Sprint 7; không thêm primitive, aggregate API hay endpoint.
- Không fixture nào ở §4 được chạy mới. Cột **Local hiện có** trích test/source đã có; cột **Đề xuất S8/S9** là tiêu chí phải chứng minh sau.
- Không tuyên bố có snapshot nhất quán qua nhiều lần đọc, aggregate tổng quát, federation/multi-source, hay bounded pre-authorized đã được chứng minh.
- Không tự duyệt `T17-D*`, không sửa status của [sprint plan](../../sprint-plans/sprint-7.md), không đánh PASS cho C10, F01/F03/F08, runtime, production hay release.

## 2. Hiện trạng quan sát được

<a id="current-runtime"></a>

### 2.1 Bề mặt public: `query` → `QueryPage`

[`query`](../../../src/codology/query.py#L259-L305) nhận `provider`, `principal`, `grant`, `from_`, `target`, `order`, và các tham số tùy chọn `predicate`, `cursor`, `limit`, `count_requested`, `traverse`. Nó authorize, validate, dựng `QueryRequest`, gọi `provider.fetch(request)` và kiểm lại cursor do provider trả. [`QueryRequest`](../../../src/codology/query.py#L236-L248) mang toàn bộ ngữ cảnh đã authorize; [`QueryPage`](../../../src/codology/query.py#L220-L225) mang `rows`, `count: int | None` và `next_cursor: str | None`.

| Bề mặt | Hành vi hiện trạng | Bằng chứng | Không phải |
| --- | --- | --- | --- |
| `query` | Authorize rồi validate trước khi gọi adapter; trả page do provider phát hành | [query.py:259–305](../../../src/codology/query.py#L259-L305) | Builder `ObjectSet` first-class hay lazy collection |
| `Comparison` / `AllOf` | Sáu toán tử `==`/`!=`/`>`/`>=`/`<`/`<=`; value là `str`/`int`/`None`/`MinorMoney`, không `bool`; conjunction đệ quy | [query.py:93–126](../../../src/codology/query.py#L93-L126), [query.py:344–359](../../../src/codology/query.py#L344-L359) | Expression tree tổng quát hay aggregate predicate |
| `OrderBy` | `field` text + `direction` `asc`/`desc`; adapter thêm key làm tie-break | [query.py:129–139](../../../src/codology/query.py#L129-L139) | Thứ tự toàn cục qua nhiều definition hay multi-source |
| `limit` / `count_requested` | `limit` phải `int` dương; `count` chỉ trả khi được yêu cầu | [query.py:259–305](../../../src/codology/query.py#L259-L305) | Aggregate tổng quát (sum/avg/min/max) |
| `QueryRow.issue` / `as_ref` | Row do adapter phát hành; `as_ref` là đường duy nhất tới `VersionedRef` issued | [query.py:158–216](../../../src/codology/query.py#L158-L216) | Raw row API cho caller hay authority mang theo ref |
| `SecureQueryProvider.fetch` | Port đọc duy nhất của core; provider phải trả row đã lọc policy | [query.py:251–256](../../../src/codology/query.py#L251-L256) | Đường `list_raw` hay query trần cho consumer |

Kết luận **Static/Local**: semantics tập logic đã có bề mặt gọi được mà không cần class `ObjectSet` riêng; running example trong repo dùng `query` trực tiếp ([consumer path](../deep-dives/04-engine-boundary-and-adapter-capabilities.md), [profile §consumer](product-scope-profile.md)).

### 2.2 Adapter: filter → order → page → cursor, count trên tập đã lọc

[`SQLiteProvider.fetch`](../../../src/codology/adapter.py#L676-L785) thực hiện đúng thứ tự sau, đã có test khóa ([test_query.py:161–207](../../../tests/test_query.py#L161-L207)):

1. Chọn binding theo identity + version; sai/thiếu → `UnsupportedSecureQuery`. Mọi `traverse` đều bị từ chối (xem §2.5).
2. `WHERE tenant = ? AND scope IN (...)` cộng predicate đã pushdown; `COUNT(*)` dùng **cùng** `filtered_where` và parameter ([adapter.py:723–785](../../../src/codology/adapter.py#L723-L785)). Hàng tenant/scope khác không vào được page lẫn count.
3. Order column được SELECT và `ORDER BY order, key` với hướng `ASC`/`DESC`; key là tie-break. Cursor position là `(order_value, key)` ([adapter.py:741–766](../../../src/codology/adapter.py#L741-L766)); test [tie-break](../../../tests/test_query.py#L210-L247) và [desc](../../../tests/test_query.py#L250-L276) khẳng định trang lặp lại không trùng/bỏ hàng.
4. Fetch `limit + 1`; `next_cursor` chỉ phát khi còn hàng vượt `limit` và page không rỗng ([adapter.py:768–785](../../../src/codology/adapter.py#L768-L785)). Không có offset, không có server-side cursor state.
5. Connection mở `PRAGMA query_only = ON`; state không đổi sau read ([test_query.py:447–463](../../../tests/test_query.py#L447-L463)).

Đây là bằng chứng **Local** cho expected set/order/count trước và sau page trên SQLite, không phải bằng chứng cho backend khác hay cho nhất quán giữa các lần đọc.

### 2.3 Cursor: scope hash, keyset và `InvalidCursor`

[`_cursor_scope`](../../../src/codology/query.py#L380-L398) băm definition identity/version, `principal`/`tenant`/`scopes`/`permission`, canonical predicate, order field/direction và tên `traverse` thành SHA-256. [`issue_cursor`](../../../src/codology/query.py#L308-L316) đóng `scope` cộng position thành base64 opaque; [`_decode_cursor`](../../../src/codology/query.py#L401-L412) đổi ngược, so scope và kiểu position, sai thì `InvalidCursor`. `query` gọi decode cho cursor đầu vào và cho `page.next_cursor` trước khi trả ([query.py:294–305](../../../src/codology/query.py#L294-L305)).

Hệ quả **Local** đã kiểm: đổi principal/tenant/scope, đổi predicate, hoặc cursor malformed → `InvalidCursor`, adapter **không được gọi** ([test_query.py:279–333](../../../tests/test_query.py#L279-L333)). Cursor là vị trí trong một truy vấn đã authorize, không mang quyền và không phải kênh suy tập bị cấm. Điểm chưa có: field policy của T9, grant/capability đích của T15 và conformance fingerprint chưa nằm trong scope — grant đích đổi nhưng scope hiện tại không đổi ([link visibility §2.2](link-visibility-traversal.md#22-linkbinding-query-và-adapter-ba-điểm-lệch)).

### 2.4 Operator/value/field được hỗ trợ và refusal sớm

[`_validate_predicate`](../../../src/codology/query.py#L350-L359) chặn toán tử lạ, value không scalar (kể cả `bool`) và predicate subclass lạ trước khi gọi provider → `UnsupportedSecureQuery`. Field nằm ngoài `readable` bị [`_pushdown_predicate`](../../../src/codology/adapter.py#L237-L270) từ chối ở adapter. Target class phải khớp `from_.identity`/`version` và `limit` phải dương ([query.py:268–281](../../../src/codology/query.py#L268-L281)). Test parametrize ghi nhận hai nhánh: engine chặn sớm (`provider.calls == 0`) cho operator/value lạ, adapter chặn cho field không map và cho mọi traversal; state không đổi trong cả hai ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)).

Refusal là fail closed có kết quả quan sát được: `UnsupportedSecureQuery`, `ReadDenied` hoặc `InvalidCursor`, không page/count/cursor. Đây là nền cho nhánh thứ ba ở §2.5, không phải lỗi cấu hình cần che.

### 2.5 Ba nhánh trả lời: cái nào có bằng chứng, cái nào chỉ là đề xuất

| Nhánh | Điều kiện | Bằng chứng hiện trạng | Đề xuất S8/S9 |
| --- | --- | --- | --- |
| Pushdown | Provider dịch đúng predicate đã authorize và có conformance trên adapter đó | **Local**: tenant/scope + sáu comparison + order/page/count pushdown trong SQLite ([adapter.py:723–785](../../../src/codology/adapter.py#L723-L785), [test_query.py:421–444](../../../tests/test_query.py#L421-L444)) | Lặp trên adapter đối chứng; so expected set/order/count, không so câu SQL |
| Bounded pre-authorized | Không pushdown được nhưng engine chứng minh được biên row/scope đã authorize, nạp trọn rồi đánh giá trước page/count | **Chưa chứng minh**: không có cơ chế bounded, không có bằng chứng biên hay pre-authorization trong source | Chỉ mở khi có định nghĩa biên, bằng chứng và giới hạn; vượt biên thì refusal ([T17-D5](#owner-decisions)) |
| Refusal | Không chứng minh được pushdown hay biên an toàn | **Local**: `UnsupportedSecureQuery` cho field không map, operator lạ, mọi traversal; `ReadDenied` cho grant sai | Giữ là nhánh mặc định khi thiếu capability/conformance |

**Không có nhánh thứ tư.** Engine không được SELECT toàn bộ rồi lọc ở client sau `LIMIT`/`COUNT`; không trả page rỗng kèm count thật; không mask value rồi vẫn đọc cột bị chặn. Đây là ranh giới chống rò dữ liệu của [§39](../07-governance-and-security-model.md#sec-39), [trust model §4.2](trust-model.md#42-query-và-metadata) và [T9 §4.3](property-metadata-model.md#43-từ-chối-toàn-capability).

### 2.6 Khoảng trống cần hợp đồng, không được viết thành đã an toàn

- **Nhất quán qua nhiều lần đọc.** Test hiện tại chạy các page liên tiếp trên DB tĩnh ([test_query.py:161–207](../../../tests/test_query.py#L161-L207)); không có snapshot, watermark hay policy xác định hành vi khi có insert/delete/update giữa hai page hoặc giữa page và count. Cursor giữ vị trí keyset, không giữ danh tính của một snapshot.
- **Aggregate.** Chỉ có filtered `COUNT(*)`; không có sum/avg/min/max, group-by hay tổng hợp multi-source. [Profile](product-scope-profile.md) xếp aggregate tổng quát và federation vào nhóm R.
- **Field policy và traversal đích.** `cursor_scope` chưa băm field policy (T9) hay policy/capability đích (T15); grant đích đổi không làm cursor cũ vô hiệu dù kết quả đã khác.
- **ObjectSet first-class.** Không có builder/lazy collection; criterion không yêu cầu, nhưng nếu owner chọn thì đó là API mới có semantic diff riêng (`T17-D1`).
- **Ref không cấp quyền và không gia hạn.** `row.as_ref()` phát handle do query issued; resolve/invoke kiểm lại grant hiện hành ([object ref §2.5](object-ref.md#25-live-auth-và-lỗi-không-lộ-tồn-tại)). Không dùng ref để đọc lại page cũ ngoài policy.

**Traversal pages (S9-T14).** `query_link_route()` áp query shape lên tập đích duy nhất đã authorize do bộ thực thi route trả, không phải lên từng hop hay lên luồng graph thô. Đây là nhánh **bounded pre-authorized có biên được chứng minh** (§2.5): biên là giới hạn depth/expansion/row/work/time do caller cấp và adapter kiểm trong một câu route; predicate/order/count/page được đánh giá trên tập đã nạp trọn và đã qua mọi policy hop, trước khi phát page/count/cursor. Không có SQL pushdown của predicate route, không postfilter unbounded và không snapshot xuyên request. `count` là số target identity khác nhau (fan-in trùng đích đếm một), không phải số đường; cursor gắn plan/grant/policy/mapping/codec/hình dạng query, nên đổi tuyến, thu hồi grant, drift binding hay đổi filter/order/limit/count làm cursor cũ vô hiệu. Row đích phát ref có kiểu, resolve dưới grant live và là parameter `ObjectRef` cho một Action thật qua `engine.invoke()`; revoke/tenant khác/thiếu authority bị DENIED trước guarded mutation, observer xác nhận không có partial effect. Ref không cấp quyền và không thay Function gate (T16–T17). Chưa có discovery hay PostgreSQL claim cho đường này.

<a id="proposed-semantics"></a>

## 3. Hợp đồng đề xuất C10

Mọi dòng là đề xuất chờ owner; trạng thái cột cuối phân biệt cái đã có bằng chứng Local và cái phải chứng minh ở S8/S9.

| ID | Quy tắc | Enforce đề xuất / trạng thái |
| --- | --- | --- |
| C10-R1 | Tập logic là tập row đã authorize do provider trả theo từng request; không materialize toàn bộ, không coi Python list là ObjectSet | Static/Local cho bề mặt `query`; thiết kế |
| C10-R2 | API `ObjectSet` riêng không bắt buộc; `QueryRequest`/`QueryPage` đủ để bày semantics. Builder first-class chỉ là lựa chọn owner | Đề xuất `T17-D1`; profile đã ghi không bắt buộc |
| C10-R3 | Thứ tự cố định: authorize → filter/predicate → traversal đã authorize → sort → page/cursor → count; count đếm trên cùng tập đã lọc | Local cho read thường; đề xuất cho traversal (nối C06-R2) |
| C10-R4 | Expected set/order/count trước và sau mỗi page được định bởi fixture, không bởi câu SQL hay thời gian chạy; order có tie-break bằng canonical key | Local ([test_query.py:161–276](../../../tests/test_query.py#L161-L276)); S9 lặp trên adapter đối chứng |
| C10-R5 | Cursor là opaque position `(order_value, key)` gắn scope; `next_cursor` chỉ phát khi còn row sau `limit`, không phát trong nhánh từ chối | Local ([adapter.py:768–785](../../../src/codology/adapter.py#L768-L785)); thiết kế giữ |
| C10-R6 | Cursor scope phải băm definition, grant hiện hành, predicate canonical, order, traverse, cộng field policy (T9) và policy/capability đích (T15) khi các capability đó được bật; đổi thành phần làm cursor cũ `InvalidCursor` | Đề xuất; hiện mới băm nguồn + tên traverse ([query.py:380–398](../../../src/codology/query.py#L380-L398)) |
| C10-R7 | Sai cursor scope, cursor malformed, order_value/key sai kiểu → `InvalidCursor`, không row/count, adapter không được gọi | Local ([test_query.py:279–333](../../../tests/test_query.py#L279-L333)) |
| C10-R8 | Operator/value/field/target không nằm trong tập đã chứng minh → `UnsupportedSecureQuery` trước hoặc tại adapter; không fallback sang lọc client, không ép kiểu ngầm | Local ([query.py:344–359](../../../src/codology/query.py#L344-L359), [adapter.py:237–270](../../../src/codology/adapter.py#L237-L270)); S9 mở rộng có conformance |
| C10-R9 | Ba nhánh trả lời đúng như §2.5. Bounded pre-authorized chỉ hợp lệ khi có bằng chứng biên row/scope đã authorize và evaluate xong trước page/count; vượt biên → refusal | Đề xuất `T17-D5`; chưa có cơ chế bounded |
| C10-R10 | Khi dữ liệu đổi giữa các page/count, kết quả phải theo consistency policy đã chốt (live keyset hoặc bounded snapshot), ghi rõ expected set/count trước-sau; không hứa "không trùng/không sót" khi không có snapshot | Đề xuất `T17-D3`; để ngỏ, không giả định cursor hiện tại đủ |
| C10-R11 | Aggregate chỉ limit ở filtered count hôm nay; aggregate mới phải pushdown hoặc bounded pre-authorized, nếu không thì refusal/deferred có trigger. Cấm aggregation không bị policy ([§39](../07-governance-and-security-model.md#sec-39)) | Local cho count; đề xuất `T17-D4` |
| C10-R12 | Federation/multi-source KHÔNG tự suy; mọi nguồn phải có grant và capability riêng, thiếu một nguồn thì refusal toàn query, không bỏ nguồn im lặng | Đề xuất `T17-D7`; R trong profile |
| C10-R13 | Mọi denial trả envelope chung: không row, field, count, cursor hay thông báo "tồn tại ở tenant/scope khác"; mức/code cụ thể do owner chốt | Đề xuất `T17-D6`, nối `T3-D6`/`T12-D3`/`T15-D4` |
| C10-R14 | `row.as_ref()` chỉ phát handle từ row đã authorize; ref không mang quyền, không dùng để đọc lại page cũ ngoài grant live | Local ([object ref §2.2](object-ref.md#22-versionedref-handle-runtime-do-row-phát-hành)); S9 lặp |

Thứ tự R3 dưới dạng hợp đồng một chiều (chưa có implementation cho traversal và aggregate):

```text
principal/grant → predicate/field policy → traversal đã authorize (nếu có)
→ capability/conformance proof → sort(order, key tie-break)
→ page(cursor, limit) → next_cursor(scope) → count(filtered set)
```

Đường bị cấm: đếm trước khi lọc; SELECT rồi mới authorize; postfilter client-side không biên; phát cursor trong nhánh refusal; suy aggregate từ page; merge nhiều nguồn ở client rồi gọi là query có governance; dùng ref đã phát hành để thay grant live.

## 4. Fixture C10 — expected set/order/cursor/count trước và sau page

<a id="fixtures"></a>

Thiết lập chung (đề xuất S8/S9): dùng nguyên declaration/handler và wiring của ví dụ Procurement/Finance với `PurchaseOrder`, `DefinitionKey("procurement.purchase_order", "1.0.0")`, seed các hàng tenant A/scope team1 có order tie, cộng hàng tenant B/scope khác; principal/grant do host dựng cho từng request; quan sát state bằng connection độc lập. Hai lần chạy tách biệt: baseline SQLite và adapter đã qua conformance S8 ([adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý)). Mọi bảng dưới là **đặc tả**, không phải test đã chạy.

### 4.1 F-C10-PAGE — expected set/order/count trước và sau mỗi page

| Bước / quan sát | Expected set/order/cursor/count | Bằng chứng hiện trạng / trạng thái |
| --- | --- | --- |
| `query(..., predicate=status=="PENDING_APPROVAL", order=created_at, limit=1, count_requested=True)` | Page 1 đúng một row `PO-1`; `count == 3` đếm cả ba row đã lọc, không gồm tenant B hay scope khác; `next_cursor` không rỗng | **Local**: [test_query.py:161–207](../../../tests/test_query.py#L161-L207) |
| Page 2/3 dùng `next_cursor` với cùng principal/grant/predicate/order | Set quan sát `PO-5` rồi `PO-6`; mỗi page `count == 3`; `values["tenant"]=="A"`, `values["scope"]=="team1"`, mọi row đúng predicate; cursor cuối `None` | **Local**: cùng test; **Đề xuất S9**: lặp trên adapter đối chứng với expected set/order do fixture định |
| Order tie và lặp lại | `ORDER BY created_at, key` cho set ổn định; desc giữ đúng các row tie; hai lần chạy không đổi thứ tự | **Local**: [test_query.py:210–276](../../../tests/test_query.py#L210-L276) |
| Connection độc lập sau ca read | State source/target không đổi; không ledger/outbox mới | **Local**: [test_query.py:447–463](../../../tests/test_query.py#L447-L463) |

### 4.2 F-C10-CURSOR-SCOPE — sai scope, sai operator

| Ca | Dựng | Kết quả quan sát được | Trạng thái |
| --- | --- | --- | --- |
| C1 — principal/tenant đổi | Cursor page 1 của alice/A/team1 dùng cho bob/B | `InvalidCursor`; provider.calls không tăng; không row/count; state không đổi | **Local**: [test_query.py:279–316](../../../tests/test_query.py#L279-L316) |
| C2 — predicate đổi | Cùng principal nhưng predicate `status=="APPROVED"` | `InvalidCursor`; adapter không gọi | **Local**: cùng test |
| C3 — order/traverse đổi | Đổi order field/direction hoặc tên `traverse` | `InvalidCursor` theo R6 | **Đề xuất**; scope hiện đã gồm order/traverse name ([query.py:380–398](../../../src/codology/query.py#L380-L398)) |
| C4 — cursor malformed | `"not-a-cursor"`, payload sai kiểu, position sai kiểu | `InvalidCursor`, không row/count | **Local**: [test_query.py:325–333](../../../tests/test_query.py#L325-L333) |
| C5 — field policy đổi | Policy thu hồi field nằm trong predicate/order | `InvalidCursor` hoặc deny; không đọc lại field; scope phải gồm field policy | **Đề xuất** nối T9-P7; hiện chưa có |
| C6 — grant đích/traversal đổi | Policy/capability đích đổi giữa hai page | `InvalidCursor`; không row đích | **Đề xuất** nối T15-R6; hiện chưa có |
| O1 — operator lạ | `Comparison(..., "like", ...)` / predicate dạng text | `UnsupportedSecureQuery` ở engine; `provider.calls == 0`; state không đổi | **Local**: [test_query.py:336–371](../../../tests/test_query.py#L336-L371) |
| O2 — value lạ | list/dict/`bool` làm value comparison | `UnsupportedSecureQuery`; không fallback lọc client | **Local**: `_is_scalar` ([query.py:344–347](../../../src/codology/query.py#L344-L347)) |
| O3 — field không map | `Comparison("secret", ...)` | `UnsupportedSecureQuery` ở adapter; không page/count | **Local**: cùng parametrize test |
| O4 — target lệch / limit xấu | `target` khác `from_`, `limit=0` | `UnsupportedSecureQuery` trước adapter | **Local**: [query.py:268–281](../../../src/codology/query.py#L268-L281) |

### 4.3 F-C10-DATA-CHANGE — đổi dữ liệu giữa page và count

**Dựng đề xuất S9:** chạy F-C10-PAGE nhưng xen một connection độc lập thay đổi dữ liệu sau page 1: insert row mới trước vị trí cursor, delete một row chưa trả, update order value của một row đã trả, và update một row sang tenant/scope khác. Quan sát từng policy ở `T17-D3`; không ca nào được hứa "không trùng/không sót" khi chưa có snapshot.

| Chính sách được chốt | Expected result quan sát được | Trạng thái |
| --- | --- | --- |
| Live keyset (mặc định hiện trạng) | Page sau tiếp tục từ vị trí `(order_value, key)`; row mới trước vị trí có thể không xuất hiện; row bị xóa không xuất hiện; row đã trả có thể đổi value khi resolve lại → `StalePlan` nếu revision lệch; count mỗi request phản ánh filtered set **tại thời điểm đó**, nên có thể khác giữa các page | **Đề xuất**; cơ chế keyset là Local, chính sách chưa chốt |
| Bounded snapshot (nếu owner chọn) | Page 2 và count cùng thấy một tập bị chặn bởi watermark/bound đã khai; mọi page trong bound có expected set/order ổn định; vượt bound → refusal, không tự kéo dài snapshot | **Đề xuất `T17-D3`**; chưa có bằng chứng |
| Không có policy | Không được ghi PASS: "count == 3 ở mọi page" chỉ đúng trên DB tĩnh | Đây là giới hạn hiện trạng, không phải ca thành công |

Không được lấp khoảng trống này bằng cách đọc lại toàn bộ rồi lọc trong client, bằng cache page không có biên, hay bằng cách coi cursor position là snapshot ID.

### 4.4 F-C10-COUNT — filtered count và aggregate đã chọn

| Ca | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| Count với predicate + tenant/scope | `COUNT(*)` dùng cùng `filtered_where` với page; row tenant B không vào count | **Local**: [adapter.py:723–785](../../../src/codology/adapter.py#L723-L785), [test_query.py:421–444](../../../tests/test_query.py#L421-L444) |
| Deny count | Predicate/field/capability bị từ chối → không trả count, không trả page, state không đổi | **Local** cho refusal; **Đề xuất** cho field policy |
| Count trước policy | Thiết bị chạy `COUNT(*)` rồi lọc page bị từ chối; không chấp nhận làm ca PASS | **Đề xuất**, nối R3 |
| Aggregate mới (sum/avg/min/max) nếu owner chọn | Pushdown hoặc bounded pre-authorized; count/aggregate không vượt tập đã authorize; nếu provider không chứng minh được → `UnsupportedSecureQuery`, không suy từ page | **Đề xuất `T17-D4`**; chưa có API hay bằng chứng |
| Không chọn aggregate | Ghi deferred có trigger, giữ C10 trong mục tiêu; không đổi thành non-goal | **Đề xuất `T17-D4`** |

### 4.5 F-C10-CAPABILITY — pushdown, bounded, refusal

| Ca | Kết quả quan sát được | Trạng thái |
| --- | --- | --- |
| Pushdown đạt conformance | Provider trả đúng expected set/order/count; audit ghi pushdown đã áp; lặp được trên adapter đối chứng | **Local** trên SQLite; **Đề xuất S9** trên adapter khác ([adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite)) |
| Bounded pre-authorized có biên | Engine chứng minh từ grant + cấu trúc dữ liệu rằng tập cần đánh giá nằm trọn trong phân vùng tenant/scope đã authorize và có giới hạn row rõ; nạp trọn, evaluate **trước** page/count; vượt biên → refusal | **Đề xuất `T17-D5`**; chưa có cơ chế hay bằng chứng |
| Thiếu capability/conformance | `UnsupportedSecureQuery` trước fetch; không page/count/cursor; không "thử rồi mới biết" | **Local** cho field/traversal refusal; **Đề xuất** cho tổng quát |
| Session read-only cho read | Đọc được phép nhưng không ghi; state không đổi; không nhầm với write capability | **Local**: `PRAGMA query_only = ON` ([adapter.py:754–766](../../../src/codology/adapter.py#L754-L766)) |
| Postfilter stream | Thiết kế SELECT toàn bộ rồi lọc Python sau `LIMIT`/`COUNT` bị từ chối; đây là anti-case, không phải ca PASS | **Đề xuất**, cấm theo [consumer contract §2.2](consumer-contract.md#22-ba-nhánh-trả-lời-của-query) |

Bounded pre-authorized chỉ được gọi là "có biên" khi biên được suy từ grant đã có và cấu trúc dữ liệu (ví dụ phân vùng tenant/scope + khóa order bị chặn bởi request), không phải từ cảm giác "tập này chắc nhỏ". Không được dùng `limit` của page làm bằng chứng biên.

### 4.6 F-C10-REF và F-C10-FEDERATION

| Ca | Kết quả quan sát được | Trạng thái |
| --- | --- | --- |
| `row.as_ref()` sau page đã authorize | Handle mang đúng `DefinitionKey`/key/revision; resolve/invoke kiểm grant live; traversal Link không thay đường này | **Local** ([object ref F-C07-RESOLVE](object-ref.md#41-f-c07-resolve--ca-thành-công-một-đường)); S9 lặp |
| Ref cũ sau thay đổi dữ liệu | Resolve lại trả `StalePlan` nếu revision lệch; không ghi đè; không tự refresh | **Local** ([test_invoke.py:431–446](../../../tests/test_invoke.py#L431-L446)) |
| Federation/multi-source | Mỗi nguồn có grant + capability riêng; thiếu một nguồn → refusal toàn query, không page rỗng hay bỏ nguồn; cursor scope gồm nguồn | **Đề xuất `T17-D7`**, R trong profile |
| Traversal `navigable` | Không dùng C10 để thay ca traversal của T15; SQLite từ chối vẫn là hồi quy an toàn | **Local** ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)) |

### 4.7 Điều kiện đo và artifact đối chiếu

Mỗi ca ghi: deployment/adapter + capability record, fixture identity/version, principal/grant, predicate/order/limit, expected set/order/count trước và sau page, cursor scope fingerprint, envelope quan sát được, số lần adapter được gọi và state đọc từ connection độc lập. Không so sánh câu SQL thô hay thời gian giữa SQLite và backend khác; không dùng demo tĩnh, checked schema hay resolve trực tiếp thay cho page/count.

<a id="owner-decisions"></a>

## 5. Quyết định owner cần chốt

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T17-D1 | Giữ `QueryRequest`/`QueryPage` hay thêm `ObjectSet` first-class | Giữ bề mặt hiện có; builder first-class chỉ khi có consumer cần API chain và semantic diff rõ | API mới, compat fixture, version contract | Criterion bắt buộc phải có class `ObjectSet` |
| T17-D2 | Tập operator/value được hỗ trợ | Giữ sáu comparison + scalar/`MinorMoney`; mở rộng chỉ sau conformance từng operator | Fixture operator mới, cập nhật `_validate_predicate`/pushdown | Operator lạ tự pushdown hay fallback client |
| T17-D3 | Nhất quán page/count khi dữ liệu đổi | Chưa chọn; live keyset là hiện trạng, bounded snapshot có trigger workload nhiều page | Isolation/contract rõ, expected set trước-sau, watermark/bound nếu snapshot | Cursor hiện tại đã là snapshot |
| T17-D4 | Aggregate beyond filtered count | Chưa chọn; nếu chọn thì pushdown hoặc bounded, refusal nếu không | API aggregate, capability proof, chống unrestricted aggregation | Count suy ra sum/avg hay aggregation không policy |
| T17-D5 | Chính sách bounded pre-authorized | Chưa có; chỉ mở khi có định nghĩa biên + pre-authorization + bằng chứng, vượt biên refusal | Contract biên, fixture chứng minh, giới hạn rõ | `limit` của page là bằng chứng biên |
| T17-D6 | Code và mức redaction của denial query | Dùng chung detail cho nhóm tương đương; nối `T3-D6`/`T12-D3`/`T15-D4` | Đổi envelope, test anti-oracle, compat consumer | Message hiện tại đã là cam kết redaction |
| T17-D7 | Federation/multi-source | Giữ R; trigger có nguồn thứ hai thật + conformance S8 + grant từng nguồn | API nguồn, cursor scope mở, refusal khi thiếu | Merge client hay `UNION ALL` ngoài engine là query có governance |

Các quyết định T1-D*, T2/T4 (backend/support matrix), T3-D*, T9-D*, T10-D*, T11-D*, T12-D*, T14-D*, T15-D*, T16-D*, T18/T19 vẫn do task tương ứng sở hữu; C10 không thay thế chúng.

<a id="traceability"></a>

## 6. Tự đối chiếu, non-claims và liên kết

| Tiêu chí S7-T17 / C10 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Tập logic và operation theo provider; API riêng không bắt buộc | §1.1 nguyên tắc 1–2, §2.1–2.2, C10-R1/R2 | Static/Local; first-class là `T17-D1` |
| Expected set/order/cursor/count trước/sau page với policy | C10-R3/R4/R5, F-C10-PAGE, §4.7 | Local trên SQLite; S9 lặp trên adapter đối chứng |
| Ca sai cursor scope và sai operator | C10-R6/R7/R8, F-C10-CURSOR-SCOPE C1–C6/O1–O4 | Local cho hiện trạng; field policy/đích là đề xuất |
| Thay đổi data giữa trang/count | C10-R10, F-C10-DATA-CHANGE, `T17-D3` | Đề xuất; không hứa snapshot khi chưa chốt |
| Thiếu capability | C10-R9/R12, F-C10-CAPABILITY, `T17-D5/D7` | Local cho refusal hiện có; bounded/federation là đề xuất |
| Pushdown / bounded pre-authorized có biên / refusal; cấm postfilter không biên | §2.5 ba nhánh, C10-R9, F-C10-CAPABILITY, đường bị cấm §3 | Pushdown Local; bounded **Chưa chứng minh**; refusal Local; postfilter bị cấm |
| Tách runtime thật / đề xuất / owner choice | §1.1 nhãn, §2, §3, §5, non-claims dưới đây | Tuân thủ |

**Non-claims cuối:**

- Không có snapshot nhất quán, aggregate tổng quát, federation hay bounded pre-authorized nào chạy được trong snapshot này; mọi fixture §4 là tiêu chí sẽ kiểm ở S8/S9.
- Không có API `ObjectSet` first-class; không tự thêm primitive, capability, codec hay endpoint; không sửa status plan hay tài liệu đã bàn giao.
- `UnsupportedSecureQuery`/`ReadDenied`/`InvalidCursor` hiện có là fail closed trên SQLite, không phải bằng chứng chạy được trên backend đối chứng; traversal SQLite từ chối vẫn là hồi quy an toàn.
- Không đánh PASS cho C10, F01/F03/F08, runtime, production hay release; không tự duyệt `T17-D*`.

## 7. Bằng chứng S9-T08 quan sát được (phạm vi SQLite)

Phần này ghi kết quả chạy thật của lát cắt S9-T08; không đổi đề xuất `T17-D*`, không duyệt `ObjectSet` first-class và không mở rộng support matrix. Fixture gồm SQLite file-backed, field map đổi tên cột, codec pin (`bool`, `Decimal` scale 2, instant vi giây, calendar date), policy snapshot trong process và connection quan sát độc lập. `tests/test_query_pages.py` → 8 passed.

| Ca | Kết quả quan sát | Giới hạn |
| --- | --- | --- |
| Expected set/order/count/page | Pending set theo `created_at` ascending là `PO-1`, `PO-3` (tie theo key), `PO-2` (`NULL` cuối); mỗi page `count == 3`; `next_cursor` không phát ở page cuối; predicate rỗng cho `count == 0` và không cursor | Một fixture SQLite; không so câu SQL hay thời gian |
| Operand có kiểu | `bool` equality/inequality; `Decimal`, date và instant range (gồm trước epoch và biên 1 vi giây) đi qua codec rồi pushdown; `>` trên bool và date/instant sai kiểu bị từ chối trước provider; int thay bool và scale/precision sai bị codec từ chối tại biên, không page một phần | Không có float/coerce, FX hay aggregate mới |
| Cursor scope | Đổi revision policy, predicate, order field/hướng hoặc codec/field-map làm cursor cũ `InvalidCursor`; adapter không được gọi | System field/caller không tự sửa scope |
| Đổi dữ liệu giữa page | Chèn trước vị trí cursor không xuất hiện ở page sau; xóa row chưa trả thì row đó biến mất; count phản ánh filtered set mới (3 → 4) | Live keyset; không hứa snapshot xuyên request hay không trùng/không sót |
| Không hỗ trợ | Không có codec đúng hoặc operator/type không pin thì từ chối trước provider; không đọc toàn bảng rồi lọc client | Không có nhánh bounded pre-authorized |
| Caller | `query_projection()` và `ObjectMaterializer.query_objects()` chạy cùng predicate bool có kiểu; field bị deny từ chối trước provider | Authority trong process, không phải live host policy |

Thứ tự `NULLS LAST` và keyset gồm nhóm `NULL` là quyết định kỹ thuật nội bộ của D3 cho lát cắt này; `T17-D1`–`T17-D7` vẫn do owner chốt. Không có bằng chứng PostgreSQL, traversal, Function, group-by hay federation từ phần này.

## 8. Bằng chứng S9-T09 quan sát được (phạm vi SQLite)

Lát cắt này chỉ mở `count` làm aggregate đã chọn theo D3 và gói quyết định T01; `sum`/`avg`/`min`/`max`/group-by vẫn là `T17-D4` deferred có trigger, không phải non-goal và không được tự suy từ page. `aggregate(operation="count")` đi qua cùng cửa `query()` với `count_requested=True`, nên thứ tự ủy quyền → filter/codec → count của provider giữ nguyên; kết quả là `int` trên toàn tập đã authorize, không phải số row của page hay `COUNT(*)` thô. Fixture: SQLite file-backed, field map đổi tên, codec pin (`bool`, `Decimal` scale 2, text nullable), policy snapshot trong process và connection quan sát độc lập. `tests/test_query_aggregate.py` → 7 passed.

| Ca | Kết quả quan sát | Giới hạn |
| --- | --- | --- |
| Toàn tập, không phải page | `operation="count"` với predicate `status == PENDING` trả `3` dù page chỉ có 1 row; bỏ predicate trả `4` (chỉ tenant A/team1, row tenant B không vào); predicate rỗng trả `0`; kiểu kết quả là `int` exact | Một fixture SQLite; không so câu SQL hay thời gian |
| Input có kiểu và NULL | `active == True`/`!= True` trả `2`/`2`; `note == None`/`!= None` trả `2`/`2` qua codec nullable; decimal range `[2.00, 3.00)` trả `2`; `>` trên `bool` bị từ chối trước provider | Không mở unit/FX hay kiểu aggregate mới |
| Policy input/result | Thiếu operation `count` hoặc thiếu grant field của predicate → `ReadDenied` với cùng thông điệp tĩnh, provider không được gọi | Authority trong process, không phải live host policy |
| Canary ẩn | Hai DB có cùng allowed rows nhưng canary ẩn khác nhau cho cùng count `3` và cùng denial tĩnh; không có canary, key hay value lộ ở kết quả/lỗi | Không chứng minh adapter-level column suppression |
| Không hỗ trợ | `sum`, `avg`, `min`, `max`, `group_by`, sai case/kiểu/`None` đều `UnsupportedSecureQuery` với cùng một thông điệp, `provider.calls` không đổi; provider trả `bool`/`float`/`Decimal`/`str` làm count cũng bị từ chối | Không có float fallback, đổi đơn vị hay overflow path cho phép chưa chọn |
| Caller | `query_projection()` với cùng predicate vẫn trả `count == 3` và từ chối field bị deny trước provider | Không có `ObjectSet` builder hay API aggregate khác ngoài `aggregate()` |

Quyết định gating result dùng operation `count` (cùng tên đã dùng bởi `count_requested`), giữ `"aggregate"` là tên operation dự phòng của `T17-D4`. Không có bằng chứng PostgreSQL, traversal, Function, group-by, snapshot xuyên request hay federation từ phần này; không tự duyệt `T17-D*`.

**Liên kết:** [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận C10](../../product-readiness.md#ma-tran-core-ontology) · [Consumer contract §2](consumer-contract.md#2-query--objectreft--invoke) · [Object model](object-model.md) · [Property model](property-metadata-model.md) · [Link visibility](link-visibility-traversal.md) · [ObjectRef](object-ref.md) · [Interface](interface-polymorphism.md) · [Trust model §4.2](trust-model.md#42-query-và-metadata) · [Adapter contrast](adapter-contrast.md) · [Product scope](product-scope-profile.md) · [Meta-model §24](../05-ontology-meta-model.md#sec-24) · [§39](../07-governance-and-security-model.md#sec-39) · [Query](../../../src/codology/query.py) · [Adapter](../../../src/codology/adapter.py) · [Query tests](../../../tests/test_query.py) · Worker record: [S7-T17](../../../artifacts/sprint-7/s7-t17-worker.md)
