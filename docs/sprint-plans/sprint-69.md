# Sprint 69 — Hợp đồng wire chính xác và sự có mặt của field

**Trạng thái: HOÀN TẤT 7/7.** [Kế hoạch tổng](../PLAN.md) · [Roadmap 1.0](../next-roadmap/index.md) · [Kiểu và validation](../next-roadmap/types-and-validation.md) · [Nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu và phạm vi

Cùng một payload do Python, Rust hay TypeScript đọc và ghi phải giữ được giá trị, đơn vị, độ phân giải, danh tính ref và trạng thái field. Ví dụ trình duyệt không làm tròn `9007199254740993`, và form không biến chi phí chưa nhập thành giá trị `null`.

- **Đầu vào:** [S61](sprint-61.md) cho danh mục kiểu và oracle; [S63](sprint-63.md)–[S66](sprint-66.md) cho wire seed/lịch sử; [S67](sprint-67.md)–[S68](sprint-68.md) cho descriptor IR và hợp đồng hành vi, gồm literal có kiểu. Ghim phiên bản mô hình, IR và wire riêng.
- **Đầu ra:** đặc tả portable và vector dùng chung; codec kiểm và encode/decode chính xác ở ba ngôn ngữ, dùng được không cần chờ gói domain đầy đủ. Cấu trúc (enum, value, ref, collection) có quy tắc wire ở sprint này; S70 sinh API kiểu và codec domain dựa trên đó.
- **Không tuyên bố:** JSON Schema kiểm được hết, mọi thư viện chuẩn có cùng miền, payload hợp lệ chứng minh ref tồn tại/có quyền, hoặc codec tự quyết định semantics của PATCH.

## Đối chứng public của bộ đọc/ghi

Mỗi hàng gắn metadata IR với kiểm portable và fixture dùng chung của **Python, Rust, TypeScript**; một ca dương có giá trị kỳ vọng độc lập, ca âm khác tối thiểu một điểm. So giá trị logic, loại/vị trí lỗi và output ghi lại; đối chiếu byte canonical chỉ khi đặc tả quy định dạng chuẩn.

| Hợp đồng mà codec phải thực thi | Nhận và giữ đúng | Từ chối hoặc phân biệt |
| --- | --- | --- |
| String, Boolean | Chuỗi rỗng/khoảng trắng có nghĩa nếu được phép; `false` là một giá trị | Không ép kiểu số/boolean sang chuỗi; từ chối `0`, `1`, `"false"` như boolean. |
| Int64 dưới dạng chuỗi thập phân | `0`, giá trị quá ngưỡng an toàn JS `9007199254740993`, hai biên `-9223372036854775808`, `9223372036854775807` | Vượt mỗi biên một đơn vị, JSON number và chuỗi không đúng grammar; không dùng JS `number` rồi mới đổi sang số nguyên chính xác. |
| Decimal, Money và unit | Số rất nhỏ `0.0000123456789` trong miền đã công bố; bảo toàn precision/scale có nghĩa, currency và đơn vị nhỏ nhất | Vượt precision/scale không làm tròn; phân biệt `12.5`/`12.50` theo quy tắc scale và cùng số khác currency/đơn vị; từ chối tổ hợp ngoài hợp đồng, không đoán theo locale. |
| Date, Instant, Duration | Ngày giữ nguyên lịch, instant gần mốc đổi ngày được chuẩn UTC theo hợp đồng, phần giây đúng độ phân giải, duration đúng đơn vị | Không đổi ngày theo múi giờ; từ chối instant không có múi giờ hoặc dữ liệu ngoài độ phân giải quy định; phân biệt giây/mili giây, độ dài/thời điểm. |
| Trạng thái field | Với fixture `{}`, `{"cost":null}`, `{"cost":"12.50"}`: required/non-null chỉ nhận giá trị; required/nullable nhận null/giá trị; optional/non-null nhận thiếu/giá trị; optional/nullable nhận cả ba | Đọc–ghi không đổi thiếu ↔ null hay bỏ `0`, `false`, chuỗi rỗng; `undefined` không thành trạng thái JSON thứ tư. |
| Enum, value lồng | Enum đúng tập/quy tắc version; value giữ cấu trúc, presence và constraint bên trong | Enum đóng từ chối phần tử lạ; nếu có enum mở trong profile thì giữ quy tắc và không đổi sang mục đầu; lỗi value bên trong được báo đúng đường dẫn dù object ngoài hợp lệ. |
| Ref và cardinality | Warehouse đúng identity/version/kiểu khóa; Link theo cardinality và presence đã khai báo | Supplier cùng khóa không phải Warehouse; thiếu Link bắt buộc, sai dạng khóa/đích/version, tập đích sai cardinality bị từ chối; không tự retarget lên bản mới. |
| Collection và field lạ | Giữ kiểu phần tử, thứ tự, trùng lặp theo hợp đồng; đọc và ghi field không biết theo policy đã chốt | Sai kiểu phần tử, đổi thứ tự có nghĩa hoặc làm rơi phần tử/trường chưa biết không được báo round-trip an toàn. |

## Công việc theo thứ tự

`[ ]` chờ · `[~]` đang làm · `[x]` xong. **L** = kiểm tập trung, không tự commit. **F** = review bằng chứng độc lập PASS trên đúng ứng viên bất biến, sau đó operator riêng checkpoint ứng viên đó nếu được cấp quyền rõ ràng. Mặc định hai lượt đánh giá; Main chỉ cấp lượt ba theo chính sách trước khi làm lượt đó nếu có tiến triển, phần sửa/kiểm hữu hạn và không đổi tiêu chí/phạm vi/quyền. Hết lượt không PASS: `[~]`, `blocked: owner_decision_required`; chỉ owner đổi tiêu chí, ghi cũ/mới và lý do. Kế hoạch không cấp quyền thực thi, Git hay phát hành.

- [x] **S69-T01 · Chốt biểu diễn số, đơn vị và thời gian — F.** Chọn grammar chuỗi Int64/Decimal (dấu, số 0 đầu, `-0`), miền precision/scale chung, dạng Money/currency/unit, chuẩn UTC/offset và độ phân giải instant/duration. **Kiểm:** xuất được vector sát biên cho từng quy tắc; ba target có cách biểu diễn bảo toàn miền công bố hoặc phải ra quyết định trước khi chọn codec, không cắt dữ liệu theo thư viện đầu tiên.
- [x] **S69-T02 · Chốt wire cấu trúc và chiến lược version — F.** Đặc tả bốn tổ hợp presence, enum mở/đóng được hỗ trợ, value lồng, kiểu/phạm vi ref và khóa, collection, field lạ khi đọc và ghi. **Kiểm:** ma trận đầy đủ từ bảng và ca ref đúng hình dạng nhưng sai kind/version; tách ref wire khỏi `VersionedRef` trong process và ghi rõ chính sách đọc seed cũ. Không tự gán default/zero cho missing.
- [x] **S69-T03 · Kiểm descriptor portable ở biên IR — F.** Đồng bộ chiếu/đọc metadata kiểu và constraint đã chốt, kể cả literal có kiểu đã mô tả ở S68; khai báo public không biểu diễn được báo lỗi. **Kiểm:** bộ đọc phân biệt IR thiếu unit/scale/constraint bắt buộc với payload sai giá trị trên IR hợp lệ; không chuyển sang string/any hay bỏ qua constraint bắt buộc.
- [x] **S69-T04 · Hoàn thiện codec Python — F.** Thực thi hợp đồng portable đọc/ghi, phân biệt khóa vắng với giá trị `None`. **Kiểm:** toàn bộ bảng, gồm kiểm miền dù `int` có thể chứa số tràn, ca Decimal không làm tròn và encode/redecode giữ presence; chẩn đoán có đường dẫn và miền mong đợi, không lộ toàn payload.
- [x] **S69-T05 · Hoàn thiện codec Rust — F.** Thực thi cùng hợp đồng bằng biểu diễn native chính xác có thể tách missing/null/value. **Kiểm:** toàn bộ bảng, gồm encode lại fixture optional-nullable và hai biên Int64; không dùng ép kiểu quay vòng hay serialization mặc định làm mất nghĩa.
- [x] **S69-T06 · Hoàn thiện codec TypeScript — F.** Parse từ dữ liệu chưa biết kiểu, giữ miền Int64/Decimal và độ phân giải đã chốt; kiểm own-property/presence khi đọc và trả dạng JSON wire khi ghi. **Kiểm:** toàn bộ bảng, nhất là số quá ngưỡng JS, UTC chính xác, JSON output không chứa trực tiếp `bigint`/`undefined` và không dùng ép kiểu thay validation.
- [x] **S69-T07 · Đối chiếu codec và chuyển vector hiện hành — F.** Cho tất cả reader đọc fixture viết tay; chạy mẫu đối chiếu qua cả ba writer lẫn reader trên các giá trị phân biệt chính (không chỉ tự round-trip). **Kiểm:** quyết định, đường dẫn, giá trị và output đều đúng oracle, kể cả lỗi không hiểu constraint; tách vector wire đầy đủ khỏi seed lát cắt và không sửa bằng chứng lịch sử. Ma trận tích hợp đầy đủ sáu chiều thuộc S76.

## Quyết định, rủi ro và điều kiện qua sprint

Chốt miền và version trước khi ổn định codec; rủi ro chính là thư viện native âm thầm thu hẹp miền precision/độ phân giải, coi missing là null hoặc đọc được field lạ rồi làm mất khi ghi. Giữ đầu ra seed/A sớm và kết quả S66 theo đúng phiên bản; khi lane phát triển chuyển sang wire mới, giữ lane lịch sử riêng và ghi rõ khả năng đọc đúng version hoặc lý do từ chối; không đổi nhãn payload/ref để đi qua kiểm tra. Nếu hướng dẫn dùng codec thay đổi, cập nhật tài liệu và changelog tương ứng tại cùng boundary.

Qua sprint khi cả ba codec áp dụng cùng vector dương/âm với kết quả và output có thể giải thích, và không xuất bản ghi trông hợp lệ sau ép/làm tròn/đổi đơn vị hoặc mất trạng thái. IR hợp lệ, dữ liệu wire hợp lệ, và quyết định host về sự tồn tại, quyền, tenant, freshness là ba kết quả riêng. [S70](sprint-70.md) dùng codec làm nền API sinh mã; [S71](sprint-71.md) dùng vector này để phân chia phần JSON Schema và validation portable đầy đủ; [S72](sprint-72.md) dùng quy tắc dạng wire, presence và unit để báo tác động thay đổi.
