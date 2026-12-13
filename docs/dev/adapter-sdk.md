# Adapter SDK cho tác giả adapter ngoài (Developer Preview)

[← Tài liệu developer](README.md) · [Cài artifact đã publish ngoài checkout](clean-install.md) · [Package adapter tham chiếu](../../adapter_packages/replenishment_reference_adapter/README.md)

Trang này là tuyến cho author viết một adapter đọc ngoài core: cài package
→ host chọn adapter tường minh qua SDK → chạy conformance → đối chiếu
capability. Adapter mẫu là
[`codology-replenishment-reference-adapter`](../../adapter_packages/replenishment_reference_adapter/README.md),
một distribution riêng cài non-editable cạnh `codology`, không nằm trong
core và không thay declaration hay bảng dispatch nào.

Ba loại claim capability không dùng thay nhau: **khai báo** (host chọn
capability trong binding request), **conformance** (harness quan sát trên
một profile/fixture cụ thể) và **runtime proof** (binding sống kiểm lại
capability trước từng thao tác). Khung chi tiết ở mục 5.

## 1. Cài đặt

SQLite baseline chạy bằng thư viện chuẩn, không cần bật extra nào của
`codology` (không `host`, không `postgres`):

```bash
uv build --wheel --out-dir dist-core .
uv build --wheel --out-dir dist-adapter adapter_packages/replenishment_reference_adapter
uv venv .venv-adapter
uv pip install --python .venv-adapter/Scripts/python.exe --no-deps dist-core/*.whl dist-adapter/*.whl
```

Trên POSIX, đường interpreter tương đương là `.venv-adapter/bin/python`.
Từ package index hoặc wheel của tác giả, lệnh tương đương là cài
`codology` và package adapter của bạn vào cùng một môi trường; adapter
tham chiếu khai phụ thuộc `codology>=0.1.0,<0.2.0`. Import bề mặt SDK
không nạp driver tùy chọn hay module adapter backend:

```python
import codology.adapter_sdk as sdk

assert len(sdk.__all__) == 11
```

## 2. Bề mặt được công bố

Chỉ `codology.adapter_sdk` là điểm vào của author; root `codology` không
re-export các tên này. Danh sách Preview đúng bằng `__all__` của
submodule (11 tên): `AdapterBindingError`, `AdapterBindingRequest`,
`AdapterCapabilityRefused`, `AdapterFactory`, `AdapterMappingRefused`,
`AdapterResource`, `BoundExternalAdapter`, `ExternalReadProvider`,
`InvalidAdapterRequest`, `ReadCapability`, `bind_external_adapter`.
Harness conformance nằm ở submodule riêng
`codology.adapter_sdk.conformance` với `ConformanceCase`,
`ConformanceProfile`, `CaseResult`, `ConformanceReport`,
`ConformanceStatus`, `evaluate_profile`, `run_conformance`.

Không có registry và không đọc env: host khai một
`AdapterBindingRequest` (published snapshot, mapping codec đã pin theo
từng resource gồm cột hệ thống key/tenant/scope/revision và Link,
`mapping_version`, tập capability đọc chọn tường minh) và truyền adapter
factory tường minh vào `bind_external_adapter(request, factory)`. SDK
kiểm mapping khớp snapshot và điều kiện capability **trước khi factory
chạy**, kiểm provider khớp capability đã chọn ngay tại bind, và mỗi thao
tác trên `BoundExternalAdapter` kiểm lại capability trước khi chạm dữ
liệu. Cặp capability đọc là toàn bộ từ vựng: `ReadCapability.QUERY` và
`ReadCapability.LINK`; `LINK` phải đi kèm `QUERY`.

## 3. Chọn package tham chiếu tường minh

```python
from codology.adapter_sdk import (
    AdapterBindingRequest,
    ReadCapability,
    bind_external_adapter,
)
from replenishment_reference_adapter import (
    REFERENCE_MAPPING_VERSION,
    reference_resources,
    sqlite_readonly_factory,
)

request = AdapterBindingRequest(
    published_snapshot,  # host tạo từ declaration đã publish, giữ nguyên
    reference_resources(),
    frozenset({ReadCapability.QUERY, ReadCapability.LINK}),
    REFERENCE_MAPPING_VERSION,
)
bound = bind_external_adapter(request, sqlite_readonly_factory(source_path))
```

Adapter tham chiếu đọc typed và traverse Link một hop trên layout vật lý
riêng (`dim_warehouse_v3`/`dim_supplier_v3`/`fact_product_v3`) qua SQLite
URI chỉ-đọc. Các refusal của tuyến này:

- Mapping lệch snapshot (kể cả definition version codec không có trong
  snapshot) bị `AdapterMappingRefused` tại bind, trước khi factory chạy.
- Chọn `LINK` mà không chọn `QUERY`, hoặc provider thiếu cổng link
  (`supports_route`/`execute_route`), bị `AdapterCapabilityRefused` tại
  bind. Gọi `bound.require(capability)` với capability chưa chọn cũng bị
  từ chối tương tự trước khi chạm provider.
- Request rỗng/trùng shape bị `InvalidAdapterRequest`.
- Không có capability ghi để chọn: bind Action `order` qua deployment
  adapter này phục vụ bị từ chối vì thiếu atomic capability — trước
  handler, unit of work, ledger entry hay outbox intent — và không có
  fallback sang backend built-in. Claim tập `active` bị từ chối
  fail-closed vì layout tham chiếu không mang lifecycle state để chứng
  minh.

## 4. Chạy conformance

Author đưa đúng request/factory mà host sẽ bind vào một
`ConformanceProfile`; harness chỉ dùng bề mặt SDK đã công bố và không
phụ thuộc adapter tham chiếu:

```python
from codology.adapter_sdk.conformance import ConformanceProfile, run_conformance

reports = run_conformance(
    (ConformanceProfile("mine", request, factory),)
)
report = reports[0].to_dict()  # JSON-serializable: profile, cells, results
```

Mỗi profile tự động chạy bốn probe bind nội tại: `bind` cho từng
capability đã chọn, `bind/mapping-drift`, `bind/capability-prerequisite`
và `bind/provider-capability`. Case riêng của author khai bằng
`ConformanceCase(name, capability, probe, oracle, expected=...,
expect_refusal=...)` — `oracle` là nguồn kỳ vọng độc lập bắt buộc — và
chỉ chạy khi bind thành công. Mỗi kết quả ghi expected/observed/oracle;
`ConformanceReport.cell(capability)` gấp theo capability × profile với
thứ tự ưu tiên `failed` > `refused` > `verified` > `not evaluated`:

| Trạng thái | Nghĩa |
|---|---|
| `verified` | Kỳ vọng khớp quan sát, gồm cả refusal đúng loại ở probe |
| `refused` | Bind bị từ chối đúng biên SDK (mapping drift, thiếu capability) |
| `not evaluated` | Ca chưa chạy được — ví dụ cell `link` của profile query-only, hoặc probe bị preflight mapping chặn trước; **khác với bị từ chối** |
| `failed` | Quan sát lệch kỳ vọng/oracle |

## 5. Đối chiếu capability: declared ≠ conformance ≠ runtime proof

| Claim | Nghĩa | Bằng chứng nằm ở đâu |
|---|---|---|
| Declared | Host chọn `{query, link}` trong `AdapterBindingRequest`; SDK kiểm điều kiện tiên quyết và cổng provider tại bind | Request + refusal tại bind (`AdapterMappingRefused`/`AdapterCapabilityRefused`/`InvalidAdapterRequest`) |
| Conformance | Harness quan sát đúng profile này trên fixture này: cell capability là `verified`/`refused`/`not evaluated`/`failed` kèm oracle | `ConformanceReport.to_dict()` |
| Runtime proof | Binding sống kiểm lại capability và mapping trước từng thao tác (`fetch`/`resolve`/`execute_link_route`) dưới grant/policy của host | Phiên chạy thật qua bound adapter; xem [quickstart](replenishment-quickstart.md) cho đường đọc/traverse có quản trị |

Một cell `verified` không phải cam kết production cho catalog khác, và
một capability đã khai không tự thành PASS. Harness này đo contract của
adapter ngoài; nó không thay oracle nghiệp vụ độc lập, đường fault/recovery
hay các disposition backend đã công bố (SQLite local-only không cần extra;
PostgreSQL/Databricks giữ nguyên bố cục trước đây, không suy parity mới).

## 6. Giới hạn của Preview

- Chỉ vòng đọc (`query`, `link`); không có bề mặt ghi, stable wire hay
  định dạng cursor/ref được công bố.
- Adapter tham chiếu là ví dụ để đối chiếu, không phải backend lõi: nó
  chỉ đọc, mở source bằng URI SQLite chỉ-đọc và từ chối fail-closed claim
  không chứng minh được trên layout của nó.
- Muốn thêm package khác vào cùng tuyến, giữ nguyên ba bước: cài
  non-editable ngoài checkout, bind tường minh bằng factory của package,
  chạy cùng harness và đọc kết quả theo bảng trạng thái ở mục 4.
