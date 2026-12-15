# Migration SQLite có version, preflight và điểm phục hồi

[← Tài liệu developer](README.md) · [Validate và preflight](author-validation.md) · [Giải quyết revision đã pin](revision-resolution.md) · [Diff ngữ nghĩa](semantic-diff.md) · [Quyết định và giới hạn](evidence-and-limits.md) · [Schema Evolution](../official/design/schema-evolution.md) · [Developer Contract](../official/design/developer-contract.md)

`codology.adapters.sqlite.schema_migration` là đường tích hợp cho **host sở hữu DDL và dữ liệu**. Nó không tự ý đổi schema đang phục vụ, không xóa ledger/outbox và không hạ cấp khi rollback. Framework cung cấp preflight, diễn tập trên bản sao, một giao dịch có verify và một tệp backup làm điểm phục hồi; host quyết định restore hay forward-fix.

## Đường dùng được

1. Author/chạy `validate_modules()` và `preflight_binding()` cho **mapping nguồn** trên đúng tệp SQLite (xem [validate và preflight](author-validation.md)). Mapping nguồn và đích phải cùng `identity`, cùng definition `version`, cùng codec/currency và cùng tập link; khác đi là từ chối, không ép kiểu.
2. Khai `SchemaMigration(name, from_version, to_version, before, after, additions)`. Mỗi cặp binding trước/sau mô tả đúng phép đổi vật lý: đổi tên bảng, đổi tên cột `key`/`version`/`tenant`/`scope`/cột field/FK, và các `AddColumn` nullable mới ở cuối danh sách cột đích. Giá trị được chuyển nguyên vẹn; key logic, tenant, revision, codec và ràng buộc unique/FK được giữ. Khi cần đổi scale/representation tường minh, thêm `changes` và xem [migration representation/codec](representation-migration.md); đổi unit, key, identity hay cardinality/visibility vẫn bị từ chối.
3. Khai `MigrationHost` với tệp business, **đường dẫn backup mới**, thư mục scratch trong workspace, kết quả validate, provider SQLite, `adopt_unmarked_source` chỉ bật khi host chấp nhận nhận một tệp chưa có marker, và `expected_counts` từ observer độc lập để chặn record thiếu. Marker là một hàng duy nhất cho toàn tệp, không phải một hàng cho mỗi migration.
4. Gọi `preflight_migration(plan, host)`. Hàm đọc DDL/row qua kết nối độc lập, audit tenant/key/Ri, đối chiếu `expected_counts`, rồi sao tệp sang shadow và áp dụng toàn bộ DDL ở đó. Nó chạy lại `preflight_binding()` cho mapping đích trên shadow. Tệp business không đổi; `MigrationPreflight.ok` là điều kiện duy nhất để đi tiếp.
5. Gọi `apply_migration(plan, host, preflight)`. Backup tệp thật trước DDL, rồi `ALTER TABLE` trong một `BEGIN IMMEDIATE`, ghi marker `codology_schema_version` (một hàng `name = 'schema'`, kèm digest DDL), verify trong cùng transaction và commit. Kết quả `MigrationReport` mang digest trước/sau, số row theo resource, các bước DDL và đường dẫn backup.
6. Trước mỗi read, host gọi `require_binding_version(host, bindings, expected_version)`. Mapping cũ sau remap bị từ chối `mapping_drift`; marker mang version khác bị từ chối `schema_version_drift`. Không có suy diễn từ pin artifact sang schema hay mapping.

Ví dụ tối thiểu, dùng API trong process (không có CLI/wire contract được công bố):

```python
from codology.adapters.sqlite.schema_migration import (
    AddColumn,
    MigrationHost,
    SchemaMigration,
    apply_migration,
    preflight_migration,
    require_binding_version,
)

plan = SchemaMigration(
    "records.remap", "data-v1", "data-v2", before_bindings, after_bindings,
    (AddColumn("guide.member", "note", "TEXT", "backfilled"),),
)
host = MigrationHost(database, backup_path, scratch_dir, validation, provider,
                     adopt_unmarked_source=True, expected_counts=observed_counts)
checked = preflight_migration(plan, host)
if not checked.ok:
    raise RuntimeError([item.code for item in checked.diagnostics])
report = apply_migration(plan, host, checked)
gate = require_binding_version(host, after_bindings, "data-v2")
assert gate.ok  # mapping cũ hoặc marker cũ đều bị từ chối
```

## Audit và tín hiệu từ chối

| `code` | Nguyên nhân |
| --- | --- |
| `duplicate_identity`, `identity_set_changed`, `definition_version_changed`, `codec_changed`, `link_target_changed`, `addition_mismatch`, `rename_ambiguous` | Khai báo migration không đúng phép đổi lossless được phép. |
| `schema_version_unknown`, `schema_version_drift`, `schema_drift`, `schema_marker_drift` | Tệp không có marker được host nhận, marker/chuỗi DDL không khớp nguồn đã khai. |
| `mapping_drift`, `nullable_identity`, `unique_key_drift`, `duplicate_key`, `dangling_reference`, `cross_tenant_reference` | DDL hoặc dữ liệu lệch mapping, khóa nullable/trùng, hoặc FK trỏ sai tenant. |
| `record_missing`, `record_changed` | Số row khác baseline observer, hoặc phép diễn tập/live làm đổi key, revision, tenant, scope, dữ liệu hay FK. |
| `preflight_required`, `rollback_point_unavailable`, `backup_unverified`, `verify_failed` | Gọi apply khi chưa có preflight hợp lệ, backup không tạo được/khớp, hoặc verify cuối cùng sai. |
| `outside_workspace`, `database_missing`, `unsupported_backend`, `static_validation_required` | Sai phạm vi tệp/backend hoặc chưa có validation tĩnh. |

Mọi từ chối là `MigrationRejected` với `diagnostics` có `phase` và `code` ổn định; thông báo không chứa giá trị nghiệp vụ. Khi preflight thất bại, `apply_migration` không tạo backup và không viết vào tệp business. Khi verify trong transaction thất bại, transaction bị rollback.

## Observer và điểm phục hồi

Observer của host phải mở **kết nối read-only riêng**, đọc raw row và các bảng ledger/approval/outbox trước và sau, rồi đối chiếu key, instance revision, tenant/scope, giá trị và FK theo mapping đích. Bằng chứng của task này ghi digest trước/sau và xác nhận ledger/approval/outbox không đổi; observer không đi qua object engine hay tin vào thông báo của migration.

Điểm phục hồi là một tệp SQLite thật do `sqlite3.backup()` tạo trước DDL, nằm trong workspace do host chọn tên. Nó là tài liệu phục hồi **do host vận hành ngoài băng**: restore sang một tệp khác để kiểm, không tự động ghi đè tệp đang chạy, không đổi pin/ledger/approval/outbox. Rollback mặc định chỉ đổi đường phục vụ request mới; nếu schema đã có dữ liệu ghi sau migration mà bản cũ không đọc được, dừng hoặc forward-fix theo quyền host. Không có reverse migration tự động.

## Giới hạn

- Một marker cho **toàn tệp**: hai tiến trình không được migrate cùng một tệp đồng thời; migration kế tiếp phải lấy `from_version` bằng version hiện hoạt động. Không hứa zero downtime hay hai schema versions đọc đồng thời trong một tệp.
- `MigrationHost` dùng đường dẫn tương đối trong workspace; không có đường dẫn máy cố định. Marker chỉ lưu version do host khai và digest DDL; nó không pin package, definition, policy, driver hay dữ liệu và không thay thế resolution của artifact.
- Preflight đọc DDL và audit row nhưng không chạy handler, không đọc authority/policy live, không chứng minh consumer cũ tương thích và không thay full conformance. Không đo latency/throughput/coverage hay đưa support matrix vào đây.
- Trang này chỉ mô tả helper migration SQLite. Một rehearsal migration PostgreSQL riêng nằm trong [T19](../../artifacts/sprint-10/workers/S10-T19-A1.md) và [bằng chứng adapter PostgreSQL](postgres-product-adapter.md#7-evidence-and-limits); chúng không chứng minh API migration tổng quát, D5 profile do owner chọn, rollback production hay cam kết hỗ trợ.

Harness, evidence và liên kết trong phần này (kể cả rehearsal được dẫn ở mục Giới hạn) là hồ sơ cục bộ tại worktree này: script không được track và không có trong bản clone mới, nên lệnh chỉ chạy được tại worktree đã có sẵn script; liên kết/path vào `artifacts/` không phải bằng chứng truy cập được công khai.

## Bằng chứng

Harness tái lập: `.venv/Scripts/python.exe artifacts/sprint-10/artifacts/migration-evidence.py`; evidence tại `artifacts/sprint-10/artifacts/t10/evidence.json`. Kết quả worker: `artifacts/sprint-10/workers/S10-T10-A1.md`.
