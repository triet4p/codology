# Task Result: S44-T01

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T01 — chẩn đoán lỗi tại biên CLI (route L): message ngắn đúng bước + hướng xử lý cho file/binding/ghi/UNKNOWN/readback, exit≠0, không secret, không retry mù. Không hỏi role.
**Attempt:** 1 (A1)
**Dispatch:** D-S44-T01-A1, parent ROOT; task_key `S44|T01|Diag|1`

## Worker Result

### Route

- **Workflow and required gates:** light (route L); không evidence review/checkpoint được gán cho attempt này — Main sở hữu gate
- **Assigned role:** worker
- **Selection reason:** assigned route L của dispatch
- **Relevant history refs:** S43 hoàn tất (`order`/readback/replay qua guarded create, tip `cd16e58` ở thời điểm dispatch) — chỉ đọc qua `artifacts/sprint-43/S43-T03/attempt-1.md` và source hiện hành. `routing_refs`: none (không có ref dispatch-known ngoài brief)

### Outcome

- **Status:** implementation_complete — mọi tiêu chí trong phạm vi đạt bằng bằng chứng quan sát trực tiếp bên dưới
- **Observable result:** mọi biên CLI (`read`, `read-order`, `decide`, `order`) trả exit≠0 kèm message ghi đúng bước lỗi (file / binding / read-validation / ghi bị từ chối / UNKNOWN / readback-sau-commit) và một hint xử lý ngắn, không in secret. Outcome do engine phân loại được giữ nguyên nguyên văn: `UNKNOWN` không bị hạ thành lỗi ghi hay readback, `DENIED` key-misuse chỉ nhận hint key-misuse khi engine thực sự trả đúng detail đó, và không có catch-all (`Exception`/`BaseException`) nào được thêm — chỉ các exception cụ thể (`BindingRefused`, `LookupError`, `ValueError`, `sqlite3.Error`, `OrderRefused`) được ánh xạ tại biên.
- **Remaining criteria:** không còn trong phạm vi T01. Docs/quickstart thuộc T02; plan thuộc Main.

### Khoảng trống ở baseline (quan sát trước khi sửa, cùng các ca ở Verification)

- File không phải SQLite (garbage): cả 4 lệnh kết thúc bằng traceback `sqlite3.DatabaseError` (exit 1 nhưng không có bước/hint, kèm đường dẫn trong traceback).
- DB khóa EXCLUSIVE: `read`/`order` traceback `sqlite3.OperationalError: database is locked` phát sinh ở bước preflight/decide-read, không phân biệt được với lỗi ghi.
- Sai schema hợp lệ (SQLite rỗng): `order` báo `order refused` — gán nhãn bước ghi cho lỗi binding xảy ra trước invoke.
- Ghi thất bại vì trigger `RAISE(ABORT)` trên `purchase_orders`: engine trả `DENIED: invoke request was refused by the engine gate.` nhưng CLI cũ thêm hint "request key is already stored with a different intent" — sai thực tế (ledger rỗng), vì CLI cũ suy hint key-misuse từ mọi `DENIED`.
- Field lưu sai kiểu (`on_hand='abc'`): `read`/`decide` traceback `ValueError` từ bộ đọc typed (runner chỉ bắt Binding/Lookup).
- Request key trống: bị báo là "order refused" dù chưa có bước ghi nào chạy.
- Đường `order` khi thiếu file đã đúng sẵn (exit 2 + hint fixture), readback-sau-commit đã có message riêng từ T03 — chuẩn hoá giữ nguyên ngữ nghĩa này và bổ sung hint + nhánh `sqlite3.Error`.

### Cách hoạt động (chỉ `examples/replenishment/__main__.py`)

- `_check_database_file`: file thiếu → exit 2 + hint tạo fixture; không phải regular file → exit 2 + hint `--db` phải là regular file. Dùng cho cả bốn lệnh ở `main()` trước mọi preflight (tránh việc SQLite tự tạo file khi mở một path chưa tồn tại) và trong nhánh `order`.
- `_check_binding(target, before, check)`: chạy preflight binding tương ứng từng lệnh (`check_binding` cho read/decide, `check_purchase_order_binding` cho read-order, `check_order_binding` cho order) trước khi delegating/invoke. `sqlite3.Error` → "could not be checked at the binding step before …" + hint file SQLite hợp lệ/không bị giữ khoá; report không ok → "binding refused for … before …: <diagnostics>" + hint fixture (file hiện có không bao giờ bị seed/reset/migrate). Vì preflight chạy trước invoke, lỗi ở đây không thể bị đọc thành lỗi ghi hay UNKNOWN.
- Nhánh `order`:
  - Request key trống → exit 2 tại bước order + hint truyền `--request-key` không rỗng (trước binding/invoke).
  - `OrderRefused` code `UNKNOWN` → giữ nguyên `UNKNOWN: <detail của engine>`; hint tường minh: UNKNOWN nghĩa là chưa xác nhận committed cũng chưa xác nhận refused, không retry bằng key mới, đối chiếu ledger/purchase_orders theo đúng key/intent/scope gốc trước, chỉ retry bằng cùng key/intent sau khi đối chiếu; không chạy readback.
  - `OrderRefused` code `DENIED` và detail chứa `KEY_MISUSE_DETAIL` (import từ `codology.actions.results`) → hint key-misuse như cũ. Mọi `OrderRefused` còn lại → "order write refused" + hint chưa có đơn nào được báo đã đặt, kiểm tra ledger của request key trước khi retry — không còn gán hint key-misuse cho DENIED chung.
  - `BindingRefused` (race sau preflight) → bước binding trước ordering; `LookupError` (không có shortage đọc được) → hint chạy `decide` trước; `ValueError` còn lại → bước read/validation trước ghi; `sqlite3.Error` còn lại → "database error before a confirmed outcome" + hint đối chiếu ledger cùng key — cả ba đều không tự nhận là ghi-bị-từ-chối hay UNKNOWN.
  - Readback sau commit bắt thêm `sqlite3.Error` vào cùng message riêng của T03 ("was committed but could not be read back") + hint đơn đã committed, sửa file/link data rồi retry `read-order` cùng order id, không đặt đơn mới cho lỗi readback.
- `main()`: bao các lệnh còn lại bằng handler biên cụ thể cho exception thoát khỏi runner (`BindingRefused` → bước của lệnh; `ValueError` → "<command> failed … at the <step> step"; `sqlite3.Error` → cùng step + hint file hợp lệ/không khoá) với step lần lượt là read / readback / decide / order. Các runner trong `read.py`/`decision.py` (ngoài phạm vi, không sửa) giữ nguyên hành vi đã bắt được cho Binding/Lookup/Function.

### Changed files

- `examples/replenishment/__main__.py` — chẩn đoán biên cho cả bốn lệnh (184 insertions, 34 deletions; 186 → 338 dòng, dưới ngân sách 800)
- `artifacts/sprint-44/S44-T01/attempt-1.md` — record này

Không chạm `src/`, logic nghiệp vụ S43 (`runtime.py`/`binding.py`/`read.py`/`decision.py` chỉ đọc/tái dùng hằng số và hàm sẵn có), docs (T02), plan. Không commit/push.

## Verification

Mọi lệnh chạy bằng `.venv/Scripts/python.exe` từ repo root; DB kiểm chứng ở `.tmp/s44t01/` (scratch trong workspace, đã dọn sau attempt). Không có test pytest nào trong `tests/` tham chiếu replenishment example (đã tìm bằng grep), nên bằng chứng là các ca subprocess thật dưới đây thay vì unit test mới — đúng yêu cầu bằng chứng của dispatch.

### File thiếu / không phải regular file / request key trống

| Ca | Exit | Message (rút gọn) | Quan sát DB |
|---|---|---|---|
| `order --db missing.db --request-key k1` | 2 | `error: database file does not exist: …` + hint tạo fixture | `missing.db` không được tạo (`ls` xác nhận No such file) |
| `read --db missing.db` | 2 | cùng message/hint như trên | không tạo file |
| `order --db <thư mục> --request-key k1` | 2 | `error: database path is not a file: …` + hint `--db` phải là regular file | — |
| `order --request-key "  "` trên fixture hợp lệ | 2 | `error: request key is empty at the order step` + hint | không invoke |

### Sai schema / file không phải SQLite / field sai kiểu

| Ca | Exit | Message (rút gọn) |
|---|---|---|
| `read`/`decide`/`read-order`/`order` trên DB SQLite có bảng lạ (thiếu bảng bound) | 1 | `binding refused for <file> before <read\|decide\|read-order\|ordering>: binding refused: mapping_drift: …` + hint fixture, không seed/reset/migrate |
| Cả bốn lệnh trên file rác `not a database at all` | 1 | `could not be checked at the binding step before …: file is not a database` + hint file SQLite hợp lệ/không bị giữ khoá — không còn traceback (baseline: `sqlite3.DatabaseError` traceback) |
| `read`/`decide` khi `on_hand='abc'` | 1 | `<read\|decide> failed for <file> at the <read\|decide> step: product 'product-1' has no readable 'on_hand' value.` + hint fixture (baseline: traceback `ValueError`) |

### Ghi thất bại (trigger abort) và key-misuse thật

- Trigger `BEFORE INSERT ON purchase_orders … RAISE(ABORT, 'sabotage-marker-do-not-leak')` rồi `order --request-key trig9`: **exit 1**, `error: order write refused for …: DENIED: invoke request was refused by the engine gate.` + hint đối chiếu ledger; **marker của trigger không xuất hiện trong output** (không secret/lộ chi tiết sabotage). Observer SQLite độc lập: `request_ledger` 0 row, `purchase_orders` 0 row — không có đơn nào được báo thành công giả, và hint không còn khẳng định sai về key đã lưu.
- Key-misuse thật: đặt đơn thành công với key `flow1`, đổi `on_hand` để intent khác rồi chạy lại cùng key: **exit 1**, `DENIED: the request key and intent do not match the stored result.` + đúng hint key-misuse cũ. Observer: ledger đúng 1 row `COMMITTED`, `purchase_orders` đúng 1 row (quantity 7) — engine semantics giữ nguyên.

### UNKNOWN — khoá SHARED giữ suốt commit (tiến trình ngoài giữ `BEGIN` + SELECT 30s)

```
error: order outcome UNKNOWN for .tmp\s44t01\unk4.db: UNKNOWN: the commit outcome was not confirmed; reconcile before retrying.
hint: UNKNOWN means neither confirmed committed nor confirmed refused; do not retry with a new key — reconcile the original key, intent and scope against the stored ledger and purchase orders first, and only then retry with that same key and intent
exit=1
```

Observer sau ca: ledger 0 row, purchase_orders 0 row trong lần chạy này (commit bị chặn exclusive bởi SHARED lock) — CLI vẫn trung thực giữ nhãn UNKNOWN của engine thay vì tự kết luận "không commit"; đường retry đúng là đối chiếu rồi cùng key/intent. Đối chứng phân biệt bước: với khoá EXCLUSIVE giữ 30s, `order`/`read` dừng ngay tại preflight — `database file … could not be checked at the binding step before ordering: database is locked`, exit 1, không invoke, không nhãn UNKNOWN.

### Readback sabotage sau commit

- Trong tiến trình (script scratch tại `.tmp/s44t01/readback_probe.py`, đã xoá sau attempt): `place_order` thật commit đơn, `read_purchase_order` bị thay bằng hàm ném `LookupError("sabotaged readback")`:
  - exit **1**, stdout rỗng, stderr: `error: order <id> was committed but could not be read back from …: sabotaged readback` + hint đơn đã committed, sửa file/link data và retry `read-order`, không đặt đơn mới.
  - Observer: ledger `('rb-sabotage', 'COMMITTED')`, đúng 1 purchase_order (quantity 7) — row thật đã commit nhưng CLI không báo thành công.
  - Sau khi gỡ sabotage, `read-order` cùng id trả **exit 0** với JSON đầy đủ field đã đọc lại.
- Ngoài tiến trình: xoá supplier đích (FK off phía observer) rồi `read-order` cùng id đã commit: **exit 1**, `error: purchase order '<id>' could not be read from …: the link edge state is inconsistent.` — message readback riêng, không lẫn lỗi ghi.

### Hồi quy thành công

- `order` trên fixture mới: exit 0, JSON readback đầy đủ; chạy lại cùng key/intent: exit 0 kèm dòng `replay: stored result returned …`, vẫn đúng 1 row.
- `read` trên fixture: exit 0. `decide` không shortage: exit 0; `order` khi không có shortage: exit 1 với hint `decide` (không phải lỗi ghi).

### Tĩnh phạm vi chạm

```
.venv\Scripts\python.exe -m ruff check examples/replenishment/__main__.py
.venv\Scripts\python.exe -m ruff format --check examples/replenishment/__main__.py
.venv\Scripts\python.exe -m pyright examples/replenishment/__main__.py
```

Kết quả: `All checks passed!` · `1 file already formatted` · `0 errors, 0 warnings, 0 informations`.

### Targets versus observations

| Tiêu chí dispatch | Quan sát |
|---|---|
| File thiếu/sai schema → exit≠0 + bước lỗi + gợi ý, không secret | exit 2 (thiếu/không-phải-file/key trống) hoặc 1 (binding/không-phải-SQLite) với bước "binding … before <lệnh>" + hint fixture/file hợp lệ; không tạo lại file thiếu |
| Ghi bị từ chối → non-success đúng bước | Trigger abort: exit 1 "order write refused", observer 0 row, marker sabotage không lộ |
| UNKNOWN giữ UNKNOWN + hướng dẫn tường minh, không retry mù, không lẫn ghi/readback | SHARED-lock ca: exit 1 giữ nguyên nhãn/detail UNKNOWN của engine + hint đối chiếu cùng key/intent trước khi retry; EXCLUSIVE-lock dừng ở binding trước invoke, không bị gán UNKNOWN |
| Readback sau commit → message riêng | Sabotage trong tiến trình và xoá supplier ngoài tiến trình: exit 1, message "was committed but could not be read back" / "could not be read", row đã commit vẫn nguyên ở observer |
| Giữ nguyên ngữ nghĩa engine, không catch-all | Chỉ bắt exception cụ thể ở biên; hint key-misuse chỉ khi detail đúng `KEY_MISUSE_DETAIL`; thành công/replay giữ nguyên |
| ruff + format --check + pyright phạm vi chạm | Cả ba pass (trích dẫn ở trên) |

### Doc-sync scan

- Thay đổi user-visible trong phạm vi chỉ gồm `__main__.py` + record này. Không cập nhật README/CHANGELOG/quickstart: dispatch giới hạn file ở `__main__.py`, dành docs cho T02, Main gom commit/docs cuối sprint — đã ghi nhận để Main xử lý khi gom, không phải follow-up bị che giấu.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

- Không có finding mở trong phạm vi. Hai lưu ý trung thực cho reviewer:
  - Các runner trong `read.py`/`decision.py` (ngoài phạm vi file) vẫn tự in một số message binding/Lookup của riêng chúng; ở đường CLI qua `__main__.py` thì preflight ở biên chạy trước nên message binding của runner chỉ còn là đường dự phòng khi file đổi trạng thái giữa preflight và read — hành vi này có chủ ý và không mâu thuẫn nhãn bước.
  - Ca UNKNOWN qua khoá thật nhạy với thời gian (holder phải giữ SHARED qua hết busy-wait của commit); lần thử đầu với holder 14s cho kết quả commit thành công sau khi khoá nhả (exit 0, không phải lỗi của CLI) — bằng chứng UNKNOWN dùng holder 30s như ghi ở trên.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
