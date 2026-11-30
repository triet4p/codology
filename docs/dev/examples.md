# Ví dụ chạy được

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Các ví dụ consumer/author và đường chạy tương ứng từ README trước.

## Ví dụ thực thi query → ref → invoke

`examples/atomic_approval/` bàn giao đúng đường consumer trên adapter thật:

```bash
uv run python -m examples.atomic_approval
```

Ví dụ tạo một file SQLite mới, đọc đơn `PENDING_APPROVAL` qua `query`, lấy `VersionedRef[PurchaseOrder]` bằng `row.as_ref()`, rồi gọi `invoke` cho `ApprovePurchaseOrder@1.1.0`. Nó dùng contract nấc 2 trong `examples/procurement_finance/runtime.py`, không chạy declaration nấc 3. Handler của Procurement và Finance giữ toàn bộ luật nghiệp vụ; phần consumer chỉ có `query`, `as_ref` và `invoke`, không tự kiểm quyền, không tự tính ngân sách và không SQL.

Kết quả in ra gồm `COMMITTED` với hai write cùng một transaction id, replay cùng `request_key` với `deduplicated=True` và không giữ transaction sau replay, `reconcile` qua connection mới, và các nhánh `ReadDenied`, `UnsupportedSecureQuery`, invoke `DENIED` và `NoSharedTransaction`. Mọi kỳ vọng được assert, nên script thoát khác 0 nếu hành vi đổi.

`tests/test_atomic_approval_example.py` chạy chính các hàm consumer này rồi đọc lại DB bằng connection độc lập cho sáu nhóm: commit, read/invoke denial, split binding, rollback sau write đầu, hai đơn tranh một budget và replay sau mất phản hồi. Cách chạy, tập query được hỗ trợ và non-claims nằm ở [`examples/atomic_approval/README.md`](../../examples/atomic_approval/README.md).

## Ví dụ consumer nấc 3: chờ duyệt và tiếp tục

`examples/conditional_approval/` bàn giao toàn bộ đường consumer trên adapter SQLite thật:

```bash
uv run python -m examples.conditional_approval
```

Consumer đọc đơn qua `query`, lấy `VersionedRef` từ `row.as_ref()`, `invoke` action có `approval`/`effects`, rồi dùng callback key và fingerprint do engine phát hành cho `approve`/`reject`, gọi `resume`, `reconcile` và `read_effect_status`, cuối cùng giao outbox qua `deliver_committed`. Không có policy hay SQL trong caller; ngưỡng, role và `self_approval` nằm ở declaration, authority live do host cung cấp.

Kết quả in ra gồm: dưới ngưỡng commit thẳng, tại ngưỡng chờ mà không ghi/không giữ transaction, replay sau restart dù revision mặc định đổi, callback outsider/`KEY_MISUSE` không chiếm key, duplicate idempotent, reject terminal, material đổi thì duyệt lại, hai resume tranh một budget chỉ ghi reservation một lần, mất ack commit vẫn reconcile được `COMMITTED`, và relay transient/permanent/lost ack giữ execution `COMMITTED` với đúng một thông báo địa phương. Mọi kỳ vọng được assert.

`tests/test_conditional_approval_example.py` chạy chính các hàm consumer này rồi đọc lại bằng connection độc lập cho 13 ca: entry point, commit dưới ngưỡng, chờ không ghi/không giữ lock, restart/pin, deny/duplicate, reject, duyệt lại, tranh chấp, mất ack commit, ba nhánh relay và cửa đọc effect theo quyền/tenant. Hướng dẫn và non-claims nằm ở [`examples/conditional_approval/README.md`](../../examples/conditional_approval/README.md).

## Ví dụ CLI consumer độc lập

`examples/purchase_order_cli/` là consumer thứ hai của đúng action `procurement.approve_purchase_order@2.0.0`: một tiến trình CLI gọi trực tiếp các cổng công khai, dùng lại host contract của ví dụ conditional-approval nhưng **không import** `examples/conditional_approval/consumer.py`. CLI chỉ chọn caller do host cấp (`requester`, `approver`, `outsider`) và resource mà host đã map; ngưỡng, bảng role/quyền, logic giữ ngân sách, SQL và hàm dựng fingerprint không có trong mã CLI.

```bash
uv run python -m examples.purchase_order_cli install --db .tmp/purchase-order-cli/orders.sqlite3
uv run python -m examples.purchase_order_cli query --db .tmp/purchase-order-cli/orders.sqlite3 --status PENDING
uv run python -m examples.purchase_order_cli invoke --db .tmp/purchase-order-cli/orders.sqlite3 \
  --order PO-1 --budget B-1 --reason "approved after budget check" \
  --request-key tenant-a:alice:approve:PO-1:001
```

`query` chỉ trả `PO-1` dù DB còn `PO-9` tenant khác. `invoke` trả envelope `AWAITING_APPROVAL` với ref lấy từ `row.as_ref()`, callback key/fingerprint do engine cấp và bước kế tiếp `approve`. Replay `invoke` cùng `request_key` **trong lúc execution còn chờ** trả cùng execution với `deduplicated=True` và không ghi thêm. Sau commit, CLI phải dùng `reconcile --request-key` (hoặc `--execution-id`) để lấy lại cùng execution: CLI luôn query lại nên ref mang version mới, intent vì thế khác và `invoke` cùng key trả `DENIED`/`KEY_MISUSE`, không tăng version hay giữ ngân sách thêm. `approve --as approver` dùng đúng giá trị engine cấp rồi `resume` mới commit execution, hai write, ledger và outbox; `approve --as outsider` trả `DENIED` mà execution vẫn chờ. Khi resume mất ack commit (`--simulate-lost-ack`, hook do host cung cấp), envelope `UNKNOWN` chỉ sang `reconcile` bằng id/key gốc thay vì sinh key mới.

Mỗi lệnh in một JSON object; exit 0 cho envelope hợp lệ (`AWAITING_APPROVAL`, `DENIED`, `UNKNOWN`), exit 2 cho lỗi dùng lệnh. `tests/test_purchase_order_cli.py` chạy CLI bằng subprocess trên fixture SQLite thật và đối chiếu order/budget/ledger/outbox/decision/effect bằng connection độc lập. Chi tiết lệnh, envelope và non-claims ở [`examples/purchase_order_cli/README.md`](../../examples/purchase_order_cli/README.md).

## Ví dụ Procurement/Finance

`examples/procurement_finance/` là ví dụ chạy được trên chính API công khai ở trên: hai module Procurement và Finance, `ApprovePurchaseOrder` gọi `finance.reserve_budget`, kèm approval và effect metadata. Chạy từ gốc repo:

```bash
uv run python -m examples.procurement_finance
```

Ví dụ in đường Load → Link → Snapshot rồi sáu lỗi tĩnh: `DuplicateIdentity` (Load), `NotExported`, `UnresolvedReference`, `ObjectRefMismatch`, `HandlerMismatch` (Link) và `UnsupportedApprovalExpression` (declaration). `tests/test_procurement_finance_integration.py` kiểm tra lại toàn bộ đường đi và output của entry point; `tests/typing/valid_api.py` ghim kiểu công khai, còn `tests/typing/invalid_api.py` đảm bảo Pyright vẫn bắt các lỗi kiểu có chủ đích.

Không cần backend: handler chỉ là metadata và không được gọi. Declaration nấc 2 trong `runtime.py` không thuộc đường tĩnh này; nó được dùng bởi ví dụ thực thi `examples/atomic_approval/` và các test invoke/child. Hướng dẫn chạy, lỗi và non-claims chi tiết nằm ở [`examples/procurement_finance/README.md`](../../examples/procurement_finance/README.md).

## Ví dụ author → consumer cho đọc có quản trị

`examples/governed_read/` chạy một luồng tái lập từ khai báo/wiring thật tới typed read, traversal đa chặng (chuỗi Link chỉ định và tìm theo source/target), ref/resolve và gọi Function qua public API. Consumer không dùng SQL hay tự dựng grant; cùng một consumer chạy hai miền library/clinic và chạy lại sau khi host đổi mapping vật lý cùng giá trị nghiệp vụ. Chạy `uv run python -m examples.governed_read`; chi tiết author/host/consumer, inspect, giới hạn và non-claims ở [`examples/governed_read/README.md`](../../examples/governed_read/README.md). Đây chỉ là điểm vào ngắn; việc dời hướng dẫn developer chi tiết sang `docs/dev/` vẫn là S9-T22.

## Ví dụ miền cấp quyền hạ tầng

`examples/break_glass_access/` là lát cắt đa miền: hai module sở hữu hai phần ghi (`access_control`, `security_audit`), một action cha gọi action con đã export, approval `any_of` theo `duration_minutes >= 60` hoặc `sensitivity == "CRITICAL"`, role `security_officer`, và effect payload có kiểu. Thời lượng là `int` phút ở runtime; effect chỉ ghi một thông báo local, không cấp quyền hay phát hành chứng chỉ thật.

Đường tĩnh dựng Load → Link → Snapshot:

```bash
uv run python -m examples.break_glass_access
```

Ví dụ in Load → Link → Snapshot, cạnh `params`/`reads`/`writes`/`calls`/`effects` của hai action, rồi lỗi `NotExported` khi `AuditSession` bị bỏ khỏi export. `tests/test_break_glass_access_example.py` kiểm tra identity/version, edge child/effect, ownership/export, predicate và một handler probe chứng minh Load/Link/Snapshot không chạy handler.

Phần host bind `GrantAccess` (`ATOMIC`) cùng action con, hai phần ghi và `OUTBOX_RESOURCE` vào một session SQLite duy nhất, cấp `Principal`/`ReadGrant`/`LiveAuthority` riêng cho requester và security officer, và chạy trên DB file-backed:

```bash
uv run python -m examples.break_glass_access --runtime
```

Chế độ `--runtime` mở DB riêng cho từng ca và assert: request 30 phút không nhạy cảm đi thẳng (hai write, ledger và outbox commit cùng nhau); đúng ngưỡng 60 phút và ca `CRITICAL` 15 phút đều `AWAITING_APPROVAL` mà không ghi business/outbox; callback sai authority `DENIED` không kết thúc execution đang chờ; approve hợp lệ chưa commit cho tới `resume`, replay cùng key/ref không ghi lại; relay chỉ giao sau commit và không chạy lại handler. `tests/test_break_glass_access_runtime.py` đối chiếu từng kết quả API bằng connection SQLite độc lập và kiểm `bind_action()` từ chối deployment tách session.
