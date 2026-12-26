# Sprint 65 — Gói domain sinh, bộ đọc IR và codec TypeScript đầu tiên

**Trạng thái: HOÀN TẤT 4/4.** T01–T04 đều có evidence-review PASS độc lập trên candidate cuối (T01 R3, T02 R1, T03 cycle-r4 R3, T04 cycle-r4 R1); deep-review cuối sprint PASS vòng 3 sau khi sửa binding-check của generated codec (kiểm schema đích liên kết) và có checkpoint record của operator độc lập (`artifacts/sprint-65/reviews/checkpoint-s65-a1.md`, bằng chứng review là local-only, không theo dõi trong git). [Kế hoạch 1.0.0](../PLAN.md) · [Native SDK và công cụ](../next-roadmap/native-consumption.md) · [Hệ kiểu và validation](../next-roadmap/types-and-validation.md) · [Kịch bản nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu, phụ thuộc và phạm vi

Một nhóm TypeScript có thể build ứng dụng từ gói đã sinh, khám phá field/Link của Replenishment qua IR và kiểm dữ liệu JSON khi chạy mà không cài Python. **Phụ thuộc:** S61 về profile JS và oracle, S62 về IR/ca đọc lỗi, S63 về wire/corpus A; đối chiếu cùng fixture và kỳ vọng với S64, không lấy hành vi Rust thay đặc tả. **Đầu ra:** bộ đọc IR, codec, đường sinh gói và consumer TypeScript A được ghim, sẵn cho tích hợp S66. Không tuyên bố hỗ trợ mọi trình duyệt/runtime, tên package ổn định, JSON Schema đầy đủ hoặc quyền thực thi từ IR.

## Task nguyên tử

- [x] **T01 · Đọc IR động trong TypeScript — Full.** Chỉ dùng IR để liệt kê field/Link và tra đích đúng identity/version trong JSON nhận từ bên ngoài. **Nghiệm thu:** thay một fact hợp lệ cho kết quả hiển thị mới mà không sửa code; từ chối version format chưa hỗ trợ, identity trùng, đích thiếu/sai kind hoặc fact bắt buộc bị mất; tra revision vắng phải báo không có, không dùng `latest` hoặc kiểu nguồn TypeScript để bỏ qua kiểm runtime.
- [x] **T02 · Codec dữ liệu seed TypeScript — Full.** Giải mã Int64 từ chuỗi đã kiểm sang kiểu chính xác (như `bigint`), mã hóa trở lại dạng wire; kiểm khóa có mặt và identity/version ref. **Nghiệm thu:** `9007199254740993`, 0 và hai biên đi qua không mất chữ số; JSON number sai dạng phải bị từ chối, không parse rồi đổi `number` sang `bigint`; tràn, ref sai loại cùng khóa, trường bắt buộc vắng/null trái hợp đồng bị chặn. Đối chiếu cả Python writer và mẫu viết tay; không tạo `undefined` như một giá trị JSON hay đổi vắng thành null.
- [x] **T03 · Sinh gói domain TypeScript tối thiểu — Full.** Sinh kiểu domain và liên kết codec runtime từ IR đã kiểm; giữ tên wire, phiên bản nguồn và sự tách biệt giữa output máy sinh với code ứng dụng. **Nghiệm thu:** gói từ cùng IR/công cụ/tùy chọn có nguồn tái lập; ứng dụng build với kiểu sinh sẵn, không khai báo lại model hay chỉnh tay file sinh. Tên không hợp lệ/xung đột phải được ánh xạ ổn định theo quy tắc hoặc từ chối đúng nguyên nhân; không hạ sang `any` vì target không biểu diễn được.
- [x] **T04 · Bàn giao consumer TypeScript A — Full.** Ứng dụng dùng kiểu sinh và codec để nhận dữ liệu, tra metadata và ghi lại payload. **Nghiệm thu:** build/chạy bằng môi trường JS và dependency ghim, từ gói bàn giao, không dùng checkout, interpreter, build hook Python hay dịch vụ Python tại consumer, kể cả kiểm payload lỗi; ứng dụng hiển thị đúng Link và không làm tròn số. Lưu nguyên gói, IR, source consumer, SDK/generator/toolchain/options/dependency và phép tái lập, liên kết corpus A S63; không cần tái sinh A để chạy consumer gốc. Kết quả riêng TypeScript không thay S66.

## Quyết định, rủi ro và điều kiện qua sprint

Trước khi bàn giao S66, xác nhận môi trường JS đã chọn thực sự xử lý kiểu chính xác và đường đóng gói không đổi representation khi serialize. Nếu môi trường đã chọn không hỗ trợ tính chất bắt buộc, báo blocker thay vì ép qua `number` hoặc suy hỗ trợ từ demo khác. Giữ gói A riêng khi S67–S70 mở rộng; S70 tiếp quản generator đầy đủ và không ghi đè gói lịch sử.

**Qua sprint** khi TypeScript đọc IR động, dùng codegen, nhận/gửi payload đúng nghĩa và có gói/consumer A nguyên bản như Rust. Không qua nếu chỉ build type mà không kiểm dữ liệu thật, bỏ qua kiểu của ref, mất chữ số, đọc metadata hardcode hay cần Python khi tiêu thụ.

**Quy trình:** [quy ước 1.0](../PLAN.md#v1-workflow). Full cần PASS độc lập trên đúng ứng viên trước checkpoint riêng có quyền. Không tự commit hay phát hành package npm.
