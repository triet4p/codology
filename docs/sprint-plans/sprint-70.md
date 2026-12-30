# Sprint 70 — Sinh gói domain đầy đủ cho Rust và TypeScript

**Trạng thái: HOÀN TẤT (8/8).** Commit chuỗi `95dce18…d490c14` gồm T01–T08 và các vòng deep-review sửa lỗi DR–DR8 (diagnostic privacy tại author boundary, ghi nhận trong `artifacts/sprint-70/`); deep review R11 PASS. [Kế hoạch tổng](../PLAN.md) · [Roadmap 1.0](../next-roadmap/index.md) · [Consumer bản địa](../next-roadmap/native-consumption.md) · [Nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu và phạm vi

Nhóm Rust và nhóm TypeScript nhận đầu ra đã sinh từ một IR đã kiểm, build bằng công cụ bản địa, nhận dữ liệu chưa đáng tin qua codec và dùng API typed mà không phải sửa mã sinh, khai báo lại mô hình, hoặc cài Python ở consumer. Nhóm tác giả gọi được cùng thao tác sinh qua API Python và CLI compiler.

- **Đầu vào:** [S64](sprint-64.md)–[S66](sprint-66.md) cho generator/consumer đầu tiên và baseline; [S67](sprint-67.md)–[S69](sprint-69.md) cho IR, biên hành vi, dạng wire và codec portable. Sinh từ IR đã kiểm, không qua một bộ resolver mới cho từng target.
- **Đầu ra:** gói domain Rust/TypeScript đi với IR, phiên bản generator/SDK và cấu hình tương ứng; kiểu, typed ref, metadata quan hệ, codec và validator theo hợp đồng. Hợp đồng hành vi có thể khám phá qua reader S68; không sinh handler native.
- **Không tuyên bố:** engine, UI/ORM/storage, build thuần native từ **chỉ** IR, hỗ trợ mọi trình duyệt/nền tảng, JSON Schema hoàn chỉnh hay validator standalone (S71), migration (S73), package public ổn định hay publish.

## Ca đối chứng theo bề mặt sinh mã

| Bề mặt | Ca dùng ngay | Ca phân biệt |
| --- | --- | --- |
| Entity, value, enum, collection | Consumer import `Product` đã sinh, lấy số lượng và các value lồng; collection giữ thứ tự/trùng lặp theo hợp đồng | Thiếu trường lồng, enum đóng không biết hoặc phần tử collection sai kiểu bị codec từ chối trước khi trả typed object. |
| Typed ref và quan hệ | Đọc `warehouse`/`supplier` cùng key nhưng khác loại; metadata giữ đích/version và cardinality | Ref supplier thế vào warehouse bị từ chối; Link có vòng không nhúng cả entity đích hay làm generator lặp vô hạn. |
| Kiểu scalar và presence | Giữ `9007199254740993`, unit thời gian/tiền và missing/null qua generated codec | TypeScript không stringify `bigint` trực tiếp; Rust không dùng serde mặc định làm mất missing hoặc wire precision. |
| Tên và phiên bản | Tên wire giữ nguyên khi target cần escape từ khóa; metadata đúng IR nguồn | `order-id` và `order_id` cùng chuẩn hóa: ánh xạ công bố phải ổn định hoặc báo cả hai nguồn; không ghép gói A với metadata B chưa chứng minh tương thích. |
| Tái sinh và phân phối | Hai lần sinh với đầu vào chuẩn, phiên bản và tùy chọn đã ghim cho cùng nội dung; logic consumer giữ nguyên | File sinh lỗi thời bị phát hiện; không ghi đè file người viết; khác phiên bản công cụ không mặc nhiên cùng byte. |

## Công việc theo thứ tự

`[ ]` chờ · `[~]` đang làm · `[x]` xong. **L** = kiểm tập trung, không tự commit. **F** = review bằng chứng độc lập PASS trên đúng ứng viên bất biến, sau đó operator riêng checkpoint ứng viên đó nếu được cấp quyền rõ ràng. Mặc định hai lượt đánh giá; Main chỉ cấp lượt ba theo chính sách trước khi làm lượt đó nếu có tiến triển, phần sửa/kiểm hữu hạn và không đổi tiêu chí/phạm vi/quyền. Hết lượt không PASS: `[~]`, `blocked: owner_decision_required`; chỉ owner đổi tiêu chí, ghi cũ/mới và lý do. Kế hoạch không cấp quyền thực thi, Git hay phát hành.

- [x] **S70-T01 · Chốt ánh xạ tên theo target — F.** Quy định escape từ khóa, namespace/version, xung đột field/type/module sau chuẩn hóa, từ đâu tra ngược tên bản địa về identity và wire. **Kiểm:** fixture từ khóa, tên va chạm và tên trùng giữa owner; kết quả không phụ thuộc thứ tự khai báo và không đổi tên payload.
- [x] **S70-T02 · Hoàn tất mô hình kiểu Rust sinh tự động — F.** Sinh entity, value lồng, enum, collection, typed ref và metadata quan hệ ứng với đúng IR đã kiểm. **Kiểm:** consumer thật biên dịch và dùng field/ref xác định; ca lẫn loại refs không thể dùng như nhau trong API typed; quan hệ vòng dùng ref, không nhúng vô hạn; không sửa file sinh để build.
- [x] **S70-T03 · Tích hợp codec portable vào gói Rust — F.** Kết nối API domain với codec/validator S69 trên toàn kiểu sinh được. **Kiểm:** consumer đọc JSON, dùng `Product` để tính tồn khả dụng hiển thị từ các giá trị đã kiểm, encode lại giữ nghĩa; fixture nested lỗi, enum lạ, ref sai bị chặn trước tính.
- [x] **S70-T04 · Hoàn tất mô hình kiểu TypeScript sinh tự động — F.** Sinh cùng phạm vi entity/value/enum/collection/ref và metadata tương ứng. **Kiểm:** consumer thật kiểm kiểu và build, phân biệt hai loại ref trong API; đổi metadata ở IR hợp lệ phản ánh vào gói/reader tương ứng, không dùng `any` để che kiểu thiếu hoặc tên va chạm.
- [x] **S70-T05 · Tích hợp codec portable vào gói TypeScript — F.** Nhận dữ liệu `unknown` qua kiểm portable trước khi trả kiểu domain, và encode về dữ liệu JSON wire. **Kiểm:** consumer nhập hợp lệ và giữ số ngoài miền an toàn JS, không mất missing/null; cùng nhánh nhập từ chối enum hoặc phần tử nested sai và ref sai đích thay vì ép kiểu.
- [x] **S70-T06 · Cung cấp thao tác sinh qua API Python — F.** Đầu vào IR đã kiểm + target/tùy chọn, đầu ra có thể tái lập kèm version nguồn/công cụ, chẩn đoán có cấu trúc. **Kiểm:** API sinh được cả hai gói từ một IR; IR sai version hoặc target không giữ được nghĩa trả lỗi phân biệt, không xuất gói một phần trông hoàn chỉnh.
- [x] **S70-T07 · Cung cấp thao tác generate qua CLI compiler — F.** Dùng cùng hợp đồng sinh với API Python, tách dữ liệu chẩn đoán cho máy và text cho người; phân biệt thành công, đầu vào sai và không thể hoàn tất. **Kiểm:** cùng IR/cấu hình cho output logic tương đương API; từ chối target sai và giữ workspace consumer không hỏng khi lỗi. Chưa đóng băng cú pháp phổ biến hoặc cài đặt phát hành.
- [x] **S70-T08 · Chuyển lane sinh và build bản địa sang gói đầy đủ — F.** Đối chiếu sinh lại trên đường dẫn khác với cùng IR/tool/tùy chọn; kiểm sản phẩm sinh lỗi thời, bảo vệ vùng viết tay và quan hệ gói–IR–SDK. **Kiểm:** mỗi consumer build và chạy từ gói/dep bản địa đã cấp, không có Python, checkout/module tác giả, hook hay dịch vụ Python ẩn (kể cả nhánh lỗi); tài liệu phân biệt nơi sinh cần Python và nơi tiêu thụ không cần.

## Quyết định, rủi ro và điều kiện qua sprint

Chốt ánh xạ tên, cách đặt vùng generated/viết tay, giới hạn toolchain thử và quan hệ SDK/gói domain trước khi khuyến nghị developer nâng bản. Theo [bản đồ nguồn](../dev/source-layout.md) và `AGENTS.md`, không đưa bằng chứng worker vào gói. Khi lane hiện hành chuyển khỏi generator đầu tiên, xóa đường sinh/harness demo trùng lặp nếu đã được thay ngay trong phạm vi đó; giữ gói, consumer chưa đổi, payload và pin lịch sử S64–S66 cho thử evolution. Không tái sinh chúng bằng generator mới. Chỉ xác nhận không cần nạp IR động cho đường dùng kiểu tĩnh nếu consumer thực sự build/chạy theo đường đó; đường khám phá động vẫn đọc IR đã kiểm.

Qua sprint khi hai consumer thực dùng đầy đủ kiểu và codec, case sai bị chặn, API/CLI nhất quán, đầu ra tái sinh xác định và không đòi Python ở phía consumer. Không qua nếu cần sửa generated, phát sai identity/phiên bản, bỏ một constraint hoặc bù thiếu native bằng Python. [S71](sprint-71.md) dùng thao tác generate làm lối chung cho JSON Schema và không buộc CLI validator dùng gói domain; [S72](sprint-72.md) dùng mã gọi thực để tách tương thích source khỏi wire; [S73](sprint-73.md) thừa hưởng pin và vùng viết tay cho migration.
