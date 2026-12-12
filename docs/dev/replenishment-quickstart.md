# Quickstart replenishment: khai báo, bind, đọc và đề xuất bổ sung

[← Tài liệu developer](README.md) · [Cài đặt và môi trường](setup.md) · [Khai báo cấu trúc và hành vi](declarations.md)

Bài này đi trọn một lát cắt nhỏ từ checkout này: tạo một file SQLite mẫu, đọc các `Product` có kiểu qua khai báo Python, traverse hai Link `warehouse`/`supplier` tới đối tượng liên quan, rồi gọi Function đã khai báo trên đúng hai số `on_hand`/`target_stock` vừa đọc để in một đề xuất bổ sung cho từng product — đề xuất chỉ hiển thị, không ghi đơn (mục 5). Mọi lệnh chạy từ gốc repo và đều tái lập được trên một file scratch mới.

## Các lớp tách riêng

| Lớp | File | Làm gì | Không làm gì |
| --- | --- | --- | --- |
| Seed DB | `examples/replenishment/fixtures/inventory.sql`, tạo qua `examples/replenishment/fixture.py` | Tạo file SQLite mới đúng schema governed-lab và seed 2 product | Không khai báo nghiệp vụ, không cho `read` tạo/sửa file |
| Khai báo Python | `examples/replenishment/model.py` | `Warehouse`/`Supplier` (`name: str`), `Product` (`name: str`, `on_hand: int`, `target_stock: int`) cùng Link `warehouse`/`supplier` kiểu `one`/`navigable`/`required`; module `replenishment.catalog@1.0.0` | Không chứa tên bảng/cột SQLite, không I/O |
| Mapping (binding) | `examples/replenishment/binding.py` | Nối identity đã khai báo vào bảng/cột vật lý và FK: `warehouses`/`suppliers` lấy `name`, `products` lấy `name`, `warehouse_id`, `supplier_id`, `on_hand`, `target_stock`; `warehouse → warehouse_id`, `supplier → supplier_id` | Không seed, reset hay migrate file nguồn; lệch schema thì từ chối |
| Query (read) | `examples/replenishment/__main__.py`, `examples/replenishment/read.py` | `bind()` file đã có, đọc typed product qua governed read rồi traverse Link, in JSON | Không chạy SQL nghiệp vụ, không hardcode kết quả từ fixture |
| Đề xuất (decide) | `examples/replenishment/__main__.py`, `examples/replenishment/decision.py`; Function `ReplenishmentQuantity` khai báo trong `model.py` | Đọc typed product như `read`, truyền `on_hand`/`target_stock` vào Function qua cổng gọi có quyền `...invoke`, in JSON đề xuất | Không ghi DB, không tạo đơn trong `purchase_orders`; công thức nằm trong khai báo Function, không tính lại ở lệnh |

Đổi dữ liệu trong file (vd gán một supplier hợp lệ khác cho một product trên bản sao scratch) sẽ đổi đúng link được báo cáo, vì traverse đi theo cột FK đã bind chứ không theo hằng số trong lệnh đọc.

## 1. Cài môi trường tách biệt

Dùng `UV_PROJECT_ENVIRONMENT` để dựng venv riêng cho quickstart, không đụng `.venv` hiện có. Giữ biến này trong cùng terminal cho mọi `uv run` tiếp theo:

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".tmp/quickstart/venv"
uv sync --locked --no-dev
```

Trên bash/zsh tương đương là `export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv` rồi chạy cùng lệnh `uv sync --locked --no-dev`. Cờ `--locked` khóa dependency đúng `uv.lock`; `--no-dev` bỏ nhóm công cụ phát triển (pytest, Pyright, Ruff), chỉ cài phần runtime của ví dụ.

## 2. Seed DB mẫu

`fixture` chỉ tạo file mới — đường dẫn đích chưa được tồn tại; từ chối ghi đè/reset là có chủ ý, nên mỗi lần làm lại dùng tên file mới (mục 6):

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
- Mapping (`binding.py`): `ResourceBinding` gắn từng identity vào bảng và cột vật lý (`tenant_column="tenant"`, `scope_column="scope"`), `LinkBinding` gắn `warehouse` vào cột `warehouse_id` và `supplier` vào `supplier_id`. `check_binding()` chạy preflight không chạm file; `bind()` chỉ ráp governed wiring khi preflight đạt, còn lại ném `BindingRefused` kèm diagnostic và để nguyên file.
- Wiring lab trong `binding.py` là fixture/demo tin cậy: tenant `lab`, scope `lab`, principal `lab-reader` với grant đọc từng definition. Xem mục giới hạn bên dưới trước khi mượn mẫu này cho hệ thống thật.

## 4. Đọc typed product và traverse link

```powershell
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite
```

Output kỳ vọng (exit 0, một JSON object): `on_hand`/`target_stock` là số nguyên, mỗi product kèm `warehouse`/`supplier` đã traverse tới:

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

Output kỳ vọng (exit 0, một JSON object):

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

`decide` chỉ in đề xuất ra stdout: nó không ghi DB, không tạo dòng nào trong `purchase_orders` (bảng này vẫn trống sau khi chạy), và chạy lại bao nhiêu lần trên cùng file cũng cho cùng một JSON. Một đơn đã ghi — một dòng `purchase_orders` thật được tạo qua đường ghi có quản trị — là bước khác, chưa có trong lát cắt này; xem mục giới hạn bên dưới. Đừng đọc `quantity` 7 như "đã đặt 7 cái": nó là "đề xuất bổ sung 7 cái nếu đặt đơn".

## 6. Làm lại từ đầu trên file khác

Vì `fixture` từ chối ghi đè, cách làm lại là chọn đường dẫn mới (thư mục scratch `.tmp/` đã được git-ignore):

```powershell
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment-2.sqlite
```

File thứ hai phải cho JSON `read` giống hệt mục 4 và JSON `decide` giống hệt mục 5. Chạy lại `fixture` trên đường dẫn đã có sẽ bị từ chối (`refusing to overwrite existing database ... (choose a new file)`, exit 2) và không chạm file cũ.

## Lỗi thường gặp

| Triệu chứng | Nghĩa | Xử lý |
| --- | --- | --- |
| `read`/`decide`: exit 2, `error: database file does not exist: ...` kèm hint lệnh `fixture` | Chưa seed, hoặc sai `--db` | Chạy bước 2 với đúng đường dẫn rồi đọc lại; `read`/`decide` không tự tạo file |
| `read`/`decide`: exit 1, `error: binding refused for ...: binding refused: mapping_drift: ...` | File có schema lệch mapping đã bind (vd thiếu cột `target_stock`) | Dùng file do `fixture` tạo; `bind`/`read`/`decide` không migrate file lệch |
| `decide`: exit 1, `error: function call refused: ...` | Cổng gọi Function từ chối lời gọi (thiếu quyền invoke hoặc contract lệch) | Dùng đúng checkout này — permission và contract nằm sẵn trong wiring lab; khi bị từ chối, `decide` không ghi gì cả |
| `fixture`: exit 2, `refusing to overwrite existing database ...` | Đường dẫn đích đã tồn tại | Chọn tên file mới như mục 6 |
| Thiếu `--db` ở mọi lệnh | exit 2 từ argparse | Truyền `--db <path>` như các lệnh ở trên |

## Giới hạn lab — không phải host thật

Lát cắt này là governed-lab để chứng minh declare/bind/read/đề xuất trên adapter hiện có, không phải một hệ thống chạy thật:

- Tenant/scope cố định là `lab`, principal `lab-reader` và các grant đọc nằm sẵn trong `binding.py` (fixture/demo wiring tin cậy). Không có login/IAM/bootstrap, không cấp/thu hồi quyền động, không nhiều tenant.
- Không có luồng ghi: không có Action, approval/pending/resume hay outbox. Lệnh `read` chỉ đọc; `decide` bind Function `ReplenishmentQuantity` chỉ để tính `quantity` thuần từ hai số đã đọc typed rồi in đề xuất — không ghi DB và không tạo đơn. Quyền `replenishment.replenishment_quantity.invoke` nằm sẵn trong wiring lab như các grant đọc (xem `decision.py`).
- `bind`/`read`/`decide` không seed, reset hay migrate nguồn; `fixture` chỉ tạo file mới từ SQL xác định. Bảng `purchase_orders` có trong seed nhưng trống; binding/`read`/`decide` của quickstart không ghi vào bảng này.
- Định danh/version là cố định trong ví dụ (`replenishment.*@1.0.0`, row `version = 1`); đổi khai báo hay mapping là đổi ví dụ, không tự suy ra tương thích với schema sản phẩm khác.

Muốn đi tiếp: [khai báo](declarations.md) để hiểu `ObjectType`/`Link`/`Module`, [luồng thực thi và engine](engine.md) cho snapshot/binding/đọc có policy ở tầng lõi, và [host authority và vận hành](host-operations.md) cho phần host/IAM/approval mà lab này cố ý không dựng.
