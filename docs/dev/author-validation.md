# Validate declaration và preflight host

[← Khai báo](declarations.md) · [Bộ fixture test](author-test-kit.md) · [Semantic diff](semantic-diff.md) · [Chạy kiểm tra](testing.md) · [Profile và tương thích](profile-compatibility.md) · [Developer Contract](../official/design/developer-contract.md) · [Schema Evolution](../official/design/schema-evolution.md)

Bề mặt author là **API Python nhúng, experimental**: gọi trực tiếp trong process, chưa có CLI, transport, JSON/wire hay hợp đồng phiên bản dài hạn. `validate_modules()` là cửa tĩnh; `preflight_binding()` là cửa host **opt-in**, chỉ chạy khi host tự cung cấp backend scope. Thành công ở một cửa **không** là bằng chứng ở cửa kia, và cả hai không phải chứng nhận deploy.

## Static: Load → Link → Snapshot

```python
from pathlib import Path

from codology import (
    Capability,
    ModuleDeclarations,
    Provider,
    validate_modules,
)
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.value_codec import StorageProfile
from codology.read.mapping import ResourceBinding


def check(
    groups: tuple[ModuleDeclarations, ...],
    database: Path,
    bindings: tuple[ResourceBinding, ...],
) -> None:
    result = validate_modules(*groups)
    if not result.ok:
        for item in result.diagnostics:
            print(item.phase.value, item.code, item.field, item.message)
        return

    published = result.require_snapshot()
    print(published.lookup("guide.member", "1.0.0").exported)

    host = HostPreflight(
        StorageProfile.SQLITE,
        database,
        bindings,
        Provider("author-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
    )
    report = preflight_binding(result, host)
    if not report.ok:
        for item in report.diagnostics:
            print(item.phase.value, item.code, item.message)
```

`validate_modules()` nhận các nhóm `ModuleDeclarations` do author ghép tường minh. Nó chạy lần lượt Load, Link, Snapshot và dừng ở phạm vi đầu tiên sai. Kết quả có `ok`, `diagnostics`, `loaded`, `linked`, `snapshot`; `require_snapshot()` trả snapshot hoặc nêu diagnostics. Mỗi `ValidationDiagnostic` mang `phase` (`load`, `link`, `snapshot`, `preflight`), `code`, `message` và tuỳ chọn `module`, `identity`, `field` — đủ để sửa khai báo mà không cần đọc internals.

| Pha | Lỗi được gán đúng pha |
| --- | --- |
| `load` | Identity logic trùng, hai module cùng nhận một declaration, field lạ trong thân khai báo, module thiếu identity/version, Interface khai behavior/authority/link/default, Composition thiếu identity hoặc khai field/behavior/authority. |
| `link` | Reference không resolve, tên ambiguous, đích không export, sai kind, dependency/calls sai, chữ ký handler sai, annotation `ObjectRef[T]` không khớp; `implements` sai identity/version, chưa export, field shape lệch hoặc xung đột field/Link; Composition rỗng/trùng member, contract/member sai kind/version, member không `implements` đúng Interface. |
| `snapshot` | Lỗi đóng băng graph thành `(identity, version)`; lookup sau đó chỉ theo cặp chính xác, không `latest`. |
| `preflight` | Chỉ các lỗi do host scope, mapping, schema/key/FK/tenant/capability hoặc điều kiện chưa validate tĩnh. |

`implements` sai version/export hoặc field shape lệch dừng ở `link` với code `interface_mismatch` (lỗi reference dùng `unresolved_reference`, `not_exported` hoặc `wrong_kind`); `validate_modules()` không publish snapshot trong các ca đó.

`Composition` rỗng, member trùng, contract/member không resolve, sai kind/version, không export hoặc member không khai `implements` đúng contract dừng ở `link` với code `invalid_composition` (lỗi reference dùng `unresolved_reference`, `not_exported` hoặc `wrong_kind`); `validate_modules()` không publish snapshot. Snapshot ghi cạnh `contract`, `member`, `implements` và fingerprint canonical của exact membership; đổi thứ tự khai không đổi fingerprint.
`Function.dependency` pin đúng một `Composition` được Link kiểm identity/version, kind và export rồi publish như một cạnh `dependency` riêng trong snapshot. Cạnh đó không sinh `reads`/`writes` theo member, không chạy handler và không cấp quyền đọc row. Sai kind/version, reference không resolve hoặc không export, và annotation handler là `Interface`/`Composition`, dừng ở `link` với code `wrong_kind`, `unresolved_reference` hoặc `not_exported`; `validate_modules()` không publish snapshot.

Snapshot độc lập class/file/table/column Python; đổi tên class hay cột vật lý không tự đổi identity. Static layer **không đọc thân handler**, không import lén, không biết policy/host, không mở DB và không chạy handler. Nó cũng không tự chứng minh rằng mọi Python tùy ý được phân tích hết.

## Preflight host opt-in

`preflight_binding()` chỉ chạy sau khi `result.ok`. Host phải tự khai:

- `StorageProfile` và `database`: phạm vi của helper này. `preflight_binding()` hiện hỗ trợ tệp SQLite local; backend khác trả `unsupported_backend`. Entry point PostgreSQL product-candidate riêng là `bind_postgres()` — xem [hướng dẫn adapter](postgres-product-adapter.md); đây là mapping do host khai và evidence candidate riêng, không phải phần mở rộng hay fallback của helper SQLite này.
- `ResourceBinding` cho từng definition version: bảng, cột, `key_column`, `version_column`, `tenant_column`, `scope_column` và các `LinkBinding` có optionality tường minh. Binding sai identity/version, sai export, sai hướng/cardinality bị từ chối trước khi đọc DDL.
- `Provider` với capability host tự khai. Action có `commitRequirement = ATOMIC` cần `Capability.ATOMIC_TRANSACTION`; Action có `effects` cần `Capability.OUTBOX`. Preflight không cấp quyền hay suy capability từ FK/DDL.

Preflight mở file đã khai ở chế độ chỉ đọc DDL (`PRAGMA`), rồi kiểm: cột mapped tồn tại, key/version/tenant/scope không nullable và có ràng buộc unique `(tenant, key)` đúng; FK tenant-scoped khớp chiều source/target đã khai; optionality khớp nullability của cột FK; `unique_target` khớp chỉ số unique; capability cần thiết được provider khai. `schema_drift`, `key_drift`, `tenant_drift`, `foreign_key_drift`, `mapping_drift` và `capability_missing` đều dừng trước khi có proof. Kết quả xanh trả `PreflightReport` với `graph` và `LinkMappingProof` gắn đúng file/DDL; proof là bằng chứng mapping, không phải grant, route capability hay lệnh chạy runtime.

## Miền thứ hai và diagnostics

Cùng một cửa chạy được cho hai miền độc lập: author chỉ thêm nhóm `ModuleDeclarations` mới, không sửa engine hay dùng internals. Xếp hai module có cùng `identity` sinh `duplicate_identity` ở `load`; bỏ một target khỏi nhóm sinh `unresolved_reference` ở `link`; bỏ target khỏi `exports` sinh `not_exported`; sửa tên tham số handler sinh `handler_mismatch`; đổi version trong `ResourceBinding` sinh `mapping_drift` ở `preflight`. Các fixture tương ứng nằm trong [`tests/test_authoring.py`](../../tests/test_authoring.py).

## Inspect theo quyền

`describe_authored_model(validation)` là góc nhìn **author tin cậy**: trả toàn bộ definition từ model đã validate, kèm `ValidationDiagnostic` của chính `validate_modules()`. Đây là dữ liệu author tự khai, **không** phải grant; host không được đưa góc nhìn này cho caller thay cho cửa có quyền.

`inspect_model(validation, authority, policy, ticket, child=..., channel=...)` là góc nhìn caller. Host truyền `HostReadAuthority`, `HostPolicyAuthority`, `HostSession` và cặp child/channel đã binding. Hàm tự lấy một snapshot grant **live mới** qua `authority.snapshot(...)` trên mỗi lời gọi; caller không đưa `HostGrantSnapshot`, `HostReadSnapshot`, principal hay identity tự dựng. Quyền metadata là một operation riêng: `HostMetadataGrant` khai exact definition, scopes và từng field/member được phép, rồi snapshot live kiểm lại từng tuple. Read/projection/edge/invoke grant hay `exported` không cấp quyền metadata; ngược lại, metadata grant cũng không cấp read, query hay handler.

Caller thấy `interfaces` (field spec exact: logical type, `required`, `nullable`, `unit`) và `compositions` (contract exact cộng chỉ các member có grant). Field, contract hay member không được phép bị bỏ hoàn toàn; fingerprint của membership không bao giờ xuất hiện ở caller, kể cả khi mọi member đều thấy. Vì vậy absent và hidden cho cùng output, không có count, cạnh hay dấu hiện diện để phân biệt.

```python
from codology import describe_authored_model, validate_modules
from codology.host.read.inspection import inspect_model

result = validate_modules(*groups)
if not result.ok:
    print(describe_authored_model(result).diagnostics)
else:
    view = inspect_model(
        result,
        host_read_authority,
        policy,
        ticket,
        child=child,
        channel=channel,
    )

Kết quả là dataclass bất biến trong process: `owner`, `exported`, identity/version, field và metadata `Value`, hướng/cardinality/optionality/visibility của `Link`, dependency đã resolve, cùng params/result/reads/writes/calls/commit requirement của `Function`/`Action`, cộng field spec của `Interface` và membership đã grant của `Composition`. Không có serialization, CLI, wire format hay cam kết ổn định theo D1; không có trường `count`/`total` và caller không nhận membership fingerprint. Definition, field, cạnh, contract, member, dependency bị từ chối, private hoặc không có sẵn bị **bỏ hoàn toàn**: không tên, không mapping bảng/cột/FK, không số lượng và không dấu hiện diện. Mọi lỗi authority, binding hoặc model đều là cùng một `InspectionRefused` với `code` `DENIED`, `phase` `preflight` và thông điệp cố định từ `codology.errors.CodologyError`, nên caller không phân biệt được denied, hidden, unavailable hay absent và không parse text. Grant bị thu hồi có hiệu quả ở lời gọi tiếp theo.

Inspect không mở DB hay DDL, không đọc business row, không dùng `LinkMappingProof` làm grant và không gọi handler — kể cả handler của `Function`/`Action` được liệt kê.

## Giới hạn và non-claim

- Validate tĩnh thành công **không** có nghĩa artifact đã publish, đã cài, schema/data đã migrate, grant live còn hiệu lực hay action có thể chạy: [`profile-compatibility.md`](profile-compatibility.md) giữ nhãn experimental cho bề mặt này.
- Preflight xanh không chứng minh tương thích, deploy readiness, product profile PostgreSQL đã được owner duyệt, atomic commit, authority, phân tích Python tổng quát hay consumer ngoài process.
- Không có CLI, wire format, stable API commitment hay entry point registry mới; đây là import Python trong process do host dựng.
- Không đọc/ghi business row, không gọi handler, không tự seed/provision, không lưu secret trong kết quả.
