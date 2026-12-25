# Tiến hóa mô hình, tương thích và migration

[Định hướng 1.0.0](index.md) · [Hợp đồng IR](semantic-model-and-ir.md) · [Consumer bản địa](native-consumption.md) · [Nghiệm thu](conformance-and-release.md)

Một năm sau khi triển khai ứng dụng, đội kho muốn thêm tồn kho an toàn. Dữ liệu năm trước chưa có trường đó; desktop có thể chạy phiên bản cũ trong khi dịch vụ nhập liệu đã nâng cấp. Câu hỏi “có tương thích không?” thiếu ba thông tin: **thành phần nào thay đổi, ai đọc dữ liệu của ai, và điều gì phải được bảo toàn**.

## 1. Những phiên bản có thể thay đổi độc lập

| Trục | Ví dụ thay đổi | Không được tự suy ra |
|---|---|---|
| Framework Python | Nâng package để sửa compiler | Mọi definition phải đổi version |
| Definition | `Product@1.0.0` thành `Product@1.1.0` | IR format cũng lên `1.1.0` |
| Định dạng IR | Bổ sung cách mô tả constraint | Mọi SDK đang cài đều hiểu quy tắc mới |
| SDK | Nâng bộ đọc TypeScript | Mô hình nghiệp vụ hay dữ liệu vật lý đã thay đổi |
| Generator và mã sinh | Đổi quy tắc đặt tên Rust | Payload cũ nhất thiết không đọc được |
| Dữ liệu và schema vật lý | Đổi tên cột trong database | Identity hoặc tên công khai của field phải đổi |
| Binding và codec | Đổi cột nguồn, unit, scale hoặc cách mã hóa | Cùng kiểu Python thì giá trị vẫn mang cùng nghĩa |
| Instance và execution | Bản ghi đổi revision hoặc có yêu cầu đang chờ duyệt | Có thể lấy revision mới nhất để tiếp tục yêu cầu cũ |

Giữ riêng danh tính nội dung artifact và provenance. Hai file có digest khác nhau chưa nói được sự khác biệt đó có phá hợp đồng nghiệp vụ hay không. Ngược lại, không dùng một diff cấu trúc sạch để xác nhận bytes của một handler đúng với bản được duyệt.

Tài liệu nền: [schema evolution](../official/design/schema-evolution.md), [consumer qua phiên bản](../dev/consumer-compatibility.md) và [giải quyết revision đã ghim](../dev/revision-resolution.md). Những bằng chứng cục bộ hiện có không thay cho đối chứng wire Rust/TypeScript.

## 2. Chính sách tương thích có chiều

**Mục tiêu mặc định cho cùng major:** bên đọc mới phải nhận và hiểu đúng dữ liệu hợp lệ do bên cũ trong phạm vi hỗ trợ tạo ra. Cần công bố phạm vi phiên bản áp dụng cho từng bề mặt. Quy tắc này không miễn kiểm tra version, không tự cấp phép chuyển revision và không hứa bên cũ hiểu mọi dữ liệu mới.

| Câu hỏi | Phép thử phù hợp |
|---|---|
| Bản mới đọc dữ liệu cũ được không? | Giữ nguyên payload lịch sử và metadata nguồn, đọc bằng consumer mới, kiểm nghĩa của từng trường |
| Bản cũ đọc dữ liệu mới được không? | Chạy consumer cũ chưa sửa trên dữ liệu mới, kể cả trường hợp có sử dụng tính năng mới |
| Mã ứng dụng còn build được không? | Biên dịch lại chính mã gọi cũ với gói domain mới, không chỉ biên dịch thư viện sinh ra |
| Bản ghi còn giữ nghĩa sau khi đọc và ghi lại không? | So giá trị, unit, trạng thái missing/null và đích ref sau round-trip |
| Nghiệp vụ còn tương đương không? | Thử bằng kịch bản nghiệp vụ và host có thẩm quyền, không chỉ so IR |

Một consumer mới có thể giữ bộ giải mã cho `1.0.0` hoặc dùng ánh xạ tương thích đã công bố. Trong cả hai trường hợp phải nhận diện nguồn là `1.0.0`. Không sửa nhãn của một ref cũ thành `1.1.0` chỉ vì hai phiên bản có chung major. Chọn decoder để đọc dữ liệu lịch sử khác với chọn handler để thực thi giao dịch.

Tương thích dữ liệu không làm mất điều kiện ổn định API 1.x. Nếu mã gọi bị hỏng dù dữ liệu còn đọc được, phải báo riêng và đánh giá theo chính sách public API của SDK hay generator tương ứng.

## 3. Semantic diff cần giải thích điều gì?

Bắt đầu từ hai mô hình hợp lệ và xác định đúng phiên bản định dạng của từng bên. So sánh theo identity, owner, kind và đường dẫn khai báo. Không dùng thứ tự dòng JSON, tên file hay tên class Python thay cho danh tính nghiệp vụ.

| Thay đổi | Bản mới đọc dữ liệu cũ | Tác động khác cần nêu |
|---|---|---|
| Thêm trường optional, không thêm điều kiện bắt buộc khác | Được nếu giữ đúng trạng thái vắng | Reader cũ có thể từ chối khóa lạ; Rust code khởi tạo struct đủ trường có thể phải đổi |
| Thêm trường bắt buộc không có nguồn giá trị | Không với bản ghi thiếu trường | Cần migration hoặc duy trì decoder theo version; không gán `0` tùy tiện |
| Đổi nullable thành không nullable | Không với bản ghi có `null` | Dữ liệu không chứa `null` trong bộ mẫu nhỏ chưa chứng minh hợp đồng cũ cấm nó |
| Cho phép thêm `null` | Dữ liệu cũ vẫn nằm trong miền mới | Reader cũ có thể hỏng; API mới cần biểu diễn trạng thái mới |
| Thu hẹp miền số hay giảm precision | Có thể mất giá trị hợp lệ trước đây | Đưa ra giá trị phản ví dụ; không làm tròn để vượt kiểm tra |
| Đổi unit hoặc scale | Chưa đủ cơ sở dù chuỗi vẫn parse được | Phải xác nhận ý nghĩa và quy tắc chuyển đổi |
| Đổi tên hoặc loại bỏ field | Không giả định ánh xạ tự động | Báo mất tên công khai, nơi dùng và nhu cầu migration |
| Đổi đích Link hoặc từ nhiều thành một | Không bảo đảm | Không chọn phần tử đầu tiên hay thay đích chỉ vì khóa trùng |
| Đổi exports, interface, composition | Payload cũ có thể còn đúng hình dạng | Kiểm lại visibility, member set, truy vấn và kiểu sinh ra |
| Đổi tham số Action, dependency, quyền hoặc approval | Không thể kết luận bằng dữ liệu entity | Liệt kê lời gọi và hợp đồng liên quan; đánh giá host và nghiệp vụ riêng |
| Chỉ đổi thân handler hoặc mapping bên ngoài IR | Có thể không thấy khác biệt trong IR | Không được tuyên bố nghiệp vụ hoặc deployment tương đương |

Với thay đổi quan sát được, báo cáo cần nêu nguồn và đích, đường dẫn, giá trị trước/sau, chiều bị ảnh hưởng, lý do, consumer đã biết, yêu cầu migration và điểm chưa xác định. Nếu một dependency đổi, lần theo các definition phụ thuộc bắc cầu. Không kết luận “không có consumer bị ảnh hưởng” khi chỉ có đồ thị ontology, chưa có danh mục ứng dụng ngoài đồ thị.

### Từ báo cáo đến quyết định CI

Phát hiện khác biệt và phán xét chính sách là hai việc. Diff giữa hai major có thể tìm đúng một breaking change đã dự kiến. CI cần biết thay đổi đó có vi phạm chính sách phát hành đang áp dụng không, thay vì coi mọi khác biệt đều là lỗi. Thiếu một trong hai IR, format chưa hiểu hoặc thiếu dependency cần báo không đánh giá được; không cho kết quả tương thích mặc định.

## 4. Ba phiên bản minh họa của Replenishment

Các số bên dưới là **version của definition minh họa**, không phải lịch phát hành package Codology. [Mô hình hiện tại](../../examples/replenishment/model.py) có `Product@1.0.0`; hai thay đổi tiếp theo là kịch bản đề xuất để kiểm chứng, không phải bản đã triển khai.

### A. `Product@1.0.0` — lưu đường cơ sở

Giữ IR, mã gọi, gói SDK, mẫu dữ liệu hợp lệ/lỗi, liên kết tới kho và nhà cung cấp cùng phiên bản công cụ đã dùng. Ví dụ một sản phẩm có `on_hand = 3`, `reserved_stock = 1`, `target_stock = 10`. Theo cách tính lấy tồn khả dụng, lượng còn dùng được là 2 và mức thiếu là 8. Đây là kết quả của quy tắc nghiệp vụ được chọn, không phải hệ quả mà một codec suy ra từ ba field.

### B. `Product@1.1.0` — thêm `safety_stock` tùy chọn

Giả sử trường mới không nullable và không làm thay đổi nghĩa của `target_stock`. Consumer mới cần đọc được mẫu A, nhận ra `safety_stock` vắng và không bịa giá trị 0. Thử riêng B có trường mới bằng 0, có giá trị dương và có `null`; trường hợp cuối bị từ chối theo giả định này.

Chạy reader A trên cả hai mẫu B có và không có trường mới. Nếu reader A từ chối version lạ trước khi đọc payload thì ghi đúng nguyên nhân đó; không diễn giải thành lỗi field. Nếu một reader được phép bỏ qua trường lạ khi xem dữ liệu, vẫn phải kiểm nguy cơ mất trường khi ghi lại. Không biến “hiển thị được” thành “chỉnh sửa an toàn”.

### C. `Product@2.0.0` — thay `target_stock` bằng `reorder_target`

Diff cần nêu rõ trường cũ biến mất và trường mới xuất hiện. Hai tên giống nghĩa không chứng minh chúng tương đương: một bên có thể là mức tồn mong muốn, bên kia là ngưỡng kích hoạt đặt hàng. Nếu chủ domain xác nhận chỉ đổi tên thì dùng ánh xạ bảo toàn giá trị. Nếu ý nghĩa đổi, yêu cầu quy tắc mới và ca đối chứng cho cả hai phía ngưỡng.

Kiểm thêm Function và Action từng dùng `target_stock`. Cạnh phụ thuộc có thể chỉ ra nơi cần xem xét, nhưng việc truy cập một field bên trong mã Python tùy ý không nhất thiết hiện diện trong IR. Không tự viết lại handler dựa trên kết quả diff.

## 5. Khung migration bản địa

Mục tiêu là sinh **hai khung chuyển đổi**, một cho Rust và một cho TypeScript, dựa trên cùng cặp hợp đồng. Đây không phải một mẫu JSON chung thay cho mã bản địa, cũng không phải một công cụ tự thay đổi database.

1. Ghi rõ definition nguồn và đích, kiểu nguồn/đích cùng các phụ thuộc đã ghim. Không mặc định `latest` khi chạy lại một chuyển đổi cũ.
2. Phân biệt phần có thể sao chép với phần cần con người quyết định: đổi tên, tách/gộp, đơn vị, nguồn giá trị mới, đích ref và phần bị loại bỏ.
3. Khi chưa có quy tắc cho một trường bắt buộc, không tạo kết quả trông như đã chuyển thành công. Không sinh mặc định rỗng, `null` hoặc số 0 để lấp chỗ trống.
4. Để developer hoàn tất ánh xạ và xử lý lỗi trong phần mã do ứng dụng sở hữu. Sinh lại không được xóa quyết định đã viết tay.
5. Kiểm dữ liệu bằng hợp đồng nguồn trước khi chuyển, hợp đồng đích sau khi chuyển, rồi kiểm thêm bất biến nghiệp vụ. Cùng một mẫu phải cho kết quả tương đương trên cả hai implementation.

Ví dụ sau khi xác nhận chỉ đổi tên, đầu vào có `target_stock = 10` phải cho `reorder_target = 10`, các ref vẫn chỉ đúng kho và nhà cung cấp, trạng thái vắng của `safety_stock` vẫn vắng. Một ref sai loại phải bị từ chối, không được “sửa” trong lúc đổi tên.

## 6. Điều thuộc host và vận hành

[Migrations schema](../dev/schema-migration.md) và [representation](../dev/representation-migration.md) xử lý vấn đề vật lý khác với chuyển đổi dữ liệu ở consumer. Việc nâng một typed DTO không đồng nghĩa đã nâng bảng, cập nhật binding, chuyển ledger hay xử lý xong yêu cầu đang chờ duyệt. Host vẫn sở hữu backup, thử nâng cấp, rollback, thời điểm rollout và quyết định cho phép ghi.

Một execution đang chờ phải tiếp tục theo revision đã ghim và quy tắc quyền hiện hành; không thay handler bằng bản mới vì dữ liệu đọc được. Lịch sử cần giữ đủ bằng chứng để phân biệt dữ liệu chưa chuyển, dữ liệu đã chuyển và trường hợp không thể đảo ngược. Không tuyên bố rollback dữ liệu chỉ vì cài lại được package cũ.

## 7. Điểm phải chốt trước khi ổn định 1.x

Cần công bố phạm vi reader cũ được giữ lại, chính sách đối với field lạ khi đọc và ghi, compatibility của API mã sinh, tiêu chí cho thay đổi chỉ tác động metadata, quy ước chẩn đoán và cách quản lý khung migration đã chỉnh sửa. [Bộ nghiệm thu](conformance-and-release.md) phải có ca thể hiện khác biệt giữa từng trục, không chỉ so hai file JSON.
