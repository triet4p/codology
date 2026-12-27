# Sprint 68 — Đọc hợp đồng hành vi và quản trị, giữ quyền ở host

**Trạng thái: HOÀN TẤT 9/9.** [Kế hoạch tổng](../PLAN.md) · [Roadmap 1.0](../next-roadmap/index.md) · [Mô hình và IR](../next-roadmap/semantic-model-and-ir.md) · [Consumer bản địa](../next-roadmap/native-consumption.md) · [Nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu và phạm vi

Developer có thể mở IR và biết Function thiếu hụt đọc gì, Action đặt hàng nhận ref nào, gọi Action con nào, khai báo effect gì và yêu cầu permission/approval nào. Catalog dùng được không có Python ở phía native, nhưng không chạy handler, đánh giá quyết định duyệt đang sống hay cấp quyền từ IR.

- **Đầu vào:** [S61](sprint-61.md) cho inventory public, [S66](sprint-66.md) cho baseline lịch sử, [S67](sprint-67.md) cho đồ thị đã phân giải, reader và hồ sơ cấu trúc. Đối chiếu [Replenishment](../dev/replenishment-quickstart.md), khai báo liên kết và các khai báo nhỏ cho trường hợp domain chưa dùng.
- **Đầu ra:** IR giữ hợp đồng/metadata hành vi, API khám phá ở cả ba ngôn ngữ, quy tắc chẩn đoán và bằng chứng không vượt ranh giới host. Tập dữ liệu portable chính xác hoàn thiện ở S69; host/runtime thực thi vẫn tách riêng.
- **Không tuyên bố:** có mã chạy function/action bản địa, dự đoán quyền, phê duyệt hay hành vi bằng IR, hỗ trợ giao dịch trên backend khác, hoặc receipt vì thấy một Effect.

## Sổ đối chiếu bổ sung S67

Mỗi hàng truy được từ khai báo đã link → dữ kiện IR → một truy vấn có kết quả cụ thể ở **Python, Rust và TypeScript**. So với oracle viết từ khai báo; chọn hai mẫu chỉ khác thuộc tính đang kiểm. Kèm kind, owner, revision của đích; phân biệt thiếu metadata bắt buộc với hợp đồng hợp lệ có tập rỗng.

| Cấu trúc | Bộ đọc phải trả lời | Fixture phân biệt |
| --- | --- | --- |
| Function | Chữ ký input/result, nguồn đọc, dependency, permission đã khai báo | Function tính thiếu hụt có chữ ký như ca đối chứng nhưng khác một nguồn đọc hoặc permission: output tra cứu phải khác; handler gây lỗi nếu gọi vẫn không được chạy khi xuất/đọc. |
| Action | Tham số và ref, permission, tập đọc/ghi, lời gọi con, yêu cầu commit và approval | Action gốc có tập ghi trực tiếp rỗng nhưng gọi Action con tạo đơn; đổi revision của cạnh gọi hoặc sai kind bị phát hiện, không suy ra Action chỉ đọc. |
| Effect | Identity/version, kiểu payload, trường khử trùng lặp, Action liên kết | Hai effect khác khóa khử trùng lặp hoặc cạnh sở hữu phải phân biệt được; dự kiến gửi đơn không sinh intent, ledger hay receipt khi khám phá. |
| Approval | Cây toán tử, thứ tự có nghĩa, đường dẫn trường, literal có kiểu, vai trò và quy tắc tự duyệt nếu có | Cặp `>`/`>=` có cùng toán hạng nhưng trả cây khác; token toán tử lạ, trường vắng hoặc literal sai kiểu bị từ chối. |
| Permission và dependency quản trị | Vai trò/quyền cần, cạnh đọc/ghi/gọi/approval và đích đã ghim | Đổi đúng một vai trò, đích dependency hoặc revision phải nhìn thấy; principal giả mang tên vai trò đó không nhận grant. |

## Công việc theo thứ tự

`[ ]` chờ · `[~]` đang làm · `[x]` xong. **L** = kiểm tập trung, không tự commit. **F** = review bằng chứng độc lập PASS trên đúng ứng viên bất biến, sau đó operator riêng checkpoint ứng viên đó nếu được cấp quyền rõ ràng. Mặc định hai lượt đánh giá; Main chỉ cấp lượt ba theo chính sách trước khi làm lượt đó nếu có tiến triển, phần sửa/kiểm hữu hạn và không đổi tiêu chí/phạm vi/quyền. Hết lượt không PASS: `[~]`, `blocked: owner_decision_required`; chỉ owner đổi tiêu chí, ghi cũ/mới và lý do. Kế hoạch không cấp quyền thực thi, Git hay phát hành.

- [x] **S68-T01 · Đặc tả metadata hành vi và quy tắc fail-closed — F.** Chốt kind/cạnh, cách giữ biểu thức (không thực thi), phân biệt dãy có nghĩa với tập, cách kiểm đường dẫn/kiểu literal và hồ sơ extension được bỏ qua. **Kiểm:** mỗi hàng có dữ kiện bắt buộc, phép đọc, oracle và phiên bản hỗ trợ; toán tử hoặc thuộc tính bắt buộc chưa hiểu phải bị từ chối, không lược cấu trúc hoặc lấy giá trị mặc định.
- [x] **S68-T02 · Chiếu hợp đồng Function — F.** Thu thập chữ ký, nguồn đọc/dependency, permission đã liên kết. **Kiểm:** fixture hai Function tương tự có kết quả query khác đúng một cạnh; target sai kind hoặc không được export không tạo IR phân phối được.
- [x] **S68-T03 · Chiếu hợp đồng Action — F.** Ghi đúng tham số/ref, quyền, tập đọc/ghi, lời gọi con, commit và liên kết approval. **Kiểm:** Action gốc và con phân biệt đọc/ghi trực tiếp với cạnh gọi; ca đổi revision/sai kind bị phát hiện trước khi trả metadata.
- [x] **S68-T04 · Chiếu hợp đồng Effect — F.** Giữ identity/version, payload, khử trùng lặp và quan hệ Action. **Kiểm:** ca đổi trường khóa hoặc đích hợp lệ hiển thị khác, thiếu metadata payload/cạnh sai không được đọc như effect hợp lệ; không gửi đơn trong bất kỳ ca nào.
- [x] **S68-T05 · Chiếu Approval và permission — F.** Biểu diễn cây và tham chiếu quản trị từ hợp đồng đã kiểm tra, không diễn dịch thành quyền sống. **Kiểm:** `>`/`>=`, tự duyệt có/không theo khai báo, role đổi, toán tử chưa hiểu, field path và literal không hợp lệ có kết quả phân biệt, không dump mã biểu thức tùy ý.
- [x] **S68-T06 · Mở truy vấn hành vi trong bộ đọc Python — F.** Chấp nhận và tra metadata trên tài liệu IR, không quay lại import khai báo. **Kiểm:** fixture viết tay cùng oracle phân biệt ca dương/âm của cả bảng và kiểm sai dependency trước khi cung cấp catalog.
- [x] **S68-T07 · Mở truy vấn hành vi trong SDK Rust — F.** Cho consumer khám phá Action theo ref đích và lần tới child/effect/approval, cùng truy vấn Function/permission. **Kiểm:** tất cả hàng có kết quả và vị trí lỗi theo oracle; không cần interpreter hay binding/DB.
- [x] **S68-T08 · Mở truy vấn hành vi trong SDK TypeScript — F.** Cho consumer đọc cùng hợp đồng từ IR chưa đáng tin. **Kiểm:** khác biệt metadata quan sát được khi chỉ đổi fixture; không chỉ trả raw JSON hoặc ép kiểu, IR sai được phân loại nhất quán.
- [~] **S68-T09 · Đối chứng biên tĩnh và host — F.** Kiểm xuất/đọc không gọi Function/Action, không đọc DB/grant hay tạo effect, gồm cả nhánh lỗi. **Kiểm:** sau khi tra được permission, host trên fixture quyền hiện hành vẫn từ chối principal thiếu grant và không ghi; payload/IR không mang mã thực thi, credential, session, grant sống, connection hoặc bí mật cấu hình. Đây là đối chứng biên, không thay cho S74.

## Quyết định, rủi ro và điều kiện qua sprint

Chốt trước khi ghi IR: cách biểu diễn toán tử/literal chính xác, các trường bắt buộc và extension phi ngữ nghĩa. Nếu metadata không có trong snapshot, lấy từ kết quả Link thay vì tự suy diễn thân handler hay tắt kiểm visibility. Môi trường tác giả tin cậy việc import Python; xác nhận Link/xuất không chạy handler không phải cam kết sandbox khi import.

Cập nhật lane đọc hiện hành từ S67 khi bổ sung hợp đồng hành vi; giữ lịch sử S63–S66 nguyên bytes/consumer, không thay bằng output mới. Hồ sơ cấu trúc cũ không còn là đại diện đầy đủ; nếu tài liệu mới không đủ thông tin, báo lỗi thay vì trộn kết quả từ profile cũ. Qua sprint khi sổ S67 và bảng trên có truy vấn + ca phân biệt đúng ở ba reader, phần metadata bắt buộc lạ bị từ chối và quyền/transaction vẫn do host/provider kiểm. Không qua nếu reader đoán approval, chạy handler hoặc cấp quyền. [S69](sprint-69.md) tiếp nhận trường và descriptor kiểu, [S70](sprint-70.md) dùng IR đầy đủ để sinh mã, [S72](sprint-72.md) dùng cạnh và metadata để báo tác động mà không suy diễn hành vi ngoài IR.
