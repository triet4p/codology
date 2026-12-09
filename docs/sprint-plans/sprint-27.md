# Sprint 27 — Mở và theo dõi lượt mượn Library có quản trị

## Mục tiêu và trạng thái

**Hoàn tất theo profile SQLite lab và candidate đã kiểm.** Thủ thư tạo hồ sơ mượn cho thành viên, gắn đúng sách qua nghiệp vụ và đọc lại danh mục liên kết; khi sách hoặc hồ sơ không còn active, danh mục phản ánh đúng vòng đời mà không làm mất lịch sử lưu trữ. Đã kiểm workflow Library có cả ghi và đọc trên Python nhúng/SQLite file-backed chuẩn và FIELD remap. Đây là nền Library cho [S29](sprint-29.md), không đóng M2 hoặc M3.

**Căn cứ:** [S23](sprint-23.md) kiểm traversal cài sạch trước thay đổi lifecycle; [S24](sprint-24.md) và [S25](sprint-25.md) kiểm active set trên lab; [S26](sprint-26.md) tạo đúng một `Book`, không ghi Link. S27 nối workflow ghi quan hệ với [`LibrarySummary` và graph Library](../../examples/governed_read/model.py#L79-L145) trên candidate. Phạm vi đã kiểm tiến L1 và C05–C06/C12 của [ma trận](../m2-closure-matrix.md#lifecycle), không đóng toàn bộ các lane.

## Phạm vi và tiêu chí nghiệm thu đề xuất

Giữ [D12-01–04](sprint-12.md#owner-decisions) và D26-01/02. Đề xuất cho owner chọn tại T01: một `Loan` draft được host tạo với default trạng thái lưu thật và đúng một `Member`, có `book` optional; Action concrete `LendBook` chuyển sang đang mượn với đúng một `Book` active, không coi optional null là hợp lệ **cho lần cho mượn**. Nhiều Loan có thể thuộc một Member; không áp một ràng buộc duy nhất trên Book hoặc tự suy inverse/cascade. Nếu cần nghĩa khác, chốt state/FK side/min/max, actor và lifecycle policy trước khi triển khai; không sửa ngầm exact graph đã dùng ở S25.

| ID | Kết quả cần quan sát |
| --- | --- |
| **A1 · Host mở hồ sơ đúng danh tính** | Đúng quyền tạo một draft với default lưu trong DB và exact Member cùng tenant; Loan row, FK và registry key cùng commit. Sai tenant, Member không active, thiếu quan hệ bắt buộc, key trùng/tombstone, lỗi ghi registry hoặc create ngoài quyền không tạo Loan/mutation dở. Draft để trống Book là ca hợp lệ. |
| **A2 · Ghi quan hệ qua nghiệp vụ** | `LendBook` dùng fresh concrete refs/grants, checked revision và mapping/FK thật; đúng input ghi FK/state/revision cùng ledger. Book thiếu, dangling, sai type/tenant, đã retire hoặc có cùng key ở scope không được cấp, request thứ hai trên state/revision cũ và mất quyền Link/field-write ở commit đều không đổi business state/ledger/outbox. So schema, FK side, on-delete action và `foreign_key_check`; mapping drift phải từ chối thay vì suy tên cột. |
| **A3 · Đọc đúng kết quả và vòng đời** | Từ chính Loan đã commit (không reseed), consumer có quyền đọc typed Loan rồi theo `Member → Loan → Book`; Function đọc qua cùng gate, không ghép kết quả tại app. Mở trang với active neighbor/canary, sau đó retire một Loan hoặc Book bằng host; row/FK còn, traversal/continuation không trả đích chỉ còn đường retired, Function cho đúng kết quả theo tập đường mới, Loan đã retire rời tập typed active và ref phiên cũ không lách gate. Không dùng retired để che registry sai hoặc revoke. |
| **A4 · Cài sạch đúng đường vừa kiểm** | Với cùng bytes app trên hai layout, chạy hành trình A1–A3 và vector phân biệt rollback/drift trên một wheel exact; manifest độc lập chứa expected graph/FK/rows/revision/registry, expected read set và ledger. Không claim candidate Inbox của S24 ở đây; S31 kiểm Inbox trong cutover. |

## Atomic tasks

Theo [quy ước chung](../PLAN.md#quy-uoc-s27-s32) và [`AGENTS.md`](../../AGENTS.md); phụ thuộc nội bộ dưới đây đi theo thứ tự liệt kê.

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S27-T01 · Chốt hợp đồng lượt mượn** | [Hợp đồng Loan/Member/Book và ma trận A1–A3](../../examples/governed_read/README.md) đã chốt theo baseline đề xuất. | S25, S26 · Light |
| [x] **S27-T02 · Tạo draft Loan thật** | A1 trên hai layout; [review PASS](../../artifacts/sprint-27/reviews/S27-T02-C1-R1.md), [checkpoint](../../artifacts/sprint-27/checkpoints/S27-T02-C1.md). | T01 · Full |
| [x] **S27-T03 · Bind Link ghi vào storage** | Binding và schema trên hai layout; [review PASS](../../artifacts/sprint-27/reviews/S27-T03-C1-R1.md), [checkpoint](../../artifacts/sprint-27/checkpoints/S27-T03-C1.md). | T01–T02 · Full |
| [x] **S27-T04 · Chuyển trạng thái bằng Action cho mượn** | A2 trên hai layout; [review PASS](../../artifacts/sprint-27/reviews/S27-T04-C1-R1.md), [checkpoint](../../artifacts/sprint-27/checkpoints/S27-T04-C1.md). | T02–T03 · Full |
| [x] **S27-T05 · Hành trình vòng đời từ Loan thật** | A3 và Function lifecycle trên hai layout; [review PASS](../../artifacts/sprint-27/reviews/S27-T05-C1-R1.md). | T04 · Light + review bằng chứng |
| [x] **S27-T06 · Bằng chứng installed của lượt mượn** | A4 trên một wheel và hai layout; [review PASS](../../artifacts/sprint-27/reviews/S27-T06-C1-R1.md). | T05 · Light + review bằng chứng |

**Ngoài sprint:** tạo CRUD chung, mọi dạng Link, purge/cascade mới, cấu hình cho phép mượn đồng thời toàn hệ, durable write sau restart và một cơ chế Inbox/traversal mới. Nếu không chốt T01, chỉ công việc phụ thuộc contract dừng; không thay Loan đã ghi bằng row seed để đạt A4.
