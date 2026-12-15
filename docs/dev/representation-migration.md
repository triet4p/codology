# Migration representation/codec có kiểm

[← Tài liệu developer](README.md) · [Migration SQLite có version](schema-migration.md) · [Diff ngữ nghĩa](semantic-diff.md) · [Giải quyết revision đã pin](revision-resolution.md) · [Quyết định và giới hạn](evidence-and-limits.md)

`codology.adapters.sqlite.representation` mở rộng đường migration của host cho **đổi representation tường minh** trên dữ liệu đã có. Nó chỉ chuyển hệ số lưu trữ giữa hai scale của **cùng một unit** bằng lũy thừa 10 chính xác; không làm tròn, không đổi key, không renumber, không đổi tenant/scope/revision, không quy đổi tiền tệ hay FX. Dữ liệu không chuyển chính xác được bị từ chối trước khi ghi.

## Khi nào dùng

- Đổi scale của một field số (ví dụ `2 → 3`): giá trị `1234` ở scale 2 thành `12340` ở scale 3, nghĩa là `12.34` giữ nguyên.
- Đổi scale giảm (`3 → 2`) chỉ thành công khi **mọi** hệ số chia hết cho `10^(3-2)`; một hàng lẻ bị từ chối, không làm tròn.
- Không dùng cho đổi unit, đổi currency/exponent, đổi key/identity, đổi cardinality/visibility của Link hay gộp nhiều bước. Các thay đổi đó là contract/binding mới và bị từ chối ở đây.

## Đường dùng được

1. Author validate declaration và `preflight_binding()` cho **mapping nguồn** trên đúng tệp SQLite, như [migration SQLite](schema-migration.md).
2. Khai `RepresentationChange(identity, field, from_scale, to_scale, from_unit, to_unit)` cho từng field đổi scale. `field` là **tên cột đích** sau remap; `from_unit` và `to_unit` phải trùng nhau (`unitless` hoặc `percent_point`).
3. Đưa các change vào `SchemaMigration(..., changes=(...))` cùng `before`/`after` binding. Mỗi cặp binding vẫn phải giữ identity, definition version, tenant/scope/key/revision, tập field, Link target/cardinality/visibility và codec như trước.
4. Gọi `preflight_migration(plan, host)`. Hàm audit raw row, chuyển thử từng hệ số trong bộ nhớ, soạn digest đích mong đợi, rồi diễn tập DDL + chuyển dữ liệu trên bản sao. Chỉ `MigrationPreflight.ok` mới cho phép apply.
5. Gọi `apply_migration(plan, host, preflight)`. Trong một `BEGIN IMMEDIATE`, host thấy DDL rename/additive, chuyển hệ số theo đúng tenant + key, ghi marker, verify và commit; lỗi bất kỳ rolls back cả DDL lẫn dữ liệu. `MigrationReport.steps` ghi từng bước chuyển kèm số hàng.
6. Trước mỗi read/write mới, gọi `require_binding_version(host, after_bindings, to_version)`. Binding cũ và marker cũ bị từ chối; writer mới phải dùng codec/scale đích.

```python
from codology.adapters.sqlite.representation import RepresentationChange
from codology.adapters.sqlite.schema_migration import SchemaMigration, apply_migration, preflight_migration

plan = SchemaMigration(
    "records.rescale",
    "data-v1",
    "data-v2",
    before_bindings,
    after_bindings,
    changes=(RepresentationChange("books.entry", "amount_minor", 2, 3),),
)
checked = preflight_migration(plan, host)
if not checked.ok:
    raise RuntimeError([(item.phase, item.code, item.field) for item in checked.diagnostics])
report = apply_migration(plan, host, checked)  # verify trong transaction
```

## Phân loại thay đổi và từ chối

| Thay đổi | `code` | Kết quả |
| --- | --- | --- |
| Đổi identity của resource | `identity_set_changed`, `duplicate_identity` | Từ chối; không gộp resource. |
| Đổi definition version trong remap | `definition_version_changed` | Từ chối; đó là contract mới, không phải remap. |
| Đổi key column thành field khác | `key_conversion_refused`, `conversion_field_missing` | Từ chối; key được giữ nguyên byte, không renumber. |
| Đổi tenant/scope/revision | `identity_conversion_refused` | Từ chối; danh tính và revision không bị viết lại. |
| Đổi cột FK của Link | `link_conversion_refused` | Từ chối; RI giữ nguyên. |
| Đổi Link target/tập/hướng | `link_target_changed`, `link_set_changed`, `link_side_changed` | Từ chối. |
| Đổi cardinality hoặc visibility của Link | `link_cardinality_changed`, `link_visibility_changed` | Từ chối. |
| Đổi currency/codec pin | `codec_changed` | Từ chối; không FX. |
| Đổi unit trong cùng một scale | `unit_change_refused` | Từ chối; chỉ scale được chuyển. |
| Khai scale không đổi | `scale_unchanged` | Từ chối; không có việc để làm. |
| Hai change trên cùng field | `duplicate_conversion` | Từ chối; một field một change. |
| Field không có trong mapping đích | `conversion_field_missing` | Từ chối. |

## Audit dữ liệu và từ chối

| `code` | Nguyên nhân |
| --- | --- |
| `nonconvertible_value` | Giá trị lưu không phải số nguyên hoặc không chia hết cho scale đích; không làm tròn. |
| `inexact_conversion` | Scale giảm trên hệ số không chia hết. |
| `value_out_of_range` | Hệ số đích vượt signed 64-bit. |
| `duplicate_key`, `record_missing`, `dangling_reference`, `cross_tenant_reference` | Trùng/thiếu khóa, FK treo hoặc trỏ sang tenant khác; audit chạy trước và sau chuyển. |
| `record_changed` | Kết quả diễn tập khác digest mong đợi (key/revision/tenant/field ngoài change bị đổi). |
| `verify_failed`, `backup_unverified`, `preflight_required` | Apply không có preflight hợp lệ, backup không khớp, hoặc verify trong transaction thất bại; transaction rollback. |

Mọi từ chối là `MigrationRejected`/`MigrationPreflight.diagnostics` với `phase` và `code` ổn định; thông báo không chứa giá trị nghiệp vụ.

## Điểm rollback và dữ liệu ghi mới

- Backup là bản SQLite do `sqlite3.backup()` tạo **trước** DDL, nằm trong workspace do host đặt tên. Restore là thao tác **ngoài băng của host**, vào một tệp kiểm tra khác; migration không tự ghi đè tệp đang chạy và không tự hạ schema.
- Sau commit, marker mang version đích và mọi writer/reader mới phải qua binding đích + `require_binding_version`. Binding cũ không đọc được schema mới.
- Dữ liệu ghi **sau** migration ở representation đích không có trong backup. Restore backup sẽ làm mất/đưa các row đó về representation cũ; vì vậy host chỉ restore sau khi quiesce writer hoặc dùng forward-fix. Không có reverse migration tự động: muốn quay lại phải viết một migration mới có đủ audit/verify và chấp nhận chuyển đổi ngược tường minh.
- Nếu dữ liệu đích không chuyển được hoặc verify thất bại, tệp business không bị để lại trạng thái dở: DDL và phần dữ liệu đã chuyển trong transaction bị rollback; preflight refresh là bắt buộc trước lần apply kế tiếp.

## Giới hạn

- Chỉ SQLite file-backed qua `MigrationHost`; không PostgreSQL, không publish artifact, không chạy handler/authority, không chứng minh consumer cũ tương thích.
- Một marker cho toàn tệp: không migrate đồng thời, không zero downtime, không hai representation cùng đọc trong một tệp.
- Chỉ chuyển scale của field đã map; unit/currency/key/identity/cardinality/visibility phải giữ nguyên hoặc bị từ chối. Không suy diễn từ annotation, tên cột hay dữ liệu.
- Không có gate định lượng (latency/throughput/coverage/SLO) trong tài liệu này.

Harness và evidence trong mục này là hồ sơ cục bộ tại worktree này: script không được track và không có trong bản clone mới, nên lệnh chỉ chạy được tại worktree đã có sẵn script; liên kết/path vào `artifacts/` không phải bằng chứng truy cập được công khai.

## Bằng chứng

Harness tái lập: `.venv/Scripts/python.exe artifacts/sprint-10/artifacts/representation-evidence.py`; evidence tại `artifacts/sprint-10/artifacts/t11/evidence.json`. Kết quả worker: `artifacts/sprint-10/workers/S10-T11-A1.md`.
