# Sprint 40 — Release readiness trên exact candidate (M6)

## Mục tiêu

Lập hồ sơ sẵn sàng phát hành có thể kiểm độc lập cho đúng release candidate và profile hỗ trợ được duyệt.

**Trạng thái:** **NO-GO**; chuẩn bị hợp đồng, tài liệu và CI độc lập có thể làm sớm, nhưng không ký readiness khi chưa có [pilot M5](sprint-39.md), các claim M3–M4 áp dụng và exact release candidate.

## Nghiệm thu

**Yêu cầu theo roadmap:** Public API và support matrix có giới hạn, CI chạy trên những profile cam kết; build/install và dependency/provenance truy được đúng candidate, security/recovery reviewed, rollout/rollback được diễn tập, runbook có owner nhận trách nhiệm. Release notes, migration/deprecation và hướng dẫn author/consumer/adapter khớp artifact. Đối chiếu theo [§83–86](../official/17-evaluation-and-success-criteria.md#sec-83) trên yêu cầu tương đương: correctness/security trước DX, effort đổi luật, portability và runtime overhead; thiếu baseline thì ghi thiếu, không suy ưu thế. Chỉ GO khi owner duyệt profile, evidence pilot, rủi ro và quyền phát hành; production là quyền khác.

**Đề xuất chờ duyệt:** Bắt đầu support hẹp theo Python/OS/SQLite hoặc backend đã chứng minh, tách public/internal/experimental, không coi D5 PostgreSQL, public wire hay receiver là support mặc định. Pin release version, ma trận CI, quy trình attest/publish, deprecation/retention và security policy theo OD-M6; ngưỡng hiệu năng/phục hồi chỉ thành gate khi có phương pháp đo và phê duyệt.

## Atomic tasks

Quy ước [S36–S40](../PLAN.md#quy-uoc-s36-s40): `[ ]` pending / `[~]` in progress / `[x]` done; **L** kiểm tập trung; **L+R** có review độc lập; **F** review độc lập rồi checkpoint riêng trên snapshot PASS nếu có quyền.

| ID · Một concern | Đầu ra / kiểm tập trung | Phụ thuộc · Route |
| --- | --- | --- |
| [x] **S40-T01 · Ma trận hỗ trợ (PREP ONLY)** | Done A1 (silver, L+R) — matrix 20 capability + 8 platform + G1–G8 (EVIDENCED 27/EXPERIMENTAL 11/NOT EVALUATED 29/GAP 18),抽查 khớp nguồn, plan-edit link-only; review R1 PASS; commit+push `dd01add` (worker, scoped 3 paths). | OD-M6-01 · **L+R** |
| [x] **S40-T02 · Hợp đồng public API (PREP ONLY)** | Done A1 (silver, L+R) — inventory AST 149 module (root __all__ 258, 112/26, ~200 exceptions, version constants), deep-import examples tái hiện, GAP G1–G7; review R1 PASS; commit+push `c1564ec` (worker, scoped 3 paths). Live consumer check giữ route F. | T01 + OD-M6-01 · **L+R** |
| [x] **S40-T03 · Chuỗi build và provenance (PREP ONLY)** | Done A1 (silver, L+R) — wheel 2 lượt khớp 7abd4b88, closure [host], SBOM 44, admit + clean-install + tamper-reject PASS; sdist ForbiddenFile → GAP OD-M6-02-sdist (không patch); review R1 PASS; commit+push `3cd2142` (worker, scoped 7 paths). Không publish/ký. | T01–T02 + OD-M6-02 · **L+R** |
| [x] **S40-T04 · CI profile hỗ trợ (PREP ONLY)** | Done A1 (silver, L+R) — mapping 12 lanes (PASS local vs BLOCKED có kiểm hiện tại), runs 17 PASS/4 BLOCKED/0 FAIL, workflow draft manual-only fail-closed; review R1 PASS; commit+push `f702fa5` (worker, scoped 7 paths). Remote giữ khi có OD-M6. | T01–T03 + S36 · **L+R** |
| [x] **S40-T05 · Review security (PREP ONLY)** | Done A1 (silver, L+R) — register SEC-01..15 (1 HIGH có điều kiện, 7 MEDIUM, 7 LOW, 0 CRITICAL), evidence path:line, không sửa code; review R1 PASS; commit+push `39609c9` (worker, scoped 3 paths). Xử lý bắt buộc chờ OD-M6-03. | T02–T04 + OD-M6-03 · **L+R** |
| [x] **S40-T06 · Diễn tập phục hồi (PREP ONLY)** | Done A1 (silver, L+R) — procedure 161 dòng (entry/backup/A–F + authority/outbox/containment, restore/reopen cô lập, proof §5, limits BLOCKED ngoài [host], HALT-01..07, 58 PREREQ-ENV); review R1 PASS; commit+push `880f1d8` (worker, scoped 3 paths). Live giữ route F. | T03–T04 + OD-M6-03 · **L+R** |
| [x] **S40-T07 · Diễn tập rollout/rollback (PREP ONLY)** | Done A1 (silver, L+R) — procedure 184 dòng (entry/cặp B1-B2, canary 5 stage + thăng/halt, migration preflight/apply + breaking denied, safe default rollback + pending/replay exact, app vs restore nối T06); 60 PREREQ-ENV, không live; review R1 PASS; commit+push `3c79ea0` (worker, scoped 3 paths). Live giữ route F. | T03–T06 + OD-M6-03 · **L+R** |
| [x] **S40-T08 · Runbook vận hành (PREP ONLY)** | Done A1 (silver, L+R) — runbook 188 dòng (prereq, triage 7, cấp quyền 6, halt nối T06/T07/S39-T02, recovery 2 đường, checklist 10, escalation 8, 19 CHƯA GÁN, không SLO); review R1 PASS; record fix thống kê khớp freeze; commit+push `6eaff53` (worker, scoped 3 paths). Ownership chờ OD-M6-03. | T05–T07 · **L+R** |
| [x] **S40-T09 · Tài liệu chuyển phiên bản (PREP ONLY)** | Done A1 (silver, L+R) — draft 160 dòng (notes 0.1.0 + giới hạn, migration additive-only + breaking denied, deprecation không hạn, guides 3 đối tượng + thứ tự T07, GAP + trace); review R1 PASS; commit+push `8e35a49` (worker, scoped 3 paths). Không hứa version/policy. | T01–T03 + T07 · **L+R** |
| [x] **S40-T10 · Đối chiếu giá trị sản phẩm (PREP ONLY)** | Done A1 (silver, L+R) — method + frame 14 chiều × 12 invariant khớp §83–86, A/B NOT EVALUATED, số liệu Codology trace S36–S40, hạn chế rõ, không bịa; review R1 PASS; fix-typo + commit+push `6ec865a` (worker, scoped 3 paths). Baseline chờ OD-M6-04. | S39 + phương pháp đối chiếu theo OD-M6-04 · **L+R** |
| [~] **S40-T11 · Dossier GO/NO-GO (PREP-LEVEL)** | Attempt S40-T11-A1 (silver-task S40T11Dossier, L+R prep, commit + push by worker sau review PASS) — truy vết claim từng ô T01–T10, pilot S39, review và rủi ro còn lại; verdict NO-GO + bàn giao owner theo OD-M6-04, không phát hành. Draft: [dossier](../../artifacts/sprint-40/workers/S40-T11-A1-dossier-go-nogo.md) · [record](../../artifacts/sprint-40/workers/S40-T11-A1.md) (freeze). | T01–T10 + S39 · **L+R** |

## Quyết định và blocker

- **OD-M6-01:** Owner chọn support matrix, public API/contract và policy version/deprecation; các ô ngoài evidence không mặc định được hỗ trợ.
- **OD-M6-02:** Owner định kênh, license, artifact và dependency/provenance policy, quyền ký/phát hành; cho phép build/rehearsal không đồng nghĩa publish.
- **OD-M6-03:** Owner security và vận hành duyệt threat profile, tiêu chí xử lý finding, recovery/retention, canary/halt/rollback và người nhận on-call; định cách đo trước nếu chọn SLO/RPO/RTO.
- **OD-M6-04:** Owner chốt baseline đối chiếu tương đương và cách xử lý evidence thiếu, sau đó quyết release riêng khi exact candidate và pilot đáp ứng; thiếu profile, quyền hoặc bằng chứng bắt buộc thì vẫn NO-GO.
