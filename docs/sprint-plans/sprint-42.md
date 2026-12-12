# Sprint 42 — Tính và giải thích đề xuất nhập hàng

## Mục tiêu

Đưa dữ liệu đọc ở S41 qua một Function/decision trong ontology để developer biết cần nhập bao nhiêu, cho kho nào, từ nhà cung cấp nào và vì sao, mà không ghi dữ liệu.

**Phụ thuộc:** [S41](sprint-41.md) đã bàn giao fixture, binding, typed query/Link và quickstart. Đầu ra đề xuất có kiểu là đầu vào nghiệp vụ của [S43](sprint-43.md); không dùng output in ra làm API giữa các bước. Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Trên DB mới đã seed theo S41, chạy `uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/replenishment/demo.sqlite`. Demo gọi Function đã khai báo qua đường thực thi Codology từ dữ liệu đọc của S41. Hai ca phải cho lượng đề xuất lần lượt là `7` (`3` hiện có, mục tiêu `10`) và `0` (`12` hiện có, mục tiêu `10`); không tạo đơn trong cả hai ca.
2. Kết quả chỉ rõ sản phẩm, kho, nhà cung cấp, tồn đang đọc, mức mục tiêu, lượng cần nhập và lý do **thiếu hàng** hay **đã đủ**. Observer read-only so sánh các row nghiệp vụ và số đơn trước/sau. Xem `examples/replenishment/decision.py` và `docs/dev/replenishment-quickstart.md` để đối chiếu quy tắc, nguồn và ranh giới đọc/ghi.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung, không review/checkpoint bắt buộc; **L+R**: thêm review bằng chứng độc lập trước khi đóng, không checkpoint. Commit Light chỉ khi Main được cấp quyền riêng, sau PASS nếu có review; không push. Review mặc định hai vòng, chỉ Main có thể cấp vòng ba có căn cứ và giới hạn; dừng xin quyết định owner nếu hết vòng không PASS.

- [x] **S42-T01 · Function bổ sung hàng không ghi — L+R.** (A1 done, R-S42-T01 r1 PASS — `artifacts/sprint-42/S42-T01/attempt-1.md`, `artifacts/sprint-42/S42-T01/reviews/S42-T01-R1.md`) **Files:** `examples/replenishment/decision.py`, `examples/replenishment/model.py`, `examples/replenishment/__main__.py`. **Vào:** query/Link và dữ liệu xác định của S41. **Ra:** khai báo và gọi Function qua cơ chế link/execute hiện có, trả đề xuất có kiểu (identity + input + quantity + lý do); một quy tắc mẫu `max(0, target_stock - on_hand)`, không lặp lại công thức trong CLI. `decide` hiển thị kết quả Function, không ghi. **Bằng chứng:** hai ca trong tiêu chí trên; đổi tồn của một bản sao fixture xuống `8` cho lượng `2` và lý do đúng, row quan sát trước/sau không đổi vì lần gọi.
- [x] **S42-T02 · Giải thích quyết định trong quickstart — L.** (A1 done — `artifacts/sprint-42/S42-T02/attempt-1.md`) **File:** `docs/dev/replenishment-quickstart.md`. **Vào:** kết quả, ví dụ và tên trường T01 đã rõ. **Ra:** thêm bước `decide` ngay sau `read`, giải thích nguồn dữ liệu, cách tính và lý do 7/0; phân biệt đề xuất với đơn đã ghi. **Bằng chứng:** lần theo một output từ bảng nguồn qua object/Link, Function đến số được hiển thị; hướng dẫn không cần đọc code adapter để hiểu kết quả.

## Quyết định và blocker

- Worker xác nhận Function có thể gọi qua entry hiện có với authority cục bộ do demo sở hữu và input từ typed read. Không thay Function bằng lời gọi handler trực tiếp, không gắn policy cho phép tất cả, không thêm API hoặc sửa core nếu seam thiếu. Báo Main kèm điểm thiếu, ảnh hưởng nghiệm thu và phương án cần owner quyết trước S43.
- Không có mô phỏng chiến lược mua, chọn nhà cung cấp tối ưu hay điều chuyển kho. S43 nhận cùng đề xuất; không thay quy tắc hoặc retire lệnh `decide` khi nối Action.
