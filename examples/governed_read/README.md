# Đọc có quản trị: từ khai báo đến consumer

Ví dụ chạy được trên API công khai: author khai ba miền độc lập, host dựng authority/wiring thật, consumer chỉ gọi tool đã được host cho phép. Không SQL, không tự dựng principal hay grant ở phía consumer, không transport mới — consumer dùng chính cửa `HostToolCall`/`dispatch` đã có của host.

## Tái lập

Từ gốc repo:

```bash
uv run python -m examples.governed_read
uv run pytest -q tests/test_governed_read_example.py
```

Lệch chạy tạo file SQLite và authority riêng trong `.tmp/governed-read-*`, in bốn báo cáo: Library mapping gốc, Library mapping đổi vật lý, Clinic, và tuyến Procurement/Finance. `tests/test_governed_read_example.py` kiểm lại Library/Clinic bằng `tmp_path`; T12 process lane đối chiếu cả ba miền bằng observer độc lập. Cả hai miền giờ đều có layout `primary` và `remapped`; chế độ sau đổi tên bảng lẫn cột FK của đường đi, không chỉ giá trị hiển thị.

## Ai làm gì

| Vai trò | File | Trách nhiệm |
| --- | --- | --- |
| Author | `model.py` | `ObjectType` có `identity`/`version`, `Link` khai rõ cardinality/optionality/`navigable`, `Module.exports`, `Function` có `permission`, `reads` và handler chỉ đọc qua `ctx.query()/resolve()/traverse()` |
| Host | `mapping.py`, `wiring.py`, `book_creation.py`, `book_creation_admission.py`, `book_mapping.py`, `book_creation_write.py` | DDL/FK/unique, `ResourceBinding`/`LinkBinding`, `prove_link_mapping`, authority store + session registry, grant đúng tuple, toolset và limits; `book_creation.py` chuẩn hóa input tạo `Book` ở biên host, `book_creation_admission.py` kiểm quyền tạo trên authority sống, còn `book_creation_write.py` ghi row và key trong một transaction trên layout đã chứng minh (xem dưới) |
| Consumer | `consumer.py` | `GovernedReadConsumer.read/resolve/call_function/inspect/run_flow`; chỉ nhận `GovernedReader` do host tạo từ toolset đã bind session và grant snapshot; Function vẫn đi qua tool callback riêng |

`model.py` có Library (Member → Loan → Book, cùng tuyến Member → Reservation → Book), Clinic (Sample → Aliquot → Finding), và Procurement/Finance (PurchaseOrder v2 → Budget v2 → BudgetPool). Tuyến Finance dùng lớp fixture versioned riêng; `runtime.PurchaseOrder` và `runtime.Budget` v1 không bị sửa. Cùng consumer generic chạy trên cả ba; không có nhánh theo domain trong engine.

Chuẩn hóa input tạo `Book` (`book_creation.py`, phía host): `normalize_book_creation()` nhận mapping logical chỉ gồm `label`/`rank`, trả `BookCreationValues` đã typed cho writer sau này. `label` bắt buộc và không null; thiếu `rank` thì giá trị lưu là `0`, còn `rank` tường minh phải là `int` đúng kiểu (`bool` không được tính là `int`, `None` không kích hoạt default). Thiếu `label`, `None`, sai kiểu, hoặc bất kỳ field nào khác (gồm key/tenant/scope/revision do host sở hữu) đều bị từ chối toàn bộ. Đây chỉ là chuẩn hóa giá trị: chưa có writer, chưa cấp key/tenant/scope/revision; quyền tạo được kiểm riêng ở admission dưới đây.

Admission tạo `Book` (`book_creation_admission.py`, phía host): `admit_book_creation()` nhận `PrincipalBoundary`, session ticket, grants snapshot của host, `BookCreationValues` đã chuẩn hóa và đích yêu cầu (tenant/scope/definition). Nó kiểm lại quyền sống qua boundary cho đúng capability `write`/`create` trên exact `Book` (`guide.library_book.create`) ở đúng tenant của session và đúng một scope đã cấp, rồi đối chiếu tenant/scope/definition của quyết định với đích yêu cầu. Actor chỉ có quyền đọc, authority thiếu hoặc không khả dụng (grant đã thu hồi, session đã logout/sai binding), tenant/scope/definition sai, hoặc quyền host do caller tự khai báo (kể cả `declared` chứa tenant/permission/actor, grant record giả hay admission context tự dựng) đều bị từ chối bằng một thông điệp thống nhất không lộ tenant/scope/grant/row và không ghi gì. Thành công chỉ trả `BookCreationAdmission` nội bộ gồm exact definition, tenant, scope, subject, values và initial revision `1` cho writer sau này dùng (`require_book_creation_admission()` kiểm lại trước khi tiêu thụ): chưa cấp key, chưa ghi row, chưa có create result, và quyền tạo không tự cấp quyền đọc kết quả.

Ghi nguyên tử `Book` (`book_creation_write.py`, phía host): `create_book()` nhận admission context đã kiểm, canonical key do host cấp, provider + `HostKeyRegistry` đã bind cùng file, và một `BookLayout` bằng chứng vật lý (`book_mapping.py`: layout chuẩn và layout đổi tên bảng cùng mọi cột key/tenant/scope/revision/`rank`). Nó kiểm lại admission ngay tại biên ghi, đối chiếu storage binding đã chứng minh của provider với layout (đúng file, bảng, cột tenant/key/revision và cột scope của resource binding), rồi mở đúng file đó trong một transaction: kiểm tra kết nối đang ghi đúng file và bảng có đủ cột vật lý của layout, ghi row nghiệp vụ gồm `label`/`rank` đã chuẩn hóa với tenant/scope/revision khởi tạo từ admission, và chèn record `active` — cả hai cùng commit hoặc cùng rollback qua `HostKeyRegistry.create_atomically()`. Tạo trùng cùng `(type, tenant, key)` kể cả khác scope, key đã tombstone `retired`/`purged`, row có sẵn nhưng thiếu registry và registry active nhưng thiếu row đều bị từ chối thống nhất không lộ thông tin đích, không overwrite, không repair ngầm; `issue()` giữ nguyên hợp đồng bootstrap idempotent cho caller cũ. Lỗi ở lần ghi thứ hai (record đăng ký) rollback lần ghi đầu (row), và bằng chứng sai file/sai mapping bị từ chối trước khi ghi gì.

## Consumer dùng hợp đồng nào

- **Chuỗi Link chỉ định:** `read(source, links=("loans", "book"))`. Engine kiểm từng cạnh theo thứ tự, policy từng node và capability tuyến; caller không tự JOIN hay đọc từng hop.
- **Tìm theo loại nguồn/đích:** `read(source, target=target)`. Chỉ trả plan khi đúng một tuyến khai báo, bind, `navigable`, được grant và capability hỗ trợ.
- **Nhập nhằng:** khi cấp thêm grant cho cạnh `reservations`, discovery bị từ chối với một thông điệp thống nhất; consumer báo `discovery: refused` rồi yêu cầu caller chỉ định chuỗi Link, và retry `("reservations", "book")` thành công. Lỗi không nêu số tuyến, tên cạnh, key hay đích bị ẩn.
- **Không có tuyến:** `read(Reservation, target=Member)` trả cùng dạng từ chối, không kèm row/count/cursor; consumer ghi `no_path.result = "refused"` và dừng, không fallback sang đọc toàn tập.
- **Ref/resolve và Function:** row trả `handle` opaque; `resolve(target, handle)` đọc lại quyền và field policy hiện hành; `call_function()` gọi Function đã publish bằng dependency read sống. Deny ở bất kỳ bước nào cũng là một thông điệp, không partial result.
- **Đường Python trực tiếp:** `consumer.py` nhận `host.reader` (`codology.host.read.governed_read.GovernedReader`) cho `read`/`resolve`; không dựng `HostToolCall`, không nhận grant hay SQL. Lỗi được rút về `CodologyError` coarse ở package, rồi consumer ví dụ đổi thành `RouteUnavailable` thống nhất. Function vẫn là tool callback riêng, không thuộc đường đọc/traverse/issue/resolve này.
- **Phát hành durable locator (do host cấu hình):** khi host có trusted issuer, `GovernedReader.issue()` nhận cùng hai route mode và bắt buộc `operation_ref` của host workflow; page commit atomically, retry cùng ref trả lại đúng locator, ref mới là operation độc lập, và commit không xác nhận trả `OUTCOME_UNKNOWN`/`read` cho tới khi host reconcile operation đã ghi. Target đã retire/purge bị từ chối trước khi ghi record. `resolve_durable()` kiểm trust/record/lifecycle/target/pin/policy rồi phát ref mới. Ví dụ `run_flow` không bật issuer/resolver; đường lab có kiểm riêng.
- **Inspect và giới hạn:** `inspect()` chỉ liệt kê tên tool, tham số được phép và biên cố định (`max_limit=50`, `max_links=16`, handle TTL, depth/rows của traversal và discovery). Không lộ SQL, grant, tenant hay mapping nội bộ.

## Đổi mapping và đổi nghiệp vụ

`mapping.py` giữ nguyên declarations, authority và consumer khi đổi layout:

- Library gốc: `lib_members`, `lib_loans`/`lib_reservations` với FK `member_id`, `book_id`.
- Library `remapped`: `member_record_v2`, `loan_record_v2`/`reservation_record_v2` với FK `owner_ref`, `title_ref`, seed label/rank khác.
- Procurement/Finance gốc: `procurement_orders` → `finance_budgets` (`budget_id`) → `finance_budget_pools` (`pool_id`).
- Procurement/Finance `remapped`: `purchase_order_record_v2` → `budget_record_v2` (`budget_ref`) → `budget_pool_record_v2` (`pool_ref`). Cùng graph, definition version, consumer và seed key/value; chỉ tên vật lý của bảng và FK đường đi đổi.

Cùng `run(host)` trả cùng key và cùng hành vi nhập nhằng/no-path, nhưng giá trị đọc và kết quả Function đổi theo dữ liệu mới (`manual` → `manual-v2`, `rank 1` → `4`, `9` → `21`). Consumer không sửa vì cột vật lý; façade consumer không biết tên bảng hay tên cột FK. Mapping proof gắn với đúng file SQLite: FK/constraint đổi sau khi bind, proof của file khác hoặc endpoint sai version đều bị từ chối, kể cả khi cùng identity logic.

## Giới hạn

Chỉ SQLite file-backed với mapping đã prove; durable issuance chỉ ghi metadata identity/pin vào host-owned store sau governed read, không ghi nghiệp vụ. Ví dụ dùng `GovernedReader` cho đường read/resolve trực tiếp trong process; host-level resolver (`codology.host.read.durable_resolver` + `host_link_durable_resolve`) và `GovernedReader.issue/resolve_durable` có kiểm lab riêng, nhưng `run_flow` không wire issuer/resolver và ví dụ chưa chứng minh restart/xuyên host. Không PostgreSQL, OMP turn/tool mới, sandbox Python, snapshot xuyên request, FK/inverse tự suy hay Action/effect. Việc dời hướng dẫn developer chi tiết từ `README.md` sang `docs/dev/` vẫn thuộc S9-T22.

- Phát hành durable locator là profile SQLite lab phía host: enrollment cung cấp issuer audience, host config cung cấp namespace/lineage/pin và observer độc lập đọc được record đã lưu. `GovernedReader` chỉ chuyển locator/bản chiếu typed cho consumer; resolve lab tái dùng enrollment/trust, exact lookup và live read grant để phát ref mới từ row. Đây không phải `VersionedRef` portable, production IAM, trao đổi OMP handle hay wire API; runner tách process thuộc lane riêng.
