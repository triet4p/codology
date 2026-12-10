# Sprint 31 — Nâng cấp dịch vụ mà không bỏ rơi consumer và quyết định đang chờ

## Mục tiêu và trạng thái

**Đang thực hiện · T01–T05 hoàn tất; T06 đang chạy.** Host operator nâng cấp một deployment SQLite nhúng, giữ behavior của consumer cũ khi thay đổi thực sự additive, giới thiệu Inbox contract mới mà không âm thầm đổi tập của consumer cũ, và quay default về B1 mà không mất công việc hoặc lịch sử. Đây là diễn tập cutover hoàn chỉnh trên hai môi trường cài riêng, không chỉ kiểm semantic diff hay tạo hai wheel.

**Căn cứ:** [E1](../m2-closure-matrix.md#workflow), [Evolution §9.3–9.7](../official/design/schema-evolution.md#93-additive-and-breaking-decision-matrix), [S20](sprint-20.md) đã có real additive delta, unmodified B1 consumer và default-only rollback trong Procurement–Finance bounded lab. [S22–S23](sprint-22.md) kiểm installed reads không có cutover; [S29](sprint-29.md) kiểm durable write không có B1/B2; [S30](sprint-30.md) cung cấp audit oracle. Kết hợp các đường đó trong cùng cuộc diễn tập mới là phần chưa có bằng chứng.

## Phạm vi và tiêu chí nghiệm thu đề xuất

T01 đã chốt: hai môi trường exact B1/B2 trên revision lab mới, hai domain độc lập. B2 thêm một field nullable concrete ngoài projection cũ ở mỗi miền (delta thật); đồng thời mỗi miền xuất một **Composition mới** có một member conforming thêm (breaking nếu thay vào contract B1) — Procurement `SupplierInvoice`, Library `BookAcquisitionRequest`. B2 additive host phục vụ được exact B1 read contract; B2-only contract vẫn phải từ chối B1 input bị bind sai. Cặp có DDL forward/mapping migration đã chọn với FIELD remap được kiểm, không yêu cầu hai version của cùng identity trong một load set. Giữ D12-06 và authoritative committed replay pin; không kèm restore thảm họa trong rollback.

| ID | Kết quả cần quan sát |
| --- | --- |
| **A1 · Operator biết lúc nào được cutover** | Chốt pin ngoài payload cho wheel/dependencies, graph/membership, app bytes, storage/mapping/codec/capability; phân loại delta additive/breaking theo hành vi. Trên staged copy kiểm migration forward thật, canonical key/revision/tenant, Link RI, history và canary. Artifact/closure sai, catalog/codec/FK/drift hoặc preflight thiếu thì không đổi default hay dispatch. |
| **A2 · Consumer cũ vẫn làm việc; contract mới không mạo danh cũ** | Unmodified B1 consumer truy vấn global Inbox page/count và Function, đi một Link route rồi resolve concrete ref qua exact B1 contract trên B2 additive; expected projections, authorized set, order, keys/revisions và quan hệ không đổi so baseline. Test retirement dùng active-set có thật trong hành trình này. B2 consumer theo exact new Composition thấy member mới nếu được cấp; B1 không thấy; B1 request/cursor/ref đưa vào binding/contract B2 không tương ứng bị refuse không partial hay fallback. Cursor tiếp tục chỉ khi toàn bộ binding/scope/fingerprint của nó còn khớp; dùng fresh request nếu mapping đổi. |
| **A3 · Công việc đang chờ giữ đúng version ở cả hai phía cutover** | Procurement tạo pending B1 trước khi B2 default và pending B2 trước khi trả default B1. Resume từ đúng retained bytes/pin và live authority (đưa durable Budget qua process restart/host đã enroll trên một remap được chọn); mất byte/pin hoặc quyền từ chối, không thử default thay. Reconcile/replay committed request từ exact original pin không chạy lại handler, modified intent không nhận kết quả cũ. Library chứng minh concrete write/resolve không retarget sau đổi default; không tạo approval Library chỉ để đủ cột. |
| **A4 · Rollback không rewind** | Sau B1 → B2 → B1, request mới chọn B1; schema mở rộng, row/key/revision/tombstone, audit, ledger và outbox đã commit còn nguyên; B2 pending tiếp tục exact hoặc bị refuse theo A3. Oracle từ manifest trước/sau và read-only snapshots độc lập; không dùng restore DB cũ để đạt A4. |

## Atomic tasks

Theo [quy ước chung](../PLAN.md#quy-uoc-s27-s32) và [`AGENTS.md`](../../AGENTS.md).

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S31-T01 · Chốt cặp B1/B2 và ma trận consumer** | Chọn exact app/binding, field delta, breaking membership, bindings chuẩn/remap và case cho từng surface theo §9.5; chỉ rõ khác biệt so S20. [Memo](../../artifacts/sprint-31/workers/S31-T01-A1.md) · [quyết định D1–D7](../../.agents/memory/decisions.md#2026-12-10-adopt-a-new-lab-revision-two-route-cutover-and-dual-domain-breaking-membership-for-sprint-31). | S29–S30, owner chốt profile/delta · Light |
| [x] **S31-T02 · Admission cặp artifact và phân loại delta** | A1 phần version/digest/graph: hai env giữ bytes riêng, verify portably, chặn sai pin/graph trước chạy và check exact B1/B2 semantic diff. [Review PASS](../../artifacts/sprint-31/reviews/S31-T02-C1-R1.md) · commit `5e193b5`. | T01 · Light + review bằng chứng |
| [x] **S31-T03 · Readiness cho migration forward** | A1 phần schema: migrate staged copy, fail-closed khi drift, độc lập đối chiếu key/FK/revision/audit và giữ default B1 đến khi ready. [Review PASS](../../artifacts/sprint-31/reviews/S31-T03-C1-R1.md) · [checkpoint](../../artifacts/sprint-31/checkpoints/S31-T03-C1-R1.md) (`0b7d8c8`). | T02 · Full |
| [x] **S31-T04 · Tương thích đọc từ consumer không sửa** | A2: direct/Function, continuation, Link và resolve cùng B1 contract, đối chứng B2 member mới/old cursor refuse; hai miền × layout ở phần thuộc claim. [Review R2 PASS](../../artifacts/sprint-31/reviews/S31-T04-C1-R2.md) · commit `31e770a`; R1 PASS giữ nguyên, R2 đóng case cursor `v1→v2`. | T03 + S22–S27 · Light + review bằng chứng |
| [x] **S31-T05 · Ràng buộc pending và replay qua đổi default** | A3 qua exact retained artifacts/mapping; nối procurement durable resume và Library write/resolve theo phạm vi, chặn fallback và double write. [Review R2 PASS](../../artifacts/sprint-31/reviews/S31-T05-C1-R2.md) · [checkpoint stack](../../artifacts/sprint-31/checkpoints/S31-T05-C1-R2.md) (`4b3f753`→`247041c`); R2 thêm child-process restart trên installed pair, approval cross-host FIELD vẫn `blocked`. | T03 + S29 · Full |
| [~] **S31-T06 · Chứng minh cutover và default-only rollback** | A4 bằng một rehearsal tích hợp A1–A3; state trước/sau do observer giữ, record lý do blocked/không kiểm. | T04–T05 · Light + review bằng chứng |

**Ngoài sprint:** public wire/API compatibility, fixed deprecation/retention, reverse/down migration, zero downtime, restore vận hành sau mất dữ liệu, compatibility với mọi release hoặc PostgreSQL. Nếu B1 additive không chạy được với exact binding trên B2, refusal an toàn vẫn không đạt claim additive.
