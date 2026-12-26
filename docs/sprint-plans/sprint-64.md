# Sprint 64 — Gói domain sinh, bộ đọc IR và codec Rust đầu tiên

**Trạng thái: hoàn tất 4/4.** [Kế hoạch 1.0.0](../PLAN.md) · [Native SDK và công cụ](../next-roadmap/native-consumption.md) · [Kịch bản nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu, phụ thuộc và phạm vi

Một nhóm Rust nhận gói đã sinh và IR riêng, build consumer không cần nguồn tác giả, duyệt metadata động và xử lý dữ liệu Replenishment bằng kiểu bản địa. **Phụ thuộc:** S61 chốt profile Rust và oracle; S62 cung cấp IR/kỳ vọng đọc; S63 cung cấp wire/corpus A. **Đầu ra:** bộ đọc, codec, đường sinh gói domain thử nghiệm và consumer Rust gốc được ghim để dùng ở S66. Không là SDK 1.x, không giải toàn bộ hệ kiểu, không viết lại engine, thực thi handler hay kết nối dữ liệu sống.

## Task nguyên tử

- [x] **T01 · Đọc IR động trong Rust — Full.** Đầu ra: crate `codology-ir` trong workspace `native/rust/` + `tests/test_rust_workspace.py`. Nạp tài liệu đúng format, kiểm cạnh và tra `Product` theo identity/version chính xác, hiện owner, field và Link thuộc profile. **Nghiệm thu:** mẫu đổi metadata hợp lệ đổi kết quả tra cứu mà không sửa chương trình; sai version tài liệu, trùng identity, đích thiếu/sai kind hoặc thiếu fact bắt buộc bị từ chối với vị trí có nghĩa; truy vấn version không có không trả bản gần nhất.
- [x] **T02 · Codec dữ liệu seed Rust — Full.** Đầu ra: crate `codology-wire` (review độc lập PASS vòng 2 tại `artifacts/codology-s64-t02-review-a1.md`). Ánh xạ dữ liệu JSON sang giá trị số và ref bản địa theo wire S63. **Nghiệm thu:** đọc mẫu viết tay lẫn output Python, ghi lại được Int64 đúng chữ số, 0 và hai biên; chặn tràn hai phía, ref sai loại dù cùng khóa, trường bắt buộc vắng/null trái hợp đồng. Ref đúng hình dạng không làm phát sinh truy vấn hay cấp quyền; lỗi dữ liệu bị chặn trước phép tính hiển thị.
- [x] **T03 · Sinh gói domain Rust tối thiểu — Full.** Đầu ra: `src/codology/author/rust_domain_gen.py` + crate sinh `replenishment-domain` (review độc lập PASS vòng 2, `artifacts/codology-s64-t03-review-a1.md`). Từ IR đã kiểm, sinh kiểu `Product` và các kiểu field/ref trong lát cắt; giữ tên wire và danh tính mô hình riêng với tên Rust, biên giữa gói domain và codec/SDK chung. **Nghiệm thu:** gói cùng phiên bản IR/generator/tùy chọn ghim có nội dung nguồn tái lập; consumer dùng kiểu sinh thực, không khai báo lại model hoặc sửa file sinh. Link dùng ref có kiểu thay vì nhúng đệ quy toàn bộ đích; nếu kiểu không biểu diễn được hoặc tên xung đột không được hợp đồng giải quyết, dừng thay vì hạ kiểu hay ghi đè.
- [x] **T04 · Bàn giao consumer Rust A — Full.** Đầu ra: crate `replenishment-consumer` + bundle `conformance/rust-consumer-a/` (review độc lập PASS vòng R4 cycle mới được owner authorize, `artifacts/codology-s64-t04-review-a1.md`). Một ứng dụng dùng gói sinh để đọc, tính lượng khả dụng phục vụ hiển thị và ghi lại, đồng thời có nhánh khám phá IR riêng. **Nghiệm thu:** từ gói/dependency native ghim, build và chạy ứng dụng trên profile Rust đã chọn không cần module tác giả hoặc bước sinh bằng Python tại consumer; chạy ca ref sai loại và ca khác metadata. Lưu nguyên gói, IR đã dùng, source consumer, SDK/generator/toolchain/options/dependency và cách tái lập, liên kết đúng corpus A S63; chạy lại gói và mã gọi gốc không cần tái sinh A. Đây là bằng chứng riêng Rust, không thay ma trận tích hợp S66.

## Quyết định, rủi ro và điều kiện qua sprint

Trước khi cấp đầu ra cho S66, chốt biên domain/SDK, vị trí lưu gói A và yêu cầu dependency native. Worker phải xác minh thư viện parse không ép số, bọc ref đúng identity/version và bước build không tìm nguồn tác giả. Lưu baseline không ghi đè khi S67–S70 đổi IR/codegen; hiện chưa retire generator thử nghiệm hay khẳng định các interface sinh đủ ổn định, S70 sẽ là điểm chuyển trách nhiệm sang generator đầy đủ.

**Qua sprint** khi Rust đọc động đúng, dùng kiểu sinh thật, giữ dữ liệu seed khi đọc/ghi và có bộ A nguyên bản cho S66. Không qua nếu phải chạy generator Python ở phía consumer, metadata gắn cứng, ref chỉ là khóa trần hoặc output A phải tái sinh bằng tool mới.

**Quy trình:** [quy ước 1.0](../PLAN.md#v1-workflow). Full cần PASS độc lập trên đúng ứng viên trước checkpoint riêng có quyền. Không tự commit hay phát hành crate.
