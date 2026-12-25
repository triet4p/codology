# Đặc tả oracle độc lập cho lát cắt Replenishment

[← Tài liệu developer](README.md) · [Hồ sơ lát cắt tối thiểu](replenishment-slice-profile.md) · [Baseline tương thích 0.1.0](compatibility-baseline-0.1.md) · [Môi trường consumer sạch](clean-consumer-environments.md) · [Kịch bản nghiệm thu](../next-roadmap/conformance-and-release.md) · [Sprint 61](../sprint-plans/sprint-61.md)

**Nguyên tắc:** mọi kỳ vọng dưới đây viết từ khai báo, bảng quy tắc và giá trị tính tay — không chép output Python. Giá trị nghiệp vụ tính tay kiểm riêng với kết quả codec; native display (chuỗi hiển thị) không bao giờ đóng vai trò engine tính.

## 1. Nhóm đối chiếu khai báo → IR → hai reader

| # | Ca | Đầu vào | Kỳ vọng độc lập (giữ) | Lớp chịu trách nhiệm | Kết quả phân biệt |
|---|---|---|---|---|---|
| O1.1 | Export hợp lệ | `Product` trong [lát cắt](replenishment-slice-profile.md) §1 | IR chứa `replenishment.product@1.0.0`, owner `replenishment.catalog@1.0.0`, đủ `name/on_hand/reserved_stock/target_stock`, hai Link bắt buộc đúng đích/kind/cardinality | compiler (IR) → reader Rust + reader TS | Cả hai reader cho đúng tập facts; thiếu một field/Link là lệch |
| O1.2 | Sai đích cùng khóa | `warehouse` trỏ `replenishment.supplier@1.0.0` | Từ chối: sai `(identity, kind)` của đích dù khóa tồn tại | IR + reader | Không reader nào nhận; lỗi nêu đường dẫn + đích kỳ vọng |
| O1.3 | Đích thiếu / sai kind | đích vắng mặt; đích là `SupplyHead` (Interface) | Từ chối `UnknownDefinition`/`WrongKind` tương đương ở từng reader | IR + reader | Fail-closed; không fallback kiểu chung |
| O1.4 | Revision không hỗ trợ | hỏi `replenishment.warehouse@1.1.0` khi chỉ có `1.0.0` | Từ chối có version; cấm `latest` | reader | Không tự nâng cấp biên |
| O1.5 | Mất metadata bắt buộc | bỏ `target_stock` hoặc bỏ một Link bắt buộc | Dừng export/đọc (không mặc định 0/ Link rỗng) | compiler + reader | Ca phân biệt: kho đầy đủ pass, thiếu một bắt buộc fail |

## 2. Nhóm build/chạy sạch và trao đổi chéo

| # | Ca | Đầu vào | Kỳ vọng độc lập (giữ) | Lớp chịu trách nhiệm | Kết quả phân biệt |
|---|---|---|---|---|---|
| O2.1 | Build sạch không Python | gói bàn giao trong môi trường §4 của [environments](clean-consumer-environments.md) | build + run hoàn tất khi `python` vắng khỏi PATH, không checkout tác giả, không hook Python, không dịch vụ ẩn | SDK Rust + SDK TS | Pass cả hai ngôn ngữ |
| O2.2 | Trao đổi chéo hợp lệ | IR do đường A sinh, đọc ở đường B và ngược lại | Cùng facts, cùng giá trị số lượng | codec hai phía | Hai chiều đối xứng |
| O2.3 | Số ngoài miền an toàn JS | số nguyên `9007199254740993` (2^53+1) trong field số lượng | TS từ chối hoặc giữ dạng chuỗi thập phân chính xác theo quy tắc đã chốt ở S69; cấm âm thầm làm tròn thành `9007199254740992` | wire + codec TS | Giá trị giữ nguyên hoặc lỗi rõ đường dẫn; làm tròn im lặng là fail |
| O2.4 | Ref sai loại cùng khóa | ref mang khóa của `Warehouse` nhưng kind `Supplier` (và ngược lại) | Từ chối ở reader và ở điểm dùng typed ref | SDK hai ngôn ngữ | Khóa trùng không cứu được sai loại |
| O2.5 | Dữ liệu lỗi chéo | payload thiếu field bắt buộc / sai kiểu số | Từ chối với đường dẫn trường; không điền mặc định | codec | Phân biệt với O1.5 ở lớp payload |

## 3. Nhóm giữ mẫu A, thử B optional và C breaking

| # | Ca | Đầu vào | Kỳ vọng độc lập (giữ) | Lớp chịu trách nhiệm | Kết quả phân biệt |
|---|---|---|---|---|---|
| O3.1 | Mẫu A giữ nguyên | `Product@1.0.0` của lát cắt + gói/consumer gốc | A đọc và dùng như định nghĩa; fixture lịch sử không bị tái sinh ghi đè | corpus + reader | Baseline không trôi |
| O3.2 | B thêm optional | A + `safety_stock` optional (không nullable) | Reader cũ đọc A lẫn A+B: field mới vắng mặt rõ ràng (không phải `null`, không phải 0) | IR + reader | Thêm optional không phá vỡ A |
| O3.3 | C breaking | đổi tên `target_stock` → `reorder_target` | Bị xếp breaking có hướng; không tự ghép tên, không tự migrate dữ liệu A | semantic diff (S72) + reader | A giữ nguyên giá trị dưới tên cũ; C chỉ qua khi có quyết định migration riêng |

## 4. Giá trị nghiệp vụ tính tay (độc lập với codec)

Quy tắc từ khai báo: `shortage_quantity(stock, target) = max(0, target - stock)` ([model.py](../../examples/replenishment/model.py)).

| stock | target_stock | Kỳ vọng tính tay | Ghi chú |
|---|---|---|---|
| 3 | 10 | 7 | thiếu hàng |
| 10 | 10 | 0 | vừa đủ |
| 25 | 10 | 0 | không âm |

Kỳ vọng này kiểm **logic nghiệp vụ** trên giá trị đã giải mã, tách riêng khỏi kiểm chứng codec truyền tải nguyên vẹn số (O2.2/O2.3). Một codec đúng nhưng công thức sai (hoặc ngược lại) đều bị bảng này bắt.

## 5. Biên của tài liệu

Mỗi ca nêu version, đầu vào, giá trị/biên cần giữ, lớp chịu trách nhiệm và kết quả đủ phân biệt như bảng trên. Số học chính xác (Int64/Decimal), quy tắc presence và mã hoá wire thuộc S69; tài liệu này chỉ đặt kỳ vọng độc lập mà S62–S66 phải thỏa khi chọn định dạng. Fixture lịch sử hiện hành không bị tài liệu này thay thế hay tái sinh.
