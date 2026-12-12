# Task Result: S44-T03

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T03 — nghiệm thu hành trình trên bản cài sạch (route L+R): 1 lượt quickstart trên checkout sạch + 1 lượt wheel non-editable, tái hiện tiêu chí S44 từ dữ liệu mới, chỉ bằng chứng (không đổi mã nguồn/tài liệu). Không hỏi role.
**Attempt:** 1 (A1)
**Dispatch:** D-S44-T03-A1, parent ROOT; task_key `S44|T03|Accept|1`; review cycle R-S44-T03 round 1 theo sau

## Worker Result

### Route

- **Workflow and required gates:** light + review (L+R); evidence review R-S44-T03 do Main giao sau `ready_for_review`; không checkpoint trong attempt này
- **Assigned role:** worker
- **Selection reason:** assigned route L+R của dispatch
- **Relevant history refs:** S44-T01 (`artifacts/sprint-44/S44-T01/attempt-1.md`) chẩn đoán biên CLI, S44-T02 (`artifacts/sprint-44/S44-T02/attempt-1.md`) onboarding/guide, tiêu chí trong `docs/sprint-plans/sprint-44.md` và guide `docs/dev/replenishment-quickstart.md`. `routing_refs`: none (không có ref dispatch-known ngoài brief)

### Candidate revision và phạm vi bằng chứng

- `HEAD` (main) = `cd16e58075ecbb7f27a6990b4327155ade4e408d`; worktree ứng viên gồm diff chưa commit của T01/T02 (sáu file: `CHANGELOG.md`, `README.md`, `docs/dev/README.md`, `docs/dev/replenishment-quickstart.md`, `docs/sprint-plans/sprint-44.md`, `examples/replenishment/__main__.py`), `git diff | sha256sum = 113526e0f30e272107ff12f75ce6c6d60247574d4ea0ffbb3781bda9e328d072`. Mã candidate chính là bản có trong worktree này — không phải HEAD trần trước T01/T02.
- Lượt L chạy trong **bản sao sạch** `.tmp/s44t03/checkout/` tạo từ `git ls-files` (chỉ file tracked, đọc nội dung worktree hiện hành) bằng tar pipe; bản sao không có `.git`, không có `.venv` sẵn (`NO_VENV_IN_COPY`, `NO_GIT_IN_COPY`); `examples/replenishment` trong bản sao khớp worktree từng file trừ `__pycache__` (sha256 `__main__.py` cả hai phía: `1c62a13ba3a10cd9fb5d2957f52944fafec4c1f83a8c032b3a2dab5da7dc6484`).
- Lượt R: wheel build từ đúng bản sao sạch đó; example stage lấy từ cùng bản sao (diff sạch, xem dưới). Staging nằm trong scratch `.tmp/` của repo theo fallback của tiêu chí 2 trong plan S44 ("Nếu dùng vùng staging trong scratch repo theo quyền hiện có... ghi rõ phạm vi bằng chứng") và quy tắc workspace `.tmp/`; cwd staging biệt lập `.tmp/s44t03/wheel-stage/`, không có `src`/`codology` trong stage, `PYTHONPATH` unset khi chạy. Không ghi gì ra ngoài checkout trong các lượt đo cuối (xem sự cố đường dẫn tự gây ở cuối record).
- Mọi scratch `.tmp/s44t03/` đã xoá sau attempt; raw log + script runner giữ ở `logs/` cạnh record này (`candidate.txt`, `L-sync.log`, `L-journey.log`, `L-order1.json`, `R-build.log`, `R-journey.log`, `R-order1.json`, `runL.sh`, `runR.sh`).

### Route L — quickstart trên checkout sạch

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".tmp/quickstart/venv"   # trong bản sao sạch
uv sync --locked --no-dev --extra host                  # exit 0 (L-sync.log)
uv run --locked --no-dev --extra host python -m examples.replenishment.fixture --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev --extra host python -m examples.replenishment read --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev --extra host python -m examples.replenishment decide --db .tmp/quickstart/replenishment.sqlite
uv run --locked --no-dev --extra host python -m examples.replenishment order --db .tmp/quickstart/replenishment.sqlite --request-key s44t03-accept-1
uv run --locked --no-dev --extra host python -m examples.replenishment read-order --db .tmp/quickstart/replenishment.sqlite --order-id <id từ order>
# replay: chạy lại nguyên lệnh order cùng --request-key
```

Ghi chú cờ: dispatch ghi tắt `sync --locked --no-dev`; guide mục 1 bắt buộc thêm `--extra host` ở sync và mọi `uv run` (runtime đi qua `codology.host.read`, import `argon2-cffi` trong extra `host`) — lượt này chạy đúng guide.

| Bước | Exit | Quan sát (log `L-journey.log`) |
| --- | --- | --- |
| sync | 0 | CPython 3.13.17; tạo venv mới `.tmp/quickstart/venv` trong bản sao; 5 gói gồm `codology==0.1.0` build từ bản sao |
| fixture | 0 | `created fixture database: .tmp\quickstart\replenishment.sqlite` |
| read | 0 | `product-1` 3/10, `product-2` 12/10, cả hai `warehouse-1`/`supplier-1` (JSON) — khớp guide mục 4 |
| decide | 0 | `product-1` quantity 7 / `thiếu hàng`, `product-2` quantity 0 / `đã đủ` — khớp guide mục 5; observer độc lập (sqlite `mode=ro`, python hệ thống ngoài venv) ngay sau decide: `purchase_orders: 0`, `request_ledger: 0` — decide không ghi |
| order (key `s44t03-accept-1`) | 0 | JSON đơn `id=41985d44e3c96dfd90849a779867ca57`, `quantity` 7, `request_key` đúng key; file `L-order1.json` |
| read-order | 0 | JSON trùng khớp từng field với order (`MATCH` bằng đối chiếu JSON trong script) |
| replay (nguyên lệnh order) | 0 | dòng đầu `replay: stored result returned for request key 's44t03-accept-1' (order 41985d44e3c96dfd90849a779867ca57)`; observer sau replay: `purchase_orders: 1`, `request_ledger: 1`, row `('lab', '41985d44e3c96dfd90849a779867ca57', 'product-1', 7, 's44t03-accept-1')`, ledger `lab-orderer` / `replenishment.create_purchase_order` / `COMMITTED` — không phát sinh đơn/ledger mới |

Ca lỗi mẫu trên file riêng (Route L):

| Ca | Exit | Message / observer |
| --- | --- | --- |
| `order` trên DB thiếu | 2 | `error: database file does not exist: ...` + hint `fixture`; file không được tạo (`MISSING_FILE_NOT_CREATED`) |
| `order --request-key "  "` | 2 | `error: request key is empty at the order step` + hint truyền key không rỗng |
| `read` trên file SQLite rỗng (sai schema) | 1 | `error: binding refused for ... before read: binding refused: mapping_drift: ... 'warehouses' ... does not exist ...` + hint fixture; không traceback |
| Ghi bị từ chối: fixture mới + trigger `RAISE(ABORT)` trên INSERT `purchase_orders`, `order` key mới | 1 | `error: order write refused for ...: DENIED: invoke request was refused by the engine gate.` + hint `no order was reported as placed by this attempt; inspect the stored ledger for this request key before retrying`; observer: `purchase_orders: 0`, `request_ledger: 0` — không báo success, không đơn/ledger nào cho key này |

### Route R — wheel non-editable, cwd/staging biệt lập

```powershell
# trong bản sao sạch:
uv build --wheel --out-dir .tmp/replenishment/dist
uv venv --python 3.13 .tmp/s44t03/wheel-venv
uv pip install --python .tmp/s44t03/wheel-venv/Scripts/python.exe F:/ai-ml/codology/.tmp/s44t03/checkout/.tmp/replenishment/dist/codology-0.1.0-py3-none-any.whl[host]
# stage: copy examples/__init__.py + examples/replenishment/ (trừ __pycache__) vào .tmp/s44t03/wheel-stage/
# chạy với cwd = wheel-stage, PYTHONPATH unset, bằng interpreter của wheel-venv:
<wheel-venv>/Scripts/python.exe -m examples.replenishment.fixture --db data/replenishment.sqlite
<wheel-venv>/Scripts/python.exe -m examples.replenishment read --db data/replenishment.sqlite
<wheel-venv>/Scripts/python.exe -m examples.replenishment decide --db data/replenishment.sqlite
<wheel-venv>/Scripts/python.exe -m examples.replenishment order --db data/replenishment.sqlite --request-key s44t03-wheel-1
<wheel-venv>/Scripts/python.exe -m examples.replenishment read-order --db data/replenishment.sqlite --order-id <id từ order>
# replay: chạy lại nguyên lệnh order cùng key
```

| Hạng mục | Quan sát (log `R-build.log`, `R-journey.log`) |
| --- | --- |
| Build | exit 0; `codology-0.1.0-py3-none-any.whl`, 571207 byte, **sha256 `5f11127a1731f54efd4e6f30e8e13b9281a9dd38dd7a51cd9a0c4c47812ee273`** |
| Env mới | `uv venv --python 3.13` (CPython 3.13.17) exit 0; cài wheel **kèm extra `host`** (`[host]` để runtime có `argon2-cffi`, đúng dependency đã khai trong wheel metadata) exit 0; `uv pip list`: `codology 0.1.0 (from file:///.../codology-0.1.0-py3-none-any.whl)` |
| Import origin | `codology.__file__ = F:\ai-ml\codology\.tmp\s44t03\wheel-venv\Lib\site-packages\codology\__init__.py`; `examples.replenishment.__file__` trong `.tmp\s44t03\wheel-stage\examples\replenishment\__init__.py`; `python_exe` là interpreter của wheel-venv; `sys.path` chỉ gồm stdlib của venv + venv + site-packages (+ cwd stage) — **không có checkout/`src`**; stage không có `src`/`codology` (`NO_SRC_IN_STAGE`, `NO_CODOLOGY_IN_STAGE`); `diff` stage↔checkout `STAGE_EXAMPLES_MATCH` |
| Non-editable | Không có file `.pth` nào trong site-packages của venv (`NO_PTH_FILES`); `direct_url.json` là `{"url":"file:///...whl","archive_info":{}}` — cài từ archive wheel, không phải editable link về checkout/src |
| Journey | fixture/read/decide exit 0 (cùng giá trị read/decide như Route L); observer sau decide 0/0; order key `s44t03-wheel-1` exit 0, `id=8ef46722d50af5dbb1639c564deb9634`, quantity 7; read-order exit 0 `MATCH`; replay exit 0 có dòng `replay:` cùng id; observer sau replay: `purchase_orders: 1`, `request_ledger: 1`, row `('lab', '8ef46722d50af5dbb1639c564deb9634', 'product-1', 7, 's44t03-wheel-1')`, ledger `COMMITTED` |
| Ca lỗi mẫu (file riêng) | Trigger abort như Route L: `order` exit 1 `error: order write refused ... DENIED: invoke request was refused by the engine gate.` + cùng hint kiểm ledger; observer `purchase_orders: 0`, `request_ledger: 0` — lỗi ghi không báo success trên đường wheel |

### Đối chiếu tiêu chí S44

1. **Quickstart checkout sạch** — đạt trong Route L: env uv mới hoàn toàn trong bản sao sạch không `.git`/`.venv`, `sync --locked --no-dev --extra host` exit 0, seed trước, `read`→`decide`→`order`×2 cùng key với replay đúng; không service/credentials/sửa core.
2. **Wheel non-editable cùng revision** — đạt trong Route R: cùng bản sao candidate như Route L, wheel digest + import origin (site-packages của venv mới, `direct_url` archive, không `.pth`) chứng minh không editable và không import từ checkout/`src`; cwd staging biệt lập, example stage cùng revision (diff sạch); cùng entry point và oracle số lượng/ID/ledger như S41–S43; file riêng xác nhận ghi bị từ chối không báo success.
3. **Chẩn đoán lỗi** — tái hiện mẫu đạt: file thiếu (exit 2, không tạo file), schema lệch (exit 1, đúng bước binding, hint fixture, không traceback), key rỗng (exit 2), ghi bị từ chối (exit 1, nhãn write-refused + hint đối chiếu ledger, observer 0/0) trên cả hai route. Các ca UNKNOWN và readback-sau-commit là bằng chứng của T01 trên candidate này và **không** được chạy lại trong T03 — T03 chỉ khẳng định các ca mẫu ở trên, không suy rộng.

### Sự cố đường dẫn trong quá trình chạy (đã xử lý, không thuộc kết quả đo)

Lượt R đầu tiên truyền đường dẫn dạng `/f/...` cho `uv` dùng native Windows đọc thành đường dẫn tương đối nên tạo venv lạc tại `F:\f\ai-ml\codology\.tmp\s44t03\wheel-venv` (ngoài repo). Đã xoá đúng cây venv lạc đó (thư mục sẵn có `F:\f\ai-ml\awesome-swe` không đụng tới), kiểm chứng `NO_STRAY_VENV`, rồi chạy lại Route R bằng đường dẫn tương đối trong repo (`.tmp/s44t03/wheel-venv`) và interpreter dạng Windows — toàn bộ bằng chứng Route R ở trên là của lượt chạy lại sạch này. Lượt đo cuối không ghi ra ngoài checkout.

### Changed files

Chỉ trong `artifacts/sprint-44/S44-T03/`: `attempt-1.md` này và `logs/` (candidate, L-sync, L-journey, L-order1.json, R-build, R-journey, R-order1.json, runL.sh, runR.sh). Không đổi src/examples/docs/plan. Scratch `.tmp/s44t03/` và các bản sao/venv/DB của hai lượt đã xoá sau attempt.

## Verification

Đã chạy thật cả hai lượt ở trên bằng subprocess/uv thật trên dữ liệu mới (key `s44t03-accept-1` và `s44t03-wheel-1`, DB seed mới từng lượt); không có pytest nào được chạy hay thêm trong T03 — đúng phạm vi "chỉ bằng chứng" của dispatch. Mọi exit/output/observer trích từ `logs/L-journey.log` và `logs/R-journey.log` (mỗi lệnh có exit ghi cạnh output). Doc-sync scan: không có thay đổi user-visible ngoài artifacts nên không cập nhật README/CHANGELOG/guide trong T03.

### Targets versus observations

- Mục tiêu hành trình L: fixture→read→decide→order→read-order→replay + observer + lỗi mẫu — quan sát: mọi exit như bảng; read-order `MATCH`; replay không thêm row.
- Mục tiêu hành trình R: cùng hành trình bằng interpreter env mới từ wheel — quan sát: import origin trong site-packages, digest `5f11127a…`, exit/MATCH/replay/observer như bảng; không tách import hay fail hành trình nên không thuộc nhánh blocked.
- Không có tiêu chí nào trong phạm vi dispatch bị hạ xuống; giới hạn khẳng định tiêu chí 3 đã ghi ở trên.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

- Không có finding mở trong phạm vi. Hai ghi chú trung thực cho reviewer:
  - Route L dùng `uv sync` của project nên `codology` trong bản sao sạch resolve từ `src` của bản sao đó (đúng bản chất quickstart từ checkout); bằng chứng non-editable/không-import-từ-checkout thuộc Route R.
  - Staging Route R nằm trong scratch `.tmp/` của repo (fallback plan S44 tiêu chí 2), không phải thư mục ngoài repo do Main cấp — cwd biệt lập và import origin đã chứng minh không kéo checkout/`src` vào import path.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
