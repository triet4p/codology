# Task Result: S44-T03b

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T03b — portable Function gate trong `src/` (owner direction A): `FunctionContext` + `bind_function`/`bind_function_contract`/`call_function` + root export, additive-only; Function invoke qua seam mới trên env không extra; behavior cũ giữ nguyên. Full route: review R-S44-T03b round 1 + checkpoint operator riêng sau PASS (attempt sau T03b PASS mới chạy T03a). Không hỏi role.
**Attempt:** 1 (A1)
**Dispatch:** D-S44-T03b-A1, parent ROOT; task_key `S44|T03b|Gate|1`
**Agent:** `S44T03bGate` (worker)

## Worker Result — `ready_for_review` (review cycle R-S44-T03b, round 1)

Outcome: gate Function portable additive-only đã land trong `src/codology/actions/function_call.py`, export từ root `codology`, kèm test hồi quy mới. Host gate, postgres, conformance và examples không bị chạm; không đổi API/behavior cũ nào.

### Route

- **Workflow and required gates:** Full (evidence review R-S44-T03b round 1 do Main giao sau worker done; checkpoint operator-only riêng sau PASS). Worker không commit/push.
- **Assigned role:** worker
- **Selection reason:** assigned route F của dispatch
- **Relevant history refs:** S44-T03a attempt 1 (`artifacts/sprint-44/S44-T03a/attempt-1.md`, A1 `blocked` với danh sách API thiếu M1–M6). `routing_refs`: none

## Thiết kế (đối chiếu M1–M6 của S44-T03a)

Chuỗi kéo argon2 của host gate đi qua đúng một cạnh: `host/read/function_call.py` import `FunctionPageContract`/`FunctionSetPage`/`FunctionSetReads`/`FunctionSetReadSession` từ `host/read/function_set_read.py`, file này import `host.read.authority` → … → `host/authority/login.py:32` (`argon2`). Mọi dependency còn lại của host gate (`actions.audit`, `actions.gate_support`, `adapters.value_codec`, `read.function_read`, `read.query`, `read.schema`, `model.*`) đã portable.

Module mới `src/codology/actions/function_call.py` (618 dòng) mang cùng ngữ nghĩa đóng của host gate trên các dependency portable đó, trừ whole-set read — phần duy nhất gắn với host authority:

| API thiếu (T03a) | Cách attempt này đáp ứng |
| --- | --- |
| M1 kiểu `ctx` portable | `FunctionContext` (principal + declared dependencies + session `FunctionReadSession` tùy chọn qua `reads=`); `query`/`resolve`/`traverse` như host; surface không có write/Action/approval/effect port |
| M2 `bind_function` portable | Kiểm đúng version, exported Function, permission khai báo, dependency closure theo kind (`reads`→ObjectType, `params.*`/`result`→ObjectType\|Value, `dependency`→Composition), fail-closed từng nhánh như host gate |
| M3 `bind_function_contract` portable | Pin `FieldCodec`/`FunctionRefSpec` vào params/result đã link; hint không pin được (kể cả whole-set page result) bị từ chối ngay lúc bind thay vì hoãn tới lúc gọi |
| M4 `call_function` portable | Kiểm invoke permission của `Principal` trước khi handler chạy, validate arguments + result bằng codec, chạy handler với M1, lỗi đồng nhất `FunctionCallDenied`/`FunctionUnavailable`/`FunctionContractError`, hook audit tùy chọn qua `codology.actions.audit` (giữ nguyên ngữ nghĩa denied/completed fact và refusal-khi-sink-từ-chối của host gate) |
| M5 export + boundary | Export từ root `codology` (14 symbol, gồm cả `FUNCTION_CALL_REVISION`); thêm `actions.function_call` vào import-boundary scope với rule cấm host/provider (trừ đúng `adapters.value_codec`) |
| M6 test hồi quy | `tests/test_portable_function_gate.py` (6 test) + bằng chứng env scratch `uv sync --locked --no-dev` không extra bên dưới |

Ba ranh giới cố ý, đều fail-closed (không nới lỏng):

1. **Whole-set read không có trong portable gate.** `FunctionValue = FieldCodec | FunctionRefSpec` (không có page contract); `ctx.read_set(...)` luôn raise `FunctionReadRejected` → gate đổi thành `FunctionCallDenied`. Function cần set page chỉ gọi được qua host gate như trước.
2. **Authority cục bộ vẫn do caller sở hữu.** Gate không tự dựng principal mặc định hay permission nào: caller tự tạo `Principal` (demo local giữ permission riêng như `examples/replenishment/decision.py` đã làm với host gate) và tự sở hữu `FunctionReads`/audit recorder nếu dùng. Thiếu permission → từ chối trước handler.
3. **Hai gate song song độc lập.** Host gate không bị sửa một dòng nào; class portable (`codology.actions.function_call.*`) là type riêng, `isinstance` check của mỗi gate chỉ nhận class của chính nó. Đánh đổi đã ghi trong module docstring: behavior host giữ nguyên tuyệt đối, chi phí là giữ hai implementation cùng ngữ nghĩa lõi cho tới khi owner quyết gộp sau này.

## Changed files

- `src/codology/actions/function_call.py` (mới, 618 dòng)
- `src/codology/__init__.py` (import block mới 14 symbol từ `actions.function_call` + thêm cùng 14 tên vào `__all__`; ruff isort đã sắp xếp lại đúng thứ tự trong block mới thêm)
- `tests/test_portable_function_gate.py` (mới, 218 dòng, 6 test)
- `tests/test_import_boundaries.py` (+scope `actions.function_call` + rule cấm host/provider cho source này; không thêm test node nào)
- `CHANGELOG.md` (mục Unreleased/Added, một entry user-terms) và `README.md` (một đoạn sau đoạn host Function) — doc-sync trong cùng candidate theo review protocol
- `artifacts/sprint-44/S44-T03b/attempt-1.md` (record này) + `artifacts/sprint-44/S44-T03b/logs/` (`noextra-sync.log`, `noextra-probe.log`, `scoped-lanes.log`, `lanes-default.log`, `host-journey.log`)

Không đổi `src/codology/host/**`, `src/codology/adapters/**` (postgres/sqlite), `conformance/**`, `examples/**`, plan hay `tests/test_tiers.json`.

## Bằng chứng đã chạy (attempt này)

Logs trong `artifacts/sprint-44/S44-T03b/logs/`:

- `noextra-sync.log` — env scratch mới `.tmp/s44t03b/venv`: `uv sync --locked --no-dev` exit 0, "Installed 1 package" (chỉ `codology==0.1.0` từ checkout; không argon2, không dev group).
- `noextra-probe.log` — trong env không extra: probe định nghĩa Function riêng (chỉ import từ root `codology`), invoke qua seam mới cho `shortage=7`/`covered=0`; principal thiếu permission bị `FunctionCallDenied`; `leaked=[]` (không module `argon2`, `codology.host.*`, `codology.adapters.sqlite.*`, `codology.adapters.postgres.*` nào trong `sys.modules` sau khi import + invoke); exit 0. (Probe script nằm trong scratch `.tmp/s44t03b/` và đã xoá cùng scratch sau attempt.)
- `scoped-lanes.log` — `pytest tests/test_portable_function_gate.py tests/test_import_boundaries.py`: **17 passed** (6 mới + 11 boundary, gồm các synthetic edge mới cho source `function_call` qua cơ chế scope sẵn có); `pytest tests/test_function_call.py`: **18 passed, 1 failed pre-existing** `test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` (`conformance.fieldmap.MappingDrift: mapped field 'settlement_amount' is absent from the fixture DDL`) — đúng failure đã ghi ở S44-T03a attempt 1 khi chưa file nào đổi, thuộc fixture procurement của chính test đó ngoài phạm vi T03b; ruff check + format --check trên 4 file chạm: clean; pyright trên `function_call.py` + `__init__.py` + test mới: **0 errors**.
- `lanes-default.log` — `uv run python tests/run_tiers.py --lane default`: **pass toàn bộ** (fast 14/14, scoped 235/235, import-boundary 11/11, conformance-subset 1/1; không skip, không lệch count).
- `host-journey.log` — behavior cũ giữ nguyên trong env dev: `examples.replenishment.fixture` exit 0, `decide` exit 0 với quantity 7/`thiếu hàng` (product-1, 3/10) và 0/`đã đủ` (product-2, 12/10) — y hệt baseline của S44-T03a.

Scratch `.tmp/s44t03b/` (venv + DB + probe) đã xoá sau attempt; logs trên được giữ làm bằng chứng.

Ghi chú trung thực: trong env không extra, `import examples.replenishment.model` vẫn exit 1 vì `argon2` — đúng kỳ vọng, vì example chưa chuyển sang seam portable (đó là việc của S44-T03a sau khi T03b PASS + checkpoint; assignment cấm chạm examples trong T03b). Gate portable đã được chứng minh độc lập bằng probe + test hồi quy mới.

### Targets versus observations

- Mục tiêu "portable `FunctionContext` + `bind_function`/`bind_function_contract`/`call_function` + root export, additive-only": đạt — module mới + 14 symbol root export; các file host/postgres/conformance/examples không nằm trong danh sách Changed files (worker không sửa chúng).
- Mục tiêu "import base không kéo DB/driver/argon2": đạt — probe/subprocess trong env không extra: `leaked=[]`; test hồi quy `test_portable_gate_import_pulls_no_host_or_password_hasher` khoá ở mức subprocess import sạch.
- Mục tiêu "authority cục bộ demo vẫn do caller sở hữu": đạt — gate không dựng principal/permission mặc định; test thiếu-permission từ chối trước handler (đếm được qua `_RUNS`).
- Mục tiêu "behavior cũ giữ nguyên": đạt trong phạm vi kiểm scoped — lanes default xanh toàn bộ, host gate test 18/19 với 1 failure pre-existing đã biết, example journey 7/0 giữ nguyên. Không chạy full suite (đúng lane scoped của dispatch).

### Commit Status

- **Authorization:** not authorized — worker F không commit; checkpoint operator riêng sau PASS
- **Result:** not attempted

## Unresolved findings

1. **Pre-existing, ngoài phạm vi:** `tests/test_function_call.py::test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` fail `MappingDrift 'settlement_amount'` (đã có từ S44-T03a, không file nào trong T03b chạm fixture đó) — cần owner của lane conformance xử lý riêng; không hạ tiêu chí im lặng.
2. **Theo thiết kế:** portable gate không phục vụ whole-set read (`read_set` luôn bị từ chối, page contract bị từ chối lúc bind) — Function dùng set page vẫn phải qua host gate. Nếu owner muốn portable gate phủ cả set read, đó là task riêng (cần seam set-read không kéo host authority).
3. **Tiers:** `tests/test_portable_function_gate.py` chưa được thêm vào lane nào trong `tests/test_tiers.json` (theo tiền lệ `tests/test_function_call.py` cũng không nằm trong lane nào; runner chỉ chạy lane đã khai báo nên counts hiện tại không đổi và vẫn xanh). Main/reviewer quyết có đưa file này vào lane `scoped` hay lane riêng ở checkpoint/follow-up.
4. **Follow-up (ngoài phạm vi):** S44-T03a chuyển example sang import root portable + guide bỏ `--extra host` — chỉ làm sau khi T03b có PASS và checkpoint riêng theo thứ tự dispatch.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.

**Outcome:** `ready_for_review` — candidate đóng băng tại đúng các file ở Changed files; chờ review R-S44-T03b round 1.
