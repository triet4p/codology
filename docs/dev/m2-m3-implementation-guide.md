# M2–M3 implementation guide: governed contracts and clean-candidate proof

[← Developer documentation](README.md) · [Trust and authority design](../official/design/trust-model.md) · [Shared contracts](../official/design/interface-polymorphism.md) · [Query contract](../official/design/objectset-query.md) · [Schema evolution](../official/design/schema-evolution.md)

This guide turns the current design contracts into an implementation and verification sequence. It is a handoff, not proof that these lanes have run. Sprint 12 design, local tests, and PostgreSQL conformance fixtures do not establish runtime support for a product profile. Use the [evidence and limits](evidence-and-limits.md) and [profile/owner decision guide](profile-compatibility.md) to qualify results.

## Outcomes and domain fixtures

Prove one generic contract through two independently authored domains:

- **Procurement/Finance:** `PurchaseOrder` and `ExpenseRequest` implement the selected shared read contract. Query an inbox projection such as `status` and a commonly defined submission time; verify membership, ordering, count, page and continuation against a fixture manifest. Keep refs and Actions concrete to their exact member type.
- **Library:** `BookReservation` and `InterlibraryLoan` use the same declarations, query/Function path and host integration, but separate modules, host configuration, grants, mappings and fixture manifest. No per-domain branch belongs in the core.

Membership and its version are explicit and pinned, not inferred from Python inheritance or matching fields. A nonconforming member must fail before handler execution. A member denied by current authority must not leak its type, fields, cardinality, order, count or cursor through a shared query. The selected multi-type ordering/composition remains subject to the domain/consumer owner decision; these examples are synthetic fixtures, not a statement that the modules ship today.

## One host-owned authorization decision contract

Function and Action entry must use **one host-owned authorization decision boundary/contract**, not separately hardened Function and Action permission implementations. The shared contract owner is the M2.3 governed-set/shared-read seam. M2.3 must define and implement the common decision input, authority-source/freshness binding, refusal/redaction invariant and decision result, and use it at Function entry and governed read operations. M2.4 consumes that same contract at Action entry and commit-sensitive revalidation; it must not create an alternate authorization source or semantics. If code organization requires a distinct module/seam, it still implements the single M2.3-owned contract and M2.4 is its Action integration owner.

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

Bind the owner-selected ref boundary to exact definition/version, key, revision, tenant/audience and live authority. Exercise malformed/tampered, wrong-type, cross-scope, stale, revoked, expired and cross-session vectors. Follow the chosen T13 evolution contract for exact B1/B2 artifact closure: a pending B1 consumer continues only on its exact pin and current authority or refuses; never fall back to `latest`.

### M3 — installed candidate and claim evidence

Build or obtain an explicit candidate artifact, verify digest and dependency closure against trusted evidence, install non-editable in an isolated environment and run outside the source checkout. Verify package origin/version/digest before scenarios. Repeat same consumer and fixtures through SQLite file-backed baseline and only the provider/profile lane selected by the product owner. PostgreSQL D5 remains a distinct experimental lane unless the owner chooses it for a product claim. For each allow/refusal, compare the public result with independent read-only state, ledger/outbox or authorized-set observers. Distinguish framework behavior, delivery receiver evidence and native telemetry; an ACK or telemetry record is not proof of business commit.

## Noninteractive clean-candidate runner contract

The runner is a requirement until implemented and observed; this page does not assert that one exists. Provide a single deterministic entry point with no prompt or manual provisioning:

1. Allocate a unique run ID and scratch root. Provision disposable host/database/tenant and synthetic Procurement/Finance and Library fixtures, including duplicate keys in distinct types/tenants, hidden fields, denied members, stale refs and drift cases.
2. Accept candidate artifact input explicitly; verify trusted digest and dependency closure before installation. Create isolated environment, install non-editable, execute outside source checkout, keep `PYTHONPATH` empty, and verify imported module origin/version/digest. Product runtime must not import `src/`, `tests/`, `examples/` or `conformance/` as a dependency.
3. Generate short-lived lab-only credentials and distinct app, migrator/provisioner, read-only observer and receiver roles. No real credentials, real DSN, ambient target or user prompt. Verify the target belongs to this run before writes; never place secrets in artifact or logs.
4. Provision only declared backends. SQLite is file-backed. PostgreSQL is a real isolated instance only when its lane is selected and prerequisites are present. Wrong target/version or missing binary/driver means `blocked`/`not evaluated` with diagnostic—no SQLite/mock fallback.
5. Run fixed named scenarios and collect run identity, artifact/closure digest, environment/backend versions, fixture identity, public result/refusal and separate observer snapshots. Redact credentials, raw identity and protected payload; preserve enough evidence to reproduce.
6. Revoke credentials and teardown only this run's scratch resources in `finally`, including failure paths. Keep delivery receiver evidence distinct from native engine/telemetry evidence.

The runner must distinguish setup failure (`blocked`/`not evaluated`) from an executed scenario that fails its oracle. Missing dependencies never turn into green by substituting a backend or mock.

## Pending decisions and scope limits

Owner choices remain pending; the recommendations below are not approvals.

| Decision | What remains blocked | Safe work before decision |
| --- | --- | --- |
| Product/host profile (D12-01) | Public import/API/error stability, required M3 lane and product backend/support claims. | Keep embedded SQLite baseline distinct from D5 PG experiment; design comparison only. |
| Domain/data (D12-02) | Lifecycle/delete/key reuse, derived metadata source/freshness, mandatory relationships, units/aggregates. | Synthetic allow/refuse vectors for null/missing/duplicate/restore; do not infer universal semantics. |
| Security/host (D12-03) | Public trust/security/audit claims, authority source/freshness, redaction and untrusted-code isolation. | Implement/test synthetic deny-by-default shared-gate contract; do not claim real IAM or sandbox. |
| Consumer/shared contract (D12-04) | Selected membership/composition version, global/grouped order/cursor and multi-type Function semantics. | Compare both domain fixtures under candidate guarantees; do not claim C09 runtime conformance. |
| Consumer/security boundary (D12-05) | Cross-process/restart ref lifetime, integrity/audience/version, Value wire encoding and stale/replay policy. | Prepare synthetic loopback vectors only; do not publish universal wire/remote-engine support. |
| Compatibility/release/ops (D12-06) | Deprecation/support/release, artifact trust/retention, receiver/telemetry/workload and pilot permissions. | Synthetic B1/B2 and lab receiver tests; no workload SLO, delivery support, pilot or release claim. |

Keep M4 integration, M5 pilot and M6 release readiness NO-GO until their separate owner, environment, permission and acceptance requirements are met. A design recommendation or synthetic actor does not meet them. See [profile and owner decisions](profile-compatibility.md) and [evidence and limits](evidence-and-limits.md).
