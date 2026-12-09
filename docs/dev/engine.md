# Luồng thực thi và engine

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Chi tiết triển khai Load → Link → Snapshot → manifest → invoke chờ → decision → resume → outbox → relay → binding → transaction → đọc có policy → typed object → child action → sổ yêu cầu, như từng mô tả trong README.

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

Tra cứu luôn dùng cặp chính xác `(identity, version)`: không có `latest`, không fallback khi version sai hoặc thiếu, và cùng một identity với hai version khác nhau trong một load set bị từ chối ở Load. Host có thể giữ nhiều revision set riêng; manifest ghim đúng revision từng set, kể cả khi cùng identity xuất hiện ở hai version. Một fixture Local kiểm các cạnh này tại [tests/test_definition_identity.py](../../tests/test_definition_identity.py) và [tests/test_manifest.py](../../tests/test_manifest.py).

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


### Read closure manifest: Interface, Composition và Function

`pin_read_manifest(linked, root)` pin một read closure từ đúng graph đã Link, với `root` là `DefinitionKey` của một `Composition` hoặc `Function`. Định dạng strict `codology.manifest/2` có các nhóm:

- `root`: Composition hoặc Function gốc.
- `interfaces`: mọi Interface reachable, gồm Interface contract của root.
- `compositions`: mọi Composition reachable ngoài root, gồm dependency Composition của Function.
- `members`: mọi ObjectType được khai là `member` của một Composition đã pin.
- `functions`: mọi Function reachable qua `calls`, không gồm root.
- `ontology`: ObjectType/Value có identity còn lại.

Manifest giữ thêm `contract` là exact `DefinitionKey` của Interface contract. Mỗi revision có digest SHA-256 trên bytes source module thực sự định nghĩa declaration, chuẩn hóa LF; handler phải nằm cùng module với declaration Function/Action. Pin từ chối root không phải Composition/Function, kind ngoài read closure (ví dụ Action/Effect), Composition rỗng member hoặc Function không có đúng một dependency Composition.

```python
from codology import (
    DefinitionKey,
    decode_read_manifest,
    encode_read_manifest,
    pin_read_manifest,
    resolve_read_manifest,
)

manifest = pin_read_manifest(
    linked, DefinitionKey("approval.inbox", "1.0.0")
)
payload = encode_read_manifest(manifest)
restored = decode_read_manifest(payload)

# Host giữ old/new trong hai deployment bất biến riêng.
resolved = resolve_read_manifest(restored, (linked_new, linked_old))
assert [item.definition.identity for item in resolved.members] == [
    "finance.expense_request",
    "procurement.purchase_order",
]
assert resolved.interface.definition.identity == "workflow.reviewable"
```

`resolve_read_manifest()` không có default/latest. Nó chỉ nhận deployment nạp đúng mọi revision/version đã pin, có closure và root contract khớp chính xác graph Link, kind khớp và digest tính lại từ bytes thật khớp manifest. Thiếu entry/root, byte đổi, duplicate, kind sai hoặc format không hỗ trợ đều raise `MissingArtifact`, `DigestMismatch`, `InvalidManifest` hay `UnsupportedArtifact` trước handler/provider. Nếu host chỉ còn deployment mới, pin cũ refuse; không có fallback.

`resolve_read_closure(reference, expected_root, catalog, deployments)` là cửa host-bound: manifest đến từ catalog tin cậy, root kỳ vọng đến từ host state, không nhận identity string của caller làm bằng chứng. Định dạng `/1` cho Action giữ nguyên roles/ý nghĩa. Read closure chỉ là metadata đã verify: nó không cấp grant, policy, mapping hay quyền đọc; các cổng authority/query/Function ở task sau vẫn phải kiểm sống.

## Admission cho whole-set read

Một read trên `Composition` exact không đọc từng member rồi merge ở caller. Host khai `SetReadDeployment` cố định cho từng concrete member: `SetMemberBinding.seal()` ghi physical column, logical type/unit, comparator, page bound và capability, rồi đóng gói tất cả thành một `revision`. Đây là deployment record, không phải grant; thay column/type/comparator/bound/capability mà giữ revision cũ bị coi là drift và từ chối.

`admit_set_read()` nhận đúng closure đã resolve, deployment và request typed. Nó đọc **một** live host authority snapshot, suy ra `ReadGrant`/`QueryPolicy` cho từng member qua `HostReadAuthority`, rồi kiểm đồng thời:

- mọi member exact thuộc root `Composition`, đúng `implements` contract và đúng field shape;
- `projection`, `predicate`, `order`, `count`, `cursor` trên từng member, cùng field-level grant của contract field được dùng;
- mapping, comparator, page bound và capability của từng member;
- operand predicate khớp exact logical type/nullability của contract, order field là required/non-null.

Gate chỉ trả `AdmittedSetRead` khi toàn bộ tập qua; provider không nhận `ReadGrant`, `QueryPolicy`, SQL hay connection. `SetReadProvider.fetch()` nhận request đã authorized, tenant/scope đã duyệt và phải thực thi đúng tập đó trong một logical operation, không tự quyết quyền theo row. Refusal là một `CodologyError` coarse tại `PREFLIGHT`: `DENIED` cho authority/field/operation, `UNSUPPORTED` cho mapping/comparator/bounds/capability hoặc root không phải Composition, `UNAVAILABLE` khi trusted pin không resolve được, `INVALID_INPUT` cho request/declared shape sai. `admit_pinned_set_read()` resolve catalog trước khi gọi cùng gate; provider chỉ được gọi sau khi admission thành công.

```python
from codology import Comparison, OrderBy, SetReadRequest
from codology.host.read.set_read_gate import admit_set_read, read_set

request = SetReadRequest(
    projection=("status", "submitted_at"),
    order=OrderBy("submitted_at", "asc"),
    predicate=Comparison("status", "==", "PENDING_REVIEW"),
    limit=20,
    count_requested=True,
)
admitted = admit_set_read(
    host=host,
    closure=resolved,
    deployment=deployment,
    request=request,
)
page = read_set(
    provider=provider,
    host=host,
    closure=resolved,
    deployment=deployment,
    request=request,
)
```

`admit_set_read()` và `read_set()` không nhận grant/policy từ caller và không dùng `FieldQueryAuthority`. Gate này chỉ chứng minh preflight và port trước business fetch; phần thực thi toàn tập nằm ở mục dưới.

### Thực thi global trên SQLite

`codology.adapters.sqlite.set_read.SQLiteSetReadDriver` là provider thật cho cổng ở trên: host bind một file-backed `sqlite3.Connection` duy nhất, bật `query_only` và khai `SetReadTableBinding` cho bảng/key/revision/tenant/scope của từng member cùng `SetMemberBinding` đã seal. `SQLiteSetReadBinding.seal()` đóng toàn bộ physical binding và work bound (`max_steps`), không lấy work bound từ `limit` của page.

Một lần `fetch()` chạy đúng một câu SQL có `UNION ALL` trên **mọi** member đã admit: tenant/scope, predicate, projection, thứ tự `(order, exact type/version, canonical key)`, keyset, `limit + 1` và filtered count được đẩy xuống SQLite. Count lấy từ tập đã lọc trước keyset trong cùng câu với page, nên page/count dùng chung một read view; cursor opaque mang HMAC và scope gắn admission, physical binding, comparator và request shape. Không có fan-out từng member, không nạp toàn bộ member rồi merge ở client.

Giá trị sort/projection được decode thành kiểu logic rồi đưa qua comparator đã khai (`codology.read.set_read_compare` cho String, UTC instant và canonical key) trong function/collation tường minh; collation mặc định hay `NOCASE` của cột không quyết định thứ tự. Connection thiếu read view/file đúng, cancel trước hoặc giữa câu, vượt `max_steps`, dữ liệu sort/key hỏng, cursor sai scope/tamper hoặc mapping drift đều trả `CodologyError` tại `READ`, không trả rows/count/cursor một phần. `QueryRow` vẫn mang `DefinitionKey`, key, revision và provenance tenant/scope của row concrete.

### Bàn giao row/ref cụ thể

`codology.host.read.set_read_handoff.SetReadHandoff` nhận `AdmittedSetRead` và `QueryPage` từ driver, rồi dùng materializer/codec/key/proof do host bind để phát hành `TypedObject` cho từng row concrete. Values chỉ là projection mà live policy cho phép; ref lấy definition/key/revision và provenance tenant/scope từ đúng row đó, không nhận claim từ caller và không fetch field thiếu. `resolve(ref, expected_definition=...)` kiểm issued ref, grant/policy/tenant/scope hiện tại, rồi gọi exact lookup S13 (`ExactRowReader`) đúng một lần, materialize row vừa đọc và trả ref mới. Revision lệch là `CONFLICT` sau khi đã authorize; không refresh hay `latest`. Mất quyền, sai target/version, raw claim, canary và key chưa issued bị từ chối trước handler. Bề mặt này không phát durable locator và không thêm write Action dùng chung.

### Pinned query và continuation công khai

`codology.host.read.set_read_query.PinnedSetReadQuery` là bề mặt host-issued cho consumer Python: host bind một reference trong catalog tin cậy, root chính xác, deployments, deployment cố định và provider; consumer chỉ gọi `query(request)`. Mỗi lần gọi đều resolve lại đúng pin và chạy lại `admit_set_read()` trên một live authority snapshot, nên không có grant, tenant, principal hay mapping nào được lấy từ cursor hoặc từ caller.

Page đầu trả `rows`, filtered `count`, `admission` và `next_cursor`; `next_cursor` là một envelope opaque có HMAC. Scope của nó bind exact closure (Composition, Interface, member set), principal/tenant/scope, grant/policy revision, projection/predicate/order/limit/count, cursor operation và mapping/comparator/capability của từng member. Page sau chỉ được phục vụ khi envelope còn integrity, đúng pin cũ và admission mới tính ra cùng scope; tamper kể cả global position, dùng lại với request/host authority khác, revoke, policy/member/Interface/closure/mapping/capability drift đều trả `CodologyError` tại `READ` trước provider fetch. Pin cũ còn trong catalog và quyền còn đúng thì tiếp tục đúng tập cũ; catalog mất closure trả `UNAVAILABLE` tại `PREFLIGHT`, không fallback sang bản mới.

Cursor chỉ là con trỏ keyset, không phải snapshot hay authority token. Giữa các page, insert trước position có thể bị bỏ, insert sau position có thể xuất hiện, delete có thể biến mất và order update có thể làm row bị bỏ/lặp; count được tính lại trên read view của request đó. Provider phải trả một page hoàn chỉnh: thiếu count khi được yêu cầu, thừa row so với limit, cursor trên page chưa đầy hoặc lộ count khi không yêu cầu đều bị từ chối.

### Function read-only trên cùng whole-set gate

`Function.dependency` pin đúng một `Composition`; `bind_function()` giờ chấp nhận cạnh `dependency` đó như một read edge riêng và không mở member thành `reads`/`writes`. Host dựng `codology.host.read.function_set_read.FunctionSetReads` từ một pin Function, một pin Composition, `SetReadHost`, deployment cố định và provider đã bind rồi truyền vào `call_function(..., set_reads=...)`. Trước handler, gate resolve cả hai closure, so digest của dependency/Interface/member và đọc một live authority snapshot để kiểm `Function.invoke` cùng quyền đọc từng member; mỗi lần `ctx.read_set()` lại lặp bước này rồi mới đi qua `PinnedSetReadQuery` (admission → SQLite → row/ref → continuation).

Handler chỉ nhận `FunctionSetPage`: `rows` là `QueryRow` concrete do engine phát hành, `count` là filtered count, `admission` là revision đã admit và `next_cursor` là envelope HMAC thứ hai gắn exact Function/Composition. Cursor của query trực tiếp không dùng được ở Function và ngược lại; raw mapping, sai dependency pin, revoke giữa entry/read, provider refusal hay cancellation đều bị từ chối trước khi có result một phần. Host tool `host_function_call` chỉ serialize page đã validate thành payload typed; nó không nhận JSON hay adapter làm bằng chứng authority. Quyền Function không cấp Action/write/approval/effect và `ctx` vẫn không phải sandbox.

### Hai fixture miền độc lập cùng đường consumer

`examples/domain_read/` author hai miền riêng: Procurement–Finance (`PurchaseOrder`, `ExpenseRequest`) và Library (`BookReservation`, `InterlibraryLoan`). Cả hai implement cùng exported `Interface` ở exact version với `status` string và `submitted_at` UTC instant; mỗi miền có Composition, grant, pin, manifest và layout vật lý riêng. `manifest.json` là oracle độc lập cho membership, row, decoy, expected page/count và tie, còn `QueueConsumer` là một consumer duy nhất chạy query → Function → concrete ref mà không nhắc tên miền hay cột.

Layout `standard` và `field_remap` đổi tên bảng, cột key/revision/tenant/scope và giá trị cột, nhưng cùng logical projection và cùng kết quả consumer; physical binding revision khác nhau nên drift không thể dùng lại pin cũ. Shape twin có cùng field nhưng không khai `implements` bị Link từ chối, và decoy ngoài tenant/scope/member không vào page. Các vector live gồm revoke từng operation/field, cursor tamper/reuse/swap, pin mất, mapping drift, provider lỗi, Function revoke giữa entry và read, ref sai target/raw/stale; mỗi refusal dừng trước business fetch và observer DB riêng xác nhận không partial hay mutation. Bằng chứng nằm ở `tests/test_domain_read_matrix.py`; đây không phải runner A1–A6 và không đổi profile support.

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

Tại biên host, physical commit không được xác nhận ACK trả `UNKNOWN`, không phải refusal có thể bị hiểu nhầm là rollback. Host chỉ trả kết quả sau khi kiểm tra live quyền `execution.read` tách biệt. Host mở lại đối chiếu chính xác action/request key gốc trong ledger theo scope; nếu không có record đáng tin thì vẫn là `UNKNOWN`, còn replay khớp trả execution đã lưu mà không gọi lại handler. Đổi intent dưới cùng key, dùng tenant/requester/scope khác hoặc thiếu/bị thu hồi quyền record đều không làm lộ kết quả. Đây chỉ là đối chiếu outcome; outbox vẫn là intent đã commit, không được giao ở đây.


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
from codology.actions.resume import reconcile_execution, resume
from codology.adapters.sqlite.resume import ResumeSQLiteProvider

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
from codology.adapters.sqlite.relay import (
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


### Relay PostgreSQL thử nghiệm, do host chạy

`codology.adapters.postgres.relay` là đường lab **experimental**, không được export ở package root và không phải store được hỗ trợ production. Host tự cấp DSN, schema, role và DDL claim/attempt; `claim()` ghi một lease cùng fence token trên một transaction ngắn rồi đóng connection trước khi receiver chạy, còn `record_attempt()` chỉ chấp nhận đúng generation đó. Claim hết hạn có thể được worker khác reclaim với attempt tăng; kết quả từ generation cũ bị từ chối nên không ghi đè attempt mới. Candidate chỉ chọn row outbox còn deliverable mà execution tương ứng đã `COMMITTED`; row độc hại không được gửi, được ghi `FAILED` và không che kết quả của row hợp lệ trong cùng batch. Đường này dựa vào PostgreSQL 16 để kiểm document bằng `pg_input_is_valid`; không mở transaction nghiệp vụ, không gọi handler, không gửi tới đích ngoài và không thay đổi invariant đọc/state của relay SQLite.

Với đường experimental này, ACK mang `dedup_id` khác không được coi là giao thành công: relay giữ intent ở `PENDING_RETRY` để đối soát/retry bằng cùng ID. Receiver riêng của lab ghi effect và receipt trong cùng transaction, trả receipt cũ cho đúng intent lặp lại, và từ chối cùng ID nhưng payload khác. Đây chỉ là bằng chứng trên receiver loopback của lab, không phải cam kết hỗ trợ broker hay hệ thống ngoài.

`codology.adapters.postgres.redrive` adds a host-run experimental redrive control. `PostgresRedrive.preview()` checks the live `effect.redrive` grant, tenant, committed ledger state, terminal `FAILED` effect, active worker lease and trusted receiver receipt without changing state. `authorize()` repeats the authorization and stored-intent checks, records actor/reason/request ID and requeues the existing outbox row atomically; it never creates a new intent or invokes business code. The host must provide a live `RedriveAuthorizer` and a trusted receiver-side `ReceiptVerifier`; an unresolved/untrusted receipt, already delivered effect, wrong tenant/role or active worker lease is refused. The evidence is limited to the isolated PostgreSQL/loopback receiver lab and makes no production or external delivery claim.

`codology.adapters.postgres.containment` adds a host-run experimental containment step between an old backup restore and relay reopening. `begin_rewind()` quarantines every restored `PENDING`/`PENDING_RETRY` outbox row before the relay can claim it, and `reconcile()` opens only the exact quarantined row when a supplied receiver receipt matches the stored intent digest. Missing, ambiguous or mismatched receipts and untrusted receiver retention keep the row `QUARANTINED` with duplicate risk and an operator escalation recorded; the module never inserts an intent, sends a notification or invokes a handler. `retention_dry_run()` is read-only and holds unprocessed outbox, relay claims, redrive-window state and receiver dedup records still referenced by retained backups. Claim gating applies only to the named experimental relay schema; this is not a production restore or delivery guarantee.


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
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.money import MinorMoney
from codology.actions.ports import Assignment, Condition, GuardedWrite
from codology.read.mapping import ResourceBinding
from codology.actions.uow import commit_guarded_writes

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
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.read.mapping import ResourceBinding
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

`query_projection()` là consumer công khai ủy quyền field rồi chạy `query()` và `project_row()` trên từng row, trả về `ref` thay vì row thô; `project_resolved()` là consumer trong handler nhận object đã resolve. [Consumer SQLite chạy được](../../examples/logical_projection/runtime.py) dùng cùng một schema ở cả hai đường, với `FieldGrant` chỉ là policy trong process. Xem [hợp đồng property](../../docs/official/design/property-metadata-model.md) §6.1, [test schema](../../tests/test_logical_schema.py) và [test consumer](../../tests/test_logical_schema_integration.py).

## Codec value typed trên provider đã cấu hình

`ValueCodec` khóa một phiên bản definition, revision codec, kiểu Python chính xác của từng field, cột vật lý và storage profile do host khai báo; không suy kiểu từ annotation, tên cột, kiểu SQL hay dữ liệu. `TypedProvider` áp codec đó ở cửa đọc và guarded write của provider đã cấu hình, dùng lại validator từ `FieldSpec` **trước encode và sau decode**. Giá trị giữ nguyên kiểu native: `str` UTF-8 scalar (không NUL/surrogate lẻ), `int` trong `i64`, `bool` đúng `True`/`False` (SQLite lưu `0/1`), `None` chỉ trên field nullable, `False` khác `NULL` và field bị thiếu. `Decimal` finite có scale nguyên `0..18` và unit `unitless`/`percent_point` được lưu thành coefficient `i64` đúng scale, decode về `Decimal` đúng scale đã pin; `MinorMoney` lưu `minor` `i64` dưới currency ba chữ hoa ASCII và exponent nguyên `0..18` do host pin cho mọi field money của resource.

`date` là ngày lịch Gregory, lưu số ngày nguyên tính từ `1970-01-01` (epoch = `0`, có số âm), decode chỉ trong `date.min..date.max` và không đổi thành midnight instant. `datetime` phải aware theo UTC hoặc fixed offset `datetime.timezone`; kết quả decode luôn là UTC, lưu số microsecond `i64` tính từ `1970-01-01T00:00:00Z` mà không dùng `timestamp()` float, giờ địa phương hay DST. `timedelta` là elapsed time, lưu tổng microsecond `i64` có dấu từ days/seconds/microseconds nguyên. Naive datetime, timezone có tên, sai kiểu, ngày ngoài lịch, microsecond ngoài `datetime.min..max`, vượt `i64` và dữ liệu vật lý hỏng đều bị từ chối; offset đầu vào không được lưu lại và không có phép chuyển unit hay làm tròn ngầm.

```python
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from codology import (
    DefinitionKey,
    FieldSpec,
    LogicalSchema,
    LogicalType,
    MinorMoney,
)
from codology.adapters.sqlite.typed_provider import TypedProvider
from codology.adapters.value_codec import DecimalSpec, DecimalUnit, MoneySpec, ValueCodec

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

`query()` và `GuardedWrite` đi qua provider này với consumer/handler không đổi; [test codec](../../tests/test_value_codec.py) và [test temporal](../../tests/test_temporal_value_codec.py) chạy trên SQLite file-backed với field map đổi tên và observer độc lập, gồm round-trip percent point/minor money, ngày nhuận, instant trước/sau epoch, fixed-offset tương đương UTC, duration âm/0/dương, sai kiểu/offset/pin, lệch version/DDL, corruption và hai đầu `i64`. Cấu hình host dùng chung cho ví dụ nằm ở `examples/atomic_approval/wiring.py`; consumer đọc giá trị đã decode qua `typed_settlement()`, `typed_temporal()` và lọc theo `MinorMoney` bằng `find_orders_by_settlement()`. [Test trang](../../tests/test_query_pages.py) nạp operand `bool` equality, `Decimal`/date/instant range qua cùng codec, kiểm `NULLS LAST` + tie-break, keyset/final page/count và cursor gắn policy/filter/order/binding; [test aggregate](../../tests/test_query_aggregate.py) kiểm count toàn tập đã authorize, kiểu `int`, rỗng/NULL, canary ẩn, policy input/result và refusal các phép không hỗ trợ. Chỉ `count` được mở; chưa có aggregate mở rộng, snapshot xuyên request hay public wire format. Xem [quyết định codec](../../docs/sprint-plans/sprint-9.md#d1-value-codec) và [hợp đồng Value](../../docs/official/design/value-model.md).

## Object có kiểu từ đọc đã authorize

`codology.read.typed_object` là bề mặt runtime materialize instance có kiểu từ `query()` đã authorize, từ projection có kiểu và từ object engine resolve cho handler. `ObjectMaterializer` (ở `codology.adapters.sqlite.typed_provider`) dùng chung `LogicalSchema` và `ValueCodec` đã ghim cho đúng phiên bản definition; `TypedObject` bất biến, giữ giá trị đã decode ngay tại cửa đọc, không gọi provider lại, không điền default, không lộ cột vật lý hay field bị cấm. Host gắn key authority bền vững (`HostKeyRegistry` trong profile SQLite), field authority và bằng chứng DDL có ràng buộc `UNIQUE` toàn phần trên `(tenant, key)` (`inspect_unique_key`); consumer nhận qua `ObjectReadGate` do host cung cấp, không tự dựng authority hay ledger. Bằng chứng không chỉ là đường dẫn: nó gắn định danh tệp chính xác (device/inode sau khi resolve alias/symlink) và ánh xạ table/tenant/key do chính provider khai báo. `query_objects()` đối chiếu định danh và ánh xạ của provider hiện tại trước khi đọc, nên bằng chứng của database A không chứng minh provider B dù DDL giống hệt và B chưa có row trùng. Index `UNIQUE` từng đoạn (partial) không được chấp nhận làm bằng chứng, và bằng chứng được đối chiếu lại với DDL hiện hành mỗi lần materialize — DDL đổi thì fail closed. Không có ràng buộc vật lý được chứng minh thì fail closed — không dùng tập `seen` trong process thay cho uniqueness xuyên trang/request/process. Projection gắn với đúng row đã phát hành ref (key, tenant, revision), nên ghép nhầm projection/ref bị từ chối. Seal và provenance chỉ là chống lạm dụng trong process, không phải sandbox hay authority: biên được enforcement là grant sống kiểm lại lúc resolve/invoke, tenant/scope của provider và ràng buộc DB. `instance_version` là revision state, tách khỏi version definition. Ref của object chỉ là handle có kiểu, không cấp quyền.

Trước khi gọi provider, `query_objects()` kiểm tra mỗi field đã chọn trong schema có binding codec tương ứng và khớp ngữ nghĩa `required`/`nullable`; binding lệch bị từ chối thay vì trả về object typed thiếu field.

```python
from examples.atomic_approval.consumer import typed_objects
from examples.atomic_approval.wiring import provision_typed_keys, typed_read_gate

keys = provision_typed_keys(provider)  # host issues keys into its SQLite registry
gate = typed_read_gate(provider, keys=keys)  # proof comes from the provider's storage
page = typed_objects(provider, principal, grants, gate=gate)
order = page.objects[0]
order.identity           # LogicalKey: definition + tenant + key do host cấp
order.status             # str, cùng kiểu mà handler thấy qua invoke
order.settlement_amount  # MinorMoney theo currency/exponent đã pin
order.revision           # revision state, không phải version definition
order.ref                # handle có kiểu; resolve vẫn kiểm grant live
```

Đường trên là runtime trong `codology`; field map đổi tên cột trong `conformance/` chỉ là tiện ích kiểm chứng, không phải capability sản phẩm. [Test tập trung](../../tests/test_typed_object.py) chạy SQLite file-backed qua public API và handler `invoke()` thật, đối chiếu cùng semantic type giữa đọc và handler, kiểm uniqueness khi phân trang/đa request/đa luồng, từ chối khi thiếu bằng chứng DDL, authority do caller tự dựng, ghép nhầm projection/ref và giả seal; cũng kiểm hai database thật (A có constraint, B không có constraint hoặc DDL giống hệt nhưng file khác), ánh xạ sai, provider không chứng minh được định danh, alias/reopen cùng file và thay file tại cùng path, cùng key thiếu/trùng, cross-type/cross-tenant, corruption, denied field và không lazy I/O. Chưa có policy field live, traversal, Function, PostgreSQL hay wire ref.

## Invoke đồng bộ và scoped UoW

`invoke()` là cửa ghi duy nhất: nó lấy graph đã Link, plan đã bind từ đúng graph đó, ref do `query()` phát hành và các grant đọc hiện tại. Trước khi chạy handler, engine kiểm quyền invoke live của principal, từ chối declaration có `approval` mà synchronous invoke không thực hiện được, đối chiếu ref với kiểu tham số đã khai báo rồi resolve lại từng row qua cửa đọc theo tenant/scope. Effect đã khai báo và có outbox binding thì được phép enqueue; ref tự dựng, ref sai kiểu, ref ngoài scope hoặc ref cũ đều không tới được handler.


```python
from codology import DefinitionKey, bind_action
from codology.actions.engine import invoke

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

Handler chỉ nhận `HandlerCtx`: `principal` chỉ đọc, `reads`/`writes`/`calls` đúng khai báo, `require`, `resolve`, `call`, `uow.register_mutation`, `uow.register_guard` và `uow.enqueue_effect`. `register_guard` pin một read dependency đã resolve (key, revision, tenant, scopes và các mapped values); engine kiểm lại mọi guard ngay trong transaction commit cùng business writes, ledger và outbox intents — nguồn đổi sau quyết định của handler, thiếu/sai mapping, hoặc chứng minh storage khác file với các write đã bind đều rollback toàn bộ thay vì persist kết quả cũ. Không có connection, credential, SQL, `commit` hay `rollback` và cũng không có API gửi thông báo; mutation, guard và effect chỉ được đăng ký, rồi nằm trong write set/outbox đã bind. Engine revalidate version/scope trước khi commit rồi gọi `commit_guarded_writes()` trên đúng session đã bind: mọi write và outbox intent trong execution dùng chung một transaction vật lý, guard không khớp thì rollback toàn bộ.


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

Sau khi mất phản hồi, `reconcile(provider, principal, action, request_key)` đọc bản ghi bằng quyền `EXECUTION_READ_PERMISSION` trên một connection mới. Bản ghi hợp lệ trả execution; thiếu, hỏng hoặc provider không truy cập được đều trả `UNKNOWN`, không suy ra commit/rollback và không gọi lại handler. Replay qua `invoke` vẫn kiểm quyền invoke live của requester; quyền đọc chỉ đủ để tra cứu. Khác tenant/principal/action không dùng chung kết quả.

Khi `invoke` trả `UNKNOWN` với `reason == "NOT_COMMITTED"`, provider xác nhận chưa thử COMMIT nên caller có thể retry tường minh bằng đúng `request_key` gốc. `UNKNOWN` khác vẫn mơ hồ: hãy reconcile bằng key/id gốc trước khi quyết định, tuyệt đối không tạo key mới để né kết quả chưa rõ.

`tests/test_request_ledger.py` kiểm một transaction cho ledger và hai write, rollback sạch, replay sau mất phản hồi không chạy handler lần hai, race cùng key, intent lệch, tách biệt scope và quyền đọc/ghi của bản ghi.
