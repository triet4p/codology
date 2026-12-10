# Sprint 32 — Khôi phục công việc và thông báo an toàn sau sự cố

## Mục tiêu và trạng thái

**Đề xuất · chưa bắt đầu.** Operator khôi phục deployment nhúng từ bộ dữ liệu/closure nhất quán, phân biệt việc đã commit và chưa biết kết quả, tiếp tục công việc có quyền và đưa thông báo tới receiver lab mà không quyết định lại nghiệp vụ. Bàn giao bài diễn tập xử lý sự cố từ lúc dừng ghi/relay tới mở lại hoặc cách ly, cùng hồ sơ đối chiếu điều kiện đóng M2/M3 cho profile đã chọn.

**Căn cứ:** [O1](../m2-closure-matrix.md#workflow), [S11](sprint-11.md) có lab profile riêng và observer counters; [S16](sprint-16.md) có `UNKNOWN`, [S29](sprint-29.md) exact durable paths và intent, [S30](sprint-30.md) audit có quyền, [S31](sprint-31.md) cutover chứ không restore. Dùng cổng recovery/closure đang có và [SQLite relay](../../src/codology/adapters/sqlite/relay.py) với [host wiring mẫu](../../examples/conditional_approval/consumer.py#L217-L245); chỉ receipt độc lập mới chứng minh đã giao. Không chuyển PASS S11 hay S31 sang profile này.

## Phạm vi và tiêu chí nghiệm thu đề xuất

T01 cố định target và candidate, restore set/anchor và runbook theo vai. Đề xuất fault-heavy lane là Procurement–Finance remap sau cutover, với approval/reconcile/outbox; Library làm witness độc lập cho identity/no-reuse và read/return qua restore, không nhân mọi lỗi delivery sang miền không có effect. Candidate/lane chuẩn-remap trong bộ claim theo quy ước chung và kết quả S27–S31; việc dùng lại bằng chứng theo đúng identity của profile, không chuyển revision. Receiver lab là một process/service dùng SQLite/file đích khác, lưu business effect và dedup receipt bền; synthetic dữ liệu không có nghĩa là mock delivery. Owner xác nhận claim được chọn, hành động mở ghi/relay và khi nào giữ quarantine; không duyệt production recovery policy ở đây.

| ID | Kết quả cần quan sát |
| --- | --- |
| **A1 · Không nhân đôi quyết định khi worker tranh chấp hoặc mất ACK** | Nhiều process cùng workflow theo barrier xác định: crash trước commit không để row/ledger/intent dở; mất ACK sau commit thật trả `UNKNOWN`. Qua restart, đúng key/pin/grant reconcile ra kết quả có căn cứ, không rerun handler; sai scope/pin và unknown thiếu ledger không đoán rollback hay commit. Observer đối chiếu đúng một business transition và revision/intent/ledger/audit tương ứng khi đã commit. |
| **A2 · Chỉ mở ghi từ restore set đã đối chiếu** | Dừng ghi/relay, lấy backup nhất quán và exact artifacts/dependency pins; restore sang scratch mới, kiểm mapping/schema, business rows, registry/tombstones, locator/pin, pending, ledger/audit/outbox, rồi kiểm lại quyền live. Ca đúng: durable resolve không retarget, pending resume đúng revision/pin hoặc refuse vì revoke, key retired/purged không cấp lại. Backup/closure sai, authority bị rewind, hoặc lịch sử không đủ chứng minh thì không mở ghi/relay. Operator không dùng bản trước cutover để làm rollback default. |
| **A3 · Xử lý effect ngoài DB có receipt** | Gửi intent đã commit tới receiver thật của lab, quan sát receipt riêng và stable dedup ID. Kiểm transient, lost ACK sau receiver commit, retry/redrive được cấp quyền sau restart, không tạo business effect thứ hai khi receipt còn. Restore về trước send với receiver đã làm effect: nếu đối chiếu receipt được thì dedup, nếu receipt thiếu/không xác định thì quarantine đích/intent, không resend mù. Không dùng chỉ số outbox hoặc observer counters để suy product telemetry. |
| **A4 · Một hồ sơ nghiệm thu theo từng claim** | Một entry point không tương tác tái dùng bộ admit/stage và các vectors cần thiết để chạy candidate recovery; đầu vào, role, teardown và báo cáo theo quy ước chung. Lập trace C01–C12/L1/L2/G1/W1/E1/O1 và F liên quan từ [readiness](../product-readiness.md#ma-tran-core-ontology) sang đúng candidate, domain/layout, expected/observed, oracle và review. Với claim chốt trên candidate cuối mà chưa có evidence đúng revision, chọn kiểm hẹp đúng tổ hợp, không cộng PASS từ nhiều candidate. Xếp từng ô đạt, fail, blocked/not evaluated hoặc ngoài profile có quyết định owner. M2 chỉ đóng khi đủ đường chạy đã chọn; M3 chỉ đóng khi đủ evidence exact cho claim đã chọn. Mục bắt buộc thiếu phải giữ mốc mở. |

## Atomic tasks

Theo [quy ước chung](../PLAN.md#quy-uoc-s27-s32) và [`AGENTS.md`](../../AGENTS.md).

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S32-T01 · Chốt biên diễn tập và mốc quyết định** | Claim list dựa ma trận, candidate/cutover, restore set/anchor, receiver/role, open/quarantine và mức proof cần có. Đưa ô approval cross-host FIELD (S31-D5 `blocked`) vào scope như claim phát triển/chứng minh mới, không kế thừa PASS. Ghi input thiếu là blocked nếu ảnh hưởng claim, không thay contract. [Memo](../../artifacts/sprint-32/workers/S32-T01-A1.md) + [manifest](../../artifacts/sprint-32/workers/S32-T01-A1-manifest.json): 19 claim, effect path `@2.0.0` cho T04. | S29–S31; owner xác nhận phạm vi lab và disposition mở D5 cho ô này · Light |
| [ ] **S32-T02 · Đối soát kết quả commit không chắc chắn** | A1, proof ở các mốc crash/lost ACK/restart qua cổng thật, observer độc lập chốt trạng thái thay trace. | T01 + S29 · Full |
| [ ] **S32-T03 · Cho phép hoặc chặn mở lại sau restore** | A2, restore set consistent và các canary identity/authority/closure, kiểm hợp đồng dừng/mở ghi. | T01–T02 + S31 · Full |
| [ ] **S32-T04 · Đối soát delivery qua receiver và quarantine** | A3, receiver receipt riêng; retry và redrive có quyền, fault cô lập theo barrier, không rerun Action. | T03 + S29/S30 · Full |
| [ ] **S32-T05 · Bàn giao diễn tập operator cài sạch** | Chạy A1–A3 từ lệnh không tương tác theo runbook; chỉ chạy lại vector tập trung cần thiết, lưu independent state/receipt và lý do dừng cho từng lane. | T02–T04 · Light + review bằng chứng |
| [ ] **S32-T06 · Đối chiếu điều kiện đóng từng mốc** | A4: công bố claim/review đúng profile, gắn phần còn mở và owner disposition; không thay kết quả thiếu bằng một verdict tổng. Main giữ status M2/M3 tách nhau. | T05 và bằng chứng S27–S31 · Light + review bằng chứng; owner quyết các thay/hoãn phạm vi |

**Ngoài sprint:** RPO/RTO hay throughput/lag gate, native telemetry, retention/legal hold, production delivery/HA, data retention/privacy policy, D5 (trừ ô approval cross-host FIELD đã mở vào T01 theo hướng owner), M4–M6. Nếu owner yêu cầu một claim trong các mục này để đóng profile, mốc tương ứng giữ mở cho tới khi có quyết định và bằng chứng phù hợp; lab receiver không chứng minh thực địa hay exactly-once transport.
