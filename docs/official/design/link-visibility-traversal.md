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
| `Module.exports` | Definition có được module khác **reference** không | Load/Link, theo identity ([linking.py](../../../src/codology/model/linking.py#L411-L430)) | Quyền đọc dữ liệu lúc runtime |
| `Link.traversal` | Cạnh được **khai** là `navigable` hay `internal` | Declaration bất biến ([primitives.py](../../../src/codology/declarations/primitives.py#L219-L252)) | Lệnh đích, grant hay bằng chứng pushdown |
| `LinkBinding` | Host map cạnh vật lý | Bản thân chỉ validate cú pháp; `bind_link_graph()`/SQLite `validate_link_bindings()` đối chiếu definition và DDL theo preflight riêng | Không thay policy, capability hoặc quyền |
| Runtime authority | Principal/grant nào đang có hiệu lực cho nguồn và đích | `query._authorize` cho nguồn ([query.py](../../../src/codology/read/query.py#L319-L329)); đích **chưa có** vì chưa có traversal | Export, khai báo cạnh hay ref đã phát hành |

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

[`Module`](../../../src/codology/declarations/primitives.py#L120-L155) thu hẹp mọi definition của module khi Load, lưu `exports` theo [`LoadedModule`](../../../src/codology/model/loading.py#L108-L116) và cho phép module khác reference identity nằm trong `exports`. Pha Link áp kiểm này cho `reads`, `writes`, `calls`, `links.*`, `result`, `payload` và `effects` ([linking.py](../../../src/codology/model/linking.py#L215-L234), [linking.py](../../../src/codology/model/linking.py#L411-L430)); cross-module thiếu export → `NotExported`. [`Link[target, cardinality, traversal]`](../../../src/codology/declarations/primitives.py#L219-L252) chỉ nhận `"one"|"many"` và `"navigable"|"internal"`; nó không chứa principal, grant hay lời hứa đọc đích. E1 `procurement.purchase_order.budget` được khai `navigable` trong [procurement.py](../../../examples/procurement_finance/procurement.py#L36), target `finance.budget` nằm trong `exports` của [finance.py](../../../examples/procurement_finance/finance.py#L42), và ca gỡ export có sẵn trong [scenarios.py](../../../examples/procurement_finance/scenarios.py#L53-L72).

Hệ quả trung thực: unexported cross-module bị chặn **trước runtime**; T10 preflight cũng từ chối mapping sai target/version/export/declaration và SQLite DDL yếu. Preflight không chạy tự động trong `query()`/provider và không cấp quyền/capability; bỏ qua preflight vẫn không mở traversal, vì SQLite provider tiếp tục từ chối mọi Link.

### 2.2 `LinkBinding`, `query` và adapter: ba điểm lệch

| Điểm quan sát được | Bằng chứng | Gap cho C06 |
| --- | --- | --- |
| `LinkBinding` chỉ validate cú pháp khi khởi tạo; T10 có preflight riêng so khớp declaration/export và SQLite DDL | [query.py:142–155](../../../src/codology/read/query.py#L142-L155), [link_graph.py](../../../src/codology/read/link_graph.py), [conformance/links.py](../../../conformance/links.py) | `query()` không tự gọi preflight; không có grant đích/capability traversal |
| Test query khai binding `budget` (`internal`) và `budget_view` (`navigable`) trong khi `PurchaseOrder` thử nghiệm không khai link nào | [test_query.py:42–49](../../../tests/test_query.py#L42-L49), [test_query.py:103–106](../../../tests/test_query.py#L103-L106) | Có thể map cạnh "ảo"; declaration `navigable` không tự bảo vệ runtime |
| `query` authorize nguồn, kiểm `target` class khớp `from_`, validate predicate/limit/`traverse` rồi gọi `provider.fetch` | [query.py:259–305](../../../src/codology/read/query.py#L259-L305) | Kiểu `target` là của **nguồn**; không có đường customize target identity của cạnh, không có grant đích, không đối chiếu declaration |
| `cursor_scope` băm definition+grant nguồn, predicate, order và tên `traverse` | [query.py:380–398](../../../src/codology/read/query.py#L380-L398) | Chưa băm policy đích, phiên bản binding hay bằng chứng capability; grant đích đổi không làm cursor cũ vô hiệu |
| `SQLiteProvider.fetch` từ chối binding sai version, link không map, `internal`, và **mọi** `navigable` vì thiếu pushdown đạt conformance | [adapter.py:676–697](../../../src/codology/adapters/sqlite/provider.py#L676-L697) | Đây là refusal đúng; không có nhánh trả row đích, nhưng message khác nhau theo lý do là kênh cần redaction đề xuất |
| Khi không có `traverse`, adapter lọc tenant/scope của grant, pushdown predicate, rồi mới page/count phát cursor | [adapter.py:723–785](../../../src/codology/adapters/sqlite/provider.py#L723-L785) | Thứ tự đó đúng cho read thường; traversal phải áp cho **cả đích** trước khi dùng chung page/count/cursor |
| `plan_link_route()` chuẩn hóa chuỗi edge caller chọn trên graph đã bind | [`link_plan.py`](../../../src/codology/read/link_plan.py), [`test_link_plan.py`](../../../tests/test_link_plan.py) | Kiểm tra route chính xác và authority source/edge/intermediate/target, rồi capability toàn tuyến trước khi trả plan; không đọc provider, discovery hay execution |

[`Capability`](../../../src/codology/binding.py#L28-L32) hiện chỉ có `ATOMIC_TRANSACTION` và `OUTBOX`; `MissingCapability` được kiểm cho write ([binding.py:480–483](../../../src/codology/binding.py#L480-L483)). Chưa có provider traversal capability hay conformance record. `plan_link_route()` nhận callback kiểm khả năng toàn tuyến, nhưng callback này chưa gắn với provider và không chứng minh năng lực thực thi. Đây là đề xuất `T15-D1`, không được viết thành provider capability đã có.

### 2.3 Quyền thực tế và ranh giới với resolve

`_authorize` kiểm `grant.principal == principal.identity`, `grant.tenant == principal.tenant`, `grant.definition == from_` và `grant.permission in principal.permissions` trước fetch ([query.py](../../../src/codology/read/query.py#L319-L329)); host dựng lại principal/grant cho mỗi request, engine không tự refresh hay tự thu hồi ([trust model §4.1](trust-model.md#41-ai-enforce-cái-gì)). [`VersionedRef`](../../../src/codology/read/query.py#L158-L184) mang seal nội tiến trình và không mang authority; `ctx.resolve` kiểm lại grant hiện hành ([engine.py](../../../src/codology/engine.py#L690-L707)). Đó là một ca C07 hợp lệ, nhưng resolve một handle **không** đi qua cạnh, không trả tập đích và không thay ca traversal S9.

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
| C06-R6 | `cursor_scope` phải băm canonical source policy + edge identity/version + policy đích + conformance fingerprint; cursor của policy khác, grant đã thu hồi hoặc edge khác → `InvalidCursor`, không row | Đề xuất; hiện mới băm nguồn + tên traverse ([query.py:380–398](../../../src/codology/read/query.py#L380-L398)) |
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

The host retains the exact plan in each issued handle. A later direct resolve re-plans that same edge sequence and executes it through the current route adapter before invoking the exact provider resolver; revoked source/intermediate/edge authority, changed route capability or a target no longer present in the authorized route therefore refuses the handle. Resolving a target ref cannot bypass traversal policy.

`max_depth` là số hop tối đa; definition lặp, cycle và self-loop theo quy tắc simple-route của T11. `max_expansions` giới hạn số cạnh đi ra được xét, `max_work_units` giới hạn các lần kiểm edge/policy/capability, còn `timeout_seconds` và cancellation event giới hạn thời gian search. Caller phải cấp mọi giá trị. Nếu có nhánh hiển thị được tiếp tục vượt `max_depth`, hoặc expansion/work/time/cancel làm gián đoạn phần search còn lại, discovery trả lỗi limit/cancel tĩnh thay vì khẳng định tuyến duy nhất hay no-path; không bao giờ thực thi tuyến đầu tiên trước khi tìm xong. Chỉ search hoàn tất mới được kết luận không có tuyến.

Ví dụ [`examples/governed_read/`](../../../examples/governed_read/README.md) cho thấy cách consumer dùng hợp đồng này qua toolset của host: `links=` đi thẳng vào `plan_link_route()`, `target=` đi vào `discover_link_route()`. Ở cửa host, nhập nhằng và no-path đều thành một refusal thống nhất, không kèm số tuyến hay định danh đích; consumer xử lý bằng cách yêu cầu caller chỉ định chuỗi Link rồi retry, hoặc dừng an toàn với no-path. Cấp/thu grant cạnh `reservations` làm discovery đổi từ unique sang nhập nhằng mà không đổi declaration, mapping hay consumer.

S13-T05 connects both entry modes at that planner boundary: explicit selections call `plan_link_route()`, while each completed automatic-search candidate is validated by the same planner. Both return the same `LinkRoutePlan` shape to `query_link_route()` and `execute_link_route()` with the same adapter capability, distinct target set, and request-time checks. The lower-level page count is computed over the complete filtered distinct set before slicing; its cursor scope includes plan, per-node grants and policies, mapping fingerprint, codec, and query shape. Continuations recompute the set under fresh authority; a cursor is not a data snapshot.



Thứ tự R2 có thể đọc như một hợp đồng một chiều (chưa có implementation trong Sprint 7):

```text
principal/grant nguồn → cạnh đã link + export + binding khớp → capability/conformance
→ principal/grant đích → pushdown cả hai đầu → RI-1..RI-4 → order → limit/page → cursor → count
```

Đường bị cấm: đọc row rồi mới authorize đích; lấy `.fetchone()` rồi bỏ đích thứ hai; postfilter client-side không biên; trả count trước khi lọc đích; phát cursor trong nhánh từ chối; dùng resolve riêng lẻ thay cạnh; dùng `navigable` để bỏ qua grant đích.

## 4. Fixture C06 — ca S9 và các ca bác bỏ

<a id="fixtures"></a>

Thiết lập chung (đề xuất S8/S9): dùng nguyên declaration/handler E1 của [link relationship §3.2](link-relationship.md#selected-edges) và [adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý); cùng snapshot/version, cùng `Principal`/`ReadGrant` do host dựng, seed source `PO-1` tenant A/team1 và target `B-1` cùng tenant/scope; quan sát state bằng connection độc lập. Hai lần chạy tách biệt: baseline SQLite và adapter đã qua conformance S8 (PostgreSQL chỉ là đề xuất T2). Mỗi deployment phát handle/row của chính nó; không serialize seal hay ref giữa hai process ([object ref §2.4](object-ref.md#24-in-process-handle-and-durable-host-identity)).

### 4.1 F-C06-NAV-SUCCESS — traversal `navigable` thành công trên adapter đã chứng minh

| Bước / quan sát | Kết quả mong đợi | Bằng chứng hiện trạng / trạng thái |
| --- | --- | --- |
| Deployment khai capability traversal và có record conformance của chính adapter đó | Gate pass **trước** fetch; thiếu một trong hai thì không gọi cạnh | **Chưa chứng minh**; `Capability` hiện không có trường này (`T15-D1`) |
| Public host request `host_link_query(links=("budget",))` calls `plan_link_route()`; `host_link_query(target=finance.budget)` calls exact-version `discover_link_route()`; both feed the same `LinkRoutePlan` to `query_link_route()` / `execute_link_route()` | Return only authorized `finance.budget` targets. Count covers the full distinct, filtered authorized target set before cursor/page; continuation cursor binds the exact plan and live node policies. No source row or route path is returned. | **Local**: `tests/test_host_link_policy.py::test_explicit_and_discovered_routes_return_authorized_targets_and_refs`; multi-hop execution is covered in `tests/test_link_traversal.py`. This is not an installed-backend/profile claim. |
| `page.rows[0].as_ref()` rồi resolve/invoke dưới grant live | Handle đích được phát từ row đã authorize; resolve kiểm lại grant; traversal không cấp quyền ghi hay self-authorize | **Local** cho đường C07 ([object ref F-C07-RESOLVE](object-ref.md#41-f-c07-resolve--ca-thành-công-một-đường)); lặp S9, không thay traversal |
| Next page with `next_cursor` | Reauthorize on each request; count is recomputed over that request's authorized filtered set, before cursor/page. The cursor is not authority and does not promise a database snapshot across requests; grant, policy, route or query-shape drift refuses it. | **Local**: `tests/test_link_query.py::test_paged_route_returns_distinct_targets_count_and_stable_keyset` and cursor-scope cases; a stable database snapshot across requests is not claimed. |
| Independent connection reads fixture state after the read | Source/target data is unchanged; no write, ledger or outbox occurred. The observer is separate from the route adapter and compares against the fixture's declared expected set. | **Local** in the file-backed route and governed-read example tests; no cross-backend result follows. |
| Chạy cùng ca trên SQLite | `UnsupportedSecureQuery`, **không có page/count/cursor đích**; đây là F-C06-SQLITE-REFUSAL, không được ghi là ca thành công | **Local** ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)) |

### 4.2 Các ca bác bỏ bắt buộc

| ID | Dựng | Kết quả quan sát được mong đợi | Bằng chứng hiện trạng |
| --- | --- | --- | --- |
| F-C06-SOURCE-DENIED | Deny the exact source read grant, then retry explicit and discovered host requests | Uniform public refusal; no row, count, cursor or source/target metadata; route adapter is not called; independent observer shows unchanged state | **Local**: `tests/test_host_link_policy.py` reauthorizes source on continuation and discovery; this does not establish every host authority source or profile. |
| F-C06-INTERNAL | Make the only source→target path `internal`; separately add an internal path beside one public path | Discovery ignores the internal path (no false ambiguity); internal explicit planning refuses. With no public path the host returns the same refusal as no-path, with no page/count/cursor. | **Local**: `tests/test_link_discovery.py::test_hidden_unexported_internal_and_denied_paths_do_not_create_ambiguity`, `test_hidden_only_routes_produce_the_same_safe_no_path_error`, and legacy refusal in `tests/test_query.py`; full profile redaction remains a separate check. |
| F-C06-UNEXPORTED | Remove the exact target from cross-module `Module.exports`; also exercise a bound graph whose endpoint is unexported | Link rejects `NotExported`; automatic search excludes it and does not count it as an alternative. At the host boundary, no target existence or endpoint identity is disclosed. | **Static/Local** for Link and discovery filtering (`linking.py`, `tests/test_link_discovery.py`); a future product profile must still run the host integration oracle. |
| F-C06-TENANT | Seed a matching target only in tenant B; request under tenant A with source/edge/target authority scoped to A | No B row, positive count, cursor or existence hint; refusal/empty authorized set follows the configured policy, and the independent observer confirms the B fixture is untouched. | **Local** for per-hop grant/provenance and tenant-safe route execution in `tests/test_link_traversal.py` / `tests/test_host_link_policy.py`; not cross-backend proof. |
| F-C06-SCOPE | Seed a target only in `team2`; the live route grants only `team1` | The target is not returned or counted; no scope or target identity leaks through fields, page, cursor or refusal. | **Local** for narrower per-hop scope and host authorization checks; full error/timing-class comparison remains a downstream oracle. |
| F-C06-REVOKED | Issue page 1 and a cursor; revoke, in separate runs, the source, each directed edge, every intermediate and destination read grant, or a target field/query operation; request page 2 | The new request uses live authority; deny before returning any row/count/cursor. Reuse of an old cursor cannot restore the revoked permission; state is unchanged. This tests request-boundary revocation, not interruption of an already-authorized in-flight read. | **Local**: host tests cover source/intermediate/edge/target/field/cursor revocation, while `tests/test_link_query.py` covers grant/policy/route cursor-scope changes. The full per-edge multi-hop matrix remains an explicit downstream case. |
| F-C06-NO-CAPABILITY | Remove the route adapter's support/proof for the selected plan, or make authority/capability evaluation unavailable | Refuse before provider access; do not postfilter, downgrade to legacy query, or call it no-path when evaluation was unavailable. No rows/count/cursor. | **Local** for the dedicated route capability gate and bounded discovery failures; this is not a generic cross-provider conformance registry or product support decision. |
| F-C06-BINDING-MISMATCH | Supply a discontinuous/wrong-version edge or a mapping proof for another graph/storage; keep the legacy `budget_view` binding case separate | Refuse before reading target data; do not infer target from a name. The host reveals no mapping or target detail. | The legacy binding gap in `tests/test_query.py` is not route evidence. T07's candidate lane must exercise exact graph/proof binding; no broader storage/profile claim is made here. |
| F-C06-CURSOR-SCOPE | Reuse a cursor after changing exact route/version, any node grant/policy, mapping, query shape or live cursor permission | `InvalidCursor` or the host's uniform refusal before adapter access; no result/count/cursor and no permission is inherited from the token. | **Local**: `tests/test_link_query.py` checks route, mapping, grant, policy and query-shape scope; `tests/test_host_link_policy.py` checks live cursor authority. |
| F-C06-NO-LEAK | Compare public replies for no-path, denied/hidden path, internal/unexported, revoked authority, field denial and incomplete search | Public refusal contains no row, field, cardinality, target identity, candidate path or next cursor; count is absent, not an oracle. Protected host instrumentation may retain a bounded refusal reason after cleanup. | **Local** for sampled host refusal and discovery messages. The whole equivalence/timing matrix and any new public surface remain unproven; D12-03 still owns the product authority/redaction boundary. |
| F-C06-SQLITE-REFUSAL | Chạy F-C06-NAV-SUCCESS trên SQLite cho cả cạnh `internal` và `navigable` | `UnsupportedSecureQuery`, `QueryPage` không trả row/count/cursor, state không đổi, adapter được gọi đúng một lần; **không** ghi là traversal thành công | **Local** ([test_query.py:336–371](../../../tests/test_query.py#L336-L371)); giữ làm regression |

The safety refusal for legacy `query(..., traverse=...)` is not the positive case. The dedicated route planner, executor, page query and host integration have Local file-backed SQLite evidence in the named tests; only an adapter/profile lane selected and approved for the product can establish broader support.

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
| Tách `Module.exports`, `internal`/`navigable`, quyền thực tế | §1.1, §2.1–2.3, C06-R1/R3 | Static/Local cho export/visibility; route tests and `HostReadAuthority` exercise live node/edge checks locally. Product authority source remains owner-scoped. |
| Ca S9 traversal `navigable` thành công trên adapter đã chứng minh | F-C06-NAV-SUCCESS, §4.1 | **Local** for the dedicated route path on file-backed SQLite in `test_host_link_policy.py` and `test_link_traversal.py`; not a generic `query(traverse=...)` success or cross-backend PASS. |
| Policy source/cạnh/đích trước result/count/cursor | C06-R2/R6/R7, §3 thứ tự, §4.3 | Local checks cover sampled source/edge/intermediate/target, field, cursor and live revoke paths; complete multi-hop revocation/profile matrix remains a candidate lane. |
| Plan tuyến Link caller chọn và tự động tìm tuyến duy nhất | [`link_plan.py`](../../../src/codology/read/link_plan.py), [`link_discovery.py`](../../../src/codology/read/link_discovery.py), `tests/test_link_plan.py`, `tests/test_link_discovery.py` | Local plan, discovery and governed execution exist; they do not turn legacy `query(traverse=...)` into an allowed fallback. |
| `internal`, unexported cross-module | F-C06-INTERNAL, F-C06-UNEXPORTED, C06-R5 | Static `NotExported` plus Local route-discovery exclusion/refusal tests; the host boundary and exact product profile still need their own lane. |
| Sai tenant/scope, thu hồi quyền, thiếu capability | F-C06-SOURCE-DENIED/TENANT/SCOPE/REVOKED/NO-CAPABILITY | Local route/host tests cover selected per-hop, edge, target, field and cursor denials; no generic provider or production support is claimed. |
| Không rò row/cardinality/metadata/error | C06-R7/R8, F-C06-NO-LEAK, T15-D4 | Sampled Local host/discovery refusals are bounded; full error/timing equivalence and owner-approved public policy remain open. |
| Giữ regression SQLite từ chối, không tính là success | C06-R10, F-C06-SQLITE-REFUSAL, §4.1 dòng cuối | Local test; tuân thủ |
| Tách observed code / proposed contract / owner choice | §1.1 nhãn, §2, §3, §5, non-claims dưới đây | Tuân thủ |

**Non-claims cuối:**

- Local evidence exists for explicit `execute_link_route()` and exact-endpoint discovery through the dedicated route query/host surface, plus page/count/cursor tests on file-backed SQLite. Legacy `query(traverse=...)` remains refused. This evidence does not establish an installed product profile, another backend, production, or a sprint-wide PASS.
- Không có generic `Capability` value hay cross-provider conformance registry; capability này chỉ được xác nhận bởi SQLite route adapter và proof storage/DDL-bound của request. QueryPolicy/read grants recheck tại mỗi route request; `HostReadAuthority` nối authority host Python vào field/edge/target/ref/Function cho S9, đọc lại snapshot mỗi trang và mỗi thao tác Function, nhưng không claim tool OMP mới, callback OMP mới hay isolation.
- Không đánh PASS cho C05/C06, F01/F03/F08, profile sản phẩm, production hay release; không tự duyệt `T15-D*`/D12 decisions, không sửa status plan hay tài liệu đã bàn giao.

## 7. S12-T07 — Hợp đồng traversal và oracle triển khai

Phần này đặc tả S12-T07 cho profile ứng viên; không thêm API legacy, không thay các quyết định owner, và không thu hẹp mục tiêu thành consumer tự JOIN hoặc chỉ từ chối. Cả route tường minh lẫn discovery tự động của engine đều là hành vi dương cần giữ. Mọi khẳng định Local dưới đây chỉ mô tả fixture/test cụ thể; contract không tự thành phê duyệt product, runtime PASS mới hay support matrix.

### 7.1 Hai cách chọn cùng một route

`DefinitionKey` của nguồn và đích là chính xác theo identity **và version**. Host chỉ cho phép endpoint đã đăng ký trong contract của session; tên consumer gửi được ánh xạ sang một definition version do host ghim, không phải selector version tùy ý. Graph chỉ gồm Link có hướng đã link/bind và mapping proof khớp đúng graph/storage; không suy cạnh từ FK, inverse, tên bảng hoặc class.

| Chế độ | Input consumer/host | Plan và execution | Kết quả hợp đồng |
| --- | --- | --- | --- |
| **Explicit route** | Exact source + chuỗi Link có thứ tự (ví dụ `links=("budget",)`); consumer không gửi JOIN hay SQL | Engine kiểm liên tục source/name/target/version của từng cạnh, visibility, export, authority và capability; trả `LinkRoutePlan` bất biến. Cùng route executor/query thực hiện mọi hop. | Chạy đúng route caller chọn; lỗi route không hợp lệ hoặc bị cấm từ chối trước khi có kết quả. |
| **Automatic unique discovery** | Exact source và exact destination (ví dụ `target=finance.budget`); không có `links` | Engine tìm các simple route có hướng trên graph đã bind; chỉ route exported, `navigable`, được cấp authority và capability mới là ứng viên. Đúng một route trả cùng loại `LinkRoutePlan`, sau đó dùng cùng executor/query như explicit. | Tuyến duy nhất được engine tự chọn và chạy; không yêu cầu consumer biết từng hop. Không path trả no-path; từ hai path trở lên trả ambiguity, kể cả khi chúng hội tụ cùng object đích. |

Discovery là khả năng engine bắt buộc cho endpoint chính xác, không phải cú pháp tiện ích để consumer tự duyệt graph. Chỉ khi discovery thực sự nhập nhằng consumer mới có thể chọn một chuỗi Link tường minh rồi retry; no-path, authority/capability unavailable, budget hay cancellation không được biến thành route khác, query rộng hơn, manual JOIN hoặc fallback qua `query(traverse=...)`. Legacy `QueryRequest.traverse` tiếp tục bị từ chối.

### 7.2 Authority, fields, plans và cursors

Mỗi lần đọc tạo một live authority snapshot từ host; caller không thể tự gửi Principal/ReadGrant để thay nó. Trước provider access, engine phải kiểm:

- Read grant và query policy cho **source, mọi intermediate definition và exact destination**; không suy quyền từ nguồn, cạnh, `navigable`, export, handle hoặc cursor. Mỗi node giữ đúng tenant/scope của grant riêng.
- Quyền riêng cho **từng directed edge** `(source, Link name, target)` trong route. Grant một cạnh không cấp cạnh tiếp theo hay cạnh nghịch.
- Capability/conformance và mapping proof cho toàn plan trên đúng provider/storage; thiếu hoặc không đánh giá được thì refuse trước khi đọc.
- Field/query operation chính xác trên target. Projection, predicate/filter, order, count và continuation-cursor permission chỉ được dùng khi operation và các field tương ứng được grant. Intermediate rows/fields/path không phải output API; host có thể dùng mapped join keys nhưng không lộ intermediate identity hay payload. Denied operation/field từ chối toàn reply, không lấy count/page từ tập khác.

Plan giữ exact source, từng edge có version/visibility/cardinality/optionalities, target và bound. Cursor không mang authority: engine scope của nó bao gồm plan chính xác, grant và query-policy revision của mọi node, mapping/codec fingerprint và query shape (filter, order, limit, count); host token còn gắn với session/child/channel/subject/tenant cùng endpoint đã đăng ký. Mỗi continuation lấy snapshot quyền mới và kiểm cursor-operation trước provider access. Đổi plan, grant, policy, field permission, mapping hay query shape phải refuse cursor cũ trước khi trả row.

### 7.3 Authorized set, distinctness, paging và bounded completion

Execution tạo **một tập target đã authorize** từ toàn route. Fan-in từ nhiều source/path tới cùng `(exact target definition, tenant, canonical key)` chỉ cho một target row; page không chứa source/intermediate hoặc đường đi. Predicate chỉ đánh trên field target được cấp; order có tie-break key ổn định trong request. Count, nếu được grant/request, là số target distinct sau predicate trên toàn tập authorized của request, tính **trước** cursor/page — không phải số hàng của page và không tính target/field bị policy loại. Cursor lấy phần tiếp theo của cùng thứ tự.

Không cam kết database snapshot xuyên các request. Trang kế tiếp reauthorize và chạy lại route trên dữ liệu hiện hành; nếu dữ liệu đổi, count của request mới có thể đổi. Cursor chỉ định vị trong query shape/route/policy tương ứng, không ghim dữ liệu và không giữ quyền cũ.

Mỗi host contract cấp limits hữu hạn, bắt buộc, không có numeric default ngầm: discovery có `max_depth`, `max_expansions`, `max_work_units`, timeout và cancellation; execution có `max_depth`, `max_expansions`, `max_rows`, `max_work_units`, timeout và cancellation. Giá trị do host/profile kiểm soát, không để consumer nâng trần.

- Search chưa hoàn tất do depth/expansion/work/time/cancel/unavailable trả limit/cancel/unavailable; tuyệt đối không kết luận unique hoặc no-path từ prefix đã thăm. Discovery không đọc provider, nên refusal search phải xảy ra trước adapter call.
- Execution budget/cancel/corruption sau khi bắt đầu read hủy **toàn response**: không trả prefix rows, count, cursor hay “page rỗng” thay lỗi. Adapter phải cleanup trước khi trả; observer tin cậy có thể ghi bounded outcome sau cleanup, nhưng consumer không thấy telemetry nội bộ. State được đối chiếu độc lập để xác nhận read-only.
- Chu trình không làm search vô hạn: discovery chỉ đếm simple route, bỏ self-loop/repeated definition; explicit plan có cycle/repeated definition bị từ chối trước provider. Nếu graph có một simple route duy nhất cùng một cycle phụ, route duy nhất vẫn discover được; cycle không tự biến thành path thứ hai.

### 7.4 Case matrix và oracle độc lập

Mọi case dùng declaration/version/graph, mapping proof, grants, policy và seed được ghi rõ; expected target key/field/order/count được lập từ fixture manifest trước khi gọi engine, không lấy plan, SQL của provider, API response hoặc output của cùng helper làm oracle của chính nó. Integration gọi bề mặt host `HostLinkReadToolset.dispatch(HostToolCall, ...)`; observer đọc file-backed DB bằng connection độc lập và đối chiếu seed/state. Plan-only unit case bổ sung kiểm tra route chính xác, không thay integration.

| Case | Setup/driver | Expected public result | Independent oracle / lane |
| --- | --- | --- | --- |
| **T07-P-EXPLICIT** | Procurement/Finance E1 (`PurchaseOrder@v` → `Budget@v`), fixture file-backed có expected targets; đủ grant cho source/target, edge và target fields. Gửi `source` + `links=("budget",)` qua host. | Chỉ target Budget được phép; distinct rows, projection, count trên toàn authorized set và cursor đúng route; không có source/path metadata. | Fixture manifest liệt kê PO→Budget keys/expected values; connection độc lập đọc seed + target; engine integration qua host. Dùng đúng adapter/lane được chọn, không biến legacy traverse thành ca positive. |
| **T07-P-AUTO-UNIQUE** | Exact source/destination `Member@v`→`Book@v` trong graph library chỉ có một public simple path; gửi `source` + `target`, bỏ `links`. | Engine tự discover plan rồi chạy cùng route query; rows/count/order bằng explicit route trên cùng fixture, không yêu cầu consumer chỉ định hop. | So sánh expected Book keys từ seed và explicit/auto output; xác nhận adapter thực thi discovered plan. Đây là positive automatic engine path, không phải chỉ test planner/refusal. |
| **T07-P-CROSS-DOMAIN** | Chạy cùng `HostLinkReadToolset`/consumer trên library và clinic fixtures; clinic dùng `Sample@v`→`Finding@v` qua `Aliquot@v`. Bổ sung Procurement/Finance làm nghiệp vụ đại diện sản phẩm. | Mỗi domain có explicit và unique-discovery success; cùng core contract, grants per node/edge, field policy, count/page/refusal, không có nhánh engine riêng theo tên miền. | Khai báo/seed riêng từng miền, expected sets độc lập và DB observer riêng; chạy qua host API. Existing governed-read example/test là Local evidence cho library+clinic, không thay installed product candidate hay backend đã được duyệt. |
| **T07-N-NO-PATH** | Exact registered endpoints nhưng không có eligible route; lần lượt tạo missing, hidden/denied-only route. | No-path/refusal envelope chung, không row/count/cursor/path hoặc endpoint existence. Authority/capability unavailable là lỗi unavailable, không gộp no-path. | Kiểm response bytes và adapter call count; observer đối chiếu source/target fixture độc lập. |
| **T07-N-AMBIGUOUS** | Hai distinct authorized, supported simple routes tới cùng exact endpoint; có thể hội tụ cùng target object. | Discovery từ chối ambiguity, không chọn declaration-order winner, không lộ số/tên path hoặc partial page. Nếu caller chọn rõ một path, explicit retry mới được chạy route đó. | Fixture graph liệt kê hai path trước khi gọi; assert zero executor call trên discovery ambiguity, rồi verify explicit retry với expected target set. |
| **T07-N-CYCLE** | Cycle/self-loop cạnh tranh một route; thêm fixture chỉ có cycle hoặc explicit sequence lặp definition. | Discovery đếm simple routes: cycle-only là no-path, unique simple path vẫn success; explicit cycle/repeat bị refuse. Không treo, không tính cycle là ambiguous route. | Graph oracle enumerates simple paths independently; adapter-call counter xác nhận invalid explicit plan không đọc provider. |
| **T07-N-BUDGET-CANCEL** | Hạn depth/expansion/work/time sau khi search đã gặp một path nhưng còn nhánh chưa xét; cancellation trước/sau một bước; execution giới hạn rows/work/time giữa kết quả. | Search trả limit/cancel chứ không unique/no-path; execution trả một refusal, không prefix/page/count/cursor. | Bounded fake clock/event + measurement sink; assert provider untouched for search refusal, and separate DB connection plus post-cleanup observer confirms no result/state change for execution refusal. |
| **T07-N-INTERNAL-UNEXPORTED** | Internal-only path; internal path beside one public path; cross-module target removed from exports. | Internal/unexported không phải ambiguity candidate; internal explicit refuses, no eligible public path gives same no-path envelope; unexported fails Link. Không lộ target/path/field/count/cursor. | Static `NotExported` assertion + graph fixture and public host call; adapter call count and external seed observer. |
| **T07-N-REVOKE** | Page 1 emits cursor; between requests revoke each node read, each individual edge, target projection/order/count/cursor operation in separate runs; test both explicit and auto mode. | Next request re-reads authority; any required tuple missing refuses with no row/count/cursor. Old token cannot restore grant; do not require an in-flight page to be interrupted after its request snapshot. | Mutable host authority plus `HostToolCall` on page 2; authority-store inspection and DB observer independent of engine. Extend current host coverage to every edge in a multi-hop route. |

### 7.5 A1–A5 trace và bàn giao M2/M3

| S12 acceptance | T07 contract/evidence |
| --- | --- |
| **A1 — Trace/profile** | C06, C05/T06 edge invariants and C03 exact DefinitionKey/export are traced above. Local file-backed SQLite route/host tests are labeled Local; generic legacy traversal remains refusal. Product backend/profile and authority freshness/redaction choices remain bounded by D12-01/D12-03/D12-06; no support is inferred. |
| **A2 — Core contract** | Author supplies exact exported definitions, directed Link visibility/cardinality; host binds graph/mapping and live grants; consumer supplies exact source plus explicit links **or** exact destination; engine plans/discovers, authorizes, executes and queries. Link/plan validation, bind/capability, runtime outcomes and refusal/no-leak contract are separate. Internal plan is not a public capability or raw SQL surface. |
| **A3 — Shared behavior / domains** | Keep Procurement→Finance as the product workflow and run library→clinic through the same host/consumer contract as the independent second domain. Tests assert same allowed operations across both; per-domain declarations/data do not add core branches. A hidden type/field never contributes to output/count/page. |
| **A4 — Fail closed / compat** | §4.2 and §7.4 name no-path, ambiguity, cycle, hidden/internal/unexported, deny/revoke, cursor drift, unavailable, budget/cancel and mapping/capability failure; each has an expected public refusal and independent observer. Optional/dangling/cardinality rules remain T06-owned. Legacy `query(traverse=...)` is a refusal regression, never the product path. |
| **A5 — Runnable handoff** | M2.3 focused lane: `uv run pytest -q tests/test_link_plan.py tests/test_link_discovery.py tests/test_link_traversal.py tests/test_link_query.py tests/test_host_link_policy.py tests/test_governed_read_example.py`; use the file-backed host fixture and independent DB observer, extend revoke coverage across every route edge. M3 runs the same consumer/case manifest against the installed candidate and only the adapter/profile selected by D12-01 (including PG only if chosen); compare result/refusal, fields, count/page/cursor and observer evidence, not SQL text. This S12 documentation task did not run those runtime tests or claim M3 PASS. |

**Observed boundary:** existing source and focused tests already contain Local explicit/discovery, multi-hop, count/page/cursor, sampled revocation, ambiguity/cycle/budget and library/clinic host-example cases. The evidence is file-backed/in-process and does not prove all the new per-edge/revocation matrix, installed artifact behavior, cross-provider conformance, production authority, or owner approval. See [T07 evidence](../../../artifacts/sprint-12/tasks/S12-T07.md) for the task-scoped A1–A5 trace, focused document checks and frozen candidate hashes.


**Liên kết:** [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận C06](../../product-readiness.md#ma-tran-core-ontology) · [Link relationship](link-relationship.md) · [ObjectRef](object-ref.md) · [Trust model](trust-model.md#42-query-và-metadata) · [Consumer contract §2](consumer-contract.md#2-query--objectreft--invoke) · [Developer contract §2.2](developer-contract.md#22-objecttype-value-link) · [Adapter contrast](adapter-contrast.md) · [Query](../../../src/codology/read/query.py) · [Adapter](../../../src/codology/adapters/sqlite/provider.py) · [Linking](../../../src/codology/model/linking.py) · [Route planner](../../../src/codology/read/link_plan.py) · [Worker record](../../../artifacts/sprint-7/s7-t15-worker.md)
