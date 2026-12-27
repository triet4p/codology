# Sprint 67 — IR cấu trúc và khám phá mô hình bằng SDK

**Trạng thái: HOÀN TẤT 9/9.** [Kế hoạch tổng](../PLAN.md) · [Roadmap 1.0](../next-roadmap/index.md) · [Mô hình và IR](../next-roadmap/semantic-model-and-ir.md) · [Nghiệm thu](../next-roadmap/conformance-and-release.md)

## Mục tiêu và phạm vi

Từ IR đã kiểm tra, ứng dụng Rust hoặc TypeScript có thể duyệt đúng `Product`, các Link đến `Warehouse` và `Supplier`, interface `SupplyHead` và tập `SupplyHeads`, không cần biết class Python hay kết nối cơ sở dữ liệu. Phần mô hình công khai không có trong Replenishment dùng khai báo nhỏ cùng pipeline, không sửa domain chỉ để phủ ca.

- **Đầu vào:** [S61](sprint-61.md) cho sổ cấu trúc và oracle; [S62](sprint-62.md)–[S66](sprint-66.md) cho compiler, profile tối thiểu, bộ đọc và bằng chứng Python-free ban đầu. Nguồn chuẩn là khai báo Python đã qua Load/Link, không phải JSON mẫu, dump snapshot hay archive thực thi.
- **Đầu ra:** biểu diễn cấu trúc có version, phép kiểm tài liệu và API khám phá động tương đương trong Python, Rust, TypeScript. Giữ tách kind, owner, identity, version của definition và version định dạng IR.
- **Không tuyên bố:** chưa hoàn tất metadata hành vi, miền dữ liệu, sinh mã đầy đủ hay quyền thực thi; `Link` hợp lệ trong IR không chứng minh bản ghi đích tồn tại hoặc được đọc.

## Sổ đối chiếu cấu trúc

Mỗi hàng phải nối được khai báo → IR → truy vấn quan sát được trong **cả ba bộ đọc**. Kỳ vọng lấy từ khai báo và hợp đồng, không lấy output Python làm oracle duy nhất. Ca lỗi ghi đường dẫn, version và nguyên nhân; ca thay đổi hợp lệ phải cho kết quả khác, không chỉ parse thành công.

| Cấu trúc | Bộ đọc phải trả lời | Fixture phân biệt |
| --- | --- | --- |
| Module, export, visibility | Module/version nào sở hữu definition, mục nào xuất được, tham chiếu nào hợp lệ qua module? | Hai definition trùng tên nguồn nhưng khác owner; truy vấn đúng export, từ chối cạnh sang đích bị ẩn dù đích có tên và cấu trúc hợp lệ. |
| ObjectType và khóa | Tra theo identity/version chính xác; lấy field, Link, kiểu khóa nếu có, cạnh interface | Đổi tên class không đổi identity; đổi identity hoặc hỏi revision vắng không được trả bản gần nhất. Value cùng hình dạng không trở thành ObjectType có khóa. |
| Value | Xem value có định danh và value lồng theo ngữ cảnh sở hữu; giữ kiểu, đơn vị và cấu trúc | Hai value ẩn danh cùng tên local nhưng thuộc hai field khác nhau; không gán revision toàn cục hoặc trộn constraint của hai nơi. |
| Field, constraint | Lấy tên wire, kiểu logic, required, nullable, unit và quy tắc đã khai báo | Required-nullable khác optional-non-nullable; đổi unit/ràng buộc trong IR hợp lệ phải hiện trong truy vấn, thiếu một thuộc tính bắt buộc không được dùng mặc định. Kiểm dữ liệu chi tiết ở S69–S71. |
| Link | Tra tên, kind/identity/version đích, cardinality, tính bắt buộc, hướng điều hướng và visibility | `warehouse` và `supplier` cùng có `name` và có thể cùng khóa nhưng khác đích; thử cả ref sai kind/version và Link sai phạm vi export. |
| Interface, `implements` | Xem hợp đồng trường và cạnh triển khai khai báo tường minh, đúng revision | Hai kiểu giống fields nhưng chỉ kiểu có cạnh tường minh được liệt kê là triển khai; cạnh tới revision vắng bị từ chối. |
| Composition | Liệt kê đúng hợp đồng và thành viên đã ghim | Thêm một implementer không tự thêm thành viên; thay thành viên hợp lệ phải thấy khác biệt; mục sai revision bị từ chối. |

## Công việc theo thứ tự

`[ ]` chờ · `[~]` đang làm · `[x]` xong. **L** = kiểm tập trung, không tự commit. **F** = review bằng chứng độc lập PASS trên đúng ứng viên bất biến, sau đó operator riêng checkpoint ứng viên đó nếu được cấp quyền rõ ràng. Mặc định hai lượt đánh giá; Main chỉ cấp lượt ba theo chính sách trước khi làm lượt đó nếu có tiến triển, phần sửa/kiểm hữu hạn và không đổi tiêu chí/phạm vi/quyền. Hết lượt không PASS: `[~]`, `blocked: owner_decision_required`; chỉ owner đổi tiêu chí, ghi cũ/mới và lý do. Kế hoạch không cấp quyền thực thi, Git hay phát hành.

- [x] **S67-T01 · Chốt hồ sơ cấu trúc và cutover IR — F.** Đặc tả encoding chuẩn, module/export closure (gộp một tài liệu hay phụ thuộc được định danh chính xác), value ẩn danh/tái sử dụng/đệ quy, phân biệt tập với dãy, version độc lập, extension an toàn được bỏ qua và chẩn đoán. **Kiểm:** ví dụ hợp lệ và đối chứng chỉ khác một thuộc tính cho từng quyết định; nêu chính xác phần profile cũ được đọc bởi reader nào, không sửa fixture lịch sử để qua reader mới.
- [x] **S67-T02 · Chiếu biên module từ linked model — F.** Xuất owner/version/visibility/export và closure đã phân giải, không tự lộ đích ngoài phạm vi. **Kiểm:** ca đúng export và ca trùng tên nguồn phân biệt được; thiếu phụ thuộc, trùng identity trong phạm vi định danh hoặc đích không được phép xuất dừng xuất IR với đối tượng liên quan.
- [x] **S67-T03 · Chiếu ObjectType, khóa, Value và Field — F.** Thu thập từ khai báo đã liên kết cả phần không có trong snapshot; giữ field/constraint và ngữ cảnh value. **Kiểm:** đối chiếu ba hàng tương ứng trong bảng, gồm value lồng và thay đổi metadata thật; không tái phân giải schema theo tên class hoặc thay annotation chưa hỗ trợ bằng kiểu rộng.
- [x] **S67-T04 · Chiếu Link — F.** Giữ đầy đủ cạnh có tên và các thuộc tính quan hệ thay vì chỉ có danh sách dependency. **Kiểm:** hai Link bắt buộc của `Product` hiện đúng trong IR; ca biến đổi cardinality/hướng hoặc trỏ sai kind/revision cho kết quả phân biệt theo hợp đồng. Owner bổ sung: từ chối cả resolved target khác với Link chuỗi trong `LinkedDeclarations` tự tạo hoặc bị sửa hỏng; lý do là tránh xuất cạnh sai. Cho phép một vòng sửa và review bổ sung sau hai vòng đầu.
- [x] **S67-T05 · Chiếu Interface, implements và Composition — F.** Giữ cạnh tường minh và tập thành viên đã ghim. **Kiểm:** chạy ca implementer mới nằm ngoài composition và ca thay đúng một thành viên theo bảng; không suy diễn bằng so khớp hình dạng.
- [x] **S67-T06 · Mở rộng bộ đọc cấu trúc Python — F.** Đọc và khám phá các hàng trong bảng từ tài liệu trung lập, không import module tác giả. **Kiểm:** fixture viết tay hợp lệ trả đúng metadata; tài liệu version lạ, ID trùng, thiếu thuộc tính, phụ thuộc vắng hay sai kind bị từ chối trước khi query.
- [x] **S67-T07 · Mở rộng bộ đọc cấu trúc Rust — F.** Cung cấp cùng khả năng khám phá và phân giải chính xác bằng SDK Rust. **Kiểm:** cho cùng kết quả kỳ vọng trên sổ đối chiếu (kể cả lỗi), không phụ thuộc registry nội bộ, runtime Python hay thủ thuật trả version gần nhất.
- [x] **S67-T08 · Mở rộng bộ đọc cấu trúc TypeScript — F.** Trả metadata đã kiểm tra từ IR chưa đáng tin. **Kiểm:** cùng fixture, gồm thay đổi hợp lệ nhìn thấy trong consumer và IR sai bị từ chối; ép kiểu object JSON không tính là kiểm.
- [~] **S67-T09 · Chuyển lane cấu trúc hiện hành sang hồ sơ mới — F.** Đối chiếu hết bảng từ khai báo đến ba reader, xác nhận xuất lại từ đường dẫn khác giống byte chuẩn với cùng đầu vào đã ghim. **Kiểm:** lane mới bắt ca bỏ metadata, sai owner/đích/version; lane lát cắt cũ và payload/consumer lịch sử giữ nguyên như đối chứng riêng, không tính thay cho lane mới.

## Quyết định, rủi ro và điều kiện qua sprint

Chốt quy tắc canonical, value vô danh và biên module trước khi mở rộng exporter; tái dùng đúng nguồn dữ kiện của Load/Link để tránh một resolver khác ở mỗi đích. Khi profile mới thay đầu ra của lát cắt đầu tiên ở lane đang phát triển, bản cũ chỉ còn vai trò lịch sử; nếu không đọc được, ghi rõ version/hợp đồng không hỗ trợ thay vì nâng nhãn hoặc tái sinh giả làm bản cũ. Ngoài profile đã công bố, chưa hiểu thành phần bắt buộc thì từ chối; phần hành vi chờ S68 không được ghi là đã bao phủ.

Qua sprint khi cả ba reader chứng minh đầy đủ các hàng cấu trúc trên cùng oracle, giữ định danh và dữ liệu chuẩn hóa, nhận đúng ca dương và từ chối ca âm có vị trí; không qua nếu mất metadata, lộ visibility, tra `latest` hoặc chỉ có test parse. [S68](sprint-68.md) dùng đồ thị và quy tắc phiên bản này để bổ sung hành vi; [S69](sprint-69.md) dùng metadata kiểu/trạng thái field để hoàn tất hợp đồng wire. Cả hai không cần chờ generator đầy đủ.
