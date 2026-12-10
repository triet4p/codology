# Hai bundle contract cho hai miền queue

Gói này đóng băng hai bundle ứng dụng của cùng một cặp miền queue
(Procurement–Finance và Library) trên cùng interface
`queue.reviewable@1.0.0`:

| File | Vai trò |
| --- | --- |
| `baseline.py` | Bundle nền: mỗi miền một Composition `@1.0.0` với hai member `@1.0.0` và Function view `@1.0.0` pin đúng Composition đó. |
| `extended.py` | Bundle mở rộng: contract cộng thêm `@1.1.0` (member concrete mang field mới tăng minor) và contract phá vỡ `@2.0.0` (thêm một member conforming) cho mỗi miền. Hai contract nạp tách riêng vì hai version của cùng identity không bao giờ chung một load set. |
| `contract.py` | Descriptor exact: mọi definition đã publish (kind, owner, field, member, dependency, permission), binding vật lý của từng member ở cả hai layout, query shape dùng chung và các identity được giữ nguyên ngoài load set này. |
| `request.py` | Một logical request duy nhất (projection/predicate/order/count) dùng cho cả hai bundle và mọi Function handler. |
| `migration.py` | Migration forward cộng thêm cột nullable của bundle mở rộng trên bản sao staged của DB nền, cùng readiness gate: quan sát độc lập trước/sau, preflight migration, kiểm FK/snapshot trước khi ghi, và preflight binding nền lẫn binding cộng thêm trên schema đã mở rộng. Marker mapping revision (`inbox-mapping-v1` → `inbox-mapping-v2`) tách khỏi definition version; không có down-migration và module này không bao giờ tự đổi default. |
| `observer.py` | Observer độc lập chỉ đọc (`mode=ro` + `query_only`): schema, hàng canonical theo `(identity, tenant, key)`, revision từng hàng, ledger/audit/outbox, FK check và marker, với expectation lấy từ descriptor đã ghim và fixture manifest chứ không lấy từ migrator. |
| `breaking_member.py` | Fixture của lane đọc cho member phá vỡ: tạo bảng của `SupplierInvoice`/`BookAcquisitionRequest` trên file đã migrate, seed các hàng `PENDING_REVIEW` xen kẽ theo thời gian nộp, refresh DDL digest của marker trong cùng mapping revision đã migrate, và ghi canary note cộng thêm trên hàng anchor đầu tiên. |
| `handoff_targets.py` | Các row shape đã ghim exact identity/version cho bề mặt exact-read/handoff của từng member. |
| `read_fixture.py` | Host đọc cho từng exact pin (nền/additive/phá vỡ) trên file DB đã migrate: authority, grant theo member, deployment hai layout, provider và exact reader có đếm lệnh gọi, Function view và bề mặt resolve concrete ref. |

Delta của bundle mở rộng so với bundle nền:

- Procurement: `procurement_fixture.purchase_order` thêm `review_note`
  (optional, nullable); `finance_fixture.supplier_invoice@1.0.0` là member
  conforming mới.
- Library: `library_fixture.book_reservation` thêm `hold_note`
  (optional, nullable); `library_fixture.book_acquisition_request@1.0.0` là
  member conforming mới.

Hai field mới chỉ nằm trên concrete type và cột vật lý của chúng; chúng
không xuất hiện trong projection, predicate, order, count hay input của
Function view nền. Gói này chứng minh admission và semantic diff của cặp
bundle, cộng với readiness của migration forward: cột nullable mới được
thêm trên bản sao staged cho cả hai miền × hai layout trong khi DB nền,
ledger/audit/outbox và mọi hàng cũ giữ nguyên (trừ cột NULL mới), binding
nền vẫn preflight xanh trên schema đã mở rộng tại mapping revision mới,
và mọi drift đều bị từ chối trước khi ghi với default giữ ở bundle nền.
Bảng của member phá vỡ (`SupplierInvoice`/`BookAcquisitionRequest`) không
được migration tạo; lane đọc tạo bảng đó như fixture của chính nó (ở trên)
và contract phá vỡ chỉ được phục vụ khi bảng cùng seed đã tồn tại. Hành
trình đọc của consumer nền không sửa đã được kiểm trên schema đã migrate,
cùng các refusal khi input nền bị đưa vào contract chỉ-B2. Công việc đang
chờ và replay đã được kiểm qua đổi default trong lane test bền dùng chung
(`tests/pending_default_support.py`, `tests/test_pending_default_pins.py`):
pending được niêm phong theo candidate tại thời điểm tạo vẫn resume đúng
revision/digest đã niêm phong sau khi default chuyển sang candidate còn
lại ở cả hai chiều; ca resume chính còn được lặp lại bằng lane tiến trình
con trên cặp candidate đã cài (`tests/pending_restart_support.py`,
`tests/test_pending_restart_pins.py`): pending tạo trong một tiến trình con
của candidate này được một tiến trình con khác (PID khác, parent ghi lại)
của candidate còn lại resume đúng pin đã niêm phong trên layout FIELD
remap, kèm replay committed không chạy lại handler. Durable `Budget` cũng
đi qua host resolver thứ hai đã enroll trên đường nhanh của layout FIELD
remap, locator `ReturnLoan` của Library vẫn resolve đúng `Loan` sau khi
default đổi, và blob/pin/quyền bị mất đều bị từ chối trước handler với
state không đổi.
Approval cross-host trên layout FIELD remap nằm ngoài claim này và được
ghi là `blocked` trong report của lane.

Một diễn tập tích hợp (`tests/test_cutover_rehearsal.py`) chạy cả mạch trên
một timeline duy nhất: cặp candidate đã cài đặt riêng theo từng env, migration
forward trên bản sao staged và mở rộng bảng member phá vỡ ở cả hai miền trên
layout FIELD remap, consumer nền không sửa đọc trên schema đã mở rộng khi
default đã chuyển sang bundle mở rộng, member phá vỡ chỉ hiện trên contract
`@2.0.0` được cấp quyền (hàng đầu tiên của member mới được retire ngay trong
pha đó và tombstone của nó phải sống sót qua rollback), công việc đang chờ của
cả hai candidate resume đúng pin đã niêm phong qua tiến trình con của candidate
còn lại, rồi default được trả về bundle nền — chỉ đổi default,
không restore DB cũ và không down-migration. Observer độc lập chụp manifest
trước cutover và sau rollback: hàng canonical, ledger/audit/outbox và FK giữ
nguyên từng byte đã đối chiếu, schema mở rộng cùng hàng vật lý của member phá
vỡ (kể cả hàng đã tombstone) còn nguyên, và request mới sau rollback chọn lại
bundle nền. Approval cross-host trên layout FIELD remap, PostgreSQL, vận hành
zero-downtime và restore thảm họa nằm ngoài profile của diễn tập này và được
ghi là `blocked`/`not_evaluated` trong report, không suy thành PASS.

Lane đọc tương thích FIELD (`tests/test_inbox_contract_pair_reads.py`) kiểm
cùng bề mặt ở mức từng trang: consumer nền đi hết các trang bằng cursor trên
schema đã migrate, Function khớp direct, mọi ref resolve tường minh về đúng
hàng của nó, và cursor/ref do bundle nền phát bị từ chối trước provider khi
đưa vào pin additive/breaking; pin phá vỡ thiếu quyền của member mới cũng bị
từ chối toàn bộ. Mạch tích hợp trên luôn là bằng chứng cho vòng
default-only, lane này chỉ bổ sung độ chi tiết của bề mặt đọc.
