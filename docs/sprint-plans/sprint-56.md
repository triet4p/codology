# Sprint 56 — Plugin, lifecycle và security provider

## Mục tiêu

Host chọn plugin đã được tin cậy và dùng security provider cài ngoài để áp chính sách lên cùng Action replenishment; bật extension không cấp quyền ngầm, thiếu quyền phải từ chối trước ghi.

**Phụ thuộc:** [S55](sprint-55.md) (SDK và package ngoài), [S54](sprint-54.md) (Action/baseline P2), [policy hiện hành tại cửa host](../dev/host-operations.md#policy-hiện-hành-tại-các-cửa-host), `HostPolicyAuthority`, `SessionRegistry`, `host/invoke.py`. Giữ phân vai declaration/handler/host trong [hướng dẫn author](../author-extension-guide.md#2-ranh-giới-developer-host-handler). Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Chỉ plugin tương thích được host chọn tường minh mới được activate qua một registry do host sở hữu; package chỉ được cài không đồng nghĩa tự chạy. ID trùng, sai version hoặc cấu hình lỗi không được fallback ngầm, không để route khả dụng một phần. In-process plugin là code tin cậy, không phải sandbox cho package lạ.
2. Lifecycle có vòng đời host-owned rõ: activate khi cấu hình/binding hợp lệ, deactivate khi dừng; lỗi activation dọn phần đã mở, lỗi teardown không biến đổi business outcome đã commit. Hook không nằm trong handler/transaction, không chạy lại vì replay và không được truyền grant, UoW hoặc khả năng ghi nghiệp vụ.
3. Security provider đọc chính sách hiện hành và chỉ tham gia qua cửa authority host: quyền invoke gốc/con, quyền field/write và quyền đọc kết quả vẫn là các kiểm tra riêng. Cùng Action revision, intent và fixture tương đương chạy local và qua host policy đã cấp quyền. Khi thiếu/thu hồi quyền thực thi hoặc provider lỗi, không handler/ghi business, ledger hay outbox; thiếu quyền đọc kết quả chỉ che kết quả đúng theo contract hiện hành, không tuyên bố rollback sau commit.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung. **L+R**: review bằng chứng độc lập, không checkpoint. **F**: review độc lập PASS rồi operator checkpoint đúng snapshot cuối task trước task phụ thuộc; worker F không commit. Quyền Git cấp riêng, không push. Review mặc định hai vòng; Main chỉ cấp vòng ba nếu có tiến triển và check giới hạn, nếu hết vòng không PASS thì dừng xin owner quyết.

- [ ] **S56-T01 · Registry plugin do host chọn — F.** **Vào:** S55-T01/T02, wiring các profile P1–P2. **Ra:** một điểm đăng ký/kiểm compatibility và kích hoạt tường minh; đường cài package dùng metadata Python để chọn đúng distribution/ID host đã cho phép, không import candidate chưa chọn. **Bằng chứng:** package cài nhưng không được chọn không chạy; ID trùng, version sai hoặc không allowlist từ chối trước khi factory được gọi, không để lộ route dở dang.
- [ ] **S56-T02 · Lifecycle của plugin — F.** **Vào:** T01. **Ra:** hook activation/deactivation với thứ tự, quyền hạn và xử lý cleanup được công bố; một plugin tham chiếu ghi được dấu vòng đời không nhạy cảm. **Bằng chứng:** quan sát start/stop, lỗi activate sau khi cấp resource và cleanup; request lặp/replay không lặp lifecycle, kết quả commit trước teardown lỗi vẫn đúng.
- [ ] **S56-T03 · Security provider qua host authority — F.** **Vào:** T01 và policy/session/operation claims hiện có. **Ra:** host ghép provider đã chọn vào đường authorize hiện tại, giữ nguồn live, deny/missing/error fail closed; provider không mint `Principal`, `ReadGrant` hay bypass các claim bắt buộc. **Bằng chứng:** thay đổi grant tại nguồn quan sát được ở operation kế tiếp; lỗi đọc policy không dùng kết quả cũ; sai tenant/scope không trả dữ liệu, cursor hay lỗi backend.
- [ ] **S56-T04 · Replenishment qua host có policy plugin — F.** **Vào:** T02–T03, S52–S54, package tham chiếu cài riêng. **Ra:** cùng Action đã pin đi qua host authority và provider từ plugin, không lặp luật của Action hay dùng principal demo thay cho live authorization. **Bằng chứng:** đối chứng local/host ở fixture tách biệt; allow cho cùng outcome nghiệp vụ; thiếu quyền gốc/con/write hoặc thu hồi ở nguồn → từ chối trước handler, observer độc lập thấy zero delta; ca result-read kiểm redaction riêng.
- [ ] **S56-T05 · Hướng dẫn host cài policy plugin — L.** **Vào:** T01–T04. **Ra:** tuyến hướng dẫn cài/chọn package, hook, quyền và cách đọc refusal, đồng bộ developer index/README/CHANGELOG cho hành vi công bố. **Bằng chứng:** theo tài liệu cấu hình được package tham chiếu và phân biệt installed/active/denied, không cần chỉnh package gốc hay đưa credential vào declaration.

## Quyết định và blocker

- **Worker — ranh giới authority:** truy vết grant gốc/con, write và result-read của Action replenishment khi chuyển khỏi demo wiring; dùng kho thật của profile lab, không policy mock/principal tự dựng cho proof. Giới hạn hook ở vòng đời host; nếu cơ chế hiện có chỉ phù hợp per-operation, báo Main trước khi đổi nghĩa hook hoặc commit.
- **Owner qua Main — trust:** chỉ dùng package tham chiếu/đã được cấp tin cậy. Nếu cần third-party không tin cậy, IAM thật, secret ngoài lab hoặc nới quyền provider, chặn claim phụ thuộc và xin quyết định, không coi plugin là isolation.
- **Cutover (T04/T05):** nối profile host mới vào đường authority hiện có; bỏ glue thử hoặc policy grant giả bị thay thế ở profile đó. Giữ local-only wiring P0/P2, policy gates/refusal của host, và harness thu hồi M2/M3; không thay thế bằng kiểm tra registry hay test hook.
