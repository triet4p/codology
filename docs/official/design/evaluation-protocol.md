# Evaluation Protocol — Workload, Baselines và Evidence Classes

*Đề xuất cho S7-T5, **chưa được owner duyệt như một protocol tổng thể và chưa có bằng chứng runtime mới**. Tài liệu biến [đánh giá §83–86](../../official/17-evaluation-and-success-criteria.md#sec-83) thành một protocol có thể chạy được ở Sprint 8–13: định nghĩa workload và invariant, giữ nguyên ba baseline gốc, đưa toàn bộ fixture core T8–T19 vào cùng một đường quan sát, quy định phép đo DX/portability/runtime và mẫu gắn kết quả với snapshot/profile. Mọi kết quả ở đây là **tiêu chí sẽ quan sát**, không phải số đã đo. C09 structural/mixed-Inbox semantics are owner-approved design inputs, but this does not approve this protocol's full workload or thresholds. Không có ngưỡng nào được phê duyệt; không đánh PASS cho runtime, production hay release.*

## 1. Cách đọc protocol

### 1.1 Bốn trục không được gộp

| Trục | Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- | --- |
| Bằng chứng | **Static** | Khai báo, source, manifest, snapshot, hợp đồng hoặc config đọc được mà không chạy workload | Có khai báo là có hành vi runtime |
| Bằng chứng | **Runtime** | Kết quả quan sát được khi chạy workload trên một deployment cụ thể, đọc state bằng connection/fixture độc lập | Tự đúng trên baseline, backend, OS hay workload khác |
| Lớp kết quả | **Local / Conformance / Pilot** | Môi trường và phạm vi suy diễn của một lần chạy (§7) | Local được gọi là conformance; conformance được gọi là pilot |
| Quyết định | **Đề xuất / Chưa duyệt / Đã duyệt** | Trạng thái phê duyệt của workload, lựa chọn hạ tầng và ngưỡng (§8) | Đề xuất là approval; ngưỡng chưa duyệt là gate |

Bốn nguyên tắc bắt buộc khi đọc mọi bảng từ §2 trở đi:

1. **Không gộp tĩnh và runtime.** Một cột "Static" chỉ mô tả hợp đồng/source; cột "Runtime" chỉ điền khi có lần chạy và profile tương ứng. Bảng trộn hai cột này bị coi là kết quả sai, dù giá trị đúng.
2. **Ba baseline §83 được giữ nguyên tên và nội dung.** Đổi tên, thay bằng "baseline tự dựng", hoặc cắt bớt functional requirement để làm OaC trông tốt hơn bị cấm ([§83](../../official/17-evaluation-and-success-criteria.md#sec-83)).
3. **Không dùng ngưỡng chưa duyệt để đánh fail.** Mọi con số ở §8 là dạng đề xuất, chưa có giá trị được owner chốt; trước khi có phê duyệt, protocol chỉ ghi "đã đo / chưa đo" kèm điều kiện, không ghi "đạt / không đạt" theo ngưỡng.
4. **Refusal không tự thành ca thành công.** Từ chối `navigable` trên SQLite, thiếu capability, deny do field policy hay link fail build-time đều là hồi quy an toàn hoặc ca bác bỏ; chúng không thay thế một ca traversal/value/query thành công ([T15](../design/link-visibility-traversal.md#41-f-c06-nav-success--traversal-navigable-thành-công-trên-adapter-đã-chứng-minh)).

### 1.2 Phạm vi và non-claims

**Trong phạm vi:** workload dùng chung cho ba baseline; invariant và registry fixture T8–T19; phương pháp đối chứng ba baseline; ca nâng cấp/lỗi; phép đo DX/portability/runtime kèm điều kiện đo; mẫu result–snapshot–profile với ba lớp local/conformance/pilot; trạng thái ngưỡng đề xuất/chưa duyệt/đã duyệt; quyết định owner cần chốt.

**Ngoài phạm vi (chỉ dẫn chiếu):** cài đặt adapter thứ hai, chạy conformance S8, chạy runtime S9, diễn tập migration S10, pilot S12, CI release S13 — thuộc sprint tương ứng. Protocol này không tự thực hiện và không tự đánh PASS cho chúng.

**Non-claims:**

- Không có baseline A, B, C nào được xây hoặc đo trong Sprint 7; không có số latency, throughput, effort hay coverage nào được thu trong attempt này.
- Không có fixture T8–T19 nào được chạy mới; cột bằng chứng kế thừa từ tài liệu nguồn và test hiện có.
- Không đổi P0, không thêm capability M/O, không xóa mục tiêu F/C, không sửa status của [sprint plan](../../sprint-plans/sprint-7.md), không thay thế quyết định của T1–T4/T8–T19.
- Không tuyên bố portability, production readiness, SLA, retention, deploy hay release; không tự nhận quyền publish/commit/push.

<a id="workload"></a>

## 2. Workload và yêu cầu chức năng tương đương

### 2.1 Miền nghiệp vụ chung

Cả ba baseline chạy **cùng một miền nghiệp vụ** với functional requirements tương đương ([§83](../../official/17-evaluation-and-success-criteria.md#sec-83)). Nguồn dùng lại nguyên từ repo: `examples/procurement_finance` (`PurchaseOrder`, `Budget`, `ReserveBudget`, `ApprovePurchaseOrder`; module `Procurement`, `Finance`), `examples/atomic_approval` (graph, deployment, principal `alice`/`bob`, grant, path `query → row.as_ref() → invoke`) và `examples/break_glass_access` (cross-module call, outbox, approval/resume). Không viết lại declaration/handler cho từng baseline; mỗi baseline hiện thực cùng yêu cầu bằng idiom của nó (xem §4).

| ID | Ca workload | Yêu cầu chức năng tương đương | Fixture nền | Evidence class hiện có |
| --- | --- | --- | --- | --- |
| W1 | Approve một purchase order có guard | Query có governance, lấy ref từ row, invoke resolve dưới grant hiện hành, kiểm business rule, guarded write + commit một transaction | F-C01-READ, F-C07-RESOLVE, F-C04-RESOLVE | Local trên SQLite; conformance S8/S9 là đề xuất |
| W2 | Hai resource trong một invoke, cross-module call | `ReserveBudget` + `ApprovePurchaseOrder` enlist cùng một session vật lý; replay cùng `request_key`+intent không chạy lại handler | F-C12-CONFORMANCE, F-C05-RACE, F-C07-STALE | Local cho một unit SQLite; backend đối chứng chưa chạy |
| W3 | Approval, resume và effect | Pending không giữ transaction; `approve`/`reject` có authority riêng; resume trên manifest đã pin + live auth; outbox cùng commit, relay local | F-C11-* (pending/artifact), trust model §4.5 | Local cho cơ chế; S10/S11 là đề xuất |
| W4 | Đọc có policy và phân trang | Tenant/scope/predicate/order trước count và page; cursor scoped; field hạn chế deny mọi bề mặt; count không suy tập cấm | F-C10-PAGE/CURSOR-SCOPE/COUNT, F-C02-FIELD-DENY | Local cho pushdown; field policy/churn là đề xuất |
| W5 | Kết nối Link có governance | Một cạnh `navigable` trả đích đúng trên adapter đã conformance, policy nguồn/cạnh/đích trước row/count/cursor; SQLite vẫn từ chối | F-C06-NAV-SUCCESS, F-C06-SQLITE-REFUSAL | Đặc tả S9; SQLite refusal là Local regression |
| W6 | Đổi business rule / evolve contract | Sửa một nơi ở shared domain layer; additive/host rename giữ contract; breaking đổi có classify + migrate; consumer cũ đọc envelope mới | F-C11-*, F-C09-EVOLUTION (nếu C09 được chọn) | Static + Local một phần; S10 là đề xuất |
| W7 | Hệ quả lỗi và tương thích driver | Read-only/split-session, stale, duplicate key, dangling target, commit mơ hồ, provider unavailable — đều fail closed, không che dữ liệu | F-C04-DUPLICATE, F-C05-RACE-FK, F-C07-FORGED, adapter contrast §6 | Local/đặc tả; không có kết quả baseline mới |

W1–W4 là bắt buộc cho mọi baseline; W5 chỉ tính ca thành công khi adapter đã conformance; W6/W7 chạy ở Sprint evolution/recovery. Mỗi baseline nhận **cùng seed logic** (tenant A/B, scope `team1`/`team2`, key `PO-1`, `B-1`, `PO-9` ở tenant B), cùng expected set/order/version/outbox/decision record, cùng principal/authority nguồn do host cấp.

### 2.2 Tham số và điều kiện workload

Đây là **điều kiện đo** (cấu hình của lần chạy), không phải ngưỡng đạt. Giá trị cụ thể được Calibrate ở sprint chạy và ghi vào result template (§7); ở thời điểm lập protocol chỉ khóa cấu trúc.

| Tham số | Ký hiệu | Điều kiện P0 (Local) | Điều kiện conformance/pilot đề xuất | Trạng thái |
| --- | --- | --- | --- | --- |
| Kích thước tập | `D` | Hai tenant, vài chục row fixture như seed hiện có | Tăng dần theo tier đã ghi trong config; mọi tier phải có cùng expected set | Đề xuất; chưa có tier được duyệt |
| Số lặp | `N` | Không đo ở S7 | Warm-up `Nw` + đo `Nm` cho mỗi ca; ghi cả hai | Đề xuất |
| Luồng | `C` | Một process, interleaving xác định do fixture điều khiển | Có thể thêm ca hai writer có chủ đích cho guard/race; không ngầm định SLA | Đề xuất |
| Tỷ lệ đọc/ghi | `R` | Theo W1–W7, không tối ưu riêng cho baseline nào | Giữ nguyên `R` cho A/B/C trong cùng tier | Đề xuất |
| Đồng hồ | `T` | Không đo ở S7 | Một nguồn đồng hồ duy nhất trong host; ghi độ phân giải và phương pháp | Đề xuất |
| Dữ liệu/state | `S` | Scratch dưới `.tmp/`, seed từ fixture, dọn sau ca | Mỗi baseline dùng database/schema riêng; không chia ledger giữa hai backend | Đề xuất |
| Phiên bản | `V` | Python/SQLite/driver cố định theo lock | Ghi `python -VV`, OS/arch, driver, revision, hash lock vào profile | Đề xuất |

Không được đổi `D`, `R`, `C`, `N` riêng cho từng baseline để tạo lợi thế; nếu một baseline không hiện thực được ca, ghi `not_applicable` kèm lý do functional, không loại ca khỏi workload.

### 2.3 Đối chiếu mục tiêu F/C vào workload

| Nhóm mục tiêu | ID | Nơi trong workload | Bằng chứng hiện trạng |
| --- | --- | --- | --- |
| Declaration/load/link/snapshot | F01, F02, C01–C03 | Setup dùng chung của W1–W7 | Static/Local: fixture T8/T10 |
| Query/ref/invoke có governance | F03, F08, C04, C06, C07, C10 | W1, W4, W5 | Local SQLite; traversal S9 |
| Action, transaction, replay | F05, F06, F09, C12 | W2, W3, W7 | Local; conformance/recovery đề xuất |
| Property/Value/Link/Interface | F01, C02, C05, C08, C09 | W1, W4, W6 | Static/Local một phần; C09 có điều kiện |
| Adapter substitution | F10, C12 | W2 + §6.2 | Chưa chứng minh trên backend thứ hai |
| Evidence/DX/release | F11, F14, F15 | §6.1, §6.3, §8 | Baseline S6 có nợ đã ghi ([T4](quality-compatibility-policy.md#2-baseline-chất-lượng-s6--đối-chiếu-chính-xác)) |

### 2.4 Chiều đánh giá §84 → phép đo

| Chiều §84 | Phép đo trong protocol | evidence class |
| --- | --- | --- |
| Readability, Traceability, Introspection | Task đọc model + đếm bước truy vết dependency; introspection theo grant (§6.1) | Static + Local; pilot nếu có consumer thật |
| Authoring effort, Boilerplate, Maintainability | Đếm số điểm sửa và LOC mới cho cùng một đổi rule (§6.1) | Đề xuất; chưa đo |
| Testability, Reusability | Số fixture chạy độc lập không cần full infrastructure; số consumer dùng chung contract (§3.2) | Local một phần |
| Correctness, Security, Consistency | Invariant §3.1 + ca lỗi §5.2, quan sát fail closed | Static/Local + conformance đề xuất |
| Portability | §6.2: số sửa domain definition và outcome tương đương | Conformance đề xuất |
| Observability | Giải thích được failure từ envelope + ledger/effect record; không lộ tồn tại | Static/Local một phần |
| Runtime overhead | §6.3: latency/statement count/CPU so với A và B | Chưa đo |

[§86 North Star](../../official/17-evaluation-and-success-criteria.md#sec-86) là thước đo tổng hợp: effort của developer để xây business layer đúng, dễ đọc, dễ test, dễ maintain và chia sẻ được giữa nhiều consumer — **không** phải số feature, số adapter hay quy mô Objects. §6.1 là phép đo trực tiếp của North Star; §6.3 chỉ là chiều phụ, không được dùng để tuyên bố giá trị sản phẩm.

<a id="invariants"></a>

## 3. Fixture và invariant

### 3.1 Invariant bắt buộc

Mỗi invariant là một mệnh đề quan sát được. Khi chạy, result phải ghi rõ `observed` hoặc `violated` kèm fixture ID; không được viết "đúng về mặt thiết kế".

| ID | Invariant | Vi phạm / kết quả bác bỏ | Nguồn |
| --- | --- | --- | --- |
| I-DEF | `DefinitionKey(identity, version)` là handle lookup/ref/dependency; class, file, bảng không đổi contract | Rename host mà lookup/ref/dependency đổi; identity trùng trong load set | F-C03-HOST-RENAME/DUPLICATE |
| I-KEY | Instance định danh bởi `(identity, tenant, canonical_key)`; revision là trục riêng | Cùng key trong cùng scope trả hai row; ref cũ tự resolve sau đổi revision/key | F-C04-* |
| I-REF | Ref phát hành từ row đã authorize, kiểu + seal nội tiến trình, **không** mang quyền | Tự dựng ref resolve được; ref sai type/tenant/stale trả object | F-C07-* |
| I-POL | Grant/principal/authority được kiểm live tại query/invoke/callback; ref/cursor không tự gia hạn | Dùng cursor/grant cũ sau thu hồi vẫn đọc được row | F-C06-REVOKED, trust model §4 |
| I-Q | Tenant/scope/predicate/order vào `WHERE` trước `COUNT(*)` và page; count/page/cursor cùng expected set | Row tenant khác ở page hoặc count; cursor sai scope trả page thay thế | F-C10-* |
| I-FIELD | Field hạn chế bị chặn ở projection/filter/order/count/metadata/error; không postfilter client | Cột bị chặn lọt vào SELECT/values/error; page rỗng + count thật | F-C02-FIELD-DENY |
| I-VALUE | Đọc/ghi value đúng kiểu, currency pinned, precision không lossy; sai → fail closed có mã | Raw text thành typed value; EUR trôi vào binding USD; bool thành int | F-C08-* |
| I-TX | Một invoke = một UnitOfWork, một transaction id; guard lệch/rollback để state nguyên; `UNKNOWN` → reconcile, replay cùng key+intent không chạy lại handler | Ledger/outbox lệch commit; ghi đè giá trị cũ; retry mù sau `UNKNOWN` | adapter contrast §7, F-C12-CONFORMANCE |
| I-LINK | Cardinality/referential integrity được enforce; traversal chỉ trả đích có grant; không suy cardinality từ error/count | Dangling target sau commit; `internal` trả row; SQLite refusal ghi là success | F-C05-*, F-C06-* |
| I-EVO | Pinned revision thắng default; artifact thiếu/sai digest fail closed; live auth vẫn kiểm khi resume; contract đổi phân loại MAJOR/MINOR/PATCH | Pending chạy bản mới thay bản ghim; consumer cũ trỏ sai nghĩa | F-C11-*, F-C09-EVOLUTION |
| I-MAP | Cùng declaration/handler, đổi mapping vật lý không đổi outcome; sai mapping chặn đúng biên; state đọc bằng connection độc lập | Handler phải sửa khi đổi bảng/cột; ref mang tên cột | F-C12-CONFORMANCE/MAP-DENY/STATE-INDEPENDENT |
| I-OBS | Envelope không xác nhận tồn tại; failure có giải thích nội bộ nhưng không rò field/row/tenant/cardinality | Lỗi SQLite/SQL/column thoát tới caller; deny detail khác nhau giữa "thiếu" và "ngoài scope" | F-C06-NO-LEAK, trust model §4.2 |

### 3.2 Registry fixture core T8–T19

Bảng dưới đưa **toàn bộ fixture core** vào protocol. Cột "Bằng chứng nền" là trạng thái kế thừa từ tài liệu nguồn; protocol không nâng cấp nó thành kết quả mới. Mọi fixture chạy ở conformance/pilot đều dùng nguyên declaration/handler, không mock provider, không SQL trong consumer, không resolve trực tiếp thay `row → ref` ([adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý)).

| Task / C-ID | Fixture IDs | Vai trò trong protocol | Bằng chứng nền |
| --- | --- | --- | --- |
| T8 / C01 | `F-C01-READ`, `F-C01-TYPE-DENY`, `F-C01-WRITE-DENY` | W1: handler nhận `ResolvedObject`, không raw row; dữ liệu sai type/resource bị từ chối | Local một phần; hợp đồng S9 |
| T9 / C02 | `F-C02-VALID`, `F-C02-VALUE-CASES` (V1, M1–M2, N1–N2, W1–W5), `F-C02-FIELD-DENY` (P1–P7, R1–R2) | W1/W4: typed value và deny field mọi bề mặt | Local một phần; field policy đề xuất S9 |
| T10 / C03 | `F-C03-HOST-RENAME` (H1–H7), `F-C03-DUPLICATE` (D1–D8), `F-C03-UNEXPORTED` (U1–U7), `F-C03-ID-RENAME` (R1–R8) | W6: rename host giữ contract; duplicate; unexported; rename identity compat | Local cho nhiều case; S9/S10 đề xuất |
| T11 / C04 | `F-C04-RESOLVE`, `F-C04-TENANT`, `F-C04-TYPE`, `F-C04-MISSING`, `F-C04-DUPLICATE`, `F-C04-MAPPING` | W1/W2: cùng đường `query → row → ref → resolve/invoke`, key scope và mapping | Local cho resolve/guard; S8 cho tenant/duplicate/mapping |
| T12 / C07 | `F-C07-RESOLVE`, `F-C07-TYPE`, `F-C07-SCOPE`, `F-C07-TENANT`, `F-C07-STALE`, `F-C07-FORGED`, `F-C07-AUTH-LOST` | W1/W7: ref issued, sai type/scope/tenant, stale, tự dựng, mất quyền; round-trip wire chỉ nếu owner chọn | Local; S9 lặp; wire đề xuất |
| T13 / C08 | `F-C08-ROUNDTRIP`, `F-C08-COMPARE`, `F-C08-UNIT`, `F-C08-PRECISION`, `F-C08-TYPE` | W1/W4: encode/decode qua adapter, equality, currency/precision/type | Local cho codec; decode typed đề xuất S9 |
| T14 / C05 | `F-C05-ZERO`, `F-C05-ONE`, `F-C05-N`, `F-C05-MISSING`, `F-C05-DUP-TO-ONE`, `F-C05-INVERSE`, `F-C05-RACE`, `F-C05-RACE-FK`, `F-C05-RACE-UNIQUE` | W2/W7: 0/1/n, missing target, duplicate to-one, race commit không che dangling | Đặc tả S8/S9; RI chưa enforce runtime |
| T15 / C06 | `F-C06-NAV-SUCCESS`, `F-C06-SQLITE-REFUSAL`, `F-C06-SOURCE-DENIED`, `F-C06-INTERNAL`, `F-C06-UNEXPORTED`, `F-C06-TENANT`, `F-C06-SCOPE`, `F-C06-REVOKED`, `F-C06-NO-CAPABILITY`, `F-C06-BINDING-MISMATCH`, `F-C06-CURSOR-SCOPE`, `F-C06-NO-LEAK` | W5: một traversal thật có governance + regression refusal + không rò | Local cho refusal; success/redaction đề xuất S9 |
| T16 / C09 | `F-C09-CONFORM`, `F-C09-INVALID`, `F-C09-QUERY-POLICY`, `F-C09-RESOLVE/INVOKE`, `F-C09-EVOLUTION` | W6: owner-approved structural/membership/global mixed-query semantics; Python inheritance is not evidence | Owner-approved design; fixture not yet run |
| T17 / C10 | `F-C10-PAGE`, `F-C10-CURSOR-SCOPE` (C1–C6, O1–O4), `F-C10-DATA-CHANGE`, `F-C10-COUNT`, `F-C10-CAPABILITY`, `F-C10-REF`, `F-C10-FEDERATION` | W4: set/order/cursor/count trước sau page; pushdown/bounded/refusal, cấm postfilter không biên | Local cho pushdown; bounded/federation đề xuất |
| T18 / C12 | `F-C12-CONFORMANCE`, `F-C12-MAP-DENY` (M1–M12), `F-C12-STATE-INDEPENDENT`, non-equivalence N1–N14 | W2/W7: cùng declaration/handler, mapping khác, state độc lập, ghi chỗ không tương đương | Đặc tả S8; typed read chưa chứng minh |
| T19 / C11 | `F-C11-A1`–`A5`, `F-C11-HOST-RENAME`, `F-C11-HOST-MAPPING`, `F-C11-TYPE`, `F-C11-NULL`, `F-C11-UNIT`, `F-C11-CARD`, `F-C11-VISIBILITY`, `F-C11-VISIBILITY-OPEN`, `F-C11-EXPORT`, `F-C11-IDENTITY`, `F-C11-KEY`, `F-C11-APPROVAL`, `F-C11-HANDLER` | W3/W6: semantic diff/compat, migration, rollback/restart với pending, artifact thiếu fail closed | Static + Local một phần; S10 đề xuất |

### 3.3 Quy tắc nhập fixture vào protocol

- Mỗi fixture giữ **expected set/outcome do fixture định**; so sánh outcome quan sát được, không so câu SQL thô hay thời gian giữa hai deployment.
- Một fixture chỉ được đánh là chạy khi mọi bước có observed result và state được đọc lại bằng connection độc lập của fixture.
- Không gộp ca thành công và ca bác bỏ vào một dòng PASS; `F-C06-SQLITE-REFUSAL` và read-only/split-session luôn nằm ở cột ca bác bỏ.
- C09 membership/global mixed-query fixtures are now selected design requirements, but execution remains future evidence. Wire refs, field policy and any unrelated conditional fixture retain only their own applicable status; do not mark an unselected item as PASS or erase its trigger.
- Static references (source line, manifest digest, snapshot entry) được lưu ở cột `evidence.static`; observed result lưu ở `evidence.runtime`. Không copy sang chiều ngược lại.

<a id="baselines"></a>

## 4. Ba baseline §83 và phương pháp đối chứng

### 4.1 Ba baseline nguyên bản

| Baseline | Nội dung nguyên từ §83 | Cách hiện thực cùng workload (đề xuất) | Không được làm |
| --- | --- | --- | --- |
| **Baseline A** | Python application, SQLAlchemy và business services thông thường | Dùng service + ORM/query builder của baseline; business rule nằm trong service; authorization do service/DB role kiểm | Cắt bỏ validation, audit hay error handling để tạo khoảng cách giả |
| **Baseline B** | Semantic Web-based ontology kết hợp application logic | Dùng ontology/RDF-style schema + rule/application logic; cùng seed và expected outcome, rule được biểu diễn theo ontology của baseline | Giản lược thành tài liệu tĩnh hoặc rule rời rạc không chạy |
| **Proposed C** | Ontology as Code Framework | Engine Codology trên P0: declaration → load/link/snapshot → query/ref/invoke, governance và outbox như hợp đồng hiện có | Tự thêm facade/CLI/backend chưa duyệt để "đẹp hơn" trong phép đo |

Cả ba chạy trên cùng miền nghiệp vụ với **functional requirements tương đương** ([§83](../../official/17-evaluation-and-success-criteria.md#sec-83)); khác biệt được phép nằm ở idiom hiện thực, không nằm ở phạm vi ca hay dữ liệu. Không đổi tên ba baseline và không thay Proposed C bằng một biến thể đã tối ưu riêng cho benchmark.

### 4.2 Quality parity — chống baseline kém chất lượng

| Tiêu chí parity | Cách kiểm trước khi đo | Hệ quả nếu vi phạm |
| --- | --- | --- |
| Cùng expected outcome | Bảng expected set/order/version/outbox/decision của W1–W7 là một bản dùng chung, được review trước khi chạy | Kết quả so sánh vô hiệu; không được công bố |
| Cùng nguồn authority | Mỗi baseline nhận principal/tenant/permission tương đương do host/cấu hình của baseline cấp; prompt/role không tự thành quyền | Không so được security/correctness |
| Cùng dữ liệu và seed | Seed logic giống nhau (tenant A/B, `PO-1`, `B-1`), chỉ khác schema vật lý | Không so được DX hay runtime |
| Cùng mức hoàn thiện | Rule, validation, audit, error handling hiện diện ở cả ba; không stub hay bỏ ca | Vi phạm điều cấm trong §83 |
| Cùng điều kiện đo | `D`/`R`/`C`/`N`/`T`/`V` như §2.2, ghi vào profile từng lần chạy | Không được gộp kết quả vào cùng bảng |
| Không tối ưu một chiều | Không cache/hardcode riêng cho baseline C, không disable log/ledger riêng cho A/B | Kết quả DX/runtime bị loại |

### 4.3 Trình tự đối chứng

| Bước | Hành vi | Kết quả lưu |
| --- | --- | --- |
| P1 | Chốt workload W1–W7 + expected outcomes + seed + parity checklist (§4.2) | Config có revision; chưa có result |
| P2 | Dựng ba deployment A/B/C độc lập, mỗi cái có schema/database riêng | Snapshot môi trường (`V`, driver, lock hash) |
| P3 | Chạy từng fixture §3.2 theo thứ tự W1→W7; đọc state bằng connection độc lập | observed result + profile file |
| P4 | Với I-* liệt kê `observed`/`violated`; mọi violation có finding ID | Bảng invariant, tách static/runtime |
| P5 | Chạy §6.1 DX tasks, §6.2 substitution, §6.3 runtime metrics với cùng điều kiện | Raw metric, không áp ngưỡng |
| P6 | Ghi result template §7 kèm snapshot/profile refs và evidence class | Candidate result, **chưa** là PASS |
| P7 | Nếu lớp conformance/pilot: đối chiếu non-equivalence N1–N14 và ghi item chưa tương đương vào finding | Conformance record do sprint chạy sở hữu |
| P8 | Owner quyết ngưỡng (§8) và nâng cấp evidence class (§7.3) | Approval record mới hợp lệ để đánh gate |

### 4.4 Candidate Acceptance Tests §85

[§85](../../official/17-evaluation-and-success-criteria.md#sec-85) liệt kê 12 acceptance criteria **dự kiến, chưa phải test đã thực hiện** (checklist ghi `0/12`). Protocol giữ nguyên danh sách và gán từng mục vào đường quan sát; không mục nào được đánh đã chạy ở Sprint 7.

| # | Acceptance criterion §85 | Đường quan sát | Trạng thái tại S7 |
| --- | --- | --- | --- |
| 1 | Shared semantic model (SDK/Web/AI cùng Object Type contract) | W1 + F-C01-READ; introspection theo grant | Expected, chưa chạy; AI transport là D |
| 2 | Shared action semantics (multi consumer, chung business logic) | W2 + F-C12-CONFORMANCE | Expected, chưa chạy |
| 3 | Authorization enforcement | F-C07-AUTH-LOST, F-C06-SOURCE-DENIED | Expected; Local một phần |
| 4 | Business validation | F-C01-READ (`ctx.require`) | Expected; Local một phần |
| 5 | Transactional mutation (rollback mutation thứ hai) | W2 + I-TX + F-C05-RACE | Expected; Local SQLite |
| 6 | Auditability | W3 + ledger/decision record | Expected; Local records |
| 7 | Metadata introspection | F-C02-FIELD-DENY P5 + F02 (D external) | Expected; chưa phân quyền |
| 8 | Backend capability checks | adapter contrast §6 + F-C10-CAPABILITY | Expected; Local refusal |
| 9 | Adapter substitution (memory/relational trong capability tương đương) | §6.2 + F-C12-CONFORMANCE | Expected; chưa có backend thứ hai |
| 10 | Business-rule evolution (sửa một lần) | W6 + F-C11-HANDLER/APPROVAL | Expected; chưa chạy |
| 11 | Developer tooling (invalid definition trước thực thi) | Load/Link diagnostics + T4 gate A | Expected; Local một phần |
| 12 | AI consumption (discover→validate→invoke) | F02/C13 + T1 AI discovery là D | Expected; chưa có bề mặt |

<a id="upgrade-failure"></a>

## 5. Ca nâng cấp và ca lỗi

### 5.1 Ca nâng cấp

| ID | Ca | Trigger | Kết quả quan sát được | Fixture / evidence |
| --- | --- | --- | --- | --- |
| U1 | PATCH: đổi thân handler, contract y nguyên | Sửa `ctx.require`/cách tính | Lookup/ref/dependency giữ nguyên; digest đổi; pin cũ fail closed nếu thiếu artifact mới | F-C11-HANDLER, F-C03-HOST-RENAME |
| U2 | MINOR additive: thêm definition/property optional export | Thêm field nullable có default hoặc definition export | Consumer cũ giữ kết quả; expected set không đổi; field policy chấp nhận NULL | F-C11-A2/A3; A5 là MINOR chỉ sau khi engine chấp nhận param default |
| U3 | MAJOR: đổi type/nullability/unit/cardinality/visibility/key/export/identity | Contract đổi nghĩa | Phân loại MAJOR + migration note; consumer cũ gãy hoặc trỏ sai; rollback/restart pending giữ pinned revision | F-C11-TYPE/NULL/UNIT/CARD/VISIBILITY/KEY/EXPORT/IDENTITY |
| U4 | Host rename (class/file/module class) | Đổi tên không đổi identity/version | Lookup/ref/dependency/export giữ nguyên nếu forward reference và exports cập nhật | F-C03-HOST-RENAME, F-C11-HOST-RENAME |
| U5 | Deployment migration (bảng/cột/key_column) | Đổi mapping vật lý | Declaration không đổi; ref mang key logic; state đọc bằng connection độc lập | F-C04-MAPPING, F-C11-HOST-MAPPING, F-C12-STATE-INDEPENDENT |
| U6 | Upgrade dependency/driver hoặc Python patch | `uv.lock`/driver thay đổi | Chạy lại gate A ([T4 §3](quality-compatibility-policy.md#3-đề-xuất-phạm-vi-strict-và-ci)); ghi log môi trường; không đổi semantics | Support matrix T4, profile §1.3 |
| U7 | Pending execution qua deploy với default mới | Restart sau publish bản mới | Resume dùng revision đã pin + live auth, không chạy bản mới thay bản ghim | F-C11-* (artifact), W3 |
| U8 | Rollback default với pending của bản mới | Quay về bản cũ khi có pending bản mới | Pending không tự nâng; artifact thiếu → fail closed; ghi kết quả thật, không giả định xanh | F-C11-IDENTITY/APPROVAL |
| U9 | Consumer cũ đọc envelope mới | Version result/error schema (hiện chưa versioned) | Old consumer đọc được field cũ; field mới optional; không trả lỗi mơ hồ | T4-D5, F-C11 (S10) |
| U10 | Interface/evolution under owner-approved C09 | Add implementer, change member set or change Interface identity | Version Interface under C03; invalidate cursor bound to old member set; pending workflow fails closed | F-C09-EVOLUTION (E1–E8) |

### 5.2 Ca lỗi

| ID | Ca | Kết quả mong đợi | Fixture / nguồn |
| --- | --- | --- | --- |
| X1 | Principal hết permission | `DENIED` trước handler; state không đổi | F-C07-AUTH-LOST |
| X2 | Ref tự dựng / sai type / sai tenant / stale | Từ chối trước handler; không trả object; lỗi không xác nhận tồn tại | F-C07-FORGED/TYPE/TENANT/STALE |
| X3 | Cursor sai scope, operator không pushdown, field policy thu hồi | `InvalidCursor` / `UnsupportedSecureQuery`; không page thay thế | F-C10-CURSOR-SCOPE, F-C02-FIELD-DENY P7 |
| X4 | Guard lệch / version đổi giữa resolve và commit | `StalePlan`; rollback sạch; không ledger/outbox mới | F-C01-WRITE-DENY, F-C12-CONFORMANCE |
| X5 | Commit mơ hồ | `CommitOutcomeUnknown`/`UNKNOWN`; caller `reconcile`; cấm retry mù | trust model §4.3, I-TX |
| X6 | Split-session / cùng nhãn hai provider / thiếu capability | `NoSharedTransaction`/`InconsistentSession`/`MissingCapability`/`SessionMismatch` trước handler | adapter contrast §6 |
| X7 | Session read-only phát hiện muộn | `TransactionUnavailable` hoặc rollback sạch; không row/ledger/outbox mới | adapter contrast §6 |
| X8 | Key thiếu / trùng trong scope | `InvokeDenied` chung; duplicate fail closed trước page/ref, không `.fetchone()` chọn row đầu | F-C04-MISSING/DUPLICATE |
| X9 | Đích Link bị xoá/đổi key giữa read và commit; duplicate to-one | Commit fail toàn bộ; state giữ B-1; không dangling, không `COMMITTED` | F-C05-RACE-FK/UNIQUE/DUP-TO-ONE |
| X10 | Field hạn chế hoặc mapping sai/thiếu | Deny mọi bề mặt; lỗi framework có mã, không SQL/column/tenant; không postfilter client | F-C02-FIELD-DENY, F-C12-MAP-DENY |
| X11 | Value sai unit/precision/type | `CurrencyMismatch`/`ValueError`/`TypeError`/`UnsupportedSecureQuery`; state không đổi | F-C08-UNIT/PRECISION/TYPE |
| X12 | Provider authority unavailable / effect failure | `AuthorityUnavailable`, không ghi decision; effect `PENDING_RETRY`/`FAILED` không kéo business về `FAILED` | trust model §4.3/§4.5 |
| X13 | Cạnh `internal`/unexported, traversal thiếu capability | Từ chối trước đọc đích; không row/count/cursor; envelope không tiết lộ target | F-C06-INTERNAL/UNEXPORTED/NO-CAPABILITY |
| X14 | Artifact thiếu/sai digest/closure | `MissingArtifact`/`DigestMismatch`/`ClosureMismatch` trước logic; không chạy bản khác | F-C11-* (S10), trust model §4.6 |

Mỗi ca lỗi là ca bác bỏ bắt buộc. Không được thay bằng refusal của capability khác, page rỗng có count thật, hay kết quả "vì SQLite từ chối nên coi như đã chứng minh traversal".

<a id="measurement"></a>

## 6. Phép đo DX, portability và runtime

### 6.1 DX (North Star)

| Task đo | Thao tác cho mỗi baseline A/B/C | Số liệu thô | Bằng chứng |
| --- | --- | --- | --- |
| D1 — thêm ObjectType + Action mới | Viết declaration/entity/service tương đương, chạy W1 | Số điểm phải sửa, LOC mới, số test phải cập nhật | Đề xuất; chưa đo |
| D2 — đổi business rule | Đổi ngưỡng approval ở **một** shared layer; chạy W1 + W6 | Số file/function phải sửa (`edit_sites`), kết quả expected giữ nguyên | Đề xuất; chưa đo |
| D3 — traceability | Từ một field/action tìm definition, owner, dependency, grant | Số bước/ tệp phải mở; có được từ snapshot/introspection không | Static + Đề xuất |
| D4 — test độc lập | Chạy fixture §3.2 mà không cần full infrastructure | Số fixture chạy được; số phụ thuộc ngoài | Local một phần |
| D5 — introspection/observability | Hỏi schema + giải thích một failure không có quyền | Trả field được phép; envelope không lộ tồn tại | Local một phần; redaction đề xuất |

DX được tính từ **số liệu thô ở điều kiện như nhau**, không từ cảm nhận. Chưa có `N` hay ngưỡng so sánh giữa A/B/C được duyệt (§8); không được kết luận "OaC ít effort hơn" khi chưa chạy D1–D5.

### 6.2 Portability (adapter substitution)

| Bước | Hành vi | Kết quả quan sát được | evidence class |
| --- | --- | --- | --- |
| S1 | Chạy fixture chung §3.2 trên SQLite (baseline deployment của C) | Expected set/order/version/outbox | Local |
| S2 | Đổi provider/mapping vật lý theo [T2 §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý); giữ declaration/handler | Số dòng domain phải sửa (kỳ vọng 0; vẫn là đề xuất chưa duyệt) | Conformance đề xuất, chưa chạy |
| S3 | Chạy lại W1/W2/W4 + I-TX/I-Q/I-MAP trên backend đối chứng | Outcome tương đương; một transaction id mỗi invoke | Conformance đề xuất |
| S4 | Chạy ca read-only/split-session/thiếu capability | Fail closed trước handler; DB không đổi | Conformance đề xuất |
| S5 | Ghi non-equivalence N1–N14 và mọi khác biệt không che bằng fixture nới lỏng | Danh sách item "chưa tương đương" + sprint xử lý | Conformance đề xuất |
| S6 | So sánh A/B/C cùng phép thay adapter tương đương (service/ontology của baseline đổi storage theo cách của baseline) | Số điểm phải sửa cho mỗi baseline | Đề xuất; chưa chạy |

Đây là **hai lần chạy độc lập, không ghép transaction**; không đòi 2PC hay replay chéo backend ([T2 §3](adapter-contrast.md#3-topology-và-ranh-giới-phiên-vật-lý)). Không dùng chênh lệch latency giữa SQLite và PostgreSQL làm bằng chứng portability; portability là outcome tương đương + số sửa domain, không phải tốc độ.

### 6.3 Runtime overhead

| Metric | Định nghĩa thô | Cách thu | Trạng thái |
| --- | --- | --- | --- |
| `latency_invoke` | Thời gian từ trước `query` đến sau commit của W1/W2 | Timer host, warm-up `Nw`, `Nm` lần, ghi p50/p95/p99 | Chưa đo; không có ngưỡng |
| `stmts_per_invoke` | Số câu lệnh thực thi trên connection nghiệp vụ | Instrument driver/provider; gồm count/page/ledger/outbox | Chưa đo |
| `cpu_profile` | Phân bổ CPU theo hàm trong một invoke | `cProfile`/`pyinstrument` lưu file profile | Chưa đo |
| `extra_alloc` | Chi phí framework so với service thuần A | Đếm object/đường copy trong profile; chỉ khi có instrumentation tương đương ở A/B | Chưa đo |
| `replay_cost` | Chi phí `reconcile` cùng key so với chạy handler lại | W2 + replay test | Chưa đo |

Không tuyên bố runtime overhead bằng cảm nhận hay bằng một lần chạy không có điều kiện. Mọi metric phải có profile file + config + revision; nếu baseline A/B không đo được metric nào, ghi `not_measured`, không suy là 0.

### 6.4 Điều kiện đo bắt buộc

| Điều kiện | Ghi vào profile | Lý do |
| --- | --- | --- |
| Môi trường | `python -VV`, OS + version + arch, SQLite/driver version, hash `uv.lock` | Tái lập; support matrix T4-D3 |
| Revision | Git revision + trạng thái worktree + hash declaration/seed | Tránh so nhầm bản |
| Dataset | `D`, seed digest, tenant/scope mix | Expected set so sánh được |
| Lần chạy | `Nw`, `Nm`, `T` (nguồn đồng hồ + độ phân giải) | Tránh nhiễu warm-up |
| Cô lập | Mỗi baseline/schema riêng, dọn sau ca, không chia ledger | Tránh ô nhiễm state |
| Policy | Nguồn principal/grant/authority tương đương (§4.2) | Không so được nếu authority khác |
| Instrumentation | Cùng mức log/profile cho A/B/C; không disable ở baseline nào | Tránh lợi thế giả |
| Ghi kết quả | Raw values trước, đã xử lý sau; không xóa outlier không có lý do | Tránh chọn lọc kết quả |

### 6.5 Reproducibility

Mọi artifact đo nằm dưới đường dẫn tương đối `.tmp/eval/<run_id>/` (không path tuyệt đối, không machine-specific path). Result template (§7.1) trỏ tới file profile bằng đường dẫn tương đối kèm hash. Không commit profile/DB scratch; chúng là bằng chứng tạm cho lần assessment, không phải source hay fixture được duyệt.

<a id="result-template"></a>

## 7. Mẫu result–snapshot–profile và ba lớp evidence

### 7.1 Template

Template dưới là dạng bắt buộc của một lần chạy. Cột `observed` **chỉ** được điền từ runtime; `static_ref` chỉ được điền từ source/artifact. Trường `approved_thresholds` luôn rỗng cho đến khi có owner approval (§8).

```yaml
run_id: <unique-run-id>
baseline: A / B / C            # một giá trị; giữ nguyên tên §83
evidence_class: local / conformance / pilot   # một giá trị
workload: [W1, W2, W4]
fixtures: [F-C01-READ, F-C07-RESOLVE, F-C10-PAGE]
snapshot:
  git_revision: <rev>
  worktree: clean / dirty-with-listed-paths
  declarations_digest: <sha256>
  seed_digest: <sha256>
  manifest_digest: <sha256-or-null>       # null nếu chưa pin
  config_digest: <sha256>
conditions:
  python: <version>
  os_arch: <os-version-arch>
  backend: sqlite / postgres / baseline-native
  driver: <name-version>
  lock_digest: <sha256>
  D: <dataset-tier>; R: <read-write-mix>; C: <concurrency>
  Nw: <warmup>; Nm: <measured>; clock: <source-resolution>
invariants:
  - id: I-TX
    fixture: F-C12-CONFORMANCE
    observed: pass / fail / not_run     # runtime only
    state_read: independent-connection
    static_ref: docs/official/design/adapter-contrast.md#7-tiêu-chí-kiểm-cùng-transaction-vật-lý
measurements:
  dx: {D1: <raw>, D2: <raw>, D3: <raw>}
  portability: {domain_edits: <raw>, non_equivalent: <count>}
  runtime: {latency_p50: <raw>, latency_p95: <raw>, stmts: <raw>}
  note: raw values only; no gate applied
profile:
  tool: cProfile / pyinstrument / null
  path: .tmp/eval/<run_id>/profile.bin
  hash: <sha256>
evidence:
  static: [{path: <relative>, hash: <sha256>}]
  runtime: [{fixture: <id>, observed: <result>, state_read: <ref>}]
thresholds:
  proposed: [T5-P1, T5-P2]
  unapproved: [T5-P1, T5-P2]
  approved: []                  # empty until owner decision
status: observed / not_run
open_findings: []
```

### 7.2 Tách static và runtime

| Nội dung | Static | Runtime | Không được làm |
| --- | --- | --- | --- |
| Declaration/manifest/snapshot entry | Có | Không | Gọi snapshot có entry là "traversal chạy được" |
| Source line/test hiện có | Có | Không | Gọi test hiện có là kết quả baseline mới |
| Expected set/outcome do fixture định | Có (hợp đồng) | Có (đối chiếu khi chạy) | Thay expected bằng output thực mà không ghi finding |
| Observed deny/refusal/commit | Không | Có | Suy từ mã nguồn rồi ghi "observed" |
| Metric/profiling | Không | Có | Điền số ước lượng hoặc số của lần chạy khác |
| Non-equivalence giữa hai backend | Không | Có | Che bằng fixture nới lỏng |

Một bảng kết quả chỉ hợp lệ khi mỗi dòng thuộc đúng một cột. Khi cần cả hai, ghi hai dòng riêng có cùng fixture ID và nhãn evidence khác nhau.

### 7.3 Local / Conformance / Pilot

| Lớp | Điều kiện | Được suy diễn | Không được suy diễn |
| --- | --- | --- | --- |
| **Local** | Một host, một process, SQLite file-backed, principal/grant host-coded | Hành vi trên đúng fixture + điều kiện đã ghi | Đúng trên backend/OS/consumer khác; portability |
| **Conformance** | Cùng declaration/handler chạy trên SQLite và backend đối chứng, hai deployment độc lập, state đọc bằng connection riêng; capability overlap và non-equivalence được ghi | Outcome tương đương trong vùng capability đã kiểm; số domain-edit để đổi adapter | Production, SLA, multi-process, traversal chưa có pushdown được duyệt |
| **Pilot** | Sau khi owner chốt profile/provider/policy/use case và T6 xong ownership vận hành; staging có log/ledger/retention do host vận hành | Giá trị North Star trên workload đại diện, giới hạn đã nêu | Release readiness, exactly-once, multi-writer, compliance |

Promotion chiều lên phải có bằng chứng và quyết định: Local → Conformance cần fixture chung + connection độc lập + ghi non-equivalence; Conformance → Pilot cần owner approval và ownership vận hành. Không có promotion tự động; Static không bao giờ tự thành Local. Mỗi result phải mang đúng một nhãn lớp, không ghép nhãn.

### 7.4 Snapshot/profile refs

- `snapshot` là tập digest của revision, declaration, seed, manifest và config — không phải ảnh chụp state do caller dựng.
- `profile` là file instrument do lần chạy phát ra; tên nằm dưới `.tmp/eval/<run_id>/`, kèm hash.
- Reviewer/owner đối chiếu result vớisnapshot/profile trước khi chấp nhận; result thiếu một trong hai trường được trả về `not_verifiable`, không phải FAIL của baseline.

<a id="thresholds"></a>

## 8. Ngưỡng: đề xuất / chưa duyệt / đã duyệt

Không có con số nào trong bảng này là kết quả đo haygate đã áp dụng. Cột "Dạng đề xuất" mô tả **hình thức** của ngưỡng; ký hiệu `N_prop`, `R_prop`, `E_prop` là biến chưa được gán giá trị. Mọi dòng hiện ở trạng thái **chưa duyệt**; cột "Đã duyệt" trống.

| ID | Metric | Dạng đề xuất (chưa gán số) | Trạng thái | Điều kiện trước khi xin duyệt | Đã duyệt |
| --- | --- | --- | --- | --- | --- |
| T5-P1 | Authoring effort (D1–D2) | `edit_sites ≤ N_prop` cho cùng đổi rule | Chưa duyệt | Bộ task D1–D5 chạy đủ trên A/B/C cùng điều kiện | — |
| T5-P2 | Boilerplate (D1) | `LOC_new ≤ N_prop` so với baseline trung vị | Chưa duyệt | Định nghĩa đếm LOC và phạm vi file được chốt | — |
| T5-P3 | Traceability (D3) | `steps ≤ N_prop` để truy field → definition → owner → grant | Chưa duyệt | Có introspection theo grant hoặc ghi rõ đo bằng tay | — |
| T5-P4 | Portability (S2/S6) | `domain_edits = E_prop` (kỳ vọng 0) trong vùng capability trùng | Chưa duyệt | S3–S5 có kết quả; non-equivalence được liệt kê | — |
| T5-P5 | Runtime overhead (`latency_p95`) | `p95(C) / p95(A) ≤ R_prop` | Chưa duyệt | §6.4 đầy đủ; raw + profile có sẵn; A/B đo cùng metric | — |
| T5-P6 | Statement cost | `stmts_per_invoke ≤ N_prop` | Chưa duyệt | Instrumentation tương đương ở A/B/C | — |
| T5-P7 | Pilot readiness | Danh sách ownership/retention/log được owner chốt | Chưa duyệt | T6 + owner approval; không suy từ conformance | — |

Quy tắc áp dụng:

- **Đề xuất** = dạng ngưỡng + điều kiện đo. Không dùng để đánh fail.
- **Chưa duyệt** = trạng thái mặc định của mọi dòng, kể cả khi đã có số đo. Đo được không tự thành gate.
- **Đã duyệt** = chỉ xuất hiện khi owner ghi rõ giá trị, phạm vi, điều kiện đo và sprint áp dụng; ghi old→new nếu thay đổi ([quyết định chung](../../sprint-plans/sprint-7.md#quyết-định--blocker)).
- Invariant §3.1 và ca lỗi §5.2 là hợp đồng hành vi, **không** phải ngưỡng định lượng; fail closed là bắt buộc nhưng không được gọi "đạt ngưỡng đã duyệt" khi chưa có runtime evidence.

<a id="traceability"></a>

## 9. Đối chiếu tiêu chí S7-T5

| Mệnh đề tiêu chí | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Định nghĩa workload | §2.1–§2.3 (W1–W7, seed, F/C map) | Đề xuất; chưa chạy |
| Fixture/invariant | §3.1 (I-DEF…I-OBS), §3.2 registry T8–T19, §3.3 quy tắc | Đề xuất; bằng chứng nền kế thừa |
| Ba baseline §83 | §4.1 (A/B/C nguyên bản), §4.2 parity, §4.3 P1–P8 | Đề xuất; baseline chưa xây |
| Ca nâng cấp/lỗi | §5.1 U1–U10, §5.2 X1–X14 | Đề xuất; chưa chạy |
| Đo DX | §6.1 D1–D5, §2.4, §86 | Đề xuất; chưa đo |
| Đo portability | §6.2 S1–S6, T2 §5 | Đề xuất; chưa có backend thứ hai |
| Đo runtime | §6.3, §6.4, §6.5 | Đề xuất; chưa đo |
| Mẫu snapshot/profile + local/conformance/pilot | §7.1–§7.4 | Đề xuất; template chưa có lần điền |
| Fixture core T8–T19 vào protocol | §3.2 (13 dòng, mọi C-ID T8–T19) | Đáp ứng ở mức đặc tả |
| Không gộp tĩnh và runtime | §1.1 nguyên tắc 1, §7.2 | Tuân thủ |
| Điều kiện đo | §2.2, §6.4, §6.5 | Đề xuất; chưa áp dụng |
| Ngưỡng đề xuất/chưa duyệt/đã duyệt | §8 (T5-P1–P7; đã duyệt trống) | Tuân thủ; không approval |

<a id="owner-decisions"></a>

## 10. Quyết định owner cần chốt

Mọi dòng là đề xuất chờ owner; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trạng thái | Bằng chứng cần thu |
| --- | --- | --- | --- |
| T5-D1 | Use case và profile làm workload đại diện | P0 + W1–W4 cho conformance; pilot W1–W7 sau khi chốt | Config workload có revision; §4.2 parity pass |
| T5-D2 | Ai xây baseline A và B, mức quality parity | Parity checklist §4.2 là điều kiện tối thiểu | Đối chiếu từng dòng parity; không baseline bị cắt |
| T5-D3 | Bộ fixture bắt buộc và phần có điều kiện | Toàn bộ §3.2; C09/wire/field policy giữ trigger | Registry fixture đã reviewed |
| T5-D4 | Điều kiện đo `D`/`N`/`C`/`T` và ai chạy gate định kỳ | §2.2 + §6.4; chạy ở sprint tạo bằng chứng | Log config + profile của từng lần |
| T5-D5 | Giá trị ngưỡng T5-P1–P7 và thời điểm áp dụng | Chưa có số; owner gán kèm điều kiện | §8 old→new record nếu đổi |
| T5-D6 | Promotion local→conformance→pilot và chủ sở hữu conformance record | §7.3; record thuộc sprint chạy, không phải worker S7 | Snapshot/profile đối chiếu được |
| T5-D7 | Chính sách lưu `.tmp/eval/`, retention và redaction profile | Đường dẫn tương đối, không commit; retention do T6 | Config + quyết định ownership |
| T5-D8 | North Star reporting và điều kiện mở pilot | §86 + §6.1; pilot chỉ sau T6 + owner | Báo cáo có raw metric, không ngưỡng chưa duyệt |

## 11. Non-claims và liên kết

**Non-claims:** Không có baseline nào được xây/đo, không có fixture mới được chạy, không có con số DX/portability/runtime nào được thu trong Sprint 7. Không tuyên bố §85 đã vượt `0/12`, không tuyên bố portability/production/release, không đổi P0 hay status plan, không tự duyệt T5-D*. SQLite từ chối traversal vẫn là hồi quy an toàn, không phải ca thành công.

**Liên kết:**

- [Sprint 7 — hợp đồng và phương án kiểm chứng](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận sản phẩm](../../product-readiness.md)
- [Đánh giá §83–86](../../official/17-evaluation-and-success-criteria.md#sec-83) · [Review bàn giao S6](../../../artifacts/sprint-6/reviews/S6-T5-C1.md)
- [Profile phạm vi sản phẩm](product-scope-profile.md) · [Đối chứng adapter](adapter-contrast.md) · [Mô hình tin cậy](trust-model.md) · [Chính sách chất lượng](quality-compatibility-policy.md)
- [Object](object-model.md) · [Property/metadata](property-metadata-model.md) · [Definition identity](definition-identity.md) · [Instance identity](instance-identity.md) · [ObjectRef](object-ref.md) · [Value](value-model.md) · [Link relationship](link-relationship.md) · [Link traversal](link-visibility-traversal.md) · [Interface](interface-polymorphism.md) · [ObjectSet/query](objectset-query.md) · [Mapping](logical-physical-mapping.md) · [Schema evolution](schema-evolution.md)
- [Author contract](developer-contract.md) · [Consumer contract](consumer-contract.md) · [Evolution contract](evolution-and-cross-domain.md)
- Worker record: [S7-T5](../../../artifacts/sprint-7/s7-t5-worker.md)
