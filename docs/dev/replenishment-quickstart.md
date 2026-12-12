# Quickstart replenishment: khai báo, bind và đọc

[← Tài liệu developer](README.md) · [Cài đặt và môi trường](setup.md) · [Khai báo cấu trúc và hành vi](declarations.md)

Bài này đi trọn một lát cắt nhỏ từ checkout này: tạo một file SQLite mẫu, đọc các `Product` có kiểu qua khai báo Python, và traverse hai Link `warehouse`/`supplier` tới đối tượng liên quan. Mọi lệnh chạy từ gốc repo và đều tái lập được trên một file scratch mới.

## Bốn lớp tách riêng

| Lớp | File | Làm gì | Không làm gì |
| --- | --- | --- | --- |
| Seed DB | `examples/replenishment/fixtures/inventory.sql`, tạo qua `examples/replenishment/fixture.py` | Tạo file SQLite mới đúng schema governed-lab và seed 2 product | Không khai báo nghiệp vụ, không cho `read` tạo/sửa file |
| Khai báo Python | `examples/replenishment/model.py` | `Warehouse`/`Supplier` (`name: str`), `Product` (`name: str`, `on_hand: int`, `target_stock: int`) cùng Link `warehouse`/`supplier` kiểu `one`/`navigable`/`required`; module `replenishment.catalog@1.0.0` | Không chứa tên bảng/cột SQLite, không I/O |
| Mapping (binding) | `examples/replenishment/binding.py` | Nối identity đã khai báo vào bảng/cột vật lý và FK: `warehouses`/`suppliers` lấy `name`, `products` lấy `name`, `warehouse_id`, `supplier_id`, `on_hand`, `target_stock`; `warehouse → warehouse_id`, `supplier → supplier_id` | Không seed, reset hay migrate file nguồn; lệch schema thì từ chối |
| Query (read) | `examples/replenishment/__main__.py`, `examples/replenishment/read.py` | `bind()` file đã có, đọc typed product qua governed read rồi traverse Link, in JSON | Không chạy SQL nghiệp vụ, không hardcode kết quả từ fixture |

Đổi dữ liệu trong file (vd gán một supplier hợp lệ khác cho một product trên bản sao scratch) sẽ đổi đúng link được báo cáo, vì traverse đi theo cột FK đã bind chứ không theo hằng số trong lệnh đọc.

## 1. Cài môi trường tách biệt

Dùng `UV_PROJECT_ENVIRONMENT` để dựng venv riêng cho quickstart, không đụng `.venv` hiện có. Giữ biến này trong cùng terminal cho mọi `uv run` tiếp theo:

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".tmp/quickstart/venv"
uv sync --locked --no-dev
```

Trên bash/zsh tương đương là `export UV_PROJECT_ENVIRONMENT=.tmp/quickstart/venv` rồi chạy cùng lệnh `uv sync --locked --no-dev`. Cờ `--locked` khóa dependency đúng `uv.lock`; `--no-dev` bỏ nhóm công cụ phát triển (pytest, Pyright, Ruff), chỉ cài phần runtime của ví dụ.

## 2. Seed DB mẫu

`fixture` chỉ tạo file mới — đường dẫn đích chưa được tồn tại; từ chối ghi đè/reset là có chủ ý, nên mỗi lần làm lại dùng tên file mới (mục 5):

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

## 5. Làm lại từ đầu trên file khác

Vì `fixture` từ chối ghi đè, cách làm lại là chọn đường dẫn mới (thư mục scratch `.tmp/` đã được git-ignore):

```powershell
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment-2.sqlite
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment-2.sqlite
```

File thứ hai phải cho JSON giống hệt mục 4. Chạy lại `fixture` trên đường dẫn đã có sẽ bị từ chối (`refusing to overwrite existing database ... (choose a new file)`, exit 2) và không chạm file cũ.

## Lỗi thường gặp

| Triệu chứng | Nghĩa | Xử lý |
| --- | --- | --- |
| `read`: exit 2, `error: database file does not exist: ...` kèm hint lệnh `fixture` | Chưa seed, hoặc sai `--db` | Chạy bước 2 với đúng đường dẫn rồi đọc lại; `read` không tự tạo file |
| `read`: exit 1, `error: binding refused for ...: binding refused: mapping_drift: ...` | File có schema lệch mapping đã bind (vd thiếu cột `target_stock`) | Dùng file do `fixture` tạo; `bind`/`read` không migrate file lệch |
| `fixture`: exit 2, `refusing to overwrite existing database ...` | Đường dẫn đích đã tồn tại | Chọn tên file mới như mục 5 |
| Thiếu `--db` ở mọi lệnh | exit 2 từ argparse | Truyền `--db <path>` như các lệnh ở trên |

## Giới hạn lab — không phải host thật

Lát cắt này là governed-lab để chứng minh declare/bind/read trên adapter hiện có, không phải một hệ thống chạy thật:

- Tenant/scope cố định là `lab`, principal `lab-reader` và các grant đọc nằm sẵn trong `binding.py` (fixture/demo wiring tin cậy). Không có login/IAM/bootstrap, không cấp/thu hồi quyền động, không nhiều tenant.
- Không có luồng ghi: không Action/Function nghiệp vụ được bind ở đây, không approval/pending/resume, không outbox. Lệnh `read` chỉ đọc.
- `bind`/`read` không seed, reset hay migrate nguồn; `fixture` chỉ tạo file mới từ SQL xác định. Bảng `purchase_orders` có trong seed nhưng trống và không được binding/read của quickstart sử dụng.
- Định danh/version là cố định trong ví dụ (`replenishment.*@1.0.0`, row `version = 1`); đổi khai báo hay mapping là đổi ví dụ, không tự suy ra tương thích với schema sản phẩm khác.

Muốn đi tiếp: [khai báo](declarations.md) để hiểu `ObjectType`/`Link`/`Module`, [luồng thực thi và engine](engine.md) cho snapshot/binding/đọc có policy ở tầng lõi, và [host authority và vận hành](host-operations.md) cho phần host/IAM/approval mà lab này cố ý không dựng.
