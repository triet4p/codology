# Sprint 36 — Restructure không đổi hành vi

## Mục tiêu

Giảm chi phí bảo trì đường chạy SQLite/Action và hồi quy của chúng trước khi nối host/app/AI thật ở M4.

**Trạng thái:** Sprint tiếp theo; mọi task pending. **Phụ thuộc:** [M2/M3 đã đóng](../PLAN.md#milestones-tiep-theo) theo OPEN-12; không mở lại verdict lịch sử hoặc mở scope [S35-T11](sprint-35.md). [Khảo sát và phác thảo CI](../../artifacts/sprint-36/handoffs/post-m3-roadmap.md) ghi baseline tĩnh, không phải evidence PASS.

## Nghiệm thu

### Yêu cầu đã giao

- Không đổi API/import/error, host authority, exact pins, dữ liệu/schema, semantics count/page/cursor, tenant/revoke, hay atomicity của business/ledger/audit/intent. So trước/sau cùng vectors đã khóa với fixture/layout/seed/oracle độc lập giống nhau, gồm dương/âm và no-mutation; nếu candidate đổi thì chạy lại đúng proof chịu tác động. Không nâng hai surface traversal và queue thành một request, không dùng proof mới để sửa disposition OPEN-12.
- Mỗi invariant có home rõ ràng: **unit nhanh** chạy logic thuần không DB/process/cài wheel; **regression scoped** kiểm cổng và caller thật với SQLite do test sở hữu; **proof runner** giữ ca installed/cross-process/upgrade/restore/candidate identity với oracle và báo cáo riêng. Chỉ gộp/xóa assertion khi cùng invariant, phase, oracle và profile đã có test giữ; không cắt ca mà gate khác mới phát hiện. Expected không suy từ sản phẩm; không gộp observer vào fixture logic đang kiểm.
- Workflow regression thực thi từ checkout sạch với Python 3.13, `uv` và lockfile, không cần secret/dịch vụ ngoài: pytest theo tập unit và hồi quy có chọn, Ruff lint/format (100 cột, import sorting theo cấu hình), Pyright strict theo scope tường minh, import-boundary hiện có và SQLite conformance subset. Case bị skip/BLOCKED không được tính PASS lane bắt buộc. Proof runner cài candidate chạy riêng theo claim, không mặc định chạy tất cả trên mỗi PR. Hướng dẫn lệnh và taxonomy ở `docs/dev/testing.md` phải khớp workflow trước khi đóng.

### Mục tiêu đề xuất — chưa được duyệt (OD-S36-01/02)

| Hotspot (`src/codology/…`) | Radon baseline (CC) | Mục tiêu của hàm vào |
| --- | ---: | ---: |
| `adapters/sqlite/migration_plan.py::resource_plans` | 65 | ≤35 |
| `adapters/sqlite/link_routes.py::SQLiteLinkRouteAdapter.execute_route` | 62 | ≤35 |
| `adapters/sqlite/provider.py::SQLiteProvider.fetch` | 47 | ≤30 |
| `actions/engine.py::invoke` | 42 | ≤30 |

**Cách đo:** T01 khóa base và ghi `radon cc -s -j` (Radon 6.0.1, Python 3.13) cho bốn file rồi lặp đúng lệnh trên candidate; đối chiếu theo qualified name và liệt kê mọi hàm/helper mới hoặc bị tách, gồm hàm lồng. Đề xuất helper/frontier mới ≤25 CC và max CC trong mỗi file không tăng so với base; không đạt chỉ bằng chuyển một khối lớn sang file khác, tắt validation hoặc đổi semantics. `code-stats` 1.0.0 dùng lại cùng scope/flags để theo dõi kích thước và clone, không dùng estimate thay AST. Không đặt gate số test, coverage hay thời lượng CI. Phần M4-adjacent `host/invoke.py`, `actions/resume.py`, `host/read/function_call.py` và PostgreSQL route là backlog cho đến khi có lý do theo workload, không phải scope cleanup toàn repo.

## Atomic tasks

Quy ước [S36–S40](../PLAN.md#quy-uoc-s36-s40): `[ ]` pending / `[~]` in progress / `[x]` done; **L** kiểm tập trung; **L+R** có review độc lập; **F** review độc lập rồi checkpoint riêng trên snapshot PASS nếu có quyền.

| ID · Một concern | Đầu ra / kiểm tập trung | Phụ thuộc · Route |
| --- | --- | --- |
| [x] **S36-T01 · Khóa baseline regression** | Done A1 (silver, L+R) — baseline HEAD 287d90f, CC 65/62/47/42, pytest 113 passed; record `artifacts/sprint-36/workers/S36-T01-A1.md` + JSON; review `artifacts/sprint-36/reviews/S36-T01-C1-R1.md` PASS R1. OD-S36-01/02 vẫn đề xuất. | OPEN-12 · **L+R** |
| [x] **S36-T02 · Tách lập kế hoạch migration SQLite** | Done A1 (silver, Full) — `resource_plans` 65→3, helper max 12; record + evidence; review `artifacts/sprint-36/reviews/S36-T02-C1-R1.md` PASS R1; checkpoint `2b67923` (`artifacts/sprint-36/checkpoints/S36-T02-C1.md`), no push. | T01 · **F** |
| [x] **S36-T03 · Tách thực thi Link route SQLite** | Done A1 (silver, Full) — `execute_route` 62→6, helper max 11; record + evidence; review `artifacts/sprint-36/reviews/S36-T03-C1-R1.md` PASS R1; checkpoint `9265066` (`artifacts/sprint-36/checkpoints/S36-T03-C1.md`), no push. | T01 · **F** |
| [x] **S36-T04 · Tách đọc SQLite provider** | Done A1 (gold, Full) — `fetch` 47→4, helper max 24 (+49 dòng, OD-S36-03 waive); record + evidence + parity harness 57/57 bền; review C1-R1 changes_requested (LOW-1) → C1-R2 PASS; checkpoint `20af074` (`artifacts/sprint-36/checkpoints/S36-T04-C1.md`), no push. | T01 · **F** |
| [x] **S36-T05 · Tách orchestration Action invoke** | Done A2 (silver, Full; A1 gold superseded) — `invoke` 42→13, helper max 12 (+26 dòng, OD-S36-04 waive); record + evidence + parity harness bền 22/22; review C1-R1 changes_requested (MEDIUM-1 + LOW-2) → C1-R2 PASS; checkpoint `542b3d1` (`artifacts/sprint-36/checkpoints/S36-T05-C1.md`), no push. | T01 · **F** |
| [x] **S36-T06 · Tách lựa chọn theo tầng test** | Done A1 (silver, L+R) — selector `test_tiers.json` + runner fail-closed, default 262 passed; record + mapping; review C1-R1 changes_requested (2 LOW văn bản) → C1-R2 PASS; light commit stack `9b59862→6a948fa→7d63379→b299479` (không push). Proof đỏ = pre-existing. | T01 · **L+R** |
| [~] **S36-T07 · Gộp kiểm tra hồi quy trùng** | Attempt S36-T07-A1 (silver-task, L+R, no commit) — gộp 2 vector trùng thật (link-traversal subsumed, host-record union), default 261 xanh + demo fail; record [`workers/S36-T07-A1.md`](../../artifacts/sprint-36/workers/S36-T07-A1.md) + [case matrix](../../artifacts/sprint-36/workers/S36-T07-A1-case-matrix.md). | T01 + T06 · **L+R** |
| [ ] **S36-T08 · Gộp phần provision candidate trùng** | Dùng chung orchestration cơ học của Book/Loan/traversal khi tương đương; giữ riêng trust manifests, app/graph/fixture pins và independent oracles; rerun đúng lane installed đại diện sau thay đổi. | T06 · **F** |
| [ ] **S36-T09 · Bật workflow regression** | Workflow chạy noninteractive từ lockfile: scoped unit/regression, Ruff lint/format, strict Pyright, import-boundary và SQLite conformance subset; chứng minh các cổng fail thật, không `continue-on-error`/skip xanh. | T02–T08 + OD-S36-02 · **F** |
| [ ] **S36-T10 · Đối chiếu parity trước M4** | So baseline/candidate cùng case IDs (hoặc mapping cũ→giữ), CC theo điều kiện đã duyệt, state/oracle và proof trên candidate cho các lane bị đổi; CI có evidence trên snapshot cuối. Báo riêng lane ngoài scope hoặc `BLOCKED`, không tính PASS. | T02–T09 · **L+R** |

## Quyết định và blocker

- **OD-S36-01:** Owner duyệt bốn hotspot, cách đo, ngưỡng CC và vectors parity trước sửa. Nếu thấy số baseline khác, chốt lại phạm vi theo evidence; không đổi tiêu chí đã duyệt khi không có old → new và lý do.
- **OD-S36-02:** Owner duyệt selector CI/runner OS và cơ chế bật required check trên nhánh bảo vệ nếu có quyền, cộng disposition lỗi strict có sẵn (xác minh theo scope; không mặc định số lịch sử vẫn đúng). Không cài gate toàn repo, PostgreSQL hoặc AI credential trên workflow PR này.
- **OD-S36-03 (2026-12-11, T04 LOW-1):** Owner waive file-budget cho T04 — giữ split trong `provider.py` (+49 dòng, 995→1044, dưới cap 1500). Old: "grandfathered must not grow" chặn PASS; new: waive một lần cho T04 vì in-file split là ràng buộc assignment, hành vi/CC/regression đã verify. Round 2 chỉ bổ sung parity harness lưu bền (57/57), không đổi source semantics; review C1-R2 rồi checkpoint bronze.
- **OD-S36-04 (2026-12-11, T05 LOW-2):** Owner waive file-budget cho T05 — giữ split trong `engine.py` (+26 dòng, 808→834, dưới cap 1500; R2 fix MEDIUM-1 thêm 1 dòng so với +25 lúc R1), tiền lệ OD-S36-03. Old: "must not grow" chặn PASS; new: waive một lần cho T05. Ghi nhận: form auto-submit theo default khi hết timeout (không phải quyết tay). Round 2 xét MEDIUM-1 + parity mới; C1-R2 PASS.
