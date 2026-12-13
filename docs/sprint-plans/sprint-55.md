# Sprint 55 — Adapter SDK và đối chứng từ package ngoài

## Mục tiêu

Developer tích hợp một nguồn replenishment mới qua SDK Python có phạm vi rõ, không sửa declaration, core hay bảng dispatch nội bộ; capability không cung cấp phải bị từ chối đúng biên.

**Phụ thuộc:** [S48](sprint-48.md) (SQLite, PostgreSQL, Databricks và các disposition P1), [S54](sprint-54.md) (baseline P2), [PostgreSQL product binding](../dev/postgres-product-adapter.md), `actions/binding.py`, `actions/ports.py`, wiring `examples/replenishment/read_profile.py` và `order_binding.py`. Những đường này là seam đã dùng, không phải SDK public đã ổn định. Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Có một bề mặt SDK Python Developer Preview ghi rõ phần được dùng, compatibility áp cho phiên bản đã nêu, capability, dữ liệu cấu hình do host cấp và refusal; không xuất bản tràn lan port/internal import, stable wire hay cam kết hỗ trợ production. Khai capability, vượt conformance và bằng chứng runtime là ba loại claim riêng.
2. Package adapter tách khỏi repo core, cài non-editable ngoài checkout, được host chọn tường minh. Cùng replenishment model đọc typed, traverse Link và cho decision đúng trên fixture có layout vật lý khác; adapter mẫu chỉ đọc, yêu cầu `order` bị từ chối trước handler/UoW, không fallback. Đối chứng độc lập đọc dữ liệu vật lý; so outcome nghiệp vụ chứ không so SQL hay ID tất định.
3. SQLite local-only vẫn chạy không cần extra; PostgreSQL và Databricks giữ disposition đã công bố, không suy parity mới. Harness SDK đo contract của adapter ngoài, không thay oracle P1, fault/recovery P2 hay M2/M3.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung. **L+R**: review bằng chứng độc lập, không checkpoint. **F**: review độc lập PASS, sau đó operator checkpoint đúng snapshot cuối task trước task phụ thuộc; worker F không commit. Quyền Git cấp riêng, không push. Review mặc định hai vòng; Main chỉ cấp vòng ba nếu có tiến triển và check giới hạn, nếu hết vòng không PASS thì dừng xin owner quyết.

- [x] **S55-T01 · Xác lập phạm vi SDK — L+R.** (A1 done, R-S55-T01 r1 PASS — contract 292 dòng, ranh giới không bắc cầu rõ) **Vào:** binding/provider đã dùng ở P1–P2. **Ra:** tài liệu contract phân định phần public Preview với private, vòng đời binding, input và capability/refusal cho adapter đọc, điều kiện để đánh giá khả năng ghi riêng. **Bằng chứng:** đối chiếu từng import và capability dự kiến với các caller thật, chỉ ra ranh giới không được bắc cầu (read → write, provider → host authority) và mapping của một ca allow/refusal vào port hiện có.
- [x] **S55-T02 · Bề mặt binding của adapter ngoài — F.** (A1 done, R-S55-T02 r1 PASS + checkpoint `45b7701` — factory tường minh + preflight, capability hẹp) **Vào:** T01. **Ra:** SDK cho host truyền cấu hình và adapter factory tường minh vào binding hiện có; khai capability hẹp, kiểm thiếu/không khớp capability trước tác vụ, không tạo registry thứ hai. **Bằng chứng:** adapter qua SDK bind được với layout loại hỗ trợ; mapping drift hoặc yêu cầu capability thiếu bị từ chối ngay, không business read/write ngoài quyền; import base không kéo driver tùy chọn.
- [x] **S55-T03 · Package adapter tham chiếu ngoài core — L+R.** (A1 done, R-S55-T03 r3 PASS — F1/F2 đóng r2, F3 typed ordering đóng r3; 27 passed) **Vào:** T02, fixture replenishment và oracle P1. **Ra:** adapter read-only dưới dạng package tham chiếu cài riêng chỉ dùng bề mặt SDK đã công bố, với mapping vật lý riêng; giữ nguyên declaration và Action. **Bằng chứng:** từ ngoài checkout cài wheel riêng, đọc typed/Link và đối chiếu decision với fixture vật lý, thử order và quan sát không có write/ledger/intent, không fallback sang adapter built-in.
- [x] **S55-T04 · Conformance SDK tái sử dụng — L+R.** (A1 done, R-S55-T04 r2 PASS — preflight short-circuit NOT_EVALUATED, close provider on fail; 29 passed) **Vào:** T02–T03 và case vectors P1. **Ra:** harness tập trung nhận factory/fixture của author mà không phụ thuộc adapter tham chiếu, báo capability × profile với expected/observed/oracle và `verified`/`refused`/`not evaluated`. **Bằng chứng:** cùng harness phân biệt mapping hợp lệ, drift và capability refusal trên adapter ngoài; output không đánh đồng ca chưa chạy với ca bị từ chối.
- [x] **S55-T05 · Điểm vào tài liệu adapter author — L.** (A1 done, Main-verify PASS — tuyến adapter-sdk.md + README/CHANGELOG sync, probe cài sạch PASS) — SPRINT HOÀN TẤT 5/5 tại 45b7701+t03/t04/t05-pending **Vào:** T02–T04. **Ra:** một tuyến hướng dẫn từ developer index tới SDK, cài package, cách chạy conformance và đối chiếu capability; đồng bộ README/CHANGELOG theo phần công bố. **Bằng chứng:** lệnh và import được tài liệu công bố khớp package cài sạch, không đòi sửa core hoặc bật extra cho SQLite baseline.

## Quyết định và blocker

- **Worker — đường binding:** truy vết quyền host, mapping preflight và provider/session ở từng backend; không bọc contract private rộng hơn mức cần. Chọn fixture có khác biệt mapping thật, tránh biến package mẫu thành wrapper quanh chính profile in-repo đang cần đối chứng.
- **Owner qua Main — compatibility:** nếu cần duy trì import chưa công bố, mở khả năng ghi của adapter mới hoặc thêm backend/service lab, xin quyết định riêng trước khi đổi scope. Không yêu cầu credentials PostgreSQL/Databricks mới để chứng minh adapter mẫu.
- **Cutover (T02/T05):** một tuyến SDK cho tác giả adapter ngoài; bỏ wrapper/probe tạm nào được SDK thực sự thay thế, không giả định nó đang tồn tại. Giữ entry tích hợp P1 có caller, SQLite mặc định và harness/oracle đang kiểm các bảo đảm riêng; không chuyển tất cả profile sang plugin chỉ để tạo parity bề mặt.
