# Dossier M4 — Truy vết claim F13/F08/F09/F12 tới candidate, vector và review (Sprint 38)

- **Task / attempt / agent:** S38-T07 / S38-T07-A1 / `S38T07Dossier` (`silver-task`, route L+R)
- **Criterion reference:** `docs/sprint-plans/sprint-38.md` T07 + T01–T06 outputs + OD-M4-04 + OD-M4-05 (`docs/sprint-plans/sprint-37.md` cho OD-M4-01..04; OD-M4-05 tại `docs/sprint-plans/sprint-38.md:32`)
- **Base:** `8ab83920059c8a3e16b2f55aa266f0de17f58ece` (`8ab8392`, commit T06)
- **Candidate revision (mọi lane T02–T06):** `bff84cb2ed57faed58d69b3088188b8da1257adc` (`bff84cb`, checkpoint S37-T06)
- **Phạm vi dossier:** truy vết bằng chứng đã có; không chạy lại vector T02–T06, không quyết M4 thay owner, không mở pilot/S39.

## Verdict dossier: M4 MỞ

**M4 chưa đóng.** Dossier không tự đóng M4. Theo OD-M4-05, owner quyết M4 riêng sau dossier; phê duyệt M4 chỉ khi mọi vector bắt buộc có verdict đúng profile, review đúng snapshot và owner sign-off (`docs/sprint-plans/sprint-38.md:11`). Các ô bắt buộc còn thiếu/chưa được thiết lập trên candidate tích hợp gồm: ô X-01 KO-ACL giữ `NOT_CHECKED`, ô traverse chưa được chạy trên candidate đã pin, và phạm vi audit F09 ngoài ledger/observer quan sát được (§5–§6). Các residual đã được owner chấp nhận một phần qua carve-out OD-M4-03 vẫn là residual risk phải được owner xác nhận khi quyết M4, không phải PASS.

Dossier khuyến nghị giữ **M4 MỞ, chờ owner duyệt** và **không mở pilot** cho tới khi owner chốt các điều kiện ở §7. Không dùng PASS lab M2/M3 hay ghép PASS giữa hai profile khác nhau để thay thế (OD-M4-05).

## 1. Candidate chung và lineage bằng chứng

Mọi vector T02–T06 đều chạy trên cùng một candidate đã admit ở T01. Đây là điều kiện để các PASS ghép lại thành một profile duy nhất thay vì ghép profile rời.

| Thành phần candidate | Giá trị đã pin / quan sát | Nguồn |
| --- | --- | --- |
| Revision | `bff84cb2ed57faed58d69b3088188b8da1257adc` | `S38-T01-A1-admission-manifest.json:revision`; mọi PASS report T02–T06 |
| Root wheel digest | `sha256:7abd4b882378b2deba097b295e8122708a23b108d69fee91fe14497e57c07517` (2 lượt build offline khớp) | Manifest T01; review `S38-T01-C1-R1` |
| Closure 5 wheel | `codology 0.1.0`, `argon2-cffi 25.1.0`, `argon2-cffi-bindings 26.2.0`, `cffi 2.1.1`, `pycparser 3.12` | Manifest T01 `wheels`; `candidate.inventory` mọi PASS report |
| Contract / definitions | `m4-consumer/1.0.0`; `procurement.purchase_order 1.0.0`, `procurement.approve_purchase_order 2.0.0`, `procurement.finance_projection 1.0.0`, `finance.budget 1.0.0`, `finance.reserve_budget 1.0.0` | Manifest T01 `profile` |
| Paired graph | `declarations.py` pin `2.0.0`, newer-default `2.1.0`/`1.1.0`, role `paired_graph` (một file graph, không phải wheel thứ hai) | Manifest T01; review `S38-T01-C1-R1` §5 |
| Staged consumer/graph/schema/fixture | 12 file, 12 role digest (`app`, `automation`, `ai`, `graph`, `paired_graph`, `schema`, `fixture`, `function_graph`, `observer`, `durable_runtime`, `example_consumer`, `runtime_wiring`) | Manifest T01 `app_files`/`roles` |
| Runtime | `omp/19.4.11` observed = launcher pin; Python `3.13.17`, SQLite `3.50.4`, Windows | Manifest T01 `runtime`; vector `runtime-pins` mọi lane |
| Installed origin | child `-I` resolve `codology` từ `Lib/site-packages/codology/__init__.py`; inventory 5 khớp admission | Vector `child-origin`/`child-inventory` mọi lane |
| Nội dung host checkout ≡ wheel đã cài | `git diff --stat bff84cb..8ab8392 -- src examples` trống (kiểm tại dossier này) | T03–T06 records + đối chứng dossier §8 |

Lưu ý vị trí: env/consumer staged nằm dưới `.tmp/` (ignored) ngoài cây import `src/` của checkout, đúng mẫu installed-candidate lane; reviewer T01 ghi đây là giới hạn diễn giải “ngoài checkout” nếu owner hiểu là ngoài filesystem checkout (`S38-T01-C1-R1` §4).

| Lane | Đầu ra chính | Review độc lập | Commit ghi nhận |
| --- | --- | --- | --- |
| T01 Admission | Manifest `S38-T01-A1-admission-manifest.json` verdict PASS, 12/12 case; test installed candidate 10/10; regression engine 20/20 | `S38-T01-C1-R1` **PASS** vòng 1 (rerun evidence 12/12) | `a4286a8` checkpoint, không push |
| T02 Runner | Runner exit `0/1/2`, 4 report PASS/FAIL/BLOCKED/BLOCKED-omp; teardown removed mọi verdict | `S38-T02-C1-R1` changes_requested (F1 missing-omp crash + F2/F3 LOW) → `S38-T02-C1-R2` **PASS** | `be33617` checkpoint, không push |
| T03 Journey dương | `S38-T03-A1-journey.json` 46 PASS + 1 NOT_CHECKED | `S38-T03-C1-R1` **PASS** vòng 1 (rerun độc lập PASS + BLOCKED, gồm lượt AI live) | `03e95ca` worker commit, không push |
| T04 Deny qua host | `S38-T04-A1-deny.json` 26 PASS + 1 NOT_CHECKED (16 deny vector) | `S38-T04-C1-R1` **PASS** vòng 1 (rerun PASS + BLOCKED) | `3fe1759` worker commit, không push |
| T05 Resume/restart | `S38-T05-A1-resume.json` 21 PASS + 1 NOT_CHECKED (11 resume vector) | `S38-T05-C1-R1` changes_requested (F1 begin-delta đo sai đối tượng) → `S38-T05-C1-R2` **PASS** | `128f039` worker commit + push theo plan S38 |
| T06 Upgrade | `S38-T06-A1-upgrade.json` 23 PASS + 1 NOT_CHECKED | `S38-T06-C1-R1` **PASS** vòng 1 (rerun PASS + BLOCKED) | `8ab8392` worker commit + push theo plan S38 |

Mỗi lane T02–T06 đều có đủ bộ ba artifact PASS/BLOCKED/FAIL (json + log) cùng exit contract T02: `0=PASS`, `1=FAIL`, `2=BLOCKED`; `verdict_scope` của từng PASS report loại trừ tường minh vector KO-ACL `NOT_CHECKED`. Reviewer từng lane rerun độc lập PASS + BLOCKED bằng credential lab mới; FAIL demo được rerun độc lập chỉ ở T02 (và các case fail-closed ở T01), còn T03–T06 FAIL demo không được rerun độc lập (§6).

## 2. Nền móng: admission (T01) và exit contract (T02)

Hai lane này không tự nó chứng minh claim nghiệp vụ F13/F08/F09/F12, nhưng là điều kiện để mọi claim sau đó có ý nghĩa trên một candidate exact.

- **Admission T01:** sai pin (kể cả omp pin `19.4.11`) fail closed trước khi destination admission được tạo; 6 damage case trong test (wrong omp/contract/definition/paired/app bytes/wheel bytes) và 4 damage case trong evidence đều bị từ chối với reason cụ thể. Root wheel tái hiện trong 2 lượt build offline với cùng digest. Child probe độc lập xác nhận origin trong site-packages, inventory, graph/schema/toolset pins.
- **Exit contract T02:** credential chỉ qua env `CODOLOGY_T02_RUNNER_CREDENTIAL` (thiếu/rỗng → BLOCKED exit 2 ngay, giá trị không in/log/lưu, chỉ fingerprint sha256 12 hex); pin runtime lấy từ chính `--manifest` do user chỉ định (sửa F2 vòng R2); thiếu omp runtime → BLOCKED exit 2 kèm JSON report thay vì crash (sửa F1 vòng R1/R2); readback identity assert membership/roles đủ 6 subject (sửa F3). Teardown `removed` ở cả 4 demo; không residue `.tmp/s38-t02-runner-*`; leak scan sạch secret/path tuyệt đối/traceback.
- **Giới hạn nền móng:** identity provisioning ở T02 chạy trong tiến trình host parent dùng chung `provision_subjects` của S37 (khai báo tường minh trong record T02); candidate vector chạy trong child `-I` env sạch. T02 không chạy hành trình nghiệp vụ — đó là việc của T03+.

## 3. Truy vết từng claim

Nguồn định nghĩa claim: bảng F01–F15 trong `docs/product-readiness.md:26-31`. Dossier chỉ truy vết đúng bốn claim được giao (F13/F08/F09/F12) trên profile S38.

### F13 — Business contract dùng chung cho app, automation, người và AI

Claim nguồn (`docs/product-readiness.md:31`): cùng một business contract/action version cho app, automation, người và AI; không chép SQL/policy/threshold; có deny, pending, reconcile; AI consumer thực sự discover → validate → invoke qua cùng engine, scope hẹp, có deny và approval, không dựa vào prompt để phân quyền.

| Mắt xích | Bằng chứng cụ thể |
| --- | --- |
| Candidate | Contract `m4-consumer/1.0.0` + pin hành động `procurement.approve_purchase_order 2.0.0` trong manifest T01; 3 staged consumer digest (`inbox_app.py`, `automation_job.py`, `ai_consumer.py`) khớp manifest ở vector `staged-consumer-digests` T03 |
| Vector dương T03 | 46 PASS + 1 NOT_CHECKED: app 12 vector, job 11 vector, AI 11 vector (kèm candidate/teardown vectors). Cả ba đi discover → read/resolve → Function (`120000`) → validate (preflight job reconcile-first) → invoke pending → observer pending → replay-pending dedup cùng execution → approver riêng decide → resume COMMITTED → replay-after-commit. Vector `observer-same-action-semantics` PASS: summary pending/committed của cả 3 consumer identical, cùng ledger action và pin `2.0.0` |
| Vector AI thật | `ai-spawn-pinned-child` + `ai-live-turn-sequence`: child `omp/19.4.11` thật qua RPC, lượt model thật served đúng `host_read_query → host_read_resolve → host_function_call → host_business_invoke`, invoke trả `AWAITING_APPROVAL`; không mock/transcript. Thiếu live prerequisite → BLOCKED exit 2 theo hợp đồng, không mock thay thế |
| Vector deny/approval (bổ trợ) | T04: approver tách riêng, decide sai hình dạng/hết hạn bị từ chối (§F08); T03: approver principal `approver-reviewer` riêng ngoài luồng gọi của cả 3 consumer |
| Review | `S38-T03-C1-R1` PASS vòng 1; reviewer rerun độc lập PASS exit 0 (46 PASS + 1 NOT_CHECKED, khớp từng vector) và BLOCKED exit 2, có lượt model live thật trong rerun |
| Commit | `03e95ca` trên base `be33617`; candidate revision vẫn `bff84cb` |

**Verdict F13 (bounded):** được thiết lập trên profile S38 cho app + automation + AI qua cùng contract/pin, có deny/approval/replay/reconcile và AI live turn thật. Giới hạn bắt buộc giữ nguyên khi đọc verdict này:

- “Người” trong bằng chứng là principal approver riêng (`approver-reviewer`), không phải người dùng thật/end-user ngoài lab.
- AI resume do host parent dispatch dưới cùng principal `ai-requester` sau decision của approver; contract §8 không bind resume cho model — không claim model tự resume.
- Function phía app/job đi qua governed toolset/host transport dưới grants sống của phiên consumer (consumer build đóng băng digest không tự gọi Function); AI gọi Function thật trong lượt live. Validate phía app/AI là preflight, phía job là reconcile-first.
- Traverse vắng trong discover cả 3 consumer là semantics đúng của hành trình đã pin không khai Link (contract §6.4); ô traverse vì thế **chưa được chạy** trên candidate tích hợp này (§4).
- Host parent cùng tiến trình + C-03 structural áp dụng (§5); rerun live cần flag env + key hiện diện, thiếu thì BLOCKED chứ không PASS giả.

### F08 — Governance là đặc tính của engine

Claim nguồn (`docs/product-readiness.md:26`): host cấp Principal/ReadGrant, live authority; scope read/invoke, delegation hẹp, callback deny không kết thúc execution, quyền đọc record/effect tách; còn thiếu biên xác thực với host thật, freshness/revocation, cross-tenant, error redaction.

| Mắt xích | Bằng chứng cụ thể |
| --- | --- |
| Candidate | Cùng candidate T01; identity/tenant do runner T02 provision từ approved resources, readback 6 subject (approver/self đúng role, membership active) ở T02 `identity-tenant-readback` |
| Vector deny T04 | 26 PASS + 1 NOT_CHECKED, gồm 16 deny vector: cross-tenant own-reads + resolve/invoke hai chiều bị `read/invoke refused` không lộ nội dung, begin-delta 0; revoke giữa query→resolve, sau validate (invoke + replay cùng args vẫn deny), ngay tại cổng ghi cuối trong invoke (rollback, observer nguyên), trước resume (resume + replay deny); handle forged/raw-id/cross-session/dead-session và locator sửa 1 ký tự/handle-đóng-vai-locator đều refused; 6 biến thể payload thừa/thiếu khóa, tool lạ ngoài surface, query tự khai `tenant`/`permissions` đều refused không lộ; decide sai fingerprint/enum/thừa khóa và decide sau `expires_at` đều `approval refused`, decisions vẫn 0 |
| Vector bổ trợ | T03: approver riêng ngoài luồng gọi, replay sau commit qua reconcile không chạy lại nghiệp vụ; T05: fresh session resolve dưới snapshot reauthorize của grants sống, lỗi giữa invoke rollback sạch; T02: thiếu credential/omp → BLOCKED, không skip xanh |
| Review | `S38-T04-C1-R1` PASS vòng 1; rerun độc lập PASS exit 0 (26 PASS + 1 NOT_CHECKED, set vector/detail identical sau chuẩn hoá fingerprint) và BLOCKED exit 2; leak marker nội dung đối phương sạch trong report/log rerun và worker |
| Commit | `3fe1759` trên base `03e95ca` |

**Verdict F08 (bounded):** deny semantics của engine qua host toolset thật được thiết lập trên candidate tích hợp: cross-tenant, live revoke grant, handle/locator sai, payload/tool sai, decide hết hạn — đều deny không mutation/không lộ. Giới hạn bắt buộc:

- **X-01/KO-ACL:** vector “consumer cùng SID không mở trực tiếp DB/authority bằng file ACL” là `ko-acl-direct-file-access = NOT_CHECKED` ở **mọi** lane T02–T06 theo carve-out OD-M4-03; PASS của T04 không suy ra vector này. Đây là ô bắt buộc chưa kiểm (§5–§6).
- Host parent cùng tiến trình; deny vectors đi qua host toolset/durable invoker dùng chung, không có lượt tấn công live bằng model trong T04 (hành trình dương qua AI live ở T03) — không suy diễn riêng cho model.
- Handle hết hạn theo đồng hồ không được claim bằng vector TTL thật: minh chứng là handle phiên đã đóng/của phiên khác; hết hạn theo đồng hồ được chứng minh ở tầng pending approval qua `expires_at`.
- Revoke ở đây là thu hồi permission grant qua AuthorityStore (đường operator của host, kiểm live từng dispatch), không phải revoke membership/phiên chết — nhóm đó thuộc lane S37-T02, không lặp lại ở S38.
- Error redaction được quan sát ở mức refusal text đồng nhất + không marker nội dung trong reply/report; dossier không suy ra threat model đầy đủ cho adapter/handler/secrets.

### F09 — Audit và provenance

Claim nguồn (`docs/product-readiness.md:27`): execution/request ledger, decision-attempt audit và effect state ở mức local; **không đủ** để suy ra audit mọi cửa/mọi attempt hay provenance chuẩn. Còn thiếu: scope audit hành động/deny/read/decision/effect, schema + correlation actor–tenant–revision–outcome, truy cập/retention/redaction, export, cơ chế bền/tamper-evidence nếu profile yêu cầu.

| Mắt xích | Bằng chứng S38 có | Bằng chứng S38 không có |
| --- | --- | --- |
| Ledger / observer độc lập | Mọi lane dùng observer độc lập read-only SQLite (`PRAGMA query_only`) đọc trực tiếp DB nghiệp vụ ngoài đường consumer: trạng thái PO/budget, ledger rows, decisions, outbox và pin `2.0.0` được đối chiếu bằng equality ở T03/T04/T05/T06. Đây là correlation outcome/revision tối thiểu ở tầng state | Không có vector S38 nào khẳng định audit row cho từng cửa (read deny, invoke deny, decide deny) trên candidate tích hợp |
| Decision audit tối thiểu | T03: approver decide tạo đúng 1 decision, PO vẫn PENDING/outbox rỗng sau decide; T04: decide sai hình dạng/hết hạn → decisions vẫn 0, observer nguyên; T05/T06: committed state có đúng 1 ledger/outbox | Schema audit, retention/redaction/export và provenance giải thích quyết định **không** nằm trong vector S38 |
| Record/reconcile | T03/T05/T06: replay/reconcile trả đúng execution/pin, observer không đổi — chứng minh tầng receipt/reconcile, không phải audit trail | Không claim tamper-evidence hay cơ chế bền của audit log |
| Review | Các review T03–T06 đều xác nhận observer độc lập + equality predicates là bằng chứng state thật; không review nào tuyên bố F09 hoàn chỉnh | Bằng chứng audit DENIED/record ở S30 thuộc profile khác; OD-M4-05 cấm ghép PASS giữa hai profile để thay thế |

**Verdict F09 (partial trên S38):** S38 chỉ thiết lập được lớp ledger/decision/outbox quan sát được qua observer độc lập và tính bất biến của state đó dưới deny/replay/upgrade. Phần còn lại của claim F09 (audit mọi cửa/attempt, export, retention, tamper-evidence, provenance chuẩn) **chưa được thiết lập trên candidate S38** và dossier không nâng cấp nó thành PASS. Owner cần chốt phạm vi F09 phải có cho M4 (§7) thay vì mặc định coi lớp ledger quan sát là đủ.

### F12 — Sửa nghiệp vụ một lần, công bố thay đổi an toàn

Claim nguồn (`docs/product-readiness.md:30`): sửa nghiệp vụ một lần rồi công bố thay đổi an toàn; bằng chứng S10 bị giới hạn ở semantic diff, test-channel publish/pull, wheel pair và tương thích consumer trên artifactgap/S10 profile, chưa có PostgreSQL consumer-compatibility cho A2 surface hay support matrix sản xuất.

| Mắt xích | Bằng chứng cụ thể |
| --- | --- |
| Candidate / paired | T01 pin paired graph `2.0.0` ↔ `2.1.0`/`1.1.0` trong cùng `declarations.py`, child probe đọc cả hai action version. Không tồn tại revision wheel thứ hai tại base `bff84cb` nên **không có wheel-pair** — giới hạn đã khai từ T01 và được review T01 xác nhận |
| Vector additive T06 | 23 PASS + 1 NOT_CHECKED: setup pending pin `2.0.0` → host DDL normalization tách riêng (observer y nguyên) → `preflight_migration` ok → `apply_migration` 1 step `add column memo TEXT` qua facade migration thật trên file SQLite sống, backup được tạo, counts bằng nhau, 3/3 hàng `memo=NULL` → gate chấp nhận mapping `data-v2`, từ chối mapping cũ `data-v1` bằng `schema_version_drift` |
| Pending sống qua upgrade | Replay cùng request_key sau migration cùng execution/pin `2.0.0`, observer không đổi; approver decide + resume COMMITTED đúng một lần (ledger 1, decisions 1, outbox 1); record replay sau commit không commit lần hai |
| Breaking bị chặn | 2 vector: đổi definition version (`data-v2→data-v3`) → `definition_version_changed`; đổi codec (`currency=USD`) → `codec_changed`. Cả hai bị từ chối tại preflight trước mọi DDL/backup, không rollback point nào được tạo, committed state nguyên vẹn |
| Default rollback | Rollback point tạo lúc apply giữ nguyên digest tới cuối vòng; nội dung backup vẫn `AWAITING_APPROVAL` trong khi ledger sống đã `COMMITTED` — file sống tiến hóa thật, không bị restore đè; marker giữ `data-v2`, không reverse migration |
| Review | `S38-T06-C1-R1` PASS vòng 1; rerun độc lập PASS exit 0 + BLOCKED exit 2 qua facade thật; reviewer ghi rõ FAIL demo không rerun, regression lane/ruff/pyright không reproduce, breaking coverage chỉ 2 mẫu — đều là giới hạn đã khai, không phải defect |
| Commit | `8ab8392` trên base `128f039` |

**Verdict F12 (bounded):** trên candidate S38, một consumer đã pin `2.0.0` sống qua lineage additive/default-only thật: preflight/apply/gate đúng, pending giữ pin và commit đúng một lần, hai đổi lịch sử đại diện bị chặn tại preflight, default serving không restore DB cũ. Giới hạn bắt buộc:

- Breaking coverage chỉ **2 mẫu** (definition-version, codec). Không claim rename key, identity-set, representation/scale hay toàn bộ bảng mã từ chối của facade cho candidate này.
- Bước host DDL normalization (rebuild 2 bảng business có observer equality) là chuẩn bị tường minh ngoài lineage `data-v1→data-v2`, không được trình bày như một phần của migration.
- Không claim reverse migration, thao tác restore của host, PostgreSQL consumer-compatibility, wheel-pair hay support matrix.
- Exact durable resolve chỉ claim ở trạng thái pending; sau COMMITTED budget lên revision 2 nên exact-resolve stale theo thiết kế (như T05).

## 4. Các ô ngang của sprint-38 acceptance

Roadmap acceptance (`docs/sprint-plans/sprint-38.md:11`) decompose thành các ô sau. Trạng thái dossier phân biệt **PASS bounded** (có vector + review trên đúng candidate), **NOT_CHECKED / chưa thiết lập** (thiếu ô bắt buộc), và **chờ owner** (sign-off).

| Ô bắt buộc (roadmap S38) | Trạng thái dossier | Mắt xích |
| --- | --- | --- |
| Runner tự provision/thu hồi identity, tenant, fixture, tài nguyên đã duyệt; không nhập secret/thao tác tay | PASS bounded | T02 provision + readback 6 subject, teardown removed; mọi lane T03–T06 tái dùng exit contract + credential env |
| Candidate exact non-editable; pin wheel/closure/app/automation/AI config/graph/schema/runtime/fixture từ trust input riêng | PASS bounded | T01 manifest + child probe độc lập; `src`+`examples` không đổi `bff84cb..8ab8392` |
| discovery → governed read/resolve/traverse | read/resolve: PASS bounded (T03). **traverse: chưa thiết lập trên candidate đã pin** | Contract §6.4: hành trình pin không khai Link nên traverse không xuất hiện trong discover; owner phải waive ô này hoặc yêu cầu chạy bù nếu coi là bắt buộc theo đúng chữ roadmap |
| Function → validate/invoke → approval hoặc deny → replay/reconcile | PASS bounded | T03 dương (cả 3 consumer) + T04 deny + T05 replay/reconcile |
| Durable locator + fresh session sau restart; không dùng lại handle hết hạn | PASS bounded ở tầng session | T05: đóng/mở session mới, resolve locator + reauthorize, mất receipt reconcile COMMITTED không double-commit (đo trên provider thật bound vào record toolset, positive control `lookup_delta=1`), lỗi giữa invoke rollback sạch. Đây là fresh **session** trong tiến trình host, không phải restart tiến trình/máy (§6) |
| Cross-tenant, live revoke, lỗi/restart, upgrade | PASS bounded | T04 cross-tenant/revoke; T05 lỗi/restart; T06 upgrade |
| App/automation/AI thật; thiếu prerequisite → BLOCKED, không mock/transcript | PASS bounded | T03 live AI thật + BLOCKED demos exit 2 mọi lane; AI rerun cần env flag + key hiện diện |
| Observer độc lập đối chiếu state/revision, ledger/audit, intent/receipt đúng tầng claim | State/ledger/receipt: PASS bounded. Audit đầy đủ: **chưa thiết lập** (§F09) | Observer read-only equality mọi lane; không vector audit mọi cửa trên S38 |
| Không log credential, locator thô, payload nhạy cảm | PASS bounded | Leak scan report/log mọi lane + rerun reviewer; credential chỉ fingerprint, child env allowlist không secret marker |
| Consumer cùng SID không mở trực tiếp DB/authority (X-01/KO-ACL) | **NOT_CHECKED (carve-out OD-M4-03)** | Mọi PASS report T02–T06 ghi `ko-acl-direct-file-access = NOT_CHECKED`, `verdict_scope` loại trừ tường minh; không lane nào claim PASS vector này |
| Mọi vector bắt buộc đúng profile + review đúng snapshot + owner sign-off | Reviews: đủ từng lane. **Owner sign-off: chưa có** | OD-M4-05 — đây là lý do hình thức trực tiếp giữ M4 mở |

## 5. Residual xuyên suốt (khai đúng, không suy diễn thành PASS)

| # | Residual | Phạm vi ảnh hưởng | Giảm thiểu đã có bằng chứng |
| --- | --- | --- | --- |
| R1 | **X-01 KO-ACL CHƯA KIỂM:** không có kiểm chứng file ACL rằng consumer cùng SID không mở trực tiếp DB/authority store. Owner chấp nhận một phần qua OD-M4-03 (accepted residual risk, phi production) kèm điều kiện không claim PASS vector này | F08; mọi `verdict_scope` | Bù một phần ở tầng host: child không nhận handle DB/credential, env allowlist, workspace trống (AI). Đây là giảm thiểu, không phải kiểm chứng ACL |
| R2 | **C-03 structural:** kiểm “consumer không tự mở dữ liệu” dựa trên cấu trúc nguồn + bề mặt, không có PID-separated file-open trace; transport trong tiến trình là host object nên adversarial reachability không bị loại trừ bởi bằng chứng này | F13, F08 | Consumer build không chứa cơ chế mở dữ liệu, chỉ giữ opaque handle/locator; DB do host wiring + observer độc lập mở (S37-T04/T05/T06 checkpoints giữ nguyên khai báo này) |
| R3 | **Same-process host parent:** app/job/host bundle chạy cùng tiến trình host parent qua cổng governed thật; bằng chứng “trên candidate cài sạch” gồm candidate installed + child probe độc lập + staged digest + `src`/`examples` không đổi giữa revision candidate và HEAD từng lane | F13, F08, F12, T05 | Child `-I` probe origin/inventory/pins độc lập; đối chứng diff trống tới `8ab8392` tại dossier này; migration T06 chạy trên đúng file SQLite fixture sống, preflight trên shadow |
| R4 | **Breaking coverage 2 mẫu:** chỉ definition-version và codec bị chặn tại preflight trên candidate này | F12 | Hai vector có observer/committed-state nguyên vẹn + không rollback point; bảng mã từ chối đầy đủ của facade thuộc lane migration trước, dossier không nhập khấu profile khác |
| R5 | **FAIL demo không rerun độc lập (T03–T06):** reviewer từng lane rerun PASS + BLOCKED; FAIL report/log `--expect-omp omp/0.0.0-wrong` exit 1 chỉ được đối chiếu tính nhất quán nội bộ và code path. Ngoại lệ: T02 FAIL được reviewer rerun ở R1/R2; T01 fail-closed cases được rerun trong evidence/review | Exit contract ở các lane T03–T06 | Cơ chế FAIL dùng chung exit contract đã được rerun độc lập ở T02; dossier không trình bày FAIL demo T03–T06 là đã rerun |
| R6 | Traverse chưa chạy; paired artifact là revision set trong một graph file chứ không phải wheel-pair; exact-resolve sau COMMITTED stale theo thiết kế; handle TTL không có vector đồng hồ thật; AI resume host-operated; approver là principal thay người dùng thật | F13, F12, F08 | Tất cả đều được khai tường minh trong worker records T01/T03/T04/T05/T06 và được reviewer tương ứng xác nhận; không vector nào claim quá phạm vi này |
| R7 | Scratch/env staged dưới `.tmp/` trong checkout (ignored) thay vì filesystem ngoài checkout; live AI rerun cần điều kiện env/key | T01 nền móng; F13 rerun | Đúng mẫu installed-candidate lane từ trước; thiếu điều kiện live → BLOCKED exit 2, không mock thay thế |

## 6. Điều kiện owner cần chốt để đóng M4 (OD-M4-05)

Dossier **không** thay owner quyết các điểm sau. M4 chỉ đóng khi owner ghi nhận tường minh:

**GAP provenance OD-M4-04 cho phạm vi S38:** Quyết định xác định được mang nhãn OD-M4-04 tại `docs/sprint-plans/sprint-37.md:38` là owner duyệt bump launcher pin `omp/19.2.1 → 19.4.11`, thực hiện trong S37-T02-R2 (sửa pin, verify version-check, chạy lại case spawn C06). Dòng OD-M4-04 ở `docs/sprint-plans/sprint-38.md:33` chỉ nêu yêu cầu owner xác lập profile nghiệm thu, candidate/pair, vector upgrade/durability và observable bắt buộc; dòng này không tự ghi giá trị được duyệt riêng cho S38. Vì vậy profile S38, candidate/pair (revision-set một graph thay wheel-pair), vector upgrade/durability và observable bắt buộc của S38 là **GAP chưa duyệt**. Ghi chú này (deep-review D2) không chạy lại lane nào và không đổi verdict lane/M4.

1. Chấp nhận carve-out X-01 KO-ACL (`NOT_CHECKED`, accepted residual risk phi production theo OD-M4-03) là đủ cho M4, hoặc yêu cầu kiểm chứng ACL/PID-separated trước khi đóng.
2. Chấp nhận traverse vắng theo contract §6.4 của hành trình đã pin (waive chữ “traverse” trong roadmap cho profile này), hoặc yêu cầu chạy bù ô traverse trên candidate tích hợp.
3. Chốt phạm vi F09 tối thiểu cho M4: lớp ledger/decision/outbox quan sát qua observer như S38, hay yêu cầu audit mọi cửa/attempt + export/retention trước khi đóng.
4. Ghi nhận các residual R2–R7 (C-03 structural, same-process host parent, breaking 2 mẫu, FAIL demo T03–T06 chưa rerun độc lập, không wheel-pair/reverse migration) là đủ cho phạm vi M4 đề xuất cho S38 ở trên (hiện là GAP chưa duyệt theo OD-M4-04), hoặc chỉ định ô chạy bù tương ứng.
5. Ký phê duyệt M4 riêng sau dossier theo OD-M4-05 — không suy ra từ PASS lab M2/M3 hay PASS từng lane S38.
6. Duyệt riêng GAP OD-M4-04 cho S38: xác lập profile nghiệm thu, candidate/pair (gồm việc revision-set một graph thay wheel-pair), vector upgrade/durability và observable bắt buộc, hoặc chỉ định giá trị/evidence thay thế trước khi đóng M4.

Cho tới khi các chốt trên được ghi, trạng thái chính xác là **M4 MỞ**, và dossier không mở pilot, không mở S39, không claim production/receiver delivery/AI quality benchmark/reverse migration.

## 7. Kiểm chứng của chính dossier

Dossier này được lập bằng đọc trực tiếp artifact đã đóng băng, không chạy lại vector (đúng non-goal):

- Đếm trạng thái vector từ **12 file json** PASS/BLOCKED/FAIL của T02–T06 và manifest T01 bằng script đọc JSON: T01 `12 PASS`; T02 PASS `12 PASS + 1 NOT_CHECKED`, FAIL `11 PASS + 1 FAIL + 1 NOT_CHECKED`, BLOCKED credential `1 PASS + 4 BLOCKED + 1 NOT_CHECKED`, BLOCKED omp `11 PASS + 1 BLOCKED + 1 NOT_CHECKED`; T03 `46+1`, T04 `26+1`, T05 `21+1`, T06 `23+1` (PASS + NOT_CHECKED) — khớp từng worker record và từng review.
- `git show` xác nhận các commit `a4286a8`, `be33617`, `03e95ca`, `3fe1759`, `128f039`, `8ab8392`, `bff84cb` tồn tại với subject đúng lineage ở §1.
- `git diff --stat bff84cb..8ab8392 -- src examples` trống, củng cố đối chứng “host checkout ≡ nội dung wheel candidate” cho library/examples tới tận base của dossier.
- Mọi verdict review được dẫn theo path cụ thể ở §1/§3; các vòng `changes_requested` (T02-R1, T05-R1) được ghi kèm finding đã sửa ở R2, không chỉ dẫn verdict cuối.

## 8. Chỉ mục artifact nguồn

| Lane | Worker record | Vector evidence (json/log) | Review | Checkpoint / commit |
| --- | --- | --- | --- | --- |
| T01 | `artifacts/sprint-38/workers/S38-T01-A1.md` | `S38-T01-A1-admission-manifest.json`, `S38-T01-A1-admission-evidence.log` | `artifacts/sprint-38/reviews/S38-T01-C1-R1.md` PASS | `artifacts/sprint-38/checkpoints/S38-T01-C1.md`; `a4286a8` |
| T02 | `artifacts/sprint-38/workers/S38-T02-A1.md` | `S38-T02-A1-runner-{pass,fail,blocked,blocked-omp}.{json,log}` | `S38-T02-C1-R1.md` changes_requested; `S38-T02-C1-R2.md` PASS | `artifacts/sprint-38/checkpoints/S38-T02-C1.md`; `be33617` |
| T03 | `artifacts/sprint-38/workers/S38-T03-A1.md` | `S38-T03-A1-journey{,-blocked,-fail}.{json,log}` | `S38-T03-C1-R1.md` PASS | `03e95ca` |
| T04 | `artifacts/sprint-38/workers/S38-T04-A1.md` | `S38-T04-A1-deny{,-blocked,-fail}.{json,log}` | `S38-T04-C1-R1.md` PASS | `3fe1759` |
| T05 | `artifacts/sprint-38/workers/S38-T05-A1.md` | `S38-T05-A1-resume{,-blocked,-fail}.{json,log}` | `S38-T05-C1-R1.md` changes_requested; `S38-T05-C1-R2.md` PASS | `128f039` |
| T06 | `artifacts/sprint-38/workers/S38-T06-A1.md` | `S38-T06-A1-upgrade{,-blocked,-fail}.{json,log}` | `S38-T06-C1-R1.md` PASS | `8ab8392` |
| T07 | `artifacts/sprint-38/workers/S38-T07-A1.md` (task record) | Dossier này: `S38-T07-A1-dossier-M4.md` | `artifacts/sprint-38/reviews/S38-T07-C1-R*.md` (reviewer-owned, pending) | Chưa commit tại handoff; worker commit + push sau review PASS theo phân công L+R |
