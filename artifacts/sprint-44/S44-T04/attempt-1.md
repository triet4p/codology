# Task Result: S44-T04 — Chốt stale decision trong order (attempt 1)

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T04 — đơn commit luôn phản ánh giá trị tại thời điểm guard (P0-DR1 finding 1, MAJOR, owner chọn fix). Review độc lập R-S44-T04 round 1 + checkpoint operator sau PASS. Không hỏi role.
**Attempt:** 1 (A1)
**Dispatch:** `D-S44-T04-A1`; parent `ROOT`; task_key `S44|T04|Stale|1`
**Agent:** `S44T04Stale`; role: worker; route F theo assignment

## Kết quả tổng

`ready_for_review` cho **R-S44-T04 round 1**. Không commit/push (checkpoint operator riêng sau PASS theo assignment). Không đổi semantics success/replay trên file ổn định; không hạ guard; không chạm `src/`, binding hay action.

## Bước 1 — Cửa sổ stale (phân tích trước khi sửa)

Đường order cũ trong `place_order` (base `fad1424`, `runtime.py:183-195` bản cũ):

1. `decide_database()` đọc inventory qua reader principal và tính `quantity`/`reason` bằng Function tại thời điểm quyết định (T0).
2. `create_order_context()` + `read_ref()` đọc lại product/warehouse/supplier ở T1 và mint `VersionedRef` mới.
3. `quantity`/`reason` và hai link id vẫn là của T0.

Cửa sổ T0→T1 không được bảo vệ bởi engine guard vì guard chỉ so với ref đã mint ở T1:

- Giá trị đổi **có bump `version`**: ref ở T1 mang version mới nên resolve/guard đều pass, trong khi `quantity`/`reason`/link vẫn của T0 → commit quyết định cũ trên snapshot mới (mixed). Bump không giúp gì vì snapshot được đọc *sau* bump.
- Giá trị đổi **không bump `version`** (cột `version` là INTEGER tường minh trong DDL seed, không tự tăng): ref T1 vẫn khớp version, resolve đọc giá trị mới, guard pin giá trị mới — kết quả vẫn mixed.
- **Link đổi** (`warehouse_id`/`supplier_id` trên product): warehouse ref của T0 vẫn là một hàng hợp lệ ở T1 nên guard pass; đơn ghi link cũ trong khi product đã chuyển nơi/kênh.
- Ngược lại, thay đổi **sau khi ref được mint (T1→commit)** với version bump bị engine từ chối (resolve so `instance_version`, commit-time guard `StalePlan` trên cùng transaction) — phần này vốn đã kín và không phải finding.

Probe baseline (trước fix, `logs/probe-baseline.log`) xác nhận cả bốn trường hợp mixed đều COMMITTED với quantity cũ 7 / warehouse cũ, kể cả scenario bump version và không bump.

## Bước 2 — Fix (chỉ `examples/replenishment/runtime.py`)

Thay vì từ chối khi input lệch, fix **tính lại từ chính guarded snapshot** (nhánh khuyến nghị của assignment):

- `OrderContext.read_row()` (`runtime.py:82`): đọc hàng dưới grant của order context và giữ nguyên `QueryRow` (kèm `values`); `read_ref()` cũ được định nghĩa lại qua `read_row()` nên API cũ không đổi.
- `_guarded_snapshot()` (`runtime.py:183`): đọc **một lần duy nhất** product row của product được quyết định chọn, lấy `warehouse_id`/`supplier_id` từ chính hàng đó rồi đọc warehouse/supplier row, dựng `ProductReport` từ các giá trị guard-time, đồng thời trả refs được issue từ **đúng các hàng đó** (`row.as_ref()`) — không có lần đọc thứ hai cho ref để lệch khỏi giá trị đã tính.
- `place_order()` (`runtime.py:238`): quyết định đọc chỉ còn vai trò **chọn product** (first positive như cũ). Quantity/reason được tính lại bằng `decide_inventory()` — tức qua cổng Function đã khai báo, không nhân đôi rule `max(0, target_stock - on_hand)` trong runtime — trên `ProductReport` guard-time; invoke dùng refs từ cùng snapshot. `OrderReport.quantity`/`product_id` báo theo giá trị guard-time đã commit.

Hệ quả theo trường hợp: stock/link đổi giữa decide và guarded read → đơn theo giá trị guard-time; quantity guard-time = 0 → Action từ chối `REJECTED: quantity_must_be_positive`, không có purchase-order row, không có ledger row (phân biệt rõ, không lẫn `DENIED`/`UNKNOWN`); thay đổi bump-version sau guarded read → engine từ chối `StalePlan`, không commit mixed. Ngữ nghĩa replay giữ nguyên: trên file không đổi, quantity/refs/fingerprint như cũ nên cùng request key trả lại đúng order id đã commit.

Giới hạn còn lại nêu thẳng: thay đổi **không bump version xảy ra sau guarded read nhưng trước engine resolve** không thể phân biệt được bởi `VersionedRef` (ref chỉ mang key+version, không mang values) trong phạm vi runtime-only; mọi write qua Codology đều bump version, và trường hợp bump đã từ chối sạch (có probe). Đóng kín nốt cửa sổ vi mô này đòi handler tự kiểm chứng quantity theo resolved values — tức nhân đôi rule của Function trong Action và đổi semantics của Action — nên không làm trong fix này.

## Bằng chứng đã chạy

Probe: `probe_stale.py` (wrap `runtime.decide_database` để áp mutation SQL của "người ghi đồng thời" đúng trong cửa sổ decide→guard; observer đọc lại purchase_orders + request_ledger bằng sqlite trực tiếp).

| Scenario | Kỳ vọng | Trước fix | Sau fix |
|---|---|---|---|
| `qty-down-bumped`: on_hand 3→8, version+1 (cũ 7, guard-time 2) | commit 2 | COMMITTED 7 (mixed) | COMMITTED qty 2, stored 2 |
| `qty-zero-bumped`: on_hand 3→10, version+1 (guard-time 0) | từ chối sạch | COMMITTED 7 | REFUSED `REJECTED: quantity_must_be_positive`, 0 PO, 0 ledger |
| `qty-up-unbumped`: on_hand 3→0, không bump (guard-time 10) | commit 10 | COMMITTED 7 | COMMITTED qty 10 |
| `warehouse-moved`: thêm warehouse-2, product chuyển link, version+1 | commit warehouse-2 qty 7 | COMMITTED warehouse-1 | COMMITTED warehouse-2 qty 7 |
| `post-guard-bumped`: bump sau guarded read | từ chối, không mixed | — (chỉ có sau fix) | REFUSED `StalePlan`, 0 PO, 0 ledger |
| `replay`: cùng request key hai lần | cùng order id, 1 PO, 1 ledger | OK | OK (cùng id `390577…`) |

- Baseline: `logs/probe-baseline.log` (4 scenario FAIL mixed, replay OK).
- Sau fix: `logs/probe-fixed.log` — `ALL OK`.

Journey đầy đủ qua CLI (`logs/journey.log`): `fixture` → `read` → `decide` (7 thiếu hàng / 0 đã đủ) → `order --request-key journey-key-1` → lặp lại cùng lệnh (replay giữ nguyên id `258ad5ef…`, in dòng `replay: stored result returned…`) → `read`. Observer độc lập (`logs/observer.log`): đúng 1 purchase_order (qty 7) + 1 request_ledger `COMMITTED` cho key đó.

Lint/type/test phạm vi chạm:

- `ruff check` + `ruff format --check` trên `examples/replenishment/runtime.py`: PASS (`logs/ruff.log`; đã format bằng ruff trước khi đo lại).
- `pyright examples/replenishment/runtime.py`: 0 errors (`logs/pyright.log`).
- Lanes liên quan: `pytest tests/test_replenishment_example_portable.py tests/test_portable_function_gate.py tests/test_import_boundaries.py -q` → **18 passed** (`logs/lanes-related.log`).
- `pytest tests/test_function_call.py -q` → 18 passed, **1 failed tiền tồn tại**: `test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` (`MappingDrift: mapped field 'settlement_amount' is absent from the fixture DDL`, `conformance/fieldmap.py`) — cùng một failure đã ghi trong `artifacts/sprint-44/S44-T03b/logs/scoped-lanes.log` trên base `fad1424`, thuộc fixture conformance không nằm trong diff này (`logs/lanes-function-call.log`). Không tuyên bố lane này xanh.

## Changed files

- `examples/replenishment/runtime.py` — toàn bộ fix (mô tả ở Bước 2). File 308 dòng, dưới ngân sách 800.
- `artifacts/sprint-44/S44-T04/probe_stale.py`, `attempt-1.md` và `logs/` (`probe-baseline.log`, `probe-fixed.log`, `journey.log`, `observer.log`, `ruff.log`, `pyright.log`, `lanes-related.log`, `lanes-function-call.log`) — bằng chứng của attempt này.
- Không sửa: `src/`, `examples/replenishment/binding.py`, `examples/replenishment/action.py`, tests, plan. Thay đổi có sẵn `docs/sprint-plans/sprint-44.md` trong worktree là của người dùng/Main, không thuộc attempt này và không bị chạm.

## Docs scan

Quét theo docs-sync: câu quickstart "business row và scoped ledger được ghi trong cùng một giao dịch guarded" (`docs/dev/replenishment-quickstart.md` mục 6) giờ đúng cả cho quyết định lẫn guard mà không cần sửa chữ; hành vi trên file ổn định không đổi nên không có thay đổi user-visible nào cần ghi thêm trong phạm vi file được giao (chỉ `runtime.py`). Không sửa README/CHANGELOG trong attempt này theo phạm vi assignment; để reviewer/Main phân xử nếu muốn ghi changelog ở checkpoint.

## Commit Status

- **Authorization:** worker F không commit — checkpoint operator riêng sau PASS; push không được ủy quyền.
- **Result:** not attempted.

## Open findings

- Không còn finding mở trong cửa sổ decide→guard. Giới hạn nêu ở Bước 2 (thay đổi không bump sau guarded read) và lane `test_function_call.py` fail tiền tồn tại là hai điểm đưa thẳng cho reviewer phân xử, không tự đóng.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.

`routing_refs`: `artifacts/sprint-44/deep-review/P0-DR1.md` finding 1
