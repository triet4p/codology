# Kiểm kê cấu trúc công khai cho hợp đồng IR 1.0

[← Tài liệu developer](README.md) · [Sổ đối chiếu IR](../next-roadmap/semantic-model-and-ir.md) · [Định hướng 1.0.0, §5](../next-roadmap/index.md) · [Kế hoạch Sprint 61](../sprint-plans/sprint-61.md)

**Mục đích:** đối chiếu từng nhóm cấu trúc trong [sổ đối chiếu độ đầy đủ](../next-roadmap/semantic-model-and-ir.md) tới nguồn khai báo Python, những gì Load/Link thực sự xác lập, những gì `Snapshot`/`Manifest` còn thiếu, hình dạng và reader dự kiến của IR, và một ca phân biệt cho mỗi nhóm. Tài liệu này là **kiểm kê thiết kế**, không phải schema IR đã phát hành, không đổi code hay toolchain, và không mặc định lát cắt Replenishment đã bao phủ toàn bộ 1.0.

**Nguồn đối chiếu:** [sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md) · [định hướng §5](../next-roadmap/index.md) · [quickstart Replenishment](replenishment-quickstart.md) · [khai báo `model.py`](../../examples/replenishment/model.py) · [khai báo `action.py`](../../examples/replenishment/action.py) · [declarations](declarations.md) · [Sprint 61 T01](../sprint-plans/sprint-61.md). Mã nguồn tham chiếu: [`declarations/primitives.py`](../../src/codology/declarations/primitives.py), [`declarations/behavior.py`](../../src/codology/declarations/behavior.py), [`declarations/annotations.py`](../../src/codology/declarations/annotations.py), [`declarations/handler.py`](../../src/codology/declarations/handler.py), [`model/loading.py`](../../src/codology/model/loading.py), [`model/linking.py`](../../src/codology/model/linking.py), [`model/snapshot.py`](../../src/codology/model/snapshot.py), [`model/manifest.py`](../../src/codology/model/manifest.py), [`model/read_manifest.py`](../../src/codology/model/read_manifest.py).

Quy ước trích dẫn `đường_dẫn:symbol` dùng tên lớp/hàm/attrs nguồn; mọi symbol đều nằm trong các file đã liệt kê ở trên. "Phủ Replenishment" ở đây tính cả [`model.py`](../../examples/replenishment/model.py) lẫn [`action.py`](../../examples/replenishment/action.py) và [quickstart](replenishment-quickstart.md), nhưng **không** tính các ví dụ khác như `conditional_approval` hay `domain_read`.

## 1. Truy vết chuỗi công khai (C1)

Sợi dây chung mà mọi nhóm phải truy được: **owner** do `ModuleDeclarations` + `Module` xác lập → **exports** do `Module.exports` và `Module.is_exported` xác lập → **identity/version** do `Declaration` khai tường minh, không suy từ tên class → **cấu trúc dữ liệu** (field, Value, Link) → **interface/composition** → **hành vi/quản trị** (Function, Action, Effect, Approval, permission). Bảng dưới đây truy sợi dây đó cho cả mười nhóm của §3; chi tiết từng nhóm nằm ở mục 2.

| Nhóm §3 | Owner → exports | identity / version | Cấu trúc dữ liệu | Interface / Composition | Hành vi / Quản trị |
|---|---|---|---|---|---|
| Module và exports | `src/codology/declarations/primitives.py:Module`, `src/codology/model/loading.py:ModuleDeclarations`, `examples/replenishment/model.py:Replenishment`/`PurchaseOrderCatalog`, `examples/replenishment/action.py:ReplenishmentOrder` → `Module.exports`, `Module.is_exported` | `Module` bắt buộc identity/version (`src/codology/model/loading.py:_check_group`) | `src/codology/model/loading.py:LoadedModule.exports` giữ danh sách export; `SnapshotEntry.exported` chỉ là cờ | Chủ sở hữu của mọi exports, gồm `SupplyHead`, `SupplyHeads` | Không mang handler; `src/codology/model/linking.py:_check_export` chặn cạnh vượt exports |
| ObjectType | `src/codology/model/loading.py:load` gán `LoadedDefinition.owner` từ nhóm → `Module.is_exported` | `src/codology/declarations/primitives.py:ObjectType._freeze(require_identity=True)`; `examples/replenishment/model.py:PRODUCT` v.v. | `keyType`, `properties`, `fieldSpecs`, `links` (`src/codology/declarations/primitives.py:ObjectType`) | `implements` → `Interface`, `Composition.members` → `ObjectType` | Đích của `Action.reads`/`writes`, `ObjectRef[...]`, `Link[...]`; không có quyền riêng |
| Value | `src/codology/model/loading.py:load`; `examples/replenishment/action.py:ReplenishmentOrder` xuất `PurchaseOrderSubmissionPayload` | `src/codology/declarations/primitives.py:Value._freeze(require_identity=False)`: identity/version **tùy chọn** | `properties` (`src/codology/declarations/annotations.py:raw_annotations`), `FieldSpec` | Không có `implements`, không có khóa | `Function.result`, `Effect.payload`; không có handler |
| Field | Thuộc owner của definition chứa nó; export theo definition đó | Không có identity riêng; nằm trong `Declaration.properties` / `fieldSpecs` | `src/codology/declarations/primitives.py:FieldSpec`, `Field` (logical_type, required, nullable, unit) | `src/codology/model/linking.py:_check_interface_conformance` so khớp `FieldSpec` chính xác | `src/codology/model/linking.py:_check_handler` khớp annotation handler với `params`; không suy default/coercion |
| Link | `src/codology/model/loading.py:load` gán owner; `src/codology/model/linking.py:_check_export` kiểm đích liên module | Đích là cặp `(identity, version)` đã phân giải, không phải tên class | `src/codology/declarations/primitives.py:Link[target, cardinality, traversal, optionality]` trong `ObjectType.links` | `_check_kind(target, (ObjectType,))`: Interface/Composition không phải đích Link | `examples/replenishment/binding.py:LinkBinding` là mapping vật lý của host, **không** phải ngữ nghĩa IR |
| Interface và `implements` | `examples/replenishment/model.py:Replenishment` xuất `SupplyHead` | `src/codology/declarations/primitives.py:Interface._freeze(require_identity=True)`; `SUPPLY_HEAD` | `fieldSpecs` chỉ pin shape; `src/codology/model/loading.py:_check_interface_fields` cấm behavior/link/key | `ObjectType.implements` pin `identity@version`; `Composition.contract` pin Interface | Không có `permission`, `calls`, `effects` |
| Composition | `examples/replenishment/model.py:Replenishment` xuất `SupplyHeads` | `src/codology/declarations/primitives.py:Composition._freeze(require_identity=True)`; `SUPPLY_HEADS` | Không có field/behavior (`src/codology/model/loading.py:_check_composition_fields`) | `contract` + tập `members` chính xác; `src/codology/model/linking.py:_check_composition_members` | `src/codology/declarations/behavior.py:Function.dependency` pin đúng một Composition; `src/codology/model/read_manifest.py:PinnedReadManifest` ghim read closure |
| Function | `examples/replenishment/model.py:Replenishment` xuất `ReplenishmentQuantity`, `AvailableStockShortage` | `src/codology/declarations/behavior.py:Function._freeze(require_identity=True)` | `params` (`properties`), `result`, `reads` | `dependency` → Composition | `permission`, `calls`, handler chỉ đọc; cấm `writes`/`approval`/`effects` |
| Action | `examples/replenishment/action.py:ReplenishmentOrder` xuất `CreatePurchaseOrder`, `PlacePurchaseOrderFromProposal` | `src/codology/declarations/behavior.py:Action._freeze(require_identity=True)` | `params` gồm `ObjectRef[...]` tới ObjectType | Không implements; là đích của `calls` | `reads`, `writes`, `calls`, `permission`, `commitRequirement`, `approval`, `effects` |
| Approval và permission | Quản trị gắn với owner của Action/Function, không phải definition độc lập | `permission` là chuỗi do author khai; `Approval` là dataclass không có identity | `Param`, `FieldRef`, `Literal`, `Comparison`, `AllOf`, `AnyOf`, `Negate` (`behavior.py`) | Đường dẫn trường của predicate không tự tạo cạnh Interface | `src/codology/declarations/behavior.py:Approval.conditional`, `CommitRequirement`; **Approval vắng mặt trong Replenishment** |

## 2. Kiểm kê chi tiết theo nhóm (C2)

### 2.1 Module và exports

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:Module` (`identity`, `version`, `exports`, `is_exported`); `src/codology/model/loading.py:ModuleDeclarations`; `examples/replenishment/model.py:Replenishment`, `PurchaseOrderCatalog`, `REPLENISHMENT_GROUP`, `PURCHASE_ORDER_GROUP`; `examples/replenishment/action.py:ReplenishmentOrder`, `ORDER_GROUP` |
| Load xác lập | `src/codology/model/loading.py:load`, `_check_group`, `LoadedModule`, `LoadedDefinition`: owner lấy từ nhóm `ModuleDeclarations` do tác giả đưa vào, **không** từ đường dẫn import Python; module phải có identity/version tường minh; cùng module identity chỉ được gộp khi là cùng class, definition thuộc đúng một owner, identity không trùng (`DuplicateIdentity`); `LoadedModule.exports` giữ tuple export. Load **chưa** kiểm tra visibility của tham chiếu. |
| Link xác lập | `src/codology/model/linking.py:_compose_namespace` dựng bảng tên/identity từ `LoadedDeclarations` mà không import module tác giả; `_check_export` chiếu `Module.is_exported`: cạnh liên module tới đích không export → `NotExported`; cùng owner hoặc đích vô danh (`target.identity is None`) được miễn. |
| Snapshot thiếu | `src/codology/model/snapshot.py:SnapshotEntry.owner`, `exported` chỉ cho biết mỗi definition có được export hay không; `snapshot()` bỏ qua definition vô danh; **không** có bản ghi module (identity/version), danh sách `exports` đầy đủ hay visibility policy của module. Không có `Module` trong `Snapshot.entries` vì `src/codology/model/loading.py:load` từ chối đưa `Module` vào `definitions`. |
| Manifest thiếu | `src/codology/model/manifest.py:PinnedManifest`, `ArtifactRevision`, `_ALLOWED_KINDS`, `pin_manifest`: chỉ ghim revision `(identity, version, kind, digest)` và `manifest_format = "codology.manifest/1"`; không có biên module/exports. `src/codology/model/read_manifest.py:PinnedReadManifest` (`codology.manifest/2`) cũng chỉ ghim danh sách revision theo role. |
| Biểu diễn / reader dự kiến | Tài liệu IR có phần header định danh **version định dạng IR riêng** (không lấy từ `Product@1.0.0`) và `modules[]` với `(identity, version)`, `owner`, `exports[]` gồm `(identity, version)`, visibility. Reader: `list_modules()`, `exports_of(module_key)`, `owner_of(definition_key)`, `is_exported(definition_key)`, `check_export_closure()`; từ chối cạnh liên module tới đích không export thay vì công khai ngầm. |
| Ca phân biệt | Hai definition trùng tên class Python hoặc trùng tên trong namespace nhưng chỉ một nằm trong `exports` của owner: cạnh từ module khác tới definition không export dừng với `NotExported` (`src/codology/model/linking.py:_check_export`), dù tên và shape hoàn toàn hợp lệ. |

### 2.2 ObjectType

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:ObjectType` (`keyType`, `links`, `implements`, `fieldSpecs`, `properties`); `examples/replenishment/model.py:Product`, `Warehouse`, `Supplier`, `PurchaseOrder`, `PRODUCT`, `WAREHOUSE`, `SUPPLIER`, `PURCHASE_ORDER`; `docs/dev/declarations.md` (`Budget`) |
| Load xác lập | `ObjectType.__init_subclass__` kiểm `keyType` là chuỗi không rỗng hoặc `None`, gom `links`/`implements`/`fieldSpecs` và yêu cầu identity/version; `src/codology/model/loading.py:load` ghi `LoadedDefinition(identity, version, owner, module)`; `_check_fields` chặn khóa thân class lạ; `DuplicateIdentity` chặn trùng identity. Load **chưa** phân giải `links` hay `implements`. |
| Link xác lập | `src/codology/model/linking.py:_link_definition` phân giải `implements`, `links`, `params` (`ObjectRef`), `reads`/`writes` (`_check_kind(..., (ObjectType,))`); `_resolve_target`, `_check_export`, `_add_reference` ghi `ResolvedReference` vào `LinkedDefinition.references` và `LinkedDeclarations.references`. |
| Snapshot thiếu | `src/codology/model/snapshot.py:SnapshotEntry` có `identity`, `version`, `owner`, `kind`, `exported`, `dependencies`, `approval`, `permission`, `commit_requirement`, `composition`; **thiếu `keyType`, danh sách field + kiểu logic/required/nullable/unit, `fieldSpecs`, properties annotations và đặc tả Link** (xem §3). `Snapshot.lookup` khóa đúng `(identity, version)` theo `DefinitionKey`, không fallback `latest`. |
| Manifest thiếu | `src/codology/model/manifest.py:ArtifactRevision` chỉ có `(identity, version, kind, digest)` với digest là `sha256` của file nguồn qua `_artifact_digest`/`_artifact_source`; `resolve_manifest` kiểm đóng bao phủ và digest, không mô tả entity. |
| Biểu diễn / reader dự kiến | `objectTypes[]` khóa `(identity, version)` kèm `owner`, `exported`, `keyType?`, `fields[]`, `links[]`, `implements[]`. Reader: `get_object(key)`, `fields_of(key)`, `key_type_of(key)`, `links_of(key)`, `implements_of(key)`; từ chối identity trùng, revision vắng, sai kind. |
| Ca phân biệt | Đổi tên class Python `Product` → `StockItem` mà giữ `identity = "replenishment.product"`, `version = "1.0.0"` thì vẫn là **cùng một definition**; đổi `identity` sang `"replenishment.stock_item"` là definition khác và mọi `Link`/`ObjectRef` trỏ tới cũ phải được kiểm lại. Một `Value` cùng tập field không trở thành `ObjectType` có khóa. |

### 2.3 Value

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:Value` (`identity: str | None = None`, `version: str | None = None`, `_freeze(require_identity=False)`), `FieldSpec`/`Field`; `examples/replenishment/action.py:PurchaseOrderSubmissionPayload` (có identity/version); `docs/dev/declarations.md:Money` (vô danh, **không** có trong Replenishment) |
| Load xác lập | `src/codology/model/loading.py:load` đọc identity/version nếu có; definition vô danh vẫn nằm trong `LoadedModule.definitions` nhưng bị bỏ qua khi lập chỉ mục `LoadedDeclarations.definitions` (`if identity is None: continue`), nên không thể trỏ bằng identity. `_check_fields` kiểm thân class. |
| Link xác lập | `src/codology/model/linking.py:_link_definition` phân giải `result` với `_check_kind(..., (Value, ObjectType))` và `payload` với `_check_kind(..., (Value,))`; `_check_export` miễn đích `target.identity is None` để Value vô danh dùng làm kiểu thuộc tính nội bộ owner; `_resolve_hints`/`_check_handler` đối chiếu annotation tham số. |
| Snapshot thiếu | `src/codology/model/snapshot.py:snapshot` **bỏ hoàn toàn** mục có `identity is None`: Value ẩn danh không xuất hiện trong snapshot. Value có tên chỉ có `SnapshotEntry` với `kind = "Value"` (`definition_kind`), không có kiểu trường lồng nhau, unit, hay quy tắc có mặt; `Dependency` chỉ ghi cạnh tới Value chứ không chép cấu trúc của nó. |
| Manifest thiếu | `src/codology/model/manifest.py:_revision` từ chối definition vô danh (`UnsupportedArtifact`); Value có tên chỉ được ghim dạng `ArtifactRevision(kind="Value", digest=...)`; không có cấu trúc payload. |
| Biểu diễn / reader dự kiến | Value có định danh: `values[]` khóa `(identity, version)` với `fields[]`, `unit`, `owner`, `exported`. Value ẩn danh: lồng trong trường/param sở hữu kèm ngữ cảnh owner, **không bịa version toàn cục** (đúng yêu cầu §3 "Danh tính và phụ thuộc không có tên"); cách biểu diễn tham chiếu dùng lại/đệ quy còn phải đặc tả ở [S67](../sprint-plans/sprint-67.md). Reader: `get_value(key)`, `value_shape_of(owner_key, field_name)`. |
| Ca phân biệt | `Money` (Value vô danh gồm `amount`, `currency`) dùng trong `Budget.limit` không có identity/version và không có khóa; không đồng nhất với `ObjectType` `finance.budget` dù cùng chứa hai trường đó. Hai Value ẩn danh cùng tên local ở hai field khác nhau không được gộp revision. |

### 2.4 Field

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:FieldSpec`, `Field`, `DECLARATION_FIELDS`, `Declaration._freeze` (tập `properties` từ `src/codology/declarations/annotations.py:raw_annotations`, loại trừ `DECLARATION_FIELDS` và `FieldSpec`/`Link`), `ObjectType.fieldSpecs`, `Interface.fieldSpecs`; `examples/replenishment/model.py:HEAD_NAME`, `Product.name`, `on_hand`, `reserved_stock`, `target_stock`, `SupplyHead.name`; `examples/domain_read/declarations.py:SUBMITTED_AT` (có `unit="utc"`) |
| Load xác lập | `src/codology/model/loading.py:_check_fields` chấp nhận annotation và `FieldSpec`/`Link`, từ chối khóa thân class không thuộc `DECLARATION_FIELDS`; `_check_interface_fields` cấm behavior/link/key trên Interface; `_check_composition_fields` cấm annotation lạ trên Composition. Annotation được giữ **nguyên dạng chưa phân giải** tại declaration (`src/codology/declarations/annotations.py:raw_annotations`). |
| Link xác lập | `src/codology/model/linking.py:_resolve_hints` gọi `resolve_annotations` qua namespace của `_compose_namespace` và từ chối tên mơ hồ (`UnresolvedReference`); `_check_handler` so sánh annotation handler với `hints`; `_check_interface_conformance` yêu cầu `FieldSpec` bằng nhau **chính xác** cả bốn thành phần `logical_type`, `required`, `nullable`, `unit`. Với field khai bằng annotation thuần trên `ObjectType`, Load/Link **chưa** sinh `required`/`nullable`/`unit` tường minh. |
| Snapshot thiếu | `SnapshotEntry` không có danh sách field, không có kiểu logic, `required`, `nullable`, `unit`, constraint hay `properties`; `Dependency.field` chỉ lưu tên cạnh đã phân giải. `examples/replenishment/available_stock.py:product_stock_schema` mang `descriptive={"unit": ...}` ở lớp binding/runtime, **không** phải metadata công khai của declaration. |
| Manifest thiếu | `src/codology/model/manifest.py:ArtifactRevision` chỉ lưu `sha256` nội dung file nguồn (`_artifact_digest`), không tách được từng field hay ràng buộc của field. |
| Biểu diễn / reader dự kiến | `fields[]` trên ObjectType/Interface/Value với `name`, `logicalType`, `required`, `nullable`, `unit`, `constraints[]`; tập field chuẩn hóa không phụ thuộc thứ tự khai báo, còn dãy có vị trí hợp đồng thì giữ nguyên ([§5](../next-roadmap/semantic-model-and-ir.md)). Reader: `get_field(owner_key, name)`, `fields_of(owner_key)`, `field_constraints(owner_key, name)`; từ chối khi thiếu thuộc tính bắt buộc thay vì dùng mặc định. Ba trạng thái vắng mặt / `null` / có giá trị thuộc hợp đồng wire ở [S69](../sprint-plans/sprint-69.md), không phải thay thế field shape. |
| Ca phân biệt | `Field(str, required=True, nullable=True)` khác `Field(str, required=False, nullable=False)`; `src/codology/model/linking.py:_check_interface_conformance` phân biệt chúng qua đẳng thức `FieldSpec`. Replenishment chỉ có `Field(str, required=True, nullable=False)` với `unit=None`, nên cặp `required/nullable` khác nhau và `unit` **chưa phủ**. |

### 2.5 Link

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:Link`, `Cardinality`, `Traversal`, `Optionality`, `_validate_target`, `ObjectType.links`; `examples/replenishment/model.py:Product.warehouse`, `Product.supplier`, `PurchaseOrder.product`, `PurchaseOrder.warehouse`, `PurchaseOrder.supplier`; `examples/replenishment/binding.py:LinkBinding` (mapping cột vật lý, không phải IR) |
| Load xác lập | `Link.__class_getitem__` tạo lớp `Link` bất biến với `target`, `cardinality` (`one`/`many`), `traversal` (`navigable`/`internal`), `optionality` (`optional`/`required` hoặc `None`); `ObjectType.__init_subclass__` gom thành `links` theo tên; `_validate_target` chỉ chấp nhận `ObjectType` hoặc chuỗi forward-reference. `load` chưa phân giải `target`. |
| Link xác lập | `src/codology/model/linking.py:_link_definition` vòng lặp `links` với `field = f"links.{name}"`: `_resolve_target(spec.target, ...)` → `_check_kind(target, (ObjectType,))` → `_check_export(target, ...)` → `_add_reference(references, item, field, spec.target, target)`. Vậy Link xác lập **đích chính xác theo identity/version, kind = ObjectType và visibility export**; `cardinality`/`traversal`/`optionality` vẫn nằm trên `spec` của declaration, **không** nằm trong `ResolvedReference` (`owner`, `identity`, `field`, `target`, `raw` chỉ là `spec.target`). |
| Snapshot thiếu | `src/codology/model/snapshot.py:_dependency` biến mỗi `ResolvedReference` thành `Dependency(field, target_identity, target_version, target_owner, target_kind)`: **mất `cardinality`, `traversal`, `optionality`**, không tách tên Link khỏi tiền tố `links.`, và không phân biệt cạnh Link với `reads`, `writes`, `calls`, `implements`, `effects`, `params.*` (xem §3). Đây chính là khoảng trống nêu ở [§1 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md). |
| Manifest thiếu | `src/codology/model/manifest.py:_closure_roles` đi qua `current.references` như nhau cho mọi cạnh để ghim revision; `PinnedManifest` không mang tên/cardinality/chiều điều hướng của Link. `src/codology/model/read_manifest.py:_edge_keys` lọc theo `reference.field` nhưng vẫn trả về khóa đích, không mang thuộc tính Link. |
| Biểu diễn / reader dự kiến | `links[]` trên ObjectType theo dạng minh họa [§4 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md): `{name, target: {identity, version}, cardinality, required, navigable, visibility}` (kèm `traversal` nếu cần phân biệt `internal`). Reader: `get_link(owner_key, name)`, `links_of(owner_key)`, `link_target(link)`, `is_navigable(link)`, `cardinality_of(link)`; từ chối đích vắng, sai kind, sai version hoặc vượt exports. |
| Ca phân biệt | `Product.warehouse` trỏ đúng `replenishment.warehouse@1.0.0`; không được thay bằng `replenishment.supplier@1.0.0` dù cả hai đều có `name: str` và cùng triển khai `SupplyHead`. Hai cạnh có cùng đích nhưng một khai `one`/`required`/`navigable`, một khai `many`/`optional`/`internal` vẫn cho cùng `Dependency` trong snapshot. |

### 2.6 Interface và `implements`

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:Interface`, `ObjectType.implements`, `FieldSpec`; `examples/replenishment/model.py:SupplyHead`, `Warehouse.implements = (SupplyHead,)`, `Supplier.implements = ("replenishment.supply_head@1.0.0",)`, `HEAD_NAME`, `SUPPLY_HEAD` |
| Load xác lập | `Interface.__init_subclass__` gom `fieldSpecs` và yêu cầu identity/version; `ObjectType.__init_subclass__` yêu cầu entry dạng chuỗi phải pin `identity@version` (không nhận version mơ hồ); `src/codology/model/loading.py:_check_interface_fields` cấm behavior, authority, link, key trên Interface. |
| Link xác lập | `src/codology/model/linking.py:_link_definition` vòng `implements` → `_resolve_interface_target` → `_resolve_pinned_target` (so sánh đúng version đã load, **không fallback version**, `UnresolvedReference` nếu lệch) → `_check_kind(..., (Interface,))` → `_check_export` → `_add_reference(field="implements")` → `_check_interface_conformance` (từng `FieldSpec` phải bằng nhau và không xung đột tên với `Link`). |
| Snapshot thiếu | `SnapshotEntry.dependencies` có cạnh `field="implements"` kèm `target_identity`/`target_version`/`target_kind="Interface"`; có thể suy danh sách implementer bằng cách quét cạnh, nhưng **không** có `fieldSpecs` của interface hay chi tiết kết quả đối chiếu tại `SnapshotEntry` (interface chỉ là đích của cạnh). |
| Manifest thiếu | `src/codology/model/manifest.py:_ALLOWED_KINDS` không có nhóm `Interface`; `src/codology/model/read_manifest.py:PinnedReadManifest` có `interfaces`/`contract` nhưng chỉ ghim revision cho read closure, không chép hợp đồng trường. |
| Biểu diễn / reader dự kiến | `interfaces[]` khóa `(identity, version)` với `fieldSpecs[]`, `owner`, `exported`; mỗi ObjectType có `implements[]` gồm khóa interface đã pin. Reader: `get_interface(key)`, `field_specs_of(interface_key)`, `implementers_of(interface_key)`; từ chối cạnh tới revision vắng. |
| Ca phân biệt | Một `ObjectType` có đúng `name = Field(str, required=True, nullable=False)` nhưng **không** khai `implements` thì không phải implementer của `SupplyHead`; `Warehouse` (tham chiếu class) và `Supplier` (chuỗi `"replenishment.supply_head@1.0.0"`) cùng resolve tới đúng `SupplyHead@1.0.0`, còn hỏi `@1.1.0` thì dừng lỗi. |

### 2.7 Composition

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/primitives.py:Composition` (`contract`, `members`), `src/codology/declarations/behavior.py:Function.dependency`; `examples/replenishment/model.py:SupplyHeads` (`contract = SupplyHead`, `members = (Warehouse, Supplier)`), `SUPPLY_HEADS`; `src/codology/model/read_manifest.py:PinnedReadManifest` |
| Load xác lập | `Composition.__init_subclass__` yêu cầu `contract` là `Interface` hoặc `identity@version`, `members` là phần tử `ObjectType` hoặc `identity@version`, và identity/version tường minh; `src/codology/model/loading.py:_check_composition_fields` cấm field/behavior/authority; `load` chỉ cho phép `dependency` trên `Function`. |
| Link xác lập | `src/codology/model/linking.py:_link_composition`: phân giải `contract` (`field="contract"`, kind `Interface`, export), từng `member` (`field="member"`, kind `ObjectType`, export, không rỗng, không trùng `(identity, version)`); `_check_composition_members` xác minh mỗi member có cạnh `implements` trỏ đúng contract đã pin. `Function.dependency` đi qua `_resolve_pinned_target` + `_check_kind(..., (Composition,))` + `_check_export`. |
| Snapshot thiếu | `src/codology/model/snapshot.py:CompositionView` + `composition_fingerprint` đã lưu đúng `contract`, `members` đã sắp xếp và digest không phụ thuộc thứ tự khai báo — đây là phần mạnh nhất của snapshot. Tuy nhiên ở phía Function chỉ có `Dependency(field="dependency", ...)` chung, không có cấu trúc `composition` gắn với `Function`; không chép `fieldSpecs` của contract hay kiểu của member. |
| Manifest thiếu | `pin_manifest` không có nhóm Composition; `src/codology/model/read_manifest.py:pin_read_manifest`, `PinnedReadManifest` (`contract`, `interfaces`, `compositions`, `members`, `functions`, `ontology`) chỉ **ghim revision** để đọc có kiểm soát, không mô tả membership dưới dạng dữ liệu ngữ nghĩa cho consumer đa ngôn ngữ. |
| Biểu diễn / reader dự kiến | `compositions[]` với `{identity, version, owner, contract: {identity, version}, members: [{identity, version}], fingerprint}`, cộng cạnh `Function.dependency`. Reader: `get_composition(key)`, `members_of(key)`, `contract_of(key)`, `composition_for_function(function_key)`; từ chối thành viên trùng, rỗng, sai revision hoặc không implements contract. |
| Ca phân biệt | Thêm một `ObjectType` thứ ba implements `SupplyHead` **không** tự mở rộng `SupplyHeads.members`; chỉ đổi danh sách `members` hoặc `contract` mới đổi `CompositionView.fingerprint`. |

### 2.8 Function

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/behavior.py:Function` (`params`, `result`, `reads`, `calls`, `permission`, `dependency`; cấm `writes`/`approval`/`effects`), `src/codology/declarations/handler.py:handler_signature`; `examples/replenishment/model.py:ReplenishmentQuantity`, `AvailableStockShortage`, `shortage_quantity`; `docs/dev/declarations.md:PendingReviewInbox` (`dependency`, **vắng mặt** trong Replenishment) |
| Load xác lập | `src/codology/model/loading.py:load`, `_check_fields`: ghi identity/version/owner, chấp nhận method `handler` trong thân class, cho phép `dependency` **chỉ** trên `Function`; không gọi handler. |
| Link xác lập | `src/codology/model/linking.py:_link_definition`: phân giải `params` (kể cả `ObjectRef[...]`), `dependency` (Composition), `reads` (ObjectType), `calls` (Action\|Function), `result` (Value\|ObjectType), kèm `_check_export`; `_check_handler` kiểm tên/thứ tự tham số và annotation khớp `hints` mà **không thực thi** handler. |
| Snapshot thiếu | `SnapshotEntry` có `permission` và `dependencies` mang nhãn `params.*`, `dependency`, `reads`, `calls`, `result`, nhưng **không** có map `params` → kiểu logic/required/nullable/unit, không phân biệt `result` khỏi các đích khác, không có cờ read-only tường minh hay ý nghĩa `permission` (chỉ là chuỗi). |
| Manifest thiếu | `src/codology/model/manifest.py:_ALLOWED_KINDS` xếp Function vào `children` và ghim `ArtifactRevision` + `digest`; `pin_manifest`/`resolve_manifest` không mang chữ ký, `reads`, `permission` hay `dependency`. |
| Biểu diễn / reader dự kiến | `functions[]` với `{identity, version, owner, exported, params[], result, reads[], calls[], dependency?, permission}`; reader `get_function(key)`, `function_params(key)`, `function_result(key)`, `function_permission(key)`, `function_dependency(key)`. Không sinh quyền gọi và không chạy `shortage_quantity` khi đọc IR. |
| Ca phân biệt | Hai Function có cùng chữ ký `(on_hand, target_stock) -> int` nhưng khác `permission` hoặc khác `reads`/`dependency` phải trả kết quả tra cứu khác; trong Replenishment `ReplenishmentQuantity` và `AvailableStockShortage` khác tên tham số/permission. Mô tả được phép tính thiếu hụt **không** đồng nghĩa đã có mã chạy phép tính. |

### 2.9 Action

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/behavior.py:Action`, `CommitRequirement`, `Approval`, `Effect`; `examples/replenishment/action.py:CreatePurchaseOrder`, `PlacePurchaseOrderFromProposal`, `ReplenishmentOrder`, `ORDER_GROUP` |
| Load xác lập | `src/codology/model/loading.py:load`, `_check_fields`: ghi identity/version/owner, kiểm thân class hợp lệ, giữ `handler` chưa thực thi; không phân giải `ObjectRef` hay `calls`. |
| Link xác lập | `src/codology/model/linking.py:_link_definition`: `params` (`ObjectRef[T]` → `_resolve_target`, `_check_kind((ObjectType,))`, `_check_export`, `_add_reference(field="params.<name>")`; tham số `Declaration` khác phải là `Value` v.v.), `reads`/`writes` (ObjectType), `calls` (Action\|Function), `effects` (Effect); `_check_handler` đối chiếu annotation handler và ném `ObjectRefMismatch` nếu handler không dùng đúng kiểu đã resolve. |
| Snapshot thiếu | `SnapshotEntry` có `approval`, `permission`, `commit_requirement`, `dependencies` với nhãn `params.*`, `reads`, `writes`, `calls`, `effects`; **thiếu** map param → kiểu logic/required/nullable/unit, sự phân biệt `ObjectRef[...]` với value thuần, và nhãn quản trị tách bạch (chỉ nằm trong `Dependency.field`). Không có handler body (đúng) và không có grant/session sống (đúng). |
| Manifest thiếu | `src/codology/model/manifest.py:pin_manifest`, `PinnedManifest` (`root`, `children`, `effects`, `ontology`), `manifest_digest`, `resolve_manifest`: ghim đúng đồ thị logic từ một root `Action` kèm `sha256` file nguồn (`_artifact_digest`), nhưng **không** chép params, permission, tập đọc/ghi, cạnh gọi con, `commitRequirement` hay cây approval. |
| Biểu diễn / reader dự kiến | `actions[]` với `{identity, version, owner, exported, params[], permission, reads[], writes[], calls[], commitRequirement, approval, effects[]}`; reader `get_action(key)`, `action_params(key)`, `action_ref_params(key)`, `action_permission(key)`, `action_calls(key)`, `action_read_write(key)`, `action_effects(key)`. Ranh giới: đọc IR không cấp quyền, không chạy handler, không tạo intent hay receipt. |
| Ca phân biệt | `PlacePurchaseOrderFromProposal` khai `writes = ()` nhưng `calls = ("replenishment.create_purchase_order",)` và `effects = (PurchaseOrderSubmission,)`; không được suy là "Action chỉ đọc, không ghi", vì `CreatePurchaseOrder` là writer duy nhất của `PurchaseOrder` và được gọi trực tiếp. `product: ObjectRef[Product]` là tham chiếu có kiểu, không phải giá trị nhúng hay handle được ủy quyền. |

### 2.10 Approval và permission

| Khía cạnh | Dữ kiện và trích dẫn |
|---|---|
| Nguồn khai báo | `src/codology/declarations/behavior.py:Approval`, `Approval.conditional`, `Param`, `FieldRef`, `Literal`, `Comparison`, `AllOf`, `AnyOf`, `Negate`, `validate_predicate`, `CommitRequirement`, `Action.permission`, `Function.permission`; ví dụ hiện có `examples/conditional_approval/declarations.py` và [declarations.md](declarations.md); **Approval vắng mặt hoàn toàn trong Replenishment** |
| Load xác lập | `src/codology/declarations/behavior.py:Approval.conditional` và `validate_predicate` chỉ chấp nhận so sánh `>`, `>=`, `<`, `<=`, `==`, `!=` với `FieldRef`/`Literal` và `all_of`/`any_of`/`not_`; từ chối lambda, callable, toán học hay method call (`UnsupportedApprovalExpression`); `_require_identifier` kiểm `role`, `_require_bool` yêu cầu `self_approval` tường minh; `Action.__init_subclass__` kiểm mọi parameter trong predicate nằm trong `params`. Quyền `permission` là chuỗi do `Action`/`Function` khai tường minh; `load` chỉ gom owner/identity/version. |
| Link xác lập | `linking.py` **không** tạo cạnh dependency cho `permission` hay `approval`, không đánh giá predicate trên dữ liệu và không kiểm đường dẫn trường của predicate lên schema ObjectType; chỉ kiểm chữ ký handler qua `_check_handler` và các cạnh khai báo khác. `approval_projection.py:project_approval` kiểm tra đường dẫn lúc export trên graph đã Link. |
| Snapshot thiếu | `src/codology/model/snapshot.py:_approval`, `_expression`, `ApprovalView`, `FieldPath`, `LiteralValue`, `ComparisonExpr`, `AllOfExpr`, `AnyOfExpr`, `NotExpr`, `SnapshotEntry.approval`, `permission`, `commit_requirement` **đã giữ được cây toán tử, role, self_approval và chuỗi permission**. Khoảng thiếu của Snapshot: `LiteralValue.value` là giá trị thô đã đóng băng, **không có kiểu logic của literal**, không liên kết đường dẫn trường với field/type của definition, không có ngữ nghĩa cấp quyền hay đánh giá. Exporter cho behavior extension `/1` bổ sung typed literals và kiểm tra field path cho IR; fixture độc lập trong `tests/test_behavior_ir_export.py` phủ các fact này, còn Replenishment không khai approval. |
| Manifest thiếu | `src/codology/model/manifest.py:PinnedManifest`/`ArtifactRevision` chỉ có digest nguồn; `resolve_manifest` kiểm closure/kind/digest, không mang permission hay cây approval. Ranh giới đúng là host khi chạy mới kiểm tra quyền hiện tại ([§6 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md)). |
| Biểu diễn / reader dự kiến | Python `export_behavior_ir()` xuất `actions[].permission`, `actions[].approval = {role, selfApproval, when}`, `functions[].permission` và `actions[].commitRequirement`; AST giữ thứ tự `all_of`/`any_of`, operator nguyên văn (`>` khác `>=`) và literal có kiểu; exporter từ chối operator lạ, đường dẫn vắng, literal sai kiểu. Reader `approval_tree_of(action_key)`, `permission_of(key)`, `required_role_of(key)` vẫn chưa được triển khai; metadata không đánh giá hay cấp vai trò. |
| Ca phân biệt | Hai cây `Param("order").amount > 100_000` và `>= 100_000` cho cùng toán hạng nhưng khác `ComparisonExpr.operator`; biết `role="finance_director"` không có nghĩa reader được cấp vai trò đó. **Chưa phủ bởi Replenishment** — xem ví dụ nhỏ và mốc mở rộng ở §4.1. |

## 3. Link có tên, đích, cardinality vs cạnh dependency chung (C3)

`Link` **không** đồng nghĩa với một cạnh dependency của `LinkedDeclarations.references` hay `SnapshotEntry.dependencies`.

| Tiêu chí | `Link` (quan hệ nghiệp vụ có tên) | Cạnh dependency chung |
|---|---|---|
| Nguồn | `src/codology/declarations/primitives.py:Link` với `Link[target, cardinality, traversal, optionality]` nằm trong `ObjectType.links`; `examples/replenishment/model.py:Product.warehouse` | `src/codology/model/linking.py:ResolvedReference(owner, identity, field, target, raw)` do `_add_reference` ghi cho **mọi** cạnh: `params.*`, `dependency`, `implements`, `reads`, `writes`, `calls`, `links.<name>`, `result`, `payload`, `effects`, `contract`, `member`; `src/codology/model/snapshot.py:Dependency(field, target_identity, target_version, target_owner, target_kind)` |
| Ngữ nghĩa | Tên quan hệ + đích `ObjectType` chính xác theo identity/version + `cardinality` (`one`/`many`) + `traversal` (`navigable`/`internal`) + `optionality` (`optional`/`required`) | Chỉ "định nghĩa A đã phân giải tới định nghĩa B tại trường `field`", phục vụ kiểm tĩnh, đóng bao phủ (`src/codology/model/manifest.py:_closure_roles`) và lọc read closure (`src/codology/model/read_manifest.py:_edge_keys`) |
| Điều Link xác lập mà cạnh chung không có | `src/codology/model/linking.py:_link_definition` gọi `_resolve_target` → `_check_kind((ObjectType,))` → `_check_export` và giữ `field="links.warehouse"`, nhưng `cardinality`/`traversal`/`optionality` **vẫn chỉ nằm trên `Link` declaration**, không có trong `ResolvedReference` | Không phân biệt được cạnh `links.warehouse` với `reads`, `writes`, `calls`, `implements`, `effects`; không biết số lượng đích, chiều điều hướng hay tính bắt buộc |
| Hệ quả khi chiếu sang IR | Bộ thu thập sau Link phải đọc đồng thời `ObjectType.links[name]` và `ResolvedReference` tương ứng để phát `links[]` đủ thuộc tính, rồi mới chuẩn hóa | Nếu chỉ serialize `SnapshotEntry.dependencies`, consumer mất `cardinality`, `required`, `navigable` và không điều hướng được quan hệ đúng tên ([§1 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md)) |

**Ca đối chứng cụ thể:** `Product.warehouse = Link[Warehouse, "one", "navigable", "required"]` cho `ResolvedReference(field="links.warehouse", target=replenishment.warehouse@1.0.0)` và `Dependency(field="links.warehouse", target_identity="replenishment.warehouse", target_version="1.0.0", target_owner="replenishment.catalog", target_kind="ObjectType")`. Từ `Dependency` này không trả lời được "quan hệ có tên gì, bao nhiêu đích, có bắt buộc không, điều hướng được không"; và vì `replenishment.supplier@1.0.0` cũng là `ObjectType` có `name: str` và cùng implements `SupplyHead`, việc đổi đích sang Supplier chỉ bị chặn khi IR mang tên Link + khóa đích chính xác, không phải nhờ cạnh dependency chung.

## 4. Cấu trúc vắng mặt trong Replenishment — ví dụ nhỏ và mốc mở rộng (C4)

Các mục dưới **KHÔNG được tính là đã phủ** bởi lát cắt Replenishment hay bounty IR tối thiểu [S62](../sprint-plans/sprint-62.md). Chúng cần khai báo nhỏ riêng đi cùng pipeline Load/Link và được đưa vào mốc mở rộng tương ứng; lát cắt [S67](../sprint-plans/sprint-67.md) phủ cấu trúc, [S68](../sprint-plans/sprint-68.md) phủ hành vi/quản trị, [S69](../sprint-plans/sprint-69.md) phủ wire và sự có mặt của field.

| Mục vắng mặt | Nhóm §3 | Nguồn ví dụ nhỏ hiện có | Mốc mở rộng | Trạng thái |
|---|---|---|---|---|
| `Approval` (cây predicate, vai trò, tự duyệt) | Approval và permission | `examples/conditional_approval/declarations.py`, [declarations.md](declarations.md) | [S68](../sprint-plans/sprint-68.md) | **Chưa phủ** |
| `Value` ẩn danh (không identity/version, lồng theo field) | Value / §3 "Danh tính và phụ thuộc không có tên" | `docs/dev/declarations.md:Money`, `examples/domain_read/declarations.py` | [S67](../sprint-plans/sprint-67.md) | **Chưa phủ** |
| `Field` có `unit`, `required=true, nullable=true`, `keyType` | Field, ObjectType | `examples/domain_read/declarations.py:SUBMITTED_AT`, `docs/dev/declarations.md:Budget` | [S67](../sprint-plans/sprint-67.md), [S69](../sprint-plans/sprint-69.md) | **Chưa phủ** |
| Biến thể Link `many`, `internal`, `optional` | Link | `docs/dev/declarations.md:PurchaseOrder.budget` | [S67](../sprint-plans/sprint-67.md) | **Chưa phủ** |
| `Function.dependency`, `reads`, `calls` | Function | `docs/dev/declarations.md:PendingReviewInbox` | [S68](../sprint-plans/sprint-68.md) | **Chưa phủ** |

### 4.1 Approval — ví dụ nhỏ độc lập (chưa phủ, mốc S68)

Replenishment có `permission` trên `Function` và `Action`, nhưng **không có `Approval` nào**. Ví dụ tối thiểu độc lập, dùng đúng `src/codology/declarations/behavior.py:Approval.conditional` và `Param`:

```python
from codology.declarations import Action, Approval, ObjectRef, Param


class ApproveOrder(Action):
    identity = "demo.approve_order"
    version = "1.0.0"
    order: ObjectRef[Order]
    amount: int
    reads = (Order,)
    writes = (Order,)
    permission = "demo.approve_order.invoke"
    approval = Approval.conditional(
        when=Param("order").amount >= 100_000,
        role="finance_director",
        self_approval=False,
    )

    def handler(self, ctx, order: Order, amount: int) -> None: ...
```

IR dự kiến giữ nguyên toán tử `>=`, đường dẫn `("order", "amount")`, literal `100_000` có kiểu, `role` và `self_approval=False`. Ca phân biệt: đổi `>=` thành `>` phải đổi cây IR dù mọi thành phần khác giữ nguyên; `approval` không cấp `finance_director` cho reader và không đánh giá điều kiện lúc đọc. Đối chứng ở [S68](../sprint-plans/sprint-68.md), không gộp vào phạm vi S62.

### 4.2 Value ẩn danh và Field có đơn vị — ví dụ nhỏ độc lập (chưa phủ, mốc S67/S69)

Replenishment chỉ có `Value` có identity/version (`examples/replenishment/action.py:PurchaseOrderSubmissionPayload`) và `Field(str, required=True, nullable=False)` không có `unit`; không có `keyType` trên ObjectType. Ví dụ nhỏ (trích từ [declarations.md](declarations.md) và `examples/domain_read/declarations.py`):

```python
from datetime import datetime
from decimal import Decimal

from codology.declarations import Field, Interface, ObjectType, Value


class Money(Value):  # ẩn danh: không identity/version, không khóa
    amount: Decimal
    currency: str


class SubmittedAtContract(Interface):
    identity = "demo.submitted_at"
    version = "1.0.0"
    submitted_at = Field(datetime, required=True, nullable=False, unit="utc")


class Budget(ObjectType):
    identity = "demo.budget"
    version = "1.0.0"
    keyType = "B"
    limit: Money
```

`Money` phải được biểu diễn lồng dưới `Budget.limit` kèm ngữ cảnh sở hữu, không được cấp version toàn cục và không biến thành `ObjectType` có khóa; `unit="utc"` phải hiện trong `fieldSpecs` của `SubmittedAtContract`. Ca phân biệt: `Field(str, required=True, nullable=True)` khác `Field(str, required=False, nullable=False)`; hai `Money` ẩn danh ở hai field khác nhau không được gộp. Mốc mở rộng [S67](../sprint-plans/sprint-67.md) cho cấu trúc, [S69](../sprint-plans/sprint-69.md) cho wire và ba trạng thái có mặt.

### 4.3 Biến thể Link và `Function.dependency` — ví dụ nhỏ độc lập (chưa phủ, mốc S67/S68)

Replenishment chỉ dùng `Link[..., "one", "navigable", "required"]`, và hai Function của nó không khai `dependency`, `reads` hay `calls`. Ví dụ nhỏ:

```python
from codology.declarations import Composition, Function, Link, ObjectType


class PurchaseOrder(ObjectType):
    identity = "demo.purchase_order"
    version = "1.0.0"
    keyType = "PO"
    budget = Link[Budget, "one", "navigable", "optional"]


class PendingReviewInbox(Function):
    identity = "demo.pending_review_inbox"
    version = "1.0.0"
    result = str
    permission = "demo.inbox.read"
    dependency = ReviewInbox  # Composition đã pin contract + members

    def handler(self, ctx) -> None: ...
```

Ca phân biệt: `budget` có `optionality="optional"` khác `Product.warehouse` (`required`), và `PendingReviewInbox.dependency` là cạnh tới `Composition` chứ không phải `Link` hay `reads`; đọc IR phải trả ba thông tin này riêng biệt. Mốc mở rộng [S67](../sprint-plans/sprint-67.md) cho biến thể Link, [S68](../sprint-plans/sprint-68.md) cho `Function.dependency`.

## 5. Tóm tắt khoảng trống và ranh giới

- **Đã có trong pipeline tĩnh:** owner/exports/identity/version (`src/codology/model/loading.py:load`, `src/codology/model/linking.py:_check_export`), đích đã phân giải theo kind/version/export cho mọi cạnh (`src/codology/model/linking.py:_link_definition`), cây approval và permission dạng chuỗi trong `SnapshotEntry` (`src/codology/model/snapshot.py:_approval`), và đóng bao phủ + `sha256` nguồn trong `PinnedManifest` (`src/codology/model/manifest.py:pin_manifest`).
- **Khoảng trống cần bộ thu thập sau Link (không phải serialize snapshot):** danh sách module/exports, `keyType`, kiểu logic + `required`/`nullable`/`unit`/constraint của field, cấu trúc Value ẩn danh, và đặc tả `Link` (tên, `cardinality`, `traversal`, `optionality`, visibility) tách khỏi `Dependency` chung; `SnapshotEntry` và `ArtifactRevision` không mang các dữ kiện này.
- **Khoảng trống hành vi/quản trị:** Function `params`/`result`/`reads`/`calls`/`dependency`, Action `params`/`reads`/`writes`/`calls`/`commitRequirement`/`effects`, kiểu của literal trong approval và liên kết đường dẫn predicate với schema. `Manifest` chỉ ghim revision, không thay thế hợp đồng ngữ nghĩa.
- **Chưa phủ bởi Replenishment (không tính vào S62):** Approval, Value ẩn danh, `unit`/`nullable` tường minh, `keyType`, biến thể Link `many`/`internal`/`optional`, `Function.dependency`/`reads`/`calls` — xem §4 và mốc [S67](../sprint-plans/sprint-67.md), [S68](../sprint-plans/sprint-68.md), [S69](../sprint-plans/sprint-69.md).
- **Ranh giới:** IR version định dạng riêng, xác định, không mang mã Python thực thi, credential, grant sống, session hay connection; không tra `latest`; không từ chối ngầm phần không hiểu. Mọi quyết định schema/chuẩn hóa cuối cùng và bộ đối chứng nằm ở [§7 sổ đối chiếu](../next-roadmap/semantic-model-and-ir.md) và [S62](../sprint-plans/sprint-62.md).
