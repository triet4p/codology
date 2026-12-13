# Quickstart replenishment: khai báo, bind, đọc, đề xuất và tạo đơn

[← Tài liệu developer](README.md) · [Cài đặt và môi trường](setup.md) · [Khai báo cấu trúc và hành vi](declarations.md)

Bài này đi trọn một lát cắt nhỏ từ checkout này: tạo một file SQLite mẫu, đọc các `Product` có kiểu qua khai báo Python, traverse hai Link `warehouse`/`supplier` tới đối tượng liên quan, gọi Function đã khai báo trên đúng hai số `on_hand`/`target_stock` vừa đọc để in một đề xuất bổ sung cho từng product — đề xuất chỉ hiển thị, không ghi đơn (mục 5) — rồi preview không ghi, tạo đúng một đơn từ đề xuất dương qua Action và gửi lại an toàn bằng `request_key` (mục 6); đường tích hợp tiếp nối bằng commit đơn composed kèm outbox intent, relay tới receiver purchasing lab và đọc trạng thái pending/delivered/unknown với retry theo từng ranh giới (mục 7). Mục 9 nối journey này tới tuyến extension do host chọn tường minh — adapter riêng, plugin/hook/strategy và tool Python/AI chạy từ môi trường cài ngoài checkout. Mọi lệnh chạy từ gốc repo và đều tái lập được trên một file scratch mới.

## Các lớp tách riêng

| Lớp | File | Làm gì | Không làm gì |
| --- | --- | --- | --- |
| Seed DB | `examples/replenishment/fixtures/inventory.sql`, tạo qua `examples/replenishment/fixture.py` | Tạo file SQLite mới đúng schema governed-lab và seed 2 product | Không khai báo nghiệp vụ, không cho `read` tạo/sửa file |
| Khai báo Python | `examples/replenishment/model.py` | `Warehouse`/`Supplier` (`name: str`), `Product` (`name: str`, `on_hand: int`, `target_stock: int`) cùng Link `warehouse`/`supplier` kiểu `one`/`navigable`/`required`; module `replenishment.catalog@1.0.0` | Không chứa tên bảng/cột SQLite, không I/O |
| Mapping (binding) | `examples/replenishment/binding.py` | Nối identity đã khai báo vào bảng/cột vật lý và FK: `warehouses`/`suppliers` lấy `name`, `products` lấy `name`, `warehouse_id`, `supplier_id`, `on_hand`, `target_stock`; `warehouse → warehouse_id`, `supplier → supplier_id` | Không seed, reset hay migrate file nguồn; lệch schema thì từ chối |
| Query (read) | `examples/replenishment/__main__.py`, `examples/replenishment/read.py` | `bind()` file đã có, đọc typed product qua governed read rồi traverse Link, in JSON object `products` | Không chạy SQL nghiệp vụ, không hardcode kết quả từ fixture |
| Đề xuất (decide) | `examples/replenishment/__main__.py`, `examples/replenishment/decision.py`; Function `ReplenishmentQuantity` khai báo trong `model.py` | Đọc typed product như `read`, truyền `on_hand`/`target_stock` vào Function qua cổng gọi có quyền `...invoke`, in JSON object `proposals` | Không ghi DB, không tạo đơn trong `purchase_orders`; công thức nằm trong khai báo Function, không tính lại ở lệnh |
| Ghi đơn (order) | `examples/replenishment/__main__.py`, `examples/replenishment/runtime.py`; Action `CreatePurchaseOrder` khai báo trong `action.py` | Lấy đề xuất dương đầu tiên, gọi Action qua engine trong một giao dịch guarded kèm scoped ledger theo `request_key`, rồi đọc lại đơn bằng reader mới và in JSON đã đọc | Không `INSERT` trực tiếp từ CLI, không tự suy ra/đổi authority; chạy lại cùng key + intent chỉ trả kết quả đã lưu |
| Xem trước (preview) | `examples/replenishment/__main__.py`, `examples/replenishment/runtime.py` | Lập kế hoạch đơn sẽ tạo từ cùng proposal/intent mà bước thực thi dùng, in `committed: false` kèm đúng lệnh invoke tách riêng | Không ghi DB, không tiêu thụ `request_key`, không invoke Action |
| Giao hàng tích hợp (host) | `examples/replenishment/runtime.py` (`place_composed_order`), `examples/replenishment/purchasing_connector.py`, `examples/replenishment/recovery.py` | Commit đơn + scoped ledger + outbox intent trong một transaction composed; relay gửi nguyên văn document đã commit qua connector tới receiver và ghi receipt đã kiểm chứng cạnh intent | Không dispatch lại Action khi retry delivery, không mint delivery key mới, không coi commit cục bộ là đã giao |
| Receiver purchasing lab | `examples/replenishment/purchasing_receiver.py` | Process HTTP loopback riêng với store SQLite riêng, nhận submission theo delivery key và trả receipt | Không import vào process gửi, không dùng chung store; token chỉ nằm trong env của process |

Đổi dữ liệu trong file (vd gán một supplier hợp lệ khác cho một product trên bản sao scratch) sẽ đổi đúng link được báo cáo, vì traverse đi theo cột FK đã bind chứ không theo hằng số trong lệnh đọc.

## 1. Cài môi trường tách biệt

Dùng `UV_PROJECT_ENVIRONMENT` để dựng venv riêng cho quickstart, không đụng `.venv` hiện có. Giữ biến này trong cùng terminal cho mọi `uv run` tiếp theo:

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".tmp/quickstart/venv"
uv sync --locked --no-dev
```

Trên bash/zsh tương đương là `export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv` rồi chạy cùng lệnh `uv sync --locked --no-dev`. Cờ `--locked` khóa dependency đúng `uv.lock`; `--no-dev` bỏ nhóm công cụ phát triển (pytest, Pyright, Ruff), chỉ cài phần runtime của ví dụ. Đường runtime của ví dụ không đi qua `codology.host.read` nên các lệnh dưới đây không cần `--extra host`; extra đó trước đây được dùng vì ví dụ từng import `argon2-cffi` qua đường host read, còn đường hiện tại chỉ dùng các module lõi và adapter SQLite của `codology`.

Một entry duy nhất, một selector cho mỗi lệnh. Mọi lệnh CLI trong bài đều qua cùng một entry `python -m examples.replenishment` với subcommand (`read`, `decide`, `propose`, `preview`, `order`, `read-order`); phía tích hợp ở mục 7 dùng tiếp các hàm host trong cùng package `examples.replenishment` (`place_composed_order`, `relay_committed_purchases`, `reconcile_committed_purchases`) gọi từ chính process của bạn — không có runner/CLI song song thứ hai. Các lệnh `read`/`decide`/`propose`/`preview`/`order` chọn đúng một đích bằng selector: `--db <file>` cho file SQLite local (đường P0, không thêm extra nào) **hoặc** `--profile <tên>` cho wiring lab đã đặt tên (`postgres-lab`, `databricks-lab` ở mục 4; riêng `postgres-lab` cần thêm `--extra postgres` và biến môi trường của lab đó). Truyền cả hai hoặc không truyền cái nào thì bị từ chối ngay ở lựa chọn tham số (exit 2, `error: <lệnh> needs exactly one of --db or --profile`); chọn profile không có đường cho lệnh đó thì lệnh từ chối tại chỗ (exit 1) chứ không fallback âm thầm sang đường `--db`.

## 2. Seed DB mẫu

`fixture` chỉ tạo file mới — đường dẫn đích chưa được tồn tại; từ chối ghi đè/reset là có chủ ý, nên mỗi lần làm lại dùng tên file mới (mục 8):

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

`propose` chạy được trên file ở mục 2 (seed đã có cột `reserved_stock` mặc định 0, tức không giữ hàng). Seed riêng một file có reservation tường minh rồi chạy trên file đó để thấy tồn khả dụng trừ giữ hàng:

```powershell
uv run --locked --no-dev python -m examples.replenishment.reserved_fixture --db .tmp/quickstart/replenishment-reserved.sqlite
uv run --locked --no-dev python -m examples.replenishment propose --db .tmp/quickstart/replenishment-reserved.sqlite
```

`propose`, như `decide`, chỉ in ra stdout và không ghi DB. Muốn đặt đơn thật từ đề xuất có căn cứ, vẫn đi qua `order` ở mục 6 với đúng `request_key` của mình.

## 6. Tạo đơn và gửi lại an toàn — `order` (request key là đường retry)

`order` lấy đề xuất dương đầu tiên — với file mẫu là `product-1`, `quantity` 7 như mục 5 — rồi gọi Action `replenishment.create_purchase_order@1.0.0` qua engine: business row và scoped ledger được ghi trong cùng một giao dịch guarded, identity của đơn suy ra từ chính lượt gửi có `request_key`. Xong, lệnh mở reader mới trên cùng file, đọc lại đúng đơn vừa commit qua typed binding và chỉ in dữ liệu đã đọc lại đó (exit 0). `id` là chuỗi hex engine suy ra từ scope + intent + `request_key`: cùng bộ ba đó thì cùng `id` (kể cả trên file khác — lúc đó vẫn là đơn mới trên file đó, xem mục 8), đổi key hay intent thì `id` khác. Vì vậy đừng đối chiếu theo một giá trị `id` cố định trong bài này; hãy đối chiếu bằng cách chạy lại (dưới đây) và bằng `read-order`:

### Xem trước không ghi — `preview` (bước riêng, trước khi thực thi)

Trước khi thực thi thật, xem trước đúng đơn sẽ tạo bằng cùng file và cùng `--request-key` định dùng cho `order`:

```powershell
uv run --locked --no-dev python -m examples.replenishment preview --db .tmp/quickstart/replenishment.sqlite --request-key quickstart-order-1
```

Output kỳ vọng (exit 0; dấu phân cách đường dẫn trong `invoke_separately` tùy hệ điều hành):

```json
{
  "preview": true,
  "committed": false,
  "status": "would_create",
  "kind": "planned",
  "action": "replenishment.create_purchase_order@1.0.0",
  "creates": [
    {
      "resource": "replenishment.purchase_order",
      "values": {
        "product_id": "product-1",
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": "quickstart-order-1"
      }
    }
  ],
  "writes": [],
  "invoke_separately": "python -m examples.replenishment order --db .tmp/quickstart/replenishment.sqlite --request-key quickstart-order-1"
}
```

`preview` chỉ lập kế hoạch: nó không ghi DB, không tạo đơn/ledger và không tiêu thụ `--request-key` — chạy lại bao nhiêu lần cũng cho cùng output, và lệnh đếm ở dưới đây (chạy trước `order`) phải cho `purchase_orders: 0` và `request_ledger: 0`. Output mang đủ ba dấu để không đọc nhầm thành kết quả commit: `preview: true`, `committed: false`, và không có `id` của đơn. Thực thi là một lệnh riêng ở ngay dưới: `invoke_separately` in đúng lệnh `order` (thêm tiền tố `uv run --locked --no-dev`) với cùng `--db`/`--request-key`, và bạn tự chạy nó khi đã chấp nhận kế hoạch — `preview` không tự invoke thay bạn.

Trên profile lab không có đường preview: `preview --profile postgres-lab --request-key quickstart-order-1` bị từ chối tại chỗ (exit 1, `error: profile 'postgres-lab' carries no preview path for the order Action; no preview was computed and no fallback backend is tried`) mà không fallback sang `--db`; muốn preview thì dùng `--db` như trên rồi invoke tách riêng bằng `order` trên cùng file/key, còn `read`/`decide` vẫn dùng được trên profile đó như mục 4.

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

Tách lượt bằng đúng hai thứ này, đừng trộn: **cùng file + key mới = lượt gửi mới thật** (trên file mẫu đã có một đơn, đặt thêm bằng key mới thì lệnh đếm ở trên cho `purchase_orders: 2` và `request_ledger: 2`); **file mới = ledger mới** nên cùng key trên file khác không phải replay mà là lượt đầu trên file đó (mục 8). Muốn làm lại từ đầu thì luôn seed file mới theo mục 8, không reset file cũ.

## 7. Tích hợp giao hàng: composed order, relay và receipt — đọc `pending`/`delivered`/`unknown`

Mục 6 dừng ở commit cục bộ: `order` ghi đơn + scoped ledger. Đường tích hợp này đi tiếp một ranh giới nữa — giao đơn **đã commit** đó tới hệ thống mua hàng phía đối tác — bằng đúng các hàm host trong cùng package `examples.replenishment`, gọi từ process của bạn (không có CLI/runner song song thứ hai; xem mục 1). Receiver purchasing là phía đối tác lab: process HTTP riêng, store SQLite riêng, gặp phía gửi chỉ qua socket. Ba ranh giới có ba cách retry khác nhau (bảng ở mục 7.4); trộn chúng là cách tạo đơn trùng hoặc báo delivered giả.

### 7.1 Cấu hình tích hợp (chỉ qua env của host)

Phía gửi lấy cấu hình receiver duy nhất từ env của process gửi. Thiếu một trong hai biến thì connector từ chối khởi tạo (`ConnectorConfigError: purchasing receiver configuration is incomplete; set REPL_LAB_PURCHASING_URL and REPL_LAB_PURCHASING_TOKEN in the host environment.`), không có endpoint mặc định nào khác và không gửi gì cả:

| Biến | Nghĩa |
| --- | --- |
| `REPL_LAB_PURCHASING_URL` | Base URL của receiver do host cấp (vd `http://127.0.0.1:<port>` đọc từ ready-file ở dưới) |
| `REPL_LAB_PURCHASING_TOKEN` | Bearer token của tài khoản lab phía nhận; chỉ nằm trong env của cả hai process, không ghi vào file/store/log — receiver cũng từ chối khởi động khi thiếu biến này (`error: REPL_LAB_PURCHASING_TOKEN must be set to the lab account token`, exit 2) |

Chạy receiver lab ở terminal riêng (nó chạy nền cho tới khi dừng; `--port 0` chọn cổng ephemeral và `--ready-file` công bố JSON `{"port": ..., "base_url": ...}`):

```powershell
$env:REPL_LAB_PURCHASING_TOKEN = "<token-lab>"
uv run --locked --no-dev python -m examples.replenishment.purchasing_receiver --database .tmp/quickstart/purchasing-store.sqlite --ready-file .tmp/quickstart/receiver-ready.json
```

Đặt cùng token đó và `base_url` đọc từ `.tmp/quickstart/receiver-ready.json` vào env của terminal gửi hàng. Đường này không cần extra nào (`--no-dev` là đủ): connector và receiver đều chỉ dùng thư viện chuẩn.

### 7.2 Commit composed: preview tách riêng, rồi thực thi một lần

Seed một file local mới (đừng dùng file đã có đơn ở mục 6), preview qua composed root rồi mới commit:

```powershell
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment-composed.sqlite
uv run --locked --no-dev python -c "from pathlib import Path; from examples.replenishment.runtime import preview_composed_order; r = preview_composed_order(Path('.tmp/quickstart/replenishment-composed.sqlite'), 'quickstart-composed-1'); print(r.kind, r.would_create)"
```

Kỳ vọng: dòng cuối in `planned True`, và lệnh đếm ở mục 6 (đổi đường dẫn file) vẫn cho `purchase_orders: 0` và `request_ledger: 0` — preview composed cũng không ghi và không tiêu thụ key; commit là bước riêng ngay dưới đây. Thực thi bằng một lần gọi:

```powershell
uv run --locked --no-dev python -c "from pathlib import Path; from codology.adapters.sqlite.relay import create_relay_schema; from examples.replenishment.runtime import place_composed_order; db = Path('.tmp/quickstart/replenishment-composed.sqlite'); print(place_composed_order(db, 'quickstart-composed-1')); create_relay_schema(db)"
```

Kỳ vọng: một `OrderReport(order_id='<id>', request_key='quickstart-composed-1', product_id='product-1', quantity=7)`. Khác `order` ở mục 6, transaction composed commit **bộ ba** cạnh nhau: dòng đơn trong `purchase_orders`, scoped ledger theo `request_key`, và outbox intent mang document sẽ gửi. Delivery key (`dedup_id`) của intent được suy từ chính intent đã commit và **khác** `request_key` — đừng dùng request key thay delivery key khi đối soát phía nhận.

### 7.3 Đọc trạng thái giao hàng: pending → delivered (hoặc failed)

Chưa chạy relay pass nào, intent nằm chờ. Observer SQL thuần (một kết nối chỉ-đọc tùy bạn) cho thấy `outbox` còn `PENDING` và `effect_delivery` trống:

```powershell
uv run --locked --no-dev python -c "import sqlite3; c = sqlite3.connect('.tmp/quickstart/replenishment-composed.sqlite'); print('outbox:', c.execute('select dedup_id, status from outbox').fetchall()); print('effect_delivery:', c.execute('select dedup_id, status, attempts, detail from effect_delivery').fetchall())"
```

Chạy một relay pass (env ở mục 7.1 đã đặt trong terminal này): pass chỉ đọc intent **đã commit**, gửi nguyên văn document kèm delivery key của nó, và chỉ ghi `DELIVERED` khi receipt phía nhận validate khớp document đã gửi:

```powershell
uv run --locked --no-dev python -c "from examples.replenishment.purchasing_connector import relay_committed_purchases; print(relay_committed_purchases('.tmp/quickstart/replenishment-composed.sqlite'))"
```

Kỳ vọng: đúng một `Delivery(..., status='DELIVERED', replayed=False, recorded=True, detail='<receipt_id>')` — `detail` chính là receipt id phía nhận cấp. Chạy lại lệnh observer ở trên lúc này phải cho `outbox` và `effect_delivery` cùng `DELIVERED` (attempts `1`, detail = receipt id đó); chạy relay pass nữa trả `()` vì delivered là terminal. Đối chiếu phía nhận bằng store riêng của receiver (observer độc lập, không suy từ local):

```powershell
uv run --locked --no-dev python -c "import sqlite3; c = sqlite3.connect('.tmp/quickstart/purchasing-store.sqlite'); print('remote purchase_orders:', c.execute('select count(*) from purchase_orders').fetchone()[0])"
```

Phải in `1`, với `delivery_key` trùng `dedup_id` ở local và cùng `quantity`/`request_key`. Thiếu receipt hợp lệ thì không có trạng thái `DELIVERED` nào để đọc — commit cục bộ một mình không bao giờ là delivered. Các trạng thái đọc được ở hai bảng trên:

| Trạng thái | Nghĩa | Việc cần làm |
| --- | --- | --- |
| `PENDING` | Intent đã commit cục bộ, chưa attempt gửi nào | Chạy relay pass như trên |
| `PENDING_RETRY` | Attempt cuối transient (receiver không đáp được/5xx) hoặc intent đang được giữ chờ đối soát (mục 7.4) | Chạy relay/reconcile pass sau; không invoke lại Action |
| `DELIVERED` | Receipt đã validate và ghi cạnh intent; terminal | Không gửi nữa |
| `FAILED` | Receiver từ chối vĩnh viễn (4xx, gồm 409 cùng key khác payload); terminal | Xử lý nghiệp vụ phía đối tác; không resend mù |

### 7.4 Retry theo từng ranh giới — đừng trộn ba ranh giới

| Ranh giới | Dấu hiệu | Retry đúng | Tuyệt đối không |
| --- | --- | --- | --- |
| 1. Commit cục bộ (kết quả invoke của `place_composed_order`; `order` CLI ở mục 6 cùng nguyên tắc) | `COMMITTED`; `UNKNOWN` mang reason `NOT_COMMITTED` (tức `CONFIRMED_NOT_COMMITTED`); `UNKNOWN` mơ hồ; `INTENT_CONFLICT` (cùng key, intent khác); `REFUSED` | `CONFIRMED_NOT_COMMITTED`: chạy lại nguyên invoke cùng key + intent. `UNKNOWN` mơ hồ: sau restart, đối soát scoped bằng host function `reconcile_composed_order(Path('<file>'), '<request_key gốc>')` trong `examples/replenishment/recovery.py` — hàm này không invoke, không ghi, không mint key; chỉ khi nó trả `COMMITTED` kèm `OrderReport` mới kết luận lượt gửi gốc đã commit, các trạng thái khác giữ nguyên chờ xử lý có quyền | Mint `request_key` mới để retry; suy `UNKNOWN` thành rollback; đổi intent/scope rồi gọi là retry |
| 2. Delivery document đã commit | Intent `PENDING`/`PENDING_RETRY`, chưa có receipt | Relay pass gửi lại **nguyên văn document đã commit dưới cùng delivery key** (`dedup_id`); phía nhận dedup theo key đó nên resend sau mất ACK là replay cùng một remote order, không tạo đơn thứ hai | Dispatch/invoke Action lại; tạo intent hay delivery key mới; suy dedup từ việc trùng request key |
| 3. Chưa đối soát được remote (`unknown`/mismatch) | `classify_remote(...)` = `UNKNOWN` hoặc `RECEIPT_MISMATCH`; `REFUSED` là từ chối vĩnh viễn | Dùng host function `reconcile_committed_purchases('<file>')`: chỉ resend khi phân loại xác minh an toàn (`CONFIRMED`/`ABSENT`); `UNKNOWN`/`RECEIPT_MISMATCH` giữ intent ở `PENDING_RETRY` với phân loại trong detail — không delivered, không failed, không gửi — cho pass có quyền sau khi receiver trả lời rõ; `REFUSED` ghi `FAILED` | Gửi mù khi chưa rõ; coi receipt thiếu/sai là delivered; để lookup tự ghi `DELIVERED` (receipt cục bộ chỉ ghi khi relay gửi lại nguyên văn và validate reply) |

Để thấy trạng thái giữ khi chưa đối soát được, commit một intent thứ hai trên file mới (lặp hai lệnh seed/place của mục 7.2 trên `.tmp/quickstart/replenishment-composed-2.sqlite` với request key `quickstart-composed-2`) rồi trỏ URL vào một cổng không có receiver và đọc phân loại trước khi gửi:

```powershell
$env:REPL_LAB_PURCHASING_URL = "http://127.0.0.1:9"
$env:REPL_LAB_PURCHASING_TOKEN = "<token-lab>"
uv run --locked --no-dev python -c "from codology.adapters.sqlite.relay import SQLiteRelayStore; from examples.replenishment.purchasing_connector import PurchasingConnector; m = SQLiteRelayStore('.tmp/quickstart/replenishment-composed-2.sqlite').committed_messages()[0]; o = PurchasingConnector.from_env().classify_remote(m); print(o.state, '|', o.detail)"
uv run --locked --no-dev python -c "from examples.replenishment.purchasing_connector import reconcile_committed_purchases; print(reconcile_committed_purchases('.tmp/quickstart/replenishment-composed-2.sqlite'))"
```

Kỳ vọng: phân loại in `UNKNOWN | the purchasing receiver could not be reached (ConnectionRefusedError).` — outcome remote *chưa được quan sát*, không phải absent lẫn present. Pass đối soát trả `Delivery(status='PENDING_RETRY', ..., detail='remote unknown; delivery held, not resent: ...')`, không gửi POST nào, và trio cục bộ (đơn/ledger/intent) không đổi. Khi receiver lên lại và trả lời rõ, pass có quyền sau mới resend nguyên văn: xác nhận `ABSENT` là lần gửi đầu thật, xác nhận `CONFIRMED` là replay cùng remote order/receipt đầu tiên (receipt replay phải validate và khớp đúng receipt đã quan sát mới được ghi delivered). Năm phân loại remote đầy đủ: `CONFIRMED` (receiver giữ đúng delivery key với receipt đã validate theo document), `ABSENT` (receiver xác nhận không có gì dưới key), `UNKNOWN` (không hỏi được), `RECEIPT_MISMATCH` (receipt đưa ra không validate được hoặc xa lạ key), `REFUSED` (từ chối vĩnh viễn) — chỉ hai trạng thái đầu xác minh resend an toàn. Sau ca demo này, đặt lại `REPL_LAB_PURCHASING_URL` từ ready-file thật (mục 7.1) thì intent thứ hai sẽ được giao ở relay pass tiếp theo mà không cần commit gì mới.

## 8. Làm lại từ đầu trên file khác

Vì `fixture` từ chối ghi đè, cách làm lại là chọn đường dẫn mới (thư mục scratch `.tmp/` đã được git-ignore):

```powershell
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment-2.sqlite
```

File thứ hai phải cho output `read` giống hệt mục 4 và output `decide` giống hệt mục 5; chạy `order` trên file thứ hai với cùng `--request-key` cũng tạo đúng một đơn trên file đó — không có dòng `replay:` lần đầu, vì ledger nằm trong từng file nên key giống nhau trên file khác không phải replay, dù `id` suy ra từ cùng bộ ba scope/intent/key vẫn trùng với file đầu. Chạy lại `fixture` trên đường dẫn đã có sẽ bị từ chối (`refusing to overwrite existing database ... (choose a new file)`, exit 2) và không chạm file cũ.

## 9. Tuyến extension từ journey này: adapter riêng, plugin/hook/strategy và tool Python/AI

Các mục 1–8 chạy trong checkout (`uv run` trên cây nguồn). Mục này nối cùng journey tới bốn lựa chọn mà host — không phải lệnh ví dụ — sở hữu tường minh. Bốn lớp độc lập nhau và không lớp nào tự cấp quyền cho lớp khác: *cài đặt* chỉ đưa distribution vào môi trường; *chọn* là pin/allowlist do host khai; *active* chỉ có sau activate tường minh; quyền nghiệp vụ vẫn do session/policy live của host quyết định từng lần gọi (mục 9.3).

| Lớp | Bề mặt/distribution | Host chọn bằng | Trang chi tiết |
| --- | --- | --- | --- |
| Adapter đọc ngoài | `codology-replenishment-reference-adapter` cạnh `codology` (`codology.adapter_sdk`) | `AdapterBindingRequest` + factory tường minh vào `bind_external_adapter`; hoặc descriptor plugin `replenishment.reference-read` qua registry (mục 9.2) | [Adapter SDK](adapter-sdk.md) |
| Plugin + lifecycle hook | `codology.plugins` (`PluginRegistry`/`PluginSelection`) | Pin đúng plugin/version/distribution → `register_installed()` từ metadata → `activate` tường minh; hook `on_activate`/`on_deactivate` chỉ chạy qua registry | [Host cài policy plugin](host-plugins.md) |
| Execution strategy | Cùng registry, cặp `(registry, selection)` truyền vào dispatch | Không truyền cặp = inline mặc định; có cặp đã activate = executor do host quản lý, kiểm quyền live tại nơi thực thi; không fallback khi resolve/handoff bị từ chối | [Host cài policy plugin](host-plugins.md) (mục 7) |
| Tool Python/AI | `codology.host.tool_catalog.ToolCatalog` + distribution client riêng `codology-host-tool-consumer` | Host allowlist + pin lúc dựng catalog; consumer chỉ nhận `publication()` (JSON thuần) và dispatcher do host tiêm | [README của consumer](../../consumer_packages/host_tool_consumer/README.md) |

### 9.1 Cài ngoài checkout: ba wheel, base không kéo dependency tích hợp

Từ gốc repo, build ba wheel rồi cài `--no-deps` vào venv riêng (trên POSIX, đường interpreter tương đương là `.tmp/quickstart-ext/venv/bin/python`):

```powershell
uv build --wheel --out-dir .tmp/quickstart-ext/dist .
uv build --wheel --out-dir .tmp/quickstart-ext/dist adapter_packages/replenishment_reference_adapter
uv build --wheel --out-dir .tmp/quickstart-ext/dist consumer_packages/host_tool_consumer
uv venv .tmp/quickstart-ext/venv
uv pip install --python .tmp/quickstart-ext/venv/Scripts/python.exe --no-deps (Get-ChildItem .tmp/quickstart-ext/dist/*.whl)
```

Từ index hoặc wheel đã publish, thay các bước build bằng cài đúng ba distribution trên vào cùng một môi trường. Các lệnh smoke dưới đây chạy bằng interpreter của venv đó và không cần cây nguồn trên đường tìm module:

```powershell
.tmp/quickstart-ext/venv/Scripts/python.exe -c "import codology.adapter_sdk as sdk, host_tool_consumer; print(len(sdk.__all__), host_tool_consumer.INVOKE_TOOL_NAME)"
.tmp/quickstart-ext/venv/Scripts/python.exe -c "import importlib.util; print(importlib.util.find_spec('pydantic') is not None)"
```

Kỳ vọng: dòng đầu in `11 host_business_invoke`; dòng thứ hai in `False` — cài base không kéo pydantic hay dependency tích hợp nào, và SDK Preview đúng 11 tên công bố.

Muốn dùng model pydantic thay cho input dataclass thuần, cài thêm extra `integration` của chính wheel consumer (host cài từ index của mình thì giữ nguyên tên distribution + extra):

```powershell
uv pip install --python .tmp/quickstart-ext/venv/Scripts/python.exe ".tmp/quickstart-ext/dist/codology_host_tool_consumer-0.1.0-py3-none-any.whl[integration]"
.tmp/quickstart-ext/venv/Scripts/python.exe -c "import pydantic; from host_tool_consumer.pydantic_inputs import InvokeRequest; print(pydantic.VERSION, InvokeRequest(order_handle='h', budget_handle='h', reason='r', request_key='k').to_input().request_key)"
```

Kỳ vọng: in version pydantic 2.x rồi tới `k` — đây là kiểm chuyển đổi client-side thuần (handle giả chỉ nằm trong lần gọi tại chỗ này, không dispatch đi đâu). Base install và extra là hai lựa chọn riêng: extra không được cài thì client stdlib vẫn chạy đủ bốn thao tác ở mục 9.3.

### 9.2 Adapter, plugin/hook và strategy: chọn tường minh, không discovery mặc định

Ba đường chọn này đi qua đúng các trang chi tiết đã kiểm; mục này chỉ nối chúng vào journey. Điểm chung: không registry mặc định cho đường bind trực tiếp, không tra cứu môi trường, không version-range và không fallback khi chọn sai.

- **Adapter.** Host bind package tham chiếu theo hai cách: trực tiếp bằng `AdapterBindingRequest` + `sqlite_readonly_factory(source_path)` qua `bind_external_adapter` (không registry, không env), hoặc pin descriptor `replenishment.reference-read` qua plugin registry như probe dưới đây rồi activate với binding request và source path của chính host. Adapter tham chiếu chỉ đọc (`QUERY`/`LINK`, `LINK` phải kèm `QUERY`): không có capability ghi để chọn, nên bind đường ghi qua deployment của nó bị từ chối vì thiếu atomic capability — trước handler, ledger hay outbox intent, không thử backend built-in thay thế. Cách chạy conformance và đối chiếu ba loại claim nằm ở [Adapter SDK](adapter-sdk.md).
- **Plugin và hook.** Đăng ký từ metadata không bao giờ gọi factory, và trạng thái *registered* không phải *active*. Probe chạy trong venv mục 9.1:

```powershell
.tmp/quickstart-ext/venv/Scripts/python.exe -c "import sys; from codology.plugins import PluginRegistry, PluginSelection; before = 'replenishment_reference_adapter' not in sys.modules; r = PluginRegistry(supported_api_versions={'1'}, selections=[PluginSelection('replenishment.reference-read', '0.1.0', distribution='codology-replenishment-reference-adapter')]); print(before, r.register_installed(), r.is_active('replenishment.reference-read'))"
```

Kỳ vọng: `True ('replenishment.reference-read',) False` — ứng viên chưa bị import trước lần đăng ký, đăng ký xong vẫn chưa active; chỉ `activate` tường minh mới lộ route và mới chạy factory/hook. Sai version đã pin (vd `9.9.9`) bị `PluginNotAllowed` ngay ở `register_installed()` với không gì được đăng ký. Hook `on_activate`/`on_deactivate` chỉ chạy qua `activate`/`deactivate` của registry, không nằm trong handler hay transaction, và không lặp lại khi request nghiệp vụ replay. Plugin là code tin cậy chạy in-process, không phải sandbox. Nếu host nối plugin đã chọn vào vai trò security provider thì nó tham gia qua cửa `HostPolicyAuthority` hiện hành (chỉ đúng `True` mới qua, hỏi live từng lần, lỗi/deny chặn cả khi host đủ quyền) — lifecycle hook không thay vai trò đó; xem [Host cài policy plugin](host-plugins.md) mục 4–6.

- **Execution strategy.** Không truyền cặp `(registry, selection)` thì lượt gọi chạy inline và `resolve_execution_strategy()` trả `None` (probe dưới đây, in `None`):

```powershell
.tmp/quickstart-ext/venv/Scripts/python.exe -c "from codology.host.dispatch import resolve_execution_strategy; print(resolve_execution_strategy())"
```

Đã chọn thì host pin selection trong chính registry của mình, đăng ký descriptor và activate như plugin ở trên, rồi mới truyền cặp vào dispatch: strategy chỉ quyết định nơi callback chạy, kiểm tra quyền live vẫn diễn ra tại nơi thực thi, và selection chưa đăng ký/chưa active hay handoff bị từ chối là `DISPATCH_REFUSED` trước khi execution bắt đầu — không lặng lẽ quay về inline. Bản executor tham chiếu `examples/replenishment/execution_strategy.py` là code ví dụ của checkout, không nằm trong wheel `codology`, nên proof của nó có precondition gốc repo như ghi ở [Host cài policy plugin](host-plugins.md) mục 7.

### 9.3 Quyền host và tool Python/AI: catalog không cấp quyền

Host dựng `ToolCatalog` từ allowlist tường minh và đúng pin cấu hình cho từng tool được allowlist (factory `for_read`/`for_invoke`/`for_preview`/`for_business` suy pin thật từ toolset đã ghép). Pin trên tool đã allowlist mà lệch pin thật bị từ chối lúc dựng — không có publication dở dang nào được phát ra; tool ngoài allowlist thì không xuất hiện trong publication và không có route qua catalog. Mỗi entry công bố đúng bốn phần: `name`, `description`, `parameters` (schema `additionalProperties: false` chỉ gồm business input và opaque handle như `*_handle`/`request_key` — property mang tên authority/wiring như tenant/principal/token bị từ chối ngay lúc dựng entry) và `definitions` đã pin gồm cả revision; `publication()` trả bản sao JSON mới mỗi lần gọi, sửa bản sao không ảnh hưởng catalog.

Bên consumer, distribution riêng `codology-host-tool-consumer` nhận đúng publication đó và một dispatcher do host tiêm (grants, session và wiring không bao giờ qua seam này). Client có bốn thao tác typed trên bốn tên tool đã công bố — `host_read_query`, `host_read_resolve`, `host_business_preview`, `host_business_invoke` — và validate input theo schema đã công bố trước khi dispatch: field bắt buộc, không field ngoài schema, đúng kiểu JSON (bool không phải integer) và đúng enum đã khai. Input hỏng bị `ClientInputRefused` chặn ngay trong client (message chỉ nêu tên field, không echo giá trị) với đúng 0 lần dispatch; `PreviewInput` cố ý không có `request_key`, còn `InvokeInput` mang `request_key` do caller cấp. Model pydantic của extra `integration` chuyển về đúng các input typed này.

Validation của client không thay enforcement của host, và catalog không cấp thêm quyền nào: mỗi callback đã catalog vẫn qua toàn bộ cửa live của toolset gốc — session còn hiệu lực, policy hiện hành (gồm security provider nếu host đã nối), quyền riêng của operation và cửa đọc kết quả. Cụ thể trên đường business: đọc/resolve cần quyền đọc trên definition và handle còn đúng route; preview cần quyền đọc cộng quyền lập kế hoạch của invoke — và không ghi gì; invoke cần quyền invoke của root và child, query claims cho từng definition liên quan và một write claim riêng cho từng field của create; quyền đọc kết quả (`record`) là cửa riêng *sau* commit. Thu hồi bất kỳ quyền nào trong số này đều cho refusal đồng nhất trước ghi với zero delta trên order/ledger/intent — kể cả khi argument được gửi thẳng vào dispatcher host, bỏ qua client. Handle giả mạo, handle hoán đổi hay tự dựng ref cũng bị từ chối như vậy; discovery, preview thành công hay schema hợp lệ không tự cấp quyền ghi.

### 9.4 Thứ tự đúng: preview → invoke → readback → receipt

Trên bề mặt tool, thứ tự một lượt gửi tuân thủ đúng thứ tự journey ở các mục 6–7. Đảo bước, gộp bước hay đọc kết quả thay cho receipt đều là lỗi đọc, không phải tối ưu:

1. **Query/resolve lấy handle.** Chỉ dùng opaque handle do host cấp từ lượt đọc đã được ủy quyền; không tự dựng ref hay truyền authority kèm theo.
2. **Preview tách riêng.** Gửi đúng các handle sẽ invoke bằng `PreviewInput` (không `request_key`): nhận outline typed đã lập kế hoạch và xác nhận observer không đổi — preview không ghi, không gửi và không claim key nào, nên sửa input rồi preview lại vẫn là cùng một lượt gửi chưa bắt đầu.
3. **Invoke một lần** bằng `InvokeInput` với cùng intent đã preview và `request_key` gốc: đây là bước ghi duy nhất, qua đúng đường host (strategy nếu host đã chọn chỉ đổi nơi chạy; cửa quyền live được kiểm lại tại nơi thực thi). Gửi lại cùng key + cùng intent là replay trả kết quả đã lưu, không ghi thêm; cùng key khác intent bị từ chối.
4. **Readback bằng lượt đọc mới.** Resolve/query lại (hoặc `read-order` ở đường CLI mục 6) để thấy order/budget/ledger đã commit. Commit đứng nguyên kể cả khi caller thiếu quyền đọc kết quả: kết quả bị giấu đúng contract đọc kết quả, không phải rollback và không có order identity nào bị lộ.
5. **Receipt chỉ sau khi đã giao.** Trên đường composed (mục 7), `DELIVERED` chỉ xuất hiện khi relay gửi nguyên văn document đã commit và receipt phía nhận validate khớp; invoke commit một mình không bao giờ là delivered. Ba ranh giới và cách retry từng ranh giới nằm ở bảng mục 7.4.

### 9.5 Phân biệt lỗi cấu hình, refusal và pending/unknown

Ba loại kết quả này trông giống nhau ở chỗ đều là "chưa xong", nhưng nguyên nhân, dấu hiệu và việc đúng khác hẳn nhau. Đọc lẫn chúng là cách tạo đơn trùng, báo delivered giả hay mint key mới để né chờ:

| Loại | Dấu hiệu | Ví dụ | Việc đúng |
| --- | --- | --- | --- |
| Lỗi cấu hình | Xảy ra trước publication/dispatch, phía host tin cậy lúc cài/chọn/dựng; qua seam đó không có gì được dispatch hay ghi | Pin plugin sai version (`PluginNotAllowed`), chưa cài distribution đã pin (`PluginNotInstalled`), pin catalog lệch toolset thật (`ToolCatalogRefused` lúc dựng, `reason` chỉ cho host audit), cặp strategy thiếu một nửa hoặc chưa activate (`DISPATCH_REFUSED` với `selection_incomplete`/`strategy_not_registered`/`strategy_not_active`/`strategy_invalid`/`handoff_refused`) | Sửa pin/selection/cấu hình rồi dựng/đăng ký lại; gửi lại đúng identified call bằng `request_key` gốc nếu call đã định danh. Không fallback sang backend/inline khác, không nới pin ngầm |
| Refusal | Input bị chặn ở client trước dispatch, hoặc host từ chối tại cửa live sau khi đã dispatch; cả hai đều là trả lời dứt khoát, không phải kết quả chưa rõ | `ClientInputRefused` (0 lần dispatch, chỉ nêu tên field); refusal đồng nhất của host cho tên ngoài catalog (`tool refused`) và refusal riêng của tool đã catalog khi thiếu/thu hồi quyền, handle sai, session đóng hay business rejection — observer thấy zero delta | Sửa input (ở client) hoặc cấp/khôi phục đúng quyền hay handle (ở host) rồi thử lại. Refusal của client không có nghĩa host đã thấy gì; refusal của host không được đọc thành lỗi cấu hình hay `UNKNOWN` |
| Pending/unknown | Lượt gọi đã định danh nhưng outcome chưa authoritative: chưa biết đã commit/giao tới đâu | Engine `UNKNOWN` sau khi execution bắt đầu; delivery `PENDING`/`PENDING_RETRY`; phân loại remote `UNKNOWN`/`RECEIPT_MISMATCH` (mục 7.4) | Đối soát cùng scope + `request_key` gốc (hoặc relay lại nguyên document dưới cùng delivery key); chỉ `CONFIRMED_NOT_COMMITTED` đã xác nhận mới cho chạy lại cùng key + intent. Không suy rollback/delivered/absent, không mint key mới, không invoke lại Action để "gửi tiếp" delivery |

### 9.6 Proof của tuyến extension

Hai khối lệnh dưới chạy trong môi trường repo sau `uv sync` (precondition gốc checkout) trên cùng candidate. Hai suite cài-sạch trong khối đầu mỗi suite tự build đúng cặp wheel của mình vào venv riêng và chạy với cwd ngoài checkout: suite consumer build `codology` + consumer, suite adapter build `codology` + adapter tham chiếu — không có block nào trong hai khối này build cả ba wheel vào một venv như mục 9.1. Chúng là proof của từng cặp wheel riêng lẻ đó và của flow phía trên chúng; còn khối cài chung ba wheel ở mục 9.1 được kiểm bằng chính các lệnh smoke/probe trong mục 9.1–9.2 chứ không phải trên cây nguồn:

```bash
uv run pytest tests/test_tool_catalog.py tests/test_tool_preview.py tests/test_tool_invoke.py tests/test_external_tool_consumer.py tests/test_external_replenishment_adapter.py -q
uv run pytest tests/test_replenishment_host_dispatch.py tests/test_replenishment_executor_strategy.py tests/test_replenishment_strategy_invariants.py tests/test_plugin_registry.py tests/test_plugin_lifecycle.py tests/test_security_provider.py -q
```

Khối đầu kiểm catalog allowlist/pin và refusal đồng nhất, preview zero-delta từ handle host cấp, invoke qua strategy đã chọn với từng quyền bị thu hồi riêng và cửa result-read riêng sau commit, consumer cài ngoài checkout đi trọn query/resolve/preview/invoke/replay với observer độc lập khớp, cùng adapter tham chiếu ngoài core. Khối hai kiểm đường strategy inline/executor, registry/lifecycle và security provider. Host wiring cho luồng consumer (session, grants, catalog và dispatcher phía host) là phần host tự sở hữu như runner trong `tests/test_external_tool_consumer.py` mô hình — consumer package không chứa phần đó và tài liệu này không dựng host giả thay thế.

Giới hạn giữ nguyên như mọi mục trên: tuyến này là governed-lab trên profile đã ghi, không phải hosted model tự chọn tool, không có transport công khai hay wire format ổn định mới, và adapter tham chiếu vẫn chỉ đọc. Muốn host chạy nền, login/IAM thật hay approval/resume nằm ngoài trang này.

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
| `fixture`: exit 2, `refusing to overwrite existing database ... (choose a new file)` | Đường dẫn đích đã tồn tại; file cũ không bị đụng tới | Chọn tên file mới như mục 8 |
| `order --profile postgres-lab` khi binding thiếu prerequisite (vd thiếu bảng ledger hoặc quyền ghi của `repl_writer`): exit 1, `error: profile 'postgres-lab' binding refused for order: ...`, stdout rỗng | Binding đường ghi bị từ chối trước khi Action handler hoặc write unit nào chạy; không có đơn/ledger mới, không fallback SQLite | Bổ sung prerequisite ở tầng host/lab (bảng/cấp quyền) rồi chạy lại đúng lệnh; `read`/`decide --profile postgres-lab` không bị ảnh hưởng bởi lỗi này |
| `order --profile databricks-lab`: exit 1, `error: profile 'databricks-lab' binding refused for order: guarded-create prerequisites are not proven (... selects no write capability ...; logical order authority is absent ...). No order was attempted, no handler or write unit ran ...`, stdout rỗng | Binding proof chỉ chọn capability đọc và thiếu các prerequisite còn lại (resource đơn, scoped ledger, authority tạo đơn logic) nên đường ghi bị từ chối tại bind trước handler, kể cả khi danh tính CLI có quyền dữ liệu Unity Catalog | Dùng `order --profile postgres-lab` khi binding của nó đủ điều kiện, hoặc đường `--db` ở mục 6; `read`/`decide --profile databricks-lab` vẫn dùng được |
| Thiếu cả `--db` lẫn `--profile` ở `read`/`decide`/`propose`/`preview`/`order` | exit 2, `error: <lệnh> needs exactly one of --db or --profile` từ argparse | Truyền đúng một trong hai: `--db <path>` như các lệnh ở trên, hoặc `--profile postgres-lab` |
| `preview --profile postgres-lab` (hoặc `databricks-lab`): exit 1, `error: profile '...' carries no preview path for the order Action; no preview was computed and no fallback backend is tried` kèm hint dùng `--db` | Profile lab không có đường preview cho order Action; lệnh từ chối tại lựa chọn, không tính toán preview, không fallback sang `--db` | Preview bằng `--db` như mục 6 rồi invoke tách riêng bằng `order` trên cùng file/key; `read`/`decide` trên profile không bị ảnh hưởng |
| Relay pass khi thiếu `REPL_LAB_PURCHASING_URL`/`REPL_LAB_PURCHASING_TOKEN`: exit 1, traceback kết thúc bằng `ConnectorConfigError: purchasing receiver configuration is incomplete; set REPL_LAB_PURCHASING_URL and REPL_LAB_PURCHASING_TOKEN in the host environment.` | Connector từ chối khởi tạo vì env của process gửi chưa đủ; không có endpoint mặc định nào, không gửi gì cả | Đặt đủ hai biến env như mục 7.1 rồi chạy lại relay pass — không cần commit lại đơn |
| Receiver lab khởi động khi thiếu `REPL_LAB_PURCHASING_TOKEN`: exit 2, `error: REPL_LAB_PURCHASING_TOKEN must be set to the lab account token` | Receiver từ chối start khi chưa có token tài khoản lab trong env; token không bao giờ được ghi vào store/log | Đặt biến token trong terminal chạy receiver rồi chạy lại lệnh ở mục 7.1 |
| Intent còn `PENDING_RETRY` với detail `remote unknown; delivery held, not resent: ...` sau reconcile pass | Receiver không hỏi được (dừng/chưa lên/lỗi transport) nên outcome remote chưa quan sát được; intent được giữ nguyên cạnh row đã commit, không gửi, không phải delivered hay failed | Chờ receiver trả lời rõ rồi chạy lại reconcile pass có quyền như mục 7.4; không commit đơn mới, không mint key mới để né chờ |
| `register_installed()` với selection sai version/distribution: `PluginNotAllowed: plugin ... is installed but its distribution or version does not match the host selection (...)` | Lỗi cấu hình phía host: distribution đã cài nhưng không khớp pin; không gì được đăng ký, factory/hook không chạy, candidate chưa chọn không bị import | Sửa selection cho khớp đúng bản đã kiểm duyệt rồi gọi lại `register_installed()`; không có nâng cấp ngầm hay khớp tạm |
| Dựng `ToolCatalog` với pin lệch toolset, allowlist rỗng/trùng hay schema mang tên authority: `ToolCatalogRefused` (`reason` = `pin`/`config`/`schema` chỉ host thấy) | Lỗi cấu hình lúc dựng catalog; không có publication dở dang nào được phát cho consumer | Sửa allowlist/pin/schema phía host rồi dựng lại; consumer không sửa được phần này từ phía client |
| Consumer gọi với input sai shape (thiếu field, field ngoài schema như tự thêm `tenant`, sai kiểu JSON, enum chưa công bố): `ClientInputRefused` chỉ nêu tên field | Refusal ở client trước dispatch — host chưa thấy lời gọi nào, không có dispatch, không có ghi | Sửa input theo schema trong publication rồi gọi lại; đừng gửi thẳng vào host để "thử cho qua" |
| Tool đã catalog nhưng thiếu/thu hồi quyền, handle giả/hoán đổi, session đóng: reply refusal đồng nhất của host (`invoke refused`/`preview refused`/`read refused`, tên ngoài catalog là `tool refused`) với zero delta | Refusal live tại host sau dispatch; catalog và client validation không cấp quyền thay thế | Cấp/khôi phục đúng quyền riêng của operation (hoặc lấy handle mới bằng lượt đọc hợp lệ) rồi thử lại cùng intent; đây không phải lỗi cấu hình pin |
| Strategy đã pin nhưng chưa đăng ký/activate, hoặc cặp thiếu một nửa: `DISPATCH_REFUSED` (`strategy_not_registered`/`strategy_not_active`/`selection_incomplete`), không chạy inline thay thế | Lỗi cấu hình ở tầng dispatch, trước execution; không phải denial của engine và không có outcome commit nào | Đăng ký + activate selection trong registry của host (hoặc bỏ cả cặp để chạy inline có chủ ý) rồi gửi lại đúng identified call với `request_key` gốc |
| Invoke commit khi caller thiếu quyền đọc kết quả: outcome vẫn `COMMITTED` nhưng kết quả/receipt bị giấu | Cửa result-read riêng sau commit; commit cục bộ đứng nguyên, không phải rollback | Đọc lại bằng lượt resolve/query có quyền đọc kết quả; không đặt đơn mới cho "lỗi" này |

## Giới hạn lab — không phải host thật

Lát cắt này là governed-lab để chứng minh declare/bind/read/đề xuất trên adapter hiện có, không phải một hệ thống chạy thật. Phạm vi được hỗ trợ chỉ là profile lab này: tenant/scope `lab` trên một file SQLite scratch, chạy qua các lệnh của ví dụ. Ngoài profile đó, lát cắt này không có và không chứng minh: host service chạy nền, login/IAM hay cấp quyền động, approval/pending/resume, backend SDK, hay môi trường production:

- Tenant/scope cố định là `lab`. Hai principal demo nằm sẵn trong wiring tin cậy: `lab-reader` cho đường đọc — `READER_IDENTITY` tại `binding.py`, kèm các grant đọc — và `lab-orderer` cho đường ghi — `ORDERER_IDENTITY` tại `binding.py`, kèm create permission `replenishment.create_purchase_order.invoke` (`action.py`, được cấp trong wiring của `runtime.py` và `read_profile.py`). Không có login/IAM/bootstrap, không cấp/thu hồi quyền động, không nhiều tenant.
- Đường ghi là lệnh `order`: qua `--db` ở mục 6 và qua `--profile postgres-lab` khi binding PostgreSQL chọn guarded create đã kiểm (mục 4) — cùng một Action đã khai báo gọi qua engine, ghi business row + scoped ledger trong một giao dịch guarded. Đường tích hợp ở mục 7 (host gọi `place_composed_order` rồi relay qua connector tới receiver lab) commit thêm outbox intent cạnh đơn/ledger và ghi receipt khi đã giao — nhưng vẫn không có host service chạy relay nền thay bạn, không có approval/pending/resume hay IAM; đặc biệt resumed-unit create không phải đường đã kiểm và không được suy ra từ replay của `order`. Lệnh `read` chỉ đọc; `decide` bind Function `ReplenishmentQuantity` chỉ để tính `quantity` thuần từ hai số đã đọc typed rồi in đề xuất — không ghi DB và không tạo đơn. Các quyền invoke nằm sẵn trong wiring lab như các grant đọc (xem `decision.py`, `runtime.py`, `read_profile.py`).
- `bind`/`read`/`decide` không seed, reset hay migrate nguồn; `fixture` chỉ tạo file mới từ SQL xác định. Bảng `purchase_orders` có trong seed nhưng trống cho đến khi chạy `order`; chỉ `order` (và, ở đường tích hợp mục 7, `place_composed_order`) ghi vào bảng này cùng `request_ledger` đi kèm, qua đường guarded ở mục 6/mục 7.
- Định danh/version là cố định trong ví dụ (`replenishment.*@1.0.0`, row `version = 1`); đổi khai báo hay mapping là đổi ví dụ, không tự suy ra tương thích với schema sản phẩm khác.

Muốn đi tiếp: [khai báo](declarations.md) để hiểu `ObjectType`/`Link`/`Module`, [luồng thực thi và engine](engine.md) cho snapshot/binding/đọc có policy ở tầng lõi, và [host authority và vận hành](host-operations.md) cho phần host/IAM/approval mà lab này cố ý không dựng.
