# Sprint 57 — Chiến lược thực thi do host chọn

## Mục tiêu

Host chọn được một chiến lược thực thi Python cài ngoài cho cùng Action mà không giao cho strategy quyền authorize, điều khiển giao dịch hoặc phát delivery; giữ nguyên nghĩa preview, commit, replay và receipt P2.

**Phụ thuộc:** [S56](sprint-56.md) (registry, lifecycle và đường host áp policy), [S52](sprint-52.md) (composed Action/UoW), [S53](sprint-53.md) (relay/receipt), [S54](sprint-54.md) (recovery), các seam `actions/ports.py`, `actions/uow.py`, `actions/planning.py`, `actions/relay.py`. Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Strategy chỉ chọn cách dispatch một lượt gọi đã định danh trên host; core giữ shared planning, UoW, guard, ledger và replay. Host chạy lại kiểm tra live ở nơi thực thi, không mang nguyên grant/UoW qua dispatch, không dùng service identity ngầm. Mặc định inline giữ hành vi hiện tại; chọn sai/thiếu strategy không fallback.
2. Strategy tham chiếu chạy thật trên executor Python do host sở hữu, khác đường inline, đợi outcome thật từ engine, không hứa durable queue hoặc tự retry. Cùng declaration/pin, input và fixture tương đương cho cùng kết quả nghiệp vụ; thu hồi trước khi execution bắt đầu gây refusal và không ghi. Không dùng việc đổi thread đơn thuần làm oracle duy nhất.
3. Preview không ghi hoặc gửi; replay/UNKNOWN đúng target, scope, revision, intent/key; strategy không thay đường relay hay gia tăng số business/ledger/intent. `DELIVERED` chỉ do relay đã kiểm receipt, không do dispatch thành công. Không yêu cầu SLA, asynchronous acceptance, production scheduler hay exactly-once tổng quát.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung. **L+R**: review bằng chứng độc lập, không checkpoint. **F**: review độc lập PASS rồi operator checkpoint đúng snapshot cuối task trước task phụ thuộc; worker F không commit. Quyền Git cấp riêng, không push. Review mặc định hai vòng; Main chỉ cấp vòng ba nếu có tiến triển và check giới hạn, nếu hết vòng không PASS thì dừng xin owner quyết.

- [x] **S57-T01 · Contract dispatch của strategy — L+R.** (A1 done, R-S57-T01 r1 PASS — phân loại A–E + oracle O1–O8, không sửa P2) **Vào:** S56-T01/T04 và commit/recovery S54. **Ra:** contract Preview nêu đúng phần strategy được chọn, bảo đảm giữ nguyên, cách phân biệt lỗi chưa dispatch với outcome commit chưa rõ, và cấm tự retry. **Bằng chứng:** truy biên từ host callback qua engine/UoW tới receipt, định nghĩa oracle cho handoff, revoke-before-start, preview/replay và không thể biết outcome; không sửa contract P2 để vừa executor.
- [x] **S57-T02 · Nối dispatch vào đường invoke có policy — F.** (A1 done, R-S57-T02 r1 PASS + checkpoint `24b1ce5` — DispatchCall không grant, single-use callback) **Vào:** T01, S56 registry và policy. **Ra:** tách lựa chọn strategy của host khỏi guarded invocation; mặc định inline, dữ liệu dispatch không mang grant đã cấp; kiểm live trước khi thực thi thực sự và giữ quyền result-read. **Bằng chứng:** sai cấu hình từ chối không fallback; fixture thu hồi đúng lúc sau submit trước execution không chạy handler, không ghi; input/key không bị strategy cấp lại.
- [x] **S57-T03 · Strategy executor tham chiếu — F.** (A1 done, R-S57-T03 r1 PASS + checkpoint `5072630` — worker thread đo được, parity độc lập, UNKNOWN passthrough) **Vào:** T02 và lifecycle S56. **Ra:** strategy ngoài core dùng executor Python do host quản lý, gọi cùng guarded path và trả outcome engine; không tạo đường ghi/transport riêng. **Bằng chứng:** đo được chạy trên executor khác inline và đối chiếu order/ledger/intent độc lập; lỗi không dispatch được không để lại business write, lỗi sau khi boundary không rõ không được báo rollback hoặc chạy lại mù.
- [x] **S57-T04 · Đối chứng invariants qua strategy — L+R.** (A1 done, R-S57-T04 r1 PASS — preview zero delta, fault/replay/relay đúng ranh giới) **Vào:** T03, conformance và fault harness S54. **Ra:** proof tập trung rằng strategy không đổi ranh giới preview, replay và delivery. **Bằng chứng:** preview zero delta/zero send; fault cục bộ cho `UNKNOWN` khi đúng cửa sổ và chỉ reconcile cùng scope/key; replay không thêm order/ledger/intent, relay riêng mới chuyển pending sang delivered với receipt hợp lệ; ca mất ACK/hold không báo delivered sớm.
- [x] **S57-T05 · Điểm vào cấu hình strategy — L.** (A1 done, Main-verify PASS — mục 7 host-plugins + README/CHANGELOG sync, probe 2 đường PASS) — SPRINT HOÀN TẤT 5/5 tại 5072630+t04/t05-pending **Vào:** T02–T04. **Ra:** chỉ dẫn trong tuyến extension host chung cho default inline và executor, thời điểm policy check, các outcome và recovery; đồng bộ docs công bố. **Bằng chứng:** lệnh cấu hình chọn đúng hai đường có proof, chỉ ra cách xử lý refusal/UNKNOWN thay vì hướng dẫn caller thử key mới.

## Quyết định và blocker

- **Worker — executor/authority:** kiểm ownership của DB session, handle store và policy source giữa context; mở resource tại nơi thực thi hợp lệ, không chia sẻ connection/UoW sai luồng. Dùng barrier xác định được cửa sổ revoke thay vì sleep. Nếu không còn biết outcome sau lỗi dispatch, áp contract reconcile/UNKNOWN hiện tại; không thêm retry để che lỗi.
- **Owner qua Main — phạm vi execution:** cần durable queue, khác process, cancellation semantics mới, thay đổi bảo đảm transact/approval hay không thể vận hành executor đúng invariant → dừng lane phụ thuộc để xin quyết định, không đưa vào P3 bằng giả lập.
- **Cutover (T02/T05):** một điểm dispatch có inline default và strategy rõ tên; thay đường thử executor/dispatcher bị thay thế, không giữ đường gọi handler riêng. Giữ relay, oracle receiver và fault injection S54; không chạy lại Action để phục hồi delivery.
