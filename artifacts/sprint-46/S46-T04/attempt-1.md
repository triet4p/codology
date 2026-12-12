# Task Result: S46-T04

**Sprint:** Sprint 46
**Task and acceptance criterion:** S46-T04 — chạy entry P0 với binding
Databricks (route L+R): selector chung `--profile databricks-lab` cho
`read`/`decide` (tái dùng mẫu S45-T04), cùng model/Function/renderer;
`read`/`decide` trên dữ liệu chuẩn/đối chứng khớp observer SQL độc lập
(V0/V1/V2, 0 mutate); ca whole-set/page fail-closed áp lại không lộ dữ
liệu; phân biệt lỗi quyền UC với lỗi binding/warehouse; đường SQLite
không extra giữ nguyên boundary.
**Attempt:** 1 (A1)
**Dispatch:** D-S46-T04-A1, parent ROOT; task_key `S46|T04|Entry|1`
**Agent:** `S46T04Entry` (runtime id), assigned role: worker

## Worker Result

### Route

- **Workflow and required gates:** light + review (L+R) — worker không
  commit/push (Main gom cuối sprint); kết thúc `ready_for_review` cho
  cycle R-S46-T04 round 1.
- **Assigned role:** worker
- **Selection reason:** assigned route của dispatch.
  `routing_refs`: none

### Outcome

`read`/`decide` nay chọn được Databricks qua cùng một CLI, cùng một
handler và cùng một renderer như hai đường sẵn có:

- `--db <file>` (SQLite, không đổi kể cả import khi không extra):
  `read-order` và `order` (ghi) vẫn chỉ đi qua đường này — hai lệnh sau
  không nhận `--profile`.
- `--profile postgres-lab`: giữ nguyên từ S45-T04.
- `--profile databricks-lab` (mới, chỉ `read`/`decide`): binding
  Databricks của S46-T03 trên warehouse lab
  (`codology_lab.repl_lab_fixture`, tenant/scope `lab`), capability chỉ
  `READ_REF` + `LINK`, session read-only; output JSON `products`/
  `proposals` qua đúng renderer/Function của đường `--db`.

Không có renderer/handler riêng theo backend: `DatabricksReadWiring`
cùng giao diện ba thao tác (`read_products`/`warehouse_of`/
`supplier_of`) với hai wiring sẵn có, `read_inventory_from_wiring` và
`decide_wiring` nhận union `FixtureWiring | ReadProfileWiring`, và
transport là Databricks CLI profile `codology-lab` do host cấp — module
`codology` không import SDK nào khi không chọn backend (probe mục
Boundary trong evidence xác nhận `databricks.sql` vắng mặt cả trong
`sys.modules` lẫn môi trường `--no-dev`).

Fail-closed, không fallback âm thầm sang backend khác:

| Tình huống | Kết quả |
|---|---|
| `--profile` tên lạ | argparse từ chối (exit 2, stdout rỗng) |
| `--db` và `--profile` cùng lúc, hoặc không cái nào (`read`/`decide`) | exit 2, nêu `exactly one of --db or --profile` |
| `order` nhận `--profile databricks-lab` | exit 2 (tham số không thuộc parser lệnh ghi) |
| Warehouse không tới được/thiếu CLI (kể cả warehouse id sai) | exit 1, `ProfileRefused` mang tên lớp `WarehouseUnavailable`, stdout rỗng |
| Kết quả warehouse nhiều chunk (manifest `truncated`, còn `next_chunk_*`, hoặc `total_row_count` vượt số row đã trả) | Từ chối nguyên kết quả (`WarehouseUnavailable`), không bao giờ trả chunk đầu một phần (round 2) |
| Nguồn từ chối quyền (transport phân loại) | `PermissionRefused` tách riêng, không đổi thành lỗi warehouse và ngược lại (test phân loại backend-free) |
| Binding lệch catalog/danh tính/mapping | `MappingDrift`/`SessionInvalid` mang nguyên tên lớp trong thông báo, session đóng, không trả dữ liệu một phần |

### Thiết kế phạm vi chạm

- **`examples/replenishment/databricks_profile.py` (mới):** toàn bộ
  profile Databricks của entry — `DatabricksCliExecutor` (host transport:
  mỗi statement là một tiến trình CLI `databricks api post
  /api/2.0/sql/statements --profile codology-lab`, auth không bao giờ
  được đọc/in/lưu ở đây; lỗi nguồn → `PermissionRefused`, lỗi tới được
  warehouse → `WarehouseUnavailable`), `DatabricksReadWiring` (traverse
  từng Link đã khai báo một lần qua session) và
  `bind_databricks_lab_read` (khai báo host theo đúng T03 đã checkpoint:
  nguồn ba phần, warehouse, mapping version, hai Link `one`/source-side;
  caller vật lý của CLI profile được phát hiện qua `current_user()` rồi
  pin làm reader principal của binding).
- **`examples/replenishment/read_profile.py`:** selector dispatch theo
  tên profile (`postgres-lab`/`databricks-lab`), alias dùng chung
  `ReadProfileWiring`; helper field dùng chung hai profile (đổi tên
  `_postgres_*_field` → `_text_field`/`_int_field`).
- **`examples/replenishment/binding.py`:** `ProfileRefused` chuyển sang
  module wiring lab dùng chung (để cả hai profile dùng mà không import
  vòng) và docstring trỏ cả hai profile.
- **`examples/replenishment/__main__.py`:** thêm lựa chọn
  `databricks-lab` cho `read`/`decide`; lỗi binding Databricks phát sinh
  giữa chừng khi đọc được báo exit 1 kèm tên lớp, stdout rỗng (không
  traceback, không JSON một phần).
- **`read.py`/`decision.py`:** chữ ký wiring đổi sang union dùng chung;
  thân handler/render không đổi.
- Không chạm `src/`, không đổi đường ghi `order`/`read-order`, không
  thêm dependency/extra vào `pyproject.toml`.

### Bằng chứng chạy thật (lab-evidence.txt)

Lệnh tái lập (secret chỉ nằm trong CLI profile `codology-lab` của host,
không vào env/file/log của script):

```
uv run --locked --no-dev python artifacts/sprint-46/S46-T04/run_profile_evidence.py
```

Kết quả lượt chạy đầy đủ cuối: **exit 0, RESULT: PASS (39 checks)**,
315.4s; file evidence đã khử bí mật (quét `token/password/secret/
Authorization` chỉ trúng cụm từ "secret-free" trong docstring).

- **Observer trước:** observer SQL viết tay độc lập (SELECT thuần qua
  Statement API, không qua adapter) thấy đúng 2 product ở mỗi cặp
  V0/V1/V2, tồn tại hàng bị giới hạn ngoài cặp được cấp
  (`lab/other=1`, `other/lab=1`, tổng 8 product), `purchase_orders=0`,
  `request_ledger=0`.
- **CLI V0:** `read --profile databricks-lab` và
  `decide --profile databricks-lab` (tiến trình con thật) khớp observer
  từng field (product 3/10 và 12/10, đúng warehouse/supplier đã
  traverse); quantity `7`/`0`, stderr rỗng cả hai lệnh.
- **V1/V2 qua cùng code path CLI dùng** (`bind_read_profile` với
  tenant/scope host của vector): `lab-cp1` (input đổi) và `lab-cp2`
  (Link đổi supplier) — read/decide đều khớp observer từng field.
- **Whole-set/page fail-closed áp lại:** scenario đóng kín trong
  `tests/test_portable_read_bounds.py` (`_exercise`) chạy nguyên vẹn
  trên provider Databricks: typed read có grant PASS (shortage 7, đúng
  2 row được cấp dù observer chứng minh row bị giới hạn tồn tại);
  whole-set, page không grant, page bị revoke giữa hai trang, dependency
  không khai báo và thiếu invoke permission đều bị cổng portable từ chối
  với thông điệp tĩnh, không result/count/cursor nào thoát ra ngoài.
- **Lỗi binding/warehouse (sống):** warehouse sai →
  `WarehouseUnavailable`; reader pin sai → `SessionInvalid`; bảng đã map
  thiếu → `MappingDrift` — ba lớp tách bạch, không trộn.
- **Selector:** profile lạ, `--db`+`--profile`, thiếu selector, `order`
  kèm `--profile databricks-lab` đều exit 2 với stdout rỗng.
- **SQLite song song:** fixture mới, observer `mode=ro` trước/sau vẫn
  `0/0`; JSON `read`/`decide --db` bằng đúng JSON Databricks V0 từng
  field.
- **Không mutate:** observer sau toàn bộ chuỗi chạy bằng đúng snapshot
  trước (cả ba vector và mọi đếm không đổi).
- Hai lượt chạy đầu của chính harness này chết ở lỗi của harness
  (đăng ký module/dataclass khi load test bounds, rồi thiếu
  `importlib.util` trong probe) — đã sửa harness và chạy lại từ đầu;
  chỉ lượt PASS ở trên là bằng chứng tính.

### Quyền Unity Catalog — phần còn lại chưa chứng minh

Ca bị UC từ chối trực tiếp trên nguồn lab **vẫn chưa được chứng minh
sống**, cùng lý do T01/T03 đã ghi: caller của CLI profile là chủ sở hữu
catalog (có quyền rộng), không có principal thứ hai được cấp cho lab, và
cấp/thu đổi grant là quyền của host. Theo quy tắc verdict, thiếu
principal phân biệt bị từ chối là `not evaluated`, không phải `refused`.
Phần đã chứng minh trong task này: executor của profile phân loại
`PermissionRefused` riêng khỏi `WarehouseUnavailable` (test backend-free
mới), thông báo CLI mang nguyên tên lớp, và whole-set/page bị giới hạn
theo grant logic không lộ row nào dù observer chứng minh chúng tồn tại.
Danh tính vật lý của profile là user của CLI profile `codology-lab`
(không phải service principal); grant `lab-reader` là quyền logic của
demo, không thay quyền Unity Catalog và không suy ra quyền đặt đơn.

### Changed files (phạm vi duy nhất của worker)

- `examples/replenishment/databricks_profile.py` (mới)
- `examples/replenishment/read_profile.py`
- `examples/replenishment/binding.py`
- `examples/replenishment/__main__.py`
- `examples/replenishment/read.py`, `examples/replenishment/decision.py`
- `tests/test_replenishment_read_profile.py` (thêm 5 test: xung đột
  selector Databricks, `order` từ chối profile Databricks, phân loại
  lỗi permission/warehouse của transport, từ chối kết quả nhiều chunk,
  thiếu CLI binary fail-closed)
- `tests/test_portable_read_bounds.py` (annotation wiring theo union mới)
- `docs/dev/replenishment-quickstart.md` (mục Databricks trong mục 4)
- `README.md` (câu giới hạn kết quả chạy nhắc thêm entry Databricks lab)
- `CHANGELOG.md` (entry Unreleased/Added)
- `artifacts/sprint-46/S46-T04/run_profile_evidence.py` +
  `lab-evidence.txt` + hồ sơ này

Plan (`docs/sprint-plans/sprint-46.md`) đã có thay đổi của Main trong
worktree từ trước và không thuộc phạm vi worker.

### Verification (đã chạy thật)

- Evidence sống: exit 0, **39 checks PASS** (lệnh ở trên).
- `uv run --locked pytest tests/test_replenishment_read_profile.py
  tests/test_portable_read_bounds.py::test_sqlite_portable_function_read_bounds
  tests/test_databricks_binding.py
  tests/test_replenishment_example_portable.py
  tests/test_import_boundaries.py -q` → **43 passed** (sau round 2).
- `uv run --locked python tests/run_tiers.py --check` → mọi lane pass
  (gồm `scoped collected=245 expected=245`,
  `proof-lab-read-bounds collected=1`); test selector mới không nằm trong
  lane nào có đếm kỳ vọng nên không đổi `test_tiers.json`.
- `ruff check` + `ruff format --check` + `pyright` trên 8 file chạm →
  sạch, pyright `0 errors` (strict).
- Kích thước file: lớn nhất trong phạm vi chạm 559 dòng (`binding.py`),
  dưới ngân sách 800; không có định danh phase/sprint trong code mới.

### Docs scan

Hành vi người dùng mới (profile `databricks-lab` trên CLI chung) có
trong cùng thay đổi: mục "Đọc qua profile Databricks lab" trong
quickstart (phân biệt hai tên profile, identity vật lý/logic, bảng phân
loại lỗi) và entry `CHANGELOG.md` Unreleased/Added theo thuật ngữ người
dùng. README không mô tả CLI theo lệnh; câu giới hạn kết quả chạy của
README được cập nhật ở round 2 (xem dưới).

### Round 2 — sửa finding review R-S46-T04 r1

- **MEDIUM (chunk assembly):** `DatabricksCliExecutor` trước đây chỉ đọc
  `result.data_array` của response đầu. Nay executor từ chối nguyên kết
  quả khi manifest `truncated`, còn `next_chunk_index`/
  `next_chunk_internal_link` (ở `result` hoặc body), hoặc
  `manifest.total_row_count` lệch số row đã trả — không đường nào trả
  chunk đầu một phần. Test backend-free mới
  (`test_databricks_cli_transport_refuses_multi_chunk_results`, 4 ca
  từ chối + 1 ca đơn-chunk trả đúng row) khóa hành vi này.
- **LOW (README):** câu "Kết quả chạy hiện có chỉ giới hạn ở profile
  Python/SQLite đã kiểm và các lane PostgreSQL được ghi nhận" nay nhắc
  thêm entry profile đọc Databricks lab đã kiểm trên warehouse lab,
  vẫn giữ điều kiện không phải cam kết hỗ trợ/phát hành.
- Chạy lại sau sửa: evidence sống PASS như lượt đầu (39 checks,
  `lab-evidence.txt` là lượt chạy lại sau sửa), batch test liên quan
  43 passed, tiers `--check` mọi lane pass, ruff/format/pyright phạm vi
  chạm sạch. Mọi verdict live khác giữ nguyên.

### Commit Status

- **Authorization:** không được ủy quyền commit/push cho worker — Main
  gom ở cuối sprint; không blanket-stage, không amend.
- **Result:** not attempted

### Open findings

1. **UC-denied sống chưa chứng minh** (lý do ở mục Quyền): cần host cấp
   một principal/phần quyền bị từ chối riêng cho lab; đến lúc đó verdict
   của ô này là `not evaluated`. Phân loại `PermissionRefused` ở tầng
   transport/binding đã có test backend-free và thông báo mang tên lớp.
2. **Không có extra đóng gói cho connector** (giữ nguyên quyết định
   T03): profile chạy qua Databricks CLI do host cài; đường SDK
   `connect_databricks_sql` của binding vẫn là lựa chọn host tự cấp
   transport, ngoài entry này.
3. **Giới hạn binding giữ nguyên:** traverse một Link đã khai báo mỗi
   lần; `fetch(traverse=...)` đa nhảy bị từ chối tường minh ở adapter.
4. Ba lượt chạy evidence đầu chết ở lỗi của chính harness (đã sửa và
   chạy lại trọn vẹn); lượt PASS cuối là bằng chứng duy nhất tính.

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S46-T04 round 2.
