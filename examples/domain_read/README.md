# Hai fixture miền độc lập trên cùng đường consumer

Gói này chứng minh một query Python chạy trên hai miền được author riêng mà engine không có nhánh theo miền: Procurement–Finance với `PurchaseOrder`/`ExpenseRequest`, và Library với `BookReservation`/`InterlibraryLoan`. Cả hai implement cùng `queue.reviewable@1.0.0` (status là string, `submitted_at` là UTC instant, required/non-null) nhưng mỗi miền có Composition, module owner, grant, pin, bảng/cột và dữ liệu riêng.

## Cấu trúc

| File | Vai trò |
| --- | --- |
| `declarations.py` | Interface dùng chung, hai Composition exact, mỗi Function pin đúng một dependency, và shape twin không khai `implements`. |
| `manifest.json` | Oracle độc lập: identity, membership, grant, layout `standard`/`field_remap`, row, decoy và expected page/count/tie. |
| `manifest.py` | Đọc manifest thành dataclass; không có fallback hay suy từ source khác. |
| `fixture.py` | Host authority/session/pin/deployment/SQLite/handoff thật cho từng `(domain, layout)`. |
| `request.py` | Một logical request duy nhất, dùng lại cho query trực tiếp và handler Function. |
| `consumer.py` | `QueueConsumer`: query → Function → concrete ref, so sánh cùng một logical projection. |

## Tái lập

```bash
uv run pytest -q tests/test_domain_read_matrix.py
uv run ruff check examples/domain_read tests/test_domain_read_matrix.py
```

Test tự tạo authority và SQLite file-backed riêng trong `.tmp/domain-read/`, rồi dọn trong `finally`. Không prompt, không credential ambient, không mock provider dương và không fallback PostgreSQL.

## Điều được đối chiếu

- Cùng page/count/order: procurement `PO-1, EX-1` rồi `PO-2`, count 3; library `BR-1, BR-2` rồi `ILL-1`, count 3. Thứ tự cùng instant dùng exact identity/version rồi canonical key, không dùng collation SQLite.
- Cùng ý nghĩa queue-entry: `status` và `submitted_at` được decode thành đúng kiểu logic ở cả hai miền và hai layout, dù tên bảng/cột khác nhau.
- Không suy membership từ shape: shape twin cùng field nhưng thiếu `implements` bị Link từ chối; row decoy ngoài Composition, tenant và scope không vào page.
- Cùng consumer đi qua public query, `call_function(..., set_reads=...)` và concrete ref/resolve; hai token continuation không giống nhau nhưng cùng nghĩa và không dùng chéo giữa query/Function/miền.
- Từ chối live: member/field/operation bị thu hồi, cursor tamper/reuse, pin mất, mapping drift, provider lỗi và Function revoke đều dừng trước business fetch, không partial result, observer connection riêng thấy business row/revision/ledger/outbox không đổi.

Fixture này không phải runner một lệnh A1–A6 và không mở rộng support claim. Nó là bằng chứng local SQLite cho các vector hai miền; runner tổng hợp thuộc task riêng.
