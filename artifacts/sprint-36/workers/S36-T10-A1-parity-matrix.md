# Parity Matrix — Baseline → Candidate trước M4 (Sprint 36)

**Baseline:** `287d90f` (T01 khóa) · **Candidate:** `a698264` (sau checkpoint T09) · **Attempt:** S36-T10-A1

Quy ước verdict trong matrix:

- **KHỚP (rerun T10)** — lane đã chạy lại trên candidate `a698264` trong T10, kết quả khớp baseline/evidence neo.
- **KHỚP-CŨ** — không rerun trong T10; chỉ dựa vào evidence của task nguồn trên cây tương đương đã chứng minh (diff rỗng về phạm vi liên quan). Không đọc thành PASS của T10.
- **ĐỎ PRE-EXISTING** — đỏ y hệt chữ ký đã ghi trước S36/thời điểm task nguồn; parity về chữ ký, **không phải PASS**.
- **BLOCKED / NOT-RUN** — chưa chạy trong T10 vì ngoài scope, thiếu env, hoặc opt-in theo claim chưa chọn; không tính PASS.
- **LỆCH-CÓ-LÝ-DO** — khác baseline có chủ đích (tách hàm, gộp vector, thêm selector/support) kèm lý do và nguồn quyết định.

## 1. Phạm vi thay đổi tổng (diff `287d90f..HEAD`)

| Tập | File đổi | Nội dung |
|---|---|---|
| `src/` | đúng 4 hotspot | `migration_plan.py` (T02), `link_routes.py` (T03), `provider.py` (T04), `actions/engine.py` (T05). Không file `src/` nào khác đổi. |
| `tests/` | 14 file (3 mới + 1 JSON mới + 10 sửa) | T06 selector/runner/conftest, T07 hai merge, T08 hai support module chung + wrapper. File oracle của 4 hotspot (`test_query`, `test_invoke`, `test_transaction`, `test_link_active_lifecycle`, `test_schema_migration`) **không đổi một dòng assert nào** (không xuất hiện trong diff). |
| `.github/workflows/` | 2 file mới | T09 `regression.yml` + `proof.yml`. Diff `3704bf9..HEAD` chỉ gồm đúng các file T09 + artifacts đi kèm — workflow, `src/`, selector không đổi sau khi T09 đo. |
| `conformance/`, `examples/` | 0 | Không đổi. |

## 2. Độ phức tạp CC — `radon cc -s -j` 4 file (cùng lệnh T01, Radon 6.0.1, Python 3.13.17)

Đo lại trên candidate trong T10. Class-summary entries tách riêng theo quy ước T01, không tính vào gate per-function.

| Hotspot (qualified name) | CC baseline (T01) | CC candidate (T10 đo) | Helper/closure mới tối đa | Max per-function trong file | Verdict |
|---|---:|---:|---:|---:|---|
| `resource_plans` (`migration_plan.py`) | 65 | **3** | 12 (`_collect_declared`, `_link_pairs`) | 65 → **12** | LỆCH-CÓ-LÝ-DO (tách pha T02, in-file) |
| `SQLiteLinkRouteAdapter.execute_route` (`link_routes.py`) | 62 (+ closure `progress` 5) | **6** (closure thay bằng `_RouteRun.progress` 5) | 11 (`_validate_node_values`, `_validate_edge_references`); `_statement` 17 giữ nguyên CC như baseline | 62 → **17** (giữ nguyên `_statement`) | LỆCH-CÓ-LÝ-DO (tách pha T03, in-file) |
| `SQLiteProvider.fetch` (`provider.py`) | 47 | **4** | 24 (`_authorize_read`) | 47 → **24** | LỆCH-CÓ-LÝ-DO (tách pha T04, in-file; +49 dòng đã waive OD-S36-03) |
| `invoke` (`actions/engine.py`) | 42 (closures `_finish` 2, `_denied` 1) | **13** (closures `_finish` 2, `_denied` 1 giữ nguyên) | 12 (`invoke::_awaiting`) | 42 → **20** (`HandlerCtx.call` 20 có từ trước, không đổi) | LỆCH-CÓ-LÝ-DO (tách pha T05, in-file; +26 dòng đã waive OD-S36-04) |

Đối chiếu sketch chưa duyệt OD-S36-01 (entry ≤35/35/30/30, helper mới ≤25, max-per-file không tăng): cả bốn entry và mọi helper mới đều đạt hướng sketch, max-per-file không tăng. **OD-S36-01 vẫn mở** — matrix ghi "đạt sketch đề xuất", không chốt gate thay chủ.

Danh sách helper candidate đầy đủ (qualified name → CC) nằm trong `S36-T10-A1-evidence.json` mục `radon_candidate`.

## 3. Case IDs và selector

| Lane | Baseline T01 (`287d90f`) | Candidate (`a698264`, T10 đo) | Verdict |
|---|---:|---:|---|
| fast | 14 | 14 | KHỚP (rerun T10) |
| scoped | 87 | 235 | LỆCH-CÓ-LÝ-DO (xem arithmetic dưới) |
| import-boundary | 11 | 11 | KHỚP (rerun T10) |
| conformance-subset | 1 | 1 | KHỚP (rerun T10) |
| **default composite** | **113** | **261** | **KHỚP-CÓ-MAPPING** |

- **Subset check (T10 chạy thật):** collect toàn bộ default candidate = 261 ID; toàn bộ **113/113 baseline node ID còn nguyên** trong candidate, thiếu 0. Extra so baseline = 148.
- **Arithmetic 113 → 261:** 113 baseline + 149 caller expansion của T06 (representation/additive 13, traversal/query/function_read 34, query_pages/aggregate/domain_read/typed_active/exact 71, host_invoke/waiting 31) − 1 merge scoped của T07 = 261. `run_tiers.py --check` trên candidate exit 0, mọi lane khớp `expected_collected`/`expected_by_class` (fast 14, scoped 235, import-boundary 11, conformance-subset 1, proof-cutover 1, proof-durable-library 9, proof-durable-procurement 12).
- **Merge 1 (T07, subsumed-delete):** `test_link_traversal::test_target_set_is_consistent_and_independent_observer_sees_no_side_effects` → retained `test_route_fans_out_and_deduplicates_fan_in_targets_in_one_read` (không sửa retained). Đây là vector thuộc caller expansion T03, không thuộc 113 baseline — nên baseline subset không mất ID nào.
- **Merge 2 (T07, union-merge):** `test_host_record::test_invoke_only_principal_cannot_read_record` → retained `test_revoked_record_permission_leaks_no_result` (nhận thêm assert `ledger_rows` của former). File exploratory, **không nằm trong lane default** (8 → 7 ngoài selector) — default không đổi vì merge này.
- **T08:** không thêm/xóa node nào; chỉ gộp cơ học test-support (hai module chung mới). `--check` T10 xác nhận count mọi lane không đổi.

## 4. Hành vi / state / oracle theo hotspot

| Hotspot | Baseline oracle | Candidate rerun trong T10 | Verdict |
|---|---|---|---|
| Migration (T02) | `test_schema_migration` 11 node + representation/additive; trước/sau tại T02: 24 passed cả hai phía; cutover 1 passed trước/sau | `proof-cutover`: **1 passed** trên `a698264` (91.30s); 11 node schema nằm trong default xanh | KHỚP (rerun T10) |
| Link route (T03) | `test_link_active_lifecycle` 34 node trước/sau tại T03 (34/34) + caller trực tiếp 34 | `test_installed_traversal_authority`: **4 passed** (139.37s); 34 node lifecycle trong default xanh. Lane `_results` **không rerun T10** (T08: 4 passed trên cây tests tương đương) | KHỚP cho phần rerun; `_results` = KHỚP-CŨ |
| Provider fetch (T04) | Harness T04: 57 case SQL/bind/page/count/cursor/exception identical; `test_query` 13 trước/sau | Harness T04 rerun T10: **57/57 identical** (candidate sha256 `5750ec8a…304aa` không đổi; JSON chỉ đổi `head_rev`/`generated_at`); `test_query` trong default xanh | KHỚP (rerun T10) |
| Action invoke (T05) | Harness T05: 22 scenario identical gồm DB rows ledger/outbox; selector 60 node trước/sau | Harness T05 rerun T10: **22/22 identical**, JSON output không đổi một trường nào; 60 node (transaction/invoke/host_invoke/waiting) nằm trong default xanh | KHỚP (rerun T10) |
| Default composite | 113 passed tại baseline (141.85s, selector T01) | **261 passed, 0 skipped, exit 0** trên `a698264` (fast 1.74s + scoped 172.13s + import 2.57s + conformance 6.61s) | KHỚP (rerun T10) |

Ghi chú state/oracle: harness T04/T05 so trạng thái vật lý (rows bảng business + `request_ledger` + `outbox`, số lần handler chạy) chứ không chỉ return value; cutover/traversal-authority là proof cross-process với observer độc lập. Các file test oracle của bốn hotspot không bị sửa trong khoảng baseline→candidate (mục 1), nên oracle trước/sau là cùng một văn bản.

## 5. Selector / CI gates

| Cổng | Baseline T01 | Candidate (T10 đo lại + evidence T09) | Verdict |
|---|---|---|---|
| Tier selector `--check` | (chưa có; selector 113 tĩnh trong record/JSON T01) | exit 0, mọi lane đúng kỳ vọng | KHỚP (rerun T10) |
| Default lane (run_tiers) | 113 passed (pytest trực tiếp) | 261 passed qua runner fail-closed | KHỚP (rerun T10) |
| Fault evidence từng cổng (skip, rỗng lane, lệch count, config hỏng, từng lane đỏ) | — | T09 harness 01–11: mọi cổng đỏ đúng lý do, cây khôi phục nguyên trạng; thư mục evidence đã vào checkpoint `a698264` | KHỚP-CŨ (T09 đo trên cây src/tests/workflow y hệt candidate — diff `3704bf9..HEAD` mục 1) |
| Ruff check (CI scope) | 8 lỗi trong scope T01 khác scope (xem lệch L5) | exit 1 — **8 errors, tất cả `durable_store.py`** (I001 :10, SIM105 :98/:137, E501 :118/:437/:496/:528/:529) | ĐỎ PRE-EXISTING, chữ ký y hệt T09 section 12 |
| Ruff format (CI scope) | 2 file trong scope T01 | exit 1 — **3 files** (`durable_store.py`, `exact_read.py`, `storage.py`) | ĐỎ PRE-EXISTING, chữ ký y hệt T09 |
| Pyright strict (CI scope) | 4 lỗi, tất cả `engine.py` (gồm `ResourceSpec` unused) | exit 1 — **3 errors** `reportPrivateUsage` tại `engine.py:111` (`_SEAL`/`_Registration`/`_Stale`); lỗi `ResourceSpec` đã hết do T05 gỡ import | ĐỎ PRE-EXISTING (3/4 lỗi baseline còn nguyên; 1 lỗi biến mất là cải thiện thật của T05) |
| Workflow thật trên GitHub Actions | chưa có | **Chưa có lần chạy thật** (không push/PR trong scope; chạy local đúng lệnh workflow trên Windows). Runner `ubuntu-latest`, duyệt SHA action, required check = OD-S36-02 chờ chủ | BLOCKED (chưa chứng minh trên CI thật) |

## 6. Proof lanes không xanh / không chạy — báo riêng, không tính PASS

| Lane | Trạng thái T10 | Chữ ký / lý do |
|---|---|---|
| `proof-installed-durable-library` | **Rerun T10: 8 passed / 1 failed** (`test_cross_domain_locators_refused`, `ModuleNotFoundError: codology.actions.audit` trong staged runner) — exit 1 | ĐỎ PRE-EXISTING: chữ ký y hệt tại base `542b3d1` (T06) và trên worktree HEAD gốc (T08). Nguyên nhân đã neo: wheel pin `26f3477…` không chứa `actions/audit.py` trong khi staged ports hiện tại import nó. Parity về chữ ký đỏ; lane không PASS. |
| `proof-queue-read-matrix` | **Không rerun T10** | ĐỎ PRE-EXISTING tại base T06: `continuation_live` FAIL cả 4 tổ hợp, 2/2 lần chạy (`CodologyError: the request cannot be served now`); report PASS gần nhất `b3a5d740…` từ 2026-12-06, trước S36. `src/` không đổi sau base đó nên evidence còn hiệu lực, nhưng là đỏ chưa điều tra trong S36 — cần task riêng, không phải verdict của T10. |
| `proof-durable-process` (script) | Không rerun T10; T06 cũng không chọn smoke lane này | BLOCKED / NOT-RUN: chưa có evidence xanh trên candidate S36. |
| `proof-installed-durable-procurement` (12) | Không rerun T10 (T08 chỉ phủ ruff/pyright scoped) | BLOCKED / NOT-RUN: chưa có evidence xanh trên candidate S36. |
| Installed traversal `_results` (4) | Không rerun T10; T08 chạy 4 passed trên cây tests/support tương đương final | KHỚP-CŨ theo T08; không claim PASS-T10. |
| Book/loan/traversal candidate-inputs provision | Không rerun T10 | ĐỎ PRE-EXISTING tại HEAD gốc theo T08: lỗi y hệt trước/sau refactor (vd book 24 errors `reviewed book application bytes changed: conformance/fieldmap.py`; drift pin đo được 7/7/6 file). Sửa pin = ngoài non-goal. |
| Pending family (`test_pending_restart_pins`) | **Rerun T10: 2 passed** (73.76s) | KHỚP (rerun T10) — đại diện họ durable/pending sau T08. |
| Full installed proof suite | Không chạy | BLOCKED theo claim: T10 chỉ rerun đại diện từng họ như assignment; không mở full proof. |
| D5 PostgreSQL `link_routes` (experimental) | Không chạy | BLOCKED / ngoài S36 (roadmap hậu M3 ghi rõ "D5 experimental, ngoài S36"); thiếu env PostgreSQL. |
| External/live (host business live, conformance PostgreSQL, receiver) | Không chạy | BLOCKED: thiếu env/DSN/secret theo thiết kế secret-free; skip không tính PASS. |
| `test_typed_object.py` (21 node) | Không rerun T10; không thuộc default | ĐỎ PRE-EXISTING tại T04 cả before/after: fixture DDL trùng cột `po_settlement_minor` nổ trước khi provider được gọi; ngoài scope sửa của S36 hop. |

## 7. Mọi độ lệch baseline → candidate và lý do

- **L1 — CC entry sụt mạnh, helper mới xuất hiện:** có chủ đích, là nội dung T02–T05. Liệt kê đầy đủ ở mục 2 và evidence JSON; không chuyển khối sang file khác (tách in-file trong chính file hotspot).
- **L2 — File hotspot dài thêm:** `migration_plan.py` 376 → 479, `link_routes.py` 512 → 564, `provider.py` 995 → 1044 (+49, OD-S36-03 waive), `engine.py` 808 → 834 (+26, OD-S36-04 waive). Lý do chung: assignment cấm chuyển khối sang file khác nên overhead signature/docstring/blank của helper nằm lại file đích; cả bốn đều dưới hard cap 1500.
- **L3 — Selector 113 → 261:** +149 caller expansion (T06, có `former` mapping trong `test_tiers.json`) − 1 merge scoped (T07). Không vector baseline nào bị mất (subset check T10: 0/113 thiếu).
- **L4 — Digest `code-stats` 596 files / 190,058 code lines → 600 / 189,855:** +4 file (`candidate_provision_support.py`, `installed_traversal_support.py`, `run_tiers.py`, `test_tiers.json`), 0 file xóa. `src/codology` cùng 150 file, +190 code lines thuần từ bốn đợt tách in-file; `tests` −393 code lines nhờ T08 gộp provision trùng; `conformance`/`examples` không đổi.
- **L5 — Bộ lỗi Ruff/Pyright khác số với T01 (8+2+4):** hai lần đo khác scope — T01 đo "4 hotspot + 10 lane files", cổng CI của T09 đo scope sketch "`src/codology/adapters/sqlite` + `src/codology/actions` + 2 test". Trong cùng CI scope, chữ ký T09 (tại `3704bf9`) và T10 (tại `a698264`) **y hệt nhau**; khác biệt so T01 gồm: lỗi `ResourceSpec` ở `engine.py` đã sửa thật trong T05, và 8 lỗi Ruff-check hiện tập trung ở `durable_store.py` (file không thuộc hotspot nào của S36).
- **L6 — Proof durable-library đỏ:** pre-existing, chữ ký không đổi qua T06 → T08 → T10 (mục 6). Không phải hồi quy của bất kỳ đợt tách nào trong S36 (src của bốn đợt đã đóng băng từ checkpoint riêng của chúng).
- **L7 — T04 parity JSON trong artifacts được harness ghi lại khi rerun T10:** chỉ đổi `head_rev` (`9265066` → `a698264`) và `generated_at`; `candidate_sha256` và toàn bộ kết quả so sánh giữ nguyên. JSON của T05 không đổi trường nào.

## 8. Kết luận parity

- **Khớp có bằng chứng rerun trên candidate (T10):** CC bốn hotspot, case-ID subset 113/113 trong default 261 xanh, harness state/oracle T04 (57/57) và T05 (22/22), proof-cutover (migration), installed traversal authority (link), pending pins (họ T08), CI gates chữ ký y hệt T09.
- **Đỏ pre-existing giữ nguyên chữ ký, không tính PASS:** cổng Ruff/Pyright của CI (chờ OD-S36-02 disposition), `proof-installed-durable-library` 1/9, và các lane mục 6.
- **Chưa chứng minh trên candidate này:** full installed proof, durable-process, durable-procurement, queue-read-matrix hiện trạng (chỉ có evidence đỏ tại base T06), D5 PostgreSQL, external/live, lần chạy GitHub Actions thật. Các lane này đi vào M4 như **BLOCKED/chưa claim**, không phải PASS.
- OD-S36-01 (ngưỡng CC) và OD-S36-02 (CI runner/required-check/disposition lỗi strict) **vẫn mở**; T10 đối chiếu theo sketch/điều kiện đã duyệt từng phần, không tự chốt thay chủ.
