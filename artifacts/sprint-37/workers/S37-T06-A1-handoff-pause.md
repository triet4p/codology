# Handoff tạm dừng S37-T06-A1 (pause theo quyết định Main)

- **Task/Attempt/Agent:** S37-T06 / S37-T06-A1 / `S37T06AI` (silver-task, Full route, không commit/push bởi worker).
- **Trạng thái tại pause:** implementation_complete = **false**. Phần không cần model đã chạy xong; live model turn **chưa chạy** và bị chặn hai lớp: (1) locality preflight hôm 2026-12-11 cho kết quả không có model local tới được; (2) quyết định mới nhất của Main (OD-M4-02 amendment B, bên dưới) kèm lệnh tạm dừng — **không gọi bất kỳ lượt model remote nào cho tới khi Main báo env (key+url) đã có**.
- **Goal/criterion:** `docs/sprint-plans/sprint-37.md` S37-T06; contract `m4-consumer/1.0.0` §12 hàng T06 (P-01, P-02, P-04–P-06 phía AI; N-06, N-07, N-09, N-16; checks C-01–C-06) + C-06 phân biệt phiên consumer với phiên điều phối; append vào dispatch gốc: client dùng runtime + tool call thật qua principal AI giới hạn (không DB credential, không quyền approver, không bypass), host giữ validation/approval, payload allowlist §5.1, fail closed khi revoke/thiếu quyền/sai version. Base: `d29c1e2`. KO-ACL carve-out: X-01 CHƯA KIỂM (không claim).

## Quyết định mới nhất (Main, giữa chừng chạy)

- **OD-M4-02 amendment (B):** cho phép dùng omp profile đã cấu hình (remote) **chỉ** với payload fixture tổng hợp trong repo (không dữ liệu thật); retention-local vẫn giữ cho dữ liệu thật.
- **Pause:** không gọi lượt model remote nào cho tới khi Main báo env (key+url) đã có. Harness không-model chạy tiếp được; live turn đợi env. Worker **chưa gửi bất kỳ lượt model remote nào** trong attempt này (xem các giả thuyết đã thử: lượt dò duy nhất tới provider LAN ứng viên không kết nối được — TCP timeout, không byte nghiệp vụ nào rời máy).

## Đã thỏa (kiểm bằng runner không-model, log đính kèm)

Runner `artifacts/sprint-37/workers/S37-T06-A1-ai-evidence.py` (log `S37-T06-A1-ai-evidence.log`): exit 0, **21/21 case không-live PASS, 1 case live BLOCKED**, teardown=`removed`, deployment `.tmp/s37-m4/t06-ai/` đã xóa.

| Case | Quan sát |
| --- | --- |
| L0-locality-preflight | category=remote-qualified, local_endpoint_reachable=False, live_allowed=False (không in tên model/provider nào) |
| S1-spawn-pinned-child | Child thật qua `launch_child`: version `omp/19.4.11` (pin), env_keys=`[PATH, SystemRoot, TEMP, TMP]` (không marker bí mật), workspace trống, provider_channel=`none`, session_persistence=`none`, child/channel khớp binding phiên ai-requester |
| S2-rpc-discover-ai-surface | `HostRpcChannel.open()` thật: registered = observed = đúng 5 tool AI (`host_read_query`, `host_read_resolve`, `host_business_invoke`, `host_function_call`, `host_business_record`); subject=ai-requester, tenant=tenant-a; tool approval và resume vắng mặt |
| W1/P02/P03/P04/P05 | Handler (đúng callable RPC sẽ gọi) dispatch dưới grant live: read projection đúng `{status:PENDING, amount:120000}` + handle, không `ceiling`/`reserved`; resolve khớp; Function=120000; preflight đạt mà observer không đổi |
| P06 | Invoke durable (locator host-side, không lên wire) → `AWAITING_APPROVAL`; observer: PO PENDING rev.1, `reserved=0`, ledger 1 awaiting, outbox 0, decisions 0 |
| N07 | Chính phiên AI (kể cả fingerprint đúng): pending + decide đều `approval refused`, decisions vẫn 0 |
| P07/P08 | Approver riêng decide ngoài: 1 decision, chưa business write; resume host-operated dưới cùng requester + record → `COMMITTED`, observer PO APPROVED rev.2 / `reserved=120000` rev.2 / outbox 1 (resume **không** bind cho model qua wire, đúng §8) |
| P09 | Cùng bản consumer, seed `amount=99999`: commit thẳng, decisions 0 |
| N09/N16/V1/V2/F1 | Thừa khóa invoke (6 biến thể gồm `status`/`amount`/`amount_minor`/`tenant`/definition lạ/`budget_handle`) đều `invoke refused` trước handler (begin delta 0); Function tự khai `tenant` → `function call refused`; revoke invoke giữa validate→invoke → `invoke refused` observer nguyên vẹn; thiếu read grant → `read refused`; sai pin durable 2.1.0 → `invoke refused` |
| C06 | Ticket AI trình bày dưới child/channel điều phối → `SessionRefused`; binding thật phân biệt rõ |
| C01/C05 | Quét `ai_consumer.py`: không token cấm (sqlite3/100000/ceiling/reserved/callback/fingerprint/host_approval/SQL/environ…), không so sánh amount, imports chỉ `__future__`; digest hai hành trình khớp `57699fee191e3dd7…` |

## Còn lại (chưa thỏa, cần env + lệnh tiếp tục của Main)

- **LIVE1 model turn thật:** prompt qua RPC → model tự quyết định chuỗi discover→validate→invoke → dừng pending → approver decide ngoài → terminal. Nhánh live đã viết trong `scenario_live` (chỉ chạy khi locality cho phép hoặc `CODOLOGY_T06_LOCAL_MODEL_OK=1`) nhưng **chưa từng thực thi** — chưa có bằng chứng runtime cho nhánh này, kể cả đường serve-loop. Khi env sẵn sàng: chạy đúng runner này với env Main cấp (kèm key/url theo kênh Main chỉ định, không ghi secret vào artifact/log), kỳ vọng thêm case LIVE1 (+LIVE2 nếu sequence đạt), rồi mới đóng record `S37-T06-A1.md`.
- **Record đích** `S37-T06-A1.md` chưa viết (cố ý: chỉ viết khi live chạy hoặc Main quyết đóng dạng BLOCKED). Log + handoff này là bằng chứng tạm thời.
- **Hồi quy tập trung:** lệnh `uv run pytest -q tests/test_host_acceptance.py tests/test_host_durable_action.py tests/test_host_function_policy.py tests/test_host_link_policy.py tests/test_governed_read_surface.py tests/test_host_principal_boundary.py` đã khởi chạy trước lúc pause (job `uv-pytest-20`, không phải lượt model) nhưng kết quả chưa về tại thời điểm handoff này — worker tiếp theo chạy lại lệnh này + `uv run python tests/run_tiers.py --lane default` trước khi ready_for_review. Không claim kết quả chưa quan sát.

## File đã đổi / ownership

Chỉ thêm artifact dưới `artifacts/sprint-37/workers/`: `ai_consumer.py` (consumer build: 5 tên tool bind, prompt builder, hằng request_key/reason cố định — không ngưỡng, không tên tool approval), `host_ai_evidence_support.py` (host parent: mở phiên ai-requester thật, handler định tuyến query/resolve/function/record tới toolset thật và invoke tới seam durable với locator host-side, cổng preflight logic, approval-attempt-as-AI), `S37-T06-A1-ai-evidence.py` (runner + locality preflight), `.log`, và handoff này. Không sửa `src/`/tests/docs sản phẩm; không sửa contract/auth/surface/app/automation. Thay đổi ngoài phạm vi có sẵn trong worktree (docs plan của Main/tác vụ khác) không bị chạm tới. `checkpoints/`, `reviews/` không thuộc attempt này.

## Quyết định thiết kế đã chốt trong harness

- Wire invoke cho AI dùng schema hẹp `{order_handle, reason, request_key}`: Budget là VersionedRef host resolve từ locator gắn với phiên ngay tại host parent; không budget handle, không locator trên wire (§6.7 durable + §5.2). Tên tool giữ `host_business_invoke`; toolset invoke thường của src **không** được đăng ký trên kênh này.
- Validate: cổng logic phía host (live authorize invoke claims + live resolve, qua `AiSession.preflight`) ở đường in-process; ở live turn, bước resolve là bản đọc-validate của model, còn invoke vẫn kiểm live toàn bộ như §6.6.
- Resume không bind cho model (§8 D*): terminal do host parent dispatch trong tiến trình dưới cùng phiên requester sau khi approver ngoài decide; record/reconcile vẫn qua handler như tool thường.

## Giả thuyết đã thử (định lượng, không payload nghiệp vụ rời máy)

1. *Máy có local inference server* — bị bác: không binary ollama/llama-server/LM Studio trên PATH; các cổng inference thông dụng (11434/1234/8080/8000/5000…) đều đóng; quét cổng LISTENING chỉ thấy dịch vụ hệ thống/khác, dò HTTP ứng viên không phải inference API.
2. *Provider LAN ứng viên (role LOCAL) tới được* — bị bác hôm nay: TCP connect timeout 3/3 lần tới endpoint LAN đã khai trong cấu hình omp của máy (chỉ phân loại host, không ghi địa chỉ); một lượt omp thử với model đó (prompt vô hại "Reply with exactly: OK", không dữ liệu nghiệp vụ) treo quá 120s không kết quả rồi bị dừng.
3. *Default omp profile là local* — bị bác: selector của mọi model role đều qualified tới provider không thuộc diện local; riêng default role thuộc nhóm remote-qualified theo phân loại của preflight.
4. *Child `provider_credentials="none"` tự chạy model được* — bị bác theo thiết kế launcher (không home/credential channel); child vẫn spawn + RPC discover bình thường (S1/S2 PASS), chỉ lượt model cần kênh omp_profile.

## Blocker / unresolved

- Blocker chính: env model theo amendment B (Main báo key+url) — live turn bị pause có chủ đích; nhánh live trong runner chưa được thực thi lần nào nên khi chạy thật có thể lộ lỗi serve-loop/prompt cần sửa trong đúng phạm vi artifact này.
- X-01/KO-ACL: **CHƯA KIỂM** — giữ nguyên carve-out; harness chỉ chứng minh consumer đã chạy qua cổng không tự cấp được quyền.
- C-03 (syscall trace tách PID) không áp dụng: bằng chứng thay thế là cấu trúc mã consumer (C01) + bề mặt truyền nhận, như T04/T05 đã khai.
- File budget: runner ~760 dòng gồm docstring + nhánh live (dưới soft cap 800 nhưng sát trần — cân nhắc tách nếu sửa nhiều); support ~310; consumer ~60.

## Hành động an toàn tiếp theo (khi Main tiếp tục)

1. Main cấp env (key+url) theo amendment B và báo tiếp tục; đặt biến môi trường cho tiến trình runner từ kênh Main chỉ định (không commit, không in giá trị).
2. Chạy `uv run python artifacts/sprint-37/workers/S37-T06-A1-ai-evidence.py` với `CODOLOGY_T06_LOCAL_MODEL_OK=1` (ghi override trong log L0): kỳ vọng LIVE1 (+LIVE2) PASS thay BLOCKED; nếu model không đi đúng chuỗi tool, đọc log served names và sửa **prompt trong `ai_consumer.py` là điểm chỉnh duy nhất** phía consumer — không nới toolset, không thêm quyền.
3. Chạy hồi quy tập trung ở mục "Còn lại" + ruff trên ba file artifact; viết record `S37-T06-A1.md`; `ready_for_review` (cycle S37-T06-C1), freeze scope, không commit/push (Full route).

## Truy cập/hạn chế

Worker chỉ đọc trong workspace repo + cấu hình omp của máy ở mức phân loại (tên khóa/đích mạng theo lớp, không giá trị bí mật, không tên model/provider trong artifact). Không có prior-attempt handoff nào cho T06 trước attempt này; các lát trước (T01 contract, T02 auth, T03 surface, T04 app, T05 automation) là nền đã checkpoint, không phải attempt bị thay thế.
