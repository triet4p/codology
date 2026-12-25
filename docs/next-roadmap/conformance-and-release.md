# Replenishment và điều kiện nghiệm thu 1.0.0

[Định hướng 1.0.0](index.md) · [IR](semantic-model-and-ir.md) · [Kiểu và validation](types-and-validation.md) · [Native SDK](native-consumption.md) · [Tương thích](evolution-and-migration.md)

**Đây là thiết kế phép thử, không phải báo cáo đã chạy.** Các kết quả trong bảng là điều phải quan sát được trước khi công bố khả năng tương ứng. Đối chứng backend hiện tại và đối chứng đa ngôn ngữ trả lời hai câu hỏi khác nhau.

## 1. Một bài toán, ba giả thuyết kiểm chứng cùng nhau

Đội kho cần biết sản phẩm nào thiếu hàng, kho nào nhận hàng, nhà cung cấp nào liên quan và hợp đồng tạo đơn yêu cầu gì. Một dịch vụ Python quản lý khai báo và thực thi có quyền. Một ứng dụng Rust nhận dữ liệu tồn kho. Một giao diện TypeScript hiển thị quan hệ và kiểm tra dữ liệu nhập. Cả ba dùng cùng nguồn mô hình.

| Giả thuyết | Thử bằng cách nào? | Điều có thể bác bỏ giả thuyết |
|---|---|---|
| IR giữ đủ ngữ nghĩa | Đối chiếu từng cấu trúc công khai từ khai báo tới IR và hai bộ đọc | Cả hai SDK cùng đọc được JSON nhưng cùng bỏ mất `required`, owner hoặc một cạnh gọi con |
| Consumer bản địa thực sự hữu dụng | Build và chạy hai consumer từ gói được cấp, không có Python | Cần sửa mã sinh bằng tay, khai báo lại model hoặc gọi Python để giải mã |
| Hợp đồng đủ bền khi dữ liệu thay đổi | Giữ bản cũ và chạy lại qua thay đổi tương thích lẫn breaking | Diff báo an toàn nhưng reader mới mất dữ liệu cũ hoặc chuyển sai đích ref |

Không chờ xây xong mọi generator mới kiểm thử tiến hóa. Ngay ở lát cắt đầu tiên có `Product`, một trường số lượng và một quan hệ, cần thử xuất, đọc trên hai ngôn ngữ và thay đổi trường. Sau đó mở rộng tới toàn bộ hợp đồng công khai. Lát cắt đầu tiên không phải tiêu chuẩn hoàn tất 1.0.

## 2. Mốc đối chiếu trong repository

- [Hướng dẫn Replenishment](../dev/replenishment-quickstart.md) cho biết cách thử luồng Python hiện tại và phân biệt quyết định, xem trước, đặt hàng và replay.
- [Khai báo](../../examples/replenishment/model.py) có `Warehouse`, `Supplier`, `SupplyHead`, `SupplyHeads`, `Product`, `PurchaseOrder` và các Function. Dùng chúng để kiểm tra cả kiểu cụ thể, interface và thành viên composition.
- [Đề xuất bổ sung](../../examples/replenishment/decision.py) minh họa nhánh chỉ tính đề xuất. [Luồng đặt hàng](../../examples/replenishment/runtime.py) đọc lại dữ liệu đầu vào trước khi đặt; không dùng kết quả quyết định cũ như bảo đảm dữ liệu hiện tại.
- [Action đặt hàng](../../examples/replenishment/action.py) minh họa Action con, điều kiện ghi và effect. [Engine](../../src/codology/actions/engine.py) và [host](../../src/codology/host/invoke.py) là nơi đối chiếu phân quyền, replay và kết quả.

Replenishment là hành trình chính, không phải lý do bỏ qua cấu trúc mà domain này chưa sử dụng. Với approval, money, value lồng hoặc biểu thức ít gặp, bổ sung các khai báo kiểm chứng nhỏ theo cùng quy trình. Không bóp méo mô hình hàng tồn chỉ để chứa mọi kiểu.

## 3. Dữ liệu và kết quả chuẩn

Mỗi ca cần chỉ ra: phiên bản mô hình, phiên bản wire, tài liệu hoặc payload đầu vào, kết quả mong đợi, giá trị cần bảo toàn, lớp chịu trách nhiệm và trường hợp không áp dụng. Với ca lỗi, nêu lý do và vị trí có nghĩa. Không bắt các ngôn ngữ trả thông báo text giống từng ký tự.

Kết quả mong đợi phải có căn cứ độc lập từ hợp đồng và phép tính đã kiểm tra. Không chỉ lấy output Python làm đáp án rồi so hai SDK với nó: một lỗi trong compiler có thể lan sang cả ba. Giữ các ca âm chỉ khác ca dương ở một thuộc tính để phân biệt đúng nguyên nhân từ chối.

| Nhóm dữ liệu | Ca cần có | Kết quả cần quan sát |
|---|---|---|
| Hình dạng IR | Đích không có, sai kind, version chưa hỗ trợ, membership bị đổi | Từ chối tài liệu không hợp lệ; nhận ra khác biệt trong tập thành viên hợp lệ |
| Trạng thái field | Cả bốn tổ hợp required/nullable với thiếu, `null`, giá trị | Quyết định đúng [ma trận có mặt](types-and-validation.md); round-trip không biến missing thành null |
| Số lượng | `0`, `9007199254740993`, hai biên Int64 và giá trị vượt mỗi biên một đơn vị | Bảo toàn giá trị trong miền; từ chối tràn, không làm tròn |
| Decimal và Money | Số rất nhỏ, vượt scale, khác currency | Giữ giá trị chính xác hoặc từ chối theo hợp đồng; không đổi đơn vị ngầm |
| Thời gian | Instant sát mốc đổi ngày UTC, thiếu múi giờ và độ phân giải cao | Không dùng múi giờ máy hoặc tự làm mất phần giây |
| Quan hệ | Kho đúng kiểu, thiếu kho bắt buộc, thay bằng supplier cùng khóa | Chỉ nhận hình dạng và kiểu đúng; chưa kết luận kho có thật |
| Hành vi | Đổi permission, toán tử approval, Action con và effect | Hai bộ đọc nhìn thấy đúng thay đổi; không chạy handler hay cấp quyền |
| Tiến hóa | Payload lịch sử, trường mới vắng, bằng 0 và `null`, đổi tên bắt buộc | Phân biệt tương thích dữ liệu, lỗi source và thay đổi cần migration |

Đối với constraint chỉ biểu diễn được một phần bằng JSON Schema, ghi rõ phần nào schema kiểm được và ca nào cần standalone validator. Ví dụ, nhận một chuỗi theo pattern chưa đủ để kết luận nó nằm trong miền Int64. Không ghi “đạt” cho lớp chưa thực hiện phép kiểm đó.

## 4. Hành trình kiểm chứng xuyên suốt

### 4.1. Tạo đầu ra từ nguồn chuẩn

1. Ghim khai báo, công cụ, tùy chọn và các dependency cần thiết. Chạy Load/Link; ca sai export phải dừng trước khi phát hành đầu ra.
2. Xuất IR, kiểm sự đầy đủ theo [sổ đối chiếu cấu trúc](semantic-model-and-ir.md). Đặt cạnh nhau kỳ vọng từ khai báo, nội dung IR và kết quả tra cứu của hai SDK.
3. Xuất lại từ môi trường build khác đường dẫn nhưng cùng đầu vào đã ghim. So sánh IR chuẩn và đầu ra sinh mã theo điều kiện xác định đã công bố. Không đòi mọi archive có timestamp khác nhau giống byte.
4. Kiểm tra consumer không cần import Python class, đọc code handler hoặc lấy thông tin từ database để hiểu tài liệu. Dữ liệu phân phối không mang credential hay grant của host.

### 4.2. Dùng kiểu tĩnh và đọc metadata động

- **Rust:** build một consumer xử lý danh sách sản phẩm bằng kiểu sinh ra. Đọc số lượng từ JSON, giữ đúng `warehouse` và `supplier`, tính tồn khả dụng cho mục đích hiển thị rồi encode trở lại. Một ref sai loại phải bị từ chối trước bước tính.
- **TypeScript:** build một consumer hiển thị tên field và các Link lấy từ IR, đồng thời kiểm payload bằng codec. Thử dữ liệu vượt miền an toàn của JavaScript `number` và chứng minh kết quả viết ra không mất chữ số.
- **Cả hai:** truy vấn cùng definition theo identity/version. Không trả về phiên bản khác khi yêu cầu version vắng. Đổi metadata trong mô hình hợp lệ để chứng minh phần hiển thị không phải danh sách hardcode.
- **CLI độc lập:** kiểm cùng dữ liệu khi không có Python hay dự án cài SDK. Bắt ít nhất một lỗi ràng buộc ngoài phần JSON Schema đã kiểm được. Phân biệt tài liệu IR không hỗ trợ với dữ liệu sai.

Tách môi trường tạo gói dùng Python khỏi môi trường build và chạy consumer. Không để consumer tìm được source checkout, interpreter qua build hook hay dịch vụ Python từ xa. Kiểm cả khi khởi động và khi xử lý dữ liệu lỗi, vì dependency ẩn có thể chỉ kích hoạt ở nhánh dự phòng. Một build thành công trên máy đã cài sẵn mọi công cụ không chứng minh điều này.

### 4.3. Trao đổi chéo, không chỉ tự đọc lại

Dùng các codec để ghi và đọc qua những cặp ngôn ngữ khác nhau. Với ba ngôn ngữ, cần xét Python → Rust, Python → TypeScript, Rust → Python, Rust → TypeScript, TypeScript → Python và TypeScript → Rust. Bộ đọc động cũng cần kiểm được cùng metadata phát hành.

So giá trị logic sau mỗi bước, không chỉ byte JSON. Kiểm riêng dạng chuẩn khi hợp đồng quy định byte xác định. Một bên có thể đọc đúng nhưng ghi sai, nên không thay phép thử hai chiều bằng một lần parse. Đưa cả dữ liệu do người viết fixture tạo vào tất cả bộ đọc để tránh writer hợp lệ che mất lỗi reader.

### 4.4. Thay đổi mô hình trên cùng consumer

1. Giữ gói domain và payload A gốc. Không tái sinh bản A bằng generator mới rồi gọi đó là consumer lịch sử.
2. Thêm `safety_stock` tùy chọn như [kịch bản B](evolution-and-migration.md). Kiểm reader B đọc A; chạy riêng reader A trên B. Build lại mã nguồn consumer A với kiểu B để đo tác động lên mã.
3. Thay `target_stock` bằng `reorder_target` như kịch bản C. Kiểm diff phát hiện mất tên cũ và dependency chịu tác động. Thử áp dụng thay đổi phá vỡ dưới cùng major để chứng minh CI chặn đúng lý do.
4. Sinh khung migration cho Rust và TypeScript. Sau khi có quyết định nghiệp vụ về ánh xạ, kiểm kết quả hai implementation trên cùng dữ liệu, gồm lỗi thiếu giá trị nguồn. Không chấp nhận một khung trống như bằng chứng chuyển đổi thành công.
5. Xác nhận thay đổi definition không tự nâng ref, retarget quan hệ hay thay revision đang ghim cho tác vụ chờ.

### 4.5. Bảo vệ nhánh Python/SQLite

Để compiler trở thành một trụ cột mới mà không làm suy yếu runtime, kiểm riêng đường thực thi Python:

- Đọc theo đúng grant và phạm vi. Có metadata không mở thêm dữ liệu; thiếu quyền phải từ chối.
- Tính đề xuất và preview không tạo đơn, không chiếm request key của lần thực thi thật.
- Với luồng đặt hàng tổ hợp, thay đổi số lượng hoặc quan hệ làm đề xuất không còn đúng phải bị phát hiện trước commit. Kiểm bằng quan sát dữ liệu lưu, không chỉ dựa vào reply.
- Khi commit thành công, kiểm đơn, ledger và outbox trong phạm vi hành động có khai báo effect. Ý định gửi không phải biên nhận giao hàng bên ngoài.
- Cùng request key trong cùng scope và cùng ý định trả kết quả đã lưu, không tạo đơn thứ hai. Dùng lại key với ý định khác phải bị từ chối. Không bỏ qua kiểm tra quyền vì là replay.
- Với profile có approval, kiểm phân biệt đang chờ với đã commit, giữ pin khi tiếp tục và kiểm lại quyền. Xét riêng quyền gọi và quyền nhìn kết quả sau khi thực thi.

Các phép thử này không yêu cầu Rust hoặc TypeScript tái tạo một engine Python. Không lấy kết quả của SQLite suy ra parity hay cam kết hỗ trợ PostgreSQL và Databricks.

## 5. Ma trận quyết định cho bản 1.0

| Phạm vi công bố | Bằng chứng tối thiểu cần có | Điều chưa đủ |
|---|---|---|
| API Python và CLI | Danh mục public, phiên bản, ví dụ từ bản đóng gói, cùng kết quả logic, chẩn đoán và mã thoát được kiểm | Chỉ import được từ checkout |
| IR công khai | Đặc tả, version, ca hợp lệ/lỗi, đối chiếu mọi cấu trúc công khai, kiểm đầu ra xác định | Một file JSON mẫu đẹp hoặc dump snapshot |
| SDK Rust và TypeScript | Build, chạy, introspection và codec thật ở cả hai target không có Python | Sinh code thành công cho một kiểu hay chỉ một ngôn ngữ |
| JSON Schema và validator | Phạm vi schema, constraint bổ sung, kết quả CLI độc lập và ca không hỗ trợ | Schema hợp lệ về cú pháp |
| Hợp đồng dữ liệu | Kết quả từng fixture, round-trip chéo, ca âm và chính xác số học | Cả ba cùng compile được |
| Tương thích trong 1.x | Phiên bản có cam kết, phép thử reader cũ/mới, diff và chính sách CI | Chỉ tăng số major/minor đúng hình thức |
| Migration | Khung cho hai target, quy tắc do người xác nhận, kiểm dữ liệu nguồn/đích và bảo toàn ref | Một bản chuyển đổi tự suy đoán tên field |
| Python engine và SQLite | Bằng chứng trên profile công bố về quyền, hành vi, transaction, replay và phục hồi | Suy ra runtime đúng từ metadata đúng |
| Trải nghiệm developer | Hướng dẫn tái lập từ nguồn tác giả tới hai consumer và nâng phiên bản; giới hạn nêu rõ | Một demo phụ thuộc môi trường riêng không tái lập được |

## 6. Cách đọc kết quả và phần còn mở

Bằng chứng phải nhận diện được model, công cụ, gói, dữ liệu, nền tảng, kết quả kỳ vọng và thực tế. Tách **đã đạt**, **không đạt**, **chưa kiểm được** và **ngoài phạm vi công bố**. Thiếu toolchain không phải kết quả đạt. Không chuyển một ca bắt buộc thành ngoài phạm vi chỉ vì chưa có implementation.

Cần chốt danh sách API ổn định, phiên bản toolchain và hệ điều hành hỗ trợ, kênh phân phối SDK, policy deprecation và hình thức phát hành bằng chứng. Không tự đặt chỉ tiêu hiệu năng hoặc lịch phát hành khi chưa có workload và điều kiện đo. Kết quả của ứng dụng độc lập bên ngoài có thể bổ sung bằng chứng, nhưng không thay thế hay trở thành điều kiện bắt buộc của hành trình trong repo.

Trạng thái công việc thực tế thuộc [kế hoạch triển khai](../PLAN.md); phạm vi đã được kiểm ở các profile trước đây tra trong [tài liệu testing](../dev/testing.md) và [đối chiếu mức sẵn sàng](../product-readiness.md). Bộ tiêu chí này không tự xác nhận phiên bản nào đã vượt qua chúng.
