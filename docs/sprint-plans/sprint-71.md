# Sprint 71 — JSON Schema và validator bản địa độc lập

**Trạng thái: ĐỀ XUẤT.** [Kế hoạch tổng](../PLAN.md) · [Roadmap 1.0](../next-roadmap/index.md) · [Kiểu và validation](../next-roadmap/types-and-validation.md) · [Consumer bản địa](../next-roadmap/native-consumption.md) · [Nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu và phạm vi

Người nhập dữ liệu có thể dùng JSON Schema cho phần kiểm cấu trúc đã công bố và chạy một chương trình bản địa độc lập với IR + payload để kiểm **toàn bộ** constraint portable còn lại. Không cần tạo dự án Rust/TypeScript, sinh gói domain, cài SDK vào ứng dụng hay cài/chạy Python.

- **Đầu vào:** [S67](sprint-67.md)–[S69](sprint-69.md) cho IR, reader, constraint portable và vector; [S70](sprint-70.md) cho thao tác generate ở API Python/CLI compiler. Dùng IR đã kiểm + payload, không lấy schema đã sinh hoặc output một SDK làm nguồn chân lý duy nhất.
- **Đầu ra:** JSON Schema có lựa chọn dialect/version rõ ràng, bảng phạm vi theo constraint; chương trình native chạy độc lập với API/CLI compiler, kết quả cho người và máy đọc; bằng chứng tương ứng với từng lớp.
- **Không tuyên bố:** schema thay được validator, validator thay được host, hỗ trợ mọi JSON Schema engine/OS hay binary đã public trên kênh phân phối ổn định (S75–S78).

## Bốn lớp, bốn loại kết quả

| Lớp | Có thể chứng minh | Ca phân biệt và giới hạn |
| --- | --- | --- |
| Compiler/bộ đọc IR | Tài liệu đúng version, cấu trúc, owner/export, đồ thị và đích hợp lệ; không thiếu constraint bắt buộc | IR có đích vắng/sai kind hoặc format lạ phải lỗi **trước** kiểm payload, dù payload có vẻ hợp lệ. |
| JSON Schema xuất từ IR | Kiểm cấu trúc object, `required`, `null`, enum đóng và các constraint thật sự biểu diễn được trong dialect/profile công bố | Bốn tổ hợp presence có đối chứng, cùng fixture nested/enum/ref về **hình dạng**. Phần không chứng minh được hoặc chỉ kiểm một phần phải ghi cụ thể; không suy kết quả portable từ việc schema nhận. |
| Codec SDK và CLI native độc lập | Kiểm toàn bộ tập portable đã công bố: miền/precision/scale, unit/currency và độ phân giải, pattern, ref đối chiếu IR, exact version/khóa, collection, trạng thái field | Có ca schema nhận nhưng CLI từ chối do một constraint nằm ngoài subset thực tế (ví dụ chuỗi đúng pattern nhưng vượt Int64 nếu schema chỉ kiểm pattern, hoặc đích ref cần đối chiếu IR). Một constraint bắt buộc không hiểu thì không cho kết quả hợp lệ. |
| Engine/host/provider | Tồn tại ref, tenant/scope, grant, quyền xem kết quả, freshness, approval, commit/transaction | Ref đúng cấu trúc và đích được CLI nhận ngay cả khi khóa chưa tồn tại; host thử riêng phải từ chối khi thiếu quyền hoặc dữ liệu không có. Không chạy handler để validate tĩnh. |

## Công việc theo thứ tự

`[ ]` chờ · `[~]` đang làm · `[x]` xong. **L** = kiểm tập trung, không tự commit. **F** = review bằng chứng độc lập PASS trên đúng ứng viên bất biến, sau đó operator riêng checkpoint ứng viên đó nếu được cấp quyền rõ ràng. Mặc định hai lượt đánh giá; Main chỉ cấp lượt ba theo chính sách trước khi làm lượt đó nếu có tiến triển, phần sửa/kiểm hữu hạn và không đổi tiêu chí/phạm vi/quyền. Hết lượt không PASS: `[~]`, `blocked: owner_decision_required`; chỉ owner đổi tiêu chí, ghi cũ/mới và lý do. Kế hoạch không cấp quyền thực thi, Git hay phát hành.

- [ ] **S71-T01 · Chốt sổ constraint theo lớp — F.** Chọn dialect JSON Schema và cách tham chiếu đến schema/IR đúng version; phân loại từng constraint public từ S67–S69 thành schema kiểm đầy đủ, kiểm một phần, portable ngoài schema hoặc host-only. **Kiểm:** mỗi hàng có lớp, ca hợp lệ/lỗi, kỳ vọng, phần không áp dụng và lý do; chọn trước ít nhất một phản ví dụ mà schema thực tế không chứng minh được. Không coi từ khóa `format` là bảo đảm nếu công cụ chọn không kiểm.
- [ ] **S71-T02 · Sinh JSON Schema và phạm vi kiểm từ IR — F.** Thêm target JSON Schema vào thao tác generate qua API Python và CLI compiler; giữ version, tạo ra schema xác định kèm thông tin về phần không được chứng minh. **Kiểm:** một trình JSON Schema riêng dùng đầu ra sinh thật trên vector đã gán lớp, gồm required/nullable, enum đóng và value lồng; IR sai hoặc ánh xạ không giữ được cam kết báo lỗi/phạm vi, không xuất schema nới rộng rồi gọi là validation đầy đủ.
- [ ] **S71-T03 · Hoàn thiện bộ kiểm portable dùng cho CLI — F.** Từ IR đã kiểm xác định definition đúng identity/version rồi kiểm payload theo toàn bộ sổ portable; tái dùng thành phần native thích hợp, không biến trình JSON Schema thành toàn bộ validator. **Kiểm:** cùng oracle của ba codec S69 trên fixture viết tay và payload chéo, gồm lỗi miền, ref, constraint lạ và ca schema nhận nhưng kiểm portable từ chối đúng đường dẫn; schema không phải input bắt buộc của chương trình.
- [ ] **S71-T04 · Cung cấp chương trình native standalone — F.** Giao diện nhận IR, định danh bản ghi và payload theo hợp đồng; chẩn đoán phân biệt đầu vào hợp lệ, IR không hợp lệ/không hỗ trợ, payload sai và không thể hoàn tất (chẳng hạn tệp vắng). **Kiểm:** kết quả máy đọc được theo loại lỗi, version/identity liên quan, đường dẫn, miền mong đợi và trạng thái thoát có nghĩa; text không bắt buộc giống SDK, không in toàn payload/bí mật và đầu vào thiếu không cho xác nhận hợp lệ.
- [ ] **S71-T05 · Kiểm chạy độc lập từ đầu ra bàn giao — F.** Cấp chương trình/binary và tài liệu cho một môi trường đích đã chọn, không checkout tác giả, interpreter Python, gói domain, SDK project hay dịch vụ kiểm ẩn. **Kiểm:** chạy ca dương và ca lỗi bằng chính đầu ra phân phối thử; nhánh lỗi không cần công cụ build hoặc cài runtime ngoài phạm vi đã nêu, ghi rõ môi trường đã thử chứ không suy mọi nền tảng.
- [ ] **S71-T06 · Đưa ma trận lớp kiểm vào lane hiện hành — F.** Dùng cùng input/expected độc lập từ hợp đồng, kết quả tách theo schema/CLI/SDK/host; đồng bộ tài liệu sử dụng với thông điệp subset và standalone. **Kiểm:** thiếu IR/binary hoặc không chạy được được ghi không đánh giá được; ca schema pass/portable fail được giữ, ca đúng wire nhưng thiếu quyền không bị gán nhầm thành lỗi wire. Không thay lane Python/SQLite bằng lane portable.

## Quyết định, rủi ro và điều kiện qua sprint

Chốt dialect, cách thể hiện phần không chứng minh được, nền tảng bàn giao thử của CLI và mã thoát/phân loại trước khi nối lane. Rủi ro là độ phủ schema phụ thuộc trình đọc, validator âm thầm dùng dữ liệu/tên target mặc định, hay binary phát sinh phụ thuộc Python lúc lỗi. Chuyển harness hiện hành từ các ad hoc script/schema đối chiếu lát cắt (nếu đang dùng) sang đầu ra sinh và CLI thật; giữ binary/gói/payload lịch sử S63–S66 không đổi và không sửa vector cũ để dùng schema mới. Phạm vi hỗ trợ platform và kênh phân phối chốt sau ở S75, không làm điều kiện vòng ngược ở S71.

Qua sprint khi cả schema subset lẫn CLI được chạy trên đầu ra thật, có ca nhận/ca từ chối phân biệt nguyên nhân và ít nhất một khoảng trống schema được chứng minh bằng ca CLI từ chối; tất cả constraint portable được ánh xạ và kiểm đầy đủ, còn quyền và dữ liệu sống không do validator quyết định. Không qua nếu chỉ có schema đúng cú pháp, CLI đòi Python hoặc báo hợp lệ khi không đánh giá được. [S72](sprint-72.md) tái dùng phân loại chẩn đoán và [S76](sprint-76.md) tích hợp CLI standalone vào ma trận Python-free; S73 có thể dùng kiểm portable để xác nhận hợp đồng nguồn/đích mà không cần host để parse.
