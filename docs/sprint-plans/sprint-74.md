# Sprint 74 — Ổn định runtime Python và profile SQLite cốt lõi

**Trạng thái: ĐỀ XUẤT.** [Kế hoạch](../PLAN.md) · [Định hướng 1.0.0](../next-roadmap/index.md) · [Nghiệm thu runtime](../next-roadmap/conformance-and-release.md#45-bảo-vệ-nhánh-pythonsqlite) · [Replenishment hiện hành](../dev/replenishment-quickstart.md)

## Mục tiêu, phạm vi và phụ thuộc

Developer từ bản cài Python thực hiện luồng Replenishment trên SQLite file-backed đã công bố mà vẫn giữ quyền, giao dịch, replay và phục hồi khi thêm compiler/IR mới. Sai quyền, dữ liệu cũ hoặc ghi lỗi không trở thành thành công thật hay để lại dữ liệu một phần.

- **Đầu vào:** nền SQLite và bảo đảm P0–P3 từ [S54](sprint-54.md), [S58](sprint-58.md) và bản đóng gói [S60](sprint-60.md); phân cách metadata/quyền [S68](sprint-68.md); pin definition và ca tiến hóa [S73](sprint-73.md). Rà soát hồi quy đã niêm phong trước khi bổ sung ca phân biệt bug.
- **Đầu ra cho S75–S77:** danh mục public runtime và profile SQLite ứng viên, ca từ bản cài và đối chứng lưu trữ độc lập, điều kiện nâng/phục hồi, phân loại capability ngoài phạm vi. Cài/import core không yêu cầu database đang hoạt động, backend SDK hoặc extra của host; bind SQLite và dùng host có quyền là các bước riêng.
- **Không tuyên bố:** không native engine, không parity PostgreSQL/Databricks, không mở P4/M4–M6; cấu hình approval/relay chỉ được công bố theo profile đã kiểm. Không bảo đảm rollback DB chỉ vì cài lại package cũ.

## Atomic tasks

- [ ] **T01 · Chốt biên public runtime và profile SQLite ứng viên — Full.** Liệt kê API đọc/bind, đề xuất/preview, invoke, kiểu kết quả và lỗi, dependency/extra được phép và giới hạn của SQLite file-backed. Mỗi mục public có đường gọi từ bản cài ngoài checkout; import core không kéo adapter SDK bên ngoài, provider hoặc compiler vào điều kiện chạy runtime. Phần không công bố được đánh dấu rõ để S75 đóng gói và S77 chốt 1.x.
- [ ] **T02 · Bảo vệ đọc theo grant và scope — Full.** Với cùng bản ghi/IR, caller có grant đúng phạm vi đọc được; caller thiếu grant hoặc sai scope bị từ chối mà không dùng metadata làm quyền. Ca kiểm phân biệt từ chối với bản ghi thực sự không có, và kiểm quan hệ/đích không làm lộ dữ liệu ngoài phạm vi.
- [ ] **T03 · Giữ quyết định và preview không ghi — Full.** Tính đề xuất và preview, kiểm bằng dữ liệu SQLite rằng đơn/ledger/outbox không đổi và preview không chiếm request key. Lần invoke thật sau preview vẫn tạo được đúng một đơn nếu đủ quyền và dữ liệu còn hợp lệ.
- [ ] **T04 · Kiểm lại freshness tại biên ghi — Full.** Đổi số lượng hoặc đích quan hệ giữa quyết định và invoke/commit để buộc luồng Action tổ hợp phát hiện dữ liệu cũ. Bằng chứng đối chiếu SQLite cho thấy ca stale/vi phạm guard không tạo đơn hay side effect lưu dở dang; reply thành công không thể thay việc kiểm dữ liệu lưu.
- [ ] **T05 · Chứng minh tính nguyên tử của giao dịch SQLite — Full.** Với Action có Effect, ca thành công quan sát đúng đơn, ledger và intent outbox; lỗi trên biên ghi rollback cả ba. Nếu có relay mẫu, tách rõ intent và receipt xác nhận phía nhận; chưa có receipt không được báo đã giao, cũng không xem network giao được là bằng chứng commit nguyên tử.
- [ ] **T06 · Giữ replay đúng ý định và quyền hiện tại — Full.** Cùng scope/key/ý định trả đúng kết quả đã lưu mà không tạo đơn thứ hai sau mở lại DB; đổi ý định bị từ chối, scope khác không lấy được kết quả cũ. Thu hồi quyền rồi replay không vượt kiểm tra; quyền thực thi và quyền xem kết quả được kiểm riêng.
- [ ] **T07 · Chứng minh tiếp tục yêu cầu chờ giữ pin — Full.** Nếu profile công bố approval, trạng thái chờ khác với đã commit; khi tiếp tục sau thay đổi definition, runtime dùng đúng revision đã ghim, kiểm lại quyền, và không fallback sang revision/handler mới nếu không giải được pin. Nếu profile không có approval, chỉ rõ ngoài claim approval; không làm yếu ca bắt buộc của profile có approval.
- [ ] **T08 · Xác minh phục hồi SQLite trên dữ liệu lưu — Full.** Thử sự cố trong phạm vi đã chốt, mở lại DB và đối soát đơn, ledger/key và outbox để phân biệt chưa ghi, đã commit, cần retry và cần dừng. Với nâng phiên bản dữ liệu vật lý có hỗ trợ, thử trên bản sao có backup, ghi giới hạn rollback và xử lý trước trường hợp không đảo ngược; recovery của relay nếu được công bố phải phân biệt mất ACK với chưa gửi và không tạo đơn trùng.

## Quyết định, cutover và điều kiện thoát

- **Trước kiểm T02–T08:** xác nhận lớp host nào thuộc profile công bố, SQLite mới và đường nâng nào hỗ trợ, đứt gãy nào cần ca phục hồi, điều kiện quyền của approval và relay. Nếu chưa có môi trường hoặc bằng chứng, ghi chưa kiểm được, không dùng kết quả của profile khác thay. Đối chiếu cụ thể với S75 trước khi chốt dependency/extra và hướng dẫn cài.
- **Cutover trước S76:** hồi quy hiện có giữ nguyên vai trò; kết quả backend Developer Preview và ca chạy từ checkout không thay cho bằng chứng 1.0 từ gói không editable. Ca có oracle cũ chỉ thay cùng thay đổi hành vi được owner duyệt và bằng ca mới có sức phân biệt tương đương; không xóa fixture lịch sử hoặc nới quyền để test xanh.
- **Thoát:** đối chứng từ bản cài chứng minh quyền, không ghi ở preview, freshness, nguyên tử, replay, phục hồi và approval nếu được công bố. Không đóng nếu phải bỏ guard, suy quyền từ IR, replay qua kiểm quyền, dùng intent như receipt hoặc dùng migration DTO làm phép nâng SQLite. Giữ kết quả và giới hạn theo đúng profile để chạy lại trên tập gói S76/S77.
- **Workflow:** Full vì biên public, quyền và dữ liệu bền; PASS độc lập trên đúng candidate rồi operator riêng checkpoint đúng candidate nếu có quyền rõ ràng. Không tự commit. Mặc định hai lượt đánh giá; lượt ba chỉ khi được phép theo policy; hết lượt hợp lệ mà chưa PASS: `[~]` `blocked: owner_decision_required`.
