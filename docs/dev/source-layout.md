# Cấu trúc nguồn

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Cây nguồn và vai trò từng module từ README trước.

## Cấu trúc

```text
src/codology/
  __init__.py               # root nhẹ: version + alias portable; không import host/adapters hay driver
  py.typed
  model/
    __init__.py
    value_types.py   # LogicalType: kiểu giá trị logic dùng chung bởi query và codec
    loading.py       # Load: thu thập definition, kiểm tra identity và field
    linking.py       # Link: resolve reference, export, kind và chữ ký handler
    snapshot.py      # Snapshot: graph đã link bất biến, lookup identity/version
    validation.py    # Validate tĩnh thuần: Load -> Link -> Snapshot, không mở DB
    manifest.py      # Manifest Action ghim: digest artifact, resolve revision chính xác
    read_manifest.py # Read closure ghim: digest/closure đọc chính xác
  read/
    __init__.py
    mapping.py       # ResourceBinding: mapping table/key/version/tenant/scope, không connection/DDL
    query.py         # Đọc có policy: authorize, pushdown, cursor, count, typed ref
    query_policy.py  # Policy và field authority cho predicate/cursor
    schema.py        # Logical schema, projection và kiểm giá trị
    function_read.py # Function read primitive, page và cursor riêng
    set_read_contract.py # Hợp đồng đọc toàn tập: member, mapping, capability
    set_read_compare.py  # So sánh typed toàn tập, không nhập host
    link_graph.py    # Graph Link đã bind từ declaration/snapshot
    link_plan.py     # Lập route tường minh/duy nhất, capability và limit
    link_discovery.py # Discovery tuyến duy nhất theo graph đã bind
    link_query.py    # Traverse route theo page, codec và observer
    link_traversal.py # Executor route portable dùng cung ứng read-only
    typed_object.py # TypedObject/LogicalKey/KeyLedger và issuance, không file/proof
    exact_read.py   # Port exact-row cho durable resolve, không SQLite
    durable_locator.py # Record/port locator và encoding cross-process, không store
  actions/
    __init__.py
    binding.py        # Deployment binding: capability, write set, enlistment plan
    ports.py          # Transaction/unit contracts và guarded write intent
    uow.py            # Guarded write commit boundary và unresolved write attempt
    gate_support.py   # Kiểm tra plan/graph thuần dùng chung cho hai nhánh invoke
    write_scope.py    # Scope write theo session đã bound cho invoke
    ledger.py         # Request ledger, idempotency và serialize canonical
    results.py        # Attempt/execution record, replay có quyền và reconcile
    waiting.py        # Trạng thái chờ: canonical input, material intent, approval bền
    decision.py       # Cửa quyết định: authority live, callback key, audit, terminal reject
    resume.py         # Resume: recompute pinned, live checks, guarded finish, reapproval
    outbox.py         # Effect intent: typed snapshot, stable dedup, bound session
    relay.py          # Relay local: outbox đã commit, at-least-once, trạng thái effect riêng
  host/
    __init__.py
    authority/
      __init__.py
      store.py         # Kho authority host-local: mutation quản trị và audit
      schema.py        # DDL versioned, kiểm schema/FK, lỗi fail-closed
      records.py       # Record bất biến account/tenant/membership/grant
      reads.py         # Đọc authority live nhất quán: account/membership/grant
      credentials.py   # Reset/retire/recover credential trong transaction
      login.py         # Login độc lập console: Argon2id, rehash, chống đoán
      session.py       # Phiên in-memory: binding subject/tenant/child, hạn, authority live
      principal.py     # PrincipalBoundary: subject/tenant/scope đã xác thực
      policy.py        # Policy live theo operation: principal/read grant/approval authority hẹp
      bootstrap.py     # Bootstrap operator: admin đầu tiên, provision, passphrase policy
      grants.py        # Cấp/thu hồi role/permission qua console operator, audit giao dịch
      keys.py          # Host key registry: issue/retire cho resolver
      resolver_trust.py # Enrollment resolver trust, không phải grant đọc
      recovery.py      # Reset/disable/recover credential có audit, operator console
      recovery_anchor.py # Anchor bền: floor epoch và kiểm tra restore/rollback
      recovery_records.py # Record/error của anchor, không chứa credential
    read/
      __init__.py
      authority.py     # HostReadAuthority: snapshot quyền read live, không nhận grant từ caller
      operation_pin.py # Pin Function/Action exact cho durable resolve
      durable_issuer.py # Phát locator sau governed read và pin, ghi store host-owned
      durable_resolver.py # Resolver đã enrollment: exact lookup dưới authority mới
      link_contract.py # Contract Link do host cố định, callback không đổi được
      link.py          # Toolset Link host-issued: query/traverse/handle/durable
      inspection.py    # Inspect có quyền; dùng chung representation với author view
      function_call.py # Gate Function typed theo snapshot và dependency closure
      function_set_read.py # Session đọc toàn tập Function trên cùng gate
      function.py      # Toolset Function của host, dùng chung authority/gate
      set_read_gate.py # Admission đọc toàn tập từ một snapshot host live
      set_read_handoff.py # Materialize row được admit và phát ref có provenance
      set_read_query.py # Query toàn tập ghim kèm cursor opaque integrity-checked
      governed_read.py # Reader host-issued cho consumer Python trong process
    fixture.py       # Fixture nghiệp vụ tổng hợp: tạo/seed SQLite mới, cô lập, không ghi đè
    console.py       # Console terminal tin cậy và CLI quản trị ngoài OMP
    launcher.py      # Child OMP pinned theo version: env/handles/cwd tối thiểu, quan sát cấu hình hiệu dụng
    rpc.py           # Kênh RPC gắn phiền: negotiate, callback, correlation, cancel/limit
    operator.py      # Entry point parent: login terminal, chọn tenant, spawn child, kiểm/đóng phiên
    business.py      # Tool đọc nghiệp vụ: projection + handle/cursor opaque gắn phiên, policy live
    invoke.py        # Tool invoke: claim gốc/con, ref từ handle đã lưu, guard tenant/scope
    records.py       # Tool record: reconcile độc lập theo request key, execution.read
    approval.py      # Callback approval: material intent, role/scope/tenant/deadline live
    break_glass.py   # Request/resume break-glass: pending, manifest ghim, authority live

  money.py          # MinorMoney: số nguyên đơn vị nhỏ, một currency
  adapters/
    __init__.py
    value_codec.py   # Encodings vật lý dùng chung, không mở connection hay truy vấn
    sqlite/
      __init__.py
      provider.py    # SQLiteProvider/unit: một file session, một transaction vật lý
      guarded_sql.py # Dựng predicate UPDATE: key/version/tenant/scope/business guard
      link_execution.py # execute_link_edge có mapping proof, file-backed
      link_routes.py # execute_link_route một statement trên file đã bind
      set_read.py    # Đọc toàn tập SQLite theo admission đã authorize
      resume.py      # Resume unit/ledger/decision trong cùng transaction
      relay.py       # Store/receiver SQLite, inbox bền theo dedup ID
      preflight.py   # Preflight host opt-in trên đúng file SQLite; validate thuần ở model/validation
      storage.py     # StorageIdentity/Mapping/Binding: identity file và mapping vật lý
      exact_read.py  # SQLiteExactReader: đọc đúng một row theo mapping đã bind
      durable_store.py # Store bền: marker/commit ambiguity và reconciliation
      typed_provider.py # Key proof, materializer/read gate và wrapper TypedProvider
      migration_plan.py   # Kiểm plan migration: identity/version/link/change, từ chối trước khi mở file
      migration_support.py # Value/DDL/data step, digest và marker schema của SQLite
      representation.py # Đổi scale cùng unit bằng power-of-ten exact, không FX/làm tròn
      schema_migration.py # Diễn tập trên shadow, apply một transaction, backup/rollback do host
    postgres/
      __init__.py
      adapter.py       # bind_postgres: DSN/role/schema do host cấp, driver import lazy
      binding.py       # Request/host/capability/proof và preflight catalog
      declaration.py   # Identifier/khai báo vật lý dùng cho binding
      unit.py          # Provider/unit ledger/outbox trong một transaction vật lý
      approval.py      # Approval/decision/audit/resume bền trên cùng backend
      link_routes.py   # Route executor PostgreSQL, recheck catalog live
      relay.py         # Claim/lease thử nghiệm, fencing, poison row
      redrive.py       # Redrive có host authorization và receipt (thử nghiệm)
      containment.py   # Quarantine/reconcile sau restore (thử nghiệm)
  declarations/
    __init__.py
    annotations.py   # giữ annotation thô, resolve ở pha Link
    behavior.py      # Action/Function/Effect và governance metadata
    handler.py       # quy ước handler duy nhất
    primitives.py    # Module/ObjectType/Value/Link/ObjectRef bất biến
  author/
    __init__.py
    inspection.py    # Mô tả tĩnh author và representation dùng chung với host inspection
    diff.py           # Semantic diff tĩnh giữa hai revision đã validate/preflight
    diff_model.py     # Extraction metadata từ snapshot, không đọc backend hay handler
    diff_rules.py     # Nghĩa phân loại observable của từng khác biệt tĩnh
    diff_types.py     # Change/Impact/RevisionSide dùng chung bởi semantic diff
    testkit.py        # Bộ fixture author dùng chung runner, preflight opt-in
  artifacts/
    __init__.py
    build.py         # Build/verify artifact: wheel, sdist, ontology + provenance và closure
    channel.py       # Kênh bất biến workspace-local: publish/pull theo digest tin cậy ngoài payload
    revision_resolution.py # Resolve pin cụ thể thành artifact đã verify, không default-retarget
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

## Ranh giới recovery và effect

`src/codology/` là package runtime. Đặt hợp đồng và record dùng chung tại các module sở hữu chúng (`ledger`, `waiting`, `results`, `decision`, `outbox`); bộ điều phối invoke ở `engine` và resume ở `resume`; giao thức relay ở `relay`; provider cụ thể ở `codology.adapters.sqlite.*` hoặc `codology.adapters.postgres.*`. Host composition (`codology.host.*`), ví dụ (`examples/`) và harness đối chứng (`conformance/`) nằm ngoài các hợp đồng runtime. Thay đổi mã mới nên ở module chịu trách nhiệm trực tiếp; không chuyển logic sang ví dụ/harness hoặc provider chỉ để né một cạnh cấm.

Check dependency hiện hành áp dụng cho mười một module: `ledger`, `results`, `decision`, `waiting`, `outbox`, `relay`, `engine`, `resume`, `adapters.postgres.relay`, `adapters.postgres.redrive`, `adapters.postgres.containment`. Nó cấm:

- Các hợp đồng `ledger`, `results`, `decision`, `waiting` phụ thuộc ngược vào `engine`/`resume`, `relay`/`relay_adapter`, provider cụ thể (`codology.adapters.sqlite.*` hoặc `codology.adapters.postgres.*`) hoặc wiring `codology.host.*`, `examples`, `conformance`.
- `outbox` phụ thuộc vào `relay`/`relay_adapter`, provider cụ thể hoặc wiring host/example/conformance.
- `relay` phụ thuộc vào `outbox`, `engine`, `resume`, `decision`, `relay_adapter`, provider cụ thể hoặc wiring host/example/conformance.
- `engine`, `resume`, `decision` phụ thuộc vào `relay_adapter`, provider cụ thể hoặc wiring host/example/conformance.
- `adapters.postgres.relay`, `adapters.postgres.redrive`, `adapters.postgres.containment` phụ thuộc vào `outbox`, `engine`, `resume`, `decision`, `relay_adapter` hoặc wiring host/example/conformance. Các module PostgreSQL này không phụ thuộc provider cụ thể khác; ngoại lệ cạnh cùng backend được nêu dưới đây.

Đây là các cấm cụ thể theo module, không phải allowlist toàn package hay yêu cầu đồ thị import không có chu kỳ. `engine → outbox`, `relay_adapter → relay`, `adapters.postgres.relay → relay` và các cạnh cùng backend `adapters.postgres.redrive → adapters.postgres.relay`, `adapters.postgres.containment → adapters.postgres.relay` được phép và có test. `adapters.postgres.relay` cũng được phép dùng codec `ledger`; SCC `ledger/query/schema/value_codec` cũ đã được cắt và `query`/`schema` hiện ở `read/`, không tạo chu kỳ mới. Mọi cạnh ngoài tập/module và quy tắc trên không được check này cưỡng chế. Không có ngoại lệ package-wide. Hai composition private cùng backend đang được giữ ngoài phạm vi check là `resume_adapter → adapter` và `adapters.postgres.approval → adapters.postgres.unit`; chúng không phải API công khai hay giấy phép cho cạnh mới.

Đường import public được xác định bởi [ma trận tương thích](profile-compatibility.md#profile-matrix), không suy ra từ việc module nằm trong package hoặc tên xuất hiện trong `__all__`. Test biên xác nhận một số import hiện hành: các tên relay local ở `codology` root, `codology.actions.engine.invoke`/`reconcile`, `codology.actions.results.reconcile`, và `codology.actions.resume.resume`/`reconcile_execution`. Đây không phải cam kết cho helper/private path khác; dùng hợp đồng và profile đã công bố để phân loại. Không mô tả implementation nội bộ như API được hỗ trợ.

Root `codology` chỉ re-export nhóm portable và không import host, adapters hay driver ở thời điểm import; caller cần symbol của host/adapters/tooling author dùng đường canonical tương ứng.
