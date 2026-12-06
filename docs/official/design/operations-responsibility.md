# Operations Responsibility — Framework/Host Boundaries, Recovery and Rollout

*Đề xuất cho S7-T6, **chưa được owner duyệt và chưa có bằng chứng vận hành mới**. Tài liệu chốt ranh giới trách nhiệm giữa framework và host, người xử lý pending/`UNKNOWN`/effect failure, cách luyện backup/restore và rollout/rollback, cùng các quyết định owner cần chốt về retention/prune, dữ liệu audit/telemetry, workload/giới hạn vận hành và pilot. Không đặt SLA, không tự nhận quyền deploy hay chọn workflow platform, không cài đặt runbook tự động hay thay đổi runtime. Nhãn Static/Local kế thừa từ [ma trận sẵn sàng](../../product-readiness.md) và các tài liệu S7-T1–T5, không phải kết quả vận hành mới.*

## 1. Cách đọc và phạm vi

### 1.1 Ba trục không được gộp

| Trục | Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- | --- |
| Bằng chứng | **Static** | Hợp đồng, source, schema, manifest hoặc tài liệu đọc được mà không chạy một ca vận hành | Có khai báo là có hành vi vận hành |
| Bằng chứng | **Local** | Hành vi đã có test/chạy trên một host + SQLite, đọc state bằng kết nối độc lập | Tự đúng trên backend, OS, process hay workload khác |
| Bằng chứng | **Chưa chứng minh** | Không có ca backup/restore, rollout, retention hay telemetry nào đã chạy | Không thể làm, đã bị owner loại hay non-goal |
| Quyết định | **Đề xuất** | Lựa chọn được viết để owner chốt | Đã duyệt hoặc đã cam kết hỗ trợ |
| Quyết định | **Chờ owner** | Quyết định thuộc owner, chưa có giá trị | Được dùng làm gate để đánh fail task khác |
| Trách nhiệm | **Framework / Host / Author / Provider / Consumer** | Vai thực sự chịu trách nhiệm cho một hành vi | "Framework có API" đồng nghĩa "framework vận hành nó" |

Ba nguyên tắc phân tách bắt buộc:

1. **Quan sát được, đề xuất và quyết định owner là ba cột riêng.** Mỗi bảng dưới đây ghi rõ hàng nào là hành vi đã có bằng chứng, hàng nào là quy trình đề xuất, hàng nào chờ owner. Không dùng một quy trình đề xuất để tuyên bố framework đã bảo đảm vận hành.
2. **Fail closed là hợp đồng hành vi, không phải runbook.** `DENIED`, `UNKNOWN`, `AWAITING_APPROVAL`, `PENDING_RETRY`/`FAILED` là kết quả quan sát được của engine/adapter; chúng không tự quyết định ai gọi lại, ai leo thang, ai phục hồi dữ liệu hay khi nào dừng rollout.
3. **Không có SLA, ngưỡng số hay quyền triển khai nào được đặt trong tài liệu này.** Mọi con số vận hành (thời hạn lưu, tần suất backup, thời gian phản hồi, mức chịu mất dữ liệu, cửa sổ rollout) là quyết định owner tại [§6](#6-quyết-định-owner-cần-chốt). Việc gọi một công nghệ trong tài liệu khác không biến nó thành lựa chọn đã duyệt.

### 1.2 Phạm vi và non-claims

**Trong phạm vi:** ranh giới framework/host/author/provider/consumer; ai xử lý pending, `UNKNOWN` và effect failure; nguyên tắc và bài luyện backup/restore; nguyên tắc và bài luyện rollout/rollback; các quyết định owner về retention/prune, audit/telemetry, workload/giới hạn và pilot.

**Ngoài phạm vi:** cài đặt backup, scheduler, relay worker, telemetry exporter, prune job, migration tool hay deploy pipeline; chạy drill thật; chọn backend, broker, workflow platform, observability vendor hoặc kênh phát hành; thay đổi status sprint plan hay quyết định của T1–T5/T8–T19.

**Non-claims:**

- Không có backup/restore, rollout/rollback, retention/prune, telemetry hay pilot nào được chạy trong Sprint 7. Mọi bài luyện ở §4–§5 là **tiêu chí và thứ tự sẽ kiểm**, không phải kết quả.
- Không có SLA, SLO, RPO, RTO, uptime, on-call roster, thời hạn lưu hay ngưỡng dung lượng nào được đặt.
- Không có quyền deploy, rollback, publish, prune hay thay đổi dữ liệu production nào được cấp bởi tài liệu này.
- Không chọn workflow platform, broker, message bus hay dịch vụ orchestration. Approval/pending tiếp tục là bản ghi bền trong DB do host vận hành; nếu host dùng hệ thống sẵn có của mình, đó là tích hợp phía host, không phải dependency mới của framework.
- Không đánh PASS cho runtime, production, release hay vận hành; T6 chỉ là hợp đồng trách nhiệm và phương án luyện.

## 2. Ranh giới trách nhiệm framework/host

### 2.1 Bảng trách nhiệm theo concern

| Concern | Framework sở hữu (đề xuất) | Host sở hữu | Author sở hữu | Bằng chứng / sprint |
| --- | --- | --- | --- | --- |
| Process và vòng đời runtime | Thư viện Python nhúng, không server/daemon/control plane; gọi `load`/`link`/`snapshot`/`query`/`invoke`/`approve`/`resume` trong process của host | Chạy process, restart, scale, chọn OS/Python, quản lý worker và lịch chạy relay | Chạy thử trên môi trường phát triển | Static: package không có entry point dịch vụ; Local: test gọi hàm in-process |
| Definition and artifact | Load/Link/Snapshot pins exact revision and module digest; missing/wrong digest/closure fails closed | Keep the exact trusted artifact and dependency closure required by each pending workflow until no longer needed; automatic retention wiring is not established | Write declarations/handlers and exports | Existing manifest is Local; exact pending dependency pinning/retention is a design requirement, not new runtime proof |
| Dữ liệu và transaction | Hợp đồng transaction, guard, `StalePlan`, phân loại commit mơ hồ thành `UNKNOWN`; không tự rollback dữ liệu đã commit | DB/provider, DDL, connection/credential, backup/restore, dung lượng, quyền DB | Không sở hữu DB | Local SQLite: [ports](../../../src/codology/ports.py), [adapter](../../../src/codology/adapters/sqlite/provider.py); backend khác S8 |
| Identity và policy | Kiểm `Principal`/`ReadGrant`/authority mà host truyền tại query/invoke/callback; fail closed khi authority unavailable | Xác thực người dùng, cấp/thu grant, chọn IAM/OPA, freshness/revocation, cấu hình role DB | Khai báo permission/approval rule | Local: host-coded principal; IAM thật S8 (T3-D1) |
| Execution và ledger | Ghi ledger trong cùng transaction với business write/outbox; trả result đã lưu khi replay; `reconcile` đọc ledger theo authority | Giữ DB, backup ledger, retention/prune, quyền đọc execution, xử lý sự cố DB | Không sở hữu ledger | Local: [ledger](../../../src/codology/ledger.py), [engine](../../../src/codology/engine.py); retention chưa có |
| Pending/approval | Persist `AWAITING_APPROVAL` + pinned manifest + material intent; kiểm callback live; không giữ transaction/lock khi chờ | Vận hành hàng đợi duyệt, thông báo, escalation, UI/approver roster, hạn duyệt và người chịu trách nhiệm | Khai báo approval predicate, role, self-approval | Local: [waiting](../../../src/codology/waiting.py), [resume](../../../src/codology/resume.py), [decision](../../../src/codology/decision.py) |
| Effect | Ghi typed outbox intent cùng transaction; dedup id ổn định; phân loại delivery transient/permanent; đọc effect state qua quyền riêng | Chạy relay theo lịch, retry/redrive, đích ngoài, dead-letter, giám sát tồn đọng | Khai báo effect/payload/dedup key | Local: [outbox](../../../src/codology/outbox.py), [relay](../../../src/codology/relay.py); broker/đích ngoài S11 |
| Audit và decision | Schema/record cho execution, decision, attempt, effect; ghi attempt bị deny tách khỏi transition | Phân loại dữ liệu, redaction, lưu trữ, access, retention, export, legal hold | Không sở hữu kho audit | Local: decision/attempt records; redaction **chưa có** (T3-D4) |
| Observability | Không phát telemetry, metric, trace hay log chuẩn; chỉ trả envelope và record | Thu log/metric/trace, dashboard, alert, correlation ID, on-call | Ghi log nghiệp vụ có kiểm soát | **Chưa chứng minh**; không có exporter trong `src/codology` |
| Rollout/rollback | Pin manifest để execution cũ chạy đúng revision; không có lệnh deploy/migrate/rollback | Quyết định deploy, thứ tự, change approval, rollback, communication, migration dữ liệu | Chuẩn bị migration note cho contract của mình | Local: pinned replay; rollout **chưa chứng minh** (T19 §4.4) |
| Backup/restore | Không có API backup/restore; chỉ định nghĩa record nào phải đi cùng transaction nào | Chọn công cụ, lịch, nơi lưu, kiểm restore, quyết định mất dữ liệu và reconcile hậu restore | Không sở hữu backup | **Chưa chứng minh**; chỉ có schema/record Local |
| Capacity và giới hạn | Không áp quota, timeout handler, rate limit hay giới hạn bộ nhớ; chỉ có timeout kết nối adapter và page limit của query | Đặt giới hạn process, connection pool, dung lượng, cửa sổ backup, batch relay, cách ly handler | Viết handler không chặn/không I/O tùy ý là trách nhiệm author | Static: không có quota trong engine; T3-D3 |
| Secrets | Không đọc env/secret store, không lưu credential trong repo/record | Secret manager, xoay khóa, role read-only, che log, quyền truy cập backup | Không hardcode secret | Static: không có truy cập env/credential trong `src/codology` (T3-D7) |
| Workflow/orchestration | Không có workflow engine, scheduler, hàng đợi hay retry daemon | Dùng hệ thống hiện có của host nếu cần; tự chịu tích hợp và vận hành | Không bắt buộc | **Không chọn platform**; quyết định owner T6-D9 |
| Incident/support | Mã lỗi ổn định và envelope để điều tra; không có kênh hỗ trợ, on-call hay cam kết phản hồi | Severity, escalation, communication, postmortem, support boundary | Phối hợp điều tra lỗi handler | **Chưa chứng minh**; T6-D7 |

### 2.2 Framework không làm gì

Các mục sau là **non-responsibility có chủ đích**, không phải thiếu sót cần che:

- Không chạy nền, không mở cổng, không có server hay control plane; không tự khởi động lại sau crash.
- Không có scheduler, worker, hàng đợi, retry loop hay cron cho relay/approval/effect.
- Không có lệnh deploy, migrate, rollback, prune, backup hay restore; không có CLI vận hành.
- Không có telemetry exporter, dashboard, alert, log sink hay trace propagation chuẩn.
- Không tự xác thực người dùng, không truy vấn IAM/PKI, không tự refresh/thu hồi grant.
- Không cô lập handler: handler là mã Python đáng tin chạy cùng process; `ctx` không phải sandbox.
- Không bảo đảm exactly-once cho effect, không gửi effect, không giữ transaction khi chờ duyệt.
- Không chọn hay vận hành workflow platform, broker, message bus, observability vendor hay kênh phát hành.

### 2.3 Vai và quyền quyết định

| Vai | Chịu trách nhiệm chính | Không được tự quyết |
| --- | --- | --- |
| Host operations owner | Vận hành process, backup/restore, rollout/rollback, retention/prune, observability, incident | Đổi semantics framework, tự đánh PASS runtime hay cấp quyền deploy cho người khác |
| Database/provider operator | DB, transaction thật, backup vật lý, phục hồi, kiểm toàn vẹn, capacity | Sửa record ledger/outbox/audit để "làm xanh" trạng thái |
| Approval authority / approver | Duyệt/từ chối theo role/scope; escalation nghiệp vụ | Tự duyệt khi policy cấm, tự đổi material intent |
| Relay/effect operator | Chạy relay, retry, redrive, dead-letter, đối soát receiver | Đánh dấu execution `FAILED` vì effect lỗi; gửi lại nghiệp vụ |
| Incident commander | Severity, phạm vi ảnh hưởng, communication, quyết định dừng rollout/khôi phục | Bỏ qua audit/retention hay tự ý xóa bằng chứng |
| Consumer owner | Gọi `reconcile`, hiển thị pending/effect, không sinh key mới khi chưa rõ | Suy `UNKNOWN` thành `FAILED`/`COMMITTED`, retry mù |
| Author | Định nghĩa contract/handler, migration note, test miền | Vận hành DB/deploy, tự sửa record vận hành |
| Framework maintainer | Semantics, fail-closed contract, record schema, tài liệu giới hạn | Nhận quyền deploy/retention/pilot thay owner |

## 3. Pending, `UNKNOWN` và effect failure

### 3.1 Pending — `AWAITING_APPROVAL`

**Quan sát được (Local/Static):**

| Hành vi | Bằng chứng | Điều không được suy ra |
| --- | --- | --- |
| Invoke có approval ghi một ledger row `AWAITING_APPROVAL` cùng pinned manifest, canonical input, material intent và approval cần thiết | [engine.py:475-527](../../../src/codology/engine.py#L475-L527), [waiting.py:615-647](../../../src/codology/waiting.py#L615-L647), [test_waiting.py:381-405](../../../tests/test_waiting.py#L381-L405) | Có worker/scheduler đang chờ hay gửi thông báo |
| Chờ duyệt **không giữ transaction, session hay lock**; đơn chờ nằm trong DB | [waiting.py:1-15](../../../src/codology/waiting.py#L1-L15) | Process chết làm mất pending; hay pending tự hết hạn theo SLA |
| Hạn duyệt có cơ chế mặc định 24 giờ, host có thể truyền `approval_expires_at` | [waiting.py:52](../../../src/codology/waiting.py#L52), [waiting.py:302-315](../../../src/codology/waiting.py#L302-L315) | 24 giờ là SLA, cam kết hỗ trợ hay thời hạn lưu |
| Callback hợp lệ resume trên manifest đã ghim, resolve root/children/effect theo đúng revision, kiểm authority live | [resume.py:712-767](../../../src/codology/resume.py#L712-L767) | Authority cũ trong backup còn hiệu lực |
| Callback bị deny/expired/revoked giữ execution `AWAITING_APPROVAL`, chỉ ghi audit attempt | [decision.py:390-467](../../../src/codology/decision.py#L390-L467), [test_resume.py:62-91](../../../tests/test_resume.py#L62-L91) | Execution bị từ chối hoặc tự hủy |
| Replay cùng `request_key` + intent trả lại đúng execution đang chờ, không tạo execution mới | [engine.py:426-461](../../../src/codology/engine.py#L426-L461), [test_waiting.py:399-425](../../../tests/test_waiting.py#L399-L425) | Poll/replay đẩy nhanh duyệt hay tạo pending thứ hai |
| **Chưa có API để requester hủy/rút**; approver có `reject` kết thúc `REJECTED`, nhưng đó không phải cancel của requester | Không thấy `cancel`/`withdraw` trong source; [decision.py:567-581](../../../src/codology/decision.py#L567-L581) | Host được tự xóa row hay tự đánh `REJECTED` thay authority |

**Ai xử lý:**

| Tình huống | Framework | Host / approval authority | Requester/consumer | Cấm |
| --- | --- | --- | --- | --- |
| Pending bình thường | Giữ record bền, trả lại khi replay, kiểm callback live | Đưa approval tới đúng approver; hiển thị material intent; escalation theo quy trình host | Hiển thị "đang chờ", không tạo key mới | Giữ transaction mở, poll tạo execution mới |
| Approver không phản hồi | Không tự nhắc, không tự duyệt, không tự hủy | Quyết định escalation/ủy quyền theo policy host; gia hạn bằng approval mới nếu được phép | Báo cho nghiệp vụ; không tự duyệt | Tự nâng quyền, tự sửa approval record |
| Process restart/deploy | Pending vẫn trong DB; resume đọc pinned manifest | Bảo đảm artifact pinned còn; không xóa ledger khi đang chờ | Replay cùng key để xem trạng thái | Xóa DB/ledger vì "pending cũ" |
| Approval hết hạn/bị thu hồi | Trả `AWAITING_APPROVAL`; audit giữ lý do | Xin approval mới, kiểm policy hiện hành | Xin duyệt lại | Dùng fingerprint cũ để commit |
| Artifact pinned thiếu/sai digest | Fail closed trước handler (`MissingArtifact`/`DigestMismatch`/`ClosureMismatch`) | Giữ artifact cũ, phục hồi từ kho bất biến, điều tra | Báo lỗi vận hành, không đổi sang bản mới | Fallback sang default/latest |
| DB không mở được | `UNKNOWN`/`TransactionUnavailable` ở attempt, không tuyên bố pending | Khôi phục DB, kiểm backup, điều tra | Reconcile sau khi DB trở lại | Kết luận đã commit/đã hủy khi chưa có record |
| Pending tồn đọng quá lâu | Không có ngưỡng, không tự xử lý | Host đo tuổi pending, phân loại nguyên nhân, quyết định escalation theo quyết định owner | Theo dõi, không retry mù | Đặt SLA trong tài liệu này hoặc tự prune pending |

**Điểm bàn giao:** pending thuộc **approval authority của host**, không thuộc framework và không thuộc author. Framework chỉ giữ trạng thái và kiểm tra authority tại callback; host sở hữu hàng đợi, thông báo, escalation và quyết định gia hạn/hủy theo policy chưa được duyệt (T6-D7). Không có workflow platform nào được yêu cầu cho việc này.

### 3.2 `UNKNOWN`

**Quan sát được:**

| Hành vi | Bằng chứng | Điều không được suy ra |
| --- | --- | --- |
| Commit không báo kết quả xác định → `UNKNOWN`, không tự coi là rollback | [adapter.py:389-398](../../../src/codology/adapters/sqlite/provider.py#L389-L398), [ports.py:109-127](../../../src/codology/ports.py#L109-L127), [engine.py:597-601](../../../src/codology/engine.py#L597-L601) | Dữ liệu chưa ghi hoặc đã ghi; cần kiểm tra |
| `UNKNOWN` là trạng thái hiểu biết của caller, không phải `ExecutionRecord.status` | [results.py:30-34](../../../src/codology/results.py#L30-L34), [consumer contract §3.1](consumer-contract.md) | Execution `FAILED` hay không có execution |
| `reconcile` chỉ đọc ledger và yêu cầu quyền `execution.read`; không tìm thấy record thì vẫn `UNKNOWN` | [results.py:208-224](../../../src/codology/results.py#L208-L224), [resume.py:768-778](../../../src/codology/resume.py#L768-L778) | Framework đã truy vấn DB/provider để xác định commit |
| Replay cùng key + intent trả result đã lưu; khác intent bị `KEY_MISUSE` | [engine.py:426-461](../../../src/codology/engine.py#L426-L461) | Có thể đổi payload rồi dùng lại key |
| Test hiện có mô phỏng commit mơ hồ và trả `UNKNOWN` | [test_outbox.py:433](../../../tests/test_outbox.py#L433), [test_decision.py:633](../../../tests/test_decision.py#L633), [test_waiting.py:506](../../../tests/test_waiting.py#L506) | Có drill trên provider thật hay crash thật |

**Ai xử lý:**

| Bước | Chủ trì | Hành động bắt buộc | Bằng chứng cần lưu | Cấm |
| --- | --- | --- | --- | --- |
| 1. Nhận `UNKNOWN` | Consumer/automation sở hữu request | Dừng retry; gọi `reconcile` với cùng principal/action/request_key | Envelope, request key, thời điểm, principal | Sinh key mới, đổi payload, retry mù |
| 2. `reconcile` có record | Consumer owner | Dùng result đã lưu; đọc `deduplicated`/`effects` | Result + ledger reference | Chạy lại handler để "xác nhận" |
| 3. `reconcile` không có record | Consumer owner + DB operator | Kiểm DB/provider bằng kênh vận hành của host; xác định giao dịch có tồn tại không | Query/transaction log, ảnh chụp DB, phạm vi thời gian | Suy "không có record" = "chưa ghi" khi DB/provider chưa kiểm |
| 4. Provider/DB không truy cập được | DB operator / incident commander | Khôi phục kết nối; giữ request key; khoanh vùng ảnh hưởng | Sự cố, thời gian, phạm vi tenant/action | Đánh dấu `FAILED` để đóng sự cố |
| 5. Xác định đã commit | Consumer owner | Trả result/ledger; đối soát effect; không chạy lại nghiệp vụ | Record + đối soát | Tạo execution thứ hai |
| 6. Xác định chưa commit | Consumer owner | Chỉ retry khi có bằng chứng; giữ key nếu intent không đổi; đổi key nếu intent đổi | Bằng chứng + quyết định | Retry khi chưa xác định |
| 7. Không xác định được | Incident commander + owner | Ghi finding, giữ trạng thái `UNKNOWN`, quyết định containment theo quy trình host | Sự cố, quyết định, người duyệt | Tự đóng sự cố bằng suy đoán |

`UNKNOWN` không có ngưỡng thời gian trong tài liệu này. Ai theo dõi, trong bao lâu và khi nào leo thang là **quyết định owner T6-D7**; framework không có scheduler hay cảnh báo.

### 3.3 Effect failure

**Quan sát được:**

| Hành vi | Bằng chứng | Điều không được suy ra |
| --- | --- | --- |
| Effect state tách khỏi execution: `PENDING` → `PENDING_RETRY`/`DELIVERED`/`FAILED` | [relay.py:18-25](../../../src/codology/relay.py#L18-L25), [profile §3.2](product-scope-profile.md) | Effect lỗi làm execution `FAILED` |
| Outbox intent ghi cùng transaction với business write/ledger; dedup id ổn định theo execution + effect | [outbox.py:69-96](../../../src/codology/outbox.py#L69-L96), [engine.py:540-565](../../../src/codology/engine.py#L540-L565) | Đã gửi thông báo khi mới commit |
| Relay chỉ đọc row đã commit; transient → `PENDING_RETRY`, permanent → `FAILED`; mỗi lần ghi trạng thái một lần | [relay.py:153-190](../../../src/codology/relay.py#L153-L190), [relay_adapter.py:165-245](../../../src/codology/adapters/sqlite/relay.py#L165-L245) | Relay tự chạy, tự retry hay tự redrive |
| Relay mặc định nhận tối đa 20 row mỗi lần gọi; đây là tham số gọi, không phải worker | [relay.py:130-137](../../../src/codology/relay.py#L130-L137) | Có scheduler đằng sau |
| Receiver local ghi notification + dedup receipt trong một transaction; ack mất chỉ gây replay receipt | [relay_adapter.py:1-7](../../../src/codology/adapters/sqlite/relay.py#L1-L7) | Exactly-once hay dedup xuyên hệ thống |
| Đọc effect cần permission `effect.read`, tách khỏi quyền đọc execution | [relay.py:192-206](../../../src/codology/relay.py#L192-L206) | Mọi consumer đọc được effect |

**Ai xử lý:**

| Tình huống | Framework | Relay/effect operator (host) | Consumer/domain owner | Cấm |
| --- | --- | --- | --- | --- |
| `PENDING` | Giữ intent bền, không gửi | Chạy relay theo lịch host; kiểm receiver | Hiển thị đang chờ | Gọi lại action để "gửi lại" |
| `PENDING_RETRY` | Phân loại transient, giữ dedup id | Quyết định backoff/số lần/redrive; đối soát receiver | Không tạo giao dịch mới | Đổi dedup id, gửi không idempotent |
| `FAILED` | Giữ trạng thái; không đổi execution | Điều tra, dead-letter/hộp thư lỗi, quyết định redrive hay đóng | Quyết định compensation/bù nghiệp vụ | "Un-commit" action hoặc sửa execution thành `FAILED` |
| Relay không chạy | Không tự khởi động; không cảnh báo | Giám sát tồn đọng, chạy relay, kiểm backlog | Báo trạng thái | Coi `PENDING` là đã gửi |
| Receiver mất dedup store | Không biết; không tự bù | Đối soát notification, quyết định chấp nhận duplicate hay phục hồi | Xử lý duplicate theo nghiệp vụ | Tuyên bố exactly-once sau restore |
| Outbox row thiếu | Không có intent thì không gửi | Kiểm transaction/ledger; không tự tạo row | Không giả định đã gửi | Chèn outbox tay để "đủ" |
| Đích ngoài (F07 D) | Chưa hỗ trợ trong P0; chỉ outbox + relay local | Chọn đích, idempotency, dead-letter, retention, redrive | Chịu trách nhiệm nghiệp vụ tại đích | Thêm broker/đích mà chưa có quyết định owner |
| Effect lỗi lặp lại | Trả cùng status, không suy luận | Mở incident, giữ bằng chứng, quyết định dừng gửi | Bù nghiệp vụ nếu cần | Xóa effect row để "sạch" |

**Điểm bàn giao:** effect thuộc **host relay/effect operator**, không thuộc framework và không thuộc engine. Framework chỉ bảo đảm intent nằm cùng commit và trạng thái được ghi tách biệt; host sở hữu lịch chạy, retry, đích, dead-letter và quyết định compensation. Đích ngoài và bảo đảm delivery là quyết định owner T6-D8, chưa thuộc P0.

### 3.4 Bàn giao giữa các vai

- **Pending → escalation:** approval authority giữ trách nhiệm nghiệp vụ; host operations giữ trách nhiệm hạ tầng và thông báo. Không có workflow platform nào được cài giữa hai vai.
- **`UNKNOWN` → incident:** consumer owner giữ trách nhiệm xác định kết quả; incident commander chỉ tiếp nhận khi vượt quá khả năng/ thời hạn do owner đặt. Framework không có cơ chế tự chuyển.
- **Effect failure → incident:** relay operator giữ trách nhiệm gửi/đối soát; domain owner giữ trách nhiệm bù nghiệp vụ. Không được đổi trạng thái execution để "khép" sự cố.
- **Artifact/DB failure → incident:** host operations giữ trách nhiệm phục hồi; author chỉ cung cấp migration note và xác nhận revision. Không ai được deploy bản mới thay bản ghim cho pending.

## 4. Luyện backup/restore

### 4.1 Đơn vị dữ liệu phải phục hồi

| Đơn vị | Nơi lưu hiện tại | Framework bảo đảm | Nếu thiếu/sai | Chủ sở hữu |
| --- | --- | --- | --- | --- |
| Business rows | DB của host | Ghi cùng transaction với ledger/outbox khi `COMMITTED` | Kết quả nghiệp vụ không khớp ledger/audit | Host/DB operator |
| `request_ledger` (gồm `AWAITING_APPROVAL`) | DB, bảng/tenant/principal/action/key | Ghi cùng transaction; replay/reconcile đọc theo scope | Mất idempotency, mất pending, replay có thể tạo execution mới | Host/DB operator |
| `approval_decisions` | DB | Ghi trong decision unit cùng audit attempt | Mất callback key, mất bằng chứng duyệt | Host/DB operator |
| `approval_audit` / `approval_resume_outcomes` | DB | Ghi attempt/outcome tách transition | Không giải thích được deny/replay | Host/DB operator |
| `outbox` + `effect_delivery` | DB | Intent cùng transaction; state ghi sau commit | Mất intent → không gửi; mất state → gửi lặp/không biết | Host relay operator |
| Receiver dedup (`notification_inbox`/`local_notifications` hoặc hệ ngoài) | DB local/hệ nhận | Local receiver ghi receipt cùng notification | Duplicate notification sau restore | Host/đích nhận |
| Artifact bytes + `PinnedManifest` | Host artifact store + DB record | Preserve exact trusted artifact/dependency closure for pending resolution; fail closed when missing | Pending/ref cannot resume; never fall back to a default | Host/author |
| `ResourceBinding`/cấu hình provider/capability | Cấu hình/code host | Không phải contract public; thay đổi là deployment | Mapping sai → fail closed, không sai âm thầm | Host |
| Policy/identity/authority | IAM/Policy provider của host | Chỉ kiểm giá trị nhận được; không lưu nguồn | Backup cũ không khôi phục quyền; resume phải kiểm live | Host/IAM owner |
| Secrets/DSN/credential | Secret manager host | Không đọc/lưu | Không mở được DB/relay/artifact | Host security owner |
| Log/telemetry/audit export | Hệ observability host | Không phát chuẩn | Không điều tra được sự cố | Host operations |

### 4.2 Ràng buộc nhất quán và rủi ro

- **Một snapshot DB phải chứa business + ledger + outbox + decision/audit + effect state.** Business, ledger và outbox cùng một transaction; decision/audit ở unit riêng; effect state ghi sau commit. Không được backup/restore từng bảng rời rồi coi là nhất quán.
- **Artifact is outside the DB.** Restore does not restore artifact storage. The host must retain the exact trusted artifact and dependency closure for each pending workflow until that workflow no longer needs them; if unavailable, resume fails closed, never using a default. No fixed retention duration is selected, and this is a design obligation rather than proven automatic channel/ledger integration.
- **Restore lùi thời gian có thể làm sống lại ledger/outbox đã xử lý.** Effect đã gửi trước đó có thể bị gửi lại sau restore. Receiver dedup chỉ chặn nếu store nhận được restore nhất quán hoặc còn receipt; nếu không, duplicate là rủi ro đã biết, không phải exactly-once.
- **Restore không khôi phục authority.** Grant/principal/approval authority đến từ host/IAM; backup cũ không làm quyền cũ có hiệu lực. Resume vẫn kiểm live; nếu authority unavailable thì fail closed.
- **Audit có thể chứa dữ liệu nhạy cảm.** Canonical input, material intent và before/after có thể chứa PII/tenant data. Backup/restore sang môi trường khác là thay đổi phạm vi truy cập, phải theo T6-D2.
- **Prune trước backup tạo lỗ hổng bằng chứng.** Nếu retention đã xóa ledger/decision nhưng audit còn hoặc ngược lại, restore không tái lập được chuỗi. Thứ tự prune và backup là quyết định owner T6-D1.
- **Không có bảo đảm backup hợp lệ.** Framework không kiểm tra file backup, không có checksum/restore verification. Host phải kiểm bằng kết nối độc lập và ghi bằng chứng.
- **Không có bảo đảm chịu mất dữ liệu.** RPO/RTO (nếu owner đặt) là quyết định vận hành, không suy từ transaction semantics.

**Thứ tự restore đề xuất (host quyết định, không phải lệnh framework):**

1. Dừng ghi/relay và chụp trạng thái hiện tại; không để pending/effect mới phát sinh trong lúc restore.
2. Xác nhận artifact/manifest cần cho pending/ref còn trong kho bất biến; nếu thiếu, dừng và xử lý như B3.
3. Restore DB từ **một** snapshot nhất quán; không ghép bảng từ các thời điểm khác nhau.
4. Nối lại authority/IAM live; không dùng grant/role cũ trong backup làm authority.
5. Kiểm state bằng kết nối độc lập: business, ledger, outbox/effect, decision/audit.
6. Chỉ mở relay sau khi đã đối soát receiver dedup và quyết định cách xử lý duplicate.
7. Replay/reconcile theo key đã biết; ghi bằng chứng; mở lại ghi khi host xác nhận.

### 4.3 Danh mục bài luyện B1–B9

Mỗi bài luyện chạy trên **bản sao DB/artifact trong `.tmp/ops/<run_id>/`**, không dùng dữ liệu thật, không ghi production. State được đọc bằng kết nối độc lập. Không bài nào được đánh PASS trong Sprint 7; cột "Kỳ vọng" là tiêu chí quan sát.

| ID | Tiền đề / thao tác | Kỳ vọng quan sát được | Dừng/abort nếu | Bằng chứng cần lưu |
| --- | --- | --- | --- | --- |
| **B1** | Backup toàn bộ DB sau một `COMMITTED` + một pending; restore vào DB scratch; chạy lại cùng `request_key` | Business/ledger/outbox/decision/audit khớp trước–sau; replay trả cùng result, không chạy handler; pending vẫn `AWAITING_APPROVAL`; effect state đúng | Count/digest lệch; replay tạo execution mới; pending biến mất | Snapshot trước/sau, hash DB, query độc lập, kết quả replay |
| **B2** | Backup trước khi relay chạy; sau đó để effect `DELIVERED`; restore bản cũ | Outbox về `PENDING`; receiver dedup chặn duplicate **nếu** receipt còn; nếu không, duplicate được ghi nhận, không tuyên bố exactly-once | Coi duplicate là "không xảy ra"; sửa outbox tay | Trạng thái outbox/effect/receiver trước–sau, số notification |
| **B3** | Restore DB nhưng kho artifact thiếu revision pinned / digest khác | Resume fail closed (`MissingArtifact`/`DigestMismatch`/`ClosureMismatch`) trước handler; pending giữ nguyên; không fallback default | Handler chạy bằng revision khác; pending bị đổi | Mã lỗi, manifest, trạng thái ledger |
| **B4** | Restore pending; thu hồi quyền requester/approver; thử resume; cấp lại | Lần đầu `DENIED`, ledger/pending không đổi; sau khi cấp lại, resume commit đúng một lần; audit giữ cả hai attempt | Resume commit khi quyền chưa cấp; pending mất | Decision/attempt record, ledger, state |
| **B5** | Tạo `UNKNOWN` (commit mơ hồ), backup/restore, chạy `reconcile` | Có ledger → trả result đã lưu; không có ledger → vẫn `UNKNOWN`; không tự `FAILED`/`COMMITTED`; không chạy lại handler | Kết luận commit/rollback khi chưa kiểm DB | Envelope, ledger lookup, DB transaction evidence |
| **B6** | Restore chỉ business rows, bỏ ledger/idempotency | Phát hiện mất khả năng replay; không được coi là "sạch"; host quyết định containment; không tự tái tạo ledger | Tự tạo ledger/result giả; coi là đã phục hồi | Báo cáo thiếu bảng, quyết định containment |
| **B7** | Restore DB nhưng mất receiver dedup store | Duplicate notification có thể xảy ra; ghi nhận và đối soát; không tuyên bố exactly-once | Ẩn duplicate; xóa notification để "sạch" | Danh sách duplicate, đối soát |
| **B8** | Prune ledger/decision theo policy giả định rồi backup/restore | Replay/audit thiếu record được phát hiện và ghi finding; không suy trạng thái nghiệp vụ từ thiếu record | Coi thiếu record = chưa xảy ra; sửa audit | Policy prune, danh sách record thiếu, finding |
| **B9** | Làm hỏng một payload ledger/outbox (JSON không hợp lệ) rồi replay/relay | `deserialize` trả `None`; replay bị `DENIED`/không xác minh; relay từ chối row; không chạy handler/gửi sai | Bỏ qua lỗi, chạy như bình thường | Payload lỗi, mã lỗi, state không đổi |

### 4.4 Mẫu ghi kết quả bài luyện

```yaml
drill_id: B1
profile: sqlite-file-backed / single-process        # một giá trị
env:
  python: <version>
  os_arch: <os-version-arch>
  sqlite: <version>
  repo_revision: <rev>
scope:
  tenant: <tenant>
  request_key: <key>
  execution_ids: [<id>]
backup:
  method: <host tool/command, relative path only>
  path: .tmp/ops/<run_id>/backup.db
  hash: <sha256>
restore:
  target: .tmp/ops/<run_id>/restored.db
  independent_connection: yes
observed:
  business_rows: <raw>
  ledger_rows: <raw>
  outbox_rows: <raw>
  decision_rows: <raw>
  audit_rows: <raw>
  replay: <result-code / deduplicated>
  pending: <AWAITING_APPROVAL or absent>
  effect: <status>
findings: []
decision_owner: <host operations owner>
```

Không có trường `approved_thresholds`; mọi ngưỡng thời gian/lưu trữ thuộc T6-D1/T6-D5. Kết quả chỉ có hiệu lực cho đúng profile/phiên bản đã ghi (Local); không suy sang backend/OS hay production.

### 4.5 Non-guarantees của backup/restore

- Không có API, lệnh hay lịch backup/restore trong framework; không có kiểm tra tính toàn vẹn của file backup.
- Không có point-in-time recovery, snapshot nhất quán xuyên DB/artifact/IAM, hay đối soát tự động sau restore.
- Không có RPO/RTO hay mức chịu mất dữ liệu; các mục này do owner quyết định (T6-D5).
- Không bảo đảm duplicate effect được chặn sau restore; at-least-once vẫn là hợp đồng hiện tại.
- Không bảo đảm quyền cũ còn hiệu lực sau restore; authority luôn được kiểm live.

## 5. Luyện rollout/rollback

### 5.1 Loại thay đổi và nghĩa vụ đi kèm

| Loại thay đổi | Framework bảo đảm | Host phải làm trước | Rollback nghĩa là | Nguồn |
| --- | --- | --- | --- | --- |
| Handler-only PATCH | Manifest/digest mới; execution cũ chạy pinned digest cũ nếu artifact còn | Giữ artifact cũ; chạy compat/fixture; ghi digest | Chuyển default về artifact cũ; pending vẫn pinned bản của nó | [schema evolution §4.4](schema-evolution.md#44-đường-migrate-và-rollback) |
| Additive MINOR (definition/property optional) | Consumer cũ giữ kết quả nếu lời gọi cũ không đổi | Kiểm default/backfill; chạy consumer cũ | Default cũ; không cần revert data nếu additive | T19 A1–A3 |
| Breaking MAJOR (type/nullability/unit/cardinality/visibility/key/export/identity) | Không che thay đổi; consumer cũ phải gặp lỗi rõ hoặc được migrate | Data audit, migration, reapproval cho pending nếu material đổi, deprecation note | Default cũ **không** làm dữ liệu/ref đã đổi nghĩa trở lại; cần migration ngược hoặc forward fix | T19 compat matrix |
| Mapping/DDL migration | Ref mang key logic; mapping không pin trong manifest | DDL, `ResourceBinding` mới, rollback point, kiểm state độc lập | Restore schema/data theo rollback point; nếu không, dừng | [logical-physical mapping §3](logical-physical-mapping.md#3-hợp-đồng-mapping-đề-xuất), T18/T19 |
| Backend/provider swap | Hai deployment độc lập, capability/session rõ; không 2PC | Dựng backend đối chứng, chạy fixture, kiểm read-only/split-session | Đổi cấu hình provider về cũ; không replay chéo backend | [adapter contrast §3](adapter-contrast.md#3-topology-và-ranh-giới-phiên-vật-lý) |
| Runtime/dependency upgrade | Không đổi semantics nếu gate A xanh | Chạy gate A, ghi Python/OS/lock; kiểm artifact | Cài lại runtime cũ; kiểm DB tương thích | [quality policy §3](quality-compatibility-policy.md#3-đề-xuất-phạm-vi-strict-và-ci) |
| Policy/identity change | Chỉ kiểm authority live; không lưu nguồn | Cập nhật IAM/policy, thử deny/revoke, kiểm pending resume | Khôi phục policy cũ; quyền đã thu hồi không tự trở lại nếu nguồn không đổi | T3-D1 |
| Effect target/relay change | Outbox/dedup contract không đổi | Kiểm idempotency receiver, hàng đợi, dead-letter | Dừng gửi, giữ outbox; không xóa intent | T6-D8 |

### 5.2 Thứ tự rollout đề xuất

Đây là **thứ tự đề xuất cho host**, không phải quyền hay lệnh của framework:

| Bước | Hành động | Kỳ vọng | Dừng nếu |
| --- | --- | --- | --- |
| P1 | Chụp baseline: revision, manifest/digest, DB snapshot đã kiểm restore, danh sách pending, artifact cũ | Có điểm quay lại và bằng chứng | Backup chưa kiểm; artifact cũ không còn |
| P2 | Phát hành artifact bất biến (A2) và giữ A1; không sửa A1 | Cả hai resolve được; digest đúng | A1 bị ghi đè/xóa |
| P3 | Deploy code có thể nạp A1+A2; chưa đổi default | Process khởi động; pending cũ vẫn resume A1 | Code chỉ nạp một revision hoặc cần migration chưa chạy |
| P4 | Chạy fixture/compat trên staging với consumer cũ + pending + authority live | Kết quả expected; không có regression | Có regression chưa phân loại |
| P5 | Chuyển default sang A2; restart theo quy trình host | New invoke dùng A2; pending giữ A1; ledger/outbox không đổi | Pending đổi revision; effect bị gửi lại |
| P6 | Quan sát theo metric/log do host chọn; so sánh lỗi/deny/unknown/pending/effect backlog | Không có bất thường chưa giải thích | Vượt ngưỡng do owner đặt (không đặt trong tài liệu này) |
| P7 | Sau khi hết pending/ref cũ theo policy, mới thu hẹp artifact cũ | Không còn tham chiếu pinned | Còn pending/audit cần A1 |

**Giới hạn hiện tại:** một load set/provider chỉ phục vụ một version mỗi identity (T19 `T10-D3`); expand–contract đồng thời chưa chạy được. Vì vậy P3 "nạp A1+A2" là **điều kiện cần kiểm**, không phải năng lực đã chứng minh. Nếu không nạp được cả hai, rollout phải có cửa sổ dừng hoặc chấp nhận pending fail closed; owner quyết định.

### 5.3 Pending, effect và dữ liệu khi rollback

| Đối tượng | Rollback default ảnh hưởng | Không được làm |
| --- | --- | --- |
| Execution đã `COMMITTED` | Không đổi; không "un-commit" | Sửa business row/ledger để quay lại |
| Pending tạo dưới A2 | Vẫn resume bằng A2 pinned; nếu A2 còn | Ép pending sang A1/default cũ |
| Pending tạo dưới A1 | Vẫn resume bằng A1; nếu A1 còn | Xóa pending vì "đã rollback" |
| Ref cũ | Vẫn trỏ definition version cũ; không tự nhảy | Retarget ref sang default mới |
| Effect đã gửi | Không thu hồi; duplicate có thể xảy ra nếu gửi lại | Coi rollback là thu hồi thông báo |
| Effect chưa gửi | Outbox còn intent; host quyết định tiếp tục hay dừng | Xóa outbox để "sạch" |
| Dữ liệu đã migrate | Rollback code không tự revert dữ liệu; cần migration ngược/forward fix | Chạy code cũ trên schema mới mà không kiểm |
| Audit/decision | Vẫn là bằng chứng của lần chạy trước | Xóa audit khi rollback |

### 5.4 Danh mục bài luyện R1–R7

| ID | Tiền đề / thao tác | Kỳ vọng quan sát được | Dừng/abort nếu |
| --- | --- | --- | --- |
| **R1** | Pending dưới A1; deploy A2 làm default; restart; resume pending | Pending resume đúng A1 + digest; new invoke dùng A2; ledger/outbox không đổi | Pending chạy A2 hoặc mất |
| **R2** | Additive MINOR; consumer cũ chạy trước/sau | Consumer cũ giữ kết quả; expected set không đổi; pending cũ vẫn A1 | Consumer cũ gãy do thay đổi không phân loại |
| **R3** | Breaking MAJOR; consumer cũ gặp thay đổi | Lỗi rõ/không tự thích nghi; migration note; rollback default chỉ đưa definition cũ, dữ liệu/ref đã đổi cần migration ngược/forward fix | Consumer cũ "đọc được" bằng cách đoán nghĩa mới; coi rollback default là revert dữ liệu |
| **R4** | Mapping/DDL migration + rollback point; kiểm state độc lập | Ref key logic không đổi; state đọc đúng; rollback schema/data khôi phục được | Không có rollback point; state lệch |
| **R5** | Backend/provider swap; chạy W2/W4 + read-only/split-session | Outcome tương đương trong vùng capability; fail closed trước handler | Cần 2PC; session không nhất quán |
| **R6** | Xóa/đổi artifact pinned khi rollback; resume pending | Fail closed trước handler; pending giữ nguyên; có tín hiệu vận hành | Fallback default/latest hoặc chạy handler khác |
| **R7** | Rollback default khi có pending A2 + effect đang `PENDING_RETRY` | Pending A2 vẫn A2; effect state không đổi; business không bị đánh `FAILED` | Effect bị gửi lại do rollback; execution bị đổi trạng thái |

### 5.5 Thẩm quyền, tiêu chí dừng và non-guarantees

- **Thẩm quyền:** deploy/rollback thuộc host operations owner và change control của host. Framework không có lệnh, không có quyền, không tự chạy. Tài liệu này không cấp quyền deploy/rollback/publish.
- **Tiêu chí dừng rollout (đề xuất):** backup chưa kiểm restore; artifact cũ không còn; pending/ledger/outbox không nhất quán; policy/authority unavailable; migration không có rollback point; effect backlog không kiểm soát; consumer cũ gãy không phân loại.
- **Tiêu chí dừng rollback:** rollback sẽ làm mất pending pinned; cần revert dữ liệu không có bản sao; schema mới không tương thích code cũ; authority không sẵn sàng. Khi đó incident commander + owner quyết định forward fix hay dừng dịch vụ; không tự xóa dữ liệu.
- **Non-guarantees:** không có canary/blue-green tự động, không có migration runner, không rollback dữ liệu đã commit/effect đã gửi, không bảo đảm zero-downtime, không có cửa sổ rollout mặc định, không có ngưỡng lỗi để tự động rollback.
- **Workflow platform:** không chọn platform nào. Nếu host dùng hệ thống có sẵn để điều phối approval/rollout, đó là tích hợp host; framework không phụ thuộc và không giả định API của nó. Quyết định T6-D9.

## 6. Quyết định owner cần chốt

Mọi dòng là **đề xuất chờ owner**; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trạng thái | Bằng chứng cần thu | Chặn |
| --- | --- | --- | --- | --- |
| **T6-D1** | Retention/prune cho ledger (kể cả pending), decision/audit/resume, outbox/effect, receiver dedup, payload, artifact, backup và log | Chưa đặt thời hạn. Đề xuất phân lớp R-A…R-I tại §6.1; framework không tự prune | Chính sách prune có thứ tự, owner ký; drill B1/B8 chứng minh không mất pending/không mất bằng chứng cần thiết | S11 retention, S10 artifact, S12 pilot |
| **T6-D2** | Dữ liệu audit/telemetry: phân loại, redaction, access, export, retention, ai đọc | Chưa có redaction; record hiện có thể chứa canonical input/material intent/before–after. Đề xuất phân loại + redaction trước khi ghi log/telemetry | Danh mục field/nhãn, mẫu record đã redaction, kiểm access, quyết định export | S11 audit/telemetry, pilot |
| **T6-D3** | Workload và giới hạn vận hành: process, concurrency, connection, DB growth, relay batch/cadence, handler runtime, backup window | P0 là single-process SQLite; framework không áp quota/timeout handler/rate limit. Đề xuất owner đặt giới hạn theo profile và đo trước khi thành gate | Số đo workload T5, cấu hình host, log tài nguyên, quyết định ngưỡng nếu có | S11, S12, T5-P5/P6 |
| **T6-D4** | Pilot: mục tiêu, phạm vi, owner, dữ liệu/người dùng, entry/exit, support boundary | Chưa mở pilot; khung tại §6.4. Đề xuất chỉ mở sau T1–T5 + T6 + S8–S10 evidence; T5-P7 là danh sách ownership/retention/log được chốt | Kế hoạch pilot, owner, môi trường, dữ liệu được phép, tiêu chí exit, báo cáo T5 có raw metric | S12, S13 |
| **T6-D5** | Backup/restore: ai làm, công cụ/nơi lưu, tần suất, kiểm restore, mức chịu mất dữ liệu, backup artifact/secret, lưu bằng chứng drill | Chưa có lịch/RPO/RTO. Đề xuất host operations owner chịu trách nhiệm và ký kết quả B1–B9 trên profile mục tiêu | Chính sách backup, log restore, drill B1–B9, quyết định data-loss tolerance | S11, S12, S13 |
| **T6-D6** | Rollout/rollback: ai deploy, change approval, cửa sổ, tiêu chí abort/rollback, communication, postmortem | Không cấp quyền deploy. Đề xuất host change control sở hữu; framework không có lệnh | Runbook deploy/rollback, drill R1–R7, danh sách người có quyền | S10/S11/S13 |
| **T6-D7** | Incident/on-call và escalation cho pending/`UNKNOWN`/effect failure; severity, kênh, thời hạn phản hồi, support boundary | Chưa có roster/SLA. Đề xuất vai tại §2.3; thời hạn do owner đặt | Roster, severity matrix, kênh leo thang, bài diễn tập sự cố | S11/S12, support |
| **T6-D8** | Đích effect ngoài (F07) nếu đưa vào profile: owner đích, idempotency, retry/redrive, dead-letter, retention đồng bộ | P0 chỉ outbox + relay local. Đề xuất giữ D cho đến khi có đích thật và owner vận hành | Hợp đồng đích, kiểm duplicate, retention receiver/outbox, drill effect | S11/S12 |
| **T6-D9** | Workflow platform/tích hợp điều phối: có dùng hệ thống host hay không, ranh giới dữ liệu/authority | **Không chọn platform trong T6.** Nếu cần, host tích hợp hệ thống sẵn có; không đổi contract/pending record | Quyết định owner, sơ đồ tích hợp, kiểm authority live | S12 pilot |

### 6.1 Phân lớp retention đề xuất (chưa đặt thời hạn)

| Lớp | Dữ liệu | Ràng buộc tối thiểu trước khi prune | Không được prune khi |
| --- | --- | --- | --- |
| R-A | Pending/`AWAITING_APPROVAL` | Chỉ sau khi terminal + cửa sổ đối soát do owner đặt | Còn resume/audit/approval mở |
| R-B | Ledger terminal/idempotency | Ít nhất bằng cửa sổ retry/replay + audit/compat do owner đặt | Còn `UNKNOWN`, tranh chấp, incident hoặc ref cần replay |
| R-C | Decision/audit/resume outcome | Theo nghĩa vụ audit/legal/incident của host | Có legal hold/incident |
| R-D | Outbox/effect state | Sau `DELIVERED`/`FAILED` + cửa sổ redrive/đối soát | Còn `PENDING`/`PENDING_RETRY` hoặc chưa đối soát |
| R-E | Receiver dedup | Ít nhất bằng cửa sổ retry/replay của outbox | Còn khả năng gửi lại cùng dedup id |
| R-F | Artifact/manifest | Ít nhất bằng vòng đời pending/ref/audit tham chiếu revision | Còn pending/ref/audit pin revision đó |
| R-G | Backup/migration log | Theo chính sách phục hồi/audit của host | Chưa kiểm restore gần nhất |
| R-H | `.tmp/eval`/`.tmp/ops` scratch | Xóa sau khi lưu bằng chứng cần thiết; không commit | Còn finding/assessment mở |
| R-I | Log/telemetry | Theo phân loại T6-D2 | Chứa dữ liệu chưa redaction hoặc đang điều tra |

Thứ tự prune đề xuất: xác định lớp → kiểm điều kiện "không được prune" → prune theo batch có audit → kiểm lại replay/audit/effect → ghi bằng chứng. Không có prune tự động trong `src/codology`; không có API xóa ledger/outbox/audit.

### 6.2 Khung dữ liệu audit/telemetry (đầu vào cho T6-D2)

Đây là **khung phân loại đề xuất**, chưa có nhãn hay chính sách redaction được duyệt. Record hiện tại có thể chứa các trường dưới đây; không trường nào được mặc định là an toàn để ghi log/telemetry.

| Nhóm dữ liệu | Ví dụ trong record hiện có | Rủi ro | Đề xuất xử lý | Trạng thái |
| --- | --- | --- | --- | --- |
| Danh tính và tenant | Principal, requester, approver, tenant, scope | Lộ ai làm gì; cross-tenant | Chỉ vai có need-to-know; tenant-scope mọi export | Chờ T6-D2 |
| Canonical input / material intent | Amount, currency, quote, object version, lý do | PII/giá trị nhạy cảm; thay đổi nghĩa duyệt | Lưu trong audit có access control; log/telemetry chỉ dùng bản rút gọn/đã redaction | Chờ T6-D2 |
| Before/after của business field | `changes`/`committed` | Lộ dữ liệu tài chính/cá nhân | Redaction theo field policy; không ghi raw vào telemetry | Chờ T6-D2 |
| Error/detail envelope | Mã lỗi, detail, correlation | Xác nhận tồn tại/tenant; lộ SQL/cột | Mã ổn định + detail chung; chi tiết nội bộ chỉ log an toàn | Chờ T6-D2 (nối T3-D6) |
| Effect payload | Payload typed, dedup id | Dữ liệu nhạy cảm gửi ngoài | Mã hóa/access; không log payload; receiver theo hợp đồng | Chờ T6-D2/T6-D8 |
| Metadata vận hành | request_key, execution_id, action/version, status, thời điểm, attempt | Ghép nối hành vi; ít nhạy cảm hơn nhưng vẫn tenant-scoped | Cho phép telemetry theo tenant; không lẫn tenant | Chờ T6-D2 |
| Secret/credential/DSN | Không được có trong record | Lộ toàn bộ DB/hệ thống | Cấm tuyệt đối; che log; quét trước khi export | Bắt buộc (T3-D7) |

Chính sách cần chốt: ai được đọc từng nhóm, redaction trước khi ghi hay trước khi export, thời hạn lưu, nơi lưu, có mã hóa không, có dùng telemetry bên ngoài không. Không có exporter hay redaction nào được cài trong Sprint 7.

### 6.3 Khung workload và giới hạn vận hành (đầu vào cho T6-D3)

| Chiều | Hiện trạng quan sát được | Đề xuất đo/chốt | Không được suy ra |
| --- | --- | --- | --- |
| Workload nghiệp vụ | [T5](evaluation-protocol.md#workload) định nghĩa W1–W7 trên Procurement/Finance/break-glass | Owner chọn tập W cho từng lớp local/conformance/pilot; giữ cùng seed/expected outcome | Có số đo hay baseline đã chạy |
| Process/concurrency | P0 một process, SQLite file-backed; không có multi-writer/failover | Đo số writer/process thực tế; owner quyết định có mở multi-process hay không | SQLite khóa file là đủ cho multi-writer |
| Kết nối/transaction | Adapter có timeout kết nối mặc định; `BEGIN IMMEDIATE`; không có pool | Đo connection/busy timeout, lock wait, rollback; owner đặt giới hạn | Có pool/queue tự động |
| Handler runtime | Không có timeout, quota CPU/RAM hay rate limit trong engine | Đo thời gian handler, bộ nhớ; cách ly/giới hạn ở host nếu cần | `ctx` là sandbox hay engine bảo vệ tài nguyên |
| Relay/effect | `deliver_committed` nhận batch tối đa 20 mỗi lần gọi; không scheduler | Đo backlog, tuổi `PENDING`, số attempt; host đặt cadence/batch | Relay tự chạy hay exactly-once |
| DB growth/retention | Ledger/outbox/audit/effect tăng theo execution; chưa có prune | Đo dung lượng theo tenant/action; nối T6-D1 | Có thể prune tùy ý mà không mất replay/audit |
| Backup window | Chưa có ca backup online; SQLite file copy khi đang ghi chưa chứng minh | Đo thời gian/kích thước backup, kiểm restore; host đặt cửa sổ | Backup nóng luôn nhất quán |
| Query/page | `QueryRequest.limit` giới hạn page; predicate hữu hạn | Đo page/count/scan; owner đặt giới hạn theo workload | Có aggregate/federation tùy ý |

Mọi giá trị cụ thể (số process, số connection, kích thước DB, tuổi pending, batch, cửa sổ backup, ngưỡng alert) là **quyết định owner**, không phải gate trong tài liệu này. Không có ngưỡng nào được dùng để đánh fail task khác.

### 6.4 Khung pilot (đầu vào cho T6-D4)

Pilot là **lần chạy trên hệ thống/hạ tầng thật của host với dữ liệu và người dùng được phép**, không phải production release và không phải bằng chứng release readiness. Khung dưới đây là điều kiện đề xuất; owner quyết định mở/đóng.

| Phần | Điều kiện đề xuất | Bằng chứng cần lưu | Không được suy ra |
| --- | --- | --- | --- |
| Entry — quyết định | T1-D1/D3/D5, T3-D1/D3, T4-D3, T5-D1/D5/P7 và T6-D1–D7 được owner chốt; profile/backend/policy rõ | Decision record + phạm vi | Đã duyệt release hay production |
| Entry — kỹ thuật | S8 conformance, S9 semantics đọc, S10 artifact/migration có evidence; backup/restore B1–B9 và rollback R1–R7 đã luyện trên profile mục tiêu | Snapshot/profile, drill record, finding | Drill Local chứng minh production |
| Entry — vận hành | Có owner vận hành, kênh incident, retention/prune, audit/telemetry, artifact store, quyền truy cập dữ liệu | Roster, policy, cấu hình | Có SLA hay on-call 24/7 |
| Phạm vi | Tập W1–W7 (hoặc tập con owner chọn) + consumer thật; dữ liệu/tenant được phép; không dùng dữ liệu ngoài phạm vi | Workload config + seed + expected outcome | Mở rộng scope ngầm |
| Exit | Invariant T5 được `observed`/`violated` có finding; không còn lỗi nghiêm trọng mở; backup/rollback/incident đã diễn tập; báo cáo có raw metric | Báo cáo pilot, findings, quyết định owner | Tự động chuyển sang release |
| Sau pilot | Owner quyết định tiếp tục, thu hẹp hay dừng; cập nhật roadmap/decision record | Quyết định + lý do | Worker tự đánh PASS hay mở rộng profile |

Pilot không được dùng để hợp thức hóa baseline đỏ, bỏ qua retention/audit hay biến `UNKNOWN`/effect failure thành "đã xử lý" khi chưa có bằng chứng. T5-P7 vẫn là danh sách ownership/retention/log cần chốt, không phải gate số.

## 7. Tự đối chiếu tiêu chí S7-T6

| Mệnh đề tiêu chí | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Ranh giới trách nhiệm framework/host | §1.1, §2.1–§2.3 | Đề xuất; có Static/Local cho phần đã có |
| Người xử lý pending | §3.1 (bảng ai xử lý + failure scenarios) | Đề xuất; pending semantics Local |
| Người xử lý `UNKNOWN` | §3.2 (7 bước + cấm) | Đề xuất; `UNKNOWN`/reconcile Local |
| Người xử lý effect failure | §3.3 (trạng thái + vai + cấm) | Đề xuất; effect state Local |
| Cách luyện backup/restore | §4.1–§4.5 (B1–B9, mẫu ghi, non-guarantees) | Đề xuất; **chưa chạy** |
| Cách luyện rollout/rollback | §5.1–§5.5 (R1–R7, thứ tự, abort) | Đề xuất; **chưa chạy** |
| Quyết định retention/prune | §6 T6-D1 + §6.1 | Chờ owner |
| Quyết định audit/telemetry | §6 T6-D2 | Chờ owner |
| Quyết định workload/giới hạn vận hành | §6 T6-D3 | Chờ owner |
| Quyết định pilot | §6 T6-D4 + §6.4 (nối T5-P7/T5-D8) | Chờ owner |
| Không đặt SLA | §1.1 nguyên tắc 3, §1.2, §3.1, §6 | Tuân thủ; không có số SLA/RPO/RTO |
| Không tự nhận quyền deploy | §2.2, §5.5, §6 T6-D6 | Tuân thủ |
| Không chọn workflow platform | §1.2, §2.2, §5.5, §6 T6-D9 | Tuân thủ |
| Tách observed / proposal / owner decision | §1.1, nhãn từng bảng, §7 | Tuân thủ |

## 8. Non-claims và giới hạn

- Không có backup/restore, rollout/rollback, retention/prune, telemetry hay pilot nào được chạy trong Sprint 7; mọi kết quả ở §4–§5 là tiêu chí.
- Không có runbook sẵn sàng production, không có on-call roster, không có kênh hỗ trợ, không có cam kết thời gian phản hồi hay uptime.
- Không có quyền deploy, rollback, publish, prune, migration hay thay đổi dữ liệu production.
- Không chọn workflow platform, broker, observability vendor hay kênh phát hành; không thêm dependency vận hành.
- Không thay đổi P0, không thêm capability M/O, không xóa mục tiêu F/C, không sửa status [sprint plan](../../sprint-plans/sprint-7.md), không sửa T1–T5/T8–T19 đã bàn giao.
- Không đánh PASS cho runtime, production, release hay vận hành; `UNKNOWN`/`AWAITING_APPROVAL`/effect state chỉ là hợp đồng đã có bằng chứng Local, không phải bảo đảm phục hồi.
- SQLite từ chối traversal `navigable` vẫn là hồi quy an toàn, không phải ca thành công; tài liệu này không thay đổi kết luận đó.

## 9. Liên kết

- [Sprint 7 — Hợp đồng sản phẩm và phương án kiểm chứng](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận sẵn sàng](../../product-readiness.md)
- [Product Scope Profile](product-scope-profile.md) · [Adapter Contrast](adapter-contrast.md) · [Trust Model](trust-model.md) · [Quality & Compatibility Policy](quality-compatibility-policy.md) · [Evaluation Protocol](evaluation-protocol.md)
- [Schema Evolution](schema-evolution.md) · [Logical-to-Physical Mapping](logical-physical-mapping.md) · [Consumer Contract](consumer-contract.md) · [Developer Contract](developer-contract.md)
- [System Architecture §16](../../official/04-system-architecture.md#sec-16) · [Governance and Security Model §40](../../official/07-governance-and-security-model.md#sec-40) · [Engine responsibilities §43](../../official/08-ontology-engine.md#sec-43)
- Source: [engine](../../../src/codology/engine.py) · [waiting](../../../src/codology/waiting.py) · [resume](../../../src/codology/resume.py) · [decision](../../../src/codology/decision.py) · [ledger](../../../src/codology/ledger.py) · [outbox](../../../src/codology/outbox.py) · [relay](../../../src/codology/relay.py) · [relay adapter](../../../src/codology/adapters/sqlite/relay.py) · [ports](../../../src/codology/ports.py) · [manifest](../../../src/codology/model/manifest.py)
- Tests: [test_waiting](../../../tests/test_waiting.py) · [test_resume](../../../tests/test_resume.py) · [test_decision](../../../tests/test_decision.py) · [test_outbox](../../../tests/test_outbox.py)
