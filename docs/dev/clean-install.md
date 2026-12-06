# Cài artifact đã publish ngoài checkout

[← Tài liệu developer](README.md) · [Kênh artifact bất biến](artifact-channel.md) · [Build có provenance](artifact-build.md) · [Giới hạn bằng chứng](evidence-and-limits.md)

Trang này mô tả đường cài **non-editable** từ artifact đã pull qua [kênh thử nghiệm](artifact-channel.md), chạy bằng package đã cài thay vì source checkout. Đây là bàn giao thủ công cho host/author; không mở package index công khai, không ký artifact và không thay quyết định license hay hỗ trợ sản phẩm của owner.

## Điều kiện

- Artifact đã publish vào kênh nằm trong workspace và đã được kiểm byte/dependency closure theo [nguồn tin cậy riêng](artifact-channel.md#tin-cậy-tách-khỏi-payload). Digest không được lấy từ payload hay index kênh.
- Một checkout cô lập của revision đã kiểm và một môi trường **sibling** nằm ngoài checkout đó, cả hai đều trong workspace. Các lệnh cài/smoke chạy với `cwd` ngoài checkout và `PYTHONPATH` rỗng.
- Lock file đã ghim closure của extra được chọn. Wheel base import được mà không cần extra nào: root `codology` và `codology.declarations` không kéo module host/adapters, driver hay I/O. Extra `host` chỉ cần cho thao tác authority có Argon2id; SQLite host chạy với `[host]` không cần psycopg. Không có dependency runtime từ `dev`, `conformance/` hay `examples/`.

For the PostgreSQL product boundary, install the same wheel with the `host` and
`postgres` extras (`codology[host,postgres]`) in a second clean environment;
the SQLite-only host profile (`codology[host]`) needs no `psycopg`. The
`conformance/` tree stays a runner
fixture and is never a runtime requirement of the wheel. Endpoint, schema and
role values are explicit `PostgresHost` constructor inputs drawn from the
host's own config/secret store, never baked into the package or read from the
environment.

## Các bước

1. **Pull theo pin.** Dùng `codology.artifacts.channel.pull()` với `ArtifactRef` có version cụ thể, `ChannelPolicy` trỏ kênh trong workspace và `TrustPolicy` dựng từ evidence build + digest đáng tin ở ngoài kênh. Mọi thao tác với `latest`, digest sai, closure sai, provenance sai hoặc artifact bị đổi bị từ chối; `list_versions()` chỉ để khám phá, không resolve execution.
2. **Tạo env sạch.** `uv venv <env sibling>` rồi `uv pip install --python <env> --require-hashes -r <requirements>` với dòng wheel đã pull kèm digest đáng tin và các dòng closure đã ghim. Đây là cài non-editable: package nằm trong `site-packages` của env.
3. **Xác nhận nguồn import và metadata.** Trong env sạch, kiểm `codology.__file__` nằm dưới `site-packages`, `__version__` và `importlib.metadata` khớp version đã pin, `Requires-Python`, `Provides-Extra` và `Requires-Dist` khớp profile đã công bố; danh sách phân phối chỉ gồm package và closure đã ghim.
4. **Smoke công khai.** Từ `cwd` ngoài checkout, dùng bề mặt đã tài liệu hóa để validate một module, inspect graph theo author và chạy một query có policy trên SQLite thật kèm ca từ chối. Không import `examples/`, `conformance/`, `tests/` hay driver PostgreSQL cho đường này.
5. **Kiểm từ chối.** Digest sai hoặc thiếu, closure dependency sai và bytes artifact bị đổi phải bị chặn trước khi cài/import; hash sai trong requirements làm `uv pip install` dừng với lỗi hash mismatch.

Harness tái lập toàn bộ các bước trên, gồm cả việc tạo checkout cô lập từ `HEAD`:

```text
.venv/Scripts/python.exe artifacts/sprint-10/artifacts/install-evidence.py
```

Kết quả ghi tại [evidence cài sạch](../../artifacts/sprint-10/artifacts/t08/evidence.json).

## Giới hạn

- Kênh là workspace-local, không network, không publish công khai, không push Git và không release.
- Artifact wheel được kiểm ở bước build; module kênh được thêm ở bước publish nên **không nằm trong wheel đã build**. Vì vậy pull dùng code của checkout cô lập đã kiểm, còn smoke dùng đúng package đã cài. Đây là ranh giới của candidate hiện tại, không phải cam kết đóng gói kênh vào wheel.
- Chưa resolve pin cho execution, migration/rollback, PostgreSQL sản phẩm, ký, license hay support matrix; các quyết định D2/D5/D6 vẫn do owner.
