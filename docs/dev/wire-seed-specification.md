# Wire seed format cho lát cắt Replenishment

[← Tài liệu developer](README.md) · [Structural wire profile](structural-wire-profile.md) · [Đặc tả IR tối thiểu](minimal-ir-specification.md) · [Hệ kiểu, dữ liệu JSON và kiểm tra hợp lệ](../next-roadmap/types-and-validation.md)

**Phạm vi:** hợp đồng wire seed lịch sử cho một object instance thuộc lát cắt Replenishment. Đây là đặc tả payload `codology.wire.seed/1`, không phải đặc tả tài liệu IR, schema JSON đã phát hành hay mã codec. IR mô tả định nghĩa; payload dưới đây mang giá trị của một instance. Reader/writer seed phải tuân theo đúng profile này, không được suy luận thêm từ tên lớp Python; payload structural hiện hành có profile riêng.

Nguồn đối chiếu là [`Product` và các khai báo đích](../../examples/replenishment/model.py), [IR tối thiểu S62](minimal-ir-specification.md) và [fixture IR Replenishment](../../conformance/ir-minimal/samples/valid/replenishment.ir.json). Trong fixture, `Product@1.0.0` có các field logic `name: str`, `on_hand: int`, `reserved_stock: int`, `target_stock: int`; hai Link bắt buộc trỏ chính xác tới `Warehouse@1.0.0` và `Supplier@1.0.0`. Tài liệu IR mẫu có `irFormat`, không phải wire payload.

## 1. Các trục phiên bản độc lập

| Trục | Trường/giá trị | Ý nghĩa và cách dùng |
|---|---|---|
| Wire format | `wireFormat: "codology.wire.seed/1"` | Phiên bản biểu diễn payload này. Có trên mỗi payload instance. Đây là ID wire cố định, không phải tên class hay alias như `latest`. |
| IR format | `irFormat: "codology.ir.minimal/1"` | Phiên bản tài liệu định nghĩa IR; nằm trong tài liệu IR, không thay cho `wireFormat` và không phải trường payload instance. Xem [`IR_FORMAT`](../../src/codology/model/ir.py). |
| Definition identity/version | Ví dụ `identity: "replenishment.product"`, `version: "1.0.0"` | Chỉ rõ định nghĩa object instance; ref cũng mang identity/version chính xác của định nghĩa đích. Đây không phải version của wire hay IR. |
| Codec revision | `CODEC_REVISION = 1` trong adapter hiện tại | Revision của cấu hình codec/provider, thuộc trục adapter. Không serialize thành `wireFormat`, không thay thế definition version và không suy ra từ nó. Xem [`CODEC_REVISION`](../../src/codology/adapters/value_codec.py). |

Một thay đổi wire không tự nâng `irFormat`; thay đổi revision của định nghĩa không tự nâng wire format; và codec revision không nhận diện payload. Các trục chỉ đổi theo hợp đồng riêng của chúng.

## 2. Hình dạng payload và ánh xạ kiểu

Mỗi payload là **một JSON object cho một object instance**, có đúng các thành phần cấp cao sau:

```json
{
  "wireFormat": "codology.wire.seed/1",
  "identity": "replenishment.product",
  "version": "1.0.0",
  "fields": {}
}
```

`fields` là object ánh xạ tên field sang giá trị wire. Giá trị Link cũng nằm trong `fields` và có dạng typed ref ở §5. Không đặt `irFormat` vào đây; không gộp nhiều instance vào một payload. Tên/kiểu field và Link phải khớp định nghĩa IR tương ứng, không nhận field không khai báo và không thêm giá trị mặc định.

| Kiểu logic trong IR | Dạng JSON wire | Kiểu native Python cho T02 | Phạm vi lát cắt |
|---|---|---|---|
| `int` / INTEGER | JSON string theo grammar Int64 ở §3, không phải JSON number | `int` chính xác; kiểm `type(value) is int`, vì `bool` là subclass của `int` | Có trên `Product`: `on_hand`, `reserved_stock`, `target_stock` |
| `str` / TEXT | JSON string | `str` chính xác | Có trên `Product.name` và tên trong khóa ref của `Warehouse`/`Supplier` |
| `bool` / BOOLEAN | JSON boolean `true` hoặc `false` | `bool` chính xác | Không có trong các field của `Product` trong fixture S62; nếu kiểu này xuất hiện trong phạm vi seed, dùng đúng ánh xạ này, không nhận `0`, `1` hay chuỗi |
| Link | JSON object typed ref theo §5 | Ref typed (mapping hoặc dataclass); T02 quyết định API native cụ thể | `warehouse`, `supplier` |

[`LogicalType`](../../src/codology/model/value_types.py) cũng liệt kê `decimal`, `money`, `date`, `instant` và `duration`; chúng không xuất hiện trong các field của lát cắt seed này. Không có wire representation nào được ngầm định cho chúng: nếu định nghĩa cần chúng thì từ chối fail-closed, không serialize thành number/string chung và không coercion.

## 3. Int64: chuỗi thập phân canonical

INTEGER wire value **phải là JSON string** khớp grammar `-?(0|[1-9][0-9]*)`, đồng thời loại riêng chuỗi `-0`. Miền số sau parse là `[-2^63, 2^63 - 1]`, tức `[-9223372036854775808, 9223372036854775807]`.

| Trường hợp | Ví dụ wire value | Kết quả |
|---|---|---|
| 0 canonical | `"0"` | Nhận |
| Số âm canonical | `"-1"` | Nhận |
| Vượt độ chính xác an toàn IEEE-754/JavaScript nhưng còn trong miền | `"9007199254740993"` | Nhận và giữ nguyên chính xác |
| Cận dưới | `"-9223372036854775808"` | Nhận |
| Cận trên | `"9223372036854775807"` | Nhận |
| Tràn trên | `"9223372036854775808"` | Từ chối |
| Tràn dưới | `"-9223372036854775809"` | Từ chối |
| Âm zero | `"-0"` | Từ chối; canonical zero duy nhất là `"0"` |
| Zero ở đầu | `"01"` hoặc `"-01"` | Từ chối |
| JSON number dù là số nguyên | `12` | Từ chối; không phải chuỗi wire Int64 |
| JSON boolean | `true` | Từ chối; không phải số Int64 (và Python `bool` không được lẫn với `int`) |

Không nhận dấu `+`, khoảng trắng, dấu thập phân, exponent hoặc chuỗi rỗng. Kiểm tra grammar và miền đều bắt buộc; chỉ parse được thành integer không đủ.

## 4. Absent khác null

`required` quyết định field có bắt buộc hiện diện; `nullable` quyết định giá trị hiện diện có được là JSON `null`. Đây là hai điều kiện độc lập, theo định nghĩa IR:

| `required` | `nullable` | Field vắng mặt | Field hiện diện với `null` |
|---|---|---|---|
| true | false | Lỗi | Lỗi |
| true | true | Lỗi | Nhận |
| false | false | Nhận như absent; không tự điền giá trị | Lỗi |
| false | true | Nhận như absent; không tự điền giá trị | Nhận |

Không có quy tắc fill mặc định `0` hoặc `null`. Với Replenishment Product seed, `name`, `on_hand`, `reserved_stock`, `target_stock` và cả hai Link đều bắt buộc; slice không khai báo field nullable. Vì vậy vắng mặt hoặc `null` ở bất kỳ field nào trong payload Product đều lỗi. Bảng vẫn định nghĩa đầy đủ cách codec xử lý trường optional/nullable khi một IR được hỗ trợ khai báo chúng; không suy diễn nullable chỉ vì field optional.

## 5. Typed ref cho Link

Mỗi Link value là một JSON object có hình dạng:

```json
{
  "kind": "ObjectType",
  "identity": "replenishment.warehouse",
  "version": "1.0.0",
  "key": {"name": "WH-01"}
}
```

`kind`, `identity` và `version` phải khớp chính xác target của Link trong IR. `key` là object; mỗi key field mang wire value theo logical type của field tương ứng trong định nghĩa target, không serialize nguyên native `VersionedRef` hay một class Python nào. Với target `Warehouse` và `Supplier` trong sample S62, field scalar được khai báo là `name: str`, nên key wire có `name` dạng JSON string. Đây là hình dạng khóa của seed contract, không phải tuyên bố rằng tên duy nhất trong database.

Decoder chỉ kiểm tra hình dạng, kind, identity/version chính xác, và các key field/kiểu wire theo IR document. Nó **không** tra cứu hay khẳng định target tồn tại trong database, không cấp quyền, không chứng minh tenant/scope, và không thay thế validation/authorization của host. Ref có key hợp lệ vẫn có thể không trỏ tới record tồn tại.

## 6. Ví dụ payload viết tay

Payload dương sau được viết trực tiếp theo IR sample S62, không được sinh từ codec tương lai. Mỗi Link có target đúng kind/version; mọi integer là chuỗi canonical; key `name` là TEXT:

```json
{
  "wireFormat": "codology.wire.seed/1",
  "identity": "replenishment.product",
  "version": "1.0.0",
  "fields": {
    "name": "Atlas",
    "on_hand": "9007199254740993",
    "reserved_stock": "3",
    "target_stock": "10",
    "warehouse": {
      "kind": "ObjectType",
      "identity": "replenishment.warehouse",
      "version": "1.0.0",
      "key": {"name": "WH-01"}
    },
    "supplier": {
      "kind": "ObjectType",
      "identity": "replenishment.supplier",
      "version": "1.0.0",
      "key": {"name": "SU-01"}
    }
  }
}
```

Các ví dụ âm dưới đây cũng viết tay và là các ca sai có chủ đích áp trên payload dương: với ca giá trị sai, những member không nêu vẫn giữ nguyên; với ca thiếu field/Link, member đó được gỡ khỏi payload dương. Các đoạn JSON trong bảng chỉ là phần `fields` bị thay đổi hoặc key bị thiếu:

| Vi phạm | Ví dụ | Vì sao từ chối |
|---|---|---|
| Sai wire version | `{"wireFormat":"codology.ir.minimal/1", ...}` | `irFormat` không phải wire ID. |
| Int64 là JSON number hoặc boolean | `{"on_hand":12}` hoặc `{"on_hand":true}` | INTEGER bắt buộc dùng JSON string canonical. |
| Sai grammar / canonicalization | `{"on_hand":"-0"}` hoặc `{"on_hand":"01"}` | Âm zero và leading zero bị cấm. |
| Int64 tràn trên/dưới | `{"on_hand":"9223372036854775808"}` / `{"on_hand":"-9223372036854775809"}` | Ngoài miền signed 64-bit. |
| Thiếu field bắt buộc | `{"name":"Atlas","on_hand":"12","reserved_stock":"3","warehouse":{...},"supplier":{...}}` | Thiếu `target_stock`; không fill bằng 0/null. |
| Null ở field bắt buộc | `{"target_stock":null}` | Product slice không có field nullable. |
| Thiếu required Link | `{"warehouse":{"kind":"ObjectType","identity":"replenishment.warehouse","version":"1.0.0","key":{"name":"WH-01"}}}` | Ví dụ chỉ có `warehouse`; thiếu `supplier`. |
| Sai kind, cùng key | `{"warehouse":{"kind":"Interface","identity":"replenishment.supply_head","version":"1.0.0","key":{"name":"WH-01"}}}` | `warehouse` đòi target `ObjectType`; key đúng hình dạng không sửa được sai kind. |
| Sai identity target, cùng key | `{"warehouse":{"kind":"ObjectType","identity":"replenishment.supplier","version":"1.0.0","key":{"name":"WH-01"}}}` | `warehouse` yêu cầu đúng `replenishment.warehouse`, dù kind chung và key trông giống nhau. |
| Sai version của target | `{"warehouse":{"kind":"ObjectType","identity":"replenishment.warehouse","version":"1.1.0","key":{"name":"WH-01"}}}` | Link ghim `Warehouse@1.0.0`, không tự nâng/giảm version. |
| Thiếu/wrong-typed key field | `{"warehouse":{"kind":"ObjectType","identity":"replenishment.warehouse","version":"1.0.0","key":{}}}` hoặc `{"warehouse":{"kind":"ObjectType","identity":"replenishment.warehouse","version":"1.0.0","key":{"name":7}}}` | `name` là key field TEXT; phải có và được mã hóa thành JSON string. |

Các ví dụ `...` trong bảng chỉ là ký hiệu rút gọn cho các field còn lại của payload, không phải JSON literal để gửi. T02 phải kiểm đúng hợp đồng; không được nới lỏng dựa vào ví dụ rút gọn.

## 7. Truy vết hợp đồng

| Hợp đồng trong tài liệu này | Nguồn hiện có |
|---|---|
| IR ID, kiểu logic được chiếu và shape của tài liệu định nghĩa | [`IR_FORMAT`, `_render`, `_logical_type_name`, `_field_entry`](../../src/codology/model/ir.py); [đặc tả IR tối thiểu §2, §3, §5.1](minimal-ir-specification.md) |
| Field/link và định nghĩa Product, Warehouse, Supplier | [`Product`, `Warehouse`, `Supplier`](../../examples/replenishment/model.py); [fixture IR](../../conformance/ir-minimal/samples/valid/replenishment.ir.json) |
| Tập logical type | [`LogicalType`](../../src/codology/model/value_types.py) |
| Codec revision khác trục và signed 64-bit range hiện hành | [`CODEC_REVISION`, `_I64_MIN`, `_I64_MAX`](../../src/codology/adapters/value_codec.py); miền Int64 và lý do dùng chuỗi trong [roadmap §3](../next-roadmap/types-and-validation.md) |

Các wire ID, grammar Int64, typed-ref shape và presence rules ở đây là quyết định của seed contract; mã codec hiện hữu không phải nguồn wire encoding. Hợp đồng này vẫn là lane lịch sử riêng; [structural wire profile](structural-wire-profile.md) chốt dạng payload mới mà không diễn giải lại hay đổi nhãn seed payload.
