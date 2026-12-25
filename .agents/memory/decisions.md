## [2026-11-26] Dùng `codology` làm package Python gốc

**Decision:** Package Python gốc của framework là `codology`.
**Alternatives considered:** `oac`, tên xuất hiện trong cấu trúc package đề xuất trước đó.
**Reason:** Người dùng quyết định thống nhất namespace package với tên dự án Codology; Ontology as Code (OaC) tiếp tục là thuật ngữ khái niệm.
**Consequences:** Các package con dự kiến của Sprint 3 nằm dưới `codology`; cấu trúc chi tiết vẫn được quyết định khi thiết kế triển khai.

## [2026-11-28] Pin psycopg 3.3.9 for isolated PostgreSQL conformance

**Decision:** Pin `psycopg[binary]==3.3.9` in the project's `dev` dependency group and use a local, workspace-contained PostgreSQL 16.9 cluster with separate writer, read-only and observer roles for conformance; the driver is not a runtime dependency of the `codology` package.

**Alternatives considered:** `pgserver` bundles PostgreSQL 16.2 in Apache-2.0 wheels but publishes only CPython 3.9–3.12 wheels, while this project requires Python 3.13; the full EnterpriseDB Windows binary archive has a clear PostgreSQL license but is roughly 300 MB; a second SQLite file is explicitly rejected by the sprint as a non-contrast.

**Reason:** Owner authorized preparing an isolated local PostgreSQL server and psycopg 3. The synchronous psycopg API maps onto the existing synchronous read ports without changing declarations or consumers. The chosen Zonky binary bundle (Apache-2.0 packaging, PostgreSQL binaries, Maven artifact `embedded-postgres-binaries-windows-amd64:16.9.0`) is 22 MB, runs entirely under `.tmp/`, and needs no host-wide service or admin rights. psycopg and psycopg-binary are LGPL-3.0-only and an OSV query for both at 3.3.9 returned no advisories; keeping the pin in `dev` means the shipped library stays dependency-free.

**Consequences:** `pyproject.toml` and `uv.lock` carry a pinned dev driver; conformance reads role-separated endpoints only from host environment variables, never from repo files or artifacts. This enables read/resolve evidence and a reusable fixture config for later tasks, but it does not declare a support matrix, a product runtime dependency, write/ledger/outbox conformance or an invoke case.

## [2026-11-28] Thiết kế host OMP cục bộ với authority do sản phẩm quản lý

**Decision:** Owner duyệt thiết kế và lập kế hoạch cho host OMP cục bộ với xác thực nghiệp vụ thật, membership và policy bền do tích hợp host của sản phẩm quản lý, để ngỏ kết nối IAM ngoài qua cùng biên và không tự chế crypto mật khẩu/token.

**Alternatives considered:** Dùng một hệ thống xác thực/quyền sẵn có do owner cung cấp thay vì xây nguồn authority local; lựa chọn đó có thể tích hợp sau qua cùng biên.

**Reason:** Không có nguồn danh tính nghiệp vụ/membership được cấp cho OMP; phát triển host local cho phép sản phẩm chạy độc lập thay vì phụ thuộc IdP ngoài, đổi lại phải tự chịu trách nhiệm bảo mật và vận hành. Owner đồng ý với đề xuất thiết kế tại các lượt 13–14 của phiên Main.

**Consequences:** [Thiết kế host](../../docs/official/design/omp-local-host.md) tách authority khỏi OMP và engine; [track tiền đề](../../docs/sprint-plans/sprint-8.md#tien-de-host-omp) đề xuất thứ tự để cấp đầu vào thật. Không chọn library, transport, profile OS hay cho phép triển khai/commit/push; không thay tiêu chí hoặc Full gate S8-T12–T14.

## [2026-11-28] Chốt ma trận grant tối thiểu theo tuple cho hai lát cắt host OMP

**Decision:** Dùng một ma trận grant tối thiểu khóa theo `(operation, definition identity, action, scope)` cho hai lát cắt: Procurement/Finance ghim `examples/procurement_finance/runtime.py` (`procurement.approve_purchase_order@1.1.0` gọi `finance.reserve_budget@1.0.0`) và break-glass ghim `access_control`/`security_audit@1.0.0`; dòng `query` cấp `ReadGrant` riêng cho từng object trong read set, `record` dùng `execution.read` tách khỏi invoke, và `approval` chỉ trên action gốc `access_control.grant_access` với role `security_officer` cho approver riêng. Các dòng grant H10 chỉ chứa identity, không chứa version.
**Alternatives considered:** Cấp quyền theo tên account hoặc một role tổng quát; dùng declaration tier-3 `procurement.approve_purchase_order@2.0.0` với `finance_director`/conditional approval cho break-glass; cho quyền invoke đọc record hoặc ngược lại; dùng wildcard scope; và dùng fixture procurement H11 cho cả break-glass.
**Reason:** H09 kiểm đúng tuple sống tại từng operation và trả `ReadGrant` hẹp; H10 nhận đúng bốn trường đó nên ma trận chép được sang lệnh operator mà không suy diễn. Declaration tier-3 mô tả approval/effect khác và một load set không phục vụ hai version cùng identity, nên trộn sẽ làm sai version pin và role. Tách `record`/`approval` giữ đúng hợp đồng "không dùng quyền invoke thay quyền đọc" và "approval không cấp invoke/record"; fixture H11 chỉ seed `purchase_orders`/`budgets`, không có bảng break-glass.
**Consequences:** Operator phải cấp đúng bộ dòng qua console H10 sau khi owner chốt account/tenant/scope; đến lúc đó kho tích hợp vẫn không có grant và H08 vẫn blocked. H13–H16 phải kiểm live từng dòng, gồm read-set grant riêng và role approval, chứ không dựa vào tên account hay grant cũ. Thêm role/permission ngoài ma trận là mở rộng quyền cần quyết định riêng. H12 chỉ bàn giao ma trận; không provision, không đọc kho live, không claim callback/T12/T13.
## [2026-11-29] Keep logical identity flexible and metadata-owned

**Decision:** Keep identity as an explicit non-empty logical string without syntax or module-prefix validation; determine namespace/owner from metadata and resolve exact `(identity, version)` only, with no `latest` fallback. Owner selected this via the S9-T01 form; Main relayed the decision, and no stable session URI is available.
**Alternatives considered:** Enforce `<domain>.<snake_name>` and require the identity prefix to match its module owner; infer ownership from the identity prefix; implicitly resolve `latest` rather than require an exact version.
**Reason:** Compatibility was presented as the tradeoff for flexible identity strings. No further motivation was provided, so none is inferred.
**Consequences:** T02 accepts any non-empty identity string, validates ownership/export through metadata, preserves exact version resolution and no fallback, and tests independence from class/file/table/column names. SemVer validation, multi-version serving, aliases, and other D1–D7 choices remain pending.

## [2026-11-29] Fail-closed logical read schema with per-request field authority

**Decision:** Use a pinned logical schema (`LogicalSchema`/`FieldSpec`) for read projection and handlers: `required`/`nullable`/value validator are enforced, a declared default is never applied when read data is missing, an unselected field is absent, `NULL` is a valid `None` only on a nullable field, and a forbidden requested field refuses the whole request. The host supplies current field authority for each request/page/resolve and it is not cached; field policy also covers filter and sort fields. Descriptive metadata (description, unit, sensitivity) never grants access or enforces a value.

**Alternatives considered:** Silently dropping a denied field from the projection; returning `None` for a denied or missing required field; filling missing data from a declared default; granting fields from declaration `exports`/`reads`; choosing a supported type set inside the schema; reusing one authority across requests.

**Reason:** Owner selected these semantics directly for S9-T03 through Main; no stable session URI is available and no further rationale was provided, so none is inferred. The existing read boundary already fails closed on unauthorized rows and cursors, so masking or dropping a denied field in a projection would create a second, weaker read path.

**Consequences:** `project`/`checked_fields` refuse before exposing any value, and `describe_projection`/`visible_fields` disclose only currently permitted, selected fields. The schema leaves value types to caller-supplied validators, so no type set, codec, FX, write policy or host integration is claimed; full field policy at the query gate and live host authority stay in later tasks.

## [2026-11-29] Bind the typed codec explicitly instead of inferring value types

**Decision:** Use an internal, revision-1 codec bound by the trusted host to exact definition versions, exact Python types (`str`, `int`, `bool`, `None` on nullable), physical columns and a storage profile; apply it at a configured provider's read and guarded-write boundary (`codology.value_codec`), reusing the same `FieldSpec` validator before encode and after decode. No public wire value, no new value class, no type inference from annotations, names, SQL types or row data, and no unit conversion or FX.

**Alternatives considered:** A fixture-only FIELD mapping that checks stored `str`/`int` values (S8 evidence, no typed decode); inferring types from declaration annotations or column storage (would guess and silently coerce); a general tagged/versioned value registry with public wire values (broader compatibility decision, deferred); narrowing T04 to `str`/`int` only (would drop the approved boolean requirement).

**Reason:** Main chose the routine internal design under the sprint plan's D1 anchor (`docs/sprint-plans/sprint-9.md#d1-value-codec`), which is a technical decision by the orchestrator, not owner approval of a support matrix or public API. The existing read and write contracts already fail closed on unauthorized rows and denied fields; a codec that guesses or coerces would create a second, weaker boundary. SQLite remains the product path with scaled/epoch `i64` storage for the tasks that follow; PostgreSQL `boolean` is a pinned profile, not a claimed integration.

**Consequences:** T04 can prove typed round-trips and fail-closed refusals without changing the legacy adapter, `QueryRow.values`, ref/ledger paths or later matrix tasks. T04A (Decimal/MinorMoney) and T04B (date/instant/duration) must extend this same binding with their own pinned scale/unit/epoch parameters; changing representation or revision needs migration and consumer checks. Unsupported types (`bytes`, `float`, JSON/composite), FX and wire values stay out of scope until separately decided.

## [2026-11-29] Extend the shared typed codec with exact decimals and money

**Decision:** Keep codec revision 1 and extend the same host-pinned boundary with `Decimal` (scale `0..18`, unit `unitless` or `percent_point`, coefficient `i64`) and `MinorMoney` (three upper-case ASCII currency letters, exponent `0..18`, one currency/exponent pair per active resource snapshot). Decode always rebuilds the pinned scale without Decimal context; extra input trailing zeros and signed zero normalize by numeric value. The shipped example declares and binds these fields, and its consumer exposes them, so the codec is a public integration rather than a test-only helper.

**Alternatives considered:** A separate test-only codec; native PostgreSQL `NUMERIC`/money types; a ratio representation for percentages; deriving currency exponent from the `MinorMoney` helper or row data; accepting FX or converting units at the boundary; bumping the codec revision for an additive type extension.

**Reason:** Main chose the routine internal design under the sprint plan's D1 anchor (`docs/sprint-plans/sprint-9.md#d1-value-codec`), consistent with the earlier decision to avoid inference and coercion. Scaled `i64` keeps ordering and fail-closed bounds common to both backends; adding types does not change any existing representation, so prior bindings and revision stay valid.

**Consequences:** Binding now requires an exact spec per decimal/money field and refuses conflicting currency exponents across the active codec set. Dates, instants and durations remain for a later task with their own epoch pins; no support matrix, wire value, FX or PostgreSQL driver claim is made.

## [2026-11-29] Extend the shared typed codec with epoch-based temporal values

**Decision:** Keep codec revision 1 and extend the same host-pinned boundary with `date` (Gregorian calendar days from `1970-01-01`), aware `datetime` (UTC microseconds from the epoch, accepting `datetime.timezone` UTC/fixed offsets and normalizing output to UTC) and `timedelta` (signed elapsed `i64` microseconds). The shipped Procurement declaration and host wiring bind `created_at`, `effective_on` and `settlement_window`; the consumer exposes `typed_temporal()`. Conversions use integer calendar/epoch arithmetic without float timestamps, local time, DST, named zones or unit coercion, and decode validates bounds before producing a value.

**Alternatives considered:** Native SQL temporal columns or driver-provided timestamps; `timestamp()` floats or text dates; storing the caller's offset or local wall clock; accepting `zoneinfo`/named zones; publishing temporal pushdown predicates at the query gate; a codec revision bump for an additive type extension.

**Reason:** Main chose the routine internal design under the sprint plan's D1 anchor (`docs/sprint-plans/sprint-9.md#d1-value-codec`), consistent with the earlier decisions to avoid inference and coercion. A common signed `i64` representation keeps ordering and fail-closed bounds across the pinned profiles; changing only the logical type set does not invalidate existing bindings.

**Consequences:** Reads, projections and guarded writes now preserve exact temporal types through the shared codec, with both renamed FIELD maps and an independent SQLite observer. Query-gate operand contracts and aggregates remain with T08/T09; no support matrix, wire value, PostgreSQL driver claim or implicit migration of legacy integer columns is made.

## [2026-11-29] Materialize typed objects at the authorized read boundary

**Decision:** Add a core runtime surface (`codology.typed_object`) that builds sealed, immutable `TypedObject` handles from authorized rows, typed projections and engine-resolved objects. It composes the pinned `LogicalSchema` and `ValueCodec` bindings, binds every key to `(definition, tenant, key)` identity, keeps `instance_version` as state revision distinct from definition version, and refuses the whole batch on a missing, unissued or duplicate logical key before any typed object is issued. Values are decoded eagerly; no provider call, refresh, default fill or hidden-field surface exists on an issued object. The conformance FIELD map stays a fixture utility, not a runtime claim.

**Alternatives considered:** Returning raw `QueryRow.values` or `ResolvedObject.values` as the typed surface; building generated per-type classes with descriptors; adding an object cache or cross-request snapshot; letting a ref act as its own grant; putting materialization only in the conformance fixture.

**Reason:** Main chose the routine internal design under the sprint plan's D1 anchor and the existing S7 Object-model boundary. The current read path already fails closed on unauthorized rows and denied fields; a typed object that guessed types, filled defaults, refreshed lazily or leaked physical names would create a second, weaker boundary. Reusing the schema gate and codec bindings keeps the same semantic types on the read and handler paths without changing existing safety behavior.

**Consequences:** Consumers get one typed handle shape from provider reads, projections and handlers; hosts must supply explicit key issuance and current field authority. No wire value, support matrix, PostgreSQL driver claim, sandbox claim or cross-request snapshot is implied. Link traversal, query policy gates and Function invocation remain with later tasks.

## [2026-11-29] Bind typed-object key proofs to the provider's exact storage

**Decision:** A `KeyUniquenessProof` identifies one exact SQLite file by device and inode after alias resolution, plus the physical table, tenant column and key column the provider declares for the definition. `query_objects()` requires the provider to declare that binding and refuses the read before any provider work when the file identity, mapping or current DDL does not match; a mere path supplied by a consumer is never treated as identity. Hosts build `ObjectReadGate` with `typed_read_gate(provider)` so the proof comes from the storage the provider actually opens. Aliases and hard links of the same file match; copies, replacement at the same path, a different mapping and providers that cannot prove identity fail closed. Per-materialization DDL digest revalidation, partial-index refusal, host key/field authority, live-grant resolve and all typed object criteria stay unchanged.

**Alternatives considered:** Treating a proof's path as the provider's database; relying on a read-time duplicate scan to make the proof's uniqueness and write-time guarantee true; comparing only canonical path strings (rejects valid aliases); accepting host-supplied mapping strings without deriving them from the provider; a global registry keyed by database path.

**Reason:** Main withheld acceptance of the earlier review because a proof for one database could certify a different provider database, including one with identical DDL and no duplicates yet. The owner authorized one bounded follow-up cycle with unchanged criteria; this closes that gap without lowering the existing fail-closed contract or expanding into other backends.

**Consequences:** Proof A can no longer certify provider B, and a mismapped or unidentifiable provider is refused even when no duplicate row exists. Two-database acceptance/security fixtures cover the constrained/unconstrained pair, identical DDL in separate files, wrong mapping, same-database reopen and aliases, and file replacement; focused and impacted-caller checks plus lint and type checks accompany the candidate. No PostgreSQL, wire, live host policy or cross-request snapshot claim is added.

## [2026-11-29] Keep the ref surface in-process and bind issuance to row identity

**Decision:** The consumer ref surface stays `row.as_ref() -> VersionedRef` passed to `resolve`/`invoke`. An issued ref carries an in-process fingerprint of its exact `DefinitionKey`, key, state revision and issuance tenant/scopes; a caller-built or retargeted ref loses issuance and fails closed. Resolve reads only the issuing row's tenant and scope even when the live grant is broader, and a field-mapped provider refuses non-issued or version-drifted refs before opening a read. Action optimistic guards and the action ledger are unchanged.

**Alternatives considered:** A serialized wire ref with a stable format; treating `issue()` as a consumer capability; letting a broader grant capture any same-key row in any granted scope; trusting the seal's type alone; changing Action guards to accommodate ref resolution.

**Reason:** D1 left the ref surface open and D2 requires authority to be rechecked live. A broader-scope lookup could capture a same-key row from another scope, and an unbound seal could be retargeted inside the process. Rechecking issuance and authority at resolve/invoke closes both without expanding the public surface or claiming a trust boundary the runtime does not provide.

**Consequences:** Focused SQLite evidence covers renamed columns, identical keys across tenant and type, forged/tampered/unmapped/revoked refs and staleness at read and write, with an independent observer. No wire ref, cross-request snapshot, sandbox or PostgreSQL claim is added; link traversal and Function invocation remain with later tasks.

## [2026-11-29] Snapshot policy theo request cho mọi operation đọc của query

**Decision:** Host chụp authority hiện hành thành `QueryPolicy` cho từng request và truyền vào `query()`. Policy kiểm projection, predicate, order, count và cursor trước khi gọi provider; field không nằm trong allow-list projection bị loại khỏi `QueryRow.values`, revision của policy nằm trong scope cursor, và mọi deny dùng một thông điệp tĩnh. `query_projection()` dùng cùng cửa này với `FieldAuthority` đã có; `aggregate` chỉ là tên operation dự phòng, không có entry point công khai trong lát cắt này.

**Alternatives considered:** Để `query()` nguyên vẹn và chỉ lọc trong `ReadProjection`; mở rộng `ReadGrant` với field allow-list; mỗi provider tự quyết định cột được đọc; hoặc thêm ngay API sum/avg/min/max.

**Reason:** Main chọn thiết kế nội bộ có biên duy nhất tại cửa query public, theo D2/D3 và các quyết định T03/T06 đã ghi: quyền hết hạn phải được kiểm lại mỗi request, và page/count/cursor chỉ được tính từ tập đã authorize. Đưa policy vào grant hoặc provider tạo đường đọc thứ hai có policy yếu hơn; mở aggregate khi chưa có unit/contract đã chọn là vượt phạm vi.

**Consequences:** SQLite file-backed và authority trong process có bằng chứng canary allowed/denied, revoke và authority unavailable fail closed. Adapter vẫn SELECT cột đã map nên đây không phải suppress cột ở SQL; không có live host policy, cross-request snapshot, wire hay PostgreSQL claim. Hành vi legacy `query()` không truyền policy giữ nguyên; consumer được quản trị dùng `query(policy=...)` hoặc `query_projection()`.

## [2026-11-29] Tập query có kiểu, null order và keyset gắn binding

**Decision:** Public `query()` tiếp nhận operand `bool`, `Decimal`, `date`, `datetime` và `timedelta` khi provider có codec pin đúng definition; codec mã hóa trước khi adapter pushdown, còn engine từ chối toán tử/kiểu không có bằng chứng trước mọi lần đọc. `bool` chỉ dùng equality/inequality; `NULL` chỉ equality trên field nullable. Adapter dùng `NULLS LAST` cho cả hai hướng, tie-break bằng canonical key và mở rộng position keyset để đi qua nhóm `NULL`. Cursor scope băm thêm fingerprint codec/field-map, cạnh revision policy, predicate và order. Count luôn lấy từ cùng `WHERE` đã authorize; giữa các request dùng live keyset, không hứa snapshot hay "không trùng/không sót".

**Alternatives considered:** Thêm class `ObjectSet` first-class; hậu lọc trong Python khi provider không pushdown; để `NULL` rơi vào SQL `= NULL` hoặc lỡ sqlite mặc định; bỏ fingerprint binding vì identity/version là đủ; giữ cursor hiện tại làm snapshot ID; mở sum/avg/group-by trong cùng lát cắt.

**Reason:** Main chọn chi tiết kỹ thuật trong D1/D3 với profile đã chốt: codec và mapping là nguồn chân lý cho operand/order vật lý, còn policy và tập đã authorize phải bao phủ page lẫn count. Thêm API hoặc nhánh fallback tạo đường đọc yếu hơn và không có bằng chứng biên; dùng `NULLS LAST` với keyset có nhánh `NULL` giữ thứ tự xác định mà không cần snapshot xuyên request.

**Consequences:** Có bằng chứng SQLite file-backed, field map đổi tên, observer độc lập và các caller `query_projection()`/`ObjectMaterializer` với cùng predicate có kiểu. Không có API `ObjectSet` builder, aggregate mới, federation, bounded snapshot, PostgreSQL support claim hay public wire format; thiếu codec/operator/type vẫn fail closed và state không đổi.

## [2026-11-29] Open count as the selected aggregate at the public read gate

**Decision:** `aggregate(operation="count")` is the public aggregate entry point. It reuses the governed `query()` path with `count_requested=True`, so the count is produced by the provider from the filtered authorized set over the whole logical set, never from the returned page or a raw read. The result is checked to be an exact `int`; policy checks both predicate input fields and the `count` result operation before any provider work. Every other operation name is refused with one static `UnsupportedSecureQuery` before provider work.

**Alternatives considered:** Opening `sum`/`avg`/`min`/`max`/group-by with a pinned unit; adding a first-class `ObjectSet` or a separate provider `aggregate()` port; deriving an aggregate from a returned page; gating the result on the reserved `"aggregate"` operation instead of the existing `"count"` operation.

**Reason:** The T01 D3 packet selected filtered count as the only mandatory aggregate for this profile and deferred sum/avg/min/max/group-by/federation until a use case and a pinned unit contract exist. D1 keeps the door open for a later sum only with exact type/unit/range and overflow refusal, never a float fallback. Reusing the existing governed query path avoids a second weaker read boundary and keeps every new aggregate under the same live policy.

**Consequences:** Focused SQLite evidence covers whole-set count, empty and NULL sets, exact int type, canary isolation, input/result policy denial and safe refusal of unsupported operations, with a caller regression through `query_projection()`. No support matrix, PostgreSQL, unit conversion, sum/avg/min/max, group-by, federation, cross-request snapshot or public error-code version is claimed; `T17-D4` remains deferred.

## [2026-11-29] Require explicit Link optionality at binding

**Decision:** Four-field `Link[target, cardinality, traversal, optionality]` declarations bind only when `optional` or `required` agrees with enforced source-FK nullability; legacy three-field declarations remain static-loadable with no bindable optionality.

**Alternatives considered:** Infer optionality from SQL nullability, default existing `Link`s to optional, or reject legacy declarations at import.

**Reason:** Authors own semantic requiredness while hosts own DDL; inferring from storage or defaulting old declarations would hide contract drift, but rejecting all old declarations at import would break static models unrelated to a backend. Failing closed only at binding preserves construction compatibility without claiming unsupported edges.

**Consequences:** The versioned graph records only explicit directed declarations and mappings; SQLite conformance preflight proves nullable/`NOT NULL`, composite tenant keys, FK targets and uniqueness before treating a mapping as supported. No authority, traversal capability, FK discovery or inverse synthesis is added.

## [2026-11-29] Plan only explicit, bounded, acyclic Link routes

**Decision:** `plan_link_route()` accepts a caller-selected ordered sequence of exact `BoundLink` edges, rejects repeated definitions/edges and routes above a mandatory caller-supplied hop limit, and returns one immutable `LinkRoutePlan` only after request-scoped authority permits every node/edge and a metadata-only gate permits the complete route.

**Alternatives considered:** Resolving bare names across the graph or discovering/ranking a path; allowing cycles/repeated definitions; choosing an implicit depth default; reusing query field policy without a separate edge check; adding a provider `Capability` value or conformance record before T15-D1 is decided.

**Reason:** D4 requires the caller to select the business route and leaves route search out of this contract. Exact `DefinitionKey` continuity prevents an edge at one version from silently connecting to another. Cyclic/repeated route semantics and numeric profile bounds are not chosen; rejecting repeats and requiring the caller's hop cap keeps planning finite without inventing defaults. T15-D1 remains open, so a route-level capability gate is checked without claiming any provider declares or proves traversal support. Query field policy alone does not express a distinct edge grant.

**Consequences:** A one-hop route and a longer explicit sequence use the same plan type and preserve the graph's required/optional edge metadata. Executors must enforce the saved hop bound, reauthorize under current request policy, and recheck capability/conformance before provider work. Expansion, row, time and cancellation enforcement, traversal, discovery and automatic inverse remain outside this plan.

## [2026-11-29] Execute one governed edge against a proven file-backed mapping

**Decision:** `execute_link_edge()` consumes a one-hop `LinkRoutePlan` plus a sealed mapping proof bound to the provider's exact SQLite file and DDL; it rechecks source, edge and target authority, the route capability gate and both endpoint grants before reading, then issues only authorized target rows through the existing query gate. A null optional reference is absence; dangling, duplicate-to-one and missing-required states are corruption with static messages that carry no target data. Result rows keep their issuance so a later route executor can chain them.

**Alternatives considered:** Executing a raw `BoundLink` without a plan or mapping proof; trusting the preflight once for all later reads; taking the first target row or an empty page on a violation; deriving the target grant or a wider scope from the source; adding a provider traversal capability or PostgreSQL claim.

**Reason:** The declared mapping and per-hop policy must survive into execution without a second, weaker read path. Reusing the governed query gate keeps target policy, tenant/scope partition and issued refs consistent with the rest of the read surface, while a storage-bound proof prevents a preflight for one file from certifying another. Absence and corruption must be distinguishable for correct consumer behavior without turning a refusal into a target oracle.

**Consequences:** One hop is proven on file-backed SQLite with an independent state observer; multi-hop execution, route discovery and numeric expansion/row/time/cancel bounds stay with later tasks. `SQLiteProvider.fetch` still refuses generic traversal, no provider capability or conformance record is declared, and no PostgreSQL support is claimed.

## [2026-11-29] Execute bounded multi-hop routes with explicit target-side FK mappings

**Decision:** Keep source-FK mappings for `one` and add an explicit `LinkBinding.foreign_key_side="target"` mapping for `many`; execute a selected SQLite route as one policy-bound JOIN statement and return unique target objects keyed by exact definition, tenant and key.

**Alternatives considered:** Keep only source-FK `one` routes (which cannot fan out from one source); add association tables (not needed for the relational case in this scope); loop the one-edge executor at the caller (which loses one-request semantics and a shared read snapshot); or enumerate the full graph and post-filter.

**Reason:** The task requires real fan-out/fan-in, while T10's source-FK mapping structurally yields at most one target per source. An explicit target-side FK is the smallest declared relational mapping that represents `many` without guessing from DDL. One SQLite statement provides the same database snapshot to every hop; deduplication follows D4's proposed target-object set and keeps path information out of the result. Caller-supplied finite limits avoid inventing a profile default.

**Consequences:** SQLite preflight proves the exact FK direction and tenant/key endpoints; route execution supports source-FK `one` and target-FK `many` only. Required minimum cardinality on target-FK `many` is checked for each visible source during read, not claimed as a write invariant. Routes remain explicit, acyclic, bounded and policy-checked; no association table, discovery, generic `query(traverse=...)`, pagination, PostgreSQL capability or cross-request snapshot is implied.


## [2026-11-29] Compose query shape on the bounded authorized route target set

**Decision:** `query_link_route()` applies predicate, order, count and keyset page to the distinct, fully authorized target rows returned by `execute_link_route()`. The bound is the caller's `LinkTraversalLimits`, enforced by the route adapter in one SQLite statement; a pinned target codec validates operands and decodes values, and the destination rows issue typed refs resolved under live grant. The cursor scope binds plan, all grants/policy revisions, mapping fingerprint, codec and query shape.

**Alternatives considered:** Push the target predicate into the route SQL (would bypass per-hop corruption validation and dedup ordering); an unbounded client postfilter over a full graph read (banned); reuse the old source-only cursor scope; or treat edge cardinality or JOIN row count as the result count.

**Reason:** D3 allows bounded pre-authorized evaluation with an explicit, proven bound, while D4 requires per-edge cardinality to stay an RI invariant separate from a deduplicated target set. Evaluating on the already bounded authorized set keeps one read statement, preserves fan-in dedup and hop corruption checks, and avoids inventing a traversal pushdown capability that has not been proven. Count over the whole filtered set precedes keyset paging, so no page or path can change it.

**Consequences:** Filtering and ordering are limited to target fields the live policy lets the caller project; changing route, grant, policy, mapping or query shape invalidates an outstanding cursor; drift or revocation refuses the whole request. This is not a claim of SQL predicate pushdown for traversal, snapshot across requests, discovery, Function invocation, generic provider capability or PostgreSQL support.

## [2026-11-29] Invoke a declared Action from a route-issued destination ref

**Decision:** A typed ref issued by a paged route result is a valid `ObjectRef` parameter for a declared Action invoked through the real `engine.invoke()` entry point. The engine resolves it again under the current grant, the handler reads the typed object, and a guarded no-op mutation records one version bump under the ref's expected version. Revoked scope, cross-tenant grant, missing invoke permission or a retargeted ref yields a DENIED attempt before any mutation.

**Alternatives considered:** Treating `provider.resolve()` alone as the resolve/invoke evidence; deferring Action invocation to the Function task T16; fabricating a ref or injecting a principal to make the handler run; skipping the guarded mutation so the bound Action cannot be bound at all.

**Reason:** The criterion names `query → row → ref → resolve/invoke` at the read boundary, so the consumer path must reach the real Action entry point with a ref issued by the route page. Re-resolution under live authority keeps the ref free of grant power; DENIED before mutation and an independent state observer demonstrate no partial effect. Function invocation remains a separate, later gate and is not claimed here.

**Consequences:** The fixture Action declares a write so `bind_action` produces a session plan and registers exactly one guarded mutation whose value equals the resolved label; a denial leaves source, middle, target, ledger and outbox state byte-identical. No SQL, discovery, PostgreSQL, generic provider capability or Function invoke claim is added.

## [2026-11-29] Discover a unique authorized Link route within caller bounds

**Decision:** `discover_link_route()` searches exact `DefinitionKey` endpoints over exported, bound, directed `navigable` edges and counts only simple paths permitted by request authority and the complete-route capability gate. It returns the existing `LinkRoutePlan` only for one path; zero and multiple paths use static `NoLinkRoute` and `AmbiguousLinkRoute` errors. Caller-supplied depth, expansion, work, time and cancellation bounds are mandatory; incomplete or unavailable search never claims uniqueness/no-path or executes a candidate.

**Alternatives considered:** Choosing the first or shortest route; exposing/ranking all routes; reading/post-filtering the whole graph or its data; treating budget exhaustion as no-path; reusing execution limits with irrelevant row fields; or adding a provider discovery capability.

**Reason:** D5 requires callers who know only endpoint types to use the ontology while retaining explicit choice when route semantics are ambiguous. T11 and T13–T14 already define the reusable plan and governed consumer boundary, so discovery should produce that plan without introducing a second executor. Filtering hidden/denied paths prevents graph leakage and false ambiguity; separate limits preserve truthful search outcomes.

**Consequences:** Discovery performs no provider data read and exposes no path list; a unique plan still enters the existing executor/query, which reauthorizes every hop and capability. Cycles follow T11 simple-route semantics. No implicit ranking, shortest-path policy, generic graph query, provider capability or cross-backend support is added.

## [2026-11-29] Call an exported pure Function at its pinned snapshot revision

**Decision:** `call_function()` is a distinct read-only entry point: `bind_function()` resolves one exact `DefinitionKey` in the published `Snapshot`, requires an exported `Function` entry with an explicit invoke `permission`, and walks every dependency to an exported definition at its pinned version. The call checks that permission from the caller's current `Principal` before validating inputs or running the handler, validates scalar and Value arguments/results with the host's pinned D1 `FieldCodec`s and issued refs with the exact declared `ObjectRef` target and tenant, and returns value-free provenance. Snapshot entries now publish `exported` alongside identity/version/owner/kind; `Function` declares its own `permission`, separate from object read grants.

**Alternatives considered:** Reusing `engine.invoke()` with a `BoundAction` and a ledger/request key; inferring invoke permission from `reads` or from an issued ref; letting the caller supply a handler result or raw provider; accepting latest-version fallback or private dependency targets; exposing codec/validator/handler exception text in errors.

**Reason:** A pure Function is a read boundary, not a write workflow: it must not gain Action commit, replay, approval, effect or outbox behavior. The snapshot is the only detached source of published export/version/dependency facts, and D1's pinned codecs are the only value contract already proven at the typed read boundary. Checking permission before any handler or value work keeps denials free of value or existence signals; redacting causes and provenance keeps that guarantee at the result edge.

**Consequences:** Governance fields (`calls`, nested reads) that this pure gate cannot honor refuse before execution; governed-read resolution, live field/edge policy, cancellation/session cleanup and other backends remain separate work. A handler is trusted Python, not a sandbox: the narrow `FunctionContext` removes framework write, Action and provider surfaces but cannot constrain code the host chooses to load. No Action ledger, persistence, generic provider capability, wire ref or cross-request snapshot is implied.
## [2026-11-29] Give Function calls a dependency-scoped governed read context

**Decision:** `call_function()` accepts an optional host-pinned `FunctionReads` binding; the gate opens one `FunctionReadSession` before the handler and closes it on success, handler error and cancellation. `FunctionContext` exposes only `query()`, `resolve(ref)` and `traverse(source, links, target_type)` for exact `DefinitionKey`s in the Function's declared dependency set. Grants and query policies are fetched from a host-supplied `FunctionReadAuthority` on every operation, traversal reuses the public link planner/executor with per-node grants and per-edge authority, and resolved rows are filtered to the live projection policy. Missing authority, missing grant, cross-tenant grant, undeclared dependency, stale or non-issued ref and unsupported route stop the handler with one static error. No provider, connection, write, Action, approval, effect or ledger surface reaches the handler.

**Alternatives considered:** Keep the pure-only context and require Function authors to receive pre-resolved data; expose a raw provider or grants mapping to the handler; snapshot grants once for the whole call; accept caller-selected traversal limits; build a separate Function-only query/route implementation; treat the context as a Python sandbox.

**Reason:** D6 asks for a narrow read context that uses the same governed query/ref/traversal semantics without promoting Action or write behavior. Reusing the public gates keeps tenant/scope, field policy, cursor binding and edge authorization identical to consumer reads. Asking authority per operation makes revocation between reads observable, and closing a gate-owned session in a `finally` path covers handler exceptions and cancellation. Host-owned traversal limits prevent a handler from raising its own execution bounds.

**Consequences:** Function authors must declare every object they read in `reads`; undeclared targets are refused before authority or provider work. Session lifecycle is observable, and independent database observation shows read-only behavior. This does not claim a Python sandbox, isolation from malicious handler code, live host-policy wiring for every gate (T18), PostgreSQL evidence or cross-request authority caching.

## [2026-11-30] Bind live host authority to governed read, Link and Function gates

**Decision:** A host request-scoped `HostGrantSnapshot` read through the verified session registry is the only source for S9 field, edge, target, entity-ref and Function authority. `HostReadAuthority` declares exact definitions, operation/field tuples, directed edge tuples and Function call tuples; `HostReadSnapshot` builds one `Principal`, per-node `ReadGrant` and field `QueryPolicy` for a Link page, while `HostFunctionReadAuthority` reads a new snapshot for each Function read operation. Host-owned Link and Function toolsets accept only registered identities, opaque session-bound handles/cursors and declared arguments; they never accept a principal, tenant, scope, definition version or grant from the caller.

**Alternatives considered:** Reusing a static fixture authority or an in-process `Principal` in acceptance evidence; caching one grant set for a whole Function call; deriving target/field/edge authority from source grants, exports, refs or cursors; exposing raw refs and cursors instead of session-bound handles; registering new OMP tools without a separate callback grant.

**Reason:** The host session and authority store already provide live revocation, tenant membership and a verified subject. Re-reading that source per page and per Function operation is the only way to make revocation observable at the acceptance boundary without inventing an identity. Separate tuples for operation, field, edge and Function keep one grant from implying another, and opaque handles/cursors keep refs from acting as grants.

**Consequences:** Host integration uses the existing session-bound dispatch entry point; no new OMP tool registration or real OMP callback is claimed. Source, intermediate, target, field, edge, Function and cursor revocation, spoofed identity keys, wrong tenant and authority-source failure are refused with one uniform message and no rows, counts, handles, call ids or backend detail. This is not a Python sandbox, OS isolation, PostgreSQL evidence or a support-matrix commitment.

## [2026-11-30] One public consumer surface for governed reads across domains

**Decision:** The published example puts domains behind a `DomainSpec` of exact definition keys, links and projections. One `GovernedReadConsumer` calls only the already-registered host tool surfaces: explicit `links=` or source/target `target=` reads, opaque handle resolve, pinned Function call and a public `inspect()` of allowlisted tools and hard limits. Ambiguous discovery and no-path both surface as the same redacted refusal; the consumer asks the caller for an explicit Link chain on the former and stops safely on the latter. The physical binding may rename tables and relationship columns and reseed business values without touching declarations, authority declarations or consumer code.

**Alternatives considered:** A second transport or wire protocol for the example; giving the consumer SQL, provider objects or grant records; special-casing a PO/Budget domain in the consumer; exposing route counts, path lists or refusal reasons to let the consumer pick a route; requiring declaration changes for a physical remap.

**Reason:** Author, host and consumer must share one semantics so the profile is usable beyond the original business example. A uniform refusal preserves the D2 redaction contract while still allowing a caller-driven retry with an explicit route. Domain-agnostic descriptors and host-owned mapping prove the API is not tied to one domain or one set of columns.

**Consequences:** The example is SQLite file-backed with a proven mapping; it adds no OMP tool, callback, sandbox claim, cross-request snapshot, generic FK/inverse discovery or write/Action behavior. Detailed developer-doc relocation from `README.md` to `docs/dev/` remains a separate later task.

## [2026-11-30] One public consumer surface for governed reads across domains

**Decision:** The published example puts domains behind a `DomainSpec` of exact definition keys, links and projections. One `GovernedReadConsumer` calls only the already-registered host tool surfaces: explicit `links=` or source/target `target=` reads, opaque handle resolve, pinned Function call and a public `inspect()` of allowlisted tools and hard limits. Ambiguous discovery and no-path both surface as the same redacted refusal; the consumer asks the caller for an explicit Link chain on the former and stops safely on the latter. The physical binding may rename tables and relationship columns and reseed business values without touching declarations, authority declarations or consumer code.

**Alternatives considered:** A second transport or wire protocol for the example; giving the consumer SQL, provider objects or grant records; special-casing a PO/Budget domain in the consumer; exposing route counts, path lists or refusal reasons to let the consumer pick a route; requiring declaration changes for a physical remap.

**Reason:** Author, host and consumer must share one semantics so the profile is usable beyond the original business example. A uniform refusal preserves the D2 redaction contract while still allowing a caller-driven retry with an explicit route. Domain-agnostic descriptors and host-owned mapping prove the API is not tied to one domain or one set of columns.

**Consequences:** The example is SQLite file-backed with a proven mapping; it adds no OMP tool, callback, sandbox claim, cross-request snapshot, generic FK/inverse discovery or write/Action behavior. Detailed developer-doc relocation from `README.md` to `docs/dev/` remains a separate later task.

## [2026-11-30] Keep author validation as an experimental embedded Python API separate from host preflight

**Decision:** Author validation is exposed only as in-process Python calls, `validate_modules()` and an opt-in `preflight_binding()`, with phase-tagged diagnostics; static success carries no deploy-readiness, wire-contract or long-term stability commitment.

**Alternatives considered:** A CLI/JSON wire contract with a published versioned error schema; one combined call that silently opens the host backend; treating static validation as deploy readiness or product support; inferring mapping, tenant rules and capability from DDL or foreign keys.

**Reason:** The selected D1 profile uses embedded Python with SQLite and host-owned integration; there is no owner-approved public facade, transport, error-schema versioning or deprecation policy yet. Authors need diagnostics that stop at the phase which found the mistake, while mapping and capability facts belong to the host and can only be checked against the exact backend scope the host supplies.

**Consequences:** Author surfaces stay inside Python in-process use and can change until a stable contract is approved; preflight is explicit and backend-scoped, so a green static check never implies deployability, authority, compatibility or a PostgreSQL product adapter. A later CLI, wire or stable-error decision needs a fresh owner choice rather than a reinterpretation of this API.

## [2026-11-30] Build wheel, sdist and a separate ontology artifact with external provenance

**Decision:** The distribution unit is a Python wheel and source distribution, plus a separately versioned ontology/handler archive; each is identified by its own version, byte digest, file list and dependency closure, held in provenance outside the payload. A workspace-local immutable test channel is the intended test distribution path, and the trusted digest is sourced separately from the payload.

**Alternatives considered:** The D2 decision table listed package, ontology and adapter as candidate distribution units, a public package index versus a workspace-local immutable channel, and a digest carried with the payload versus one sourced separately from it. License/ownership and product signing were not decided.

**Reason:** This is the owner's selection for the artifact track, conveyed through Main for this assignment; no further rationale was supplied and none is inferred here. The source decision table explicitly does not treat a digest travelling with its payload as authentication, which is why the digest and closure are held outside the artifact.

**Consequences:** Artifact builds record version, digests, files and dependency closure for each unit; a wheel rebuilt from an sdist must be checked before use, and missing source, missing or mismatched dependencies, and version or digest mismatches stop an artifact. Publishing to a public index, Git push, release, license choice and product signing remain outside this decision and require separate owner authority.

## [2026-11-30] Route pinned revisions to isolated environments with a new-request-only default

**Decision:** Serve B1 and B2 from separate processes or environments with exact pin routing; change the default only for new requests and never resolve or resume by `latest`. No zero-downtime promise and no two wheels of one module loaded in one process are claimed.

**Alternatives considered:** Loading both revisions in one process or one load set; using the newer default to resolve an older pending execution; promising an in-place switchover with no interruption.

**Reason:** The owner approved this for the version-lifetime decision. It matches the existing boundary that one identity has one version per load set and that two wheels of the same module cannot coexist in one environment; using a moving reference for an old pin would silently change the logic and revision a pending execution is allowed to run.

**Consequences:** A host selects the serving environment from the stored pin, and resolution verifies bytes before that environment's handler runs. The default only affects newly created requests; pending and replayed executions keep their exact revision. Multi-version in one process, zero-downtime rollout and cross-revision auto-retargeting stay unclaimed.

## [2026-11-30] Keep host-owned data migration and make rollback default-only

**Decision:** The host owns DDL and data; migration follows expand, backfill, verify and contract. A default rollback never silently downgrades schema, erases history or rewrites committed work; when reversal is unsafe, stop or use a forward fix and restore rather than an automatic reverse migration.

**Alternatives considered:** A framework-managed reverse migration that drops schema or deletes new writes; treating a rollback as permission to re-run or overwrite committed records; coercing incompatible values or remapping keys to force a downgrade.

**Reason:** The owner approved this for migration and rollback ownership. Data and infrastructure belong to the host, and an older revision may not be able to read rows or a codec written after it; silently reversing history would make pending pins and audit records meaningless.

**Consequences:** Resolution checks only the host-declared mapping, schema and codec versions and fails closed on mismatch; it never performs DDL, data migration or rollback. Rollback changes serving default and routing, not stored pins, ledger, approval or outbox history. Unsafe reversal needs a stop or an owner-approved forward fix, with actual migration work left to later tasks.

## [2026-11-30] Bind PostgreSQL capability selection to an explicit host entry point

**Decision:** The candidate PostgreSQL product adapter accepts one explicit host declaration of connection, schema, mapping version, roles, selected capabilities and preflight prerequisites. It imports psycopg lazily, never reads environment or test configuration, never seeds or provisions, exposes no observer, and derives a secret-free catalog proof that later physical sessions must match. Session identity includes the backend PID so a plan cannot silently reuse a different connection. Capabilities not selected are refused, and a capability whose physical prerequisites are absent is refused at bind time.

**Alternatives considered:** Reusing the conformance runner or its environment-driven fixture config as the product entry point; inferring mapping, tenant rules, cardinality or capability from DDL; making psycopg a mandatory runtime dependency; trusting a label or role name alone to identify a physical session; allowing an unselected capability to fall back to SQLite or partial execution.

**Reason:** The conformance fixture is host-provisioned and observer-bearing, so it cannot be the host-facing product boundary. An inferred mapping would hide drift and weaken the fail-closed guarantees already proven for read and guarded write. Capability selection is an owner/host decision under D5, not something the adapter can assume from the presence of a table.

**Consequences:** T14 can prove binding, preflight, refusal, logical key/ref stability across rename and one-session guarded write on real PostgreSQL. A physical rename changes only catalog digests; representation or identity changes still require migration evidence. This is a technical boundary decision, not owner approval of a support matrix or released adapter; Function, approval, relay, PostgreSQL migration and packaging remain separate tasks.

## [2026-11-30] Carry PG business write, ledger and outbox on one provider-owned transaction

**Decision:** A host obtains a PostgreSQL product transaction provider from the bound adapter with the exact session label its deployment enlists. Every `begin` opens one fresh physical writable connection and one server transaction; guarded writes, the scoped request ledger record and pending outbox intents execute on that connection and commit once. Ledger/outbox logical roles map explicitly to host columns, commit ambiguity is reported as `CommitOutcomeUnknown` for engine `UNKNOWN` and host reconcile, and no delivery, saga or partial retry exists in the adapter.

**Alternatives considered:** Letting a handler or caller supply the connection or ledger table; opening a second transaction for the ledger or outbox; treating a failed commit acknowledgement as a rollback; delivering effects inside the transaction; guessing commit success from a retry; reusing the conformance provider or its fixture configuration.

**Reason:** A transaction is only shared when the same physical connection executes every part. A separate ledger/outbox session or a retry after an ambiguous commit would create duplicate or partial work. The host owns schema, roles and column names under D5, so the product maps those explicitly instead of assuming the SQLite table shape. Delivery is a separate concern and must not run before commit.

**Consequences:** The product provider proves one physical session for the business write, ledger and outbox on real PostgreSQL; replay and concurrent claims commit at most one record, stale plans roll back, and a lost acknowledgement reconciles the committed key. Approval persistence, relay delivery, PostgreSQL migration, multi-worker behaviour and packaging remain separate tasks; this is not a support-matrix or release decision.

## [2026-12-01] Evaluate an embedded PostgreSQL profile experimentally

**Decision:** Select an experimental embedded PostgreSQL profile for evaluation in the checked environment, with the host managing connection, schema, role and secret, covering read/ref, both Link traversal modes, Function, ATOMIC with ledger/outbox, and approval/resume.
**Alternatives considered:** Leave A5 unproven with no selected PostgreSQL product profile, or select this bounded experimental profile; the owner selected the latter. No production, relay or support-matrix authorization was selected.
**Reason:** The owner explicitly chose this profile in the current session after the prior turn left D5 as an unresolved authorization blocker; no further rationale was supplied, so none is inferred. Provenance: `history://Main#230-231` (user turn 10, 2026-12-01).
**Consequences:** D5 authorization is recorded for this bounded experimental profile, and existing T14–T20 evidence can be assessed against the chosen scope. Host ownership remains explicit; results are limited to the checked environment. The decision does not establish production support, relay delivery, a support matrix, PostgreSQL B1/B2 wheel-pair compatibility, or complete sdist/ontology channel pulls; remaining evidence gaps still govern A5 and sprint sign-off.
## [2026-12-01] Keep recovery and effect seams for S11

**Decision:** For the S11-T22 candidate, retain the current recovery/effect module ownership and import paths, propose no T23/T24 moves, and enforce only selected directional dependency prohibitions rather than global acyclicity.
**Alternatives considered:** Extract resume's shared recompute/guard helpers from `engine`; move outbox or relay responsibilities into new packages; impose a global no-cycle rule; or leave the selected boundary unenforced.
**Reason:** T21 found no recovery or effect import SCC. `resume` reuses engine recomputation and guarding, `outbox` records intent through the UoW without delivery, and `relay` consumes committed rows through protocols. The module responsibilities already match these contracts; moving them would add risk without a demonstrated repair. A global acyclicity rule would also misclassify the existing `ledger`/`query`/`schema`/`value_codec` SCC, including `query`'s documented delayed codec import.
**Consequences:** T23/T24 should preserve current modules and prove the focused baselines unless new evidence identifies a concrete misplaced responsibility. T25 should check only the selected recovery/effect dependency directions and must not claim global acyclicity. The `host_fixture`/`conformance` wheel question remains an owner-only packaging/surface decision; this candidate does not establish that capability as supported or change product behavior.

This is a technical proposal for S11-T22, not owner approval of a product, packaging, or support claim. It remains subject to the assigned C1/R1 evidence review.
## [2026-12-03] Adopt owner-approved durable workflow contracts

**Decision:** Use a SQLite-first embedded Python profile designed for multiple backends, host-provisioned instance keys that are never reused after retirement, host-resolvable durable identities for long-lived workflows, and the approved explicit lifecycle, Link, Value, shared-Inbox, authority, and compatibility semantics.
**Alternatives considered:** Treat a process-local reference as the only identity and require a fresh query after restart; defer the mixed-type Inbox; infer reverse or association Links and cascade behavior; use separate Function and Action authorization boundaries; or let moving defaults, schema rollback, or artifact replacement retarget pending work.
**Reason:** Long-lived workflows need to resolve the same intended object and executable closure after restart without relying on process-local state or `latest`. Keeping identity separate from revision and authority lets the host preserve exact targeting while rechecking live permission. Explicit relationship, derived-value, comparison, membership, and compatibility rules avoid silently guessing business semantics. SQLite is the selected initial profile, while other providers remain possible and PostgreSQL is not a prerequisite. No further owner rationale is inferred.
**Consequences:** Retirement is distinct from explicit host-owned purge; keys remain unavailable after retirement; Links declare direction/cardinality and explicit reverse or association semantics when needed; writable derived values require an enforced source and freshness check; comparisons require compatible pinned units/currency. A version-pinned structural Composition supports one globally ordered mixed-type Inbox query and read-only Function with per-member authority and concrete refs/Actions. Function and Action share one host-owned fail-closed authorization contract but retain separate permissions, live checks and Action commit reauthorization; audit export has separate permission. Durable identity resolution and short-lived OMP session handles are distinct. Pending workflows retain exact trusted artifacts and dependencies; additive changes preserve B1 behavior, and rollback changes the default without rewinding schema or audit. These are design decisions, not runtime claims. Exact API/version and durable format, fixed retention/deprecation windows, workload SLOs, pilot authorization, product support and production remain unapproved.

## [2026-12-06] Use live host grants for logical write fields

**Decision:** Authorize each field actually registered for mutation through a distinct host-owned `write` grant scoped to logical resource, field and scope, with the exact definition version bound by the invoke contract.
**Alternatives considered:** A static writable-field allowlist on the invoke contract, or requiring permission for every mapped field before invoking the Action.
**Reason:** Read authority does not imply write authority, and the existing host grant store can represent per-field decisions without a schema migration. Live checks allow later reauthorization, while checking only fields actually written avoids rejecting Actions because of unrelated mapped fields.
**Consequences:** Missing grants fail closed; the consumer cannot issue its own grants, and logical fields remain independent of physical FIELD remapping. Commit-time reauthorization of the enlisted plan remains a separate requirement, not a claim established by this decision.

## [2026-12-07] Preserve the authoritative exact pin for committed replay

**Decision:** Use bounded, durable host-owned exact-pin persistence with an additive SQLite migration so committed requests retain their authoritative pin for replay across process restart and default changes.
**Alternatives considered:** Return only the committed ledger result and rely on ledger deduplication to avoid executing the handler again.
**Reason:** The old behavior discards the pin at commit. Returning the old ledger result without re-execution addresses the outcome portion of A5, but cannot satisfy A2: replay must resolve from its authoritative original pin rather than the current default or a compatible-looking candidate.
**Consequences:** The host must keep the committed result and exact-pin association consistent at the commit boundary; replay uses the original exact binding or refuses without falling back, and does not repeat business effects. The owner approved this bounded persistence and migration for Sprint 20 without changing A1–A5 or introducing a public API, generalized registry, or retention policy.

## [2026-12-09] Use host-controlled Book creation for Sprint 26

**Decision:** Adopt [D26-01 and D26-02](../../docs/sprint-plans/sprint-26.md#profile-và-quyết-định-owner-đã-duyệt) for host-controlled Book creation, including stored `rank=0` by default, initial revision `1`, non-reusable host-issued keys and scoped create authority.
**Alternatives considered:** No specific alternatives were selected or evaluated by the owner.
**Reason:** The selected bounded Book lifecycle exercises explicit stored defaults and host-owned identity without inferring create authority from read permission or introducing a generic CRUD or IAM system.
**Consequences:** Only an authorized host provisioning actor can create the selected Book; creation does not grant read access. This approval does not authorize implementation, checkpoint, commit, push or network use.

## [2026-12-09] Keep the derived budget result private until freshness can be read atomically

**Decision:** For Sprint 28, persist the USD/2 `MinorMoney` budget result and its source provenance using an independently revisioned Finance limit guarded in the same SQLite transaction, but do not expose the derived result through governed projection or Function reads.
**Alternatives considered:** Serve an as-of-reservation fact, or serve only while the current source revision matches under an atomic read.
**Reason:** An as-of fact does not satisfy the sprint's stale-source refusal criterion; serving a current value safely requires a shared read snapshot across Budget and its source, expanding the read engine beyond the write-freshness business slice.
**Consequences:** Authorized Finance updates, guarded commits, approval/resume and independent raw reconciliation remain in scope; consumers cannot read this derived value through projection or Function. A later read contract requires an explicit freshness design and authorization.

## [2026-12-09] Use one freshness-preserving Procurement workflow for Sprint 29

**Decision:** Extend the Sprint 28 Procurement graph with approval and resume, preserving its Finance source freshness guards for both fast and approval paths; use an exact pinned Loan locator for a ReturnLoan action that keeps Loan history and Book/Member references.
**Alternatives considered:** Split fast execution onto the Sprint 28 graph and approval onto the older Sprint 21 graph, without claiming Sprint 28 freshness for approval.
**Reason:** The owner selected a unified workflow so that both approval paths exercise the same current Finance source rather than presenting different freshness guarantees under one business journey.
**Consequences:** Approval, retained closure, live reauthorization and remapped bindings must be implemented and verified on the unified graph. ReturnLoan changes only Loan status from LENT to RETURNED, does not retire it or emit an effect, and remains allowed when its referenced Book is retired.

## [2026-12-09] Adopt scoped host-owned business audit for Sprint 30

**Decision:** Adopt D1–D11 in the [audit boundary inventory](../../artifacts/sprint-30/workers/S30-T01-A1.md#8-lựa-chọn-vật-chất-cần-owner-chốt-d1d11), including separate live read/export grants, minimal allowlisted facts, and transactionally coupled committed facts in the business database.
**Alternatives considered:** An authority or separate audit store, tenant-wide audit grants, pseudonymous actors or hidden business keys, exposing request fingerprints, buffered denied attempts, unrestricted export selectors, and editing UNKNOWN facts in place.
**Reason:** The selected boundary enables scoped investigation and independent reconciliation without exposing raw ledger payloads or weakening the atomic business commit; the owner explicitly accepted the availability and information-disclosure tradeoffs.
**Consequences:** Mandatory business and export facts fail closed when the sink is unavailable; denied attempts remain denied but their audit evidence can be lost during sink failure. Actor account IDs and business keys/revisions are visible to authorized auditors, and UNKNOWN evidence remains append-only when later resolved.

## [2026-12-10] Adopt a new lab revision, two-route cutover and dual-domain breaking membership for Sprint 31

**Decision:** Chốt D1–D7 của Sprint 31: dựng cặp candidate mới từ base revision đóng băng tại T02 (D1); hai đường version B1 `@1.0.0` ở ENV-B1 và B2 additive `@1.1.0` + breaking `@2.0.0` ở ENV-B2, route theo exact pin (D2); breaking membership ở **cả hai miền** — Procurement `SupplierInvoice` → `review_queue@2.0.0`, Library `BookAcquisitionRequest` → `loan_queue@2.0.0` (D3); giữ tên `review_note`/`hold_note` và cột chuẩn/remap như memo (D4); claim FIELD remap giới hạn ở Inbox, Library `ReturnLoan`, procurement fast + approval restart, approval cross-host trên FIELD ghi `blocked` (D5); audit oracle là subset đại diện kiểu S30 (D6); retirement gồm member row Inbox giữa hai trang và một ca Link route (D7).

**Alternatives considered:** Tái dùng digest S20/S22; giữ `@1.0.0` nhưng đổi bytes; chỉ breaking ở Procurement; đổi tên field; bắt buộc approval cross-host trên FIELD; chạy toàn bộ 37 case audit; chỉ retirement trên Link.

**Reason:** Owner chọn cặp mới để mọi claim gắn đúng bytes hiện hành và giữ bất biến version đã phát hành. D3 chọn rộng hơn khuyến nghị để kiểm breaking membership ở cả hai miền; owner không nêu thêm lý do, không suy diễn.

**Consequences:** T02 phải provision bytes/digest mới và không được kế thừa PASS cũ; T04 nhân đôi fixture/seed/refusal cho breaking Library và phải giữ claim additive Procurement độc lập; approval cross-host trên FIELD vẫn là ô `blocked` không được suy PASS. [Memo T01](../../artifacts/sprint-31/workers/S31-T01-A1.md).

## [2026-12-10] Open the S31-blocked approval cross-host FIELD cell as new S32-T01 scope

**Decision:** Đưa ô approval cross-host trên FIELD (S31-D5 `blocked`) vào S32-T01 như claim phát triển/chứng minh mới: lane đầy đủ Procurement–Finance remap sau cutover (host A tạo pending B1 → host B đã enroll tiếp nhận sau cutover B2, session mới, quyền live), candidate/pin khóa trên một source revision S32 mới (tái dùng harness `provisioned_pair`, build/admit offline, ghi digest thực tế), Library giữ vai witness độc lập (không nhân delivery faults). Graph approval S31 không phát intent nên T04 phải dùng đường đã khai báo effect với pin riêng.
**Alternatives considered:** Giữ ô đó `blocked` và giới hạn S32 vào fast-path/standard; tái dùng digest S29/S31 làm chứng cứ; gộp proof approval/reconcile với proof delivery trên cùng Action.
**Reason:** Owner chọn hoàn thiện ô blocked trước khi vào Sprint 32 (hướng `full` chốt qua form khi advisor C1 đã về). Advisor S32T01ScopeAdvisor khuyến nghị full lane vì fast-only bỏ đúng giao điểm cần chứng minh (đổi host, giữ closure, kiểm lại quyền khi settle).
**Consequences:** S32-T01 phải khóa manifest claim → candidate/pin → restore anchor → oracle trước T02; T02–T04 thu barrier/UNKNOWN/reconcile, restore-gate và receipt/dedup/quarantine trên candidate đã khóa; M2/M3 giữ tách nhau, lab SQLite nhúng.

## [2026-12-11] Accept two-surface oracle comparison as the traversal × queue criterion

**Decision:** Chấp nhận criterion mới: tổ hợp traversal × queue được chứng minh bằng hai surface có governance trên cùng fixture, đối chiếu bằng oracle độc lập — thay cho criterion gốc "một request queue bị ràng buộc bởi traversal trước count/page".
**Alternatives considered:** Mở task proof tích hợp mới (một request duy nhất); giữ criterion gốc và để ô đó `blocked`/not evaluated.
**Reason:** Owner chấp nhận criterion mới sau deep-review S23–S35 (finding 1, consultation S35-DEEP-C1-Q3): proof S34-T02-FU/S35-T02 trên cùng file/tenant/scope, cả 2 layout, có discriminating test (revoke ILL edge → traversal refuse nhưng queue đủ 5) đã đủ giá trị governance; ép tích hợp không thêm bảo đảm hành vi.
**Consequences:** Wording "1 request traversal × queue" trong sprint-34/35 đã sửa thành "hai surface đối chiếu oracle"; dossier M2/M3 viện criterion này, không suy tích hợp. Không mở lại S33-T05.

## [2026-12-11] Accept historical checkpoint provenance as-is, no re-verification

**Decision:** Không truy tìm bản giao checkpoint gốc S24-T01/S27-T02 (executor identity/role); ghi nhận là giới hạn lịch sử.
**Alternatives considered:** Tìm dispatch/authorization gốc; rerun checkpoint.
**Reason:** Owner quyết sau deep-review S23–S35 (finding 3, consultation S35-DEEP-C1-Q2): thiếu chứng cứ provenance, không phải kết luận vi phạm; chi phí truy vết/rerun không tương xứng.
**Consequences:** Finding provenance đóng ở mức INFO; các checkpoint lịch sử giữ nguyên, không dùng làm tiền lệ cho yêu cầu Bronze-only về sau.

## [2026-12-11] Close M2 and M3 (OPEN-12 approval)

**Decision:** Đóng M2 (core và engine Python nhúng, profile SQLite file-backed) và M3 (xác minh runtime/governance/adapter/tương thích/vận hành trên installed candidate), theo dossier S34-T07 (M2) và S35-T12 (M3).
**Alternatives considered:** Giữ M2/M3 mở chờ thêm proof (request tích hợp traversal×queue; provenance checkpoint gốc).
**Reason:** Owner duyệt sau deep-review S23–S35: hai finding mở đã có disposition (criterion hai-surface; provenance lịch sử INFO), proof T04 nối liền harness bàn giao (hash khớp), các ô OPEN còn lại ngoài profile hoặc đã đóng bằng proof.
**Consequences:** M2/M3 đóng có điều kiện ghi trong dossier (FIELD default-only pair, T11 OFF, Budget-DECIDED deferred, standard/HOST ngoài profile giữ nguyên nhãn). M4–M6 vẫn cần phê duyệt riêng; không suy production từ lab profile.

## [2026-12-12] Endorse advisor OD-M4-M6 guidance as signing direction (OD-ADV-01)

**Decision:** Owner đồng ý hoàn toàn với `artifacts/advisor/OD-M4-M6-advice.md` (OD-ADV-01): đóng M4 có giới hạn trên đúng profile S38 đã chứng minh; pilot hẹp 1 đối tác/1 workload/1 cửa sổ; tách 4 loại quyền (D-B rehearsal / D-C pilot GO / ký kết quả OD-M5-03 / publish); wheel-only kênh hẹp; trusted local; tách R-04 khỏi R-08. Thứ tự ký: GAP OD-M4-04 → OD-M4-05 → OD-M5-01 → D-B/D-D → D-C → live → OD-M5-03 → song song OD-M6-01/02/03+R-04 → R-07 → R-08.
**Alternatives considered:** Ký gộp/đảo thứ tự (rehearsal chung GO pilot; ký kết quả cùng GO; baseline-chạy làm gate mặc định) — advisor đã bác vì mất kiểm soát containment và sign-off sai snapshot.
**Reason:** Hồ sơ S38→S40 cho thấy M4 MỞ, M5 0 evidence thực địa, M6 thiếu tiền đề; khuyến nghị advisor trace đầy đủ về dossier/gap/evidence/deep-review từng sprint.
**Consequences:** Bước tiếp theo là phiếu OD-M4-05 hai mục ký + danh sách OD-M5-01; mỗi OD trong báo cáo kết bằng câu hỏi owner phải trả lời từng mục — endorsement này chưa thay các chữ ký OD riêng lẻ.

## [2026-12-12] Close sprints S36-S40; blockers deferred to owner+advisor

**Decision:** Đóng toàn bộ sprint đến hết S40 (S36 10/10, S37 7/7, S38 9/9, S39 PREP 6/6 NO-GO, S40 PREP 12/12 NO-GO). Các blocker (OD-M4-05, OD-M5-01..03, OD-M6-01..04) không quyết trong sprint; chủ sẽ cùng advisor đề xuất hướng xử lý riêng.
**Alternatives considered:** Giữ sprint mở chờ quyết blocker; quyết blocker ngay trong phiên này.
**Reason:** Owner quyết tay; hồ sơ prep đã đủ để trình ký, không cần thêm task thực thi.
**Consequences:** PLAN.md Active rỗng, S36–S40 vào Completed; remote `7fd5387` đồng bộ; mọi bước tiếp theo (phiếu OD-M4-05, danh sách OD-M5-01, rehearsal AI) chờ nhịp mới do chủ mở.

## [2026-12-12] Ưu tiên Operational Layer đa nền tảng, tách governance khỏi trải nghiệm mặc định

**Decision:** Ưu tiên hành trình Data → Semantic → Decision → Operational trên nhiều nền tảng; để host, nền tảng hoặc plugin cung cấp security và governance thay vì buộc mọi developer dựng một hệ thống riêng.
**Alternatives considered:** Tiếp tục lấy mức sẵn sàng enterprise M4–M6 làm trọng tâm trước khi đưa trải nghiệm cốt lõi tới developer.
**Reason:** Developer cần thấy giá trị của quyết định và hành động trên dữ liệu sẵn có từ sớm; nền tảng như Databricks đã có cơ chế quản trị dữ liệu mà Codology nên tận dụng.
**Consequences:** Giữ invariant nghiệp vụ và tính toàn vẹn thực thi trong core. Không vô hiệu hóa kiểm soát hiện có, không mặc nhiên cấp quyền pilot, release hay production; phân biệt định hướng sản phẩm với trạng thái triển khai.

## [2026-12-25] Giữ Python làm ngôn ngữ gốc, tách hợp đồng ontology khỏi runtime

**Decision:** [Định hướng Codology 1.0.0](../../docs/next-roadmap/index.md) giữ Python làm nguồn khai báo, compiler và engine tham chiếu, đồng thời đặt mục tiêu cho Rust và TypeScript dùng mã sinh và metadata từ IR công khai có phiên bản mà không cần Python khi chạy.
**Alternatives considered:** Chỉ ổn định engine Python; chỉ sinh kiểu tĩnh; yêu cầu consumer nhúng hoặc gọi Python; dịch cả hành vi sang engine bản địa.
**Reason:** Python thuận tiện để phát triển mô hình. Ứng dụng bản địa cần dùng chung kiểu, quan hệ và ràng buộc mà không phải phân phối Python hoặc duy trì một bản khai báo thứ hai.
**Consequences:** Cả compiler và runtime Python/SQLite thuộc phạm vi ổn định mục tiêu. SDK mô tả hợp đồng hành vi nhưng không thực thi handler hay cấp quyền. Dùng Replenishment để kiểm chứng độ đầy đủ ngữ nghĩa, trải nghiệm native và tiến hóa dữ liệu. Đây là định hướng sản phẩm, không phải phê duyệt sprint, lựa chọn package, đặc tả wire cuối cùng hay xác nhận đã phát hành.
