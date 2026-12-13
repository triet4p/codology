# Sprint 50 — Thuộc tính dẫn xuất và quyết định có giải thích

## Mục tiêu

Từ Product và tập Product được cấp quyền, tính tồn khả dụng, giải thích từng đề xuất nhập và chuyển đúng căn cứ sang đường lập kế hoạch Action.

**Phụ thuộc:** [S49](sprint-49.md), `examples/replenishment/model.py` và `decision.py`, Function gate portable của [S42–S45](sprint-45.md), [C02/C09/C10](../m2-closure-matrix.md). Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. `available_stock` là thuộc tính dẫn xuất kiểu số nguyên theo đơn vị tồn kho, chỉ đọc, tính từ on-hand và reserved cùng Product/scope; không thêm cột lưu kết quả, không coerce hoặc mặc định dữ liệu thiếu thành 0. Fixture P2 có reservation tường minh; ca `on_hand=8, reserved=3, target=10` cho tồn khả dụng `5`, đề xuất `5`. Có ca tồn đủ → `0`, reserved thay đổi → kết quả thay đổi, và dữ liệu thiếu/sai đơn vị/vi phạm bất biến không sinh đề xuất ghi được. Journey cũ vẫn giữ kết quả P0 `7/0` với contract đầu vào cũ.
2. Một Function nhận Product typed và một Function nhận tập qua gate hiện hành. Kết quả tập bao phủ đúng membership của query được ủy quyền (không chỉ trang đầu, không nối tùy tiện page qua các revision khác nhau); ca tập rỗng có kết quả rỗng. Không lộ summary/proposal dở dang nếu source field/member/Link bị từ chối; không truyền DTO do client tự dựng như thể đã được cấp quyền.
3. Đề xuất giải thích được gồm Product, warehouse/supplier, operands được phép xem, lượng nhập, lý do/mã quy tắc và căn cứ revision hoặc projection fingerprint cần cho kiểm tra lại. Đổi reservation/target/Supplier làm đổi đúng phần explanation hoặc làm proposal không còn dùng được. Explanation không phải grant, approval hay kế hoạch có thể commit.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung. **L+R**: review độc lập, không checkpoint. **F**: review độc lập PASS rồi operator checkpoint đúng snapshot trước task phụ thuộc; worker F không commit. Quyền Git cấp riêng, không push. Mặc định hai vòng review; Main chỉ cấp vòng ba có tiến triển và kiểm tra giới hạn, nếu không PASS thì dừng xin owner quyết.

- [ ] **S50-T01 · Thuộc tính tồn khả dụng chỉ đọc — F.** **Vào:** S49-T01/T03 và contract derived field C02. **Ra:** bind nguồn reservation tường minh cho profile P2 và khai báo cách project thuộc tính dẫn xuất từ dữ liệu đã kiểm kiểu/quyền; không dùng một persisted/writable field làm thuộc tính dẫn xuất. **Bằng chứng:** so raw SQL fixture với kết quả derived, kiểm thay đổi reserved, kiểm invalid/missing/denied phân biệt với số 0; không cho dùng update path để gán giá trị derived.
- [ ] **S50-T02 · Function trên một Product — F.** **Vào:** T01 và `ReplenishmentQuantity` P0. **Ra:** Function typed dùng thuộc tính dẫn xuất qua gate, dùng chung công thức thiếu hàng với hành trình cũ thay vì duy trì hai bản rule; không đổi nghĩa on-hand của interface cũ. **Bằng chứng:** input `8/3/10`, tồn đủ, dữ liệu trái bất biến, ref sai revision hoặc revoke; regression `7/0` P0 và không có write khi tính.
- [ ] **S50-T03 · Function trên tập ứng viên — F.** **Vào:** T02, S49-T03/T04, `function_call` và baseline whole-set. **Ra:** Function nhận selection đã liên kết với binding/grant hiện tại, dùng lại phép tính single-object cho toàn tập đã xác minh; từ chối thay vì lấy tập không đầy đủ khi không kiểm được quyền hoặc tính nhất quán cần thiết. **Bằng chứng:** fixture lớn hơn một page, tập rỗng, canary bị revoke hoặc đích deny; observer so exact keys và giá trị, không cho rò count/summary/proposal trong ca từ chối.
- [ ] **S50-T04 · Kết quả quyết định có căn cứ — F.** **Vào:** T02/T03 và các Link S49. **Ra:** proposal có kiểu với lý do gắn rule và dữ liệu đã được phép, exact ref và dấu vết đầu vào đủ để planner nhận biết thay đổi, không gắn capability ghi vào kết quả. **Bằng chứng:** cùng input cho cùng lý do và quantity; đổi riêng reservation hoặc Supplier làm đổi đúng kết quả; trường không được phép xem không đi qua explanation hay lỗi.
- [ ] **S50-T05 · Nối quyết định vào journey đọc — L+R.** **Vào:** T04 và entry `examples.replenishment`. **Ra:** đường developer chọn tập, lấy đề xuất và giải thích trên profile P2, dùng cùng selector/profile conventions; không nhân bản rule trong CLI. **Bằng chứng:** command + Python consumer chạy cùng fixture, oracle độc lập so input/output, kiểm negative không ghi, giữ `read`/`decide` và kết quả hợp lệ của profile P0/P1 đã công bố.

## Quyết định và blocker

- **Worker check:** chọn shape/version cho nguồn reservation và làm rõ cách Function đọc được whole-set mà vẫn ghim đủ căn cứ (có thể tái dùng seam composition/active-set phù hợp). Kiểm C02 không nhầm read-only derived với persisted/writable derived chưa được chứng minh. Nếu cần data mapping mới ở backend P1, ghi giới hạn/refusal đúng profile thay vì tổng hợp từ input thiếu.
- **Cutover:** sau T05, S51–S53 lấy proposal từ Function chung; bỏ phép tính riêng và probe cho lát cắt P2 khi thay thế, giữ output và hợp đồng cũ đã công bố. Không thêm cache invalidation, materialized computed column hoặc quy tắc nhập theo ERP ngoài phạm vi này.
