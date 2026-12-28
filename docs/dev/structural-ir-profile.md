# Hồ sơ IR cấu trúc

[← Tài liệu developer](README.md) · [Khai báo](declarations.md) · [Đặc tả lát cắt IR v1](minimal-ir-specification.md) · [Sổ đối chiếu mô hình và IR](../next-roadmap/semantic-model-and-ir.md)

**Trạng thái:** đây là hợp đồng cấu trúc cho `codology.ir.minimal/2`, chưa phải tuyên bố phát hành hay hỗ trợ trên toàn bộ SDK. Python có exporter tài liệu đầy đủ từ Load/Link qua API `export_structural_ir()` và lệnh `codology export-structural`, cùng reader `/2` strict; Rust và TypeScript có reader `/2` độc lập. `codology.ir.minimal/1` vẫn là profile lịch sử riêng; tài liệu này không đổi nghĩa hay bytes của `/1`, không sửa fixture `/1`, và không mô tả wire/payload, hành vi, quyền runtime hoặc sinh mã đầy đủ.

## 1. Nguồn ngữ nghĩa

Đầu vào chuẩn là khai báo đã qua [`load()`](../../src/codology/model/loading.py) rồi [`link()`](../../src/codology/model/linking.py). `ModuleDeclarations` là nguồn owner; `LoadedDefinition` giữ identity/version/owner; `LinkedDefinition` và `ResolvedReference` là nguồn đích đã resolve. Với mỗi Link có tên, target kind/identity/version lấy từ đích đã resolve; cardinality, optionality và traversal lấy từ khai báo Link; visibility lấy từ tập export đã Load của owner đích. Không dựng lại cạnh từ tên class hay từ `Snapshot`.

- Identity chỉ đến từ metadata khai báo, không từ tên class, import path, `__qualname__`, tên file hoặc shape. Owner là một `Module` versioned, không phải Python package.
- Load bảo đảm mỗi definition có đúng một owner và không có hai declaration cùng identity trong một load set. Link resolve tham chiếu exact, kiểm tra kind và buộc tham chiếu liên module đi qua export của owner; Link không gọi handler.
- `Value` là cấu trúc không có vòng đời riêng. Nó có thể không có identity/version; nếu có một trong hai thì cả hai phải là chuỗi tường minh, không rỗng. Điều này khác `ObjectType`, `Interface`, `Composition` và `Module`, vốn có identity/version bắt buộc.
- Kết quả IR chỉ mô tả cấu trúc đã chiếu; nó không chứng minh dữ liệu đích tồn tại, người đọc được cấp quyền hay handler chạy được.

## 2. Version và identity là các trục riêng

Profile mới nhận diện bằng đúng `irFormat: "codology.ir.minimal/2"`. Mỗi module, definition có danh tính và mỗi tham chiếu định danh dùng hai thuộc tính riêng `identity` và `version`; `owner` cũng là cặp riêng đó. Các chuỗi version là token opaque do tác giả khai báo: so khớp chính xác, không so thứ tự, không tự suy SemVer, không có `latest` hay fallback gần nhất.

| Trục | Ví dụ | Ý nghĩa |
|---|---|---|
| Định dạng IR | `codology.ir.minimal/2` | Hợp đồng biểu diễn/đọc tài liệu cấu trúc |
| Định dạng descriptor | `codology.ir.descriptor/1` hoặc `/2` | Hợp đồng metadata field độc lập với `irFormat` và payload wire |
| Definition | `inventory.product` + `1.0.0` | Danh tính và revision của một definition |
| Module owner | `inventory.catalog` + `1.0.0` | Danh tính và revision của biên sở hữu |
| Manifest | `codology.manifest/1` hoặc `/2` | Ghim revision/digest; không phải IR |
| Wire | `codology.wire.seed/1` | Mã hóa instance; không phải IR |

Một tài liệu `/2` có thể chứa nhiều definition identity, nhưng cùng một `Load` set chỉ có một revision cho mỗi identity theo hợp đồng hiện tại. Đổi `Product@1.0.0` thành `Product@1.1.0` là đổi revision definition; đổi `irFormat` là đổi profile. Hai thay đổi không kéo theo nhau.
Root object `/2` bắt buộc có `irFormat`, `modules`, `objectTypes`, `values`, `interfaces` và `compositions`; sáu trường này luôn là JSON arrays/values đúng kiểu, kể cả khi collection rỗng. `extensions` tùy chọn; trường core bắt buộc không được thay bằng mặc định khi vắng.

### Descriptor metadata versioned độc lập

`descriptorFormat` là trục riêng trong cùng document: `"codology.ir.descriptor/1"` được dùng khi field bị bỏ trống hoặc ghi rõ `/1`; `"codology.ir.descriptor/2"` opt-in metadata shape mới. Thiếu property giữ nguyên hành vi reader cũ và không làm đổi bytes của fixture cũ. Đây không phải `irFormat` mới và không đổi `codology.wire.structural/1`.

Descriptor `/2` chỉ bổ sung metadata đã chốt cho field:
- Mọi field ghi `required` và `nullable` tường minh dưới dạng boolean; thiếu một trong hai là IR-invalid, không suy mặc định.
- Scalar mở rộng theo tên exact: `int64`; `decimal` với `constraints.precision` trong `1..38` và `constraints.scale` trong `0..38`; `money` với `constraints.currency` theo `[A-Z]{3}` và `constraints.minor_unit_scale` trong `0..38`; `date`; `instant`; `duration`, có `unit: "microsecond"` trên field.
- Enum dùng `{"kind":"enum","open":boolean,"members":[...]}`; members là token string duy nhất, thứ tự không có nghĩa. Open enum giữ token chưa biết; closed enum chỉ nhận members đã khai báo.
- Reference/collection tiếp tục dùng field/link facts hiện có: `valueRef` target là Value identity/version chính xác; Link target giữ kind/identity/version; `ObjectType.keyType` giữ key shape; `Link.cardinality` (`one`/`many`) giữ collection kind. Không suy target revision gần nhất hay mất key/cardinality.

Reader/projection/link fail-closed: typed metadata vắng hoặc sai trong IR trả `invalid_descriptor` tại JSON Pointer trước khi xét payload; format không biết trả `unsupported_descriptor_format`. Public declaration không biểu diễn được bằng descriptor v1 hoặc v2 trả diagnostic có tên ở projection/link, không hạ thành `str`, `any`, hay bỏ constraint. Ngược lại, khi descriptor hợp lệ nhưng payload vi phạm scale, currency, enum hoặc unit, validator trả `payload_invalid` tại value path. Đây là kiểm tra constraint, không phải codec; encode/decode và normalization vẫn thuộc các lát codec sau.

**Supersession có lý do:** phần scope của hồ sơ số T01 và status của hồ sơ wire T02 từng nói không thêm field/schema descriptor. Câu đó được supersede chỉ ở lớp descriptor: T03 chốt một `descriptorFormat/2` độc lập để mang metadata T01/T02 đã định nghĩa mà descriptor cũ chưa thể biểu diễn. Không đổi version payload/wire, không sửa fixture v1 đã pin, không thay grammar số/enum của T01/T02, và không đổi `codology.ir.minimal/2`.

***

**Đối chứng một thuộc tính:** giữ nguyên toàn bộ tài liệu hợp lệ ở §7, chỉ đổi `irFormat` từ `/2` thành `/1`. Tài liệu đó không còn là `/2`; `/2` reader phải báo `unsupported_ir_format`, không diễn giải lại body theo version gần nhất. Ngược lại, chỉ đổi `target.version` từ `1.0.0` sang `1.1.0` trong khi closure chỉ có Warehouse `1.0.0` thì thất bại ở resolution, dù `irFormat` không đổi.

## 3. Đóng gói module và export closure

Một tài liệu là **một đồ thị tự chứa**, không phải manifest trỏ sang các tài liệu dependency bên ngoài. Exporter nhận một hay nhiều root đã chọn rồi lấy bao đóng bắc cầu của các cạnh cấu trúc: Link target, `implements`, Composition contract/member và tham chiếu Value có tên. Mọi target phải có mặt đúng một lần trong cùng tài liệu, khớp exact `(identity, version)` và đúng `kind`; không dùng import-time resolver hoặc registry ở consumer. `/2` lấy membership trong `modules[].exports` làm fact visibility duy nhất; khác với `/1`, nó không nhân đôi fact đó thành boolean `exported` trên definition.

- Mỗi definition có `owner` là module có mặt trong `modules`. `modules[].exports` ghi chính xác phần export của module nằm trong tài liệu này: chỉ definition trong closure được owner export mới có entry. Đây là **projection của export set**, không phải khẳng định đã chép mọi export không liên quan của module.
- `/2` không lặp lại một boolean `exported`: visibility có một nguồn chân lý là membership trong `modules[].exports`. Cạnh sang owner khác chỉ hợp lệ khi source module thực sự export target **và** target nằm trong closure/document. Cạnh nội bộ cùng owner có thể dùng definition không export; nếu cần để giải nghĩa root, definition đó vẫn được giữ nhưng không được dùng làm root công khai.
- Không có reference ngoại tài liệu. Nếu target bắt buộc vắng, sai kind/version hoặc bị ẩn qua biên module, exporter/reader từ chối thay vì cắt cạnh hay nâng quyền. Cùng một target không được tạo bản sao thứ hai để lách identity.
- Mỗi `modules[].exports` là một tập export chiếu không thứ tự; nó không được dùng để suy rằng mọi export khác của module đều vắng khỏi source.
- `objectTypes[].implements` giữ các cạnh exact identity/version đã khai báo và Link đã giải quyết; hợp đồng trường khớp nhau không tạo cạnh. Mỗi `interfaces[]` giữ owner/version và hợp đồng field đã khai báo. Mỗi `compositions[]` giữ đúng một contract đã ghim và tập member tường minh đã ghim; một implementer mới không tự gia nhập composition, và composition đổi member chỉ khi declaration đổi.
- Các reference trong `implements`, `contract` và `members` đều mang identity/version chính xác từ target đã liên kết. Version vắng hoặc kind sai bị từ chối; không dùng `latest`, version gần nhất hay suy membership bằng shape.

Cách này giữ nguyên biên mà Link đã kiểm tra nhưng cho phép chọn lát cắt nhỏ. Trong Replenishment, một root `Product` vẫn cần giữ hai Link đến đúng Warehouse và Supplier cùng các definition cấu trúc cần cho Interface/Composition; chỉ xuất dependency edges mà bỏ target không tạo thành closure hợp lệ.

**Đối chứng một thuộc tính:** trong tài liệu §7, chỉ bỏ entry `inventory.warehouse@1.0.0` khỏi `inventory.supply.exports`, giữ nguyên `Product.warehouse.target` và definition Warehouse. Reader phải báo `not_exported` tại cạnh Link; cùng `name`, shape hoặc key không thay cho export.

## 4. Value ẩn danh, reuse và recursion

`Value` có hai cách biểu diễn type trong `/2`:

- `{"kind":"inlineValue","fields":[...]}` là Value ẩn danh. Nó nằm đúng tại field sở hữu, không có identity/version/owner riêng. Nested fields được giữ nguyên cấu trúc, type, unit và metadata presence đã khai báo.
- `{"kind":"valueRef","target":{"identity":"…","version":"…"}}` tham chiếu một Value có identity/version rõ ràng; definition đó xuất hiện một lần trong `values[]`. Target phải đúng kind `Value`, owner và export rule như các definition khác.
- `{"kind":"scalar","name":"…"}` giữ một logical scalar đã biểu diễn chính xác. Type không hỗ trợ phải dừng; không thay bằng `object`, `any` hay scalar rộng hơn. `required`, `nullable` và `unit` chỉ được phát ra khi nguồn có fact tương ứng; không bịa mặc định để lấp chỗ trống.

Nếu cùng một class Value ẩn danh được dùng ở hai field, chiếu mỗi lần dùng thành một inline subtree riêng, theo vị trí sở hữu; không gán ID từ class, không khử trùng lặp theo shape. Nếu Value có identity/version, các lần dùng là cùng definition qua exact `valueRef`; hai Value có shape giống nhau nhưng identity khác vẫn khác nhau.

Recursion chỉ biểu diễn qua `valueRef` đến một Value đã định danh. Reader xác thực đồ thị tham chiếu, không mở rộng vô hạn. Chu trình mà một cạnh cần inline Value ẩn danh là không thể định danh trong IR và phải bị từ chối với path của cạnh; muốn mô tả kiểu recursive phải khai báo Value identity/version.

**Đối chứng một thuộc tính:** hai field `receipt_label` và `shipping_label` trong §7 có cùng inline shape nhưng không chia sẻ identity. Chỉ thêm `identity` vào một `inlineValue` làm node đó sai loại: inline không có ID. Với reuse có tên, chỉ đổi `reserve_limit.type.target.identity` từ `inventory.money` sang `inventory.money_alt`; tài liệu vẫn hợp lệ nhưng hai definition có shape giống nhau không bị gộp. Với recursion, chỉ đổi `tree_node.next.type.kind` từ `valueRef` sang `inlineValue` trong khi giữ target sẽ làm descriptor sai schema; không được tự inline chu trình.

## 5. Canonical JSON và tập so với dãy

Exporter phát bytes theo **RFC 8785 JSON Canonicalization Scheme (JCS)**: UTF-8, không BOM, một JSON object, object property theo thứ tự JCS, encoding compact chuẩn, không byte newline cuối. Không chuẩn hóa Unicode; chuỗi identity/version được giữ nguyên code point đã khai báo. JSON object trùng tên property, invalid UTF-8, số ngoài JSON/JCS hoặc giá trị không thuộc JSON bị từ chối. Timestamp, đường dẫn tuyệt đối, địa chỉ object, thứ tự filesystem, toolchain và provenance build không đi vào bytes IR.

Reader có thể nhận JSON `/2` hợp lệ dù whitespace/property order đầu vào chưa canonical, rồi kiểm ngữ nghĩa; việc nhận input không canonical không làm cho bytes gốc trở thành canonical. Khi cần digest/so byte, canonicalize theo JCS trước. Exporter của cùng input đã pin phải tạo cùng bytes.

Trong `/2`, các collection structural sau đều là **tập**, không có nghĩa thứ tự: `modules`, mỗi nhóm definitions (`objectTypes`, `values`, `interfaces`, `compositions`), `exports`, `fields`/`fieldSpecs`, `links`, `implements`, và `Composition.members`. Canonical encoder sắp các tập theo key semantic: modules và definitions theo `(identity, version)`; exports theo `(kind, identity, version)`; fields/links theo `name`; `implements` và members theo `(identity, version)`. Mỗi thành phần so chuỗi theo byte UTF-8 không dấu, so tuple theo từng thành phần; duplicate key/member là lỗi, không tự gộp. `/2` hiện không có dãy có vị trí ngữ nghĩa. Nếu một profile tương lai cần thứ tự, schema phải đánh dấu rõ đó là sequence và giữ nguyên order; không đổi âm thầm một tập thành dãy.

**Đối chứng một thuộc tính:** chỉ hoán vị giá trị của `inventory.catalog.exports` trong §7. Đây là đổi duy nhất thuộc tính `exports`; semantics và bytes canonical không đổi vì nó là tập. Một thay đổi `required: true` → `false` trong cùng document không phải reorder: fact đổi và bytes canonical đổi. Không được sắp lại một collection chỉ vì nó tình cờ đang là JSON array nếu hợp đồng tương lai nói vị trí có nghĩa.

## 6. Extension an toàn và diagnostics
Metadata hành vi không phải field core của structural IR: overlay có version riêng `org.codology.behavior/1` cùng quy tắc fail-closed cho behavior reader được đặc tả tại [Hồ sơ IR hành vi](behavior-ir-profile.md). Reader chỉ hiểu structural `/2` tiếp tục có thể bỏ qua extension namespaced an toàn này.

Core fields ngoài tập schema `/2` đã định nghĩa là strict: property lạ ở root hoặc object con bị từ chối. Ngoại lệ duy nhất là `extensions` ở root, một object có key dạng namespace reverse-DNS kèm version, ví dụ `org.example.note/1`; value là JSON bất kỳ. Reader không biết namespace được phép bỏ qua nguyên value. Namespace/version đã biết có thể được consumer extension đọc riêng, không đổi validity của core graph.

Giới hạn an toàn giống nhau ở cả ba reader: toàn bộ document JSON có tối đa 1024 levels object/array, tính cả root và wrapper `extensions`; mức 1024 được chấp nhận, mức 1025 bị từ chối tại container vượt ngưỡng với `invalid_json` cùng `expected`/`actual`. Vì vậy extension vẫn có thể chứa JSON lồng nhau tùy ý trong giới hạn này, và reader core tiếp tục bỏ qua nguyên value của namespace chưa biết.

Một extension chỉ an toàn để bỏ qua khi nó không thay đổi identity/kind/owner/export, edges/closure, field type/presence, cardinality, membership hay bất kỳ fact core nào. Nếu hiểu extension là điều kiện để core document hợp lệ, đó không phải ignorable extension: cần core field/profile version mới. Không bỏ qua property core lạ và không xem mọi unknown top-level field là extension.

Diagnostics có code ổn định và JSON Pointer (RFC 6901) trỏ đúng nơi lỗi; root là pointer rỗng. Khi có thể, giữ definition `identity`, `version`, `kind`, `owner` và `expected`/`actual`. Code tối thiểu phân biệt `invalid_json`, `unsupported_ir_format`, `invalid_document`, `duplicate_identity`, `missing_target`, `wrong_kind`, `not_exported`, `recursive_value_unaddressable`, `unsupported_fact` và lỗi target-specific (ví dụ tên Rust đụng nhau). Message prose có thể khác giữa ngôn ngữ; code/path/facts không được nhập nhằng. Compiler diagnostic nên kèm source declaration field cùng IR pointer khi cả hai tồn tại. Không fallback, không drop-edge và không tự nâng version.

**Đối chứng một thuộc tính:** extension `org.example.note/1` trong §7 có thể bị reader core bỏ qua. Chỉ đổi key đó thành `note` thì key không còn namespace/version hợp lệ và document bị từ chối. Riêng một Link target version chỉ đổi từ `1.0.0` sang `9.9.9` phải trả `missing_target` tại `/objectTypes/0/links/0/target/version`, kèm identity và version yêu cầu/nhận được; không trả Warehouse revision gần nhất.

## 7. Ví dụ hợp lệ và cutover khỏi `/1`

Đây là một tài liệu đầy đủ hợp lệ theo profile `/2`. Product có hai Link riêng biệt, bắt buộc và có cardinality `one`: `warehouse` trỏ đến Warehouse đã export qua module khác, còn `supplier` trỏ đến Supplier đã export trong module sở hữu Product. Ví dụ cũng có hai named Value cùng shape nhưng identity khác, hai anonymous Value inline cùng shape và một named recursive Value. Khối pretty-printed là cách đọc; bytes xuất thật phải theo §5.

```json
{
  "irFormat": "codology.ir.minimal/2",
  "modules": [
    {
      "identity": "inventory.catalog",
      "version": "1.0.0",
      "exports": [
        {"kind": "ObjectType", "identity": "inventory.product", "version": "1.0.0"},
        {"kind": "ObjectType", "identity": "inventory.supplier", "version": "1.0.0"},
        {"kind": "Value", "identity": "inventory.money", "version": "1.0.0"},
        {"kind": "Value", "identity": "inventory.money_alt", "version": "1.0.0"},
        {"kind": "Value", "identity": "inventory.tree_node", "version": "1.0.0"}
      ]
    },
    {
      "identity": "inventory.supply",
      "version": "1.0.0",
      "exports": [
        {"kind": "Composition", "identity": "inventory.supply_heads", "version": "1.0.0"},
        {"kind": "Interface", "identity": "inventory.supply_head", "version": "1.0.0"},
        {"kind": "ObjectType", "identity": "inventory.warehouse", "version": "1.0.0"}
      ]
    }
  ],
  "objectTypes": [
    {
      "identity": "inventory.product",
      "version": "1.0.0",
      "kind": "ObjectType",
      "owner": {"identity": "inventory.catalog", "version": "1.0.0"},
      "keyType": "SKU",
      "fields": [
        {"name": "backup_limit", "type": {"kind": "valueRef", "target": {"identity": "inventory.money_alt", "version": "1.0.0"}}, "required": true, "nullable": false},
        {"name": "credit_limit", "type": {"kind": "valueRef", "target": {"identity": "inventory.money", "version": "1.0.0"}}, "required": true, "nullable": false},
        {"name": "receipt_label", "type": {"kind": "inlineValue", "fields": [{"name": "code", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}]}, "required": false, "nullable": true},
        {"name": "reserve_limit", "type": {"kind": "valueRef", "target": {"identity": "inventory.money", "version": "1.0.0"}}, "required": true, "nullable": false},
        {"name": "shipping_label", "type": {"kind": "inlineValue", "fields": [{"name": "code", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}]}, "required": false, "nullable": true},
        {"name": "tree", "type": {"kind": "valueRef", "target": {"identity": "inventory.tree_node", "version": "1.0.0"}}, "required": true, "nullable": false}
      ],
      "links": [
        {"name": "supplier", "target": {"kind": "ObjectType", "identity": "inventory.supplier", "version": "1.0.0"}, "cardinality": "one", "required": true, "navigable": true, "visibility": "exported"},
        {"name": "warehouse", "target": {"kind": "ObjectType", "identity": "inventory.warehouse", "version": "1.0.0"}, "cardinality": "one", "required": true, "navigable": true, "visibility": "exported"}
      ],
      "implements": []
    },
    {
      "identity": "inventory.supplier",
      "version": "1.0.0",
      "kind": "ObjectType",
      "owner": {"identity": "inventory.catalog", "version": "1.0.0"},
      "fields": [
        {"name": "name", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}
      ],
      "links": [],
      "implements": [{"identity": "inventory.supply_head", "version": "1.0.0"}]
    },
    {
      "identity": "inventory.warehouse",
      "version": "1.0.0",
      "kind": "ObjectType",
      "owner": {"identity": "inventory.supply", "version": "1.0.0"},
      "keyType": "WH",
      "fields": [
        {"name": "name", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}
      ],
      "links": [],
      "implements": [{"identity": "inventory.supply_head", "version": "1.0.0"}]
    }
  ],
  "values": [
    {
      "identity": "inventory.money",
      "version": "1.0.0",
      "kind": "Value",
      "owner": {"identity": "inventory.catalog", "version": "1.0.0"},
      "fields": [
        {"name": "amount", "type": {"kind":"scalar","name":"int"}, "required": true, "nullable": false},
        {"name": "currency", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}
      ]
    },
    {
      "identity": "inventory.money_alt",
      "version": "1.0.0",
      "kind": "Value",
      "owner": {"identity": "inventory.catalog", "version": "1.0.0"},
      "fields": [
        {"name": "amount", "type": {"kind":"scalar","name":"int"}, "required": true, "nullable": false},
        {"name": "currency", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}
      ]
    },
    {
      "identity": "inventory.tree_node",
      "version": "1.0.0",
      "kind": "Value",
      "owner": {"identity": "inventory.catalog", "version": "1.0.0"},
      "fields": [
        {"name": "label", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false},
        {"name": "next", "type": {"kind": "valueRef", "target": {"identity": "inventory.tree_node", "version": "1.0.0"}}, "required": false, "nullable": true}
      ]
    }
  ],
  "interfaces": [
    {
      "identity": "inventory.supply_head",
      "version": "1.0.0",
      "kind": "Interface",
      "owner": {"identity": "inventory.supply", "version": "1.0.0"},
      "fields": [
        {"name": "name", "type": {"kind": "scalar", "name": "str"}, "required": true, "nullable": false}
      ]
    }
  ],
  "compositions": [
    {
      "identity": "inventory.supply_heads",
      "version": "1.0.0",
      "kind": "Composition",
      "owner": {"identity": "inventory.supply", "version": "1.0.0"},
      "contract": {"identity": "inventory.supply_head", "version": "1.0.0"},
      "members": [
        {"identity": "inventory.supplier", "version": "1.0.0"},
        {"identity": "inventory.warehouse", "version": "1.0.0"}
      ]
    }
  ],
  "extensions": {"org.example.note/1": {"purpose": "documentation-only"}}
}
```

| Decision | Valid example | Single-attribute contrast and expected result |
|---|---|---|
| Canonical bytes | JCS of the document above is the unique exporter byte sequence. Pretty whitespace/property order in an input object does not change its canonical re-encoding. | Change only `links[0].required` from `true` to `false`: it is a different structural fact and canonical bytes differ. |
| Module/export closure | `Product.warehouse` resolves to the exact exported Warehouse definition in `inventory.supply`. | Remove only the Warehouse entry from `inventory.supply.exports`: the cross-module Link is rejected as `not_exported`, not emitted as an external edge. |
| Anonymous/reused Values | `receipt_label` and `shipping_label` each contain the same anonymous inline shape; `credit_limit` and `reserve_limit` reuse the exact named Money definition. | Add only `identity` to `receipt_label`'s `inlineValue`: reject, because inline values cannot acquire global identity. |
| Recursive Values | `tree_node.next` is a `valueRef` to the named `inventory.tree_node@1.0.0`; reader checks the exact graph without unfolding it. | Change only that field type's `kind` from `valueRef` to `inlineValue` while retaining its `target`: reject the malformed inline descriptor; recursion cannot be encoded by anonymous expansion. |
| Sets, not sequences | `exports`, fields and links are sets; permuting one array property leaves meaning and JCS bytes unchanged. | Change only a member identity or a field fact, rather than array order: membership/fact changes and the canonical document changes. No `/2` collection has positional semantics. |
| Independent versions | Root profile is `/2`; definition and module versions remain separate `1.0.0` tokens. | Change only `irFormat` to `/1`: `/2` reader rejects it as the different historical contract. |
| Safe extension | `extensions["org.example.note/1"]` is opaque to the core reader and may be skipped. | Rename only that key to `note`: reject because it is not a namespaced, versioned extension key. |
| Actionable diagnostic | Every malformed edge carries an exact JSON Pointer plus identity/version and expected/actual when applicable. | Change only Warehouse target `version` to `9.9.9`: return `missing_target` at `/objectTypes/0/links/0/target/version`, never a nearby revision. |

### Exporting a complete structural document

The author CLI accepts a Python model file exposing `ModuleDeclarations` groups and one or more exact `--root IDENTITY@VERSION` arguments. It writes canonical `/2` bytes to stdout or `--out`:

```bash
uv run python -m codology.author.cli export-structural \
  --model examples/replenishment/model.py \
  --root replenishment.purchase_order@1.0.0
```

The separate `export` command continues to produce historical `/1`.

### Readers and old-profile preservation

The historical `/1` reader surfaces remain exact; the Rust and TypeScript `/2` APIs are additive and keep the two profiles separate.

| Profile | Current consumer/reader | What it does |
|---|---|---|
| `codology.ir.minimal/1` | Rust `native/rust/ir` (`IrDocument::load_str` / `load_bytes`) | Reads only v1; a v2 tag is a wrong-format error. Its tests consume the frozen Corpus A IR and the v1 Warehouse variant in `conformance/ir-minimal`. |
| `codology.ir.minimal/2` | Rust `native/rust/ir` (`StructuralIrDocument::load_str` / `load_bytes`) | Reads strict untrusted `/2` documents, validates exact owners, exports, kinds, dependencies, Link visibility, Interface contracts and Composition membership, then exposes exact identity/version lookup. The standalone `structural-ir-reader` consumer uses the shared hand-authored fixture without Python or a runtime registry. |
| `codology.ir.minimal/1` | TypeScript `native/typescript/ir` (`IrDocument.parse`) | Reads only v1; a v2 tag is a wrong-format error. Its tests consume Corpus A and the v1 `conformance/ir-minimal` manifest/samples. |
| `codology.ir.minimal/2` | TypeScript `native/typescript/ir` (`StructuralIrDocument.parse`) | Reads strict untrusted `/2` documents, validates exact owners, exports, kinds, fields, dependencies, Link visibility, Interface contracts and Composition membership before exact identity/version queries. Its tests and standalone metadata consumer use the shared hand-authored fixture without Python. |
| `codology.ir.minimal/1` | Python `src/codology/model/ir.py` | Produces v1 through `project_ir` / `canonical_ir_bytes`; it is not a general-purpose v1 document reader. |
| `codology.ir.minimal/1` | Python Rust/TypeScript domain generators | `rust_domain_gen.generate` and `ts_domain_gen.generate` consume and validate v1 as generator input; they are not the dynamic IR reader APIs. |
| `codology.ir.minimal/2` | Python `codology.model.module_projection.project_module_boundaries` | Projects only the v2 module/export records for selected roots and their resolved closure; it is not a complete v2 document writer. |
| `codology.ir.minimal/2` | Python `codology.model.object_projection.project_object_values` | Projects linked ObjectType/Value/Interface/Composition slices, including Interface fields, exact `implements` edges and explicit Composition contract/member pins. It remains a partial definition slice used by the complete author-facing exporter. |
| `codology.ir.minimal/2` + `org.codology.behavior/1` | Python `codology.author.compiler_api.export_behavior_ir` | Adds Function, Action and Effect records from exact linked declarations, including typed payload Value refs, ordered dedup fields and Action-to-Effect edges. Non-null Action approvals fail closed; the structural-only API remains unchanged, and no behavior-aware reader/query API is claimed. |
| `codology.ir.minimal/2` | Python `codology.author.compiler_api.export_structural_ir` / `codology export-structural` | Runs Load/Link, projects the complete exact structural closure (including named Values reached through fields), emits compact JCS UTF-8 bytes, and validates the result with the strict Python reader. The shared exporter fixture is also read independently by the Rust and TypeScript `/2` readers. The historical `export` command and v1 generators remain separate. |
| `codology.ir.minimal/2` | Python `codology.model.structural_ir.read_structural_ir` | Reads untrusted `/2` JSON into typed immutable metadata, validates exact owners/dependencies/kinds, interface contracts, composition membership and visibility before query, and offers only exact identity/version lookup. Inputs must be JSON text or UTF-8 bytes; duplicate properties get JSON Pointers, non-JCS numbers and lone surrogates are rejected, and inlineValue nesting beyond 128 levels gets an `invalid_document` pointer diagnostic. It does not reinterpret `/1`. |

Keep historical bytes and expectations unchanged: `conformance/ir-minimal/**`, `conformance/corpus-a/ir/replenishment.ir.json`, the v1 IR documents in `conformance/evolution/fixtures/b/` and `c/`, and checked-in generated source carrying the v1 provenance header. Those are old-profile evidence, not v2 fixtures. A v2 conformance set must be additive and separately pinned; it must not be made to pass by rewriting v1 inputs, oracle expectations, payloads or generated consumer history. The `/1` Rust and TypeScript readers continue to reject `/2`; no automatic reinterpretation, downgrade or fallback is permitted.
