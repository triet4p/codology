# S40-T01 · Draft ma trận hỗ trợ từ evidence (PREP ONLY)

**Trạng thái tài liệu:** DRAFT để review độc lập (cycle S40-T01-C1). Tài liệu này **không hứa hỗ trợ** bất kỳ API/profile/backend nào, **không ký readiness**, và không thay quyết định OD-M6-01. Mọi nhãn `EVIDENCED` chỉ có nghĩa "đã có bằng chứng lab scoped trên đúng candidate/profile đã chạy", không có nghĩa "được hỗ trợ".

- **Base:** `9f3a39a01b2fa4ab0980c98544a181020f23bd52` (điểm bắt đầu của attempt S40-T01-A1).
- **Nguồn evidence duy nhất được phép điền ô:** S36 (regression/profile, T01–T10) và S38 (T01–T06 + T09 lanes trên integrated candidate), kèm dossier S38-T07 cho các giới hạn đã khai. Không suy PASS giữa hai profile, không kế thừa verdict giữa artifact khác nhau (quy tắc exact-candidate của S35/S38).
- **Ngoài phạm vi ở đây:** hợp đồng public API (S40-T02), build/provenance (S40-T03), CI profile cam kết (S40-T04), ký GO/NO-GO (S40-T11).

## Chú giải nhãn

- `EVIDENCED` — có evidence cụ thể (record/review/commit của đúng lane) trên đúng profile của cột; phạm vi chỉ đúng như record ghi, kể cả `NOT_CHECKED` đi kèm.
- `EXPERIMENTAL` — có tiếp xúc thật nhưng không có lane cô lập hoặc còn residual đã khai; không dùng để hứa.
- `NOT EVALUATED` — không có evidence trong S36/S38 cho ô đó.
- `GAP-OD-M6-01` — ô chỉ điền được khi owner chốt OD-M6-01 (xem sổ GAP ở §3); hiện ghi GAP, không hứa, kèm disposition đề xuất.

## 1. Ma trận capability × evidence profile

Profile của hai cột:

- **P36-REG** — regression profile của S36: Python 3.13 (lane pin 3.13; `pyproject.toml` khai `requires-python = ">=3.13"`), SQLite do test sở hữu, chạy local trên Windows host; workflow cho `ubuntu-latest` đã viết nhưng chưa có lần chạy remote được ghi nhận trong S36 (checkpoint của S36 không push; bật required check là thao tác GitHub của owner theo OD-S36-02).
- **P38-INT** — integrated candidate của S38: Python 3.13 trên Windows host, SQLite file-backed, wheel non-editable cài ngoài checkout, launcher `omp` pin `19.4.11`, runner không tương tác với exit contract `0=PASS / 1=FAIL / 2=BLOCKED`.

| Capability / API / adapter / backend | P36-REG (S36) | P38-INT (S38 T01–T06, T09) | Cần OD-M6-01? |
| --- | --- | --- | --- |
| Action invoke / governed write (`actions/engine.py`) | EVIDENCED — parity T05 (`invoke` 42→13, harness 22/22 bền) + default lane 261/262; review S36-T05-C1-R2 PASS, checkpoint `542b3d1` | EVIDENCED — T03 journey: Function → validate/invoke → pending/COMMITTED, pin `2.0.0`; review S38-T03-C1-R1 PASS, commit `03e95ca` | GAP-OD-M6-01 cho *public promise* (G1); disposition: giữ internal/experimental cho tới T02 |
| Governed read / resolve / traverse phía đọc (`adapters/sqlite/provider.py`, `read/`) | EVIDENCED — parity T04 (`fetch` 47→4, harness 57/57) trong default lane; review S36-T04-C1-R2 PASS, checkpoint `20af074` | EXPERIMENTAL — đọc/resolve có trong T03 journey, nhưng *traverse* nằm trong residual M4 MỞ của dossier T07, không có lane traverse cô lập ở S38 | GAP-OD-M6-01 cho public promise (G1) |
| SQLite Link route adapter (`adapters/sqlite/link_routes.py`) | EVIDENCED — T03 tách `execute_route` 62→6, default lane giữ; review S36-T03-C1-R1 PASS, checkpoint `9265066` | EXPERIMENTAL — chỉ tiếp xúc qua journey T03, không có lane link-route cô lập trên integrated candidate | GAP-OD-M6-01 cho public promise (G1) |
| SQLite migration planning (`adapters/sqlite/migration_plan.py`) | EVIDENCED — T02 `resource_plans` 65→3, helper max 12; review S36-T02-C1-R1 PASS, checkpoint `2b67923` | EVIDENCED (scoped) — preflight/lane upgrade T06 dùng migration thật; review S38-T06-C1-R1 PASS, commit `8ab8392` | Không riêng; public promise xem G1 |
| Schema migration / upgrade additive (`adapters/sqlite/schema_migration.py`) | EVIDENCED (scoped) — thuộc default regression lane của S36 (T06 selector, 262 passed; T10 parity); không có lane upgrade-reverse riêng | EVIDENCED (scoped) — T06: 23 PASS + 1 NOT_CHECKED, additive qua migration thật giữ pin `2.0.0`, commit đúng 1 lần, breaking bị denied tại preflight, default không restore. *Reverse migration: NOT EVALUATED* (dossier T07 loại trừ tường minh) | GAP-OD-M6-01 cho cam kết upgrade chiều ngược/yêu cầu migration support mặc định (G2) |
| Host authority: principal/tenant/scope, approval, revoke (`src/codology/host/`) | EVIDENCED (scoped) — host subset trong default lane S36 (T06/T08); không phải lane host-thật độc lập | EVIDENCED (scoped) — T03 approver riêng tách khỏi consumer; T04 deny 26 PASS (16 deny): cross-tenant 2 chiều + revoke giữa bước + replay-sau-revoke deny không mutation; review S38-T04-C1-R1 PASS, commit `3fe1759`. Vector KO-ACL: **NOT_CHECKED** ở mọi lane (xem G6) | GAP-OD-M6-01 cho authority làm *support mặc định* (G2, G6) |
| Durable store / relay / resume sau restart (SQLite file-backed) | EXPERIMENTAL — restart/cross-process thuộc proof-runner lane tách riêng, không nằm trong default lane đã chạy ở S36 | EVIDENCED (scoped) — T05: 21 PASS + 1 NOT_CHECKED (11 resume), fresh-session resolve + reauthorize, mất receipt → reconcile COMMITTED không double-commit, lỗi giữa invoke rollback sạch; T09: hai tiến trình ngoài checkout, B mở lại replay cùng execution đúng 1 commit; review S38-T05-C1-R2 PASS (`128f039`), S38-T09-C1-R1 PASS (`f46256a`) | GAP-OD-M6-01 cho durability như cam kết mặc định (G2) |
| Exact pin / replay / reconcile (không double-commit) | EVIDENCED (scoped) — invariants exact-pin/replay trong scoped regression lane của S36 | EVIDENCED (scoped) — T03/T05/T06 cùng giữ pin `2.0.0` và commit đúng 1 lần qua replay/reconcile (record từng lane) | GAP-OD-M6-01 cho public promise (G1) |
| Deny / fail-closed (revoke, cross-tenant, lỗi giữa invoke) | EVIDENCED (scoped) — ca âm/no-mutation trong default lane S36 | EVIDENCED (scoped) — T04 (16 deny, không mutation) + T05 lỗi-giữa-invoke rollback sạch; FAIL/BLOCKED fixtures từng lane đối chứng được (dossier T07 đếm 16 report khớp độc lập) | Không riêng |
| Admission / clean install: wheel non-editable ngoài checkout | EXPERIMENTAL — S36 chạy từ checkout với `uv`/lockfile; bằng chứng cài-sạch ngoài checkout thuộc lane proof/clean-install, không phải default lane | EVIDENCED (scoped) — T01 manifest admission PASS (12/12 + rerun độc lập), root wheel tái hiện 2 build offline; T09 cài wheel pin ngoài checkout thật; review S38-T01-C1-R1 PASS, checkpoint `a4286a8` | GAP-OD-M6-01/02 cho publish/provenance (G7) — T03 xử lý, ở đây không hứa |
| Host launcher `omp` (pin `omp/19.4.11`, `host/launcher.py`) | NOT EVALUATED — OD-S36-02 loại AI credential khỏi workflow PR; không có lane omp trong S36 | EVIDENCED (scoped) — T01 admission pin runtime; T02 runner: thiếu `omp` → BLOCKED có JSON, exit contract 0/1/2, teardown sạch; review S38-T02-C1-R2 PASS, checkpoint `be33617`; live turn dùng launcher này được chạy trong T03 (xem hàng AI consumer), chất lượng đầu ra không được claim | GAP-OD-M6-01 cho launcher như bề mặt mặc định (G2) |
| App consumer thật (principal app qua biên host duy nhất) | NOT EVALUATED — S36 chỉ có regression/unit lane, không có app consumer thật ngoài quy trình test | EVIDENCED (scoped) — T03 journey dùng consumer thật qua cùng hợp đồng host, semantics pending/COMMITTED như các consumer còn lại; review S38-T03-C1-R1 PASS | GAP-OD-M6-01 cho public promise tới app ngoài (G1) |
| Automation consumer thật (principal riêng, replay dedup, reconcile-first) | NOT EVALUATED — như trên, ngoài phạm vi S36 | EVIDENCED (scoped) — trong T03 journey (3 consumer thật cùng semantics); ngữ nghĩa replay/revoke-fail-closed đã khóa ở S37-T05 và được T03/T04 dùng lại trên integrated candidate | GAP-OD-M6-01 cho public promise (G1) |
| AI consumer qua `omp` child (live turn, tool → pending → approver decide → COMMITTED) | NOT EVALUATED — xem hàng launcher | EVIDENCED (scoped) — T03 chạy AI live thật cùng journey: child `omp/19.4.11` riêng, lượt model thật đi `host_read_query → host_read_resolve → host_function_call → host_business_invoke`, invoke trả `AWAITING_APPROVAL`, observer pending, replay dedup; 46 PASS + 1 NOT_CHECKED (KO-ACL), semantics giống hệt app/job; review S38-T03-C1-R1 PASS. Điều kiện chạy: cờ live-model + key hiện diện trong env, payload chỉ là fixture tổng hợp; dossier T07 không claim AI quality benchmark | GAP-OD-M6-01 (G1, G8): không hứa AI consumer mặc định hay chất lượng đầu ra |
| Audit read/observer (`host/audit_read.py`, `audit_export.py`) | EXPERIMENTAL — có test trong regression lane, không có lane audit riêng | EXPERIMENTAL (partial) — dossier T07 truy F09 ở mức *partial*; F09 audit nằm trong residual khiến M4 MỞ, không có lane audit cô lập đạt đầy đủ ở S38 | GAP-OD-M6-01 (G1); disposition: giữ partial, không nâng nhãn bằng suy luận |
| Traversal công khai qua read surface | EXPERIMENTAL — traversal tests trong scoped lane S36 (bản đồ ca T07) | NOT EVALUATED (riêng) — dossier T07 liệt kê traverse trong các điểm giữ M4 MỞ; không có lane traverse PASS cô lập ở S38 | GAP-OD-M6-01 (G1) |
| Public wire (`host/rpc.py` và định dạng wire) làm bề mặt công khai | NOT EVALUATED — S36 giữ nguyên API/import/error, không mở wire công khai | NOT EVALUATED — S37/S38 tuyên bố không mở rộng public wire/SDK (proposal S37, dossier T07) | **GAP-OD-M6-01 (G4)** — mặc định *không* công khai; disposition ở §3 |
| Delivery receiver | NOT EVALUATED | NOT EVALUATED — dossier T07 loại trừ receiver delivery tường minh | **GAP-OD-M6-01 (G5)** |
| PostgreSQL backend (`adapters/postgres/`) | NOT EVALUATED — OD-S36-02: không cài gate PostgreSQL trên workflow PR | NOT EVALUATED — dossier T07: không claim PostgreSQL consumer-compatibility; code tồn tại trong cây không phải evidence | **GAP-OD-M6-01 (G3)** — D5 PostgreSQL không mặc định |
| Backend/driver khác SQLite/PostgreSQL | NOT EVALUATED | NOT EVALUATED | NOT EVALUATED; chỉ thành hàng khi có lane riêng (T04) |

## 2. Ma trận nền tảng: OS × Python × backend

Mỗi ô là một tổ hợp đã chạy thật (hoặc chưa) trong S36/S38. Tổ hợp không có dòng riêng nghĩa là chưa xét, không mặc định kế thừa từ ô kề.

| OS | Python | Backend lưu trữ | P36-REG | P38-INT |
| --- | --- | --- | --- | --- |
| Windows (host 10.0.26300, x64) | 3.13 | SQLite file-backed | EVIDENCED (scoped) — default + scoped lane chạy local (261/262 passed, T06/T09/T10) | EVIDENCED (scoped) — T01–T06/T09 trên integrated candidate tại base của từng lane |
| Windows | 3.13 | SQLite test-owned (file tạm của test) | EVIDENCED — default lane là nơi các T02–T05 parity được rerun | EXPERIMENTAL — chỉ qua cơ chế test của runner, không phải profile của lane tích hợp |
| Linux (`ubuntu-latest`) | 3.13 | SQLite (mọi dạng) | EXPERIMENTAL — `regression.yml`/`proof.yml` (`runs-on: ubuntu-latest`, pin Python 3.13) đã viết và kiểm local từng lệnh (T09, fault harness 11/11); **chưa có lần chạy remote được ghi trong S36** (checkpoint không push; required-check là thao tác GitHub của owner, OD-S36-02 đã duyệt) | NOT EVALUATED — không lane S38 nào chạy trên Linux |
| macOS | bất kỳ | bất kỳ | NOT EVALUATED | NOT EVALUATED |
| Windows/Linux | 3.12 | SQLite | NOT EVALUATED — sàn khai báo `>=3.13` không phải bằng chứng chạy; mọi lane đều pin 3.13 | NOT EVALUATED |
| Windows/Linux | 3.14+ | SQLite | NOT EVALUATED — như trên | NOT EVALUATED |
| Windows/Linux | 3.13 | PostgreSQL (D5) | NOT EVALUATED — xem hàng PostgreSQL ở §1 | NOT EVALUATED — xem hàng PostgreSQL ở §1 |
| Windows/Linux | 3.13 | Backend khác | NOT EVALUATED | NOT EVALUATED |

## 3. Sổ GAP cần OD-M6-01 (không hứa, không điền)

Mỗi GAP dưới đây là một ô/bề mặt mà evidence lab hiện có **không đủ** để thành cam kết. Cột cuối là disposition đề xuất khi ô không đạt tại thời điểm chốt OD-M6-01 — đề xuất, không phải quyết định.

| Mã | Ô/bề mặt | Vì sao là GAP | Disposition đề xuất khi không đạt/chưa đạt |
| --- | --- | --- | --- |
| G1 | Public API promise: ổn định import/error/schema cho consumer ngoài repo (kể cả app/automation/AI consumer khi ra ngoài lab) | S36 khóa "không đổi API" để giữ parity nội bộ; S38 chứng minh consumer qua biên host trong lab. Không quyết định nào biến bề mặt này thành public contract. Thuộc S40-T02. | Giữ nhãn internal/experimental; T02 chỉ hứa đúng tập đã inventory + có kiểm consumer cũ; ô thừa ngoài tập đó vẫn GAP |
| G2 | Support mặc định: tuyên bố profile nào là "được hỗ trợ mặc định" (OS/Python/backend/capability) | Evidence chỉ scoped theo lane; chưa owner nào chọn tập mặc định. OD-M6-01 là quyết định chọn đó. | Không có mặc định: mọi profile ngoài quyết định của owner đều chỉ là evidence lab; T04 chỉ lập CI cho đúng tập owner chọn |
| G3 | PostgreSQL (D5) như backend mặc định hoặc tương đương SQLite | Không lane S36/S38 nào chạy PostgreSQL; dossier T07 loại trừ consumer-compatibility claim. Code `adapters/postgres/` tồn tại không thay evidence. | Loại khỏi mặc định; giữ NOT EVALUATED cho tới khi có lane PostgreSQL riêng trên exact candidate và owner duyệt vào tập G2 |
| G4 | Public wire (định dạng `host/rpc.py`) là bề mặt công khai | S37/S38 tuyên bố không mở rộng public wire/SDK; chưa có quyết định công khai wire. | Mặc định wire là nội bộ; consumer ngoài chỉ qua bề mặt mà T02 công bố |
| G5 | Delivery receiver | Dossier T07 loại trừ; không lane nào chứng minh receiver delivery. | Không claim; hàng receiver chỉ mở khi có lane + quyết định riêng |
| G6 | KO-ACL (vector X-01: consumer bị tách bằng ACL/PID không đọc được authority store) | Mọi lane S38 đều mang `NOT_CHECKED` cho vector này; carve-out được chấp nhận ở mức phi-production theo OD-M4-03 (một phần), dossier T07 giữ là residual mở. | Giữ carve-out tường minh; không đóng bằng suy luận "đã deny ở host thì ACL không cần"; M6/security (T05) quyết trước khi mọi nhãn nào chạm production |
| G7 | Pin release version, deprecation/retention, chính sách version của schema/pin | Chưa có quyết định OD-M6-01/02; evidence hiện tại pin theo lane (`2.0.0`, `omp/19.4.11`), không phải chính sách release. | Không hứa tương thích chéo phiên bản ngoài cặp đã chứng minh (ví dụ cặp upgrade T06); versioning thuộc T02/T03 |
| G8 | AI consumer mặc định + chất lượng/retention của live turn | Live turn đã evidenced trong lab (S37-T06, chạy lại trong S38-T03) nhưng phạm vi payload fixture/thật đã nới theo OD-M4-02-AMEND/AMEND2 cho lab, không phải chính sách sản phẩm; không có AI quality benchmark (dossier T07). | Giữ thước lab cho AI consumer; mọi hứa hẹn mặc định/chất lượng thuộc quyết định riêng của owner, không suy từ launcher pin hay live-turn PASS |

## 4. Quy tắc suy diễn (để review đối chiếu từng ô)

- Ô trống không tồn tại: mọi hàng đều có nhãn ở cả hai cột profile và cột OD-M6-01.
- `EVIDENCED` không bắc cầu: bằng chứng ở P36-REG không nâng nhãn P38-INT và ngược lại; bằng chứng lab không thành cam kết support (G2).
- `NOT_CHECKED` đi kèm không bị nuốt: các lane S38 đều loại trừ vector KO-ACL khỏi `verdict_scope` của PASS report (dossier T07); nhãn `EVIDENCED (scoped)` ở hàng host authority phải đọc kèm caveat đó và G6.
- Thay đổi candidate/app/policy/graph/layout làm nhãn của ô chịu tác động hết hiệu lực cho tới khi chạy lại đúng lane đó (quy tắc exact-candidate kế thừa từ S35/S38) — ma trận này khóa theo các candidate đã ghi trong record từng lane, không khóa một release candidate.
- Các ô `NOT EVALUATED`/`EXPERIMENTAL` chỉ đổi nhãn bằng lane mới trên exact candidate (S40-T04) hoặc quyết định owner (OD-M6-01), không bằng diễn giải lại evidence cũ.

## 5. Giới hạn của draft này

- Draft chỉ tổng hợp S36 + S38 theo đúng phạm vi giao; không ôn lại evidence các sprint trước (S35 profile, clean-install lanes) như cột riêng — nơi nào S38 dùng lại chúng (T01 admission), draft dẫn chiếu qua record S38.
- Dossier S38-T07 giữ **M4 MỞ** (X-01/KO-ACL, traverse, F09 audit partial, sign-off); draft này không đóng bất kỳ điểm nào trong số đó và không mở pilot hay production.
- Không ô nào trong tài liệu này cấu thành support promise, release note, hay readiness signature. Bước kế tiếp thuộc review độc lập C1; commit/push chỉ sau PASS theo đúng route của task.
