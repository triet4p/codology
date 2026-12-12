# Task Result: S45-T05

**Sprint:** Sprint 45
**Task and acceptance criterion:** S45-T05 — kiểm ranh giới đọc
whole-set/page (route L+R): hồi quy portable Function trên SQLite +
PostgreSQL thật, giữ typed read có quyền và whole-set/page fail-closed;
observer chứng minh row bị giới hạn tồn tại; ca âm không lộ một phần;
kiểm ổn định nối vào lane phù hợp, PG-lab khai báo rõ, skip không tính
PASS.
**Attempt:** 1 (A1)
**Dispatch:** D-S45-T05-A1, parent ROOT; task_key `S45|T05|Bounds|1`;
agent `S45T05Bounds`

## Worker Result

### Route

- **Workflow and required gates:** route L+R theo dispatch (review
  R-S45-T05 round 1 sau worker; worker kết thúc `ready_for_review`,
  không commit/push — Main gom cuối sprint).
- **Assigned role:** worker
- **Selection reason:** assigned route của dispatch
- **Relevant history refs:** card `docs/sprint-plans/sprint-45.md`
  (T05 + tiêu chí 4: whole-set/page mặc định fail closed, typed read có
  quyền vẫn chạy, SQLite và PostgreSQL có bằng chứng đối chứng);
  phần deferred whole-set trong
  `artifacts/sprint-44/deep-review/P0-DR1.md`; profile selector PASS
  `artifacts/sprint-45/S45-T04/attempt-1.md` (PG harness/SOCKS);
  binding PG `artifacts/sprint-45/S45-T03/attempt-1.md`; lab
  fixture/roles `artifacts/sprint-45/S45-T02/attempt-1.md`.
  `routing_refs`: none

### Outcome

Một scenario runner chạy nguyên vẹn trên cả hai backend thật qua
portable gate (`call_function` + `FunctionReads`): typed read có quyền
pass đúng observer; whole-set, page không grant, page bị revoke giữa
hai trang, dependency không khai báo và thiếu invoke permission đều bị
từ chối `FunctionCallDenied` với đúng thông điệp tĩnh của gate, không
result/count/cursor nào thoát ra ngoài. Không chạm `src/` — core đã
fail-closed sẵn; không cần đổi policy/giao diện core.

Các ca trên mỗi backend (cùng assertion):

| Ca | Kỳ vọng | Kết quả quan sát |
|---|---|---|
| Typed read (`ctx.query(Product)`, count_requested) có grant + invoke | pass, shortage `7`, đúng 2 row được cấp | cả SQLite và PG khớp |
| `ctx.read_set(...)` whole-set | `FunctionCallDenied`, message tĩnh, handler không trả gì | cả hai backend |
| Page typed không grant nào | `FunctionCallDenied`, handler chưa tạo event (0 row/count/page) | cả hai backend |
| Page walk revoke giữa trang 1→2 | `FunctionCallDenied`; trang 1 chỉ ở trong handler (event nội bộ), không result một phần | cả hai backend |
| Query `Warehouse` không khai báo dependency (dù có grant) | `FunctionCallDenied`, không event | cả hai backend |
| Thiếu invoke permission | `FunctionCallDenied` trước khi handler chạy | cả hai backend |

### Observer hai backend (độc lập với governed path)

- **SQLite:** fixture file mới + observer raw SQL (`mode=ro`) đếm
  granted `2`, constrained `2` (một cây product tenant khác, một cây
  scope khác — test tự seed thêm vào fixture), orders `0`, ledger `0`
  trước; sau toàn bộ scenario vẫn `(2, 2, 0, 0)`. Typed read chỉ thấy
  2 row được cấp dù observer chứng minh row bị giới hạn tồn tại.
- **PostgreSQL lab:** observer raw SQL trên connection owner riêng,
  transaction read-only: granted (lab/lab) `2`, other-tenant ≥ 1,
  other-scope ≥ 1, orders `0`, ledger `0` trước; snapshot sau bằng
  đúng trước (toàn bộ đếm không đổi). Chỉ đọc các bảng `repl_lab.*`.

### Lane wiring (khai báo rõ, skip ≠ PASS)

- `scoped` (required, thuộc `default`): thêm đúng một node selector
  `tests/test_portable_read_bounds.py::test_sqlite_portable_function_read_bounds`;
  `expected_collected` 244 → 245, `expected_by_class` thêm module: 1.
- Lane mới opt-in `proof-lab-read-bounds`: chỉ node PostgreSQL của
  cùng file; `former` khai báo env-gated trên `REPL_LAB_PG_URL`, không
  bao giờ thuộc `default`. Đã chạy thật cả hai chiều: có env →
  `status=pass`; không env → test skip và lane runner **fail** đúng
  tên (`1 skipped in a required lane (skip/BLOCKED is not a pass)`,
  exit 1) — skip không bao giờ đọc thành PASS.

### Bằng chứng chạy thật

Secret chỉ qua env `REPL_LAB_PG_URL` của process (file này đã khử bí
mật: không URL/host/password); chạy xong đã unset. Workstation không
có IPv6 route tới endpoint direct IPv6-only của lab (DNS/TCP trực tiếp
thất bại — đã kiểm chứng), nên PG chạy qua forwarder SOCKS như
T02/T03/T04 (`artifacts/sprint-45/S45-T05/run_via_socks.py`, endpoint
PG giữ nguyên direct, không pooler), WARP proxy bật lúc chạy và đã
khôi phục disconnected + mode warp ngay sau.

- PG qua lane runner (bản cuối đóng băng):
  `REPL_LAB_PG_URL=<redacted> uv run --locked --extra postgres python
  artifacts/sprint-45/S45-T05/run_via_socks.py tests/run_tiers.py
  --lane proof-lab-read-bounds` → 1 passed (41.20s),
  `tier lane=proof-lab-read-bounds collected=1 passed=1 failures=0
  errors=0 skipped=0 status=pass`.
- PG không env: `env -u REPL_LAB_PG_URL uv run --locked python
  tests/run_tiers.py --lane proof-lab-read-bounds` → exit 1, xem trên.
- SQLite node (bản cuối): `uv run --locked pytest
  tests/test_portable_read_bounds.py::test_sqlite_portable_function_read_bounds -q`
  → 1 passed.
- `scoped` lane (bản cuối đóng băng): `uv run --locked python
  tests/run_tiers.py --lane scoped` → **245 passed** (93.25s),
  `status=pass` (một lần chạy trước đó trên bản tiền dọn typing cũng
  245 passed; lần tính là lần rerun trên file cuối).
- `uv run --locked python tests/run_tiers.py --check` → mọi lane
  pass, gồm `scoped collected=245` và
  `proof-lab-read-bounds collected=1`.
- `ruff check` + `ruff format --check` + `pyright` trên
  `tests/test_portable_read_bounds.py` và
  `artifacts/sprint-45/S45-T05/run_via_socks.py` → sạch, pyright
  `0 errors` (strict).

Một lần debug trong lúc phát triển: typed read bị denied vì
`QueryPolicy` của test thiếu operation `predicate` mà `query()` luôn
kiểm — lỗi nằm ở harness của test, không phải core; đã sửa policy
trong test và giữ nguyên mọi assertion.

### Changed files

- `tests/test_portable_read_bounds.py` (mới, 445 dòng): bốn probe
  Function khai báo dependency thật trên `Product`, authority
  test-local (grant/policy cấp theo ca, revoke tuỳ biến), scenario
  runner dùng chung hai backend, observer SQLite/PG độc lập.
- `tests/test_tiers.json`: node SQLite vào `scoped` (245) + lane
  opt-in `proof-lab-read-bounds` (1) như trên.
- `artifacts/sprint-45/S45-T05/run_via_socks.py` (139 dòng): harness
  bằng chứng SOCKS (không phải runtime entry; không chứa bí mật) và
  file record này.
- Không chạm `src/`, không chạm `examples/replenishment/*` (các thay
  đổi `examples/` trong worktree là của T04 có trước). Không sửa plan.

### Doc-sync scan

Thay đổi thuần test/lane, không đổi hành vi người dùng, CLI hay
quickstart: không cập nhật README/CHANGELOG. Khai báo lane/env nằm
trong chính `tests/test_tiers.json` (`former`) và docstring của test.

### Commit Status

- **Authorization:** không được ủy quyền commit/push cho worker — Main
  gom cuối sprint; không blanket-stage, không amend.
- **Result:** not attempted

### Unresolved findings

Không có finding mở cho tiêu chí của T05. Giới hạn đã khai báo: lane
PG chỉ chạy khi env `REPL_LAB_PG_URL` + postgres extra hiện diện (và
trên workstation này là qua SOCKS forwarder như các task lab trước);
thiếu env thì lane fail theo tên chứ không PASS. File budget: test
445 dòng ≤ 800; không sprint/phase ID trong code/durable config
(record này và plan là nơi duy nhất mang nhãn task).

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S45-T05 round 1.
