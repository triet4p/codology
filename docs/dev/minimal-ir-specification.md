# Đặc tả tài liệu IR tối thiểu cho lát cắt Replenishment

[← Tài liệu developer](README.md) · [Hồ sơ lát cắt tối thiểu](replenishment-slice-profile.md) · [Kiểm kê cấu trúc công khai 1.0](ir-scope-inventory.md) · [Baseline tương thích 0.1.0](compatibility-baseline-0.1.md) · [Oracle độc lập](oracle-specification.md) · [Sổ đối chiếu IR](../next-roadmap/semantic-model-and-ir.md) · [Sprint 62](../sprint-plans/sprint-62.md)

**Bản chất:** đặc tả hình dạng **tài liệu IR tối thiểu** cho lát cắt Replenishment (documentation/decision record), không phải JSON Schema đã phát hành, không phải wire format, không phải mã nguồn và không thay đổi pipeline. Đây là đầu ra của [S62-T01](../sprint-plans/sprint-62.md), mô tả những gì [S62-T02](../sprint-plans/sprint-62.md) phải chiếu và [S62-T04](../sprint-plans/sprint-62.md) phải đối chứng. Mọi quyết định schema, canonical hóa và bộ đối chứng cuối cùng vẫn nằm ở [§7 sổ đối chiếu IR](../next-roadmap/semantic-model-and-ir.md) và [S62](../sprint-plans/sprint-62.md). Các khối JSON dưới đây là **hình dạng minh họa (JSON-ish)** để phân biệt lớp dữ liệu; tên thuộc tính và encoding byte chuẩn chưa được chốt ([§4 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [S62-T03](../sprint-plans/sprint-62.md)).

**Điểm xuất phát:** mô hình đã qua `Load`/`Link` xác thực ([`src/codology/model/loading.py:load`](../../src/codology/model/loading.py), [`src/codology/model/linking.py:link`](../../src/codology/model/linking.py)) trên khai báo [`examples/replenishment/model.py`](../../examples/replenishment/model.py), lấy `replenishment.product@1.0.0` làm gốc theo [hồ sơ lát cắt §1–§2](replenishment-slice-profile.md). Consumer không có Python (Rust, TypeScript hoặc bộ đọc động) cần hiểu đúng danh tính/owner, các trường số lượng đối chứng và hai quan hệ đúng kiểu mà không đọc mã Python, không mở DB, không đọc grant và không chạy handler ([native-consumption §1, §2](../next-roadmap/native-consumption.md)).

## 1. Căn cứ chiếu và lý do không serialize Snapshot hay Manifest

[`LinkedDefinition`](../../src/codology/model/linking.py) mang `definition`, `hints`, `handler_hints`, `references`; mỗi [`ResolvedReference`](../../src/codology/model/linking.py) mang `owner`, `identity`, `field`, `target`, `raw` — **không** mang `cardinality`, `traversal`, `optionality`. Các thuộc tính đó chỉ nằm trên khai báo [`Link[target, cardinality, traversal, optionality]`](../../src/codology/declarations/primitives.py) trong `ObjectType.links`. Vì vậy bộ thu thập sau Link phải đọc **đồng thời** `ObjectType.links[name]` và `ResolvedReference` tương ứng (`field = "links.<name>"` do [`_link_definition`](../../src/codology/model/linking.py) ghi nhận); không được dựng lại quan hệ từ `Dependency` hay từ tên class ([T01 §2.5, §5](ir-scope-inventory.md), [hồ sơ lát cắt §1 "Biên rõ…"](replenishment-slice-profile.md)).

Hai cấu trúc hiện có không đủ làm IR:

| Cấu trúc hiện có | Có | Không có / mất khi serialize |
|---|---|---|
| [`SnapshotEntry`](../../src/codology/model/snapshot.py) / [`Dependency`](../../src/codology/model/snapshot.py) qua [`_dependency`](../../src/codology/model/snapshot.py) | `identity`, `version`, `owner`, `kind`, `exported`, `dependencies` theo cặp chính xác, `approval`, `permission`, `commit_requirement`, `composition`; tra cứu `Snapshot.lookup` exact | Không có danh sách field, kiểu logic, `FieldSpec`, `keyType`, danh sách `exports` của module; `_dependency` **mất** `cardinality`, `traversal`, `optionality`, giữ tiền tố `links.` và không phân biệt Link với `implements`/`reads`/`calls` ([T01 §2.1–2.5, §5](ir-scope-inventory.md)) |
| [`ArtifactRevision`](../../src/codology/model/manifest.py) / [`PinnedManifest`](../../src/codology/model/manifest.py) (`codology.manifest/1`), [`PinnedReadManifest`](../../src/codology/model/read_manifest.py) (`codology.manifest/2`) | Ghim `(identity, version, kind, digest)` với `digest` là `sha256` của **file nguồn** chứa definition ([`_artifact_digest`](../../src/codology/model/manifest.py)) và độ bao phủ đóng | Không chép field shape hay thuộc tính Link; digest của cả module không mô tả ý nghĩa từng field, và `Product`, `Warehouse`, `Supplier` cùng nằm trong `examples/replenishment/model.py` nên có cùng digest nguồn ([T01 §2.2, §2.4, §2.5](ir-scope-inventory.md), [sổ đối chiếu §1](../next-roadmap/semantic-model-and-ir.md)) |

**Hệ quả:** tài liệu IR là biểu diễn mới lấy từ mô hình đã Link, không phải dump Snapshot, không phải manifest và không phải payload; nó không mang mã thực thi, credential, grant sống, session, connection hay quyết định host ([sổ đối chiếu §6](../next-roadmap/semantic-model-and-ir.md), [T01 §5](ir-scope-inventory.md), [T02 §1.3, §4](compatibility-baseline-0.1.md)).

## 2. Nhận diện tài liệu và version định dạng IR

| Quy tắc | Đặc tả | Nguồn |
|---|---|---|
| Trường nhận diện | Mọi tài liệu IR phải mang một **trường version định dạng IR riêng**, ví dụ minh họa `"irFormat": "codology.ir.minimal/1"`. Thành phần `/1` là **version của định dạng tài liệu**, không lấy từ framework `0.1.0`, không lấy từ `Product@1.0.0`, không trùng `codology.manifest/1` hay `codology.manifest/2`, và không quyết định wire version. | [§4 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [S62-T01](../sprint-plans/sprint-62.md), [T02 §2](compatibility-baseline-0.1.md), [hồ sơ lát cắt §1](replenishment-slice-profile.md) |
| Đổi version định dạng | Đổi ngữ nghĩa hoặc cách biểu diễn của fact (thêm/bớt thuộc tính bắt buộc, đổi cấu trúc Link, đổi cách mã hóa biểu thức) phải cấp **version định dạng IR mới** dù mô hình sản phẩm vẫn là `Product@1.0.0`. Tên public cuối cùng của định dạng 1.0 chưa chốt (S67/S71). | [§4, §7 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [S67](../sprint-plans/sprint-67.md), [S71](../sprint-plans/sprint-71.md) |
| Nhận diện definition | Dùng cặp `(identity, version)` + `kind` + `owner` do metadata khai tường minh ([`ObjectType._freeze(require_identity=True)`](../../src/codology/declarations/primitives.py), [`Module`](../../src/codology/declarations/primitives.py), [`_check_group`](../../src/codology/model/loading.py), [`DefinitionKey`](../../src/codology/model/snapshot.py)). **Cấm** dùng tên class Python nội bộ (`Product`, `Warehouse`, `Replenishment`, `SupplyHead`, …), `__qualname__`, đường dẫn import, thứ tự xuất hiện hay hình dạng field làm danh tính hoặc khóa tra cứu. Đổi tên class mà giữ `identity`/`version` vẫn là cùng definition; đổi `identity` là definition khác. | [T01 §2.1, §2.2, §5](ir-scope-inventory.md), [hồ sơ lát cắt §1, §3](replenishment-slice-profile.md), [S62-T01](../sprint-plans/sprint-62.md) |
| Nhận diện phiên bản | Tra cứu **exact** `(identity, version)` ([`Snapshot.lookup`](../../src/codology/model/snapshot.py)); **cấm `latest`**, cấm fallback theo identity hoặc theo "gần nhất", cấm tự nâng/hạ version. | [§5 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [T02 §2, §3.3](compatibility-baseline-0.1.md), [oracle O1.4](oracle-specification.md) |
| Từ chối khi không hiểu | Trường `irFormat` vắng, không được hỗ trợ hoặc không khớp → **từ chối có đường dẫn và version đã nhận**; không đoán định dạng từ manifest, không bỏ qua extension không rõ nghĩa, không rơi về `string`, `any`, `object` hay kiểu chung suy từ shape. | [§5 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [hồ sơ lát cắt §4, §5.1](replenishment-slice-profile.md) |

Tên `kind` trong tài liệu là nhãn kind công khai của định danh (`ObjectType`, `Interface`, `Composition`, `Module`, tương ứng phân loại của [`definition_kind`](../../src/codology/model/snapshot.py)), **không** phải tên class Python của definition cụ thể. `owner` là cặp `(identity, version)` của `Module`, không phải module path của Python ([T01 §2.1](ir-scope-inventory.md)).

## 3. Tập facts bắt buộc của lát cắt (C1) và kiểu logic (C5)

Mọi giá trị dưới đây lấy từ [`examples/replenishment/model.py`](../../examples/replenishment/model.py) và được [hồ sơ lát cắt §1–§2](replenishment-slice-profile.md) chốt.

| Nhóm fact | Giá trị cam kết | Nguồn `file:symbol` và cửa xác thực |
|---|---|---|
| Gốc | `identity = "replenishment.product"`, `version = "1.0.0"`, `kind = ObjectType`, `owner = "replenishment.catalog@1.0.0"` | [`examples/replenishment/model.py:PRODUCT`](../../examples/replenishment/model.py), `:Product`, `:Replenishment`, `:DEFINITIONS`, `:REPLENISHMENT_GROUP`; [`src/codology/declarations/primitives.py:ObjectType`](../../src/codology/declarations/primitives.py); [`src/codology/model/loading.py:load`](../../src/codology/model/loading.py), `:_check_group`; [`src/codology/model/snapshot.py:DefinitionKey`](../../src/codology/model/snapshot.py) |
| Module / exports | `replenishment.catalog@1.0.0` sở hữu `Product`, `Warehouse`, `Supplier`, `SupplyHead`, `SupplyHeads`; cả năm nằm trong `Replenishment.exports` (module còn xuất thêm hai `Function` thuộc S68). `owner` do `ModuleDeclarations` + `Module` xác lập khi `load`, không suy từ import path. | [`examples/replenishment/model.py:Replenishment`](../../examples/replenishment/model.py), `:REPLENISHMENT_GROUP`; [`src/codology/declarations/primitives.py:Module`](../../src/codology/declarations/primitives.py), `:Module.is_exported`; [`src/codology/model/linking.py:_check_export`](../../src/codology/model/linking.py); [T01 §2.1](ir-scope-inventory.md) |
| Trường số lượng và tên | `name: str`, `on_hand: int`, `reserved_stock: int`, `target_stock: int` trên `Product`; **`target_stock` bắt buộc giữ** cùng `on_hand`, `reserved_stock`, `name` | [`examples/replenishment/model.py:Product`](../../examples/replenishment/model.py), `:shortage_quantity`; đối chứng runtime [`examples/replenishment/action.py:PlacePurchaseOrderFromProposal`](../../examples/replenishment/action.py); [`src/codology/model/loading.py:_check_fields`](../../src/codology/model/loading.py), [`src/codology/model/linking.py:_resolve_hints`](../../src/codology/model/linking.py); [oracle O1.1, O1.5](oracle-specification.md), [S72-T07](../sprint-plans/sprint-72.md) |
| Link kho (bắt buộc) | `name = "warehouse"`, `target = {kind: ObjectType, identity: "replenishment.warehouse", version: "1.0.0"}`, `cardinality = "one"`, `required = true`, `navigable = true`, `visibility = exported` | [`examples/replenishment/model.py:Product.warehouse`](../../examples/replenishment/model.py), `:Warehouse`, `:WAREHOUSE`; [`src/codology/declarations/primitives.py:Link`](../../src/codology/declarations/primitives.py); [`src/codology/model/linking.py:_link_definition`](../../src/codology/model/linking.py) (`field = "links.warehouse"`), `:_resolve_target`, `:_check_kind`, `:_check_export`, `:ResolvedReference`; [T01 §2.5](ir-scope-inventory.md) |
| Link nhà cung cấp (bắt buộc) | `name = "supplier"`, `target = {kind: ObjectType, identity: "replenishment.supplier", version: "1.0.0"}`, `cardinality = "one"`, `required = true`, `navigable = true`, `visibility = exported` | [`examples/replenishment/model.py:Product.supplier`](../../examples/replenishment/model.py), `:Supplier`, `:SUPPLIER`; cùng cơ chế `_link_definition` ở trên; [hồ sơ lát cắt §2 "Giữ cả hai Link"](replenishment-slice-profile.md) |
| Hợp đồng và thành viên nền | `replenishment.supply_head@1.0.0` (`Interface`) với `name = Field(str, required=True, nullable=False)`; `Warehouse.implements = (SupplyHead,)`, `Supplier.implements = ("replenishment.supply_head@1.0.0",)`; `replenishment.supply_heads@1.0.0` (`Composition`) pin `contract = SupplyHead@1.0.0`, `members = [Warehouse@1.0.0, Supplier@1.0.0]` đúng tập | [`examples/replenishment/model.py:HEAD_NAME`](../../examples/replenishment/model.py), `:SupplyHead`, `:Warehouse.implements`, `:Supplier.implements`, `:SupplyHeads`; [`src/codology/model/linking.py:_check_interface_conformance`](../../src/codology/model/linking.py), `:_check_composition_members`; [`src/codology/model/snapshot.py:CompositionView`](../../src/codology/model/snapshot.py); [T01 §2.6, §2.7](ir-scope-inventory.md) |

**Kiểu logic (C5).** Tài liệu IR ghi **tên kiểu logic đã khai** của field: `int` cho `on_hand`, `reserved_stock`, `target_stock`; `str` cho `name`. Với `HEAD_NAME` (`Warehouse.name`, `Supplier.name`, `SupplyHead.name`), metadata `FieldSpec` được khai tường minh: `required = true`, `nullable = false`, `unit` không khai. Với bốn field khai bằng annotation thuần trên `Product`, Load/Link **chưa** sinh `required`/`nullable`/`unit` tường minh ([T01 §2.4](ir-scope-inventory.md)): IR không tự gán các giá trị này, đồng thời vẫn bắt buộc cả bốn field **có mặt** như fact của lát cắt ([hồ sơ lát cắt §5.1](replenishment-slice-profile.md)). `Product` không khai `keyType`; IR không bịa `keyType` ([hồ sơ lát cắt §4](replenishment-slice-profile.md), [T01 §4.2](ir-scope-inventory.md)).

> **Chưa quyết định — thuộc [S69](../sprint-plans/sprint-69.md), không được tự chọn ở đây:** cách mã hóa wire của `int` (có dùng **Int64 dạng chuỗi thập phân** hay không), grammar dấu/số 0 đầu và miền biên Int64; biểu diễn Decimal/Money/`unit`; bốn tổ hợp `required`/`optional` × `nullable`/non-null (`missing` vs `null` vs giá trị); dạng wire của typed ref và kiểm khóa trùng nhưng sai kind/version; collection và policy field lạ ([S69 bảng đối chứng public](../sprint-plans/sprint-69.md), [S69-T01, S69-T02](../sprint-plans/sprint-69.md), [oracle §5](oracle-specification.md), [T02 §2, §4](compatibility-baseline-0.1.md)). Không suy các quyết định này từ codec SQLite, `VersionedRef` in-process hay manifest ([`src/codology/read/query.py:VersionedRef`](../../src/codology/read/query.py), [T02 §4](compatibility-baseline-0.1.md)).

## 4. Biên export, bao đóng dependency và dừng fail-closed

**Phạm vi một tài liệu tối thiểu** là gốc `Product@1.0.0` cộng **bao đóng dependency bắt buộc**, tự chứa trong một tài liệu ([hồ sơ lát cắt §2, §6](replenishment-slice-profile.md)):

1. `replenishment.catalog@1.0.0` (`Module`) với `exports` của các definition thuộc bao đóng (năm mục nêu ở §3); danh sách `exports` đầy đủ của module và chính sách đóng gói liên module còn mở ở [S67](../sprint-plans/sprint-67.md) ([§3 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [T01 §2.1](ir-scope-inventory.md)).
2. `replenishment.product@1.0.0` (`ObjectType`) với đủ bốn field và **cả hai** Link `warehouse`, `supplier`.
3. `replenishment.warehouse@1.0.0`, `replenishment.supplier@1.0.0` (`ObjectType`) — đích của hai Link bắt buộc.
4. `replenishment.supply_head@1.0.0` (`Interface`) và `replenishment.supply_heads@1.0.0` (`Composition`) — giải thích vì sao hình dạng `name` không quyết định đích và không được suy membership ([hồ sơ lát cắt §2, §3](replenishment-slice-profile.md)).

**Quy tắc biên:** với mọi cạnh (`links.*`, `implements`, `composition.contract`, `composition.member`), đích phải có mặt trong tài liệu, khớp **exact** `(identity, version)`, đúng `kind`, đúng `owner` và thỏa visibility `exports` ([`_resolve_target`](../../src/codology/model/linking.py), [`_check_kind`](../../src/codology/model/linking.py), [`_check_export`](../../src/codology/model/linking.py) → `NotExported` cho cạnh liên module tới đích không export). Không được bỏ một điều kiện `required`, không được thay đích bằng `SupplyHead` (`Interface`), `SupplyHeads` (`Composition`) hay definition có cùng shape, và không được lược bỏ cạnh không biểu diễn được để "demo gọn" ([hồ sơ lát cắt §2, §4](replenishment-slice-profile.md), [S62 rủi ro](../sprint-plans/sprint-62.md)).

| Nhóm vi phạm → **DỪNG** export/đọc (không tự sửa) | Ví dụ trên lát cắt | Cửa dừng / kỳ vọng |
|---|---|---|
| Đích vắng, sai `(identity, version)`, tra `latest` | Hỏi `replenishment.warehouse@1.1.0`; bỏ `Supplier@1.0.0` khỏi tài liệu; `warehouse` trỏ `replenishment.supplier@1.0.0` | [`_resolve_target`](../../src/codology/model/linking.py), [`_resolve_pinned_target`](../../src/codology/model/linking.py) → `UnresolvedReference`; [`Snapshot.lookup`](../../src/codology/model/snapshot.py) → `UnknownDefinition`; [oracle O1.2, O1.4](oracle-specification.md) |
| Sai `kind` của đích | Đặt `SupplyHead` (`Interface`) hoặc `SupplyHeads` (`Composition`) làm đích Link | [`_check_kind(target, (ObjectType,))`](../../src/codology/model/linking.py) → `WrongKind`; [T01 §2.5](ir-scope-inventory.md), [oracle O1.3](oracle-specification.md) |
| Retarget cùng shape / cùng khóa | Đổi `Product.warehouse` sang `Supplier@1.0.0` dù cả hai là `ObjectType`, cùng `name: str`, cùng implements `SupplyHead`, cùng nằm `SupplyHeads.members` | [`_check_kind`](../../src/codology/model/linking.py) **không** chặn riêng ca này; chỉ **tên Link + cặp đích `(identity, version)` chính xác** trong IR và typed ref ở lớp sau mới chặn ([hồ sơ lát cắt §3](replenishment-slice-profile.md), [oracle O2.4](oracle-specification.md)) |
| Mất thuộc tính hoặc field bắt buộc | Thiếu `target_stock`/`on_hand`/`reserved_stock`/`name`; thiếu một trong hai Link; hạ `required`, đổi `navigable` sang `internal`, đổi `cardinality`; mất `identity`/`version`/`owner`/`kind` hoặc `irFormat` | Dừng có đường dẫn, không mặc định `0`, không Link rỗng, không suy `FieldSpec`; [hồ sơ lát cắt §5.1](replenishment-slice-profile.md), [oracle O1.5](oracle-specification.md), [§5 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md) |
| Trùng danh tính, vượt exports, sai hợp đồng nền | Trùng `(identity, version)`; đích ngoài `exports` của owner khác; `implements` trỏ `SupplyHead@1.1.0`; `FieldSpec` lệch; member không implements contract hoặc tự thêm implementer thứ ba vào `SupplyHeads.members` | [`DuplicateIdentity`](../../src/codology/model/loading.py), [`NotExported`](../../src/codology/model/linking.py), [`_check_interface_conformance`](../../src/codology/model/linking.py), [`_check_composition_members`](../../src/codology/model/linking.py); [T01 §2.6, §2.7](ir-scope-inventory.md) |
| Định dạng IR / extension không hiểu | `irFormat` sai hoặc vắng; thuộc tính bắt buộc lạ/mất; extension không rõ nghĩa | Từ chối nêu đường dẫn + version; không rơi về kiểu chung; [§5 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [hồ sơ lát cắt §5.1](replenishment-slice-profile.md) |
| Suy hành vi / quyền từ metadata | Gọi `shortage_quantity`, tính `available_stock`, suy grant hay tồn tại bản ghi từ `Link`/`permission` | Ngoài biên IR: [§6 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [hồ sơ lát cắt §4, §5.1](replenishment-slice-profile.md), [S71 bốn lớp](../sprint-plans/sprint-71.md) |

**Nguyên tắc tài liệu hợp lệ:** một đồ thị có bất kỳ dòng nào ở bảng trên **không được trình bày, xuất hoặc đọc như một tài liệu IR hợp lệ** — compiler dừng trước khi phát hành bytes, reader từ chối trước khi dùng. Chẩn đoán phải phân biệt lỗi tài liệu, lỗi tham chiếu và lỗi đích, kèm đường dẫn/field, identity/version, giá trị kỳ vọng và giá trị nhận được ([§5 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md), [hồ sơ lát cắt §5.1](replenishment-slice-profile.md)).

## 5. Ca đối chứng phân biệt bốn lớp cho cùng `Product`

Bốn khối dưới đây mô tả **cùng một `replenishment.product@1.0.0`** ở bốn lớp khác nhau; trộn lớp nào với lớp nào đều làm mất hoặc giả tạo fact.

### 5.1 Tài liệu IR tối thiểu (lớp định nghĩa — mục tiêu của đặc tả này)

```jsonc
{
  "irFormat": "codology.ir.minimal/1",     // version định dạng IR, KHÔNG phải Product@1.0.0
  "modules": [
    {
      "identity": "replenishment.catalog", "version": "1.0.0",
      "exports": [                          // tập mục thuộc bao đóng lát cắt
        {"identity": "replenishment.product",     "version": "1.0.0", "kind": "ObjectType"},
        {"identity": "replenishment.warehouse",   "version": "1.0.0", "kind": "ObjectType"},
        {"identity": "replenishment.supplier",    "version": "1.0.0", "kind": "ObjectType"},
        {"identity": "replenishment.supply_head", "version": "1.0.0", "kind": "Interface"},
        {"identity": "replenishment.supply_heads","version": "1.0.0", "kind": "Composition"}
      ]
    }
  ],
  "objectTypes": [
    {
      "identity": "replenishment.product", "version": "1.0.0", "kind": "ObjectType",
      "owner": {"identity": "replenishment.catalog", "version": "1.0.0"},
      "exported": true,
      "fields": [                           // kiểu LOGIC, không phải wire encoding
        {"name": "name",           "logicalType": "str"},
        {"name": "on_hand",        "logicalType": "int"},
        {"name": "reserved_stock", "logicalType": "int"},
        {"name": "target_stock",   "logicalType": "int"}
      ],
      "links": [
        {
          "name": "warehouse",
          "target": {"kind": "ObjectType", "identity": "replenishment.warehouse", "version": "1.0.0"},
          "cardinality": "one", "required": true, "navigable": true, "visibility": "exported"
        },
        {
          "name": "supplier",
          "target": {"kind": "ObjectType", "identity": "replenishment.supplier", "version": "1.0.0"},
          "cardinality": "one", "required": true, "navigable": true, "visibility": "exported"
        }
      ]
    },
    {
      "identity": "replenishment.warehouse", "version": "1.0.0", "kind": "ObjectType",
      "owner": {"identity": "replenishment.catalog", "version": "1.0.0"}, "exported": true,
      "fields": [{"name": "name", "logicalType": "str", "required": true, "nullable": false}],
      "implements": [{"identity": "replenishment.supply_head", "version": "1.0.0"}]
    },
    {
      "identity": "replenishment.supplier", "version": "1.0.0", "kind": "ObjectType",
      "owner": {"identity": "replenishment.catalog", "version": "1.0.0"}, "exported": true,
      "fields": [{"name": "name", "logicalType": "str", "required": true, "nullable": false}],
      "implements": [{"identity": "replenishment.supply_head", "version": "1.0.0"}]
    }
  ],
  "interfaces": [
    {
      "identity": "replenishment.supply_head", "version": "1.0.0", "kind": "Interface",
      "owner": {"identity": "replenishment.catalog", "version": "1.0.0"}, "exported": true,
      "fieldSpecs": [{"name": "name", "logicalType": "str", "required": true, "nullable": false}]
    }
  ],
  "compositions": [
    {
      "identity": "replenishment.supply_heads", "version": "1.0.0", "kind": "Composition",
      "owner": {"identity": "replenishment.catalog", "version": "1.0.0"}, "exported": true,
      "contract": {"identity": "replenishment.supply_head", "version": "1.0.0"},
      "members": [
        {"identity": "replenishment.warehouse", "version": "1.0.0"},
        {"identity": "replenishment.supplier", "version": "1.0.0"}
      ]
    }
  ]
}
```

Tài liệu này trả lời được: `Product` do ai sở hữu, có những field logic nào, hai Link tên gì, bắt buộc/điều hướng thế nào và trỏ đúng đích nào; vì sao `Supplier` cùng shape không thay được `warehouse`. Nó **không** trả lời khóa kho nào tồn tại, người dùng có quyền đọc hay `target_stock` tại thời điểm đặt đơn là bao nhiêu ([§4 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md)).

### 5.2 Payload (lớp dữ liệu instance / wire — chưa chốt ở S69)

```jsonc
{
  "definition": {"identity": "replenishment.product", "version": "1.0.0"},
  "fields": {                               // GIÁ TRỊ một instance, minh họa
    "name": "Atlas", "on_hand": 12, "reserved_stock": 3, "target_stock": 10
  },
  "links": {
    "warehouse": {"target": {"identity": "replenishment.warehouse", "version": "1.0.0"}, "key": "WH-01"},
    "supplier":  {"target": {"identity": "replenishment.supplier",  "version": "1.0.0"}, "key": "SU-01"}
  }
}
```

> Các literal số (`12`, `3`, `10`) và dạng `key` ở trên **chỉ để phân biệt lớp payload với lớp định nghĩa**, không phải wire contract: S69 mới chốt Int64 dạng chuỗi thập phân, bốn trạng thái presence và dạng typed ref (`Supplier` cùng giá trị khóa vẫn phải bị từ chối ở vị trí `warehouse`) ([S69](../sprint-plans/sprint-69.md), [oracle O2.3, O2.4, O2.5](oracle-specification.md)). Payload không chứa `irFormat`, `exports`, danh sách field hay thuộc tính Link; `available_stock` là dẫn xuất khi chạy, không phải field ([hồ sơ lát cắt §4](replenishment-slice-profile.md)).

### 5.3 Manifest ghim revision (lớp thực thi — [`codology.manifest/1`](../../src/codology/model/manifest.py))

```jsonc
{
  "format": "codology.manifest/1",        // PinnedManifest.manifest_format khi serialize
  "root": {
    "identity": "replenishment.place_purchase_order_from_proposal", "version": "1.0.0",
    "kind": "Action", "digest": "sha256:<digest file nguồn>"
  },
  "ontology": [
    {"identity": "replenishment.product", "version": "1.0.0", "kind": "ObjectType",
     "digest": "sha256:<digest file nguồn>"}
  ]
}
```

`digest` là `sha256` của **file nguồn** đã nạp ([`_artifact_digest`](../../src/codology/model/manifest.py)), ký hiệu `<digest file nguồn>` ở trên là ký hiệu minh họa, không phải giá trị cần chép; `Product`, `Warehouse`, `Supplier` cùng nằm trong `examples/replenishment/model.py` nên chia sẻ digest đó. [`PinnedManifest`](../../src/codology/model/manifest.py) và [`PinnedReadManifest`](../../src/codology/model/read_manifest.py) (`codology.manifest/2`) chỉ ghim revision để thực thi/đọc có kiểm soát: **không** có field, kiểu logic, `cardinality`/`required`/`navigable`, `owner` hay `exports` ([T01 §2.1, §2.4, §2.5](ir-scope-inventory.md), [T02 §2, §4](compatibility-baseline-0.1.md)).

### 5.4 Snapshot (góc nhìn in-process đã xuất bản — [`SnapshotEntry`](../../src/codology/model/snapshot.py))

```jsonc
{
  "entries": {
    "replenishment.product@1.0.0": {
      "identity": "replenishment.product", "version": "1.0.0", "owner": "replenishment.catalog",
      "kind": "ObjectType", "exported": true,
      "approval": null, "permission": null, "commit_requirement": null,
      "dependencies": [
        {"field": "links.warehouse", "target_identity": "replenishment.warehouse",
         "target_version": "1.0.0", "target_owner": "replenishment.catalog", "target_kind": "ObjectType"},
        {"field": "links.supplier", "target_identity": "replenishment.supplier",
         "target_version": "1.0.0", "target_owner": "replenishment.catalog", "target_kind": "ObjectType"}
      ]
    }
  }
}
```

[`_dependency`](../../src/codology/model/snapshot.py) chỉ giữ `field` (kèm tiền tố `links.`), `target_identity`, `target_version`, `target_owner`, `target_kind`; từ mục này **không** đọc được tên danh sách field, `target_stock`, `one`/`required`/`navigable`, hay sự phân biệt giữa cạnh Link với `implements`/`reads`/`calls` ([T01 §2.4, §2.5, §3, §5](ir-scope-inventory.md), [hồ sơ lát cắt §1 "Biên rõ…"](replenishment-slice-profile.md)).

| Câu hỏi đối chứng | IR tối thiểu | Payload | Manifest | Snapshot |
|---|---|---|---|---|
| `Product` do module nào sở hữu, export những gì? | Có (`modules[].exports`, `owner`) | Không | Không | Chỉ cờ `exported`, không danh sách `exports` |
| Có `target_stock` và kiểu logic `int`? | Có | Có **giá trị** một instance, không định nghĩa kiểu | Không | Không |
| `warehouse` vs `supplier`: tên, đích, `one`/`required`/`navigable`? | Có, đầy đủ | Chỉ giá trị ref của một instance | Không | Chỉ `field = "links.<tên>"` + đích; mất thuộc tính Link |
| Dùng để sinh gói domain không cần Python? | Có (sau kiểm IR) | Không (là dữ liệu) | Không (là ghim revision) | Không (thiếu facts bắt buộc) |

## 6. Phần chưa chốt và mốc mở rộng

| Mốc | Phần chưa quyết định / chưa hỗ trợ | Điểm tựa |
|---|---|---|
| [S62-T03](../sprint-plans/sprint-62.md) | Encoding JSON chuẩn, thứ tự khóa/tập, dãy có vị trí và byte canonical; không đưa timestamp/provenance máy build vào bytes chuẩn | [S62-T03](../sprint-plans/sprint-62.md), [§5 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md) |
| [S67](../sprint-plans/sprint-67.md) | Hồ sơ cấu trúc đầy đủ: `exports` và đóng gói liên module, Value ẩn danh, `unit`/`keyType`/biến thể `required`/`nullable`, Link `many`/`internal`/`optional`, Interface/Composition đầy đủ, ba bộ đọc | [hồ sơ lát cắt §5.2](replenishment-slice-profile.md), [T01 §4.2–4.3](ir-scope-inventory.md), [§3, §7 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md) |
| [S68](../sprint-plans/sprint-68.md) | `Function` `params`/`result`/`reads`/`calls`/`dependency`/`permission`, Action/Effect/`CommitRequirement`/Approval; IR không chạy handler và không cấp quyền | [hồ sơ lát cắt §4, §5.2](replenishment-slice-profile.md), [§6 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md) |
| [S69](../sprint-plans/sprint-69.md) | Wire chính xác: Int64 dạng chuỗi thập phân, Decimal/Money/`unit`, bốn tổ hợp presence, typed ref sai kind/version cùng khóa, codec ba ngôn ngữ | [S69](../sprint-plans/sprint-69.md), [T02 §2, §4](compatibility-baseline-0.1.md), [oracle §5](oracle-specification.md) |
| [S70](../sprint-plans/sprint-70.md), [S71](../sprint-plans/sprint-71.md), [S72](../sprint-plans/sprint-72.md) | Sinh gói domain Rust/TypeScript; JSON Schema + CLI validator và tách bốn lớp IR/schema/CLI/host; semantic diff có chiều (`target_stock` → `reorder_target` là breaking) | [hồ sơ lát cắt §5.2](replenishment-slice-profile.md), [S72-T07](../sprint-plans/sprint-72.md) |

**Trạng thái tài liệu:** đặc tả mới cho [S62-T01](../sprint-plans/sprint-62.md). Không thay đổi mã nguồn, không phát hành schema hay wire, không chạy pipeline; các nhóm lỗi ở §4 và kỳ vọng [oracle O1.x](oracle-specification.md) là hợp đồng cần kiểm cho [S62-T02…T04](../sprint-plans/sprint-62.md), không phải kết quả chạy mới.
