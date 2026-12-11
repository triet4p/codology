# S40-T06-A1 · Thủ tục diễn tập phục hồi backup/restore (PREP ONLY — KHÔNG chạy live)

**Trạng thái:** Thủ tục chuẩn bị để review độc lập (cycle S40-T06-C1). Tài liệu này **không thực thi**, không tạo môi trường/dữ liệu thật, không tuyên bố profile nào được hỗ trợ và không ký readiness. Mọi bước live đều gắn nhãn `PREREQ-ENV-*`: chỉ được chạy khi môi trường diễn tập đã được duyệt theo OD-M6-03. Khi giữ route F cho lần chạy live, thứ tự là: PREREQ/approval hoàn tất trước live → worker chạy live lấy evidence và đóng băng evidence → review độc lập → bronze-task checkpoint riêng trên snapshot PASS sau review (checkpoint không đứng trước live và không thay checkpoint lượt live bằng checkpoint prep). Chưa đủ một PREREQ nào thì bước đó dừng ở trạng thái `BLOCKED` — không diễn giải là PASS.

- **Task / attempt / agent:** S40-T06 / S40-T06-A1 / `S40T06Recovery` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T06-C1, rồi worker commit + push sau PASS; freeze scope từ `ready_for_review`). Live giữ route F khi có môi trường duyệt: PREREQ/approval hoàn tất trước live → chạy live lấy evidence → review độc lập → bronze-task checkpoint riêng sau PASS trên snapshot đã đóng băng.
- **Base:** `39609c9587a408a90396ca85124f119e35c78914`
- **Criterion reference:** `docs/sprint-plans/sprint-40.md` T06 (backup/restore test trên môi trường được duyệt; proof data/authority/pin/reconcile sau reopen; không redrive mù; observer riêng; limits theo profile) + S40-T03 (candidate/provenance) + S40-T04 (profile lanes) + S38-T05 (reconcile qua restart/lỗi) + S38-T06 (rollback không restore) + OD-M6-03 (chưa chốt)
- **Runbook nền:** `docs/dev/recovery-runbook.md` (checklist lab cô lập — thủ tục này cụ thể hoá nó cho một lần diễn tập có kiểm chứng, không thay hướng dẫn DBA/operator của deployment thật)

## 0. Cổng môi trường (PREREQ-ENV) — điều kiện trước mọi bước live

Không bước nào ở §1–§9 được chạy cho tới khi toàn bộ PREREQ-ENV dưới đây đủ. Bảng chủ sở hữu ở cuối `docs/dev/recovery-runbook.md` hiện ghi "Chưa gán" cho mọi dòng: đó là trạng thái đúng tại thời điểm prep này, và là lý do lần chạy live chưa thể diễn ra.

| Mã | Điều kiện | Bằng chứng tối thiểu trước khi chạy |
| --- | --- | --- |
| PREREQ-ENV-01 | Môi trường diễn tập được duyệt: owner security và vận hành (OD-M6-03) duyệt threat profile, tiêu chí xử lý finding, recovery/retention và người nhận on-call cho đúng môi trường sẽ dùng | Quyết định ghi trong ticket đã duyệt: môi trường đích, profile, retention của backup/evidence trong diễn tập |
| PREREQ-ENV-02 | Profile được chọn nằm trong tập đã duyệt và có lane trên exact candidate theo S40-T04 (hiện chỉ các lane Windows/Python 3.13/SQLite có PASS local; PostgreSQL, ubuntu-remote, macOS, Python 3.12/3.14+, backend khác đều `BLOCKED`) | Hàng profile tương ứng trong mapping T04 không còn `BLOCKED` cho lane dự định chạy, hoặc một lane riêng trên exact candidate đã được tạo và review |
| PREREQ-ENV-03 | Vai trò được gán tên người/nhóm + người thay thế: incident lead, host/DB operator, framework operator, consumer owner, observer độc lập, security/credential owner (theo bảng ranh giới trong recovery-runbook) | Bảng owner đã điền, quyền tối thiểu đã kiểm; observer độc lập là người/kênh riêng với host operator thực thi restore |
| PREREQ-ENV-04 | Exact candidate được pin lại tại thời điểm chạy: revision, wheel digest, dependency closure và admission record dựng từ đúng revision đó theo lane S40-T03/S38-T01 (không kế thừa digest cũ một cách mù) | Manifest pin: revision + digest từng wheel + closure; cài non-editable ngoài checkout và child probe xác nhận origin trong `site-packages` |
| PREREQ-ENV-05 | Fixture tổng hợp, không dữ liệu thật: tenant/canary tổng hợp, request key/intent sinh cho diễn tập, credential lab sinh theo lần chạy và truyền qua env/kênh secret đã duyệt, retire ở teardown | Danh sách fixture + canary được ghi trước backup; không DSN/passphrase/token nào xuất hiện trong ticket/log/evidence |
| PREREQ-ENV-06 | Nếu owner chọn SLO/RPO/RTO thì phương pháp đo được duyệt trước (sprint-40: ngưỡng chỉ thành gate khi có phương pháp đo và phê duyệt). Thủ tục này không tự đặt ngưỡng số nào | Hoặc quyết định "không có ngưỡng số cho lần diễn tập này" được ghi, hoặc phương pháp đo đã duyệt kèm ngưỡng |

## 1. Entry: vai trò, fixture, observer riêng, pin candidate

1. `PREREQ-ENV-01` Incident lead tuyên bố phạm vi diễn tập trong ticket đã duyệt: run ID, thời điểm UTC, profile, target cô lập sẽ restore vào, điều kiện halt (§8) và điều kiện mở lại (§5). Chỉ ghi metadata không bí mật; không đính kèm DSN, credential/hash, raw payload hay dump.
2. `PREREQ-ENV-03` Các vai trò ở PREREQ-ENV-03 xác nhận quyền tối thiểu: host/DB operator có quyền dừng launcher/worker/relay và backup/restore **chỉ trên target lab cô lập**; observer chỉ read-only; framework operator chỉ gọi workflow đã hỗ trợ (`resume`/`reconcile`/preview/authorize), không có quyền SQL sửa bảng internal.
3. `PREREQ-ENV-04` Pin exact candidate: lấy revision đã chọn, build/admit theo lane S40-T03 (wheel hai lượt khớp digest, tamper bị từ chối trước khi tạo destination, closure `[host]` hoặc closure của profile đã duyệt), cài non-editable vào environment riêng ngoài checkout. Child probe chạy với interpreter cách ly (`-I`) từ cwd ngoài checkout xác nhận `codology.__file__` nằm trong `site-packages` của env đó và inventory đã cài khớp đúng tập wheel đã admit. Sai digest/origin/inventory → HALT-04 (§8).
4. `PREREQ-ENV-02` Dựng fixture trên target nguồn của lab: hàng nghiệp vụ + tenant canary, một execution ở trạng thái `AWAITING_APPROVAL` (pending, có pin, chưa ghi nghiệp vụ, chưa outbox) và — cho ca mất receipt ở §3 — một execution đã `COMMITTED` đúng một lần qua đường fast thông thường. Request key, intent fingerprint và pin của từng execution được ghi vào baseline (§2) trước mọi sự cố.
5. `PREREQ-ENV-03` Observer riêng được dựng **trước** backup và độc lập với đường ghi: kết nối read-only riêng (SQLite: `mode=ro` hoặc `PRAGMA query_only = ON`; PostgreSQL: endpoint/role reader+observer riêng tách khỏi writer), đọc trực tiếp bảng nghiệp vụ + `request_ledger` + approval/decisions/audit + outbox bằng raw SQL — mẫu `examples/conditional_approval/host_acceptance_observer.py:12-14` (`PRAGMA query_only = ON`, không qua object engine, không tin thông báo của phía ghi). Observer không nằm trên tiến trình/kết nối/credential của host operator thực thi restore.

## 2. Baseline và backup — không chụp file đang chạy bằng copy thô

1. `PREREQ-ENV-03` Dừng ghi theo thứ tự: dừng admission trước, sau đó consumer retry, host worker/launcher và relay; chờ worker hiện hành kết thúc hoặc được xác nhận đã dừng. Không kill tiến trình đang ở giữa giao dịch — nếu không tránh được thì trạng thái đó được ghi là `UNKNOWN` ngay từ đầu và xử lý theo §6, không xử lý như chưa xảy ra.
2. Observer chụp baseline B0 độc lập: toàn bộ bảng nghiệp vụ (kèm canary), ledger (request key, execution_id, action_version/pin, status), approvals/decisions/audit, outbox, schema marker/version và row counts. B0 là mốc đối chiếu của mọi proof ở §5.
3. `PREREQ-ENV-01` Tạo backup bằng cơ chế của profile, vào đường dẫn/backup domain do host chọn và nằm ngoài target đang phục vụ:
   - **SQLite file-backed:** dùng backup API (`sqlite3` `Connection.backup` / `sqlite3.backup()`) — điểm phục hồi của `codology.adapters.sqlite.schema_migration` cũng tạo bằng `sqlite3.backup()` trước DDL. **Cấm** `copy` thô một file SQLite đang có writer hoạt động. Copy file chỉ hợp lệ khi mọi writer đã dừng và đã xác nhận dừng (đúng mẫu diễn tập authority ở `docs/dev/host-operations.md` dòng 190: dừng launcher rồi mới copy bản cũ trở lại).
   - **PostgreSQL:** `pg_dump --snapshot` / `pg_restore` theo lab `artifacts/sprint-11/artifacts/postgres_restore.py`, kiểm tra major/version của tool khớp server; đây là lab evidence, không phải lệnh backup dịch vụ — cách chạy thật theo DBA của môi trường đã duyệt (`PREREQ-ENV-01`).
   - **Authority store và receiver store là backup domain riêng:** backup nghiệp vụ không tự bao gồm kho authority hay receiver store. Anchor phục hồi credential (`init-recovery`) nằm **ngoài** bản backup của kho authority theo thiết kế (`docs/dev/host-operations.md` dòng 188) — backup authority mà mang theo anchor thì mất khả năng phát hiện rollback.
4. Người thứ hai (observer hoặc DB operator thứ hai) xác minh backup: digest/inventory khớp manifest, backup mở đọc được bằng kết nối riêng, đủ các phần bắt buộc của profile (nghiệp vụ + framework state cần thiết + pin/manifest + authority/receiver nếu profile có). Thiếu một phần bắt buộc → HALT-03; "chỉ có một backup chưa từng được restore-test" cũng là HALT-03 (recovery-runbook §2).
5. `PREREQ-ENV-01` Restore thử backup vào target mới cô lập (DB/schema/file mới, credential mạng riêng, không nối service/dữ liệu thật) và đối chiếu bằng observer: bảng/schema/row counts, revisions, ledger/approval/outbox và canary khớp B0. Restore không bao giờ ghi đè lên nguồn đang chạy.

## 3. Kịch bản sự cố giả định (chỉ trên fixture lab)

Mỗi ca đều bắt đầu từ trạng thái đã baseline (§2) và kết thúc bằng proof ở §5. Ca nào không dựng được đúng biên đã chọn thì ghi `BLOCKED` đúng ca đó — không thay bằng ca khác rồi vẫn tuyên bố PASS.

1. `PREREQ-ENV-04` **Ca A — Restart/reopen bình thường** (trace S38-T05 ca 1): đóng session/launcher, mở lại bằng tiến trình/session mới trên target đã restore; resolve lại durable locator bằng exact revision và reauthorize dưới grants hiện hành; replay pending bằng đúng request key + intent gốc.
2. `PREREQ-ENV-04` **Ca B — Mất receipt sau commit** (trace S38-T05 ca 2): tại biên đã chọn (fast-invoke commit acknowledgement), commit thật xuống SQLite rồi làm mất acknowledgement một lần (seam `LostFastAckProvider` của acceptance vectors, dùng nguyên cơ chế có sẵn). Caller nhận `UNKNOWN` không kèm `execution_id`. Ca này chỉ claim đúng biên đó; biên resume lost-ack là cơ chế acceptance riêng, không lặp lại trong diễn tập này.
3. `PREREQ-ENV-04` **Ca C — Lỗi giữa invoke** (trace S38-T05 ca 3): fault injection tại seam ghi (write thứ hai của invoke fast-path raise) trong lúc đang ghi. Kỳ vọng: reply từ chối đồng nhất, toàn bộ snapshot observer bằng đúng B0 (write thứ nhất nằm trong cùng transaction cũng bị rollback — không mutation nửa vời), record theo request key cho `UNKNOWN`.
4. `PREREQ-ENV-03` **Ca D — Authority bị rollback** (trace `docs/dev/host-operations.md` dòng 190): sau khi backup authority ở §2, thực hiện `reset`/`disable` trên target lab rồi copy bản authority cũ trở lại target đã cô lập. Kỳ vọng: `check-restore` báo `epoch_below_floor`, đăng nhập qua `restore_guard` bị từ chối **trước** khi verify credential; chỉ sau `verify-restore` (câu `RESTORE`) account bị khoá lại mới bị xử lý tiếp, và `recover` bằng passphrase mới mở đúng account đó còn passphrase cũ vẫn fail.
5. `PREREQ-ENV-03` **Ca E — Backup làm outbox lùi sau receiver** (trace `src/codology/adapters/postgres/containment.py:1-16`): restore một backup chụp trước khi receiver commit một effect, khiến outbox trên bản restore quay về `PENDING` trong khi receiver store độc lập đã có thể đã giữ notification. Kỳ vọng: không suy delivery từ outbox `PENDING`; surface containment ghi quarantine bền cho từng effect bị rewind, relay claim loại hàng `QUARANTINED` nên không thể bị gửi lại; receiver operator kiểm store đích + receipt độc lập trước mọi quyết định; receipt khớp đúng stored intent thì mở hàng cho đường relay thường (receiver dedup trả receipt gốc, effect không lặp lại), còn thiếu/khác intent/không xác thực được thì giữ quarantine + escalation — **không redrive** (§6). Ca này thuộc profile PostgreSQL nên với candidate hiện tại nó `BLOCKED` (§7) cho tới khi có lane riêng được duyệt.
6. `PREREQ-ENV-02` **Ca F — Migration additive + rollback mặc định không restore** (trace S38-T06): trên bản sao/target lab, chạy preflight rồi apply migration additive nullable qua `schema_migration` (backup được tạo trước DDL, gate `require_binding_version` với marker mới xanh, marker cũ bị từ chối `schema_version_drift`); sau đó đổi default artifact về bản cũ cho **request mới** và chứng minh bản backup/rollback point **không** bị restore đè lên file đang sống (digest không đổi, marker vẫn ở version mới, không có reverse migration). Hai đổi lịch sử đại diện (đổi definition version, đổi codec) phải bị từ chối tại preflight (`definition_version_changed` / `codec_changed`) trước mọi DDL và không tạo rollback point nào.

## 4. Restore / reopen vào target cô lập

1. `PREREQ-ENV-01` Host dựng target đích mới hoàn toàn cô lập (mạng/credential/DB role riêng; app role, migration/provision role và observer role tách nhau). Không nối target đích với service hay dữ liệu thật ở bất kỳ bước nào.
2. `PREREQ-ENV-04` Cài đúng exact candidate đã pin ở §1 bước 3 vào environment riêng của target đích (non-editable, ngoài checkout); xác nhận lại digest/origin/closure và schema mapping/codec tương thích với marker trong bản restore (`require_binding_version`). Artifact/pin sai hoặc thiếu → HALT-04.
3. Resolution/preflight phải hoàn tất **trước** khi handler/relay/worker chạy trên target đích. Mọi refusal ở giai đoạn này giữ nguyên state (observer đối chiếu trước/sau) và không launch handler.
4. Chỉ sau khi proof §5 xanh cho từng ca tương ứng, incident lead mới duyệt mở lại từng phần: admission cho request mới trước, relay/worker sau cùng và chỉ khi receiver owner xác nhận dedup/receipt scope (ca E). Rollback default chỉ áp dụng cho request mới; pending tiếp tục chạy bằng pin cũ đã lưu (§5.3).

## 5. Proof sau reopen — bốn mặt dữ liệu / authority / pin / reconcile

Mỗi mặt dưới đây phải có quan sát độc lập (observer riêng hoặc API đã hỗ trợ), không lấy suy diễn từ thông báo của tiến trình vừa restore. Sai một mặt là HALT và giữ đóng toàn bộ phần liên quan.

### 5.1 Data

- `PREREQ-ENV-03` Observer so snapshot sau restore/reopen với B0: bảng nghiệp vụ, ledger, approvals/decisions/audit, outbox, schema marker và tenant canary khớp đúng kỳ vọng của từng ca (ca A/B/E: bằng B0 hoặc đúng trạng thái đã commit một lần; ca C trước retry: bằng đúng B0). Khác biệt tenant/canary hoặc thiếu bảng framework (ledger/audit) trong bản restore là HALT-02 — một restore business-only không đủ để mở engine.

### 5.2 Authority

- `PREREQ-ENV-03` Session mới reauthorize từ đầu: issuer/resolver/approver credential lab được cấp lại cho lần chạy, grants được đọc lại tại thời điểm dùng (không cache từ session trước khi restore). Ca D thêm: `check-restore` so kho authority đã restore với anchor nằm ngoài backup; account có epoch dưới floor hoặc "sống lại" dù floor ghi disabled bị khoá; đăng nhập bị từ chối trước verify credential khi guard báo stale; chỉ `verify-restore` rồi `recover` mới mở lại đúng account.
- `PREREQ-ENV-05` Credential lab của lần chạy cũ (trước restore) bị từ chối trên target đích; credential mới được xác minh bằng thao tác thật mà không xuất hiện trong log/evidence. Mẫu S38-T05: credential chỉ qua env theo lần chạy và mọi vòng đều kết thúc bằng teardown `removed`; thiếu credential env là `BLOCKED` (exit 2 theo exit contract của runner), không phải FAIL để "xử lý tiếp". Thu hồi credential cũ phải kiểm được bằng thao tác thật (recovery-runbook §6), không suy từ việc đã phát credential mới.

### 5.3 Pin

- `PREREQ-ENV-04` Pending mang pin chính xác cạnh execution (dạng bền `RevisionPin`: decode được, digest khớp bytes pin, đúng request key/execution). Resume kiểm digest pin → đối chiếu request key với ledger → `resolve()` → mới chạy handler trong environment của revision đã pin. Pin thiếu/sai/scope lệch/artifact thiếu → dừng trước handler, giữ nguyên `AWAITING_APPROVAL`, operator nhận mã riêng (`missing_pin`, `pin_digest_mismatch`, … theo `docs/dev/rollout-pending.md` §3), consumer chỉ nhận refusal chung.
- `PREREQ-ENV-04` Pin cũ sống qua default rollback và qua migration additive (ca F): resume/replay của pending dùng pin đã lưu, không đọc default mới, không tự downgrade hay retarget. Giới hạn phải ghi trong evidence: exact-resolve của durable locator chỉ claim khi trạng thái còn pending ở đúng revision quan sát (sau final commit, revision nghiệp vụ tăng nên exact-resolve stale theo thiết kế — như S38-T05 đã ghi); sau commit dùng resume + record reconcile, không claim exact-resolve.
- Pin artifact và schema version là hai trục riêng: marker schema (`data-vN`) không pin package/definition/policy và không thay thế resolution của artifact (`docs/dev/schema-migration.md` dòng 64–65). Proof pin artifact không suy ra proof schema và ngược lại.

### 5.4 Reconcile (không redrive mù)

- `PREREQ-ENV-04` Ca B: session mới gọi record-reconcile đúng một lần theo **request key gốc** → trạng thái `COMMITTED` đúng execution/pin một lần; replay lần hai: cùng execution, `deduplicated`, observer **không đổi** quanh lần hai và begin-delta bằng 0 **đo trên provider thực thi của đường record** (bài học R1 của S38-T05: không đo trên probe của đường invoke rồi suy cho đường record; lookup vẫn xảy ra là positive control).
- `PREREQ-ENV-04` Ca C: sau rollback sạch, retry bằng **cùng request key + intent gốc** (handle/session mới được phép, key/intent mới thì không): commit đúng một lần, ledger đúng một hàng.
- `PREREQ-ENV-04` Pending/approval: cùng key nhưng intent khác (fingerprint lệch) bị từ chối; approval cũ không tái dùng sau material intent change; thiếu quyền requester/approver khi resume trả `DENIED` không ghi.
- `PREREQ-ENV-03` `UNKNOWN` không tự kết luận: nếu API reconcile trả `UNKNOWN`/chưa đủ dữ liệu để kết luận thì giữ relay/admission đóng và chuyển ca đó sang escalate — không tự tái tạo ledger/audit/outbox, không mint ref/key mới để "làm mất" pending.

## 6. Redrive — ngoài phạm vi diễn tập này

1. Lần diễn tập này **không thực hiện redrive**. Redrive chỉ được phép qua API đã hỗ trợ (preview → authorize với actor/reason/audit, đúng intent đã commit, không live worker lease, receipt/retention đã xác minh độc lập) và cần phê duyệt riêng của incident lead + receiver owner; đó là bề mặt của rollout/redrive (S40-T07, route F), không phải của thủ tục phục hồi này.
2. Mọi tình huống cần redrive để "dọn" một ca (đặc biệt ca E khi receipt không xác thực được) đều là HALT-06: giữ nguyên trạng thái, quarantine, escalate. Không INSERT/DELETE receipt, không gửi trực tiếp từ CLI/script, không sửa tay ledger/approval/outbox/pin/audit ở bất kỳ bước nào.

## 7. Limits theo profile

"Profile" ở đây là profile đã có evidence theo ma trận S40-T01 và lane S40-T04, không phải tập được hứa. Lần chạy live chỉ được claim trong đúng một hàng dưới đây, với đúng cơ chế backup và đúng giới hạn đã ghi; không điền PASS của hàng này sang hàng khác.

| Profile | Cơ chế backup / restore trong thủ tục này | Observer | Trạng thái evidence hiện tại | Claim được / không được |
| --- | --- | --- | --- | --- |
| Windows · Python 3.13 · SQLite file-backed · closure `[host]` (P38-INT, lane WIN-REG/WIN-INSTALL-HOST của T04) | `sqlite3` backup API vào file đích mới; copy file chỉ khi writer đã dừng; restore vào file target mới cô lập | Kết nối SQLite read-only riêng (`query_only` / `mode=ro`), đọc raw ledger/approval/outbox/canary | Lane local PASS trên exact candidate `3cd2142…` (T04); cơ chế migrate/resume/reconcile có evidence S38-T05/T06 trên candidate đã pin của S38 | Được claim cho đúng candidate đã pin lại tại thời điểm chạy (PREREQ-ENV-04). Không suy sang remote, PostgreSQL hay OS khác |
| Linux `ubuntu-latest` (remote) | Chưa có cơ chế được chạy remote | — | `BLOCKED` (T04): workflow đã viết nhưng chưa có lần chạy remote nào được ghi | Không claim; chỉ hết BLOCKED bằng lần chạy remote thật trên exact candidate sau duyệt |
| PostgreSQL · extra `[postgres]` (`psycopg[binary]==3.3.9`) | `pg_dump --snapshot` / `pg_restore` vào DB scratch mới; tool major khớp server; ba endpoint writer/reader/observer riêng | Kết nối/role observer riêng read-only trên cùng server lab | `BLOCKED` (T04): không lane versioned, không wheel `psycopg` trong wheelhouse `[host]`; lab sprint-11 là evidence lịch sử, không kế thừa theo quy tắc exact-candidate | Không claim cho candidate hiện tại; lab cũ chỉ dùng làm mẫu cơ chế. Ca E (containment) thuộc nhóm này nên cũng `BLOCKED` cho tới khi có lane PostgreSQL riêng được duyệt |
| macOS · Python 3.12 · Python 3.14+ · backend khác | — | — | `BLOCKED`/`NOT EVALUATED` (T01/T04); `pyproject.toml` khai sàn `>=3.13` nên 3.12 nằm ngoài sàn đã khai | Không claim; mỗi ô cần lane riêng |
| Host authority SQLite cục bộ (mọi profile ở trên) | Backup kho authority là domain riêng; anchor nằm ngoài mọi bản backup; restore authority luôn đi kèm `check-restore` | `check-restore` so kho với anchor; session reauthorize đọc grants live mỗi operation | Diễn tập file-level đã chạy (`docs/dev/host-operations.md` dòng 190); anchor/store do ACL của tài khoản OS operator kiểm soát, code không kiểm OS user/SID, không mã hóa | Claim được việc phát hiện rollback epoch và khoá/mở lại account theo anchor. Không claim cách ly OS-người dùng; cùng SID đọc/sửa file nằm ngoài bảo đảm — residual KO-ACL giữ `NOT_CHECKED` như các lane S38, diễn tập này không đóng điểm đó |

Giới hạn chung của mọi hàng: không PITR/HA/zero-downtime claim (recovery-runbook dòng 5); marker schema là một cho toàn file nên hai tiến trình không được migrate cùng một file đồng thời; preflight không chạy handler, không đọc authority live và không chứng minh consumer cũ tương thích.

## 8. Halt — dừng ngay và giữ đóng

Halt không phải lỗi của diễn tập: mọi halt giữ admission/relay đóng, giữ nguyên state, ghi lý do vào ticket và escalate đúng owner. Chỉ incident lead mới được quyết định tiếp tục ở một bước hẹp hơn sau khi nguyên nhân halt đã phân loại; không "thử lại cho qua".

| Mã | Điều kiện halt | Nguồn |
| --- | --- | --- |
| HALT-01 | Không phân biệt được instance/lab với dữ liệu thật; không điều khiển được mọi producer/relay; worker còn giữ lease hoặc đang commit | recovery-runbook §1 |
| HALT-02 | Target không cô lập; restore có bảng nghiệp vụ nhưng thiếu ledger/audit; xuất hiện khác biệt tenant/canary; source/restore bị thay đổi trong khi kiểm | recovery-runbook §3 |
| HALT-03 | Backup bằng copy thô khi writer còn chạy; digest/inventory backup không khớp; thiếu pin/artifact/closure/authority/receiver phần bắt buộc; observer không đọc độc lập được; chỉ còn backup chưa restore-test | recovery-runbook §2 |
| HALT-04 | Artifact/pin thiếu hoặc sai digest; channel không allowlist; mapping/schema/codec không tương thích; candidate cài không khớp pin (origin/inventory/digest) | recovery-runbook §3, §5.3 |
| HALT-05 | Authority không truy cập được hoặc stale; anchor mất/không khớp; credential cũ không kiểm được thu hồi; observer có quyền write | recovery-runbook §6 |
| HALT-06 | Reconcile trả `UNKNOWN` không kết luận được; receipt thiếu/khác intent/không tin cậy/retention mơ hồ; cần redrive hoặc sửa tay state để đi tiếp | recovery-runbook §4–§5 |
| HALT-07 | Secret/DSN/raw payload xuất hiện trong output/log/ticket; phải dùng dữ liệu thật hoặc tay sửa ledger/approval/outbox/pin/audit/receipt mới chạy tiếp được | recovery-runbook §2, §6 |

## 9. Teardown và evidence

1. `PREREQ-ENV-05` Retire credential lab theo lần chạy (giữa các ca nếu credential bị rotate/khoá theo ca D), gỡ toàn bộ scratch: DB/file target lab, environment cài candidate, wheelhouse tạm, thư mục trung gian; thư mục scratch đã gỡ được ghi `removed` trong report của lần chạy. Backup tạo trong diễn tập bị huỷ hoặc giữ theo retention đã duyệt ở PREREQ-ENV-01 — không lựa chọn ngầm.
2. `PREREQ-ENV-01` Evidence bàn giao cho incident lead/service owner gồm: run ID + thời điểm UTC, profile, revision + digest/inventory candidate, các backup/restore reference (digest + inventory, không kèm dump), snapshot B0 và snapshot sau từng ca dưới dạng đã giảm nhạy cảm (counts/statuses/keys đã che theo quy tắc ticket), kết quả từng proof §5 theo mã ca, halt đã gặp, quyết định mở/đóng từng phần và owner của từng boundary. Không kèm raw payload, credential, DSN hay dump nhạy cảm.
3. Người nhận bàn giao xác nhận bằng văn bản trước khi diễn tập được tính là đóng. Kết quả không đạt không được sửa bằng cách chạy lại một mình: một lần chạy lại chỉ hợp lệ khi nguyên nhân đã phân loại và ticket ghi rõ điều gì thay đổi so với lần trước.

## 10. Truy vết nguồn (trace)

| Khẳng định trong thủ tục này | Nguồn |
| --- | --- |
| Thứ tự dừng ghi, backup có xác minh, restore vào target cô lập, giữ đóng khi `UNKNOWN` | `docs/dev/recovery-runbook.md` §1–§4 |
| Backup SQLite bằng `sqlite3.backup()` trước DDL; điểm phục hồi do host giữ ngoài băng, không tự ghi đè file đang chạy; không reverse migration; marker một cho toàn file; observer read-only riêng đọc ledger/approval/outbox | `docs/dev/schema-migration.md` dòng 5, 13, 55–65 |
| Fresh session resolve exact locator ở pending + reauthorize; mất receipt → reconcile `COMMITTED` không double-commit (begin-delta 0 đo trên provider của đường record ở lần replay hai); lỗi giữa invoke → rollback sạch + retry cùng key đúng một lần | `artifacts/sprint-38/workers/S38-T05-A1.md` (21 PASS + 1 `NOT_CHECKED`, R1→R2) |
| Additive migration giữ pin `2.0.0`; breaking bị từ chối tại preflight không tạo rollback point; default rollback không restore đè file sống | `artifacts/sprint-38/workers/S38-T06-A1.md` (23 PASS + 1 `NOT_CHECKED`) |
| Anchor nằm ngoài backup authority; `check-restore` báo `epoch_below_floor`; login qua guard bị từ chối trước verify credential; `verify-restore`/`recover` mở lại đúng account | `docs/dev/host-operations.md` dòng 163–198 |
| Pin bền cạnh execution; resume kiểm digest → resolve → handler; default chỉ cho request mới; bảng mã operator khi pin/artifact/schema lệch | `docs/dev/rollout-pending.md` §1–§3 |
| Outbox `PENDING` sau restore không chứng minh delivery; receipt/effect phải kiểm từ receiver store độc lập; quarantine khi thiếu/không tin cậy | `src/codology/adapters/postgres/containment.py` dòng 1–3; `docs/dev/recovery-runbook.md` §4–§5 |
| Observer đọc raw bằng kết nối `query_only` riêng, gồm ledger/approvals/audit/outcomes/outbox | `examples/conditional_approval/host_acceptance_observer.py:12-59` |
| Exact candidate: `git archive` từ revision đã pin, wheel hai lượt khớp digest, tamper bị từ chối trước destination, clean-install non-editable + child probe origin/inventory | `artifacts/sprint-40/workers/S40-T03-A1-provenance.md`; lane S38-T01 |
| Chỉ lane Windows/Python 3.13/SQLite có PASS local; PostgreSQL/ubuntu-remote/macOS/Python 3.12/3.14+/backend khác `BLOCKED` | `artifacts/sprint-40/workers/S40-T04-A1-mapping.md` §1; profile P36-REG/P38-INT trong `artifacts/sprint-40/workers/S40-T01-A1-matrix.md` dòng 20–23 |

## 11. Checklist operator (mỗi mục live đều gắn PREREQ-ENV)

- [ ] PREREQ-ENV-01 — Ticket đã duyệt ghi môi trường, profile, retention, điều kiện halt/mở lại; chưa có thì dừng, ghi `BLOCKED`.
- [ ] PREREQ-ENV-02 — Hàng profile trong bảng §7 không còn `BLOCKED` cho lane dự định chạy trên exact candidate.
- [ ] PREREQ-ENV-03 — Owner từng vai trò đã gán tên + thay thế; observer độc lập tách khỏi host operator.
- [ ] PREREQ-ENV-04 — Candidate pin lại tại thời điểm chạy; child probe origin/inventory/digest khớp manifest.
- [ ] PREREQ-ENV-05 — Fixture tổng hợp + canary đã ghi; credential lab qua kênh đã duyệt, không vào log/ticket.
- [ ] PREREQ-ENV-06 — Quyết định ngưỡng (hoặc không ngưỡng) đã ghi; không tự đặt RTO/RPO/SLO.
- [ ] `PREREQ-ENV-03` — Đã dừng admission/producer/relay/worker và xác nhận dừng trước backup.
- [ ] `PREREQ-ENV-03` — Observer chụp B0 độc lập trước sự cố.
- [ ] `PREREQ-ENV-01` — Backup tạo bằng backup API đúng profile; authority anchor nằm ngoài backup authority.
- [ ] `PREREQ-ENV-03` — Backup được người thứ hai xác minh digest/inventory và restore-test vào target cô lập, khớp B0.
- [ ] `PREREQ-ENV-04` — Từng ca sự cố §3 chạy đúng biên đã chọn; ca không dựng được ghi `BLOCKED` đúng ca.
- [ ] `PREREQ-ENV-01` — Reopen vào target đích mới cô lập; preflight/resolution xong trước handler.
- [ ] `PREREQ-ENV-03` — Proof data (§5.1) khớp B0/canary bằng observer riêng.
- [ ] `PREREQ-ENV-03` — Proof authority (§5.2): session mới reauthorize, ca D qua `check-restore`/`verify-restore`, credential cũ bị từ chối.
- [ ] `PREREQ-ENV-04` — Proof pin (§5.3): pin pending hợp lệ/digest đúng, default rollback và migration không đổi pin; không claim exact-resolve sau final commit.
- [ ] `PREREQ-ENV-04` — Proof reconcile (§5.4): đúng request key/intent gốc, không double-commit, `UNKNOWN` không kết luận được thì escalate.
- [ ] `PREREQ-ENV-04` — Không redrive, không sửa tay state (§6); cần redrive là HALT-06.
- [ ] `PREREQ-ENV-05` — Teardown gỡ scratch, retire credential lab, ghi `removed`; backup xử lý theo retention đã duyệt.
- [ ] `PREREQ-ENV-01` — Evidence đã bàn giao và người nhận xác nhận bằng văn bản; mọi halt còn mở được liệt kê, không giấu.
