# Hệ kiểu, dữ liệu JSON và kiểm tra hợp lệ

[Định hướng 1.0.0](index.md) · [Mô hình và IR](semantic-model-and-ir.md) · [Tiến hóa dữ liệu](evolution-and-migration.md)

Một hệ thống nhận chi phí `0.0000123456789` hoặc mã số `9007199254740993` không được làm tròn chỉ vì đi qua giao diện web. Khi một phiếu nhập liệu không gửi trường chi phí, phía nhận cũng không được tự suy ra người nhập muốn xóa giá trị. Đây là hai bài toán khác nhau: **biểu diễn giá trị** và **sự có mặt của trường**.

## 1. Tách kiểu logic, dạng truyền và kiểu trong bộ nhớ

Một field có ba góc nhìn. Kiểu logic nói giá trị có ý nghĩa gì, dạng truyền quy định cách viết giá trị trong dữ liệu trao đổi, kiểu bản địa cho biết code của ứng dụng thao tác với giá trị ra sao. Schema IR mô tả các quy tắc; bản ghi nghiệp vụ là dữ liệu phải tuân theo chúng. Kiểm được một tài liệu IR không chứng minh mọi bản ghi đi kèm đều đúng.

[LogicalType hiện tại](../../src/codology/model/value_types.py) phân biệt text, integer, boolean, decimal, money, date, instant và duration. Đó là điểm xuất phát, không phải đặc tả wire đa ngôn ngữ. Chẳng hạn Python `int` không tự giới hạn ở 64 bit; compiler phải có quy tắc ánh xạ được công bố, không tự cắt bớt giá trị.

| Kiểu logic | Ý nghĩa cần giữ khi trao đổi | Điều phải phát hiện |
|---|---|---|
| String | Chuỗi, kể cả chuỗi rỗng nếu hợp đồng cho phép | Ép số hay boolean thành chuỗi; tự cắt khoảng trắng có nghĩa |
| Boolean | Hai giá trị đúng và sai | Nhận `0`, `1`, `"false"` vì ngôn ngữ có truthiness |
| Int64 | Số nguyên có dấu trong miền 64 bit; JSON dùng chuỗi thập phân | Tràn miền, làm tròn qua số thực hoặc qua `number` của JavaScript |
| Decimal | Giá trị thập phân chính xác; JSON dùng chuỗi, có quy tắc precision và scale | Mất chữ số, tự làm tròn, đánh mất scale khi scale mang nghĩa |
| Money | Giá trị cùng đơn vị tiền tệ và quy tắc đơn vị nhỏ nhất | Coi cùng con số ở hai loại tiền hoặc hai scale là một |
| Date | Ngày theo lịch, không phải thời điểm trong múi giờ máy | Chuyển ngày thành nửa đêm rồi làm dịch ngày |
| Instant | Một thời điểm xác định, biểu diễn chuẩn UTC | Thiếu múi giờ, tự dùng giờ local, cắt phần giây có nghĩa |
| Duration | Độ dài thời gian theo đơn vị và độ phân giải đã công bố | Lẫn giây với mili giây hay khoảng thời gian với thời điểm |
| Enum | Tập giá trị và quy tắc với giá trị chưa biết | Tự thay giá trị mới bằng phần tử đầu tiên |
| Value object | Cấu trúc lồng nhau, trường và ràng buộc riêng | Bỏ qua constraint bên trong khi object bên ngoài hợp lệ |
| Reference | Danh tính kiểu đích, phiên bản và khóa theo hợp đồng | Đồng nhất hai kiểu chỉ vì chúng có cùng khóa |
| Collection | Kiểu phần tử, sự có mặt, quy tắc thứ tự và trùng lặp nếu khai báo | Làm mất phần tử trùng hay đổi thứ tự có nghĩa |

Các hàng là yêu cầu thiết kế khi hỗ trợ kiểu đó. Đặc tả phải ghi rõ tập kiểu, miền giá trị và giới hạn của mỗi phiên bản; không gán tính năng chưa có cho package hiện tại.

## 2. Required khác nullable

`required` trả lời **khóa có buộc phải có mặt không**. `nullable` trả lời **nếu đã có khóa, có được mang `null` không**. Cả hai phải đi qua IR, JSON Schema, codec và API native.

| `required` | `nullable` | `{}` | `{"cost":null}` | `{"cost":"12.50"}` |
|---|---|---|---|---|
| `true` | `false` | Từ chối | Từ chối | Nhận |
| `true` | `true` | Từ chối | Nhận | Nhận |
| `false` | `false` | Nhận | Từ chối | Nhận |
| `false` | `true` | Nhận | Nhận | Nhận |

Giả sử đây là object chỉ có `cost` kiểu Decimal, giá trị `12.50` đúng miền. Không lấy bảng này để suy ra thao tác cập nhật: **vắng mặt** có nghĩa là giữ giá trị cũ hay không là quy ước của lệnh cập nhật, không do codec tự quyết định.

- **Python:** kiểm tra sự tồn tại của khóa trước khi đọc giá trị. Một lần `get()` trả `None` không phân biệt được hai trường hợp đầu vào.
- **Rust:** một `Option<T>` không tự giữ cả ba trạng thái. Với trường vừa tùy chọn vừa nullable, cần một biểu diễn và codec phân biệt `Missing`, `Null`, `Value(T)` hoặc tương đương; phải kiểm cả khi ghi trở lại.
- **TypeScript:** ký hiệu `cost?: Decimal | null` chỉ diễn tả kiểu nguồn. Bộ đọc phải kiểm tra thuộc tính có mặt trên dữ liệu nhận được. `undefined` không phải một giá trị JSON thứ tư.
- **JSON Schema:** danh sách `required` của object và việc cho phép `null` trong kiểu của property là hai quyết định riêng.

Nếu một vòng đọc–ghi biến `{}` thành `{"cost":null}`, codec đã làm thay đổi nghĩa dù cả hai bản ghi đều hợp lệ theo hàng cuối.

## 3. Số và độ chính xác

### Int64

Ví dụ payload trao đổi, không phải khai báo IR:

```json
{
  "counter": "9007199254740993",
  "lower_bound": "-9223372036854775808",
  "upper_bound": "9223372036854775807"
}
```

Ba chuỗi này đều biểu diễn Int64 hợp lệ. Dữ liệu `"9223372036854775808"` và `"-9223372036854775809"` phải bị từ chối. Không cho một JSON number đi qua trình phân tích JavaScript rồi mới đổi sang `bigint`: lúc ấy có thể đã mất chữ số. Python kiểm miền dù `int` vẫn chứa được; Rust không dùng ép kiểu có thể quay vòng khi tràn; TypeScript chuyển chuỗi đã kiểm thành `bigint` và dùng codec khi ghi JSON.

[Hồ sơ giá trị số, đơn vị và thời gian](../dev/numeric-unit-time-profile.md) chốt grammar canonical, dấu, leading zero, `-0`, miền signed 64-bit và vector JSON-number-rejected. Mọi target phải kiểm grammar lẫn bounds, không để parse mặc định quyết định đầu vào nào được nhận.

### Decimal và Money

Profile chốt Decimal precision tối đa 38 và scale tối đa 38, không làm tròn; `"0.0000123456789"` nằm trong miền với precision 9, scale 13. Rust lưu text chính xác thay vì để miền của một thư viện thu hẹp hợp đồng.

Scale thuộc exact Decimal representation: `"12.5"` và `"12.50"` có cùng magnitude nhưng khác scale và phải giữ nguyên từng dạng. Money wire giữ `minor_units`, currency và `minor_unit_scale` tường minh; không suy currency/unit từ locale. Thay đổi unit hay scale phải xuất hiện trong [semantic diff](evolution-and-migration.md); vectors nằm trong [numeric profile](../dev/numeric-unit-time-profile.md).

### Thời gian

Date là ngày lịch Gregorian `YYYY-MM-DD`, không phải thời điểm. Instant nhận offset có giới hạn `±14:00`, chuẩn hóa UTC và xuất đúng sáu chữ số microsecond; reject thiếu offset, leap-second hoặc precision quá microsecond. Duration là signed Int64 microseconds với unit tường minh, không phải instant. [Profile](../dev/numeric-unit-time-profile.md) và fixture chốt các biên; JS `Date` không đủ độ phân giải cho Instant này.

## 4. Ref, Link và dữ liệu sống

Một quan hệ từ `Product` tới `Warehouse` mô tả loại đích và cardinality. Ref của một bản ghi cụ thể nhận diện một kho. Hai điều này khác với việc host có thể tìm thấy kho trong tenant hiện tại và cấp quyền đọc nó.

| Câu hỏi | Ai có đủ thông tin để trả lời? |
|---|---|
| Đích `Warehouse` có trong mô hình, đúng loại và được phép tham chiếu? | Compiler và bộ kiểm tra IR có đủ đồ thị |
| Dữ liệu có ref bắt buộc, đúng kiểu, đúng version và hình dạng khóa không? | Codec, SDK và standalone validator theo hợp đồng wire |
| Kho có tồn tại, thuộc tenant này và principal được phép đọc không? | Host và provider với quyền, scope và dữ liệu hiện tại |
| Bản ghi còn đúng revision tại thời điểm ghi không? | Engine và transaction của provider |

Không serialize thẳng `VersionedRef` đang dùng trong process để tạo chứng từ cấp quyền di động. [Hợp đồng consumer hiện có](../dev/consumer-compatibility.md) không công bố ref đó như wire value. Cấu trúc cuối cùng của khóa, revision instance và provenance trên wire cần đặc tả riêng.

## 5. Bốn lớp kiểm tra bổ sung cho nhau

1. **Compiler và bộ đọc IR** kiểm tra mô hình: bản định dạng, khóa definition, annotation đã giải quyết, đích, dependency và tính nhất quán. IR hỏng không phải lỗi của dữ liệu đầu vào.
2. **JSON Schema** cho phép công cụ phổ biến kiểm cấu trúc object, trường bắt buộc, `null`, enum và các ràng buộc biểu diễn được. Xuất kèm thông tin về ràng buộc chưa được schema đó chứng minh. Không báo thành công toàn phần chỉ vì công cụ JSON Schema chấp nhận.
3. **SDK và validator độc lập** kiểm toàn bộ constraint portable đã công bố, gồm miền số và quy tắc tham chiếu cần đọc IR. CLI bản địa phải hoạt động mà người dùng không cần cài Python, tạo dự án Rust/TypeScript hay viết chương trình bao quanh nó.
4. **Runtime có thẩm quyền** kiểm tra các sự kiện phụ thuộc dữ liệu và phiên: quyền, tình trạng bản ghi, freshness, phê duyệt và transaction. Không chạy handler chỉ để xác thực dữ liệu tĩnh.

Ví dụ, một chuỗi 19 chữ số có thể qua kiểm tra pattern của schema nhưng vượt Int64. Bộ kiểm tra đầy đủ phải báo **đường dẫn field, miền mong đợi và loại lỗi**. Tránh đưa nguyên payload hoặc thông tin nhạy cảm vào chẩn đoán. Nếu không hiểu một constraint bắt buộc, trả lỗi không hỗ trợ thay vì báo dữ liệu hợp lệ.

## 6. Điều kiện kiểm chứng

Dùng cùng tập vector cho bộ đọc Python, Rust, TypeScript và validator độc lập. So sánh cả quyết định nhận/từ chối, đường dẫn lỗi có nghĩa, giá trị đã đọc và dữ liệu viết trở lại. Chạy thêm JSON Schema trên phần mà schema cam kết. Ca vượt miền, sai kiểu ref, mất `null`, đổi đơn vị hoặc giảm độ phân giải thời gian đều phải có mẫu phân biệt được implementation đúng và sai.

Grammar và miền Int64/Decimal, form Money, lịch Date, UTC/microsecond Instant và unit/resolution Duration được chốt trong [numeric value profile](../dev/numeric-unit-time-profile.md) với [boundary vectors](../../tests/fixtures/numeric-unit-time-vectors.json). Enum mở/đóng, nested Value, typed refs/Link, cardinality, collection order/duplicates, unknown-field policy và wire-version separation được chốt trong [structural wire profile](../dev/structural-wire-profile.md) với [shared wire vectors](../../tests/fixtures/structural-wire-vectors.json). Codec và IR descriptor implementation vẫn là công việc riêng. Xem [quy trình nghiệm thu](conformance-and-release.md).
