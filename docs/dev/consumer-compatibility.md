# Consumer cũ, ref và cursor qua version

[← Tài liệu developer](README.md) · [Giải quyết revision đã pin](revision-resolution.md) · [Migration schema](schema-migration.md) · [Migration representation](representation-migration.md) · [Bằng chứng, quyết định và giới hạn](evidence-and-limits.md) · [Consumer Contract](../official/design/consumer-contract.md) · [Schema Evolution](../official/design/schema-evolution.md)

Trang này công bố **profile thử** cho một consumer không sửa khi host đổi artifact, dữ liệu vật lý hoặc binding. Đây là kết quả diễn tập trong workspace, không phải support matrix phát hành, không phải cam kết cho PostgreSQL sản phẩm hay wire format ngoài process.

## 1. Trục version được đọc riêng

Một tổ hợp chỉ được coi là tương thích khi từng trục dưới đây đúng; trục xanh không kéo trục khác lên.

| Trục | Được pin trong diễn tập | Không được suy ra |
| --- | --- | --- |
| Artifact | Wheel B1 `0.1.0` và B2 `0.1.1` đã cài non-editable trong env riêng, digest lấy từ trust ngoài payload. | Cùng code không có nghĩa mọi definition revision đều chạy; artifact không chứa migration, policy hay dữ liệu. |
| Definition | Consumer và host cùng exact `compat.record@1.0.0` (kèm `compat.owner`, `compat.tag`, Function và Action). | Host phục vụ `2.0.0` không được tự hạ/ánh xạ về `1.0.0`. |
| Dữ liệu/schema | `data-v1` và `data-v2` được tạo bởi migration có version: đổi tên bảng và cột key/revision/tenant/scope, thêm một cột nullable. Cột quan hệ và cột chiếu giữ nguyên; đổi tên hai loại cột đó **không** nằm trong bằng chứng này. | Migration không đổi identity, definition version, codec/currency hay thứ tự field; không hạ schema khi rollback. |
| Binding/codec | Mapping v1 hoặc v2 do host khai; codec revision 1 pin scale/unit cho `rate` và `ceiling`. | Mapping mới không làm ref/cursor cũ đổi nghĩa; cursor không phải grant. |
| Ref/instance | `VersionedRef` in-process ghim definition, key, revision và provenance tenant/scope. | Ref không phải wire value; ref cũ không được retarget sang row/tenant/type khác. |

## 2. Ma trận tổ hợp đã chạy

Cùng một bộ bytes consumer (`consumer_b1.py` + `consumer_contract.py`, digest ghi trong evidence) chạy trong cả hai env đã cài.

| Tổ hợp | Artifact | Definition | Dữ liệu / mapping | Kết quả |
| --- | --- | --- | --- | --- |
| `b1-artifact__v1-data` | B1 `0.1.0` | `1.0.0` | `data-v1`, mapping v1 | **Tương thích**: baseline. |
| `b2-artifact__v1-data` | B2 `0.1.1` | `1.0.0` | `data-v1`, mapping v1 | **Tương thích**: cùng query/count/cursor, traversal, ref, Function, Action và lỗi đã che. |
| `b1-artifact__v2-remapped-data` | B1 `0.1.0` | `1.0.0` | `data-v2`, mapping v2 | **Tương thích**: deployment migration; consumer không sửa. |
| `b2-artifact__v2-remapped-data` | B2 `0.1.1` | `1.0.0` | `data-v2`, mapping v2 | **Tương thích**: như trên. |

Bốn tổ hợp trả cùng key/order/count/cursor shape, cùng giá trị typed (`12.50`, `100.00`, `None` khác field vắng), cùng tập đích `T-2, T-1` cho cả explicit và discovered traversal, cùng Function result, cùng một Action `COMMITTED`, và cùng payload từ chối đã che cho deny/revoke.

## 3. Tổ hợp bị từ chối, không tự thích nghi

| Ca | Quan sát | Ý nghĩa hợp đồng |
| --- | --- | --- |
| Host chỉ phục vụ definition `2.0.0` | `CodecBindingError` ở typed boundary và `UnsupportedSecureQuery` ở raw query gate; không đọc row, không chạy Action. | Không có fallback version, không retarget ref sang revision mới. |
| Cursor phát hành dưới mapping v1 dùng trên mapping v2 | `InvalidCursor`: cursor gắn với definition, grant, predicate, order, policy revision và binding fingerprint. | Đổi binding/codec làm cursor cũ mất hiệu lực; cùng mapping thì cursor tiếp tục đúng trang. |
| Ref cũ sau remap | Resolve đúng key/row logic và giá trị typed; revision giữ nguyên nếu dữ liệu chưa đổi. | Ref in-process sống qua remap vật lý, không đổi nghĩa. |
| Ref cũ sau khi row đổi revision | Action lần hai trả `StalePlan`; không ghi lần nữa. | Stale ref không được tự nâng revision. |
| Ref cùng key ở tenant khác | Resolve bằng grant tenant hiện tại trả `None`/bị từ chối; canary của tenant kia không xuất hiện trong read cục bộ. | Key trùng giữa tenant hợp lệ không tạo retarget. |
| Ref cùng key khác type | Resolve dưới grant của type khác trả `None`. | Type là một phần identity của ref. |
| Deny/revoke | Query `ReadDenied`, Function `FunctionCallDenied`, Action `DENIED`; message không chứa key, giá trị hay tenant. | Quyền luôn kiểm live; ref/cursor/handle không cấp quyền. |
| Query lại sau khi được cấp quyền | Trang mới và ref mới resolve được. | Đường đổi definition/quyền là query lại, không sửa ref cũ. |

Các ca **không** thuộc profile này: đổi identity/export/cardinality/visibility của Link hoặc field (MAJOR) không có đường tự động; đổi unit/scale biểu diễn chỉ đi qua migration representation tường minh hoặc bị từ chối; PostgreSQL sản phẩm, wire ref/value, inverse/association discovery và aggregate ngoài `count` vẫn là `not evaluated`/`unsupported` như [profile chung](profile-compatibility.md).

## 4. C08: một validator ngoài money dùng cho hai field và hai consumer

Fixture `compat.record` bind **cùng một callable validator** cho `rate` và `ceiling` (Decimal exact scale 2, không âm). Hai consumer cùng chạy qua validator đó:

- query typed đọc row;
- Function `compat.summary` đọc cùng row qua `ctx.query`/`ctx.resolve`.

Dữ liệu lưu sai (`rate` hoặc `ceiling` âm) bị `FieldValueRejected` với message cố định `a stored value violates its declared contract.`; Function trả `FunctionCallDenied` với message chung. Input sai scale (`1.234`) bị từ chối trước provider với message không chứa giá trị. Không có coercion, rounding hay default ngầm.

## 5. Tái lập

Dòng pytest là check bền; harness sprint-10 và đường evidence dưới đây là cục bộ tại worktree này (script không được track, không có trong bản clone mới).

```text
.venv/Scripts/python.exe -m pytest -q tests/test_consumer_compatibility.py
.venv/Scripts/python.exe artifacts/sprint-10/artifacts/consumer-evidence.py
```

Harness dùng DB SQLite file-backed thật, áp dụng migration có version trên một bản sao, rồi chạy **cùng** consumer bytes trong `.tmp/resolution/env-b1` và `env-b2` (hoặc cài lại wheel đã xác minh digest vào `.tmp/consumer-compat/env-*` nếu env resolution không còn). Observer độc lập mở kết nối read-only để đối chiếu row/tenant/revision trước và sau mỗi lần chạy.  Evidence: `artifacts/sprint-10/artifacts/t12/evidence.json`. Cross-acceptance T20 chạy lại cùng consumer bytes trên SQLite primary/remapped và PostgreSQL (`examples.governed_read`) và cùng declaration/handler/consumer approval trên SQLite và PostgreSQL; xem [T20 evidence](../../artifacts/sprint-10/artifacts/t20/evidence.json). Đây vẫn là bằng chứng acceptance hữu hạn, không phải support matrix.

## 6. Giới hạn

- Đây là bằng chứng Local (một host SQLite, in-process) trên artifact B1/B2 đã cài; không phải conformance PostgreSQL, không phải support matrix, không đo latency/throughput/coverage.
- Definition/Function/Action fixture nằm trong test-support và consumer app, không phải miền sản phẩm; role of fixture không tuyên bố đồ thị Action nghiệp vụ.
- No wire format exists for `VersionedRef`/value/cursor; the `VersionedRef` remains in-process. This does not eliminate the separate requirement for a long-lived workflow to store a durable exact identity and resolve it through its host after restart. Re-query obtains a fresh state ref; no API upgrades an old ref to a new definition. See [ObjectRef §6](../official/design/object-ref.md#s12-t09).
- Migration chỉ chứng minh remap lossless + additive nullable; breaking representation, key/identity/cardinality/visibility và rollback với pending thuộc các bước/ghi chú riêng.
- Không publish, ký, license hay mở kênh công khai; trust digest lấy ngoài payload như [kênh artifact](artifact-channel.md).
