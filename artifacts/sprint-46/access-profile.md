# Hồ sơ quyền truy cập profile đọc — Databricks lab (S46-T01)

Hồ sơ này ghi **quan sát thật** từ kết nối lab ngày 2026-12-12 (UTC)
qua Databricks CLI profile `codology-lab`. Không chứa secret/token.
Mọi kết luận suy từ grants được đánh dấu `[INFERENCE]`; phần còn lại
là output quan sát trực tiếp được liệt kê kèm lệnh tái lập.

- **Revision quan sát:** `6789a8b7859b0c55c191bb5666b6125c06f8597f`
  (HEAD của worktree được giao; file plan sprint-46 đã có thay đổi
  của Main từ trước và không thuộc phạm vi task này).
- **Env quan sát:** Databricks CLI `v1.28.0`; profile
  `codology-lab` (valid=true, xem §3); workspace host
  `dbc-5d26f2a2-84ca.cloud.databricks.com`, cloud `aws`,
  workspace_id `980720428762316`, account_id
  `c69cd975-5f3c-4785-900e-438dc18aae08`.
- **Thời gian probe:** 2026-12-12T14:36Z–14:41Z.

## 1. Warehouse

Lệnh: `databricks warehouses get 0ece8c3a3b000035 --profile codology-lab -o json` (exit 0).

| Thuộc tính | Giá trị quan sát |
|---|---|
| id | `0ece8c3a3b000035` |
| name | `Serverless Starter Warehouse` |
| state (lúc probe đầu) | `STOPPED` (`num_clusters: 0`, `num_active_sessions: 0`) |
| state (sau observer query §6) | `RUNNING`, `num_clusters: 1` — dự kiến tự dừng sau 10 phút không hoạt động theo `auto_stop_mins` (`[INFERENCE]` từ cấu hình, chưa quan sát lại lúc dừng) |
| warehouse_type / channel | `PRO` / `CHANNEL_NAME_CURRENT` |
| cluster_size | `2X-Small` (`min_num_clusters: 1`, `max_num_clusters: 1`) |
| auto_stop_mins | `10` |
| Photon / serverless | `enable_photon: true`, `enable_serverless_compute: true` |
| spot_instance_policy | `COST_OPTIMIZED` |
| creator | `trietlm0306@gmail.com` |
| jdbc_url / httpPath | `jdbc:spark://dbc-5d26f2a2-84ca.cloud.databricks.com:443/default;transportMode=http;ssl=1;AuthMech=3;httpPath=/sql/1.0/warehouses/0ece8c3a3b000035;` |

## 2. Catalog / schema

Lệnh: `databricks catalogs get codology_lab --profile codology-lab -o json` (exit 0);
`databricks schemas list codology_lab --profile codology-lab -o json` (exit 0).

| Thuộc tính | Giá trị quan sát |
|---|---|
| catalog | `codology_lab`, `MANAGED_CATALOG`, `isolation_mode: ISOLATED`, `browse_only: false` |
| metastore | `metastore_aws_us_east_2`, id `53603912-b83a-4822-a6e6-1b5856c93f33` |
| owner / created_by / updated_by | `trietlm0306@gmail.com` (cả ba) |
| created_at | `2026-12-12T14:36:07Z` |
| predictive optimization | `enable_predictive_optimization: INHERIT`, effective `ENABLE` (kế thừa từ metastore) |
| storage_root / storage_location | Không ghi vào hồ sơ: đường dẫn S3 nội bộ của managed catalog, không cần cho reader/observer. Định danh tài sản đủ bằng tên catalog + metastore_id. |

Schema tồn tại trước probe: `codology_lab.default`
(id `1154a7df-fbd4-45ab-a915-f8ce6fd6fdc3`, owner
`trietlm0306@gmail.com`) và `codology_lab.information_schema`
(id `b697a738-a17b-4ea6-8309-1dc0928e35b6`, owner `System user`).

Schema lab do task này tạo (prefix `repl_`, xem §5):
`codology_lab.repl_s46t01_probe_20261212`, id
`45569c61-2135-42c5-84d7-d25f30f7027e`, owner/created_by
`trietlm0306@gmail.com`, created_at `2026-12-12T14:40:51Z`.
`databricks tables list codology_lab repl_s46t01_probe_20261212`
trả `[]` — task này không tạo bảng. `schemas list` sau probe liệt
kê đủ ba schema gồm schema lab mới.

## 3. Auth mode và danh tính caller

Profile `codology-lab` trong `~/.databrickscfg` chỉ chứa các khóa
`host`, `account_id`, `workspace_id`, `auth_type`
(`databricks auth profiles` báo `valid=true`, cloud `aws`); mục
`__settings__` có `auth_storage=secure`. Không có khóa token,
client_id hay client_secret trong profile này, và không giá trị
bí mật nào được đọc vào hồ sơ.

`[INFERENCE]` từ các khóa quan sát trên: xác thực của người dùng
do Databricks CLI quản lý trong secure storage
(`auth_type=databricks-cli`), không phải PAT nhúng trong file
cfg và không phải OAuth M2M của service principal.

Rủi ro vận hành quan sát được: profile mặc định trên máy là
`AI-Incident-Commander` (`__settings__.default_profile`), không
phải `codology-lab`. Mọi lệnh của lab **bắt buộc** gắn
`--profile codology-lab`; không dùng DEFAULT.

Danh tính caller qua `databricks current-user me`
(SCIM schema `.../core:2.0:User` — đối tượng User, không phải
service principal):

- `userName: trietlm0306@gmail.com`, id `78141192170913`, `active: true`
- groups: `admins`, `users`,
  `users-clone-2026-08-06-1937-UTC (created by Databricks)`
- entitlements: `allow-cluster-create`, `allow-instance-pool-create`

**Kết luận danh tính:** caller là user
`trietlm0306@gmail.com` — đồng thời là owner của catalog và của
warehouse. Không có bằng chứng nào về quyền của principal khác;
hồ sơ này không suy quyền cho bất kỳ user/service principal nào
khác (§7).

## 4. Grants hiện tại trên catalog

Lệnh (đều exit 0):
`databricks grants get catalog codology_lab --profile codology-lab -o json`
và `databricks grants get-effective catalog codology_lab --profile codology-lab -o json`.
Cả hai trả cùng một phân công tường minh duy nhất:

```json
{"privilege_assignments": [{"principal": "account users", "privileges": ["BROWSE"]}]}
```

`databricks grants get-effective schema codology_lab.repl_s46t01_probe_20261212`
trả `{}` — không có grant tường minh nào ở cấp schema.

Diễn giải:

- `[Observed]` ACL tường minh trên catalog chỉ cấp `BROWSE` cho
  `account users`.
- `[Observed]` caller (§3) tạo schema thành công (§5) dù ACL
  tường minh không có `CREATE SCHEMA` cho caller. Grants API
  không liệt kê quyền ngầm định của owner trong output trên;
  cơ chế chính xác đứng sau thành công (quyền ngầm định của
  catalog owner và/hoặc tư cách admin) **không phân biệt được**
  từ output đã quan sát và hồ sơ không khẳng định cơ chế nào.
- `[INFERENCE]` một principal chỉ dựa vào grant `account users`
  (`BROWSE`) sẽ bị từ chối các quyền dùng thật như `USE_CATALOG`,
  `USE_SCHEMA`, `CREATE_SCHEMA`, `SELECT` trên `codology_lab`.
  Đây là suy luận từ ACL đã liệt kê, **chưa kiểm chứng sống**
  bằng principal thứ hai (§7).

## 5. Probe CREATE SCHEMA

Lệnh:
`databricks schemas create repl_s46t01_probe_20261212 codology_lab --profile codology-lab -o json`
— exit 0, trả schema ở §2. Caller hiện tại **đủ** `CREATE SCHEMA`
trên catalog. Task không bị blocked vì thiếu quyền này nên không
cần lệnh grant cho principal hiện tại, và worker không tự cấp
quyền nào (không chạy `grants update`).

Nếu task sau đổi sang principal riêng (reader/service principal)
mà thiếu quyền, lệnh cấp do **owner/host sở hữu** và phải chạy
bởi owner, ví dụ:

```sql
GRANT CREATE SCHEMA ON CATALOG codology_lab TO `<principal-đã-xác-định>`;
```

Mẫu cho một observer chỉ-đọc riêng (chỉ là mẫu do host chạy khi
được duyệt, không phải lệnh đã thực thi trong task này):

```sql
GRANT USE CATALOG ON CATALOG codology_lab TO `<principal-đã-xác-định>`;
GRANT USE SCHEMA ON SCHEMA codology_lab.repl_s46t01_probe_20261212 TO `<principal-đã-xác-định>`;
GRANT SELECT ON SCHEMA codology_lab.repl_s46t01_probe_20261212 TO `<principal-đã-xác-định>`;
```

## 6. Observer độc lập (read-only, không qua adapter)

Cách chạy đã dùng thật trong task này: Statement Execution API
qua warehouse, danh tính là caller của profile, chỉ gồm câu
SELECT. Lệnh 1 (kiểm chứng danh tính + đường đọc):

```bash
databricks api post /api/2.0/sql/statements --profile codology-lab -o json \
  --json '{"warehouse_id":"0ece8c3a3b000035","statement":"SELECT current_user() AS caller, 1 AS observer_probe","wait_timeout":"50s","disposition":"INLINE","format":"JSON_ARRAY"}'
```

Kết quả: `SUCCEEDED`, 1 hàng `caller=trietlm0306@gmail.com`,
`observer_probe=1` (statement_id
`01f1f63a-1a2a-1bec-b53f-e1e70a26e46b`, ~17s gồm lúc warehouse
khởi động từ STOPPED).

Lệnh 2 (đọc metadata catalog thật):

```bash
databricks api post /api/2.0/sql/statements --profile codology-lab -o json \
  --json '{"warehouse_id":"0ece8c3a3b000035","catalog":"codology_lab","statement":"SELECT schema_name, catalog_name FROM information_schema.schemata ORDER BY schema_name","wait_timeout":"50s","disposition":"INLINE","format":"JSON_ARRAY"}'
```

Kết quả: `SUCCEEDED`, 3 hàng gồm `default`, `information_schema`,
`repl_s46t01_probe_20261212` (statement_id
`01f1f63a-1df1-1a0b-8f9d-a06059db156f`).

Quy ước observer cho các task sau: pin `--profile codology-lab`
và warehouse id ở §1; chỉ SELECT/SHOW/`information_schema`;
không ghi; kết quả nhỏ dùng `INLINE`/`JSON_ARRAY`; ghi lại
statement_id, trạng thái và số hàng. Đọc này đi qua warehouse
trực tiếp, không qua adapter của codology.

## 7. Principal / surface bị từ chối và chưa kiểm chứng

| Surface | Principal | Kết quả | Loại bằng chứng |
|---|---|---|---|
| `USE_CATALOG` / `CREATE_SCHEMA` / `USE_SCHEMA` / `SELECT` trên `codology_lab` | Principal chỉ có `account users` (BROWSE) | Bị từ chối theo ACL hiện tại | ACL quan sát (§4) + `[INFERENCE]`; chưa test bằng principal thứ hai |
| `schemas create` trên `codology_lab` | Caller `trietlm0306@gmail.com` (owner) | Được phép — đã tạo schema lab | Quan sát sống (§5) |
| `schemas list/get`, `tables list` trên catalog/schema lab | Caller | Được phép (list tables rỗng) | Quan sát sống (§2) |
| Observer SELECT qua warehouse (§6) | Caller | Được phép, `current_user()` khớp caller | Quan sát sống (§6) |
| Mọi thao tác bằng principal thứ hai / service principal / reader riêng | Chưa xác định | **Chưa kiểm chứng** — không khẳng định được phép hay bị từ chối | Khoảng trống; host tạo principal và cấp grant theo §5 trước khi dùng |
| `CREATE TABLE` / ghi dữ liệu, thao tác metastore-admin | Caller | **Chưa kiểm chứng** trong task này (ngoài phạm vi) | Khoảng trống có chủ đích |

Không có surface nào trong phạm vi được giao bị từ chối đối với
caller hiện tại.

## 8. Kết luận cho các task sau

Caller hiện tại (`trietlm0306@gmail.com` qua profile
`codology-lab`) dùng được warehouse `0ece8c3a3b000035` và schema
lab `codology_lab.repl_s46t01_probe_20261212` cho cả tạo đối
tượng và observer đọc độc lập. Ràng buộc cứng: luôn pin
`--profile codology-lab` (mặc định máy là profile khác); không
khái quát quyền này cho principal khác — nếu đổi danh tính, host
cấp grant trước (§5) rồi mới kiểm chứng lại bằng probe sống.
