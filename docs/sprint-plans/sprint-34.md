# Sprint 34 — Nối durable workflow và đối chiếu đóng M2

## Mục tiêu và trạng thái

**Hoàn tất; M2 và M3 vẫn mở.** Mọi workflow bắt buộc chạy qua exact locator → live authority → concrete Action → commit/reconcile (T02–T06 evidence trên candidate HEAD `6a32c98`); dossier T07 trace C01–C12 + 6 lane, verdict M2-OPEN (gap OPEN-5 → S35-T10; OUT chờ owner). **Phụ thuộc:** [S33](sprint-33.md), S20/S29/S31/S32. Sign-off dossier: advisor proxy `S34-T07-SIGN-C1` theo ủy quyền owner.

## Phạm vi và tiêu chí nghiệm thu đề xuất

Giữ [profile và quy ước chung](sprint-33.md#quy-uoc-s33-s35): Python nhúng, SQLite file-backed chuẩn/FIELD theo claim; Procurement–Finance dùng durable `Budget` và `PurchaseOrder` đọc mới, có fast và approval/resume giữ freshness; Library dùng durable `Loan` → `ReturnLoan`, giữ FK/history, không tự thêm approval/effect. Chỉ mở thêm nhánh/target nếu owner chọn. **XHOST-1 forward FIELD không phải gap triển khai mặc định**. Chạy mới nếu phạm vi/identity đổi hoặc còn ô bắt buộc, không chạy lại vì nhãn cũ S31.

Nghiệm thu qua cổng thật: kiểm dương/âm cho exact resolve/dispatch, fresh authority, retained closure và authoritative replay pin. Observer đọc record → binding → business/ledger, chứng minh exact outcome hoặc refusal không retarget/partial. Closure matrix là nguồn duy nhất cho điều kiện đóng, readiness F/C chỉ để truy vết.

## Atomic tasks

Theo [quy ước roadmap](../PLAN.md#quy-uoc-s27-s32), [S33](sprint-33.md) và [`AGENTS.md`](../../AGENTS.md). **L** = Light; **L+R** = Light + review bằng chứng độc lập; **F** = Full, review rồi checkpoint riêng trên snapshot PASS nếu được cấp quyền. Light không có checkpoint bắt buộc.

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S34-T01 · Khóa workflow và binding exact theo claim** | Worker `S34T01SilverA1` A1 Silver Light: manifest `S34-T01-A1-manifest.json` (schema v1) — W-BUDGET (@1.2.0 fast+approval/resume, PO đọc mới, effect không), W-EFFECT (@2.0.0 tách riêng), W-LOAN (LENT→RETURNED, FK/history). S29-U1..U8 disposition rõ (U1–U3 OUT, U4 S32-forward, U5→T05, U6 giữ, U7→T06, U8→T02); candidate rule: HEAD khác S29/S32 → T02–T06 rerun/pin lại. Main duyệt trực tiếp (pin khớp source). Handoff T02–T07 trong manifest. | OD-S34-SCOPE · **L** |
| [x] **S34-T02 · Nối exact durable resolver vào binding còn thiếu** | Worker `S34T02SilverA1` Silver Full: wiring có sẵn ở HEAD, evidence 28/28 (happy qua process boundary thật + 22/22 negative refuse, S29-U8 rerun PASS). Review `S34T02ReviewC1R1` C1-R1 PASS round 1/2. Checkpoint `S34T02CheckpointC1`: nothing-to-commit (evidence-only, base `d212240`), no push. | T01 · **F** |
| [x] **S34-T02-FU · Nhánh S33-T05: hai surface có governance, đối chiếu oracle (Full)** | Worker `S34T02FUSilverA1` Silver Full: 2 cạnh + carrier FK cùng file/tenant/scope, cả 2 layout; traversal và queue chạy riêng, giao bằng oracle ro độc lập (KHÔNG phải 1 request tích hợp — correction theo deep-review Q3: revoke ILL edge traversal refuse nhưng queue vẫn đủ 5). Runner 20/20, pytest 4 + hồi quy 55. Review `S34T02FUReviewC1R1` C1-R1 PASS. Checkpoint `S34T02FUCheckpointC1`: 1 commit (`6a32c98`, 8 paths), record `artifacts/sprint-35/checkpoints/S34-T02-FU-C1.md`, no push. | T02 · **F** |
| [x] **S34-T03 · Admission và exact execution binding** | Worker `S34T03SilverA1` Silver Full: gate lõi giữ nguyên, nối wiring lab + pin trust input; 19 installed + evolution 1 + migration 2 xanh. Review C1-R1 changes_requested (3 findings) → fix R2 → Review `S34T03ReviewC1R2` C1-R2 PASS. Checkpoint `S34T03CheckpointC1`: 1 commit (`ed3f448`, top), record `artifacts/sprint-34/checkpoints/S34-T03-C1.md`, no push. | T01 · **F** |
| [x] **S34-T04 · Giữ retained closure cho pending** | Worker `S34T04SilverA1` Silver Full: wiring có sẵn, evidence 11 vectors (happy FIELD+standard; 7/7 negative refuse, digest nguyên). Review `S34T04ReviewC1R1` C1-R1 PASS. Checkpoint `S34T04CheckpointC1`: nothing-to-commit (evidence-only, base `6a32c98`), no push. | T02–T03 · **F** |
| [x] **S34-T05 · Giữ authoritative pin cho committed replay** | Worker `S34T05SilverA1` Silver Full: wiring có sẵn, evidence 36/36 (resume/reconcile/engine/installed doors; Library replay OUT per S29-U5). Review `S34T05ReviewC1R1` C1-R1 PASS. Checkpoint `S34T05CheckpointC1`: nothing-to-commit (evidence-only, base `6a32c98`), no push. | T03 · **F** |
| [x] **S34-T06 · Đối soát commit mơ hồ cho đường nghiệp vụ còn bắt buộc** | Worker `S34T06SilverA1` Silver Full: evidence-only, 21/21 vectors (lost-ACK UNKNOWN, barrier, revoke, E loan-door, F installed, G audit); pytest 11, ruff/pyright sạch. Review `S34T06ReviewC1R1` C1-R1 PASS (reviewer rerun ghi đè evidence JSON — disclosed, không lỗi worker). Checkpoint `S34T06CheckpointC1`: nothing-to-commit (evidence-only, base `6a32c98`), no push. | T02–T05 · **F** |
| [x] **S34-T07 · Lập dossier M2** | Worker `S34T07SilverA1` Silver L+R: dossier trace 12 C + 6 lane + 13 OPEN (cross-ref PASS, không nâng M3, không cộng PASS); verdict **M2-OPEN** (OPEN-5 + sign-off OUT pending). Review `S34T07ReviewC1R1` C1-R1 PASS, không finding. Sign-off proxy: advisor `S34SignAdvisor` (a) chấp nhận dossier, (b) cho đóng S34, (c) OPEN-5 giữ ở S35-T10. Không checkpoint (dossier là doc). | T01–T06 + S33 · **L+R** |

<a id="m2-closure-criteria"></a>

## Điều kiện đóng M2

Theo [closure matrix](../m2-closure-matrix.md), **mọi hợp đồng được chọn phải có đường chạy thật qua cổng đã chọn, dương/âm và oracle độc lập**, không còn mục bắt buộc thiếu triển khai, thiếu bằng chứng hoặc chưa được phân xử. Review dossier không thay review lane.

| Trace | Evidence được dùng theo đúng lát cắt | Phần phải làm mới hoặc giữ mở |
| --- | --- | --- |
| **L1/C12 — C01/C04–C06/C09/C10/C12** | S17 retire/purge; S24 active typed/Inbox/Function; S25 active traversal Library; S26 Book; S27 Loan, hai cạnh ghi và hành trình đọc của Loan. | Workload mới được chọn về create/default, Link/cardinality và traversal × Inbox cần đường chạy/RI/authorized-set oracle riêng. Không coi OPEN-5 đã có bằng chứng typed set sau restore. |
| **L2 — C02/C08** | S28 `available_after_reservation`, USD/2, nguồn riêng, guard transaction, reapproval và no-serve. | Field/source/codec khác hoặc serve derived chưa chọn/triển khai không được coi là xong. Không mở lại S28 nếu giữ đúng scope và identity. |
| **G1 — F04/F05/F08/F09** | S16 shared authority/live reauth; S30 audit read/export và facts ở seam đã ghi. | Audit seam mới dùng đúng grant/redaction và observer. S32 `approval_decisions`, live grant và `effect.read` không thay toàn bộ audit G1. |
| **W1/E1 — C03/C04/C07/C09/C11/C12** | S29 durable Loan/Budget theo ma trận; S32 XHOST-1 forward FIELD; S20/S31 exact admission, retained closure, replay pin, default-only rollback bounded. | Chốt reverse/standard ở candidate mới và durable PO/multi-locator/Library approval/cross-namespace nếu owner chọn; không hợp nhất S29/S31/S32 thành tổ hợp chưa chạy. Mở rộng seams host/lab thành contract chung cần quyết định riêng. |
| **O1 — F05–F09/F14/F15** | S16/S29/S32 cho atomicity, reconcile/reauth đúng nhánh; S30 cho audit đã chọn. | Giữ business/ledger/intent cùng commit **khi Action có effect**, `UNKNOWN` đúng semantics và không partial commit. Receiver, product quarantine và relay-principal grant không là mặc định của M2. |

## Quyết định và blocker

**Trước S34:** xác nhận durable `Budget`/`Loan` là đủ hay thêm durable PO, nhiều locator, chiều reverse, nhánh/host/scope khác hoặc Library committed-result replay; phạm vi có còn là host/lab exact-binding seams hay thành contract rộng hơn. Chọn bề mặt reconcile, effect intent và audit cần cho từng Action. Chỉ chặn lane phụ thuộc vào quyết định thiếu; scope OUT theo [S33](sprint-33.md#quyet-dinh-va-blocker-s33).

**Rủi ro:** safe refusal không đạt additive compatibility; default rollback không phải restore DB cũ; `UNKNOWN` không ledger không có nghĩa rollback; retired hợp lệ bị loại, registry không xác minh được phải refuse toàn bộ. Giữ M2 mở nếu thiếu đường chạy/oracle/owner disposition bắt buộc, bất kể đã có PASS cài sạch cho lane khác.
