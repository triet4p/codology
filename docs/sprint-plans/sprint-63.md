# Sprint 63 — Codec Python, check/export và dữ liệu lịch sử

**Trạng thái: đang thực hiện (T01 hoàn tất).** [Kế hoạch 1.0.0](../PLAN.md) · [Hệ kiểu và validation](../next-roadmap/types-and-validation.md) · [Bề mặt công cụ](../next-roadmap/native-consumption.md) · [Tiến hóa](../next-roadmap/evolution-and-migration.md)

## Mục tiêu, phụ thuộc và phạm vi

Tác giả có thể kiểm khai báo, xuất IR bằng API Python và CLI, rồi trao cho nhóm native tài liệu và dữ liệu có cùng ý nghĩa, có đường cơ sở để mở lại khi mô hình đổi. **Phụ thuộc:** S61 về oracle và quyền giữ corpus; S62 về IR/ca xuất lỗi. **Đầu ra:** hợp đồng wire seed, codec Python, giao diện check/export dùng được trong lát cắt, bundle lịch sử A phía author. Không chốt tên cờ/mã thoát ổn định 1.x, không công bố `VersionedRef` nội bộ, không thêm generate/diff/validator độc lập hay quyền host.

## Task nguyên tử

- [x] **T01 · Đặc tả wire seed cho lát cắt — Full.** Đầu ra: `docs/dev/wire-seed-specification.md`. Tách version wire, version IR và identity/version definition; ghi kiểu logic, dạng truyền và kiểu bản địa cho field được chọn. **Nghiệm thu:** Int64 biểu diễn bằng chuỗi thập phân, có quy tắc chuẩn và miền, không nhận JSON number hoặc boolean thay chuỗi; ref ghi đúng loại, phiên bản và khóa theo hợp đồng, giữ Link bắt buộc và phân biệt vắng với null theo field. Có phản ví dụ sai loại ref nhưng cùng khóa, tràn hai đầu và vượt `2^53`, không suy ref tồn tại thật hoặc cấp quyền.
- [x] **T02 · Codec Python cho payload seed — Full.** Đầu ra: `src/codology/model/wire_seed.py` + `tests/test_wire_seed.py` (80 tests pass gồm IR). Đọc/ghi giá trị hợp lệ từ hợp đồng, không phụ thuộc process chứa record gốc. **Nghiệm thu:** lượng 0, số vượt miền an toàn JS và hai biên Int64 được bảo toàn; từ chối tràn, dạng số sai, thiếu field/ref bắt buộc, null trái hợp đồng và đích ref sai kiểu/version trước khi sử dụng. Round-trip giữ giá trị và hình dạng chuẩn đã quy định; không bù trường bằng 0/null, retag revision hay truy cập host để chấp nhận dữ liệu.
- [ ] **T03 · API Python check/export — Full.** Cho tác giả nhận chẩn đoán từ đường Load/Link hiện có và IR chuẩn từ exporter. **Nghiệm thu:** `check` phân biệt khai báo hợp lệ với lỗi biên module/tham chiếu; `export` cho IR xác định với cùng input ghim và không để lại đầu ra thành công khi mô hình lỗi hoặc phần bắt buộc không biểu diễn được. Chẩn đoán nhận diện vị trí, nhóm lỗi và version khi phù hợp; đường compiler không chạy handler.
- [ ] **T04 · CLI check/export dùng chung hợp đồng API — Full.** Dùng API compiler làm nguồn kết quả logic; chọn cách biểu diễn chẩn đoán và trạng thái CLI cho lát cắt. **Nghiệm thu:** trên cùng mô hình hợp lệ API và CLI cho cùng nghĩa/IR chuẩn; đầu vào thiếu, Link không hợp lệ hoặc export bị chặn phải được báo khác thành công, không phát IR thành công hay mã trạng thái xanh. Kiểm từ giao diện CLI chứ không chỉ gọi lại hàm thư viện.
- [ ] **T05 · Đóng băng corpus A phía author — Full.** Lưu source/model, IR gốc, version IR/wire/definition, payload hợp lệ/lỗi, phiên bản công cụ/cấu hình, provenance và kỳ vọng độc lập làm một bộ nhận diện được. **Nghiệm thu:** giữ được bytes đầu vào ban đầu và kết quả mẫu có `target_stock`, lượng, kho/nhà cung cấp tương ứng, ca sai ref và ca biên; thêm mẫu viết tay để writer không che lỗi reader. Cách lưu tách lịch sử khỏi đầu ra build; S64–S66 bổ sung gói và consumer gốc bằng liên kết nhận diện thay vì thay corpus. Không lấy lại mẫu A bằng chạy generator phiên bản mới.

## Quyết định, rủi ro và điều kiện qua sprint

Trước S64–S65, chốt grammar Int64, biểu diễn key/ref và nhận diện phiên bản; bàn giao ca chuẩn và ca âm, không để toolchain tự định chuẩn hóa. Trước S66, chốt đâu là bản A bất biến, ai giữ và cách lấy từ đầu ra repo theo quy ước; thử lại bằng đúng bản lưu, không dựa vào `artifacts/` cục bộ hay environment tác giả. Nếu wire seed cần thay khi mở rộng, xuất phiên bản hiện hành riêng, giữ nguyên bản A và ghi rõ hỗ trợ/không hỗ trợ từng chiều; không xóa ca hồi quy để đạt kết quả đẹp.

**Qua sprint** khi API/CLI check/export đồng nhất về hợp đồng, codec Python kiểm được dữ liệu dương/âm và bộ A có thể cấp cho consumer. Không qua nếu payload bị làm tròn, Link biến thành khóa không kiểu, lỗi vẫn để lại IR được coi là thành công, hay A chỉ tồn tại dưới dạng có thể tái sinh. Dữ liệu portable bổ sung cho fixture runtime, không thay hồ sơ replay/ref nội bộ.

**Quy trình:** [quy ước 1.0](../PLAN.md#v1-workflow). Full cần PASS độc lập trên đúng ứng viên trước checkpoint riêng có quyền. Không tự commit hay công bố package.
