# Sprint 30 — Điều tra và xuất bằng chứng nghiệp vụ đúng thẩm quyền

## Mục tiêu và trạng thái

**Hoàn tất theo profile SQLite lab và candidate đã kiểm.** Người kiểm soát nội bộ có thể truy vết một lượt trả sách hoặc một đơn đã duyệt từ quyết định có quyền tới kết quả ghi nhận, và xuất phần được phép cho điều tra. Audit read/export dùng grant riêng và authority live. [Bằng chứng candidate](../../artifacts/sprint-30/workers/S30-T05-A1.md) giới hạn theo ma trận đã chạy; không suy hỗ trợ PostgreSQL hay đóng M2/M3.

**Căn cứ:** [G1](../m2-closure-matrix.md#lifecycle), [Trust](../official/design/trust-model.md) và [shared-gate vectors](../dev/m2-m3-implementation-guide.md#shared-gate-acceptance-vectors). S16 đã dùng chung hợp đồng authority, có field-write/live reauth; ledger/decision/outbox và [kho authority](../dev/host-operations.md) có dữ liệu nội bộ, không thay cổng audit query/export nghiệp vụ được cấp quyền riêng. Tái dùng kết quả thật S27–S29 làm cases, không lấy stdout/response raw làm audit.

## Phạm vi và tiêu chí nghiệm thu

T01 xin chốt actor/tenant/scope, quyền audit read và export riêng với quyền nghiệp vụ, bộ sự kiện theo dõi và allowlist redaction. Đề xuất: correlation chính cho request, exact operation/version và actor tham chiếu đã giảm lộ, decision/outcome và revision/commit chỉ khi có căn cứ. Chọn `Function` quyết định đọc, `ReturnLoan`, `ApprovePurchaseOrder` và approval/resume thành công/từ chối; link receipt không thuộc sprint. Quyết định record nào đã có, record nào cần thêm tại ranh giới tin cậy; không thu raw payload, locator/session token, chính sách bí mật hay tất cả truy vấn vì tiện.

| ID | Kết quả cần quan sát |
| --- | --- |
| **A1 · Chuỗi quyết định → kết quả đáng đối chiếu** | Từ hai business executions thật và ca Function/Action bị deny, auditor được cấp có thể nối actor/scope/exact operation với quyết định và outcome. Committed audit fact có bằng chứng độc lập từ row/revision/ledger và transaction; `AWAITING_APPROVAL`, refused/rolled back, `UNKNOWN` và commit không bị ghi nhầm thành nhau. Denied attempt có event theo policy T01 nhưng không biến thành business write; replay không tạo commit fact thứ hai. Thiếu/corrupt record phải thấy thiếu bằng chứng hoặc refusal, không suy success từ response. |
| **A2 · Điều tra không mở thêm quyền** | Audit-read cho đúng actor/tenant/scope chỉ trả allowlisted facts; reader chỉ có permission nghiệp vụ, auditor sai scope, grant hết hạn/unavailable, và tiếp tục sau revoke bị từ chối đã giảm lộ. Cùng key ngoài tenant/type và tài nguyên hidden không tạo rows/count/cursor hay signal riêng ở refusal; independent observer so phản hồi với canary và state, không đặt numeric timing SLA. |
| **A3 · Xuất riêng, giảm lộ theo đúng policy** | Export cần permission riêng và authority live; audit-read-only không xuất được dù giữ cursor/correlation đã phát. Auditor được cấp xuất đúng tập/field cho request bounded đã chốt, không lộ payload, credentials, locator, protected rows hoặc privilege grant. Ca denied export không ghi file/bản xuất một phần; chính việc export có dấu vết theo T01. |
| **A4 · Shared decision contract còn nguyên trên wheel** | Ca đại diện trên setup cài sạch cho hai miền, chuẩn/remap nơi lane có mapping tương ứng: Function và Action đi cùng host decision contract nhưng invoke và dependency/read/write không suy lẫn. So missing/malformed hoặc unavailable, wrong scope và revoke ở continuation/commit với A1–A3; provider/handler không chạy khi preflight phải chặn, rollback không ghi dở. Oracle đọc audit store và business state độc lập, trace chỉ bổ trợ. |

## Atomic tasks

Theo [quy ước chung](../PLAN.md#quy-uoc-s27-s32) và [`AGENTS.md`](../../AGENTS.md).

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S30-T01 · Chốt biên nội dung audit** | Ma trận actor × operation × scope, allowlist và chính sách committed/attempt/export; inventory dữ liệu có sẵn và nơi còn thiếu, tiêu chí audit-store unavailable. [Quyết định owner](../../.agents/memory/decisions.md#2026-12-09-adopt-scoped-host-owned-business-audit-for-sprint-30) · [inventory D1–D11](../../artifacts/sprint-30/workers/S30-T01-A1.md). | G1, S29; owner chốt quyền/nội dung · Light |
| [x] **S30-T02 · Ghi sự kiện nghiệp vụ tại điểm quyết định có căn cứ** | A1: nối facts/correlation tại seam đã chọn, success và rollback/deny bằng observer. [Review](../../artifacts/sprint-30/reviews/S30-T02-C1-R2.md) · [checkpoint](../../artifacts/sprint-30/checkpoints/S30-T02-C1-R2.md) (`f31a9b2`). | T01 · Full |
| [x] **S30-T03 · Đọc audit theo quyền riêng** | A2: admission live tại cổng scope/filter và continuation; canary chống read inference. [Review](../../artifacts/sprint-30/reviews/S30-T03-C1-R1.md) · [checkpoint](../../artifacts/sprint-30/checkpoints/S30-T03-C1-R1.md) (`b9fafa0`). | T02 · Full |
| [x] **S30-T04 · Xuất audit theo quyền riêng** | A3: cùng tập/fields đã phân quyền, quyền export riêng và không partial output. [Review](../../artifacts/sprint-30/reviews/S30-T04-C1-R1.md) · [checkpoint](../../artifacts/sprint-30/checkpoints/S30-T04-C1-R1.md) (`845b537`). | T03 · Full |
| [x] **S30-T05 · Chứng minh host trace và audit trên candidate** | A4 trên wheel cài sạch, hai miền và layout theo [ma trận cùng giới hạn](../../artifacts/sprint-30/workers/S30-T05-A1.md); [review](../../artifacts/sprint-30/reviews/S30-T05-C1-R2.md). Candidate tái build từ `e3611b7` giữ cùng digest. | T04 · Light + review bằng chứng |

**Ngoài sprint:** privacy policy/retention/legal hold, SIEM, telemetry native, audit store bất biến chống mọi host operator, real IAM/sandbox và independent security certification. Restored audit và các dấu vết cutover được đối chiếu trong S31–S32, không suy từ A4.
