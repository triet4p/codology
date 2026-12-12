# Sprint 39 — Pilot thực địa có kiểm soát (M5)

## Mục tiêu

Đánh giá workflow thật trong một pilot được cấp quyền với người dùng, developer và operator đại diện.

**Trạng thái:** **S39 PREP HOÀN TẤT (6/6 incl. fix T06: c161c47 → 27bd809 → 38b929a → 5e8a656 → 6fbb107 → 9f3a39a, đã push).** NO-GO — deep-review 2 HIGH đã đóng (R2 PASS); chờ OD-M5-01/02/03 + M4 đóng (OD-M4-05). **Phụ thuộc:** [M4/S38](../sprint-plans/sprint-38.md) đã duyệt (chưa — M4 MỞ), các claim M3–M4 khớp workload pilot, và OD-M5-01/02 đã duyệt trước khi cho pilot chạy (chưa).

## Nghiệm thu

**Yêu cầu theo roadmap:** Mở pilot chỉ khi có đối tác và người tham gia thật, owner nghiệp vụ/dữ liệu/vận hành ký phạm vi, quyền, trách nhiệm, thời gian/điều kiện dừng và mở lại. Dùng môi trường, dữ liệu và workload được phép; job kỹ thuật không tương tác, người thật chỉ làm nghiệp vụ, vận hành, phản hồi và phê duyệt thật. Developer ngoài nhóm tác giả thêm hoặc sửa nghiệp vụ từ tài liệu và kiểm triển khai/nâng cấp an toàn. Thu phản hồi người dùng/operator, evidence workflow và giới hạn, sự cố và containment/rollback. Thiếu quyền hoặc người tham gia: vẫn NO-GO, không thay bằng drill lab, vai synthetic hoặc yêu cầu owner dự án tự ngồi chạy test. Chỉ đóng khi các owner liên quan ký kết quả.

**Đề xuất chờ duyệt:** Pilot giới hạn theo workload/tổ chức đã chọn, quyền ngắn hạn, bật từng phạm vi có kiểm soát; theo dõi outcome nghiệp vụ, effort developer, incident/deny và khả năng phục hồi trên workload đại diện. Không lấy các con số thời gian, lưu lượng, retention, capacity, SLO/RPO/RTO làm gate khi chưa có điều kiện đo và owner duyệt.

## Atomic tasks

Quy ước [S36–S40](../PLAN.md#quy-uoc-s36-s40): `[ ]` pending / `[~]` in progress / `[x]` done; **L** kiểm tập trung; **L+R** có review độc lập; **F** review độc lập rồi checkpoint riêng trên snapshot PASS nếu có quyền.

| ID · Một concern | Đầu ra / kiểm tập trung | Phụ thuộc · Route |
| --- | --- | --- |
| [x] **S39-T01 · Hồ sơ mở pilot** | Done A1 (silver, L+R) — dossier NO-GO, ma trận M3/M4 → claim pilot khớp S38, profile lab-only, blockers B-01..B-12; review R1 PASS; commit+push `c161c47` (worker, scoped 2 paths). | S38 + OD-M5-01/02 · **L+R** |
| [x] **S39-T02 · Diễn tập containment của pilot (PREP ONLY)** | Done A1 (silver, L+R prep) — procedure 240 dòng (E/C/H/B đủ, 28 PREREQ-LIVE), trace S38 T05/T06, không live; review R1 PASS; commit+push `27bd809` (worker, scoped 2 paths). Live giữ route F khi có quyền OD-M5-02. | T01 + quyền rehearsal riêng theo OD-M5-02 · **L+R** |
| [x] **S39-T03 · Thu evidence workflow thực địa (PREP ONLY)** | Done A1 (silver, L+R prep) — kit 325 dòng (phân vai, O/CL, outcome trace F13/F08/F09/F12, audit giảm lộ + R, phản hồi, I, halt H T02, B-map); 24 PREREQ GO, không live; review R1 PASS; commit+push `38b929a` (worker, scoped 2 paths). Live chờ GO OD-M5-02. | T02 + quyết định GO của OD-M5-02 · **L+R** |
| [x] **S39-T04 · Kiểm trải nghiệm developer ngoài nhóm (PREP ONLY)** | Done A1 (silver, L+R prep) — package 297 dòng (brief đóng D, bài tập 1 luật biên A, U trace T06, sandbox + cấm dữ liệu, G, H-DX khớp T02, B-map); 22 PREREQ-DX, không live; review R1 PASS (2 INFO); commit+push `5e8a656` (worker, scoped 2 paths). DX live chờ OD-M5-01. | T01 + OD-M5-01/02 · **L+R** |
| [x] **S39-T05 · Dossier pilot (PREP-LEVEL)** | Done A1 (silver, L+R) — dossier 165 dòng, coverage live = 0 ở 9 chiều, sổ mở (B-01..B-12, M4 MỞ/GAP, F09 partial, X-01, traverse), containment mức thủ tục, handoff D-A..D-E theo OD-M5-03 không quyết thay, verdict NO-GO prep; review R1 PASS; commit+push `6fbb107` (worker, scoped 2 paths). | T02–T04 · **L+R** |
| [x] **S39-T06 · Sửa 2 HIGH deep-review** | Done A1 (silver, L+R) — M4 đóng là tiền đề pilot GO kể cả không claim (T05+D-C), UNKNOWN chưa reconcile chặn mở lại nhất quán 3 file (T02/T03/T05), O-10 bắt buộc B-09; R1 changes_requested (O-10) → R2 PASS; commit+push `9f3a39a` (worker, scoped 4 paths). | Deep-review S39-DR1 · **L+R** |

## Quyết định và blocker

- **OD-M5-01:** Owner chỉ định đối tác, sponsor nghiệp vụ, owner dữ liệu, operator/on-call và developer độc lập; chốt use case, người tham gia, workload và cách giảm lộ/lưu evidence. Chưa có người hoặc tư cách đại diện thì không mở pilot.
- **OD-M5-02:** Owner nghiệp vụ/dữ liệu/vận hành phê duyệt môi trường, quyền và điều kiện dừng/mở lại. Tách quyền rehearsal khỏi quyết định GO pilot; sự cố/quyền mất thì dừng, chỉ mở lại khi người có thẩm quyền chấp thuận.
- **OD-M5-03:** Các owner xác nhận disposition sự cố, kết quả và giới hạn; pilot GO không phải release GO hoặc production GO.
