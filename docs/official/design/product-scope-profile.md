# Product Scope Profile — Author, Host and Consumers

*Owner-approved initial profile and design boundary for S12-T02/D12-01. The first profile is an embedded Python library/engine with SQLite; provider contracts must permit multiple backends. The separately selected D5 PostgreSQL profile remains an optional experimental evaluation, not a required first-profile backend or support promise. This does not approve a support matrix, exact public API/error version, production deployment or release. Evidence comes from the [T01 readiness ledger](../../product-readiness.md), not from this design text. The original Sprint 7 proposal is retained at the end as historical context; the current owner decision and bounded evidence govern.*

## Owner-approved initial profile and remaining boundary

### Product target

Use a Python library and embedded engine inside a trusted host application. The host owns data, identity/authority, deployment, provider configuration and operations. SQLite is the initial profile; the logical/provider contract is designed for multiple backends. PostgreSQL is a separately selected experimental evaluation, not mandatory for the first profile or a product-support decision.

| Dimension | Owner-approved design choice | Evidence / boundary |
| --- | --- | --- |
| Runtime | Embedded CPython, with CPython 3.13.x as the first M3 evaluation target. | The package requires Python `>=3.13`; the S10/S11 candidate environment records CPython 3.13.17 on Windows 11. This is one checked environment, not an OS/Python support matrix. |
| Artifact and package version | Test a clean, non-editable installation of an exact `codology` wheel; pin the candidate version and digest in each run. | S10 T20 exercised an installed `codology 0.1.0` wheel; S10 artifact-gap rehearsed `0.1.2`/`0.1.3` PostgreSQL pair wheels. These are candidate artifacts, not a public release channel or product-level artifact-trust contract. |
| Baseline backend | SQLite file-backed, host-configured, one physical enlisted session for each transaction. Provider contracts remain multi-backend rather than SQLite-only. | SQLite has local product-path and primary/remapped evidence. This selects the initial profile, not every provider or support combination. |
| PostgreSQL profile | Continue the D5 candidate evaluation with explicit host binding, not a product-support claim. | The owner selected a bounded experimental profile: PostgreSQL 16.9, `psycopg[binary]==3.3.9`, and host-managed connection, schema, role and secret. Capabilities selected for evaluation are read/ref, both Link traversal modes, Function, `ATOMIC` with ledger/outbox, and approval/resume. No fallback to SQLite is allowed in that lane. |
| Host and authority | The host authenticates callers and supplies the current authority; missing/unavailable authority fails closed. Function/Action share one host-owned decision contract with separate permissions, live checks and commit reauthorization; audit export is separately controlled. Handlers are trusted in-process Python. | No real IAM, numeric freshness/revocation SLA, process isolation, sandbox, production audit control or support claim is established. |
| Consumer boundary | Long-lived workflows require exact durable identity resolution through the host across process/host restart; OMP host handles remain separate, short-lived and session-bound. | The initial consumer path is embedded Python. No universal transport, public wire reference, HTTP/SDK/MCP service or stable external schema is selected; exact identity API/version remains open. |
| Transaction and effects | A selected Action's business writes, ledger transition and outbox intent share one enlisted provider transaction; approval decision and resume use their explicitly separate transactions. | This is not a cross-backend transaction, 2PC, effect delivery guarantee or exactly-once promise. PostgreSQL relay delivery is not established as an adapter product surface. |
| Support and release | Do not publish a support matrix or production claim from the current lab evidence. | F14/F15 and M6 still require separately approved environment, compatibility, operations and release evidence. D12-06 owns support/release policy. |

### Actor, API and artifact boundaries

Every entry below is a proposed future public contract, not a claim that source symbols are stable, supported or released. Recommendation: freeze only the exact documented module paths and symbols named here; do not promise a stable `codology` root namespace. The current root `codology.__all__` is broad and its re-exports remain implementation convenience. A root-only facade retains that broad surface; supporting both root and module paths doubles the compatibility burden. Module paths are narrower and explicit, at the cost that moving a documented name is breaking. D12-01 still leaves exact imports and error versions unapproved; this recommendation approves no support, production or release.

| Actor | Proposed future public imports / APIs (curated module paths only) | Current implementation / evidence (not support) | Responsibility boundary |
| --- | --- | --- | --- |
| Author | `codology.declarations`: documented `ObjectType`, `Value`, `Link`, `ObjectRef`, `Action`, `Function`, `Module` and behavior declarations; `codology.model.loading.load`; `codology.model.linking.link`; `codology.model.snapshot.Snapshot` / `snapshot`; `codology.model.validation.validate_modules` / `codology.adapters.sqlite.preflight.preflight_binding`. | These source APIs exist and are also re-exported at the root. Author inspection, test-kit and semantic-diff helpers exist but are excluded from this initial proposed allowlist. The configured Python minimum is `>=3.13`, not a support matrix. | Authors own declarations and trusted handler code. Static validation/linking does not execute handlers or prove deployment, schema compatibility, trust or runtime support. |
| Host / adapter integrator | `codology.actions.binding.bind_action`; documented host protocol types `TransactionProvider`, `UnitOfWork`, `GuardedWrite` and `ApplyResult` from `codology.actions.ports`; `codology.adapters.sqlite.provider.SQLiteProvider` for the initial reference profile. | SQLite/port APIs are implemented in the candidate source. PostgreSQL modules and `codology[postgres]` are a separately selected D5 experimental candidate only. | Host owns keys, data, schema/mapping, roles, connections, secrets, authority source, deployment and operations. Adapters refuse missing prerequisites; no implicit backend switch. |
| In-process business consumer | `codology.read.query.query` / `aggregate`; `codology.read.link_plan.plan_link_route`; `codology.read.link_traversal.execute_link_route`; `codology.host.read.function_call.call_function`; `codology.actions.engine.invoke`; `codology.actions.decision.approve` / `reject`; `codology.actions.resume.resume`; `codology.actions.results.reconcile`; returned `codology.actions.results.ActionResult` / `AttemptOutcome` and `codology.read.query.VersionedRef`. | These APIs are present in the candidate source and root re-exports. `codology 0.1.0` and the S11 run are evidence artifacts, not a compatibility warranty. `VersionedRef` is in-process and never a durable or wire reference. | App, automation and AI-facing host code use the same governed path; no caller-supplied connection, raw-row access, direct provider write or policy bypass. Approval, read and invoke permissions remain distinct. |
| Human approver / operator | The host's authenticated UI/CLI is the human surface; the host may call `codology.actions.decision.approve` / `reject`. No direct database, callback-key or public Codology CLI API. | Current rehearsals use synthetic principals and roles; no public operator surface or real-user evidence is established. | Host verifies current role, scope and authority for each operation. Synthetic actor evidence is not real-user, operator or approval evidence. |
| External-process consumer | No public Codology Python import, wire schema or transport is proposed here. Long-lived workflows still require host-resolvable durable identity; OMP handles remain separate, short-lived session capabilities. | No general service package or external schema is established. M4 is a later proof lane; D12-05 keeps exact durable representation/API/version, envelope and transport open. | Do not serialize `VersionedRef` or turn this in-process decision into a wire contract; T09 separately owns durable-reference design. |

The current implementation exposes the S13 read path through `codology.adapters.sqlite.preflight`/`codology.author.inspection` (author view) and `codology.host.read.inspection` (governed caller view), `codology.host.read.link` (host-issued toolset), `codology.host.read.durable_issuer`/`codology.host.read.durable_resolver` (host trust/issue/resolve), and `codology.host.read.governed_read.GovernedReader` (a host-constructed in-process consumer surface). Failures on that curated path use the coarse `codology.errors.CodologyError` `code`/`phase` fields. These are experimental embedded-Python paths with the existing evidence limits, not a frozen public allowlist, support matrix, wire contract or release commitment.

### Proposed public, internal and experimental boundary

| Classification | Recommendation / current evidence | Stability and restriction |
| --- | --- | --- |
| Proposed public Python surface | Only the actor-table module paths and named symbols, plus the proposed `codology.errors.CodologyError` facade described below. The root namespace is not a second supported import path. | Future owner disposition is still required. The present implementation, root `__all__`, candidate wheel and green lab evidence do not imply a support or stability commitment. |
| Internal | Root-only aliases and every non-allowlisted root export or submodule; underscored helpers, physical schemas/columns, conformance fixtures, observer-only readers, test harnesses and implementation details. | No consumer compatibility promise. No fixture or observer is a product provider. |
| Experimental | `codology.adapters.postgres.adapter.bind_postgres`, `codology.adapters.postgres.binding` host declarations and the optional `postgres` extra, only when explicitly bound to the D5 host profile. | Candidate-only. Requires selected capabilities, host-supplied resources and preflight; no implicit fallback. Presence of the extra or a green lab run does not establish PostgreSQL support. |
| Not currently offered | General public wire `ObjectRef`, transport-independent remote engine, HTTP/REST/GraphQL service, generated SDK, MCP server, public Codology CLI, broker delivery or production support matrix. | Durable host-resolvable identity is required semantics, not a wire API. Keep transport, encoding and support claims open; absence of implementation is not a root non-goal. |

### Proposed Python API, error and version boundary

This is a conservative technical recommendation for future owner disposition, not an approved public contract. Use the `codology` package artifact's SemVer as the single version boundary for every actor's curated Python imports, signatures, error codes and result codes; do not invent per-actor, per-module, error-only or wire versions. Candidate `0.1.0` and the configured `>=3.13` minimum are implementation/evaluation facts only. Stability begins only with a future explicitly approved public boundary; no first release version, support matrix or runtime/OS support is selected here.

After that boundary is approved, a MINOR change may add an allowlisted name, a behavior-preserving optional keyword-only parameter, or a new error/result code; consumers must handle unknown codes with a generic fallback. A PATCH preserves imports, signatures, result shape and existing semantics. A MAJOR change is required to remove, rename or move an allowlisted import; change a required parameter or existing signature; change a result type, field, field type, presence/`None` meaning or existing status; change the meaning/phase of an existing error code; or change authorization, refusal, redaction or side-effect semantics. Treat result records as closed: adding or removing a field is breaking. Deprecation may be signaled before removal, but no fixed deprecation or retention window is promised.

This shares the approved D12-06 workflow rule: pending work keeps its exact trusted artifact and dependency-closure pins; additive changes preserve B1 behavior; changing the serving default affects new requests only. Rollback does not retarget pending pins or rewind schema/audit state.

For errors, propose a new `codology.errors.CodologyError` base whose only stable diagnostic fields are coarse `code` and `phase`; module-specific subclasses, text, `detail`, `reason`, traceback and chained provider/driver exceptions are not control-flow APIs. Proposed stable codes are `INVALID_INPUT`, `DENIED`, `UNSUPPORTED`, `CONFLICT`, `UNAVAILABLE` and `OUTCOME_UNKNOWN`. Proposed phases are `load`, `link`, `snapshot`, `preflight`, `bind`, `read`, `function`, `invoke`, `decision`, `resume`, `reconcile` and `commit`. Static validation/refusal reports its Load/Link/Snapshot/preflight phase before handler execution. `UNAVAILABLE` means no commit was attempted; `OUTCOME_UNKNOWN` means a commit was attempted but cannot be confirmed. Per-operation class mapping and detailed semantics remain with T03–T13.

For Action results, propose the stable coarse `AttemptOutcome.code` set `COMMITTED`, `AWAITING_APPROVAL`, `REJECTED`, `DENIED`, `STALE` and `UNKNOWN`, with existing `ExecutionStatus` categories `COMMITTED`, `REJECTED` and `AWAITING_APPROVAL`. `COMMITTED` is authoritative completion; `AWAITING_APPROVAL` is a durable pending state, not final success; `REJECTED` is an operation-recorded terminal rejection, distinct from access denial; `DENIED` and `STALE` refuse without business writes; `UNKNOWN` does not establish commit or rollback. The current candidate spells the stale attempt value `StalePlan`; it is not stable and this proposal normalizes it to `STALE` before any future contract freeze. `detail`, `reason`, raw writes and other per-operation result content remain outside this profile's stable contract.

`UNKNOWN` is epistemic: never retry under a fresh key or infer rollback from a lost acknowledgement. Reconcile with the original action, scope and request key under current record-read authority. Return the stored authoritative result if found; if the record is absent, unreadable, corrupt or unavailable, remain `UNKNOWN` and do not rerun the handler. A retry is permitted only with the same scoped key and intent after authoritative evidence confirms no execution.

For Codology-generated errors/refusals, expose only the stable coarse code and phase for programmatic handling. Diagnostic text is deliberately non-stable and generic. Public diagnostics must not disclose rows or key values, SQL, physical mapping/schema/table/column names, secrets, policy details or hidden-resource existence; denials for hidden versus absent resources use the same code and safe presentation. This redaction proposal does not sanitize author-supplied handler exceptions or create process isolation: handlers remain trusted in-process Python. D12-05's wire/error envelope, encoding and transport remain entirely separate and open.

Current implementation is distinct from this proposal: `src/codology/results.py` defines `InvokeCode` as `COMMITTED`, `AWAITING_APPROVAL`, `DENIED`, `REJECTED`, `StalePlan` and `UNKNOWN`, and exposes `detail` / `reason`; error classes are currently module-specific. There is no implemented package-level versioned error facade or package-wide diagnostic-redaction guarantee. These are observed candidate shapes, not currently supported or stable APIs.

#### Candidate contract case oracles

| Actor / case | Positive oracle | Refusal, result and observer oracle |
| --- | --- | --- |
| Author and host binding (A1) | From a clean installed candidate, import only the allowlisted module paths; load/link/snapshot valid declarations and preflight the selected host binding. | Invalid declarations or bindings produce `INVALID_INPUT` at the owning phase before handler execution; no handler or business transaction begins for an invalid binding, while read-only preflight inspection follows the host contract. |
| Governed consumer read / call | A live-granted query, Function and selected Link route return only the authorized typed result; a valid Action commits one ledger transition with its selected business writes. | Missing/revoked authority yields `DENIED`; unselected capability yields `UNSUPPORTED`; stale guard yields `STALE` / `CONFLICT`. An independent observer sees no unauthorized data or partial business, ledger or outbox writes. |
| Approval, resume and UNKNOWN | Pending work remains pinned; a currently authorized approver may approve/reject, and resume applies the same exact pinned intent under live checks. | Ambiguous commit yields `UNKNOWN`; reconcile only with the original scoped key. If no authoritative record can be read, remain unknown; prove the handler was not rerun and no fresh key was minted. |
| Diagnostic redaction | Public handling can branch on stable `code` / `phase` without parsing text. | Canary rows, keys, SQL, physical names, credentials and policy details never appear in Codology-generated public diagnostics; hidden and absent targets have indistinguishable denial presentation. |
| Compatibility | An unchanged B1 consumer runs through the allowlisted module paths on B2 under exact artifact/dependency pins; additive codes preserve old semantics and have an unknown-code fallback. | A breaking change needs a new major contract and host-selected default; old pending work retains B1 pins and state. |
| External consumer | None in M3. | D12-05 and a real host-authenticated M4 integration must define and exercise this boundary; no serialized `VersionedRef`, mock or transcript substitutes. |

### Backend evidence and what it establishes

| Backend / artifact | Observed evidence from T01 and linked records | Bounded interpretation |
| --- | --- | --- |
| SQLite, local baseline | S10 T20 reports 59 SQLite B1/B2 consumer-compatibility checks and 108 SQLite upgrade/rollback checks on primary and remapped layouts. The reviewed T20 record covers 260 total focused checks on an installed `codology 0.1.0` wheel. | Strongest product-path baseline in the current evidence, but not a published support matrix, cross-OS result, workload guarantee or production verdict. |
| PostgreSQL conformance comparator | S8/S9 fixtures used PostgreSQL 16.2 alongside SQLite for scoped conformance. | Conformance/provider evidence is distinct from the later installable product-adapter candidate; it does not itself prove product support. |
| PostgreSQL D5 product candidate | S10 T20 ran 44 read/Link/Function, 184 approval/atomic/migration and 12 wrapper checks on PostgreSQL 16.9 / psycopg 3.3.9 using synthetic roles/schema and an independent observer. S11 T19 records a connected recovery chain on an installed candidate: Windows 11, CPython 3.13.17, PostgreSQL 16.9 and psycopg 3.3.9. | Owner-authorized bounded evaluation of the D5 candidate only. T19 observer-derived counts are not product-native telemetry; its local relay/receiver chain does not establish a PostgreSQL adapter relay surface or production delivery. |
| PostgreSQL B1/B2 artifacts | Artifact-gap A1 pulled and installed B1 `0.1.2` and B2 `0.1.3` wheels, then ran 190 PostgreSQL approval/atomic/migration checks. The pair shares product module bytes except the version line. | This closes the named approval/rollback artifact-pair gap only. It is not the full A2 unchanged-consumer compatibility surface on PostgreSQL; that lane remains to be exercised if claiming the corresponding profile capability. |
| Distribution and support | Candidate wheels and sdists were built, pulled and installed from workspace-local test evidence. Current A2 consumer compatibility is demonstrated for SQLite, not for a PostgreSQL B1/B2 artifact pair. | No public release channel, signed external trust root, product-level artifact digest pin, full PostgreSQL consumer compatibility, support matrix or production claim is established. |

Sources: [T01 F/C readiness ledger](../../product-readiness.md), [S10 T20](../../../artifacts/sprint-10/workers/S10-T20-A1.md), [S10 artifact-gap A1](../../../artifacts/sprint-10/workers/S10-artifact-gap-A1.md), [S11 T19](../../../artifacts/sprint-11/workers/S11-T19-A2.md), [D5 owner decision](../../../.agents/memory/decisions.md#2026-12-01-evaluate-an-embedded-postgresql-profile-experimentally), and [PostgreSQL adapter boundary](../../dev/postgres-product-adapter.md).

### F01–F15 claim ownership and next proof

Every goal remains in the product trace. “Core retained” and “candidate” describe target scope/evidence, not an owner-approved support matrix. Owners below are accountable roles, not named people; each positive/negative check is a design oracle for the cited milestone, not a test run in S12.

| Claim | Profile disposition and evidence status | Accountable owner | Positive / negative oracle and next milestone |
| --- | --- | --- | --- |
| F01 — typed meta-model and ownership/export | Core retained; declarations and Load/Link/Snapshot have static evidence and scoped local behavior. | Framework / author contract | Add a valid typed member and resolve its exact identity/version; reject duplicate, unresolved or unexported definitions before handler execution. M2.1; verify in M3. |
| F02 — versioned registry and introspection | Core retained; immutable snapshot and exact lookup exist; external, permission-filtered introspection is not proven. | Framework + host authority | Resolve the exact pinned definition; refuse wrong version, missing export or ungranted metadata without leaking hidden members. M2.1/M4; verify in M3/M4. |
| F03 — governed Object resolve/query | Core retained; local query/ref path and bounded candidate traversal evidence exist. | Engine + security/host | Positive authorized page/count/ref and both selected traversal modes; revoke, hidden type, stale ref, ambiguous/no-path or over-budget request returns no unauthorized rows. M2.2–M3. |
| F04 — read-only Function | Core retained; local `call_function()` evidence is scoped to its published contract/provider. | Framework + host | Call an exported Function with declared reads; deny missing permission/dependency or an undeclared read before provider work and prove no write port is exposed. M2.3/M3. |
| F05 — governed atomic Action | Core retained; local SQLite behavior and D5 PostgreSQL candidate behavior are bounded to their fixtures. | Engine + provider/host | Positive guarded state + ledger + intent commit on one physical session; stale/denied/split-session case leaves observer state unchanged. M2.2/M2.4/M3. |
| F06 — approval, replay and durable progress | Core retained; SQLite local evidence and PostgreSQL candidate approval/resume evidence exist; retention and product-level artifact pin are not settled. | Engine + host storage / compatibility | Resume the exact pin after live requester/approver checks; deny wrong artifact/revoked authority with no partial write; duplicate key replays once. M2.4/M3, then M4 for real host. |
| F07 — post-commit effects | Core intent/outbox retained; local relay exists; PostgreSQL candidate proves intent storage, not adapter delivery. | Host / operations / effect destination | Commit exactly one intent with the Action; delivery failure must not rerun the Action and receiver dedup must be independently observed. M2.4/M3; real destination only in M4 after owner authorization. |
| F08 — governance at engine boundaries | Core retained; host-coded authority is local evidence, not real IAM or isolation. | Security / host | Allow a granted operation and deny/revoke/unavailable authority at query, Function, Action and approval gates; no hidden row/count/ref or secret in the public result. T03/M3, real host integration M4. |
| F09 — audit and provenance | Core retained in scoped records; complete audit/export/retention is not established. | Security / operations | Correlate a permitted execution and denied attempt while separating them; refuse unauthorized record access and redact protected details. T03/T13/M3; operational proof M4–M6. |
| F10 — backend substitution | Core objective retained; SQLite primary/remap plus PostgreSQL conformance and D5 candidate evidence are distinct. | Provider / host | Same declarations and consumer across primary/remapped SQLite and the explicit PG candidate; verify read-only, schema drift, wrong session and missing capability refusal. M3; do not translate PASS into support. |
| F11 — author DX | Core author path retained; S10 installed candidate tooling has bounded evidence, but public stability is open. | Framework / author tooling | A second author fixture validates, preflights and exercises the test kit; invalid declarations and denied inspect refuse at the right boundary. M2.1/M3. |
| F12 — safe evolution | Core compatibility goal retained; SQLite B1/B2 consumer coverage exists, PG artifact approval/rollback exists, PG A2 consumer coverage does not. | Compatibility / release / host | Unchanged B1 consumer reads/invokes through B2 under exact artifact pins; incompatible/missing artifact refuses with unchanged state. T13/M3; release policy M6. |
| F13 — shared contract for app, automation, people and AI | Core product goal retained; examples/CLI use in-process Python; external-process consumer proof is absent. | Consumer / host / product | A real selected host consumer uses the same governed read/Function/Action path; deny and approval remain visible without an API bypass. D12-05 then M4; pilot actors M5. |
| F14 — install, upgrade and support responsibility | Product goal retained; candidate wheel build/install evidence is not release or support approval. | Quality / compatibility / release | Install the exact candidate outside checkout, test dependency closure and chosen support matrix, then exercise compatible and refused upgrade paths. M3 evidence; M6 release decision. |
| F15 — operations and real value | Product goal retained; no production, representative workload or real pilot is established. | Product / domain / operations | A real owner-approved workflow and operator evidence on representative data with recovery/stop criteria; synthetic fixtures do not satisfy this oracle. M5 pilot; M6 readiness. |

### C01–C12 core trace and assignment

No core objective is downgraded because a current profile lacks evidence. C01–C08 and C10–C12 remain foundational semantics; C09 must be selected and specified in M1, then implemented and proven through concrete types in M2–M3. Detailed cases and current evidence remain in the [S12 core trace](../../sprint-plans/sprint-12.md#core-trace) and [T01 ledger](../../product-readiness.md#ma-tran-core-ontology).

| Core claim | Profile disposition | Contract owner / task | Runtime proof milestone |
| --- | --- | --- | --- |
| C01 Object / typed instance | Core retained; definition, projected row and resolved object remain distinct. | Framework + host; T04 | M2.2/M3 |
| C02 Property / type / metadata | Core retained; required, nullable, absent and denied remain distinct; descriptive metadata is not enforcement. | Framework + security/host; T04 | M2.2/M3 |
| C03 Definition identity/version | Core retained; exact logical identity/version and ownership, not class/table name or `latest`. | Author + compatibility; T05 | M2.1/M3 |
| C04 Instance key/state revision | Host provisions stable keys never reused after retirement; identity is separate from state revision. | Data/host; T05 | M2.2/M3 |
| C05 Link/cardinality/integrity | Each used Link declares direction/cardinality; reverse/association semantics are explicit when needed; no inferred inverse or cascade. | Data + provider; T06 | M2.2/M3 |
| C06 Visibility/traversal | Core retained; positive governed traversal is required; refusal alone is insufficient. | Security + host/provider; T07 | M2.3/M3 |
| C07 ObjectRef / boundary | Long-lived workflows need durable host-resolvable identity; `VersionedRef` remains in-process and OMP handles short-lived/session-bound. | Consumer + security; T09 | M2.4/M3; external boundary M4 |
| C08 Value semantics | Pinned type/unit/precision govern comparisons when used; mismatches refuse; no implicit FX. | Author + data; T08 | M2.1/M3 |
| C09 Shared contract / polymorphism | Owner-selected version-pinned structural membership and one global mixed-type Inbox/query/Function with per-member authority and concrete refs/Actions; implementation remains open. | Consumer/contract/domain; T11 | M2.3/M3 |
| C10 Governed ObjectSet/query | Core set semantics retained; `ObjectSet` builder, unbounded postfilter and general federation are not inferred. | Consumer + engine/provider; T10 | M2.3/M3 |
| C11 Evolution/compatibility | Exact trusted artifact/dependency pins; pending closure retained; additive B1 behavior preserved; rollback changes default only with no schema/audit rewind. | Compatibility/release; T13 | M2.4/M3; release M6 |
| C12 Logical/physical mapping | Core portability contract retained; host mapping and capability proof are explicit. | Provider/host; T12 | M2.2/M3 |

### M3 lane recommendation and later milestones

M3 starts with the owner-selected SQLite initial profile, reported separately for primary and FIELD-remapped layouts, and one explicit non-lane. PostgreSQL is an optional experimental evaluation, not required for the first profile or for the M3 baseline. Run the proposed module-path, result/error, redaction and `UNKNOWN` case oracles above as an in-process overlay of the SQLite lane, not as a new backend or support lane. These lanes remain design/evidence plans, not approval of product support.

| Lane | Candidate, environment and actor | Required observation |
| --- | --- | --- |
| SQLite product-path baseline | Build/pin the exact candidate wheel, install outside checkout, and run on CPython 3.13.17 / Windows 11 as the reproducible evidence anchor; host provisions a file-backed primary and FIELD-remapped layout. | Same domain and unchanged consumer exercise the curated imports and their positive/refusal/result oracles, plus the selected C/F path, wrong identity/ref, denied/revoked authority, mapping drift, stale write and transaction refusal. Cover diagnostic redaction and same-key `UNKNOWN` reconciliation. An independent observer confirms no unauthorized data or partial writes. This is not a broader Windows/Python compatibility matrix. |
| PostgreSQL D5 evaluation | Install the exact candidate plus the optional `postgres` extra; use PostgreSQL 16.9 / psycopg 3.3.9 with host-managed schema, mapping, connection, writer/reader roles and secret. Use isolated synthetic data and an independent observer. | Run only explicitly selected capabilities and fail closed on unselected/missing prerequisites, read-only/split session, wrong catalog or stale mapping. For any compatibility claim, add distinct installed B1/B2 PostgreSQL artifacts and the full unchanged-consumer A2 surface; the 190-check artifact-gap run is approval/atomic/migration only. No SQLite fallback. |
| External-process integration | Not an M3 backend lane. Choose a real consumer and host boundary first under D12-05. | M4 must exercise that consumer through the host-authenticated boundary; do not substitute a mocked call, serialized `VersionedRef` or transcript for a real integration. |

The recorded candidate anchor is CPython 3.13.17 / Windows 11 / PostgreSQL 16.9 / psycopg 3.3.9, with wheel version/digest separately recorded per run. It is an evidence reproduction point only; the owner must approve supported OS/runtime/dependency combinations before a support claim. M2.1–M2.4 implement the selected contract seams. M3 verifies those candidate lanes. M4 connects a real host, app/automation/AI consumer and receiver where selected. M5 remains a controlled real-world pilot requiring data, authority, owner and stop criteria. M6 remains a distinct release-readiness and GO/NO-GO decision. M5/M6 are not proven or authorized by this profile.

### Historical D12-01 recommendation and tradeoffs

This paragraph preserves the earlier recommendation snapshot; the owner-approved profile disposition in §D12 below supersedes it where they differ. The initial profile is now embedded Python + SQLite with a multi-backend design; PostgreSQL remains an optional experimental evaluation, not a mandatory lane. CPython 3.13.17 / Windows 11 is an evidence anchor, not a support matrix. Exact imports, error/API versions, OS/runtime support, production and release remain open.

### D12 owner dispositions and remaining boundaries

The dated [owner decision](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts) supersedes the recommendation statuses below for the selected semantics. Approval constrains design; it does not establish implementation, provider support or production readiness.

| Decision | Owner-approved semantics | Remaining / not implied |
| --- | --- | --- |
| D12-01 — product/host | Embedded Python + SQLite is the initial profile; design provider contracts for multiple backends. PostgreSQL is optional, not required for the first profile. | Exact public imports/API/error versions, support matrix, production and release authorization. |
| D12-02 — domain/data | Host-provisioned stable keys are never reused after retirement; retirement/purge are explicit without implicit cascade; Link direction/cardinality and needed reverse/association are declared; writable derived values enforce source/freshness; comparisons respect pinned unit/currency when used. | Per-domain bounds, API/metadata, exact purge mechanism, retention duration and runtime implementation. |
| D12-03 — security/host | Host identity/authority fails closed; Function and Action share one host-owned authorization contract with separate permissions, live checks and Action commit reauthorization; audit export is separately controlled. Handlers are trusted in-process Python. | Concrete IAM, numeric freshness/revocation SLA, production audit policy, or sandbox/isolation. |
| D12-04 — shared contract | Exact version-pinned structural membership; one global mixed-type Inbox query/page/count/cursor and read-only Function; per-member authority; concrete refs/Actions. | Exact public authoring API/version and runtime/provider conformance. |
| D12-05 — process boundary | Long-lived workflows must resolve durable exact identity through the host across process/host restart. OMP handles remain short-lived/session-bound and are not durable refs. | Exact representation/API/version, integrity/audience envelope and transport-independent wire format. |
| D12-06 — compatibility/release/ops | Pending workflows retain exact trusted artifact/dependency pins; additive changes preserve B1 behavior; rollback changes the default only, without schema/audit rewind. | Fixed retention/deprecation window, SLO, pilot authorization, product support and production/release authorization. |

### Non-claims

- The candidate profile is not D12-01 approval, a support matrix, a production profile, a release decision or a runtime PASS.
- D5 authorizes only bounded PostgreSQL evaluation. It does not authorize general PostgreSQL support, relay delivery, all OS/runtime versions, compatibility on every artifact pair or production use.
- `codology 0.1.0` and the `0.1.2`/`0.1.3` rehearsal wheels are evidence artifacts, not supported release versions.
- Local synthetic authority, observer data and recovery rehearsals do not establish real-user governance, production telemetry, real destination delivery or operator readiness.
- Missing evidence is `not evaluated`; only an observed scoped refusal is `unsupported`. Deferred/research items remain in F/C trace and are not converted to original non-goals.

## Archived Sprint 7 proposal

The following original Sprint 7 proposal is retained for history and source trace only. Its profile, evidence labels, scope tables and open-decision status predate S8–S11 and are superseded wherever they conflict with the current recommendation and [T01 readiness ledger](../../product-readiness.md). Do not use it as current backend evidence or owner approval.


## 1. Cách đọc tài liệu

### 1.1 Trạng thái bằng chứng và trạng thái cam kết là hai trục khác nhau

| Nhãn bằng chứng | Nghĩa | Không được suy ra |
| --- | --- | --- |
| **Static** | Có khai báo, primitive, snapshot, hợp đồng hoặc manifest trong source/tài liệu | Chưa chứng minh hành vi runtime |
| **Local** | Có hành vi và test/review trên host + SQLite cụ thể | Không ngoại suy sang backend, OS, process hay workload khác |
| **Not demonstrated** | Không tìm thấy bằng chứng tương ứng trong source/test/hồ sơ đã đối chiếu | Không đồng nghĩa không thể làm hoặc non-goal |
| **Research** | Semantics hoặc hình thức API chưa được quyết định | Không được biến thành non-goal khi chưa có quyết định owner |

| Mức cam kết đề xuất | Nghĩa | Hệ quả nếu owner chấp thuận |
| --- | --- | --- |
| **M — bắt buộc** | Thuộc profile hỗ trợ đầu tiên; thiếu năng lực này thì profile không đạt | Phải có ca thành công và ca bác bỏ trên profile đã công bố trước khi quảng bá |
| **O — tùy chọn có điều kiện** | Có thể có theo provider/host; khi thiếu phải fail closed và được ghi rõ | Không dùng để che khoảng trống của mức M |
| **D — hoãn có lý do** | Vẫn nằm trong mục tiêu gốc; chưa thuộc profile đầu tiên | Cần trigger xem lại và sprint tạo bằng chứng; không xóa khỏi F/C-ID |
| **R — nghiên cứu** | Chưa chọn semantics/API; owner quyết định theo use case | Không được tính là đã hỗ trợ, không được coi là non-goal |
| **N — non-goal gốc** | Nằm ngoài phạm vi theo [§12](../../official/03-scope-and-product-positioning.md#sec-12) | Không trở thành yêu cầu thiếu sót; thay đổi cần quyết định owner mới |

Ba trạng thái **profile không hỗ trợ**, **hoãn có trigger** và **non-goal** không được gộp. Một mục bị hoãn vẫn giữ nguyên trong [ma trận F/C](../../product-readiness.md); nó chỉ không thuộc profile được công bố ở giai đoạn này.

### 1.2 Baseline không đổi

Profile kế thừa [implementation baseline](implementation-baseline.md) và kết quả Sprint 1–6:

- Python class-based, package `codology`, `src/` layout, CPython 3.13.
- Engine nhúng, registry/snapshot trong tiến trình, version tường minh.
- Provider đã chạy được: SQLite file-backed. Chưa có backend thứ hai đã kiểm chứng; hai miền mẫu không phải hai backend.
- Host cấp `Principal`, `ReadGrant` và approval authority; chưa có tích hợp IAM/PKI thật.
- Effect giao qua relay local at-least-once; chưa có broker hay đích ngoài DB local.
- Không có server, HTTP/SDK/MCP, workflow platform hoặc publish pipeline.

Các điểm này là **điều kiện của đề xuất**, không phải tuyên bố sản phẩm đã sẵn sàng.

### 1.3 Profile môi trường đề xuất P0

| Thuộc tính | P0 — đề xuất "profile hỗ trợ đầu tiên" | Chưa thuộc P0 |
| --- | --- | --- |
| Runtime | CPython 3.13.x trên OS của host, một process | Đa process/đa writer, failover, Python/OS khác chưa kiểm |
| Cài đặt | Package từ checkout (editable) như bàn giao S6 | Wheel/sdist cài ngoài checkout, kênh phân phối, CI release |
| Backend | SQLite file-backed, một enlisted session vật lý | Mọi DB/driver khác, read-only hoặc split-session ngoài ca từ chối |
| Identity | Host dựng `Principal`/`ReadGrant`/approval authority trong mã host | IAM/PKI/OIDC, revocation/freshness từ provider thật |
| Transport | Gọi hàm Python in-process | HTTP, REST/GraphQL, SDK sinh tự động, MCP, remote engine |
| Effect | Outbox cùng transaction + relay local, dedup ở receiver SQLite | Broker, đích ngoài DB, exactly-once, multi-worker claim |
| Vận hành | Test/CI local, log/ledger do test đọc | Staging/pilot, backup/restore rehearsal, SLO, on-call |
| Dữ liệu | Fixture và DB scratch dưới `.tmp/` | Dữ liệu thật, multi-tenant SaaS, compliance regime |

P0 là **đề xuất thu hẹp để có thể chứng minh**, không phải sản phẩm cuối. Việc chọn P0 hay mở rộng nó thuộc owner; chi tiết ma trận Python/OS/dependency/backend do S7-T4 đề xuất.

## 2. Bảng profile theo vai

### 2.1 Author — người định nghĩa business layer

| Concern | ID truy vết | Người dùng / ca đích | Vòng đời | Bề mặt thuộc cam kết (đề xuất) | Mức | Bằng chứng hiện tại | Giới hạn / non-claim | Cách chứng minh + sprint |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Khai báo có kiểu | F01, C01/C02/C05/C07/C08 | Developer Python của host; thêm object/action/function/effect cho miền mới | Viết module → import | `Module`, `ObjectType`, `Value`, `Link`, `ObjectRef`, `Action`, `Function`, `Effect`, approval predicate trong `codology.declarations` | M | Static: primitive bất biến, kiểm tra handler signature; ví dụ Procurement/Finance và break-glass | Chưa có syntax/API final cho mọi metadata nâng cao; không có schema runtime | Test declaration/link hiện có; ca author độc lập đã chạy S6-T2 |
| Load / Link / Snapshot | F01/F02, C03 | Author và CI của host | Import → `load` → `link` → `snapshot` | `load`, `link`, `snapshot`, lỗi `LoadError`/`LinkError`/`NotExported`/`HandlerMismatch` | M | Local: integration tests, snapshot bất biến, lookup identity/version | Không phát hiện truy cập ẩn trong thân handler; chưa có diagnostics cho mọi lỗi metadata | Bộ test hiện có + fixture invalid; S9–S10 theo từng C-ID |
| Pin manifest | F06/F12, C03/C11 | Author/host cần chạy đúng revision đã publish | `pin_manifest` → lưu → `resolve_manifest` | `pin_manifest`, `resolve_manifest`, `encode_manifest`/`decode_manifest`, `manifest_digest` | M | Local: manifest tests ghim revision/digest, từ chối thiếu/sai/closure khác | Chưa có publish artifact bất biến, semantic diff hay migration | Test manifest hiện có; S10 artifact lifecycle |
| Chẩn đoán tĩnh | F01/F11 | Author cần biết sai ở đâu trước khi chạy | Link/binding | Exception có kiểu và thông điệp | M | Static + local: lỗi Load/Link/binding | Chưa có tooling inspect/graph/CLI author riêng; CLI S6 là consumer | Author guide + S6-T2 walkthrough; S10 workflow author |
| Test kit / inspect | F11 | Author cần kiểm miền mới không hiểu internals | Test → inspect snapshot | Chưa có bề mặt riêng | D | Not demonstrated | Không có test kit, generator hay visual editor | Trigger: author ngoài nhóm cần dùng; S13 DX |
| Versioning / publish | F12, C03/C11 | Author công bố thay đổi an toàn | SemVer → diff → publish | `version` tường minh; quy tắc SemVer trong evolution contract | M (version); D (diff/publish) | Static design + local manifest pin | Chưa có semantic diff tooling, pipeline publish, compat consumer | S10; trigger theo use case release |
| Ngôn ngữ/authoring khác | F11 | Developer ngoài Python | — | — | R | Not demonstrated | TypeScript/AST compiler/IR riêng không bắt buộc | Chỉ khi có consumer/CI cần artifact khác tiến trình; owner quyết |

**Kết luận author:** cam kết đề xuất cho profile đầu là *author Python in-process, dùng đúng primitive + Load/Link/Snapshot/manifest*, không kèm author CLI, generator, UI hay đa ngôn ngữ.

### 2.2 Host — người vận hành engine trong hệ thống của mình

| Concern | ID truy vết | Người dùng / ca đích | Vòng đời | Bề mặt thuộc cam kết (đề xuất) | Mức | Bằng chứng hiện tại | Giới hạn / non-claim | Cách chứng minh + sprint |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Binding provider | F10, C12 | Host nối domain với DB/transaction | Khai báo `ResourceBinding` → `bind_action` → engine | `Provider`, `bind_action`, `Deployment`, `Capability`, `SessionPlan`, lỗi binding | M | Local: binding tests kiểm capability/enlistment; SQLite wiring chạy | Chưa chứng minh backend thứ hai, mapping field tùy ý, split-session bị từ chối trên driver thật | S8 conformance + adapter đối chứng (S7-T2) |
| Transaction vật lý | F05/F10, C12 | Host cần atomic/rollback/guard | `begin` → UoW → commit/rollback | `TransactionProvider`, `UnitOfWork`, `GuardedWrite`, `ApplyResult`, `StalePlan`, `CommitOutcomeUnknown` | M | Local: SQLite một transaction; rollback/guard/ambiguous commit có test | Không phải toàn bộ lịch concurrency; chưa có crash/failover/multi-writer | S8 trên provider thật, S11 recovery |
| Identity / policy | F08, C04 | Host xác thực người dùng, cấp quyền | Request → dựng principal/grant → engine kiểm live | `Principal`, `ReadGrant`, `ApprovalAuthorityProvider`, `live_authority` | M | Local: host-coded principals/grants; deny/self-approval/tenant scope có test | Không có IAM thật, revocation/freshness từ provider, hay sandbox handler | S7-T3 trust model; S8 tích hợp thật; S9/S12 cửa mới |
| Bền vững execution | F05/F06/F09 | Host giữ ledger, awaiting, outbox | invoke → ledger/awaiting/outbox → resume | `LedgerProvider`, `RequestScope`, `AwaitingExecution`, `OutboxUnitOfWork` | M | Local: SQLite ledger/awaiting/outbox cùng transaction hoặc tách đúng chỗ | Retention/prune, backup/restore và nhiều worker chưa chứng minh | S11; chính sách retention S7-T6 |
| Effect delivery | F07 | Host giao thông báo sau commit | outbox → relay → receiver | `deliver_committed`, `read_effect_status`, `RelayStore`, `LocalReceiver` | O (local relay), D (đích ngoài) | Local: relay at-least-once + dedup SQLite | Không có broker, ACK thật, redrive vận hành hay exactly-once | S11; trigger khi có đích ngoài |
| Vận hành / quan sát | F15 | Host chạy staging/pilot | Deploy → observe → recover | Chưa có runbook/telemetry chuẩn | D | Not demonstrated | Không có capacity, on-call, backup/restore rehearsal, SLO | S7-T6 + S11; S12 pilot |
| Topology | F10/F15 | Host chọn embedded/single process | — | Engine nhúng, không cần server Codology | M | Local single process | Distributed engine/central server là non-goal gốc | Giữ non-goal trừ khi owner đổi |

**Kết luận host:** cam kết đề xuất là *host sở hữu dữ liệu, IAM, deployment; framework sở hữu semantics và kiểm tra tại cửa engine*. Host-coded principal trong P0 không phải mô hình xác thực production.

### 2.3 Consumer — ba loại người gọi dùng chung một hợp đồng

| Concern | ID truy vết | Consumer / ca đích | Vòng đời | Bề mặt thuộc cam kết (đề xuất) | Mức | Bằng chứng hiện tại | Giới hạn / non-claim | Cách chứng minh + sprint |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Query có governance | F03/F08, C06/C10 | Web app render danh sách; CLI/automation lấy trang; AI tool đọc | authorize → predicate → page/count | `query`, `QueryRequest`, `QueryPage`, `QueryRow`, `ReadGrant`, `UnsupportedSecureQuery` | M | Local: tenant/scope trước page/count, pushdown hữu hạn, cursor; traversal bị từ chối | Chưa có traversal `navigable` thành công, property-level access, aggregate ngoài count, federation | S9; C06/C10; refusal SQLite là hồi quy, không thay ca traversal |
| Row → ref | F03/F05, C07 | App cần handle để invoke | `row.as_ref()` | `VersionedRef` mang type + definition version + key + instance revision; `is_issued_ref` | M | Local: ref tests, sai type/scope/stale bị từ chối | Chưa có public wire ref; ref không cấp quyền | S9; C07 (S7-T12) |
| Invoke action | F05, C01/C02/C07/C12 | Web/CLI/AI ghi qua một cửa | authorize → resolve → handler → revalidate → commit | `invoke`, `ActionResult`, `AttemptOutcome`, `ExecutionRecord`; import hiện tại `codology.actions.engine` | M | Local: success/deny/stale/key misuse/UNKNOWN trên SQLite | Chưa có backend thật/multi-writer/failover; chưa có public SDK | S8; S9 cho Function; S11 recovery |
| Approval callback | F06/F08 | Màn hình duyệt; agent chỉ khi là approver | approve/reject → decision record → resume | `approve`, `reject`, `DecisionResult`, `RequiredApproval` | M | Local: deny/duplicate/reapproval/expiry/self-approval | Chưa có workflow platform hay escalation scheduler | S11; S7-T6 ownership |
| Reconcile / replay | F05/F06 | Automation sau timeout; app tra kết quả | `reconcile` theo key/execution_id | `reconcile` (`codology.actions.results`, re-export `codology.actions.engine`), ledger lookup | M | Local: replay cùng key + intent, `reconcile` sau timeout | Chưa chứng minh trên provider/commit mơ hồ thật | S11; S8 ambiguous commit |
| Effect status | F07/F09 | Consumer hiển thị giao thông báo | `read_effect_status` | `read_effect_status`, `EffectState`/`EffectStatus` | O (local) | Local: effect read tách quyền | Không hứa exactly-once; chưa có đích ngoài | S11 nếu thuộc profile |
| Envelope lỗi | F08/F09/F13 | Cả ba consumer | Mọi lần gọi | Mã `DENIED`/`REJECTED`/`StalePlan`/`UNKNOWN`, `UnsupportedSecureQuery`, `NoSharedTransaction` | M | Static contract + local tests | Chưa versioned error schema, chưa redaction đầy đủ | S7-T3/S7-T4; S9 error tests |
| Transport / SDK / MCP | F02/F13 | AI agent, app ngoài tiến trình | Discover → validate → invoke | Chưa có | R | Not demonstrated; contract §1.1 mô tả AI/MCP như định hướng | MCP/HTTP/SDK sinh tự động không mặc định; remote engine là lựa chọn, không phải yêu cầu | S12 sau F02/F08/F12; owner chọn use case |
| AI discovery | F02/F13 | AI tool có quyền | Introspect → tool call | Chưa có bề mặt introspection/export | D | Not demonstrated | Không dựa vào prompt để phân quyền; không bắt buộc JSON/IR riêng | S10 metadata, S12 AI consumer |

**Kết luận consumer:** ba loại consumer dùng chung `query → row → ref → invoke` và cùng cửa policy. Profile đầu tiên cam kết đường **in-process Python**; HTTP/SDK/MCP là lựa chọn mở, không phải điều kiện để profile đạt.

## 3. Bề mặt API thuộc cam kết

### 3.1 Đường import hiện tại

Bề mặt dưới đây là **đề xuất cam kết theo module path đang có**, không phải tuyên bố facade đã ổn định. Kiểm tra source cho thấy `invoke`/`reconcile` không được re-export ở `codology.__init__`; consumer mẫu import từ `codology.actions.engine` và `codology.actions.results` ([CLI](../../../examples/purchase_order_cli/__main__.py), [atomic approval consumer](../../../examples/atomic_approval/consumer.py)). Việc thêm facade cấp package là quyết định riêng (D2).

| Nhóm bề mặt | ID truy vết | Module / tên hiện có | Trạng thái | Cam kết đề xuất | Ghi chú |
| --- | --- | --- | --- | --- | --- |
| Declaration | F01/F11, C01–C09 | `codology.declarations`: `Module`, `ObjectType`, `Value`, `Link`, `ObjectRef`, `Action`, `Function`, `Effect`, approval predicate | Static + local | M — nhưng chỉ các tên đã publish trong author guide | Không cam kết mọi helper nội bộ |
| Static pipeline | F01/F02, C03 | `codology`: `load`, `link`, `snapshot`; lỗi Load/Link | Local | M | Snapshot lookup theo identity/version |
| Manifest | F06/F12, C11 | `codology`: `pin_manifest`, `resolve_manifest`, `encode_manifest`, `decode_manifest`, `manifest_digest` | Local | M | Pin revision/digest; bytes bất biến chưa có publish pipeline |
| Binding | F05/F10, C12 | `codology`: `bind_action`, `Deployment`, `Provider`, `Capability`, lỗi binding | Local (SQLite) | M trên P0 | Capability thiếu/read-only fail closed |
| Query | F03/F08, C06/C10 | `codology`: `query`, `QueryRequest`, `QueryPage`, `QueryRow`, `VersionedRef`, `Principal`, `ReadGrant` | Local | M | Traversal `navigable` là mục tiêu S9, chưa đạt |
| Invoke | F05, C01/C02/C07/C12 | `codology.actions.engine`: `invoke`, `HandlerCtx`, `ResolvedObject`, `ActionResult` | Local | M | Chưa export ở package root; đường import hiện tại thuộc cam kết |
| Decision | F06/F08 | `codology`: `approve`, `reject`; `codology.actions.decision`: `DecisionResult`, `ApprovalAuthority` | Local | M | Callback authority tách request authority |
| Resume / reconcile | F05/F06 | `codology.actions.resume`: `resume`, `reconcile_execution`; `codology.actions.results`: `reconcile` | Local | M | Resume trên manifest đã ghim + revalidate live |
| Ports | F10, C12 | `codology.actions.ports`: `TransactionProvider`, `UnitOfWork`, `GuardedWrite`, `ApplyResult` | Local | M — extension point | Adapter tự viết phải giữ semantics, không chỉ chữ ký |
| Adapter tham chiếu | F10, C12 | `codology.adapters.sqlite.provider`: `SQLiteProvider`, `ResourceBinding` | Local | M trên P0; O ngoài P0 | Schema bảng SQLite **không** thuộc public contract |
| Relay | F07 | `codology`: `deliver_committed`, `read_effect_status`, `RelayStore`, `LocalReceiver` | Local | O — local relay | Đích ngoài DB là D |
| Kết quả | F05/F06/F09 | `codology.actions.results`: `ExecutionRecord`, `AttemptOutcome`, `reconcile`; `codology.actions.engine`: `ActionResult`, `reconcile` (re-export) | Local | M | Các tên này **không** được re-export ở `codology.__init__`; đường module thuộc cam kết, facade là D2 |
| Internal | — | Module bắt đầu `_`, helper không có trong author/consumer guide, schema vật lý | — | Không cam kết | Có thể đổi không báo trước |

### 3.2 Vòng đời definition và instance

| Vòng đời | Trạng thái | Ai chuyển | Bằng chứng | Điều chưa có |
| --- | --- | --- | --- | --- |
| Definition | `declared` (import) → `loaded` → `linked` → `snapshot` → `pinned` trong manifest | Author/host | Local: load/link/snapshot/manifest tests | `published`, `deprecated`, `retired`, migration |
| Instance | `row` → `ref` → `resolved` (trong handler) → `mutation` → `commit` | Engine | Local: query/invoke tests | Object handle bền/live ngoài handler; state mode materialized |
| Execution | `attempt` → `AWAITING_APPROVAL` → `COMMITTED`/`REJECTED`/`FAILED`; `UNKNOWN` là trạng thái của caller | Engine | Local: ledger/decision/resume tests | Replay/retention qua deploy nhiều worker; audit đầy đủ |
| Effect | `PENDING` → `PENDING_RETRY`/`DELIVERED`/`FAILED`, tách khỏi `execution.status` | Relay/host | Local: outbox/relay tests | Broker/ACK thật; redrive vận hành |

## 4. Đối chiếu F01–F15 — không mất mục tiêu

Mọi hàng dưới đây giữ nguyên mục tiêu gốc; cột **Mức** là đề xuất cho profile đầu tiên, không phải quyết định owner và không xóa mục tiêu khỏi sprint sau. F14/F15 vốn đã là **đề xuất cụ thể hóa** trong ma trận, không phải yêu cầu mới đã duyệt.

| ID | Mục tiêu (rút gọn) | Bề mặt / capability | Mức | Bằng chứng hiện tại | Môi trường + giới hạn | Cách chứng minh + sprint |
| --- | --- | --- | --- | --- | --- | --- |
| F01 | Meta-model có kiểu, module sở hữu/export | Declarations + Load/Link/Snapshot | M | Static + local một phần: graph Procurement/Finance, break-glass; chưa phải toàn bộ schema | P0; chưa chứng minh mọi semantics C01–C09 | Fixture conformance theo C-ID; S9–S10 |
| F02 | Registry và introspection có version | `snapshot`, lookup identity/version | M (local); D (external introspection) | Static/local: snapshot bất biến, lookup chính xác | In-process; chưa có export versioned, visibility theo quyền, schema ổn định | S10 metadata; S12 discovery theo quyền |
| F03 | Object resolve/query có governance | `query` + provider resolve | M | Local: tenant/scope trước page/count, ref có type/version, từ chối query không hỗ trợ | SQLite; **traversal `navigable` bị từ chối**, không có nhánh trả kết quả traversal | S8 biên provider; S9 mở từng capability; C06/C07/C10 |
| F04 | Function có ngữ nghĩa đọc, khác Action | Declaration `Function`; public invocation chưa kiểm chứng | M (declaration); D (public invocation) | Static: declaration/metadata/dependency; không thấy invocation tương đương Action | Chưa có policy cửa invoke Function, provenance, pure/read contract | S9 sau biên principal/read provider |
| F05 | Action kiểm tra nghiệp vụ + ghi nguyên tử | `invoke`, binding, SQLite UoW | M trên P0 | Local: `query → ref → invoke`, guarded write, rollback, ledger cùng commit, `UNKNOWN` | Hai miền local, interleaving xác định; chưa có multi-process/failover/crash | S8 provider thật; negative split-session/stale/guard; S11 recovery |
| F06 | Approval, retry/replay, tiến độ bền | `approve`/`reject`/`resume`/`reconcile`, ledger/awaiting | M trên P0 | Local: chờ không giữ transaction, resume theo manifest ghim, reapproval, replay cùng key+intent | Retention/prune, multi-worker, deploy/restart chưa chứng minh | S10 artifact lifecycle; S11 durability/recovery |
| F07 | Effect sau commit, không chạy lại nghiệp vụ | Outbox + relay + effect status | O (local relay); D (external target) | Local: outbox cùng transaction, relay at-least-once, dedup SQLite | Chưa có broker/đích ngoài; ownership vận hành, redrive chưa có | S11 sau S8; S12 pilot nếu thuộc profile |
| F08 | Governance là đặc tính của engine | Principal/ReadGrant/authority tại query/invoke/callback | M | Local: scope read/invoke, delegation hẹp, callback deny không kết thúc execution | Host-coded identity; chưa có auth thật, freshness/revocation, redaction, threat model adapter/handler | S7-T3 trust model; S8 identity/policy thật; S9/S12 |
| F09 | Audit và provenance | Ledger/decision/effect records | M (records hiện có); D (audit toàn cửa) | Local: execution/request ledger, decision audit, effect state | Chưa đủ suy ra audit mọi cửa/attempt; chưa có schema/export/retention | S7 chốt an toàn dữ liệu; S11 audit/vận hành |
| F10 | Thay adapter không thay domain | Ports + binding + conformance | M (mục tiêu S8); chưa đạt | Local: ports/binding, SQLite file-backed; thí nghiệm khác cũng SQLite | Chưa có suite conformance tái dùng, backend ngoài SQLite, read/write tương đương | S7-T2 chọn backend; S8 chứng minh substitution trước khi quảng bá |
| F11 | DX author → validate/test/inspect | Author guide, Load/Link diagnostics | M (docs/diagnostics); D (tooling/test kit) | Static + local: author guide, author độc lập S6-T2, runtime miền 2 | CLI S6 là consumer; chưa có author CLI/test kit/API docs đầy đủ | S7-T4 quality baseline; S10 workflow; S13 DX |
| F12 | Sửa một lần, công bố an toàn | SemVer + manifest pin/digest | M (pin); D (diff/publish/compat) | Static + local: bảng SemVer, pin revision/digest fail closed | Chưa có semantic diff tooling, publish immutable, consumer/backend migration | S10; S11 recovery với artifact |
| F13 | Contract dùng chung app/automation/người/AI | Cùng `invoke`/`approve`/`reconcile`; CLI + app mẫu | M (Python app + CLI); D (AI/MCP) | Local: Python sample + CLI dùng cùng action version; break-glass | Chưa có app ngoài ví dụ, versioned schema/refs/errors, AI discover→invoke thật | S12 sau F02/F08/F12; MCP là lựa chọn |
| F14 | Sản phẩm cài/nâng cấp được, có hỗ trợ (**đề xuất**) | pyproject/wheel config, support matrix, release | M (mục tiêu release); chưa đạt | Local: editable install, package 0.1.0; 22 lỗi Pyright strict toàn repo từ trước, scoped xanh; review S6-T5 không chạy full pytest | Chưa có wheel/sdist publish + cài sạch ngoài checkout, CI, security policy, kênh, license, support | S7-T4 policy/quality; S10 artifact; S13 release candidate |
| F15 | Vận hành và chứng minh giá trị thực (**đề xuất**) | Staging/pilot, observability, runbook, đo North Star | D cho P0; M cho trước release | Local: hai lát cắt, failure hữu hạn; không có benchmark/production | Không có hồ sơ production, workload đại diện, on-call/ownership | S7-T5 protocol + T6 trách nhiệm; S11 vận hành; S12 pilot; S13 tổng hợp |

**Không mục tiêu nào bị xóa.** F01–F15 đều còn trong trace; F04/F07/F14/F15 và các phần AI/MCP của F13 được đánh **D/O** cho profile đầu tiên nhưng vẫn giữ sprint tạo bằng chứng. F14/F15 giữ nhãn "đề xuất" như ma trận gốc.

## 5. Định hướng core C01–C12

### 5.1 Vai trò trong phạm vi sản phẩm

Objects, Links, Actions và governance là nền tảng theo [§67](../../official/14-research-questions.md#sec-67). `ObjectType` không phải Object đã resolve hay table; typed declaration và Link graph không phải enforcement runtime. Vì vậy C01–C12 dưới đây **không phải danh sách tính năng tùy chọn ngang hàng**, nhưng cũng không phải tất cả đều first-class/API ngay.

| ID | Khái niệm | Vai trò đề xuất | Bằng chứng nền | Định hướng của T1 | Task quyết định semantics | Sprint bằng chứng runtime |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | Object / `ObjectType` | Nền tảng — semantics bắt buộc | `ObjectType` là definition bất biến; query trả `QueryRow`, invoke resolve `ResolvedObject` | Phân tầng primitive/definition/instance thuộc S7-T8; T1 chỉ chốt rằng Object có kiểu tại read/handler boundary thuộc profile, không đổi thành raw row API | T8 | S9 |
| C02 | Property / type / metadata | Nền tảng — semantics bắt buộc | Annotation map tĩnh; scalar/`MinorMoney` trên query/write cụ thể | Bảng supported/enforced/deferred thuộc T9; T1 loại trừ việc coi SQLite column mapping là property contract | T9 | S9 |
| C03 | Definition identity/version | Nền tảng — semantics bắt buộc | identity/version tường minh, owner/export, lookup version | Grammar/namespace/version public thuộc T10; không suy từ class/file/table | T10 | S9–S10 |
| C04 | Instance identity / state revision | Nền tảng — semantics bắt buộc | Resolve SQLite dùng definition version, key cột, tenant/scope; instance version là revision của state | Canonical key, uniqueness scope, ai cấp/ánh xạ thuộc T11; composite/global key là quyết định riêng | T11 | S8–S9 |
| C05 | Link quan hệ / cardinality / mapping | Nền tảng — semantics bắt buộc | `Link` giữ target, `one`/`many`, `navigable`/`internal`; `LinkBinding` chưa phải runtime join | Hướng, optionality, inverse, referential integrity thuộc T14; T1 giữ Link là nền tảng, không hạ thành khai báo | T14 | S8–S9 |
| C06 | Link visibility / traversal | Nền tảng — semantics bắt buộc, **không thay bằng refusal** | Export giữa module tách `internal`/`navigable`; SQLite từ chối **cả `navigable`** | Đích S9: một traversal thật có governance trên adapter đã conformance; SQLite refusal là hồi quy an toàn, không phải ca thành công | T15 | S9 |
| C07 | `ObjectRef` | Nền tảng — semantics bắt buộc | `ObjectRef[T]` là spec; `VersionedRef` mang type/version/key/revision, không cấp quyền | In-process shape thuộc T12; public wire ref là lựa chọn riêng, không mặc định | T12 | S9 (compat S10) |
| C08 | `Value` / ValueType | Nền tảng — tập tối thiểu | `Value` không lifecycle; `MinorMoney` → SQLite, predicate chính xác | Tập type/metadata/codec tối thiểu thuộc T13; FX/unit conversion là lựa chọn riêng | T13 | S9 |
| C09 | Interface / polymorphism | **Nghiên cứu / lựa chọn** | Không có primitive/conformance/runtime polymorphic query | Owner chọn chưa hỗ trợ hoặc chọn use case; T16 đề xuất, T1 không mặc định first-class | T16 | Chỉ S9–S10 nếu được chọn |
| C10 | ObjectSet / query | Nền tảng — semantics tập logic | `QueryRequest`/`QueryPage` + `query`: predicate hữu hạn, pushdown, order/cursor, filtered count | ObjectSet first-class API không bắt buộc; federation/multi-source/aggregate tổng quát là lựa chọn | T17 | S9 |
| C11 | Schema evolution | Nền tảng — hợp đồng tiến hóa | SemVer/diff mẫu; manifest pin/digest fail closed | T19 tách definition/ref/artifact/data/binding; T1 coi compatibility là điều kiện release, chưa có bằng chứng | T19 | S10 |
| C12 | Logical-to-physical mapping | Nền tảng — semantics bắt buộc | `ResourceBinding` + wiring SQLite map identity/version/table/column/key/revision/tenant | Mức mapping thuộc T18; T1 loại trừ tuyên bố "thay DB" trước conformance S8 | T18 | S8 conformance, đọc S9 |

### 5.2 Nền tảng so với lựa chọn

**Nền tảng, không được hạ cấp:** Objects có kiểu (C01), property/type/metadata tối thiểu (C02), identity definition/instance (C03/C04), Link relationship/cardinality (C05), visibility và **một traversal thật** (C06), ref không cấp quyền (C07), Value tối thiểu (C08), query có governance (C10), evolution (C11) và mapping (C12). Thiếu một trong các semantics này thì chưa thể công bố profile core.

**Lựa chọn có điều kiện, không mặc định:** Interface/polymorphism (C09); FX/unit conversion (C08); federation/multi-source/aggregate tổng quát (C10/C12); public wire ref (C07); composite/global identity (C04); MCP/HTTP/SDK/remote execution (F13, F02); structured IR/export độc lập; workflow platform/durable workflow provider. Các mục này cần use case và quyết định owner; không dùng chúng để đánh fail profile nếu owner chưa chọn.

**Non-goal gốc:** thay thế Foundry/ứng dụng host; xây database/warehouse/IAM/workflow platform/enterprise admin; bắt buộc RDF/graph database/central server; distributed engine ngay từ đầu; full AI agent framework. Provider dùng IAM/broker sẵn có, một app host HTTP hoặc export metadata **không** biến Codology thành platform.

## 6. Ngoài profile đầu tiên — lý do và trigger xem lại

| Mục | Trạng thái | Lý do không thuộc P0 | Vẫn nằm trong mục tiêu gốc | Trigger xem lại |
| --- | --- | --- | --- | --- |
| Interface/polymorphism (C09) | R | Chưa có use case và semantics structural/behavioral; Python inheritance không phải ontology contract | C09 và F01 | Owner chọn use case; S9–S10 nếu chọn |
| FX / unit conversion (C08) | R | Chỉ có `MinorMoney` cùng currency; chưa có nhu cầu đa tiền tệ/đơn vị được duyệt | C08/F05 | Ca nghiệp vụ thật cần quy đổi; quyết định riêng |
| Federation / multi-source / aggregate tổng quát (C10/C12) | R | SQLite một nguồn; chưa chứng minh pushdown/bounded pre-authorized ngoài count | C10/C12, F03 | Có nguồn thứ hai hoặc yêu cầu aggregate; sau conformance S8 |
| Public wire `ObjectRef` (C07) | R | Chưa có consumer ngoài tiến trình cần wire; in-process ref đủ cho P0 | C07 | Có SDK/HTTP consumer; round-trip + reject malformed |
| Composite/global identity (C04) | R | P0 dùng key cột + tenant/scope; chưa có multi-source/upstream resolution | C04 | Có nguồn định danh ngoài hoặc merger; owner chọn |
| MCP / HTTP / SDK / remote engine (F13) | R | Không cần cho Python in-process; không có consumer thật | F13, F02 | S12 khi có AI/app consumer; MCP là lựa chọn |
| External effect target (F07) | D | Chỉ có relay local + receiver SQLite; chưa có broker/đích thật | F07 | S11; có đích ngoài và ownership vận hành |
| Multi-process / failover / distributed engine (F05/F15) | D | Chưa có backend/driver và workload chứng minh; distributed engine là non-goal gốc | F05/F15 | S8 provider thật → S11 recovery; owner đổi non-goal nếu cần |
| Wheel/sdist publish + CI release (F14) | D | Mới có editable install; chưa có kênh, license, support process | F14 | S10 artifact; S13 release candidate |
| Author CLI / test kit / visual editor (F11) | D | Chưa có author ngoài nhóm cần; CLI S6 là consumer | F11 | S10/S13; trigger từ author thật |
| Staging/pilot/benchmark (F15) | D | Chưa có môi trường, workload, owner vận hành | F15 | S11–S13; owner chọn pilot |
| Non-SQLite backend (F10) | **Không phải non-goal; mục tiêu S8** | Chưa có adapter đối chứng, không được tuyên bố portability trước khi chứng minh | F10 | S7-T2 chọn; S8 conformance |

## 7. Quyết định owner cần chốt

Các quyết định dưới đây chặn Sprint 7 và các sprint phụ thuộc. Không mục nào được tự động coi là đã duyệt bởi tài liệu này; không dùng lựa chọn công nghệ hay ngưỡng số chưa duyệt để đánh fail một task.

| ID | Quyết định | Lựa chọn / đề xuất | Vì sao cần trước | Ảnh hưởng |
| --- | --- | --- | --- | --- |
| D1 | Use case và profile hỗ trợ đầu tiên | Chấp thuận P0 (SQLite, Python in-process, host-coded identity) hay mở rộng ngay | Xác định mọi claim M/O/D và môi trường chứng minh | S7-T2/T3/T4/T5/T6, S8–S9 |
| D2 | Bề mặt public thuộc cam kết | (a) giữ module path hiện tại; (b) thêm facade `codology` cho `invoke`/`reconcile`; (c) thu hẹp thêm | Author/consumer cần biết import nào ổn định | S7-T4, S10 compat, F11/F13 |
| D3 | Mức bắt buộc vs tùy chọn | Chấp thuận bảng F ở mục 4, hoặc chuyển mục cụ thể giữa M/O/D/R | Tránh biến khoảng trống thành non-goal hoặc ngược lại | Toàn bộ F/C, S8–S13 |
| D4 | Xác nhận ba trạng thái | Giữ non-goal gốc; giữ C09/FX/federation/MCP/public wire ref là **R**, không phải non-goal | Phân biệt "chưa hỗ trợ", "hoãn" và "ngoài phạm vi" | S7-T7 exit, roadmap |
| D5 | Core nền tảng | Giữ C01–C08, C10–C12 là semantics bắt buộc; không hạ Link/traversal thành khai báo hoặc chỉ kiểm refusal | Điều kiện mở S8–S9 | S7-T8–T19, S8–S10 |
| D6 | Consumer ưu tiên | Python app + CLI trước; AI/MCP sau S12 | Xác định proof đầu tiên và không mở rộng transport sớm | S7-T5, S12 |
| D7 | Gia nhập support matrix | P0 tạm thời cho đến khi S7-T4 chốt Python/OS/dependency/backend | Không tuyên bố hỗ trợ ngoài bằng chứng | S7-T4, F14 |

Các quyết định trust model (S7-T3), chất lượng/compatibility (S7-T4), protocol đo (S7-T5) và trách nhiệm vận hành (S7-T6) thuộc task tương ứng; T1 chỉ đặt ràng buộc đầu vào và không chốt thay.

## 8. Tự đối chiếu tiêu chí T1

| Tiêu chí | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Bảng profile cho author, host, consumers | §2.1, §2.2, §2.3 | Đề xuất, chờ review |
| Người dùng/ca đích, lifecycle, API thuộc cam kết | §1.3, §2, §3.1, §3.2 | Đề xuất, chờ review |
| Capability bắt buộc/tùy chọn | §1.1, §2, §4 | Đề xuất, chờ owner (D3) |
| Non-goals và nghiên cứu chưa chốt | §5.2, §6 | Đề xuất, chờ owner (D4) |
| F01–F15 không mất mục tiêu | §4 | Đủ 15 hàng; không xóa mục tiêu |
| Định hướng core C01–C12 | §5.1, §5.2 | Đủ 12 hàng; phân biệt nền tảng/lựa chọn |
| Tách claim/proposal khỏi bằng chứng và quyết định owner | §1.1, §4, §7 | Có nhãn từng hàng; không ghi PASS runtime |
| Không dùng ngưỡng/công nghệ chưa duyệt để đánh fail | §1.1, §7 | Không có ngưỡng số; P0 là đề xuất |

## 9. Non-claims

- Tài liệu này **không** chứng nhận runtime, production hay release; không thay review S6, không chấm PASS cho F/C-ID.
- Không có backend ngoài SQLite, IAM thật, HTTP/SDK/MCP, multi-process, broker hay publish pipeline được tuyên bố.
- Traversal `navigable` **chưa chạy**; từ chối của SQLite là hồi quy an toàn, không phải ca thành công.
- Các mức M/O/D/R và P0 là đề xuất; owner quyết định tại §7.
- Không có ngưỡng latency/throughput/coverage/SLO/retention nào được đặt trong tài liệu này.

## 10. Liên kết

- [Ma trận sẵn sàng F01–F15 và core C01–C12](../../product-readiness.md)
- [Sprint 7 — Hợp đồng sản phẩm và phương án kiểm chứng](../../sprint-plans/sprint-7.md)
- [Roadmap](../../PLAN.md)
- [Implementation Baseline](implementation-baseline.md)
- [Developer Contract](developer-contract.md) · [Consumer Contract](consumer-contract.md) · [Evolution & Cross-Domain](evolution-and-cross-domain.md)
- [Scope và Non-goals §12](../../official/03-scope-and-product-positioning.md#sec-12)
