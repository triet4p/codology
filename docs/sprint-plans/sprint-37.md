# Sprint 37 — Nối consumer thật qua host xác thực (M4)

## Mục tiêu

Nối app, automation và AI consumer thật vào cùng một hành trình nghiệp vụ của Codology qua host xác thực đã chọn.

**Trạng thái: HOÀN TẤT (7/7, checkpoints 4fa5809 → 666bae7 → 0bdbe81 → a79ece8 → 1e2f7f3 → d29c1e2 → bff84cb, không push).** M4 chưa nghiệm thu — chờ S38 candidate E2E + phê duyệt riêng (OD-M4-05).

## Nghiệm thu

**Yêu cầu theo roadmap:** Host sở hữu xác thực, principal/tenant/scope, dữ liệu và vận hành; core giữ authority nghiệp vụ, exact pins và reauthorization live. App, automation và AI đi qua cùng hợp đồng, không copy logic nghiệp vụ, tự đi SQL, đổi quyền qua prompt hoặc thay AI bằng transcript/mock. Dùng quyền tối thiểu, riêng quyền approver và quyền reconcile. M4 chỉ đóng sau bằng chứng candidate ở S38 và phê duyệt riêng.

**Đề xuất chờ duyệt:** Dùng Procurement–Finance trên Python `[host]` và SQLite file-backed cho một hành trình approval có durable `Budget`, không mở rộng public wire/SDK, delivery receiver, D5 PostgreSQL hoặc production. Host/app thật triển khai trong môi trường phi production đã cấp quyền, với dữ liệu được phép; SQLite/profile chờ OD-M4-01, không lấy ví dụ, CLI lab hay dữ liệu tổng hợp làm bằng chứng về pilot. Schema lỗi/ref của tích hợp chỉ ổn định theo version đã chọn, chưa phải public API của M6.

## Atomic tasks

Quy ước [S36–S40](../PLAN.md#quy-uoc-s36-s40): `[ ]` pending / `[~]` in progress / `[x]` done; **L** kiểm tập trung; **L+R** có review độc lập; **F** review độc lập rồi checkpoint riêng trên snapshot PASS nếu có quyền.

| ID · Một concern | Đầu ra / kiểm tập trung | Phụ thuộc · Route |
| --- | --- | --- |
| [x] **S37-T00 · Sửa toàn bộ lỗi strict tồn đọng** | Done A1 (silver, Full) — ruff 0, format 0, pyright plain 413→0; default 261 + parity T04/T05 giữ; 3 bug thật kèm regression; review C1-R1 changes_requested (MEDIUM defect + LOW) → C1-R2 PASS; checkpoint `4fa5809` (`artifacts/sprint-37/checkpoints/S37-T00-C1.md`), no push. | S36 · **F** |
| [x] **S37-T01 · Đặc tả hợp đồng consumer** | Done A1 (silver, L+R) — contract m4-consumer/1.0.0 (P11/N19/X1/C-00..C-06, allowlist cứng, KO-ACL carve-out); review R1 changes_requested → R2 PASS → R3 FAIL (enum/audit) → R4 PASS (owner-approved); advisor CONSULT1 GAPS → residue lấp hết; light commit `666bae7` (không push). | S36 + OD-M4-01/02 · **L+R** |
| [x] **S37-T02 · Nối xác thực host** | Done A1 (silver, Full) — 4 principals qua cổng thật, 30/30 + default + host subset; pin bump 19.4.11 (OD-M4-04); review R1 changes_requested → R2 PASS; X-01 CHƯA KIỂM (carve-out); checkpoint `0bdbe81` (`artifacts/sprint-37/checkpoints/S37-T02-C1.md`), no push. | T01 + OD-M4-03 · **F** |
| [x] **S37-T03 · Nối bề mặt nghiệp vụ host** | Done A1 (silver, Full) — map đủ cổng §6 lên toolset thật, 44/44 + focused 47 + default; review R1 changes_requested (N-10 + 4 LOW + 2 INFO) → R2 PASS (artifacts-only); X-01 CHƯA KIỂM (carve-out); checkpoint `a79ece8` (`artifacts/sprint-37/checkpoints/S37-T03-C1.md`), no push. | T01–T02 · **F** |
| [x] **S37-T04 · Nối app thật** | Done A1 (silver, Full) — inbox_app principal app-inbox qua biên host duy nhất, 31/31 + focused 54 + default; review R1 PASS vòng 1 (C-03 structural đã khai); X-01 CHƯA KIỂM (carve-out); checkpoint `1e2f7f3` (`artifacts/sprint-37/checkpoints/S37-T04-C1.md`), no push. | T03 + OD-M4-01 · **F** |
| [x] **S37-T05 · Nối automation thật** | Done A1 (silver, Full) — job principal riêng, 29/29 + focused 54 + default; replay dedup, reconcile-first, revoke fail closed; review R1 PASS vòng 1; X-01 CHƯA KIỂM (carve-out); checkpoint `d29c1e2` (`artifacts/sprint-37/checkpoints/S37-T05-C1.md`), no push. | T03 + OD-M4-01 · **F** |
| [x] **S37-T06 · Nối AI consumer thật** | Done A1 (silver, Full) — live turn thật qua child pin 19.4.11 (4 tool → pending → approver ngoài decide → COMMITTED); review R1 changes_requested (N-06) → R2 PASS (25/25 mới, key sạch); X-01 CHƯA KIỂM (carve-out); checkpoint `bff84cb` (`artifacts/sprint-37/checkpoints/S37-T06-C1.md`), no push. | T03 + OD-M4-02/03 · **F** |

## Quyết định và blocker

- **OD-M4-01:** Owner chọn workload, app và automation thật, host/storage, layout và các bước workflow/ref/approval cần chứng minh; xác định dữ liệu phi production được phép và giới hạn scope.
- **OD-M4-02:** Owner chọn runtime AI thật, transport/schema và biên tool invocation; định phạm vi payload được gửi và chính sách lưu giữ của phụ thuộc bên ngoài.
- **Advisor S37-T06-CONSULT1 (2026-12-11):** Dùng cùng bản OMP nhưng tiến trình consumer riêng do host quản lý, không dùng phiên điều phối worker làm consumer; không cần runtime mới, không bắt MCP. Giữ T06, `BLOCKED` nếu thiếu OD-M4-02/03 hoặc không chứng minh được consumer cùng SID không với tới DB/authority store qua ACL. Evidence tối thiểu: lượt model thật discover→validate→invoke, invoke dừng `pending`, AI tự duyệt bị từ chối, approver riêng duyệt, kèm bằng chứng deployment không credential/không truy cập trực tiếp.
- **OD-M4-03:** Owner host/security duyệt nguồn authority, cấp phát bằng workload identity/kho bí mật, vai approver và teardown; thiếu quyền thì lane liên quan `BLOCKED`, không prompt nhập secret, không mock thay.
- **OD-M4-01 — OWNER DUYỆT HƯỚNG (2026-12-11):** Chấp nhận consumer mẫu do ta tự xây (app inbox-approval + automation job, deployment riêng qua biên host thật, dữ liệu phi production ghi rõ nguồn) làm bằng chứng M4 thay cho hệ thống sẵn có. Chi tiết đối tượng + scope chốt ở S37-T01. Điều kiện khách quan: T01 đặc tả hợp đồng được review độc lập; T04–T06 mỗi consumer có reviewer/advisor riêng kiểm "không chép logic, không SQL thẳng, không bypass", builder không tự nghiệm thu.
- **OD-M4-02 — OWNER DUYỆT (2026-12-11):** Payload hẹp (`id`, `status`, `amount`, `definition` — allowlist cứng ở T01, ngoài danh mục host từ chối); retention local hoàn toàn, không lượt model nào ra vendor ngoài. Đóng M4-02.
- **OD-M4-03 — OWNER DUYỆT MỘT PHẦN (2026-12-11):** Approver = reviewer (principal riêng, tách khỏi builder/worker lẫn consumer AI). Authority dùng AuthorityStore hiện tại. **KO ACL:** không siết ACL file vì rủi ro làm lỗi máy chủ; vector "consumer không với tới DB/authority trực tiếp" ghi NHẬN CHƯA KIỂM (accepted residual risk, phi production) — T06 không được claim PASS vector này; bù đắp một phần bằng host-layer (không cấp handle/DB credential cho child, allowlist env). Đóng M4-03 với carve-out.
- **OD-M4-04 — OWNER DUYỆT (2026-12-11):** Bump launcher pin `omp/19.2.1 → 19.4.11` theo máy chủ (thay vì cài song song hay hoãn T06). Thực hiện trong S37-T02-R2: sửa pin + verify version-check + chạy lại case spawn C06. Đóng sau review.
- **OD-M4-02-AMEND — OWNER DUYỆT B (2026-12-11, chờ env):** Cho phép dùng omp profile đã cấu hình (remote) CHỈ với payload fixture tổng hợp trong repo (PO-1/120000 là fixture, không dữ liệu thật); dữ liệu thật vẫn retention-local. T06 TẠM DỪNG live turn cho tới khi chủ cấp key+url qua env. Không lượt remote nào trước env.
- **OD-M4-02-AMEND2 — OWNER DUYỆT (2026-12-11):** Cho phép gửi dữ liệu thật qua profile đã cấu hình để test thật (không ảnh hưởng). Vẫn giữ quy tắc key nghiêm ngặt.
