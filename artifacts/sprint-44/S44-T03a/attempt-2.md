# Task Result: S44-T03a

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T03a attempt 2 (A2) — tách example khỏi host extra bằng portable Function gate của S44-T03b (checkpoint `e79022a9`): bỏ import `codology.host.*` khỏi example, journey chạy được sau `uv sync --locked --no-dev` KHÔNG `--extra host`, authority cục bộ demo + behavior/quyết định (7/0, lý do) giữ nguyên. Review R-S44-T03a round 1 theo sau.
**Attempt:** 2 (A2)
**Dispatch:** D-S44-T03a-A2, parent ROOT; task_key `S44|T03a|Decouple|2`
**Agent:** `S44T03aRetry` (worker)

## Worker Result — `ready_for_review` (review cycle R-S44-T03a, round 1)

Outcome: hai điểm chạm host duy nhất trong example (`model.py` annotation `ctx`, `decision.py` toàn bộ Function gate) đã chuyển sang portable gate `codology.actions.function_call` của S44-T03b (export cả từ root `codology`). Không chạm `src/`; không đổi logic, authority cục bộ hay một quyết định nào. Journey đầy đủ chạy trong env không extra.

### Route

- **Workflow and required gates:** light + review (L+R); evidence review R-S44-T03a round 1 do Main giao sau worker done; không checkpoint trong attempt này
- **Assigned role:** worker
- **Selection reason:** assigned route L+R của dispatch
- **Relevant history refs:** S44-T03a attempt 1 (`artifacts/sprint-44/S44-T03a/attempt-1.md`, A1 `blocked` với danh sách API thiếu M1–M6 — file giữ nguyên theo contract), S44-T03b (`artifacts/sprint-44/S44-T03b/attempt-1.md`, PASS + checkpoint `e79022a9` cung cấp đúng M1–M6). `routing_refs`: none

## Thay đổi

| File | Thay đổi |
| --- | --- |
| `examples/replenishment/model.py` | `from codology.host.read.function_call import FunctionContext` → `from codology.actions.function_call import FunctionContext` (annotation `ctx` của handler, thân hàm không dùng `ctx`) |
| `examples/replenishment/decision.py` | Import block gate: `codology.host.read.function_call` → `codology.actions.function_call` (`FunctionCallDenied`, `FunctionContractError`, `FunctionUnavailable`, `bind_function`, `bind_function_contract`, `call_function`) + xếp lại thứ tự import theo `ruff` |
| `tests/test_replenishment_example_portable.py` (mới) | Test hồi quy: subprocess interpreter mới import `model`/`decision`, tạo fixture DB, `decide_database` → assert không leak `argon2`/`codology.host.*` trong `sys.modules`, quantity/reason `7 thiếu hàng` + `0 đã đủ` |

Vì sao đủ và không hơn:

- Signature portable gate trùng khớp từng tham số với cách `decision.py` đang gọi (`bind_function(published, key)`, `bind_function_contract(linked, bound, params, result)`, `call_function(*, published, bound, linked, principal, contract, parameters)`) — đã đối chiếu trực tiếp `src/codology/actions/function_call.py:145,221,489` trước khi sửa. Không cần đổi một dòng logic nào.
- Authority cục bộ demo giữ nguyên từng chữ: `Principal(READER_IDENTITY, TENANT, {REPLENISHMENT_QUANTITY_PERMISSION})` vẫn do `decision.py` tự dựng và tự sở hữu; permission deny vẫn xảy ra trước handler trong gate portable (đã có test riêng ở S44-T03b).
- `runtime.py` không cần sửa: nó không import host (giữ nguyên "FunctionContext do runtime demo sở hữu" theo nghĩa principal/permission cục bộ của demo nằm ở `decision.py`, đúng như hiện trạng), và không nằm trong phạm vi file được giao.
- Grep toàn `examples/replenishment/` sau sửa: không còn `codology.host` ở bất kỳ file nào.
- Doc impact: behavior example không đổi với người đã có host extra; thay đổi user-visible duy nhất là example giờ chạy không cần extra. `CHANGELOG.md`/`README.md`/quickstart đang có thay đổi của luồng khác trong cùng cây (không thuộc phạm vi file của attempt này, không chạm) — Main cân nhắc thêm một dòng CHANGELOG khi gom commit cuối sprint.

## Bằng chứng đã chạy (attempt này)

Logs trong `artifacts/sprint-44/S44-T03a/logs/`:

- `a2-noextra-sync.log` + `a2-noextra-pip.log` — env scratch mới `.tmp/s44t03a-a2/venv`: `uv sync --locked --no-dev` exit 0, "Installed 1 package" (chỉ `codology==0.1.0` từ checkout); `uv pip list --python <venv>` chỉ có `codology 0.1.0` (không argon2, không dev group).
- `a2-noextra-journey.log` — trong env không extra: import probe (`model` + `decision` + `__main__`) exit 0, `leaked: []` (không `argon2`, không `codology.host.*`); `fixture`/`read`/`decide`/`order`/`read-order`/order-replay-cùng-request-key đều exit 0; decide `quantity 7`/`thiếu hàng` (product-1, 3/10) + `quantity 0`/`đã đủ` (product-2, 12/10) — y hệt baseline A1; ro observer (sqlite `mode=ro`) sau decide: `purchase_orders: 0`, `request_ledger: 0`; replay trả đúng order đã lưu (`5a70a0a7…`, refused không tạo order trùng).
- `ruff-check.log` — `ruff check` trên `decision.py`/`model.py`/`test_replenishment_example_portable.py`: **All checks passed!**
- `ruff-format.log` — `ruff format --check` cùng 3 file: **3 files already formatted**.
- `pyright.log` — pyright cùng 3 file: **0 errors, 0 warnings**.
- `portable-example-test.log` — `pytest tests/test_replenishment_example_portable.py`: **1 passed**.
- `a2-related-lanes.log` — `pytest tests/test_replenishment_example_portable.py tests/test_portable_function_gate.py tests/test_import_boundaries.py tests/test_function_call.py`: **36 passed, 1 failed**. Failure duy nhất là `test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` (`MappingDrift: mapped field 'settlement_amount' is absent from the fixture DDL`) — failure pre-existing đã ghi ở A1 và S44-T03b, nằm trong conformance fixture, không liên quan diff của attempt này (diff chạm `examples/` + 1 test mới; đường lỗi không đi qua example).

Scratch `.tmp/s44t03a-a2/` (venv + DB) đã xoá sau attempt; logs trên thuộc `artifacts/sprint-44/S44-T03a/` được giữ làm bằng chứng.

### Targets versus observations

| Mục tiêu (dispatch) | Quan sát |
| --- | --- |
| Bỏ import host khỏi example (`decision.py`, `model.py`) | Đã chuyển cả hai sang `codology.actions.function_call`; grep `codology.host` trong `examples/replenishment/` rỗng |
| FunctionContext do runtime demo sở hữu; authority cục bộ giữ nguyên | `Principal` + `REPLENISHMENT_QUANTITY_PERMISSION` vẫn tự dựng trong `decision.py` như cũ; gate portable chỉ kiểm, không tự cấp quyền |
| Env `uv sync --locked --no-dev` không extra: import example/CLI ok (không argon2) | Probe exit 0, `leaked: []`; venv chỉ có `codology` |
| Journey read/decide/order/replay đầy đủ + ro observer | Tất cả exit 0; decide 7/`thiếu hàng` + 0/`đã đủ`; ro observer 0/0 sau decide; replay trả stored result |
| ruff + format --check + pyright phạm vi chạm | Sạch cả ba (logs riêng) |
| Lanes liên quan xanh | 36 passed; 1 failed pre-existing không liên quan (ghi rõ ở trên) |

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

## Unresolved findings

- 1 failure pre-existing `test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` (conformance fixture DDL thiếu `settlement_amount`) — không thuộc phạm vi attempt này; đã tồn tại từ trước build này (ghi nhận ở A1 + S44-T03b).
- CHANGELOG: một dòng cho thay đổi user-visible "example không còn cần host extra" nên được thêm khi Main gom commit (file đang có thay đổi luồng khác trong cây, ngoài phạm vi file của attempt).
- Working tree có thay đổi sẵn của luồng khác (`__main__.py`, docs, CHANGELOG…) — attempt này không chạm; candidate của attempt gồm đúng 2 file example đã sửa + 1 test mới + record/logs này.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.

**Outcome:** `ready_for_review` — candidate đóng băng tại `decision.py`, `model.py`, `tests/test_replenishment_example_portable.py`; chờ review R-S44-T03a round 1.
