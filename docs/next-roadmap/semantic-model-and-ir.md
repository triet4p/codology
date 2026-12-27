# Từ khai báo Python đến hợp đồng IR

[Định hướng 1.0.0](index.md) · [Kiểu và dữ liệu](types-and-validation.md) · [Consumer bản địa](native-consumption.md) · [Hồ sơ IR cấu trúc](../dev/structural-ir-profile.md)

**Câu hỏi thiết kế:** Khi một ứng dụng không có Python mở mô hình bổ sung tồn kho, nó cần biết gì để hiểu đúng `Product`, hai quan hệ của nó và hành động đặt hàng? Những gì vẫn phải hỏi hệ thống đang giữ dữ liệu?

Bài này xác định ngữ nghĩa phải giữ ở đích 1.0. Các tên thuộc tính JSON bên dưới chỉ minh họa. Không coi đó là schema đã phát hành.

## 1. Điểm tách trong kiến trúc hiện có

Trong [mô hình Replenishment](../../examples/replenishment/model.py), `Product` có `name`, `on_hand`, `reserved_stock`, `target_stock` và hai Link bắt buộc đến `Warehouse` và `Supplier`. Cả hai đích đều đáp ứng `SupplyHead`. Biết hai đích cùng có `name` không đủ để suy ra chúng triển khai hợp đồng này, càng không đủ để thay đích của một Link bằng đích kia.

| Nguồn hiện có | Điều có thể tận dụng | Điều không được suy ra |
|---|---|---|
| [Khai báo](../dev/declarations.md) | Danh tính, metadata field, quan hệ, hành vi và quyền do tác giả khai báo | Tên class là định danh bền; mọi annotation Python đều có kiểu portable |
| [Load](../../src/codology/model/loading.py) | Nhóm sở hữu, kiểm tra khai báo, trùng identity và trường không hợp lệ | Các tham chiếu đã được phân giải |
| [Link](../../src/codology/model/linking.py) | Đích, loại đích, visibility, chữ ký handler, quan hệ interface và thành viên composition | Handler chạy đúng với mọi dữ liệu; mọi đích đều được phép đọc |
| [Snapshot](../../src/codology/model/snapshot.py) | Góc nhìn tách khỏi class, key chính xác, cạnh phụ thuộc, approval, permission và composition | `SnapshotEntry` đã chứa đầy đủ danh sách trường, kiểu, key và mọi thuộc tính Link để sinh mã |
| [Manifest](../../src/codology/model/manifest.py) | Revision và digest các thành phần thực thi được ghim | Digest của mã nguồn là bản mô tả ý nghĩa của từng field |
| [Build artifact](../dev/artifact-build.md) | Đóng gói và xác minh nguồn gốc của wheel, sdist và ontology/handler | Archive chứa module Python là tài liệu dữ liệu trung lập mà Rust có thể nạp an toàn |

Ví dụ, biết `Product` phụ thuộc `Warehouse` chưa trả lời được tên quan hệ, số lượng đích, quan hệ có bắt buộc hay ứng dụng có thể điều hướng theo chiều đó không. Nếu một thuộc tính đã bị loại khi tạo snapshot, việc serialize snapshot không thể phục hồi thuộc tính đó.

**Hệ quả thiết kế:** dùng kết quả Load/Link đã xác thực làm căn cứ. Bổ sung bước thu thập các chi tiết còn thiếu từ khai báo đã liên kết, trước khi chiếu sang định dạng công khai. Mở rộng snapshot hay tạo một góc nhìn ngữ nghĩa riêng là lựa chọn nội bộ; consumer không phụ thuộc tên class hoặc layout của snapshot. Không viết một bộ resolver thứ hai cho mỗi generator.

## 2. Hai đường đi của cùng một mô hình

1. **Tác giả** viết khai báo Python và đăng ký module. Môi trường build chịu trách nhiệm tin cậy nguồn Python được import. Việc Link không chạy handler không biến import Python thành sandbox.
2. **Load và Link** xác lập owner, identity, cấu trúc, cạnh đã phân giải và hợp đồng tham số. Nếu tham chiếu vượt biên export hoặc sai loại, dừng ở đây; không để từng ngôn ngữ tự sửa.
3. **Compiler** chọn phạm vi xuất, thu thập đủ các đích cần thiết, kiểm tra độ bao phủ, chuyển kiểu sang biểu diễn trung lập, chuẩn hóa và kiểm lại tài liệu đầu ra. Đường này không cần mở database, đọc grant hay gọi handler.
4. **Consumer** kiểm định dạng và tính nhất quán trước khi dùng IR để sinh mã, đọc động hoặc so sánh. Consumer không cần import module tác giả.
5. **Engine Python**, ở nhánh độc lập sau Link, dùng binding và context do host cung cấp. Engine không lấy quyền hay kết nối từ IR. Một mô hình xuất được IR vẫn có thể không bind được Action trên backend không hỗ trợ transaction tương ứng.

Mô hình này cho phép phát hành một bộ kiểu chỉ đọc mà không kèm mã handler hoặc môi trường để chạy nghiệp vụ.

## 3. Sổ đối chiếu độ đầy đủ

Mỗi cấu trúc công khai cần có nơi biểu diễn, cách đọc lại và ít nhất một ca phân biệt nó với cấu trúc gần giống. Bảng dưới đây là yêu cầu về thông tin, không áp đặt cách tổ chức mảng hay object trong JSON.

| Cấu trúc | Thông tin cần giữ | Ca phân biệt bắt buộc |
|---|---|---|
| Module và exports | Identity, version, owner của definition, danh sách export, visibility | Có cùng tên trong namespace Python nhưng không được export sang module khác |
| ObjectType | Identity, version, kiểu khóa nếu có, field, Link, interface đã khai báo | Đổi tên class mà giữ nguyên identity khác với đổi identity |
| Value | Cấu trúc giá trị, kiểu lồng nhau, quy tắc có mặt, đơn vị | Một giá trị nhúng không tự biến thành entity có khóa riêng |
| Field | Tên trên hợp đồng, kiểu logic, required, nullable, unit và constraint được khai báo | `required=true, nullable=true` khác `required=false, nullable=false` |
| Link | Tên, đích chính xác, cardinality, chiều điều hướng, tính bắt buộc và visibility được khai báo | `warehouse` trỏ tới kho; không thể thay bằng nhà cung cấp dù cả hai có `name` |
| Interface và `implements` | Hình dạng trường, identity/version của interface, cạnh triển khai tường minh | Hai kiểu có cùng trường không tự động tạo quan hệ `implements` |
| Composition | Hợp đồng và tập thành viên chính xác có phiên bản | Thêm một kiểu triển khai interface không tự mở rộng tập thành viên đã ghim |
| Function | Đầu vào, kết quả, nguồn đọc và dependency được khai báo, permission | Mô tả được phép tính thiếu hụt không đồng nghĩa đã có mã chạy phép tính |
| Action | Tham số, kiểu ref, quyền yêu cầu, tập đọc/ghi, lời gọi con, yêu cầu commit và approval | Action điều phối không ghi trực tiếp vẫn có thể gọi Action con tạo đơn |
| Effect | Định danh, phiên bản, kiểu payload, trường khử trùng lặp, quan hệ với Action | Khai báo gửi đơn không phải biên nhận hệ thống mua hàng đã nhận |
| Approval và permission | Cây biểu thức, toán tử, đường dẫn trường, literal có kiểu, vai trò, quy tắc tự duyệt nếu có | `>` khác `>=`; biết vai trò yêu cầu không cấp vai trò cho người đọc |

Khi bổ sung cấu trúc công khai, phải xác định khả năng mô tả và đọc lại trước khi tuyên bố IR đầy đủ. Một ca được phép dừng với lỗi ở giai đoạn phát triển không được tính là đạt độ bao phủ 1.0.

### Danh tính và phụ thuộc không có tên

Dùng cặp `identity` và `version` để tham chiếu definition có danh tính bền. Giữ riêng owner và kind để kiểm tra biên và loại. Không ghép identity từ tên module Python. Không dùng thứ tự xuất hiện làm khóa bền.

Đoạn này ghi lại khoảng trống của thiết kế trước `codology.ir.minimal/2`; không còn là đề xuất mở cho `/2`. Trong `/2`, Value ẩn danh được inline theo field sở hữu, mỗi lần reuse được chiếu riêng; Value có identity/version được reuse qua exact `valueRef`, và recursion chỉ đi qua Value đã định danh ([Hồ sơ IR cấu trúc §4](../dev/structural-ir-profile.md#4-value-ẩn-danh-reuse-và-recursion)).

### Đầy đủ không đồng nghĩa xuất mọi thứ cho mọi người

Phạm vi ngữ nghĩa là toàn bộ cấu trúc công khai; phạm vi một bản phân phối là tập mà tác giả được phép cung cấp cho consumer đó. Nếu một hợp đồng cần đích chưa được phép xuất, compiler phải báo mâu thuẫn thay vì công khai ngầm đích bị ẩn hoặc để consumer nhận đồ thị hỏng. Với `/2`, lựa chọn đóng gói đã chốt: một tài liệu tự chứa bao đóng exact, mọi target có mặt trong tài liệu và mọi cạnh liên module đi qua export của owner; không có reference sang tài liệu ngoài ([Hồ sơ IR cấu trúc §3](../dev/structural-ir-profile.md#3-đóng-gói-module-và-export-closure)).

## 4. Ví dụ hình dạng IR

Đây là **trích đoạn minh họa** của một definition, cố ý chỉ chiếu một field và một Link. Đây không phải file đầu vào hoàn chỉnh hay bản mô tả toàn bộ `Product` hiện có. Việc ánh xạ số lượng sang Int64 là giả định cho ví dụ.

```json
{
  "kind": "object",
  "identity": "replenishment.product",
  "version": "1.0.0",
  "fields": [
    {"name": "target_stock", "type": "int64", "required": true, "nullable": false}
  ],
  "links": [
    {
      "name": "warehouse",
      "target": {"identity": "replenishment.warehouse", "version": "1.0.0"},
      "cardinality": "one",
      "required": true,
      "navigable": true
    }
  ]
}
```

Từ trích đoạn, một generator biết phải giữ kiểu của `warehouse`, còn trình duyệt metadata biết có thể giới thiệu quan hệ tới kho. Không bên nào biết khóa kho nào tồn tại, người dùng có được đọc kho đó, hay giá trị `target_stock` tại thời điểm đặt đơn.

Tài liệu đầy đủ cần nhận diện được định dạng và phiên bản IR, các module, các definition, phạm vi export và cách phân giải mọi đích. Version của IR không được lấy từ `Product@1.0.0`. Một lần đổi cách mã hóa biểu thức có thể cần version IR mới dù mô hình sản phẩm không đổi.

## 5. Tính xác định và lỗi khi đọc

- **Không phụ thuộc máy phát sinh:** không dùng đường dẫn tuyệt đối, thứ tự duyệt filesystem, địa chỉ object, giờ build hoặc tên class nội bộ làm ngữ nghĩa. Provenance của quá trình build có thể được giữ riêng.
- **Phân biệt tập và sequence:** `/2` quy định các collection cấu trúc là tập không thứ tự; chỉ một profile tương lai có khai báo sequence tường minh mới được giữ thứ tự vị trí. Không đổi tập thành dãy hay ngược lại mà không đổi contract.
- **Cùng đầu vào chuẩn, cùng đầu ra:** `codology.ir.minimal/2` dùng JCS UTF-8 và quy tắc tập/sequence chốt tại [Hồ sơ IR cấu trúc](../dev/structural-ir-profile.md#5-canonical-json-và-tập-so-với-dãy). Điều này ghim bytes IR, không khẳng định toàn bộ wheel, archive hay mã sinh từ toolchain khác phiên bản giống byte.
- **Từ chối khi không hiểu:** báo lỗi cho version không hỗ trợ, identity trùng, đích vắng/sai loại, thiếu fact và toán tử chưa biết; không rơi về `string`, `any` hay phiên bản gần nhất. Chỉ `extensions` namespaced ở root là extension có thể bỏ qua; unknown core property vẫn bị từ chối ([Hồ sơ IR cấu trúc](../dev/structural-ir-profile.md#6-extension-an-toàn-và-diagnostics)).
- **Chẩn đoán có thể sửa:** code lỗi ổn định phân biệt JSON/shape/reference/export/target, kèm JSON Pointer, definition identity/version và expected/actual khi có. `Product.warehouse` trỏ sai kind là lỗi model; hai tên hợp lệ cùng va chạm thành một định danh Rust là target-specific codegen error.

## 6. Ranh giới hành vi và quyền

[Action đặt hàng](../../examples/replenishment/action.py) cho thấy vì sao chữ ký không phải hành vi. Action gốc đối chiếu lượng thiếu với tồn khả dụng, kiểm tra kho và nhà cung cấp, gọi Action con rồi đăng ký ý định gửi đơn. Action con đăng ký các điều kiện kiểm tra dữ liệu còn mới và tạo đơn. [Biên commit](../../src/codology/actions/uow.py) phối hợp các thay đổi cùng ledger và outbox trong một giao dịch khi các thành phần đó được dùng.

IR cần cho phép truy ra quan hệ gọi con, kiểu tham số, quyền yêu cầu và effect đã khai báo. Không được suy ra rằng đọc IR sẽ chạy lại phép tính trong handler, đặt được đơn, ghi được ledger hay bảo đảm giao hàng. Nếu ứng dụng Rust tự tính lượng đặt, đó là implementation của ứng dụng. Nếu cần kết quả có thẩm quyền từ engine Python, host vẫn kiểm tra quyền hiện tại, trạng thái, khả năng giao dịch và quyền hiển thị kết quả.

Không đưa credential, grant sống, session, connection, bí mật cấu hình hay mã có thể thực thi vào IR. Công cụ AI có thể dùng metadata để giải thích một Action nhưng không được dùng nó thay cho quyết định cấp quyền của host.

## 7. Hồ sơ chốt và phần mở rộng còn lại
Definition hành vi dùng profile version riêng [`org.codology.behavior/1`](../dev/behavior-ir-profile.md) trên structural `/2`; cách này giữ nguyên structural core và tách khai báo tĩnh khỏi quyền host/runtime.

Các quyết định cho profile `codology.ir.minimal/2` — canonical JSON, module/export closure, Value ẩn danh/reuse/recursion, tập không thứ tự, version độc lập, extension an toàn và diagnostics — nằm tại [Hồ sơ IR cấu trúc](../dev/structural-ir-profile.md). Python hiện xuất tài liệu đầy đủ từ Load/Link; các reader Python, Rust và TypeScript kiểm cấu trúc `/2` qua fixture độc lập. `/1` và fixture lịch sử không bị diễn giải lại; `/2` chưa phải profile phát hành. Các thay đổi tương lai vẫn phải được kiểm bằng [cùng bộ đối chứng](conformance-and-release.md), và không được làm yếu identity, độ đầy đủ hay biên quyền để đơn giản hóa generator. Metadata hành vi thuộc overlay riêng nêu trên; dữ liệu instance và quyền runtime vẫn nằm ngoài phần cấu trúc này.
