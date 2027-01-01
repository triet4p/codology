# Hồ sơ runtime Python/SQLite ứng viên cho Replenishment

[← Tài liệu developer](README.md) · [Quickstart replenishment](replenishment-quickstart.md) · [Luồng thực thi và engine](engine.md) · [Bằng chứng và giới hạn](evidence-and-limits.md) · [Sprint 74](../sprint-plans/sprint-74.md)

**Bản chất:** quyết định biên public runtime và profile SQLite file-backed ứng viên cho nhánh Python/SQLite của Replenishment, chốt trên base `fdb2ce1687055642e0de03fa731d684d46c3b0f9` với `codology 0.1.0`. Đây là đầu vào cho S75 (đóng gói, tài liệu, hướng dẫn cài) và S77 (chốt 1.x), và là hợp đồng để các task T02–T08 kiểm chứng. Tài liệu này không phải release, support matrix hay PASS; mọi kết luận chưa có ca chạy đều được ghi rõ là chưa kiểm.

Quy ước trạng thái dùng trong trang này:

| Nhãn | Nghĩa |
| --- | --- |
| **published-candidate** | Nằm trong biên public runtime của profile SQLite ứng viên; T02–T08 kiểm hành vi, S75/S77 chốt đóng gói và cam kết. |
| **not-published** | Có trong package/wheel nhưng nằm ngoài profile ứng viên này; không được suy thành cam kết 1.x từ trang này. |
| **chưa kiểm được** | Có thiết kế hoặc module nhưng không có bằng chứng chạy trên đúng profile này; không lấy kết quả của profile khác thay. |
| `đã kiểm T01` | Có lệnh chạy từ wheel cài ngoài checkout ở mục [Bằng chứng cài gói](#bằng-chứng-cài-gói-ngoài-checkout-t01). |
| `chưa chạy T01` | Chỉ kiểm import/callable hoặc dựa trên code path; task kiểm hành vi tương ứng chịu trách nhiệm chạy. |

## 1. Phạm vi profile

- **Gói cài:** wheel `codology` (`dependencies = []`, Python `>=3.13`, wheel chỉ chứa `src/codology`). Cài base không kéo `pydantic`, `psycopg`, `argon2-cffi` hay SDK Databricks.
- **Dữ liệu:** một file SQLite file-backed đã tồn tại. Runtime **không** tạo, seed, reset hay migrate file khi read/bind/preview/invoke; DDL/schema thuộc host (ví dụ `examples/replenishment/fixture.py`).
- **Luồng ứng viên:** khai báo → `load`/`link`/`snapshot` → bind bằng `ResourceBinding`/`preflight_binding`/`SQLiteProvider` → đọc governed `query` + traverse Link + gọi Function → `preview_action`/`preview_result` không ghi → `invoke` qua engine với ledger + giao dịch guarded → outbox intent + relay mẫu tới receiver local → replay/recovery theo request key/scope.
- **Ngoài profile:** PostgreSQL và Databricks (adapter, extra, parity), approval/pending/resume, host tool exposure/operator/console/launcher/RPC, hosted service/IAM thật, durable locator, author/compiler/IR/artifact tooling. Xem bảng [Không công bố](#không-công-bố-trong-profile-ứng-viên).

## 2. Danh mục public runtime ứng viên

### 2.1 Khai báo, model và validation

| Mục / đường import | Vai trò | Trạng thái | Đường gọi / bằng chứng |
| --- | --- | --- | --- |
| `codology.declarations`: `Module`, `ObjectType`, `Value`, `Interface`, `Composition`, `Link`, `ObjectRef`, `Field`, `FieldSpec`, `Action`, `Function`, `Effect`, `CommitRequirement` | Primitive khai báo bất biến của model/Action/Function/Effect | **published-candidate** | `examples/replenishment/model.py`, `action.py`; resolve trong import proof. `Approval` declaration có trong module nhưng approval runtime **not-published** (mục 4.4). |
| `codology.model.loading`: `load`, `LoadedDeclarations`, `LoadedModule`, `LoadedDefinition`, `ModuleDeclarations`, `LoadError`, `DuplicateIdentity`, `UnknownDeclarationKey` | Nạp declaration, fail-closed khi trùng/không rõ | **published-candidate** | `load()` trong `model.py`/`action.py`; `decide`/`read` exit 0. |
| `codology.model.linking`: `link`, `LinkedDeclarations`, `LinkedDefinition`, `LinkError`, `NotExported`, `ObjectRefMismatch`, `WrongKind`, `HandlerMismatch`, `UnresolvedReference`, `ResolvedReference` | Link graph, kiểm export/kind/chữ ký handler | **published-candidate** | `link()` trong `model.py`; resolve trong import proof. |
| `codology.model.snapshot`: `snapshot`, `Snapshot`, `SnapshotEntry`, `DefinitionKey`, `Dependency`, `UnknownDefinition` | Snapshot bất biến, tra cứu exact identity/version | **published-candidate** | `snapshot()` và `DefinitionKey` dùng khắp ví dụ. Các kiểu `Expression`/`AllOfExpr`/`AnyOfExpr`/`ComparisonExpr`/`NotExpr`/`LiteralValue`/`FieldPath`/`ApprovalView` thuộc predicate approval → **not-published** cùng approval. |
| `codology.model.validation`: `validate_modules`, `AuthorValidation`, `ValidationDiagnostic`, `ValidationPhase`, `AuthorValidationError`, `diagnostic_from_error` | Validation tĩnh trước bind/migration | **published-candidate** | `validate_modules()` trong `binding.py`/preflight; resolve trong import proof. |
| `codology.model.value_types.LogicalType`, `codology.money.MinorMoney` | Kiểu logic/tiền tệ cho codec và giá trị | **published-candidate** | `LogicalType` dùng bởi `FieldCodec`; resolve trong import proof. |

### 2.2 Bind, đọc governed, traverse và Function

| Mục / đường import | Vai trò | Trạng thái | Đường gọi / bằng chứng |
| --- | --- | --- | --- |
| `codology.read.mapping.ResourceBinding`; `codology.read.query.LinkBinding` | Mapping definition → bảng/cột vật lý, tenant/scope/version | **published-candidate** | `check_binding`/`bind`; `preflight_binding` chạy trên file fixture. |
| `codology.adapters.sqlite.preflight`: `HostPreflight`, `PreflightReport`, `preflight_binding` | Preflight mapping/schema/DDL không sửa file, trả diagnostic | **published-candidate** | `check_binding()` trong `binding.py`; file lệch schema bị từ chối trước đọc/ghi (`BindingRefused` là lớp ví dụ, không thuộc wheel). |
| `codology.adapters.sqlite.provider`: `SQLiteProvider`, `SQLiteUnitOfWork`, `SQLiteDecisionUnit`, `ConstraintViolation`, `InvalidColumn`, `UnknownResource`, `DuplicateKey`, `CurrencyMismatch` | Session/transaction SQLite file-backed, guarded write, ledger/outbox trong cùng transaction | **published-candidate** | `SQLiteProvider` trong `binding.py`/`order_binding.py`; `read`/`preview`/`order` exit 0. |
| `codology.adapters.value_codec`: `CODEC_REVISION`, `FieldCodec`, `StorageProfile`, `ValueCodec`, `LogicalType`, `DecimalSpec`, `MoneySpec`, `DecimalUnit`, `CodecBindingError`, `ValueSpec` | Codec field↔cột, storage profile, giá trị chính xác | **published-candidate** | `FieldCodec`/`StorageProfile`/`ValueCodec` trong `binding.py`/`decision.py`/`runtime.py`; resolve trong import proof. |
| `codology.read.query`: `query`, `Principal`, `ReadGrant`, `QueryPolicy`, `QueryRequest`, `QueryPredicate`, `Comparison`, `AllOf`, `AnyOf`, `OrderBy`, `QueryRow`, `QueryPage`, `VersionedRef`, `CursorPosition`, `InvalidCursor`, `ReadDenied`, `SecureQueryProvider`, `UnsupportedSecureQuery`, `aggregate`, `authorize_read`, `is_issued_ref`, `issue_provenance`, `issued_provenance` | Đọc governed theo grant/scope, predicate, row/ref | **published-candidate** | `query()` + `Principal`/`ReadGrant` trong `read.py`, `decision.py`, `order_context.py`; `read`/`propose` exit 0. `aggregate` mới resolve import, chưa chạy trong smoke T01. |
| `codology.read.query_policy`: `QueryPolicy`, `FieldQueryAuthority`, `QueryAuthority`, `authorize_query_policy`, `issue_query_policy`, `QUERY_OPERATIONS`, `predicate_field_names` | Policy đọc theo field/predicate/operation | **published-candidate** | `QueryPolicy` dùng trong `binding.py`/`explained_proposals.py`; resolve import. |
| `codology.read.schema`: `project_row`, `project`, `project_resolved`, `ReadRequest`, `FieldGrant`, `FieldAuthority`, `FieldSpec`, `FieldValueRejected`, `LogicalSchema`, `ProjectedPage`, `ProjectedRow`, `ReadProjection`, `ProjectionRefused`, `SchemaError`, `checked_fields`, `describe_projection`, `query_projection`, `visible_fields` | Projection typed từ `QueryRow` dưới quyền field | **published-candidate** | `project_row()`/`ReadRequest`/`FieldGrant` trong `read.py`, `runtime.py`, `explained_proposals.py`; `read`/`propose` exit 0. |
| `codology.read.link_graph`: `bind_link_graph`, `BoundLink`, `BoundLinkGraph`, `BoundResource`, `LinkCardinality`, `LinkMappingDrift`, `LinkOptionality`, `LinkVisibility` | Bind graph Link `navigable`/cardinality/visibility | **published-candidate** | `bind_link_graph()` trong `binding.py`; Link `warehouse`/`supplier` traverse thành công trong `read`. |
| `codology.read.link_plan`: `plan_link_route`, `LinkRoutePlan`, `LinkRouteAuthority`, `LinkRouteCapabilities`, `InvalidLinkRoute`, `LinkRouteLimitExceeded`, `LinkRouteRejected` | Lập kế hoạch một hop theo policy/authority/capability | **published-candidate** | `plan_link_route()` trong `binding.py`; traverse `read` exit 0. |
| `codology.adapters.sqlite.link_execution`: `execute_link_edge`, `issue_link_mapping_proof`, `LinkEdgeResult`, `LinkMappingProof`, `GovernedLinkProvider`, `LinkExecutionRejected`, `LinkSourceInvalid`, `LinkStateCorruption` | Thực thi cạnh Link một hop, kiểm lại gate trước khi đọc | **published-candidate** | `execute_link_edge()` trong `binding.py`; `read` exit 0; refusal/error types resolve import. |
| `codology.actions.function_call`: `bind_function`, `bind_function_contract`, `call_function`, `FunctionContext`, `FunctionContract`, `FunctionResult`, `FunctionRefSpec`, `FunctionProvenance`, `BoundFunction`, `FUNCTION_CALL_REVISION`, `FunctionCallDenied`, `FunctionContractError`, `FunctionUnavailable`, `NotAFunction` | Cổng gọi Function có permission, không chạy handler trực tiếp | **published-candidate** | `bind_function`/`bind_function_contract`/`call_function` trong `decision.py`; `decide`/`propose` exit 0. |
| `codology.read.function_read`: `FunctionReads`, `FunctionReadSession`, `FunctionReadAuthority`, `FunctionReadObserver`, `FunctionReadProvider`, `FunctionReadRejected` | Session đọc host-pinned cho một Function call: `query`/`resolve`/`traverse` trong dependency đã khai báo; authority được hỏi lại mỗi thao tác, handler không thấy provider/adapter | **published-candidate** | Là bề mặt read-session của cổng `actions.function_call`: `call_function(..., reads=FunctionReads)` và `FunctionContext.{query,resolve,traverse}` (root export đủ 6 tên). Import proof cài ngoài checkout import module và resolve đủ 6 tên `__all__`; quickstart Replenishment chỉ gọi Function thuần không truyền `reads=` nên session live chưa chạy trong smoke T01 — T02/T03/T05 kiểm. Import chỉ core thuần Python, gồm protocol `read.typed_object.KeyAuthority` (module typed-object load như dependency; surface typed-object vẫn **not-published** ở §2.8), không kéo SDK/DB/host. |
| `codology.read.link_traversal` (contract surface): `LinkTraversalResult`, `LinkTraversalAdapter`, `LinkTraversalLimits`, `LinkTraversalMeasurement`, `LinkTraversalObserver`, `LinkTraversalRejected`, `LinkTraversalLimitExceeded`, `LinkTraversalCancelled`, `LinkTraversalCorruption` | Kiểu kết quả/adapter/limit/observer/lỗi cho một route traversal được chọn; `LinkTraversalAdapter`/`LinkTraversalLimits` là field công khai của `FunctionReads`, `LinkTraversalResult` là kiểu trả về của `FunctionContext.traverse`; các lỗi do adapter raise và observer/measurement là tham số của protocol adapter (`execute_route`) | **published-candidate** | Root export đủ 9 tên này; `actions.function_call` import `LinkTraversalResult`; `read.function_read` import/use `LinkTraversalAdapter`/`LinkTraversalLimits`/`LinkTraversalResult` (và lifecycle/executor nội bộ bên dưới); import proof resolve đủ 12 tên `__all__`. Executor trực tiếp `execute_link_route` và lifecycle helper `LinkNodeLifecycleProof`/`issue_link_node_lifecycle` không phải direct surface — xem §2.8; quickstart SQLite không chạy route traversal trực tiếp. |
| `codology.actions.gate_support.request_scope`, `codology.actions.ledger.intent_fingerprint` | Scope ledger từ grant/principal; fingerprint canonical intent | **published-candidate** | `request_scope` trong `__main__.py`/`order_context.py`; `intent_fingerprint` trong `recovery.py`. |

### 2.3 Đề xuất, preview và freshness

| Mục / đường import | Vai trò | Trạng thái | Đường gọi / bằng chứng |
| --- | --- | --- | --- |
| `codology.actions.planning`: `preview_action`, `preview_result`, `PreviewResult`, `PreviewKind`, `PlannedAction`, `PlannedCreate`, `PlannedWrite`, `PlannedEffect` | Lập kế hoạch read-only; `planned`/`rejected`/`denied`/`stale`; không ghi, không chiếm key | **published-candidate** | `preview_result()` trong `runtime.py` (preview thường + composed); `preview` exit 0, `after_preview_orders 0 ledger 0`, composed trước/sau đều `{purchase_orders:0, request_ledger:0, outbox:0}`; T03: row-identity toàn bảng + không chiếm key (§4.8). |
| `codology.actions.engine`: `recompute_action`, `guard_recomputed`, `RecomputedPlan` | Recompute/guard freshness trước commit | **published-candidate** | Đường engine trong `invoke`; smoke `order`/composed exit 0; T04: composed preview → sửa SQL → invoke cùng inputs bị `REJECTED` (`proposal_quantity_stale`/`proposal_links_changed`), không ghi (§4.9). |
| `codology.actions.freshness`: `freshness_guards`, `verify_freshness_guards` | Guard dữ liệu cũ tại biên ghi | **published-candidate** | Engine/preview dùng nội bộ; smoke invoke exit 0; T04: 6 bảng row-identical trước–sau invoke stale (§4.9); ca pre-invoke bị chặn sớm bởi handler recompute, chưa chạm guard commit-time. |

### 2.4 Invoke, giao dịch, ledger và kiểu kết quả

| Mục / đường import | Vai trò | Trạng thái | Đường gọi / bằng chứng |
| --- | --- | --- | --- |
| `codology.actions.binding`: `bind_action`, `Deployment`, `Enlistment`, `Capability`, `Provider`, `BoundAction`, `BoundCall`, `BoundWrite`, `BoundEffect`, `SessionPlan`, `OUTBOX_RESOURCE`, `AmbientServiceIdentity`, `DelegationGrant`, `DelegationPrincipal`, `BoundDelegation` | Bind Action vào deployment/plan ghi/effect/call | **published-candidate** | `bind_action()` trong `order_binding.py`; `order`/composed exit 0. |
| `codology.actions.binding` (lỗi): `BindingError`, `AmbiguousEnlistment`, `DelegationError`, `EffectSessionMismatch`, `InconsistentSession`, `MissingCapability`, `NoSharedTransaction`, `NotAnAction`, `PermissionBroadened`, `UnboundWrite`, `UndeclaredCall`, `UnknownProvider` | Từ chối bind/delegation/write trước khi chạy | **published-candidate** | Resolve import; các ca từ chối do T02/T04/T06 kiểm. |
| `codology.actions.ports`: `UnitOfWork`, `TransactionProvider`, `GuardedWrite`, `GuardedCreate`, `FreshnessGuard`, `ApplyResult`, `Assignment`, `Condition`, `StalePlan`, `TransactionUnavailable`, `CommitOutcomeUnknown`, `SessionMismatch`, `GuardCheckingUnitOfWork`, `CreatingUnitOfWork`, `ResourceSpec`, `ReadEngineProvider`, `ScopedEngineProvider` | Port giao dịch/ghi có guard và lỗi commit mơ hồ | **published-candidate** | `GuardedWrite`/`GuardedCreate`/`ResourceSpec` trong `runtime.py`/`order_binding.py`; `order`/composed exit 0. |
| `codology.actions.engine`: `invoke`, `HandlerCtx`, `ResolvedObject`, `BusinessRejected`, `InvokeDenied`, `WriteNotDeclared`, `ScopedUoW` | Cửa invoke: resolve, authorize, staging, commit/ledger; kết quả không phải sự thật bền cho tới khi ghi | **published-candidate** | `invoke()` trong `runtime.py`/`order_context.py`; `order` exit 0, replay trả cùng kết quả; composed commit trio. |
| `codology.actions.uow`: `commit_guarded_writes`, `UnboundWriteAttempt` | Ghi guarded trong một unit với kiểm tenant/scope/version | **published-candidate** | Engine gọi khi commit; `order`/composed exit 0; T04/T05 kiểm stale/rollback. |
| `codology.actions.ledger`: `EXECUTION_READ_PERMISSION`, `LedgerEntry`, `LedgerProvider`, `RequestScope`, `DuplicateRequest`, `UnsupportedIntent`, `LedgerUnitOfWork`, `StoredChange`, `StoredResult`, `LedgerStatus`, `canonicalize`, `intent_fingerprint`, `serialize`, `deserialize`, `encode_result`, `decode_result` | Sổ request scoped, replay kết quả, fingerprint intent | **published-candidate** | `request_ledger` ghi qua `order`/composed; `reconcile_composed_order` đọc lại; `EXECUTION_READ_PERMISSION`/`intent_fingerprint` trong `recovery.py`. |
| `codology.actions.results`: `ActionResult`, `AttemptOutcome`, `CommittedChange`, `ExecutionRecord`, `ExecutionStatus`, `InvokeCode`, `outcome`, `reconcile`, `replay`, `stored_replay`, `stored_result`, `key_misuse`, `duplicate_outcome` | Kiểu kết quả/attempt, replay/reconcile chỉ cho reader có quyền | **published-candidate** | `ActionResult`/`reconcile` trong `order_context.py`/`recovery.py`; replay `order` trả stored result; recovery `COMMITTED`; T06 kiểm quyền replay. |
| `codology.actions.gate_support`, `codology.actions.ledger`, `codology.read.query` (kiểu kết quả) | `QueryRow`/`QueryPage`/`VersionedRef`/`FunctionResult`/`PreviewResult`/`LedgerEntry`/`ActionResult` | **published-candidate** | Đã nêu ở trên; import proof resolve 332 tên public trong 47 module runtime. |

### 2.5 Outbox, relay mẫu và trạng thái effect

| Mục / đường import | Vai trò | Trạng thái | Đường gọi / bằng chứng |
| --- | --- | --- | --- |
| `codology.actions.outbox`: `EffectIntent`, `EffectEnvelope`, `OutboxError`, `OutboxUnitOfWork`, `payload_of`, `DeclaredEffect`, `declared_effects`, `envelope`, `require_outbox_binding`, `require_envelopes_bound`, `InvalidEffectDeclaration`, `UndeclaredEffect`, `InvalidEffectPayload`, `EffectNotBound`, `EffectConflict` | Intent bền cùng transaction commit; không tự gửi/không tự mở kết nối | **published-candidate** | Composed order commit `outbox` row `PENDING` cùng order+ledger; smoke `SMOKE_OK`. |
| `codology.actions.relay`: `deliver_committed`, `read_effect_status`, `RelayStore`, `LocalReceiver`, `OutboxMessage`, `Receipt`, `Delivery`, `EffectState`, `EffectStatus`, `DeliveryStatus`, `EFFECT_READ_PERMISSION`, `RelayError`, `InvalidOutboxMessage`, `TransientDelivery`, `PermanentDelivery`, `EffectReadDenied` | Relay at-least-once từ intent đã commit; đọc effect state qua cổng quyền riêng | **published-candidate** | `deliver_committed` qua `relay_committed_purchases` → `DELIVERED`, receipt ghi cạnh intent, remote order = 1; `read_effect_status` với `effect.read` trả `DELIVERED`; thiếu quyền → `EffectReadDenied`. |
| `codology.adapters.sqlite.relay`: `create_relay_schema`, `SQLiteRelayStore`, `SQLiteLocalReceiver`, `RELAY_SCHEMA`, `RelayStoreUnavailable` | Kho relay/receiver SQLite, dedup theo delivery key | **published-candidate** | `create_relay_schema`/`SQLiteRelayStore` trong `composed_relay_smoke.py`; receiver process riêng; second pass trả `()`. |
| Mẫu ứng dụng `examples/replenishment/runtime.py`, `recovery.py`, `purchasing_connector.py`, `purchasing_receiver.py` | Composed order, connector/receiver lab, `reconcile_composed_order`, `reconcile_committed_purchases` | **published-candidate (mẫu, không nằm trong wheel)** | Smoke ngoài checkout chạy cả bốn đường: preview không ghi, commit trio, `DELIVERED` + receipt, replay/recovery key cố định, `UNKNOWN` → `PENDING_RETRY` không resend. S75/S77 quyết định có đóng gói/ship mẫu hay không. |

### 2.6 Nhóm lỗi và ý nghĩa biên

| Nhóm | Lỗi / kiểu (đường import) | Trạng thái | Ghi chú biên |
| --- | --- | --- | --- |
| Khai báo/link/validation | `LoadError`, `DuplicateIdentity`, `UnknownDeclarationKey`, `LinkError`, `NotExported`, `ObjectRefMismatch`, `WrongKind`, `HandlerMismatch`, `UnresolvedReference`, `AuthorValidationError`, `ValidationDiagnostic` | **published-candidate** | Fail-closed trước bind; không chạy handler. |
| Đọc/projection/link | `ReadDenied`, `InvalidCursor`, `UnsupportedSecureQuery`, `FieldValueRejected`, `ProjectionRefused`, `SchemaError`, `InvalidLinkRoute`, `LinkRouteLimitExceeded`, `LinkRouteRejected`, `LinkMappingDrift`, `LinkExecutionRejected`, `LinkSourceInvalid`, `LinkStateCorruption` | **published-candidate** | Phân biệt từ chối quyền/scope với row không tồn tại; T02 kiểm (mục 4.7). |
| Function | `FunctionCallDenied`, `FunctionContractError`, `FunctionUnavailable`, `NotAFunction` | **published-candidate** | Cổng quyền riêng `...invoke`; không gọi handler trực tiếp. |
| Bind/delegation | `BindingError` và các lớp con ở mục 2.4 | **published-candidate** | Từ chối trước handler; `NoSharedTransaction`/`MissingCapability` là cơ sở refusal. |
| Giao dịch/guard | `StalePlan`, `TransactionUnavailable`, `CommitOutcomeUnknown`, `SessionMismatch`, `DuplicateRequest`, `UnsupportedIntent`, `ConstraintViolation`, `InvalidColumn`, `UnknownResource`, `DuplicateKey`, `CurrencyMismatch` | **published-candidate** | `CommitOutcomeUnknown`/`UNKNOWN` phải đối soát scoped ledger, không phải rollback giả; T04/T05/T08 kiểm. |
| Invoke/result | `BusinessRejected`, `InvokeDenied`, `WriteNotDeclared`, `UnboundWriteAttempt`, `EffectConflict`, `InvalidEffectPayload`, `EffectNotBound`, `InvalidEffectDeclaration`, `UndeclaredEffect` | **published-candidate** | Business reject/deny/write ngoài declaration thành `ActionResult`/attempt code, không commit; T04/T05. |
| Relay | `RelayError`, `InvalidOutboxMessage`, `TransientDelivery`, `PermanentDelivery`, `EffectReadDenied`, `RelayStoreUnavailable` | **published-candidate** | Phân biệt transient/permanent/unknown; thiếu receipt không `DELIVERED`; T05/T08. |
| Approval/waiting/resume | `InvalidAwaitingRecord`, `UnsupportedComparison`, `PolicyRefused` (host policy), `DispatchRefused` | **not-published** (approval/pending) / host-dispatch policy | Approval chưa kiểm trên profile này (mục 4.4); `DispatchRefused` thuộc host dispatch (mục 2.7). |

### 2.7 Lớp host tích hợp (in-process)

| Mục / đường import | Vai trò | Trạng thái | Đường gọi / bằng chứng |
| --- | --- | --- | --- |
| `codology.host.authority.store`: `AuthorityStore` (initialize, account/tenant/membership, grant/revoke, live reads) | Kho quyền host-local trên file SQLite riêng | **published-candidate**, cần extra `host` | `host_order_smoke.py` trên `venv-host`; `HOST_SMOKE_OK`. |
| `codology.host.authority.policy`: `HostPolicyAuthority`, `HostAuthorityDecision`, `OperationTarget`, `PermissionClaim`, `PolicyRefused` | Kiểm live từng operation đọc/ghi/invoke/record | **published-candidate**, cần extra `host` | `place_composed_order_via_host` gọi policy; `HOST_SMOKE_OK`. |
| `codology.host.authority.session`: `SessionRegistry`, `HostSession`; `codology.host.authority.login`: `LoginIdentity` (Argon2id verifier khi dùng login) | Session host gắn subject/tenant/child/channel; login verifier dùng `argon2-cffi` | **published-candidate**, cần extra `host` | `sessions.open(LoginIdentity(SUBJECT, 1), ...)`; `HOST_SMOKE_OK`; import host không có extra bị `ModuleNotFoundError: argon2`. |
| Module nội bộ đi kèm `store`/`policy`/`session`/`login`: `host.authority.records`, `.schema`, `.credentials`, `.reads` | Dữ liệu/kiểm tra authority mà `AuthorityStore`/session import trực tiếp | **published-candidate** (nội bộ lớp host, resolve khi import `store`) | Load cùng `AuthorityStore` trong `host_order_smoke.py`; không phải entry point độc lập. |
| `codology.host.dispatch`: `DispatchCall`, `dispatch_identified_call`, `ExecutionStrategy`, `resolve_execution_strategy`, `DispatchRefused`, `DispatchRefusalReason` | Dispatch do host chọn strategy; mặc định inline, không fallback khi selection lỗi | **published-candidate**; **không** cần extra `host` để import | `dispatch.py` chỉ import `model.snapshot`, `plugins.registry`, `read.query` (không `argon2`); base venv `import codology.host.dispatch` exit 0. `place_composed_order_via_host` dùng `dispatch_identified_call` (inline) trong `venv-host` vì ví dụ đồng thời dùng authority/session (cần `argon2`); `HOST_SMOKE_OK`. Chọn strategy qua registry: T05/T06 có thể dùng; `tests/test_replenishment_host_dispatch.py` là bằng chứng base, T01 chưa chạy lại. |
| `codology.host.business`, `host.invoke`, `host.preview`, `host.tool_catalog`, `host.invoke_contract`, `host.rpc`, `host.read.*`, `host.operator`, `host.launcher`, `host.console`, `host.approval`, `host.workflow`, `host.break_glass`, `host.audit_*`, `host.pending_closure`, `host.pin_gate`, `host.exact_binding`, `host.execution_binding_records`, `host.authority.{bootstrap,grants,keys,principal,recovery,recovery_anchor,resolver_trust}` | Tool exposure cho consumer AI/Python, governed-read host, operator/console/RPC/launcher, approval/pending, durable locator/pin, audit, grant/principal operator, recovery credential | **not-published** trong profile ứng viên này | Có bằng chứng riêng ở tuyến P3/durable/approval (ví dụ `tests/test_external_tool_consumer.py`, `tests/test_installed_durable_approval.py`), nhưng đây là profile khác; T01 không dùng thay và không claim cho profile Replenishment SQLite. S75/S77 quyết định đóng gói/tài liệu riêng. |

### 2.8 Không công bố trong profile ứng viên

| Nhóm | Đường import / module | Lý do |
| --- | --- | --- |
| Approval/pending/resume | `codology.actions.waiting`, `actions.decision`, `actions.resume`, `actions.resume_replay`, `adapters.sqlite.resume`, `host.workflow`, `host.approval`, `host.pending_closure` | Replenishment declarations không khai báo `Approval`; quickstart lab nói rõ approval/pending/resume ngoài trang này; **chưa kiểm được** trên profile Replenishment SQLite. Không thay bằng chứng Budget/host. |
| Typed provider/set read/exact read/durable locator | `read.typed_object` (surface `TypedObject`/`KeyLedger`/`TypedPage`/`ResolvedView`; module thuần Python được `read.function_read` import cho protocol `KeyAuthority`), `read.set_read_contract`, `read.exact_read`, `read.durable_locator`, `adapters.sqlite.{typed_provider,set_read,set_read_active,exact_read,durable_store,storage}` | Có trong wheel cho các profile/khả năng khác; không có đường gọi trong quickstart/smoke Replenishment SQLite. S75/S77 quyết định. |
| Link route traversal executor/adapter | `read.link_traversal.execute_link_route` (root-exported, direct entry point; chỉ là executor nội bộ của `FunctionReadSession.traverse`/host governed read), `read.link_traversal.{LinkNodeLifecycleProof,issue_link_node_lifecycle}` (module `__all__`, không root-export; internal lifecycle seal cho `FunctionReadSession`/`read.link_query`), `read.link_query`, `read.link_discovery`, `adapters.sqlite.link_routes` | Không có đường gọi trong quickstart/smoke Replenishment SQLite: `examples/replenishment/read.py` traverse Link một hop qua `link_graph`/`link_plan` + `adapters.sqlite.link_execution`/query, không gọi `execute_link_route`; `examples/replenishment/read_profile.py` dùng `execute_link_route` chỉ cho `postgres-lab` (PostgreSQL adapter, ngoài profile); `adapters.sqlite.link_routes` chỉ nằm ở test/lane traversal. T01 import-resolve đủ 12 tên `link_traversal` từ wheel (import proof) nhưng chưa chạy live. S75/S77 quyết định. |
| PostgreSQL/Databricks | `codology.adapters.postgres.*`, `codology.adapters.databricks.*`, extra `postgres`, `psycopg[binary]`; Databricks CLI transport | Không thuộc profile SQLite; không parity/claim support; import core không kéo SDK. |
| Author/compiler/IR/artifact | `codology.author.*`, `codology.evolution.*`, `codology.artifacts.*`, `codology.model.manifest`, `codology.model.read_manifest`, `codology.author.portable_check` (root có `author.*` re-export nhưng không thuộc runtime profile) | Bề mặt author/compile/validate/diff/artifact và S75 T01; không dùng trong runtime Replenishment SQLite. |
| Extension/plugin | `codology.adapter_sdk.*`, `codology.plugins.*`, `codology.conformance.*` (plugin/strategy dispatch được host chọn là optional; không nằm trong smoke T01) | Capability P3/extension riêng; S58 có bằng chứng riêng, không dùng thay profile này. |
| Host tool exposure/operator | Xem dòng cuối bảng 2.7 | Host layer khác; ngoài profile ứng viên T01. |

### 2.9 Dependency và extra được phép

| Thành phần | Giá trị trong `pyproject.toml` / wheel | Trạng thái trong profile | Bằng chứng T01 |
| --- | --- | --- | --- |
| Base `codology` | `dependencies = []`; wheel chỉ `src/codology`; `requires-python >=3.13` | **published-candidate** | `venv` base chỉ có `codology 0.1.0`; import proof xanh; `read`/`decide`/`preview`/`order`/composed/relay xanh. |
| Extra `host` | `argon2-cffi==25.1.0` (closure `argon2-cffi-bindings==26.2.0`, `cffi==2.1.1`, `pycparser==3.12`) | **published-candidate** cho `host.authority.{store,policy,session,login}` (và ví dụ `host_order` dùng các lớp này); **không** cần cho core/relay/`host.dispatch` đơn lẻ | `host_order_smoke` cần `venv-host` vì dùng authority/session/policy; base venv `import codology.host.authority.login` và `codology.host.invoke` lỗi `ModuleNotFoundError: No module named 'argon2'`; base venv `import codology.host.dispatch` exit 0 (dispatch không import `argon2`). |
| Extra `postgres` | `psycopg[binary]==3.3.9` | **not-published** trong profile SQLite | Không cài trong cả hai venv; `find_spec('psycopg') is None`. |
| Databricks SDK/extra | Không có extra/SDK Python | **not-published** | `find_spec('databricks')`/`databricks.sql` là `None`; import core không kéo module nào. |
| `pydantic`/AI client | Không nằm trong base/extras của core | **not-published** | `find_spec('pydantic') is None` trong base venv; không cần cho smoke. |
| Dev group | pytest, pyright, ruff, ipykernel, psycopg, argon2-cffi, pydantic, jsonschema | Không thuộc runtime cài | Không cài trong venv smoke (`--no-deps`). |

### 2.10 Giới hạn SQLite file-backed

- **Một file, một session/transaction:** `SQLiteProvider(database, session, resources, ...)` mở `BEGIN IMMEDIATE` trên một connection mới cho mỗi unit; `SessionPlan.session` phải khớp đúng `session` đã bind nếu không `SessionMismatch`; `timeout` mặc định 10 giây (`busy_timeout`), `PRAGMA foreign_keys = ON` cho write session, `isolation_level=None`. Không có cam kết multi-process/WAL/synchronous hay throughput.
- **File phải tồn tại:** read/bind/preview/invoke không tạo/seed/reset/migrate. Schema lệch mapping bị `preflight_binding` từ chối (`PreflightReport`) trước khi đọc/ghi; `fixture`/DDL là host-owned.
- **Ghi guarded:** `GuardedWrite`/`GuardedCreate` mang tenant/scope/version; predicate UPDATE kiểm guard + khóa; lệch → `StalePlan`/rollback, không ghi một phần. Constraint SQL (FK/unique/check) chỉ siết nếu DDL khai báo; wildcard/thiếu cột mapping bị từ chối.
- **Giao dịch & ledger/outbox:** order + `request_ledger` + `outbox` trong cùng transaction; lỗi trên biên ghi rollback cả ba; `CommitOutcomeUnknown`/`UNKNOWN` là chưa xác định, phải `reconcile` theo tenant/principal/action/request_key, không phải rollback.
- **Replay:** cùng scope/key/intent trả kết quả đã lưu, không tạo đơn thứ hai; khác intent → `key_misuse`/`INTENT_CONFLICT`; scope khác không thấy record của scope kia; replay/đọc kết quả vẫn chịu `EXECUTION_READ_PERMISSION`; effect state chịu `EFFECT_READ_PERMISSION`.
- **Relay:** chỉ đọc intent đã commit; gửi nguyên văn document dưới `dedup_id` ổn định; receiver dedup theo `dedup_id` (`notification_inbox`/`local_notifications`); `DELIVERED` chỉ sau receipt validate khớp; mất ACK/không tới được receiver → `PENDING_RETRY`/`UNKNOWN` (giữ, không gửi mù); `FAILED` terminal khi receiver từ chối vĩnh viễn; không phải exactly-once, không dùng network delivery làm bằng chứng commit nguyên tử.
- **Nâng dữ liệu:** `codology.adapters.sqlite.schema_migration` chỉ hỗ trợ đúng path đã công bố: `preflight_migration` audit file + diễn tập trên shadow copy (không sửa file thật, đường dẫn phải trong workspace, rollback point phải file mới khác database), `apply_migration` một transaction + verify, giữ file rollback point; `require_binding_version` chặn đọc khi version marker/mapping lệch. Chỉ hỗ trợ rename chính xác, thêm cột (`AddColumn`), đổi scale lũy thừa 10 cùng đơn vị (`RepresentationChange`/`convert_coefficient`); **không** tự downgrade, không đổi unit/currency, không viết lại history/ledger/pending; rollback/restore là việc host từ backup; cài lại package cũ **không** rollback DB.
- **Bảo mật/khóa:** không có mã hóa file, không quản lý secret; token receiver chỉ từ env của host, không log/lưu file; thiếu cấu hình connector → `ConnectorConfigError`, không gửi.
- **Host authority:** file SQLite riêng (`authority.sqlite3`), không dùng chung file nghiệp vụ; login/verifier Argon2id cần extra `host`; không có hosted service/IAM thật.

## 3. Quyết định trước T02–T08

### 3.1 Lớp host thuộc profile công bố

- **Thuộc profile:** lớp host in-process trên SQLite file-backed gồm `codology.host.authority.{store,policy,session,login}` (kho quyền host-local, live policy, session, login identity; kèm module nội bộ `records`/`schema`/`credentials`/`reads`) và `codology.host.dispatch` (dispatch do host chọn strategy; mặc định inline, không fallback khi selection lỗi), dùng bởi ví dụ `examples/replenishment/host_order.py`. Lớp này là **bước riêng** sau cài/import core. Extra `host` (`argon2-cffi==25.1.0`) chỉ cần cho authority/login/session/policy (và ví dụ `host_order` dùng chúng) vì `host.authority.session` import `host.authority.login` ở top-level; `host.dispatch` tự nó chỉ import `model.snapshot`/`plugins.registry`/`read.query` và import được trong base venv không có extra. Bằng chứng T01: `host_order_smoke.py` trên wheel cài ngoài checkout với `venv-host` ghi 1 order/1 ledger/1 outbox, `status=COMMITTED`, `result_visible=True`, `HOST_SMOKE_OK`; base venv không có `argon2` không import được authority/login (và `host.invoke`), nhưng `import codology.host.dispatch` exit 0.
- **Không thuộc profile ứng viên này:** host tool exposure (`host.business`, `host.invoke`, `host.preview`, `host.tool_catalog`, `InvokeContract`), `host.read.*` (governed read host/durable locator), operator/console/launcher/RPC (`host.operator`, `host.launcher`, `host.console`, `host.rpc`), break-glass, approval/pending/resume (`host.workflow`, `host.approval`, `host.pending_closure`), audit/export, host authority bootstrap/grants/keys/principal/recovery/resolver-trust. Các phần này có bằng chứng ở tuyến P3/durable/approval riêng nhưng **không** được dùng thay cho profile Replenishment SQLite và không được T02–T08 giả định. S75/S77 quyết định đóng gói/tài liệu riêng nếu muốn công bố.
- **Hệ quả cho T02/T06:** kiểm grant/scope và thu hồi quyền thực thi/đọc kết quả bằng `AuthorityStore` + `HostPolicyAuthority`/`SessionRegistry` (host layer) hoặc bằng `Principal`/`ReadGrant`/`EXECUTION_READ_PERMISSION`/`EFFECT_READ_PERMISSION` trên core; không suy quyền từ metadata/IR.

### 3.2 SQLite mới và đường nâng được hỗ trợ

- **SQLite mới:** host tạo file + DDL bằng công cụ host (ví dụ `examples/replenishment/fixture.py` / `reserved_fixture.py`); runtime không tạo file/schema khi đọc/bind/preview/invoke. `create_relay_schema` là helper DDL duy nhất trong package thêm bảng relay/receiver vào file đã tồn tại; không thay đổi schema nghiệp vụ.
- **Đường nâng được hỗ trợ (published-candidate, T08 kiểm trên bản sao):** `codology.adapters.sqlite.schema_migration` (`preflight_migration`, `apply_migration`, `require_binding_version`, `SchemaMigration`, `AddColumn`, `MigrationHost`, `MigrationPreflight`, `MigrationReport`, `MigrationRejected`, `MigrationDiagnostic`) + `RepresentationChange`/`ConversionRefused` (`adapters.sqlite.representation`). Phạm vi đúng như mục 2.10: rename chính xác, thêm cột, scale lũy thừa 10 cùng đơn vị; preflight diễn tập shadow copy, apply một transaction, giữ rollback point, verify DDL+data digest, ghi marker `codology_schema_version`; `require_binding_version` chặn binding cũ đọc schema mới. Chỉ SQLite file scope, file/rollback point/scratch trong workspace.
- **Không hỗ trợ:** downgrade tự động, đổi tên/đổi nghĩa không khai báo, đổi unit/currency, migration DTO làm phép nâng SQLite, sửa history/ledger/outbox đã commit, nâng PostgreSQL/Databricks, rollback DB bằng cách cài lại package cũ. T08 phải ghi rõ giới hạn rollback và xử lý trước ca không đảo ngược; backup/restore do host.
- Bằng chứng code/base: `tests/test_additive_sqlite_migration.py`, `tests/test_installed_sqlite_evolution.py` (candidate wheel B1/B2, ngoài checkout) tồn tại ở base; T01 chỉ resolve import các tên trên (chưa chạy apply migration trong smoke T01); T08 chịu trách nhiệm chạy trên bản sao có backup.

### 3.3 Ca phục hồi trong phạm vi

**Trong phạm vi T05/T06/T08:**

1. **Biên commit cục bộ:** business rejection/stale/deny/write ngoài declaration → không có order/ledger/outbox; `CommitOutcomeUnknown`/`UNKNOWN` mang reason `NOT_COMMITTED` (xác nhận chưa commit, được retry cùng key+intent) vs `UNKNOWN` mơ hồ (đối soát scoped ledger bằng `reconcile`/`reconcile_composed_order` theo đúng tenant/principal/action/request_key; không tạo key mới); `INTENT_CONFLICT`/`KEY_MISUSE` (cùng key khác intent → không có order, không mint key mới); `REFUSED`.
2. **Mở lại DB/restart process:** replay cùng scope/key/intent trả stored result không tạo đơn thứ hai; scope khác không thấy record; thu hồi quyền rồi replay bị chặn; quyền thực thi và quyền đọc kết quả (`execution.read`) kiểm riêng — commit vẫn đứng kể cả khi result-read bị từ chối.
3. **Outbox/relay:** `PENDING` → `DELIVERED` chỉ khi receipt receiver validate khớp document/dedup_id; transient/lost ACK → `PENDING_RETRY`; receiver từ chối vĩnh viễn → `FAILED`; `UNKNOWN`/`RECEIPT_MISMATCH` trong `reconcile_committed_purchases` giữ `PENDING_RETRY` không resend, không delivered/failed; chỉ resend nguyên văn dưới cùng `dedup_id` khi `ABSENT`/`CONFIRMED`; receiver dedup đảm bảo một remote order khi retry sau mất ACK; không dispatch lại Action khi relay retry; `read_effect_status` cần `effect.read`.
4. **Schema/representation SQLite:** như mục 3.2 — preflight fail → không sửa file; apply fail/verify fail → rollback transaction; backup/rollback point còn nguyên; stale binding bị `require_binding_version` từ chối; ca không đảo ngược phải dừng trước khi ghi.

**Ngoài phạm vi (ghi rõ để T08 không tự mở):** approval/pending/resume recovery (profile không có approval); durable locator/host closure; PostgreSQL/Databricks; fault injection vào receiver thật/production; rollback DB bằng cài lại wheel; exactly-once transport.

### 3.4 Approval và relay: công bố, quyền và điều kiện

- **Approval: KHÔNG công bố trong profile ứng viên; `chưa kiểm được` trên profile Replenishment SQLite.** Replenishment declarations (`examples/replenishment/model.py`, `action.py`) không khai báo `Approval`; quickstart lab tuyên bố rõ approval/pending/resume ngoài trang này; bằng chứng approval hiện có (`actions.waiting`/`decision`/`resume`, `adapters.sqlite.resume`, ví dụ Budget/Procurement–Finance, `tests/test_installed_durable_approval.py`, host workflow) thuộc profile/ví dụ khác và **không được dùng thay** theo kế hoạch S74. Vì vậy T07 ghi **ngoài claim approval**; không được yếu ca bắt buộc nào của profile có approval bằng cách giả định nó; nếu sau này bổ sung approval phải có bằng chứng mới cho: pending ≠ committed, giữ pin revision đã ghim khi tiếp tục, kiểm lại quyền, không fallback revision/handler mới khi không giải được pin.
- **Relay: CÓ công bố mẫu trong profile ứng viên** (composed order + intent + relay/receiver SQLite + connector/receiver lab). Điều kiện quyền và biên:
  - Chỉ commit cục bộ (order + scoped ledger + outbox) trong một transaction; intent `PENDING` không phải đã gửi; commit/network không phải receipt.
  - `deliver_committed`/`relay_committed_purchases` chỉ đọc intent đã commit; mỗi lần gửi dùng đúng `dedup_id` ổn định; receiver ghi notification + receipt trong một transaction, dedup theo `dedup_id`; receipt phải khớp `dedup_id`/hash/document mới được ghi `DELIVERED`.
  - `read_effect_status(store, principal, execution_id)` yêu cầu `EFFECT_READ_PERMISSION = "effect.read"` trong `principal.permissions`; thiếu → `EffectReadDenied`. Đọc execution record/ledger yêu cầu `EXECUTION_READ_PERMISSION = "execution.read"` độc lập với quyền invoke; result-read sau commit là cổng riêng.
  - `UNKNOWN`/`RECEIPT_MISMATCH`/lỗi transient giữ `PENDING_RETRY` và không resend; `FAILED` terminal; `DELIVERED` terminal; không mint delivery key mới; không chạy lại handler/Action khi retry delivery; `REPL_LAB_PURCHASING_URL`/`REPL_LAB_PURCHASING_TOKEN` chỉ từ env, thiếu cấu hình là `ConnectorConfigError` và không gửi.
  - Relay mẫu là at-least-once + dedup receiver; **không** claim exactly-once/transport công khai/receiver production.

## 4. Bằng chứng cài gói ngoài checkout (T01)

### 4.1 Dựng wheel và môi trường

| Bước | Lệnh (rút gọn) | Kết quả quan sát |
| --- | --- | --- |
| Build | `uv build --wheel --out-dir .tmp/s74-dist .` | `build_exit=0`; `codology-0.1.0-py3-none-any.whl`; sha256 `b2d7fcc526077b6a92cf9fb9b6b21927f7d2fef4f603d66b410dd5dd1b399ea7` |
| Base venv ngoài checkout | `uv venv <TEMP>/s74-t01-final/venv`; `uv pip install --python <venv>/Scripts/python.exe --no-deps <wheel>` | `base_install_exit=0`; `uv pip list` chỉ có `codology 0.1.0`; `codology` import từ `<venv>/Lib/site-packages/codology` |
| Host-extra venv | thêm `uv pip install --python <venv-host>/Scripts/python.exe --offline "argon2-cffi==25.1.0"` | `host_install_exit=0`; `codology 0.1.0`, `argon2-cffi 25.1.0`, `argon2-cffi-bindings 26.2.0`, `cffi 2.1.1`, `pycparser 3.12` |
| Phiên bản | `uv --version`; `python --version` | uv `0.13.5`; CPython `3.13.17` |
| Ứng dụng ngoài checkout | copy `examples/replenishment` (mã + fixtures) vào `<TEMP>/s74-t01-final/app` | `codology` resolve từ venv; `sys.path` không có repo (`repo entries on sys.path []`); `cwd` rỗng cho import proof |

### 4.2 Import boundary (base venv, không extra, không DB/SDK)

Chạy `python -I installed_import_proof.py` từ `<TEMP>/s74-t01-final/empty`:

- `codology 0.1.0` từ `site-packages`; `root __all__ 288`; 47 module runtime import xong resolve **332** tên public (`runtime modules imported 47 public names resolved 332`); `IMPORT_PROOF_OK`, `import_proof_exit=0`.
- `forbidden loaded prefixes []` — không load `codology.host`, `codology.adapters.postgres`, `codology.adapters.databricks`, `codology.evolution`, `codology.artifacts`, `codology.plugins`, `codology.adapter_sdk`.
- `optional SDK loaded []`; `find_spec` cho `psycopg`, `psycopg2`, `databricks`, `databricks.sql`, `argon2`, `pydantic` đều `None`; `sqlite3` stdlib có load nhưng không mở file DB nào (cwd rỗng sau khi chạy).
- **Quan sát cần lưu ý:** `import codology` load `codology.adapters` và `codology.adapters.value_codec` (qua `actions.function_call` → `value_codec`). Đây là module thuần Python, không kéo SDK/DB; nhưng nó làm `tests/test_package.py::test_declarations_import_does_not_pull_runtime_layers` **đỏ sẵn ở base** (xem mục 6).

### 4.3 Journey smoke (wheel cài ngoài checkout)

Chạy trong `<TEMP>/s74-t01-final/app` bằng `<venv>/Scripts/python.exe` (không dùng checkout trên `sys.path`):

| Bước | Lệnh | Kết quả quan sát |
| --- | --- | --- |
| Seed | `python -m examples.replenishment.fixture --db <TEMP>/data/replenishment.sqlite` | `fixture_exit=0` |
| Read/bind + traverse | `... read --db ...` | `read_exit=0`; đọc `product-1` 3/10, `product-2` 12/10 kèm warehouse/supplier; output ghi `products` |
| Decide/Function | `... decide --db ...` | `decide_exit=0`; đề xuất quantity 7/0 |
| Seed reserved + propose | `reserved_fixture`; `propose --db ...` | `reserved_fixture_exit=0`, `propose_exit=0`; 3 proposal theo available stock |
| Preview không ghi | `... preview --db ... --request-key quickstart-order-1` | `preview_exit=0`; `after_preview_orders 0 ledger 0`; `preview: true`, `committed: false`, `status: would_create` |
| Invoke | `... order --db ... --request-key quickstart-order-1` | `order_exit=0`; 1 order + ledger `(..., 'quickstart-order-1', ..., 'COMMITTED', ...)`; order id `7858fa85...` |
| Replay cùng key/intent | lặp `order` cùng key | `replay_exit=0`; in `replay: stored result returned ...`; đếm vẫn 1 order / 1 ledger |
| Readback | `... read-order --db ... --order-id <id>` | `read_order_exit=0`; 1 order đọc lại được |

### 4.4 Composed order, relay, receipt, recovery và unknown

`python composed_relay_smoke.py` (cùng app ngoài checkout, base venv):

- Preview composed: `planned True`; counts trước/sau `{'purchase_orders': 0, 'request_ledger': 0, 'outbox': 0}` — không ghi, không chiếm key.
- Commit composed: `OrderReport(order_id='323ff91d...', product_id='product-1', quantity=7)`; counts `purchase_orders 1 / request_ledger 1 / outbox 1 / effect_delivery 0`; outbox `PENDING`.
- Relay tới receiver process riêng (loopback HTTP, token env): `Delivery(..., status='DELIVERED', replayed=False, recorded=True, detail='lab-receipt-...')`; `effect_delivery` `DELIVERED, attempts 1`; remote store `purchase_orders = 1`; relay pass kế tiếp trả `()`; `reconcile_composed_order` trả `COMMITTED` với cùng order id.
- Quyền effect: `read_effect_status` với `effect.read` trả `[('DELIVERED', 1)]`; không có quyền → `EffectReadDenied` (`denied True`).
- Unknown: DB thứ hai commit composed, trỏ URL tới cổng đóng → `classify_remote` `UNKNOWN | the purchasing receiver could not be reached (ConnectionRefusedError).`; `reconcile_committed_purchases` trả `PENDING_RETRY` với detail `remote unknown; delivery held, not resent: ...`; order/ledger/outbox vẫn 1/1/1, outbox `PENDING_RETRY`, effect_delivery 1 record; `SMOKE_OK`, `composed_relay_exit=0`.

### 4.5 Host authority + dispatch (venv có extra `host`)

`python host_order_smoke.py` với `<venv-host>/Scripts/python.exe`:

- `codology` từ `site-packages`; `AuthorityStore.initialize()` + account/tenant/membership/grants + `SessionRegistry.open(LoginIdentity(...))` + `HostPolicyAuthority`; `place_composed_order_via_host` trả `HostOrderOutcome(status='COMMITTED', request_key='smoke-host-order-1', order_id='0155d3fc...', product_id='product-1', quantity=7, result_visible=True)`; counts `orders 1 ledger 1 outbox 1`; `HOST_SMOKE_OK`, `host_order_exit=0`.
- Trong base venv (không extra), `import codology.host.invoke` / `import codology.host.authority.login` lỗi `ModuleNotFoundError: No module named 'argon2'` (exit 1) — xác nhận `host` extra là điều kiện thật của authority/login/session/policy, không phải core hay `host.dispatch`; `import codology.host.dispatch` trong base venv exit 0.

### 4.6 Kiểm chứng bổ sung ở repo

- `uv run pytest -q tests/test_import_boundaries.py` → **12 passed** in 1.42s, exit 0 (gồm test mới `test_runtime_entry_point_imports_pull_no_backend_sdk_or_host_layer`).
- `uv run pytest tests/test_import_boundaries.py tests/test_package.py -q` → **14 passed, 1 failed** in 2.36s, exit 1; fail là `tests/test_package.py::test_declarations_import_does_not_pull_runtime_layers` (đỏ sẵn ở base; xem mục 6). Riêng `-k declarations_import_does_not_pull_runtime_layers` → `1 failed, 2 deselected`, exit 1.
- `uv run pytest -q tests/test_replenishment_host_order.py tests/test_replenishment_preview_journey.py tests/test_replenishment_purchasing_relay.py tests/test_replenishment_relay_recovery.py` → **27 passed** in 24.82s, exit 0.
- `uv run ruff check tests/test_import_boundaries.py` → `All checks passed!`, exit 0; `uv run ruff format --check tests/test_import_boundaries.py` → `1 file already formatted`, exit 0; `uv run pyright tests/test_import_boundaries.py` → `0 errors, 0 warnings, 0 informations`, exit 0.
- Kịch bản ngoài checkout `bash .tmp/s74-t01/run_smoke.sh` → exit 0; các stage `build_exit`, `base_install_exit`, `host_install_exit`, `import_proof_exit`, `fixture_exit`, `read_exit`, `decide_exit`, `reserved_fixture_exit`, `propose_exit`, `preview_exit`, `order_exit`, `replay_exit`, `read_order_exit`, `composed_relay_exit`, `host_order_exit` đều `0`, marker `IMPORT_PROOF_OK`/`SMOKE_OK`/`HOST_SMOKE_OK` (chi tiết trong `artifacts/sprint-74/workers/S74-T01-A1.md`).

### 4.7 Bảo vệ đọc theo grant/scope trên SQLite (T02)

Chạy trong repo dev env (`uv run`, CPython `3.13.17`, `codology 0.1.0`, extra `host`/`argon2` có sẵn) trên các file SQLite tạo mới trong `tmp_path`; `examples/replenishment/binding.py` preflight/bind cùng declarations Replenishment; `AuthorityStore` trên file authority riêng (`authority.sqlite3`), `SessionRegistry`, `HostPolicyAuthority`. Đây là ca repo-level, không phải smoke wheel cài ngoài checkout (thuộc T01).

- Test mới `tests/test_runtime_sqlite_grant_read.py`: seed fixture chuẩn (`product-1`/`product-2`, `warehouse-1`, `supplier-1` scope `lab`) + dữ liệu out-of-scope do host seed thêm (`warehouse-2`, `supplier-2`, `product-4` scope `other-scope`; `product-3` scope `lab` nhưng link tới `warehouse-2`/`supplier-2`). Ba subject: `grant-reader` (query/read cho Product/Warehouse/Supplier tại scope `lab`), `grantless-reader` (membership, không grant), `other-scope-reader` (cùng grant nhưng chỉ tại scope `other-scope`).
- `uv run pytest -q tests/test_runtime_sqlite_grant_read.py` → **6 passed** in 2.04s, exit 0.
- `uv run pytest -q tests/test_replenishment_host_order.py tests/test_replenishment_host_dispatch.py tests/test_replenishment_head_read.py tests/test_replenishment_read_profile.py tests/test_replenishment_link_set_traversal.py tests/test_replenishment_no_partial_disclosure.py tests/test_replenishment_object_set_query.py tests/test_governed_read_example.py` → **73 passed** in 20.72s, exit 0.
- `uv run ruff check tests/test_runtime_sqlite_grant_read.py` → `All checks passed!`, exit 0; `uv run ruff format --check tests/test_runtime_sqlite_grant_read.py` → `1 file already formatted`, exit 0; `uv run pyright tests/test_runtime_sqlite_grant_read.py` → `0 errors, 0 warnings, 0 informations`, exit 0.

| Ca | Caller setup | Kết quả quan sát | Error kind |
| --- | --- | --- | --- |
| Đọc/traverse đúng grant+scope | session `grant-reader` (đủ grant) | đọc `product-1` (`Sample Widget`, `on_hand 3`, `target_stock 10`); traverse `warehouse-1`/`supplier-1`; page chỉ có `product-1..3`, không có `product-4` | không lỗi (positive control) |
| Thiếu grant | session `grantless-reader` (membership, không permission) | snapshot `permissions == ()`; `query` Product bị từ chối trước `fetch` (`fetches == 0`); không render tên/khoá record | `PolicyRefused` (host, reason `denied`); `ReadDenied` (core) |
| Sai scope | session `other-scope-reader` (grant chỉ ở `other-scope`) | host từ chối target scope `lab`; core query `product-1` với grant `other-scope` trả page rỗng (lọc scope, `fetches == 1`, không dữ liệu); record cùng scope (`product-4`) vẫn đọc được | `PolicyRefused` (host scope request); page rỗng (row-level scope filter) |
| Từ chối vs không tồn tại | đúng grant, key `no-such-product` | page rỗng `rows == ()`, `count is None`; `read_product` → `LookupError`; thiếu grant cho `product-1` và `no-such-product` cùng `ReadDenied` với message giống nhau, khác kiểu `LookupError` | `LookupError` (absent) vs `ReadDenied`/`PolicyRefused` (denial) |
| Metadata không phải authority | declaration `Link` `navigable`, bound link `visibility == navigable`, `LabAuthority` cho phép definition/link/target, mapping proof bind hợp lệ; session không grant | host từ chối Warehouse read; `QueryPolicy` cho phép field + grant thiếu live permission bị từ chối trước fetch; traverse thiếu target permission bị từ chối trước fetch (`fetches == 0`) | `PolicyRefused`; `ReadDenied`; `LinkExecutionRejected` |
| Traverse không rò target ngoài scope | in-scope `product-3` trỏ `warehouse-2`/`supplier-2` (`other-scope`); caller grant `lab`; thêm ca target grant `other-scope` | đọc trực tiếp `product-4`/`warehouse-2` trả rỗng; traverse `warehouse_of`/`supplier_of` bị chặn (1 fetch đã lọc scope, không trả target); `warehouses_of` cả set và `read_inventory_from_wiring` refuse atomic; target grant sai scope bị chặn trước fetch (`fetches == 0`); không giá trị ngoài scope nào xuất hiện | `LinkStateCorruption` (target ngoài scope khi grant đúng scope); `LinkExecutionRejected` (target grant sai scope) |

- **Không sửa `src/`:** không phát hiện grant/scope leak trong các đường đọc đã kiểm; không có thay đổi mã runtime. `host.read.*` không dùng (not-published, mục 3.1). Metadata trap dùng declaration/bound-link/mapping metadata + `QueryPolicy` + `LabAuthority` (published-candidate), không suy quyền từ IR. Lỗi `tests/test_package.py::test_declarations_import_does_not_pull_runtime_layers` sẵn ở base vẫn giữ nguyên, không sửa và không dùng làm bằng chứng cho mục này.

### 4.8 Quyết định/preview không ghi trên SQLite (T03)

Chạy trong repo dev env (`uv run`, CPython `3.13.17`, SQLite `3.50.4`, `codology 0.1.0`) trên file SQLite mới trong `tmp_path`; fixture chuẩn 6 bảng (`warehouses`, `suppliers`, `products`, `purchase_orders`, `request_ledger`, `outbox`) và reserved fixture cho `propose`. Snapshot là dump có thứ tự (`SELECT * ... ORDER BY rowid`) của mọi bảng lấy từ `sqlite_master` qua kết nối `mode=ro` độc lập, kèm schema `sqlite_master`; `request_ledger` là kho request-key/replay (không có bảng replay riêng).

- Test mới `tests/test_runtime_sqlite_preview_no_write.py` (4 test): `decide_database`/`proposals_for_database`, `preview_order`, `preview_composed_order`, đối chứng thiếu quyền, và invoke thật sau preview.
- `uv run pytest -q tests/test_runtime_sqlite_preview_no_write.py` → **4 passed** in 2.06s, exit 0.
- `uv run pytest -q tests/test_replenishment_preview_journey.py` → **6 passed** in 4.05s, exit 0.
- `uv run pytest -q tests/test_replenishment_host_order.py` → **10 passed** in 2.86s, exit 0.
- `uv run ruff check tests/test_runtime_sqlite_preview_no_write.py` → `All checks passed!`, exit 0; `ruff format --check` → `1 file already formatted`, exit 0; `uv run pyright tests/test_runtime_sqlite_preview_no_write.py` → `0 errors, 0 warnings, 0 informations`, exit 0.

| Bước | Trước → sau (row dump toàn bảng) | File/DB | Kết quả |
| --- | --- | --- | --- |
| `decide_database` (fixture chuẩn) | 6 bảng row-identical + schema identical | file sha256 không đổi, `journal_mode=delete`, không sidecar `-wal`/`-shm` | đề xuất `product-1` quantity 7, `product-2` 0 |
| `proposals_for_database` (reserved) | 3 bảng row-identical + schema identical | file sha256 không đổi | proposal quantity 5/10/0 |
| `preview_order` (key `preview-no-write-1`) | 6 bảng row-identical; `request_ledger` 0 dòng cho key; `outbox` rỗng | file sha256 không đổi, không sidecar | `kind=planned`, `would_create`, 1 planned create đúng field |
| `preview_composed_order` (cùng key) | 6 bảng row-identical; không dòng ledger nào cho key; `outbox` rỗng | file sha256 không đổi, không sidecar | `planned`, 1 create + 1 `PlannedEffect` (`replenishment.purchase_order_submission`, payload không có `local_order_key`) |
| Invoke composed thật (cùng key) | chỉ `purchase_orders` +1, `request_ledger` +1, `outbox` +1; các bảng còn lại identical | file đổi sha256 (có commit), không sidecar | `attempt=COMMITTED`, `deduplicated=False`, `execution_id` khớp ledger; order/outbox payload khớp preview |
| Đối chứng thiếu quyền | 6 bảng row-identical sau cả ca cho phép, revoke, thiếu invoke/read grant, sai scope | file sha256 không đổi, không sidecar | `PreviewResult(kind="denied", detail=...)`, không plan/effect, không chiếm key |

- **Hành vi authority của preview (ghi nhận thật):** preview kiểm invoke permission của action + read grant sống khi resolve/plan + plan authority callback. Các ca thiếu quyền trả `PreviewResult(kind="denied")` với detail chung (`the requester lacks the action's invoke permission.`, `no current read grant covers this ref's definition.`, `the ref is outside the current tenant or scope.`, `the plan authority refused this plan.`), không lộ plan/dữ liệu và không ghi; đối chứng host dùng `HostPolicyAuthority`/`AuthorityStore` qua callback `authorize_plan` (thiếu grant `write` field `quantity` → deny), cộng thêm ca core `preview_result` thiếu/sai grant. `host.preview` không thuộc profile (mục 3.1).
- **File-level:** trên môi trường chạy, `decide`/`propose`/`preview`/preview-bị-từ-chối giữ nguyên cả sha256 file lẫn row dump (không riêng WAL/header); `journal_mode=delete`, không sinh `-wal`/`-shm`. Tiêu chí chính là row-identity; thay đổi byte file chỉ xuất hiện ở invoke commit thật.
- **Không sửa `src/`:** không phát hiện đường preview ghi dữ liệu/chiếm key; không có thay đổi runtime. Log: `artifacts/sprint-74/artifacts/S74-T03/`.

### 4.9 Freshness tại biên ghi cho composed flow trên SQLite (T04)

Chạy trong repo dev env (`uv run`, CPython `3.13.17`, SQLite `3.50.4`, `codology 0.1.0`) trên file SQLite mới trong `tmp_path`; fixture chuẩn 6 bảng (`warehouses`, `suppliers`, `products`, `purchase_orders`, `request_ledger`, `outbox`). Mỗi ca: snapshot toàn bảng qua kết nối `mode=ro` độc lập → `preview_composed_order` (key `preview-freshness-1`) lập kế hoạch từ trạng thái đầu → một writer SQL trực tiếp độc lập (`sqlite3.connect(database)`, `PRAGMA foreign_keys = ON`, `commit`) sửa `products` mà **không bump `version`** → `invoke_composed_order` với đúng refs/quantity/reason đã chụp từ preview dưới cùng key. Mỗi ca stale assert `attempt.code == "REJECTED"`, `detail` cụ thể, `execution.status == "REJECTED"`, `execution.committed == ()`, `writes == ()`, toàn bộ row dump sau == trước invoke, và riêng `purchase_orders`/`request_ledger`/`outbox` đều rỗng như trước; control không mutation phải commit đúng +1/+1/+1.

- Test mới `tests/test_runtime_sqlite_preview_freshness.py` (6 test: 3 trường tồn kho, 2 link đích, 1 control).
- `uv run pytest -q tests/test_runtime_sqlite_preview_freshness.py` → **6 passed** in 1.61s, exit 0.
- `uv run pytest -q tests/test_replenishment_preview_journey.py` → **6 passed** in 6.47s, exit 0.
- `uv run pytest -q tests/test_replenishment_host_order.py` → **10 passed** in 3.55s, exit 0.
- `uv run pytest -q tests/test_runtime_sqlite_preview_no_write.py` → **4 passed** in 1.80s, exit 0.
- Bổ sung (freshness guard/preview liên quan): `uv run pytest -q tests/test_replenishment_composed_guard.py` → **13 passed** in 2.03s, exit 0; `uv run pytest -q tests/test_preview_invoke_recheck.py` → **8 passed** in 1.60s, exit 0.
- `uv run ruff check tests/test_runtime_sqlite_preview_freshness.py` → `All checks passed!`, exit 0; `uv run ruff format --check ...` → `1 file already formatted`, exit 0; `uv run pyright tests/test_runtime_sqlite_preview_freshness.py` → `0 errors, 0 warnings, 0 informations`, exit 0.

| Ca | Mutation (direct SQL, không bump version) | Attempt / error kind | Orders/ledger/outbox trước → sau | Ghi chú |
| --- | --- | --- | --- | --- |
| Tồn kho: `on_hand` 3 → 5 | `UPDATE products SET on_hand = 5 WHERE tenant = 'lab' AND id = 'product-1'` | `REJECTED`, detail `proposal_quantity_stale` | 0/0/0 → 0/0/0 | `post == pre` toàn bảng; `_ledger_for_key == ()` |
| Tồn kho: `reserved_stock` 0 → 2 | `UPDATE products SET reserved_stock = 2 ...` | `REJECTED`, detail `proposal_quantity_stale` | 0/0/0 → 0/0/0 | `post == pre` toàn bảng; key chưa bị chiếm |
| Tồn kho: `target_stock` 10 → 12 | `UPDATE products SET target_stock = 12 ...` | `REJECTED`, detail `proposal_quantity_stale` | 0/0/0 → 0/0/0 | `post == pre` toàn bảng; key chưa bị chiếm |
| Link supplier | setup trước preview: `INSERT INTO suppliers ... ('supplier-2', ...)`; sau preview: `UPDATE products SET supplier_id = 'supplier-2' ...` | `REJECTED`, detail `proposal_links_changed` | 0/0/0 → 0/0/0 | Preview vẫn target `supplier-1`; `post == pre` toàn bảng |
| Link warehouse | setup trước preview: `INSERT INTO warehouses ... ('warehouse-2', ...)`; sau preview: `UPDATE products SET warehouse_id = 'warehouse-2' ...` | `REJECTED`, detail `proposal_links_changed` | 0/0/0 → 0/0/0 | Preview vẫn target `warehouse-1`; `post == pre` toàn bảng |
| Control: không đổi dữ liệu | không mutation | `COMMITTED`, detail `None`, `deduplicated=False` | 0/0/0 → 1/1/1 | Order `(product-1, warehouse-1, supplier-1, 7, key, version 1)` khớp preview; ledger `COMMITTED`, outbox `PENDING` |

- **Cơ chế freshness quan sát được (từ code):** mutation không bump `version`, nên `resolve_scoped` (`src/codology/actions/write_scope.py:139`; gọi từ `engine._arguments` dòng 673, `resolve_scoped` ở dòng 707) đọc dòng hiện tại và `row.instance_version == ref.instance_version` vẫn đúng — engine không ném `StalePlan` ở resolve. Freshness được phát hiện bởi **handler recompute tại invoke**: `PlacePurchaseOrderFromProposal.handler` (`examples/replenishment/action.py:189`) nhận `resolved_product` do engine resolve lại từ đĩa, rồi `ctx.require` so link hiện tại với ref đã preview (`proposal_links_changed`, dòng 216–220) và so `quantity` đã preview với `shortage_quantity(on_hand - reserved_stock, target_stock)` hiện tại (`proposal_quantity_stale`, dòng 221–227) **trước** `ctx.call(CREATE_PURCHASE_ORDER...)` (dòng 230). `ctx.require` ném `BusinessRejected`; `engine.invoke` bắt ở dòng 635, `discard_unit(unit)` và trả `REJECTED` — không vào `_commit`/`commit_guarded_writes`, nên không đăng ký child create, guard, ledger hay outbox. Đây là **freshness-by-recheck tại handler** (không phải expected-revision guard hay UoW guard). Lớp guard commit-time vẫn tồn tại trong code: `CreatePurchaseOrder.handler` đăng ký `register_guard` cho product/warehouse/supplier (`action.py:130-132`), engine chuyển qua `freshness_guards` (`engine.py:562`) và SQLite UoW chứng minh bằng `verify_sqlite_guard`/`check_guard` (`guard_check.py:62,133`, `uow.py:120`) trước commit; các ca pre-invoke này không chạm tới lớp đó. Nếu mutation bump `version` thì `resolve_scoped` ném `_Stale` → `StalePlan` (coverage hiện hữu ở `tests/test_replenishment_composed_guard.py`/`tests/test_preview_invoke_recheck.py`).
- **Không sửa `src/`:** 5 ca stale đều bị từ chối trước khi ghi; không phát hiện ghi stale/partial. Log: `artifacts/sprint-74/artifacts/S74-T04/`.

## 5. Non-claims

- Không native engine, không SDK/compiler Rust/TypeScript, không parity PostgreSQL/Databricks, không mở P4/M4–M6.
- Không claim approval/pending/resume trên profile này; không suy từ ví dụ Budget/host.
- Không claim host tool exposure/operator/console/launcher/RPC/durable locator thuộc profile.
- Không claim rollback DB bằng cài lại package cũ; restore/backup là việc host.
- Không claim exactly-once transport, production receiver, hosted service, IAM thật, multi-process/WAL/SLA.
- Không claim mọi hành vi T02–T08 đã đạt; trang này chốt biên và danh mục để kiểm.

## 6. Phát hiện và giới hạn kiểm chứng

- **Phát hiện sẵn ở base (không sửa trong T01):** `tests/test_package.py::test_declarations_import_does_not_pull_runtime_layers` đỏ tại `fdb2ce1687055642e0de03fa731d684d46c3b0f9` vì `import codology` kéo `codology.adapters`/`codology.adapters.value_codec` qua `codology.actions.function_call`. Đây là lệch biên so với test đã niêm phong (`codology.adapters.*` bị coi là runtime layer), không kéo SDK/DB; T01 không sửa `src/` theo phạm vi, báo Main/owner quyết định (sửa import/chuẩn hóa `value_codec` hay cập nhật contract test). Không dùng `test_package` đỏ làm bằng chứng thay cho import proof ở 4.2.
- **`chưa kiểm được` trên profile này:** approval/pending/resume; host tool exposure/operator/console/launcher/RPC; durable locator; set read/typed provider/exact read/link route query/discovery/executor trực tiếp; PostgreSQL/Databricks. Có bằng chứng ở profile/lane khác nhưng không thay thế theo kế hoạch S74.
- **T02 đã kiểm trên profile SQLite (mục 4.7):** grant/scope read protection cho core `query` + Link traversal + host session/`HostPolicyAuthority` (thiếu grant, sai scope, phân biệt từ chối với record không tồn tại, metadata không phải authority, traverse không rò target ngoài scope) trên các file SQLite trong `tmp_path`; không sửa `src/`. **Chờ T03/T05:** live `FunctionReads` read-session (`query`/`resolve`/`traverse` dưới grant/policy động, dependency scope) chưa chạy trong smoke T01 vì Function Replenishment thuần không truyền `reads=`; T01 mới import-resolve 6 tên `function_read` và 12 tên `link_traversal` từ wheel. Các tên contract traversal đã phân loại published-candidate ở §2.2; executor trực tiếp/lifecycle helper/adapter ở §2.8.
- **T03 đã kiểm trên profile SQLite (mục 4.8):** quyết định/proposal và cả hai đường preview (`preview_order`, `preview_composed_order`) để lại row dump mọi bảng (kể cả `request_ledger`/`outbox`) và schema y hệt, không chiếm request key, không tạo outbox intent; invoke thật sau preview cùng key là execution mới (`deduplicated=False`) tạo đúng 1 order/1 ledger/1 outbox và giá trị khớp preview; preview thiếu quyền bị `denied` không ghi; không sửa `src/`.
- **T04 đã kiểm trên profile SQLite (mục 4.9):** composed preview → sửa SQL trực tiếp `products` (on_hand/reserved/target hoặc link supplier/warehouse, không bump version) → invoke cùng inputs/key bị `REJECTED` (`proposal_quantity_stale`/`proposal_links_changed`), `purchase_orders`/`request_ledger`/`outbox` giữ nguyên 0 dòng, không chiếm key; control không đổi commit đúng +1/+1/+1; không sửa `src/`. Ca này được chặn bởi handler recompute trên resolve mới tại invoke (không phải revision/UoW guard).
- **Chờ T08:** áp dụng `preflight_migration`/`apply_migration`/`require_binding_version` trên bản sao có backup và ca không đảo ngược; T01 mới resolve import/symbol.
- **Chờ T05/T06:** fault injection rollback (T05) và replay/revoke (T06); T01 chỉ chạy happy path + unknown remote hold; receiver bị `terminate` trả exit 1 ở smoke (dừng chủ động, không phải lỗi sản phẩm).
- Bằng chứng chi tiết (log, script smoke, digest wheel) nằm trong artifact `artifacts/sprint-74/workers/S74-T01-A1.md` và thư mục `artifacts/sprint-74/artifacts/S74-T01/`; các file `artifacts/` là ignored local evidence, không phải link công bố.
