# Link Visibility — Module Exports, Navigable Traversal and Runtime Authority (C06)

*C06 bắt đầu là đề xuất cho S7-T15. S9-T10–T15 bổ sung graph binding, explicit-route planning, governed SQLite multi-hop execution, result composition và discovery theo exact source/target versions; đây là bằng chứng local của lát cắt SQLite, không phải generic `query(traverse=...)` hay backend-support claim. Các nhãn Static/Local/Chưa chứng minh tiếp tục mô tả đúng bằng chứng, không đánh PASS cho profile, production hay release.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn và bốn lớp không được gộp

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, Load/Link hoặc chữ ký source hiện có | Đã chạy đúng trên dữ liệu thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng trên backend đối chứng, tenant hay process khác |
| **Chưa chứng minh** | Không có bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S8/S9 | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T15-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu này tự chọn công nghệ hay ngưỡng số |

Bốn lớp của C06 phải đọc riêng, kể cả khi cùng xuất hiện trong một `query(..., traverse=...)`:

| Lớp | Câu hỏi nó trả lời | Nơi enforce hiện tại | Không phải |
| --- | --- | --- | --- |
| `Module.exports` | Definition có được module khác **reference** không | Load/Link, theo identity ([linking.py](../../../src/codology/linking.py#L411-L430)) | Quyền đọc dữ liệu lúc runtime |
| `Link.traversal` | Cạnh được **khai** là `navigable` hay `internal` | Declaration bất biến ([primitives.py](../../../src/codology/declarations/primitives.py#L219-L252)) | Lệnh đích, grant hay bằng chứng pushdown |
| `LinkBinding` | Host map cạnh vật lý | Bản thân chỉ validate cú pháp; `bind_link_graph()`/SQLite `validate_link_bindings()` đối chiếu definition và DDL theo preflight riêng | Không thay policy, capability hoặc quyền |
| Runtime authority | Principal/grant nào đang có hiệu lực cho nguồn và đích | `query._authorize` cho nguồn ([query.py](../../../src/codology/query.py#L319-L329)); đích **chưa có** vì chưa có traversal | Export, khai báo cạnh hay ref đã phát hành |

Ba nguyên tắc đọc bắt buộc:

1. **Export không cấp quyền.** `NotExported` là lỗi pha Link khi reference cross-module tới identity không nằm trong `exports`; nó không tạo `ReadGrant` cho target và không chạy ở mỗi lần đọc ([developer contract §2.1](developer-contract.md#21-module-và-luật-export), [definition identity](definition-identity.md)).
2. **`navigable` không phải traversal.** Đây là visibility của cạnh trong declaration; một adapter chưa có pushdown đạt conformance phải từ chối, kể cả khi cạnh `navigable` và target đã export ([trust model §4.2](trust-model.md#42-query-và-metadata), [adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite)).
3. **Refusal không phải success ca.** SQLite từ chối cả `internal` lẫn `navigable` là hồi quy an toàn; không được đếm nó thành ca traversal thành công hay suy ra target tồn tại từ message từ chối ([product readiness C06](../../product-readiness.md#ma-tran-core-ontology)).

### 1.2 Phạm vi C06 và phần giao task khác

| Concern | Chủ sở hữu | Ràng buộc từ C06 |
| --- | --- | --- |
| Hướng, inverse, `one`/`many`, RI của cạnh | C05/T14, [link relationship](link-relationship.md#current-runtime) | C06 dùng E1 đã chọn và RI-1..RI-4; không định nghĩa lại cardinality hay inverse |
| `ObjectRef`, resolve/invoke và live auth của một handle | C07/T12, [object ref](object-ref.md#current-runtime) | Traversal trả handle/row theo cùng cửa grant; resolve riêng lẻ **không thay** bằng chứng traversal |
| Page, order, cursor, count và provider pushdown | C10/T17, [consumer contract §2](consumer-contract.md#2-query--objectreft--invoke) | C06 yêu cầu policy đích vào `cursor_scope` trước khi phát cursor; không mở aggregate mới |
| Mapping FK/association table và sự khác SQLite/backend | C12/T18, [adapter contrast](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý) | C06 chỉ nói kết quả policy phải đúng trước khi map vật lý trả row |
| Identity/version/export của target | C03/T10, [definition identity](definition-identity.md) | Export là điều kiện Link; runtime vẫn kiểm `DefinitionKey` đích |
| Property-level sensitivity và redaction chung | C02/T9, T3-D6, T12-D3 | C06 cấm lộ field/ existence qua traversal; schema error versioned do owner chốt |
| Chọn backend và ngưỡng conformance | T2/T4 + owner | PostgreSQL/psycopg là đề xuất, chưa duyệt; không tự đặt ngưỡng hay gọi S8 là PASS |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`; không thêm capability, join, codec hay endpoint trong Sprint 7. Mọi fixture ở §4 là đặc tả S9.
- Không tuyên bố traversal `navigable` chạy được, policy đích đã được enforce, hay backend đối chứng đã conformance. Không dùng resolve/ref đã kiểm grant để thay ca traversal.
- Không tự duyệt `T15-D*`, không đổi status của [sprint plan](../../sprint-plans/sprint-7.md), không đánh PASS cho C05/C06, F01/F03/F08, runtime, production hay release.

## 2. Hiện trạng quan sát được

<a id="current-runtime"></a>

### 2.1 `Module.exports` và cạnh `navigable` là hai lớp tĩnh

[`Module`](../../../src/codology/declarations/primitives.py#L120-L155) thu hẹp mọi definition của module khi Load, lưu `exports` theo [`LoadedModule`](../../../src/codology/loading.py#L108-L116) và cho phép module khác reference identity nằm trong `exports`. Pha Link áp kiểm này cho `reads`, `writes`, `calls`, `links.*`, `result`, `payload` và `effects` ([linking.py](../../../src/codology/linking.py#L215-L234), [linking.py](../../../src/codology/linking.py#L411-L430)); cross-module thiếu export → `NotExported`. [`Link[target, cardinality, traversal]`](../../../src/codology/declarations/primitives.py#L219-L252) chỉ nhận `"one"|"many"` và `"navigable"|"internal"`; nó không chứa principal, grant hay lời hứa đọc đích. E1 `procurement.purchase_order.budget` được khai `navigable` trong [procurement.py](../../../examples/procurement_finance/procurement.py#L36), target `finance.budget` nằm trong `exports` của [finance.py](../../../examples/procurement_finance/finance.py#L42), và ca gỡ export có sẵn trong [scenarios.py](../../../examples/procurement_finance/scenarios.py#L53-L72).

Hệ quả trung thực: unexported cross-module bị chặn **trước runtime**; T10 preflight cũng từ chối mapping sai target/version/export/declaration và SQLite DDL yếu. Preflight không chạy tự động trong `query()`/provider và không cấp quyền/capability; bỏ qua preflight vẫn không mở traversal, vì SQLite provider tiếp tục từ chối mọi Link.

### 2.2 `LinkBinding`, `query` và adapter: ba điểm lệch

| Điểm quan sát được | Bằng chứng | Gap cho C06 |
| --- | --- | --- |
| `LinkBinding` chỉ validate cú pháp khi khởi tạo; T10 có preflight riêng so khớp declaration/export và SQLite DDL | [query.py:142–155](../../../src/codology/query.py#L142-L155), [link_graph.py](../../../src/codology/link_graph.py), [conformance/links.py](../../../conformance/links.py) | `query()` không tự gọi preflight; không có grant đích/capability traversal |
| Test query khai binding `budget` (`internal`) và `budget_view` (`navigable`) trong khi `PurchaseOrder` thử nghiệm không khai link nào | [test_query.py:42–49](../../../tests/test_query.py#L42-L49), [test_query.py:103–106](../../../tests/test_query.py#L103-L106) | Có thể map cạnh "ảo"; declaration `navigable` không tự bảo vệ runtime |
| `query` authorize nguồn, kiểm `target` class khớp `from_`, validate predicate/limit/`traverse` rồi gọi `provider.fetch` | [query.py:259–305](../../../src/codology/query.py#L259-L305) | Kiểu `target` là của **nguồn**; không có đường customize target identity của cạnh, không có grant đích, không đối chiếu declaration |
| `cursor_scope` băm definition+grant nguồn, predicate, order và tên `traverse` | [query.py:380–398](../../../src/codology/query.py#L380-L398) | Chưa băm policy đích, phiên bản binding hay bằng chứng capability; grant đích đổi không làm cursor cũ vô hiệu |
| `SQLiteProvider.fetch` từ chối binding sai version, link không map, `internal`, và **mọi** `navigable` vì thiếu pushdown đạt conformance | [adapter.py:676–697](../../../src/codology/adapter.py#L676-L697) | Đây là refusal đúng; không có nhánh trả row đích, nhưng message khác nhau theo lý do là kênh cần redaction đề xuất |
| Khi không có `traverse`, adapter lọc tenant/scope của grant, pushdown predicate, rồi mới page/count phát cursor | [adapter.py:723–785](../../../src/codology/adapter.py#L723-L785) | Thứ tự đó đúng cho read thường; traversal phải áp cho **cả đích** trước khi dùng chung page/count/cursor |
| `plan_link_route()` chuẩn hóa chuỗi edge caller chọn trên graph đã bind | [`link_plan.py`](../../../src/codology/link_plan.py), [`test_link_plan.py`](../../../tests/test_link_plan.py) | Kiểm tra route chính xác và authority source/edge/intermediate/target, rồi capability toàn tuyến trước khi trả plan; không đọc provider, discovery hay execution |

[`Capability`](../../../src/codology/binding.py#L28-L32) hiện chỉ có `ATOMIC_TRANSACTION` và `OUTBOX`; `MissingCapability` được kiểm cho write ([binding.py:480–483](../../../src/codology/binding.py#L480-L483)). Chưa có provider traversal capability hay conformance record. `plan_link_route()` nhận callback kiểm khả năng toàn tuyến, nhưng callback này chưa gắn với provider và không chứng minh năng lực thực thi. Đây là đề xuất `T15-D1`, không được viết thành provider capability đã có.

### 2.3 Quyền thực tế và ranh giới với resolve

`_authorize` kiểm `grant.principal == principal.identity`, `grant.tenant == principal.tenant`, `grant.definition == from_` và `grant.permission in principal.permissions` trước fetch ([query.py](../../../src/codology/query.py#L319-L329)); host dựng lại principal/grant cho mỗi request, engine không tự refresh hay tự thu hồi ([trust model §4.1](trust-model.md#41-ai-enforce-cái-gì)). [`VersionedRef`](../../../src/codology/query.py#L158-L184) mang seal nội tiến trình và không mang authority; `ctx.resolve` kiểm lại grant hiện hành ([engine.py](../../../src/codology/engine.py#L690-L707)). Đó là một ca C07 hợp lệ, nhưng resolve một handle **không** đi qua cạnh, không trả tập đích và không thay ca traversal S9.

Tóm tắt: `exports` = Link-time identity visibility; `navigable` = declaration eligibility; static Link graph/preflight = declaration và mapping; `plan_link_route()` kiểm tra authority theo request và capability toàn route nhưng không đọc hay thực thi; authority hiện có của query vẫn do `Principal`/`ReadGrant` và policy được truyền vào kiểm ở cửa query; adapter SQLite vẫn từ chối traversal.

## 3. Hợp đồng đề xuất cho C06

<a id="proposed-semantics"></a>

| ID | Quy tắc | Enforce đề xuất / trạng thái |
| --- | --- | --- |
| C06-R1 | Ba lớp export, visibility cạnh và authority luôn tách; `NotExported` ở Link, `internal`/`navigable` ở declaration, grant ở cửa query | Static/Local cho hai lớp đầu; đề xuất cho cửa query có đích |
| C06-R2 | Trước khi chạm row đích: authorize principal+grant nguồn → đối chiếu cạnh đã link (`navigable`, export, binding `name`/`target`/`traversal` khớp declaration) → capability/conformance proof → authorize grant đích. Chỉ sau đó pushdown, order, page, cursor, rồi count | Đề xuất; thứ tự là hợp đồng, không phải tối ưu ([consumer contract §2.1](consumer-contract.md#21-chữ-ký-query-và-thứ-tự-áp-policy)) |
| C06-R3 | Quyền đích không suy từ quyền nguồn, từ `navigable`, từ `exports` hay từ ref đã phát hành; mỗi cạnh cần policy đích rõ ràng | Đề xuất P0: `ReadGrant` đích riêng; derivation có biên là `T15-D2` |
| C06-R4 | Provider phải khai capability traversal **và** có bằng chứng conformance trên adapter đó; thiếu một trong hai thì từ chối trước fetch, không fallback sang lọc client, page rỗng hay resolve lẻ | Đề xuất `T15-D1`; hiện không có capability traversal |
| C06-R5 | `internal` không bao giờ là traversal công khai; binding trỏ cạnh không khai, sai target hay sai traversal thì từ chối, kể cả khi tên cạnh tồn tại trong host config | Đề xuất; phần `internal` đã có Local refusal ở adapter |
| C06-R6 | `cursor_scope` phải băm canonical source policy + edge identity/version + policy đích + conformance fingerprint; cursor của policy khác, grant đã thu hồi hoặc edge khác → `InvalidCursor`, không row | Đề xuất; hiện mới băm nguồn + tên traverse ([query.py:380–398](../../../src/codology/query.py#L380-L398)) |
| C06-R7 | Row, count và cursor chỉ đến từ **một** tập đích đã lọc policy, giữ RI-1..RI-4 của C05; `one` có ≥2 đích là violation, không `.fetchone()` bỏ row, không count đã lọc che hỏng | Đề xuất S9; [link relationship §3.4](link-relationship.md#ri-invariants) |
| C06-R8 | Mọi ca từ chối traversal trả cùng một envelope đã chốt: không row, field, count/cardinality, cursor, target identity hay thông báo "tồn tại ở tenant/scope khác"; mức/code cụ thể là `T15-D4` | Đề xuất; message hiện tại còn khác nhau giữa internal/navigable/không map |
| C06-R9 | Thu hồi có hiệu lực ở request tiếp theo do host dựng principal/grant mới; cursor phát hành dưới grant cũ bị vô hiệu. Engine không tự phát hiện thay đổi ở nguồn policy | Đề xuất nối `T3-D1`; Local cho việc grant được đọc mỗi lần gọi |
| C06-R10 | SQLite từ chối `internal` và `navigable` được giữ như hồi quy an toàn; ca này không bao giờ thay ca thành công S9 | Local ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)); đề xuất duy trì |

### S9 explicit-route planning

`plan_link_route()` nhận `DefinitionKey` nguồn chính xác và chuỗi `BoundLink` có thứ tự do caller chọn; mỗi edge phải khớp source, name, target và version trong graph đã bind. Nó trả cùng một `LinkRoutePlan` cho một hoặc nhiều hop, giữ nguyên cardinality/optionality từng cạnh, không tổng hợp inverse và không tìm hay xếp hạng tuyến.

Trước khi trả plan, authority của request phải cho phép nguồn, từng edge và mỗi definition đích/trung gian; sau đó một capability gate metadata-only phải cho phép toàn plan. Edge thiếu/bị ẩn, policy deny, authority unavailable và capability không hỗ trợ cùng dùng một thông báo tĩnh. Discontinuity, lặp edge/definition/chu trình và vượt giới hạn là lỗi input có thể sửa mà không nêu graph. `max_hops` bắt buộc do caller cung cấp và được ghi trong plan. Planner không đọc provider, không thực thi edge, không tìm tuyến, không cấp grant hay conformance proof; executor phải authorize và kiểm capability/conformance lại trước provider work. Expansion/rows/time/cancel vẫn thuộc biên thực thi, chưa được chứng minh ở bước plan.

### S9 governed one-edge execution

`execute_link_edge()` chạy đúng một cạnh của plan một hop. Nó yêu cầu `LinkMappingProof` đã preflight, gắn với đúng file và DDL mà provider mở, và từ chối nếu plan có nhiều hơn một cạnh. Trước khi đọc đích, executor kiểm lại authority nguồn/cạnh/đích và capability gate của request hiện hành; grant nguồn phải khớp row đã phát hành, còn grant đích không được mở rộng tenant hay scope của row nguồn. Chỉ sau đó nó dùng cửa `query()` đã authorize với predicate đúng cột khóa đích từ mapping đã khai. Mọi lỗi policy/provider được gom về một thông báo tĩnh, không kèm field, row hay count.

Với cạnh `one`, executor đếm toàn tập đích đã authorize và đọc tối đa hai row: null FK trên cạnh optional là absence (`present=False`), còn FK không null mà thiếu đích, hai đích trùng hoặc thiếu target bắt buộc là corruption. Hai kết quả này tách biệt; cả denial lẫn corruption đều không nêu key, tenant/scope hay giá trị canary của đích. Bằng chứng file-backed có observer độc lập và không làm đổi state hay Action. Đây là một cạnh, không phải tuyến `A → B → C`, discovery, inverse tự sinh hay capability/conformance của PostgreSQL; provider capability traversal vẫn chưa được duyệt.

### S9 governed explicit-route execution

`execute_link_route()` là một request consumer cho chuỗi `BoundLink` caller chọn. Engine kiểm lại authority của từng definition/edge, `ReadGrant` và `QueryPolicy` riêng cho mọi node; capability adapter `SQLiteLinkRouteAdapter` recheck route, mapping và `LinkMappingProof` gắn đúng file/DDL. Sau các gate, adapter thực thi nguyên route trong một `SELECT` với scope/tenant ở mỗi hop, không gọi public `query()` theo cạnh, không postfilter graph và không đọc bảng ngoài route. Một statement cho cùng SQLite snapshot giữa các hop.

Mapping đọc hỗ trợ source-FK `one` và target-FK `many`, qua composite tenant FK đã preflight. Nhánh fan-out/fan-in chỉ trả tập target objects; các đường về cùng `(DefinitionKey, tenant, key)` được dedupe, không expose path. Optional thiếu cạnh bỏ nhánh; FK không-null bị dangling hoặc cạnh required thiếu đích gây lỗi corruption tĩnh và hủy toàn response.

`LinkTraversalLimits` bắt buộc caller cấp depth, candidate expansions, target rows, work units, timeout và cancellation cho execution; không có numeric default. `max_expansions` giới hạn hàng route candidate sau JOIN, `max_rows` giới hạn target identity duy nhất, `max_work_units` chặn theo progress callback mỗi 1.000 SQLite VM opcodes. Observer trusted nhận measurement sau cleanup; budget/time/cancel/corruption không trả partial result hay giả như no-path. Lặp definition/edge và chu trình vẫn bị T11 từ chối. Discovery có bộ giới hạn riêng và chỉ trả unique/no-path sau khi search trong bound đã hoàn tất; xem §S9 route discovery. `SQLiteProvider.fetch(traverse=...)` và PostgreSQL không được mở bởi claim này.

### S9 paged route result

`query_link_route()` không mở thêm đường traversal hay capability mới: nó nhận chính plan và tập đích đã authorize của `execute_link_route()`, rồi áp predicate/order/count/page trên tập đó. Filter và order chỉ đọc field đích nằm trong projection policy (nếu có codec thì operand được validate/encode và value được decode trước khi so sánh); bản chất là **bounded pre-authorized evaluation**, với biên cứng là `LinkTraversalLimits` do caller cấp và adapter kiểm trong câu JOIN — **không phải SQL pushdown của predicate route**, không có client postfilter không biên và không hứa snapshot qua nhiều request. Số `count` là số target identity khác nhau đã lọc, không phải số đường hay số hàng JOIN; cardinality `one`/`many` của từng cạnh vẫn là ràng buộc RI, không phải result count.

`route_query_scope()` băm plan (nguồn, từng cạnh có tên/đích/visibility/cardinality/optionality/chiều FK/`max_hops`), grant và revision policy của mọi node, mapping fingerprint, codec và hình dạng query (filter node, predicate canonical, order, `limit`, `count_requested`). `InvalidCursor` là kết quả khi đổi một thành phần giữa các page; thay grant/authority hoặc drift DDL thì cửa route từ chối cả request trước khi đọc. Row đích vẫn là `QueryRow` do adapter phát hành: `as_ref()` cho `VersionedRef` có đúng definition/version/key/revision và resolve kiểm grant live. Ref đó là parameter `ObjectRef` hợp lệ của một Action khai báo: `engine.invoke()` resolve lại dưới grant hiện hành, handler thấy object có kiểu, và scope thu hồi/tenant khác/permission thiếu/ref chỉnh sửa cho kết quả DENIED trước khi có guarded mutation; observer đọc state độc lập xác nhận chỉ một version bump có guard khi authorize. Ref không cấp quyền và không thay cho cửa Function (T16–T17). Route discovery được mô tả riêng ở §S9; không có inverse tự sinh hay PostgreSQL claim.

### S9 route discovery by exact endpoints

`discover_link_route(graph, source, target, ...)` nhận chính xác hai endpoint `DefinitionKey` (identity/version), quyền theo request cho node/cạnh, gate capability tuyến và `LinkRouteDiscoveryLimits` bắt buộc. Engine chỉ tìm qua cạnh đã khai báo, bind, có hướng, `navigable` và các definition được export. Nhánh `internal`, không export, bị ẩn/từ chối hoặc không được capability hỗ trợ không được tính vào nhập nhằng; policy/capability lỗi hay unavailable tạo lỗi search unavailable, không được coi là no-path.

Search đếm tuyến đơn giản, không đếm Object đích: hai path hội tụ cùng đích vẫn là nhập nhằng. Không có path hỗ trợ thì `NoLinkRoute` dùng cùng thông điệp tĩnh bất kể cạnh/nút ẩn nào chặn; đúng một path trả `LinkRoutePlan`; từ hai path trở lên trả `AmbiguousLinkRoute` và caller phải chọn chuỗi Link tường minh qua `plan_link_route()`. API không lộ danh sách/xếp hạng path, không thực thi route hay đọc row của provider. Plan trả về đi qua cùng `execute_link_route()` / `query_link_route()`, nơi reauthorize từng node/cạnh, kiểm grant/policy từng hop và áp mapping proof cùng execution limits.

`max_depth` là số hop tối đa; definition lặp, cycle và self-loop theo quy tắc simple-route của T11. `max_expansions` giới hạn số cạnh đi ra được xét, `max_work_units` giới hạn các lần kiểm edge/policy/capability, còn `timeout_seconds` và cancellation event giới hạn thời gian search. Caller phải cấp mọi giá trị. Nếu có nhánh hiển thị được tiếp tục vượt `max_depth`, hoặc expansion/work/time/cancel làm gián đoạn phần search còn lại, discovery trả lỗi limit/cancel tĩnh thay vì khẳng định tuyến duy nhất hay no-path; không bao giờ thực thi tuyến đầu tiên trước khi tìm xong. Chỉ search hoàn tất mới được kết luận không có tuyến.

Ví dụ [`examples/governed_read/`](../../../examples/governed_read/README.md) cho thấy cách consumer dùng hợp đồng này qua toolset của host: `links=` đi thẳng vào `plan_link_route()`, `target=` đi vào `discover_link_route()`. Ở cửa host, nhập nhằng và no-path đều thành một refusal thống nhất, không kèm số tuyến hay định danh đích; consumer xử lý bằng cách yêu cầu caller chỉ định chuỗi Link rồi retry, hoặc dừng an toàn với no-path. Cấp/thu grant cạnh `reservations` làm discovery đổi từ unique sang nhập nhằng mà không đổi declaration, mapping hay consumer.



Thứ tự R2 có thể đọc như một hợp đồng một chiều (chưa có implementation trong Sprint 7):

```text
principal/grant nguồn → cạnh đã link + export + binding khớp → capability/conformance
→ principal/grant đích → pushdown cả hai đầu → RI-1..RI-4 → order → limit/page → cursor → count
```

Đường bị cấm: đọc row rồi mới authorize đích; lấy `.fetchone()` rồi bỏ đích thứ hai; postfilter client-side không biên; trả count trước khi lọc đích; phát cursor trong nhánh từ chối; dùng resolve riêng lẻ thay cạnh; dùng `navigable` để bỏ qua grant đích.

## 4. Fixture C06 — ca S9 và các ca bác bỏ

<a id="fixtures"></a>

Thiết lập chung (đề xuất S8/S9): dùng nguyên declaration/handler E1 của [link relationship §3.2](link-relationship.md#selected-edges) và [adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý); cùng snapshot/version, cùng `Principal`/`ReadGrant` do host dựng, seed source `PO-1` tenant A/team1 và target `B-1` cùng tenant/scope; quan sát state bằng connection độc lập. Hai lần chạy tách biệt: baseline SQLite và adapter đã qua conformance S8 (PostgreSQL chỉ là đề xuất T2). Mỗi deployment phát handle/row của chính nó; không serialize seal hay ref giữa hai process ([object ref §2.4](object-ref.md#24-in-process-hay-wire-trạng-thái-đề-xuất)).

### 4.1 F-C06-NAV-SUCCESS — traversal `navigable` thành công trên adapter đã chứng minh

| Bước / quan sát | Kết quả mong đợi | Bằng chứng hiện trạng / trạng thái |
| --- | --- | --- |
| Deployment khai capability traversal và có record conformance của chính adapter đó | Gate pass **trước** fetch; thiếu một trong hai thì không gọi cạnh | **Chưa chứng minh**; `Capability` hiện không có trường này (`T15-D1`) |
| `query(from_=procurement.purchase_order, traverse="budget", principal=P, grant=source+target, order, limit, count_requested=True)` | R2 chạy trọn trước khi trả: page chứa **đích** `finance.budget` đúng `DefinitionKey`/key/revision, không chứa row nguồn; count đếm đúng tập đích đã lọc; `next_cursor` gắn policy nguồn+cạnh+đích | **Đề xuất S9**; SQLite hiện từ chối ([adapter.py:684–697](../../../src/codology/adapter.py#L684-L697)) |
| `page.rows[0].as_ref()` rồi resolve/invoke dưới grant live | Handle đích được phát từ row đã authorize; resolve kiểm lại grant; traversal không cấp quyền ghi hay self-authorize | **Local** cho đường C07 ([object ref F-C07-RESOLVE](object-ref.md#41-f-c07-resolve--ca-thành-công-một-đường)); lặp S9, không thay traversal |
| Trang tiếp theo bằng `next_cursor` và count | Cùng expected set/order do fixture định; không lệch tenant/scope; count không đổi ngoài thay đổi dữ liệu có chủ đích | **Đề xuất S9**, nối T17/T15-D5 |
| Connection độc lập đọc lại sau ca read | State source/target không đổi; không ledger/outbox mới | **Đề xuất**; Local cho read-only fetch hiện tại ([adapter.py:754–766](../../../src/codology/adapter.py#L754-L766)) |
| Chạy cùng ca trên SQLite | `UnsupportedSecureQuery`, **không có page/count/cursor đích**; đây là F-C06-SQLITE-REFUSAL, không được ghi là ca thành công | **Local** ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)) |

### 4.2 Các ca bác bỏ bắt buộc

| ID | Dựng | Kết quả quan sát được mong đợi | Bằng chứng hiện trạng |
| --- | --- | --- | --- |
| F-C06-SOURCE-DENIED | Principal A dùng grant tenant B hoặc definition/permission khác cho nguồn | `ReadDenied` trước fetch; không row, count, cursor hay metadata nguồn/đích; state không đổi | **Local** cho nguồn ([query.py:319–329](../../../src/codology/query.py#L319-L329)); traversal đích là đề xuất |
| F-C06-INTERNAL | Cạnh khai `internal` hoặc binding đánh dấu `internal`, `count_requested=True` | Từ chối trước khi đọc đích; không page, không count, không cursor; envelope không tiết lộ cạnh có target hay không | **Local refusal** ([adapter.py:690–693](../../../src/codology/adapter.py#L690-L693)); redaction đồng nhất là đề xuất |
| F-C06-UNEXPORTED | Gỡ `finance.budget` khỏi `Module.exports`, hoặc host khai `LinkBinding` tới identity không export | Link trả `NotExported`, không có cạnh để query; nếu binding lọt qua Link thì fail ở đối chiếu binding/declaration, không row/field/identity đích | **Static/Local** cho Link ([linking.py:411–430](../../../src/codology/linking.py#L411-L430), [scenarios.py:61–72](../../../examples/procurement_finance/scenarios.py#L61-L72)); runtime gate là đề xuất |
| F-C06-TENANT | `B-1` chỉ tồn tại tenant B; query traversal dưới grant tenant A có grant đích A | Không row đích, không `count > 0`, không cursor; error không nêu tenant B có target | **Local** cho lọc tenant read thường ([adapter.py:723–727](../../../src/codology/adapter.py#L723-L727)); ca traversal là đề xuất S9 |
| F-C06-SCOPE | `B-1` ở scope `team2`; grant đích chỉ `team1` | Không target/page/count/cursor; scope khác không được suy ra từ error hay metadata | **Local** cho lọc scope read thường; traversal là đề xuất |
| F-C06-REVOKED | Sau trang 1, host dựng principal/grant mới đã mất `budget.read` hoặc scope; dùng `next_cursor` cũ | `ReadDenied`/`InvalidCursor` theo envelope đã chốt; không row đích, state không đổi; ref/cursor cũ không tự gia hạn | **Local** cho grant mỗi request và scope băm grant ([query.py:289–304](../../../src/codology/query.py#L289-L304)); traversal là đề xuất |
| F-C06-NO-CAPABILITY | Provider không khai capability traversal, chưa có record conformance, hoặc session read-only | Fail trước fetch; không page/count/cursor; không "thử rồi mới biết", không postfilter client-side | **Local** cho refusal pushdown ([adapter.py:694–697](../../../src/codology/adapter.py#L694-L697)) và capability write ([binding.py:480–483](../../../src/codology/binding.py#L480-L483)); capability traversal là đề xuất |
| F-C06-BINDING-MISMATCH | Binding `budget_view` / target sai version / `traversal` không khớp declaration E1 | Từ chối trước khi đọc đích; không row/count/cursor; không dùng tên cạnh để đoán target | **Gap hiện hữu**: test query có binding không có declaration ([test_query.py:103–106](../../../tests/test_query.py#L103-L106)); đối chiếu là đề xuất S8/S9 |
| F-C06-CURSOR-SCOPE | Dùng cursor của traversal E1 dưới grant khác, tenant/scope khác, edge khác hoặc target policy đã đổi | `InvalidCursor`, không row; cursor không mang quyền và không là kênh suy tập bị cấm | **Local** cho scope hiện tại ([query.py:401–412](../../../src/codology/query.py#L401-L412)); phần đích/capability là đề xuất R6 |
| F-C06-NO-LEAK | So sánh envelope của mọi ca âm tính ở trên, kể cả `count_requested=True` | Cùng detail chung cho nhóm từ chối tương đương; không field, row, cardinality, target identity, "exists in B", cấu hình/capability hay cursor; state đọc lại không đổi | **Chưa cam kết**: message hiện tại phân biệt lý do ([adapter.py:687–697](../../../src/codology/adapter.py#L687-L697), [engine envelope](../../../src/codology/engine.py#L582-L601)); thu hẹp là `T15-D4` nối T3-D6/T12-D3 |
| F-C06-SQLITE-REFUSAL | Chạy F-C06-NAV-SUCCESS trên SQLite cho cả cạnh `internal` và `navigable` | `UnsupportedSecureQuery`, `QueryPage` không trả row/count/cursor, state không đổi, adapter được gọi đúng một lần; **không** ghi là traversal thành công | **Local** ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)); giữ làm regression |

Ca thành công và ca từ chối không được gộp: `F-C06-SQLITE-REFUSAL` là hồi quy an toàn, `F-C06-NAV-SUCCESS` mới là đích S9 và chỉ được ghi PASS khi chạy trên adapter đã conformance với R1–R10.

### 4.3 Điều kiện đo và artifact đối chiếu

Mỗi ca ghi: deployment/adapter + capability record, fixture identity/version, principal/grant nguồn và đích, edge name, policy fingerprint, expected set/order/count, envelope quan sát được và state đọc từ connection độc lập. Không so sánh câu SQL thô hay thời gian chạy giữa SQLite và backend khác; không dùng demo tĩnh, checked schema hay resolve trực tiếp thay traversal ([product readiness §phương pháp](../../product-readiness.md#phương-pháp-nghiệm-thu-và-tuyên-bố-hỗ-trợ)).

## 5. Quyết định owner cần chốt

<a id="owner-decisions"></a>

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T15-D1 | Capability và bằng chứng conformance cho traversal | Không thêm capability trong S7; S9 yêu cầu khai báo + conformance record của adapter trước khi mở cạnh | Binding/conformance fixture mới; refusal nếu thiếu | `navigable` tự là capability; SQLite refusal là conformance |
| T15-D2 | Policy đích: grant riêng hay derivation có biên từ grant nguồn | P0 `ReadGrant` đích riêng; derivation chỉ khi owner chốt biên tenant/scope/field | Thêm gate ở query; cursor scope đổi; fixture tenant/scope | Quyền nguồn tự suy sang đích; ref/export tự cấp quyền |
| T15-D3 | Ngoại lệ `internal` cho service identity | P0 không có đường public; mọi ngoại lệ là owner decision riêng | Declaration/binding riêng, audit riêng | `internal` mở được bằng tên grant hay role ngầm |
| T15-D4 | Code và mức redaction của mọi denial traversal | Dùng chung detail cho nhóm tương đương; nối T3-D6/T12-D3/T4-D5 | Đổi envelope, test anti-oracle, compatibility consumer | Message SQLite hiện tại đã là hợp đồng redaction |
| T15-D5 | Nhất quán page/count/cursor của cạnh `many` giữa các lần đọc | Chưa chọn snapshot hay live bounded; không postfilter unbounded; trigger là workload có page nhiều | Isolation/contract rõ; T17 đo cùng policy | Cursor/count hiện tại đủ cho traversal |
| T15-D6 | Field nhạy cảm của đích và cardinality visibility | Từ chối capability khi không enforce an toàn; nối T9/T3-D6 | Fixture deny projection/filter/order/count/error | `DENIED` chung đã che field-level leak |

Các quyết định T1-D*, T2/T4 (backend/support matrix), T3-D*, T9-D*, T10-D*, T12-D*, T14-D* và T17/T18/T19 vẫn do task tương ứng sở hữu; C06 không thay thế chúng.

## 6. Tự đối chiếu, non-claims và liên kết

<a id="traceability"></a>

| Tiêu chí S7-T15 / C06 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Tách `Module.exports`, `internal`/`navigable`, quyền thực tế | §1.1, §2.1–2.3, C06-R1/R3 | Static/Local cho hai lớp đầu; runtime authority là đề xuất |
| Ca S9 traversal `navigable` thành công trên adapter đã chứng minh | F-C06-NAV-SUCCESS, §4.1 | **Đặc tả S9**, chưa chạy; SQLite không thay ca này |
| Policy source/cạnh/đích trước result/count/cursor | C06-R2/R6/R7, §3 thứ tự, §4.3 | Đề xuất; hiện mới có nguồn + tên traverse trong scope |
| Plan tuyến Link caller chọn | [`link_plan.py`](../../../src/codology/link_plan.py), [`test_link_plan.py`](../../../tests/test_link_plan.py) | Local static plan; không phải traversal, execution hay discovery |
| `internal`, unexported cross-module | F-C06-INTERNAL, F-C06-UNEXPORTED, C06-R5 | Static/Local refusal; binding gap là đề xuất |
| Sai tenant/scope, thu hồi quyền, thiếu capability | F-C06-SOURCE-DENIED/TENANT/SCOPE/REVOKED/NO-CAPABILITY | Local cho nguồn và refusal; đích/capability là đề xuất S9 |
| Không rò row/cardinality/metadata/error | C06-R7/R8, F-C06-NO-LEAK, T15-D4 | Đề xuất; current envelope chưa cam kết redaction |
| Giữ regression SQLite từ chối, không tính là success | C06-R10, F-C06-SQLITE-REFUSAL, §4.1 dòng cuối | Local test; tuân thủ |
| Tách observed code / proposed contract / owner choice | §1.1 nhãn, §2, §3, §5, non-claims dưới đây | Tuân thủ |

**Non-claims cuối:**

- Có bằng chứng Local cho route `navigable` explicit `A → B → C` trên SQLite file-backed qua `execute_link_route()`/`SQLiteLinkRouteAdapter`; generic `query(traverse=...)`, route discovery, page/count/cursor và PostgreSQL traversal vẫn chưa được chứng minh.
- Không có generic `Capability` value hay cross-provider conformance registry; capability này chỉ được xác nhận bởi SQLite route adapter và proof storage/DDL-bound của request. QueryPolicy/read grants recheck tại mỗi route request; `HostReadAuthority` nối authority host Python vào field/edge/target/ref/Function cho S9, đọc lại snapshot mỗi trang và mỗi thao tác Function, nhưng không claim tool OMP mới, callback OMP mới hay isolation.
- Không đánh PASS cho C05/C06, F01/F03/F08, runtime, production hay release; không tự duyệt `T15-D*`, không sửa status plan hay tài liệu đã bàn giao.

**Liên kết:** [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận C06](../../product-readiness.md#ma-tran-core-ontology) · [Link relationship](link-relationship.md) · [ObjectRef](object-ref.md) · [Trust model](trust-model.md#42-query-và-metadata) · [Consumer contract §2](consumer-contract.md#2-query--objectreft--invoke) · [Developer contract §2.2](developer-contract.md#22-objecttype-value-link) · [Adapter contrast](adapter-contrast.md) · [Query](../../../src/codology/query.py) · [Adapter](../../../src/codology/adapter.py) · [Linking](../../../src/codology/linking.py) · [Route planner](../../../src/codology/link_plan.py) · [Worker record](../../../artifacts/sprint-7/s7-t15-worker.md)
