# Sprint 34 — Nối durable workflow và đối chiếu đóng M2

## Mục tiêu và trạng thái

**Chưa bắt đầu; M2 và M3 vẫn mở.** Mọi workflow bắt buộc chạy qua exact locator → live authority → concrete Action → commit/reconcile, giữ exact binding khi đổi default; dossier M2 phân biệt rõ hợp đồng đủ và hợp đồng còn mở. **Phụ thuộc:** [S33](sprint-33.md), các binding/lifecycle đã được review, S20/S29/S31/S32. Có thể chuẩn bị runner [S35](sprint-35.md) song song khi giao diện tương ứng ổn định.

## Phạm vi và tiêu chí nghiệm thu đề xuất

Giữ [profile và quy ước chung](sprint-33.md#quy-uoc-s33-s35): Python nhúng, SQLite file-backed chuẩn/FIELD theo claim; Procurement–Finance dùng durable `Budget` và `PurchaseOrder` đọc mới, có fast và approval/resume giữ freshness; Library dùng durable `Loan` → `ReturnLoan`, giữ FK/history, không tự thêm approval/effect. Chỉ mở thêm nhánh/target nếu owner chọn. **XHOST-1 forward FIELD không phải gap triển khai mặc định**. Chạy mới nếu phạm vi/identity đổi hoặc còn ô bắt buộc, không chạy lại vì nhãn cũ S31.

Nghiệm thu qua cổng thật: kiểm dương/âm cho exact resolve/dispatch, fresh authority, retained closure và authoritative replay pin. Observer đọc record → binding → business/ledger, chứng minh exact outcome hoặc refusal không retarget/partial. Closure matrix là nguồn duy nhất cho điều kiện đóng, readiness F/C chỉ để truy vết.

## Atomic tasks

Theo [quy ước roadmap](../PLAN.md#quy-uoc-s27-s32), [S33](sprint-33.md) và [`AGENTS.md`](../../AGENTS.md). **L** = Light; **L+R** = Light + review bằng chứng độc lập; **F** = Full, review rồi checkpoint riêng trên snapshot PASS nếu được cấp quyền. Light không có checkpoint bắt buộc.

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [ ] **S34-T01 · Khóa workflow và binding exact theo claim** | Manifest pin action/version, locator target, layout, restart/enrollment, fast/pending, effect có/không và chiều cutover. Phân tách nhánh approval `@1.2.0` của XHOST-1 với đường effect `@2.0.0` của S32 A3. Chốt ô S29 nào dùng đúng identity, ô nào thiếu wiring hoặc evidence. W1/E1/O1, F05–F10/F12, S29–S32. | S33-T01 + owner disposition W1/E1 · **L** |
| [ ] **S34-T02 · Nối exact durable resolver vào binding còn thiếu** | Sau issuer exit chỉ chuyển opaque locator; fresh resolver host đã enroll trong cùng namespace, đọc record/pin → fresh ref đúng type/key/revision → Action exact. Wrong audience/tenant/type, tamper, stale, revoke, missing pin/target và session handle cũ bị refuse, không mint/retarget/dispatch sai. Observer ledger + locator/trust store + row exact, không dùng PID chứng minh host. W1 C03/C04/C07/C12, F03/F06/F08, S29/S32-XHOST-1. | T01 + binding S33 · **F** nếu mở đường; **L+R** nếu chỉ bổ sung evidence |
| [ ] **S34-T03 · Admission và exact execution binding** | Tái dùng S20/S31 cho app/binding được chọn. Trust input độc lập hợp thức hóa artifact/graph/role/schema/codec/map/session; pin/bytes/DDL/capability sai bị chặn trước handler, không đổi default, không đổi DB. Chỉ nối nơi thiếu; không tạo public registry. E1 C03/C08/C11/C12, F10/F12/F14, S20/S31. | T01 + binding S33 · **F** nếu thiếu wiring; nếu không **L+R** |
| [ ] **S34-T04 · Giữ retained closure cho pending** | Hai phía đổi default theo phạm vi đã chọn: pending không ghi business khi chờ; fresh requester/approver settle bằng retained bytes/pin gốc và quyền live, mất closure/grant thì refuse. Observer pending, digest, decision, revision và business/ledger/intent. E1/W1 C07/C11, F05/F06/F08, S20/S21/S31/S32. | T02–T03 · **F** nếu thiếu wiring; nếu không **L+R** |
| [ ] **S34-T05 · Giữ authoritative pin cho committed replay** | Đổi default/restart không làm replay chuyển binding; `(tenant, principal, action, request_key)` với intent đúng trả stored result theo exact original pin, modified intent hoặc pin thiếu/sai refuse. Observer pin/ledger/payload và snapshot trước/sau, không có transition/intent thứ hai. E1/O1 C03/C11, F05/F06/F12, S20/S31/S32 A1. | T03 · **F** nếu thiếu wiring; nếu không **L+R** |
| [ ] **S34-T06 · Đối soát commit mơ hồ cho đường nghiệp vụ còn bắt buộc** | Barrier tiền-commit và lost ACK sau commit thật: không partial business/revision/ledger/intent, chỉ ghi intent khi Action có effect. `UNKNOWN` reconcile dưới đúng quyền/scope/pin; thiếu ledger không đoán kết quả; revoke sát commit không ghi dở. Oracle DB độc lập, audit theo scope. O1/G1/W1, F05–F09, S16/S32 A1. | T02–T05; dùng review cũ nếu đúng identity · **F** nếu có sửa core; nếu không **L+R** |
| [ ] **S34-T07 · Lập dossier M2** | Mỗi hợp đồng được chọn trỏ đến đường chạy, kiểm dương/âm, independent oracle và review; mục thiếu ghi đúng nguyên nhân và owner. Đề nghị verdict **M2 riêng**, không tăng trạng thái M3. Closure matrix C01–C12 và 6 lane, readiness F/C, S32 A4. | T01–T06 và S33 · **L+R**, owner sign-off |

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
