# Sprint 38 — Nghiệm thu E2E tự động trên candidate tích hợp (M4)

## Mục tiêu

Chứng minh hành trình tích hợp M4 trên candidate cài sạch bằng một runner không tương tác có oracle độc lập.

**Trạng thái:** [S37](sprint-37.md) HOÀN TẤT (7/7) — **S38 HOÀN TẤT (9/9: a4286a8 → be33617 → 03e95ca → 3fe1759 → 128f039 → 8ab8392 → 20f1ec3 → 0e4315a → f46256a, đã push).** M4 MỞ — chờ owner duyệt riêng theo OD-M4-05 (dossier T07 + gap T08 + evidence T09); không mở pilot. **Phụ thuộc:** Profile, ứng dụng, host và quyền thật đã chọn ở S37; regression nền [S36](sprint-36.md); quy tắc exact candidate của [S35](sprint-35.md) áp dụng theo claim, không kế thừa PASS giữa artifact khác nhau.

## Nghiệm thu

**Yêu cầu theo roadmap:** Runner tự provision/thu hồi identity, tenant, fixture và tài nguyên đã duyệt, không nhập secret hay thao tác tay để chạy test. Dùng candidate exact cài non-editable ngoài checkout; pin wheel, closure, app/automation/AI config, graph/map, schema, runtime và expected fixture từ trust input riêng. Thực thi discovery → governed read/resolve/traverse và Function → validate/invoke → approval hoặc deny → replay/reconcile; dùng durable locator và fresh session sau restart, không dùng lại handle hết hạn. Kiểm cross-tenant, live revoke, lỗi/restart và upgrade. App, automation và AI runtime chạy thật; thiếu prerequisite báo `BLOCKED`, không dùng mock/transcript. Observer độc lập đối chiếu state/revision, ledger/audit và intent/receipt chỉ khi claim đúng tầng. Không log credential, locator thô hoặc payload nhạy cảm. Chỉ phê duyệt M4 khi mọi vector bắt buộc có verdict đúng profile, review đúng snapshot và owner sign-off.

**Đề xuất chờ duyệt:** Tái dùng admission/observer [cài sạch](../dev/clean-install.md) và cùng harness chạy ca hợp lệ, từ chối, restart/lỗi và upgrade theo profile S37. Ưu tiên một lineage upgrade với additive/default-only nếu phù hợp; không claim reverse migration, receiver delivery, AI quality benchmark, pilot hay production. Không đặt gate số.

## Atomic tasks

Quy ước [S36–S40](../PLAN.md#quy-uoc-s36-s40): `[ ]` pending / `[~]` in progress / `[x]` done; **L** kiểm tập trung; **L+R** có review độc lập; **F** review độc lập rồi checkpoint riêng trên snapshot PASS nếu có quyền.

| ID · Một concern | Đầu ra / kiểm tập trung | Phụ thuộc · Route |
| --- | --- | --- |
| [x] **S38-T01 · Admission candidate** | Done A1 (silver, Full) — manifest admission PASS, 12/12 + test 10/10 + regression 20/20 rerun độc lập; root wheel tái hiện 2 build offline; review R1 PASS vòng 1; checkpoint `a4286a8` (`artifacts/sprint-38/checkpoints/S38-T01-C1.md`), no push. | S37 + OD-M4-04 · **F** |
| [x] **S38-T02 · Runner không tương tác** | Done A1 (silver, Full) — exit 0/1/2 + BLOCKED thiếu-omp có JSON, teardown sạch, giảm lộ; review R1 changes_requested (missing-omp crash + 2 LOW) → R2 PASS; checkpoint `be33617` (`artifacts/sprint-38/checkpoints/S38-T02-C1.md`), no push. **S38 TẠM DỪNG sau T02 theo lệnh chủ.** | T01 + OD-M4-03 · **F** |
| [x] **S38-T03 · Hành trình dương qua các consumer** | Done A1 (silver, L+R) — 46 PASS + 1 NOT_CHECKED, 3 consumer thật cùng semantics pending/COMMITTED (pin `2.0.0`), approver riêng; review R1 PASS vòng 1; commit `03e95ca` (worker, scoped 9 paths), no push. | T02 · **L+R** |
| [x] **S38-T04 · Từ chối qua host** | Done A1 (silver, L+R) — 26 PASS (16 deny) + 1 NOT_CHECKED, cross-tenant 2 chiều + revoke-giữa-bước + replay-sau-revoke deny không mutation; review R1 PASS vòng 1; commit `3fe1759` (worker, scoped 9 paths), no push. | T02 · **L+R** |
| [x] **S38-T05 · Tiếp tục qua restart/lỗi** | Done A1 (silver, L+R) — 21 PASS (11 resume) + 1 NOT_CHECKED, fresh-session resolve + reauthorize, mất receipt → reconcile COMMITTED không double-commit, lỗi-giữa-invoke rollback sạch; R1 changes_requested (begin-delta vô nghĩa) → R2 PASS; commit+push `128f039` (worker, scoped 9 paths). | T02–T04 · **L+R** |
| [x] **S38-T06 · Upgrade trên candidate tích hợp** | Done A1 (silver, L+R) — 23 PASS + 1 NOT_CHECKED, additive qua migration thật giữ pin `2.0.0` + commit đúng 1 lần, breaking denied tại preflight, default không restore; review R1 PASS vòng 1; commit+push `8ab8392` (worker, scoped 9 paths). | T02 + OD-M4-04 · **L+R** |
| [x] **S38-T07 · Dossier M4** | Done A1 (silver, L+R) — trace F13/F08/F09(partial)/F12 tới candidate/vector/review/commit; đếm 16 report khớp độc lập; residual R1–R7 khai đủ; verdict M4 MỞ (X-01, traverse, F09 audit, sign-off), không mở pilot; review R1 PASS; commit+push `20f1ec3` (worker, scoped 2 paths). | T03–T06 · **L+R** |
| [x] **S38-T08 · Ghi gap OD-M4-04 vào dossier (F1)** | Done A1 (silver, L) — dossier §6: OD-M4-04 chỉ truy được cho bump launcher S37-T02-R2; scope S38 ghi GAP chưa duyệt, bỏ chữ "đã khóa"; M4 vẫn MỞ; commit+push `0e4315a` (worker, scoped 2 paths). | Deep-review D2 + advisor S38-ADV1 · **L** |
| [x] **S38-T09 · Evidence bổ sung F2** | Done A1 (silver, L+R) — wheel pin cài ngoài checkout thật + A tạo pending/thoát → B mở lại replay cùng execution đúng 1 commit; rerun độc lập khớp; review R1 PASS; commit+push `f46256a` (worker, scoped 10 paths). | Deep-review D3 + advisor S38-ADV1 · **L+R** |

## Quyết định và blocker

- **OD-M4-04:** Owner khóa profile nghiệm thu, candidate/pair, vector upgrade/durability và các observable bắt buộc; AI credentials và tài nguyên theo OD-M4-03. Candidate, app, policy, graph hoặc layout đổi thì chạy bù đúng ô chịu tác động.
- **OD-M4-05:** Owner quyết M4 riêng sau dossier; không dùng PASS lab M2/M3 thay evidence tích hợp hay ghép PASS giữa hai profile.
