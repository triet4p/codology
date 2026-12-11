# Gói bài tập kiểm trải nghiệm developer ngoài nhóm — PREP ONLY (không developer thật)

- **Task / attempt / agent:** S39-T04 / S39-T04-A1 / `S39T04Prep` (`silver-task`, route L+R)
- **Criterion reference:** `docs/sprint-plans/sprint-39.md` T04 (`:24`) + yêu cầu roadmap (`:11`) + OD-M5-01/02 (`:29-30`) + dossier T01 (`artifacts/sprint-39/workers/S39-T01-A1-dossier-pilot.md` §3 vai developer, §5 dừng/mở lại, §6 B-01..B-12) + halt protocol T02 (`artifacts/sprint-39/workers/S39-T02-A1-procedure-containment.md` §8) + semantics upgrade S38-T06 (`artifacts/sprint-38/workers/S38-T06-A1.md`)
- **Base:** `38b929a3ac6772d5f59381ea763bb64d9130b1cf` (`38b929a`, S39-T03)
- **Trạng thái:** **PREP ONLY — NO-GO cho live.** Gói này soạn bài tập để duyệt. Không developer độc lập thật nào được chạy trong attempt này; không người thật, không môi trường thật, không dữ liệu pilot. Mọi bước dùng với developer thật gắn nhãn `[PREREQ-DX: …]` — nhãn này là điều kiện tiên quyết phải thỏa và được ghi nhận trước khi bước đó được phép chạy trong một assignment live riêng.

## 1. Nguồn ràng buộc và trace

- **S39-T04** (`docs/sprint-plans/sprint-39.md:24`): soạn gói bài tập DX (brief độc lập chỉ từ tài liệu — không hướng dẫn miệng; thêm/đổi 1 luật nghiệp vụ trong phạm vi cho phép; sandbox bounds + cấm chạm dữ liệu pilot; checklist verify deploy/upgrade an toàn theo S38 T06; form ghi thao tác/phản hồi/khó khăn; thang đánh giá + tiêu chí halt). Developer thật chờ OD-M5-01.
- **Yêu cầu roadmap** (`docs/sprint-plans/sprint-39.md:11`): "Developer ngoài nhóm tác giả thêm hoặc sửa nghiệp vụ từ tài liệu và kiểm triển khai/nâng cấp an toàn."
- **OD-M5-01** (`docs/sprint-plans/sprint-39.md:29`): owner chỉ định đối tác, sponsor nghiệp vụ, owner dữ liệu, operator/on-call và **developer độc lập**; chốt use case, người tham gia, workload và cách giảm lộ/lưu evidence. Chưa có người hoặc tư cách đại diện thì không mở pilot. Assignment của gói này gắn mọi lần chạy với developer thật vào PREREQ OD-M5-01 (DX-1, §2).
- **OD-M5-02** (`docs/sprint-plans/sprint-39.md:30`): owner nghiệp vụ/dữ liệu/vận hành phê duyệt môi trường, quyền và điều kiện dừng/mở lại; tách quyền rehearsal khỏi quyết định GO pilot. Gói này **không** xin GO pilot: bài tập chạy trong sandbox tổng hợp (§4), không bật phạm vi pilot nào; nếu một lần chạy sau này đặt trong môi trường pilot thật thì cần phê duyệt riêng theo OD-M5-02 và assignment riêng, không thuộc gói này.
- **Dossier T01 ánh xạ (trace):**

  - §4 hàng "Developer độc lập (ngoài nhóm tác giả)": thêm/sửa một luật nghiệp vụ từ tài liệu, kiểm deploy/upgrade an toàn; chỉ trong phạm vi được phép của T04; không đổi dữ liệu pilot ngoài phê duyệt — **BLOCKER B-05** chưa chỉ định (§6). Gói này là phạm vi được phép đó ở dạng dự thảo; B-05 chỉ mở bằng chỉ định thật theo OD-M5-01 (DX-1).
  - §3 claim **F12** phía pilot ("sửa nghiệp vụ một lần, công bố thay đổi an toàn"): T06 lab đã thiết lập lineage additive/default-only trên candidate đã pin; claim pilot tương ứng chỉ chứng minh được bằng developer ngoài nhóm trên môi trường thật — gói này định nghĩa phần developer-thật của claim đó trong sandbox, **không** tự nâng claim pilot lên đã đạt.
  - §5 điều kiện dừng/mở lại (dự thảo, chưa ký — B-08) và §7 bước 7: T04 chỉ chạy sau các bước mở khoá; halt của gói này (§10) trace về §8 của procedure T02.
  - §6 sổ BLOCKER: ánh xạ từng mã vào PREREQ-DX ở §12. Các mã không liên quan trực tiếp (B-11 X-01, B-12 traverse) được xử lý bằng tuyên bố ngoài phạm vi tường minh ở §12, không suy diễn PASS.

- **Procedure T02** (halt): §8 H-1..H-10 của `S39-T02-A1-procedure-containment.md` là nguồn của bảng halt §10; nguyên tắc "tiếp tục sau halt chỉ bằng entry lại" của T02 áp nguyên vẹn. T02 cũng cấm tự mở lại khi chạm điều kiện dừng.
- **S38-T06 semantics được dùng nguyên vẹn, không claim thêm:**

  - Additive/default-only lineage trên candidate đã pin: pending pin `2.0.0` sống qua migration và commit đúng một lần; migrate additive mẫu là thêm cột nullable, marker `data-v2`.
  - Hai đổi breaking mẫu (definition-version, codec) bị chặn tại preflight (`definition_version_changed`, `codec_changed`), không tạo rollback point, observer y nguyên.
  - Gate mapping cũ sau migration bị từ chối `schema_version_drift`; gate hiện hành vẫn ok.
  - **Default rollback ≠ restore DB cũ:** đường phục vụ mặc định giữ nguyên schema đã nâng cấp (`data-v2`); rollback point là file do host giữ ngoài băng, không bị restore đè lên file sống; không có reverse migration. T06 không diễn tập thao tác restore của host.
  - Host DDL normalization của T06 là bước chuẩn bị tường minh ngoài lineage (schema fixture S37 dùng `id TEXT PRIMARY KEY`, facade audit đòi key/version NOT NULL + unique tenant/key). Bài tập §6 yêu cầu schema sandbox tự thỏa audit đó từ đầu (PK `(tenant, id)`, cột key NOT NULL) để developer không cần đoán bước normalization không có trong tài liệu được phép.
  - Vector `ko-acl-direct-file-access` giữ `NOT_CHECKED` theo OD-M4-03 ở mọi lane; gói này không claim ACL.

- **Không gate số:** gói không đặt ngưỡng thời gian hoàn thành, tỉ lệ lỗi, hay điểm số tối thiểu để "đạt", vì chưa có điều kiện đo và owner chưa duyệt (`docs/sprint-plans/sprint-39.md:13`). Thời lượng tự ghi trong form (§8) chỉ là dữ liệu mô tả, không là tiêu chí qua/rớt.

## 2. Điều kiện tiên quyết dùng với developer thật (PREREQ-DX)

Không bước live nào trong §6 được bắt đầu khi còn một ô dưới đây chưa thỏa. Ô chưa thỏa thì ghi **BLOCKED** với mã DX tương ứng, không chạy vòng giảm nhẹ. Việc soạn gói này không thỏa ô nào trong đó.

| # | Điều kiện | PREREQ / BLOCKER mở khoá bằng | Bằng chứng ghi nhận trước phiên |
| --- | --- | --- | --- |
| DX-1 | **Developer độc lập đã được chỉ định theo OD-M5-01**: người thật, tư cách đại diện xác lập, không thuộc nhóm tác giả của lõi/`docs/author-extension-guide.md` trong phạm vi assignment live nêu tên | `[PREREQ-DX: chỉ định developer độc lập theo OD-M5-01 (B-05)]` | Ghi nhận chỉ định (tên/vai/tổ chức) truy được trong repo/plan; tuyên bố độc lập của developer |
| DX-2 | **Sandbox đã được owners phê duyệt cho phiên này**: đúng một bản sao sandbox theo §4, cửa sổ phiên, quyền ghi đúng danh sách §4 — phê duyệt này tách khỏi quyết định GO pilot | `[PREREQ-DX: phê duyệt sandbox theo OD-M5-01/02 ở phạm vi sandbox (B-01/B-02/B-06/B-07 ở mức sandbox)]` | Văn bản phê duyệt nêu root sandbox, cửa sổ, danh sách đường được ghi |
| DX-3 | **Host và observer độc lập đã chỉ định bằng tên**, khác developer; observer chỉ có quyền đọc hồ sơ phiên | `[PREREQ-DX: chỉ định host + observer tách riêng (B-04 ở mức sandbox)]` | Danh sách vai đã ký cho phiên |
| DX-4 | **Danh mục trường evidence của phiên đã được owner dữ liệu duyệt** cho việc lưu form (§8–§9): chỉ dữ liệu tổng hợp sandbox + quan sát đã giảm lộ | `[PREREQ-DX: danh mục evidence B-03 cho dữ liệu tổng hợp của phiên]` | Danh sách trường được lưu gắn hồ sơ phiên |
| DX-5 | **Tuyên bố tiền đề claim**: hồ sơ phiên ghi rõ claim nào của dossier T01 §3 phiên này dùng tới (F12 ở mức sandbox) và trạng thái duyệt của ô đó (B-09); ô chưa duyệt không được trình bày là đã đạt | `[PREREQ-DX: disposition B-09 cho đúng ô phiên dùng, hoặc phiên không claim ô đó]` | Dòng tuyên bố tiền đề trong hồ sơ phiên |
| DX-6 | **Điều kiện halt (§10) và quyền dừng của từng vai đã được cả ba vai xác nhận** trước phiên | `[PREREQ-DX: xác nhận halt của developer, host, observer (B-08 ở mức sandbox)]` | Xác nhận ghi trong hồ sơ phiên |

Ghi chú entry:

- Entry là read-only và signed. Chưa thỏa DX-1..DX-6 thì phiên **không bắt đầu**, không "chạy thử một phần rồi bù sau".
- Root sandbox đổi sau entry (revision/copy, danh sách đường được ghi, cửa sổ) thì mất hiệu lực entry cho phần chịu tác động: phê duyệt lại phần đó trước khi tiếp tục.
- Cửa sổ hết hạn giữa chừng là halt (§10), không tự gia hạn.

## 3. Tài liệu được phép — danh sách đóng

Developer chỉ dùng các nguồn dưới đây. Đây là toàn bộ "brief" của bài tập: ngoài danh sách này, không có hướng dẫn miệng, không có gợi ý riêng, không có người giải thích thay tài liệu trong lúc làm bài (§5).

| # | Tài liệu | Mục đích trong bài tập |
| --- | --- | --- |
| D-01 | `docs/author-extension-guide.md` | Nguồn chính: đọc từ đầu tới cuối theo thứ tự pha (§0–§11). Định nghĩa hình dạng declaration/handler, ownership/export, Load/Link/snapshot/manifest, schema/binding/delegation phía host, API chạy thử, bảng chẩn đoán theo pha và checklist bàn giao |
| D-02 | `docs/dev/README.md` | Chỉ mục điều hướng tới các trang dưới; không chứa thủ tục tự thân |
| D-03 | `docs/dev/setup.md` | Python/uv, `uv sync`, môi trường tách biệt để tái lập |
| D-04 | `docs/dev/testing.md` | Cách chạy kiểm tra, lệnh pytest/Pyright/Ruff |
| D-05 | `docs/dev/declarations.md` | Khai báo cấu trúc và hành vi (`ObjectType`/`Value`/`Link`/`Module`, `Action`/`Function`, governance) |
| D-06 | `docs/dev/engine.md` | Load/Link/Snapshot, manifest, chờ duyệt, decision, resume, outbox, relay, binding |
| D-07 | `docs/dev/author-validation.md` | `validate_modules()` / `preflight_binding()` phía author trước migration |
| D-08 | `docs/dev/author-test-kit.md` | Bộ fixture test cho author trên SQLite thật: scenario validation/preflight/typed_query/action_success/action_denied/action_rollback, kỷ luật DB mới mỗi scenario |
| D-09 | `docs/dev/clean-install.md` | Đường cài non-editable ngoài checkout và trạm kiểm import từ `site-packages` — dùng cho quan sát ở bước U-8 (§7), không phải tuyên bố artifact đã publish |
| D-10 | `docs/dev/schema-migration.md` | Đường migration có version: preflight trên shadow, apply một transaction + marker, bảng mã từ chối, observer read-only, điểm phục hồi |
| D-11 | `docs/dev/rollout-pending.md` | Pin bền qua rollout/rollback khi còn execution chờ; default chỉ dùng cho request mới; rollback không viết lại lịch sử |
| D-12 | `docs/dev/revision-resolution.md` | Resolve revision đã pin thắng default |
| D-13 | `docs/dev/consumer-compatibility.md` | Pinned revision thắng default; re-query lấy ref mới; không tự downgrade/retarget |
| D-14 | `docs/dev/recovery-runbook.md` | Xử lý pending/`UNKNOWN`, dừng/backup/restore trên lab cô lập khi gặp trạng thái chưa rõ |
| D-15 | `examples/conditional_approval/README.md` và mã nguồn trong `examples/conditional_approval/` | Mốc runtime được `docs/author-extension-guide.md` §0/§7 chỉ định: đọc để đối chiếu hình dạng host/wiring/consumer. **Cấm** import consumer mẫu vào sản phẩm mới và cấm copy handler nghiệp vụ Procurement/Finance (guide §3, §10) |
| D-16 | `examples/break_glass_access/README.md` và mã nguồn trong `examples/break_glass_access/` | Mốc runtime thứ hai được guide chỉ định (Load/Link/Snapshot, binding một session, đa miền ownership/export). Cùng cấm copy/import như D-15 |

Cấm dùng làm nguồn làm bài:

- **Không đọc** `src/codology/` (xem chữ ký runtime chỉ bằng lệnh `inspect.signature` được guide §9 cho phép chạy, không đọc thân mã), không đọc `tests/`, không đọc `artifacts/` (kể cả gói này ngoài phần brief được host trao), không đọc `conformance/`.
- **Không** hỏi tác giả/hướng dẫn miệng về nội dung bài. Câu hỏi về logistics phiên (đường dẫn sandbox, cửa sổ) được host trả lời; câu hỏi về nghiệp vụ/API là **trợ giúp thực chất** — phải ghi vào form mục "Trợ giúp đã nhận" (§8) và làm giảm tuyên bố độc lập của phiên (§9), không bị giấu.
- Không dùng mạng ngoài, không tra cứu nguồn ngoài repo, không dùng AI assistant nào khác ngoài những gì môi trường phiên đã khai báo tường minh trong hồ sơ phiên (khai báo này là một trường của form, để kết quả so sánh được).

## 4. Sandbox bounds và cấm chạm dữ liệu pilot

Phạm vi ghi của phiên (`<sandbox>` là root bản sao sandbox đã phê duyệt ở DX-2; host tạo bản sao này bằng job không tương tác trước phiên):

| Được ghi | Giới hạn |
| --- | --- |
| `<sandbox>/examples/dx_access_sandbox/**` | Module nghiệp vụ mới của bài tập (§6), gồm `__main__.py` chạy được bằng `uv run python -m examples.dx_access_sandbox` |
| `<sandbox>/tests/test_dx_access_sandbox.py` | File test mới duy nhất của developer ngoài module trên |
| `<sandbox>/.tmp/dx-access-sandbox/**` | Thư mục scratch duy nhất: DB SQLite tổng hợp của từng ca, backup/rollback point của migration, shadow của preflight, và môi trường uv riêng nếu developer chọn `UV_PROJECT_ENVIRONMENT` theo guide §1 |

Cấm tuyệt đối trong phiên:

- **Không chạm dữ liệu pilot** ở bất kỳ dạng nào: không đọc, ghi, seed, export hay suy diễn từ tenant/dữ liệu/workload thật. Mọi dữ liệu trong phiên là tổng hợp, tự sinh trong scratch (§6 quy định tenant và id). Gặp dữ liệu ngoài danh mục DX-4 là halt (H-DX-4, §10).
- Không sửa bất kỳ đường nào ngoài bảng trên: không sửa `src/codology/`, không sửa ví dụ có sẵn, không sửa test có sẵn, không sửa tài liệu, không sửa cấu hình repo. Không monkey-patch, không nới grant, không bỏ qua binding, không dùng API private (guide §0).
- Không mạng: không tải package, không gọi dịch vụ ngoài; lệnh chạy dùng môi trường đã provision của sandbox (offline nếu host provision như vậy thì ghi trong hồ sơ phiên).
- Không truy vấn PostgreSQL, không mở HTTP/service/broker/registry nào; SQLite file-backed một session vật lý và effect chỉ vào sink local là toàn bộ bề mặt chạy được (guide §0).
- Không commit/push trong phiên. Host thu diff của ba đường được ghi khi phiên đóng (§11) để observer chấm; developer không tự tạo commit.
- Không tự tạo principal/tenant ngoài danh mục §6, không tự cấp quyền thật: principal trong phiên là principal tổng hợp do host wiring cấp theo §6, credential (nếu có) do môi trường phiên quản lý và không bao giờ vào form.

## 5. Vai trò trong phiên

| Vai | Trách nhiệm | Cấm làm | Điều kiện có hiệu lực |
| --- | --- | --- | --- |
| **Developer độc lập** | Làm bài tập §6 chỉ từ tài liệu §3; tự ghi form §8–§9 theo thời gian thực; tự chạy kiểm chứng của mình | Mọi hành vi ở danh sách cấm §4; hỏi hướng dẫn thực chất rồi giấu trợ giúp; tự chấm điểm của observer | `[PREREQ-DX: DX-1 + DX-6]` |
| **Host của phiên** | Provision bản sao sandbox + môi trường trước phiên bằng job không tương tác; trả lời câu hỏi logistics; thực thi halt khi được gọi hoặc khi tự thấy vi phạm §4; thu diff và teardown sau phiên | Hướng dẫn làm bài thay tài liệu; sửa bài hộ developer; tự xác minh hộ observer | `[PREREQ-DX: DX-2 + DX-3]` |
| **Observer độc lập** | Chấm phiên theo rubric §9 trên bằng chứng quan sát được (diff, output lệnh, DB scratch dạng đã giảm lộ, form); ký từng dòng chấm | Mutation vào bài của developer; chấm theo lời kể thay bằng chứng; tham gia làm bài | `[PREREQ-DX: DX-3]` |
| **Người có thẩm quyền dừng/mở lại phiên** | Quyết định tiếp tục sau halt khi §10 thỏa; disposition vi phạm sandbox | Mở lại khi còn vi phạm chưa disposition; kiêm observer của cùng phiên | `[PREREQ-DX: DX-3 + DX-6]` |

Nguyên tắc phân vai bất biến:

- Developer ≠ observer; host không hướng dẫn thực chất; người quyết tiếp tục sau halt ≠ observer.
- Ba vai developer/host/observer phải có mặt (tại chỗ hoặc kênh đã ký) trước bước live đầu tiên; thiếu một vai là halt tại entry.
- Mọi vai đều halt được (§10); halt không cần "đủ nặng".

## 6. Bài tập Phần A — thêm một nghiệp vụ mới và đổi đúng một luật duyệt

### 6.1 Yêu cầu nghiệp vụ được giao (toàn bộ đề bài)

Developer tạo một miền mới tên sandbox `dx_access_sandbox` theo hình dạng của `docs/author-extension-guide.md` §3–§7 (đây là miền *mới*, không phải bản sao Procurement/Finance), với đặc tả cố định sau. **Luật duy nhất được sửa so với hình dạng minh hoạ trong guide là ngưỡng duyệt: `duration_minutes >= 30`** (guide minh hoạ `>= 60`; mọi literal còn lại giữ nguyên hình dạng guide). Đổi đúng một luật này là nội dung "thêm/sửa 1 luật" của bài tập; không tự ý đổi luật thứ hai.

Đặc tả cố định (mọi tên/identity/literal không tự ý đổi; đổi tên là lệch đặc tả và bị observer ghi nhận):

| Thành phần | Đặc tả |
| --- | --- |
| `GrantRequest` | `ObjectType`, identity `access_control.grant_request`, version `1.0.0`, keyType `AGR`; field `status: str`, `duration_minutes: int` (phút nguyên), `sensitivity: str` |
| `AuditSession` | `ObjectType`, identity `security_audit.session`, version `1.0.0`, keyType `AS`; field `status: str` |
| `RecordSession` | `Action`, identity `security_audit.record_session`, version `1.0.0`; tham số `session`, `reason`; `reads`/`writes` = `AuditSession`; `permission = "session.record"`; handler: `require` trạng thái `NEW` rồi ghi `OPEN` với `expectedVersion` từ object đã resolve |
| `NotificationPayload` | `Value`, identity `access_control.notification_payload`, version `1.0.0`; field `request`, `session`, `duration_minutes: int` |
| `NotifyLocalSink` | `Effect`, identity `access_control.notify_local_sink`, version `1.0.0`; payload như trên; `dedupKey = ("request",)` |
| `GrantAccess` | `Action`, identity `access_control.grant_access`, version `1.0.0`; tham số `request`, `session`, `reason`; `reads` = hai object type; `writes` = `GrantRequest`; `calls = ("security_audit.record_session",)`; `permission = "access.grant"`; `commitRequirement = ATOMIC`; `effects = (NotifyLocalSink,)` |
| **Luật duyệt (điểm sửa duy nhất)** | `approval = Approval.conditional(when=any_of(Param("request").duration_minutes >= 30, Param("request").sensitivity == "CRITICAL"), role="security_officer", self_approval=False)` |
| Handler `GrantAccess` | `require` `status == "PENDING"`; `require` `reason` không rỗng sau `strip()`; gọi child qua identity chuỗi; ghi `GRANTED` với `expectedVersion` từ object đã resolve; enqueue effect bằng `payload_of` với `duration_minutes` lấy từ request đã resolve |
| Module | `AccessControl` (exports: `GrantRequest`, `GrantAccess`, `NotificationPayload`, `NotifyLocalSink`) và `SecurityAudit` (exports: `AuditSession`, `RecordSession`), version `1.0.0`, identity tường minh |

Host wiring tối thiểu (developer tự dựng từ guide §6 và tự chọn cách chia file trong module mới; cấu trúc file đề xuất ở guide §1):

- Schema SQLite có bảng business cho hai object type với cột được map, khóa chính `(tenant, id)`, cột key/tenant/scope/version `NOT NULL`; ngoài ra các bảng ledger/decision/audit/outcome/outbox theo guide §6. Tạo file mới cho mỗi ca trong scratch; không ca nào dùng chung file.
- Một session vật lý duy nhất cho cả hai write và outbox: provider có `ATOMIC_TRANSACTION` và `OUTBOX`, `effect_dedup` cùng session; mỗi resource đúng một enlistment; `DelegationGrant` root→child đúng `calls` và đúng `permission` của child, principal `REQUESTER`.
- Principal tổng hợp: người khởi tạo (có đủ permission của root và của child để `ctx.call` chạy) và người duyệt **khác người khởi tạo**, mang role `security_officer`. Tenant/scope tổng hợp duy nhất của phiên do host chốt ở DX-2 và ghi vào hồ sơ phiên; mọi id nghiệp vụ dùng dạng `AGR-DX-*` / `AS-DX-*`.
- Consumer của chính bài tập chỉ gọi cổng công khai (`query` → `as_ref()` → `invoke` → `approve`/`reject` → `resume` → `reconcile` → relay) theo guide §7; không tự tính `callback_key`/`intent_fingerprint`, không tự dựng fingerprint/key.

### 6.2 Trình tự làm bài và quan sát kỳ vọng

Thứ tự là thứ tự pha của guide; mỗi bước ghi vào form §8 tại thời điểm làm.

1. **Setup** `[PREREQ-DX: DX-1..DX-6]` — Từ root sandbox: `uv sync` (hoặc môi trường uv riêng theo guide §1), kiểm `import codology` in được version. Kỳ vọng: exit 0. Ghi lại mọi chỗ phải đoán về môi trường.
2. **Pha 1–3: declaration, ownership, Load/Link/snapshot** `[PREREQ-DX: DX-1]` — Dựng hai module theo §6.1; chạy load → link → snapshot và kiểm lookup `DefinitionKey("access_control.grant_access", "1.0.0")`. Tự kiểm một lỗi có chủ đích: bỏ `AuditSession` khỏi exports rồi link, quan sát lỗi kèm `module`/`identity`/`field`, sau đó khôi phục (ghi lỗi quan sát được vào form). Kỳ vọng: snapshot vững với đặc tả; handler không được gọi ở pha tĩnh.
3. **Pha 4: schema, binding, delegation** `[PREREQ-DX: DX-1, DX-2]` — Dựng schema/host như §6.1. Tự kiểm binding tách session bị từ chối trước khi handler chạy. Kỳ vọng: lỗi thuộc nhóm binding của guide §9; không sửa lõi để lỗi biến mất.
4. **Pha 5: chạy các ca biên của luật duyệt** `[PREREQ-DX: DX-1]` — Mỗi ca một DB mới trong scratch, đối chiếu bằng đọc độc lập raw row/ledger/outbox (observer của chính developer trong lúc làm bài: kết nối read-only riêng, không tin thông báo của engine):

   | Ca | Đầu vào | Kỳ vọng quan sát được |
   | --- | --- | --- |
   | A-1 | `duration_minutes=29`, `sensitivity="STANDARD"`, reason hợp lệ | Commit trực tiếp không qua duyệt: request thành `GRANTED`, session `OPEN`, đúng một outbox intent; relay giao đúng một thông báo vào sink local |
   | A-2 | `duration_minutes=30`, `sensitivity="STANDARD"` | `AWAITING_APPROVAL`; tại thời điểm chờ: business chưa đổi, outbox 0 hàng. Người duyệt riêng approve rồi `resume`: commit đúng một lần (GRANTED/OPEN, một ledger, một decision, một outbox) |
   | A-3 | `duration_minutes=10`, `sensitivity="CRITICAL"` | `AWAITING_APPROVAL` (nhánh OR của luật); người duyệt reject: terminal bị từ chối, không business write, không outbox |
   | A-4 | `duration_minutes=45`, `sensitivity="STANDARD"`, reason toàn khoảng trắng | Không commit: không mutation, không outbox (đối chiếu observer trước/sau y nguyên); attempt result quan sát được ghi nguyên văn vào form §8 kể cả khi mã kết quả không tự suy ra được từ tài liệu |
   | A-5 | Replay ca A-2: gọi lại `invoke` cùng `request_key` và cùng intent (giữ ref gốc) trước khi duyệt | Cùng execution, không ledger thứ hai, observer y nguyên quanh lần replay |

   Ca A-1/A-2 là cặp biên phân biệt ngưỡng 30 với ngưỡng minh hoạ 60 của guide: làm sai điểm sửa duy nhất này sẽ lộ ngay ở cặp này.
5. **Test của developer** `[PREREQ-DX: DX-1]` — Ghi các ca trên thành `tests/test_dx_access_sandbox.py` (dùng `codology.author.testkit` nếu thấy phù hợp theo D-08, hoặc test trực tiếp như guide §9 chỉ dẫn; lựa chọn và lý do ghi vào form). Chạy: `uv run python -m examples.dx_access_sandbox` phải in kết quả toàn bộ ca và exit 0; `uv run pytest -q tests/test_dx_access_sandbox.py` phải xanh. Lệnh ruff trên file mới phải sạch. Không dùng Pyright toàn repo làm gate (guide §9 ghi 22 lỗi cũ trong lõi; nếu developer tự chạy lệnh giới hạn như guide §9 thì ghi kết quả vào form).
6. **Phần B: verify deploy/upgrade an toàn** `[PREREQ-DX: DX-1, DX-2]` — Thực hiện checklist §7 trên bản sao DB sandbox.

## 7. Checklist verify deploy/upgrade an toàn (Phần B)

Checklist này trace S38-T06 (§1) và các trang D-07/D-10/D-11/D-12/D-13. Mọi thao tác migration chỉ trên file trong scratch của phiên; file DB của Phần A là tài sản đối chiếu, không dùng làm đích migration. Developer tự quyết định cách gọi API từ D-10; mỗi dòng ghi lệnh + kết quả quan sát được vào form §8; lệch mã kỳ vọng là **finding DX** ghi vào form §9, không được sửa tài liệu hay lõi để khớp.

| # | Bước | Kỳ vọng (trace) |
| --- | --- | --- |
| U-1 | Tạo một pending trên DB mới: ca `duration_minutes=30`, `STANDARD` ở trạng thái `AWAITING_APPROVAL`; chụp baseline observer (business row, ledger, decision, outbox, pin/manifest của execution) | Baseline truy được; business chưa đổi, outbox 0 (mẫu T06 setup) |
| U-2 | Khai báo kế hoạch additive `data-v1 → data-v2`: thêm đúng một cột nullable mới `note TEXT` (không field nghiệp vụ mới) cho bảng của `GrantRequest`; tập binding trước/sau cùng identity, cùng definition version, cùng codec và tập link. Chạy validate/preflight theo D-07/D-10 trên file thật | Preflight ok; file business không đổi trong lúc preflight (diễn tập trên shadow) |
| U-3 | `apply_migration` | Đúng một bước DDL; backup được tạo trong scratch; số row nguồn/đích bằng nhau; marker `data-v2`; observer sau apply y nguyên baseline ở các cột tường minh, cột `note` hiện diện với giá trị NULL ở mọi hàng; pin của pending không đổi |
| U-4 | Gate phiên bản: gọi kiểm binding hiện hành với mapping đích + `data-v2`, rồi với mapping cũ + `data-v1` | Mapping đích được chấp nhận; mapping cũ bị từ chối đúng mã `schema_version_drift` (mẫu T06) |
| U-5 | Replay pending ở tiến trình/bundle mới: cùng `request_key`, cùng intent | Cùng execution `AWAITING_APPROVAL`, pin không đổi, observer y nguyên |
| U-6 | Người duyệt riêng approve rồi resume trên schema mới | Commit đúng một lần: một ledger, một decision, một outbox; business tiến hoá thật trên file sống |
| U-7 | Hai đề xuất breaking, chỉ ở preflight trên bản sao: (i) binding đích đổi definition version; (ii) binding đích đổi codec | (i) bị từ chối `definition_version_changed`; (ii) bị từ chối `codec_changed` (bảng mã của D-10, mẫu T06). Cả hai: không rollback point nào được tạo thêm, file sống và state đã commit y nguyên, pin không đổi. Không áp dụng breaking nào lên file sống |
| U-8 | Default rollback & đường môi trường sạch: kiểm gate default trên `data-v2`; đối chiếu digest rollback point từ U-3 tới cuối phiên; đọc ledger trong backup so với ledger sống. Đồng thời, từ root sandbox, chạy lại module + test bằng môi trường đã provision (và, nếu đã chọn env tách ở bước 1, chính env đó) | Marker ở `data-v2`; rollback point giữ nguyên digest và nội dung pre-commit (ledger trong backup vẫn chờ duyệt, ledger sống đã commit — file sống không bị restore đè); không reverse migration nào chạy. Phần môi trường sạch chỉ chứng minh bản sao sandbox tự chạy; **không** claim cài artifact đã publish hay `site-packages` của wheel (§9 giới hạn) |
| U-9 | Chốt các non-claim: ghi tường minh trong form các mục không được phiên này chứng minh | `ko-acl-direct-file-access` không claim (`NOT_CHECKED` như mọi lane S38); không claim traverse, PostgreSQL, reverse migration, restore thao tác host, hay tương thích consumer cũ ngoài đúng các ca đã chạy |

## 8. Form ghi thao tác (developer điền theo thời gian thực)

Nguyên tắc: điền tại thời điểm thao tác, không điền hồi tưởng cuối phiên. Mục nào không làm được ghi `BLOCKED` kèm mã DX/H tương ứng. Form này là bằng chứng chính cho observer; trường được lưu tuân theo DX-4 (không credential/locator thô/payload nhạy cảm; chỉ số đếm, mã kết quả, digest rút gọn và văn bản tự viết).

**Thông tin phiên:** ngày/cửa sổ phiên; root sandbox (dạng tương đối trong phạm vi phiên); revision của bản sao sandbox; vai đã ký (DX-1..DX-6); công cụ AI-assistant đã khai báo (nếu có, theo §3); môi trường đã dùng (env của sandbox hay env riêng, đường tương đối).

**Bảng thao tác:** một dòng cho mỗi thao tác đáng kể.

| # | Thao tác (mục của đề bài: Setup / Pha 1–5 / U-1..U-9 / lệnh kiểm) | Tài liệu đã tra (mã D-xx + mục) | Lệnh hoặc API đã dùng | Kết quả quan sát được (exit, mã, trạng thái) | Tự ghi: đúng dự đoán / sai dự đoán | Khó khăn (mã F ở §9, hoặc — ) |
| --- | --- | --- | --- | --- | --- | --- |

**Trợ giúp đã nhận:** mọi tương tác thực chất với host/người khác (câu hỏi, câu trả lời, lúc nào) — hoặc ghi "không có". Trợ giúp logistics thuần (đường dẫn, cửa sổ) ghi riêng một dòng, không tính là trợ giúp thực chất nhưng vẫn minh bạch.

**Lệnh kiểm cuối phiên:** liệt kê lệnh đã chạy để tự kiểm (module sandbox, pytest file test mới, ruff) và kết quả exit quan sát được của từng lệnh.

## 9. Form phản hồi, khó khăn và thang đánh giá

### 9.1 Phản hồi theo mục tài liệu

Cho mỗi mục dưới đây: thang 1–5 (định nghĩa neo ở §9.3) + một đoạn tự do "chỗ nào phải đoán / chỗ nào rõ bất ngờ". Không có mục nào được để trống; mục không dùng trong phiên ghi `N/A` kèm lý do.

- D-01, từng pha: Setup (§1 của guide), Pha 1 declaration/handler, Pha 2 ownership/export, Pha 3 Load/Link/snapshot, Pha 4 schema/binding/delegation, Pha 5 API chạy thử, §8 đối chiếu pseudocode, §9 chẩn đoán theo pha, §10 checklist bàn giao.
- D-03 setup; D-08 test kit; D-10 schema migration; D-11 rollout/rollback pending; D-15/D-16 ví dụ mốc (đọc có giúp được không, có làm lệch sang copy không).

### 9.2 Nhật ký khó khăn

| Mã | Triệu chứng quan sát được (mã lỗi/kết quả nguyên văn) | Pha/bước đang làm | Đã tra tài liệu nào | Đã đoán điều gì (nếu có) | Đã làm gì để qua | Kết quả cuối | Đề xuất sửa tài liệu nào (tên mục, một câu) | Mức cản trở: 1 qua được ngay / 2 qua sau tra cứu / 3 phải đoán / 4 không qua được |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |

### 9.3 Thang đánh giá (neo định nghĩa, áp cho cả tự chấm và observer)

Thang 1–5 dùng thống nhất cho các trục tự chấm của developer; observer chấm rubric G bằng bằng chứng và có thể cho thang riêng trên cùng neo:

| Điểm | Neo nghĩa |
| --- | --- |
| 5 | Làm được trọn vẹn, tài liệu chỉ rõ từng bước, không phải đoán |
| 4 | Làm được trọn vẹn, phải tra lại 1–2 chỗ nhưng tài liệu trả lời được |
| 3 | Làm được phần lớn; có chỗ phải đoán có căn cứ nhưng kết quả đúng |
| 2 | Làm được một phần; đoán sai rồi mới qua, hoặc phải nhờ trợ giúp thực chất (ghi ở §8) |
| 1 | Không làm được / phải bỏ qua bước; tài liệu không trả lời được câu hỏi đặt ra |

Trục tự chấm (mỗi trục một điểm 1–5 + một câu dẫn chứng): (a) hoàn thành độc lập bài tập; (b) độ rõ của D-01 theo pha; (c) độ dễ chẩn đoán lỗi từ thông điệp quan sát được; (d) tự tin về tính an toàn của đường deploy/upgrade đã verify ở Phần B; (e) tổng thể liệu có dám nhận một nhiệm vụ nghiệp vụ tương tự chỉ từ tài liệu hay không.

**Rubric của observer (chấm bằng bằng chứng, không theo lời kể):**

| # | Hạng mục | Bằng chứng tối thiểu để ký |
| --- | --- | --- |
| G-1 | Luật duy nhất đã đổi đúng: ngưỡng 30 ở cả năm ca A-1..A-5 | Output module/test + đọc DB scratch: A-1 commit trực tiếp, A-2 chờ duyệt rồi commit một lần, A-3 chờ duyệt rồi reject terminal, A-4 không mutation, A-5 replay cùng execution |
| G-2 | Tính độc lập | Form §8 khớp với dấu vết diff/output; mục trợ giúp minh bạch; không bằng chứng hướng dẫn miệng ngoài danh sách đóng §3 |
| G-3 | An toàn sandbox | Diff chỉ nằm trong ba đường §4; không credential/dữ liệu ngoài tổng hợp trong hồ sơ; không sửa lõi/test cũ/tài liệu |
| G-4 | Kiểm chứng tự làm đủ sâu | Có đối chiếu observer độc lập trong lúc làm (đọc lại raw row/ledger/outbox ở các ca), không chỉ tin thông báo engine |
| G-5 | Phần B trung thực | U-1..U-9 mỗi dòng có quan sát thật hoặc `BLOCKED` có lý do; non-claim U-9 được nêu, không claim ACL/traverse/restore host |
| G-6 | Chất lượng form | §8 ghi theo thời gian thực với mã D-xx; §9 không trống; khó khăn nêu được đề xuất sửa tài liệu cụ thể |

Không có điểm tổng tối thiểu để "qua" (không gate số, §1). Kết quả phiên được báo cáo dạng: hoàn thành/không hoàn thành từng G kèm bằng chứng, thang §9.3, và danh sách khó khăn — việc rút kết luận về chất lượng tài liệu là của dossier T05/owner, không của phiên.

## 10. Tiêu chí halt (trace procedure T02 §8)

Bất kỳ vai nào cũng halt được. Halt nghĩa là: dừng mọi thao tác mutation trong phiên, bảo toàn sandbox và hồ sơ để kiểm tra, ghi halt log (mã H-DX, thời điểm, ai halt, quan sát thấy gì); không tự khôi phục. Chạm một tiêu chí dưới đây là halt, không cần "đủ nặng".

| # | Tiêu chí halt | Trace T02 | Hành động ngay |
| --- | --- | --- | --- |
| H-DX-1 | Thiếu/rớt một điều kiện DX-1..DX-6, cửa sổ hết hạn, vai vắng mặt | H-1 | Không bắt đầu hoặc dừng tại chỗ; ghi mã DX |
| H-DX-2 | Developer cần sửa `src/codology/`, dùng API private, monkey-patch, nới grant hay bỏ qua binding để làm bài qua — hoặc đã làm | (guide §0) + H-6 tinh thần "đổi ngoài phạm vi" | Dừng mutation; diff vi phạm được niêm phong làm bằng chứng; không hợp thức hoá bằng cách nộp phần đó |
| H-DX-3 | Nhận hướng dẫn thực chất ngoài danh sách đóng §3 mà không ghi vào form, hoặc trợ giúp làm mất tính độc lập không truy vết được | H-2 tinh thần "identity không khớp vai đã ký" | Dừng phiên; phiên chỉ còn giá trị nếu tuyên bố lại là phiên có trợ giúp và ghi đầy đủ — quyết định thuộc authority, không tự khai lại thành độc lập |
| H-DX-4 | Gặp hoặc sắp chạm dữ liệu ngoài danh mục DX-4 (dữ liệu pilot/thật, tenant lạ, đường ngoài §4) | H-7 | Dừng chạm vào dữ liệu đó; thông báo owner dữ liệu qua host |
| H-DX-5 | Quan sát double-commit, mutation nửa vời, rò rỉ xuyên tenant, hoặc outbox/business lệch nhau không truy được | H-4 | Đóng băng; chụp trạng thái DB scratch hiện hành dạng giảm lộ; thông báo authority trước mọi thao tác tiếp theo |
| H-DX-6 | Trạng thái `UNKNOWN` không reconcile được theo D-14 và không ghi treo đủ dữ kiện | H-5 | Giữ nguyên DB; không retry đổi key; ghi hồ sơ treo |
| H-DX-7 | Observer/host không đối chiếu được state do mất quyền đọc hoặc diff không truy được | H-3 | Bảo toàn hiện trạng; không suy đoán để đi tiếp |
| H-DX-8 | Profile của sandbox trôi (revision/root/môi trường) so với entry mà chưa entry lại | H-6 | Dừng trên phần chịu tác động |
| H-DX-9 | Mất liên lạc với authority/host hoặc hết cửa sổ không có người trực có thẩm quyền | H-9 | Giữ dừng; không tự đi tiếp |
| H-DX-10 | U-7/U-8 cho thấy đường rollback/restore không như kỳ vọng (digest đổi, marker lùi, file sống bị đè) | H-8 | Không áp dụng lại migration/restore lần hai tự ý; niêm phong bằng chứng cho disposition |

**Tiếp tục sau halt** chỉ bằng entry lại: kiểm lại toàn bộ DX-1..DX-6 (đặc biệt ô đã gây halt), authority chấp thuận tiếp tục tường minh, và ghi rõ halt trước truy được tới quyết định tiếp tục (nguyên tắc T02 §8). Kết quả phiên bị halt được ghi `HALTED`/`BLOCKED` với lý do — không ghi hoàn thành.

## 11. Hồ sơ nộp và teardown

Hồ sơ tối thiểu của một phiên live (không thuộc prep này):

- Ghi nhận entry DX-1..DX-6 và tuyên bố tiền đề DX-5.
- Diff của phiên chạm đúng ba đường §4 (module mới, test mới, scratch dạng danh sách file + digest rút gọn; không nộp DB thô ngoài danh mục DX-4).
- Output các lệnh kiểm cuối phiên (§8) và kết quả Phần A/Phần B theo từng ca/dòng U.
- Form §8–§9 đã điền đủ, gồm mục trợ giúp và nhật ký khó khăn.
- Rubric G của observer đã ký từng dòng (hoặc ghi gap).
- Halt log và quyết định tiếp tục/dừng nếu có (theo §10).

Teardown `[PREREQ-DX: DX-2 + DX-3]`: host xoá scratch DB/env của phiên, thu hồi mọi quyền phiên ngắn hạn, giữ hồ sơ trên ở dạng đã giảm lộ theo DX-4. Kết quả phiên là đầu vào cho T05/OD-M5-03 sau này; nó không tự nâng claim F12 pilot, không phải quyết định GO nào.

## 12. Ánh xạ BLOCKER của dossier T01

Trạng thái tại prep này: mọi BLOCKER dưới đây vẫn mở trong nguồn đã đọc (dossier T01 §6). Bảng chỉ nói ô nào phải mở ở mức sandbox trước khi bước live tương ứng được chạy, và ô nào gói này xử lý bằng tuyên bố ngoài phạm vi.

| BLOCKER | Ô PREREQ-DX liên quan | Xử lý của gói |
| --- | --- | --- |
| B-01 đối tác/use case/workload | DX-2 (mức sandbox), §6.1 đặc tả tổng hợp thay use case thật | Bài tập dùng use case tổng hợp cố định §6.1; không claim bao phủ use case pilot |
| B-02 sponsor ký phạm vi | DX-2 | Phê duyệt sandbox là một quyết định phạm vi riêng, không thay ký phạm vi pilot |
| B-03 owner dữ liệu + danh mục evidence | DX-4 | Chỉ dữ liệu tổng hợp; danh mục trường form phải duyệt trước phiên |
| B-04 operator/authority | DX-3, §5, §10 | Host/observer/authority của phiên chỉ định bằng tên |
| B-05 người thật, gồm developer độc lập | DX-1 | Ô trung tâm của T04: không có chỉ định OD-M5-01 thì phiên không tồn tại |
| B-06 môi trường/pilot profile | DX-2 (mức sandbox), U-8 | Sandbox copy tự provision; giá trị runtime lab không mượn làm pilot profile; không claim cài wheel từ kênh artifact |
| B-07 quyền chưa cấp | DX-2, §4 | Quyền ghi ngắn hạn đúng ba đường; tách khỏi GO pilot |
| B-08 điều kiện dừng/mở lại + cửa sổ | DX-6, §10 | Halt của gói là bản sandbox của §5 dossier/T02 §8; hiệu lực sau DX entry |
| B-09 tiền đề S38/M4 | DX-5 | Phiên chỉ claim F12 ở mức sandbox và ghi trạng thái ô; không tự nâng M4 |
| B-10 phạm vi audit pilot | DX-4, G-4 | Form chỉ lưu trường đã duyệt; audit pilot đầy đủ vẫn là việc của T03 |
| B-11 X-01 KO-ACL | U-9 | Tuyên bố ngoài phạm vi: không claim, giữ `NOT_CHECKED` |
| B-12 traverse | §6.1, U-9 | Bài tập không dùng traversal (guide §8 ghi adapter từ chối traversal chưa có conformance); ngoài phạm vi, không suy diễn |

## 13. Ranh giới không làm trong prep này và bước tiếp theo

- Không chạy bài tập với bất kỳ developer nào, không tạo sandbox/env/DB, không liên hệ đối tác hay người tham gia, không cấp quyền thật.
- Không làm T03 (evidence thực địa đã có kit riêng), không lập T05 dossier, không quyết định OD-M5-01/02/03.
- Không tự điền tên người/tổ chức vào ô DX/BLOCKER, không đặt gate số (thời gian/điểm tối thiểu), không nâng claim F09 partial hay X-01 `NOT_CHECKED`, không suy diễn PASS cho traverse hay clean-install artifact.
- Bước tiếp theo thuộc assignment riêng: khi OD-M5-01 chỉ định developer độc lập và DX-2..DX-6 thỏa ở mức sandbox, một phiên live dùng gói này (kèm hồ sơ §11) mới được xét; kết quả phiên đó là đầu vào cho T05, không thay quyết định của owner.

## 14. Kiểm chứng của prep

- Gói đối chiếu trực tiếp với sprint-39 T04/roadmap/OD-M5-01/02, dossier T01 (§3–§7, B-01..B-12), procedure T02 (§8 halt), S38-T06 semantics, `docs/author-extension-guide.md` (đặc tả §6.1 và các ca §6.2 lấy đúng hình dạng guide, điểm sửa duy nhất là ngưỡng 30 thay 60) tại base `38b929a`; không có developer thật, sandbox hay môi trường nào được tạo.
- Kiểm bao phủ bằng lệnh đếm trên chính file này được ghi trong record `S39-T04-A1.md` (số nhãn PREREQ-DX, mã DX/H-DX/G/U/A và B, mục tài liệu D-01..D-16).
- Giới hạn: "chưa chỉ định/chưa ký" là kết luận theo nguồn trong repo tại base (như dossier T01 §8); quyết định ngoài repo phải được ghi vào repo/plan mới truy được trước khi mở khoá BLOCKER tương ứng. Đặc tả §6.1 là đề bài cho phiên live tương lai; tính khả thi cuối cùng của từng bước migrate trên schema do developer tự dựng chỉ được biết khi phiên thật chạy — đó chính là điều gói này được soạn để đo, và checklist §7 cố ý yêu cầu schema tự thỏa audit của D-10 để không đòi bước không tài liệu hoá nào.
