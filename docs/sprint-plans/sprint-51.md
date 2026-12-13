# Sprint 51 — Xem trước Action không ghi

## Mục tiêu

Xem trước từ một đề xuất cụ thể: đơn nào sẽ được tạo hoặc vì sao không thể lập kế hoạch; cùng ngữ nghĩa với thực thi nhưng preview không tạo trạng thái bền vững, không cấp quyền và không xác nhận commit.

**Phụ thuộc:** [S50](sprint-50.md), [S43–S44](sprint-44.md) (typed create, stale guard), `src/codology/actions/engine.py` (`invoke`, `recompute_action`), contract bind/authority của [S47–S48](sprint-48.md). Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Preview dùng linked Action và đúng scope/điều kiện đọc/plan authority; với môi trường yêu cầu phê duyệt, không miễn hoặc tự cấp approval và không tạo bản ghi chờ. Thiếu quyền, proposal stale, quantity không dương hoặc thiếu capability preview an toàn phải từ chối hoặc báo yêu cầu phê duyệt theo contract, không trả chi tiết ngoài quyền.
2. Preview mô tả create dự kiến có đối tượng đích, input và quantity; không có `COMMITTED`, order ID chính thức hay token cho phép dùng plan đã xem để commit. So preview với commit riêng trên cùng dữ liệu/quyền không đổi: loại mutation và giá trị nghiệp vụ giống nhau; so thêm ca đổi input hoặc grant sau preview: invoke kiểm lại và không commit plan stale.
3. Đối chứng bằng DB read-only và observer độc lập: sau preview cả thành công và từ chối, business rows, revisions, ledger, approval/audit lưu bền và outbox không đổi, không mở write UoW hoặc gọi transport; request key tương ứng vẫn dùng được cho lần invoke hợp lệ. Không coi write-then-rollback là preview.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung. **L+R**: review độc lập, không checkpoint. **F**: review độc lập PASS rồi operator checkpoint đúng snapshot trước task phụ thuộc; worker F không commit. Quyền Git cấp riêng, không push. Mặc định hai vòng review; Main chỉ cấp vòng ba có tiến triển và kiểm tra giới hạn, nếu không PASS thì dừng xin owner quyết.

- [x] **S51-T01 · Tách planning khỏi commit — F.** (A1 done, R-S51-T01 r1 PASS + checkpoint `97392fe` — M2/M3 regression reviewer re-run 87 passed) **Vào:** `engine.invoke`/`recompute_action`, linked replenishment Action và proposal S50. **Ra:** preview và invoke dùng chung phần lập plan, cùng rule và guard registration; preview nhận read port cùng collector trong bộ nhớ, không nhận writer, ledger-claim, approval store hoặc adapter gửi; chỉ Action đáp ứng hợp đồng planning được chọn. **Bằng chứng:** một thay đổi rule/đầu vào làm đổi cả hai kết quả; preview thực chạy khi data file chỉ đọc, invoke thật vẫn giữ guard/ledger cũ; không làm đổi semantics resume chưa thuộc phạm vi.
- [x] **S51-T02 · Authority ở ranh giới preview — F.** (A1 done, R-S51-T02 r1 PASS + checkpoint `dc2649c` — authorize trước plan, refusal generic mirror invoke) **Vào:** T01 và contract `authorize_plan`/grant. **Ra:** kiểm quyền trước khi trả plan và kiểm các prerequisite cần để mô tả đúng; nếu thiếu approval chỉ trả trạng thái an toàn phù hợp, không tạo workflow. **Bằng chứng:** đúng quyền được xem, sai tenant/thiếu plan grant hoặc policy không đọc an toàn bị từ chối; ca thiếu approval không mint token/pending record và không làm lộ đối tượng.
- [x] **S51-T03 · Kết quả dự kiến có kiểu — F.** (A1 done, R-S51-T03 r1 PASS + checkpoint `855e36a` — PreviewResult tách ActionResult, strip identity) **Vào:** T01/T02 và create seam S43. **Ra:** trình bày planned mutation/vi phạm luật dưới dạng dữ liệu consumer dùng được, tách biệt `ActionResult` thực thi; không xuất quyền, ID đã commit hay handle có thể gửi vào writer. **Bằng chứng:** consumer phân biệt `would create` với đề xuất 0/negative, stale và denied; so quantity/đích với create đã commit ở ca ổn định bằng observer.
- [x] **S51-T04 · Xem trước trên journey replenishment — L+R.** (A1 done, R-S51-T04 r1 PASS — `preview` committed:false + would_create + invoke_separately; lab refuse closed; CHANGELOG/quickstart để S54-T04) **Vào:** T03 và entry/selector S50. **Ra:** một entry developer dùng để xem trước đúng Action và profile đã cấu hình; có chỉ dẫn invoke riêng, không fallback sang writer khác. **Bằng chứng:** từ cùng proposal chạy preview rồi invoke hợp lệ trên fixture; output có khác biệt rõ giữa dự kiến và commit, `order` P0 giữ command/contract đã công bố.
- [x] **S51-T05 · Kiểm delta bằng không và tái kiểm lúc invoke — L+R.** (A1 done, R-S51-T05 r1 PASS — test-only, không lỗi src; preview zero-delta, invoke recheck stale/deny — SPRINT HOÀN TẤT 5/5) **Vào:** T04 và observer SQLite. **Ra:** đối chứng tích hợp ca dương, business rejection/deny, thay reservation/Link/grant giữa preview và invoke. **Bằng chứng:** DB read-only, quan sát trước/sau business rows/revisions/ledger/approval/audit/outbox và transport; cùng request key không bị tiêu thụ bởi preview; stale/deny không ghi, plan mới được tính hoặc người dùng nhận lý do từ chối.

## Quyết định và blocker

- **Worker check:** `recompute_action` không commit không đồng nghĩa được gọi an toàn cho preview; kiểm provider/UoW, hook audit/policy và mọi đường mở giao dịch/ghi. Giới hạn bảo đảm ở Action đã bind theo contract và handler Python tin cậy, không tuyên bố sandbox mã tùy ý. Không hạ authority để preview profile chỉ đọc; query/decision vẫn có thể chạy khi Action bị từ chối.
- **Cutover:** không duy trì bộ tính preview riêng, bỏ probe/recompute wrapper tạm sau khi có cổng preview thật. [S52](sprint-52.md) và [S53](sprint-53.md) mở rộng cùng contract cho child/effect dự kiến; giữ resume/conformance M2/M3 và action cũ trong phạm vi đã kiểm.
