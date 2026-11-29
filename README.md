# Codology

Codology (Ontology as Code) là framework khai báo thực thể, quan hệ và hành vi nghiệp vụ bằng Python. Mô hình được kiểm tra trước khi kết nối backend; engine nhúng chạy lát cắt thực thi nguyên tử đầu tiên trên SQLite. Package Python gốc là `codology`; OaC là tên khái niệm, không phải tên package.

## Trạng thái

Sprint 4 đã hoàn tất với lát cắt thực thi nguyên tử đồng bộ. [Sprint 5](docs/sprint-plans/sprint-5.md) đã phủ manifest ghim revision, trạng thái chờ ở cửa `invoke`, cửa quyết định duyệt, resume, ghi outbox cùng transaction, relay local và consumer mẫu nấc 3 chạy trên SQLite thật. Các phần đã có:

Sprint 6 bàn giao thêm [hướng dẫn author](docs/author-extension-guide.md), một lát cắt đa miền chạy được và CLI consumer thứ hai; hành vi đã kiểm chứng và giới hạn thực tế được tách riêng trong [ma trận bàn giao](#ma-trận-hỗ-trợ-đã-kiểm-chứng).


- `codology` import được từ môi trường sạch, không cần database, credential hay backend SDK.
- `codology.declarations` cung cấp primitive cấu trúc bất biến `Module`, `ObjectType`, `Value`, `Link` và `ObjectRef[T]`: identity/version tường minh, property có kiểu, Link có target, cardinality, hướng source→target, visibility và optionality tường minh, cùng `exports` đóng băng.
- `codology.declarations` cung cấp `Action`, `Function`, `Effect` và predicate approval cấu trúc: `params`, `reads`/`writes`/`calls`, `permission`, `commitRequirement`, `approval` và `effects` được đóng băng lúc khai báo; không chạy handler hay đánh giá predicate.
- Load, Link và `snapshot()` đã được triển khai; snapshot công bố graph đã link dưới dạng bất biến, tra cứu tường minh theo identity/version.
- `pin_manifest()` / `resolve_manifest()` định nghĩa một manifest bền vững cho logic của execution: root Action, child Action/Function, effect và ontology revision đã khai báo, mỗi revision kèm digest SHA-256 của source module thực sự nạp. Host giữ nhiều revision set vẫn phân giải đúng revision đã ghim, không dùng default/latest; artifact thiếu, byte đổi, kind đổi hoặc closure khác bị từ chối trước khi chạy handler. Chưa có publish pipeline hay registry.
- `engine.invoke()` đã ghi trạng thái chờ bền: declaration có `approval` chạy handler trong preview rồi bỏ preview, trả `AWAITING_APPROVAL` kèm execution ID, manifest đã pin, `material_intent` và `required_approval`; sổ yêu cầu giữ một key duy nhất, không giữ transaction hay write đơn/ngân sách/outbox. Dưới ngưỡng đi tiếp đường nguyên tử; effect đã khai báo được snapshot vào outbox trong cùng commit, chưa giao ra ngoài.

- `engine.approve()` / `engine.reject()` kiểm callback key gắn execution và approval hiện hành, fingerprint của material intent, role/permission live do host cung cấp, tenant/scope và `self_approval`; decision được ghi riêng và audit mọi attempt. `reject` hợp lệ chỉ chuyển execution sang `REJECTED` không ghi nghiệp vụ; approve hợp lệ là đầu vào cho resume, chưa phải commit.
- `engine.resume()` mở UoW mới, phân giải đúng manifest đã ghim, chạy lại root và child ở revision đó trên dữ liệu hiện tại, kiểm lại quyền requester/approver, scope, hạn/thu hồi và so `material_intent` trước khi commit. Một transaction chứa guarded write, chuyển ledger, outcome của decision và outbox intent; hết hạn, thu hồi hoặc material đổi thì cấp approval/fingerprint mới, còn guard lệch thì `StalePlan` và rollback. `codology.resume_adapter.ResumeSQLiteProvider` là adapter thật cho đường này.

- `codology.outbox` snapshot payload có kiểu của effect đã khai báo, sinh dedup ID ổn định từ `dedupKey` (mặc định gồm execution ID) và ghi intent `PENDING` trong cùng transaction với đơn, ngân sách và ledger; handler chỉ đăng ký intent, không gọi backend hay gửi thông báo.
- `codology.relay` giao lại outbox đã commit qua relay local at-least-once, dùng dedup ID bền ở bên nhận để ghi một thông báo địa phương; trạng thái effect (`PENDING`/`PENDING_RETRY`/`DELIVERED`/`FAILED`) được đọc qua cửa `effect.read` riêng, execution vẫn `COMMITTED`. `codology.relay_adapter` cung cấp store và receiver SQLite cùng bảng inbox bền cho host; không có broker hay cam kết exactly-once ngoài DB local.

- Ví dụ Procurement/Finance chạy được trên API thật (`examples/procurement_finance/`) cùng kiểm thử tích hợp và kiểm tra typing cho cả đường thành công lẫn lỗi tĩnh.
- Ví dụ thực thi (`examples/atomic_approval/`) chạy đường consumer `query → row.as_ref() → invoke` nấc 2 trên adapter SQLite thật: commit đơn và giữ ngân sách trong một transaction, replay theo `request_key`, cùng các nhánh read/invoke denial và split binding. Kiểm thử tích hợp đọc lại dữ liệu bằng connection độc lập.
- Ví dụ thực thi nấc 3 (`examples/conditional_approval/`) chạy đường `query → ref → invoke → approve/reject → resume → relay` trên adapter SQLite thật: ngưỡng chờ, replay ghim revision sau restart, callback bị từ chối/trùng, duyệt lại, tranh ngân sách, mất ack và relay lỗi; đối chiếu order/budget/ledger/outbox bằng connection độc lập.
- Ví dụ CLI consumer độc lập (`examples/purchase_order_cli/`) gọi cùng `procurement.approve_purchase_order@2.0.0` qua các cổng công khai từ một tiến trình CLI: đọc theo scope, lấy ref từ row, xử lý chờ/deny/commit, approve bằng callback key và fingerprint do engine phát hành, resume, replay/reconcile theo key gốc và relay. Nó không import consumer mẫu và không chứa ngưỡng, bảng role/quyền, SQL hay hàm dựng fingerprint; kiểm thử chạy CLI bằng subprocess và đối chiếu DB bằng connection độc lập.
- Ví dụ miền cấp quyền hạ tầng giả lập (`examples/break_glass_access/`) khai báo hai module `access_control` và `security_audit` bằng API công khai: object, typed refs, action cha/con, predicate `any_of` theo thời lượng hoặc mức nhạy cảm, role/permission và effect payload có kiểu. Load/Link/Snapshot kiểm cạnh child/effect và export; phần host bind hai phần ghi cùng outbox vào một session SQLite, chạy `query → ref → invoke → approve → resume → relay`, và test đối chiếu business/version/ledger/outbox bằng connection độc lập.
- `bind_action()` kiểm tra deployment plan cho action `ATOMIC`: capability của provider, write set bắc cầu qua `calls`, một session enlist chung và mapping ủy quyền không rộng hơn contract; không gọi handler và không mở transaction.
- `codology.adapter` mở đúng một transaction SQLite vật lý cho mọi write đã bind; `commit_guarded_writes()` là biên commit do engine/port sở hữu, rollback sạch trước commit và chỉ coi `rowcount == 1` là thành công. Predicate của mỗi guarded `UPDATE` mang key, expected revision, business guard và tenant/scope đã authorize; mapping thiếu cột tenant/scope hoặc write thiếu tenant/scope bị `UnscopedWrite` thay vì ghi theo key/version. Mỗi unit đóng connection khi transaction kết thúc (sau commit, rollback hoặc `close()`), và `SQLiteProvider` nhận `timeout` giây cho việc acquire lock. Tiền được biểu diễn bằng số nguyên đơn vị nhỏ (`MinorMoney`) với một currency cố định, không FX.
- Cửa `engine.query` (hàm `query()`) authorize principal/grant trước khi đọc, chỉ nhận predicate có pushdown đã kiểm chứng, áp tenant/scope ở adapter trước phân trang/count và phát hành ref có type/version từ row. `invoke()` chạy một handler đã khai báo sau khi kiểm quyền ghi live, resolve lại ref theo scope hiện tại, cấp `HandlerCtx` hẹp, revalidate rồi commit một transaction duy nhất cùng bản ghi ledger; publish artifact **chưa được triển khai**.
- Cửa đọc từ chối trùng canonical key trong cùng `(type, tenant)` trước khi đếm/phân trang/phát hành ref, kể cả khi hai row nằm ở hai scope khác nhau. Ref do query phát hành mang provenance tenant/scope của row ngay trong tiến trình và chỉ resolve khi provenance đó còn khớp grant hiện hành; ref lấy ở tenant khác không resolve được dù caller có grant đọc row cùng key. Host cấp key và ngăn tái dùng gây nhầm; framework không sinh key, không tombstone và không công bố wire shape cho ref.

- Fixture Link preflight binds exact versioned/exported directed edges with explicit source-FK `one` or target-FK `many` mapping, tenant/scope DDL and optionality. `discover_link_route()` searches by exact source/target definition versions and returns only one visible, authorized and capability-supported simple route; no-path, ambiguity, unavailable authority/capability and incomplete searches fail safely without exposing paths or executing a candidate. The caller-selected plan then goes through the same bounded SQLite `execute_link_route()` and `query_link_route()` gates, which reauthorize every hop, return each authorized target identity once, and never make caller-side per-hop queries or full-graph post-filters. Exhausted depth/expansion/work/time/cancel budgets never claim uniqueness or no-path. Generic `query(traverse=...)` still refuses; no inverse synthesis, association mapping or PostgreSQL claim. Host-side `HostReadAuthority` binds a verified session to live field/edge/target/Function grants for `HostLinkReadToolset` and `HostFunctionToolset`, re-reads the source for every page and Function operation, and refuses source, intermediate, target, field or Function revocation with one uniform message.
- Fixture guarded write seed cùng key/revision ở hai tenant và chạy nguyên action duyệt đơn: predicate `UPDATE` thật (quan sát qua seam của adapter) mang tenant/scope đã authorize, chỉ row đúng tenant tăng revision đúng một lần, còn scope đổi/thu hồi sau read, revision cũ, business guard sai, mapping thiếu tenant/scope và write không mang scope đều không commit; một control chứng minh `rowcount > 1` không phải là scope guard.


## Yêu cầu

- Python 3.13 (pin trong `.python-version`).
- [uv](https://docs.astral.sh/uv/) để quản lý môi trường và dependency.

## Cài đặt và tái lập

```bash
uv sync
```

Lệnh trên tạo `.venv`, cài package ở chế độ editable và cài nhóm dependency `dev` (pytest, Pyright, Ruff, `argon2-cffi`). Tích hợp host thật cài thêm extra `host` để có verifier Argon2id: `uv sync --extra host` hoặc `uv add "codology[host]"`.

Để tái lập trong môi trường tách biệt mà không thay `.venv` hiện có, đặt `UV_PROJECT_ENVIRONMENT` trước `uv sync` và giữ nó cho mọi `uv run` tiếp theo, ví dụ `UV_PROJECT_ENVIRONMENT=.tmp/verify/venv uv sync`. `.tmp/` đã được git-ignore; đây là cách gói bàn giao được chạy lại độc lập.

## Chạy kiểm tra

```bash
uv run python -c "import codology; print(codology.__version__)"
uv run python -m examples.procurement_finance
uv run python -m examples.break_glass_access
uv run python -m examples.break_glass_access --runtime
uv run python -m examples.atomic_approval
uv run python -m examples.conditional_approval
uv run python -m conformance
uv run pytest
uv run pyright
uv run ruff check .
uv run ruff format --check .
```

`uv run pyright` toàn repo hiện báo **22 lỗi có từ trước** trong `src/codology/` và các test cũ, nên không dùng làm gate cho gói bàn giao; dùng lệnh Pyright giới hạn phía dưới cho ví dụ và test mới. Hai lệnh Ruff ở trên phải exit 0, kể cả với code block Python trong tệp Markdown.

Bộ chạy `conformance` dùng hai topology độc lập, chung một expected outcome và đọc state bằng kết nối đối soát riêng. Exit `0` chỉ khi mọi topology chạy và đạt; exit `2` nghĩa là có topology mục tiêu không hội đủ điều kiện, exit `1` là ca đã chạy nhưng sai kỳ vọng. Khi thiếu driver/endpoint hoặc provider PostgreSQL, bộ chạy ghi rõ `missing precondition` và `INCOMPLETE`, không dùng provider thay thế và không đọc là xanh/conformance. Fixture FIELD (`conformance/field_fixture.py`) dùng cùng runner và consumer nhưng đổi tên bảng/cột vật lý; một lớp map trong `conformance/fieldmap.py` dịch tên field đã khai sang cột và trả `values` theo tên đã khai, không đổi declaration, handler hay caller. Fixture canonical (`conformance/canonical.py`) đổi thêm tên cột key, seed cùng key ở tenant/type khác và có biến thể DDL không unique để kiểm từ chối trùng trước page/count/ref cùng provenance của ref.

Ca đọc/resolve trên PostgreSQL dùng server cô lập do host cấp, driver `psycopg[binary]==3.3.9` đã pin trong dependency group `dev` và ba endpoint riêng cho writer, reader (read-only) và observer. Đặt `CODOLOGY_TEST_POSTGRES_DSN`, `CODOLOGY_TEST_POSTGRES_READ_DSN` và `CODOLOGY_TEST_POSTGRES_OBSERVER_DSN` trong môi trường host; `CODOLOGY_TEST_POSTGRES_SCHEMA` là tiền tố schema thử nghiệm (mặc định `codology_read_`). Giá trị DSN/secret chỉ tồn tại ở môi trường, không ghi vào repo hay artifact. Fixture `conformance/postgres.py` tạo DDL/seed FIELD trong một schema riêng cho từng ca, còn `conformance/secure_read.py` chạy cùng một câu gọi `query → row.as_ref() → resolve` trên SQLite FIELD và PostgreSQL rồi so sánh set/order/count/page và giá trị; `uv run python -m conformance.secure_read` in record môi trường không chứa secret. Fixture `conformance/postgres_unit.py` mở một connection/transaction vật lý cho `SessionPlan`, chạy guarded write xuyên module trên chính connection đó, lấy transaction id từ connection đang thực thi và đối soát state bằng observer riêng; `tests/test_postgres_unit.py` kiểm invoke không request key, rollback sau lỗi giữa chừng, writer cạnh tranh, business reject và refusal capability/session/read-only. `tests/test_postgres_ledger.py` kiểm sổ yêu cầu/replay trong cùng transaction và observer độc lập. `conformance/commit_fault.py` tiêm có kiểm soát một lỗi tại ranh giới commit (trước khi gửi COMMIT hoặc sau khi COMMIT bền mà mất xác nhận); `tests/test_postgres_commit_boundary.py` đối chiếu `UNKNOWN` không được công bố là rollback/success, không replay handler, reconcile theo key gốc với quyền đọc execution record, và observer độc lập thấy đúng đường commit bền hoặc không commit. `conformance/postgres_outbox.py` gắn declaration/handler break-glass nguyên bản vào schema PostgreSQL riêng có bảng outbox với dedup unique; `tests/test_postgres_outbox.py` kiểm intent PENDING, ledger và hai write commit trong một transaction, observer chỉ thấy sau commit, replay không enqueue lại, dedup conflict và lỗi ghi outbox rollback sạch, cùng refusal khi thiếu capability hay sai enlistment. Đây là ca lỗi tại biên, không phải failover; `conformance/postgres_approval.py` và `conformance/postgres_approval_ports.py` dùng nguyên declaration/handler của conditional approval trên schema PostgreSQL riêng: execution chờ duyệt chỉ ghi ledger rồi nhả connection, callback ghi decision/audit trong transaction riêng, và resume phân giải manifest đã ghim trên dữ liệu hiện tại rồi commit business write, ledger, outcome và outbox trong một transaction; `tests/test_postgres_approval.py` đối chiếu từng bước bằng observer và dùng authority host giả lập (role/permission/revocation) — chưa phải xác thực hay policy thật (T12/T13) và không mở retention, migration hay workflow platform. `python -m conformance` vẫn báo `INCOMPLETE` cho topology PostgreSQL vì runner chung chưa có đủ provider/outbox/host (T14), không ca nào được thay bằng provider giả.


Hồi quy trọng điểm và kiểm phạm vi mới:

```bash
uv run pytest -q tests/test_atomic_approval_example.py tests/test_conditional_approval_example.py
uv run pytest -q tests/test_break_glass_access_example.py tests/test_break_glass_access_runtime.py tests/test_purchase_order_cli.py
uv run pytest -q tests/test_conformance_harness.py tests/test_field_binding_codec.py tests/test_canonical_key_ref.py tests/test_link_ri.py tests/test_guarded_write_scope.py
uv run pyright conformance tests/test_conformance_harness.py tests/test_field_binding_codec.py tests/test_canonical_key_ref.py tests/test_link_ri.py tests/test_guarded_write_scope.py
uv run pytest -q tests/test_host_authority.py
uv run pyright src/codology/host_authority.py src/codology/host_authority_schema.py src/codology/host_authority_records.py src/codology/host_authority_reads.py src/codology/host_authority_credentials.py tests/test_host_authority.py
uv run pytest -q tests/test_host_login.py
uv run pyright src/codology/host_login.py tests/test_host_login.py
uv run pytest -q tests/test_host_bootstrap.py
uv run pyright src/codology/host_bootstrap.py src/codology/host_console.py tests/test_host_bootstrap.py
uv run pytest -q tests/test_host_recovery.py
uv run pyright src/codology/host_recovery.py src/codology/host_recovery_anchor.py src/codology/host_recovery_records.py src/codology/host_console.py tests/test_host_recovery.py
uv run pytest -q tests/test_host_grants.py
uv run pyright src/codology/host_grants.py src/codology/host_console.py tests/test_host_grants.py
uv run pytest -q tests/test_host_session.py
uv run pyright src/codology/host_session.py tests/test_host_session.py
uv run pytest -q tests/test_host_policy.py
uv run pyright src/codology/host_policy.py tests/test_host_policy.py
uv run pytest -q tests/test_host_launcher.py
uv run pyright src/codology/host_launcher.py tests/test_host_launcher.py
uv run pytest -q tests/test_host_rpc.py
uv run pyright src/codology/host_rpc.py tests/test_host_rpc.py
uv run pytest -q tests/test_host_operator.py
uv run pyright src/codology/host_operator.py src/codology/host_console.py tests/test_host_operator.py
uv run pytest -q tests/test_host_business.py
uv run pyright src/codology/host_business.py tests/test_host_business.py
CODOLOGY_HOST_RPC_LIVE=1 uv run pytest -q -s tests/test_host_rpc_live.py
CODOLOGY_HOST_BUSINESS_LIVE=1 uv run pytest -q -s tests/test_host_business_live.py
uv run pytest -q tests/test_host_policy_gates.py
uv run pyright tests/test_host_policy_gates.py tests/test_host_policy_gates_live.py
CODOLOGY_HOST_POLICY_GATES_LIVE=1 uv run pytest -q -s tests/test_host_policy_gates_live.py
uv run pytest -q tests/test_postgres_secure_read.py tests/test_postgres_unit.py tests/test_postgres_ledger.py tests/test_postgres_commit_boundary.py tests/test_postgres_outbox.py tests/test_postgres_approval.py
uv run pyright conformance/postgres.py conformance/postgres_unit.py conformance/commit_fault.py conformance/secure_read.py conformance/postgres_outbox.py conformance/postgres_approval.py conformance/postgres_approval_ports.py tests/test_postgres_secure_read.py tests/test_postgres_unit.py tests/test_postgres_ledger.py tests/test_postgres_commit_boundary.py tests/test_postgres_outbox.py tests/test_postgres_approval.py

uv run pyright examples/break_glass_access examples/purchase_order_cli \
  tests/test_break_glass_access_example.py tests/test_break_glass_access_runtime.py tests/test_purchase_order_cli.py
```

## Cấu trúc

```text
src/codology/
  __init__.py
  py.typed
  loading.py        # Load: thu thập definition, kiểm tra identity và field
  linking.py        # Link: resolve reference, export, kind và chữ ký handler
  snapshot.py       # Snapshot: graph đã link bất biến, lookup identity/version
  manifest.py       # Manifest ghim: digest artifact, resolve revision chính xác
  waiting.py        # Trạng thái chờ: canonical input, material intent, approval bền
  gate_support.py   # Kiểm tra plan/graph thuần dùng chung cho hai nhánh invoke
  decision.py       # Cửa quyết định: authority live, callback key, audit, terminal reject
  resume.py        # Resume: recompute pinned, live checks, guarded finish, reapproval
  outbox.py        # Effect intent: typed snapshot, stable dedup, bound session
  relay.py         # Relay local: outbox đã commit, at-least-once, trạng thái effect riêng
  relay_adapter.py # Store/receiver SQLite, inbox bền theo dedup ID
  results.py        # Attempt/execution record, replay có quyền và reconcile
  binding.py        # Deployment binding: capability, write set, enlistment plan
  host_authority.py       # Kho authority host-local: mutation quản trị và audit
  host_authority_schema.py # DDL versioned, kiểm schema/FK, lỗi fail-closed
  host_authority_records.py # Record bất biến account/tenant/membership/grant
  host_authority_reads.py # Đọc authority live nhất quán: account/membership/grant
  host_authority_credentials.py # Reset/retire/recover credential trong transaction
  host_login.py           # Login độc lập console: Argon2id, rehash, chống đoán
  host_session.py         # Phiên in-memory: binding subject/tenant/child, hạn, authority live
  host_policy.py          # Policy live theo operation: principal/read grant/approval authority hẹp
  host_bootstrap.py       # Bootstrap operator: admin đầu tiên, provision, passphrase policy
  host_grants.py         # Cấp/thu hồi role/permission qua console operator, audit giao dịch
  host_fixture.py       # Fixture nghiệp vụ tổng hợp: tạo/seed SQLite mới, cô lập, không ghi đè
  host_recovery.py        # Reset/disable/recover credential có audit, operator console
  host_recovery_anchor.py # Anchor bền: floor epoch và kiểm tra restore/rollback
  host_recovery_records.py # Record/error của anchor, không chứa credential
  host_console.py         # Console terminal tin cậy và CLI quản trị ngoài OMP
  host_launcher.py       # Child OMP pinned theo version: env/handles/cwd tối thiểu, quan sát cấu hình hiệu dụng
  host_rpc.py            # Kênh RPC gắn phiền: negotiate, callback, correlation, cancel/limit
  host_operator.py       # Entry point parent: login terminal, chọn tenant, spawn child, kiểm/đóng phiên
  host_business.py      # Tool đọc nghiệp vụ: projection + handle/cursor opaque gắn phiên, policy live
  host_invoke.py        # Tool invoke: claim gốc/con, ref từ handle đã lưu, guard tenant/scope
  host_records.py       # Tool record: reconcile độc lập theo request key, execution.read
  host_approval.py      # Callback approval: material intent, role/scope/tenant/deadline live
  host_break_glass.py   # Request/resume break-glass: pending, manifest ghim, authority live

  money.py          # MinorMoney: số nguyên đơn vị nhỏ, một currency
  ports.py          # Port lõi: guarded write, transaction, kết quả apply
  uow.py            # Biên commit do engine/port sở hữu
  query.py          # Đọc có policy: authorize, pushdown, cursor, count, typed ref
  engine.py         # Invoke: authorize, scoped resolve, HandlerCtx, scoped UoW
  guarded_sql.py    # Dựng predicate UPDATE: key/version/tenant/scope/business guard
  write_scope.py    # Ghim tenant/scope đã authorize từ row đã phát hành + grant live
  adapter.py        # Adapter SQLite: một session, một transaction vật lý
  declarations/
    __init__.py
    annotations.py   # giữ annotation thô, resolve ở pha Link
    behavior.py      # Action/Function/Effect và governance metadata
    handler.py       # quy ước handler duy nhất
    primitives.py    # Module/ObjectType/Value/Link/ObjectRef bất biến
examples/procurement_finance/
  common.py          # Money, Value cấu trúc dùng chung
  finance.py         # Budget, ReserveBudget, Finance
  procurement.py     # PurchaseOrder, effect, ApprovePurchaseOrder, Procurement
  model.py           # ghép nhóm, load/link/snapshot
  scenarios.py       # sáu ca lỗi tĩnh có thể chạy
  __main__.py        # entry point của ví dụ tĩnh
  runtime.py         # contract nấc 2 riêng cho child action, không approval/effect
examples/break_glass_access/
  access_control.py  # GrantRequest, effect payload, GrantAccess, AccessControl
  security_audit.py  # AuditSession, RecordSession, SecurityAudit
  model.py           # ghép hai module, load/link/snapshot
  scenarios.py       # lỗi không export và handler probe
  database.py        # schema SQLite, seed và helper đọc độc lập
  wiring.py          # deployment một session, adapter, principal, grant, authority
  consumer.py        # query -> ref -> invoke/approve/resume/relay, không policy hay SQL
  __main__.py        # entry point tĩnh và chế độ --runtime trên DB thật
examples/atomic_approval/
  database.py        # schema SQLite và dữ liệu seed hai tenant
  wiring.py          # graph, deployment plan, adapter, principal và read grant
  consumer.py        # query -> row.as_ref() -> invoke, không chép luật nghiệp vụ
  __main__.py        # entry point chạy consumer trên DB thật
examples/conditional_approval/
  declarations.py    # runtime nấc 3: approval, child, effect, revision set mới
  database.py        # schema SQLite và seed, helper đọc độc lập
  wiring.py          # deployment, adapter, principal và authority live
  consumer.py        # query/refs/invoke/callback/resume/reconcile/relay, không policy hay SQL
  __main__.py        # entry point chạy mọi kịch bản có assert
examples/purchase_order_cli/
  host.py            # host wiring: caller/resource do host cấp, không policy
  envelopes.py       # ActionResult/DecisionResult/page/relay sang JSON + bước kế tiếp
  __main__.py        # CLI query/invoke/approve/resume/reconcile/relay
conformance/
  backends.py       # probe điều kiện và factory provider thật, không stand-in
  fixtures.py       # DDL/seed hai tenant, nhiều scope, key trùng hợp lệ
  observer.py       # kết nối đọc độc lập, mở lại cho mỗi lần đọc
  topology.py       # hai topology độc lập, chung expected outcome
  runner.py         # chạy lát cắt duyệt đơn và approval/outbox, báo missing rõ
  canonical.py      # DDL/seed canonical key, đổi tên cột key, biến thể trùng không unique
  links.py          # binding/FK/unique của link, composite tenant, một-một fixture, observer
  guarded_writes.py # DDL/seed cùng key+rev hai tenant, log câu UPDATE, observer, FIELD variant

  __main__.py       # entry point: 0=tất cả đạt, 2=thiếu điều kiện, 1=ca lỗi
tests/
  test_annotations.py
  test_behavior.py
  test_binding.py
  test_transaction.py # rollback, guard/version, rowcount, tranh chấp hai connection
  test_declarations.py
  test_handler.py
  test_linking.py
  test_loading.py
  test_package.py
  test_procurement_finance_integration.py
  test_break_glass_access_example.py # Load/Link/Snapshot hai module miền giả lập
  test_break_glass_access_runtime.py # host SQLite, waiting/deny/approve/resume/relay, split binding
  test_atomic_approval_example.py # commit, denial, split binding, rollback, race, replay
  test_conditional_approval_example.py # consumer nấc 3, đối chiếu DB độc lập
  test_purchase_order_cli.py # CLI consumer thứ hai chạy subprocess, đối chiếu DB độc lập
  test_snapshot.py
  test_manifest.py   # pin/resolve revision chính xác, digest byte đã nạp, fail closed
  test_waiting.py    # Ngưỡng chờ, replay, không lock/write, tenant và KEY_MISUSE
  test_invoke.py     # DENIED/REJECTED/StalePlan, ref scope, ctx hẹp, commit/rollback
  resume_support.py  # graph, schema, provider và hook dùng chung cho resume
  test_resume_adapter.py # race, lost ack, commit bị ngắt, pin sai fail closed
  test_outbox.py     # outbox cùng commit, preview/reject không row, dedup, payload fail closed
  test_relay.py     # relay chỉ đọc committed, retry/permanent/lost ack, dedup receiver
  test_child_action.py # child đã link, ủy quyền, scope, rollback, một transaction

  test_canonical_key_ref.py # key trùng/cross-tenant, provenance ref, fail closed trước page/count
  test_link_ri.py   # binding link, FK composite tenant, unique target, rollback, race uniqueness
  test_guarded_write_scope.py # tenant/scope trong predicate, cùng key/rev khác tenant, scope đổi, unmapped


  typing/
    valid_api.py     # assert_type cho bề mặt công khai
    invalid_api.py   # lỗi kiểu có chủ đích, mỗi ignore phải cần thiết
```

## Khai báo cấu trúc

```python
from decimal import Decimal

from codology.declarations import Link, Module, ObjectRef, ObjectType, Value


class Money(Value):
    amount: Decimal
    currency: str


class Budget(ObjectType):
    identity = "finance.budget"
    version = "1.0.0"
    keyType = "B"
    limit: Money
    reserved: Money


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"
    budget = Link[Budget, "one", "navigable", "optional"]


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder,)


order_ref = ObjectRef[PurchaseOrder]
```

Identity và version phải được khai báo tường minh, không suy từ tên class. Identity là chuỗi tường minh khác rỗng; không có grammar bắt buộc hay quy tắc tiền tố theo module. Owner được lấy từ metadata của nhóm `ModuleDeclarations`, và reference liên module chỉ hợp lệ khi đích nằm trong `exports` của owner; export so theo identity, không theo class Python. Class khai báo và các collection đầu vào (`exports`, `links`, annotation) được sao chép và đóng băng lúc tạo; sửa chúng sau đó không làm đổi declaration. `exports` là ranh giới sở hữu, không phải quyền truy cập; việc kiểm tra reference liên module được thực hiện ở pha Link. Đổi tên class, file hay bảng/cột vật lý không đổi identity, version hay key tra cứu; xem [hợp đồng definition identity](docs/official/design/definition-identity.md).

## Khai báo hành vi và governance

`Action` khai báo `params` (annotation có kiểu), `reads`, `writes`, `permission` và `handler(self, ctx, ...)`; `Function` là view chỉ đọc có `result`, `reads` và `permission` riêng cho quyền gọi, được publish cùng cờ `exported` trong snapshot, chạy qua `call_function()` với input/output đã pin theo codec D1; handler đọc query/ref/traversal qua `FunctionContext` đúng dependency đã khai báo, field/edge grant live và session đóng cả khi lỗi hoặc cancel. Các nấc sau chỉ **thêm** thuộc tính: `calls` và `commitRequirement = CommitRequirement.ATOMIC` (liên module), rồi `approval` và `effects` (duyệt có điều kiện, effect sau commit). `Effect` khai `payload` (một `Value`) và `dedupKey` tùy chọn.

```python
from codology.declarations import (
    Action,
    Approval,
    Effect,
    ObjectRef,
    Param,
    Value,
)


class OrderApprovedPayload(Value):
    order: ObjectRef[PurchaseOrder]
    approved_amount: Money


class NotifyWarehouseOrderApproved(Effect):
    identity = "procurement.warehouse_order_approved"
    version = "1.0.0"
    payload = OrderApprovedPayload
    dedupKey = ("order",)


class ApprovePurchaseOrder(Action):
    identity = "procurement.approve_purchase_order"
    version = "1.0.0"
    order: ObjectRef[PurchaseOrder]
    reason: str
    reads = (PurchaseOrder,)
    writes = (PurchaseOrder,)
    permission = "purchase_order.approve"

    def handler(self, ctx, order: PurchaseOrder, reason: str) -> None: ...


approval = Approval.conditional(
    when=Param("order").normalized_amount >= 100_000,
    role="finance_director",
    self_approval=False,
)
```

`when` chỉ nhận predicate cấu trúc: so sánh `>`, `>=`, `<`, `<=`, `==`, `!=` và `all_of`/`any_of`/`not_` (hoặc `.and_`/`.or_`/`.not_`). Lambda, phép toán số học và method call bị từ chối ngay lúc khai báo, kèm tên biểu thức không được hỗ trợ. `>` và `>=` là hai toán tử khác nhau trong predicate. Khai báo không đánh giá predicate trên dữ liệu thật, không gọi handler và không giao effect.

## Load: thu thập và kiểm tra declaration

`load` nhận một hoặc nhiều `ModuleDeclarations`: mỗi nhóm gồm một `Module` và mọi definition mà module đó sở hữu, kể cả definition không nằm trong `exports`. Kết quả là `LoadedDeclarations` bất biến với ánh xạ module và definition theo identity đã khai báo.

```python
from codology import ModuleDeclarations, load

loaded = load(
    ModuleDeclarations(Procurement, [PurchaseOrder, ApprovePurchaseOrder]),
    ModuleDeclarations(Finance, [Budget, ReserveBudget]),
)
reserved = loaded.definitions["finance.reserve_budget"]
assert reserved.owner == "finance" and reserved.version == "1.0.0"
```

Load từ chối identity trùng (`DuplicateIdentity`) và field khai báo không hợp lệ (`UnknownDeclarationKey`). Cả hai lỗi đều kèm module, identity và field để author sửa; một field gõ nhầm trong thân class bị từ chối thay vì bị bỏ qua. Identity luôn lấy từ `identity` đã khai báo, không suy từ tên class: hai class cùng tên `Budget` nhưng identity khác nhau load được bình thường, và `Value` không khai identity giữ `identity = None`. Collection đầu vào được sao chép tại Load; sửa chúng sau đó không làm đổi kết quả.

Load **không** resolve reference, kiểm tra export hay gọi handler; các việc đó thuộc Link.

## Link: resolve và kiểm tra ranh giới module

`link` nhận `LoadedDeclarations` từ Load và trả `LinkedDeclarations` bất biến: mỗi definition có annotation đã resolve, chữ ký handler đã đối chiếu và các cạnh reference đã kiểm tra. Namespace được compose từ mọi definition tham gia link, nên hai module có thể tham chiếu kiểu của nhau bằng forward annotation mà không import vòng lúc chạy.

```python
from codology import ModuleDeclarations, link, load

linked = link(
    load(
        ModuleDeclarations(Procurement, [PurchaseOrder, ApprovePurchaseOrder]),
        ModuleDeclarations(Finance, [Budget, ReserveBudget]),
    )
)
approve = linked.definitions["procurement.approve_purchase_order"]
assert approve.hints["order"].target is PurchaseOrder
```

Link từ chối reference không tồn tại (`UnresolvedReference`), đích sai loại (`WrongKind`), definition liên module chưa export (`NotExported`), `ObjectRef[T]` không khớp (`ObjectRefMismatch`) và handler sai quy ước/tham số (`HandlerMismatch`). Mỗi lỗi kèm module, identity và field để author sửa. Link chỉ đọc annotation và chữ ký: không gọi handler, không suy dependency từ thân handler và không cần provider hay credential.

## Snapshot: graph đã link dưới dạng bất biến

`snapshot()` nhận `LinkedDeclarations` và trả `Snapshot` bất biến, tách khỏi class khai báo. Sửa collection đầu vào hoặc collection lấy ra từ snapshot không làm đổi dữ liệu đã công bố. Tra cứu luôn cần identity **và** version; không có `latest` hay fallback theo identity.

```python
from codology import DefinitionKey, link, load, snapshot

published = snapshot(
    link(
        load(
            ModuleDeclarations(Procurement, [PurchaseOrder, Money, ApprovePurchaseOrder]),
            ModuleDeclarations(Finance, [Budget, ReserveBudget]),
        )
    )
)
entry = published.lookup("finance.reserve_budget", "1.0.0")
assert entry.owner == "finance" and entry.kind == "Action"
assert published.versions_of("finance.reserve_budget") == ("1.0.0",)
assert DefinitionKey("finance.reserve_budget", "1.0.0") in published.entries
```

Mỗi `SnapshotEntry` có `dependencies` (cạnh `calls`/`reads`/`writes`/`params`/`links`/`effects` kèm identity, version và owner của đích) và `approval` dạng cây biểu thức bất biến. `ComparisonExpr.operator` giữ nguyên toán tử nên consumer phân biệt được `>` và `>=`, kể cả trong `all_of`/`any_of`/`not_`. Key tra cứu lấy từ identity đã khai báo: đổi tên class host không làm đổi identity hay lookup.

Tra cứu luôn dùng cặp chính xác `(identity, version)`: không có `latest`, không fallback khi version sai hoặc thiếu, và cùng một identity với hai version khác nhau trong một load set bị từ chối ở Load. Host có thể giữ nhiều revision set riêng; manifest ghim đúng revision từng set, kể cả khi cùng identity xuất hiện ở hai version. Một fixture Local kiểm các cạnh này tại [tests/test_definition_identity.py](tests/test_definition_identity.py) và [tests/test_manifest.py](tests/test_manifest.py).

`Snapshot` không công bố digest của handler: nó là view của graph đã link và không nạp artifact nào. Digest artifact được định nghĩa ở lớp manifest ngay dưới, nơi bytes thực sự nạp và phạm vi pin được xác định; không có hash tùy ý nào trong snapshot được gọi là digest. Snapshot không kéo theo engine, authorization hay execution.

## Manifest: ghim và phân giải đúng revision logic

`pin_manifest(linked, action)` nhận graph đã link và một `DefinitionKey` của root Action, rồi trả `PinnedManifest` bất biến. Manifest liệt kê đúng closure đã khai báo, chia bốn nhóm:

- `root`: Action gốc.
- `children`: mọi Action/Function reachable qua `calls` bắc cầu.
- `effects`: mọi `Effect` được khai báo bởi root hoặc child reachable.
- `ontology`: mọi `ObjectType`/`Value` có identity mà các declaration trên tham chiếu qua `params`, `reads`, `writes`, `links`, `result` hoặc `payload`.

Mỗi `ArtifactRevision` giữ `identity`, `version`, `kind` và `digest`. Digest là SHA-256 trên bytes của **source module thực sự định nghĩa declaration**, với line ending chuẩn hóa về LF. Hash cả module bao gồm thân handler và mọi helper cùng file, nên sửa logic tại chỗ làm đổi digest; handler bị gán từ module khác bị từ chối là artifact không hỗ trợ. Logic ở module khác được phủ gián tiếp vì mọi revision reachable đều được pin riêng. Import/helper từ module không nằm trong graph và `Value` anonymous nằm ngoài phạm vi pin đã hỗ trợ; `Value` anonymous chỉ được phủ bởi digest của module khai báo nó. Digest không phải intent fingerprint, identity hay version label.

Source module lúc host import là artifact được pin; sửa code đã import trong cùng tiến trình nằm ngoài biên tin cậy in-process, giống các cửa khác của package. Một host khởi động lại sẽ nạp lại đúng file và digest được kiểm trên bytes đó.

```python
from codology import (
    DefinitionKey,
    decode_manifest,
    encode_manifest,
    link,
    load,
    pin_manifest,
    resolve_manifest,
)

linked = link(load(*groups))
manifest = pin_manifest(linked, DefinitionKey("procurement.approve_purchase_order", "2.0.0"))
payload = encode_manifest(manifest)  # JSON canonical, lưu được vào record
restored = decode_manifest(payload)  # từ chối field lạ, digest sai, kind sai

# Host có thể giữ nhiều revision set; manifest chọn đúng set đã ghim.
resolved = resolve_manifest(restored, (linked_new, linked_old))
assert resolved.root.definition.version == "2.0.0"
```

`resolve_manifest()` không có default/latest. Với một hoặc nhiều `LinkedDeclarations` của host, nó chỉ chấp nhận set mà: mọi revision đã pin có mặt đúng version; closure `calls`/`effects`/ontology từ root khớp chính xác manifest; kind và digest của artifact khớp. Thiếu artifact, byte đổi, kind đổi hoặc composition trỏ sang revision khác đều raise `MissingArtifact`, `DigestMismatch`, `KindMismatch` hay `ClosureMismatch` trước khi bất kỳ handler nào chạy. `manifest_digest()` định danh chính manifest bằng bytes canonical của nó.

Đây là pin local trên graph đã link: không có registry, build artifact hay publish pipeline, và manifest không tự cấp quyền chạy logic. Approval có nhánh chờ ở cửa invoke, cửa quyết định và cửa resume; effect đã khai báo được ghi vào outbox trong commit của resume hoặc invoke dưới ngưỡng.


## Invoke chờ duyệt: ghi trạng thái bền, không giữ transaction

Với declaration có `approval`, `invoke()` chạy handler trong một UoW preview rồi đánh giá `approval.when` trên các giá trị đã resolve. `ctx.require` rớt → `REJECTED` ngay, không ghi gì. Predicate đúng → hủy preview, ghi một bản ghi ledger duy nhất và trả `AWAITING_APPROVAL` với `execution_id`, manifest đã pin, `material_intent` và `required_approval`; không có write đơn/ngân sách/outbox và không giữ session hay lock. Predicate sai → đi tiếp đường nguyên tử, không cần approver.

```python
result = invoke(..., request_key="tenant-a:alice:approve:PO-1:001")
if result.attempt.code == "AWAITING_APPROVAL":
    approval = result.execution.required_approval
    # approval.callback_key, .role, .scope, .expires_at, .self_approval
    # result.execution.material_intent.fingerprint là nội dung đã trình duyệt
```

Cùng `request_key` và intent → replay trả đúng execution đã lưu, kể cả khi host đổi revision mặc định; intent khác với key cũ bị `KEY_MISUSE`. Đọc lại cần quyền `execution.read`; tenant/principal khác không thấy record. `approval_expires_at` do host cung cấp và có hạn mặc định; ngưỡng, role và `self_approval` vẫn thuộc declaration. Outbox intent chỉ được ghi khi execution thực sự commit, kể cả trên nhánh chờ/resume; xem phần tiếp theo.


## Cửa quyết định duyệt: đúng người, đúng intent, đúng một lần

`approve()` và `reject()` nhận `execution_id`, `callback_key` (`executionId:approvalId`) và `expected_intent_fingerprint` lấy từ `material_intent` đã trình duyệt, cùng một `ApprovalAuthorityProvider` do host cung cấp dữ liệu role/permission/scope/revocation **tại thời điểm gọi**. Engine kiểm khóa đang chờ, khóa callback còn là approval hiện hành, tenant/scope, `self_approval` theo declaration, hạn và thu hồi. Quyền invoke của requester không tự cấp quyền duyệt cho chính người đó.

```python
result = engine.approve(
    provider=sqlite_provider,
    authority_provider=host_authority,
    principal=approver,
    execution_id=waiting.execution.execution_id,
    callback_key=waiting.execution.required_approval.callback_key,
    expected_intent_fingerprint=waiting.execution.material_intent.fingerprint,
    reason="budget confirmed",
)
```

Decision được ghi dưới khóa callback riêng trong cùng transaction với audit của attempt. Outsider, sai tenant/scope, mất role hoặc permission, tự duyệt bị cấm, approval hết hạn/bị thu hồi hay bị thay đều trả `DENIED` **cho callback đó**: execution vẫn `AWAITING_APPROVAL`, không có decision nào chiếm khóa, và audit ghi attempt bị từ chối tách khỏi lịch sử execution. Cùng khóa với decision/fingerprint/reason đã lưu là replay có kiểm lại authority; đổi payload với khóa cũ là `KEY_MISUSE`. `approve` hợp lệ trả attempt `AWAITING_APPROVAL` kèm `DecisionResult.decision` làm đầu vào cho resume; nó không ghi đơn, ngân sách hay outbox. `reject` hợp lệ trả `REJECTED`, chuyển đúng một lần sang terminal `REJECTED` và không ghi nghiệp vụ; replay sau đó không thêm transition. Provider SQLite dùng hai bảng `approval_decisions` và `approval_audit` cạnh `request_ledger`; xóa hoặc sửa payload decision làm callback fail closed.

## Resume: tính lại trên logic ghim, hoàn tất nguyên tử

`resume()` nhận `execution_id`, `callback_key` của decision `APPROVE` đã lưu, principal requester đang có quyền, read grant do host phát, bound plan của revision đã ghim và các revision set host đang nạp. Engine phân giải manifest đã pin, chạy lại handler root/child trên dữ liệu hiện tại, kiểm lại authority, scope, hạn/thu hồi và so `material_intent` trước khi viết. Chỉ khi mọi thứ khớp, một transaction áp dụng guarded write, chuyển ledger sang `COMMITTED` và lưu outcome của decision; guard lệch trả `StalePlan` với rollback sạch, mất ack trả `UNKNOWN` rồi đối soát bằng `reconcile()` hoặc `reconcile_execution()`.

```python
from codology.resume import reconcile_execution, resume
from codology.resume_adapter import ResumeSQLiteProvider

provider = ResumeSQLiteProvider(sqlite_provider)
result = resume(
    provider=provider,
    revisions=(graph_default, graph_pinned),
    bound=bound_pinned,
    principal=alice_with_live_permissions,
    grants=grants,
    execution_id=waiting.execution.execution_id,
    callback_key=approved.decision.callback_key,
    authority_provider=host_authority,
)
```

Approval hết hạn/bị thu hồi hoặc material đổi thì resume trả `AWAITING_APPROVAL` với approval ID, callback key và fingerprint mới; khóa cũ không commit được nữa. Decision outcome và outbox intent được lưu cùng transition tương ứng trong một transaction, nên replay hay commit bị ngắt không tạo lần ghi thứ hai. Giao effect (cùng dedup ID, trạng thái `PENDING_RETRY`/`DELIVERED`/`FAILED`) là bước tiếp theo, tách khỏi execution.


## Outbox: effect intent trong cùng transaction, giao sau commit

`Effect` khai `payload` là một `Value` có kiểu và `dedupKey` tùy chọn. Handler chỉ gọi `ctx.uow.enqueue_effect(Effect, payload=...)`: engine kiểm effect có trong `effects` của action, snapshot từng field payload thành giá trị bền (`ObjectRef`/`MinorMoney` được canonical hóa, không giữ handle sống) và tính dedup ID từ identity/version của effect cộng các field `dedupKey`; không khai `dedupKey` thì dùng execution ID. Payload sai kiểu, field ngoài khai báo, giá trị không canonical được hoặc effect ngoài `effects` bị `DENIED` trước khi có write nào.

`bind_action()` chặn declaration có `effects` trước handler nếu provider không khai `Capability.OUTBOX`, không có `effect_dedup` hoặc nếu resource `OUTBOX_RESOURCE` không enlist đúng provider/session với các write nghiệp vụ. Khi commit, `commit_guarded_writes()` ghi mỗi intent như một row `PENDING` trên **cùng unit của work** chứa guarded write và ledger; rollback hay lỗi trước commit không để lại row có thể giao. Preview `AWAITING_APPROVAL`, callback bị từ chối, `reject` hợp lệ và replay đều không tạo row mới. Relay/chạy effect là concerns riêng, không có API gửi trong `HandlerCtx`.

```python
from codology import OUTBOX_RESOURCE, Capability, Enlistment, Provider

provider = Provider(
    "orders-db",
    "sqlite",
    frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
    "sqlite:outbox",  # effect_dedup bền
)
enlistments = (
    Enlistment("procurement.purchase_order", "orders-db", "sqlite:main"),
    Enlistment(OUTBOX_RESOURCE, "orders-db", "sqlite:main"),  # cùng session
)
```

Adapter SQLite lưu row với `id` ổn định theo execution + effect, `dedup_id` và payload canonical; cùng dedup ID mà payload khác bị từ chối, còn dedup trùng payload thì không tạo row thứ hai. `execution.status` vẫn là `COMMITTED` bất kể trạng thái giao sau này.


## Relay local: giao sau commit, trạng thái effect riêng

`deliver_committed(store, receiver)` chỉ đọc các row outbox đã commit (ledger ghi `COMMITTED`) có trạng thái `PENDING` hoặc `PENDING_RETRY`; relay không gọi `invoke`, `resume`, handler hay mở lại transaction nghiệp vụ. Receiver local ghi thông báo và receipt dedup trong **một transaction SQLite**, nên cùng một `dedup_id` chỉ tạo một thông báo dù relay gửi lại sau khi mất ack. Đây là at-least-once có dedup ở phía nhận, không phải cam kết exactly-once cho broker hay hệ thống ngoài.

```python
from codology import EFFECT_READ_PERMISSION, deliver_committed, read_effect_status
from codology.relay_adapter import (
    SQLiteLocalReceiver,
    SQLiteRelayStore,
    create_relay_schema,
)

create_relay_schema("orders.sqlite3")  # bảng thuộc host, tạo một lần
store = SQLiteRelayStore("orders.sqlite3")
receiver = SQLiteLocalReceiver("orders.sqlite3")
deliveries = deliver_committed(store, receiver)
states = read_effect_status(store, reader, execution_id)  # reader có 'effect.read'
```

Giao thành công chuyển row sang `DELIVERED`. Lỗi tạm thời chuyển sang `PENDING_RETRY` và được retry cùng dedup ID; lỗi vĩnh viễn chuyển sang `FAILED` và relay không retry nữa. Nếu receiver đã ghi bền rồi mới mất ack, lần retry trả receipt `replayed=True` mà không thêm notification. Trong mọi nhánh, execution vẫn `COMMITTED`: đơn, ngân sách, ledger và outcome resume không đổi. Việc đọc trạng thái effect đi qua cửa riêng `read_effect_status()` với permission `effect.read` và scope tenant; không dùng quyền đọc execution để giao effect và không đọc execution để sửa effect.


## Deployment binding: kiểm tra plan cho `ATOMIC` và outbox


`bind_action()` ghép một action version cụ thể trong `Snapshot` với `Deployment` gồm `Provider`, `Enlistment` và `DelegationGrant`. Đây là kiểm tra **plan**: không gọi handler, không mở transaction và không chứng minh session vật lý đang mở. Runtime vẫn phải xác nhận transaction thật trước khi commit.

```python
from codology import (
    OUTBOX_RESOURCE,
    Capability,
    DefinitionKey,
    DelegationGrant,
    Deployment,
    Enlistment,
    Provider,
    bind_action,
)


deployment = Deployment(
    providers=(
        Provider(
            "orders-db",
            "sqlite",
            frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
            "sqlite:outbox",
        ),
    ),
    enlistments=(
        Enlistment("procurement.purchase_order", "orders-db", "sqlite:main"),
        Enlistment("finance.budget", "orders-db", "sqlite:main"),
        Enlistment(OUTBOX_RESOURCE, "orders-db", "sqlite:main"),
    ),
    delegations=(
        DelegationGrant(
            caller="procurement.approve_purchase_order",
            call="finance.reserve_budget",
            permission="budget.reserve",
        ),
    ),
)
bound = bind_action(
    published,
    deployment,
    DefinitionKey("procurement.approve_purchase_order", "2.0.0"),
)
assert bound.session is not None
assert bound.session.session == "sqlite:main"
assert {write.resource.identity for write in bound.writes} == {
    "procurement.purchase_order",
    "finance.budget",
}
```

Binding kiểm tra năm điều:


- Provider của mọi write bắt buộc phải khai báo `Capability.ATOMIC_TRANSACTION` khi action hoặc một child reachable qua `calls` có `commitRequirement = CommitRequirement.ATOMIC`; thiếu thì `MissingCapability`.
- Write set là **bắc cầu**: `writes` của action cộng `writes` của mọi action/function reachable qua `calls`. Resource chưa enlist bị `UnboundWrite`, kể cả write chỉ do child khai báo.
- Mọi write bắt buộc phải cùng một `Enlistment.session`. Hai enlistment độc lập — dù cùng provider kind hay cùng nhãn DB — bị `NoSharedTransaction`; cùng session label do hai provider khai báo bị `InconsistentSession`.
- `DelegationGrant` là tùy chọn, nhưng nếu có cho một caller reachable thì phải khớp một call `Action` đã khai báo (`UndeclaredCall`), dùng principal `requester` chứ không phải service identity (`AmbientServiceIdentity`), và lặp đúng `permission` của child (`PermissionBroadened`). Không có grant nghĩa là engine dùng quyền live của requester; grant không thể mở rộng quyền.
- Với action khai `effects`, provider phải có `Capability.OUTBOX` và `effect_dedup`, và resource `OUTBOX_RESOURCE` phải enlist đúng provider/session với write; thiếu capability hoặc lệch session bị `MissingCapability`/`EffectSessionMismatch` trước handler.


`BoundAction` trả `writes` kèm `via` (đường đi từ root qua `calls`), `calls`, `delegations`, `session` và `effects` (revision effect kèm dedup store) — plan một session dùng cho UoW. Metadata `ATOMIC` đã bind **không** chứng minh backend đáp ứng atomicity; phần đó thuộc adapter và kiểm chứng runtime.



## Transaction vật lý và guarded write

`SQLiteProvider` là adapter file-backed cho đúng một session đã bind. `commit_guarded_writes()` mở một `BEGIN IMMEDIATE` trên một connection, áp dụng mọi `GuardedWrite` trên connection đó rồi commit **một lần**; bất kỳ lỗi nào trước commit đều rollback. Handler không nhận được `commit`/`rollback` và không thấy connection. Write session bật `PRAGMA foreign_keys = ON`: FK/unique do DDL của host khai báo được database enforce, vi phạm ném `ConstraintViolation` và rollback cả unit trước khi ledger/outbox được ghi.

```python
from decimal import Decimal

from codology import bind_action  # plan = SessionPlan từ bind_action()
from codology.adapter import ResourceBinding, SQLiteProvider
from codology.money import MinorMoney
from codology.ports import Assignment, Condition, GuardedWrite
from codology.uow import commit_guarded_writes

amount = MinorMoney.from_decimal(Decimal("40000"), "VND")
provider = SQLiteProvider(
    "orders.sqlite3",
    "sqlite:main",
    (
        ResourceBinding(
            "finance.budget",
            "1.0.0",
            "budgets",
            ("balance",),
            currency="VND",
            tenant_column="tenant",
            scope_column="scope",
        ),
        ResourceBinding(
            "procurement.purchase_order",
            "1.0.0",
            "purchase_orders",
            ("status", "approved_amount"),
            currency="VND",
            tenant_column="tenant",
            scope_column="scope",
        ),
    ),
)
results = commit_guarded_writes(
    provider,
    plan,
    (
        GuardedWrite(
            "finance.budget",
            "B-001",
            1,
            (Assignment("balance", "add", -amount),),
            (Condition("balance", ">=", amount),),
            tenant="tenant-a",
            scopes=("team-1",),
        ),
        GuardedWrite(
            "procurement.purchase_order",
            "PO-001",
            1,
            (
                Assignment("status", "set", "APPROVED"),
                Assignment("approved_amount", "set", amount),
            ),
            (Condition("status", "==", "PENDING_APPROVAL"),),
            tenant="tenant-a",
            scopes=("team-1",),
        ),
    ),
)
assert all(result.rowcount == 1 for result in results)
```

Mỗi guarded write gồm `expected_version`, phép gán, điều kiện nghiệp vụ và **tenant/scope đã authorize**. Adapter đưa cả bốn thành một predicate `key = ? AND version = ? AND tenant = ? AND scope IN (?) AND ...`, tăng version đúng một lần trong cùng `UPDATE`, và không dựa vào việc lần đọc trước đã lọc tenant/scope. `rowcount != 1` ném `StalePlan` và không ghi đè. Mapping không có `tenant_column`/`scope_column` hoặc write không mang tenant/scope bị `UnscopedWrite` và rollback — không có đường ghi chỉ theo key/version. Engine lấy tenant/scope từ provenance của row đã phát hành, resolve lại và coi việc tenant/scope đổi sau khi đọc là `StalePlan`. `SQLiteProvider(write_observer=...)`/`WriteStatement` chỉ là seam quan sát câu `UPDATE` thật cho conformance, không cấp quyền. Adapter chỉ nhận `int`, `str`, `bytes`, `None` và `MinorMoney` — `float`/`Decimal` thô bị từ chối; `MinorMoney` được kiểm currency theo resource. Tiền lưu dưới dạng số nguyên đơn vị nhỏ, một currency cho ví dụ; không quy đổi, không FX.

Đây là bằng chứng cơ chế trên SQLite file và **một** interleaving có điều khiển, không phải chứng minh mọi lịch chạy hay hành vi PostgreSQL/ERP. Session được xác nhận lúc mở transaction (`SessionMismatch` nếu plan trỏ session khác); ledger, authorize và handler vẫn thuộc task sau.

## Đọc có policy và typed ref

`query()` là cửa đọc duy nhất: kiểm grant của principal, từ chối predicate không có pushdown đã kiểm chứng, rồi giao cho adapter áp tenant/scope trong cùng `WHERE` dùng cho rows và count. Cursor là token mờ gắn definition, grant, predicate, sort, revision policy và fingerprint codec/binding; dùng lại cursor ở tenant/key/intent/policy/binding khác bị từ chối. Order bằng một cột tường minh với `NULLS LAST` và khóa làm tie-break, keyset xử lý cả hàng `NULL`, nên phân trang ổn định trong cùng tập đã authorize. Không có `list_raw`, `count_unfiltered` hay đường đọc trực tiếp bỏ qua cửa này. `aggregate(operation="count")` đi qua cùng cửa đó và trả số nguyên đếm trên toàn tập đã authorize — không phải kích thước page hay bản đọc thô; policy chặn cả field đầu vào lẫn operation kết quả. Mọi phép tổng hợp khác (`sum`, `avg`, `min`, `max`, group-by) bị từ chối rõ trước khi gọi provider, không suy từ page, không đổi đơn vị hay rớt sang float.

```python
from codology import (
    Comparison,
    DefinitionKey,
    OrderBy,
    Principal,
    ReadGrant,
    query,
)
from codology.adapter import ResourceBinding, SQLiteProvider
from examples.procurement_finance.procurement import PurchaseOrder

definition = DefinitionKey("procurement.purchase_order", "1.0.0")
provider = SQLiteProvider(
    "orders.sqlite3",
    "sqlite:main",
    (
        ResourceBinding(
            "procurement.purchase_order",
            "1.0.0",
            "purchase_orders",
            ("status", "approved_amount"),
            tenant_column="tenant",
            scope_column="scope",
        ),
    ),
)
principal = Principal("alice", "tenant-a", frozenset({"purchase_order.read"}))
grant = ReadGrant("alice", definition, "tenant-a", ("team-1",), "purchase_order.read")
page = query(
    provider=provider,
    principal=principal,
    grant=grant,
    from_=definition,
    target=PurchaseOrder,
    order=OrderBy("created_at"),
    predicate=Comparison("status", "==", "PENDING_APPROVAL"),
    limit=20,
    count_requested=True,
)
ref = page.rows[0].as_ref()  # VersionedRef[PurchaseOrder]: identity, version, instance_version
```

Tập được hỗ trợ trong adapter đầu: so sánh `==`, `!=`, `>`, `>=`, `<`, `<=` trên cột đã map và `all_of` của các so sánh đó; giá trị là `str`, `int`, `None` hoặc `MinorMoney`. Không hỗ trợ traversal (kể cả cạnh `internal`), predicate tổng quát, arithmetic hay postfilter không biên: mọi ca đó trả `UnsupportedSecureQuery` mà không trả row hay count. Đây là pushdown trung thực trên SQLite; chưa có nhánh bounded evaluation phía engine, chưa phải bằng chứng cho provider khác.

## Schema logical cho projection đọc

`LogicalSchema` gắn một `DefinitionKey` đã pin với các field logic của declaration và tách **enforced** (`accepts`, `required`, `nullable`) khỏi metadata **descriptive** (`description`, `unit`, `sensitivity`). Một `ReadRequest` chọn field và nêu field dùng làm filter/sort; authority do host cung cấp cho từng lời gọi (`FieldGrant` hoặc đối tượng có `permits`). `project()`/`project_row()` trả `ReadProjection` chỉ chứa field đã chọn, đã validate và được phép; `describe_projection()`/`visible_fields()` là bề mặt inspect/diagnostics. `query_projection()` kiểm authority cho cả field của request lẫn field thực tế của `order`/`predicate` **trước** khi gọi provider; mỗi `ProjectedRow` chỉ mang `ref` (versioned ref do row phát hành) và projection đã đỏ hóa, không giữ `QueryRow.values` thô.

```python
from codology import (
    DefinitionKey,
    FieldGrant,
    FieldSpec,
    LogicalSchema,
    ReadRequest,
    project,
)
from examples.procurement_finance.procurement import PurchaseOrder

definition = DefinitionKey("procurement.purchase_order", "1.0.0")
schema = LogicalSchema(
    definition,
    PurchaseOrder,
    {"status": FieldSpec(lambda value: type(value) is str)},
)
view = project(
    schema,
    {"status": "APPROVED"},
    ReadRequest(("status",)),
    FieldGrant(definition, frozenset({"status"})),
)
assert view.status == "APPROVED"
```

Field không được chọn thì vắng mặt; `NULL` trên field nullable là `None`; field bị cấm, field dùng làm filter/sort mà không có quyền, hoặc thiếu authority thì toàn request fail closed — không âm thầm bỏ field, không trả `NULL` hay default. Default đã khai chỉ là metadata và không bao giờ điền vào dữ liệu thiếu khi đọc. API này **không** tự kết nối host authority, không tạo đường đọc bỏ qua `query()`/grant và chưa thi hành policy field tại query gate; kiểu value do validator do caller cung cấp quyết định, chưa có codec/FX hay tập kiểu cố định.

`query_projection()` là consumer công khai ủy quyền field rồi chạy `query()` và `project_row()` trên từng row, trả về `ref` thay vì row thô; `project_resolved()` là consumer trong handler nhận object đã resolve. [Consumer SQLite chạy được](examples/logical_projection/runtime.py) dùng cùng một schema ở cả hai đường, với `FieldGrant` chỉ là policy trong process. Xem [hợp đồng property](docs/official/design/property-metadata-model.md) §6.1, [test schema](tests/test_logical_schema.py) và [test consumer](tests/test_logical_schema_integration.py).

## Codec value typed trên provider đã cấu hình

`ValueCodec` khóa một phiên bản definition, revision codec, kiểu Python chính xác của từng field, cột vật lý và storage profile do host khai báo; không suy kiểu từ annotation, tên cột, kiểu SQL hay dữ liệu. `TypedProvider` áp codec đó ở cửa đọc và guarded write của provider đã cấu hình, dùng lại validator từ `FieldSpec` **trước encode và sau decode**. Giá trị giữ nguyên kiểu native: `str` UTF-8 scalar (không NUL/surrogate lẻ), `int` trong `i64`, `bool` đúng `True`/`False` (SQLite lưu `0/1`), `None` chỉ trên field nullable, `False` khác `NULL` và field bị thiếu. `Decimal` finite có scale nguyên `0..18` và unit `unitless`/`percent_point` được lưu thành coefficient `i64` đúng scale, decode về `Decimal` đúng scale đã pin; `MinorMoney` lưu `minor` `i64` dưới currency ba chữ hoa ASCII và exponent nguyên `0..18` do host pin cho mọi field money của resource.

`date` là ngày lịch Gregory, lưu số ngày nguyên tính từ `1970-01-01` (epoch = `0`, có số âm), decode chỉ trong `date.min..date.max` và không đổi thành midnight instant. `datetime` phải aware theo UTC hoặc fixed offset `datetime.timezone`; kết quả decode luôn là UTC, lưu số microsecond `i64` tính từ `1970-01-01T00:00:00Z` mà không dùng `timestamp()` float, giờ địa phương hay DST. `timedelta` là elapsed time, lưu tổng microsecond `i64` có dấu từ days/seconds/microseconds nguyên. Naive datetime, timezone có tên, sai kiểu, ngày ngoài lịch, microsecond ngoài `datetime.min..max`, vượt `i64` và dữ liệu vật lý hỏng đều bị từ chối; offset đầu vào không được lưu lại và không có phép chuyển unit hay làm tròn ngầm.

```python
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from codology import (
    DecimalSpec,
    DecimalUnit,
    DefinitionKey,
    FieldSpec,
    LogicalSchema,
    LogicalType,
    MinorMoney,
    MoneySpec,
    TypedProvider,
    ValueCodec,
)

definition = DefinitionKey("procurement.purchase_order", "1.0.0")
schema = LogicalSchema(
    definition,
    PurchaseOrder,
    {
        "status": FieldSpec(lambda value: type(value) is str),
        "active": FieldSpec(lambda value: type(value) is bool),
        "discount_rate": FieldSpec(DecimalSpec(2, DecimalUnit.PERCENT_POINT).accepts),
        "created_at": FieldSpec(lambda value: type(value) is datetime),
        "effective_on": FieldSpec(lambda value: type(value) is date),
        "settlement_window": FieldSpec(lambda value: type(value) is timedelta),
        "settlement_amount": FieldSpec(MoneySpec("USD", 2).accepts),
    },
)
codec = ValueCodec.bind(
    schema,
    types={
        "status": LogicalType.TEXT,
        "active": LogicalType.BOOLEAN,
        "discount_rate": LogicalType.DECIMAL,
        "settlement_amount": LogicalType.MONEY,
        "created_at": LogicalType.INSTANT,
        "effective_on": LogicalType.DATE,
        "settlement_window": LogicalType.DURATION,
    },
    specs={
        "discount_rate": DecimalSpec(2, DecimalUnit.PERCENT_POINT),
        "settlement_amount": MoneySpec("USD", 2),
    },
    columns={
        "status": "po_status",
        "active": "po_active",
        "discount_rate": "po_discount_coeff",
        "settlement_amount": "po_settlement_minor",
        "created_at": "created_epoch",
        "effective_on": "po_effective_day",
        "settlement_window": "po_window_us",
    },
    table="po_doc",
    passthrough=("id", "version", "tenant", "scope"),
)
provider = TypedProvider(configured_provider, (codec,), database=path)
rate = Decimal("12.50")                # 12.50 percent points, not a 0.125 ratio
amount = MinorMoney("USD", 1250)       # 12.50 USD at exponent 2
instant = datetime(2024, 2, 29, 1, 2, 3, 456789, tzinfo=timezone.utc)
day = date(2024, 2, 29)                # a calendar date, not an instant
span = timedelta(seconds=-90)          # signed elapsed microseconds
```

`query()` và `GuardedWrite` đi qua provider này với consumer/handler không đổi; [test codec](tests/test_value_codec.py) và [test temporal](tests/test_temporal_value_codec.py) chạy trên SQLite file-backed với field map đổi tên và observer độc lập, gồm round-trip percent point/minor money, ngày nhuận, instant trước/sau epoch, fixed-offset tương đương UTC, duration âm/0/dương, sai kiểu/offset/pin, lệch version/DDL, corruption và hai đầu `i64`. Cấu hình host dùng chung cho ví dụ nằm ở `examples/atomic_approval/wiring.py`; consumer đọc giá trị đã decode qua `typed_settlement()`, `typed_temporal()` và lọc theo `MinorMoney` bằng `find_orders_by_settlement()`. [Test trang](tests/test_query_pages.py) nạp operand `bool` equality, `Decimal`/date/instant range qua cùng codec, kiểm `NULLS LAST` + tie-break, keyset/final page/count và cursor gắn policy/filter/order/binding; [test aggregate](tests/test_query_aggregate.py) kiểm count toàn tập đã authorize, kiểu `int`, rỗng/NULL, canary ẩn, policy input/result và refusal các phép không hỗ trợ. Chỉ `count` được mở; chưa có aggregate mở rộng, snapshot xuyên request hay public wire format. Xem [quyết định codec](docs/sprint-plans/sprint-9.md#d1-value-codec) và [hợp đồng Value](docs/official/design/value-model.md).

## Object có kiểu từ đọc đã authorize

`codology.typed_object` là bề mặt runtime materialize instance có kiểu từ `query()` đã authorize, từ projection có kiểu và từ object engine resolve cho handler. `ObjectMaterializer` dùng chung `LogicalSchema` và `ValueCodec` đã ghim cho đúng phiên bản definition; `TypedObject` bất biến, giữ giá trị đã decode ngay tại cửa đọc, không gọi provider lại, không điền default, không lộ cột vật lý hay field bị cấm. Host gắn một lần key do mình phát hành (`KeyLedger`), field authority và bằng chứng DDL có ràng buộc `UNIQUE` toàn phần trên `(tenant, key)` (`inspect_unique_key`); consumer nhận qua `ObjectReadGate` do host cung cấp, không tự dựng authority hay ledger. Bằng chứng không chỉ là đường dẫn: nó gắn định danh tệp chính xác (device/inode sau khi resolve alias/symlink) và ánh xạ table/tenant/key do chính provider khai báo. `query_objects()` đối chiếu định danh và ánh xạ của provider hiện tại trước khi đọc, nên bằng chứng của database A không chứng minh provider B dù DDL giống hệt và B chưa có row trùng. Host dựng gate bằng `typed_read_gate(provider)` để lấy bằng chứng từ đúng storage của provider; copy sang file khác, thay file tại cùng path, đổi mapping hoặc provider không chứng minh được định danh đều fail closed, còn alias của cùng một tệp vẫn khớp. Index `UNIQUE` từng đoạn (partial) không được chấp nhận làm bằng chứng, và bằng chứng được đối chiếu lại với DDL hiện hành mỗi lần materialize — DDL đổi thì fail closed. Không có ràng buộc vật lý được chứng minh thì fail closed — không dùng tập `seen` trong process thay cho uniqueness xuyên trang/request/process. Projection gắn với đúng row đã phát hành ref (key, tenant, revision), nên ghép nhầm projection/ref bị từ chối. Seal và provenance chỉ là chống lạm dung trong process, không phải sandbox hay authority: biên được enforcement là grant sống kiểm lại lúc resolve/invoke, tenant/scope của provider và ràng buộc DB. `instance_version` là revision state, tách khỏi version definition. Ref của object chỉ là handle có kiểu, không cấp quyền.

```python
from examples.atomic_approval.consumer import typed_objects
from examples.atomic_approval.wiring import typed_read_gate

gate = typed_read_gate(provider)       # host lấy bằng chứng từ storage của provider
page = typed_objects(provider, principal, grants, gate=gate)
order = page.objects[0]
order.identity           # LogicalKey: definition + tenant + key do host cấp
order.status             # str, cùng kiểu mà handler thấy qua invoke
order.settlement_amount  # MinorMoney theo currency/exponent đã pin
order.revision           # revision state, không phải version definition
order.ref                # handle có kiểu; resolve vẫn kiểm grant live
```

Đường trên là runtime trong `codology`; field map đổi tên cột trong `conformance/` chỉ là tiện ích kiểm chứng, không phải capability sản phẩm. [Test tập trung](tests/test_typed_object.py) chạy SQLite file-backed qua public API và handler `invoke()` thật, đối chiếu cùng semantic type giữa đọc và handler, kiểm uniqueness khi phân trang/đa request/đa luồng, từ chối khi thiếu bằng chứng DDL, authority do caller tự dựng, ghép nhầm projection/ref và giả seal; cũng kiểm hai database thật (A có constraint, B không có constraint hoặc DDL giống hệt nhưng file khác), ánh xạ sai, provider không chứng minh được định danh, alias/reopen cùng file và thay file tại cùng path, cùng key thiếu/trùng, cross-type/cross-tenant, corruption, denied field và không lazy I/O. Chưa có policy field live, traversal, Function, PostgreSQL hay wire ref.

## Invoke đồng bộ và scoped UoW

`invoke()` là cửa ghi duy nhất: nó lấy graph đã Link, plan đã bind từ đúng graph đó, ref do `query()` phát hành và các grant đọc hiện tại. Trước khi chạy handler, engine kiểm quyền invoke live của principal, từ chối declaration có `approval` mà synchronous invoke không thực hiện được, đối chiếu ref với kiểu tham số đã khai báo rồi resolve lại từng row qua cửa đọc theo tenant/scope. Effect đã khai báo và có outbox binding thì được phép enqueue; ref tự dựng, ref sai kiểu, ref ngoài scope hoặc ref cũ đều không tới được handler.


```python
from codology import DefinitionKey, bind_action
from codology.engine import invoke

definition = DefinitionKey("procurement.purchase_order", "1.0.0")
ref = page.rows[0].as_ref()  # từ query() đã authorize ở trên
result = invoke(
    linked=linked,  # kết quả link() của cùng graph
    action=DefinitionKey("procurement.approve_order", "1.1.0"),
    bound=bound,  # bind_action(snapshot(linked), deployment, action)
    provider=provider,  # adapter vừa fetch/resolve vừa begin(plan)
    principal=principal,
    grants={definition: grant},
    parameters={"order": ref, "reason": "approved after budget check"},
)
assert result.attempt.code == "COMMITTED"
```

Handler chỉ nhận `HandlerCtx`: `principal` chỉ đọc, `reads`/`writes`/`calls` đúng khai báo, `require`, `resolve`, `call`, `uow.register_mutation` và `uow.enqueue_effect`. Không có connection, credential, SQL, `commit` hay `rollback` và cũng không có API gửi thông báo; mutation và effect chỉ được đăng ký, rồi nằm trong write set/outbox đã bind. Engine revalidate version/scope trước khi commit rồi gọi `commit_guarded_writes()` trên đúng session đã bind: mọi write và outbox intent trong execution dùng chung một transaction vật lý, guard không khớp thì rollback toàn bộ.


`ActionResult` gồm `attempt` (`code`: `COMMITTED`, `DENIED`, `REJECTED` hoặc `StalePlan`), `execution` và kết quả các write. `DENIED` và `StalePlan` không tạo execution record và không đổi DB; `REJECTED` do `ctx.require` là outcome nghiệp vụ có record terminal; `COMMITTED` mang record kèm các mutation đã chấp nhận, danh sách child revision đã chạy và outbox intent đã ghi cùng commit. `ctx.call` chỉ dispatch khi đích nằm trong `calls`, có delegation grant đúng quyền của requester và tồn tại ở đúng revision đã link; gọi ngoài khai báo fail closed. Sổ request/result bền vững, replay theo `request_key` không tạo row outbox thứ hai.


Lỗi hạ tầng ở cửa giao dịch — provider không mở đúng session đã bind, `BEGIN IMMEDIATE` không lấy được lock trong `timeout`, hay commit không xác nhận được — trả `attempt.code = "UNKNOWN"` với `execution = None` và không có write result. Port phân biệt `TransactionUnavailable` (không mở/dùng được transaction, chưa commit) với `CommitOutcomeUnknown` (đã thử commit nhưng không rõ kết quả); engine không gộp chúng vào `DENIED`/`REJECTED`/`StalePlan` và không tự nhận đã rollback. Caller phải `reconcile` hoặc lookup ledger trước khi retry cùng `request_key`; exception không thuộc lớp hạ tầng này vẫn propagate.

## Child Action qua ủy quyền thu hẹp

`ctx.call("finance.reserve_budget", ...)` chỉ dispatch tới Action đã khai báo trong `calls` và đã link ở đúng identity/version. Engine kiểm delegation grant của requester, quyền live của child (`budget.reserve`) và resolve lại ref qua grant hiện tại; child nhận `HandlerCtx` riêng với `reads`/`writes` của chính nó nhưng dùng chung registration list, nên mọi write của cha và con nằm trong một `commit_guarded_writes()` duy nhất. Child `REJECTED` hoặc `DENIED` làm toàn bộ execution không commit; write trực tiếp từ Procurement vào `Budget` và call không khai báo đều fail closed.

```python
result = invoke(
    linked=linked,  # graph nấc 2 của runtime.py
    action=DefinitionKey("procurement.approve_purchase_order", "1.1.0"),
    bound=bound,  # delegation grant REQUESTER + budget.reserve
    provider=provider,
    principal=principal,  # cần purchase_order.approve và budget.reserve
    grants=grants,
    parameters={
        "order": order_ref,
        "budget": budget_ref,
        "reason": "approved after budget check",
        "amount": MinorMoney.from_decimal(Decimal("40000"), "USD"),
    },
)
assert result.attempt.code == "COMMITTED"
assert result.execution is not None
assert result.execution.children == (DefinitionKey("finance.reserve_budget", "1.0.0"),)
```

`examples/procurement_finance/runtime.py` là contract nấc 2 riêng, tách khỏi ví dụ tĩnh nấc 3 trong `procurement.py`: không `approval`, không `effects` và handler thật chạy được. `invoke` từ chối declaration nấc 3 thay vì bỏ qua metadata để chạy demo. `tests/test_child_action.py` kiểm revision đã link, export/call đã khai báo, quyền và scope của requester, rollback khi child từ chối và một transaction vật lý cho cả hai write.

## Sổ yêu cầu/kết quả đồng bộ bền

`invoke(..., request_key="...")` gắn một khóa có phạm vi `tenant / requester / action identity` với dấu vân tay intent do engine recompute từ action/version đã ghim và tham số đã canonicalize (ref mang type, definition version và row version; `MinorMoney` giữ currency và đơn vị nhỏ). Dấu vân tay không lấy thân handler. Engine mở transaction đã bind trước khi chạy handler để kiểm key ngay trong transaction đó: cùng key/intent thì trả kết quả đã lưu mà không chạy lại handler, còn key trùng nhưng intent khác bị `DENIED` với `reason="KEY_MISUSE"`. Bản ghi ledger, hai business write và ràng buộc duy nhất được commit cùng một lần; rollback không để lại hàng `COMMITTED`, và attempt bị từ chối không tạo execution record.

```python
result = invoke(..., request_key="tenant-A:alice:approve:PO-1:001")
replay = invoke(..., request_key="tenant-A:alice:approve:PO-1:001")
assert replay.execution is not None and replay.execution.deduplicated is True
```

Sau khi mất phản hồi, `reconcile(provider, principal, action, request_key)` đọc bản ghi bằng quyền `EXECUTION_READ_PERMISSION` trên một connection mới. Không có bản ghi đáng tin thì trả `UNKNOWN`, không suy `FAILED` và không gọi lại handler. Replay qua `invoke` vẫn kiểm quyền invoke live của requester; quyền đọc chỉ đủ để tra cứu. Khác tenant/principal/action không dùng chung kết quả.

`tests/test_request_ledger.py` kiểm một transaction cho ledger và hai write, rollback sạch, replay sau mất phản hồi không chạy handler lần hai, race cùng key, intent lệch, tách biệt scope và quyền đọc/ghi của bản ghi.

## Ví dụ thực thi query → ref → invoke

`examples/atomic_approval/` bàn giao đúng đường consumer trên adapter thật:

```bash
uv run python -m examples.atomic_approval
```

Ví dụ tạo một file SQLite mới, đọc đơn `PENDING_APPROVAL` qua `query`, lấy `VersionedRef[PurchaseOrder]` bằng `row.as_ref()`, rồi gọi `invoke` cho `ApprovePurchaseOrder@1.1.0`. Nó dùng contract nấc 2 trong `examples/procurement_finance/runtime.py`, không chạy declaration nấc 3. Handler của Procurement và Finance giữ toàn bộ luật nghiệp vụ; phần consumer chỉ có `query`, `as_ref` và `invoke`, không tự kiểm quyền, không tự tính ngân sách và không SQL.

Kết quả in ra gồm `COMMITTED` với hai write cùng một transaction id, replay cùng `request_key` với `deduplicated=True` và không giữ transaction sau replay, `reconcile` qua connection mới, và các nhánh `ReadDenied`, `UnsupportedSecureQuery`, invoke `DENIED` và `NoSharedTransaction`. Mọi kỳ vọng được assert, nên script thoát khác 0 nếu hành vi đổi.

`tests/test_atomic_approval_example.py` chạy chính các hàm consumer này rồi đọc lại DB bằng connection độc lập cho sáu nhóm: commit, read/invoke denial, split binding, rollback sau write đầu, hai đơn tranh một budget và replay sau mất phản hồi. Cách chạy, tập query được hỗ trợ và non-claims nằm ở [`examples/atomic_approval/README.md`](examples/atomic_approval/README.md).

## Ví dụ consumer nấc 3: chờ duyệt và tiếp tục

`examples/conditional_approval/` bàn giao toàn bộ đường consumer trên adapter SQLite thật:

```bash
uv run python -m examples.conditional_approval
```

Consumer đọc đơn qua `query`, lấy `VersionedRef` từ `row.as_ref()`, `invoke` action có `approval`/`effects`, rồi dùng callback key và fingerprint do engine phát hành cho `approve`/`reject`, gọi `resume`, `reconcile` và `read_effect_status`, cuối cùng giao outbox qua `deliver_committed`. Không có policy hay SQL trong caller; ngưỡng, role và `self_approval` nằm ở declaration, authority live do host cung cấp.

Kết quả in ra gồm: dưới ngưỡng commit thẳng, tại ngưỡng chờ mà không ghi/không giữ transaction, replay sau restart dù revision mặc định đổi, callback outsider/`KEY_MISUSE` không chiếm key, duplicate idempotent, reject terminal, material đổi thì duyệt lại, hai resume tranh một budget chỉ ghi reservation một lần, mất ack commit vẫn reconcile được `COMMITTED`, và relay transient/permanent/lost ack giữ execution `COMMITTED` với đúng một thông báo địa phương. Mọi kỳ vọng được assert.

`tests/test_conditional_approval_example.py` chạy chính các hàm consumer này rồi đọc lại bằng connection độc lập cho 13 ca: entry point, commit dưới ngưỡng, chờ không ghi/không giữ lock, restart/pin, deny/duplicate, reject, duyệt lại, tranh chấp, mất ack commit, ba nhánh relay và cửa đọc effect theo quyền/tenant. Hướng dẫn và non-claims nằm ở [`examples/conditional_approval/README.md`](examples/conditional_approval/README.md).

## Ví dụ CLI consumer độc lập

`examples/purchase_order_cli/` là consumer thứ hai của đúng action `procurement.approve_purchase_order@2.0.0`: một tiến trình CLI gọi trực tiếp các cổng công khai, dùng lại host contract của ví dụ conditional-approval nhưng **không import** `examples/conditional_approval/consumer.py`. CLI chỉ chọn caller do host cấp (`requester`, `approver`, `outsider`) và resource mà host đã map; ngưỡng, bảng role/quyền, logic giữ ngân sách, SQL và hàm dựng fingerprint không có trong mã CLI.

```bash
uv run python -m examples.purchase_order_cli install --db .tmp/purchase-order-cli/orders.sqlite3
uv run python -m examples.purchase_order_cli query --db .tmp/purchase-order-cli/orders.sqlite3 --status PENDING
uv run python -m examples.purchase_order_cli invoke --db .tmp/purchase-order-cli/orders.sqlite3 \
  --order PO-1 --budget B-1 --reason "approved after budget check" \
  --request-key tenant-a:alice:approve:PO-1:001
```

`query` chỉ trả `PO-1` dù DB còn `PO-9` tenant khác. `invoke` trả envelope `AWAITING_APPROVAL` với ref lấy từ `row.as_ref()`, callback key/fingerprint do engine cấp và bước kế tiếp `approve`. Replay `invoke` cùng `request_key` **trong lúc execution còn chờ** trả cùng execution với `deduplicated=True` và không ghi thêm. Sau commit, CLI phải dùng `reconcile --request-key` (hoặc `--execution-id`) để lấy lại cùng execution: CLI luôn query lại nên ref mang version mới, intent vì thế khác và `invoke` cùng key trả `DENIED`/`KEY_MISUSE`, không tăng version hay giữ ngân sách thêm. `approve --as approver` dùng đúng giá trị engine cấp rồi `resume` mới commit execution, hai write, ledger và outbox; `approve --as outsider` trả `DENIED` mà execution vẫn chờ. Khi resume mất ack commit (`--simulate-lost-ack`, hook do host cung cấp), envelope `UNKNOWN` chỉ sang `reconcile` bằng id/key gốc thay vì sinh key mới.

Mỗi lệnh in một JSON object; exit 0 cho envelope hợp lệ (`AWAITING_APPROVAL`, `DENIED`, `UNKNOWN`), exit 2 cho lỗi dùng lệnh. `tests/test_purchase_order_cli.py` chạy CLI bằng subprocess trên fixture SQLite thật và đối chiếu order/budget/ledger/outbox/decision/effect bằng connection độc lập. Chi tiết lệnh, envelope và non-claims ở [`examples/purchase_order_cli/README.md`](examples/purchase_order_cli/README.md).

## Ví dụ Procurement/Finance

`examples/procurement_finance/` là ví dụ chạy được trên chính API công khai ở trên: hai module Procurement và Finance, `ApprovePurchaseOrder` gọi `finance.reserve_budget`, kèm approval và effect metadata. Chạy từ gốc repo:

```bash
uv run python -m examples.procurement_finance
```

Ví dụ in đường Load → Link → Snapshot rồi sáu lỗi tĩnh: `DuplicateIdentity` (Load), `NotExported`, `UnresolvedReference`, `ObjectRefMismatch`, `HandlerMismatch` (Link) và `UnsupportedApprovalExpression` (declaration). `tests/test_procurement_finance_integration.py` kiểm tra lại toàn bộ đường đi và output của entry point; `tests/typing/valid_api.py` ghim kiểu công khai, còn `tests/typing/invalid_api.py` đảm bảo Pyright vẫn bắt các lỗi kiểu có chủ đích.

Không cần backend: handler chỉ là metadata và không được gọi. Declaration nấc 2 trong `runtime.py` không thuộc đường tĩnh này; nó được dùng bởi ví dụ thực thi `examples/atomic_approval/` và các test invoke/child. Hướng dẫn chạy, lỗi và non-claims chi tiết nằm ở [`examples/procurement_finance/README.md`](examples/procurement_finance/README.md).

## Ví dụ author → consumer cho đọc có quản trị

`examples/governed_read/` chạy một luồng tái lập từ khai báo/wiring thật tới typed read, traversal đa chặng (chuỗi Link chỉ định và tìm theo source/target), ref/resolve và gọi Function qua public API. Consumer không dùng SQL hay tự dựng grant; cùng một consumer chạy hai miền library/clinic và chạy lại sau khi host đổi mapping vật lý cùng giá trị nghiệp vụ. Chạy `uv run python -m examples.governed_read`; chi tiết author/host/consumer, inspect, giới hạn và non-claims ở [`examples/governed_read/README.md`](examples/governed_read/README.md). Đây chỉ là điểm vào ngắn; việc dời hướng dẫn developer chi tiết sang `docs/dev/` vẫn là S9-T22.

## Ví dụ miền cấp quyền hạ tầng

`examples/break_glass_access/` là lát cắt đa miền: hai module sở hữu hai phần ghi (`access_control`, `security_audit`), một action cha gọi action con đã export, approval `any_of` theo `duration_minutes >= 60` hoặc `sensitivity == "CRITICAL"`, role `security_officer`, và effect payload có kiểu. Thời lượng là `int` phút ở runtime; effect chỉ ghi một thông báo local, không cấp quyền hay phát hành chứng chỉ thật.

Đường tĩnh dựng Load → Link → Snapshot:

```bash
uv run python -m examples.break_glass_access
```

Ví dụ in Load → Link → Snapshot, cạnh `params`/`reads`/`writes`/`calls`/`effects` của hai action, rồi lỗi `NotExported` khi `AuditSession` bị bỏ khỏi export. `tests/test_break_glass_access_example.py` kiểm tra identity/version, edge child/effect, ownership/export, predicate và một handler probe chứng minh Load/Link/Snapshot không chạy handler.

Phần host bind `GrantAccess` (`ATOMIC`) cùng action con, hai phần ghi và `OUTBOX_RESOURCE` vào một session SQLite duy nhất, cấp `Principal`/`ReadGrant`/`LiveAuthority` riêng cho requester và security officer, và chạy trên DB file-backed:

```bash
uv run python -m examples.break_glass_access --runtime
```

Chế độ `--runtime` mở DB riêng cho từng ca và assert: request 30 phút không nhạy cảm đi thẳng (hai write, ledger và outbox commit cùng nhau); đúng ngưỡng 60 phút và ca `CRITICAL` 15 phút đều `AWAITING_APPROVAL` mà không ghi business/outbox; callback sai authority `DENIED` không kết thúc execution đang chờ; approve hợp lệ chưa commit cho tới `resume`, replay cùng key/ref không ghi lại; relay chỉ giao sau commit và không chạy lại handler. `tests/test_break_glass_access_runtime.py` đối chiếu từng kết quả API bằng connection SQLite độc lập và kiểm `bind_action()` từ chối deployment tách session.


## Kho authority host-local

`codology.host_authority.AuthorityStore` lưu authority trên một file SQLite riêng, không dùng chung với DB nghiệp vụ. Schema được version ở cả bảng `schema_meta` và `PRAGMA user_version`; mỗi lần đọc hoặc ghi đều kiểm schema, khóa ngoại và liên kết trước khi truy vấn. Account có ID không tái dùng, login unique, trạng thái và epoch/hash; tenant, membership theo `(subject, tenant)` với incarnation, role grant và permission grant theo operation/definition/action/scope đều bền qua restart. Revoke membership tăng incarnation nên grant của incarnation cũ hết hiệu lực; grant trùng hoặc trỏ tới chủ thể không tồn tại bị từ chối trong cùng transaction với audit quản trị.

```python
from codology.host_authority import AuthorityStore

store = AuthorityStore("authority.sqlite3")
store.initialize()  # chỉ một lần, trên file mới
store.create_account("subject-1", "alice@example.test", actor="operator")
store.create_tenant("tenant-a", "Tenant A", actor="operator")
store.add_membership("subject-1", "tenant-a", actor="operator")
authority = store.authority_for("subject-1", "tenant-a")  # None nếu không còn live
```

Kho chỉ lưu dữ liệu authority: không xác thực credential, không chọn policy và không cấp phiên. Mọi mutation cần `actor` quản trị và ghi audit cùng transaction. Mở lại file sau restart giữ nguyên identity/membership; file có schema lạ, version khác, bảng/cột lệch hoặc grant dangling bị từ chối thay vì tự sửa. Đường deployment dùng bootstrap operator ở phần dưới; store chỉ `initialize()` rồi tạo account bằng API thô không có dấu bootstrap nên `provision` operator từ chối. Kho không tự cấp session hay ánh xạ sang `Principal`; `host_session` giữ phiên và đọc kho ở mỗi cửa kiểm.

## Đăng nhập host-local

`codology.host_login.HostLogin` kiểm credential do host quản lý ở điểm vào console do launcher sở hữu, không đi qua OMP. Verifier dùng `argon2-cffi` với profile chuẩn `RFC_9106_LOW_MEMORY` của Argon2id (`m=65536`, `t=3`, `p=4`, salt 16 byte do thư viện sinh, hash 32 byte); dependency pin trong extra `host`. Chỉ hash `argon2id`, version 19 và tham số trong giới hạn cấu hình (`t` 2–10, `m` 19456–262144 KiB, `p` 1–8, hash 32–64 byte, salt 16–64 byte) mới được đưa cho thư viện verify; hash lạ, lệch version, tham số ngoài biên hoặc chuỗi hỏng bị từ chối, không thử thuật toán khác.

```python
from codology.host_authority import AuthorityStore
from codology.host_login import HostLogin, hash_credential

store = AuthorityStore("authority.sqlite3")  # đã bootstrap qua host_console
login = HostLogin(store, "login-guard.sqlite3")  # guard là file riêng, cố định
identity = login.login("alice@example.test", passphrase)
# identity.account_id là ID nội bộ; không có tenant, permission hay session
stored_hash = hash_credential(passphrase)  # provisioning lưu hash này
```

`login()` kiểm rate limit bền, tra account theo login NFC, verify đúng một lần với chi phí tương đương cho account không tồn tại/hash thiếu/corrupt, rồi từ chối chung `login was not accepted` cho sai mật khẩu, không tồn tại, disabled, hash hỏng hoặc lỗi kho. Đăng nhập thành công trả `LoginIdentity(account_id, credential_epoch)` sau khi đọc lại account để xác nhận còn active và epoch chưa đổi; hash cũ trong biên được rehash theo profile hiện hành bằng update có điều kiện theo epoch, nên reset cạnh tranh không bị ghi đè và login bị từ chối nếu epoch đã đổi. Lỗi chỉ mang mã lý do thô (`credentials`, `throttled`, `unavailable`) cho audit nội bộ của host; message không chứa login, mật khẩu hay hash.

Bộ đếm thử nằm trong file SQLite riêng (`login-guard.sqlite3`), không lẫn với kho authority: 5 lần sai/5 phút khóa account 5 phút, 100 lần sai/15 phút khóa toàn host 5 phút; bộ đếm bền qua restart launcher. Login tối đa 256 ký tự, mật khẩu 1–1024 ký tự, cả hai chuẩn hóa NFC và không cắt chuỗi; input sai bị từ chối trước khi hash. Mật khẩu, hash và salt không được ghi vào guard, audit hay thông điệp lỗi.

Giới hạn: `login()` trả `LoginIdentity` chứ không cấp tenant, permission hay phiên; phiên nằm ở `host_session` phía dưới. Blocklist mật khẩu phổ biến đầy đủ, MFA/SSO, ACL hệ điều hành do code tạo và stress đa tiến trình vẫn thuộc host task sau. Launcher nên truyền `RestoreAnchor` làm `restore_guard` cho cả `HostLogin` và `SessionRegistry`; nếu không, chỉ đường `verify-restore` của operator khóa lại credential. `uv run pyright` toàn repo vẫn có nợ cũ; dùng lệnh Pyright giới hạn ở trên.

## Bootstrap và provisioning operator

`codology.host_bootstrap.HostBootstrapper` là đường quản trị tạo admin đầu tiên trên kho trống và provision thêm danh tính/membership; `codology.host_console` cung cấp console terminal và lệnh `python -m codology.host_console`. Cả hai chạy ngoài OMP: trong gói hiện tại không có tool, callback hay request nghiệp vụ nào được nối tới đây, và không có biến môi trường hay flag bỏ qua console. Passphrase chỉ được nhập hai lần không echo tại terminal; `BootstrapRequest`/`ProvisionAccountRequest` không có trường mật khẩu và CLI không có `--password`.

Điều kiện operator (deployment phải bảo đảm, không phải thứ code tự suy ra):

- Owner/đơn vị vận hành chỉ định người operator và kênh console; phần này chưa thay T3-D7 hay chứng nhận bảo mật.
- Store và thư mục cha do tài khoản OS của operator kiểm soát bằng ACL; cùng UID/SID bị compromise nằm ngoài bảo đảm, giống threat model host.
- Terminal tương tác thật; stdin/stdout bị chuyển hướng thì `trusted=False` và lệnh từ chối trước khi hỏi secret.
- `--operator` là nhãn audit do người vận hành tự khai, không lấy từ OS, OMP, session hay metadata runtime và không được xác thực bằng mật khẩu.

Bootstrap đầu tiên mở schema, account admin đầu tiên, tenant, membership và audit trong **một** transaction. Kho đã có bất kỳ bảng nào, schema lạ, file không phải SQLite hoặc DB nghiệp vụ đều bị từ chối và không được sửa; `initialize()` thô của `AuthorityStore` không tạo dấu bootstrap nên provisioning sau đó từ chối. Không có default password, self-signup hay retry tự động trên kho hỏng. Provision chỉ tạo identity + membership; không cấp role, permission nghiệp vụ hay session, nên admin đầu tiên không có quyền nghiệp vụ ngầm.

```bash
python -m codology.host_console bootstrap \
  --store authority.sqlite3 --account-id subject-1 --login alice@example.test \
  --tenant-id tenant-a --tenant-name "Tenant A" --operator operator-a

python -m codology.host_console provision \
  --store authority.sqlite3 --account-id subject-2 --login approver@example.test \
  --tenant-id tenant-a --operator operator-a
```

```python
from codology.host_bootstrap import BootstrapRequest, HostBootstrapper
from codology.host_console import TerminalConsole

# Test/deployment tin cậy có thể cấp OperatorConsole khác; trusted=True là
# cam kết của deployment, không phải thứ code tự chứng minh.
bootstrapper = HostBootstrapper("authority.sqlite3", TerminalConsole())
receipt = bootstrapper.bootstrap(
    BootstrapRequest(
        account_id="subject-1",
        login_name="alice@example.test",
        tenant_id="tenant-a",
        tenant_display_name="Tenant A",
        operator_label="operator-a",
    )
)
```

Passphrase policy: NFC, 12–1024 ký tự, không ký tự điều khiển, từ chối giá trị phổ biến trong blocklist khởi đầu và giá trị trùng account/login/tenant; hash Argon2id theo profile của `host_login`, không lưu plaintext. Audit ghi actor nhãn operator, action `host.bootstrap` / `identity.provision`, chỉ ID và membership, không mật khẩu/hash. Provision không tạo role hay permission nên cấp quyền nghiệp vụ vẫn là thao tác quản trị riêng có audit.

Giới hạn: bootstrap/provision không cấp session hay policy; phiên nằm ở `host_session`, còn policy/permission live do `codology.host_policy` đọc tại cửa nghiệp vụ. MFA/SSO và ACL do code tạo nằm ngoài phạm vi. Một tiến trình chạy cùng tài khoản OS có thể gọi đúng CLI này nếu nó tự mở được terminal; H06 phải cô lập child và phần này không claim chống same-UID. Blocklist phổ biến mới là tập khởi đầu, chưa phải danh sách đầy đủ.

## Cấp và thu hồi grant qua console operator

`codology.host_grants.HostGrantAdmin` là đường operator cấp/thu hồi role và permission trên kho authority đã bootstrap; `codology.host_console` thêm bốn lệnh `grant-role`, `revoke-role`, `grant-permission`, `revoke-permission`. Chạy ngoài OMP/RPC, không có tool hay request nghiệp vụ nào nối vào. Mỗi lệnh cần terminal tương tác, câu xác nhận `GRANT`/`REVOKE` và định danh rõ account, tenant, scope cùng role hoặc bộ operation/definition/action; stdin/stdout bị chuyển hướng thì từ chối trước khi hỏi. Không có grant ngầm theo login hay tên account, và không cấp cho membership không active.

```bash
python -m codology.host_console grant-role \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --role approver --scope team1 --operator operator-a

python -m codology.host_console revoke-role \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --role approver --scope team1 --operator operator-a

python -m codology.host_console grant-permission \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --operation query --definition purchase_order --action read \
  --scope team1 --operator operator-a

python -m codology.host_console revoke-permission \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --operation query --definition purchase_order --action read \
  --scope team1 --operator operator-a
```

Mỗi thay đổi đi qua `AuthorityStore`: mutation và audit `role.grant` / `role.revoke` / `permission.grant` / `permission.revoke` commit trong một transaction, actor là nhãn `--operator` tự khai, đích là `account/tenant` kèm chi tiết role/scope hoặc operation/definition/action/scope. Receipt CLI chỉ in action, account, tenant, scope và target; receipt API là các metadata đó. Không đọc hay in passphrase, hash hay secret. Grant trùng, grant không tồn tại, sai tenant, membership bị thu hồi, confirm sai hoặc input kết thúc đều bị từ chối mà không thêm audit thành công; kho lạ hoặc thiếu không bị bootstrap lại.

Giới hạn: terminal tương tác chỉ là điều kiện do host kiểm tra, không thay ACL hệ điều hành hay chống cùng UID/SID. Lệnh này chỉ sửa nguồn authority; `codology.host_policy` đọc trạng thái mới ở operation tiếp theo, còn cho phép/từ chối tại cửa nghiệp vụ vẫn thuộc T13. Không tạo session hay credential và không thay audit của bootstrap/recovery.

## Chuẩn bị fixture nghiệp vụ tổng hợp

`codology.host_fixture` là đường operator tạo và seed một file SQLite nghiệp vụ
tổng hợp cho profile tích hợp host, chạy ngoài OMP/RPC qua lệnh
`python -m codology.host_console prepare-fixture`. Dữ liệu và DDL lấy nguyên từ
`conformance.fixtures` (mặc định) hoặc `conformance.field_fixture` (khi dùng
FIELD mapping); declaration, handler và adapter không đổi, không ghi vào kho
authority và không cần credential hay DSN.

```bash
python -m codology.host_console prepare-fixture \
  --target .tmp/fixtures/h08-business.sqlite3 \
  --binding declared
```

`--target` bắt buộc, là đường dẫn tương đối tới một file `.sqlite3` **mới** nằm
dưới `.tmp/fixtures/` trong workspace. Đường dẫn tuyệt đối, `..`, đuôi khác,
đích đã tồn tại (kể cả kho authority) hoặc nằm ngoài vùng fixture đều bị từ
chối; retry hay seed lỗi không ghi đè hay xóa dữ liệu có sẵn. Sau khi seed,
lệnh mở một kết nối đọc riêng (`mode=ro`) để kiểm đúng một dòng cho mỗi
(loại, key, tenant), scope/revision đúng seed và sổ yêu cầu rỗng trước khi in
receipt.

Receipt là một dòng JSON chỉ gồm metadata không bí mật: `profile`, `kind`,
`target` tương đối, `business_keys`, `tenants`, `scopes`, `row_counts`,
`system_columns` và hai dấu vân tay `schema_fingerprint`/`seed_fingerprint`
(digest của DDL và dòng seed, không phải hash credential). Không có passphrase,
giá trị hash, secret hay DSN trong receipt, output hay lỗi.

```bash
uv run pytest -q tests/test_host_fixture.py
```

Giới hạn: đây là fixture SQLite tổng hợp cho một profile tích hợp; không phải
bằng chứng PostgreSQL/T14, không xác thực danh tính hay kiểm cửa nghiệp vụ,
không mở retention/migration và không thay ACL hay kênh secret do owner quyết.


## Reset, disable và khôi phục credential

`codology.host_recovery.HostRecovery` là đường operator thay hoặc thu hồi credential, mở lại tài khoản bị khóa bằng credential mới và xử lý hậu quả của một lần restore kho authority. Nó chạy trên console tin cậy của `host_console`, ngoài OMP; không có tool, callback hay request nghiệp vụ nào được nối vào. Mỗi thao tác cần nhãn operator tự khai và câu xác nhận đúng. Thao tác cài credential mới hỏi passphrase hai lần không echo, không bao giờ hỏi hay hiển thị mật khẩu/hash cũ.

- `reset` thay credential của account đang active và tăng `credential_epoch` trong cùng transaction với audit; account disabled bị từ chối để không mở lại ngầm.
- `disable` đặt status disabled, xóa hash và tăng epoch trong cùng transaction. Nếu đó là admin host cuối cùng còn active, phải gõ `LOCKOUT` thay vì `DISABLE`; receipt ghi `last_admin_lockout=true`.
- `recover` chỉ dùng cho account disabled: cài credential mới và active lại trong cùng transaction sau câu `RECOVER`. Đổi status bằng API thô không làm credential cũ đăng nhập lại vì hash đã bị xóa.
- `init-recovery` tạo file anchor một lần; `check-restore` so kho với anchor; `verify-restore` (câu `RESTORE`) khóa lại mọi account cũ hơn anchor và bỏ floor của account đã mất.

```bash
python -m codology.host_console init-recovery \
  --store authority.sqlite3 --anchor recovery.sqlite3 --operator operator-a

python -m codology.host_console reset \
  --store authority.sqlite3 --anchor recovery.sqlite3 \
  --account-id subject-1 --operator operator-a

python -m codology.host_console disable \
  --store authority.sqlite3 --anchor recovery.sqlite3 \
  --account-id subject-1 --operator operator-a

python -m codology.host_console recover \
  --store authority.sqlite3 --anchor recovery.sqlite3 \
  --account-id subject-1 --operator operator-a

python -m codology.host_console check-restore \
  --store authority.sqlite3 --anchor recovery.sqlite3 --operator operator-a

python -m codology.host_console verify-restore \
  --store authority.sqlite3 --anchor recovery.sqlite3 --operator operator-a
```

Anchor là một file SQLite riêng, **nằm ngoài bản backup của kho authority**. Nó chỉ ghi account ID, epoch, trạng thái kỳ vọng và nhãn operator; không chứa passphrase hay hash. Mỗi credential change được plan trong anchor, áp bởi kho authority trong một transaction kèm audit, rồi confirm lại; crash giữa hai bước để lại event `planned` và khóa đường đăng nhập cho tới khi operator `verify-restore`. Sau restore, account có epoch thấp hơn floor hoặc active trở lại dù floor ghi disabled bị khóa lại với epoch ít nhất bằng floor và hash bị xóa.

Diễn tập restore đã chạy trên SQLite file-backed: bootstrap + `init-recovery`; copy `authority.sqlite3`; `reset`/`disable` admin; dừng launcher rồi copy bản cũ trở lại; `check-restore` báo `epoch_below_floor`; login qua `restore_guard` bị từ chối trước khi verify credential; `verify-restore` khóa lại account; cả passphrase cũ và passphrase mới đều fail; `recover` với passphrase khác mở lại đúng account đó, còn passphrase cũ vẫn fail. Đây là diễn tập file-level trên SQLite, không phải PITR của database server.

Giới hạn thực tế:

- Anchor và store do tài khoản OS của operator kiểm soát bằng ACL; code không kiểm OS user/SID, không tạo ACL, không mã hóa và không claim OS isolation. Cùng UID/SID đọc hoặc sửa file, hoặc gọi thẳng API/CLI, nằm ngoài bảo đảm.
- `--operator` là nhãn tự khai; recovery không xác thực danh tính người ngồi console.
- Mất anchor thì mất khả năng phát hiện rollback; chỉ `init-recovery` lại trên kho có lịch sử thu hồi đã biết. Không re-arm tự động.
- Profile hiện tại có đúng một host administrator: account của dòng audit `host.bootstrap`. Không có role đa admin mới, không có policy DSL hay thay đổi authorization runtime.
- Anchor chỉ bảo vệ credential. Phiên `host_session` kiểm incarnation membership hiện hành nên revoke/regrant không hồi sinh phiên cũ; `codology.host_policy` đọc role/grant live ở mỗi operation, còn enforcement cửa nghiệp vụ thuộc T13. Bộ đếm đoán sai của `host_login` không bị reset ở đây và tự hết theo cửa sổ H02.

## Phiên local phía host

`codology.host_session.SessionRegistry` giữ phiên trong bộ nhớ của tiến trình parent và chỉ mở từ `LoginIdentity` do `HostLogin` trả. `open()` nhận tenant như selector rõ ràng, phải là membership đang active của subject đã xác thực và không có giá trị mặc định; phiên bind subject, epoch credential, incarnation membership, tenant và child/channel. Không nhận credential, grant hay principal từ agent, không lưu role/permission hay hash trong phiên. Ticket là object rỗng trong process, không có ID, bearer/refresh token hay dạng serialize; registry hay process khác không dùng lại được ticket đó.

```python
from codology.host_session import SessionRegistry

sessions = SessionRegistry(authority, restore_guard=anchor)  # anchor H04, không bắt buộc
ticket = sessions.open(identity, tenant="tenant-a", child="child-1", channel="pipe-1")
grants = sessions.authorize(ticket, child="child-1", channel="pipe-1")  # grant đọc lại mỗi lần
sessions.record_activity(ticket, child="child-1", channel="pipe-1")  # chỉ activity người dùng
sessions.logout(ticket)  # hoặc sessions.close() lúc exit
```

Mỗi `authorize()` kiểm child/channel, hạn idle 15 phút và hạn tuyệt đối 8 giờ từ lúc login bằng đồng hồ monotonic (`time.monotonic`), rồi đọc lại account/membership trong một lần đọc nhất quán. Epoch credential đổi, membership thu hồi hoặc cấp lại với incarnation mới, account/tenant không active, kho lỗi/sai schema hoặc restore guard báo stale đều bị từ chối. Chỉ `record_activity()` gia hạn idle; tool/model chạy nền chỉ gọi `authorize()` nên không kéo dài phiên. Bất kỳ từ chối nào cũng hủy phiên ngay; logout, `close()` hay restart process cũng hủy, không replay hay khôi phục phiên cũ. `SessionGrantSet` trả role/permission đọc tại thời điểm kiểm để host dựng principal ở cửa nghiệp vụ; phiên không cache grant và không xuất ID hay secret ra protocol.

Giới hạn thực tế: đây là trạng thái trong một process, không phải OS sandbox; process khác cùng UID/SID không chia sẻ registry nhưng một process đã bị compromise có thể gọi API hoặc đọc memory, nên không có claim phân cách OS/người dùng. Launcher và kênh RPC đã có ở các phần dưới, nhưng phiên này vẫn không tự cấp quyền nghiệp vụ; policy/freshness nằm ở `codology.host_policy`, cửa engine thuộc T13. Nếu không truyền `restore_guard`, phiên không tự phát hiện authority file cũ: operator vẫn phải stop launcher, `verify-restore` rồi mở lại.

## Nguồn policy hiện hành theo operation

`codology.host_policy.HostPolicyAuthority` là lớp host đổi grant vừa đọc được sang authority của engine. Mỗi `authorize()` đi qua `SessionRegistry`: binding child/channel, hạn và restore guard H04 được kiểm, rồi membership/role/permission/scope được đọc lại từ kho authority trước khi dựng `Principal`, `ReadGrant` hoặc authority của callback. Không có grant hay principal được cache giữa hai operation; thay đổi đã commit tại nguồn thấy ở lần đọc tiếp theo.

```python
from codology.host_policy import HostPolicyAuthority, OperationTarget, PermissionClaim
from codology.snapshot import DefinitionKey

policy = HostPolicyAuthority(sessions)
definition = DefinitionKey("purchase_order", "1.0.0")
target = OperationTarget(
    operation="query",
    definition=definition,
    claims=(PermissionClaim("purchase_order", "read", "purchase_order.read"),),
    scopes=("team1",),
)
decision = policy.authorize(ticket, child="child-1", channel="pipe-1", target=target)
```

`PermissionClaim` nối một quyền khai báo trong engine với các trường grant thật của host (operation/definition/action/scope); mọi scope yêu cầu cần grant hiện hành cho **mọi** claim. Operation nằm trong allowlist cố định `query`, `invoke`, `record`, `approval`; giá trị mơ hồ, trùng, có wildcard hoặc ngoài allowlist bị từ chối. `decision.principal` và `decision.read_grant` chỉ chứa các quyền đã yêu cầu và đã được cấp, không chứa hash, credential hay role thô. `approval_provider()` trả authority đọc lại ngay tại callback cho `ApprovalAuthorityProvider` hiện có, kể cả khi replay; principal sai subject/tenant hoặc nguồn lỗi đều trả revoked.

Operator thu hồi bằng API quản trị thật trên cùng kho (`revoke_permission`, `revoke_role`, `revoke_membership`, audit trong transaction): lượt gọi ngay sau commit không còn thấy grant cũ. Membership bị thu hồi hoặc cấp lại với incarnation mới cũng khóa ticket cũ; đăng nhập và grant mới phải được thiết lập lại. Mọi từ chối dùng một thông điệp chung, lý do chỉ dành cho audit được bảo vệ của host.

Giới hạn thực tế: anchor H04 chỉ bảo vệ credential; trạng thái membership/role/grant sau restore được đọc từ nguồn hiện hành, không được anchor xác minh. Lớp này chỉ cấp authority đầu vào cho cửa engine hiện có; nó không chạy query/invoke/reconcile/approval, không thay declaration hay binding, không tạo policy DSL hay quyền ngầm, không dựng ref/cursor và không thay đổi kết quả đã commit. Kiểm authorization và thu hồi đầy đủ tại cửa nghiệp vụ vẫn thuộc T13; không có fixture H08, OMP thật hay secret được dùng ở đây.


## Khởi chạy child OMP theo profile

`codology.host_launcher.launch_child()` khởi chạy đúng bản OMP đã pin (`omp/19.2.1`, kiểm bằng `--version` trước khi spawn) qua JSONL stdio, không qua shell. Mọi bản khác bị từ chối; không có đường fallback sang công cụ trực tiếp hay môi trường rộng hơn. Child JSONL được decode tường minh bằng UTF-8 với lỗi strict, không phụ thuộc locale mặc định của parent; trên Windows, mặc định cp1252 không còn làm hỏng launch probe khi frame `get_state` chứa ký tự ngoài ASCII.

```python
from pathlib import Path
from codology.host_launcher import LaunchProfile, launch_child

profile = LaunchProfile(workspace=Path("child-runtime"), child_id="child-1", channel_id="pipe-1")
with launch_child(profile) as child:
    observation = child.observation  # protocol, frame limits, tool names, secret channel
    startup_frames = child.drain_pending_frames()  # kênh RPC tiêu thụ frame startup trước khi đọc frame mới
```

Child chỉ nhận stdin/stdout là pipe, stderr đưa ra `DEVNULL`, một thư mục làm việc riêng đang trống và env allowlist tối thiểu của OS. Không truyền DSN, khóa API, mật khẩu hay biến secret vào child; không dùng shell, `--api-key`, `--auto-approve`, extension/hook, skill, rule, context file, LSP, PTY hay session bền. Cờ `--no-tools` với danh sách công cụ tích hợp trống vẫn cho phép đăng ký host tool qua `set_host_tools`: launcher đăng ký một tool probe vô hại, rồi đọc `ready` và `get_state` để xác nhận giới hạn frame, giao thức và đúng tập tool hiệu dụng, đồng thời kiểm không có `sessionFile`. Sai lệch sẽ đóng child và từ chối khởi chạy; H07 thay tool probe bằng tool của mình và sở hữu protocol sau đó.

`provider_credentials` mặc định là `none`, loại bỏ các biến HOME/profile khỏi env child. `omp_profile` là lựa chọn rõ ràng của operator khi cần model thật: child có thể đọc kho credential của chính OMP qua biến HOME, nhưng đây là kênh secret và không phải isolation. Profile khai quyền truy DB nghiệp vụ/kho secret hoặc yêu cầu isolation khác `trusted_local_same_uid` đều bị từ chối; launcher không tự tạo ACL, process identity riêng hay network boundary.

Giới hạn thật: OMP và `ctx` chạy cùng tài khoản OS với parent. Cùng UID/SID không phải phân cách: process đã bị compromise có thể đọc memory hoặc bất kỳ file nào tài khoản đó đọc được, kể cả DB/secret nếu chúng nằm trên máy. Env sạch và tool allowlist không đảo ngược quyền OS đó. Không có claim chống adversary cùng UID/SID, không thay thế T12/T13 và không khẳng định profile production đã được owner chấp nhận.


## Kênh RPC local gắn phiền

`codology.host_rpc.HostRpcChannel` nối child đã pin từ `launch_child` với phiên `host_session`: `open()` kiểm binding phiên trước khi gửi lệnh, thương lượng v2, đăng ký đúng danh sách tool do host khai qua `set_host_tools`, rồi đọc `get_state` để đối chiếu tool hiệu dụng. Chỉ tool phi nghiệp vụ với schema `additionalProperties: false`; đối số ngoài schema bị từ chối.

```python
from codology.host_rpc import HostRpcChannel, HostToolDefinition, ToolReply

channel = HostRpcChannel(child, sessions, ticket, [HostToolDefinition(...)])
observation = channel.open()  # subject/tenant lấy từ phiên, không từ agent
channel.prompt("Hãy gọi tool đã đăng ký đúng một lần")
served = channel.serve_one(lambda call, grants: ToolReply(("ok",)))
channel.close()
```

Mỗi callback `host_tool_call` được kiểm correlation (`id`/`toolCallId`) và schema chính xác (trường thừa hoặc khóa lặp bị từ chối), rồi `authorize()` lại ngay trước handler. Grant lấy từ phiên, không từ JSON agent. Mỗi lần chỉ phục vụ một call; `host_tool_cancel` trả đúng một kết quả lỗi và bỏ kết quả handler về sau; mất stdin/stdout không bao giờ trả thành công cho call đang chờ. Khung được giới hạn bởi `maxFrameBytes`/`maxReassembledFrameBytes` quan sát từ child, chunk phải liên tục và đúng `byteLength`; frame quá lớn, JSON khóa lặp, id lạ, replay hay quá hạn đều fail closed. Không nhận subject, tenant, permission, SQL hay principal từ agent và không có tool mở DB/admin/verifier.

Bằng chứng thật: `tests/test_host_rpc_live.py` (chỉ chạy khi đặt `CODOLOGY_HOST_RPC_LIVE=1`) dùng OMP thật, credential profile do operator cấp và một lượt model thật để nhận `host_tool_call` do chính OMP phát; correlation được in ra không chứa secret. Mặc định test này bị skip; `tests/test_host_rpc.py` kiểm cơ chế bằng frame giả lập và không phải bằng chứng callback thật.

Giới hạn: kênh này không phải cửa nghiệp vụ, không xác thực hay cấp quyền, không chứng minh T12 và không thay approval/revocation tại engine. Không có OS sandbox hay claim chống cùng UID/SID; provider/model và network chỉ hiện diện khi operator chọn `provider_credentials="omp_profile"`.

## Entry point phiên operator: login → tenant → child OMP

`codology.host_operator.OperatorSession` ghép các primitive host sẵn có thành một
entry point parent dùng lại được: `HostLogin`, `SessionRegistry`, launcher child
pinned và `HostRpcChannel`. `python -m codology.host_console session` bọc nó cho
operator trên terminal tin cậy. Một lượt mở phiên đọc passphrase không echo, xác
thực credential, yêu cầu tenant đã chọn là membership đang active, mở ticket
in-memory, spawn đúng một child OMP đã pin với `provider_credentials="none"`,
rồi mở kênh stdio với đúng một tool phi nghiệp vụ. Không có prompt, lượt model,
provider credential, DB nghiệp vụ hay quyền nghiệp vụ nào được chuyển vào child.

```bash
mkdir -p .tmp/host-session/child-1/workspace
python -m codology.host_console session \
  --store authority.sqlite3 --guard login-guard.sqlite3 \
  --login alice@example.test --tenant-id tenant-a \
  --workspace .tmp/host-session/child-1/workspace
```

Lệnh in một dòng metadata an toàn khi mở (`state=open`, subject/tenant nội bộ,
incarnation/epoch, child/channel ID do parent sinh, build/protocol, tool đã đăng
ký, `provider_credentials=none`) rồi nhận `check` hoặc `close`:

- `check` gọi lại H05 `authorize`, đọc live account/membership/epoch và không
  gia hạn idle. Session quá idle 15 phút, quá hạn tuyệt đối 8 giờ, credential bị
  reset/disable (epoch đổi) hoặc membership bị thu hồi/cấp lại đều bị từ chối;
  refusal đóng kênh/child, bỏ ticket và in `state=refused` (lý do chi tiết chỉ
  dành cho audit nội bộ, không in).
- `close`, EOF hay Ctrl-C đóng kênh/child trước, rồi bỏ ticket; `child_closed`
  trong dòng cuối xác nhận tiến trình con đã dừng. Ticket cũ không dùng lại
  được, và một `OperatorSession` chỉ mở một lần.

Khi một lượt mở phiên bị từ chối, thông điệp vẫn thống nhất
`refused: operator session was not accepted` để không lộ account/secret cho
caller không tin cậy. Operator cần biết chính xác dừng ở đâu có thể thêm
`--diagnostics PATH`; đây là lựa chọn tường minh, không bật mặc định. Mỗi lần
từ chối hoặc lỗi bất ngờ ghi thêm một dòng JSON vào file (append) với quyền
owner-only `0o600` khi nền tảng hỗ trợ, và in một dòng summary an toàn ra
stderr. Các trường chỉ gồm `stage`, `reason`, `detail`, `exception`,
`retry_after_seconds`, `occurred_at`: không có passphrase, hash, token, raw
exception/frame, account ID hay tenant selector. Trên Windows, file mode không
thay thế ACL; deployment owner vẫn bảo vệ đường dẫn bằng quyền OS.

Giữ nguyên lệnh đang dùng và chỉ thêm cờ chẩn đoán (ví dụ trong PowerShell):

```powershell
python -m codology.host_console session `
  --store authority.sqlite3 --guard login-guard.sqlite3 `
  --login alice@example.test --tenant-id tenant-a `
  --workspace .tmp/host-session/child-1/workspace `
  --diagnostics .tmp/host-session/diagnostics.jsonl
```

Các `stage` có thể gặp sau khi nhập passphrase là `login`, `membership`,
`session`, `launch`, `rpc`; lỗi trước đó là `terminal`, `secret` hoặc
`configuration`. `detail` giữ lý do đóng của primitive tương ứng (ví dụ
`credentials`, `throttled`, `workspace`, `version`, `executable`, `config`,
`expired`) và không nêu account nào. Có thể chia sẻ nguyên file diagnostic này
mà không kèm secret; nếu cần điều tra thêm, chạy `omp --version` và đối chiếu
với build đã pin `omp/19.2.1`.

```python
from pathlib import Path

from codology.host_authority import AuthorityStore
from codology.host_console import TerminalConsole
from codology.host_operator import OperatorDiagnosticLog, OperatorSession, OperatorSessionRequest

store = AuthorityStore("authority.sqlite3")
with OperatorDiagnosticLog(".tmp/host-session/diagnostics.jsonl") as diagnostics:
    with OperatorSession(
        store, TerminalConsole(), "login-guard.sqlite3", diagnostics=diagnostics
    ) as operator:
        receipt = operator.open(
            OperatorSessionRequest(
                login_name="alice@example.test",
                tenant_id="tenant-a",
                workspace=Path(".tmp/host-session/child-1/workspace"),
            )
        )
        operator.check()  # đọc lại authority; hết hạn/thu hồi sẽ đóng child và bỏ ticket
```

Passphrase chỉ đến từ `read_secret()` của console; không có trường request,
`--password`, biến môi trường, pipe hay file. Terminal không tương tác bị từ chối
trước khi hỏi secret. Child ID/channel ID mới được sinh cho mỗi lần mở và chỉ bind
vào ticket in-memory; ticket không đi vào child, wire RPC, log hay prompt. Chỉ
`host_operator_status` được đăng ký làm allowlist phi nghiệp vụ và không được
gọi, nên entry point không chạy lượt model và không có callback nghiệp vụ.

Giới hạn: đây là entry point lifecycle, không phải cửa nghiệp vụ hay T12/T13;
không cấp grant, không dùng fixture H08, không thay dispatcher/policy engine.
Terminal trust không thay ACL hệ điều hành và không chống process cùng UID/SID.
Test `tests/test_host_operator.py` chạy các ca valid/login sai/tenant ngoài
membership/idle/absolute expiry/thu hồi credential/mất child/lỗi startup/logout,
throttle, workspace không trống, executable thiếu, lỗi RPC và lỗi bất ngờ, cùng
redaction của diagnostic; handshake OMP thật chạy khi bản pin có trên máy và
không cần provider credential hay lượt model.

### Tool đọc nghiệp vụ qua launcher/RPC

`codology.host_business.HostReadToolset` là bề mặt đọc nghiệp vụ gắn một
`OperatorSession`. Caller cấu hình host truyền `toolset=` khi tạo session; session
đăng ký đúng hai tool `host_read_query` và `host_read_resolve` qua H07 thay cho
tool mặc định, rồi bind toolset vào ticket/child/channel sau khi kênh mở. Mỗi
`host_tool_call` do OMP phát được kiểm session, child/channel và policy live
(`HostPolicyAuthority`, operation `query`, `DefinitionKey` ghim và scope do host
chọn) trước khi gọi provider; tenant/subject/permission/handle không bao giờ lấy
từ đối số agent.

`host_read_query` nhận `definition` trong allowlist, `limit`, `count` và cursor
tùy chọn; nó chạy `query()`/`fetch`/`count` và trả projection đã chọn cùng handle
opaque. `QueryRow.as_ref()` và `VersionedRef` chỉ nằm trong parent; response không
có tenant/scope, row nội bộ hay lỗi backend. `host_read_resolve` nhận handle
opaque, tra lại ref đã lưu, kiểm lại grant/tenant/scope/revision live rồi mới
`resolve`, nên không dựng ref từ JSON. Handle và cursor là token CSPRNG có hạn
dùng, giới hạn số lượng, gắn ticket/child/channel/subject/tenant và bị xóa khi
`close`/hết phiên; handle giả, cũ, của phiên khác hoặc đã đóng đều trả đúng một
câu từ chối, không kèm row/count/cursor/lỗi.

`OperatorSession.prompt()`/`serve()` chỉ dành cho caller như vậy; console
`session` mặc định vẫn không gửi prompt. Một lượt model thật cần
`provider_credentials="omp_profile"`, tức child đọc profile OMP đã cài qua cơ chế
launcher hiện có; không có secret nào được host đọc, sao chép hay in. Bằng chứng
thật là `tests/test_host_business_live.py` (chỉ chạy khi đặt
`CODOLOGY_HOST_BUSINESS_LIVE=1`): login host, child OMP thật, `host_read_query`
và `host_read_resolve` do model phát, projection được đối chiếu bằng kết nối
SQLite độc lập, và handle bị từ chối sau khi đóng phiên. `tests/test_host_business.py`
kiểm tenant trùng key, page/cursor, thu hồi grant, revision stale, handle giả/cũ/
khác phiên, input thừa và đóng phiên bằng frame điều khiển.

Giới hạn: đây là cửa đọc `query`/resolve của hai lát cắt trên SQLite declared
binding; chưa phải invoke/record/approval, chưa chứng minh T13 hay support matrix,
và không phải OS sandbox. Cùng UID/SID vẫn ngoài guarantee.

### Biên principal: danh tính đã xác thực → engine

`codology.host_principal.PrincipalBoundary` là cửa duy nhất biến phiên host đã
xác thực thành `Principal` lõi. Mỗi lần `decide()` đọc lại policy live cho
`OperationTarget` do host chọn, đối chiếu subject/tenant với grant set độc lập
từ kênh RPC, rồi mới trả authority; phiên hết hạn, bị thu hồi, mất binding,
thiếu grant hoặc nguồn policy không sẵn đều bị từ chối. Trường danh tính/quyền
do caller tự khai (`subject`, `tenant`, `permissions`, `grants`, `scope` và các
biến thể camel/snake/kebab) bị chặn ở `self_declared` trước khi ra quyết định.
Boundary không gọi provider hay handler; `HostReadToolset` đi qua boundary này
ngay trước mỗi `query`/`resolve`, nên refusal chỉ trả một câu `read refused`.

`tests/test_host_principal_boundary.py` dùng verifier/session/policy thật với
danh tính tổng hợp tạo mới, quan sát bằng provider đếm số lần gọi; lượt OMP thật
vẫn là `tests/test_host_business_live.py` ở trên, không dựng frame hay principal
giả làm bằng chứng chốt.

Giới hạn: đây là cửa principal cho lát cắt đọc `query`/resolve trên SQLite
declared binding; chưa phải T13 (thu hồi grant tại các cửa), invoke/record/
approval hay support matrix, và không phải OS sandbox.

### Invoke qua claim gốc và claim con qua launcher/RPC

`codology.host_invoke.HostBusinessToolset` ghép bề mặt đọc với
`HostInvokeToolset` và đăng ký thêm đúng một tool `host_business_invoke` cạnh
`host_read_query`/`host_read_resolve` qua cùng kênh H07. Agent chỉ gửi input
nghiệp vụ (hai handle opaque, reason, số đơn vị tiền và request key); mọi định
danh, tenant, permission, grant, scope và phiên bản do host chọn. Trước mỗi
callback, host kiểm live claim gốc (`purchase_order.approve`), claim con
(`budget.reserve`) theo từng scope và cả hai `ReadGrant` riêng của read set,
rồi mới lấy ref đã lưu từ `HostReadToolset.ref_for()` (không dựng ref từ JSON)
và gọi `engine.invoke` với `DefinitionKey` ghim. Ref/rows vẫn nằm trong parent.

Engine chạy handler gốc và child đã khai báo trong một transaction, ghi cả đơn
hàng và ngân sách với guard tenant/scope/key/revision và claim request key vào
sổ yêu cầu cùng transaction. Gọi lại cùng key trả execution đã lưu thay vì chạy
lại handler; intent đổi dưới cùng key bị từ chối. Kết quả chỉ trả sau khi quyền
`execution.read` riêng còn hiệu lực; mọi từ chối trả đúng một câu `invoke refused`,
không kèm chi tiết backend, không retry mù và không có API đi tắt engine.

Bằng chứng: `tests/test_host_invoke.py` (commit xuyên module có observer câu
`UPDATE` có tenant/scope/version, tenant khác trùng key không đổi, replay không
chạy lại handler, thiếu claim con/đọc/quyền hiển thị, sai scope, ref stale,
handle giả, input tự khai và đóng phiên). Lượt OMP thật nằm ở
`tests/test_host_invoke_live.py` (chỉ chạy với `CODOLOGY_HOST_INVOKE_LIVE=1`):
login host, child OMP thật sinh query đơn hàng, query ngân sách, invoke và replay
cùng key; execution được đối chiếu bằng SQLite độc lập và correlate bằng ID
không mang secret. Không đọc/copy/in profile provider.

Giới hạn: chỉ lát cắt Procurement/Finance tier-2 trên SQLite declared binding,
một session; chưa có approval/reconcile, chưa phải T13 hay support matrix, và
không phải OS sandbox (cùng UID/SID vẫn ngoài guarantee).

### Tra cứu execution và reconcile độc lập qua launcher/RPC

`codology.host_records.HostRecordToolset` đăng ký đúng một tool
`host_business_record` cạnh các tool nghiệp vụ khác qua cùng kênh H07. Agent
chỉ gửi `request_key`; action gốc, claim `execution.read`, tenant, requester và
scope đều do host chọn từ hợp đồng đã ghim và phiên đã bind, không lấy từ tool
args. Trước mỗi callback, host kiểm live operation `record` qua biên principal,
rồi gọi `reconcile` của engine trên provider/ledger thật. Tra cứu chỉ đọc:
không chạy lại handler, không ghi, không suy rollback; key không có bản ghi
đáng tin trả `UNKNOWN`. Mất quyền, sai scope/tenant/requester hoặc input tự
khai trả đúng một câu `record refused`, không kèm execution id hay chi tiết
backend, không có API đi tắt engine.

Bằng chứng: `tests/test_host_record.py` (reconcile sau khi thu hồi quyền invoke,
`UNKNOWN` không handler/write, invoke-only không đọc được, quyền bị thu hồi,
sai scope, tự khai tenant, requester/tenant khác, đóng phiên) đối chiếu SQLite
độc lập. Lượt OMP thật nằm ở `tests/test_host_record_live.py` (chỉ chạy với
`CODOLOGY_HOST_RECORD_LIVE=1`): login host, child OMP thật sinh hai callback
record (bản ghi đã commit và key vắng), rồi một callback record bị từ chối sau
khi thu hồi grant; execution đối chiếu bằng SQLite độc lập, không ghi, không
đọc/copy profile provider.

Giới hạn: chỉ lát cắt Procurement/Finance tier-2 trên SQLite declared binding,
một session; chưa có approval/resume, chưa phải T13 hay support matrix và
không phải OS sandbox. Port/profile OMP không bind được scope thì fail closed,
không lookup đặc quyền.


### Break-glass approval và resume qua launcher/RPC

`codology.host_approval.HostApprovalToolset` đăng ký `host_approval_pending` và
`host_approval_decide` cho một approver đăng nhập riêng. Pending kiểm live grant
`approval`, role `security_officer` trong **mọi** scope của approval, tenant,
deadline, quy tắc self-approval và bản ghi execution đang chờ, rồi chỉ trả
material intent có giới hạn (object/version, comparison, manifest digest) cùng
intent fingerprint. Decide tự lấy callback key từ approval đã lưu, kiểm lại
authority live qua `ApprovalAuthorityProvider` rồi để engine ghi decision và
attempt audit trong unit callback riêng; không có business write, outbox hay
effect nào ở bước này. Mọi từ chối trả đúng một câu `approval refused`.

`codology.host_break_glass.HostBreakGlassToolset` ghép bề mặt đọc với
`host_break_glass_invoke` và `host_break_glass_resume`. Invoke kiểm claim gốc
`access.grant`, claim con `session.record`, cả hai read grant và quyền hiển thị
`execution.read`; ref chỉ lấy từ handle đã lưu và request được đưa vào pending.
Resume chỉ nhận `execution_id`: callback key và approval ghim được suy từ bản ghi
ledger tin cậy, quyền của requester (root/nested/read/`execution.read`) được đọc
lại live, và quyền hiện hành của approver đã ghi nhận được đọc lại từ kho
authority trước khi resume đúng manifest đã ghim. Resume lại một execution đã
commit chỉ đọc kết quả đã lưu, không tạo thêm write hay outbox.

Bằng chứng: `tests/test_host_approval.py` (allow với callback/audit tách business
unit và đúng một commit/outbox; replay decision/resume; pending/decide thiếu
role/permission/scope, sai tenant, self, hết deadline, sai intent; thu hồi
requester theo từng claim, thu hồi approver, membership và authority store
không sẵn trước resume đều không commit). Lượt OMP thật ở
`tests/test_host_approval_live.py` (chỉ chạy với `CODOLOGY_HOST_APPROVAL_LIVE=1`):
login requester thật → pending, login approver riêng → pending + callback, rồi
login requester mới → resume; mọi state được đối chiếu bằng SQLite độc lập và
correlation không mang secret. Không đọc/copy/in profile provider.

Giới hạn: chỉ lát cắt break-glass trên SQLite declared binding; không giao
effect thật (relay không chạy), không phải PostgreSQL, T13 hay support matrix,
và không phải OS sandbox. Callback key/execution id/fingerprint chỉ ràng buộc
intent/idempotency, không phải credential.

### Policy hiện hành tại các cửa (host)

`tests/test_host_policy_gates.py` ghép các cửa đã có (`query`/resolve, invoke,
record/reconcile và approval callback/resume) trên cùng một nguồn authority
thật, session registry thật và provider/engine đã phát hành. Chuỗi allow chạy
từ `query → row.as_ref() → resolve → invoke` với grant đọc riêng và claim
gốc/con được kiểm live; record/reconcile dùng riêng `execution.read` và chỉ
đọc; break-glass dùng pending → callback của approver riêng → resume ghim
manifest. Thu hồi tại nguồn rồi thử lại với ref, cursor, request key, approval
hoặc quyền resume cũ đều bị từ chối bằng đúng một thông điệp, không trả
row/count/cursor/execution id hay lỗi backend; observer độc lập thấy handler
không chạy và không có ghi business, ledger hay outbox ngoài biên. Sai
tenant/scope/grant và kho authority không đọc được cũng bị từ chối mà không
dùng grant cũ đã cache.

Bằng chứng chốt là sáu lượt OMP thật ở `tests/test_host_policy_gates_live.py`
(chỉ chạy với `CODOLOGY_HOST_POLICY_GATES_LIVE=1`): model phát callback qua
launcher đã được cấp profile, thu hồi giữa các callback trong cùng lượt rồi
quan sát từng refusal; một lượt thu hồi role của approver sau decision rồi
resume bằng callback thật trả `DENIED` và observer SQLite độc lập xác nhận
decision/audit bằng 1, outbox/resume outcome bằng 0, business không đổi. Fixture
break-glass dùng chung ở `tests/host_policy_gates_live_support.py`. Không dựng
`Principal`, không policy mock và không frame tự tạo làm bằng chứng chốt; không
claim SLA thu hồi, cơ chế cache, IAM tổng quát, PostgreSQL hay OS isolation.

## Ma trận hỗ trợ (đã kiểm chứng)

Bảng chỉ ghi hành vi có bằng chứng chạy lại; cột cuối là non-claim, không phải tính năng được hứa. Lệnh và kết quả thực tế nằm ở [bằng chứng bàn giao](artifacts/sprint-6/tasks/S6-T5-A1.md).

| Năng lực | Trạng thái | Bằng chứng | Non-claims / giới hạn |
| --- | --- | --- | --- |
| Author thêm nghiệp vụ ngoài duyệt đơn từ tài liệu | Đã kiểm chứng | [Hướng dẫn author](docs/author-extension-guide.md), [dấu vết author](artifacts/sprint-6/tasks/S6-T2-A1.md), `tests/test_break_glass_access_example.py` | Không sửa `src/codology/`, không xin API lõi mới; handler không được gọi lúc Load/Link |
| Hai phần ghi và outbox trong một session SQLite | Đã kiểm chứng | [Review T3 PASS](artifacts/sprint-6/reviews/S6-T3-C1.md), `uv run python -m examples.break_glass_access --runtime`, `tests/test_break_glass_access_runtime.py` | Chỉ SQLite file-backed một session; cấu hình tách session bị `NoSharedTransaction`, không có saga |
| Consumer thứ hai dùng lại hợp đồng duyệt đơn | Đã kiểm chứng | [Review T4 PASS](artifacts/sprint-6/reviews/S6-T4-C1.md), `tests/test_purchase_order_cli.py`, [CLI README](examples/purchase_order_cli/README.md) | Không HTTP/service/SDK/MCP; CLI không policy, SQL, role table hay fingerprint tự dựng |
| Hồi quy hai đường duyệt đơn | Đã kiểm chứng | `uv run pytest -q tests/test_atomic_approval_example.py tests/test_conditional_approval_example.py` → 24 passed | Không thay thế kiểm thử unit/lõi; không gate coverage hay hiệu năng |
| Cài đặt từ môi trường sạch | Đã kiểm chứng | `uv sync` vào venv riêng qua `UV_PROJECT_ENVIRONMENT`, `codology 0.1.0` | Không hỗ trợ Python < 3.13; không cam kết dependency ngoài `uv.lock` |
| Kiểm tĩnh cho sản phẩm bàn giao | Đã kiểm chứng có phạm vi | Pyright giới hạn ví dụ/test mới → 0 errors; `ruff check .` và `ruff format --check .` → sạch | `uv run pyright` toàn repo còn 22 lỗi cũ ngoài phạm vi bàn giao |
| Bộ chạy conformance trên SQLite thật | Đã kiểm chứng có phạm vi | `uv run python -m conformance` → SQLite 2/2 passed; `tests/test_conformance_harness.py` → 6 passed | Driver psycopg đã pin và các provider ghi/ledger/outbox có bằng chứng riêng, nhưng topology PostgreSQL của runner chung vẫn chưa có provider đăng ký nên báo `INCOMPLETE`/exit `2`; không fake, không claim conformance hay portability |
| Đọc/resolve trên PostgreSQL FIELD | Đã kiểm chứng có phạm vi | `tests/test_postgres_secure_read.py` so sánh SQLite FIELD và server PostgreSQL 16.9 cô lập qua psycopg 3.3.9; artifact `artifacts/sprint-8/workers/S8-T06-A2.md` | Chỉ cổng đọc có grant; schema/role/seed riêng và DDL fingerprint trong artifact. Chưa có provider ghi, ledger, outbox hay ca invoke; chưa công bố support matrix |
| UnitOfWork vật lý trên PostgreSQL | Đã kiểm chứng có phạm vi | `tests/test_postgres_unit.py` dùng server 16.9 cô lập qua psycopg 3.3.9: một transaction id vật lý trên connection thực thi cho hai write xuyên module, rollback, contender stale, `REJECTED`, refusal capability/session/read-only và observer độc lập; artifact `artifacts/sprint-8/workers/S8-T07-A1.md` | Chỉ invoke không request key; phần ledger/replay nằm ở dòng riêng; chưa có outbox, callback hay commit mơ hồ; không suy support matrix hay mọi interleaving |
| Sổ yêu cầu và replay trên PostgreSQL | Đã kiểm chứng có phạm vi | `tests/test_postgres_ledger.py` dùng server 16.9 cô lập qua psycopg 3.3.9: claim ledger theo tenant/requester/action/request key trong cùng transaction vật lý với hai write, replay cùng intent không chạy lại handler, intent/fingerprint lệch bị `KEY_MISUSE`, scope khác không đọc được record, claim tranh chấp và lỗi ghi giữa chừng rollback sạch, observer độc lập đối chiếu ledger/business; artifact `artifacts/sprint-8/workers/S8-T08-A1.md` | Chỉ action không approval/outbox; chưa có commit mơ hồ, reconcile sau timeout, policy host hay mọi interleaving; runner `python -m conformance` vẫn `INCOMPLETE` |
| Ranh giới commit và reconcile trên PostgreSQL | Đã kiểm chứng có phạm vi | `tests/test_postgres_commit_boundary.py` tiêm lỗi có kiểm soát trước COMMIT và sau COMMIT thật bị chặn xác nhận trên server 16.9 cô lập qua psycopg 3.3.9: `UNKNOWN` không có execution/write, handler không chạy lại, reconcile theo key gốc cần `execution.read`, snapshot repeatable-read thấy vắng dòng nhưng commit đã bền, observer độc lập đối chiếu hai đường; artifact `artifacts/sprint-8/workers/S8-T09-A1.md` | Chỉ hai biên lỗi được tiêm, không phải mọi lỗi driver, timeout, lock hay failover; không claim outbox, policy host hay support matrix |
| Outbox giao dịch trên PostgreSQL | Đã kiểm chứng có phạm vi | `tests/test_postgres_outbox.py` chạy declaration/handler break-glass nguyên bản trên server 16.9 cô lập qua psycopg 3.3.9: intent `PENDING` có dedup unique, ledger và hai write cùng một transaction; observer riêng chỉ thấy sau commit; replay cùng key không enqueue lại; dedup conflict và lỗi ghi outbox rollback sạch; thiếu `OUTBOX`/sai enlistment bị từ chối trước state; artifact `artifacts/sprint-8/workers/S8-T10-A1.md` | Chỉ enqueue/dedup/rollback trên một schema/role riêng; không giao effect thật, không chạy relay, không claim exactly-once ngoài DB, approval persistence (T11) hay support matrix |
| Fixture FIELD với cột vật lý đổi tên | Đã kiểm chứng có phạm vi | `uv run pytest -q tests/test_field_binding_codec.py tests/test_conformance_harness.py` → 16 passed; pyright/ruff sạch; artifact `artifacts/sprint-8/workers/S8-T02-A1.md` | Chỉ SQLite file-backed với một field map cụ thể; không phải codec API tổng quát, không đổi shape `values`, không suy PostgreSQL |
| Schema logical và policy field tại cửa query | Đã kiểm chứng có phạm vi | `tests/test_logical_schema.py`, `tests/test_logical_schema_integration.py` và `tests/test_query_policy.py` với consumer [SQLite](examples/logical_projection/runtime.py): `query()` thật → `project_row()`, rồi `invoke()` handler đọc `ReadProjection` qua attribute/`describe()`; policy snapshot do host cấp cho từng request chặn field/operation projection, predicate, order, count và cursor trước provider, row đã phát hành bị loại field không được phép, cursor gắn revision policy, canary allowed/denied cho thấy count/order/cursor/lỗi không suy field ẩn, authority thiếu/thu hồi hoặc lỗi đều fail closed; [test query pages](tests/test_query_pages.py) → 8 passed với operand bool/Decimal/date/instant, `NULLS LAST` + key tie-break, empty/final page, count và cursor cùng tập authorize, đổi policy/filter/order/binding làm `InvalidCursor`, đổi dữ liệu giữa page theo live keyset và unsupported từ chối trước provider; [test aggregate](tests/test_query_aggregate.py) → 7 passed: `aggregate(operation="count")` trả `int` đếm toàn tập đã authorize (count 3 dù page chỉ 1 row, 4 khi bỏ predicate, 0 khi rỗng), predicate `NULL` theo codec, canary ẩn không đổi count hay lỗi, policy input/result chặn trước provider, unsupported refusal tĩnh; [hợp đồng property](docs/official/design/property-metadata-model.md) §4.5 | Chỉ SQLite file-backed và authority trong process; adapter vẫn SELECT cột đã map nên loại field diễn ra ở engine sau khi đọc, không phải suppress cột trong SQL; không có snapshot xuyên request, aggregate mở rộng ngoài count, postfilter/full-read fallback, live host policy hay PostgreSQL |
| Object có kiểu materialize, ref resolve và gọi Function thuần | Đã kiểm chứng có phạm vi | `uv run pytest -q tests/test_typed_object.py` → 18 passed; `uv run pytest -q tests/test_ref_resolve.py` → 5 passed; `uv run pytest -q tests/test_function_call.py` → 19 passed (gồm ref phát hành từ query SQLite file-backed); `uv run pytest -q tests/test_function_read.py` → 9 passed (query/ref/traversal thật trong Function, dependency scope, grant cross-tenant/unavailable, field policy và đóng session khi lỗi/cancel với observer độc lập); SQLite file-backed qua `TypedProvider` và field map đổi tên cột, `ObjectReadGate` do host cung cấp với bằng chứng `UNIQUE` toàn phần trên DDL (partial index bị từ chối, proof đổi DDL bị từ chối); handler `invoke()` thật đọc cùng kiểu; `row.as_ref()` → resolve/invoke đối soát definition/version, key, tenant/scope phát hành, revision ở cửa đọc và ghi, cùng key khác tenant/type, cột đổi tên, ref tự dựng/chỉnh sửa, mapping lệch và quyền thu hồi; `call_function()` tra export/version/dependency từ snapshot, kiểm `permission` riêng trước handler, validate bool/int/Decimal/Money/ref đã phát hành, và trả lỗi tĩnh cho private, version/dependency lệch, mất quyền, handler lỗi và output sai; observer độc lập; artifact `artifacts/sprint-9/workers/S9-T05-A3.md`, `artifacts/sprint-9/workers/S9-T06-A1.md` và `artifacts/sprint-9/workers/S9-T16-A1.md` | Chỉ SQLite file-backed với codec revision 1 và field grant trong process; seal/provenance là misuse guard in-process, không phải sandbox, authority hay wire ref; field map đổi tên là tiện ích conformance; chưa nối authority host thật vào mọi cửa, PostgreSQL hay snapshot xuyên request |
| Link binding và RI vật lý trên SQLite | Đã kiểm chứng có phạm vi | `uv run pytest -q tests/test_link_ri.py` → 17 passed; pyright/ruff sạch; artifact `artifacts/sprint-8/workers/S8-T04-A1.md` | Chỉ SQLite file-backed; many-to-one và unique phía target của one-to-one do database enforce, không có traversal, association/resolver, inverse tự sinh hay cascade; chưa có PostgreSQL, chưa có public error code/redaction cho constraint |
| Guarded write mang tenant/scope trên SQLite | Đã kiểm chứng có phạm vi | `uv run pytest -q tests/test_guarded_write_scope.py` → 11 passed; câu `UPDATE` và tham số thật quan sát qua seam của adapter; artifact `artifacts/sprint-8/workers/S8-T05-A1.md` | Chỉ SQLite file-backed một process; predicate quan sát trên statement adapter gửi, không chứng minh PostgreSQL hay mọi interleaving; không đổi public error/redaction của engine |
| Kênh RPC local gắn phiền với OMP thật | Đã kiểm chứng có phạm vi | `tests/test_host_rpc.py` → 16 passed; `CODOLOGY_HOST_RPC_LIVE=1 uv run pytest -q -s tests/test_host_rpc_live.py` nhận `host_tool_call` do OMP phát trong một lượt model thật; artifact `artifacts/sprint-8/workers/OMP-H07-A1.md` | Frame tự tạo trong unit test không phải bằng chứng callback; không có cửa nghiệp vụ, policy/revocation hay T12 PASS; không claim OS isolation hay support matrix |
| Entry point phiên operator với child OMP thật | Đã kiểm chứng có phạm vi | `tests/test_host_operator.py` → 25 passed + `tests/test_host_launcher.py` → 8 passed, gồm handshake OMP thật không provider credential và kiểm tra UTF-8 độc lập locale; `python -m codology.host_console session` với `--diagnostics` tùy chọn; artifact `artifacts/sprint-8/workers/OMP-H17-A3.md` | Chỉ lifecycle login → tenant → child/channel và chẩn đoán refusal đã khử secret; không gửi prompt/lượt model, không business tool hay grant H08, không T12/T13 PASS; không claim OS isolation |
| Tool đọc nghiệp vụ qua launcher/RPC | Đã kiểm chứng có phạm vi | `tests/test_host_business.py` → 7 passed; `CODOLOGY_HOST_BUSINESS_LIVE=1 uv run pytest -q -s tests/test_host_business_live.py` nhận `host_read_query`/`host_read_resolve` do OMP phát trong lượt model thật, đối chiếu SQLite độc lập; artifact `artifacts/sprint-8/workers/OMP-H13-A1.md` | Chỉ `query`/resolve trên SQLite declared binding; chưa invoke/record/approval, chưa T13 hay support matrix; handle/cursor in-memory nên mất sau restart; không claim OS isolation |
| Biên principal từ xác thực host | Đã kiểm chứng có phạm vi | `tests/test_host_principal_boundary.py`: subject/tenant do host ánh xạ, thiếu/sai credential, hết hạn, thu hồi, tự khai danh tính và thiếu grant đều bị từ chối trước provider (observer đếm 0 lần gọi); artifact `artifacts/sprint-8/workers/S8-T12-A3.md` | Chỉ lát cắt đọc `query`/resolve trên SQLite declared binding; frame dựng tay trong unit test không phải bằng chứng callback, chưa T13 hay support matrix |
| Invoke xuyên module qua launcher/RPC | Đã kiểm chứng có phạm vi | `tests/test_host_invoke.py` → 10 passed; `CODOLOGY_HOST_INVOKE_LIVE=1 uv run pytest -q -s tests/test_host_invoke_live.py` nhận query/invoke/replay do OMP phát, đối chiếu SQLite độc lập và quan sát guarded write; artifact `artifacts/sprint-8/workers/OMP-H14-A1.md` | Chỉ Procurement/Finance tier-2 trên SQLite một session; chưa approval/reconcile, chưa T13 hay support matrix; không retry mù, không API tắt engine, không OS isolation |
| Tra cứu execution/reconcile độc lập qua launcher/RPC | Đã kiểm chứng có phạm vi | `tests/test_host_record.py` → 8 passed; `CODOLOGY_HOST_RECORD_LIVE=1 uv run pytest -q -s tests/test_host_record_live.py` nhận callback record do OMP phát (`COMMITTED` + `UNKNOWN`) và callback bị từ chối sau thu hồi grant, đối chiếu SQLite độc lập; artifact `artifacts/sprint-8/workers/OMP-H15-A1.md` | Chỉ Procurement/Finance tier-2 trên SQLite một session; chưa approval/resume, chưa T13 hay support matrix; không handler tự chạy lại, không lookup đặc quyền, không OS isolation |
| Break-glass approval/resume qua launcher/RPC | Đã kiểm chứng có phạm vi | `tests/test_host_approval.py` → 22 passed; `CODOLOGY_HOST_APPROVAL_LIVE=1 uv run pytest -q -s tests/test_host_approval_live.py` nhận pending, callback và resume do OMP phát qua hai identity riêng, đối chiếu SQLite độc lập; artifact `artifacts/sprint-8/workers/OMP-H16-A1.md` | Chỉ break-glass trên SQLite declared binding, một fixture cô lập; chưa T13/support matrix, không giao effect thật, không phải OS sandbox; callback key/intent fingerprint không phải credential |
| Policy hiện hành tại các cửa | Đã kiểm chứng có phạm vi | `tests/test_host_policy_gates.py` → 9 passed; `CODOLOGY_HOST_POLICY_GATES_LIVE=1 uv run pytest -q -s tests/test_host_policy_gates_live.py` → 6 passed gồm approve riêng → thu hồi role approver → resume OMP thật trả `DENIED`, observer độc lập thấy decisions/audit=1, outbox/resume outcomes=0; artifact `artifacts/sprint-8/workers/S8-T13-A1.md` | Chỉ SQLite fixture một host local đã pin, profile trusted-local cùng UID; frame dựng tay chỉ trong ca deterministic; không claim SLA thu hồi, cache, IAM tổng quát, PostgreSQL hay OS sandbox |
| Conformance hai backend qua cùng đường host | Đã kiểm chứng có phạm vi | `uv run pytest -q tests/test_cross_backend_conformance.py tests/test_cross_backend_safety.py tests/test_cross_backend_break_glass.py tests/test_cross_backend_link_ri.py tests/test_cross_backend_commit_boundary.py` → 30 passed; `CODOLOGY_CROSS_BACKEND_LIVE=1 uv run pytest -q -s tests/test_cross_backend_conformance_live.py` → 4 passed (allow + thu hồi invoke); `CODOLOGY_CROSS_BACKEND_BG_LIVE=1 uv run pytest -q -s tests/test_cross_backend_break_glass_live.py` → 4 passed gồm pending→approve→resume có outbox và thu hồi approver sau quyết định trên cả SQLite FIELD và PostgreSQL FIELD qua OMP thật; artifact `artifacts/sprint-8/workers/S8-T14-A1.md` | Cùng authority/verifier/session/policy/tool/declaration/handler, khác provider và FIELD binding; observer riêng đối chiếu success lẫn refusal (rollback, race, read-only PG, split session, capability, replay/stale, reconcile `UNKNOWN`, ledger tenant), approval/outbox, Link RI FK/unique với dangling/cross-tenant/contender và commit-boundary `UNKNOWN` trên PostgreSQL. Traversal link, IAM, support matrix và OS isolation vẫn là non-goal |


Replay chỉ idempotent khi cùng `request_key` **và cùng intent**. Sau commit, ref do CLI query lại có version mới nên `invoke` cùng key bị từ chối; dùng `reconcile` với key/id gốc. Đây là giới hạn đã kiểm chứng, không phải cam kết replay vô điều kiện.
## Quyết định đã chốt

- **Một quy ước handler duy nhất:** `def handler(self, ctx, ...)` trên class khai báo. `@staticmethod def handle(...)` không được hỗ trợ; không có API thứ hai để giữ đồng bộ. `self` không mang execution state.
- **Forward reference không import vòng:** annotation được giữ nguyên dạng viết lúc tạo class và chỉ resolve ở pha Link bằng namespace đã compose từ mọi module tham gia link. Hai module có thể tham chiếu kiểu của nhau mà không import nhau lúc chạy.
- **Layout và công cụ:** source đặt trong `src/codology/`, đóng gói bằng Hatchling, quản lý bằng uv; kiểm thử bằng pytest; type-check bằng Pyright strict; lint/format bằng Ruff.
- **Adapter và tiền chính xác:** SQLite file-backed, một session vật lý cho mọi write đã bind; `MinorMoney` lưu số nguyên đơn vị nhỏ với một currency, không float và không FX.
- **Đọc an toàn:** mọi row/count/cursor đi qua một cửa đã authorize; adapter SQLite chỉ nhận predicate có pushdown tương đương đã kiểm chứng, từ chối traversal `internal` và mọi traversal chưa có conformance thay vì lọc ngầm sau khi đọc.
- **Schema đọc fail-closed:** field không chọn thì vắng mặt, `NULL` chỉ hợp lệ trên field nullable, default không tự áp khi đọc, field bị cấm làm toàn request thất bại, authority hiện hành do host cung cấp cho mỗi request/page/resolve gồm cả filter/sort; inspect/diagnostics chỉ thấy field đã chọn và được phép.
- **Invoke một handler:** quyền ghi được kiểm live ở cửa engine, ref chỉ có giá trị khi resolve lại dưới grant hiện tại; `ctx.require` tạo `REJECTED`, xung đột version/guard tạo `StalePlan`, lỗi cửa tạo `DENIED` mà không tạo execution. Commit là quyết định của engine sau revalidate, không phải của handler.
- **Child action đã link:** `calls` và delegation grant được bind trước runtime; `ctx.call` chạy handler của đúng revision đã link với context thu hẹn theo `reads`/`writes` của child, dùng chung một UoW và một transaction. Child `REJECTED`/`DENIED` hủy toàn bộ execution; service identity và ref tự dựng không thay được requester.
- **Sổ yêu cầu bền vững:** scope key là `tenant / requester / action identity` (ổn định qua rollout version); dấu vân tay intent do engine recompute từ dữ liệu đã canonicalize, không phải digest handler. Key, intent và kết quả `COMMITTED` được ghi trong cùng transaction với mọi business write; replay trả kết quả cũ, còn tra cứu cần quyền đọc execution record. Bản ghi `AWAITING_APPROVAL` chiếm cùng key, kèm manifest đã pin, material intent và required approval; replay trả đúng execution đó. Lần chờ đầu trả `deduplicated=False`, còn replay cùng key trả `True` để caller phân biệt yêu cầu mới và bản ghi đã có.
- **Tách authority của callback:** requester và approver là hai vai; host cung cấp role/permission/scope/revocation live, engine kiểm khóa, fingerprint, hạn và `self_approval` từ khai báo. Attempt bị từ chối chỉ vào audit, không chiếm khóa và không kết thúc execution; `reject` hợp lệ là terminal duy nhất không ghi nghiệp vụ, còn `approve` chỉ là decision chờ resume.
- **Consumer mẫu trên adapter thật:** `examples/atomic_approval/` giữ phần caller chỉ ở `query`, `row.as_ref()` và `invoke`; quyền, ngân sách và write nằm trong declaration/handler và engine. Split binding nấc 2 (hai file cùng SQLite) vẫn bị từ chối trước runtime, không hạ xuống saga.
- **Consumer nấc 3 trên adapter thật:** `examples/conditional_approval/` giữ caller ở các cửa công khai (`query`, `invoke`, `approve`/`reject`, `resume`, `reconcile`, `deliver_committed`, `read_effect_status`); fingerprint lấy từ execution record, không tự dựng policy hay SQL. Ví dụ nấc 2 `examples/atomic_approval/` vẫn chỉ phủ đường đồng bộ và không được đọc như consumer nấc 3.
- **Consumer thứ hai dùng lại hợp đồng:** `examples/purchase_order_cli/` gọi đúng `procurement.approve_purchase_order@2.0.0` qua các cổng công khai và tự diễn giải envelope; `callback_key`/`intent_fingerprint` chỉ được chuyển tiếp từ engine, không import consumer mẫu, không chứa policy, SQL hay fingerprint tự dựng. Host vẫn giữ bind, principal và grant.
- Chi tiết và hệ quả cho các task sau: [`docs/official/design/implementation-baseline.md`](docs/official/design/implementation-baseline.md).

## Giới hạn

- Đây vẫn là lớp mô hình tĩnh, manifest pin local trên graph đã link, deployment binding plan-check, adapter transaction có guarded write, cửa đọc có policy, cửa ghi `invoke()` với child đã link, sổ yêu cầu/kết quả bền vững, trạng thái chờ, cửa quyết định, resume, outbox intent cùng commit, relay local và consumer mẫu nấc 3. `examples/atomic_approval/` giữ consumer nấc 2; `examples/conditional_approval/` là consumer nấc 3 trên SQLite một file; `examples/purchase_order_cli/` là CLI consumer độc lập dùng chung host contract đó. Chưa có publish artifact/registry.
- Bộ conformance chạy baseline, fixture FIELD, fixture link và fixture guarded write trên SQLite file-backed; topology PostgreSQL trong runner vẫn báo thiếu provider ghi/ledger/outbox **đã đăng ký** cho runner chung. Riêng cổng đọc đã có đối chứng trên server PostgreSQL 16.9 cô lập qua psycopg 3.3.9 với FIELD mapping: cùng `query → row.as_ref() → resolve`, từ chối grant/cursor sai scope, mapping/version/key lỗi và traversal chưa được chứng minh. Riêng cổng ghi đã có bằng chứng một transaction vật lý cho guarded write xuyên module và invoke không request key, kèm rollback, contender, business reject và refusal capability/session/read-only. Riêng sổ yêu cầu đã có bằng chứng claim ledger cùng transaction vật lý với business write, replay cùng intent trả execution đã lưu mà không chạy lại handler, từ chối intent/fingerprint lệch và scope khác, claim tranh chấp hay lỗi ghi giữa chừng rollback sạch, đối chiếu bằng observer độc lập. Riêng outbox đã có bằng chứng intent `PENDING`/dedup unique cùng ledger và hai write trong một transaction trên declaration/handler break-glass nguyên bản, observer chỉ thấy sau commit, replay không enqueue lại, conflict/lỗi ghi outbox rollback sạch và refusal thiếu capability/sai enlistment; chưa giao effect hay chạy relay trên PostgreSQL. FIELD fixture đổi tên bảng/key/revision/tenant/scope/cột property và kiểm từ chối field/binding/DDL/kiểu/currency; fixture link kiểm binding/visibility/FK/unique và RI của many-to-one cùng unique phía target của one-to-one; fixture guarded write kiểm tenant/scope trong predicate `UPDATE`. Chưa có portability tổng thể, approval persistence hay host policy trên PostgreSQL, nên không suy từ baseline này.

- Load đã thu thập definition và kiểm tra identity/field; Link đã resolve reference, kiểm tra export/kind và chữ ký handler; snapshot đã công bố graph bất biến với lookup tường minh; `pin_manifest()`/`resolve_manifest()` đã pin và phân giải đúng revision kèm digest artifact; `bind_action()` đã kiểm tra capability, write set và enlistment plan trên snapshot; `waiting` lưu canonical input, material intent và approval dưới key duy nhất, `decision` giữ callback key, authority live và audit attempt, `gate_support` giữ kiểm tra thuần dùng chung, còn `results` tách representation và replay của execution. Adapter transaction thật đã có; chưa có registry bền vững hay publish artifact.
- Predicate approval được đánh giá có cấu trúc tại cửa `invoke` cho nhánh chờ, kèm fingerprint của material intent; callback, resume, outbox và relay/giao effect đã có bằng chứng chạy được qua consumer mẫu. `Function` dùng cùng quy ước `handler(self, ctx, ...)` với `Action` theo implementation baseline; context của Function chỉ mở query/ref/traversal có quản trị, không mở write, Action, approval, effect hoặc provider port và không phải sandbox Python.

- Bằng chứng invoke và callback chỉ phủ handler đơn, một child đã link và sổ yêu cầu/kết quả trên adapter SQLite đã bind: từ chối quyền/scope/type/ref cũ, `REJECTED`, guard stale, ghi ngoài declaration, child sai revision/quyền/scope, key trùng intent khác, race cùng key và hai đơn tranh một budget, split binding và replay sau mất phản hồi; phần chờ kiểm ngưỡng dưới/tại/trên, precondition rớt, replay sau mở lại engine và đổi revision mặc định, connection khác ghi được lúc chờ, không có write đơn/ngân sách/outbox và phân quyền tenant/đọc; phần quyết định kiểm outsider, sai tenant/scope/key/fingerprint, mất role/quyền, tự duyệt theo declaration, hết hạn/thu hồi/thay approval, replay có kiểm quyền, `KEY_MISUSE` và reject terminal một lần không ghi nghiệp vụ; phần outbox đối soát row bền bằng connection độc lập trên cả hai nhánh commit, không có row lúc chờ/từ chối/rollback/replay, dedup ổn định và payload/declaration sai bị chặn. Phần relay kiểm committed-only, transient retry, permanent fail và lost ack với đúng một thông báo địa phương; consumer nấc 3 đối chiếu order/budget/ledger/outbox bằng connection độc lập. Không có tuyên bố về publish artifact, PostgreSQL/ERP, mọi lịch trình interleaving, crash/power-loss, exactly-once ngoài DB local hay sandbox handler trong-process.

- `uv run pyright` toàn repo chưa sạch: 22 lỗi có từ trước nằm ở `src/codology/engine.py`, `money.py`, `outbox.py`, `uow.py` và `tests/resume_support.py`, `tests/test_outbox.py`. Gói bàn giao dùng lệnh Pyright giới hạn ở mục "Chạy kiểm tra" (0 errors); không sửa lõi để che lỗi cũ.
- CLI query lại ref khi chạy `invoke`, nên sau commit cùng `request_key` mà intent đổi (version mới) trả `DENIED`/`KEY_MISUSE`; `reconcile --request-key` hoặc `--execution-id` mới là đường tra cứu sau commit. Xem chi tiết ở mục CLI và [ma trận bàn giao](#ma-trận-hỗ-trợ-đã-kiểm-chứng).

- Static validation không phát hiện truy cập ẩn trong thân handler (import lén, `getattr` động, đọc file/socket). Binding chỉ kiểm tra mapping khai báo; nó không phát hiện host code tự mở connection hoặc dùng credential ambient ngoài plan và không sandbox handler. Đó là rủi ro đã ghi nhận, xử lý bằng review và test.

## Tài liệu

- [Roadmap](docs/PLAN.md)
- [Sprint 4 — lát cắt đồng bộ đã hoàn tất](docs/sprint-plans/sprint-4.md)
- [Sprint 5 — kế hoạch chờ duyệt và tiếp tục](docs/sprint-plans/sprint-5.md)
- [Implementation baseline](docs/official/design/implementation-baseline.md)
- [Developer Contract](docs/official/design/developer-contract.md)
- [Framework Design v0.1](docs/official/design/framework-design-v0.1.md)
- [Hướng dẫn author mở rộng](docs/author-extension-guide.md) — điểm vào cho developer không viết lõi, có CLI link ở §7.
- [CLI consumer độc lập](examples/purchase_order_cli/README.md) — lệnh, envelope và non-claims.
- [Author/host/consumer dùng hợp đồng đọc có quản trị](examples/governed_read/README.md) — luồng tái lập, discovery/ambiguity/no-path, inspect và limits.
- [Bằng chứng bàn giao S6-T5](artifacts/sprint-6/tasks/S6-T5-A1.md) — lệnh, kết quả và môi trường tái lập.
