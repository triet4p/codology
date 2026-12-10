# Sprint 35 — Khóa candidate cuối, chạy bù và đối chiếu đóng M3

## Mục tiêu và trạng thái

**Hoàn tất; M2/M3 ĐÃ ĐÓNG (owner OPEN-12, 2026-12-11).** Candidate `24d48c9` + pair B1/B2 đã khóa (T01); rerun installed đầy đủ T02–T10 (OPEN-4/5/13 đóng bằng proof); dossier T12 trace 39 cells (M3 conditionally-ready). T11 OFF mặc định. **Phụ thuộc:** [S33](sprint-33.md)/[S34](sprint-34.md), S31/S32. M2 verdict: advisor `S35-M2-CLOSE-C1` (a) đủ điều kiện — owner đã phê duyệt OPEN-12.

## Phạm vi và tiêu chí nghiệm thu đề xuất

Giữ [profile và quy ước chung](sprint-33.md#quy-uoc-s33-s35). **Ma trận đề xuất:** read/binding/lifecycle và durable workflow cơ bản trên **hai miền × chuẩn/FIELD theo claim**; Procurement có fast/approval, Library có return. Chọn **Procurement FIELD** cho fault-heavy cutover/race/`UNKNOWN` và restore; **Library chuẩn + FIELD** cho installed restore witness; **Procurement FIELD** cho active typed count/page sau restore. Delivery chỉ là Procurement với **app/effect pin riêng**, nếu giữ claim receiver lab. Compatibility giữ hai miền và các layout/surface đã chọn; tích hợp rollback FIELD không tự chứng minh vòng standard. Owner có thể yêu cầu rộng hơn, không tự giảm kết quả để vừa sprint.

Nghiệm thu theo [closure matrix](../m2-closure-matrix.md), [readiness F/C](../product-readiness.md#ma-tran-core-ontology) và [guide runner](../dev/m2-m3-implementation-guide.md#noninteractive-clean-candidate-runner-contract): một claim phải có bằng chứng đúng candidate/app/closure/binding/vector, hoặc được giữ mở với lý do; không có verdict tổng thay ô thiếu. Observer độc lập giữ oracle DB, grant và receiver tùy claim. Tái dùng runner/admission, không cần nhân mỗi fault sang mọi layout.

## Atomic tasks

Theo [quy ước roadmap](../PLAN.md#quy-uoc-s27-s32), [S33](sprint-33.md) và [`AGENTS.md`](../../AGENTS.md). **L+R** = Light + review bằng chứng độc lập, không checkpoint bắt buộc; **F** = Full, review rồi checkpoint riêng trên snapshot PASS nếu được cấp quyền.

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S35-T01 · Khóa candidate/pair và admission** | Worker `S35T01SilverA1` A1 Silver Light: manifest v1 — base `24d48c9`, wheel build 2 lần đồng digest, B1/B2 non-editable 2 env, A/B/C tách identity; reuse/rerun 39 ô (15 reuse · 11 rerun · 6 not_eval · 4 OUT · 2 blocked · 1 milestone). 2 finding công khai: zip digest khác S32 chỉ do METADATA (151 entry code đồng byte) + PINNED_REVISION S32 phải re-pin. Main duyệt trực tiếp (đếm + pin khớp). | OD-S35-SCOPE · **L** |
| [x] **S35-T08 · Installed restore/open Procurement (ưu tiên, mở đường T10)** | Worker `S35T08SilverA1` Silver L+R: re-pin S32→HEAD + rerun restore lane FIELD (7 tests, runner 13/13; refuse/commit đúng, live byte-identical). Review `S35T08ReviewC1R1` C1-R1 PASS, không finding. L+R không checkpoint; file re-pin commit cùng đóng sprint. | T01 · **L+R** |
| [x] **S35-T09 · Installed Library restore — OPEN-4** | Worker `S35T09SilverA1` Silver L+R: restore cả 2 layout (key L-9/rev2/pin khớp, retired reissue refuse, 1 ledger COMMITTED, outbox 0, FK nguyên, live byte-identical). Runner rerun độc lập PASS 9/9 mỗi layout, pytest 18. Review `S35T09ReviewC1R1` C1-R1 PASS, không finding. Không checkpoint (L+R, không đổi tracked file). | T01 · **L+R** |
| [x] **S35-T02 · Installed governed read/lifecycle** | Worker `S35T02SilverA1` Silver L+R: 10 claims (2 miền × 2 layout; traversal×queue = 2 surface riêng đối chiếu oracle, KHÔNG phải 1 request tích hợp — correction theo deep-review Q3). Runner rerun độc lập 20/20, pytest 4 + hồi quy 67. Review `S35T02ReviewC1R1` C1-R1 PASS (chỉ INFO). L+R không checkpoint; file lane mới commit cùng đóng sprint. | T01 + S33 · **L+R** |
| [x] **S35-T03 · Installed L2 freshness và no-serve** | Worker `S35T03SilverA1` Silver L+R: lane S28 re-pin HEAD (25 cases, 2 layout); runner rerun độc lập 10/10, pytest 24 + hồi quy 39. Review `S35T03ReviewC1R1` C1-R1 PASS, không finding. L+R không checkpoint; file đổi commit cùng đóng sprint. | T01 + S33-T06 · **L+R** |
| [x] **S35-T04 · Installed governance/audit** | Worker `S35T04SilverA1` Silver L+R: 2 layout (golden/pin/revoke, read/export riêng, redaction, chain 3 facts chung ledger); runner rerun độc lập 102/102, pytest 29. Review `S35T04ReviewC1R1` C1-R1 PASS (gap Budget-DECIDED = INFO). Advisor `S35GapAdvisor` (a) **defer** — không chặn M2/M3, ghi disposition vào T12, không task parity. L+R không checkpoint; fix + regression test commit cùng đóng sprint. | T01 + S33/S34 · **L+R** |
| [x] **S35-T05 · Installed durable host transition** | Worker `S35T05SilverA1` Silver L+R: evidence-only (reuse S34 + rerun installed subset XHOST-1 forward + S34-T02 wiring); runner rerun độc lập PASS 25 checks/7 vectors. Review C1-R1 PASS (`advance:true`), không finding. L+R không checkpoint (không đổi tracked file). | T01 + S34-T02/T04 · **L+R** |
| [x] **S35-T06 · Diễn tập compatibility trên exact pair (OPEN-13 default-only FIELD)** | Worker `S35T06SilverA1` Silver Full: B1→B2→B1 default-only FIELD PASS; runner rerun độc lập 23/23, pytest 1+1+28+20. Review `S35T06ReviewC1R1` C1-R1 PASS round 1/2. Checkpoint `S35T06CheckpointC1`: 1 commit (`4fb0088`), record `artifacts/sprint-35/checkpoints/S35-T06-C1.md`, no push. | T01 + S34-T03–T05 · **F** |
| [x] **S35-T07 · Installed outcome recovery** | Worker `S35T07SilverA1` Silver L+R: rerun S32-A1 1–5 trên HEAD; runner rerun độc lập 14/14, pytest 8. Review `S35T07ReviewC1R1` C1-R1 PASS, không finding. OPEN-6/8 not_evaluated (có căn cứ). L+R không checkpoint (không đổi tracked file). | T01 + S34-T06 · **L+R** |
| [x] **S35-T10 · Active typed count/page sau restore — OPEN-5** | Worker `S35T10SilverA1` Silver L+R: count/page/cursor đúng (retired/purged ngoài, canary tách, registry hỏng refuse); live byte-identical. Runner rerun độc lập 16/16, pytest 3. Review `S35T10ReviewC1R1` C1-R1 PASS, không finding (1 INFO canary). L+R không checkpoint; 2 file test mới commit cùng đóng sprint. | T08 · **L+R** |
| [ ] **S35-T11 · Receipt từ receiver lab, nếu chọn** | Trên app/effect pin riêng: transient, lost ACK sau receiver commit, retry/redrive, restore trước send với receipt còn và với receipt thiếu. Observer hai DB chứng minh một business decision, stable dedup ID và một receiver effect/receipt, hoặc quarantine thủ tục không resend mù. `effect.read` riêng; callback enqueue OPEN-7 là task/vector riêng nếu chọn. **Không** tính OPEN-1/9 là đã đạt. O1/G1, F07–F09/F15, S32 A3. | T01 + owner duyệt role/receiver/containment · **L+R** |
| [x] **S35-T12 · Chốt runner và dossier M3** | Worker `S35T12SilverA1` Silver L+R: entry point + dossier read-only (39 cells, trace C01–C12, không tổng điểm); runner rerun độc lập 27/27 (BLOCKED exit 2, FAIL exit 1 đúng, teardown đúng). Review `S35T12ReviewC1R1` C1-R1 PASS (chỉ 6 INFO). M3 conditionally-ready (M2 + owner + ô A4-1 qua review này). L+R không checkpoint. | T01–T11 · **L+R** |

## Điều kiện đóng M3

**[M2 phải đóng trước](sprint-34.md#m2-closure-criteria)**, cộng với từng claim bắt buộc có artifact/closure exact, cài non-editable ngoài checkout, inventory/origin, deployment và vector khớp, observer độc lập và review đúng snapshot. **Candidate mới hoặc app/graph/layout/vector khác thì chạy bù đúng ô.** S22/S23 (read), S27–S30 (lifecycle/freshness/durable/audit), S31 (exact pair), S32 (runtime/restore/receiver) chỉ dùng trực tiếp khi toàn bộ identity của claim khớp; nếu không, giữ làm baseline hoặc tái dùng harness. S32 pin `21928dad…` và wheel `sha256:006235e1…fc7` không đủ để thay app/bundle/fixture hoặc suy vòng rollback S31.

| Ô [S32-T06](../../artifacts/sprint-32/workers/S32-T06-A1.md) | Disposition đề xuất cho M3 |
| --- | --- |
| **OPEN-4/5** | Ưu tiên chạy mới T09/T10. Lab-host Library restore + installed `ReturnLoan` không bằng installed Library restore; `permits()`/`issue()` không chứng minh count/page. |
| **OPEN-2/3/13** | Owner chọn reverse/standard và vòng rollback trên final pair; chạy T05/T06 đúng ô. XHOST-1 chỉ forward FIELD trên S32; S29 standard và S31 rollback giữ identity riêng. |
| **OPEN-6/8** | Để `not_evaluated` nếu không claim tool surface hoặc đếm handler trực tiếp. S32 dùng `results.reconcile`; ledger/snapshot bất biến là oracle suy luận đã công khai, không phải phép đo handler. |
| **OPEN-1/7/9** | Relay-principal grant **`blocked`** trong A3-6; `effect.read` PASS không đổi. Callback enqueue chỉ chạy nếu claim; product quarantine `not_evaluated`, thủ tục operator là scope riêng. Nếu owner yêu cầu product gate/quarantine, cần implementation và evidence mới trước đóng. |
| **OPEN-10/11/12** | 10/11 ngoài profile mặc định, không diễn giải thành `unsupported`; 12 là trạng thái milestone, chỉ đổi sau hai verdict riêng được phê duyệt. |

## Quyết định và blocker

**Trước khóa S35:** chốt final candidate/pair và surface additive/breaking, ma trận domain/layout/direction, restore set/anchor, quyền mở ghi/redrive, receiver lab và quarantine thủ tục có đủ không. Chốt từng ô OPEN còn chưa xét; lưu yêu cầu cũ → mới và lý do cho mọi thay/hoãn được duyệt. Sau evidence, owner quyết **M2** và **M3** riêng. Scope OUT theo [S33](sprint-33.md#quyet-dinh-va-blocker-s33).

**Rủi ro:** cùng wheel digest không đồng nghĩa cùng app, ontology, layout, authority, dữ liệu hoặc vector. Phân biệt PASS mới, reuse đúng identity và chưa chạy. Tách business commit, outbox intent và receiver receipt; receipt lab không chứng minh production, exactly-once hay telemetry. Không đổi gate để kịp sprint và không đặt ngưỡng số chưa duyệt.

**Dự phòng sau S35:** chỉ lập S36 nếu claim bắt buộc đòi thêm implementation hoặc pair/surface mới không thể xác minh trên candidate đã khóa. Tách từng concern như product relay principal gate, product quarantine, atomic derived-read freshness hoặc durable nhiều locator; review/checkpoint trước khi khóa lại candidate và chạy các ô bị ảnh hưởng. Không mở sprint mới cho một rerun hẹp còn làm được trong S35. Không dùng sprint dự phòng để đổi tiêu chí.
