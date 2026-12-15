# Cài artifact đã publish ngoài checkout

[← Tài liệu developer](README.md) · [Kênh artifact bất biến](artifact-channel.md) · [Build có provenance](artifact-build.md) · [Giới hạn bằng chứng](evidence-and-limits.md)

Trang này mô tả đường cài **non-editable** từ artifact đã pull qua [kênh thử nghiệm](artifact-channel.md), chạy bằng package đã cài thay vì source checkout. Đây là bàn giao thủ công cho host/author; không mở package index công khai, không ký artifact và không thay quyết định license hay hỗ trợ sản phẩm của owner.

## Điều kiện

- Artifact đã publish vào kênh nằm trong workspace và đã được kiểm byte/dependency closure theo [nguồn tin cậy riêng](artifact-channel.md#tin-cậy-tách-khỏi-payload). Digest không được lấy từ payload hay index kênh.
- Một checkout cô lập của revision đã kiểm và một môi trường **sibling** nằm ngoài checkout đó, cả hai đều trong workspace. Các lệnh cài/smoke chạy với `cwd` ngoài checkout và `PYTHONPATH` rỗng.
- Lock file đã ghim closure của extra được chọn. Wheel base import được mà không cần extra nào: root `codology` và `codology.declarations` không kéo module host/adapters, driver hay I/O. Extra `host` chỉ cần cho thao tác authority có Argon2id; SQLite host chạy với `[host]` không cần psycopg. Không có dependency runtime từ `dev`, `conformance/` hay `examples/`.

For the PostgreSQL product boundary, install the same wheel with the `host` and
`postgres` extras (`codology[host,postgres]`) in a second clean environment;
the SQLite-only host profile (`codology[host]`) needs no `psycopg`. The
`conformance/` tree stays a runner
fixture and is never a runtime requirement of the wheel. Endpoint, schema and
role values are explicit `PostgresHost` constructor inputs drawn from the
host's own config/secret store, never baked into the package or read from the
environment.

## Các bước

1. **Pull theo pin.** Dùng `codology.artifacts.channel.pull()` với `ArtifactRef` có version cụ thể, `ChannelPolicy` trỏ kênh trong workspace và `TrustPolicy` dựng từ evidence build + digest đáng tin ở ngoài kênh. Mọi thao tác với `latest`, digest sai, closure sai, provenance sai hoặc artifact bị đổi bị từ chối; `list_versions()` chỉ để khám phá, không resolve execution.
2. **Cài từ inventory đã nhận.** `admit_candidate()` lưu wheel đã kiểm trong thư mục riêng và tạo đúng một dòng hash cho từng wheel. `install_candidate()` xác nhận lại requirements và bytes, đòi hỏi đường env chưa tồn tại, rồi gọi `uv venv` mới và `uv pip install --no-index --no-build --require-hashes`. Không có package index, source build hay fallback sang dependency ambient.
3. **Kiểm child trước khi giao env.** Child chạy bằng Python trong env, `-I`, `cwd` consumer tách khỏi wheel inputs và env, không kế thừa `PYTHONPATH`, `PYTHONHOME`, `PYTHONUSERBASE` hay `VIRTUAL_ENV`, và tắt user site. Chỉ trả env khi `codology` import từ `site-packages` của chính env và toàn bộ inventory tên/version khớp wheel set đã nhận; lệch origin/inventory hoặc wheel đổi bytes làm cài đặt thất bại.
4. **Smoke công khai.** Từ `cwd` ngoài checkout, dùng bề mặt đã tài liệu hóa để validate một module, inspect graph theo author và chạy một query có policy trên SQLite thật kèm ca từ chối. Không import `examples/`, `conformance/`, `tests/` hay driver PostgreSQL cho đường này.
5. **Kiểm từ chối.** Digest sai hoặc thiếu, closure dependency sai và bytes artifact bị đổi phải bị chặn trước khi cài/import; sai hash hoặc inventory sửa sau admission cũng không giao env cho consumer.


The bounded durable-Action lab installs a real candidate wheel through the same
admission and isolation seams, stages its Procurement–Finance application
outside the checkout, and runs the issuer and resolver in separate processes.
Its independent, read-only oracle checks only the named SQLite standard-layout
commit and live-authority-revocation cases; this is evidence for that candidate,
not a general release or M3 compatibility claim.

The executable acceptance target is `tests/test_installed_durable_action.py`.
It requires explicit `CODOLOGY_CANDIDATE_WHEELHOUSE`,
`CODOLOGY_CANDIDATE_WHEEL`, and `CODOLOGY_CANDIDATE_TRUST_INPUT` inputs;
admission/install use only those local files and do not provision from a
package index during the test.

### Commit-outcome recovery lane

`tests/test_commit_outcome_recovery.py` reuses the installed
baseline/extended pair (`provisioned_pair`) on the FIELD-remapped
Procurement–Finance layout and judges every outcome through an
independent read-only observer. Deterministic named barriers inside the
child runner inject a crash before commit, a lost commit
acknowledgement after a real commit, and a park/release race between
two same-key workers; a separate reconcile phase returns the stored
result only under the correct tenant/principal/action/request key and
a live `execution.read` grant. Approval work seeded and invoked by the
issuer side for the second enrolled host is decided and resumed by
that host after the default flips to the extended candidate, with
attribution from the enrollment rows, the locator audience and the
sealed closure revision rather than process IDs. Set
`CODOLOGY_COMMIT_OUTCOME_REPORT` to collect the machine-readable
per-claim report. This is recovery evidence for that installed pair,
not a delivery claim.

### Restore-open gate lane

`tests/test_restore_open_gate.py` (operator helpers in
`tests/restore_open_support.py`) reuses the installed
baseline/extended pair on the FIELD-remapped Procurement–Finance
layout. The parent acts as the lab host-operator: after every writer
child exits it takes a consistent backup through the SQLite backup
API (a live file copy is not a consistent backup), restores the
backup artifacts into a scratch root that did not exist before,
attaches the *live* `authority.sqlite3` and `resolver-trust.sqlite3`
stores (never a rewound snapshot), and only then lets an independent
read-only observer compare the restored anchor against the
stop-point anchor: per-table canonical hashes, registry/tombstones,
ledger payloads, pending sealed revisions with closure root digests,
locator records, enrollment rows, and
`integrity_check`/`foreign_key_check` results. A matching anchor
reopens writes and the sealed pending approval resumes exactly once
on the restored copy under the enrolled resolver host. A tampered
business backup or closure blob mismatches the anchor and quarantines
the lane without opening a child on the corrupt copy; a revocation
in the live authority after the anchor refuses decide/resume until
the operator regrants; retired/purged registry keys stay tombstoned
and are never reissued after restore; and a pre-cutover backup
diverges from the live ledger head, so it is quarantined instead of
being used as a rollback. `tests/test_restore_library_witness.py`
is the independent Library witness at lab-host level: a lent loan is
returned exactly once on restored copies of both lab layouts under
its stored locator pin, with no delivery claim and no
installed-candidate Library restore claim. Set
`CODOLOGY_RESTORE_OPEN_REPORT` to collect the machine-readable
per-claim report.

### Delivery receipt lane

`tests/test_delivery_receipts.py` (parent helpers in
`tests/delivery_receipt_support.py`, child runner in
`tests/delivery_receipt_runner.py`) reuses the installed candidate pair and
stages the conditional-approval application byte-pinned beside it. The
declared warehouse-notification effect of
`procurement.approve_purchase_order@2.0.0` commits in a fresh child and
relays to a receiver on its own database file; an independent read-only
observer judges literal rows in both databases. Happy delivery writes
exactly one notification and one dedup receipt. A transient failure at the
receiver's named `before_write` barrier leaves no notification or receipt
and redrives after a fresh restart to exactly one effect; a lost
acknowledgement at `after_write` (receiver already committed) redelivers as
a duplicate receipt with no second notification and no Action rerun.
Restoring the business database from its pre-send backup (SQLite backup
API) while the receiver keeps its receipt dedups by that receipt. When the
receipt is missing or unknown after such a restore, the operator records a
quarantine for that intent and destination and never resends it blind,
while another committed intent still delivers. Effect-state reads go
through the separate `effect.read` gate; the locked relay entry takes no
principal, so redrive authority in this lane is the lab operator role by
procedure rather than a product grant. Set
`CODOLOGY_DELIVERY_RECEIPT_REPORT` to collect the machine-readable
per-claim report. This is lab-receiver evidence for the installed
candidate, not a production delivery or exactly-once transport claim.

### Operator rehearsal entry point

`tests/operator_rehearsal.py` is the single non-interactive command for a
clean-install operator rehearsal on the installed candidate pair. One
invocation admits and installs each candidate once through the shared
session-scoped provisioning fixture, then reruns only the focused vectors
each lane needs: crash before commit and lost-acknowledgement reconcile
(commit-outcome lane), restore-gate open and corrupt-backup quarantine
(restore-open lane), and delivery receipt, restore-before-send dedup, and
missing-receipt quarantine (delivery-receipt lane). Verdicts come from the
lanes' independent read-only observers and the receiver database; the
parent acts only as lab host-operator and records a stop reason per lane.

```text
uv run --offline --no-sync python tests/operator_rehearsal.py --output-dir .tmp/operator-rehearsal --manifest <claim-manifest.json> --expected-pinned-revision <pinned-revision>
```

The machine report (`rehearsal-report.json` in the output dir) carries the
checkout and pinned candidate revisions, wheel/build digests from the lane
reports, the declassified config and seed, per-claim expected/observed
literals traced to the frozen manifest when one is supplied, receiver
receipt fields from the delivery lane, and a recorded reason for every
vector that was not rerun — a skipped vector never receives a PASS from the
rehearsal. Lab scratch under the output dir is removed on success and
failure alike. Exit codes are `0` PASS, `1` FAIL, and `2` BLOCKED (for
example a missing dependency wheelhouse skips the provisioning fixture).
This rehearsal is lab evidence for the installed pair, not a production
delivery, restore, or exactly-once transport claim.

### Offline SQLite evolution input fixtures

The bounded T01 fixture lane provisions a baseline Codology wheel and separate
versioned Procurement–Finance domain bundles from local inputs only.
`tests/provision_evolution_candidate_inputs.py` rebuilds the root wheel twice
with `uv build --offline`, checks identical outputs, verifies every copied
`[host]` wheel against the baseline `uv.lock`, and builds B1/B2 domain bundles
twice from their own source snapshots. Root provenance names the selected
baseline; each domain provenance names its `fixture-source-sha256` snapshot.
The fixed B1 consumer remains byte-pinned to its baseline source. The trust
manifest and source manifest stay outside the wheelhouse and must be locked
independently before running the candidate test.

The provisioner accepts an explicit, already populated dependency wheelhouse;
it never downloads dependencies:

```text
uv run --offline --no-sync python tests/provision_evolution_candidate_inputs.py --dependency-wheelhouse <local-wheelhouse> --output .tmp/sprint-20-t01-inputs
```

`tests/test_evolution_candidate_inputs.py` requires explicit
`CODOLOGY_EVOLUTION_INPUTS`, `CODOLOGY_EVOLUTION_TRUST`, and
`CODOLOGY_EVOLUTION_SCRATCH` values. The last points to the authorized
outside-checkout scratch root for both fresh candidate environments and
consumer working directories. The test admits and installs from the staged
wheelhouse without an index, runs the unchanged B1 query and refusal in each
candidate, and checks the B2 nullable `source_reference` canary. This is a
bounded input-compatibility proof, not an exact-binding or lifecycle claim.

### Locked approval candidate input lane

`tests/approval_candidate_inputs.py` provisions a small offline fixture and loads
one host config that joins an exact operation source pin (manifest, artifact and
dependency bytes) with one `[host]` candidate wheel set. Its graph is a single
locked approval version, not a B1/B2 pair. The loader rehashes real bytes before
any host, admission or installation exists and refuses a missing or wrong hash,
a missing or changed app file, an unmatched graph/operation pin or extra
candidate variants. Scratch stays in an ignored `.tmp/` run directory; no
outside-checkout scratch authority or new installer is introduced.

The narrow checks are `uv run pytest -q tests/test_approval_candidate_inputs.py`
and `uv run pytest -q tests/test_candidate_install.py`. This is an input and
install-seam proof for that candidate, not a process, approval or resume claim.

### Governed inbox candidate input lane

`tests/inbox_candidate_inputs.py` provisions one offline `[host]` candidate from
reviewed revision `80edfcf8092731183213cd2bff27970aa3787896` and stages the shared
S14 queue-read consumer and fixture from a byte-pinned application snapshot
(`tests/installed_inbox_app_snapshot.json`). The provisioner builds the root wheel
twice offline and compares digests, copies only dependency wheels whose bytes match
`uv.lock`, and stages the reviewed application files outside the checkout.
`tests/inbox_candidate_inputs.load()` rehashes the wheel inventory, root
provenance, staged lock file and every staged application file before admission;
a missing or changed record refuses before any environment is created or a
consumer is launched.

To rebuild the lane inputs (the output root must be new; the dependency wheelhouse
is local and is never downloaded):

```text
uv run --offline --no-sync python tests/inbox_candidate_inputs.py --dependency-wheelhouse .tmp/sprint-20-t01-inputs/wheelhouse --output .tmp/sprint-22-t01-inputs
```

The narrow checks are `uv run pytest -q tests/test_candidate_install.py` and
`uv run pytest -q tests/test_installed_inbox_inputs.py`. The positive case admits
and installs from the staged inventory, then runs a child proving the package
imports from the environment's `site-packages` and the consumer modules from the
staged application. Named mismatch cases cover a missing or changed application
file, missing or wrong wheel pin, missing or changed wheel bytes, wrong
revision/extras, an ambiguous candidate, damaged provenance, fixture-manifest drift
and a changed lock file. This is an input-provenance and isolation seam for the
governed read lane, not a matrix, oracle or refusal claim.

### Queue-contract bundle pair lane

`tests/inbox_contract_inputs.py` provisions one offline `[host]` candidate
from the frozen revision it pins, builds the root wheel twice in a detached
worktree of that revision and compares the digests, copies only dependency
wheels whose bytes match the lock file, and stages two distinct application
bundles (`examples/inbox_contract/baseline.py` and
`examples/inbox_contract/extended.py`, each beside the shared `request.py`
and `contract.py` descriptor) from the byte-pinned snapshot in
`tests/inbox_contract_app_snapshot.json`. `load()` rehashes the wheel
inventory against that snapshot, the lock file and every staged bundle file
before admission; wrong or missing pins, extra wheels, a changed lock file,
a changed bundle file, or the two bundles crossed into each other's stage
refuse before any environment exists.

To rebuild the lane inputs (the output root must be new; the dependency
wheelhouse is local and is never downloaded):

```text
uv run --offline --no-sync python tests/inbox_contract_inputs.py --dependency-wheelhouse <local-wheelhouse> --output .tmp/inbox-contract-inputs
```

The narrow check is
`uv run pytest -q tests/test_inbox_contract_inputs.py`. It installs the
candidate separately for each bundle, runs an isolated `-I` child per exact
composition pin from outside the checkout, and requires the installed
package to come from that environment's `site-packages` with the admitted
inventory. Each child admits its loaded graph against the staged contract
descriptor before any dispatch: a baseline pin presented to the extended
graph, a breaking pin presented to the baseline graph, a tampered
membership, or an environment paired with the other bundle refuses with no
handler call. This lane proves bundle admission and the exact
baseline/extended semantic diff; it does not migrate a database or run a
read journey.


### Exact read-closure pin lane for the governed inbox

`tests/installed_inbox_read_closures.json` holds the four canonical
Composition/Function manifests for both queue domains, recorded once from the
reviewed source revision and independently of any graph under test. Each
entry stores the exact encoded manifest, its payload digest and its canonical
manifest digest. `tests/inbox_read_closure_inputs.py` rehashes and decodes
that record, exposes it through the existing `ReadClosureCatalog` protocol,
and binds it to the host's direct pinned query and read-only Function gates.
It never calls the graph's own pinning helper as a trust source and adds no
catalog protocol or installer.

`tests/test_installed_inbox.py` runs each named case in a child of one
non-editable candidate installed from the governed inbox baseline inputs. The
positive cases resolve the exact Composition and Function closure on both
physical layouts and read one real page; the damage cases omit a pin, point a
pin at the other domain's root, or change one artifact digest while another
valid deployment is loaded. A refused direct call returns the coarse
`UNAVAILABLE` preflight outcome and a refused Function call is denied before
its session opens: neither reaches a business fetch or handler.

With the reviewed baseline inputs in place, run:

```text
CODOLOGY_INBOX_INPUTS=<trusted-input-root> uv run pytest -q tests/test_installed_inbox.py
```

Set `CODOLOGY_READ_CLOSURE_REPORT` to a report path to collect one
machine-readable observation per case. This is exact-closure binding evidence
for that candidate, not the four-combination parity or live-refusal oracle.

### Installed inbox read-matrix lane

`tests/inbox_matrix_inputs.py` runs the byte-pinned S14 consumer in one child of
the same non-editable candidate, with the T02 exact closure catalog bound to the
host. One child per Procurement–Finance/Library × standard/field_remap
combination reads the direct page, follows each route's own opaque cursor to the
end, reads the same logical page through `Function.invoke`, and resolves every
issued concrete ref. It reports only logical keys, definitions, projected
values, counts and digests — no cursor bytes, physical names or credentials.

`tests/test_installed_inbox.py -k matrix_positive` holds the independent parent
oracle. It freezes the fixture data and closure digests before any child runs,
opens each child's SQLite file through a fresh `mode=ro` connection with
`PRAGMA query_only = ON`, recomputes filter, global UTC order, tie-break, count
and pages from the physical columns described in that oracle, and compares both
direct and Function observations with it. Canaries — the same key under another
type, another tenant or the shape twin — must stay out of the set; a ref must
resolve to its exact concrete type, key and revision.

With the reviewed baseline inputs in place, run:

```text
CODOLOGY_INBOX_INPUTS=<trusted-input-root> CODOLOGY_INBOX_MATRIX_REPORT=<report-path> uv run pytest -q tests/test_installed_inbox.py -k matrix_positive
```

The redacted report is machine-readable; its verdict is a full PASS only when
all four combinations were evaluated. A rerun selecting a subset is labelled
`PASS (subset)` and names the combinations it did not evaluate. This is A3
read-parity evidence for that one candidate, not a refusal/authority claim or a
general M3 compatibility claim.

### Installed inbox refusal lane

`tests/inbox_refusal_inputs.py` mở rộng cùng candidate cài sạch với năm ca cô
lập: thu quyền `cursor` của một member sau page đầu rồi dùng đúng token cũ,
thu quyền `Function.invoke` trong khi direct vẫn được phép, drift mapping của
một member, ref sai exact type và ref ngoài tenant hiện hành dù có canary cùng
key. Mỗi ca có fixture riêng; sau khi chèn điều kiện, child dừng tại cổng đồng
bộ do parent mở rõ ràng (không dùng sleep để tìm race). Child chỉ trả mã/phases
thô, boolean page/delta/redaction và provenance nguồn — không cursor, tên bảng
hay cột vật lý, credential hay giá trị hàng canary.

`tests/test_installed_inbox.py -k matrix_refusal` giữ oracle được đóng băng
trước run. Observer của parent mở kết nối mới `mode=ro` với
`PRAGMA query_only = ON`, chụp baseline sau injection và đối chiếu sau lời gọi;
mỗi vector phải từ chối đúng contract, không trả page/count/cursor, không chạm
business fetch, Function thiếu invoke không mở handler, và rows/revision/ledger/
outbox không đổi. Vector ref ngoài tenant có phase `read` theo contract hiện
hành nhưng vẫn từ chối trước khi đọc hàng canary cùng key.

```text
CODOLOGY_INBOX_INPUTS=<trusted-input-root> CODOLOGY_INBOX_REFUSAL_REPORT=<report-path> uv run pytest -q tests/test_installed_inbox.py -k matrix_refusal
```

Report máy đọc được ghi dưới `artifacts/sprint-22/` (thư mục hồ sơ cục bộ tại máy chạy; không có trong bản clone công khai). Chỉ PASS toàn ma trận khi
cả bốn tổ hợp được chạy; subset được ghi `PASS (subset)` kèm danh sách tổ hợp
không được đánh giá. Đây là bằng chứng A4 cho đúng candidate đó, không phải
claim delivery, M2/M3 toàn diện hay release.

### Governed traversal candidate input lane

`tests/traversal_candidate_inputs.py` provisions one offline `[host]` candidate
and stages the reviewed governed-read traversal application outside the
checkout. `tests/installed_traversal_app_snapshot.json` pins the byte digests of
the consumer, declarations, host wiring, fixture-provisioning module and the
small locked lab modules their imports need. `load()` rehashes every wheel,
provenance, staged file, role pin and lock record before admission; it refuses
multiple candidates, a different revision or extras, and any missing or changed
bytes before an environment or consumer exists.

The provisioner materializes the wheel source revision in a fresh detached
worktree under the ignored `.tmp/`, verifies that worktree is clean, and builds
both wheels and the lock closure from those bytes. The application is staged
from the checkout only after every file matches the checked-in byte snapshot;
the checkout `HEAD` may have moved on. The rebuilt root wheel must still match
the recorded candidate digest
`sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e`.

Wheel source and staged application bytes are two separate trust inputs: the
wheel is built from the recorded revision
`d51eb5c240c5f291346a2f27339519d40031bb51`, while the application snapshot
(`tests/installed_traversal_app_snapshot.json`) was refreshed later at commit
`f846160`. `load()` rehashes each independently; neither the checkout `HEAD` nor
the wheel revision substitutes for the staged application pin.

Use an already populated local wheelhouse and a new output root:

```text
uv run --offline --no-sync python tests/traversal_candidate_inputs.py --dependency-wheelhouse .tmp/sprint-20-t01-inputs/wheelhouse --output .tmp/sprint-23-t01-inputs
```

The narrow checks are `uv run pytest -q tests/test_installed_traversal_inputs.py`
and `uv run pytest -q tests/test_candidate_install.py`. The positive case admits
and installs from the staged inventory, then runs an isolated child that proves
the installed `codology` origin is in the environment's `site-packages`, its
distribution inventory matches the admitted wheels, and the staged consumer
bytes are the pinned ones. Named mismatch cases refuse root/dependency bytes,
staged app bytes, role pins, wheel pins, provenance and lock drift at the input
boundary. This is input-provenance and isolation evidence for one candidate, not
traversal results, graph binding, authority or a four-combination claim.

### Governed traversal graph-to-schema binding lane

`tests/test_installed_traversal_binding.py` reuses the pinned offline
admission above and one byte-pinned application snapshot. Its noninteractive
entry point, `tests/traversal_binding_runner.py`, is staged beside the consumer;
the caller selects a domain, a layout and a vector and receives redacted JSON
with logical definitions, digests and booleans only. An independent frozen
oracle checks exact definition versions, exports, directed edges, tenant
foreign keys, physical tables/columns, DDL digest and seed rows.

```text
CODOLOGY_TRAVERSAL_BINDING_REPORT=<report-path> uv run pytest -q tests/test_installed_traversal_binding.py
```

The four Library/Procurement–Finance × primary/remapped combinations cover a
bound page and the named refusals: wrong FK binding, drifted FK schema, a proof
issued for another file, post-bind FK/schema drift and a wrong endpoint version
on both source and target. This is graph/schema binding evidence for one
candidate, not traversal result parity, live authority or a release claim.

### Installed governed traversal result lane

`tests/test_installed_traversal_results.py` and its noninteractive child entry
point, `tests/traversal_result_runner.py`, verify positive traversal results on
the same pinned offline candidate. The parent freezes a literal seed oracle
before any child runs; the child drives the byte-pinned staged consumer through
both `read(links=…)` and `read(target=…)`, follows each mode's own cursor to the
end, reads a `count=False` page and resolves a handle from its current session.
A fresh parent connection with `mode=ro` and `query_only` derives the target set
from physical rows through the frozen tenant foreign-key joins, checks the
committed-row digest is unchanged, and never reads a planner, proof, adapter or
the other mode's answer as its oracle. Synthetic same-key rows at another
tenant and scope carry hidden field values; they must not enter any page, count
or order.

```text
CODOLOGY_TRAVERSAL_RESULT_REPORT=<report-path> uv run pytest -q tests/test_installed_traversal_results.py
```

All four Library/Procurement–Finance × primary/remapped combinations must be
evaluated. The machine-readable report records revision, wheel inventory,
app/fixture pins, environment, vectors, and per-case expected/observed values
with redacted page metadata only: no cursor or handle bytes, credentials,
protected rows, physical table/column names or paths. A failed case is `FAIL`;
no case is `BLOCKED`; a partial run is explicitly a subset and never a full
PASS. This is positive traversal-result evidence for one candidate, not live
authority, refusal-boundary, durable restart or release coverage.

### Installed governed traversal authority lane

`tests/test_installed_traversal_authority.py` and its noninteractive child entry
point, `tests/traversal_authority_runner.py`, check live authority at the
continuation gate on the same pinned offline candidate. Each combination and
read mode gets an isolated synthetic SQLite fixture with a first page that
really issued a cursor and handle; the Finance fixture carries one added
authorized second target so its continuation is not vacuous. The host revokes
one exact grant at a time — source, intermediate or destination read; either
directed edge; the required order field; cursor; optional projection field —
then reuses the issued cursor or handle. Separate vectors try a stale handle
after an edge or intermediate revocation, a handle from another session and a
handle from another tenant. A denied call must return only the uniform
value-free refusal, with no page, count, cursor or SELECT on a mapped business
table; a revoked optional field on a same-session resolve must be omitted
rather than exposed.

```text
CODOLOGY_TRAVERSAL_AUTHORITY_REPORT=<report-path> uv run pytest -q tests/test_installed_traversal_authority.py
```

The parent freezes the logical grant tuples and target seed before any child
runs. A fresh `mode=ro` connection with `query_only` derives the authorized
targets through the frozen tenant foreign-key joins, counts same-key tenant
and scope canaries, checks the committed-row digest, and separately counts the
revoked grant row in the authority file. Revocation and observation are
synchronous; no sleep or near-boundary timeout creates a race. The report is
machine-readable, records all four combinations with per-case expected and
observed values, and exposes only redacted booleans, counts, logical keys,
projections and digests: no cursor or handle bytes, credential, protected
value, physical table/column name or path. A mismatch is `FAIL`, an
unevaluated combination keeps the verdict from a full PASS, and this lane is
authority evidence for one candidate — not search-limit, durable restart,
PostgreSQL or release coverage.

### Installed governed traversal refusal lane

`tests/test_installed_traversal_refusals.py`, its noninteractive child entry
point `tests/traversal_refusal_runner.py` and the staged synthetic graph in
`tests/traversal_lab_inputs.py` check bounded Link search and execution on the
same pinned offline candidate. The parent drives Library on both physical
layouts; each layout runs one isolated child with explicit, no-path,
visibility, cycle, limit, cancel and label-phase vectors.

```text
CODOLOGY_TRAVERSAL_REFUSAL_REPORT=<report-path> uv run pytest -q tests/test_installed_traversal_refusals.py
```

The ambiguity vector grants exactly two authorized single routes to the same
endpoint: discovery refuses while explicit retries with the caller-chosen
chains still match the frozen oracle. A missing direction and a direction whose
two edge grants were really revoked share one value-free consumer refusal and
one internal `NoLinkRoute` class. A synthetic lab graph proves that an
`internal` edge beside a navigable edge does not create ambiguity, an explicit
cycle is blocked in route planning before any provider read, a cycle-only
search is a no-path result, and a cross-module reference to an unexported
definition is refused at Link. Discovery at `max_depth` with an unexamined
continuation, execution at `max_rows` with another distinct target, and
pre-set cancel events are deterministic: an interrupted search never concludes
unique or no-path, and an execution refusal returns no prefix, count or cursor.
No sleep or near-boundary timeout creates a race.

The parent freezes the logical routes, lab seed and physical map before any
child runs. Fresh `mode=ro` connections with `query_only` derive the authorized
target sets through the frozen tenant foreign-key joins, check canaries, table
sets, foreign keys, committed-row digests and the actually removed grant rows.
Internal refusal categories exist only as bounded host-side exception class
names in the child reply; the consumer sees only
`the requested read is not available.` with no page, count, cursor or existence
detail. The report is machine-readable and redacted: no cursor or handle bytes,
credential, protected value, physical table/column name or path. A mismatch is
`FAIL`, a blocked setup is not a pass, and a partial run is a subset, never a
full PASS. This is search-refusal evidence for one candidate and two Library
layouts, with a single-layout synthetic lab graph — not durable restart,
PostgreSQL, authority-continuation, performance or release coverage.

### Durable Budget dispatch lane

`tests/host_durable_approval_inputs.py` stages one locked B1 approval graph and
its source/candidate pins; `tests/host_durable_approval_support.py` opens the
host session over those facts.
The trusted input loader rehashes those pins before any host is opened.
`ActionBudgetDurableInvoker` takes a bounded `amount_minor` and requires a
host-wired binding verifier whenever the invoke contract declares an amount
parameter (the no-amount fast path keeps its earlier behavior). It resolves one
exact `Budget` without a `budget_handle`, checks the resolver's live operation
pin against the host-owned `RevisionPin`/`ExecutionBindingTrust` before
dispatch, and passes that amount to the host-internal `invoke_durable` entry.
The positive check seals one pending execution through the real closure store;
the named refusals cover a missing verifier, a swapped-but-self-consistent pin,
a stale revision, a wrong audience or tenant, a tampered or missing pin,
revoked authority and invalid amount input.

The narrow checks are `uv run pytest -q tests/test_host_durable_approval.py -k dispatch` and
`uv run pytest -q tests/test_host_durable_action.py -k 'pin_or_binding_mismatch or stale_budget_revision'`.
Its staged runtime and trust bytes are synthetic lab fixtures: this proves the dispatch gate, not an
installed-candidate process, approval decision, resume or restored closure.

### Pending approval lifecycle lane

`tests/host_durable_approval_support.py` binds the dispatch lane's real approval
toolset, resume toolset and closure store to separate requester and approver
sessions. The host rechecks requester authority again immediately before it
persists `AWAITING_APPROVAL`, and a resume of a sealed pending execution requires
a configured closure gate. The gate rehashes retained blobs, resolves the exact
revision pin and rechecks graph, binding, provider and row revisions before any
handler runs. An independent read-only SQLite observer compares orders, budgets,
ledger, decisions, audit, resume outcome and outbox around each named refusal,
revocation and reapproval case.

The narrow checks are `uv run pytest -q tests/test_host_durable_approval.py -k 'pending or resume'`
and `uv run pytest -q tests/test_host_workflow.py -k 'stored_action_pin or field_revocation'`.
Its candidate and trust facts remain synthetic lab inputs: this is the lifecycle contract for the staged candidate,
not an installed-process, second-host or restored-environment proof.

### Installed-process approval lane

`tests/test_installed_durable_approval.py` consumes one explicit candidate wheel,
its `[host]` wheelhouse and an independently held trust record. The pinned
candidate is built offline from reviewed revision
`c18446dad92779cca4fcb204c00c68f26ce77227` with root wheel digest
`sha256:f68ab51bcf86c963b712cafd8277168e0fbcb63bde17861269e879fd2cd20b4e`.
The test refuses absent or mismatched inputs; it does not build from the current
checkout, resolve a moving revision, use an index or substitute a default.

Provide `CODOLOGY_CANDIDATE_WHEELHOUSE`,
`CODOLOGY_CANDIDATE_WHEEL`, and `CODOLOGY_CANDIDATE_TRUST_INPUT`, then run:

```text
uv run pytest -q tests/test_installed_durable_approval.py
```

The cases exercise installed-process restart, an independently enrolled
resolver B, pending approval, refusal vectors, and restoration into a fresh
environment from retained bytes. The staged approval graph must match the
checked-in reviewed snapshot `tests/installed_approval_graph_snapshot.json`;
a staged mutation refuses before any host or install. The approved resume
commits one typed `procurement.purchase_order_approved` outbox intent with the
business mutations, and committed replay writes no second row. Each case has
a separate SQLite fixture and the parent observer opens it read-only. This
bounded lab evidence is not a production host-isolation, transport, IAM,
release, or multi-machine claim.

### Installed exact-Book candidate lane

`tests/book_candidate_inputs.py` provisions one offline `[host]` candidate from
reviewed revision `90bfa55919d9d4c5705802a25777477a51667dd2` and stages the
governed-read application the Book creation slice needs outside the checkout's
import path. The root wheel is built twice offline from a detached worktree of
that revision and must match the recorded digest
`sha256:74a884bc4e92c61ea917016f93faae4852c11dc767968445425e318113c5e808`;
dependency wheels are copied only when their bytes match `uv.lock`. The staged
application is byte-pinned by `tests/installed_book_app_snapshot.json` at the
same revision. `load()` rehashes every wheel, provenance, staged file, role pin
and the lock record before admission; a missing or changed wheel, app file, pin,
provenance, revision or extras refuses before any environment or consumer
exists, and a wheel changed after admission refuses at install.

`tests/test_installed_book_candidate.py` admits and installs that candidate
once (non-editable, `--no-index`, isolated `-I` children whose `codology`
origin and distribution inventory are verified against the admitted set), then
reuses the single install for both SQLite layouts. Its staged runner
(`tests/book_candidate_runner.py`, copied beside the staged app) drives, in
fresh child processes with sessions opened anew per process: create with the
stored default or an explicit rank override and read-back, creation denial at
the authority gate (reader-only, wrong scope, wrong tenant), a real
second-write constraint rollback, and the create → read → retire → continuation
/fresh-read/refusal lifecycle, followed by a fresh-process read after retire.
The parent freezes expectations before any child runs and observes each file
through a fresh `mode=ro` + `query_only` connection with its own physical maps;
no cursor, ref or session token crosses a process boundary. Set
`CODOLOGY_BOOK_REPORT` to collect the redacted machine-readable report (full
PASS only when every vector ran on both layouts), and
`CODOLOGY_BOOK_DEPENDENCY_WHEELHOUSE` to override the local dependency
wheelhouse (default `.tmp/sprint-20-t01-inputs/wheelhouse`):

```text
CODOLOGY_BOOK_REPORT=<report-path> uv run pytest -q tests/test_installed_book_candidate.py
```

This is evidence for that one candidate and the exact Book slice on the
standard and field-remapped layouts, not a release, compatibility or
multi-machine claim.

### Installed exact-Loan candidate lane

`tests/loan_candidate_inputs.py` provisions one offline `[host]` candidate from
reviewed revision `9134199fff1fac2624bb2b02694d38efa505f396` and stages the
governed-read application the Loan journey needs outside the checkout's import
path. The root wheel is built twice offline from a detached worktree of that
revision and must match the recorded digest
`sha256:14ad8624abd3e9abfd5eddf8d09f0ac0f30d46556ad0aa08618cedd734148958`;
dependency wheels are copied only when their bytes match `uv.lock`. The staged
application is byte-pinned by `tests/installed_loan_app_snapshot.json` (27 files
at the same revision). `load()` rehashes every wheel, provenance, staged file,
role pin and the lock record before admission; a missing or changed wheel, app
file, pin, provenance, revision or extras refuses before any environment or
consumer exists, and a wheel changed after admission refuses at install.

`tests/test_installed_book_candidate.py`'s sibling lane,
`tests/test_installed_loan_candidate.py`, admits and installs that candidate
once (non-editable, `--no-index`, isolated `-I` children whose `codology`
origin and distribution inventory are verified against the admitted set), then
reuses the single install for both SQLite layouts (standard and FIELD-remapped).
Its staged runner (`tests/loan_candidate_runner.py`, copied beside the staged
app) drives, in fresh child processes with sessions opened anew per process:
the real journey (draft creation through `create_loan`, lending through the
`LendBook` gate, typed read, `Member → Loan → Book` traversal with pagination,
discovery, `LibrarySummary`, then host retire of the created loan, an active
alternative-path loan and a book with continuation and stale-handle refusals,
followed by a fresh-process read), creation denial at the authority gate and
at the member proof (reader-only, wrong scope/tenant, missing or inactive
member), two rollback vectors (second-write registry constraint on creation;
link field-write revoked at lend commit), and two drift vectors (schema drift
after the link proof; a deleted registry record refusing traversal, typed read
and Function wholesale). The parent (`tests/loan_candidate_observer.py`) freezes
an independent manifest — expected loan FK graph, rows/revisions, registry
states, read set, typed set, Function value and ledger — before each phase and
observes every file through a fresh `mode=ro` + `query_only` connection with
its own literal physical maps; no cursor, ref or session token crosses a
process boundary, and the created loan is never reseeded. Set
`CODOLOGY_LOAN_REPORT` to collect the redacted machine-readable report (full
PASS only when every vector ran on both layouts), and
`CODOLOGY_LOAN_DEPENDENCY_WHEELHOUSE` to override the local dependency
wheelhouse (default `.tmp/sprint-20-t01-inputs/wheelhouse`):

```text
CODOLOGY_LOAN_REPORT=<report-path> uv run pytest -q tests/test_installed_loan_candidate.py
```

This is evidence for that one candidate and the exact Loan journey on the
standard and field-remapped layouts, not a release, compatibility or
multi-machine claim, and it does not claim the S24 Inbox candidate (S31 checks
Inbox in cutover).

### Installed exact-Budget candidate lane

`tests/test_installed_budget_candidate.py` provisions one offline `[host]`
candidate from reviewed revision
`24d48c9d0a656d93abf4d66ac31586e7f55797ae`: the root wheel is built twice
offline from a `git archive` of that revision and must match the recorded
digest
`sha256:1423c2ca2cb9823f039da14c1e824faac194da345ac514ca48a204f98b16bf49`;
dependency wheels (`argon2-cffi==25.1.0` plus its locked transitive closure)
are copied only when their bytes match `uv.lock` at that revision. The
candidate is admitted against those pins and installed once, non-editable
and `--no-index`, into a fresh environment outside the checkout's import
path; the installed `codology` origin and distribution inventory are
verified in isolated (`-I`) children before any vector runs. The staged
Procurement/Finance application (18 files) is byte-pinned by
`tests/installed_budget_app_snapshot.json` at the same revision and staged
from the archived source, never from the working tree.

The staged runner (`tests/budget_candidate_runner.py`, copied beside the
staged app) drives, in fresh child processes per phase, on both the
standard SQLite layout and the FIELD-remapped layout (renamed tables and
columns for the budget-limit source, the derived result and its provenance
group): one immediate `ApprovePurchaseOrder` commit, one commit-time race
in which an independent Finance writer advances only the `BudgetLimit`
revision after the reserve plan is registered (the budget revision stays
pinned, so the refusal can only come from the in-transaction guard), and
the approval/resume journey with a changed source (wait, approve, source
change, resume minting reapproval with no mutation, then commit under the
new source). On the FIELD layout the resume unit translates declared
columns onto the physical layout at the fixture boundary, mirroring the
invoke-side field map; engine-facing resources stay logical. The parent
observes every phase through independent read-only connections against
hand-computed manifest expectations (source revision and ceiling, derived
value, provenance, Budget/PO revisions, ledger rows, outbox count), so no
product compute function supplies an expected value. Set
`CODOLOGY_BUDGET_REPORT` to collect the machine-readable report and
`CODOLOGY_BUDGET_DEPENDENCY_WHEELHOUSE` to override the local dependency
wheelhouse (default `.tmp/sprint-20-t01-inputs/wheelhouse`):

```text
CODOLOGY_BUDGET_REPORT=<report-path> uv run pytest -q tests/test_installed_budget_candidate.py
```

This lane is evidence for that one candidate on SQLite (standard and
FIELD-remapped) only: it does not exercise PostgreSQL. Denial and
revocation vectors (insufficient-source resume rejection, invoke revoked
after handles, derived-field write revoked at resume commit, and
guard/audit commit-port enlistment refusals) and the no-serve boundary
(consumer, projection and Function reads hide the derived group; corrupt
stored values never serve) now run on the installed candidate in this
lane — the read-side vectors through a second staged runner,
`tests/budget_freshness_runner.py`, including the codec-bound typed FIELD
read — with the focused checkout suites as regression cover.

### Installed durable two-domain candidate lane

`tests/test_installed_durable_library.py`, `tests/test_installed_durable_procurement.py` and `tests/test_installed_durable_procurement_refusals.py` provision one offline `[host]` candidate from reviewed revision `26f3477b244bd3dc12aec5cf745f721637834c16`: the root wheel is built twice offline from a `git archive` of that revision and must match the recorded digest `sha256:35fa1591f15eac463d8096809224ecc17032c3e6ff8024f6617cc3fd4f3c8305` (the same digest as the S28 candidate at revision `e3a6c037…`; this lane's candidate is revision `26f3477…`). Dependency wheels are copied only when their bytes match `uv.lock` at that revision. The candidate is admitted and installed once per session, non-editable and `--no-index`, outside the checkout import path; one staged application snapshot (37 files, `tests/installed_durable_workflows_app_snapshot.json`) serves both SQLite layouts of each domain, and fresh `-I` child processes with cleaned environments transfer only the opaque locator string (plus a waiting execution id). No fixture helper from `tests/` is imported by `src/`, `examples/` or `conformance/`.

The staged runners drive, per domain and layout, with an independent parent observer over read-only connections (business rows, ledger, registry/outbox and the locator store): Library `ReturnLoan` restart and enrolled cross-host hand-off on standard and FIELD-remapped layouts; Procurement–Finance fast commit and approval/resume on the unified S28-based graph (host-derived `amount_minor` from the freshly read PO, retained closure, live reauthorization at resume) — restart and cross-host on standard for both paths, restart plus cross-host for fast and restart for approval on FIELD. Deny, refusal, replay, reauthorization and freshness vectors sit at the seam each checks (some on a single layout by the sprint's placement rule), and every negative leaves the business/ledger snapshot unchanged. Set `CODOLOGY_DURABLE_WORKFLOWS_REPORT` to collect the manifest (44 cases; verdict PASS only with no missing required cell):

```text
CODOLOGY_DURABLE_WORKFLOWS_REPORT=<report-path> uv run pytest -q tests/test_installed_durable_library.py tests/test_installed_durable_procurement.py tests/test_installed_durable_procurement_refusals.py
```

Eight manifest cells remain untested: PostgreSQL layouts (SQLite file-backed only); the Library approval path (does not exist); durable `PurchaseOrder` locator, multiple locators and cross-namespace transfer; Procurement approval on FIELD under the cross-host resolver; Library locator replay returning the committed result (the replayed locator is stale; refusal without rerun is proven instead); a mid-invoke storage-file switch (wrong storage is proven at the resume preflight gate); the lost-ACK/receiver-receipt operational profile; and Library wrong-scope on FIELD (proven on standard). This lane is evidence for that one candidate and the reviewed branches only, not an M2/M3 closure, PostgreSQL, production or support claim.

### Installed business-audit candidate lane

`tests/test_installed_audit_candidate.py` (Library) and `tests/test_installed_audit_procurement_candidate.py` (Procurement–Finance), provisioned by `tests/installed_audit_candidate_support.py`, prove the scoped host-owned business audit (Sprint 30, A4) on one offline `[host]` candidate. The base revision is `845b537790caaf502561e57fd4011f9d9d0aad79` (`main` at the S30-T04 checkpoint); the reviewed R2 run built the root wheel twice from one exact source snapshot `af27e9a468eff4d802a5f4c8c92e43e5c1cff77a` (a `git stash create` capture of the frozen working tree) and both builds matched `sha256:006235e14a534c52bc8e6c31f5ca815d71e36d7a1b84352cffba7fa7d8670fc7`, with lock digest `sha256:a5711c4ae43c00e5f3548a36c0ab5f0feb3cdfdc5a5b5256f18a41fe4c7be168`. The candidate was admitted and installed exactly once, non-editable and `--no-index`, outside the checkout import path. The staged application is 107 files from `examples/` plus `conformance/` (per-file digests in the manifest), with runners staged from `tests/`; every fresh `-I` child asserts the installed `codology` origin in `site-packages` and the exact 5-distribution inventory (`codology 0.1.0`, `argon2-cffi 25.1.0`, `argon2-cffi-bindings 26.2.0`, `cffi 2.1.1`, `pycparser 3.12`). See the [worker evidence](../../artifacts/sprint-30/workers/S30-T05-A1.md), its [manifest](../../artifacts/sprint-30/workers/S30-T05-A1.manifest.json), and the [T05 review](../../artifacts/sprint-30/reviews/S30-T05-C1-R2.md); the checkout seams are recorded in the [T02](../../artifacts/sprint-30/reviews/S30-T02-C1-R2.md), [T03](../../artifacts/sprint-30/reviews/S30-T03-C1-R1.md) and [T04](../../artifacts/sprint-30/reviews/S30-T04-C1-R1.md) reviews.

With a local dependency wheelhouse in place, run:

```text
CODOLOGY_AUDIT_CANDIDATE_REPORT=<report-path> uv run pytest -q tests/test_installed_audit_candidate.py tests/test_installed_audit_procurement_candidate.py
```

The R2 run passed 30 tests with manifest verdict `PASS`, `missing: []` and 37 recorded cases (Library standard 20, Library remapped 3, Procurement–Finance standard 12, Procurement FIELD 2), judged by an independent parent observer over the audit store, business rows and ledger. Proven vectors include Function happy/missing-invoke (provider calls 0)/dependency-denied, Action happy+replay with no second committed fact, missing invoke/read/dependency and wrong-scope `DENIED` facts, field-write revocation at commit rolling back without a ledger row, stale refusal, audit read after restart under the 14-field allowlist, business-only/wrong-scope auditor refusal with a recorded `audit_read DENIED`, continuation revocation and malformed cursor, self-declared tenant refusal, export `STARTED→COMPLETED` tracing (read-only export denied with no `STARTED`), unavailable-reader and corrupt/absent `EVIDENCE_MISSING` parity, the Procurement approval chain and resume-after-revoker-revoke on standard, and the FIELD fast lane (happy plus missing-permission denial) with logical identities only in fact changes.

Five manifest cells remain untested, and one further exclusion applies on the wheel: PostgreSQL layouts (SQLite file-backed only, per A4); Procurement approval/resume on the FIELD layout (the conditional graph has no FIELD mapping; the FIELD fast lane is proven); Library durable-locator resolver/pin pre-dispatch refusals record no fact (the direct `ReturnLoan` gate vectors are proven instead); audit export as filesystem bytes (export is one atomic `ToolReply` document, and a refused export emits no bytes); numeric timing behaviour (A2 sets no timing SLA and no timing claim is made); and lost-ACK `UNKNOWN`, which is not re-proven on the wheel (it remains checkout-proven in S16/T02). The T03 subset-scope visibility limit also stands unchanged. This lane is evidence for that one candidate and the reviewed audit seams only, not an M2/M3 closure, generic audit, PostgreSQL, production, support or release claim.

Harness cục bộ tái lập toàn bộ các bước trên, gồm cả việc tạo checkout cô lập từ `HEAD` (script chỉ có tại worktree này, không được track và không có trong bản clone mới; lệnh dưới đây chỉ chạy tại worktree đã có sẵn script):

```text
.venv/Scripts/python.exe artifacts/sprint-10/artifacts/install-evidence.py
```

Kết quả ghi tại [evidence cài sạch](../../artifacts/sprint-10/artifacts/t08/evidence.json) — liên kết này chỉ vị trí hồ sơ cục bộ, có thể không phân giải được ngoài worktree này.

### Installed integrated consumer candidate lane

`tests/consumer_candidate_inputs.py` provisions one offline `[host]`
candidate from the reviewed revision pinned there (`EXPECTED_REVISION`, with
`EXPECTED_ROOT_DIGEST` for the root wheel built twice offline with identical
bytes) and stages the integrated consumer application beside it: the app,
automation job and AI requester builds
(`examples/conditional_approval/inbox_app.py`,
`examples/conditional_approval/automation_job.py` and
`examples/conditional_approval/ai_consumer.py`), plus the conditional-approval graph,
schema, fixture and runtime wiring, every file byte-pinned by the separate
snapshot in `tests/installed_consumer_app_snapshot.json`. The host config also
pins the consumer contract `m4-consumer/1.0.0`, the exact runtime child build
`omp/19.4.11` (checked against both `omp --version` on the host and the
installed launcher pin), the pinned definition versions of the approval
journey, and the paired newer-default revision set staged in the same graph
file. `load()` rehashes every record from local files before any admission
exists, so a wrong runtime, contract, definition or paired pin — or changed
consumer or wheel bytes — is refused with no admission destination created.

To rebuild the lane inputs (the output root must be new; the dependency
wheelhouse is local and is never downloaded):

```text
uv run --offline --no-sync python tests/consumer_candidate_inputs.py --dependency-wheelhouse <local-wheelhouse> --output <input-root>
```

The narrow check is `uv run pytest -q tests/test_installed_consumer_candidate.py`:
it recomputes the staged digests independently, installs the admitted
candidate in a fresh environment outside the checkout import path, and probes the
child for origin, inventory and graph pins. (An earlier standalone admission
evidence script and its manifest lived under `artifacts/sprint-38/workers/` as
local worker evidence; that command is retired — `artifacts/` is not part of
the public history, so it is not a runnable check in a fresh clone.) This lane
proves candidate admission only; it runs no consumer journey and claims no
upgrade, delivery or pilot result.

## Giới hạn

- Kênh là workspace-local, không network, không publish công khai, không push Git và không release.
- Artifact wheel được kiểm ở bước build; module kênh được thêm ở bước publish nên **không nằm trong wheel đã build**. Vì vậy pull dùng code của checkout cô lập đã kiểm, còn smoke dùng đúng package đã cài. Đây là ranh giới của candidate hiện tại, không phải cam kết đóng gói kênh vào wheel.
- Chưa resolve pin cho execution, migration/rollback, PostgreSQL sản phẩm, ký, license hay support matrix; các quyết định D2/D5/D6 vẫn do owner.
