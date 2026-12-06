# Adapter Contrast — Backend đối chứng và tiêu chí tương đương giao dịch

*Đề xuất cho Sprint 7 (S7-T2), **chưa được owner duyệt và chưa có bằng chứng runtime mới**. Tài liệu chọn backend/driver đối chứng cho S8, topology, vùng capability trùng với SQLite, fixture dùng chung declaration/handler, ca từ chối read-only/split-session và tiêu chí quan sát một transaction vật lý. Không triển khai adapter, không chạy conformance, không đánh PASS cho khả năng thay DB, production hay release. Các nhãn Static/Local chỉ mô tả bằng chứng đã có trong [ma trận sẵn sàng](../../product-readiness.md); mọi hàng "đề xuất" chờ quyết định owner tại [profile phạm vi](product-scope-profile.md#7-quyết-định-owner-cần-chốt).*

## 1. Nguyên tắc đọc và trạng thái đề xuất

| Trục | Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- | --- |
| Cam kết | **Đề xuất** | Lựa chọn được thiết kế để owner chốt trước S8 | Đã duyệt, đã cam kết hỗ trợ |
| Bằng chứng | **Static / Local** | Có port, binding, adapter SQLite và test trên một host + SQLite | Tự động đúng trên backend khác |
| Bằng chứng | **Chưa chứng minh** | Hành vi trên backend đối chứng chưa được chạy | Không thể làm hoặc là non-goal |
| Kết quả | **Tiêu chí kiểm** | Điều sẽ quan sát được trong S8 | Không phải kết quả đã quan sát trong Sprint 7 |

S7-T2 là tài liệu hợp đồng và phương án kiểm. Việc gọi PostgreSQL ở đây là **đề xuất backend đối chứng**, không đổi P0 — profile đề xuất vẫn là SQLite file-backed, một process, gọi hàm Python in-process ([profile](product-scope-profile.md#13-profile-môi-trường-đề-xuất-p0)). Không dùng ngưỡng latency/throughput hay phiên bản công nghệ chưa duyệt để đánh fail bất kỳ task nào.

## 2. Đề xuất backend/driver và lý do chọn

**Đề xuất A1:** dùng **PostgreSQL** làm backend đối chứng thứ hai cho bộ conformance S8, với driver Python **psycopg 3 đồng bộ** (API blocking, khớp port đồng bộ hiện có). Phiên bản PostgreSQL, phiên bản driver, kênh cài và support matrix do owner/S7-T4 chốt; không đặt số phiên bản làm điều kiện đạt ở tài liệu này. Không dùng ORM: engine cần kiểm soát chính xác câu lệnh có guard, `rowcount`, transaction và outbox.

Lý do chọn:

- Khác biệt thật với SQLite: client/server, MVCC với khóa ở mức row thay vì `BEGIN IMMEDIATE` khóa toàn file. Nếu semantics giữ nguyên trên hai cơ chế đó thì bằng chứng "thay adapter không thay domain" mới có ý nghĩa; thêm một file SQLite khác không tạo ra đối chứng ([profile](product-scope-profile.md#6-ngoài-profile-đầu-tiên--lý-do-và-trigger-xem-lại), hàng "Non-SQLite backend").
- Có sẵn khái niệm cần đối chiếu: transaction read-only ở cấp session/transaction, ràng buộc unique cho dedup, `UPDATE ... WHERE ... RETURNING` cho guarded write, schema riêng cho từng ca kiểm.
- Driver đồng bộ map trực tiếp vào `TransactionProvider.begin()`/`UnitOfWork` và `SecureQueryProvider.fetch()` hiện có; không đổi engine để chạy conformance.
- Là server có thể đặt trên localhost do host/CI quản lý; không đưa server hay HTTP API của Codology vào topology.

| Phương án khác | Đánh giá | Không chọn làm đối chứng đầu tiên vì |
| --- | --- | --- |
| File SQLite thứ hai / hai miền mẫu | Static/Local đã có | Cùng driver, cùng cơ chế khóa; lặp lại không kiểm chứng được portability ([baseline](implementation-baseline.md)) |
| DuckDB nhúng | Có driver Python và transaction, nhưng mô hình concurrency/OLAP khác | Đối chứng yếu hơn về guarded write đa writer; không thay thế câu hỏi về provider client/server |
| MySQL/MariaDB | Có câu lệnh conditional update và transaction thật | read-only session và `rowcount` sau `ON CONFLICT`/upsert cần định nghĩa lại; chi phí map lớn hơn mà không tăng giá trị đối chứng |
| SQLAlchemy/ORM chung | Che câu lệnh | Engine phải quan sát được `rowcount`, guard và ranh giới commit; ORM làm mờ bằng chứng |

Đây là so sánh thiết kế, **không phải kết quả đo** và không loại bỏ các phương án khác khỏi mục tiêu gốc. Chủng DB/driver cuối cùng là quyết định owner; nếu owner chọn phương án khác, fixture và ma trận capability ở §4–§5 vẫn là khung kiểm, nhưng cột PostgreSQL phải được thay và đánh dấu lại là chưa chứng minh.

## 3. Topology và ranh giới phiên vật lý

```text
một process host (P0, không đổi)
  ├── declarations + load/link/snapshot + manifest   (dùng lại nguyên, không đổi)
  ├── query / invoke / approve / resume / relay      (engine, không đổi)
  ├── BoundAction + SessionPlan                      (bind_action, một session label)
  ├── Adapter A: SQLiteProvider ──► một file SQLite  (baseline Local, BEGIN IMMEDIATE)
  └── Adapter B: PostgresProvider ─► một server PostgreSQL do host/CI cấp
                                     (một connection, một BEGIN cho mỗi invoke)
```

Ràng buộc topology đề xuất:

- **Hai lần chạy độc lập, không ghép transaction.** Mỗi ca conformance chạy hai deployment: một với Provider SQLite, một với Provider PostgreSQL, cùng graph đã link, cùng action version, cùng declaration/handler. Không có deployment nào enlist cả hai provider cho một action; không giả định 2PC/XA. Bằng chứng là "cùng semantics trên hai mapping", không phải "một transaction xuyên hai DB".
- **Một session vật lý cho mọi write bắt buộc.** `bind_action` đã từ chối nếu transitive write set nằm ở nhiều session (`NoSharedTransaction`) hoặc một label bị hai provider chiếm (`InconsistentSession`); Provider PostgreSQL nhận `SessionPlan`, chỉ mở đúng session đó và nếu lệch thì `SessionMismatch` trước khi có handler ([binding](../../../src/codology/binding.py), [adapter](../../../src/codology/adapters/sqlite/provider.py)). SQLite dùng `BEGIN IMMEDIATE` trên một connection; PostgreSQL dùng một connection với autocommit tắt và một `BEGIN` cho cả unit.
- **Cùng cửa đọc.** Cả hai provider phải implement `SecureQueryProvider.fetch(QueryRequest)` và `ScopedEngineProvider.resolve()/lookup()/begin()`. `query` authorize trước, đẩy tenant/scope + predicate xuống provider trước phân trang và count, phát ref bằng `QueryRow.as_ref()`; `invoke` resolve lại ref theo grant hiện hành trong cùng session ([query](../../../src/codology/read/query.py), [engine](../../../src/codology/engine.py)).
- **Không có thành phần mới thuộc sản phẩm.** Server PostgreSQL là hạ tầng thử nghiệm của host/CI; Codology không cung cấp server, discovery hay SDK. Dữ liệu chỉ là fixture; credential lấy từ môi trường do host cấp, không lưu trong repo. Mỗi ca dùng schema hoặc database riêng, dọn sau ca. Không có dịch vụ, workload hay SLA được tuyên bố.
- **Biên Decision/outbox.** Decision callback dùng unit của riêng nó (`decision_unit`), còn guarded write + ledger + outbox nằm trong transaction của `invoke`. Provider PostgreSQL phải giữ đúng ranh giới này; không gộp decision vào business commit để "đỡ" phải implement port.

## 4. Capability overlap với SQLite

Bảng dưới là **vùng cần đối chiếu**, không phải báo cáo đã chạy. "Local" = đã có trên SQLite; "Chưa chứng minh" = phải tạo bằng chứng S8.

| Capability / bề mặt | SQLite hiện có (Static/Local) | PostgreSQL đề xuất cho S8 | Kết quả quan sát được yêu cầu | Khoảng không tương đương |
| --- | --- | --- | --- | --- |
| `Capability.ATOMIC_TRANSACTION` | `bind_action` kiểm capability, một session, một file; `SQLiteProvider.begin` mở `BEGIN IMMEDIATE` | Provider khai capability, `begin(plan)` mở đúng session, một `BEGIN` | Mọi write của một invoke mang cùng một transaction id và có đúng một commit | Khóa file vs khóa row: chỉ so sánh outcome, không so sánh hiệu năng hay interleaving |
| Guarded write | `UPDATE ... WHERE key/version + conditions`, `rowcount == 1`, lệch thì `StalePlan`; version tăng 1 ([adapter](../../../src/codology/adapters/sqlite/provider.py)) | Cùng dạng câu lệnh trên cùng connection; `rowcount` phải được đọc trước khi commit | Guard đúng → apply; guard lệch → `StalePlan`, không đời nào ghi đè giá trị cũ | Ngữ nghĩa `rowcount` với `ON CONFLICT`/trigger phải được kiểm, không giả định bằng SQLite |
| Commit / rollback / close | `commit()` lỗi không rõ → `CommitOutcomeUnknown`; rollback và close dứt khoát | Cùng hợp đồng; commit mơ hồ không được tự coi là rollback | Rollback sau write một phần không để lại row; commit mơ hồ → `UNKNOWN` + reconcile | Timeout lock và xử lý disconnect là hành vi riêng của driver, chưa đo |
| Ledger / replay | `lookup` đọc bằng một connection chỉ đọc riêng; `record` claim key trong transaction nghiệp vụ | Cùng key scope (tenant/principal/action/request_key) trong cùng database | Replay cùng key+intent trả kết quả cũ, không chạy lại handler; khác intent → `KEY_MISUSE` | Không đòi hai backend cùng chia sẻ ledger; mỗi lần chạy có ledger riêng |
| `SecureQueryProvider.fetch` | tenant/scope trước page/count, cursor order+key, internal/navigable đều từ chối | Cùng thứ tự lọc → đếm → phân trang; cursor scope do `query` phát hành | Hàng của tenant khác không xuất hiện ở cả page lẫn count; cursor sai scope bị từ chối | Collation/kiểu order của PG khác SQLite; phải so sánh expected set/order do fixture định, không so sánh SQL |
| `Capability.OUTBOX` | intent ghi cùng transaction, dedup bền; relay local là phần riêng | Unique constraint cho dedup trong cùng transaction; relay chỉ đọc committed | Commit có order/budget/ledger/outbox cùng lúc; dedup replay không tạo row thứ hai | Không đưa broker hay đích ngoài vào đối chứng; relay vẫn là local |
| Decision / audit | Callback key + fingerprint, audit attempt riêng | Cùng port `DecisionProvider`, unit riêng | Deny/duplicate/revoke không ghi nghiệp vụ và vẫn có audit | Host vẫn tự cấp authority; chưa có IAM thật |
| Read-only session | Chưa kiểm như một ca riêng | Session/transaction read-only do server cấp | Từ chối trước handler khi có thể; nếu phát hiện muộn thì không có row nào được commit | Điểm phát hiện hiện chưa rõ, xem §8 |
| Split session | `NoSharedTransaction` / `InconsistentSession` ở bind; `SessionMismatch` ở `begin` | Cùng luồng kiểm, thêm kiểm trên connection thật | Không handler, không transaction, DB không đổi | Nhãn session giống nhau không phải session vật lý; không được bỏ kiểm runtime |
| Traversal `navigable` | Từ chối cả `navigable` và `internal` | Không tự động được; vẫn từ chối cho đến khi S9 chứng minh pushdown | Giữ regression refusal; **không** tính là ca traversal thành công | Đây là mục tiêu S9 với adapter đã conformance, không phải kết quả S8 |
| `MinorMoney` | Số nguyên minor, currency pin trong `ResourceBinding` | Lưu integer chính xác, currency pin như cũ | Giá trị đọc lại bằng `MinorMoney` đúng currency; sai currency bị chặn ở adapter | Không thử FX hay conversion; type mapping nâng cao thuộc T13/T18 |
| Mapping sai/thiếu | `UnknownResource`, `InvalidColumn`, `CurrencyMismatch`, thiếu tenant/scope → `UnsupportedSecureQuery` | Cùng fail closed ở biên tương ứng | Không trả row, không ghi, lỗi có mã/ngữ cảnh | `ResourceBinding` hiện dùng tên cột vừa là field logic vừa là identifier vật lý; đổi tên cột chưa hỗ trợ |

Kết luận tạm: vùng trùng đủ lớn để thử nghiệm thay adapter ở mức **write nguyên tử + read có governance + outbox cùng commit**; vùng chưa trùng gồm concurrency semantics, read-only detection, column remap và traversal — không được dùng để tuyên bố portability trước S8/S9.

## 5. Fixture chung — nguyên declaration và handler, khác mapping vật lý

Fixture S8 **import lại** các declaration và handler có sẵn; không viết lại class, không chép handler, không thay predicate hay consumer. Chỉ thay provider, mapping vật lý và DDL/schema của từng lần chạy.

| Thành phần | Nguồn dùng nguyên | Vai trò trong đối chứng |
| --- | --- | --- |
| Object/Action/child | `examples/procurement_finance/runtime.py`: `PurchaseOrder`, `Budget`, `ReserveBudget`, `ApprovePurchaseOrder`; module `Procurement`, `Finance` | Một action liên module có `calls`, hai resource write trong cùng một action |
| Graph, deployment, principal, grant | `examples/atomic_approval/wiring.py` (`linked_graph`, `published_snapshot`, `deployment`, `split_deployment`, `alice`, `bob`, `grants_for`) | Cùng identity/version, cùng session label, cùng `Principal`/`ReadGrant` cho hai backend |
| Consumer path | `examples/atomic_approval/consumer.py` (`find_orders`, `find_budget`, `approve`) | Đường `query → row.as_ref() → invoke` không đổi; không SQL hay policy trong caller |
| DDL/seed SQLite | `examples/atomic_approval/database.py` (`SCHEMA`, `build_database`): `purchase_orders`, `budgets`, `request_ledger`, seed hai tenant | Mapping và dữ liệu baseline; tenant B là ca âm tính cho scope |
| Cross-module + outbox + approval/resume | `examples/break_glass_access`: `wiring.py`, `access_control.py`, `security_audit.py`, `consumer.py` | Ca thứ hai dùng nguyên declaration/handler để đạt capability `OUTBOX`, child dispatch và decision/resume |
| Mapping PostgreSQL (mới trong S8) | `s8/` fixture mới, chỉ chứa DDL/seed và `Provider`/`ResourceBinding` | Đổi schema và tên bảng/ledger/outbox; **giữ nguyên tên cột** vì lý do §4 |

Quy ước bất di bất dịch của fixture:

- Cùng một `Snapshot` (identity + version), cùng `BoundAction`, cùng `request_key`, cùng `intent_fingerprint` kỳ vọng, cùng seed logic (kèm tenant/scope thứ hai). Không dùng resolve trực tiếp hay dựng `VersionedRef` tay để thay ca `row → ref`.
- Khác biệt vật lý cho phép: schema qua `search_path`/cấu hình connection, tên bảng và tên bảng ledger/decision/audit/outbox, kiểu lưu integer và chỉ số unique cho dedup. `ResourceBinding` giữ `identity`/`version` logic; `table`, `columns`, `key_column`, `version_column`, `tenant_column`, `scope_column`, `currency`, `links` phải khớp DDL mới.
- Khác biệt **không** cho phép trong S8: đổi field logic trong handler, đổi fixture thành mock/fake provider, thêm SQL vào consumer, hoặc dùng checked schema/demo tĩnh thay ca chạy. `ResourceBinding` hiện coi tên cột là identifier SQL (`apply` và `fetch` phát lệnh trực tiếp), nên đổi tên cột là hạn chế đã biết, thuộc quyết định mapping của T18 — không được ngụ ý đã hỗ trợ.
- Kết quả so sánh là **expected set/order/version/outbox row/decision record** sau mỗi ca, đọc bằng connection độc lập của fixture; không so sánh lỗi SQL thô hay thời gian chạy.

## 6. Ca từ chối read-only và split-session

| Ca | Cách dựng | Điểm từ chối kỳ vọng | Kết quả quan sát được (cả hai backend) |
| --- | --- | --- | --- |
| Deployment split-session rõ | `split_deployment()` thay `deployment()` | `bind_action` → `NoSharedTransaction` | Không mở transaction, không gọi handler, mọi bảng không đổi |
| Cùng nhãn, hai provider | Thêm `Enlistment` trùng session cho hai `Provider` | `bind_action` → `InconsistentSession` | Không handler, không ghi |
| Thiếu capability | Provider bỏ `Capability.ATOMIC_TRANSACTION` / `OUTBOX` | `bind_action` → `MissingCapability` | Không ghi; không được "thử rồi mới biết" ở runtime |
| Provider sai session | Gọi `begin(plan)` với label khác | `TransactionProvider.begin` → `SessionMismatch` | Không có unit mở, DB không đổi |
| Session read-only | SQLite file/connection ở chế độ chỉ đọc; PostgreSQL role/session `READ ONLY` | Ưu tiên: fail ở `begin` → `TransactionUnavailable` | Không row nghiệp vụ, không ledger, không outbox; handler không tạo tác dụng ngoài đã commit |
| Read-only phát hiện muộn | Provider chỉ biết khi nhận lệnh write đầu tiên | `apply` → `TransactionUnavailable` hoặc rollback sạch | Vẫn không có row nào được commit; envelope phải cho phép caller reconcile, không tự coi là thành công |
| Mapping sai/thiếu | Bỏ enlistment resource, bỏ cột tenant/scope, sai currency | `UnboundWrite` / `UnknownResource` / `InvalidColumn` / `CurrencyMismatch` / `UnsupportedSecureQuery` | Fail closed trước hoặc trong unit; rollback nếu unit đã mở |

Read-only và split-session là **ca bác bỏ bắt buộc**, không thay ca thành công. SQLite từ chối traversal `navigable` được giữ như hồi quy an toàn; S8 không ghi PASS cho traversal dựa trên ca này.

## 7. Tiêu chí kiểm cùng transaction vật lý

Mỗi ca write thành công phải thỏa đồng thời các điều kiện dưới đây; thiếu một điều kiện thì ca đó **không** được ghi là đã chứng minh atomic:

- Một `invoke` tạo đúng một `UnitOfWork`; mọi `ApplyResult.transaction` và mọi thao tác ledger/outbox trong ca đều trỏ cùng một transaction id. Với PostgreSQL quan sát bằng một hàm ID transaction trên **chính connection đã mở** (không mở connection thứ hai để kết luận); với SQLite quan sát bằng `transaction` của unit và một connection duy nhất.
- Sau commit, một connection độc lập đọc thấy order, budget, ledger và outbox cùng ở trạng thái cuối; version tăng đúng một. Không có row dangling sau rollback hay giữa chừng.
- Sau rollback do guard lệch, do `ctx.require` (`REJECTED`), do lỗi giữa chừng hoặc do read-only phát hiện muộn: tất cả bảng liên quan giữ nguyên value/version/count như trước ca; không có ledger/outbox row mới.
- Guard lệch trả `StalePlan` và không ghi đè; commit không rõ kết quả trả `CommitOutcomeUnknown`/`UNKNOWN`, caller dùng `reconcile`, không retry mù quáng. Không tự quy đổi `UNKNOWN` thành rollback.
- Replay cùng `request_key` + intent trả kết quả đã lưu mà **không chạy lại handler**; khác intent bị từ chối. Mỗi backend có ledger riêng; không đòi replay chéo backend.
- Decision `approve`/`reject` dùng unit riêng, audit attempt riêng, và không commit nghiệp vụ khi chưa `resume` hợp lệ.
- Tập so sánh giữa hai backend là outcome quan sát được, không phải câu SQL hay thời gian; mọi khác biệt được ghi thành "chưa tương đương" kèm task xử lý, không được che bằng fixture nới lỏng.

## 8. Chi phí vận hành và phần chưa ước lượng được

| Hạng mục | Chi phí / rủi ro | Ai quyết hay sprint nào trả lời |
| --- | --- | --- |
| Server PostgreSQL cho S8/CI | Cấp process/service, database riêng cho từng ca, dọn schema, cô lập parallel test | Owner chọn hạ tầng; S8 dựng fixture; S7-T6 nêu ownership |
| Driver và dependency mới | `psycopg` chưa nằm trong danh mục package đã duyệt của quy ước Python; cần additive dependency, pin version, license/support matrix | S7-T4 + owner; không tự thêm dependency khi chưa duyệt |
| Connection/credential | DSN, role read-only, TLS, giới hạn connection, không lưu secret trong repo | Host/CI cung cấp qua env; S7-T3 mô hình tin cậy |
| DDL/migration | Tạo bảng, index unique cho dedup, seed hai tenant; schema khác SQLite | S8 fixture; T18 quyết mức mapping |
| Khác biệt concurrency | `BEGIN IMMEDIATE` vs MVCC, timeout lock, deadlock, `rowcount` sau upsert | S8 đo bằng ca có chủ đích; không có SLA ở Sprint 7 |
| Read-only detection | Chưa rõ có phát hiện ở `begin` hay ở `apply`; SQLite hiện không tự kiểm `PRAGMA query_only` ở `begin` | S8 phải quyết điểm fail và expected envelope trước khi viết test |
| Column remap | `ResourceBinding` dùng tên cột cho cả field logic lẫn SQL; đổi tên cột chưa có mapping layer | T18 (C12); không hứa ở S8 |
| Traversal `navigable` | Chưa có pushdown được chứng minh; PostgreSQL không tự sửa | S9 trên adapter đã conformance; owner chọn policy |
| Hiệu năng/DX | Không có workload đại diện, không đo latency/throughput, không benchmark Ba baseline | S7-T5 protocol; không đặt ngưỡng ở đây |
| Multi-process/failover | Ngoài P0; server không biến engine thành distributed | Owner nếu đổi scope; S11 recovery |
| Relay/đích ngoài | Đối chứng chỉ dừng ở outbox cùng commit và relay local | S7-T6/S11/S12 theo trigger |

Phần chưa ước lượng được không được tự chuyển thành "không hỗ trợ" hay "đã hỗ trợ": nó giữ nguyên nhãn chưa chứng minh và có sprint tạo bằng chứng. Chi phí vận hành trên là danh mục công việc, không phải báo giá hay cam kết nguồn lực.

## 9. Tự đối chiếu S7-T2, non-claims và liên kết

| Tiêu chí S7-T2 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Đề xuất backend/driver thật, kèm lý do chọn | §2 (PostgreSQL + psycopg 3 đồng bộ; phương án bị loại) | Đề xuất, chờ owner |
| Topology | §3 (hai lần chạy, một process host, một session vật lý, không 2PC) | Đề xuất |
| Capability overlap với SQLite | §4 (12 dòng, kể cả khoảng không tương đương) | Đề xuất; bằng chứng SQLite là Local |
| Fixture chung dùng nguyên declaration/handler | §5 (nguồn cụ thể, phần cố định và phần được đổi) | Phác fixture, chưa tạo trong S7 |
| Ca read-only / split-session bị từ chối | §6 (bảy ca kèm mã lỗi và DB không đổi) | Tiêu chí kiểm, chưa chạy |
| Tiêu chí kiểm cùng transaction vật lý | §7 (một unit, một transaction id, commit/rollback/replay) | Tiêu chí kiểm, chưa chạy |
| Lý do chọn, chi phí vận hành, phần chưa ước lượng | §2, §8 | Đề xuất, có owner/sprint xử lý |
| Không dùng proposal làm approval hay bằng chứng runtime | §1, §9 | Tuân thủ |

**Non-claims**

- Không có backend PostgreSQL, driver hay unit conformance nào được tạo/chạy trong Sprint 7; không tuyên bố portability đã đạt.
- Không đổi P0, không thêm capability M/O, không xóa mục tiêu F/C; không tự quyết D1–D7 hay thay status của [sprint plan](../../sprint-plans/sprint-7.md).
- Không có IAM thật, broker, HTTP/SDK/MCP, multi-writer, failover, backup/restore hay ngưỡng định lượng được tuyên bố.
- Traversal `navigable` chưa chạy; refusal của SQLite là hồi quy an toàn, không phải ca thành công.
- Không đánh PASS cho runtime, production hay release; mọi kết quả ở §4–§7 là tiêu chí sẽ kiểm trong S8/S9.

**Liên kết**

- [Sprint 7 — hợp đồng và phương án kiểm chứng](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận sản phẩm](../../product-readiness.md)
- [Profile phạm vi sản phẩm](product-scope-profile.md) · [Implementation baseline](implementation-baseline.md)
- [Ports](../../../src/codology/ports.py) · [Binding](../../../src/codology/binding.py) · [Adapter SQLite](../../../src/codology/adapters/sqlite/provider.py) · [Query](../../../src/codology/read/query.py) · [Engine](../../../src/codology/engine.py)
- [Developer contract](developer-contract.md) · [Consumer contract](consumer-contract.md) · [Engine boundary và adapter capabilities](../deep-dives/04-engine-boundary-and-adapter-capabilities.md)
