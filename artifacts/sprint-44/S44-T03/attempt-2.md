# Task Result: S44-T03 — Round 2 (R-S44-T03 round 2)

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T03 — nghiệm thu hành trình trên bản cài sạch (route L+R), vòng 2 theo gate R-S44-T03 r1 `changes_requested`: sửa expected output guide mục 4/5 thành JSON đúng CLI, bỏ `--extra host` khỏi guide (decouple T03a), và re-acceptance đầy đủ cả hai lượt trên tip mới (T03a/T03b) từ dữ liệu mới. Không hỏi role.
**Attempt:** 2 (A2, tiếp nối A1; `attempt-1.md` không bị sửa theo chỉ đạo Main)
**Dispatch:** parent ROOT, task_key `S44|T03|Accept|1`; round 2 mặc định theo evidence-review cycle, không tự mở round 3

## Worker Result

### Route

- **Workflow and required gates:** light + review vòng 2 (L+R); kết thúc `ready_for_review` cho R-S44-T03 round 2
- **Assigned role:** worker (attempt A1 tiếp tục)
- **Relevant history refs:** `attempt-1.md` (vòng 1) và gate R-S44-T03 r1 do Main chuyển tiếp; T03a decouple (env thuần không cần host extra) và T03b checkpoint là nền của tip mới. `routing_refs`: none

### Sửa lỗi từ gate r1

**Fix 1 (MEDIUM) — expected output mục 4/5 sai định dạng.** Vòng 1 khẳng định output `read`/`decide` "khớp guide mục 4/5" là **sai**: CLI in JSON (`examples/replenishment/read.py:146` `render_report` dùng `json.dumps(..., indent=2)`; `decision.py:121` `render_proposals` tương tự với `ensure_ascii=False`), còn khối expected trong guide khi đó là text dạng `products:`/`proposals:`. Claim đó bị rút lại tại record này (`attempt-1.md` giữ nguyên theo chỉ đạo không ghi đè, nhưng không còn giá trị khẳng định). Đã sửa guide: bảng lớp ở đầu bài ("in khối text") và câu "Output kỳ vọng" ở mục 4/5 nay đều ghi JSON object; hai khối expected được thay bằng JSON in đẹp indent-2 lấy từ output live của code hiện hành (đối chiếu ở Verification: cả hai khối khớp **từng ký tự** với `json.dumps` indent-2 của output live, và khớp parsed).

**Fix 2 (LOW, decouple) — bỏ `--extra host` khỏi guide.** Mọi lệnh trong guide (`uv sync --locked --no-dev ...` và mọi `uv run --locked --no-dev python ...` ở các mục 1, 2, 4, 5, 6, 7, gồm cả lệnh observer `python -c` trong mục 6) nay không còn `--extra host`. Đoạn mục 1 vốn tuyên bố cờ này "bắt buộc ở mọi lệnh `uv run`" đã được thay bằng ghi chú trung thực: đường runtime hiện tại không đi qua `codology.host.read` nên không cần extra; extra `host` trước đây được dùng vì ví dụ từng import `argon2-cffi` qua đường host read. Kiểm chứng trong code: các module của `examples/replenishment/` chỉ import `codology` lõi/actions/adapters/read — không import `codology.host`, không import `argon2` trực tiếp. Từ khóa `--extra host` còn đúng một lần duy nhất trong guide, ở chính ghi chú lịch sử này. Không còn cụm "khối text" nào trong guide.

### Candidate của vòng 2

- `HEAD` = `e79022a9cf7de537aaad5b05c5f5ad96339ab36f` (`test(function): cover portable Function gate and document it`, trên `372f885 feat(actions): add portable Function gate module and root exports`, trên `cd16e58` của vòng 1).
- Worktree ứng viên tại thời điểm đo: HEAD trên cộng diff chưa commit của T01/T02/T03a (gồm `examples/replenishment/__main__.py`, `decision.py`, `model.py`, các docs và lần sửa guide của vòng 2 này); `git diff | sha256sum = 20a70e6220c1a5c668ea5653178318a2a431d1b2047604d43c31d8f0f1b69356` (digest này tính **sau** khi sửa guide, tức gồm cả Fix 1/Fix 2). File untracked `tests/test_replenishment_example_portable.py` không nằm trong bản sao đo (không thuộc journey/wheel) — ghi nhận để reviewer đối chiếu, không ảnh hưởng hành trình.
- Bản sao sạch `.tmp/s44t03r2/checkout/` từ `git ls-files` như vòng 1: không `.venv`, `examples/replenishment` và guide khớp worktree từng file (`EXAMPLES_MATCH`, `GUIDE_MATCH`). Scratch đã xoá sau attempt; log/script ở `logs2/`.

### Route L — checkout sạch, env thuần không extra (theo guide đã sửa)

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".tmp/quickstart/venv"   # trong bản sao sạch
uv sync --locked --no-dev                               # exit 0, chỉ cài codology (1 package, không còn argon2/cffi)
uv run --locked --no-dev python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment decide --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev python -m examples.replenishment order --db .tmp/quickstart/replenishment.sqlite --request-key s44t03r2-accept-1
uv run --locked --no-dev python -m examples.replenishment read-order --db .tmp/quickstart/replenishment.sqlite --order-id <id từ order>
# replay: chạy lại nguyên lệnh order cùng --request-key
```

| Bước | Exit | Quan sát (`logs2/r2-L-journey.log`, `r2-L-sync.log`) |
| --- | --- | --- |
| sync | 0 | CPython 3.13.17, venv mới trong bản sao; `Installed 1 package ... codology==0.1.0` — env thuần không extra |
| fixture / read / decide | 0 / 0 / 0 | read: product-1 3/10, product-2 12/10 (JSON); decide: 7/`thiếu hàng`, 0/`đã đủ` (JSON) — **khớp đúng hai khối JSON trong guide đã sửa** (Verification bên dưới) |
| observer sau decide | 0 | `purchase_orders: 0`, `request_ledger: 0` |
| order (`s44t03r2-accept-1`) | 0 | `id=258f875c40d724a03bfa19d3b5c00c6d`, quantity 7 |
| read-order | 0 | `MATCH` với JSON của order |
| replay | 0 | dòng `replay: stored result returned for request key 's44t03r2-accept-1' (order 258f875c…)`; observer: 1 PO / 1 ledger `COMMITTED`, không thêm row |

Ca lỗi mẫu (file riêng, Route L): DB thiếu → exit 2 + hint fixture, file không được tạo; request-key trắng → exit 2 ở order step; file SQLite rỗng → exit 1 `binding refused ... mapping_drift` ở bước read + hint fixture; ghi bị từ chối bằng trigger `RAISE(ABORT)` → exit 1 `order write refused ... DENIED` + hint đối chiếu ledger, observer 0/0.

### Route R — wheel MỚI non-editable trên tip mới

```powershell
# trong bản sao sạch của vòng 2:
uv build --wheel --out-dir .tmp/replenishment/dist
uv venv --python 3.13 .tmp/s44t03r2/wheel-venv
uv pip install --python .tmp/s44t03r2/wheel-venv/Scripts/python.exe F:/ai-ml/codology/.tmp/s44t03r2/checkout/.tmp/replenishment/dist/codology-0.1.0-py3-none-any.whl
# stage examples cùng candidate vào .tmp/s44t03r2/wheel-stage/, cwd=stage, PYTHONPATH unset:
<wheel-venv>/Scripts/python.exe -m examples.replenishment.fixture --db data/replenishment.sqlite
<wheel-venv>/Scripts/python.exe -m examples.replenishment read --db data/replenishment.sqlite
<wheel-venv>/Scripts/python.exe -m examples.replenishment decide --db data/replenishment.sqlite
<wheel-venv>/Scripts/python.exe -m examples.replenishment order --db data/replenishment.sqlite --request-key s44t03r2-wheel-1
<wheel-venv>/Scripts/python.exe -m examples.replenishment read-order --db data/replenishment.sqlite --order-id <id từ order>
# replay: chạy lại nguyên lệnh order cùng key
```

| Hạng mục | Quan sát (`logs2/r2-R-build.log`, `r2-R-journey.log`) |
| --- | --- |
| Wheel mới | build exit 0; `codology-0.1.0-py3-none-any.whl` 577479 byte (khác vòng 1 vì code đã đổi), **sha256 `a10f534eb4db9abfc45c7b9630a4ed9a2a0c268b79dd5d0882d04887b74cfeb8`** |
| Cài đặt | venv 3.13.17 mới exit 0; `uv pip install <wheel>` **không kèm `[host]`** exit 0, `Installed 1 package` (chỉ `codology==0.1.0`); `uv pip list` chỉ có codology |
| Import origin | `codology.__file__` trong `wheel-venv\Lib\site-packages\codology\__init__.py`; `examples_file` trong `wheel-stage`; `sys.path` không chứa checkout/`src`; `STAGE_EXAMPLES_MATCH`; không `.pth` editable, `direct_url.json` là archive của file wheel |
| Journey | fixture/read/decide/order/read-order/replay đều exit 0; order `id=33ca44f6a50048e7c3332047c16c78c1`, read-order `MATCH`, replay có dòng `replay:` cùng id; observer sau decide 0/0, sau replay 1 PO/1 `COMMITTED` |
| Ca lỗi mẫu (file riêng) | Trigger abort: `order` exit 1 `order write refused ... DENIED` + hint kiểm ledger; observer 0/0 — trên đường wheel, ghi bị từ chối không báo success |

### Verification

- Đối chiếu guide↔live (đoạn kiểm cuối, không ghi log riêng): parse hai khối ```json trong guide và output live `read`/`decide` của Route L vòng 2 — parsed bằng nhau (`read MATCH`, `decide MATCH`) và **văn bản khớp tuyệt đối** với `json.dumps(indent=2)` của output live (`read text exact: True`, `decide text exact: True` với `ensure_ascii=False` cho decide như code). Đây là cơ sở của Fix 1, thay cho claim sai của vòng 1.
- Mọi lệnh hai lượt chạy thật từ dữ liệu mới (key `s44t03r2-accept-1`, `s44t03r2-wheel-1`) với exit ghi cạnh output trong `logs2/r2-L-journey.log` / `r2-R-journey.log`; observer độc lập sqlite `mode=ro` bằng python hệ thống ngoài cả hai env.
- **UNKNOWN và readback-sau-commit không được chạy lại ở vòng 2** — viện bằng chứng T01 trên cùng đường CLI (`artifacts/sprint-44/S44-T01/attempt-1.md`) như chỉ đạo dispatch; record này không nhận đã tái hiện hai ca đó.
- Không chạy pytest trong T03 (phạm vi chỉ bằng chứng + sửa guide); doc-sync scan: thay đổi user-facing của vòng 2 là chính guide đã sửa trong phạm vi được giao; CHANGELOG đã có mục quickstart của T02 cho cùng đường này, không thêm dòng mới cho lần sửa định dạng/gỡ cờ này.

### Targets versus observations

- Fix 1: mục tiêu guide nêu đúng JSON CLI — quan sát: hai khối khớp tuyệt đối output live; claim vòng 1 rút lại tường minh.
- Fix 2: guide không còn lệnh nào dùng `--extra host`, mục 1 hết yêu cầu bắt buộc, còn một ghi chú lịch sử trung thực — quan sát: grep chỉ còn 1 lần ở ghi chú đó; cả hai lượt đo không extra đều exit 0 (sync/cài đặt chỉ 1 package) chứng minh env thuần.
- Re-acceptance tip mới: cả hai lượt đầy đủ trên candidate `e79022a`+diff gồm guide fix — quan sát như hai bảng; không có bước nào fail, import tách bạch, wheel digest mới khác vòng 1.

### Changed files

- `docs/dev/replenishment-quickstart.md` — Fix 1 (khối expected JSON mục 4/5 + hai dòng bảng lớp + câu Process kỳ vọng) và Fix 2 (bỏ `--extra host` khỏi mọi lệnh, viết lại câu mục 1). Đây là mở rộng phạm vi vòng 2 do Main/owner giao, ngoài phạm vi "không đổi tài liệu" của vòng 1.
- `artifacts/sprint-44/S44-T03/attempt-2.md` và `logs2/` (`candidate.txt`, `r2-L-sync.log`, `r2-L-journey.log`, `r2-L-order1.json`, `r2-R-build.log`, `r2-R-journey.log`, `r2-R-order1.json`, `runL2.sh`, `runR2.sh`). `attempt-1.md` và `logs/` của vòng 1 giữ nguyên, không sửa.
- Không đổi src/examples/plan trong vòng 2. Scratch `.tmp/s44t03r2/` đã xoá; không commit/push (Main gom cuối sprint).

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

- Không có finding mở trong phạm vi vòng 2. Ghi chú cho reviewer: untracked `tests/test_replenishment_example_portable.py` (của T03a) không nằm trong bản sao đo vì chỉ copy file tracked — không liên quan journey/wheel (wheel chỉ đóng gói `src/codology`); staging Route R vẫn là scratch `.tmp/` trong repo theo fallback của plan như vòng 1, cwd/import-origin đã chứng minh trong log.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
