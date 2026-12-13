# Sprint 52 — Kết hợp Action trong một giao dịch

## Mục tiêu

Một Action điều phối nhận đề xuất nhập, kiểm lại luật và gọi Action con tạo đơn qua engine. Parent/child dùng một kế hoạch và một giao dịch có guard, không mở đường ghi thứ hai.

**Phụ thuộc:** [S50](sprint-50.md), [S51](sprint-51.md), `CreatePurchaseOrder` trong `examples/replenishment/action.py`, engine `HandlerCtx` và bằng chứng child-create/`authorize_plan` của [S47](sprint-47.md). Chứng minh trên SQLite file-backed; PostgreSQL write baseline P1 không tự cấp capability cho tổ hợp mới. Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Root Action khai báo dependency đến exact Action con; kiểm được permission/delegation đúng tenant/scope và provider capability trước khi ghi. Create con có trong plan mà host xét. Sai pin, thiếu delegation/capability hay deny đối với create con không ghi đơn/ledger và không chuyển backend.
2. Trên dữ liệu đủ quyền, Action con đăng ký đúng một đơn qua typed create chung, root commit order + ledger trong cùng UoW; observer độc lập thấy đúng Product/Warehouse/Supplier/quantity. Rule 0/âm hoặc sai đầu vào, đổi revision/Link/reservation sau planning, hoặc lỗi trước commit không để lại partial child, order hay ledger commit. Không xem grant table write là quyền Action.
3. Preview tổ hợp hiển thị planned create qua child được phép, không mang quyền thực thi; không state delta. Invoke kiểm lại trên dữ liệu/quyền còn hiệu lực. Gửi lại cùng key/intent/revision/scope đúng target trả kết quả đã lưu, không tạo thêm đơn; cùng key với intent khác không được lấy replay. Không chuyển key của `order` P0 sang root mới hay tuyên bố dedup liên action.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung. **L+R**: review độc lập, không checkpoint. **F**: review độc lập PASS rồi operator checkpoint đúng snapshot trước task phụ thuộc; worker F không commit. Quyền Git cấp riêng, không push. Mặc định hai vòng review; Main chỉ cấp vòng ba có tiến triển và kiểm tra giới hạn, nếu không PASS thì dừng xin owner quyết.

- [x] **S52-T01 · Bind parent/child đúng authority — F.** (A1 done, R-S52-T01 r1 PASS + checkpoint `1571614` — exact pin + delegation REQUESTER, docs hoãn tới entry) **Vào:** engine call/delegation hiện có, S47-T04 và graph S51. **Ra:** root replenishment pin đúng child tạo đơn, khai báo scope và capability; bind/dispatch từ chối child không được khai, sai pin hoặc delegation không đủ. **Bằng chứng:** ca hợp lệ và ca sai revision/capability, missing hoặc cross-scope delegation; denied không chạy đường mutation và observer thấy không delta.
- [x] **S52-T02 · Typed create con trong UoW của parent — F.** (A1 done, R-S52-T02 r1 PASS + checkpoint `12ef0f5` — một UoW, deny 2 lần xét + reject đều 0-delta) **Vào:** T01, proposal S50 và create handler hiện có. **Ra:** nối root lập kế hoạch và dispatch child create thực, dùng lại create handler/guard và UoW; `authorize_plan` thấy create với đúng writer scope. **Bằng chứng:** quyết định từ chối riêng khi plan chứa child create → không có row/ledger; ca được phép cho đúng một row + ledger commit; lỗi trước commit của tổ hợp không có giao dịch con độc lập hoặc partial row.
- [x] **S52-T03 · Guard toàn bộ căn cứ quyết định — F.** (A1 done, R-S52-T03 r1 PASS + checkpoint `8ec83a5` — guards + splits budget, sealed test adaptation recorded) **Vào:** T02, proposal evidence S50-T04. **Ra:** root kiểm input và giữ đường reread/guard đến commit cho các dữ liệu thật sự chi phối proposal, kể cả reservation và Link; từ chối khi provider không bảo đảm guard cần thiết. **Bằng chứng:** đổi từng dependency có ý nghĩa sau planning (reservation, target hoặc đích Link) → không commit quantity/đích stale; input 0/không hợp lệ bị từ chối; ca giữ nguyên vẫn commit đúng.
- [x] **S52-T04 · Preview kế hoạch tổ hợp — F.** (A1 done, R-S52-T04 r1 PASS + checkpoint `3b47424` — preview qua dispatch có quyền, src không đổi) **Vào:** T02/T03 và planner S51. **Ra:** preview đi qua cùng dispatch có quyền, gom planned create của child vào output root, không mở write UoW hoặc cấp authority cho caller. **Bằng chứng:** cùng input/quyền dự đoán đúng mutation đã commit khi invoke riêng; ca child denial không để lộ plan riêng của child, preview không tăng ledger hay row.
- [x] **S52-T05 · Replay của root tổ hợp — L+R.** (A2 done, R-S52-T05 r1 PASS — replay qua restart đúng scope/key, đổi intent/scope không nhận cũ; H1 closed) — SPRINT HOÀN TẤT 5/5 tại 3b47424+t05-pending **Vào:** T03/T04, scoped ledger S43/S48. **Ra:** bằng chứng process mới dùng đúng scope/action revision/intent/key nhận lại kết quả root; đối chứng sửa intent hoặc đổi scope không nhận kết quả cũ. **Bằng chứng:** observer order/ledger qua restart, không dùng ID trùng để suy dedup; re-run tập trung `order` cũ xác nhận entry và replay scope cũ không bị chuyển.

## Quyết định và blocker

- **Worker check:** kiểm exact call/delegation, child `register_create`, plan authorization và guard có cùng session/UoW trong provider thật. Nếu seam thiếu trên SQLite, hoàn thiện trong engine hiện hành thay vì gọi child như hàm Python, lồng `invoke` hay mở giao dịch mới. Không mở route approval/resumed child create trên PostgreSQL; chỉ công bố tổ hợp có bằng chứng.
- **Cutover:** giữ `order` P0/P1 là đường local-only đã công bố; không đổi revision mà replay P0/P1 đã ghim. Root mới là đường opt-in cho hành trình giàu tính năng; S53 bổ sung effect vào đường này trước khi S54 công bố. Gỡ runner parent/child tạm sau khi chuyển sang entry chung, giữ regression và observer độc lập.
