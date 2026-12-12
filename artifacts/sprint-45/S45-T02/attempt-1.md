# Task Result: S45-T02

**Sprint:** Sprint 45
**Task and acceptance criterion:** S45-T02 — fixture và observer PostgreSQL
lab (route L+R): schema lab `repl_*` tương đương fixture P0, roles
reader/writer/observer tách biệt, seed ngoài bind, bằng chứng observer riêng
đọc đúng V0 + đối chứng trước khi adapter chạy (adapter thuộc T03).
**Attempt:** 1 (A1)
**Dispatch:** D-S45-T02-A1, parent ROOT; task_key `S45|T02|Fixture|1`;
agent `S45T02Fixture`

## Worker Result

### Route

- **Workflow and required gates:** light + review (L+R); kết thúc
  `ready_for_review`, cycle R-S45-T02 round 1. Không checkpoint.
- **Assigned role:** worker
- **Selection reason:** assigned route L+R của dispatch
- **Relevant history refs:** card `docs/sprint-plans/sprint-45.md` (T02,
  quyết định profile Supabase direct 5432); contract đã PASS
  `artifacts/sprint-45/comparison-contract.md` (§1.1 V0, §1.2 V1/V2/V3,
  §2.1–2.2 mapping, §4 pin kiểu, §5 observer); nguồn fixture
  `examples/replenishment/fixtures/inventory.sql`. `routing_refs`: none

### Outcome

Lab PostgreSQL thật chứa đúng fixture P0 trong schema `repl_lab`, seed bằng
kết nối owner trực tiếp (SQL trong `setup_lab.py`, ngoài mọi binding/adapter),
và observer là một **connection riêng** bằng login role `repl_observer`
(read-only ở tầng nguồn) đã đọc đúng vector V0 và các ca đối chứng trước mọi
probe reader/writer — trong T02 chưa có adapter nào chạy (đó là T03).

Bố cục vật lý đã tạo (chỉ object tiền tố `repl_`, quan sát qua catalog):

| Bảng (`repl_lab.…`) | Cột (kiểu quan sát) | Khóa/ràng buộc quan sát |
|---|---|---|
| `warehouses` | `id:text tenant:text scope:text name:text version:bigint` | `PRIMARY KEY (tenant, id)` |
| `suppliers` | như `warehouses` | `PRIMARY KEY (tenant, id)` |
| `products` | `+ warehouse_id:text supplier_id:text on_hand:bigint target_stock:bigint` | PK `(tenant,id)`; FK composite `(tenant,warehouse_id)→warehouses(tenant,id)`, `(tenant,supplier_id)→suppliers(tenant,id)`; `CHECK on_hand/target_stock >= 0` |
| `purchase_orders` | `id tenant scope product_id warehouse_id supplier_id quantity:bigint request_key:text version:bigint` | PK `(tenant,id)`; 3 FK composite như trên; `quantity > 0`; `UNIQUE (request_key)` |
| `request_ledger` | `tenant principal action request_key intent_fingerprint execution_id action_version status payload` (đều text) | `PRIMARY KEY (tenant, principal, action, request_key)` |

Kiểu pin theo contract §4/`adapters/postgres/binding.py`: `TEXT→text`,
`INTEGER→bigint`. Mặc định `tenant/scope='lab'`, `version=1` như SQLite.

Roles (LOGIN riêng, password sinh trong process mỗi lần chạy, không in,
không ghi đĩa — xem Unresolved) và ma trận quyền quan sát
(`has_table_privilege`, S/I/U/D):

- `repl_reader`: SELECT trên `warehouses/suppliers/products` —
  `[S1 I0 U0 D0]` ×3; không quyền trên `purchase_orders/request_ledger`.
- `repl_writer`: SELECT cả 5 bảng; INSERT+UPDATE trên
  `purchase_orders/request_ledger` — `[S1 I1 U1 D0]` ×2; không ghi được
  `products` (không UPDATE/INSERT được vào nguồn đọc).
- `repl_observer`: SELECT cả 5 bảng `[S1 I0 U0 D0]` ×5, cộng
  `default_transaction_read_only=on` cấp role. `PUBLIC` không có quyền nào.
  Cả ba role có `USAGE` trên schema `repl_lab` và không có quyền gì khác.

### Dữ liệu seed (ngoài bind)

Seed chạy trên owner connection trước khi tạo role, không qua adapter:

- **V0** `tenant=lab, scope=lab`: `warehouse-1`/Central Warehouse,
  `supplier-1`/Acme Supply Co., `product-1` Sample Widget `3/10`,
  `product-2` Sample Gadget `12/10` (đúng `inventory.sql`);
  `purchase_orders=0`, `request_ledger=0`.
- **Đối chứng tại tenant/scope counterpart riêng** `lab-cp/lab-cp` (để
  `lab/lab` giữ đúng V0 cho T03): `product-1` đổi input `on_hand 5/10` với
  `supplier-1` (vector V1 — oracle decide kỳ vọng quantity `5`);
  `product-2` giữ `3/10` nhưng `supplier_id=supplier-2` (Second Supply Co.,
  vector V2 — oracle kỳ vọng quantity `7` với đích Link đã đổi).
- **Ngoài scope**: `tenant=other, scope=lab` có `product-1 on_hand=99`;
  `tenant=lab, scope=other` có `product-scope-other on_hand=88` (id riêng vì
  PK `(tenant,id)` cấm trùng id cùng tenant khác scope — chính PG đã bác
  seed dùng lại `warehouse-1` ở lượt chạy đầu, đúng semantics SQLite).
  Lọc `lab/lab` chỉ thấy 2/6 product row.

### Bằng chứng observer (trước adapter)

Script `setup_lab.py` tự kiểm và dừng (exit khác 0) nếu lệch; output đầy đủ
đã khử bí mật nằm trong `lab-evidence.txt` (một lần chạy, exit 0):

- `server_version=17.12`, driver `psycopg=3.3.9`, Python `3.13.17`
  (`uv run --locked --extra postgres`, đúng pin pyproject).
- Observer (`current_user=repl_observer`, session riêng): V0 đúng từng field
  — `product-1 3/10`, `product-2 12/10`, cùng `warehouse-1`/Central Warehouse
  và `supplier-1`/Acme Supply Co. đã JOIN traverse theo tenant+scope;
  `on_hand/target_stock` decode thành Python `int` thật (không float).
- Counterpart `lab-cp` đúng như mô tả ở trên; đếm `purchase_orders=0`,
  `request_ledger=0`, tổng 6 product row.
- Observer INSERT bị chặn ở tầng nguồn: `sqlstate=25006` (read-only
  transaction). Reader UPDATE/INSERT bị `42501` (permission denied).
  Writer UPDATE `products` bị `42501`; quyền INSERT `purchase_orders` của
  writer được chứng minh bằng FK violation `23503` trên product không tồn
  tại (không tạo row nào); DELETE bị `42501`.
- Đọc lại cuối bằng observer: vẫn `0` đơn, `0` ledger, `product-1 on_hand=3`
  — lab nguyên vẹn sau mọi probe.

### Lệch profile về đường truyền (ghi trung thực để Main phán xét)

Endpoint direct của project là **IPv6-only** (DNS chỉ có AAAA, không có A),
trong khi workstation không có global IPv6 (chỉ link-local; `getaddrinfo`
thất bại, TCP tới AAAA literal trả WinError 10051 unreachable). Kết nối
trực tiếp do đó không tới được từ máy này. Cách đã dùng, không đổi endpoint
PostgreSQL: bật WARP ở **proxy mode** (SOCKS5 chỉ trên 127.0.0.1:40000,
không đổi route/DNS hệ thống), `run_via_socks.py` forward vòng lặp tới đúng
host direct :5432 của lab với `sslmode=require`. **Không dùng Supabase
pooler.** Sau khi chạy đã khôi phục WARP về trạng thái ban đầu (disconnected,
mode warp). Host/user/password không xuất hiện trong bất kỳ file nào ở thư
mục này (đã quét).

Tái lập (đã khử bí mật; cần owner URL trong env của chính process và WARP
proxy như trên nếu máy không có IPv6):

```
REPL_LAB_PG_URL=<redacted> uv run --locked --extra postgres python \
  artifacts/sprint-45/S45-T02/run_via_socks.py
```

Script idempotent: drop/tạo lại schema `repl_lab` + 3 role rồi seed lại tất
định; lab kết thúc ở đúng trạng thái V0 đã mô tả.

### Changed files

- `artifacts/sprint-45/S45-T02/setup_lab.py` — tạo schema/bảng/role/grant,
  seed ngoài bind, kiểm chứng observer/reader/writer; đọc URL từ env.
- `artifacts/sprint-45/S45-T02/run_via_socks.py` — forwarder SOCKS5 vòng lặp
  tới endpoint direct (xử lý host IPv6-only), ép `sslmode=require`.
- `artifacts/sprint-45/S45-T02/lab-evidence.txt` — output chạy thật đã khử
  bí mật (exit 0, ALL CHECKS PASSED).
- `artifacts/sprint-45/S45-T02/attempt-1.md` — record này.

Không chạm `src/`, `examples/`, `tests/`, `docs/`, plan. Không commit/push.

## Verification

- Lệnh: như khối tái lập ở trên (URL thật chỉ qua env `REPL_LAB_PG_URL`
  trong process đã unset ngay sau chạy; không echo, không CLI arg chứa URL).
- Kết quả: exit 0; mọi dòng `PASS` trong `lab-evidence.txt` (V0 exact,
  counterpart exact, vô hình ngoài scope, ma trận quyền, 4 probe deny,
  re-read cuối nguyên vẹn). Một lượt chạy đầu thất bại ở seed vì id trùng
  cùng tenant (PK `(tenant,id)` bác) — đã sửa id scope-other trong seed và
  chạy lại đạt; bằng chứng của lượt đạt là `lab-evidence.txt`.
- Không tạo SQLite thứ hai thay PG; nguồn sự thật đối chiếu là
  `examples/replenishment/fixtures/inventory.sql` (chỉ đọc).

### Doc-sync scan

Thay đổi bị giới hạn ở artifact lab của sprint; không có thay đổi
user-visible trong package, nên không có README/CHANGELOG/quickstart nào để
cập nhật trong attempt này (đúng cấm chạm `docs/` của dispatch). Main gom
docs cuối sprint nếu cần.

### Commit Status

- **Authorization:** not authorized — Main gom commit/push cuối sprint
- **Result:** not attempted

### Unresolved findings

1. **Đường truyền qua WARP proxy** là lệch so với kỳ vọng "direct từ
   workstation"; endpoint vẫn direct :5432 và không qua pooler, nhưng quyết
   định chấp nhận cách tái lập này (hay cấp đường IPv4/IPv6 khác) thuộc về
   Main/reviewer — đã ghi đầy đủ ở mục lệch profile, không tự ý đổi sang
   pooler.
2. **Password của 3 role chỉ tồn tại trong process đã chạy** (cố ý không ghi
   đĩa). T03 cần reader/writer credentials: Main/owner reset bằng
   `ALTER ROLE … PASSWORD …` qua owner connection, hoặc chạy lại script
   (tự sinh mới + seed lại tất định). Reviewer muốn kiểm độc lập thì chạy
   lại script như khối tái lập.
3. Quyết định Function (`7/thiếu hàng`, `0/đã đủ`, counterpart `5`/`7`) chưa
   được chạy — thuộc T03 theo plan; trong T02 các giá trị này mới là oracle
   của contract, observer chỉ chứng minh input/Link/dữ liệu nguồn.

## Record Ownership

This worker record is not an independent review, frozen-snapshot
manifest, checkpoint record, or commit authorization. Reviewer
and checkpoint records are written separately by their assigned
owners.

**State:** `ready_for_review` — cycle R-S45-T02 round 1.

## Round 2 correction (R-S45-T02 r1: changes_requested, advance:false)

Attempt A1 tiếp tục; chỉ sửa `setup_lab.py` + `lab-evidence.txt` + record
này. Ba finding:

1. **MEDIUM — rerun không idempotent.** Thứ tự drop đã sửa trong
   `setup_lab.py`: `DROP SCHEMA repl_lab CASCADE` **trước**, rồi
   `DROP ROLE` (có kiểm tra tồn tại) **sau** — mọi grant trên object lab
   biến mất cùng schema. `DROP OWNED BY` đã thử và bị server bác trên lab
   này (`sqlstate=42501`: owner không phải member của các role `repl_*`),
   nên không dùng; sau CASCADE các role không còn quyền trên object lab
   nên `DROP ROLE` thuần đạt. Chứng minh: **hai lần chạy liên tiếp** trên
   lab đã tồn tại từ round 1 đều exit 0 (`run1_exit=0`, `run2_exit=0` ở đầu
   hai phần của `lab-evidence.txt` mới, 18 PASS/lần).
2. **LOW — counterpart trộn V1/V2.** Tách thành hai fixture đối chứng riêng
   đúng contract §1.2: V1 ở `lab-cp1/lab-cp1` chỉ đổi `product-1.on_hand`
   `3→5` (product-2 giữ `12/10`, mọi Link giữ nguyên — oracle quantity
   `5`/`0`); V2 ở `lab-cp2/lab-cp2` chỉ retarget `product-1.supplier_id`
   sang `supplier-2` hợp lệ thứ hai (input `3/10` giữ nguyên — oracle
   quantity vẫn `7`). Observer đọc và khẳng định từng vector riêng
   (`PASS V1 exact…`, `PASS V2 exact…`). Tổng product row trong lab là 8;
   V0 ở `lab/lab` không đổi.
3. **LOW — observer queries + relative timing (contract §5 rule 4).**
   `setup_lab.py` giờ in nguyên văn từng observer query kèm mốc
   `t+<giây>s` tương đối từ lúc start (join V0/V1/V2 dùng chung một câu với
   params ghi tại mỗi lần gọi, hai câu count, và các mốc owner-phase /
   final re-read). `lab-evidence.txt` mới chứa đầy đủ các dòng này cho cả
   hai lượt chạy.

Bổ sung ngoài luồng đã được Main rút lại ngay trong round: owner xác nhận
trực tiếp trên dashboard đã thấy schema lab đúng project nên yêu cầu
inventory bổ sung qua observer bị bỏ; không có code inventory nào được giữ
lại trong `setup_lab.py` và evidence không chứa mục inventory.

Verification round 2: chạy lại đúng lệnh tái lập round 1 hai lần liên tiếp
(qua env `REPL_LAB_PG_URL`, đã unset; WARP proxy bật cho lúc chạy và khôi
phục disconnected/mode warp ngay sau) — cả hai exit 0, lab kết thúc ở trạng
thái seed tất định (V0 `lab/lab` nguyên vẹn, 0 đơn, 0 ledger). Quét toàn bộ
`artifacts/sprint-45/S45-T02/` không có chuỗi bí mật/URL. Không chạm
src/examples/tests/docs/plan; không commit/push.

**State:** `ready_for_review` — cycle R-S45-T02 round 2.
