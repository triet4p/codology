# S40-T07-A1 · Thủ tục diễn tập rollout/rollback cho execution chờ (PREP ONLY — KHÔNG chạy live)

**Trạng thái:** Thủ tục chuẩn bị để review độc lập (cycle S40-T07-C1). Tài liệu này **không thực thi**, không tạo môi trường/dữ liệu thật, không tuyên bố profile nào được hỗ trợ và không ký readiness. Mọi bước live đều gắn nhãn `PREREQ-ENV-*`: chỉ được chạy khi owner security và vận hành đã duyệt canary/halt/rollback, threat profile và người nhận on-call theo OD-M6-03. Khi giữ route F cho lần chạy live, thứ tự là: PREREQ/approval hoàn tất trước live → worker chạy live lấy evidence và đóng băng evidence → review độc lập → bronze-task checkpoint riêng trên snapshot PASS sau review (checkpoint không đứng trước live và không thay checkpoint lượt live bằng checkpoint prep). Chưa đủ một PREREQ nào thì bước đó dừng ở trạng thái `BLOCKED` — không diễn giải là PASS.

- **Task / attempt / agent:** S40-T07 / S40-T07-A1 / `S40T07Rollout` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T07-C1, rồi worker commit + push sau PASS; freeze scope từ `ready_for_review`). Live giữ route F khi có OD-M6-03: PREREQ/approval hoàn tất trước live → chạy live lấy evidence → review độc lập → bronze-task checkpoint riêng sau PASS trên snapshot đã đóng băng.
- **Base:** `880f1d8a3f76a49f90c85527654be1d33ecf60be`
- **Criterion reference:** `docs/sprint-plans/sprint-40.md` T07 (đúng candidate và cặp hỗ trợ; canary, điều kiện halt, safe default rollback với pending/replay exact và migration không làm mất lịch sử, phân biệt rollback app với restore dữ liệu) + S40-T03 (candidate/provenance) + S40-T04 (profile lanes) + S40-T05 (findings chờ OD-M6-03) + S40-T06 procedure (backup/restore, §6 boundary redrive) + S38-T06 (additive migration giữ pin, breaking denied, default không restore) + `docs/dev/rollout-pending.md` + OD-M6-03 (chưa chốt)
- **Runbook nền:** `docs/dev/rollout-pending.md` (pin bền khi còn pending) và `docs/dev/recovery-runbook.md` §5 (rollback/redrive) — thủ tục này cụ thể hoá chúng cho một lần diễn tập rollout có kiểm chứng, không thay hướng dẫn vận hành của deployment thật

## 0. Cổng môi trường (PREREQ-ENV) — điều kiện trước mọi bước live

Không bước nào ở §1–§9 được chạy cho tới khi toàn bộ PREREQ-ENV dưới đây đủ. OD-M6-03 là quyết định sở hữu của owner security và vận hành: duyệt threat profile, tiêu chí xử lý finding, recovery/retention, canary/halt/rollback và người nhận on-call. Bảng chủ sở hữu ở cuối `docs/dev/recovery-runbook.md` hiện ghi "Chưa gán" cho mọi dòng: đó là trạng thái đúng tại thời điểm prep này, và là lý do lần chạy live chưa thể diễn ra.

| Mã | Điều kiện | Bằng chứng tối thiểu trước khi chạy |
| --- | --- | --- |
| PREREQ-ENV-01 | Môi trường diễn tập và threat profile được duyệt theo OD-M6-03: owner security và vận hành duyệt môi trường đích, tiêu chí xử lý finding (gồm SEC-01…SEC-15 của S40-T05 nếu liên quan môi trường đó) và người nhận on-call cho đúng môi trường sẽ dùng | Quyết định ghi trong ticket đã duyệt: môi trường đích, profile, retention của backup/evidence/artifact trong diễn tập |
| PREREQ-ENV-02 | Cặp hỗ trợ đúng được chọn: một hàng profile trong ma trận S40-T01 có lane trên exact candidate theo S40-T04 không còn `BLOCKED` cho lane dự định chạy (hiện chỉ các lane Windows/Python 3.13/SQLite có PASS local; PostgreSQL, ubuntu-remote, macOS, Python 3.12/3.14+, backend khác đều `BLOCKED`) | Hàng profile tương ứng trong mapping T04 không còn `BLOCKED`, hoặc một lane riêng trên exact candidate đã được tạo và review; evidence không bắc cầu giữa các profile |
| PREREQ-ENV-03 | Vai trò được gán tên người/nhóm + người thay thế: incident lead, host/DB operator, framework operator, consumer owner, receiver owner, security/credential owner, observer độc lập (§1) | Bảng owner đã điền, quyền tối thiểu đã kiểm; observer độc lập là người/kênh riêng với host operator thực thi rollout |
| PREREQ-ENV-04 | Cặp candidate được pin lại tại thời điểm chạy: bản hiện hành B1 và candidate B2 đều dựng/admit từ đúng revision đã chọn theo lane S40-T03/S38-T01 (không kế thừa digest cũ một cách mù), closure của cả hai còn khả dụng cho tới khi pending drain xong | Manifest pin cho cả B1 và B2: revision + digest từng wheel + closure; cài non-editable ngoài checkout và child probe xác nhận origin trong `site-packages` cho từng bản |
| PREREQ-ENV-05 | Fixture tổng hợp, không dữ liệu thật: tenant/cohort canary tổng hợp, request key/intent sinh cho diễn tập, credential lab sinh theo lần chạy và truyền qua env/kênh secret đã duyệt, retire ở teardown | Danh sách fixture + cohort canary được ghi trước stage đầu; không DSN/passphrase/token nào xuất hiện trong ticket/log/evidence |
| PREREQ-ENV-06 | Tiêu chí canary/halt/rollback và retention được duyệt trước theo OD-M6-03: định nghĩa cohort từng stage, điều kiện thăng/halt (§3), thời gian giữ artifact B1/B2 và backup/rollback point. Nếu owner chọn SLO/RPO/RTO thì phương pháp đo được duyệt trước (ngưỡng chỉ thành gate khi có phương pháp đo và phê duyệt); thủ tục này không tự đặt ngưỡng số nào | Quyết định "không có ngưỡng số cho lần diễn tập này" được ghi, hoặc phương pháp đo đã duyệt kèm ngưỡng; cohort và retention ghi tường minh, không chọn ngầm |

## 1. Entry: vai trò, cặp candidate và cặp hỗ trợ đúng

1. `PREREQ-ENV-01` Incident lead tuyên bố phạm vi diễn tập trong ticket đã duyệt: run ID, thời điểm UTC, profile/cặp hỗ trợ, cặp revision B1→B2, cohort canary của từng stage (§3), điều kiện thăng/halt (§3, §8) và điều kiện mở lại. Chỉ ghi metadata không bí mật; không đính kèm DSN, credential/hash, raw payload hay dump.
2. `PREREQ-ENV-03` Các vai trò xác nhận quyền tối thiểu: host/DB operator có quyền đổi default artifact qua channel/rollout đã hỗ trợ và dừng admission/launcher/relay **chỉ trên target lab cô lập**; framework operator chỉ gọi workflow đã hỗ trợ (invoke/resume/reconcile/preview/authorize), không có quyền SQL sửa bảng internal; observer chỉ read-only. Incident lead là người duy nhất duyệt thăng stage, halt và rollback default; observer ký độc lập từng proof, không tự thăng stage của mình.
3. `PREREQ-ENV-04` Pin cả hai bản: lấy revision B1 (đang là default) và B2 (candidate), build/admit từng bản theo lane S40-T03 (wheel hai lượt khớp digest, tamper bị từ chối trước khi tạo destination, đúng closure của cặp hỗ trợ đã duyệt), cài non-editable vào environment riêng ngoài checkout. Child probe chạy với interpreter cách ly (`-I`) từ cwd ngoài checkout xác nhận `codology.__file__` nằm trong `site-packages` và inventory đã cài khớp đúng tập wheel đã admit, cho từng bản. Sai digest/origin/inventory, channel không allowlist hoặc closure của một bản không còn khả dụng → RB-HALT-04 (§8).
4. `PREREQ-ENV-04` Cặp B1/B2 phải phân biệt quan sát được bằng witness nghiệp vụ, không chỉ khác version string (mẫu `docs/dev/rollout-pending.md` dòng 17: ngưỡng approval, marker effect, reserve delta khác nhau giữa hai bản, nên chạy nhầm revision làm thay đổi kết quả quan sát được). Nếu hai bản không có witness phân biệt được trên fixture thì diễn tập không chứng minh được bản nào đã chạy → dừng ở `BLOCKED` tại bước này, không thăng stage bằng suy diễn từ nhãn version.
5. `PREREQ-ENV-02` Dựng fixture trên target lab: hàng nghiệp vụ + tenant canary, một execution `AWAITING_APPROVAL` dưới B1 (pending có pin B1, chưa ghi nghiệp vụ, chưa outbox) để làm đối chứng pending qua mọi stage, và cohort canary tổng hợp tách khỏi tenant đối chứng. Request key, intent fingerprint và pin của từng execution được ghi vào baseline (§2) trước mọi đổi default.
6. `PREREQ-ENV-03` Observer riêng được dựng **trước** stage đầu và độc lập với đường ghi: kết nối read-only riêng (SQLite: `mode=ro` hoặc `PRAGMA query_only = ON`; PostgreSQL: endpoint/role reader+observer riêng tách khỏi writer), đọc trực tiếp bảng nghiệp vụ + `request_ledger` + approval/decisions/audit + outbox bằng raw SQL (mẫu như S40-T06 §1). Observer không nằm trên tiến trình host thực thi rollout và không tin thông báo của phía ghi.

## 2. Baseline trước khi đổi default

1. `PREREQ-ENV-03` Observer chụp baseline B0 độc lập: toàn bộ bảng nghiệp vụ (kèm canary), ledger (request key, execution_id, action_version/pin, status), approvals/decisions/audit, outbox, schema marker/version và row counts. B0 là mốc đối chiếu của mọi proof ở §3 và §5.
2. `PREREQ-ENV-04` Ghi nhận trạng thái sẵn sàng rollback: artifact/closure B1 còn nguyên trên channel đã allowlist, pin B1 của pending đối chứng decode được và digest khớp, schema mapping/codec tương thích với marker hiện hành. Thiếu bất kỳ phần nào thì chưa được mở stage canary — rollback phải khả thi *trước* khi cần tới nó (recovery-runbook §5 điều kiện rollback).
3. `PREREQ-ENV-01` Nếu trong kịch bản có migration additive (§4), backup/điểm phục hồi theo cơ chế của profile phải được tạo và xác minh theo S40-T06 §2 trước khi đổi default. Backup này chỉ là điểm phục hồi ngoài băng; nó không bao giờ được restore đè lên file/target đang sống trong diễn tập này (§6).

## 3. Canary theo giai đoạn và điều kiện thăng/halt

Canary ở đây là mở default B2 cho **request mới** theo cohort tổng hợp tăng dần trong lab; pending không bao giờ đổi default theo stage. Định nghĩa cohort của từng stage phải được ghi trước khi chạy stage đó (PREREQ-ENV-06) — thủ tục không tự đặt tỉ lệ phần trăm hay ngưỡng số.

| Stage | Default cho request mới | Việc diễn tập | Điều kiện được thăng stage |
| --- | --- | --- | --- |
| 0 — Baseline | B1 cho mọi cohort | Chụp B0 (§2); tạo pending đối chứng dưới B1; xác nhận đường B1 chạy đúng witness B1 | B0 khớp observer; pin pending hợp lệ; rollback khả thi đã xác nhận ở §2 bước 2 |
| 1 — Preflight B2 | B1 cho mọi cohort (chưa đổi) | Cài/probe B2 (§1 bước 3); resolution/preflight của B2 trên target lab; nếu có migration additive thì qua cổng §4 ở stage này | Preflight xanh trên bản sao/shadow, không đổi file sống; B2 resolve được bằng pin chính xác (không `latest`/moving); observer trước/sau không đổi |
| 2 — Canary hẹp | B2 chỉ cho cohort canary tổng hợp; tenant đối chứng vẫn B1 | Request mới của cohort đi B2; pending B1 đối chứng replay/resume bằng pin B1 dù default của cohort đã đổi | Witness đúng B2 cho request canary và đúng B1 cho tenant đối chứng; ledger/outbox đúng một lần; pending replay đúng execution/pin; không `UNKNOWN` mở; observer ký proof stage |
| 3 — Mở rộng cohort | B2 cho cohort đã được incident lead duyệt mở rộng trong ticket (ghi định nghĩa cohort trước khi chạy) | Lặp lại proof của stage 2 trên cohort mở rộng; tenant đối chứng vẫn là mốc B1 cho tới khi có quyết định đóng diễn tập | Mọi điều kiện của stage 2 lặp lại xanh trên cohort mới, cộng với không halt nào phát sinh ở stage trước còn mở |
| 4 — Default đầy đủ trong lab | B2 cho mọi request mới của lab | Request mới cuối đi B2; pending B1 và pending tạo dưới B2 cùng sống song song bằng pin của từng execution (§5) | Chỉ đóng diễn tập khi §5 (rollback) hoặc quyết định giữ B2 được incident lead ghi và observer xác nhận; stage này tự nó không phải tuyên bố phát hành |

Điều kiện thăng stage (áp dụng cho mọi lần thăng, gồm cả quyết định giữ B2 ở stage 4):

- `PREREQ-ENV-03` Observer độc lập xác nhận snapshot khớp kỳ vọng của stage: witness B1/B2 đúng bản đã chạy, ledger đúng một hàng cho mỗi request key, outbox đúng một hàng cho execution đã commit, tenant đối chứng không bị ảnh hưởng bởi cohort canary.
- `PREREQ-ENV-04` Mọi pending replay trong stage trả đúng execution và đúng pin đã lưu; không có refusal do pin/artifact/channel/schema; sau commit, replay lần hai là `deduplicated` không đổi observer (exact-resolve chỉ claim ở trạng thái pending, xem §5).
- `PREREQ-ENV-04` Không còn `UNKNOWN` chưa kết luận: `UNKNOWN` xử lý bằng reconcile đọc-only trên request key gốc (§5); chưa kết luận được thì giữ nguyên stage, đóng admission của cohort liên quan và escalate — không thăng stage để "xem sao" và không mint key/ref mới.
- `PREREQ-ENV-03` Nếu stage có effect ra receiver thì receiver owner xác minh receipt/effect từ store độc lập trước khi thăng; không suy delivery từ outbox, telemetry hay ACK mơ hồ.

Halt thay vì thăng: bất kỳ điều kiện nào ở §8 xuất hiện trong stage thì stage đó dừng ngay tại chỗ, admission/relay của cohort liên quan đóng, state giữ nguyên; chỉ incident lead mới được quyết định tiếp tục ở một bước hẹp hơn sau khi nguyên nhân đã phân loại (§8). Một stage không dựng được đúng cohort/witness đã ghi thì ghi `BLOCKED` đúng stage đó — không thay bằng cohort khác rồi vẫn tuyên bố PASS.

## 4. Migration giữ lịch sử — preflight/apply, breaking denied

Migration (nếu cặp B1→B2 kèm đổi schema) được xếp trước canary ở stage 1, qua đúng facade `codology.adapters.sqlite.schema_migration` cho profile SQLite; profile khác chỉ chạy khi đã có lane tương ứng theo PREREQ-ENV-02. Thứ tự này tách hai quyết định: cổng migration phải xanh trước khi bất kỳ request mới nào đi B2.

1. `PREREQ-ENV-02` Preflight trên shadow: gọi `preflight_migration(plan, host)` với mapping nguồn/đích cùng identity, cùng definition version, cùng codec/currency và cùng tập link; hàm audit tenant/key, đối chiếu `expected_counts` từ observer, sao tệp sang shadow và áp toàn bộ DDL ở đó, rồi chạy lại preflight của mapping đích trên shadow. Tệp business không đổi; `MigrationPreflight.ok` là điều kiện duy nhất để đi tiếp. Preflight không chạy handler, không đọc authority live và không chứng minh consumer cũ tương thích.
2. `PREREQ-ENV-04` Breaking bị từ chối tại preflight, trước mọi DDL và trước khi tạo backup: các đổi lịch sử/ngoài lineage additive-nullable bị phân loại và từ chối với mã ổn định (ví dụ `definition_version_changed`, `codec_changed`, `identity_set_changed`, `addition_mismatch`, `link_target_changed` theo `docs/dev/schema-migration.md` bảng audit). Khi preflight thất bại: `apply_migration` không tạo điểm phục hồi và không viết vào tệp business; observer xác nhận file sống không đổi. Gặp breaking thì halt (§8): đường tiếp theo là forward-fix hoặc escalate cho incident lead quyết định, không "ép" migration và không restore backup để che lỗi.
3. `PREREQ-ENV-04` Apply chỉ từ một preflight hợp lệ: backup tệp thật bằng `sqlite3.backup()` trước DDL vào đường dẫn mới do host chọn, rồi DDL trong một `BEGIN IMMEDIATE`, ghi marker `codology_schema_version` mới (một hàng cho toàn tệp) kèm digest DDL, verify trong cùng transaction và commit. `MigrationReport` (digest trước/sau, row counts, đường dẫn backup) vào evidence, không kèm dump.
4. `PREREQ-ENV-04` Gate sau apply: `require_binding_version(host, after_bindings, marker_mới)` xanh; mapping/marker cũ bị từ chối (`schema_version_drift`/`mapping_drift`). Chỉ khi gate xanh mới được mở stage 2. Marker schema và pin artifact là hai trục riêng: marker `data-vN` không pin package/definition/policy và không thay thế resolution của artifact; proof migration không suy ra proof pin và ngược lại.
5. `PREREQ-ENV-04` Pending sống qua migration: pending B1 giữ pin B1 nguyên vẹn qua additive migration (evidence S38-T06: additive nullable giữ pin, commit đúng một lần dưới schema mới). Rollback default ở §5 sau migration vẫn giữ marker ở version mới — không có reverse migration tự động; nếu dữ liệu ghi sau migration nằm ngoài khả năng đọc của B1 thì dừng/forward-fix theo quyền host thay vì hạ marker.

Giới hạn của cổng này phải ghi trong evidence: một marker cho toàn tệp nên hai tiến trình không migrate cùng một tệp đồng thời; không hứa zero-downtime hay hai schema version đọc đồng thời trong một tệp; facade này không xoá ledger/outbox và không hạ cấp khi rollback.

## 5. Safe default rollback với pending/replay exact

Rollback trong thủ tục này **chỉ đổi default artifact cho request mới** qua channel/rollout đã hỗ trợ. Nó không restore dữ liệu, không hạ marker schema, không viết lại lịch sử (§6). Điều kiện tiên quyết (recovery-runbook §5): artifact B1 và closure còn tồn tại đúng digest đã pin, schema/mapping tương thích với marker hiện hành, điểm phục hồi đã verify theo §2 bước 3 nếu migration đã chạy, và observer có thể đọc độc lập. Thiếu một điều kiện thì không rollback: dừng, giữ stage hiện tại đóng và escalate.

1. `PREREQ-ENV-03` Incident lead tuyên bố halt/rollback trong ticket: lý do, cohort bị đóng, stage dừng ở đâu. Host operator dừng admission của cohort liên quan trước, sau đó dừng producer/relay/worker đúng thứ tự của S40-T06 §2 bước 1; chờ worker hiện hành kết thúc hoặc xác nhận đã dừng. Không kill tiến trình đang ở giữa giao dịch — nếu không tránh được thì trạng thái đó ghi `UNKNOWN` ngay và xử lý theo bước 5.
2. `PREREQ-ENV-03` Observer chụp snapshot trước rollback (ledger/approvals/audit/outbox/marker/canary) làm mốc "không đổi" để đối chiếu sau rollback; đồng thời ghi digest của điểm phục hồi/rollback point. Digest này là đối chứng để chứng minh file sống không bị restore đè.
3. `PREREQ-ENV-04` Đổi default B2→B1 cho request mới bằng cơ chế channel đã hỗ trợ. Không đổi pin của bất kỳ execution nào, không đổi marker, không chạm ledger/approval/outbox/pin/audit bằng SQL hay sửa file. Kiểm tra channel nằm trong allowlist trước resolution.
4. `PREREQ-ENV-04` Proof sau rollback, bằng observer độc lập:
   - Request mới đi B1: witness quan sát được đúng B1 (không phải nhãn version), ledger đúng một hàng.
   - Pending B2 (tạo dưới B2 ở stage 2–4) resume bằng pin B2 đã lưu, chạy đúng business B2; pending B1 đối chứng resume bằng pin B1. Cả hai đều không đọc default mới, không tự downgrade hay retarget.
   - Replay pending bằng đúng request key + intent gốc trả cùng execution; cùng key nhưng intent khác (fingerprint lệch) bị từ chối; approval cũ không tái dùng sau material intent change; thiếu quyền requester/approver khi resume trả `DENIED` không ghi.
   - Lịch sử nguyên vẹn: ledger/outcome/outbox/business của các execution đã commit trước rollback không đổi; marker schema vẫn ở version hiện hành; digest điểm phục hồi từ bước 2 không đổi (bằng chứng rollback không restore đè file sống — đúng quan sát của S38-T06 và S40-T06 ca F).
5. `PREREQ-ENV-04` Pending/replay exact — đường resume dùng pin bền cạnh execution: host kiểm digest pin → đối chiếu request key với ledger → `resolve()` bằng artifact chính xác trong allowlist → mới chạy handler trong environment của revision đã pin. Pin thiếu/sai/scope lệch/artifact thiếu/channel lạ/mapping-schema-codec không tương thích đều dừng **trước handler**, giữ nguyên `AWAITING_APPROVAL`, operator nhận mã riêng (`missing_pin`, `pin_digest_mismatch`, `pin_scope_mismatch`, `artifact_missing`, `source_not_allowed`, `incompatible_*`, `moving_version` theo `docs/dev/rollout-pending.md` §3) và consumer chỉ nhận refusal chung. Khôi phục đúng pin/artifact/channel thì resume lại đúng execution, replay không nhân bản.
6. `PREREQ-ENV-04` `UNKNOWN` và reconcile: mất ACK sau commit cho `UNKNOWN` không kèm execution_id kết luận sẵn. Session mới gọi record-reconcile đúng một lần theo **request key gốc**; replay lần hai cùng execution, `deduplicated`, observer không đổi và begin-delta bằng 0 đo trên provider thực thi của đường record (bài học S38-T05). Reconcile trả `UNKNOWN`/chưa đủ dữ liệu thì giữ đóng và escalate — không kết luận commit, không tự tái tạo ledger/audit/outbox, không mint ref/key mới để "làm mất" pending.
7. `PREREQ-ENV-04` Giới hạn exact phải ghi trong evidence: exact-resolve của durable locator chỉ claim khi execution còn pending ở đúng revision quan sát; sau final commit, revision nghiệp vụ tăng nên exact-resolve stale theo thiết kế — sau commit dùng resume + record reconcile, không claim exact-resolve. Hai bản B1/B2 và closure của chúng phải còn khả dụng cho tới khi không còn pending nào cần tới chúng; thời gian giữ cụ thể theo retention đã duyệt ở PREREQ-ENV-06, thủ tục này không chọn thời hạn cố định.

Sau proof xanh, incident lead mới duyệt mở lại từng phần (admission cho request mới trước, relay/worker sau cùng và chỉ khi receiver owner xác nhận dedup/receipt scope). Mở lại không có nghĩa thăng lại stage đã halt: thăng lại phải qua §3 từ đầu.

## 6. Phân biệt rollback app với restore dữ liệu

Nhầm lẫn hai thao tác này là lỗi nguy hiểm nhất của diễn tập rollout: rollback default thành công không có nghĩa dữ liệu lành, và restore một backup không có nghĩa default đã quay về bản cũ. Bảng dưới đây là ranh giới bắt buộc; ca cần restore dữ liệu thì **thoát thủ tục này** sang S40-T06, không tự restore trong lúc canary đang mở.

| Khía cạnh | Rollback app (default) — thủ tục này §5 | Restore dữ liệu — S40-T06 |
| --- | --- | --- |
| Đối tượng đổi | Default artifact cho **request mới** qua channel đã hỗ trợ | Nội dung DB/file target: dựng target mới cô lập và phục hồi backup vào đó |
| Marker schema | Giữ nguyên version hiện hành; không reverse migration | Theo marker trong bản restore tại target đích mới; target nguồn không bị ghi đè |
| Lịch sử ledger/outbox/audit | Nguyên vẹn trên file sống; điểm phục hồi không bị restore đè (digest không đổi) | Đối chiếu bằng observer với baseline B0 của S40-T06 tại target đích; có thể lùi so với file sống — hệ quả outbox/receiver xử lý theo S40-T06 ca E |
| Pending | Chạy tiếp bằng pin đã lưu của từng execution, không theo default mới | Resolve lại bằng exact revision + reauthorize tại target đích theo S40-T06 §5.3–5.4 |
| Authority/receiver store | Không đổi; session reauthorize dưới grants hiện hành khi resume | Backup domain riêng; anchor authority nằm ngoài backup, restore authority đi kèm `check-restore` (S40-T06 ca D) |
| Khi nào dùng | Candidate B2 lỗi hoặc nghi ngờ nhưng dữ liệu và schema lành; cần chặn request mới đi B2 ngay | Dữ liệu mất/hỏng/sai, cần quay về điểm phục hồi đã verify; hoặc diễn tập phục hồi có chủ ý |
| Cấm | Restore đè file đang sống, hạ marker tay, sửa pin/ledger tay để "làm như chưa rollout" | Ghi đè nguồn đang chạy; restore business-only thiếu ledger/audit rồi mở engine |

- `PREREQ-ENV-01` Mọi quyết định chuyển từ rollback app sang restore dữ liệu phải do incident lead tuyên bố trong ticket, đóng admission/relay trước, và chạy theo S40-T06 §2–§5 (backup đã verify, target cô lập, proof data/authority/pin/reconcile). Không có quyết định chuyển đổi rõ ràng thì giữ nguyên trạng thái rollback-app và escalate.
- `PREREQ-ENV-03` Redrive nằm ngoài các stage của diễn tập này: chỉ qua API đã hỗ trợ với preview → authorize (actor/reason/audit, đúng intent đã commit, không live worker lease, receipt/retention đã xác minh độc lập) và phê duyệt riêng của incident lead + receiver owner — ranh giới này kế thừa S40-T06 §6 và recovery-runbook §5. Nhu cầu redrive để "dọn" một stage là RB-HALT (mục receipt/UNKNOWN ở §8): giữ quarantine, escalate, không gửi trực tiếp từ CLI/script, không INSERT/DELETE receipt, không sửa tay state.

## 7. Vai trò

Vòm vai trò dùng chung với S40-T06 §1 và recovery-runbook; phần riêng của rollout là quyền quyết định stage nằm ở incident lead và proof độc lập nằm ở observer:

- **Incident lead:** tuyên bố phạm vi, duyệt cohort từng stage, ra lệnh halt/rollback default và điều kiện mở lại; không tự vượt qua stop gate và không tự ký proof của stage mình duyệt.
- **Host/DB operator:** vận hành launcher/DB lab, đổi default qua channel đã hỗ trợ, tạo/xác minh điểm phục hồi, dừng/mở admission/worker/relay trên target cô lập.
- **Framework operator:** gọi invoke/resume/reconcile/preview/authorize qua workflow đã hỗ trợ; không có quyền SQL sửa bảng internal.
- **Consumer owner:** giữ request key/intent/reference gốc và hành vi replay; không mint ref mới hay đổi intent để làm mất pending.
- **Receiver owner:** xác minh receipt/effect từ store độc lập; xác nhận dedup/retention trước khi relay mở lại.
- **Security/credential owner:** cấp/thu hồi/rotate credential lab qua kênh đã duyệt; kiểm tra observer chỉ read-only và credential cũ bị từ chối trên target lab.
- **Observer độc lập:** kết nối read-only riêng, ký từng proof stage/rollback bằng quan sát của mình; tách biệt người/kênh với host operator thực thi rollout.

## 8. Halt — dừng ngay và giữ đóng

Halt không phải lỗi của diễn tập: mọi halt giữ admission/relay của cohort liên quan đóng, giữ nguyên state, ghi lý do vào ticket và escalate đúng owner. Chỉ incident lead mới được quyết định tiếp tục ở một bước hẹp hơn sau khi nguyên nhân halt đã phân loại; không "thử lại cho qua", không thăng stage để né halt.

| Mã | Điều kiện halt | Nguồn |
| --- | --- | --- |
| RB-HALT-01 | Không phân biệt được lab với dữ liệu thật; không điều khiển được mọi producer/relay; worker còn giữ lease hoặc đang commit; kênh/default không xác định được đang phục vụ bản nào | recovery-runbook §1, §5 |
| RB-HALT-02 | Witness sai bản (request canary chạy B1 hoặc request đối chứng chạy B2); cohort thực tế lệch cohort đã ghi; tenant đối chứng bị ảnh hưởng bởi canary | §1 bước 4, §3 |
| RB-HALT-03 | Pin/artifact/closure của B1 hoặc B2 thiếu/sai digest/quá retention; channel không allowlist; mapping/schema/codec không tương thích; candidate cài không khớp pin (origin/inventory/digest) | rollout-pending §1–§3; §2 bước 2 |
| RB-HALT-04 | Migration breaking bị từ chối ở preflight nhưng vẫn cố apply; gate sau apply không xanh; marker/mapping drift; cần hạ marker hay reverse migration để đi tiếp | schema-migration audit; §4 |
| RB-HALT-05 | Authority không truy cập được hoặc stale; credential cũ không kiểm được thu hồi; observer có quyền write hoặc observer không đọc độc lập được | recovery-runbook §6; S40-T06 HALT-05 |
| RB-HALT-06 | Reconcile trả `UNKNOWN` không kết luận được; receipt thiếu/khác intent/không tin cậy/retention mơ hồ; cần redrive hoặc sửa tay ledger/approval/outbox/pin/audit/receipt mới chạy tiếp được | recovery-runbook §4–§5; S40-T06 §6 |
| RB-HALT-07 | Lịch sử bị viết lại hoặc điểm phục hồi bị restore đè lên file sống (digest đổi, marker quay ngược); secret/DSN/raw payload xuất hiện trong output/log/ticket | §5, §6; S40-T06 ca F |

## 9. Evidence và teardown

1. `PREREQ-ENV-01` Evidence bàn giao cho incident lead/service owner gồm: run ID + thời điểm UTC, profile và cặp hỗ trợ, revision + digest/inventory của cả B1 và B2, định nghĩa cohort từng stage và quyết định thăng/halt của từng stage, snapshot B0 và snapshot sau từng stage/sau rollback dưới dạng đã giảm nhạy cảm (counts/statuses/keys đã che theo quy tắc ticket), witness đã quan sát cho từng bản, `MigrationReport`/marker nếu có migration (digest + counts, không kèm dump; digest điểm phục hồi trước/sau rollback), mã operator khi có refusal pin/artifact/schema, kết quả reconcile, halt đã gặp và owner của từng boundary. Không kèm raw payload, credential, DSN hay dump nhạy cảm.
2. `PREREQ-ENV-03` Người nhận bàn giao xác nhận bằng văn bản trước khi diễn tập được tính là đóng. Kết quả không đạt không được sửa bằng cách chạy lại một mình: một lần chạy lại chỉ hợp lệ khi nguyên nhân đã phân loại và ticket ghi rõ điều gì thay đổi so với lần trước.
3. `PREREQ-ENV-05` Teardown sau khi pending đã drain hoặc đã liệt kê tường minh trong bàn giao (kèm owner xử lý tiếp): retire credential lab theo lần chạy, gỡ toàn bộ scratch — DB/file target lab, hai environment đã cài B1/B2, wheelhouse tạm, thư mục trung gian; thư mục scratch đã gỡ được ghi `removed` trong report của lần chạy. Artifact B1/B2, điểm phục hồi/backup tạo trong diễn tập bị huỷ hoặc giữ theo retention đã duyệt ở PREREQ-ENV-06 — không lựa chọn ngầm; giữ artifact không có nghĩa giữ luôn credential lab hay target đang mở.

## 10. Limits theo profile

"Profile" ở đây là profile đã có evidence theo ma trận S40-T01 và lane S40-T04, không phải tập được hứa. Lần chạy live chỉ được claim trong đúng một hàng dưới đây, với đúng cặp B1/B2 đã pin lại tại thời điểm chạy; không điền PASS của hàng này sang hàng khác, không bắc cầu từ lane local sang remote.

| Profile | Cơ chế rollout/migration trong thủ tục này | Observer | Trạng thái evidence hiện tại | Claim được / không được |
| --- | --- | --- | --- | --- |
| Windows · Python 3.13 · SQLite file-backed · closure `[host]` (P38-INT, lane WIN-REG/WIN-INSTALL-HOST của T04) | Đổi default qua channel đã hỗ trợ; migration additive qua `schema_migration` (backup API trước DDL); rollback default không restore | Kết nối SQLite read-only riêng (`query_only` / `mode=ro`), đọc raw ledger/approval/outbox/canary | Lane local PASS trên exact candidate `3cd2142…` (T04); cơ chế migrate/resume/rollback-default có evidence S38-T06 trên candidate đã pin của S38; phải pin lại cặp B1/B2 tại thời điểm live (PREREQ-ENV-04) | Được claim cho đúng cặp đã pin lại trên lane này. Không claim PostgreSQL, remote hay zero-downtime |
| Linux `ubuntu-latest` (remote) | Chưa có cơ chế được chạy remote | — | `BLOCKED` (T04): workflow đã viết nhưng chưa có lần chạy remote nào được ghi | Không claim; chỉ hết BLOCKED bằng lần chạy remote thật trên exact candidate sau duyệt |
| PostgreSQL · extra `[postgres]` (`psycopg[binary]==3.3.9`) | Lab lịch sử sprint-11 có pin/default-rollback và containment trên loopback, nhưng chưa có lane trên exact candidate hiện hành | Kết nối/role observer riêng read-only trên cùng server lab | `BLOCKED` (T04): không lane versioned, không wheel `psycopg` trong wheelhouse `[host]`; containment thuộc nhóm `BLOCKED` như S40-T06 ca E | Không claim cho candidate hiện tại; lab cũ chỉ dùng làm mẫu cơ chế khi làm lane riêng |
| macOS · Python 3.12 · Python 3.14+ · backend khác | — | — | `BLOCKED`/`NOT EVALUATED` (T01/T04); `pyproject.toml` khai sàn `>=3.13` nên 3.12 nằm ngoài sàn đã khai | Không claim; mỗi ô cần lane riêng |

Giới hạn chung của mọi hàng: không PITR/HA/zero-downtime claim (recovery-runbook dòng 5); không có reverse migration tự động và không có đường hạ cấp schema trong thủ tục này; marker schema là một cho toàn tệp nên hai tiến trình không được migrate cùng một file đồng thời; findings SEC-01…SEC-15 của S40-T05 chưa được xử lý (chờ OD-M6-03) và diễn tập này không đóng điểm nào trong số đó.

## 11. Truy vết nguồn (trace)

| Khẳng định trong thủ tục này | Nguồn |
| --- | --- |
| Pin bền cạnh execution; resume kiểm digest → đối chiếu request key → `resolve()` → handler; default chỉ cho request mới; channel allowlist trước resolution; bảng mã operator khi pin/artifact/schema lệch | `docs/dev/rollout-pending.md` §1–§3 |
| B1→B2→B1 sống qua pending: pending B1 được tạo/approve/commit đúng business B1, pending B2 resume bằng pin B2 sau khi default rollback, request mới đi default hiện hành, lịch sử B1 không đổi, marker vẫn `data-v2` | `docs/dev/rollout-pending.md` §2 (evidence S10); `artifacts/sprint-38/workers/S38-T06-A1.md` (23 PASS + 1 `NOT_CHECKED`) |
| Additive migration giữ pin nguyên vẹn và commit đúng một lần; hai breaking đại diện (`definition_version_changed`, `codec_changed`) bị từ chối tại preflight không tạo rollback point; rollback point không bị restore đè (digest không đổi, nội dung pre-commit), marker ở lại version mới | `artifacts/sprint-38/workers/S38-T06-A1.md` Verification; `artifacts/sprint-40/workers/S40-T06-A1-procedure.md` ca F |
| Preflight trên shadow không đổi file sống; apply tạo backup bằng `sqlite3.backup()` trước DDL, một `BEGIN IMMEDIATE` + marker một hàng + verify trong transaction; gate `require_binding_version`, mã từ chối `schema_version_drift`/`mapping_drift`; marker không pin artifact | `docs/dev/schema-migration.md` dòng 5, 9–14, 44–65 |
| Rollback chỉ đổi default cho request mới khi artifact/closure còn, schema tương thích, restore point đã verify; pending giữ pin cũ; pin/artifact/schema thiếu hoặc restore point chưa verify thì dừng, không physical downgrade/reverse migration | `docs/dev/recovery-runbook.md` §5 |
| Thứ tự dừng ghi, backup có xác minh, restore vào target cô lập, proof data/authority/pin/reconcile (§2–§6 của T06) dùng khi chuyển từ rollback app sang restore dữ liệu | `artifacts/sprint-40/workers/S40-T06-A1-procedure.md` §2–§6; `docs/dev/recovery-runbook.md` §1–§4 |
| Redrive chỉ qua preview → authorize có phê duyệt riêng, không trong diễn tập này; cần redrive/sửa tay state là halt | `artifacts/sprint-40/workers/S40-T06-A1-procedure.md` §6; `docs/dev/recovery-runbook.md` §5 |
| `UNKNOWN` sau mất ACK: reconcile theo request key gốc, replay lần hai deduplicated begin-delta 0 đo trên provider của đường record; exact-resolve chỉ claim ở pending | `artifacts/sprint-38/workers/S38-T05-A1.md` (21 PASS + 1 `NOT_CHECKED`, R1→R2), qua S40-T06 §5.4 |
| Exact candidate: `git archive` từ revision đã pin, wheel hai lượt khớp digest, tamper bị từ chối trước destination, clean-install non-editable + child probe origin/inventory | `artifacts/sprint-40/workers/S40-T03-A1-provenance.md`; lane S38-T01 |
| Chỉ lane Windows/Python 3.13/SQLite có PASS local; PostgreSQL/ubuntu-remote/macOS/Python 3.12/3.14+/backend khác `BLOCKED`; evidence không bắc cầu giữa profile | `artifacts/sprint-40/workers/S40-T04-A1-mapping.md` §1; `artifacts/sprint-40/workers/S40-T01-A1-matrix.md` |
| OD-M6-03 sở hữu threat profile, tiêu chí xử lý finding, recovery/retention, canary/halt/rollback, on-call; ngưỡng chỉ thành gate khi có phương pháp đo và phê duyệt | `docs/sprint-plans/sprint-40.md` Quyết định và blocker (OD-M6-03); findings mở tại `artifacts/sprint-40/workers/S40-T05-A1-register.md` |

## 12. Checklist operator (mỗi mục live đều gắn PREREQ-ENV)

- [ ] PREREQ-ENV-01 — Ticket đã duyệt ghi môi trường, threat profile, profile/cặp hỗ trợ, cặp revision B1/B2, retention; chưa có thì dừng, ghi `BLOCKED`.
- [ ] PREREQ-ENV-02 — Hàng profile trong bảng §10 không còn `BLOCKED` cho lane dự định chạy trên exact candidate.
- [ ] PREREQ-ENV-03 — Owner từng vai trò §7 đã gán tên + thay thế; observer độc lập tách khỏi host operator.
- [ ] PREREQ-ENV-04 — Cặp B1/B2 pin lại tại thời điểm chạy; child probe origin/inventory/digest khớp manifest cho từng bản; witness phân biệt được hai bản.
- [ ] PREREQ-ENV-05 — Fixture tổng hợp + cohort canary đã ghi; credential lab qua kênh đã duyệt, không vào log/ticket.
- [ ] PREREQ-ENV-06 — Định nghĩa cohort từng stage, điều kiện thăng/halt và retention đã ghi; quyết định ngưỡng (hoặc không ngưỡng) đã ghi, không tự đặt SLO.
- [ ] `PREREQ-ENV-04` — Baseline B0 chụp độc lập; rollback khả thi (B1/closure/pin/điểm phục hồi) đã xác nhận trước stage đầu.
- [ ] `PREREQ-ENV-02` — Stage 1 preflight (gồm cổng migration §4 nếu có) xanh trên shadow; breaking bị từ chối tại preflight thì halt, không apply.
- [ ] `PREREQ-ENV-03` — Từng lần thăng stage có observer ký proof (witness đúng bản, ledger/outbox đúng một lần, pending đúng pin, không `UNKNOWN` mở).
- [ ] `PREREQ-ENV-04` — Migration (nếu có) qua gate `require_binding_version` trước khi mở canary; pending giữ pin qua migration.
- [ ] `PREREQ-ENV-03` — Rollback nếu xảy ra: dừng admission trước, đổi default cho request mới, không restore đè file sống (digest điểm phục hồi không đổi, marker giữ nguyên).
- [ ] `PREREQ-ENV-04` — Proof rollback-app §5 xanh và phân biệt rõ với restore dữ liệu §6; cần restore thì chuyển hẳn sang S40-T06 bằng quyết định incident lead.
- [ ] `PREREQ-ENV-04` — Không redrive, không sửa tay state (§6); cần redrive là RB-HALT-06.
- [ ] `PREREQ-ENV-05` — Teardown gỡ scratch, retire credential lab, ghi `removed`; artifact/backup xử lý theo retention đã duyệt.
- [ ] `PREREQ-ENV-01` — Evidence đã bàn giao và người nhận xác nhận bằng văn bản; mọi halt còn mở được liệt kê, không giấu.
