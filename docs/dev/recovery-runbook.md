# Runbook phục hồi và điều phối an toàn

[← Tài liệu developer](README.md) · [Host authority và vận hành](host-operations.md) · [Rollout/rollback khi còn pending](rollout-pending.md) · [Bằng chứng và giới hạn](evidence-and-limits.md)

Đây là checklist cho **lab cô lập**. Bằng chứng hiện có dùng fixture tổng hợp, artifact cài non-editable và PostgreSQL loopback/SQLite cục bộ; không phải quy trình đã chứng nhận cho production, dịch vụ quản lý, HA/PITR hay receiver bên ngoài. Trước mọi pilot phải điền đầy đủ bảng chủ sở hữu ở cuối trang và chạy diễn tập với đúng host, engine, consumer và receiver sẽ dùng. Không có owner/quyền truy cập xác minh được thì không mở pilot.

Các script lab sprint-11 được dẫn trong checklist này là harness chỉ có tại worktree cục bộ (không tracked, không có trong bản clone mới); lệnh lab chỉ chạy được tại worktree đã có sẵn script.

## Ranh giới chịu trách nhiệm

| Thành phần | Owner quyết định và giữ quyền | Bất biến khi phục hồi |
| --- | --- | --- |
| Framework/engine | Maintainer framework định nghĩa ledger, approval, pin, outbox và hành vi `UNKNOWN`; không cấp quyền host/DB hay tuyên bố giao effect thành công. | Không sửa tay ledger, approval/decision, outbox, pin hoặc audit. Chỉ API framework/host đã hỗ trợ mới được dùng. |
| Host/runtime và dữ liệu | Host operator được chỉ định bởi service owner; chịu trách nhiệm dừng launcher/worker, DB role, artifact channel, backup/restore và live authority. | Chỉ restore vào target cô lập được phê duyệt; không ghi đè nguồn đang chạy. Xác minh snapshot/manifest và pin trước khi cho host đọc/ghi. |
| Consumer | Consumer owner giữ request key, intent và reference/cursor đã nhận. | Replay đúng reference/key + intent gốc; không mint ref mới, đổi intent, tự downgrade hoặc retarget cursor để làm mất pending. |
| Receiver/effect sink | Receiver owner kiểm soát store bền độc lập, dedup receipt, retention, backup và xác minh effect. | Không suy delivery từ outbox `PENDING`, telemetry hay ACK mơ hồ. Khi receipt thiếu/không xác thực/retention không rõ, relay đóng/quarantine và escalation; không gửi lại thủ công. |

Không có quan hệ “framework điều khiển” giữa các boundary: host chọn artifact/authority và kết nối; consumer gửi request; receiver commit effect/receipt. Mỗi owner phải xác minh riêng state của mình.

## Vai trò và quyền tối thiểu

- **Incident lead** (service owner được chỉ định): tuyên bố incident, duyệt phạm vi dừng, target restore, rollback/redrive và điều kiện mở lại; không tự vượt qua stop gate.
- **Host/DB operator**: quyền vận hành đúng launcher/relay/DB lab, đọc độc lập, backup/restore target, channel/artifact và host authority. Có quyền write chỉ cho lab target cô lập; observer chỉ read-only.
- **Framework operator**: chỉ gọi public host/framework workflow được triển khai (resume/reconcile/preview/authorize); không có quyền SQL sửa bảng internal.
- **Consumer owner**: xác nhận reference/key/intent ban đầu và hành vi replay; không thay receiver receipt.
- **Receiver operator**: read-only xác minh receipt/effect; quyền redrive chỉ qua host API được ủy quyền và audit, không INSERT/DELETE receipt.
- **Security/credential owner**: cấp/thu hồi/rotate credential qua hệ thống quản lý được phê duyệt; không ghi secret vào ticket, terminal capture hay evidence. Một người có thể đảm nhiệm nhiều vai trò chỉ khi service owner ghi rõ phân tách/kiểm soát kép.

## Checklist incident

Mỗi bước ghi run ID, thời điểm UTC, operator/approver, artifact/build digest, DB target, backup/restore reference và kết quả kiểm độc lập trong ticket đã được duyệt. Chỉ ghi metadata không bí mật; không đính kèm DSN, passphrase, token, credential/hash, raw request hay payload nhạy cảm.

### 1. Dừng ghi và relay

**Chịu trách nhiệm/quyền:** incident lead ra lệnh; host operator có quyền stop launcher, request admission và relay worker. Consumer owner dừng producer/ retry phía consumer bằng cơ chế của họ. Receiver owner không xóa/đổi receipt.

**Thao tác:** dừng admission trước, sau đó dừng consumer retry, host worker/launcher và relay theo host deployment procedure; chờ worker hiện hành kết thúc hoặc được xác nhận đã dừng. Không kill tiến trình đang ở giữa giao dịch trừ khi incident lead chấp thuận và trạng thái sẽ được xử lý như `UNKNOWN`.

**Dừng ngay nếu:** không phân biệt được instance/lab với dữ liệu thật; không có quyền điều khiển mọi producer/relay; worker còn giữ lease hoặc đang commit; mất kết nối authority/DB; telemetry/ACK mâu thuẫn.

**Xác minh:** process/worker không còn hoạt động bằng supervisor/host, không có claim mới; DB observer read-only ghi snapshot độc lập của ledger, approvals, outbox, schema/revision và business rows; receiver observer ghi effect+receipt counts bằng kết nối/store riêng. Lưu output bảo vệ, không sửa state.

**Mở lại:** chỉ sau backup đã kiểm, lý do stop đã phân loại, pending/UNKNOWN đã giải quyết theo bước 4, owner các boundary đồng ý và incident lead ghi rõ target/revision/worker được phép mở. Nếu không chứng minh được worker đã dừng, relay vẫn đóng.

### 2. Tạo và xác minh backup

**Chịu trách nhiệm/quyền:** host/DB operator tạo backup bằng quyền backup; observer khác hoặc DB operator thứ hai xác minh digest/inventory; incident lead duyệt restore point. Snapshot bao gồm phần dữ liệu/framework state cần thiết theo profile, artifact closure/pin/manifest và mọi metadata được host yêu cầu. Receiver store và host authority là backup domain riêng, không tự giả định nằm cùng DB.

**Lab commands đã chạy (không đụng target ngoài lab):**

```powershell
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_restore.py
uv run --no-sync python artifacts/sprint-11/artifacts/t17_rollout_lab.py
```

`postgres_restore.py` đã chạy dump/restore PostgreSQL bằng `pg_dump --snapshot`/`pg_restore`, khôi phục vào DB scratch mới, rồi observer riêng so state trước workflow replay; fixture SQLite dùng `Connection.backup`. `t17_rollout_lab.py` diễn tập pin/default rollback, stop gate và restore-point probe trên loopback PostgreSQL. Đây là executable evidence lab, không phải lệnh backup cho dịch vụ hoặc thay hướng dẫn DBA của deployment. Kiểm tra tool major/version, profile WAL nếu có, quyền lưu backup, đủ dung lượng, digest được giữ độc lập, artifact closure và snapshot consistency trước khi coi backup dùng được.

**Dừng ngay nếu:** backup đang copy SQLite đang chạy thay vì SQLite backup API; PostgreSQL dump/restore major không khớp hoặc dump lỗi; digest không khớp; thiếu pin/artifact/closure/authority/receiver data cần thiết; observer không thể đọc độc lập; chỉ còn backup chưa được restore-test; secret bị lộ.

**Xác minh:** restore thử vào database/schema/file mới cô lập, kiểm bảng/schema/row counts, revisions, ledger/approval/outbox/raw state và tenant canary bằng observer read-only riêng; so digest và manifest với nguồn tin cậy độc lập. Kiểm receiver effect+receipt từ chính receiver store. Restore không được ghi lên nguồn. Một restore business-only thiếu framework ledger/audit không đủ để mở engine.

**Mở lại:** incident lead chấp nhận restore point chỉ khi provenance, digest, scope, inventory và compatibility đã được xác nhận độc lập; receiver owner xác nhận retention/receipt scope nếu relay tồn tại. Nếu không có restore point đã verify, physical downgrade/restore bị cấm; giữ hệ thống dừng và forward-fix sau khi phê duyệt.

### 3. Cô lập và khôi phục

**Chịu trách nhiệm/quyền:** host operator dựng target mới bằng quyền provision/restore; framework operator chỉ kiểm bằng API được hỗ trợ; observer read-only xác nhận. Dùng DB/schema, app role, migration/provision role riêng; chạy loopback lab dưới vùng scratch đã cô lập. Không nối service/data thật. Không yêu cầu Docker làm điều kiện bắt buộc cho lab này.

**Thao tác:** cô lập network/credentials của target; phục hồi vào target mới; cài đúng artifact đã pin non-editable trong environment riêng; xác nhận digest/origin/closure, schema mapping/codec và live authority. Với PostgreSQL lab, runner T07 cung cấp procedure tái lập. Với SQLite, dùng backup API và quyền ACL file do host kiểm soát; không áp quyền DB server PostgreSQL lên SQLite.

**Dừng ngay nếu:** artifact/pin không tồn tại hoặc sai digest; channel không allowlist; mapping/schema/codec không tương thích; quyền DB/authority không đọc được; restore có bảng business nhưng thiếu ledger/audit; target không cô lập; source/restore bị thay đổi trong khi kiểm; xuất hiện khác biệt tenant/canary.

**Xác minh:** resolution/preflight phải hoàn tất trước khi handler/relay chạy. So snapshot trước/sau bằng observer độc lập; kiểm runner được cài artifact đúng, không import source checkout; không có business write ngoài thao tác lab được chỉ định. Trường hợp refusal phải giữ nguyên state và không launch handler.

**Mở lại:** host, framework và consumer owners xác nhận đúng revision/pin và trạng thái; receiver owner xác nhận dedup store độc lập. Chỉ bật admission sau incident lead phê duyệt. Rollback default chỉ áp dụng request mới; pending execution phải giữ exact pin cũ, không downgrade hay đổi pin.

### 4. Pending và `UNKNOWN`

**Chịu trách nhiệm/quyền:** framework operator gọi `reconcile`/`resume` qua host entry point với authority hiện hành; DB observer chỉ đọc; consumer owner cung cấp reference/key/intent gốc. Approval owner xác nhận quyết định qua workflow được hỗ trợ.

- Pending/approval: giữ nguyên request key, fingerprint, reference, pin và approval. Replay chỉ bằng request gốc. Cùng key nhưng intent khác phải bị từ chối; thiếu/sai pin hoặc artifact thì dừng trước handler. Approval cũ không được tái dùng sau material intent change.
- `UNKNOWN` sau ACK/connection loss: **không retry mù, không tự kết luận commit**. Dừng relay/admission; gọi reconcile đọc-only được hỗ trợ trên state/authority đã phục hồi. T07/T11 lab đã quan sát lost ACK sau commit thành `UNKNOWN`, reconnect/reconcile, và trường hợp không commit; `UNKNOWN` có thể tiếp tục nếu dữ liệu chưa đủ để kết luận. Không tự tái tạo ledger/audit/outbox.
- Pending outbox chỉ là effect intent, không chứng minh delivery. Receiver operator kiểm store đích và receipt độc lập; nối kết với đúng dedup ID + canonical intent. Nếu receipt authentic và đúng intent, dùng workflow containment/reconcile đã hỗ trợ. Receipt thiếu, khác intent, không tin cậy, retention mismatch hay history mơ hồ: giữ relay đóng, trạng thái quarantine và escalation; không redrive.

**Lab commands:**

```powershell
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_unknown_reconcile.py
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_relay_receiver_lab.py
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_containment_lab.py
```

Đây là runner lab riêng; bước đầu phát hiện `UNKNOWN`/reconcile, bước relay kiểm receiver độc lập, containment lab kiểm restore/receipt/quarantine trên loopback. Không dùng log telemetry làm audit hay chứng minh commit/effect.

**Dừng ngay nếu:** kết quả reconcile `UNKNOWN`/không kết luận được; authority inaccessible hoặc revoke; receipt thiếu/không khớp; receiver không xác định được retention; mismatch snapshot; tenant/key/pin conflict. **Mở lại:** chỉ khi API đã cho kết quả rõ ràng, observer độc lập khớp, policy/approval hiện hành hợp lệ, và mọi owner xác nhận đúng trạng thái. Trạng thái không rõ tiếp tục đóng.

### 5. Rollback, redrive

**Chịu trách nhiệm/quyền:** incident lead phê duyệt; host operator đổi default artifact qua channel/rollout đã hỗ trợ; approver/operator có quyền effect-redrive chỉ dùng API preview rồi authorize, có actor/reason/audit; receiver owner xác nhận receipt/retention. Không dùng SQL hoặc sửa file để ép state.

**Rollback:** chỉ rollback default cho request mới nếu artifact B1/pin chính xác, closure tồn tại, schema/mapping tương thích và restore point đã verify. Pending/resume tiếp tục chạy theo pin đã lưu, không theo default mới. Nếu pin/artifact thiếu, schema breaking, authority unavailable hoặc restore point absent/unverified thì dừng; không physical downgrade/reverse migration. T17 lab đã quan sát default B1 rollback giữ pending B2 pin và state, request mới đi B1, pending B2 resume đúng pin.

**Redrive:** preview trước; verify host authorization, tenant, committed ledger, exact failed intent, no live worker lease, receiver receipt/negative evidence, retention and dedup ID. Chỉ authorize existing intent qua API được hỗ trợ, với audit actor/reason; không tạo intent thứ hai. Nếu preview/authorize từ chối, receipt unresolved/untrusted, delivered, cross-tenant hoặc worker-held thì không thử lại. Không gửi trực tiếp từ CLI/script.

**Xác minh:** read-only observer so business/ledger/approval state bất biến; exact outbox ID/dedup ID/payload unchanged, attempt/audit tiến triển đúng; receiver store riêng xác nhận tối đa một effect theo dedup contract. Nếu không có bằng chứng receiver, coi tình trạng chưa rõ và giữ relay đóng.

**Mở lại:** sau successful reconciliation/receipt verification, kiểm quyền lại, worker lease clear, backlog/hold được phân loại, host + receiver + consumer đồng ý, incident lead ghi nhận. Với missing receipt/rewind ambiguity, chỉ escalation, không mở lại relay.

### 6. Quyền, credential rotation và bàn giao

**Chịu trách nhiệm/quyền:** security/credential owner rotate qua secret manager/host console được phê duyệt; host operator kiểm DB/app/migration/observer grants và file ACL; service owner kiểm soát kép mọi cấp quyền/redrive/restore. Tài liệu `host-operations.md` mô tả host-local credential reset/disable/recover và grant/revoke, nhưng đây không tự động rotate credential DB/receiver/OS.

**Thao tác/xác minh:** thu hồi credential cũ, cấp credential mới qua kênh secret riêng; cập nhật secret reference của host/receiver, restart/reconnect có kiểm soát; xác nhận quyền least-privilege và observer read-only bằng thao tác thực tế; xác nhận credential cũ bị từ chối mà secret không xuất hiện trong output/log. Với host-local account, dùng `python -m codology.host.console reset|disable|recover` qua terminal trusted theo [hướng dẫn host](host-operations.md#reset-disable-và-khôi-phục-credential); không thao tác trực tiếp SQLite authority/anchor. Nếu anchor mất/stale hoặc restore credential history không rõ, stop login và escalate owner; không tạo anchor mới để bỏ qua lịch sử.

**Dừng ngay nếu:** rotation không thể kiểm tra revoke cũ; ai đó yêu cầu gửi secret/tạo token thật cho lab; quyền observer có write; host authority stale/không truy cập; audit actor chỉ là nhãn tự khai nhưng được hiểu nhầm là xác thực danh tính.

**Bàn giao:** incident lead chuyển ticket cho service owner với timeline, run/target IDs, command/runner version, artifact/backup digest, state snapshots/check results, exact pending/UNKNOWN/quarantined IDs ở dạng đã giảm nhạy cảm, stop reasons, quyền/rotation status, owner từng boundary, quyết định và điều kiện mở lại. Người nhận xác nhận bằng văn bản. Không kèm raw payload, credential, DSN hoặc dump nhạy cảm.

**Mở lại:** chỉ sau khi credential cũ bị từ chối, credential mới và secret reference đã được xác minh trên đúng host/receiver, grants/observer rights được kiểm độc lập, authority không stale và người phê duyệt khác xác nhận bằng kênh đã duyệt; incident lead ghi rõ target, revision và phạm vi mở. Nếu không kiểm được revoke, observer có write, thiếu ACK/kênh hoặc chưa rõ authority, giữ admission/relay đóng và escalate.


## Diễn tập lab độc lập theo D4

Owner thật trong bảng dưới đây là điều kiện trước pilot, không phải điều kiện bắt đầu diễn tập lab. Lab vẫn phải có `lab-operator` và `lab-approver` là hai người/vai trò riêng; nhãn actor chỉ là metadata, không xác thực danh tính. Hướng dẫn từng bước, đường evidence riêng và giới hạn host được ghi tại [hướng dẫn operator độc lập T18](../../artifacts/sprint-11/workers/S11-T18-independent-operator-guide.md).

Lab-process control is the host operator's control of the runner-owned PostgreSQL and worker/receiver processes; verify the exercised stop/restart, role-gate and observer outcomes in the run-scoped T17 and recovery-lab outputs. This is a fixture operation, not a general deployment command. The redrive interface delegates current `effect.redrive` authorization to the host authorizer; the independent lab approver separately reviews the operator's plan and evidence artifact. Actor labels are metadata, not identity proof. Production host controls and real ticket/on-call integration remain environment-owner work before pilot; their absence does not fail the scratch lab.

Use `t18_isolated_recovery_labs.py` to direct the T07/T05/T14/T16/T15 lab outputs into a fresh T18-owned run directory; verify its before/after shared-path hashes are unchanged. Never restore old shared JSON from scratch components.


## Điều kiện trước pilot: phải điền bởi service owner

Không để TBD khi pilot bắt đầu. Một người chịu trách nhiệm chính, người thay thế và kênh escalation cho mỗi dòng; xác nhận quyền và giờ on-call. Đây là mục cần gán cho môi trường cụ thể, không phải owner đã được framework chỉ định.

| Owner bắt buộc | Tên/nhóm + thay thế | Quyền/kênh đã kiểm | Escalation/approval |
| --- | --- | --- | --- |
| Incident/service owner | **Chưa gán** | **Chưa xác nhận** | Backup, restore, rollback, reopen |
| Host/runtime + DB operator | **Chưa gán** | **Chưa xác nhận** | Admission/worker stop, DB, channel |
| Framework/on-call maintainer | **Chưa gán** | **Chưa xác nhận** | Ledger, pin, reconcile behavior |
| Consumer owner | **Chưa gán** | **Chưa xác nhận** | Pause/replay/reference preservation |
| Receiver/effect sink owner | **Chưa gán** | **Chưa xác nhận** | Receipt, dedup, retention, quarantine |
| Security/credential owner | **Chưa gán** | **Chưa xác nhận** | Rotation, revoke, secret channel |
| Independent observer/approver | **Chưa gán** | **Chưa xác nhận** | Read-only evidence, two-person approval |

## Lab commands và evidence

Chạy từ repository root với môi trường `uv` đã có dependency và đúng PostgreSQL 16.9/psycopg profile được dùng bởi các runner. Các lệnh bên trên là executable acceptance labs, không phải production operation CLI. Bằng chứng/giới hạn:

- [T07 restore/backup lab](../../artifacts/sprint-11/workers/S11-T07-A1.md) — report ghi nhận run gốc `restore_18156557c7`; shared JSON `artifacts/sprint-11/artifacts/postgres_restore_evidence.json` hiện là rerun `restore_6587f0a14c`, không phải bằng chứng JSON của run gốc. Path hiện tại không xác nhận file hoặc hash JSON gốc còn nguyên.
- [T10 artifact retention](../../artifacts/sprint-11/workers/S11-T10-A1.md) — channel retire/retain/pull/prune và pending reference retention.
- [T11 audit/provenance](../../artifacts/sprint-11/workers/S11-T11-A1.md), [T12 telemetry](../../artifacts/sprint-11/workers/S11-T12-A1.md) — telemetry không phải audit/commit/delivery proof.
- [T15 redrive](../../artifacts/sprint-11/workers/S11-T15-A1.md), [T16 receiver containment](../../artifacts/sprint-11/workers/S11-T16-A1.md), [T17 rollback](../../artifacts/sprint-11/workers/S11-T17-A1.md) — isolated loopback fixture only.

`UNKNOWN`, refusal, quarantine hay thiếu quyền là fail-closed outcome, không phải lab failure để tìm cách vượt qua. Không có manual ledger/approval/outbox/receipt edits trong drill; nếu runner yêu cầu sửa tay hoặc service thật, dừng và báo owner.
