# Code generation, Native SDK và công cụ

[Định hướng 1.0.0](index.md) · [Hợp đồng IR](semantic-model-and-ir.md) · [Hệ kiểu và validation](types-and-validation.md) · [Nghiệm thu](conformance-and-release.md)

**Tình huống:** nhóm dữ liệu quản lý ontology tồn kho bằng Python. Nhóm ứng dụng desktop dùng Rust. Nhóm web dùng TypeScript. Cả hai cần biết `Product` liên hệ với kho và nhà cung cấp như thế nào, nhưng không muốn cài Python vào máy build hoặc gói cài đặt cuối. Phần dưới mô tả trải nghiệm đích, không phải hướng dẫn cài SDK đã phát hành.

## 1. Ai cần cài gì?

| Vai trò | Đầu vào | Công việc | Đầu ra cần bàn giao |
|---|---|---|---|
| Tác giả ontology | Khai báo Python và dependency đã chọn | Load, Link, kiểm tra, xuất IR, so với bản đang dùng | Mô hình có phiên bản, chẩn đoán, báo cáo thay đổi |
| CI tạo gói domain | IR đã kiểm, phiên bản generator và cấu hình target | Sinh mã, schema, chạy đối chứng và đóng gói | Thư viện Rust, thư viện TypeScript, IR và JSON Schema tương ứng |
| Nhóm Rust | Gói domain đã sinh và dependency bản địa hoặc IR cùng bộ đọc | Build bằng Cargo, xử lý dữ liệu trong ứng dụng | Chương trình không phải khởi động Python |
| Nhóm TypeScript | Kiểu, codec, thư viện metadata và IR nếu dùng động | Kiểm tra kiểu, build, xác thực dữ liệu nhận từ bên ngoài | Ứng dụng dùng môi trường JavaScript được hỗ trợ |
| Người tích hợp không dùng hai SDK | IR, dữ liệu và CLI kiểm tra độc lập | Kiểm file đầu vào hoặc kiểm trước khi nhập dữ liệu | Kết quả hợp lệ hoặc chẩn đoán máy đọc được |
| Host thực thi Python | Mô hình liên kết, binding, quyền và provider | Cấp quyền hiện tại, đọc và chạy Action trong biên giao dịch | Kết quả nghiệp vụ được phép công bố |

**Điểm cắt:** Python cần ở nơi chạy compiler gốc. Đó có thể là CI của nhóm tác giả, không nhất thiết là máy của từng developer. Một nhóm chỉ có file IR có thể dùng bộ đọc động, nhưng không tự động có compiler tạo crate mới. Muốn build thuần native với kiểu tĩnh, cần nhận đủ gói đã sinh và dependency bản địa.

## 2. Ba cách dùng, có thể kết hợp

### 2.1. Dùng thư viện domain đã sinh

Chọn cách này khi tập kiểu được biết lúc build và ứng dụng muốn compiler phát hiện mã bị ảnh hưởng. Ví dụ, chương trình Rust liệt kê hàng có tồn khả dụng dưới ngưỡng. Chương trình import `Product` từ crate domain và đọc các trường `on_hand`, `reserved_stock`, `target_stock`. Việc quyết định nên hiển thị cảnh báo vẫn là logic của ứng dụng.

Mã rút gọn dưới đây chỉ minh họa cách dùng một kiểu đã sinh, giả sử các trường số lượng là Int64 không âm, `reserved_stock <= on_hand` đã được kiểm tra. Tên crate và chữ ký không phải API đã công bố.

```rust
use inventory_domain::Product;

fn below_target(product: &Product) -> bool {
    product.on_hand - product.reserved_stock < product.target_stock
}
```

Nếu phiên bản mới xóa `target_stock`, build lại consumer phải làm lộ chỗ còn phụ thuộc tên cũ. Không sinh alias ngầm để che thay đổi mất tương thích. Ngược lại, việc build được cũng không chứng minh các con số vẫn dùng cùng đơn vị.

### 2.2. Dùng codec và validator bản địa

Kiểu tĩnh giúp developer khi viết code nhưng dữ liệu mạng chưa có kiểu đáng tin cậy. Ví dụ đề xuất cho TypeScript, giả sử SDK chuyển Int64 sang `bigint`:

```typescript
import { productCodec } from "inventory-domain";

const input: unknown = JSON.parse(payload);
const product = productCodec.decode(input);
const available = product.on_hand - product.reserved_stock;
const output = JSON.stringify(productCodec.encode(product));
```

`decode` cần kiểm tra dữ liệu trước khi trả đối tượng typed; ép `input as Product` không thay thế bước này. `encode` phải trả dạng wire hợp lệ, không để `JSON.stringify` gặp trực tiếp `bigint`. Dữ liệu sai cần chẩn đoán theo field và phiên bản. Hình thức trả lỗi cụ thể của từng SDK còn mở.

Rust cũng phải đi qua codec tương ứng khi nhận JSON. Không coi việc gắn một cơ chế serialize mặc định lên struct là đủ: cách viết Int64 thành chuỗi và phân biệt missing/null phải được kiểm bằng dữ liệu thật. Xem [quy tắc wire](types-and-validation.md).

### 2.3. Đọc ontology động

Một trình duyệt dữ liệu có thể không biết trước tất cả kiểu. Ứng dụng mở IR, kiểm version, tra `replenishment.product@1.0.0`, liệt kê field và hai Link rồi tra definition của từng đích. Khi gặp `SupplyHeads`, nó cần phân biệt tập thành viên được khai báo với toàn bộ kiểu tình cờ có trường `name`.

Các API khám phá tối thiểu cần trả lời:

- Definition nào được export? Owner là ai? Có những version nào trong tài liệu?
- Trường nào bắt buộc, trường nào nullable, kiểu và unit là gì?
- Link trỏ tới identity/version nào? Có thể điều hướng theo hướng nào trong mô hình?
- Action nào nhận ref tới kiểu này, gọi Action nào khác, yêu cầu quyền nào và khai báo effect gì?
- Phiên bản hoặc cấu trúc nào không được bộ đọc hỗ trợ? Tại đường dẫn nào?

Ứng dụng có thể dựng data explorer, form, sơ đồ quan hệ hoặc catalog công cụ cho AI. Metadata giúp biết *có thể mô tả thao tác gì*; host mới quyết định *được hiển thị và thực hiện gì trong phiên này*. Có IR không đồng nghĩa có quyền lấy bản ghi, gọi Action hay xem kết quả.

## 3. Ranh giới giữa generator, SDK và ứng dụng

| Thành phần | Chịu trách nhiệm | Không chịu trách nhiệm |
|---|---|---|
| Generator | Chuyển definition thành kiểu, codec, metadata gắn với domain và schema | Kết nối database, suy đoán policy, dịch handler nghiệp vụ |
| Native SDK | Quy tắc dùng chung: đọc IR, tra cứu, kiểu hỗ trợ, validation, chẩn đoán | Cấp principal, mở transaction của host, phê duyệt đơn |
| Gói domain | API bản địa ứng với đúng tập definition và version được sinh | Trở thành nguồn chỉnh sửa schema chính |
| Ứng dụng | Logic native, UI, storage, quản lý vòng đời dữ liệu và dependency | Tự tuyên bố có quyền của host chỉ dựa vào chuỗi permission |
| Engine Python | Thực thi phần nghiệp vụ đã bind trong biên quyền và giao dịch | Trở thành dependency ẩn của mọi codec hay bộ đọc IR |

Gói domain có thể phụ thuộc một phần SDK. “Dùng mã sinh sẵn” nghĩa là không phải chạy compiler hoặc nạp IR động lúc chạy, không phải cam kết mọi file sinh ra đều độc lập với tất cả thư viện.

### Quy ước cho đầu ra có thể tạo lại

- Giữ phần do người viết tách khỏi phần do máy sinh. Không yêu cầu sửa file sinh ra để build được; sinh lại không được ghi đè logic ứng dụng hoặc migration đã hoàn thiện.
- Giữ nguyên identity và tên wire khi đổi cách viết tên cho hợp convention Rust/TypeScript. Tránh từ khóa dành riêng. Nếu `order-id` và `order_id` cùng biến thành một tên, phải có cách ánh xạ ổn định hoặc báo lỗi kèm cả hai nguồn, không để kiểu sau ghi đè kiểu trước.
- Một Link là quan hệ có kiểu, không mặc định nhúng đệ quy toàn bộ object đích vào struct. Đồ thị có vòng không được làm generator lặp vô hạn hay tạo dữ liệu JSON vô hạn.
- Cùng IR chuẩn, phiên bản generator và tùy chọn target phải tạo được đầu ra xác định. Phân biệt thay đổi nội dung mô hình với thay đổi định dạng do nâng generator.
- Cho phép đối chiếu đầu ra với IR nguồn và tập phiên bản mà SDK hỗ trợ. Không tự ghép kiểu sinh từ bản A với metadata bản B khi chưa chứng minh tương thích.

## 4. Hai cách tổ chức build

### Cùng repository

Nhóm nhỏ có thể quản lý khai báo và ứng dụng cạnh nhau. Cấu trúc sau là ví dụ cho **repository consumer**, không phải đề nghị thêm các thư mục này vào Codology:

```text
inventory-app/
  ontology/
    definitions/
    pyproject.toml
  generated/
    ontology.json
    rust/
    typescript/
    schema/
  desktop/
  web/
```

Một bước Python tường minh tạo đầu ra trước khi build ứng dụng. CI kiểm tra kết quả sinh lại có khớp với phiên bản mà desktop và web đang dùng hay không. Nếu build luôn chạy generator Python thì môi trường đó vẫn cần Python; không gọi đó là bằng chứng build thuần native.

### Khác repository hoặc khác nhóm phát hành

Nhóm tác giả phát hành một tập đầu ra đã ghim. Nhóm Rust và web chỉ nhận gói tương ứng và kiểm thông tin phiên bản. Thử build từ môi trường sạch không chứa checkout Python, interpreter hoặc module tác giả. Không cài Python qua hook build, không tải trình thông dịch khi ứng dụng khởi động và không gọi dịch vụ Python ẩn để kiểm JSON.

Có thể nhúng IR khi đóng gói để triển khai một bản ứng dụng cố định, hoặc cấp file riêng để đọc mô hình động. Cách thứ hai cần kiểm tra nguồn tin cậy, format, dependency và tính tương thích với mã đã build trước khi nhận phiên bản mới. Định dạng hợp lệ không tự chứng minh nguồn phát hành đáng tin.

## 5. API Python, CLI và CI

Các thao tác dưới đây là mục tiêu giao diện, không phải danh sách lệnh hiện đã cài được. API Python và CLI compiler phải nhất quán về kết quả logic, không bắt buộc cùng hình thức báo lỗi.

| Thao tác | Đầu vào và kết quả mong muốn | Ví dụ bị từ chối |
|---|---|---|
| `check` | Kiểm khai báo, biên module và tham chiếu; chỉ ra nguồn lỗi | Link tới đích không được export |
| `export` | Mô hình đã kiểm → IR chuẩn, không chạy business handler | Thành phần cần thiết không biểu diễn được |
| `generate` | IR và target → Rust, TypeScript hoặc JSON Schema | Target không giữ được kiểu dữ liệu hay có xung đột tên |
| `diff` | Hai hợp đồng → báo cáo có chiều, ảnh hưởng, chính sách bị vi phạm | Đổi field bắt buộc trong cùng major khiến dữ liệu cũ không đọc được |
| `validate` bản địa | IR và dữ liệu → kết quả kiểm constraint portable, không cần Python | Int64 vượt miền hoặc ref sai loại |
| Sinh khung migration | Hai revision cụ thể → khung chuyển đổi cho từng ngôn ngữ | Không xác định được nguồn/đích hoặc sẽ ghi đè phần đã chỉnh sửa |

CI cần phân biệt thành công, dữ liệu hoặc mô hình không hợp lệ, thay đổi bị chính sách chặn và trường hợp không thể hoàn tất kiểm tra. Không suy thành công từ báo cáo rỗng do thiếu đầu vào. Mã thoát cụ thể và schema chẩn đoán cần công bố trước khi ổn định CLI. Báo cáo nên có loại lỗi, definition, đường dẫn field, version liên quan và gợi ý xử lý; text cho con người có thể thay đổi mà không phá bộ đọc máy.

## 6. Phần chưa chốt

Tên crate và package npm, phiên bản tối thiểu của toolchain, môi trường JavaScript hỗ trợ, cách phân phối binary validator, cách tách thư viện runtime nhỏ với bộ đọc IR đầy đủ, và cách cập nhật gói domain cần quyết định từ [thử nghiệm trên consumer thật](conformance-and-release.md). Không mặc định một demo chạy được trên Node.js có nghĩa mọi trình duyệt đều được hỗ trợ, hoặc một binary trên một hệ điều hành là bằng chứng cho mọi nền tảng.
