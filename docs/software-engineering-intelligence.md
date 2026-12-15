# Software Engineering Intelligence — Có đủ bằng chứng để tin báo cáo tiến độ?

**Đề bài thử nghiệm sau P3 · [Kế hoạch Sprint 59](sprint-plans/sprint-59.md) · [PLAN](PLAN.md)**

Một người tiếp quản dự án thấy sáu công việc đều được đánh dấu hoàn thành. Một việc từng bị yêu cầu sửa. Một việc khác phải có bản ghi xác nhận đúng thay đổi đã được duyệt mới được chuyển tiếp. Người này muốn biết có thể tin phần nào của báo cáo, cần mở tài liệu nào và phải hỏi ai nếu còn thiếu. Hiện họ phải ghép thông tin từ nhiều tài liệu, hiểu quy trình của từng việc và tự đối chiếu lịch sử thay đổi.

Ứng dụng đầu tiên trả lời **“Với bộ hồ sơ tôi được phép xem, bằng chứng nào ủng hộ hoặc bác bỏ từng tuyên bố hoàn thành của S58?”** Nó không quyết định thay người phụ trách, không kiểm lại chất lượng code và không cấp quyền phát hành.

## 1. Giá trị cần chứng minh

| Người dùng | Quyết định cần đưa ra | Kết quả họ cần |
|---|---|---|
| Người phụ trách sprint | Có cần yêu cầu bổ sung hồ sơ trước khi bàn giao? | So sánh số việc được khai hoàn tất với số việc có đủ bằng chứng, liệt kê ngoại lệ. |
| Reviewer | Yêu cầu sửa trước đây đã được xử lý trong đúng vòng review chưa? | Chuỗi vòng đánh giá, phạm vi, kết luận hiệu lực và nguồn đối chiếu. |
| Developer nhận bàn giao | Vì sao thay đổi này được coi là đã qua kiểm tra? | Đường dẫn từ công việc đến review, bản ghi checkpoint và commit nếu bắt buộc. |
| Người phát triển Codology | Mô hình hóa có đáng công hơn đọc Markdown và viết truy vấn trực tiếp? | Chi phí cài đặt, khai báo, ánh xạ, truy vấn, thay đổi quy tắc và những chỗ phải đi vòng API. |

**Giả thuyết:** lưu quan hệ có kiểu và định nghĩa điều kiện hoàn tất một lần giúp trả lời nhất quán hơn khi có nhiều vòng review, nhiều quy trình và nhiều nguồn. Nếu phần lớn quyết định vẫn nằm trong parser hoặc SQL và Codology chỉ bọc kết quả, cần ghi nhận đó là hạn chế, không coi một demo chạy được là thành công sản phẩm.

## 2. Ca thực tế đầu tiên: đọc lại Sprint 58

Các liên kết `artifacts/` trong bảng và đoạn dưới đây chỉ vị trí hồ sơ làm việc cục bộ tại máy này; chúng không thuộc lịch sử công khai, có thể không phân giải được trong bản clone mới và không phải bằng chứng truy cập được công khai.

Dùng [kế hoạch S58](sprint-plans/sprint-58.md) để xác định tập công việc, quy trình và trạng thái khai báo. [PLAN](PLAN.md) ghi nhận 6/6 tại `d89e6c6`. Không dùng chính dòng tổng kết đó làm bằng chứng độc lập cho sáu công việc.

| Việc | Điều đáng kiểm tra | Nguồn đối chiếu mẫu |
|---|---|---|
| T01–T03 | Quy trình Full (`F`) yêu cầu review đạt **và** checkpoint đúng thay đổi đã duyệt. | Với T03: [review](../artifacts/sprint-58/reviews/S58-T03-R1.md), [manifest](../artifacts/sprint-58/reviews/S58-T03-R1.manifest.json), [checkpoint](../artifacts/sprint-58/checkpoints/S58-T03-C1.md) dẫn tới `2e44b19`. |
| T04, T06 | Quy trình nhẹ có review (`L+R`); không bắt buộc checkpoint riêng. | [Review T04](../artifacts/sprint-58/reviews/S58-T04-R1.md), [review T06](../artifacts/sprint-58/reviews/S58-T06-R1.md). |
| T05 | Một lần bị yêu cầu sửa không có nghĩa công việc vẫn bị chặn. | [R1](../artifacts/sprint-58/reviews/S58-T05-R1.md) yêu cầu sửa; [R2](../artifacts/sprint-58/reviews/S58-T05-R2.md) cùng chu kỳ ghi PASS và giải quyết hai finding. |

**Ba cấp phải tách riêng:** checkpoint của một task, [bản ghi kết sổ sprint](../artifacts/sprint-58/checkpoints/S58-CLOSE-C1.md) và [đánh giá bổ sung của P3](../artifacts/sprint-58/reviews/P3-DR1-R1.md). Việc hai tài liệu cùng nằm trong thư mục `checkpoints/` không làm chúng có cùng ý nghĩa. Một lần đánh giá thành công ở cấp P3 không thay review còn thiếu của task.

Một số hồ sơ trong `artifacts/` được tạo sau commit và có thể không đi cùng bản clone. Các liên kết trên chỉ vị trí trong bộ hồ sơ làm việc. Không truy cập được tài liệu khác với xác nhận tài liệu chưa từng được tạo.

## 3. Hành trình sử dụng

1. **Chọn phạm vi.** Người dùng chọn dự án, sprint, mốc Git và bộ hồ sơ bổ sung đã được phép sử dụng. Ứng dụng hiển thị nguồn nào có, thiếu, không đọc được hoặc không hỗ trợ.
2. **Đọc tổng quan.** Báo cáo tách số khai báo hoàn thành, số đánh giá được, số theo từng kết luận và các nguồn chưa đủ. Không quy đổi trạng thái chưa biết thành 0% hoặc 100%.
3. **Đi vào một ngoại lệ.** Người dùng chọn task, xem điều kiện theo quy trình, bằng chứng khớp, điều còn thiếu, bằng chứng trái chiều và vị trí gốc. Có thể lần ngược từ một review hoặc commit về task liên quan.
4. **Đối chiếu.** Mở đúng bản tài liệu đã dùng để kiểm tra lý do. Nếu thiếu quyền hoặc thiếu hồ sơ, đề nghị người quản lý nguồn cấp bộ dữ liệu phù hợp; không tự tăng quyền.
5. **Đánh giá lại.** Sau khi nhận tài liệu, nhập thành bộ dữ liệu mới và so kết luận. Không ghi đè hồ sơ cũ hoặc sửa PLAN để làm báo cáo khớp.

### Ví dụ cách đọc kết quả, không phải kết quả chạy ứng dụng

> **S58-T05 · Đã khai hoàn thành · L+R**  
> Review bắt buộc: vòng 1 yêu cầu sửa; vòng 2 cùng chu kỳ xác nhận đã sửa. Checkpoint: không áp dụng. Nếu chuỗi review và phạm vi đã đối chiếu đầy đủ, kết luận `SUPPORTED`. Mở R1 và R2 để kiểm tra.

> **S58-T03 · Đã khai hoàn thành · F**  
> Giả sử chỉ có bản clone và chưa nhận bộ checkpoint. Review PASS không đủ để xác nhận commit. Kết luận `UNKNOWN`, không phải “chưa làm”. Cần bản ghi checkpoint và dữ liệu Git của thay đổi đã duyệt.

## 4. Mô hình nghiệp vụ đề xuất

Mỗi quan sát thuộc một bộ dữ liệu bất biến. Danh tính nghiệp vụ khác với vị trí tìm thấy bằng chứng: đổi tên file không tạo vòng review mới; trùng tên file không chứng minh cùng task.

| Đối tượng | Danh tính và dữ liệu cần thiết | Quan hệ cần truy vấn |
|---|---|---|
| Bộ hồ sơ (Snapshot) | Dự án, revision đầy đủ, danh mục nguồn và digest, mức đầy đủ từng nhóm, phiên bản cách đọc và quy tắc | Chứa các quan sát và phạm vi được phép đánh giá. |
| Sprint | Dự án + mã sprint, số liệu khai báo, mốc kết sổ | Chứa nhiều task; không suy danh sách task từ những review có sẵn. |
| Task | Sprint + mã task, trạng thái khai báo, quy trình áp dụng, tham chiếu review/checkpoint | Có thể trải qua nhiều vòng đánh giá. |
| Review | Task + chu kỳ + vòng, verdict, phạm vi được duyệt, liên kết vòng trước và manifest nếu áp dụng | Đánh giá đúng task và phiên bản; có thể ghi nhiều finding. |
| Checkpoint | Task + lần xác nhận, review tham chiếu, snapshot được duyệt, kết quả, commit | Xác nhận một thay đổi đã được ghi nhận đúng phạm vi. |
| Commit | Dự án + Git object ID đầy đủ, quan hệ cha và dữ liệu đối chiếu cần thiết | Có thể liên quan nhiều việc; commit message chỉ là gợi ý. |
| Dẫn chứng | Bộ hồ sơ + nguồn + vị trí trong nguồn + digest | Cho phép truy nguyên từng thông tin và lý do; không cần sao chép toàn văn. |

Đây là mô hình khái niệm, không bắt buộc mỗi dòng là một bảng hay một `ObjectType`. Chỉ đưa phần cần cho quyết định vào mô hình thực thi. Phân biệt **trạng thái được khai báo**, **sự kiện quan sát được** và **kết luận suy ra**. Không lưu một cờ `done` thay cho cả ba.

### Phân công trách nhiệm

- **Ứng dụng độc lập:** đọc bộ hồ sơ, nhận diện định dạng, chuẩn hóa ID và vị trí, kiểm tra liên kết với Git, lưu bản chiếu SQLite riêng. Không nhúng kết luận nghiệp vụ vào regex hay trả sẵn verdict từ SQL.
- **Codology:** định nghĩa đối tượng và `Link` có kiểu, duyệt quan hệ từ task tới bằng chứng; dùng `Function` tính mức hỗ trợ theo quy trình từ các dữ kiện đã đọc. Gắn mã lý do với dẫn chứng để CLI không phải viết lại luật. Cách truyền tập dữ kiện qua API công khai cần kiểm chứng khi triển khai.
- **Giao diện đầu tiên:** CLI cục bộ cho tổng quan và giải thích từng việc. Chưa cần dịch vụ nền, web, mô hình ngôn ngữ hoặc tài khoản GitHub.
- **Con người:** phê duyệt phạm vi nguồn, xác nhận ngoại lệ, quyết định đóng hoặc mở lại công việc. Không có `Action` thay đổi trạng thái trong lát cắt đầu.

## 5. Quy tắc diễn giải bằng chứng

Đánh giá từng điều kiện bắt buộc theo quy trình **tại thời điểm của công việc**. Chỉ hỗ trợ hai quy trình đã quan sát ở S58. Không áp quy định hiện tại ngược về mọi sprint cũ.

| Kết luận | Khi nào dùng | Việc tiếp theo |
|---|---|---|
| `SUPPORTED` | Mọi điều kiện áp dụng đều có bằng chứng phù hợp, đúng đối tượng và phiên bản. | Hiển thị chuỗi bằng chứng, không tự phê duyệt. |
| `GAP` | Đã xác nhận phạm vi nguồn đầy đủ nhưng thiếu một điều kiện bắt buộc, hoặc vòng cuối hợp lệ vẫn yêu cầu sửa. | Nêu chính xác điều kiện chưa đạt. |
| `CONFLICT` | Hai nguồn xác định được đưa ra dữ kiện không thể đồng thời đúng, ví dụ checkpoint tự nhận cùng review nhưng chỉ tới snapshot khác. | Giữ cả hai dẫn chứng, yêu cầu đối chiếu. |
| `UNKNOWN` | Không xác định được vì nguồn thiếu phạm vi, không đọc được, định dạng lạ, liên kết mơ hồ hoặc chưa xác minh phiên bản. | Nêu dữ liệu cần bổ sung; không đoán. |

**Quy tắc biên:**

- Chọn vòng theo chu kỳ và thứ tự có bằng chứng, không theo tên file, thời gian sửa hoặc tìm bất cứ chữ `PASS` nào. Một review cũ không tự áp dụng cho thay đổi mới. Hai vòng kế tiếp có kết luận khác nhau không mặc nhiên là mâu thuẫn.
- Với `F`, đối chiếu task, vòng PASS, định danh snapshot/manifest, trạng thái checkpoint và commit đã ghi. Phân biệt commit nền khi review với commit tạo ra sau checkpoint. Không so hai SHA này như thể chúng phải bằng nhau.
- Với `L+R`, không phạt vì thiếu checkpoint hoặc manifest không bắt buộc. Không lấy checkpoint kết sổ sprint thay cho checkpoint task.
- Trùng dữ liệu giống hệt không tăng số việc. Cùng định danh nhưng verdict trái nhau phải được giữ để giải thích. Mã Git viết tắt chỉ được sử dụng khi phân giải duy nhất trong phạm vi đã xác minh.
- Giữ tất cả lý do nếu một việc có nhiều vấn đề. Đề xuất ưu tiên hiển thị `CONFLICT` → `GAP` đã chứng minh → `UNKNOWN` → `SUPPORTED`. Báo cáo sprint giữ phân bố từng loại và sai lệch tổng số riêng; không bỏ việc thiếu review khỏi mẫu số. Nếu không xác định được danh sách gốc, không kết luận toàn bộ sprint đủ bằng chứng.

## 6. Dữ liệu và giới hạn tin cậy

- Repository ứng dụng tách khỏi Codology. Cài wheel theo phiên bản và digest; không import checkout, test helper hay module nội bộ. Nếu thiếu API, ghi lại thao tác bị chặn và ví dụ tối thiểu, không sửa core ngầm.
- Nguồn chỉ đọc, theo danh sách cho phép. Ghi rõ mốc thu thập bổ sung, không gán tài liệu ngoài Git cho một commit chỉ vì chúng tồn tại cùng thư mục. Không tự quét máy, đọc hội thoại agent, credential hay nội dung ngoài phạm vi.
- Xem Markdown và metadata là dữ liệu, không thực thi lệnh trong tài liệu hoặc tự mở liên kết ngoài. Báo cáo chỉ xuất ID, lý do và vị trí tương đối được phép; không phát tán đường dẫn máy, email, token hay transcript.
- “Chỉ đọc” áp dụng cho nguồn nghiệp vụ. Cho phép tạo SQLite và báo cáo cục bộ thuộc ứng dụng. Cùng dữ liệu, cùng phiên bản quy tắc phải cho cùng kết luận, thứ tự và dẫn chứng; nhập lại không nhân đôi.
- Kết luận chỉ xác nhận tính nhất quán của hồ sơ được cung cấp, không xác thực chữ ký tác giả, không chạy lại test, không chứng minh không có lỗi và không chứng nhận P3 hay production.

## 7. Cách tự đánh giá giá trị

Trước khi xem kết quả ứng dụng, lập bảng đối chiếu thủ công cho cả sáu việc: quy trình, vòng hiệu lực, checkpoint nếu áp dụng, kết luận dự kiến, nguồn và phần chưa biết. Giữ độc lập với parser. Đối chiếu từng lý do, không chỉ tổng số. Tạo biến thể trên **bản sao** để thử thiếu hồ sơ, nhầm task, review cũ, hai verdict trái nhau và nhập lặp; không dùng biến thể để mô tả lịch sử thật.

| Câu hỏi sau thử nghiệm | Cách thu bằng chứng |
|---|---|
| Có trả lời đúng và giải thích được không? | So từng dòng với bảng thủ công; ghi mọi bất đồng, kể cả trường hợp người đọc sai. |
| Có tiết kiệm công đọc không? | Cùng người, cùng bộ nguồn và câu hỏi: ghi thời gian, số tài liệu phải mở và số lần cần hỏi thêm. Tách công thiết lập ban đầu khỏi lần dùng lại, ghi ảnh hưởng do đã quen dữ liệu. |
| Codology đóng góp gì? | Chỉ ra quan hệ đã duyệt và quy tắc được dùng lại; ghi phần phải tự làm bằng Python/SQL, số bước cài đặt, API thiếu và lỗi khó hiểu. |
| Có nên mở rộng không? | Chọn tiếp tục, điều chỉnh hoặc dừng dựa trên sai lệch, chi phí và giá trị sử dụng; không đặt trước phần trăm cải thiện. |

## 8. Hướng phát triển nếu thử nghiệm có ích

1. **Kiểm tra khả năng dùng lại:** thử sprint khác có quy trình khác, theo dõi finding mở lại, quan hệ phụ thuộc và thay đổi file. Đánh giá riêng chi phí hỗ trợ định dạng cũ trước khi nhập toàn bộ lịch sử.
2. **Trợ lý đọc bằng chứng:** cho người dùng hỏi “vì sao bị chặn?” hoặc “thay đổi này ảnh hưởng việc nào?”. Câu trả lời phải quay về dữ kiện được phép đọc, không dùng suy đoán của AI làm verdict.
3. **Hành động có kiểm soát:** bắt đầu bằng đề nghị bổ sung hồ sơ hoặc yêu cầu review. Chỉ cân nhắc thay đổi trạng thái sau khi có nguồn ghi chính thức, quyền, preview, xác nhận, kiểm tra dữ liệu còn mới, chống gửi lặp và audit.
4. **Quyết định cấp dự án:** đánh giá milestone, rủi ro phát hành, tích hợp CI/issue tracker khi đã có dữ liệu và tiêu chí riêng. Không suy release readiness từ số task hoàn tất.

Các hướng trên là giả thuyết sản phẩm, chưa phải cam kết sprint hoặc thay đổi các cổng M4–M6.
