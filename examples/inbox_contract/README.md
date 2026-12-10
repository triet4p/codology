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

Delta của bundle mở rộng so với bundle nền:

- Procurement: `procurement_fixture.purchase_order` thêm `review_note`
  (optional, nullable); `finance_fixture.supplier_invoice@1.0.0` là member
  conforming mới.
- Library: `library_fixture.book_reservation` thêm `hold_note`
  (optional, nullable); `library_fixture.book_acquisition_request@1.0.0` là
  member conforming mới.

Hai field mới chỉ nằm trên concrete type và cột vật lý của chúng; chúng
không xuất hiện trong projection, predicate, order, count hay input của
Function view nền. Gói này chỉ chứng minh admission và semantic diff của
cặp bundle; migration của schema và hành trình đọc thuộc các bước sau.
