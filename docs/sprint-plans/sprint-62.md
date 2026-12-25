# Sprint 62 — IR tối thiểu từ mô hình đã liên kết

**Trạng thái: hoàn tất 4/4.** [Kế hoạch 1.0.0](../PLAN.md) · [Mô hình và IR](../next-roadmap/semantic-model-and-ir.md) · [Kịch bản nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu, phụ thuộc và phạm vi

Người viết ontology có thể xuất một lát cắt Replenishment mà consumer hiểu được identity, số lượng và quan hệ đúng kiểu mà không đọc mã Python. **Phụ thuộc:** S61 chốt profile, sổ đối chiếu và oracle. **Đầu vào:** khai báo Replenishment và mô hình Load/Link đã xác thực. **Đầu ra:** hình dạng IR tối thiểu có version định dạng riêng, exporter nội bộ xác định, ca đối chiếu và mẫu hợp lệ/lỗi cho S63–S65. Chưa xuất đủ cấu trúc 1.0, chưa có API/CLI công khai, chưa đọc/ghi payload, và không đổi nhánh thực thi Python.

## Task nguyên tử

- [x] **T01 · Đặc tả tài liệu IR tối thiểu — Full.** Đầu ra: [minimal-ir-specification.md](../dev/minimal-ir-specification.md). Ghi các facts của profile, hình dạng identity/owner/version, biên export, field, kiểu logic và Link (tên, tính bắt buộc, đích đúng kind/identity/version và thuộc tính quan hệ đã cam kết). **Nghiệm thu:** có ví dụ phân biệt tài liệu IR với payload, manifest và snapshot; không dùng tên class nội bộ hay `latest` để nhận diện; không cho định nghĩa thiếu đích hoặc tính chất bắt buộc xuất hiện như tài liệu hợp lệ.
- [x] **T02 · Chiếu ngữ nghĩa sau Load/Link — Full.** Đầu ra: `src/codology/model/ir.py` (`project_ir`) + `tests/test_ir_export.py`. Tận dụng resolver hiện có và lấy phần thông tin còn thiếu từ khai báo đã liên kết; chọn tập xuất có đủ dependency được phép. **Nghiệm thu:** so độc lập với khai báo đã biết, `Product` giữ số lượng và Link đã chọn, cùng tên/khóa ở đích khác không được dùng thay; duplicate identity, dependency thiếu, sai kind hoặc bị ẩn phải dừng thay vì lộ dữ liệu hoặc xuất đồ thị hỏng. Không gọi handler, không cần database, grant hoặc credential; không che phần bắt buộc chưa biểu diễn bằng cách lặng lẽ lược bỏ.
- [x] **T03 · Chuẩn hóa đầu ra JSON — Full.** Đầu ra: `canonical_ir_bytes` trong `src/codology/model/ir.py` + `tests/test_ir_canonical.py`. Quy định encoding, biểu diễn giá trị metadata, thứ tự khóa/tập và dãy có nghĩa trước khi so byte. **Nghiệm thu:** cùng input, dependency, cấu hình và công cụ đã ghim cho IR cùng byte khi đổi đường dẫn tuyệt đối và thứ tự đầu vào không có nghĩa; đổi một fact có nghĩa cho kết quả khác đúng vị trí. Không mang timestamp máy build hay provenance môi trường vào bytes chuẩn; không suy yêu cầu này cho toàn bộ archive.
- [x] **T04 · Bàn giao bộ đối chiếu IR cho bên đọc — Light.** Đầu ra: `conformance/ir-minimal/` + `tests/test_ir_handover.py`. Chuẩn bị mẫu hợp lệ, biến thể hợp lệ đổi một fact khám phá được và các mẫu lỗi độc lập, có identity và phiên bản ghim. **Nghiệm thu:** có quan sát mong đợi cho owner, field và Link; mẫu sai version định dạng, trùng identity, thiếu/sai đích hay mất thông tin bắt buộc nêu nhóm lỗi và vị trí; không lấy output tự sinh làm oracle duy nhất, không bắt ba ngôn ngữ trả cùng câu chữ.

## Quyết định, rủi ro và điều kiện qua sprint

Chốt trước S63 vị trí chiếu ngữ nghĩa tương ứng với Load/Link hiện có, quy tắc biên export và nhận diện phiên bản; trước S64–S65 bàn giao cấu trúc JSON, quy tắc từ chối, chuẩn thứ tự và bộ ca ghim. Nếu Snapshot không giữ đặc tính cần thiết, bổ sung đường chiếu từ mô hình đã Link, không phục hồi bằng suy đoán. Nếu `Product` có dependency chưa biểu diễn được trong phạm vi đã chốt, báo lỗi và giải quyết phạm vi với owner trước khi cấp fixture cho consumer.

**Qua sprint** khi exporter cho IR đúng lát cắt, tái lập được và từ chối các đồ thị không hợp lệ; consumer kế tiếp có tài liệu và oracle độc lập để kiểm tra. Không qua nếu một dump Snapshot mang tên IR, nguồn phải mở DB/chạy handler để xuất, hay một Link có thể bị retarget ngầm. IR là đầu ra mới cho portable; Snapshot, Manifest, artifact và fixture runtime cũ vẫn giữ vai trò, không cutover dữ liệu lịch sử.

**Quy trình:** [quy ước 1.0](../PLAN.md#v1-workflow). Light xác minh bộ đối chiếu; Full cần PASS độc lập trên đúng ứng viên trước checkpoint riêng có quyền. Không tự commit.
