# Task Result: S43-T04

**Sprint:** Sprint 43
**Task and acceptance criterion:** S43-T04 — trình diễn replay của request key (route L+R): cùng lệnh `order` là đường retry, cùng key+intent trả kết quả đã lưu giữ nguyên ID và hiển thị rõ replay; guide ghi cách giữ nguyên intent/scope/key và phân biệt replay / key mismatch / outcome chưa rõ (UNKNOWN), không hướng dẫn retry mù cho UNKNOWN. Bằng chứng: chạy lại cùng lệnh ở process mới → cùng ID, số đơn + ledger không đổi; cùng key + intent khác qua invoke thật → bị từ chối, row/ledger không đổi; chứng cứ gián tiếp phải ghi rõ là suy luận.
**Attempt:** 1 (A1)
**Dispatch:** D-S43-T04-A1, parent ROOT; task_key `S43|T04|Replay|1`
**Review cycle / round:** R-S43-T04 round 1 (`ready_for_review` ở cuối record này)

## Worker Result

### Route

- **Workflow and required gates:** light (route L) + evidence review R-S43-T04 round 1 theo sau; không checkpoint, không commit/push (Main gom cuối sprint)
- **Assigned role:** worker
- **Selection reason:** assigned route L+R của dispatch; T02 (order+ledger) + T03 (readback) đã xong và tái dùng nguyên vẹn
- **Relevant history refs:** `artifacts/sprint-43/S43-T02/attempt-2.md` (R-S43-T02 r1 PASS + checkpoint 38b99b0a); `artifacts/sprint-43/S43-T03/attempt-1.md` (readback). `routing_refs`: các ref trên

### Outcome

- **Status:** `ready_for_review` — sẵn sàng cho R-S43-T04 round 1 trên đúng snapshot này
- **Observable result:** `order` hiển thị rõ replay mà không đổi JSON readback của T03: lần chạy lại cùng lệnh ở process mới in dòng `replay: stored result returned for request key '<key>' (order <id>)` trước JSON đơn đã đọc lại, cùng `id`, observer SQLite độc lập thấy số đơn + ledger không đổi (1,1). Cùng key + intent khác qua invoke thật (cả script gọi `invoke_create_order` và CLI sau khi đổi dữ liệu đầu vào trên bản sao) bị từ chối `DENIED`/`KEY_MISUSE`, counts trước/sau không đổi. Nhánh `UNKNOWN` được hiển thị tách bạch (exit 1, stdout rỗng, hint không retry bằng key mới) và guide phân biệt ba tình huống. Không cache/dedup ở CLI: CLI không tự lưu trạng thái nào — nó chỉ đọc ledger có sẵn qua provider lookup của chính order wiring trước khi invoke, rồi để engine quyết định replay/refuse (xem suy luận bên dưới).
- **Remaining criteria:** không còn trong phạm vi. Hai lưu ý chứng cứ ghi ở Verification/Limitations (chưa kích hoạt được UNKNOWN sống; số lần chạy handler là suy luận gián tiếp) — reviewer xét theo đúng các điểm đó.

### Cách hoạt động

- Probe trước invoke (`_stored_committed_result_exists` trong `__main__.py`): tạo order context qua `create_order_context` (public API sẵn có của `runtime.py`), gọi `wiring.provider.lookup(request_scope(principal, CREATE_PURCHASE_ORDER), request_key)` — đúng scoped ledger lookup mà `reconcile` của engine dùng (`src/codology/actions/results.py`). Probe chỉ đọc (kết nối read-only riêng của provider), không mở transaction ghi, không ghi gì. Probe lỗi (binding từ chối/file không đọc được) chỉ nghĩa là "chưa chứng minh được đã lưu" → vẫn chạy invoke bình thường và báo outcome của invoke, không bịa nhãn replay.
- Nếu probe thấy entry `COMMITTED` tồn tại trước invoke và invoke rồi commit (`place_order` trả `OrderReport`), CLI in dòng `replay:` rồi mới in JSON readback nguyên dạng T03. Nếu probe không thấy, output giữ nguyên như T03 (chỉ JSON).
- Phân biệt lỗi theo `OrderRefused.code` (thuộc tính public sẵn có): `UNKNOWN` → message riêng `error: order outcome unknown for ...` + hint giữ nguyên key/intent/scope, không retry bằng key mới, không khẳng định rollback; `DENIED` → giữ message refused của engine + hint dùng lại intent gốc với key đó (key mới chỉ cho đơn thật sự mới); các code khác giữ nguyên hành vi refused cũ. Exit code không đổi (0 thành công đã đọc lại / 1 refused hoặc unknown / 2 file thiếu), stdout rỗng ở mọi nhánh lỗi.
- Guide: thêm mục 6 mới (tạo đơn + retry + bảng ba tình huống replay/mismatch/UNKNOWN), đánh số lại mục cũ 6 thành 7 và cập nhật mọi cross-reference, sửa các câu ở mục 5/Giới hạn vốn nói "chưa có luồng ghi" (nay mâu thuẫn với `order`), thêm hai hàng lỗi `order` vào bảng Lỗi thường gặp. Trong lúc diễn tập guide phát hiện lỗi có từ trước (không phải do thay đổi này): môi trường `--no-dev` như guide cũ không cài được `argon2` mà đường `codology.host.read` import (lệnh `read` cũng chết y hệt, đã đối chứng trực tiếp trước khi sửa) — đã sửa bằng cách thêm `--extra host` vào lệnh sync ở mục 1 và mọi lệnh `uv run` trong guide, kèm giải thích ngắn.

### Changed files (phạm vi của attempt này)

Worktree chứa thêm thay đổi chưa commit của T01–T03 (không thuộc attempt này, không chạm vào). Phần của T04-A1:

- `examples/replenishment/__main__.py` — probe ledger trước invoke + dòng `replay:` khi có kết quả đã lưu; tách message `UNKNOWN`/`DENIED` khỏi refused chung; help của lệnh `order` nêu retry bằng cùng key+intent.
- `docs/dev/replenishment-quickstart.md` — mục 6 mới (order, replay, bảng ba tình huống, intent lifecycle qua CLI tự suy từ đề xuất), renumber mục 7, cập nhật mục 1–3/5/bảng sai sót/Giới hạn cho khớp đường ghi thật, sửa `--extra host` cho mọi lệnh uv.
- `artifacts/sprint-43/S43-T04/attempt-1.md` — record này.

Không chạm `src/`, runtime/binding/read/model của T01–T03 (chỉ đọc/tái dùng public API), plan.

## Verification

### 1. Replay qua hai process mới (đường chính, `.venv` python, DB scratch `.tmp/s43t04/main.db`)

```
run1: ... order --db .tmp/s43t04/main.db --request-key s43t04-replay-1   (exit 0, chỉ JSON, id eccc29fbbf703fcf716d5ad6d250de76, quantity 7, không dòng replay)
run2: ... order --db .tmp/s43t04/main.db --request-key s43t04-replay-1   (exit 0)
  replay: stored result returned for request key 's43t04-replay-1' (order eccc29fbbf703fcf716d5ad6d250de76)
  { cùng JSON từng field như run1 }
observer sqlite3 thuần: purchase_orders=[(eccc29fbbf703fcf716d5ad6d250de76, 7, s43t04-replay-1)]
                       request_ledger=[(s43t04-replay-1, COMMITTED, cb68c1fcacc648768b9e07f3bf76e452)]
                       counts=(1, 1)
```

Khóa mới thật (`s43t04-second-1`) vẫn tạo đơn mới không nhãn replay: id `e259705f351979fc9cc5a81c5f5c011a`, counts thành (2, 2) — nhãn replay không gắn nhầm cho commit mới.

### 2. Key mismatch qua invoke thật (hai đường)

Đường invoke trực tiếp (`invoke_create_order` với `quantity` 8 thay vì 7, cùng key `s43t04-replay-1`, trên DB ở mục 1):

```
attempt: DENIED reason=KEY_MISUSE detail="the request key and intent do not match the stored result." execution=None
counts trước/sau: (1, 1) → (1, 1)
```

Đường CLI trên bản sao: sửa `on_hand` product-1 từ 3 xuống 5 bằng sqlite3 thuần (đề xuất đổi 7→5) rồi chạy lại nguyên lệnh cùng key:

```
exit 1
stderr: error: order refused for ...: DENIED: the request key and intent do not match the stored result.
        hint: this request key is already stored with a different intent; reuse the original intent with this key, or use a new key only for a genuinely new order
counts (1, 1) không đổi; dòng đơn duy nhất vẫn quantity 7
```

### 3. Nhánh UNKNOWN — chỉ kiểm chứng hiển thị, KHÔNG phải outcome UNKNOWN thật

Không kích hoạt được outcome `UNKNOWN` sống từ CLI trong phạm vi cho phép (cần lỗi commit mơ hồ ở tầng provider; không tự chế bằng fake engine). Đã kiểm chứng nhánh hiển thị bằng script tại `.tmp` thay `__main__.place_order` bằng `OrderRefused("UNKNOWN", ...)` (chỉ mô phỏng exception đã được `runtime.place_order` định dạng sẵn từ `attempt.code`): exit 1, stdout rỗng, stderr có `error: order outcome unknown ...` + hint giữ nguyên key/intent/scope và đối chiếu kết quả đã lưu trước khi retry. Đây là bằng chứng cho nhánh trình bày, không phải bằng chứng engine trả UNKNOWN trên đường ghi thật — ghi rõ để reviewer không đọc nhầm. Guide mô tả UNKNOWN theo ngữ nghĩa của `results.py` (`UNKNOWN_DETAIL`, `transaction_failure`) chứ không dẫn output sống.

### 4. Suy luận về "handler không chạy lại" — ghi rõ là gián tiếp

Nhãn `replay:` dựa trên: (a) ledger entry `COMMITTED` đã tồn tại trước invoke (probe), (b) invoke commit và readback cho cùng row. Suy luận: engine chỉ có thể commit trong tình huống đó qua đường `stored_replay`/`duplicate_outcome` tái dựng kết quả từ ledger mà không mở UoW ghi mới (`src/codology/actions/results.py`) — có hai kết quả khả dĩ khác đã loại trừ bằng quan sát: intent khác thì bị `DENIED` (mục 2), và entry chưa tồn tại thì đó là commit mới không nhãn (mục 1, khóa mới). Đối chứng độc lập trong cùng script: invoke cùng intent qua `invoke_create_order` trả `attempt.code=COMMITTED` với `execution.deduplicated=True` (cờ trực tiếp của engine) và counts vẫn (1, 1). Không có bộ đếm số lần handler chạy trong demo và attempt này không khẳng định một con số đo được nào; "không sinh đơn/ledger mới" là quan sát trực tiếp qua observer, "handler không thực thi lại" là hệ quả suy ra từ đường replay của engine + cờ `deduplicated`, không phải phép đo.

### 5. Diễn tập guide theo đúng lệnh (uv, môi trường tách `.tmp/quickstart/venv`)

Chạy đúng chuỗi lệnh mục 1–2 + 6 của guide trên file mới (sync `--locked --no-dev --extra host`, fixture, decide, `order --request-key quickstart-order-1`, `read-order` với id vừa in, chạy lại nguyên lệnh, observer one-liner trong guide): lần đầu id `7858fa855d3a7df9ba6748cc5ff79e71` không dòng replay; `read-order` in JSON trùng khớp; lần hai có dòng `replay:` và cùng id; observer in `purchase_orders: 1` / `request_ledger: 1`. Chạy tiếp mục 7 trên file thứ hai với cùng key: tạo đơn không nhãn replay lần đầu, id vẫn `7858fa...` (identity suy ra từ scope+intent+key, đã sửa câu chữ trong guide cho đúng quan sát này). Lệnh `read` dưới môi trường cũ (thiếu `--extra host`) chết với `ModuleNotFoundError: argon2` — đã đối chứng trước khi sửa guide (lỗi có từ trước ở guide S41/S42, không do thay đổi này); sau sửa, toàn bộ lệnh diễn tập đều exit 0.

### 6. Tĩnh / hồi quy

- `ruff check examples/replenishment/__main__.py` → pass; `ruff format --check` cùng file → pass.
- `pyright` toàn project (`.venv/Scripts/python.exe -m pyright`) → `0 errors, 0 warnings, 0 informations`.
- Không có test tự động nào cho CLI replenishment (đã tìm trong `tests/`: không file/test nào tham chiếu `examples.replenishment` order/readback), nên không thêm test mới cho phần hiển thị này theo kỷ luật test của repo và không chạy suite lớn ngoài phạm vi; đường cũ (`read`, `decide`, `read-order`, order khóa mới) đều đã chạy trực tiếp ở các mục trên làm hồi quy quan sát.

### Doc-sync scan

Guide là nơi sở hữu thay đổi user-visible của T04 và đã cập nhật trong cùng candidate. README/CHANGELOG không nằm trong phân vùng file được gán (giống hệt tiền lệ T02/T03 đã ghi nhận): để Main gom ở cuối sprint — nêu rõ ở đây để không bị tính là việc bị che giấu.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Assigned Gate References

- **Evidence review:** R-S43-T04 round 1 — record này là bằng chứng worker nộp; reviewer viết báo cáo riêng, worker không tự sửa bằng chứng.
- **Frozen-snapshot manifest:** Not required (route L, không checkpoint).
- **Full-route checkpoint:** Not planned.
- **Round outcomes / continuation:** round 1 (đang chờ); vòng 3 chỉ khi Main ủy quyền theo shared procedure.

### Limitations

- UNKNOWN chưa được kích hoạt sống trên đường ghi thật (mục 3) — nhánh hiển thị đã kiểm chứng bằng mô phỏng exception, ngữ nghĩa đối chiếu từ `results.py`.
- Số lần chạy handler không đo trực tiếp được trong demo (mục 4) — suy luận đã nêu rõ cơ sở và đối chứng `deduplicated`.

## Round 2 correction (R-S43-T04 r1 `changes_requested`, advance: false)

Phạm vi mở rộng do Main cấp cho round 2: `docs/dev/README.md`, `CHANGELOG.md`, `examples/replenishment/runtime.py`. `examples/replenishment/__main__.py` **không đổi** trong round 2 — bằng chứng replay/mismatch/UNKNOWN-display ở các mục 1–4 giữ nguyên hiệu lực và không chạy lại theo chỉ thị của Main; phần runtime đổi chỉ là xóa deadweight (đã smoke lại bên dưới).

- **Blocking (docs-sync):** `docs/dev/README.md` — summary quickstart viết lại theo đúng các lệnh hiện có (`fixture`/`read`/`decide`/`order --request-key`/`read-order --order-id`, gồm đọc lại và replay qua request key), bỏ mô tả read-only cũ. `CHANGELOG.md` — thêm đúng 1 bullet đầu mục `[Unreleased] → Added` bằng thuật ngữ người dùng cuối: đường ghi có guard của ví dụ replenishment, tạo một đơn qua Action khai báo trong cùng giao dịch với scoped ledger, đọc lại qua binding mới, replay cùng key+intent giữ nguyên identity kèm dòng `replay:`, cùng key khác intent bị từ chối không thay đổi gì, outcome chưa rõ báo unknown kèm hướng dẫn giữ nguyên key thay vì retry key mới. Không log thông tin nội bộ sprint/attempt.
- **LOW 1:** bullet "Giới hạn lab" trong quickstart nay nêu cả hai principal kèm file:line đã đối chiếu sau khi sửa: `lab-reader` (`READER_IDENTITY`, `binding.py:76`) cho đường đọc; `lab-orderer` (`ORDERER_IDENTITY`, `runtime.py:55`) kèm create permission `replenishment.create_purchase_order.invoke` (`runtime.py:111`) cho đường ghi.
- **LOW 2 (xóa deadweight):** xóa `run_order` và `render_order` khỏi `runtime.py` cùng các import chỉ phục vụ chúng (`json`, `sys`, và `BindingRefused` — sau khi xóa chỉ còn được nhắc trong docstring, giữ lại sẽ thành unused import) và hai mục trong `__all__`. Kiểm chứng: grep `run_order|render_order` trên `examples/ src/ tests/ docs/dev/` không còn tham chiếu nào ngoài `_run_order_with_readback` (tên hàm khác, thuộc `__main__.py`); importer duy nhất của `runtime` là `__main__.py` và nó dùng `OrderRefused`/`create_order_context`/`place_order` — nguyên vẹn. Public API còn dùng (`ORDERER_IDENTITY`, `OrderContext`, `OrderRefused`, `OrderReport`, `create_order_context`, `invoke_create_order`, `place_order`) không đổi chữ ký.
- **Smoke sau xóa (DB scratch mới `.tmp/s43t04/r2.db`, `.venv` python):** `fixture` → `read` ok → `decide` ok → `order --request-key s43t04-r2-1` exit 0 (id `582bf2ab31e0eea95f059bda41d8fe83`, quantity 7) → chạy lại nguyên lệnh in dòng `replay:` cùng id → `read-order` với id đó exit 0 → observer counts (1, 1). (Một lần `read-order` trong lúc smoke báo lỗi do chính script trích xuất id mang thêm ký tự `\r` từ file tee — lỗi của harness kiểm chứng, chạy lại với id sạch exit 0, không phải lỗi sản phẩm.)
- **Tĩnh phạm vi chạm:** `ruff check` + `ruff format --check` trên `runtime.py` và `__main__.py` pass (đã chạy `ruff format` một lần trên `runtime.py` để chuẩn hóa khoảng trắng cuối file sau khi xóa); `pyright` trên hai file → 0 errors.
- **Changed files round 2:** `docs/dev/README.md`, `CHANGELOG.md`, `docs/dev/replenishment-quickstart.md` (LOW 1), `examples/replenishment/runtime.py` (LOW 2), record này. Không commit/push. Kết thúc round 2 ở trạng thái `ready_for_review` (R-S43-T04 round 2).

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
