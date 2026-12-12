# Task Result: S44-T02

**Sprint:** Sprint 44
**Task and acceptance criterion:** S44-T02 — một đường onboarding hoàn chỉnh (route L): README dẫn tới guide; guide install→declare/bind→read→decide→order/readback→replay + tái dùng DB/key + cách tách lượt + giới hạn profile governed-lab. Không hỏi role.
**Attempt:** 1 (A1)
**Dispatch:** D-S44-T02-A1, parent ROOT; task_key `S44|T02|Onboard|1`

## Worker Result

### Route

- **Workflow and required gates:** light (route L); không evidence review/checkpoint được gán cho attempt này — Main sở hữu gate
- **Assigned role:** worker
- **Selection reason:** assigned route L của dispatch
- **Relevant history refs:** S41–S43 journey (`fixture`/`read`/`decide`/`order`/readback/replay) và S44-T01 chẩn đoán biên CLI — đọc qua `artifacts/sprint-44/S44-T01/attempt-1.md` và source hiện hành (`examples/replenishment/__main__.py`). `routing_refs`: none (không có ref dispatch-known ngoài brief)

### Outcome

- **Status:** implementation_complete — mọi tiêu chí trong phạm vi đạt bằng bằng chứng quan sát trực tiếp bên dưới
- **Observable result:**
  - `README.md` (mục **Đi tiếp**, đầu danh sách) dẫn thẳng tới `docs/dev/replenishment-quickstart.md` với mô tả đúng một đường trọn; trước đây chỉ có đường gián tiếp qua `docs/dev/README.md`.
  - `docs/dev/README.md` (mục **Bắt đầu**) đưa quickstart lên đầu với nhãn "bắt đầu tại đây", giữ setup ở ngay sau với ghi chú môi trường tách biệt nằm ở mục 1 của guide.
  - `docs/dev/replenishment-quickstart.md` hoàn thiện toàn hành trình `uv sync` → seed (`fixture`) → declare/bind (mục 3) → `read` → `decide` → `order`/`read-order` → replay, cộng đoạn "Tách lượt" (cùng file + key mới = lượt mới thật; file mới = ledger mới, cùng key trên file khác không phải replay) và mục **Lỗi thường gặp** mở rộng theo T01.
  - Giới hạn profile viết bằng user terms ở đầu mục *Giới hạn lab*: chỉ hỗ trợ profile governed-lab (tenant/scope `lab`, file SQLite scratch, qua các lệnh của ví dụ); không host service, không login/IAM/cấp quyền động, không approval/pending/resume, không backend SDK, không production.
  - `CHANGELOG.md` [Unreleased] → Added: thêm một mục user-terms cho đường onboarding hoàn chỉnh (kèm link trực tiếp từ README gốc). Đây là mục còn thiếu cho thay đổi docs/T01 user-visible mà T01 đã hoãn sang T02.
- **Remaining criteria:** không còn trong phạm vi T02. Plan thuộc Main; commit/push cuối sprint do Main gom.

### Phát hiện và sửa trong guide hiện có (đều đối chiếu lệnh thật)

- Mục 4/5 ghi output là "một JSON object" kèm khối ```json, nhưng `read`/`decide` thật in khối text dạng `products:`/`proposals:` (đã chạy thật). Đã đổi wording + fence sang ```text và thay nội dung khối bằng output thật nguyên văn; bảng lớp và mục 5/7 bỏ chữ "JSON" cho hai lệnh này. Output của `order`/`read-order` vẫn là JSON thật và giữ nguyên.
- Mục 6 và bảng lỗi ghi `error: order refused ...` / `order outcome unknown ...`; chữ thật là `error: order write refused for ...: DENIED: ...` và `error: order outcome UNKNOWN for ...: UNKNOWN: ...`. Đã sửa cả hai nơi.
- Mục giới hạn dẫn create permission tại `runtime.py:111`; hằng số được định nghĩa tại `action.py:42` và được cấp tại `runtime.py:111`. Đã sửa trích dẫn cho đúng.

### Changed files

- `docs/dev/replenishment-quickstart.md` — sửa format output mục 4/5, nhãn lỗi mục 6, thêm đoạn tách lượt, mở rộng bảng lỗi theo T01, sửa giới hạn profile + trích dẫn permission
- `docs/dev/README.md` — quickstart lên đầu mục Bắt đầu
- `README.md` — thêm link trực tiếp tới quickstart ở mục Đi tiếp
- `CHANGELOG.md` — mục Added/Unreleased cho đường onboarding
- `artifacts/sprint-44/S44-T02/attempt-1.md` — record này

Không chạm `src/`, `examples/` (chỉ đọc lệnh/output hiện có), plan. Các sửa đổi đang có sẵn ở `examples/replenishment/__main__.py` (T01) và `docs/sprint-plans/sprint-44.md` không thuộc attempt này và không bị đụng tới. Không commit/push.

## Verification

Mọi lệnh chạy từ gốc repo trên scratch mới `.tmp/quickstart-s44t02/` (đã xoá sau attempt), với `UV_PROJECT_ENVIRONMENT=.tmp/quickstart-s44t02/venv` thay tiền tố scratch của guide (`.tmp/quickstart/`) để bảo đảm scratch mới hoàn toàn; mọi lệnh/cờ còn lại giữ nguyên như guide. `uv sync --locked --no-dev --extra host` exit 0.

### Hành trình chính theo guide

| Bước | Lệnh (rút gọn) | Quan sát |
| --- | --- | --- |
| Seed | `fixture --db .../replenishment.sqlite` | `created fixture database: ...`, exit 0 |
| Đọc | `read --db ...` | exit 0; `product-1` 3/10, `product-2` 12/10, cả hai `warehouse-1`/`supplier-1` — khớp khối text mục 4 |
| Đề xuất | `decide --db ...` | exit 0; `quantity` 7/`thiếu hàng` và 0/`đã đủ` — khớp mục 5 |
| Tạo đơn | `order --db ... --request-key quickstart-order-1` | exit 0; JSON đơn `id=7858fa855d3a7df9ba6748cc5ff79e71`, `quantity` 7 |
| Đọc lại | `read-order --db ... --order-id <id>` | exit 0; output trùng khớp từng field với `order` (`diff` sạch) |
| Replay | chạy lại nguyên lệnh `order` | exit 0; dòng đầu `replay: stored result returned for request key 'quickstart-order-1' (order <cùng-id>)`, JSON giống hệt; observer SQLite: `purchase_orders: 1`, `request_ledger: 1` |
| File thứ hai | `fixture`/`read`/`decide`/`order` cùng key trên `replenishment-2.sqlite` | exit 0; không dòng `replay:` lần đầu, cùng `id` — đúng như mục 7 |
| Seed lại đường cũ | `fixture` trên path đã tồn tại | exit 2, `refusing to overwrite existing database ... (choose a new file)` |
| Tách lượt (key mới) | trên bản sao đã có 1 đơn: `order --request-key quickstart-order-2` (intent đã đổi) | exit 0, đơn mới `quantity` 6; đếm `purchase_orders: 2`, `request_ledger: 2` |

Chạy lại toàn bộ trên file scratch mới thứ hai (`final.sqlite`) cho output `read`/`decide` giống hệt lần đầu (`diff` sạch).

### Các ca lỗi trong bảng mới (đều chạy thật trên bản sao scratch)

| Ca | Exit | Message quan sát |
| --- | --- | --- |
| File thiếu (`read`, `read-order`) | 2 | `error: database file does not exist: ...` + hint fixture; file **không** được tạo |
| `--db` là thư mục (`order`) | 2 | `error: database path is not a file: ...` + hint regular file |
| File rác không phải SQLite (`read`/`order`) | 1 | `could not be checked at the binding step before <read\|ordering>: file is not a database` + hint — không traceback |
| Schema lệch (xoá bảng `suppliers`) | 1 | `binding refused for ... before read: binding refused: mapping_drift: ...` + hint fixture |
| Sai kiểu (`on_hand='abc'`) | 1 | `read failed ... at the read step: product 'product-1' has no readable 'on_hand' value.` (decide: `at the decide step`) |
| Không shortage (`order`) | 1 | `order could not be placed ...: no product needs a replenishment order.` + hint `decide` |
| Key-mismatch (đổi `on_hand` rồi dùng lại key) | 1 | `order write refused ...: DENIED: the request key and intent do not match the stored result.` + hint dùng lại intent gốc |
| Readback hỏng (`read-order` sau khi xoá supplier, FK off) | 1 | `purchase order '<id>' could not be read from ...: the link edge state is inconsistent.` |
| Id không tồn tại (`read-order`) | 1 | `... could not be read from ...: purchase order '...' is not readable in this fixture.` |
| Thiếu `--db` | 2 | argparse: `error: the following arguments are required: --db` |
| Request-key trống | 2 | `error: request key is empty at the order step` + hint |
| `UNKNOWN` | — | Không tái lập trong attempt này (cần giữ khoá SHARED như T01); wording trong guide lấy nguyên prefix/hint từ message thật đã ghi ở `S44-T01/attempt-1.md` và `__main__.py` hiện hành |

### Liên kết và phạm vi

- Mọi đường dẫn đích trong các sửa đổi (`docs/dev/replenishment-quickstart.md`, `docs/dev/README.md`, `setup.md`, `declarations.md`, `engine.md`, `host-operations.md`, `docs/product-readiness.md`, `docs/PLAN.md`) đều tồn tại (kiểm bằng `test -f`).
- Ba chữ "JSON" còn lại trong guide đều thuộc output `order`/`read-order` — đúng định dạng thật.
- Ruff/format bỏ qua cho `.md` theo dispatch; không chạy pytest vì không có thay đổi code.
- `git diff --stat` trong phạm vi: 4 file docs (82 insertions, 94 deletions — phần lớn là thay khối JSON mục 4/5 bằng khối text thật ngắn hơn).

### Targets versus observations

| Tiêu chí dispatch | Quan sát |
| --- | --- |
| README dẫn thẳng tới guide | `README.md` mục Đi tiếp: link đầu tiên tới quickstart; `docs/dev/README.md` mục Bắt đầu: quickstart đầu tiên |
| Guide install→declare/bind→read→decide→order/readback→replay | Mục 1–6 đúng trình tự; từng lệnh đã chạy lại trên scratch mới với output/expected khớp |
| Tái dùng đúng DB/key + tách lượt | Đoạn "Tách lượt" mục 6 + mục 7; đã kiểm cả ba: replay cùng key/file (1/1), key mới cùng file (2/2), cùng key file khác (không replay) |
| Giới hạn profile user terms | Câu mở đầu mục Giới hạn: governed-lab `lab` only; không host/IAM/approval/backend SDK/production |
| Mục lỗi T01 | Bảng lỗi 15 hàng, mọi hàng (trừ `UNKNOWN` ghi rõ nguồn và `function call refused` từ source `decision.py`) đã chạy thật trong attempt này |
| Không chạm src/examples/plan; không commit | Chỉ 4 file docs trong phạm vi + record này; `__main__.py`/plan trong working tree là của T01/Main |

### Doc-sync scan

- Đã cập nhật đủ trong phạm vi: `README.md`, `docs/dev/README.md`, guide và `CHANGELOG.md` [Unreleased]. Không còn docs bắt buộc bị hoãn trong phạm vi T02.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

- Không có finding mở trong phạm vi. Hai lưu ý trung thực:
  - Ca `UNKNOWN` không được tái lập trực tiếp trong attempt này (đòi hỏi holder giữ khoá như T01 đã làm); guide chỉ dẫn prefix/hint đúng chữ thật từ T01 record + `__main__.py`.
  - Quá trình hiển thị output qua công cụ đọc có lúc dựng lại khối JSON thành dạng text và ngược lại; mọi kết luận format ở trên đều đối chiếu bằng lệnh thật đã chạy và `grep` trên file, không dựa vào hiển thị.

## Record Ownership

This worker record is not an independent review, frozen-snapshot manifest, checkpoint record, or commit authorization. Reviewer and checkpoint records are written separately by their assigned owners.
