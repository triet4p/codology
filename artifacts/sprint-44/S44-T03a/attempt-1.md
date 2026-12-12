# Task Result: S44-T03a

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T03a — tách example khỏi host extra (route L+R): journey Function chạy được sau `uv sync --locked --no-dev` KHÔNG `--extra host`, behavior/quyết định giữ nguyên. Review R-S44-T03a round 1 theo sau. Không hỏi role.
**Attempt:** 1 (A1)
**Dispatch:** D-S44-T03a-A1, parent ROOT; task_key `S44|T03a|Decouple|1`
**Agent:** `S44T03aDecouple` (worker)

## Worker Result — `blocked`: không có seam portable đóng gói cho Function invoke

Outcome theo nhánh blocked của dispatch: điều tra chứng minh không tồn tại seam portable tương đương trong `codology` cho capability "Function invoke có authority cục bộ demo"; phạm vi cấm chạm `src/` và cấm tự thêm API, nên attempt dừng ở blocked + danh sách API thiếu (mục "API thiếu cho follow-up `src/`" bên dưới). **Không có file mã nguồn nào bị thay đổi** — `git diff -- examples/replenishment/decision.py examples/replenishment/model.py src/` rỗng; thay đổi duy nhất là record này + `logs/` trong `artifacts/sprint-44/S44-T03a/`.

### Route

- **Workflow and required gates:** light + review (L+R); evidence review R-S44-T03a do Main giao sau worker done; không checkpoint trong attempt này
- **Assigned role:** worker
- **Selection reason:** assigned route L+R của dispatch
- **Relevant history refs:** S44-T01 (chẩn đoán biên CLI), S44-T02 (onboarding/guide), S44-T03 (`artifacts/sprint-44/S44-T03/attempt-1.md` + review `artifacts/sprint-44/reviews/S44-T03-R1.md` finding 2: guide/criterion cần host extra do `model.py:25 → … → login.py:32` argon2; owner decision Q2 = decouple thay vì amend criterion). `routing_refs`: none (không có ref dispatch-known ngoài brief)

## Bước 1 — Vì sao example cần host, và kết quả tìm seam portable

### Chuỗi import kéo argon2 (đã tái hiện bằng traceback thật trong env không host extra)

```
examples/replenishment/model.py:25            from codology.host.read.function_call import FunctionContext
  → src/codology/host/read/function_call.py:32        from codology.host.read.function_set_read import …
    → src/codology/host/read/function_set_read.py:30  from codology.host.read.authority import HostReadAuthority, HostReadSnapshot
      → src/codology/host/read/authority.py:29        from codology.host.authority.policy import …
        → src/codology/host/authority/policy.py:25    from codology.host.authority.session import …
          → src/codology/host/authority/session.py:33 from codology.host.authority.login import LoginIdentity, RestoreGuard
            → src/codology/host/authority/login.py:32 from argon2 import Parameters, PasswordHasher, Type, extract_parameters
```

Hai điểm chạm trong example: `model.py:25` (chỉ để annotate `ctx` của handler `ReplenishmentQuantity.handler`, thân hàm không dùng `ctx` — `model.py:83-84` chỉ `max(0, target_stock - on_hand)`) và `examples/replenishment/decision.py:22` (toàn bộ gate: `bind_function`, `bind_function_contract`, `call_function`, `FunctionCallDenied`, `FunctionUnavailable`, `FunctionContractError`). Hệ quả lan rộng: `examples/replenishment/__main__.py:14 → action.py:31 → model.py:25` nên trong env không host extra mọi lệnh CLI qua `__main__` (kể cả `read`) chết ở import; chỉ module độc lập `fixture` chạy được (đã kiểm chứng, xem logs).

### Seam portable ứng viên đã kiểm — đều không cung cấp Function invoke

| Ứng viên | Kết quả kiểm chứng |
| --- | --- |
| `codology.actions.engine.invoke` / `HandlerCtx` | Chỉ chạy **Action**. `invoke()` bắt buộc `BoundAction`; `HandlerCtx.call()` từ chối tường minh mục tiêu Function: `src/codology/actions/engine.py:270` `raise InvokeDenied("a declared call must target an Action.")`. `HandlerCtx` là bề mặt của Action (ghi/`uow`) — sai bề mặt cho Function handler. |
| `codology.actions.binding.bind_action` ("function binding") | Chỉ bind Action. Delegation grant nhắm call tới Function bị từ chối: `src/codology/actions/binding.py:398` "targets a Function call; only Action calls carry a permission to delegate". `BoundCall.permission` = `None` cho callee là Function (`binding.py:358`). Không có `bind_function` portable nào khác trong `src/codology` (sweep `^def bind_` toàn cây). |
| `codology.read.function_read` (`FunctionReads`/`FunctionReadSession`) | Portable và không kéo argon2, nhưng chỉ là *plumbing* phiên đọc: nó không bind Function, không kiểm invoke permission, không validate contract, không chạy handler — session do host gate (`function_call.py`) khởi tạo. |
| `codology.author.testkit` | Delegate scenario Function cho check do author viết bằng host gate (chứng cứ: `tests/test_author_testkit.py:184-206` dùng `bind_function`/`call_function` từ `codology.host.read.function_call`). Không có invoker riêng. |
| Sweep handler-invocation toàn `src/codology` (`vars(declaration).get("handler")` / `handler(declaration(), …)`) | Chỉ hai nơi chạy handler: engine (Action, `engine.py:298,425,740`) và host gate (`host/read/function_call.py:488`). Không tồn tại invoker thứ ba. |
| `codology/__init__.py` (public root) | Export `bind_action`, model load/link/snapshot, read contracts… nhưng **không** export `bind_function`/`call_function`/`FunctionContext` nào. |

### Seam nguyên thủy (primitive) có tồn tại — nhưng đóng gói thành gate mới = tự thêm API

Các mảnh portable đã kiểm chứng import được không kéo argon2/host trong env scratch không extra (xem logs): `Snapshot.lookup` (pin đúng version, cờ `exported`, `permission`, `dependencies` — entry của `ReplenishmentQuantity`: kind `Function`, exported, permission `replenishment.replenishment_quantity.invoke`, dependencies rỗng), `LinkedDeclarations` hints (`on_hand`/`target_stock`/`result` đều `int`), `FieldCodec.encode/decode`, `Principal`. Tuy nhiên:

- Dispatch yêu cầu "chỉ dùng seam đã tồn tại + đã kiểm" cho cùng capability và cấm tự thêm API khi không có seam. Tự compose một gate song song trong example (permission check + contract matching + dependency closure + codec validation + handler invocation) chính là thêm API chưa kiểm chứng, trùng lặp gate đã có test nặng (`tests/test_function_call.py`).
- Ngữ nghĩa host gate vượt các primitive trên: kiểm dependency closure theo kind (`function_call.py` `_DEPENDENCY_KINDS`: `reads`→ObjectType, `params.*`/`result`→ObjectType|Value), đối chiếu contract với linked hints incl. ref-spec/set-page, phiên đọc + observer, audit fact tùy chọn qua `call_function(..., audit=)`, lỗi đồng nhất không lộ chi tiết. Không có bản portable đóng gói nào cho các ngữ nghĩa này (audit primitives ở `codology.actions.audit` thì portable, nhưng entry `call_function` vẫn chỉ ở host).
- Kể cả bước nhỏ nhất — bỏ import host khỏi `model.py` — cũng cần kiểu `ctx` portable cho handler annotation: linker `_check_handler` (`src/codology/model/linking.py:309-363`) chỉ kiểm các params sau `ctx` nhưng `_resolve_hints` vẫn phải resolve được annotation `ctx` trong module namespace. Chưa có `FunctionContext` portable để annotate.

Kết luận Bước 1: **không có seam portable tương đương đã tồn tại** cho Function invoke; host gate là seam duy nhất hiện có và đã kiểm. Theo contract của dispatch, attempt dừng blocked tại đây và không chạm `src/`.

## API thiếu cho follow-up `src/` (owner/Main định tuyến task mới)

Để example (và mọi consumer portable) invoke Function cục bộ không cần host extra, cần một gate portable tương đương trong `codology`:

1. **M1 — Kiểu `ctx` portable cho Function handler** (ví dụ trong `codology.read.function_read` hoặc module portable mới): principal + declared dependencies + phiên đọc tùy chọn, không import `codology.host.*`; export để declaration annotate `handler(self, ctx, …)` (`model.py:25` thay bằng import này).
2. **M2 — `bind_function(published, function)` portable**: đúng version, exported Function, permission khai báo, và kiểm dependency closure theo kind của các dependency đã publish.
3. **M3 — `bind_function_contract(...)` portable**: pin `FieldCodec`/ref-spec/set-page specs vào đúng params/result đã link của Function.
4. **M4 — `call_function(...)` portable**: kiểm invoke permission của `Principal` trước khi handler chạy, validate arguments + result bằng codec, chạy handler với context M1, lỗi đồng nhất (`Denied`/`Unavailable`/`ContractError`), giữ hook audit tùy chọn (`codology.actions.audit` đã portable).
5. **M5 — Export + import-boundary**: export M1–M4 từ `codology` root hoặc module portable có tài liệu; lane kiểm chứng import không kéo `codology.host.authority.login`/argon2.
6. **M6 — Test hồi quy**: env mới `uv sync --locked --no-dev` (không extra) import được `examples.replenishment.model`/`decision`, `sys.modules` không chứa `argon2`/`codology.host.…`, journey `decide` cho 7/`thiếu hàng` + 0/`đã đủ`, ro observer 0/0.

Phương án nhỏ hơn (vẫn là việc `src/`, chỉ ghi nhận làm dữ kiện): cắt chuỗi import tại `function_set_read.py:30`/các import `host.authority.*` của `set_read_gate` để `codology.host.read.function_call` import được khi thiếu argon2 — nhưng example vẫn phụ thuộc package host, trái tinh thần biên portable trong `AGENTS.md` ("Keep host authority and adapters outside the portable package boundary"); M1–M5 là hướng đúng.

## Bằng chứng đã chạy (attempt này)

Logs trong `artifacts/sprint-44/S44-T03a/logs/`:

- `nohost-sync.log` — env scratch mới `.tmp/s44t03a/venv`: `uv sync --locked --no-dev` exit 0, "Installed 1 package" (chỉ `codology==0.1.0` từ checkout; không argon2, không dev group). `uv pip list --python .tmp/s44t03a/venv/Scripts/python.exe` chỉ có `codology 0.1.0`.
- `nohost-journey.log` — trong env không extra: `import codology` + `codology.actions.engine` OK (`argon2` không loaded, không module `codology.host.*` nào loaded); ngược lại `import examples.replenishment.model` exit 1 `ModuleNotFoundError: No module named 'argon2'` với traceback đúng chuỗi ở trên; CLI `read` và `decide` qua `python -m examples.replenishment` cũng exit 1 ở cùng chuỗi import (qua `__main__.py:14 → action.py:31 → model.py:25`). Lệnh `fixture` chạy độc lập exit 0.
- `baseline-host-journey.log` — behavior hiện tại (env dev sẵn có, DB scratch mới `.tmp/s44t03a/baseline.sqlite`): fixture/read/decide/order exit 0; read `product-1` 3/10 + `product-2` 12/10 (warehouse-1/supplier-1); decide `quantity 7`/`thiếu hàng` + `quantity 0`/`đã đủ` — giữ nguyên 7/0 và lý do; ro observer (sqlite `mode=ro`) ngay sau decide: `purchase_orders: 0`, `request_ledger: 0`; order key `s44t03a-baseline-1` exit 0, quantity 7. Đây là behavior một gate portable tương lai phải giữ nguyên từng giá trị (đối chiếu thêm S44-T03 logs).
- `scoped-lanes.log` — `ruff check` + `ruff format --check` + `pyright` trên `decision.py`/`model.py`: clean (file không đổi). `pytest tests/test_import_boundaries.py tests/test_function_call.py`: 29 passed, **1 failed pre-existing** `test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` (`conformance.fieldmap.MappingDrift: mapped field 'settlement_amount' is absent from the fixture DDL`) — failure thuộc fixture procurement của chính test đó, nằm ngoài phạm vi T03a; attempt không thay đổi file nào (`git diff` trên phạm vi + `src/` rỗng) nên không thể là hồi quy của attempt. Working tree vẫn chỉ chứa 6 file T01/T02 đã có từ trước (`CHANGELOG.md`, `README.md`, `docs/dev/README.md`, `docs/dev/replenishment-quickstart.md`, `docs/sprint-plans/sprint-44.md`, `examples/replenishment/__main__.py`) — không đụng tới.

Scratch `.tmp/s44t03a/` (venv + DB) đã xoá sau attempt; logs trên thuộc `artifacts/sprint-44/S44-T03a/` được giữ làm bằng chứng.

## Changed files

- `artifacts/sprint-44/S44-T03a/attempt-1.md` (record này) và `artifacts/sprint-44/S44-T03a/logs/` (`nohost-sync.log`, `nohost-journey.log`, `baseline-host-journey.log`, `scoped-lanes.log`).
- Không đổi `src/`, `examples/`, docs, hay plan. `docs/dev/replenishment-quickstart.md` vẫn hướng dẫn `--extra host` — hiện vẫn đúng với mã hiện tại; cần sửa ở task follow-up sau khi M1–M6 land (ngoài phạm vi T03a, và round 2 của S44-T03 đang chờ quyết định này).

## Verification

Đã chạy thật: (1) import-time trace + traceback trong env scratch `--locked --no-dev` không extra; (2) import portable root/engine trong cùng env; (3) journey baseline fixture→read→decide→order trong env dev trên DB mới + ro observer 0/0; (4) sweep handler-invocation và `bind_*` toàn `src/codology`; (5) scoped lanes như trên. Không chạy full suite (đúng lane scoped của dispatch). Không thêm test mới: test hồi quy "import không kéo argon2" sẽ fail trên mã hiện tại và chỉ có ý nghĩa sau khi M1–M5 land (đã đặc tả ở M6) — không thêm test đỏ vào cây.

### Targets versus observations

- Mục tiêu "bỏ import host khỏi example, journey chạy không extra": **không đạt được trong phạm vi cho phép** — bằng chứng env không extra ở `nohost-journey.log` cho thấy import/CLI hiện exit 1 vì argon2, và Bước 1 chứng minh không có seam portable đóng gói để thay thế mà không tự thêm API.
- Mục tiêu "behavior/quyết định giữ nguyên": giữ nguyên theo nghĩa đen — không sửa dòng mã nào; baseline 7/0 + lý do + ro observer 0/0 được tái hiện ở `baseline-host-journey.log`.
- Mục tiêu "ruff/format/pyright phạm vi chạm + lanes xanh": ruff/format/pyright clean trên file phạm vi; lane scoped 29 passed / 1 pre-existing failure ngoài phạm vi (ghi rõ ở trên, không hạ tiêu chí im lặng).

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

## Unresolved findings

1. **Blocked (chính):** thiếu gate Function portable M1–M5 trong `codology`; criterion "quickstart không cần host extra" (S44 criterion 1) vẫn chưa đạt cho tới khi follow-up `src/` land. Cần Main/owner định tuyến task mới (thiết kế vị trí module + ngữ nghĩa audit/session nào đi cùng gate portable).
2. **Pre-existing, ngoài phạm vi:** `tests/test_function_call.py::test_sqlite_query_issued_ref_is_accepted_by_the_function_gate` fail `MappingDrift 'settlement_amount'` trong worktree hiện tại dù T03a không đổi file nào — cần owner của lane đó xử lý riêng.
3. Guide `docs/dev/replenishment-quickstart.md` chưa sửa được trong T03a (ngoài phạm vi file + chưa có gate để guide trỏ tới); S44-T03 round 2 phụ thuộc quyết định follow-up.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.

**Outcome:** `blocked` — không có seam portable đã tồn tại cho Function invoke; API thiếu M1–M6 ở trên; không tự thêm API, không chạm `src/`, không commit.
