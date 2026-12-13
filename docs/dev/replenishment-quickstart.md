# Quickstart replenishment: khai báo, bind, đọc, đề xuất và tạo đơn

[← Tài liệu developer](README.md) · [Cài đặt và môi trường](setup.md) · [Khai báo cấu trúc và hành vi](declarations.md)

Bài này đi trọn một lát cắt nhỏ từ checkout này: tạo một file SQLite mẫu, đọc các `Product` có kiểu qua khai báo Python, traverse hai Link `warehouse`/`supplier` tới đối tượng liên quan, gọi Function đã khai báo trên đúng hai số `on_hand`/`target_stock` vừa đọc để in một đề xuất bổ sung cho từng product — đề xuất chỉ hiển thị, không ghi đơn (mục 5) — rồi tạo đúng một đơn từ đề xuất dương qua Action và gửi lại an toàn bằng `request_key` (mục 6). Mọi lệnh chạy từ gốc repo và đều tái lập được trên một file scratch mới.

## Các lớp tách riêng

| Lớp | File | Làm gì | Không làm gì |
| --- | --- | --- | --- |
| Seed DB | `examples/replenishment/fixtures/inventory.sql`, tạo qua `examples/replenishment/fixture.py` | Tạo file SQLite mới đúng schema governed-lab và seed 2 product | Không khai báo nghiệp vụ, không cho `read` tạo/sửa file |
| Khai báo Python | `examples/replenishment/model.py` | `Warehouse`/`Supplier` (`name: str`), `Product` (`name: str`, `on_hand: int`, `target_stock: int`) cùng Link `warehouse`/`supplier` kiểu `one`/`navigable`/`required`; module `replenishment.catalog@1.0.0` | Không chứa tên bảng/cột SQLite, không I/O |
| Mapping (binding) | `examples/replenishment/binding.py` | Nối identity đã khai báo vào bảng/cột vật lý và FK: `warehouses`/`suppliers` lấy `name`, `products` lấy `name`, `warehouse_id`, `supplier_id`, `on_hand`, `target_stock`; `warehouse → warehouse_id`, `supplier → supplier_id` | Không seed, reset hay migrate file nguồn; lệch schema thì từ chối |
| Query (read) | `examples/replenishment/__main__.py`, `examples/replenishment/read.py` | `bind()` file đã có, đọc typed product qua governed read rồi traverse Link, in JSON object `products` | Không chạy SQL nghiệp vụ, không hardcode kết quả từ fixture |
| Đề xuất (decide) | `examples/replenishment/__main__.py`, `examples/replenishment/decision.py`; Function `ReplenishmentQuantity` khai báo trong `model.py` | Đọc typed product như `read`, truyền `on_hand`/`target_stock` vào Function qua cổng gọi có quyền `...invoke`, in JSON object `proposals` | Không ghi DB, không tạo đơn trong `purchase_orders`; công thức nằm trong khai báo Function, không tính lại ở lệnh |
| Ghi đơn (order) | `examples/replenishment/__main__.py`, `examples/replenishment/runtime.py`; Action `CreatePurchaseOrder` khai báo trong `action.py` | Lấy đề xuất dương đầu tiên, gọi Action qua engine trong một giao dịch guarded kèm scoped ledger theo `request_key`, rồi đọc lại đơn bằng reader mới và in JSON đã đọc | Không `INSERT` trực tiếp từ CLI, không tự suy ra/đổi authority; chạy lại cùng key + intent chỉ trả kết quả đã lưu |

Đổi dữ liệu trong file (vd gán một supplier hợp lệ khác cho một product trên bản sao scratch) sẽ đổi đúng link được báo cáo, vì traverse đi theo cột FK đã bind chứ không theo hằng số trong lệnh đọc.

## 1. Cài môi trường tách biệt

Dùng `UV_PROJECT_ENVIRONMENT` để dựng venv riêng cho quickstart, không đụng `.venv` hiện có. Giữ biến này trong cùng terminal cho mọi `uv run` tiếp theo:

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".tmp/quickstart/venv"
uv sync --locked --no-dev
```

Trên bash/zsh tương đương là `export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv` rồi chạy cùng lệnh `uv sync --locked --no-dev`. Cờ `--locked` khóa dependency đúng `uv.lock`; `--no-dev` bỏ nhóm công cụ phát triển (pytest, Pyright, Ruff), chỉ cài phần runtime của ví dụ. Đường runtime của ví dụ không đi qua `codology.host.read` nên các lệnh dưới đây không cần `--extra host`; extra đó trước đây được dùng vì ví dụ từng import `argon2-cffi` qua đường host read, còn đường hiện tại chỉ dùng các module lõi và adapter SQLite của `codology`.

## 2. Seed DB mẫu

`fixture` chỉ tạo file mới — đường dẫn đích chưa được tồn tại; từ chối ghi đè/reset là có chủ ý, nên mỗi lần làm lại dùng tên file mới (mục 7):

```powershell
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
```

Output kỳ vọng (exit 0; dấu phân cách đường dẫn tùy hệ điều hành):

```text
created fixture database: .tmp/quickstart/replenishment.sqlite
```

File seed có schema governed-lab ở cả bốn bảng (`warehouses`, `suppliers`, `products`, `purchase_orders`): cột `tenant`/`scope` mặc định `'lab'`, `version` mặc định `1`, khóa chính `(tenant, id)` và FK composite theo tenant. Dữ liệu seed gồm `warehouse-1` (Central Warehouse), `supplier-1` (Acme Supply Co.), `product-1` tồn 3 trên mục tiêu 10 và `product-2` tồn 12 trên mục tiêu 10 — một ca dưới mục tiêu, một ca trên.

## 3. Khai báo và binding đang dùng

Bạn không cần sửa gì ở bước này; đây là phần cần nhìn rõ để khỏi nhầm ba lớp với nhau:

- Khai báo (`model.py`): ba `ObjectType` với `DefinitionKey` `replenishment.warehouse@1.0.0`, `replenishment.supplier@1.0.0`, `replenishment.product@1.0.0`. `Product` khai báo hai Link tới đúng hai ObjectType kia — đây là hợp đồng nghiệp vụ di động, không nhắc SQLite.
- Function bổ sung hàng (`model.py`): `ReplenishmentQuantity` với DefinitionKey `replenishment.replenishment_quantity@1.0.0`, permission `replenishment.replenishment_quantity.invoke`, hai tham số `on_hand: int`/`target_stock: int` và kết quả `int`. Công thức `max(0, target_stock - on_hand)` nằm trong khai báo này; `decide` ở mục 5 chỉ truyền hai số đã đọc typed vào và nhận lại số đã tính, không tự tính lại.
- Action tạo đơn (`action.py`): `CreatePurchaseOrder` với DefinitionKey `replenishment.create_purchase_order@1.0.0`, permission `replenishment.create_purchase_order.invoke`, nhận đúng ba ref đã đọc typed (`product`/`warehouse`/`supplier`) cộng `quantity`, `reason` và `request_key` của lượt gửi; chỉ `quantity > 0` mới được tạo đơn. `order` ở mục 6 truyền `request_key` vào engine — key này, trong scope lab cố định, là thứ quyết định lượt gửi lại là replay hay bị từ chối.
- Mapping (`binding.py`): `ResourceBinding` gắn từng identity vào bảng và cột vật lý (`tenant_column="tenant"`, `scope_column="scope"`), `LinkBinding` gắn `warehouse` vào cột `warehouse_id` và `supplier` vào `supplier_id`. `check_binding()` chạy preflight không chạm file; `bind()` chỉ ráp governed wiring khi preflight đạt, còn lại ném `BindingRefused` kèm diagnostic và để nguyên file.
- Wiring lab trong `binding.py` là fixture/demo tin cậy: tenant `lab`, scope `lab`, principal `lab-reader` với grant đọc từng definition. Xem mục giới hạn bên dưới trước khi mượn mẫu này cho hệ thống thật.

## 4. Đọc typed product và traverse link

```powershell
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite
```

Output kỳ vọng (exit 0, một JSON object in đẹp với thụt lề 2 space, khóa ngoài là `products`): `on_hand`/`target_stock` là số nguyên, mỗi product kèm `warehouse`/`supplier` đã traverse tới:

```json
{
  "products": [
    {
      "id": "product-1",
      "name": "Sample Widget",
      "on_hand": 3,
      "target_stock": 10,
      "warehouse": {
        "id": "warehouse-1",
        "name": "Central Warehouse"
      },
      "supplier": {
        "id": "supplier-1",
        "name": "Acme Supply Co."
      }
    },
    {
      "id": "product-2",
      "name": "Sample Gadget",
      "on_hand": 12,
      "target_stock": 10,
      "warehouse": {
        "id": "warehouse-1",
        "name": "Central Warehouse"
      },
      "supplier": {
        "id": "supplier-1",
        "name": "Acme Supply Co."
      }
    }
  ]
}
```

Checklist đối chiếu: `product-1` là 3/10, `product-2` là 12/10, cả hai ở `warehouse-1` do `supplier-1` cung ứng. Lệch bất kỳ giá trị nào trong số này nghĩa là lệnh đang đọc file khác hoặc file đã bị sửa tay.

### Đọc qua profile PostgreSQL lab — `read`/`decide --profile postgres-lab`

Cùng hai lệnh trên, thay `--db <file>` bằng `--profile postgres-lab` để đọc từ schema lab PostgreSQL (`repl_lab`) thay vì file SQLite. Lệnh cần host cài extra `postgres` và biến môi trường `REPL_LAB_PG_URL` chứa connection của owner lab — đặt trong shell hiện tại, không ghi vào file hay log, không in ra màn hình:

```powershell
$env:REPL_LAB_PG_URL = "<owner-connection-cua-lab>"
uv run --locked --extra postgres python -m examples.replenishment read --profile postgres-lab
uv run --locked --extra postgres python -m examples.replenishment decide --profile postgres-lab
```

Output là đúng một JSON object như đường `--db` (cùng renderer, cùng Function): trên dữ liệu lab chuẩn, `read` cho `product-1` 3/10 và `product-2` 12/10 kèm đúng warehouse/supplier đã traverse, `decide` cho quantity `7`/`0` với reason tương ứng. Tên profile là cấu hình lab do host cấp trong `read_profile.py` (schema `repl_lab`, tenant/scope `lab`, mapping `repl-lab-read-v1`): binding chạy trên role riêng `repl_reader` chỉ có quyền `SELECT`, chỉ chọn capability đọc (`READ_REF` + `LINK`) nên profile đọc được vẫn không tự cấp quyền ghi — muốn kiểm tra, đối chiếu bằng observer độc lập sẽ thấy số đơn và ledger không đổi sau `read`/`decide`.

Chọn profile là fail-closed, không có fallback âm thầm sang SQLite: profile không tồn tại bị từ chối ngay ở lựa chọn tham số (exit 2); thiếu `REPL_LAB_PG_URL` thì lệnh dừng với exit 1 và nêu tên biến môi trường còn thiếu; truyền cả `--db` lẫn `--profile` (hoặc không truyền cái nào) cũng bị từ chối (exit 2).

### Tạo đơn qua profile PostgreSQL lab — `order --profile postgres-lab`

`order` nhận `--profile postgres-lab` thay cho `--db`: cùng một Action `replenishment.create_purchase_order@1.0.0`, cùng `engine.invoke` và cùng request key như mục 6, nhưng wiring là binding PostgreSQL đã kiểm thay vì file SQLite. Lệnh vẫn cần extra `postgres` và `REPL_LAB_PG_URL` trong shell hiện tại:

```powershell
uv run --locked --extra postgres python -m examples.replenishment order --profile postgres-lab --request-key stock-order-1
```

Binding cho đường ghi chỉ chạy khi catalog thật chứng minh đủ prerequisite: bảng `purchase_orders` và scoped `request_ledger` cạnh nhau trong schema `repl_lab`, role ghi `repl_writer` có `INSERT` trên hai bảng đó (và `SELECT` trên các bảng đọc), role đọc `repl_reader` có `SELECT` trên mọi bảng đường ghi cần đọc — đây là cấu hình host/lab cấp sẵn, lệnh không tự tạo bảng hay tự cấp quyền. Binding kiểm từng quyền này bằng `has_table_privilege` trên session của chính role đó và từ chối tại bind nếu quyền nào bị thu hồi, thay vì để lộ thành outcome chưa xác nhận sau invoke hay lỗi readback sau commit. Binding chọn `READ_REF` + `LINK` + `ATOMIC` + `CREATE` cùng ledger; thiếu bất kỳ prerequisite nào (vd bảng ledger, quyền ghi) hoặc selection không chọn capability tạo đơn thì lệnh dừng ở bind với chẩn đoán `binding refused for order` (exit 1, stdout rỗng, không đơn/ledger nào được tạo, không handler nào chạy) và không fallback sang SQLite — `read`/`decide --profile postgres-lab` vẫn dùng được chừng nào binding đọc của chúng còn đạt. Binding đạt thì đơn và ledger scoped commit cùng một giao dịch guarded do provider quản lý; output là đúng JSON đơn đã đọc lại bằng typed reader mới mở sau commit (cùng renderer như mục 6), và gửi lại nguyên lệnh với cùng key/intent trong process mới cho dòng `replay: ...` cộng JSON trùng khớp — cùng key nhưng intent khác bị từ chối `DENIED` như mục 6. `read-order` vẫn chỉ nhận `--db` như mục 6.

### Đọc qua profile Databricks lab — `read`/`decide --profile databricks-lab`

Cùng hai lệnh trên, thay `--db <file>` bằng `--profile databricks-lab` để đọc từ warehouse Databricks thay vì file SQLite. Profile này không cần extra Python nào: transport là Databricks CLI do host cài và đăng nhập sẵn bằng CLI profile `codology-lab` — lưu ý đây là hai tên khác nhau: `databricks-lab` là tên profile đọc trên dòng lệnh, còn `codology-lab` là CLI profile chứa đăng nhập mà host đã cấp; warehouse và catalog/schema (`codology_lab.repl_lab_fixture`) là cấu hình lab do host cấp trong `databricks_profile.py`, không phải tham số lệnh:

```powershell
uv run --locked --no-dev python -m examples.replenishment read --profile databricks-lab
uv run --locked --no-dev python -m examples.replenishment decide --profile databricks-lab
```

Output là đúng một JSON object như đường `--db` và profile PostgreSQL (cùng renderer, cùng Function): trên dữ liệu lab chuẩn, `read` cho `product-1` 3/10 và `product-2` 12/10 kèm đúng warehouse/supplier đã traverse, `decide` cho quantity `7`/`0`. Binding chỉ chọn capability đọc (`READ_REF` + `LINK`) nên profile đọc được vẫn không tự cấp quyền ghi — đối chiếu bằng observer SQL độc lập sẽ thấy số đơn và ledger không đổi sau `read`/`decide`. Đường `--db` chạy không extra như mục 4 vẫn không thay đổi.

Danh tính vật lý của profile là user mà CLI profile `codology-lab` đăng nhập (ở lab này là chủ sở hữu catalog); binding phát hiện caller đó qua warehouse và pin đúng danh tính ấy trước khi đọc, còn grant logic `lab-reader` với tenant/scope `lab` chỉ quyết định hàng nào được thấy trong wiring demo. Quyền nguồn thật do Unity Catalog thi hành trên danh tính CLI đó: profile không truyền quyền của một user khác, grant logic không thay quyền Unity Catalog, và cả hai đều không suy ra quyền đặt đơn.

Lỗi được phân biệt theo tên lớp trong thông báo (exit 1, stdout rỗng, không fallback sang SQLite): `PermissionRefused` nghĩa là Unity Catalog từ chối nguồn đó cho danh tính CLI; `WarehouseUnavailable` nghĩa là không tới được warehouse hoặc warehouse không thực thi được lệnh (kể cả máy thiếu CLI); còn lệch mapping/danh tính so với catalog thật là lỗi binding (`MappingDrift`/`SessionInvalid`). Truyền cả `--db` lẫn `--profile` (hoặc không truyền cái nào) vẫn bị từ chối exit 2 như trên. Riêng `order --profile databricks-lab` bị từ chối tại tầng binding/proof (exit 1, stdout rỗng, không fallback sang SQLite hay PostgreSQL): đường ghi trước hết bind profile đọc và suy các prerequisite guarded-create từ proof thật — capability `create`/`atomic` trong proof, resource `purchase_orders` có được map trong binding không, scoped `request_ledger` có được khai báo cạnh nó không, và authority nghiệp vụ logic (`lab-orderer` kèm create permission cùng read grant trên `purchase_orders`) — rồi mới cho `bind_action` kiểm deployment suy từ chính proof đó. Thiếu bất kỳ yếu tố nào, chẩn đoán liệt kê từng yếu tố thiếu và không handler/UoW ghi nào chạy; trên profile hiện tại cả bốn đều thiếu (proof chỉ chọn `link`/`read_ref`, không map `purchase_orders`, không khai ledger aux, wiring chỉ có `lab-reader`), nên phiên bản này không có đường ghi Databricks. Quyền dữ liệu Unity Catalog của danh tính CLI (kể cả khi danh tính đó là owner ghi được ở lớp UC) không thay thế được các yếu tố logic trên và không tự bật được `order`; `read`/`decide` trên cùng profile vẫn chạy bình thường, và observer SQL độc lập qua session riêng sẽ thấy số đơn và ledger không đổi sau một lần `order` bị từ chối. `read-order` vẫn chỉ nhận `--db` như mục 6.

## 5. Đề xuất bổ sung bằng Function — `decide` (chỉ hiển thị, không ghi đơn)

Chạy ngay trên cùng file đã seed ở mục 2 (không cần seed lại):

```powershell
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment.sqlite
```

### Nguồn dữ liệu và cách tính

`decide` không đọc một nguồn khác `read`: nó đọc typed product từ cùng file, qua cùng binding và governed read như mục 4, rồi với mỗi product gọi Function `replenishment.replenishment_quantity@1.0.0` đúng một lần, truyền đúng hai số nguyên vừa đọc — `on_hand` và `target_stock` — qua cổng gọi có kiểm tra quyền `replenishment.replenishment_quantity.invoke`. `warehouse`/`supplier` trong đề xuất là kết quả traverse hai Link như ở mục 4 để đối chiếu kèm theo; chúng không tham gia phép tính. Bạn không cần mở code adapter hay `decision.py` để hiểu quyết định: toàn bộ quy tắc là `quantity = max(0, target_stock - on_hand)`, và `reason` chỉ là nhãn của dấu `quantity` (`> 0` là thiếu, `= 0` là đủ):

| Product | `on_hand`/`target_stock` (đọc ở mục 4) | Phép tính | `quantity` | `reason` |
| --- | --- | --- | --- | --- |
| `product-1` | 3/10 | `max(0, 10 - 3) = 7` | 7 | `thiếu hàng` |
| `product-2` | 12/10 | `max(0, 10 - 12) = max(0, -2) = 0` | 0 | `đã đủ` |

Ca thứ hai bị chặn ở 0 chứ không âm: tồn trên mục tiêu vẫn là "đã đủ", không sinh đề xuất âm.

Output kỳ vọng (exit 0, một JSON object in đẹp với thụt lề 2 space, khóa ngoài là `proposals`):

```json
{
  "proposals": [
    {
      "product": {
        "id": "product-1",
        "name": "Sample Widget"
      },
      "warehouse": {
        "id": "warehouse-1",
        "name": "Central Warehouse"
      },
      "supplier": {
        "id": "supplier-1",
        "name": "Acme Supply Co."
      },
      "on_hand": 3,
      "target_stock": 10,
      "quantity": 7,
      "reason": "thiếu hàng"
    },
    {
      "product": {
        "id": "product-2",
        "name": "Sample Gadget"
      },
      "warehouse": {
        "id": "warehouse-1",
        "name": "Central Warehouse"
      },
      "supplier": {
        "id": "supplier-1",
        "name": "Acme Supply Co."
      },
      "on_hand": 12,
      "target_stock": 10,
      "quantity": 0,
      "reason": "đã đủ"
    }
  ]
}
```

Checklist đối chiếu: từng đề xuất mang theo đúng `on_hand`/`target_stock` và `warehouse`/`supplier` mà mục 4 báo cho product đó, nên truy vết chỉ gồm ba bước — số ở mục 4, phép `max(0, target_stock - on_hand)` ở bảng trên, và nhãn `thiếu hàng`/`đã đủ` theo dấu kết quả. Lệch `quantity` trong khi cặp số ở mục 4 đúng nghĩa là đang gọi file khác hoặc Function khác với Function ở mục 3.

### Đề xuất ≠ đơn đã ghi

`decide` chỉ in đề xuất ra stdout: nó không ghi DB, không tạo dòng nào trong `purchase_orders` (bảng này vẫn trống nếu chưa chạy mục 6), và chạy lại bao nhiêu lần trên cùng file cũng cho cùng một output. Một đơn đã ghi — một dòng `purchase_orders` thật tạo qua Action có quản trị — là bước tiếp theo ở mục 6, không phải hệ quả của `decide`. Đừng đọc `quantity` 7 như "đã đặt 7 cái": nó là "đề xuất bổ sung 7 cái nếu đặt đơn".

### Đề xuất có căn cứ trên tồn khả dụng — `propose` (profile P2)

Trên profile có reservation tường minh, lệnh `propose` dùng chung selector với `read`/`decide` để chọn tập, rồi tính tồn khả dụng (`available_stock = on_hand − reserved_stock`, chỉ đọc) và đề xuất shortage cho từng product qua cùng một Function chung — không nhân bản công thức trong CLI. Mỗi proposal mang operands đã dùng, rule `replenishment.available_stock_shortage@1.0.0`, refs product/warehouse/supplier và dấu vết đầu vào (fingerprint) để planner nhận biết khi reservation/target đổi. Profile không có reservation source bị từ chối đóng, không ước lượng thay thế:

`propose` cần fixture có reservation tường minh (file ở mục 2 không có cột này, nên chạy trên đó sẽ bị từ chối đúng với `mapping_drift`). Seed riêng rồi chạy trên file đó:

```powershell
uv run --locked --no-dev python -m examples.replenishment.reserved_fixture --db .tmp/quickstart/replenishment-reserved.sqlite
uv run --locked --no-dev python -m examples.replenishment propose --db .tmp/quickstart/replenishment-reserved.sqlite
```

`propose`, như `decide`, chỉ in ra stdout và không ghi DB. Muốn đặt đơn thật từ đề xuất có căn cứ, vẫn đi qua `order` ở mục 6 với đúng `request_key` của mình.

## 6. Tạo đơn và gửi lại an toàn — `order` (request key là đường retry)

`order` lấy đề xuất dương đầu tiên — với file mẫu là `product-1`, `quantity` 7 như mục 5 — rồi gọi Action `replenishment.create_purchase_order@1.0.0` qua engine: business row và scoped ledger được ghi trong cùng một giao dịch guarded, identity của đơn suy ra từ chính lượt gửi có `request_key`. Xong, lệnh mở reader mới trên cùng file, đọc lại đúng đơn vừa commit qua typed binding và chỉ in dữ liệu đã đọc lại đó (exit 0). `id` là chuỗi hex engine suy ra từ scope + intent + `request_key`: cùng bộ ba đó thì cùng `id` (kể cả trên file khác — lúc đó vẫn là đơn mới trên file đó, xem mục 7), đổi key hay intent thì `id` khác. Vì vậy đừng đối chiếu theo một giá trị `id` cố định trong bài này; hãy đối chiếu bằng cách chạy lại (dưới đây) và bằng `read-order`:

```powershell
uv run --locked --no-dev python -m examples.replenishment order --db .tmp/quickstart/replenishment.sqlite --request-key quickstart-order-1
uv run --locked --no-dev python -m examples.replenishment read-order --db .tmp/quickstart/replenishment.sqlite --order-id <id-trên-khi-chạy-order>
```

Lần chạy `order` đầu: stdout chỉ là JSON đơn đã đọc lại (`id`, `quantity` 7, `request_key`, và `product`/`warehouse`/`supplier` đã traverse) — không có dòng nào khác và không có field kết quả của Action. `read-order` với đúng `id` đó phải in JSON trùng khớp từng field. Từ lúc này `purchase_orders` có đúng một dòng cho lượt gửi này và `request_ledger` có đúng một record `COMMITTED` tương ứng.

### Gửi lại cùng lệnh là đường retry — giữ nguyên intent/scope/key

Chạy lại **nguyên lệnh** ở process mới (terminal mới hoặc lệnh mới trong cùng terminal), cùng `--db`, cùng `--request-key` và không thay dữ liệu đầu vào nào:

```powershell
uv run --locked --no-dev python -m examples.replenishment order --db .tmp/quickstart/replenishment.sqlite --request-key quickstart-order-1
```

Kết quả kỳ vọng (exit 0): dòng đầu tiên là `replay: stored result returned for request key 'quickstart-order-1' (order <cùng-id>)`, tiếp theo là JSON đơn đã đọc lại với `id` và toàn bộ field giống hệt lần đầu. Engine nhận ra key đã có kết quả đã lưu trong cùng scope (tenant/principal/action revision cố định của lab) và cùng intent, nên trả lại đúng kết quả đó thay vì ghi một đơn mới — số dòng trong `purchase_orders` và `request_ledger` không đổi. Muốn tự đếm bằng một kết nối SQLite thuần chỉ-đọc (observer độc lập, không qua codology) thì chạy:

```powershell
uv run --locked --no-dev python -c "import sqlite3; c=sqlite3.connect('.tmp/quickstart/replenishment.sqlite'); print('purchase_orders:', c.execute('select count(*) from purchase_orders').fetchone()[0]); print('request_ledger:', c.execute('select count(*) from request_ledger').fetchone()[0])"
```

Cả hai số phải bằng đúng số sau lần chạy đầu (trên file mẫu mới: `1` và `1`).

Ba tình huống phải phân biệt rõ khi gửi lại:

| Tình huống | Dấu hiệu | Nghĩa | Xử lý đúng |
| --- | --- | --- | --- |
| Replay | Exit 0, có dòng `replay: ...`, `id` không đổi | Cùng key + cùng intent + cùng scope: engine trả kết quả đã lưu, không ghi đơn/ledger mới | Dừng ở đây; không cần gửi gì thêm để "chắc chắn" — gửi lại nữa cũng chỉ replay |
| Key mismatch | Exit 1, `error: order write refused for ...: DENIED: the request key and intent do not match the stored result.` kèm hint dùng lại intent gốc | Cùng key nhưng intent khác (vd dữ liệu tồn kho đổi làm `quantity` đề xuất khác, hoặc gọi invoke với tham số khác) — engine từ chối, không retarget và không ghi gì thêm | Dùng lại intent gốc với key đó; chỉ dùng key mới cho một đơn thật sự mới, không dùng key mới để né mismatch |
| Outcome chưa rõ (`UNKNOWN`) | Exit 1, `error: order outcome UNKNOWN for ...: UNKNOWN: ...` kèm hint đối chiếu, stdout rỗng | Chưa có kết quả authoritative cho lượt gửi: có thể đã commit nhưng chưa xác nhận được, hoặc chưa ghi được — chưa khẳng định được cả hai chiều | Không retry bằng key mới (nếu lượt đầu thật ra đã commit, key mới sẽ tạo đơn trùng), không đổi intent/scope; đối chiếu ledger/`purchase_orders` theo đúng bộ ba key + intent + scope gốc trước, rồi mới chạy lại nguyên lệnh với đúng bộ ba đó; nếu vẫn `UNKNOWN` thì dừng tại đó, không tự ghi lại và không báo đã rollback |

Intent ở lệnh này không phải cờ bạn truyền tay: CLI tự suy nó từ đề xuất dương đầu tiên trên đúng file đó (product, warehouse, supplier, `quantity`, `reason` như mục 5) cùng Action revision đang bind. Vì vậy "giữ nguyên intent" nghĩa là giữ nguyên cả file dữ liệu lẫn `--request-key` và `--db`; đổi tồn kho trên file rồi chạy lại cùng key chính là cách vô ý tạo mismatch ở trên. Key mới cho cùng một nhu cầu thật (`quantity` 7 của `product-1`) là một đơn mới thật — engine sẽ tạo dòng thứ hai — nên chỉ chọn key mới khi thực sự muốn thêm một đơn khác.

Tách lượt bằng đúng hai thứ này, đừng trộn: **cùng file + key mới = lượt gửi mới thật** (trên file mẫu đã có một đơn, đặt thêm bằng key mới thì lệnh đếm ở trên cho `purchase_orders: 2` và `request_ledger: 2`); **file mới = ledger mới** nên cùng key trên file khác không phải replay mà là lượt đầu trên file đó (mục 7). Muốn làm lại từ đầu thì luôn seed file mới theo mục 7, không reset file cũ.

## 7. Làm lại từ đầu trên file khác

Vì `fixture` từ chối ghi đè, cách làm lại là chọn đường dẫn mới (thư mục scratch `.tmp/` đã được git-ignore):

```powershell
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment-2.sqlite
```

File thứ hai phải cho output `read` giống hệt mục 4 và output `decide` giống hệt mục 5; chạy `order` trên file thứ hai với cùng `--request-key` cũng tạo đúng một đơn trên file đó — không có dòng `replay:` lần đầu, vì ledger nằm trong từng file nên key giống nhau trên file khác không phải replay, dù `id` suy ra từ cùng bộ ba scope/intent/key vẫn trùng với file đầu. Chạy lại `fixture` trên đường dẫn đã có sẽ bị từ chối (`refusing to overwrite existing database ... (choose a new file)`, exit 2) và không chạm file cũ.

## Lỗi thường gặp

| Triệu chứng | Nghĩa | Xử lý |
| --- | --- | --- |
| Mọi lệnh (`read`/`decide`/`order`/`read-order`): exit 2, `error: database file does not exist: ...` kèm hint lệnh `fixture` | Chưa seed, hoặc sai `--db` | Chạy bước 2 với đúng đường dẫn rồi đọc lại; các lệnh này không tự tạo file (file thiếu không được tạo ra khi báo lỗi) |
| `--db` là thư mục: exit 2, `error: database path is not a file: ...` kèm hint `--db must name an existing regular file` | `--db` không trỏ tới file thường | Trỏ `--db` tới file SQLite do `fixture` tạo ở bước 2 |
| File không phải SQLite (hoặc đang bị tiến trình khác giữ khoá): exit 1, `error: database file ... could not be checked at the binding step before <read\|decide\|read-order\|ordering>: ...` kèm hint file SQLite hợp lệ/không bị giữ khoá | Lỗi ở bước binding, trước mọi đọc/gọi/ghi — không phải lỗi ghi hay `UNKNOWN` | Dùng file do `fixture` tạo và bảo đảm không tiến trình nào khác đang giữ file; không có traceback |
| Schema lệch mapping đã bind: exit 1, `error: binding refused for ... before <read\|decide\|read-order\|ordering>: binding refused: mapping_drift: ...` kèm hint fixture | File có bảng/cột lệch (vd thiếu bảng `suppliers`) | Dùng file do `fixture` tạo; các lệnh không seed/reset/migrate file hiện có |
| Field lưu sai kiểu (vd `on_hand` là chữ): exit 1, `error: read failed for ... at the read step: product '...' has no readable 'on_hand' value.` (với `decide` là `at the decide step`) kèm hint fixture | Giá trị đã đọc typed không hợp lệ ở bước đọc/decide | Dùng file do `fixture` tạo; không tự sửa tay rồi mong lệnh bỏ qua |
| `order` với `--request-key` rỗng/trắng: exit 2, `error: request key is empty at the order step` kèm hint | Chưa có lượt gửi nào bắt đầu | Truyền `--request-key` không rỗng như mục 6 |
| `order` khi không product nào thiếu hàng: exit 1, `error: order could not be placed for ...: no product needs a replenishment order.` kèm hint chạy `decide` trước | Không có đề xuất dương để tạo đơn — đây không phải lỗi ghi | Chạy `decide` như mục 5 để xem tình trạng; chờ dữ liệu thiếu hàng thật rồi mới đặt đơn |
| `order` bị engine từ chối (không phải key-mismatch): exit 1, `error: order write refused for ...: DENIED: ...` kèm hint kiểm tra ledger của request key | Lượt ghi bị từ chối tại engine; chưa có đơn nào được báo đã đặt | Đối chiếu ledger theo đúng key/intent/scope trước khi retry; hint này khác hint key-mismatch ở hàng dưới — đừng đọc mọi `DENIED` là key-mismatch |
| `order` key-mismatch: exit 1, `error: order write refused for ...: DENIED: the request key and intent do not match the stored result.` kèm hint dùng lại intent gốc | Key đã được lưu với một intent khác (dữ liệu đầu vào đổi làm đề xuất khác) | Giữ nguyên intent gốc với key đó như mục 6; không đổi key để né mismatch trừ khi thực sự muốn một đơn mới |
| `order`: exit 1, `error: order outcome UNKNOWN for ...: UNKNOWN: ...` kèm hint đối chiếu, stdout rỗng | Chưa có kết quả authoritative cho key này — chưa biết đã commit hay chưa, và cũng không được suy ra là đã rollback | Không dùng key mới, không đổi intent/scope; đối chiếu ledger/`purchase_orders` theo đúng bộ ba gốc trước, chỉ retry bằng cùng key/intent sau khi đối chiếu, như mục 6 |
| Đơn đã commit nhưng đọc lại hỏng: exit 1, `error: order <id> was committed but could not be read back from ...: ...` kèm hint đơn đã committed | Lỗi ở readback sau commit, không phải lỗi ghi — đơn thật vẫn nằm trong file | Sửa file/link data rồi dùng `read-order` với cùng `<id>`; không đặt đơn mới cho lỗi readback |
| `read-order` với id không tồn tại hoặc link hỏng: exit 1, `error: purchase order '<id>' could not be read from ...: ...` (vd `the link edge state is inconsistent.` khi link hỏng, `... is not readable in this fixture.` khi id không có) | Không đọc được đơn đó ở bước readback | Kiểm tra lại `<id>` từ output `order` ở mục 6 và bảo đảm file/link còn nguyên; đây là lỗi đọc, không phải lỗi ghi |
| `decide`: exit 1, `error: function call refused: ...` | Cổng gọi Function từ chối lời gọi (thiếu quyền invoke hoặc contract lệch) | Dùng đúng checkout này — permission và contract nằm sẵn trong wiring lab; khi bị từ chối, `decide` không ghi gì cả |
| `fixture`: exit 2, `refusing to overwrite existing database ... (choose a new file)` | Đường dẫn đích đã tồn tại; file cũ không bị đụng tới | Chọn tên file mới như mục 7 |
| `order --profile postgres-lab` khi binding thiếu prerequisite (vd thiếu bảng ledger hoặc quyền ghi của `repl_writer`): exit 1, `error: profile 'postgres-lab' binding refused for order: ...`, stdout rỗng | Binding đường ghi bị từ chối trước khi Action handler hoặc write unit nào chạy; không có đơn/ledger mới, không fallback SQLite | Bổ sung prerequisite ở tầng host/lab (bảng/cấp quyền) rồi chạy lại đúng lệnh; `read`/`decide --profile postgres-lab` không bị ảnh hưởng bởi lỗi này |
| `order --profile databricks-lab`: exit 1, `error: profile 'databricks-lab' binding refused for order: guarded-create prerequisites are not proven (... selects no write capability ...; logical order authority is absent ...). No order was attempted, no handler or write unit ran ...`, stdout rỗng | Binding proof chỉ chọn capability đọc và thiếu các prerequisite còn lại (resource đơn, scoped ledger, authority tạo đơn logic) nên đường ghi bị từ chối tại bind trước handler, kể cả khi danh tính CLI có quyền dữ liệu Unity Catalog | Dùng `order --profile postgres-lab` khi binding của nó đủ điều kiện, hoặc đường `--db` ở mục 6; `read`/`decide --profile databricks-lab` vẫn dùng được |
| Thiếu cả `--db` lẫn `--profile` ở `read`/`decide`/`order` | exit 2, `error: <lệnh> needs exactly one of --db or --profile` từ argparse | Truyền đúng một trong hai: `--db <path>` như các lệnh ở trên, hoặc `--profile postgres-lab` |

## Giới hạn lab — không phải host thật

Lát cắt này là governed-lab để chứng minh declare/bind/read/đề xuất trên adapter hiện có, không phải một hệ thống chạy thật. Phạm vi được hỗ trợ chỉ là profile lab này: tenant/scope `lab` trên một file SQLite scratch, chạy qua các lệnh của ví dụ. Ngoài profile đó, lát cắt này không có và không chứng minh: host service chạy nền, login/IAM hay cấp quyền động, approval/pending/resume, backend SDK, hay môi trường production:

- Tenant/scope cố định là `lab`. Hai principal demo nằm sẵn trong wiring tin cậy: `lab-reader` cho đường đọc — `READER_IDENTITY` tại `binding.py`, kèm các grant đọc — và `lab-orderer` cho đường ghi — `ORDERER_IDENTITY` tại `binding.py`, kèm create permission `replenishment.create_purchase_order.invoke` (`action.py`, được cấp trong wiring của `runtime.py` và `read_profile.py`). Không có login/IAM/bootstrap, không cấp/thu hồi quyền động, không nhiều tenant.
- Đường ghi là lệnh `order`: qua `--db` ở mục 6 và qua `--profile postgres-lab` khi binding PostgreSQL chọn guarded create đã kiểm (mục 4) — cùng một Action đã khai báo gọi qua engine, ghi business row + scoped ledger trong một giao dịch guarded. Ngoài đường đó không có approval/pending/resume, outbox hay host service; đặc biệt resumed-unit create không phải đường đã kiểm và không được suy ra từ replay của `order`. Lệnh `read` chỉ đọc; `decide` bind Function `ReplenishmentQuantity` chỉ để tính `quantity` thuần từ hai số đã đọc typed rồi in đề xuất — không ghi DB và không tạo đơn. Các quyền invoke nằm sẵn trong wiring lab như các grant đọc (xem `decision.py`, `runtime.py`, `read_profile.py`).
- `bind`/`read`/`decide` không seed, reset hay migrate nguồn; `fixture` chỉ tạo file mới từ SQL xác định. Bảng `purchase_orders` có trong seed nhưng trống cho đến khi chạy `order`; chỉ `order` ghi vào bảng này (và `request_ledger` đi kèm), qua đường guarded ở mục 6.
- Định danh/version là cố định trong ví dụ (`replenishment.*@1.0.0`, row `version = 1`); đổi khai báo hay mapping là đổi ví dụ, không tự suy ra tương thích với schema sản phẩm khác.

Muốn đi tiếp: [khai báo](declarations.md) để hiểu `ObjectType`/`Link`/`Module`, [luồng thực thi và engine](engine.md) cho snapshot/binding/đọc có policy ở tầng lõi, và [host authority và vận hành](host-operations.md) cho phần host/IAM/approval mà lab này cố ý không dựng.
