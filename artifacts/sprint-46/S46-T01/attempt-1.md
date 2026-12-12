# Task Result: S46-T01

**Sprint:** Sprint 46
**Task and acceptance criterion:** S46-T01 — xác định quyền truy
cập profile đọc (route L+R): hồ sơ warehouse, catalog/schema,
auth mode, reader/observer identity, principal/surface bị từ
chối; quyền thiếu thì đưa lệnh grant cho owner chạy, không tự
leo quyền. Không sửa plan, không mock, không lưu secret.
**Attempt:** 1 (A1)
**Dispatch:** D-S46-T01-A1, parent ROOT; task_key `S46|T01|Rights|1`
**Agent:** `S46T01Rights` (runtime id), assigned role: worker

## Worker Result

### Route

- **Workflow and required gates:** light + review (L+R); kết
  thúc `ready_for_review`, cycle R-S46-T01 round 1. Không
  checkpoint.
- **Selection reason:** assigned route L+R của dispatch.
  `routing_refs`: none

### Outcome

`ready_for_review` — caller profile `codology-lab` đủ quyền
trong phạm vi được giao: đọc warehouse/catalog, tạo schema lab
`codology_lab.repl_s46t01_probe_20261212`, và observer SQL
read-only độc lập qua warehouse. Không bị blocked vì thiếu
`CREATE SCHEMA`; worker không tự cấp quyền nào. Hồ sơ đầy đủ ở
`artifacts/sprint-46/access-profile.md`.

### Changed files (phạm vi duy nhất của worker)

- `artifacts/sprint-46/access-profile.md` (mới)
- `artifacts/sprint-46/S46-T01/attempt-1.md` (mới, file này)

Không chạm `src/`, `examples/`, `tests/`, plan hay docs khác.
Thay đổi sẵn có trên `docs/sprint-plans/sprint-46.md` từ trước
phiên này là của Main, worker giữ nguyên. Không commit/push.

### Verification (probe sống, Databricks CLI v1.28.0, profile `codology-lab`)

Revision quan sát: `6789a8b7859b0c55c191bb5666b6125c06f8597f`.

| Probe | Lệnh (rút gọn, đều gắn `--profile codology-lab`) | Kết quả quan sát |
|---|---|---|
| Warehouse | `warehouses get 0ece8c3a3b000035 -o json` | exit 0; `PRO`, `2X-Small`, Photon + serverless, `auto_stop_mins: 10`, state `STOPPED` lúc đầu |
| Catalog + schemas | `catalogs get codology_lab`; `schemas list codology_lab` | exit 0; managed catalog, owner `trietlm0306@gmail.com`, metastore `53603912-b83a-4822-a6e6-1b5856c93f33`; schema `default` + `information_schema` |
| Caller | `current-user me` | SCIM User `trietlm0306@gmail.com` (id `78141192170913`), groups `admins`/`users`/…, không phải service principal |
| Auth mode | liệt kê tên khóa profile trong `~/.databrickscfg` + `auth profiles` | khóa: `host`, `account_id`, `workspace_id`, `auth_type=databricks-cli`; `auth_storage=secure`; `valid=true`. Không đọc/giá trị token vào hồ sơ (chỉ tên khóa). Mặc định máy là `AI-Incident-Commander` → bắt buộc pin `--profile codology-lab` |
| Grants catalog | `grants get catalog codology_lab`; `grants get-effective catalog codology_lab` | Chỉ `account users → BROWSE`. Schema lab: get-effective trả `{}` |
| CREATE SCHEMA | `schemas create repl_s46t01_probe_20261212 codology_lab` | exit 0; schema id `45569c61-2135-42c5-84d7-d25f30f7027e`, owner caller, 2026-12-12T14:40:51Z. `tables list` trên schema mới trả `[]` |
| Observer 1 | Statement API `SELECT current_user() AS caller, 1` qua warehouse | `SUCCEEDED`, caller khớp §caller, statement_id `01f1f63a-1a2a-1bec-b53f-e1e70a26e46b` |
| Observer 2 | Statement API `SELECT ... FROM information_schema.schemata` (catalog `codology_lab`) | `SUCCEEDED`, 3 hàng gồm schema lab mới, statement_id `01f1f63a-1df1-1a0b-8f9d-a06059db156f`; warehouse sau đó `RUNNING` |

Không chạy test suite: task artifact-only, phạm vi cấm chạm
tests; bằng chứng là các probe sống ở trên. Không mock, không
khẳng định FK enforce, không ghi storage path S3 nội bộ.

### Docs scan

`docs-sync`: task chỉ tạo artifact theo đúng phạm vi được giao,
không đổi hành vi người dùng — không cần README/CHANGELOG trong
phạm vi này (ghi rõ để reviewer đối chiếu, không phải tồn đọng).

### Open findings

1. **Principal thứ hai chưa kiểm chứng.** Quyền đã chứng minh
   chỉ cho caller hiện tại. Principal chỉ dựa `account users`
   bị suy là thiếu `USE_CATALOG`/`CREATE_SCHEMA`/... từ ACL
   (`[INFERENCE]`, hồ sơ §4/§7). Nếu task sau dùng reader/service
   principal riêng, host phải chạy lệnh grant mẫu ở hồ sơ §5
   (`GRANT CREATE SCHEMA ON CATALOG codology_lab TO \`<principal>\``,
   v.v.) rồi probe lại trước khi dùng.
2. **Cơ chế của quyền ngầm định chưa phân biệt được.** Grants
   tường minh chỉ có `BROWSE`, nhưng CREATE SCHEMA thành công;
   quyền ngầm định của owner và/hoặc tư cách admin không tách
   được từ output hiện có. Hồ sơ ghi đúng mức này, không khẳng
   định cơ chế.
3. Warehouse đang `RUNNING` lúc kết thúc probe; theo
   `auto_stop_mins: 10` sẽ tự dừng (`[INFERENCE]`, chưa quan
   sát lúc dừng).

**State:** `ready_for_review` — cycle R-S46-T01 round 1.
