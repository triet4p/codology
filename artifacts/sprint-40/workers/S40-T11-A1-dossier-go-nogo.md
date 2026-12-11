# Dossier GO/NO-GO mức chuẩn bị — truy vết T01–T10, pilot S39, bàn giao owner theo OD-M6-04 (Sprint 40)

- **Task / attempt / agent:** S40-T11 / S40-T11-A1 / `S40T11Dossier` (silver-task, route L+R prep)
- **Criterion reference:** `docs/sprint-plans/sprint-40.md` T11 (`[~]` S40-T11) + T01–T10 outputs/reviews + pilot S39 (`docs/sprint-plans/sprint-39.md`, dossier `S39-T05-A1-dossier-pilot-prep.md`) + OD-M6-04 (`docs/sprint-plans/sprint-40.md:38`)
- **Base:** `6ec865a` (HEAD tại lúc lập dossier; commit đóng S40-T10)
- **Phạm vi dossier:** chỉ ở mức chuẩn bị. Không phát hành, không ký readiness, không quyết thay owner theo OD-M6-01/02/03/04, không mở pilot, không chạy live/remote/build mới, không sửa T01–T10.

## Verdict dossier: NO-GO (mức chuẩn bị)

**Phần chuẩn bị T01–T10 đã đủ để bàn giao owner quyết định; release vẫn NO-GO.** Mười đầu ra prep đã đóng băng, review độc lập C1 đều PASS vòng 1 và đã commit/push (§2), nên owner có đủ hồ sơ trên giấy để xét từng quyết định ở §6. Nhưng cả bốn quyết định OD-M6-01/02/03/04 đều chưa chốt, pilot S39 vẫn NO-GO với coverage thực địa bằng 0 (§3), M4 vẫn MỞ, SEC-01..15 vẫn mở và mọi diễn tập live/remote vẫn BLOCKED (§4). Theo nghiệm thu sprint-40, chỉ GO khi owner duyệt profile, evidence pilot, rủi ro và quyền phát hành trên đúng exact candidate — chưa điều kiện nào trong bốn điều kiện đó thỏa (§5).

Dossier này bàn giao quyết định cho owner theo OD-M6-04: owner chốt baseline đối chiếu tương đương và cách xử lý evidence thiếu, rồi mới quyết release riêng khi exact candidate và pilot đáp ứng; thiếu profile, quyền hoặc bằng chứng bắt buộc thì vẫn NO-GO (§6). Worker không chọn thay lựa chọn nào, không điền tên người vào ô trống, không suy diễn GO từ PASS của prep.

## 1. Nguồn ràng buộc

- **Trạng thái sprint-40** (`docs/sprint-plans/sprint-40.md:7`): sprint ghi **NO-GO**; chuẩn bị hợp đồng, tài liệu và CI độc lập có thể làm sớm, nhưng không ký readiness khi chưa có pilot M5, các claim M3–M4 áp dụng và exact release candidate.
- **Nghiệm thu roadmap** (`docs/sprint-plans/sprint-40.md:11`): public API/support matrix có giới hạn; CI chạy trên profile cam kết; build/install và dependency/provenance truy đúng candidate; security/recovery reviewed; rollout/rollback được diễn tập; runbook có owner nhận trách nhiệm; release notes/migration/deprecation và hướng dẫn khớp artifact; đối chiếu §83–86 với correctness/security trước DX, thiếu baseline thì ghi thiếu không suy ưu thế; chỉ GO khi owner duyệt profile, evidence pilot, rủi ro và quyền phát hành; production là quyền khác.
- **Đề xuất chờ duyệt** (`docs/sprint-plans/sprint-40.md:13`): support hẹp theo Python/OS/SQLite hoặc backend đã chứng minh, tách public/internal/experimental, không coi D5 PostgreSQL/public wire/receiver là support mặc định; pin release version, ma trận CI, attest/publish, deprecation/retention và security policy theo OD-M6; ngưỡng hiệu năng/phục hồi chỉ thành gate khi có phương pháp đo và phê duyệt.
- **OD-M6-01..04** (`docs/sprint-plans/sprint-40.md:35-38`): lần lượt là support/API/version-deprecation; kênh/license/artifact/dependency-provenance và quyền ký/phát hành; security/vận hành gồm threat profile, tiêu chí xử lý finding, recovery/retention, canary/halt/rollback, on-call và cách đo SLO/RPO/RTO nếu chọn; baseline tương đương, xử lý evidence thiếu và quyết định release riêng.
- **Pilot S39** (`docs/sprint-plans/sprint-39.md:7`): **S39 PREP HOÀN TẤT (6/6)** đã push, nhưng vẫn **NO-GO** — chờ OD-M5-01/02/03 và đóng M4 (OD-M4-05). Dossier pilot S39-T05 kết luận prep đủ bàn giao nhưng coverage thực địa = 0 ở 9 chiều và sổ BLOCKER B-01..B-12 vẫn mở.
- **Tiền đề M4** (dossier `S38-T07-A1-dossier-M4.md:9-13`): **M4 MỞ** — owner quyết riêng theo OD-M4-05 sau dossier; các ô bắt buộc còn thiếu gồm X-01 KO-ACL `NOT_CHECKED`, traverse chưa chạy trên candidate đã pin và phạm vi audit F09 ngoài ledger/observer quan sát được.

## 2. Truy vết T01–T10: claim từng ô, review PASS, commit SHA

PASS dưới đây chỉ chứng minh đầu ra prep đúng phạm vi đã khai (draft/inventory/procedure/register), không đóng GAP, không đóng SEC, không thay live/remote và không cấu thành GO.

| Task | Đầu ra prep (đã đóng băng) | Nội dung chính đã truy vết | Review độc lập | Commit (worker, scoped) |
| --- | --- | --- | --- | --- |
| S40-T01 Ma trận hỗ trợ | `S40-T01-A1-matrix.md` + record | 20 capability × 2 evidence profile + 8 tổ hợp platform + sổ GAP G1–G8; nhãn EVIDENCED 27 / EXPERIMENTAL 11 / NOT EVALUATED 29 / GAP 18; ô Linux remote chỉ EXPERIMENTAL, PostgreSQL NOT EVALUATED/GAP, KO-ACL/traverse/F09 giữ residual | `S40-T01-C1-R1.md` **PASS** vòng 1 | `dd01add` (3 paths) |
| S40-T02 Hợp đồng public API | `S40-T02-A1-inventory.md` + record | AST 149 module; 3 entry point có `__all__` (root 258 gồm `__version__="0.1.0"`, declarations 36, errors 3); 112 module có `__all__`/26 thiếu; ~200 exception; deep-import `invoke`/`ActionResult` và `adapters.sqlite.*` tái hiện thành GAP; sổ T02-G1..G7 | `S40-T02-C1-R1.md` **PASS** vòng 1 | `c1564ec` (3 paths) |
| S40-T03 Build/provenance | `S40-T03-A1-provenance.md` + evidence script/log/manifest/SBOM + record | `git archive` exact revision; wheel 2 lượt offline khớp `sha256:7abd4b88…07517` (153 file); closure `[host]`; SBOM draft 44 component (4 host-closure); 11/11 case PASS gồm admit/clean-install/tamper-reject; sdist 929 file bị từ chối `ForbiddenFile` thành GAP OD-M6-02-sdist | `S40-T03-C1-R1.md` **PASS** vòng 1 (rerun độc lập 11/11) | `3cd2142` (7 paths) |
| S40-T04 CI profile | `S40-T04-A1-mapping.md` + evidence script/log/json + workflow draft + record | 12 lane: 4 lane local PASS đúng phạm vi (WIN-REG 261 passed, WIN-INSTALL-HOST, 2 spot-check S38) và 8 lane BLOCKED có kiểm hiện tại (UBUNTU-REG, UBUNTU-INT, PG-BACKEND, PG-EXTRA-INSTALL, MACOS, PY312, PY314, OTHER-BACKEND); runs 17 PASS/4 BLOCKED/0 FAIL ở mức case; workflow draft manual-only, 4 job, `blocked-guard` fail-closed, chưa kích hoạt | `S40-T04-C1-R1.md` **PASS** vòng 1 | `f702fa5` (7 paths) |
| S40-T05 Security review | `S40-T05-A1-register.md` (194 dòng) + record | SEC-01..15 theo thang đề xuất: 1 HIGH có điều kiện (SEC-01), 7 MEDIUM (SEC-02..08), 7 LOW (SEC-09..15), 0 CRITICAL vô điều kiện; evidence path:line; không sửa code | `S40-T05-C1-R1.md` **PASS** vòng 1 | `39609c9` (3 paths) |
| S40-T06 Recovery prep | `S40-T06-A1-procedure.md` (161 dòng) + record | Entry/backup các ca A–F gồm authority/outbox/containment, restore/reopen cô lập, proof bốn mặt, HALT-01..07; 58 lần nhãn `PREREQ-ENV`; ngoài lane `[host]` mọi profile BLOCKED; không chạy live | `S40-T06-C1-R1.md` **PASS** vòng 1 | `880f1d8` (3 paths) |
| S40-T07 Rollout/rollback prep | `S40-T07-A1-procedure.md` (184 dòng) + record | Entry/cặp candidate B1–B2 pin lại tại thời điểm chạy; canary 5 stage + thăng/halt; migration preflight/apply, breaking denied; safe-default rollback + pending/replay exact; tách app-rollback khỏi restore dữ liệu (nối T06); 60 lần `PREREQ-ENV`; không live | `S40-T07-C1-R1.md` **PASS** vòng 1 | `3c79ea0` (3 paths) |
| S40-T08 Runbook | `S40-T08-A1-runbook.md` (188 dòng) + record | RB-PREREQ-01..06; triage 7 bước, cấp quyền 6 bước, bảng halt nối HALT (T06)/RB-HALT (T07)/H-1..H-10 (S39-T02), recovery 2 đường, checklist mở lại 10 hàng, escalation 8 trigger; 19 lần `CHƯA GÁN`; không đặt SLO/RPO/RTO | `S40-T08-C1-R1.md` **PASS** vòng 1 | `6eaff53` (3 paths) |
| S40-T09 Transition docs | `S40-T09-A1-transition-draft.md` (160 dòng) + record | Release notes draft nhãn `0.1.0` theo `__version__` hiện hữu (không phải quyết định phát hành); giới hạn G1–G8, sdist refused, 8 lane BLOCKED, SEC mở, live chưa chạy; migration additive-only + breaking denied; deprecation không điền hạn; guides author/consumer/adapter + thứ tự T07 | `S40-T09-C1-R1.md` **PASS** vòng 1 | `8e35a49` (3 paths) |
| S40-T10 Giá trị sản phẩm | `S40-T10-A1-comparison.md` (184 dòng) + record | Phương pháp + khung 14 chiều (§84) × 12 invariant I-01..I-12 (§85) khớp §83–86; thứ tự correctness/security là điều kiện chặn trước DX; mọi ô A/B `NOT EVALUATED`; số Codology trace S36–S40; I-08/I-09 của Codology khai GAP; không bịa số runtime/effort | `S40-T10-C1-R1.md` **PASS** vòng 1 | `6ec865a` (3 paths, gồm fix typo) |

Đối chiếu chéo giữa mười đầu ra:

- **Chuỗi phụ thuộc khớp:** T01 (ô nào có evidence) → T02 (bề mặt nào) → T03 (build artifact nào) → T04 (lane nào chạy thật) → T05–T08 (rủi ro/procedure/runbook) → T09 (gói tài liệu draft) → T10 (khung so sánh). Không đầu ra nào tự điền ô của quyết định OD-M6 phía trước.
- **Con số trung tâm nhất quán:** digest wheel `7abd4b88…07517` và 153 file lặp lại ở T03/T04/T09; thang SEC 1/7/7/0 lặp lại ở T05/T09/T10; số 17 PASS/4 BLOCKED/0 FAIL và 8 lane BLOCKED phân biệt rõ mức case/lane ở T04/T09; ma trận 27/11/29/18 ở T01/T10.
- **Giới hạn không bị hạ ở bước sau:** T06/T07/T08 đều gate live bằng PREREQ và không đóng SEC/M4 nào; T09 giữ nguyên mọi giới hạn BLOCKED/SEC/live thay vì viết thành release notes đã phát hành; T10 khóa A/B ở `NOT EVALUATED` thay vì suy ưu thế.
- **Điểm chưa có đầu ra nào tự xử lý được (đúng thẩm quyền):** profile được hứa, kênh/ký/license, threat profile và người nhận trách nhiệm, baseline tương đương, candidate phát hành được pin lại, và mọi lần chạy live/remote thật. Đây là các quyết định ở §6, không phải thiếu sót của prep.

## 3. Pilot S39: prep 6/6, live 0

| Task S39 | Đầu ra prep | Review | Commit |
| --- | --- | --- | --- |
| S39-T01 Hồ sơ mở pilot | Dossier NO-GO mức prep, profile lab-only, BLOCKER B-01..B-12 | PASS vòng 1 | `c161c47` |
| S39-T02 Containment prep | Procedure 240 dòng, 28 PREREQ-LIVE, không live | PASS vòng 1 | `27bd809` |
| S39-T03 Field evidence kit | Kit 325 dòng, 24 PREREQ GO, không live | PASS vòng 1 | `38b929a` |
| S39-T04 DX ngoài nhóm prep | Package 297 dòng, 22 PREREQ-DX, không live | PASS vòng 1 (2 INFO) | `5e8a656` |
| S39-T05 Dossier pilot prep | Dossier 165 dòng, verdict NO-GO prep, handoff D-A..D-E theo OD-M5-03 | PASS vòng 1 | `6fbb107` |
| S39-T06 Sửa 2 HIGH deep-review | M4 đóng là tiền đề pilot GO kể cả không claim ô M4 nào; UNKNOWN chưa reconcile chặn mở lại nhất quán; O-10 bắt buộc B-09 | R1 changes_requested → R2 **PASS** | `9f3a39a` |

Coverage thực địa (không đếm lab S38, không đếm artifact prep) bằng **0** ở cả 9 chiều tại dossier S39-T05 §3: đối tác/use case đã ký; môi trường pilot + pilot profile pin/admit tại đó; quyền pilot/rehearsal đã cấp; phiên rehearsal đã chạy; người dùng/người phê duyệt thật đã tham gia; operator/on-call thật đã thực thi; developer độc lập đã làm bài; bản ghi outcome/audit/phản hồi thực địa; sự cố pilot đã disposition. Hệ quả cho S40: sprint-40 không thể dùng pilot làm bằng chứng release, và S39-T06 khóa thêm rằng đóng M4 (OD-M4-05) là tiền đề bắt buộc trước pilot GO kể cả khi pilot không claim ô M4 nào. Pilot GO (nếu sau này được cấp) cũng không phải release GO theo OD-M5-03.

## 4. Rủi ro còn lại (sổ mở, không đóng điểm nào ở dossier này)

### 4.1 GAP OD-M6-01..04

| Quyết định | Còn mở điều gì | Nguồn |
| --- | --- | --- |
| OD-M6-01 Support/API/version | Tập profile được hứa (OS/Python/backend nào); tập public API chính xác gồm deep-import `invoke`/`ActionResult` và `adapters.sqlite.*` hay không, status của `declarations`/`errors` ngoài root; PostgreSQL D5, public wire, receiver có mặc định hay không; exception hierarchy được hứa tới đâu; version/deprecation/retention với con số và thời hạn cụ thể | T01 G1–G8; T02-G1..G7; T09 §2.3/§4 |
| OD-M6-02 Kênh/artifact/provenance | License; kênh phân phối; wheel-only hay phát hành cả sdist; chữ ký/attestation neo tin cậy nào; policy dependency/SBOM gồm license/supplier/quét lỗ hổng; ai giữ quyền ký/phát hành. Build/rehearsal được phép không đồng nghĩa publish | T03 sổ GAP OD-M6-02; T05 SEC-07/SEC-08; T09 §1/§4 |
| OD-M6-03 Security/vận hành | Actor nào nằm trong threat profile (đặc biệt cùng-SID/cùng-tiến-trình không tin cậy); tiêu chí xử lý từng SEC-01..15; recovery/retention của backup/artifact/dữ liệu; tiêu chí canary/halt/rollback; người nhận on-call/incident-lead/owner bằng tên; phương pháp đo trước nếu chọn SLO/RPO/RTO | T05 §2/§6; T06 PREREQ-ENV; T07 PREREQ-ENV; T08 §1/RB-PREREQ |
| OD-M6-04 Baseline/release | Stack/version của hai phía đối chiếu A/B; workload/fixture/invariants chính thức; môi trường chung; protocol đo effort/runtime; ngưỡng chặn theo thứ tự correctness/security trước DX; cách xử lý ô thiếu/`NOT_CHECKED`; sau đó mới quyết release riêng khi exact candidate và pilot đáp ứng | T10 §2/§7; nghiệm thu sprint-40 `:11` |

### 4.2 SEC-01..15 (toàn bộ mở, chờ OD-M6-03, không finding nào được đóng ở T06–T10)

| ID | Finding (rút gọn) | Mức đề xuất |
| --- | --- | --- |
| SEC-01 | Biên tin cậy hợp tác cùng-SID/cùng tiến trình; KO-ACL vẫn `NOT_CHECKED` | **HIGH** (có điều kiện lên CRITICAL nếu OD-M6-03 đưa actor không tin cậy vào profile) |
| SEC-02 | Kênh credential opt-in `omp_profile` đưa đường dẫn home cho child cùng SID | MEDIUM |
| SEC-03 | `built_in_tools` truyền thẳng cho `omp --tools=` không có allowlist an toàn | MEDIUM |
| SEC-04 | Thư viện không tự đặt quyền hạn chế trên file DB nhạy cảm | MEDIUM |
| SEC-05 | Audit chưa có tamper-evidence; attempt fact bị deny chỉ best-effort | MEDIUM |
| SEC-06 | Retention/erasure chưa định nghĩa trong code; dữ liệu nhạy cảm tích lũy vô hạn | MEDIUM |
| SEC-07 | Chưa có quy trình quản lý lỗ hổng dependency; SBOM draft trộn toàn bộ lock | MEDIUM |
| SEC-08 | Provenance chỉ nhất quán nội bộ, chưa neo tin cậy (ký/attestation) | MEDIUM |
| SEC-09 | Chặn secret theo denylist tên file; `.env.*` chưa gitignore | LOW |
| SEC-10 | Helper quote identifier PostgreSQL không tự escape | LOW |
| SEC-11 | Redaction evidence runner theo thay chuỗi chính xác; fingerprint verify offline được | LOW |
| SEC-12 | Error text operator/tooling còn mang identifier và đường dẫn | LOW |
| SEC-13 | Sàn password policy cấu hình xuống dưới RFC 9106; blocklist tối thiểu | LOW |
| SEC-14 | Chưa có `SECURITY.md`/owner bảo mật cho công bố lỗ hổng | LOW |
| SEC-15 | Chưa statement timeout; stderr của child bị vứt bỏ | LOW |

### 4.3 M4 MỞ (tiền đề xuyên sprint)

Dossier S38-T07 (`S38-T07-A1-dossier-M4.md`) giữ **M4 MỞ**: ô X-01 KO-ACL `NOT_CHECKED` ở mọi lane S38, ô traverse chưa chạy trên candidate đã pin của S38 (riêng P38-INT là `NOT EVALUATED`), phạm vi audit F09 partial ngoài ledger/observer quan sát được, và sign-off của owner theo OD-M4-05 chưa có. S40 không đóng điểm nào trong số này (T01/T04/T05 giữ nguyên residual; T06/T07/T08 ghi tường minh observer độc lập là độc lập kết nối/credential/role chứ không phải cách ly OS). Theo S39-T06, đóng M4 là tiền đề bắt buộc trước pilot GO.

### 4.4 Live BLOCKED, remote CI và sdist

- **Live recovery/rollout:** T06/T07 là procedure chưa thực thi; mọi bước thật bị gate bởi `PREREQ-ENV-01..06` (58/60 lần xuất hiện), T08 gate bởi `RB-PREREQ-01..06`; ngoài lane Windows/Python 3.13/SQLite `[host]`, file T06 §7/T07 §10 xếp mọi profile còn lại là `BLOCKED`. Candidate cho lần live phải pin lại tại thời điểm chạy — không kế thừa digest `7abd4b88…07517` một cách mù.
- **Remote CI:** 8/12 lane của T04 BLOCKED, gồm UBUNTU-REG/UBUNTU-INT (chưa có lần chạy remote thật nào được ghi; WIN-REG không điền thay), PG-BACKEND (không tier/job PostgreSQL, PATH không có `psql`/`postgres`/`pg_ctl`), PG-EXTRA-INSTALL (wheelhouse `[host]` không có wheel `psycopg`), MACOS, PY312 (ngoài sàn khai báo `>=3.13` và chưa lane nào pin), PY314, OTHER-BACKEND. Workflow draft chỉ `workflow_dispatch` thủ công, chưa vào `.github/`, `blocked-guard` fail mọi lane thiếu; required check chưa bật.
- **Sdist và exact candidate:** sdist build được nhưng chứa cây dev nên bị provenance policy hiện có từ chối (`ForbiddenFile`) — phát hành sdist cần quyết định cấu hình đóng gói ở một thay đổi source riêng, ngoài phạm vi prep exact. Wheel `[host]` đã admit/clean-install/tamper-reject trên lab, nhưng chưa có chữ ký/attestation/channel; digest của T03/T04 là bằng chứng trên candidate tại thời điểm chạy, không phải release candidate đã pin cho một đợt phát hành.
- **Comparison chưa có kết quả:** T10 chỉ khóa khung — A/B mọi ô `NOT EVALUATED`, Codology I-08/I-09 khai GAP, DX/effort/runtime chưa đo độc lập. Không có cơ sở nào trong S40 để tuyên bố ưu thế hay đạt ngưỡng §83–86.

## 5. Vì sao verdict là NO-GO: đối chiếu nghiệm thu từng cụm

| Cụm nghiệm thu (`sprint-40.md:11`) | Trạng thái tại base `6ec865a` |
| --- | --- |
| Public API và support matrix có giới hạn | **Chưa** — draft T01/T02 có giới hạn rõ, nhưng tập được hứa chờ OD-M6-01; ô ngoài evidence không mặc định được hỗ trợ |
| CI chạy trên profile cam kết | **Chưa** — không profile nào được cam kết; draft fail-closed, remote/PostgreSQL BLOCKED |
| Build/install, dependency/provenance truy đúng candidate | **Một phần ở lab** — wheel `[host]` admit/clean-install/tamper PASS trên candidate đã chạy; chưa exact release candidate, chưa ký/attest/channel, sdist refused |
| Security/recovery reviewed | **Reviewed, chưa xử lý/chưa diễn tập** — register SEC-01..15 và procedure T06 đã review; toàn bộ finding mở, live recovery chưa chạy |
| Rollout/rollback được diễn tập | **Chưa diễn tập** — procedure T07 soạn sẵn, canary/rollback live chưa chạy |
| Runbook có owner nhận trách nhiệm | **Chưa** — 19 chỗ `CHƯA GÁN`; không SLO/RPO/RTO nào được chọn |
| Release notes/migration/deprecation/guides khớp artifact | **Draft, chưa phát hành** — T09 khớp evidence prep nhưng chưa publish; version/policy/deprecation chờ OD-M6-01/02 |
| Đối chiếu §83–86, thiếu baseline ghi thiếu | **Khung có, baseline chưa** — phương pháp T10 khóa đúng kỷ luật, nhưng A/B `NOT EVALUATED` nên không có kết quả so sánh |
| Owner duyệt profile, evidence pilot, rủi ro, quyền phát hành | **Chưa điều kiện nào thỏa** — OD-M6-01..04 mở, pilot live = 0, M4 MỞ, SEC mở, quyền ký/phát hành chưa định |

Kết luận bắt buộc: **NO-GO cho phát hành ở mức chuẩn bị**. Mười PASS prep chỉ nói hồ sơ chuẩn bị đúng phạm vi; chúng không bù được bốn điều kiện GO ở dòng cuối bảng trên, và nghiệm thu cấm suy GO từ profile/evidence khác candidate.

## 6. Bàn giao owner theo OD-M6-04: quyết định cần và điều kiện của từng quyết định

Dossier này **không quyết thay**. Owner chọn và ghi quyết định vào repo/plan (kèm vai người ký, phạm vi, cửa sổ/hạn nếu có) thì quyết định mới truy được và mới mở khoá các bước live/remote/release tương ứng. Thứ tự phụ thuộc: R-01/R-02/R-03/R-04 và R-05 có thể xét độc lập theo thẩm quyền của chúng, nhưng R-06 (đặc biệt pilot GO) bị chặn bởi R-05; R-07 bị chặn bởi R-01..R-03 và các PREREQ tương ứng; R-08 (release GO) là quyết định riêng sau cùng, bị chặn bởi mọi quyết định tiền đề áp dụng. Giữ NO-GO là lựa chọn mặc định hợp lệ cho tới khi owner cấp từng quyết định.

| # | Quyết định cần | Ai quyết (vai) | Điều kiện tiên quyết / đầu vào cần chốt | Nếu được cấp thì mở khoá | Nếu không cấp |
| --- | --- | --- | --- | --- | --- |
| R-01 | **OD-M6-01:** chốt support matrix, tập public API/contract (gồm xử lý deep-import và status declarations/errors), mặc định hay không cho PostgreSQL D5/public wire/receiver, exception hierarchy được hứa, và policy version/deprecation/retention | Owner (chủ sở hữu support/API) | Xét trên sổ G1–G8 của T01 và T02-G1..G7; ô không có evidence giữ ngoài tập hứa hoặc ghi chấp nhận rủi ro tường minh — không suy PASS giữa profile | Profile được hứa làm căn cứ kích hoạt lane CI tương ứng ở T04 và khóa nội dung T09; các ô còn lại giữ nguyên nhãn GAP/NOT EVALUATED | Không profile nào được hỗ trợ; mọi lane remote/live tiếp tục BLOCKED; T09 giữ draft |
| R-02 | **OD-M6-02:** chốt license, kênh phân phối, artifact được phát hành (wheel-only hay gồm sdist), policy dependency/provenance/SBOM, cơ chế ký/attestation neo tin cậy và người giữ quyền ký/phát hành | Owner phát hành | Xét trên T03 (wheel-only lane hiện có; sdist bị `ForbiddenFile`) và SEC-07/SEC-08 của T05; nếu chọn sdist cần thay đổi cấu hình đóng gói riêng được review, không patch trong prep exact | Đường publish truy được; artifact phát hành có ký/attest theo policy; SBOM/license/vuln có quy trình | Chỉ build/rehearsal nội bộ; không publish, không ký; sdist giữ trạng thái bị từ chối |
| R-03 | **OD-M6-03:** chốt threat profile theo actor, disposition từng SEC-01..15 (sửa, chấp nhận có thời hạn, hay chấp nhận rủi ro có ghi nhận), recovery/retention, tiêu chí canary/halt/rollback, chỉ định on-call/incident-lead/owner bằng tên, và phương pháp đo trước nếu chọn SLO/RPO/RTO | Owner security và owner vận hành | Xét trên register T05 (§2 actor, §5 finding, §6 cấu trúc quyết định), cổng PREREQ-ENV của T06/T07 và bảng vai `CHƯA GÁN` của T08; không đặt ngưỡng số khi chưa có phương pháp đo được duyệt | Đủ cổng để chạy live route F ở R-07 và gán người cho runbook; mức SEC-01 được chốt theo profile; từng finding có trạng thái xử lý truy được | SEC-01..15 giữ mở vô thời hạn về mặt quyết định; runbook không có owner; live giữ BLOCKED |
| R-04 | **OD-M6-04 (phần baseline):** chốt baseline đối chiếu tương đương — stack/version hai phía A/B, workload, fixture, invariants chính thức, môi trường chung, protocol đo effort/runtime, ngưỡng chặn theo thứ tự correctness/security trước DX, và cách xử lý evidence thiếu/`NOT_CHECKED` | Owner (chủ sở hữu đánh giá/release) | Xét trên phương pháp/khung T10 §2/§7 và §83–86; baseline phải là chất lượng thật, không dựng kém có chủ ý; kết quả A/B hiện tại là `NOT EVALUATED` nên không được suy ưu thế trước khi có lượt chạy theo protocol đã chốt | Có căn cứ đo/duyệt ở R-07/R-08; ô thiếu được disposition theo luật đã chốt thay vì tự suy | Không có claim giá trị tương đối nào; đối chiếu §83–86 giữ ở mức khung, không đóng góp cho GO |
| R-05 | **Đóng tiền đề M4 theo OD-M4-05:** duyệt M4 cho phạm vi áp dụng, hoặc waive/chạy bù tường minh cho X-01 KO-ACL, traverse và F09 partial kèm điều kiện trong chính quyết định đóng | Owner M4 theo OD-M4-05 | Xét trên dossier S38-T07 §5–§7 và GAP OD-M4-04; S39-T06 đã khóa: M4 đóng là tiền đề pilot GO kể cả khi pilot không claim ô M4 nào — waive/chạy bù không phải đường mở pilot khi M4 vẫn MỞ | Mở chặn tiền đề cho R-06; claim M3/M4 dùng cho pilot/release có trạng thái duyệt truy được trong phạm vi đã chốt | M4 giữ MỞ; pilot GO bị chặn theo S39-T06; residual KO-ACL/traverse/F09 tiếp tục là rủi ro mở của release |
| R-06 | **Quyết định pilot theo OD-M5:** chỉ định đối tác/sponsor/owner dữ liệu/operator/developer độc lập (OD-M5-01), phê duyệt môi trường/quyền/dừng-mở lại tách rehearsal khỏi GO pilot (OD-M5-02); cấp riêng GO rehearsal, GO pilot, GO phiên DX sandbox theo đúng dossier S39-T05 D-A..D-E | Các owner nghiệp vụ/dữ liệu/vận hành theo OD-M5-01/02, disposition sau live theo OD-M5-03 | R-05 đã cấp là bắt buộc trước GO pilot; rehearsal containment đã chạy và được xem xét trước GO pilot nếu dùng claim nhạy cảm/đường restore; đủ entry E-1..E-12/DX-1..DX-6 tương ứng từng quyết định | Tạo evidence thực địa đầu tiên (rehearsal/phiên pilot/DX) thay cho coverage = 0; pilot GO vẫn không phải release GO | Coverage thực địa giữ 0; BLOCKER B-01..B-12 giữ mở; sprint-40 không có evidence pilot để xét release |
| R-07 | **Live trên exact candidate:** chạy thật recovery (T06) và rollout/rollback (T07) bằng route F, kích hoạt CI lane của profile đã hứa kèm lần chạy remote đầu tiên được ghi nhận, bật required check, và — là một phương án đối chiếu owner có thể chọn ở R-04 — chạy đối chiếu theo baseline R-04 | Owner vận hành/security cho drills; owner release cho CI/baseline run (theo R-01..R-04) | Đủ PREREQ-ENV/RB-PREREQ từng mục cho lần chạy cụ thể **trước thực thi live**: candidate pin lại tại thời điểm chạy (không kế thừa digest cũ), vai được chỉ định bằng tên, fixture/danh mục dữ liệu đã duyệt, observer độc lập, tiêu chí halt/proof đã chốt ở R-03; thứ tự route F: PREREQ/approval trước live → worker chạy live lấy evidence và đóng băng evidence → review độc lập → bronze-task checkpoint riêng trên snapshot PASS (checkpoint prep không thay checkpoint lượt live). Nếu owner chọn phương án chạy baseline ở R-04 thì lượt đó theo cùng thứ tự; nếu không, ô đối chiếu ghi thiếu/`NOT EVALUATED` theo disposition R-04, không suy ưu thế | Các lane BLOCKED tương ứng chuyển thành PASS/BLOCKED/FAIL có hồ sơ trên đúng candidate; remote CI có bằng chứng thật; nếu baseline được chạy theo protocol đã chốt ở R-04 thì đối chiếu §83–86 có số liệu, ngược lại giữ ghi thiếu theo disposition owner | Live/remote giữ BLOCKED đúng loại; workflow draft giữ fail-closed; không có bằng chứng diễn tập để ký readiness |
| R-08 | **Quyết định release riêng theo OD-M6-04:** ký GO phát hành cho một exact candidate cụ thể, hoặc giữ NO-GO có ghi nhận | Owner phát hành (quyền release riêng; production là quyền khác theo nghiệm thu `:11`) | Chỉ xét khi: R-01 profile được duyệt; R-02 kênh/ký/attestation sẵn sàng; R-03 disposition SEC và runbook có owner; R-04 đã chốt baseline **hoặc** disposition evidence thiếu (kể cả ghi thiếu baseline, không suy ưu thế) theo OD-M6-04 — baseline đã chạy theo protocol là một phương án owner có thể chọn, không phải điều kiện bắt buộc để xét R-08 và dossier không tự quyết owner có cho phép release khi thiếu baseline hay không; R-05 M4 đã đóng trong phạm vi áp dụng; R-06 pilot đã có evidence đáp ứng; R-07 live/remote trên exact candidate đạt tiêu chí đã chốt. Thiếu bất kỳ bằng chứng bắt buộc nào do owner duyệt (ngoài ô baseline/evidence thiếu đã được disposition tường minh ở R-04) thì vẫn NO-GO | Phát hành đúng artifact đã ký/attest của exact candidate đó kèm release notes/policy đã khóa ở T09; phạm vi được hỗ trợ đúng tập R-01 | Mặc định hiện tại: không publish, không ký, không đổi README/CHANGELOG thành bản phát hành; prep đóng băng để xét lại khi owner cấp quyết định khác |

Ghi chú bàn giao:

- Cấp R-01..R-06 không tự nó là release GO. Release GO chỉ nằm ở R-08 và là một quyết định riêng trên exact candidate, đúng OD-M6-04 ("sau đó quyết release riêng khi exact candidate và pilot đáp ứng").
- Mọi quyết định ngoài repo phải được ghi vào repo/plan mới có hiệu lực truy vết cho các assignment live tiếp theo; tên người/vai được chỉ định phải thay các ô `CHƯA GÁN` bằng quyết định thật, không do worker phỏng đoán điền.
- Khi owner cấp một quyết định, các draft liên quan (ma trận T01, inventory T02, workflow draft T04, register T05, procedure T06/T07, runbook T08, transition draft T09, khung T10) phải được cập nhật theo quyết định đó trong assignment riêng — PASS prep hiện tại không tự chuyển thành policy khi quyết định thay đổi.

## 7. Kiểm chứng của chính dossier

Dossier được lập bằng đọc trực tiếp artifact đã đóng băng, không chạy lại build/test/CI/vector nào của T01–T10 và không bật remote/live:

- Đối chiếu mười đầu ra prep và mười review C1 R1 (đều PASS vòng 1) theo bảng §2; commit tương ứng `dd01add`, `c1564ec`, `3cd2142`, `f702fa5`, `39609c9`, `880f1d8`, `3c79ea0`, `6eaff53`, `8e35a49`, `6ec865a` lấy từ dòng outcome trong `docs/sprint-plans/sprint-40.md:21-30` và header từng review.
- Đối chiếu pilot S39 theo `docs/sprint-plans/sprint-39.md:7,21-26` và dossier `S39-T05-A1-dossier-pilot-prep.md` §3/§7; đối chiếu M4 theo dossier S38-T07 §Verdict/§1.
- Đối chiếu SEC-01..15 theo heading từng finding trong `S40-T05-A1-register.md` §5; đối chiếu 12 lane và 8 BLOCKED theo bảng §1 của `S40-T04-A1-mapping.md`.
- Kết quả đếm/đối chiếu bằng lệnh đọc-chỉ trên chính các file nguồn và dossier này (số dòng, hiện diện mã GAP/SEC/lane, verdict PASS ở header review) được ghi trong record `S40-T11-A1.md`.
- Giới hạn: "chưa chốt/chưa gán/chưa chạy" kết luận theo nguồn trong repo tại base `6ec865a`; quyết định ngoài repo phải được ghi vào repo/plan thì mới truy được và mới mở khoá quyết định tương ứng.
- `HEAD` tại lúc lập hồ sơ là `6ec865a857001b5727bc1becec6a58823001d37f` — đúng base được giao; thay đổi có sẵn ngoài phạm vi (plan status do Main sở hữu) không bị chạm tới ngoài link gọn ở dòng S40-T11.

## 8. Ranh giới không làm trong T11

- Không phát hành/ký readiness, không quyết thay owner ở R-01..R-08, không tự đóng M4, không tự cấp quyền pilot/rehearsal/DX, không tự duyệt GAP OD-M6-01..04 hay disposition SEC nào.
- Không sửa T01–T10, không nâng nhãn ma trận, không hạ mức SEC, không suy PASS cho lane BLOCKED, không điền số runtime/effort/DX, không điền tên người/tổ chức vào ô `CHƯA GÁN`.
- Không chạy live recovery/rollout, không chạy remote CI, không build/publish artifact mới, không sửa source/tests/`.github/`, không đổi README/CHANGELOG thành bản phát hành.
