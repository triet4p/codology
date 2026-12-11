# S40-T05-A1 · Findings register — Review security (PREP ONLY)

- **Task / attempt / agent:** S40-T05 / S40-T05-A1 / `S40T05Sec` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T05-C1; worker commit + push sau PASS; freeze scope từ `ready_for_review`)
- **Base:** `f702fa5fe453931d04530d9b4a4b21c7531c42b8`
- **Tiêu chí:** `docs/sprint-plans/sprint-40.md` T05 + T02–T04 (đã commit tại base) + lanes S38 (đặc biệt T04 deny, T07 dossier F09/residual) + quy tắc secret S37/S38 (credential env-only, redaction) + OD-M6-03 (chưa chốt)
- **Trạng thái:** PREP ONLY — tài liệu này **không sửa code**, **không tuyên bố GO/NO-GO**, và không tự xử lý finding nào. Mọi xử lý bắt buộc chờ tiêu chí OD-M6-03 do owner chốt (§6 đề xuất tiêu chí để owner duyệt, không phải quyết định đã ban hành).

## 1. Phạm vi và phương pháp

Review đọc trực tiếp source thật tại base `f702fa5` (source package không đổi kể từ candidate `3cd2142` mà S40-T03/T04 đã build/chạy; commit `f702fa5` chỉ gồm artifact/plan của T04). Các vector được giao:

- Trust boundary host/lib (portable core vs host authority, child `omp` cùng SID, in-process consumer).
- Tenant isolation (S38-T04 + đọc predicate thật ở host read/invoke và adapter SQLite/PostgreSQL).
- Tool allowlist + credential env-only (S37/S38: launcher, RPC, runner credential gate).
- Exposure (traceback/path/secret trong log và error text — bề mặt agent, operator console, evidence runner theo mẫu redaction S38).
- Audit/privacy (allowlist trường audit, export/read grant riêng, retention/erasure).
- Dependency (SBOM 44 của S40-T03, lockfile, CI workflow hiện có).
- Secret handling (bootstrap/login/credential/session, artifact forbidden-file, `.gitignore`, secret-pattern scan trên tracked files).

Phương pháp: đọc file:line ở các module nêu trong từng finding; quét sink nguy hiểm (`subprocess`, `eval/exec/pickle`, SQL string-built, `environ/getenv`, `traceback/format_exc`, `print/logging`); phân tích SBOM bằng script đọc-chỉ; `git check-ignore` cho `.env.*`; `git grep` pattern khóa bí mật trên tracked files; một smoke probe import-boundary. Không chạy pytest/build/CI trong attempt này (không đổi source; lane T04 đã chạy trên đúng source này — xem record).

## 2. Đối tượng đe dọa và tài sản (đề xuất cho OD-M6-03 duyệt)

Các actor sau được xét khi phân mức finding. OD-M6-03 phải chốt actor nào nằm trong threat profile được hỗ trợ — mức độ của SEC-01 phụ thuộc trực tiếp vào chốt này.

| Actor | Khả năng | Biên hiện tại dựa vào |
| --- | --- | --- |
| Model/AI child (`omp` pinned) qua prompt injection hoặc child bị thỏa hiệp | Gửi tool call độc hại qua RPC; đọc mọi file cùng OS account nếu thoát khỏi bề mặt tool | Allowlist tool host + reauthorize từng callback; child cùng SID nên không có OS isolation (`host/launcher.py:16-20`) |
| Consumer app/automation trong cùng tiến trình host | Gọi thẳng Python API, tự dựng `Principal`/`ReadGrant` nếu code chạy trong tiến trình | Kỷ luật API của host toolset; lib-layer grant là dữ liệu caller cấp (`read/query.py`) |
| Principal tenant A độc hại (qua host tool) | Đọc/gọi dữ liệu tenant B, replay handle, dùng payload thừa khóa | Predicate tenant/scope trong SQL + live grant snapshot từng dispatch (đã có vector S38-T04) |
| Tiến trình khác cùng SID / user local khác quyền | Mở trực tiếp file DB/authority nếu ACL thư mục lỏng | Deployment owner bảo vệ thư mục bằng OS ACL (ghi rõ ở `host/authority/bootstrap.py` phần docstring đầu module); thư viện không tự đặt quyền file (SEC-04) |
| Operator cấu hình sai | Bật tool native của child, chọn Argon2 profile yếu, đặt DB vào thư mục world-readable | Validate tối thiểu ở launcher/login; phần còn lại là kỷ luật vận hành |
| Supply-chain attacker | Thay wheel/package trong kênh phân phối, khai thác native wheel (argon2/cffi/psycopg-binary) | Hash-pin theo lock + admission digest; chưa có chữ ký/attestation (SEC-08) |
| Manifest/declaration author độc hại | Đặt tên bảng/cột lạ để chèn identifier vào SQL | Identifier regex ở binding/declaration/provider (xem kiểm chứng dương §4) |

Tài sản: credential hash (Argon2id) trong authority store; dữ liệu nghiệp vụ + ledger payload trong business DB; audit fact (actor/tenant/scope/key); provider credential của OMP trên đĩa; integrity của artifact/candidate; availability của host parent khi child treo.

## 3. Bảng vector đã review

| Vector | Cách kiểm | Kết quả tổng hợp |
| --- | --- | --- |
| Trust boundary host/lib | Đọc `src/codology/__init__.py`, `host/launcher.py`, `host/rpc.py`, `host/read/governed_read.py`, `read/query.py`; smoke import | Portable core không nạp backend SDK/credential (probe: không `psycopg`/`argon2` trong `sys.modules` sau import root; chỉ stdlib `sqlite3` kéo theo gián tiếp); nhưng biên cách ly là hợp tác cùng-SID/cùng-tiến-trình → SEC-01, SEC-02, SEC-03 |
| Tenant isolation | Đọc predicate ở `adapters/sqlite/provider.py:289-291,1002-1005`, `adapters/postgres/adapter.py:367-368`, `host/business.py`, `host/read/governed_read.py`; đối chiếu vector S38-T04 (16 deny) | Chủ thể qua host tool: tenant/scope lấy từ session, đẩy xuống WHERE cả hai backend, count cùng tập đã lọc; cross-tenant hai chiều + revoke giữa bước đã có evidence. Đường gọi lib trực tiếp tin grant caller cấp (trong cùng trust domain) — ghi ở SEC-01 |
| Tool allowlist | Đọc `host/launcher.py` (argv, env, probe), `host/rpc.py` (định nghĩa tool, reauthorize), từng toolset `host_business_invoke`/`host_read_*`/approval/audit | Fail-closed mạnh ở tầng host; lỗ hổng cấu hình ở `built_in_tools` → SEC-03 |
| Credential env-only | Đọc runner S38 (`CODOLOGY_T04_RUNNER_CREDENTIAL` ở `S38-T04-A1-deny.py:289-307`), `host/launcher.py:51-69,232-246`, bootstrap (không env/cmdline) | Runner thiếu env → BLOCKED exit 2; child env allowlist + chặn secret-marker; bootstrap chỉ qua console trusted. Kênh opt-in `omp_profile` → SEC-02 |
| Exposure: traceback/path/secret | Quét `traceback/format_exc/print/logging` trong `src/codology`; đọc `errors.py`, ToolReply refusal, `host/console.py`, `host/operator.py` diagnostic, artifacts error text; đọc `Reporter.clean` của runner S38-T02 | Bề mặt agent sạch (uniform refusal, `CodologyError` coarse); bề mặt operator/tooling còn sót identifier/path → SEC-11, SEC-12 |
| Audit/privacy | Đọc `actions/audit.py`, `adapters/sqlite/audit.py`, `host/audit_read.py`, `host/audit_export.py`; dossier S38-T07 mục F09/R1–R7 | Allowlist trường + grant audit riêng + export mandatory facts là điểm mạnh; thiếu tamper-evidence/retention/erasure → SEC-05, SEC-06 |
| Dependency | Phân tích `S40-T03-A1-sbom-draft.json` + `uv.lock` + `pyproject.toml` + `.github/workflows/*.yml` bằng script đọc-chỉ | Root 0 runtime dep, host extra 4 package pin `==`; SBOM/process chưa đủ làm evidence phát hành → SEC-07, SEC-08 |
| Secret handling | Đọc `authority/login.py`, `bootstrap.py`, `credentials.py`, `session.py`, `artifacts/build.py:45-76`, `.gitignore`; `git grep` pattern private-key/cloud-token trên tracked files | Login/session/bootstrap mạnh; denylist filename + `.gitignore` sót `.env.*` → SEC-09; policy floor cấu hình được → SEC-13 |

## 4. Kiểm chứng dương (đã đọc code thật, không phải finding)

Các điểm sau được xác nhận trực tiếp trong source tại base và nên được giữ nguyên khi xử lý finding:

- **Tenant/scope pushdown:** SQLite provider đưa `tenant = ?` và `scope IN (...)` vào WHERE (`adapters/sqlite/provider.py:289-291,1002-1005`); PostgreSQL adapter tương đương (`adapters/postgres/adapter.py:367-368`). Engine read ghi rõ count tạo từ cùng tập đã lọc, không có unfiltered count (`read/query.py` docstring đầu module) — khớp yêu cầu §39 của governance model.
- **Live reauthorize, không cache:** `host/authority/policy.py` docstring + code: mọi authorization đọc lại session registry và AuthorityStore hiện tại; thu hồi đã commit thấy ở lần đọc kế. Session ticket là object in-process không có bearer token (`host/authority/session.py` docstring), idle 900s chỉ gia hạn bởi thao tác người dùng tường minh, absolute 8h (`session.py:38-39,202-205`), credential epoch + membership incarnation kiểm lại từng lần.
- **Deny toàn vẹn qua host:** S38-T04 evidence 16 deny vector (cross-tenant hai chiều, revoke sau resolve/validate/trước commit/tại cổng cuối trong invoke + replay, handle forged/raw-id/cross-session/dead-session, locator sửa 1 ký tự, payload thừa/thiếu khóa, tool ngoài surface, decide sai hình dạng/hết hạn) — cơ chế được dùng lại là host toolset thật, không sửa ở attempt này.
- **Tool surface fail-closed:** RPC bắt buộc `additionalProperties: false` trong schema tool (`host/rpc.py:277-296`), từ chối duplicate JSON key (`rpc.py:136-142`), bound frame/argument/result, correlation id lạ và callback muộn đều fail; mỗi callback reauthorize qua session registry trước khi chạy handler (`rpc.py:5-8`). Launcher: không shell (`shell=False`), `close_fds=True`, workspace rỗng bắt buộc, env chỉ PATH/SystemRoot/TEMP/TMP (+ biến home khi opt-in), tên biến chứa marker secret bị từ chối, version probe phải khớp đúng `omp/19.4.11` (`launcher.py:38,232-246,451-482`).
- **Handle không tự chế được ngoài tiến trình:** `Issuance` seal ký HMAC bằng khóa per-process (`read/query.py:112-130`), `is_issued_ref` kiểm type + seal + signature (`read/query.py:588-600`); resolve vẫn recheck grant sống của tenant/scope gốc.
- **Identifier SQL:** SQLite provider/link-routes/migration và PostgreSQL declaration/binding đều validate bằng regex `^[A-Za-z_][A-Za-z0-9_]*$` trước khi quote (vd. `adapters/sqlite/link_routes.py:39-56`, `adapters/postgres/declaration.py:14-21`, `adapters/postgres/binding.py:95-96`). Ngoại lệ hẹp ở SEC-10.
- **Login:** Argon2id mặc định theo RFC 9106 low-memory (`authority/login.py:34,240-246`), verify tham số stored-hash bị chặn trong bound, decoy verify cho account không tồn tại/credential_hash NULL, throttle kiểm trước verify, refusal đồng nhất, attempt key là SHA-256 của login name, rehash-upgrade khi profile đổi kèm epoch recheck (`login.py:544-650`).
- **Bootstrap:** không nhận secret qua command line/env/fixture/OMP, console phải `trusted`, một transaction duy nhất, store đã có dữ liệu không bao giờ được adopt/repair (docstring + code `authority/bootstrap.py`).
- **Audit allowlist:** `AuditFact` chỉ chứa trường đã liệt kê, cấm payload/canonical input/field value/idempotency key/fingerprint/credential/locator/mapping/free-text (`actions/audit.py:3-9,118-159`); audit-read và audit-export là grant riêng (`operation=audit`, action `read`/`export`), export ghi mandatory fact trước/sau và không bao giờ lộ một phần (`host/audit_export.py` docstring đầu module); cursor HMAC bằng khóa per-process.
- **Error bề mặt agent:** `CodologyError` chỉ mang `code`/`phase` coarse, message cố định (`errors.py:48-71`); ToolReply từ chối dùng text đồng nhất (`read refused`/`invoke refused`/`approval refused`…); operator diagnostic log dùng closed vocabulary + tên class đã sanitize và file `0o600` (`host/operator.py:163-255`), tuyệt đối không chứa passphrase/hash/account/tenant.
- **Root sạch:** `import codology` không cần DB/credential/backend SDK (docstring `__init__.py:3-8`); probe thực tế: `__version__ == "0.1.0"`, không module `psycopg`/`argon2` nào được nạp, `__all__` 258 tên.
- **Artifact:** admission chỉ nhận wheel khớp digest đã pin, một byte bị sửa bị từ chối trước khi tạo destination (S40-T03 evidence 11/11); `ForbiddenFile` chặn cây dev/secret filename trong artifact (`artifacts/build.py:45-100,269-284`); cài sạch dùng `--require-hashes --no-index` qua seam có sẵn.
- **CI hiện có:** cả hai workflow pin action theo SHA, `permissions: contents: read`, không tham chiếu `secrets.` (đã grep); workflow draft của S40-T04 cũng manual-only, không secret.
- **Tracked files:** `git grep` các pattern private-key/AKIA/token trên toàn cây tracked cho kết quả rỗng; `.env` đã có trong `.gitignore` (sót `.env.*` ở SEC-09).

## 5. Findings register

Thang mức đề xuất (owner phê chuẩn qua OD-M6-03): **CRITICAL** khai thác được từ actor trong threat profile mà không cần quyền operator; **HIGH** phá vỡ biên bảo mật đã tuyên bố hoặc lộ dữ liệu nhạy cảm ở cấu hình mặc định; **MEDIUM** cần cấu hình sai, quyền local, hoặc phá vỡ bằng chứng tuân thủ; **LOW** hardening/defense-in-depth hoặc bề mặt operator/tooling. Không finding nào ở mức CRITICAL vô điều kiện trong phạm vi đã xét; SEC-01 lên CRITICAL nếu OD-M6-03 đưa consumer không tin cậy trong cùng tiến trình hoặc child không tin cậy vào threat profile.

### SEC-01 · Biên tin cậy là hợp tác cùng-SID/cùng-tiến-trình; vector KO-ACL vẫn NOT_CHECKED — **HIGH** (có điều kiện lên CRITICAL)

- **Evidence:** Launcher tuyên bố thẳng "This is not an OS sandbox. OMP and its `ctx` run under the same OS account as the parent" (`src/codology/host/launcher.py:16-20`); bootstrap yêu cầu deployment owner tự bảo vệ thư mục store bằng OS ACL và loại trừ process cùng OS user khỏi bảo đảm (`src/codology/host/authority/bootstrap.py` docstring đầu module); dossier S38-T07 giữ X-01/KO-ACL là `NOT_CHECKED` ở mọi lane (R1) và host-parent cùng tiến trình là R3, C-03 structural là R2 (`artifacts/sprint-38/workers/S38-T07-A1-dossier-M4.md` §4–§5); ma trận S40-T01 giữ G6 mở. Ở tầng lib, `Principal`/`ReadGrant` là dataclass do caller tự dựng (`src/codology/read/query.py:179-215`) — isolation chỉ có nghĩa khi entry đi qua host toolset đã reauthorize.
- **Hệ quả:** Bất kỳ code nào chạy cùng SID (child bị thỏa hiệp, consumer plugin, tiến trình local khác) đều mở trực tiếp file authority/business DB và bỏ qua toàn bộ deny semantics của host. Đây là thiết kế đã tuyên bố, không phải bug lén — nhưng nó phải là quyết định threat-profile tường minh, không phải mặc định ngầm.
- **Đề xuất xử lý (chờ OD-M6-03):** Owner chọn một trong hai: (a) chấp nhận `trusted_local_same_uid` làm profile duy nhất được hỗ trợ, ghi vào security policy + support matrix, và cấm marketing-claim cách ly; hoặc (b) yêu cầu deployment tách tiến trình/ACL (consumer khác SID/OS user, DB không cùng quyền đọc) kèm lane kiểm chứng thật thay cho `NOT_CHECKED`.
- **Tiêu chí kiểm lại:** Nếu chọn (a): quyết định OD-M6-03 ghi rõ actor bị loại trừ + tài liệu security policy phản ánh đúng; nhãn KO-ACL trong evidence đổi từ `NOT_CHECKED` thành quyết định chấp nhận có chữ ký owner. Nếu chọn (b): có lane trên exact candidate chứng minh consumer-SID-khác không mở được DB/authority (đọc file trực tiếp bị từ chối) và host deny vectors vẫn PASS; `NOT_CHECKED` biến mất khỏi report.

### SEC-02 · Kênh credential opt-in `omp_profile` đưa đường dẫn home cho child cùng SID — **MEDIUM**

- **Evidence:** `LaunchProfile.provider_credentials="omp_profile"` cấp `USERPROFILE`/`APPDATA`/`LOCALAPPDATA` cho child để đọc provider credential store của OMP; docstring thừa nhận đây là "a secret channel and it is not isolation" (`src/codology/host/launcher.py:54-56,97-104,232-246`). Với giá trị mặc định `"none"` các biến bị loại — nhưng cùng SID vẫn suy ra được đường dẫn mặc định, nên gỡ env không tạo isolation.
- **Hệ quả:** Child thỏa hiệp có sẵn đường tới credential của provider; mức rủi ro thực tế bị giới hạn bởi việc child không có tool đọc file mặc định — nhưng một khi SEC-03 bị cấu hình sai, hai finding cộng hưởng.
- **Đề xuất xử lý:** Giữ opt-in tường minh như hiện tại; OD-M6-03 ghi rõ `omp_profile` chỉ được dùng khi child được tin cậy hoàn toàn, và runbook cấm bật mặc định. Cân nhắc biến cảnh báo này thành lỗi cứng ở route release (release profile từ chối `omp_profile`) nếu owner chọn profile hẹp.
- **Tiêu chí kiểm lại:** Có test/evidence khẳng định profile release mặc định là `"none"` và việc bật `omp_profile` được ghi audit + nêu trong runbook; hoặc cơ chế chặn cứng kèm test.

### SEC-03 · `built_in_tools` được truyền thẳng cho `omp --tools=` mà không có allowlist an toàn — **MEDIUM**

- **Evidence:** Launcher validate tên tool bằng regex rồi truyền nguyên danh sách vào argv `--tools=` (`src/codology/host/launcher.py:204-223,254`); bước quan sát cấu hình kỳ vọng đúng tập đó (`expected = {PROBE_TOOL_NAME, *profile.built_in_tools}`, `launcher.py:421`) và RPC channel cũng kỳ vọng tập đó tồn tại song song host tool (`src/codology/host/rpc.py` phần `open`). Mặc định rỗng (`launcher.py:112`) và test chỉ khẳng định mặc định (`tests/test_host_operator.py:225`).
- **Hệ quả:** Một profile cấu hình sai (hoặc bị sửa bởi kẻ có quyền ghi config) bật tool native của child (đọc/ghi file, chạy lệnh — tùy bản omp) là né toàn bộ reauthorize của host: các tool đó chạy trong child, không qua session registry. Input là operator-trusted nên không phải lỗ hổng từ agent, nhưng đây là footgun cấu hình ngay tại biên tin cậy.
- **Đề xuất xử lý:** Launcher từ chối `built_in_tools` ngoài allowlist rỗng (hoặc một tập an toàn tường minh nếu có nhu cầu thật đã duyệt); mọi ngoại lệ phải qua OD-M6-03 + có lý do ghi trong profile.
- **Tiêu chí kiểm lại:** Test bằng chứng: profile chứa tool ngoài allowlist → `LaunchRefused` trước khi spawn; profile mặc định rỗng vẫn launch PASS trên exact candidate; quan sát `tool_names` của child đúng bằng host allowlist.

### SEC-04 · Thư viện không đặt quyền hạn chế trên file DB nhạy cảm — **MEDIUM**

- **Evidence:** Authority store, login guard và business/audit DB đều mở bằng `sqlite3.connect` mặc định, không `chmod`/ACL nào (vd. `src/codology/host/authority/store.py:77-86`, `authority/login.py` phần guard connect, `authority/bootstrap.py:246-248` chỉ đặt PRAGMA). Ngoại lệ duy nhất là operator diagnostic log tự đặt `0o600` (`src/codology/host/operator.py:221-255`). Bootstrap docstring chuyển trách nhiệm sang OS ACL phía deployment (xem SEC-01).
- **Hệ quả:** Trên hệ thống dùng ACL/umask lỏng, user local khác (hoặc tiến trình ít quyền hơn) đọc được authority store chứa Argon2id hash (tấn công offline với passphrase yếu), business DB chứa payload, và audit DB. Mức ảnh hưởng tùy môi trường triển khai nên cần chốt ở OD-M6-03 thay vì đoán.
- **Đề xuất xử lý:** Thư viện tự đặt quyền tối thiểu khi tạo file mới (POSIX `0o600` trước khi ghi dữ liệu đầu tiên; Windows: đặt DACL chặn kế thừa rộng qua API phù hợp) và từ chối chạy nếu file hiện hữu có quyền rộng hơn ngưỡng đã duyệt — hoặc OD-M6-03 chấp nhận mô hình "deployment ACL là bắt buộc" kèm kiểm tra khởi động ghi nhận quyền hiện tại.
- **Tiêu chí kiểm lại:** Trên exact candidate: tạo store mới → kiểm mode/DACL đúng ngưỡng; mở store cố ý nới quyền → hành vi đúng quyết định (từ chối hoặc cảnh báo đã ghi); lane chạy trên cả Windows (profile đã evid) và POSIX nếu vào support matrix.

### SEC-05 · Audit chưa có tamper-evidence; attempt fact bị deny chỉ là best-effort — **MEDIUM**

- **Evidence:** Audit table nằm cùng file DB với ledger/decision/outbox để enlist trong cùng transaction (`src/codology/adapters/sqlite/audit.py` docstring đầu module); không có hash-chain/chữ ký/WORM — "append-only" là quy ước code, kẻ ghi được DB sửa được lịch sử. Tier-2 fact (deny/reject/stale/unknown) ghi ở unit độc lập ngắn sau khi business unit đã discard/commit và "stands even when that best-effort record cannot be written" (`src/codology/actions/audit.py:14-19`). Dossier S38-T07 kết luận F09 mới partial: chưa có vector khẳng định audit row cho từng cửa (read deny, invoke deny, decide deny) trên candidate tích hợp.
- **Hệ quả:** Không thể chứng minh lịch sử quyết định không bị sửa sau sự cố; attempt bị từ chối có thể mất dấu vết audit mà nghiệp vụ vẫn đứng. Đây chính là phần F09 còn thiếu khi claim "audit mọi cửa/attempt" (§40 governance model).
- **Đề xuất xử lý:** OD-M6-03 chốt phạm vi F09 tối thiểu cho release: (i) giữ nguyên mức hiện tại và hạ claim xuống đúng mức partial đã evid; hoặc (ii) yêu cầu hash-chain/WORM-export cho audit table + lane chạy khẳng định audit row xuất hiện cho từng cửa deny trên exact candidate.
- **Tiêu chí kiểm lại:** Theo hướng đã chọn: claim trong `docs/product-readiness.md`/dossier khớp evidence; nếu chọn (ii) — sửa một audit row cũ bị phát hiện bởi verify, và mỗi cửa deny (read/invoke/decide/record) sinh đúng audit fact tương ứng trong cùng lần chạy lane.

### SEC-06 · Retention/erasure chưa được định nghĩa trong code; dữ liệu nhạy cảm tích lũy vô hạn — **MEDIUM**

- **Evidence:** Không có cơ chế retention/TTL/erasure cho business payload, ledger, waiting/decision record hay audit fact trong `src/codology` (grep `retention` chỉ gặp artifact channel + postgres containment của receiver); audit fact giữ `actor_ref`, `tenant_id`, `correlation_id` và `AuditChange.key` — khóa tài nguyên đã commit (`src/codology/actions/audit.py:118-159`); break-glass nhận free-text `reason` từ caller (`src/codology/host/break_glass.py` phần request surface); key registry giữ tombstone vĩnh viễn chống tái cấp phát (`src/codology/host/authority/keys.py:269-350` purge chỉ xóa target đã retire, tombstone còn nguyên); governance model §40 yêu cầu policy riêng cho dữ liệu nhạy cảm/access/retention và cấm ghi nguyên văn mọi input vào log (`docs/official/07-governance-and-security-model.md:207`).
- **Hệ quả:** Dữ liệu cá nhân/nhạy nằm trong payload, khóa tài nguyên dạng email/SĐT, và reason tự do sẽ tồn tại vô hạn cùng DB; nghĩa vụ xóa theo yêu cầu chủ thể dữ liệu (nếu áp dụng) không có đường thực thi. Xung đột với append-only audit là quyết định policy, không tự giải bằng code.
- **Đề xuất xử lý:** OD-M6-03 chốt retention cho từng loại record (payload/ledger/audit/diagnostic log), trường nào được phép chứa free-text/PII, và lập trường erasure (từ chối có ghi lý do, hoặc cơ chế xóa/redact có audit riêng). Ghi vào security policy + runbook.
- **Tiêu chí kiểm lại:** Policy được duyệt tồn tại; có lane/test chứng minh retention chạy đúng (đối tượng hết hạn bị xóa/redact, audit fact về việc xóa được ghi nếu policy yêu cầu) trên exact candidate; không còn free-text không giới hạn đổ vào trường lưu lâu dài nếu policy cấm.

### SEC-07 · Quản lý lỗ hổng dependency chưa có quy trình; SBOM draft trộn toàn bộ lock vào bề mặt phát hành — **MEDIUM**

- **Evidence:** Phân tích `artifacts/sprint-40/workers/S40-T03-A1-sbom-draft.json` tại base: 44 component = toàn bộ `uv.lock`, gồm dev tooling (`pytest`, `pyright`, `ruff`, `ipykernel`…) và `psycopg`/`psycopg-binary` của extra `postgres` (NOT EVALUATED), trong khi closure chạy thật chỉ là 0 (root) / 4 (host). Cả 44 component đều thiếu `licenses` và `supplier`, không có mục `vulnerabilities`; SBOM tự khai draft, không attestation (`S40-T03-A1-provenance.md` §SBOM + notes trong JSON). `pyproject.toml` khai build backend `hatchling>=1.27` (không pin, không xuất hiện trong lock/SBOM) và dev group dùng specifier `>=` (`pyproject.toml:1-3,27-35`); host/postgres extra pin `==` (điểm dương). Grep `.github/workflows/` + `docs/dev/` không có scanner nào (pip-audit/OSV/CodeQL/Dependabot/grype đều vắng).
- **Hệ quả:** Không có cách trả lời "bản phát hành này có CVE nào đang mở không" — SBOM draft nếu phát hành nguyên trạng vừa sai phạm vi (dev tool bị tính là cấu phần phát hành) vừa thiếu thông tin để triage; build từ môi trường mới có thể kéo hatchling khác phiên bản ngoài lock.
- **Đề xuất xử lý:** OD-M6-02/03 chốt: SBOM phát hành chỉ gồm closure của artifact thực phát (root/host/postgres theo profile được duyệt) kèm license; thêm cổng quét lỗ hổng (công cụ + ngưỡng xử lý) vào CI trước khi bật required check; pin build backend trong lock hoặc ghi nhận là build-input có digest trong provenance.
- **Tiêu chí kiểm lại:** SBOM của exact candidate tái sinh đúng closure đã duyệt (đếm component khớp, license/supplier có mặt); CI có job quét phiên bản khóa và báo cáo CVE đi kèm kết quả triage; build hai lượt reproducible vẫn giữ digest như S40-T03.

### SEC-08 · Provenance chỉ chứng thực nhất quán nội bộ, chưa có neo tin cậy (chữ ký/attestation) — **MEDIUM**

- **Evidence:** Admission/channel verify digest nhưng digest lưu ngay cạnh blob trong cùng SQLite channel (`src/codology/artifacts/channel.py` DDL `artifact(kind,name,version,revision,digest,closure_digest,provenance,blob,...)`); kẻ có quyền ghi channel sửa cả blob lẫn digest thì verify vẫn xanh. S40-T03 đã ghi GAP `OD-M6-02-signing` (authority, định dạng, nơi lưu digest tin cậy đều chưa chốt) và draft tự khai không phải attestation. Tamper một byte bị từ chối (evidence S40-T03) chỉ đúng với mô hình "digest ở nơi tin cậy tách riêng" như lane lab S38 — chưa phải property của kênh phân phối.
- **Hệ quả:** Nếu release channel dùng đúng machinery này mà không có neo ngoài, integrity của artifact phụ thuộc hoàn toàn vào quyền ghi của channel DB — cùng lớp đe dọa với SEC-01/SEC-04.
- **Đề xuất xử lý:** Chờ OD-M6-02 chốt ký/attestation; tối thiểu digest phát hành phải được neo ở nơi tách khỏi channel (ký digest manifest bằng khóa owner, hoặc công bố digest qua kênh đã tin). Không được mô tả verify hiện tại là "provenance đáng tin" trong release notes.
- **Tiêu chí kiểm lại:** Artifact exact candidate có chữ ký/attestation verify độc lập được bằng khóa công khai đã công bố; sửa blob hoặc digest trong channel mà không có khóa ký → admission từ chối có test chứng minh.

### SEC-09 · Chặn secret trong artifact/repo dựa trên denylist tên file; `.env.*` không được gitignore — **LOW**

- **Evidence:** `ForbiddenFile` chặn theo tên/hậu tố cố định (`.env`, `id_rsa`, `id_ed25519`, `credentials.json`, `secrets.json`, `.key`, `.pem`, `.p12`, `.pfx`, `.local`, `.sqlite`, `.db`…) (`src/codology/artifacts/build.py:45-76,269-284`) — không quét nội dung; file tên vô hại chứa secret vẫn qua. `.gitignore` chỉ có dòng `.env` (kiểm chứng: `git check-ignore .env.local .env.production` không khớp dòng nào). Điểm dương: wheel được đóng gói theo allowlist `packages=["src/codology"]` (`pyproject.toml:24-25`) nên đường wheel an toàn theo cấu trúc; sdist hiện bị từ chối vì chứa cây dev (S40-T03) nên rủi ro chưa lộ.
- **Hệ quả:** Rò rỉ cần sai lầm của developer (đặt secret vào file lạ tên, commit `.env.local`) — xác suất thấp nhưng không có lưới cuối.
- **Đề xuất xử lý:** Thêm `.env.*` (với ngoại lệ `.env.example` sạch nếu muốn) vào `.gitignore`; nếu sdist được phát hành trong tương lai, bắt buộc content-scan (pattern entropy/key-material) trước admission.
- **Tiêu chí kiểm lại:** `git check-ignore` khớp `.env.local`/`.env.production`; artifact chứa file nội dung-giả-secret bị từ chối ở lane admission (khi sdist được duyệt) hoặc ghi nhận wheel-only là chính sách kèm lý do.

### SEC-10 · Helper quote identifier của PostgreSQL không tự escape — **LOW**

- **Evidence:** `_quoted` ở `adapters/postgres/adapter.py:77-78`, `approval.py:84-85`, `relay.py:123-124`, `unit.py:121-122` chỉ bọc dấu nháy đôi, không escape/validate. An toàn hiện tại nhờ mọi đường đi đều qua validation ở declaration/binding (`adapters/postgres/declaration.py:14-21`, `binding.py:95-96`) và containment validate trước khi `_qualified` (`containment.py:142-150`) — đã đọc và xác nhận. Backend PostgreSQL vẫn NOT EVALUATED (ma trận S40-T01 G3).
- **Hệ quả:** Không khai thác được ở trạng thái hiện tại; rủi ro là regression trong tương lai khi có đường nào nạp tên từ catalog/manifest mà quên validate.
- **Đề xuất xử lý:** Escape `"` thành `""` trong cả bốn helper (defense-in-depth một dòng) khi backend được đưa vào profile; giữ nguyên regex validate là lớp chính.
- **Tiêu chí kiểm lại:** Unit test: identifier chứa `"` bị quote-escape đúng hoặc bị từ chối ở declaration; không thay đổi hành vi với identifier hợp lệ hiện có.

### SEC-11 · Redaction của evidence runner là thay chuỗi chính xác; fingerprint credential có thể bị verify offline — **LOW**

- **Evidence:** `Reporter.clean` chỉ thay các giá trị secret đã đăng ký + thư mục scratch + chuỗi repo (`artifacts/sprint-38/workers/S38-T02-A1-runner.py:132-148`, cùng mẫu ở host journey/deny support) — đường dẫn đã escape trong repr, đường dẫn toolchain ngoài repo, hoặc marker fixture chưa đăng ký đều lọt qua. Report ghi `sha256:<12 hex đầu>` của credential (`S38-T04-A1-deny.py:306-307`): với credential lab entropy thấp, fingerprint là oracle verify offline. Exception trong runner được render theo type-only là điểm dương đã đọc (`S38-T02-A1-runner.py:225,530`).
- **Hệ quả:** Chỉ ảnh hưởng artifact evidence commit vào repo (lab credential vốn dùng-một-lần), không ảnh hưởng thư viện; nhưng chính các report này là bằng chứng phát hành nên mức lộ tối thiểu vẫn đáng kể.
- **Đề xuất xử lý:** Bổ sung scrubber theo pattern (mọi absolute path dạng Windows/POSIX, escape-repr) cho lane phát hành; bỏ fingerprint credential khỏi report phát hành hoặc dùng HMAC với khóa ephemeral không lưu.
- **Tiêu chí kiểm lại:** Report/log của lần chạy lane trên exact candidate sạch cả với pattern-scan độc lập (không chỉ marker tự đăng ký); không còn fingerprint credential trong artifact phát hành.

### SEC-12 · Error text phía operator/tooling còn mang identifier và đường dẫn — **LOW**

- **Evidence:** Console in `refused: {error}` thẳng ra stderr (`src/codology/host/console.py:636`); một số lỗi host nội bộ nhúng `account_id` (`src/codology/host/authority/credentials.py:36,43,77,119`); store bọc sqlite error nguyên văn (`src/codology/host/authority/store.py:79,86`); artifact build báo đường dẫn tuyệt đối khi thiếu file (`src/codology/artifacts/build.py:399,465,738`). Tất cả nằm ở bề mặt operator-only (khác bề mặt agent đã sạch ở §4).
- **Hệ quả:** Không lộ cho agent/tenant; lộ cho người đọc log vận hành/CI capture — khi log được chia sẻ để debug thì account id, cấu trúc thư mục máy, và tên đối tượng xuất hiện ngoài ý muốn.
- **Đề xuất xử lý:** Chuẩn hóa error operator theo cùng mẫu diagnostic đã có (closed vocabulary để chia sẻ, chi tiết thô chỉ ở sink riêng quyền cao); artifact error thay đường dẫn tuyệt đối bằng đường dẫn tương đối theo root đã pin.
- **Tiêu chí kiểm lại:** Chạy các lệnh console/artifact lỗi điển hình và quét output: không account id/đường dẫn tuyệt đối trong kênh được phép chia sẻ; diagnostic sink vẫn đủ thông tin vận hành.

### SEC-13 · Sàn password policy cấu hình được xuống dưới RFC 9106; blocklist phổ biến tối thiểu — **LOW**

- **Evidence:** Mặc định là RFC 9106 low-memory (điểm dương, `src/codology/host/authority/login.py:34,240-246`), nhưng `PasswordProfile` chấp nhận host tự cấu hình xuống `time_cost=2`, `memory_cost=19_456` KiB (~19 MiB) (`login.py:41-44,159-160`) và verify chấp nhận stored hash trong cùng bound (`login.py:193-195`). Bootstrap chỉ bắt buộc độ dài ≥12 (`authority/bootstrap.py:52`) + blocklist 18 mục (`bootstrap.py:61-88`); passphrase đúng luật như `codology12345` vẫn qua (đây là ví dụ suy ra từ luật đã đọc, không phải đã chạy thử).
- **Hệ quả:** Rủi ro nằm ở cấu hình vận hành yếu hơn mặc định hoặc passphrase biên — giới hạn bởi việc tấn công cần đọc được authority store (SEC-04) và throttle chống đoán trực tuyến.
- **Đề xuất xử lý:** OD-M6-03 chốt sàn cấu hình được phép ở production profile (đề xuất: không thấp hơn RFC 9106 low-memory) và cân nhắc blocklist theo corpus phổ biến thay vì 18 mục tự chọn.
- **Tiêu chí kiểm lại:** Profile dưới sàn bị từ chối khởi tạo ở release profile có test; bootstrap từ chối các passphrase trong corpus đã duyệt.

### SEC-14 · Chưa có chính sách công bố lỗ hổng (SECURITY.md) và owner bảo mật — **LOW**

- **Evidence:** Không tồn tại `SECURITY.md` ở root (đã kiểm tra), README/docs không có kênh báo cáo lỗ hổng; OD-M6-03 (owner security, on-call) chưa chốt theo `docs/sprint-plans/sprint-40.md:37`.
- **Hệ quả:** Không có đường tiếp nhận báo cáo bảo mật khi artifact được phát hành ra ngoài; finding này làm chậm mọi xử lý SEC-01…13 sau phát hành.
- **Đề xuất xử lý:** Cùng quyết định OD-M6-03, xuất bản `SECURITY.md` gồm kênh báo cáo riêng tư, thời hạn phản hồi dự kiến, phiên bản nào nhận bản vá bảo mật, và quy trình công bố.
- **Tiêu chí kiểm lại:** File tồn tại ở root tại thời điểm phát hành, liên kết từ README, khớp owner/on-call đã chốt trong OD-M6-03.

### SEC-15 · Bền vững sẵn sàng (availability) còn dư địa: không statement timeout, stderr của child bị vứt bỏ — **LOW**

- **Evidence:** SQLite provider đặt `busy_timeout` (chờ khóa) chứ không có statement timeout/cost cap (`src/codology/adapters/sqlite/provider.py:826-876`); giới hạn trang/truy vấn ở tầng engine (`MAX_LIMIT`/`MAX_LINKS` các module read) là lớp giảm thiểu chính. Launcher probe spawn một thread đọc mỗi frame (`host/launcher.py` phần `_read_frame`) và đặt `stderr=subprocess.DEVNULL` cho child (`launcher.py:471`) — tín hiệu crash/compromise từ child bị mất. Argon2 verify dùng bộ nhớ theo profile tối đa tới 256 MiB mỗi lần (`login.py:44`) — song song nhiều lần đăng nhập tranh bộ nhớ, giảm thiểu bằng throttle theo tốc độ.
- **Hệ quả:** Chỉ ảnh hưởng availability của host local khi dữ liệu lớn hoặc child bất thường; không phải đường rò dữ liệu.
- **Đề xuất xử lý:** OD-M6-03 cân nhắc statement timeout cho query do agent kích hoạt và ghi stderr của child vào sink giới hạn kích thước thay vì `DEVNULL`, nếu profile phát hành mở cho dữ liệu quy mô lớn.
- **Tiêu chí kiểm lại:** Lane query nặng có timeout quan sát được (fail-closed, không treo host); stderr child được ghi có bound và không chứa secret theo quét mẫu.

## 6. Đề xuất tiêu chí xử lý để owner phê chuẩn qua OD-M6-03

Tài liệu này không tự đặt ngưỡng GO. Đề xuất để owner duyệt/chỉnh/sửa trước khi bất kỳ finding nào được coi là "bắt buộc xử lý":

- **Mặc định đề xuất:** CRITICAL/HIGH phải được xử lý hoặc được owner chấp nhận bằng văn bản có thời hạn và điều kiện tái kiểm; MEDIUM phải có quyết định xử lý-hoặc-chấp-nhận cho từng mục trước GO; LOW ghi nhận vào backlog bảo mật với owner.
- **Threat profile phải chốt trước:** actor nào trong §2 nằm trong phạm vi hỗ trợ (đặc biệt: consumer cùng tiến trình không tin cậy? child `omp` không tin cậy có đọc file? PostgreSQL có vào profile?). SEC-01 và SEC-07 thay đổi mức theo chốt này.
- **Đo lường trước khi đặt SLO:** nếu owner muốn ngưỡng số (thời gian xử lý finding, thời gian vá CVE theo mức), phải định nghĩa phương pháp đo theo yêu cầu sprint-40 §Nghiệm thu — hồ sơ này không đặt con số thay owner.
- **Kiểm lại trên exact candidate:** mọi recheck đều chạy lane tương ứng trên đúng candidate phát hành (không bắc cầu PASS từ candidate cũ), và reviewer độc lập xác nhận — theo quy tắc exact-candidate đã áp dụng từ S35/S38.

## 7. Giới hạn của review này

- Review tĩnh trên source + evidence đã commit; không chạy pentest, không fuzz, không chạy lại các lane deny/audit để tạo bằng chứng mới. Các claim về hành vi deny dựa trên record + review của S38-T04 và đọc code đi kèm, không phải lần chạy độc lập của attempt này.
- Backend PostgreSQL chỉ được đọc tĩnh ở mức binding/adapter chính; không có lane chạy thật nên mọi nhận định về nó đều ở mức "chưa evid".
- Không xét: bảo mật của chính bản dựng `omp` (ngoài pin version string đã xét), bảo mật hệ điều hành của máy triển khai, và dữ liệu thật ngoài fixture.
- Mức độ từng finding là đánh giá của worker để owner phê chuẩn; việc phân loại lại thuộc OD-M6-03.
