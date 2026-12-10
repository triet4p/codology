# M2–M3 implementation guide: governed contracts and clean-candidate proof

[← Developer documentation](README.md) · [Trust and authority design](../official/design/trust-model.md) · [Shared contracts](../official/design/interface-polymorphism.md) · [Query contract](../official/design/objectset-query.md) · [Schema evolution](../official/design/schema-evolution.md)

This guide turns the current design contracts into an implementation and verification sequence. It is a handoff, not proof that these lanes have run. Sprint 12 design, local tests, and PostgreSQL conformance fixtures do not establish runtime support for a product profile. Use the [evidence and limits](evidence-and-limits.md) and [profile/owner decision guide](profile-compatibility.md) to qualify results.

## Outcomes and domain fixtures

Prove one generic contract through two independently authored domains:

- **Procurement/Finance:** `PurchaseOrder` and `ExpenseRequest` implement the selected shared read contract. Query an inbox projection such as `status` and a commonly defined submission time; verify membership, ordering, count, page and continuation against a fixture manifest. Keep refs and Actions concrete to their exact member type.
- **Library:** `BookReservation` and `InterlibraryLoan` use the same declarations, query/Function path and host integration, but separate modules, host configuration, grants, mappings and fixture manifest. No per-domain branch belongs in the core.

Membership is explicit and version-pinned, not inferred from Python inheritance or matching fields. A nonconforming member must fail before handler execution. The owner selected one global mixed-type query with page/count/cursor and per-member authority; a denied member cannot leak or alter the authorized result. A read-only Function uses the same logical gate, while refs and Actions remain concrete. The exact public API/version and runtime implementation are still open; these fixtures are synthetic.

## One host-owned authorization decision contract

Function and Action entry use **one owner-approved host-owned authorization decision contract**, not separately hardened permission implementations. That contract binds host-authenticated identity and current authority, fails closed, uses live checks at operation boundaries, and reauthorizes before Action commit. Function.invoke and Action.invoke plus their separate dependency/read/write/delegation/effect rights remain distinct; audit export has separate permission. This semantic contract is approved, but the shared implementation is not yet present.

The host supplies authenticated identity and authority source; a consumer or handler cannot pass a grant to authorize itself. A decision is bound to subject, host-derived tenant/scope, operation kind, exact exported definition and version, resource/member/field/Link operations, and current policy revision/freshness. Missing, malformed, expired, mismatched or unavailable authority fails closed before provider/handler work. The same authority source, identity/scope binding, freshness rule and denial/redaction invariant apply to Function and Action. The public error identifier and stability remain owner/profile choices; do not invent a supported API contract here.

**Shared mechanism does not collapse permissions.** Check `Function.invoke` for the exact Function separately from each dependency read, query operation, field, ref resolution and Link hop. A Function never receives write, Action, approval or effect permission. Check `Action.invoke` for the exact Action separately from reads, writes/fields, child Action delegation, transaction capability and approval/effect contract. A read grant or Function decision never implies mutation permission. Approval/resume and audit read/export use distinct authority decisions. Current code has separate seams; a shared implementation is a future M2 deliverable, not an existing capability. See the [authority design](../official/design/trust-model.md#73-one-authorization-contract-for-function-and-action).

### Shared-gate acceptance vectors

Run equivalent principal/policy vectors through both entry points. Compare externally observable refusal class, redaction and canary/timing class without requiring identical operation-specific permission names:

| Vector | Function oracle | Action oracle | Independent observer |
| --- | --- | --- | --- |
| Authenticated subject, correct tenant/version, permitted operation and dependencies | Function returns only authorized result. | Action can proceed only if its own invoke and declared read/write/delegation rights pass. | Expected data or state transition appears; no extra field or tenant is visible. |
| Missing, unavailable, malformed or expired authority | Refuse before Function handler or provider fetch. | Refuse before Action handler or provider mutation. | No query/provider call when preflight is required; state, revision, ledger and outbox unchanged. |
| Revoke after initial authorization, then request next page/read or Action commit | Re-evaluate at next gate; refuse affected operation, no partial page/count/cursor. | Re-evaluate before commit; refuse and roll back the whole unit. | Independent read connection confirms no partial row, ledger or outbox write. Revocation is effective at the next gate observed, not a promise to cancel already-running trusted Python. |
| Wrong tenant, scope, definition version, member or field permission | Deny without exposing which hidden member/field exists; no hidden cardinality/order/cursor signal. | Deny without retargeting same key or revealing protected resource; no partial mutation. | Canary and authorized-set comparison show no cross-scope effect. |
| Invoke permission granted but a dependency/read/write permission denied | Function returns no value if a declared read is denied. | Action does not infer write from read permission; denial preserves all transactional state. | Record per-operation decision in redacted internal evidence; verify public refusal class and state separately. |
| Lost Action acknowledgement after commit | Not applicable to a read-only Function. | Surface `UNKNOWN` and reconcile by exact request/pin; never invoke handler again blindly or use a different scope/key. | Observer checks committed state, ledger and outbox; replay counter proves no rerun. |

The host-owned decision record may identify the internal reason for authorized diagnostics, but public response and timing must not expose secret policy or hidden-resource existence. Tests should compare denied canary response/count/cursor and defined timing classes across equivalent Function/Action denials; they must not rely on raw secrets, real IAM or a production audit sink.

## Implementation sequence and lane ownership

### M2.1 — declarations, identity and artifact closure

Implement only owner-selected lifecycle/value/link/shared-membership semantics. Validate declaration shape, exact identity/export/version, explicit membership, and artifact/snapshot closure before handlers run. Positive oracle: two conforming members produce the expected exact pinned snapshot. Negative oracle: nonconforming, unexported, duplicate or wrong-version declarations are refused before a handler or runtime snapshot becomes usable.

### M2.2 — typed objects and provider binding

Bind logical key, tenant, revision, fields, Links and codec to the actual opened storage/session. Exercise standard SQL layout and FIELD remap using the same consumer. Preflight must reject catalog, storage, RI, role, codec or capability drift rather than infer authority or identity from physical names. A read-only observer checks row contents, revision, link integrity and transaction outcomes. Verify stale updates, duplicate/dangling references and no partial write on refusal.

### M2.3 — governed set, traversal, shared read **and shared authorization contract owner**

Implement the single host-owned authorization decision contract described above. Define its typed, non-caller-controlled inputs and allow/refuse outcome; bind current host identity/tenant, exact operation/definition and policy freshness. Use it for Function entry and governed query/Function reads, then publish the same contract for Action integration. Do not mark the Function and Action gate complete by having two implementations that merely return similar errors.

Build explicit Link traversal and unique exact-endpoint discovery on governed query semantics. Check permissions for source, each Link/intermediate/target, fields, member and operation before provider work. Bound execution/cancellation; refuse no-path, ambiguity, cycle, hidden route and capability drift without partial output. For multi-type query, check every member's grant, mapping and capability, then compare one request's page/count to a fixture-derived authorized set and independent DB observer. Test revocation between pages and cursor scope changes.

### M2.4 — exact refs, Action integration and compatibility

Integrate Action entry with the M2.3 authorization decision contract. Action invocation remains a separate `Action.invoke` permission decision followed by individual read/write/delegation/transaction checks. Recheck current authority and exact target/revision at the commit boundary. A denial after handler planning must roll back business state, revision, ledger and outbox together; lost acknowledgement is `UNKNOWN`, reconciled without handler rerun.

Bind durable workflow identity to the exact logical definition/version, host namespace/tenant as applicable, never-reused key, and current authority; carry/check state revision separately when the operation depends on it. A short-lived OMP handle is a separate session-only value and expires on session/process restart. Exercise stale, revoked, wrong-type/scope, missing artifact and cross-session cases without retargeting.

The current durable locator persistence slice is implemented by [`DurableLocatorStore`](../../src/codology/durable_locator.py) and its file-backed SQLite driver. The port stores a separately versioned immutable record, exact logical target and observed revision, configured issuer/lineage/audience, and a separate operation-pin reference; a host trust root authenticates record and lifecycle state. The resolver-enrollment boundary can gate lookup against that store. Commit uncertainty returns no locator; a host must reconcile the operation identifier before deciding what to do. The operation-pin verification seam is implemented by [`resolve_operation_pin()`](../../src/codology/host/read/operation_pin.py): it resolves the exact Function/Action identity from host trust, recomputes manifest and artifact digests from actual bytes, and verifies the complete dependency closure. It refuses before downstream work and never substitutes a newer default. Durable record-to-provider resolution and fresh local `VersionedRef` issuance remain downstream work.
#### Durable identity restart and host-transition lane

Keep `VersionedRef` as an in-process value and OMP handles as separate, session-bound values; neither is the persisted identity. After an authorized query, the trusted issuer host persists an immutable record before returning an opaque locator. Bind it to the exact concrete type and `DefinitionKey(identity, definition_version)`, configured host namespace and tenant/scope semantics, never-reused canonical key, observed `instance_version`, issuer/lineage, configured audience and lifecycle/integrity. For pending work, pin the exact operation definition and trusted artifact/closure separately. These are logical requirements, not an approved record schema, public token, API or transport.

Transfer only the locator through the selected authenticated host boundary. End the issuer process, then resolve in a fresh resolver process under fresh subject/tenant authority; exercise both restart at the configured resolver and transition to a different currently authorized host in the same configured namespace. The resolver authenticates its host/enrollment and validates issuer, audience, record integrity/lifecycle/format and any exact operation pin before provider lookup. It resolves only the exact definition and key in that namespace under live authority, then issues a new local `VersionedRef` from the authorized row. Never mint from caller fields or serialized refs, use a key-only/class/table/latest fallback, requery to rediscover or retarget a missing target, or treat the locator as authority.

Use an independent read-only observer after issuer exit to verify the persisted identity and required pin; after resolve, compare the fresh local target and authorized projection with that exact record/row. Exercise Procurement/Finance and Library fixtures through one generic resolver, with independent data, grants, mappings and host configuration. Refusal vectors include wrong/untrusted host or audience/issuer, revoked enrollment, malformed/tampered/unsupported record, wrong type/tenant/scope, missing exact pin or target, recreated target, stale revision and insufficient fresh authority. Expect a non-identifying refusal before provider/handler work. The observer must confirm no wrong-target read, revision/state, ledger or outbox change and no partial Action result; protected test evidence may retain the refusal reason. `STALE` is only observable after current authority establishes the exact target.

Never substitute a persisted locator for a new ephemeral OMP session handle: issue a fresh handle only after reauthorization in the new session. Handles from the prior session must fail independently; do not persist or replay them as durable identity.

### M2 durable resolve — process-separated SQLite

Use file-backed SQLite and distinct stable issuer/resolver host identities and credentials. The issuer persists identity and pin, transfers only the locator across the selected host boundary, then exits; a newly started resolver performs the checks above under a fresh principal. Keep app, provisioner, observer and receiver roles separate; do not carry grants across restart.

### M3 — installed candidate and claim evidence

Build or obtain an explicit candidate artifact and verify exact trusted package bytes and dependency closure before installing non-editable outside the source checkout. Pending workflows retain the exact artifact/dependency pins they need. Repeat the process-separated vectors after installing the candidate through the configured authenticated registry/transfer boundary. Run both domains on standard SQLite layout and FIELD remap. Exercise B1 and B2 separately: pending B1 work retains its exact B1 operation/closure pin while B2 is default for new work; B1→B2→B1 must never retarget or fall back to `latest`. The observer checks exact identity, pin and revision where required, refusal before work, and no partial state/ledger/outbox changes. These are specified lanes, not claims that a runner, installation, database or runtime test has been executed. PostgreSQL is optional only for a separately selected lane; this guide makes no universal format, transport, provider, product-support or production claim.

## Noninteractive clean-candidate runner contract

The full product/lab runner remains a requirement until implemented and observed; a bounded installed-candidate durable-Action lab is narrower and does not satisfy the M3 matrix. It has an explicit noninteractive entry point and tests only the named standard-layout SQLite positive commit and live-authority-revocation cases:

1. Allocate a unique run ID and scratch root. Provision disposable host/database/tenant and synthetic Procurement/Finance and Library fixtures, including duplicate keys in distinct types/tenants, hidden fields, denied members, stale refs and drift cases.
2. Accept candidate artifact input explicitly; verify trusted digest and dependency closure before installation. Use `codology.artifacts.candidate_install.install_candidate()` only with the resulting admitted inventory: it rechecks wheel bytes/requirements, creates a new environment, runs `uv pip install --no-index --no-build --require-hashes`, and returns only after a child Python verifies package origin and exact installed name/version inventory. Consumer execution remains outside the source checkout with no inherited Python path or user site. Product runtime must not import `src/`, `tests/`, `examples/` or `conformance/` as a dependency.
3. Generate short-lived lab-only credentials and distinct app, migrator/provisioner, read-only observer and receiver roles. No real credentials, real DSN, ambient target or user prompt. Verify the target belongs to this run before writes; never place secrets in artifact or logs.
4. Provision only declared backends. SQLite is file-backed. PostgreSQL is a real isolated instance only when its lane is selected and prerequisites are present. Wrong target/version or missing binary/driver means `blocked`/`not evaluated` with diagnostic—no SQLite/mock fallback.
5. Run fixed named scenarios and collect run identity, artifact/closure digest, environment/backend versions, fixture identity, public result/refusal and separate observer snapshots. Redact credentials, raw identity and protected payload; preserve enough evidence to reproduce.
6. Revoke credentials and teardown only this run's scratch resources in `finally`, including failure paths. Keep delivery receiver evidence distinct from native engine/telemetry evidence.

The runner must distinguish setup failure (`blocked`/`not evaluated`) from an executed scenario that fails its oracle. Missing dependencies never turn into green by substituting a backend or mock.

The narrow S20-T01 input lane is separate from that full runner: it packages a
baseline Codology root wheel and two independently pinned Procurement–Finance
domain fixtures, with the unchanged baseline B1 consumer in each domain bundle.
The offline provisioner and focused test are
`tests/provision_evolution_candidate_inputs.py` and
`tests/test_evolution_candidate_inputs.py`; the B2-only nullable
`source_reference` canary is observed from its own SQLite fixture. This
establishes only the input/artifact and B1-consumer compatibility seam; it does
not establish exact execution binding, pending closure recovery, migration
readiness, or the B1 → B2 → B1 lifecycle.

The S20-T02 lab seam adds that exact-binding check without changing the public
artifact or authority contracts. `codology.host.exact_binding.verify_execution_binding()`
takes a revision pin resolved through `RevisionCatalog`, the admitted and
installed candidate, the live linked graph, the `BoundAction`, the opened
SQLite provider, author validation and the host preflight scope. It compares
them with a separately provisioned `ExecutionBindingTrust` record covering the
exact operation, graph source digests, binding session/provider/capabilities,
mapping/schema/codec compatibility, root wheel and installed inventory. The
record is produced by `tests/provision_exact_binding_inputs.py`, which stages
the domain bundles from the current examples, verifies the lock-pinned
dependency wheels against their digests in a supplied wheelhouse, builds two
independent root/domain wheels, and derives the expected facts from the staged
source in a separate process; its digest is supplied out of band. `select_pin()`
uses the default only for new unpinned requests; explicit, pending and replay
requests must supply their own exact pin and never fall back. The focused lane is
`tests/test_installed_exact_binding.py`; refusals happen before a handler or
ledger write and are observed through a `mode=ro` SQLite connection. This is a
host-internal lab seam, not a public execution protocol, registry, signature or
production trust decision.

The S20-T03 lab seam retains exact closure bytes for one waiting execution.
`codology.host.pending_closure.PendingClosureStore` copies the resolved root
wheel, ontology and every admitted dependency wheel into a content-addressed
store and builds one canonical record containing the exact revision pin,
execution-binding trust, dependency inventory, source manifest and artifact
digests. `HostInvokeToolset` seals that record inside the same ledger
transaction that records `AWAITING_APPROVAL`: bytes are durable first, then the
row commits, so an interruption can leave unreachable bytes but no serviceable
pending execution without a closure. `HostResumeToolset` accepts an optional
`PendingClosureGate`; it re-hashes every retained byte, rebuilds the admitted
view, relies on `PendingClosureStore.restore()` to install a fresh environment
from those bytes and then runs the T02 exact-binding gate plus the existing live
requester/approver transaction before resume work. Missing, changed or absent
closure receipts, absent dependencies and an environment that is not the
retained candidate all refuse before handlers or commits. The focused lane is
`tests/test_pending_candidate_closure.py`, with an independent `mode=ro`
observer. This adds no garbage collector, registry, retention promise, public
API or authority source.

## Owner-approved semantics and remaining scope limits

Owner-approved M1 semantics are consolidated in the [decision log](../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts) and the canonical design contracts linked below. This guide is an implementation handoff, not evidence that any new lane has run.

| Area | Approved semantics | Still unresolved / not established |
| --- | --- | --- |
| Profile | Embedded Python + SQLite first; design the provider contract for multiple backends. PostgreSQL is optional, not required for the initial profile. | Exact stable import/API/error versions, supported backend matrix, production or release authorization. |
| Lifecycle / relationships / values | Host-provisioned keys never reused after retirement; explicit retirement/purge without implicit cascade; declare Link cardinality and reverse/association semantics when needed; enforce source/freshness for writable derived values and compatible unit/currency comparisons. | Per-domain bounds, API/metadata versions, purge/retention duration, universal unit set or aggregate beyond `count`. |
| Trust and authorization | Host identity/authority fails closed; one shared host-owned Function/Action decision contract, separate operation permissions, live checks and Action commit reauthorization; separately authorized audit export; trusted in-process handlers only. | Concrete IAM, numeric freshness/revocation SLA, audit retention, process isolation or sandbox. |
| Shared Inbox | Exact version-pinned structural membership; one globally ordered mixed-type query/page/count/cursor and read-only Function; per-member authority; concrete refs/Actions. | Runtime implementation, exact public API/version and provider conformance. |
| Durable workflow identity | Exact host-resolvable identity survives process/host restart; OMP host handles are short-lived and session-bound, not durable refs. | Encoding, public API/version, integrity/audience envelope and universal transport. |
| Compatibility | Exact trusted artifact/dependency pins; retain pending-workflow closure; additive changes preserve B1 behavior; rollback changes default only and never rewinds schema/audit. | Fixed retention/deprecation window, SLO, pilot authority, support/release claim, or runtime evidence. |

The M2/M3 sequence remains unchanged: implement declarations and artifact closure; bind typed objects and provider; implement one governed set/read and shared authorization contract; then integrate exact identity resolution, Action commit checks and B1/B2 compatibility. M3 starts with SQLite primary/remap. Run a PostgreSQL candidate only for a separately selected evaluation or claim. M4 integration, M5 pilot and M6 release remain NO-GO absent their separate owner, environment, permission and acceptance requirements.

See [profile and compatibility](profile-compatibility.md), [evidence and limits](evidence-and-limits.md), and the relevant [Object](../official/design/object-model.md#81-s12-owner-approved-lifecycle-and-field-contract), [Identity](../official/design/instance-identity.md), [Link](../official/design/link-relationship.md), [Value](../official/design/value-model.md), [Interface](../official/design/interface-polymorphism.md), [ObjectRef](../official/design/object-ref.md#s12-t09), [Trust](../official/design/trust-model.md#73-one-authorization-contract-for-function-and-action), and [Schema Evolution](../official/design/schema-evolution.md#s12-t13-contract) contracts.
