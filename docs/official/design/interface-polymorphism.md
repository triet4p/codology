# Interface and Polymorphism — Versioned Shared Contract and Multi-Type Inbox (C09)

*S12-T11 design for C09, with the owner-approved semantics recorded in the [decision log](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts); no new runtime evidence is claimed. The selected contract is a structural shared shape with exact version-pinned Composition membership and one globally ordered mixed-type Inbox query/Function for `PurchaseOrder` and `ExpenseRequest`. Per-member authority and concrete refs/Actions remain explicit. The Library fixture and M2/M3 lanes are oracles, not installed features, API/version approval or runtime PASS. The source trace is in the [product readiness matrix](../../product-readiness.md#ma-tran-core-ontology).*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Evidence labels and principles

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ declaration, source hoặc chữ ký hiện tại | Đã có ontology contract hoặc runtime behavior |
| **Local** | Source/test cụ thể trên host và backend đã ghi rõ | Đúng trên backend, tenant hoặc profile khác |
| **T11 candidate** | Exact query/Link/Function oracles for the approved C09 semantics | Runtime conformance or an approved public API/version |
| **Owner decision** | Approved semantics are identified in the decision log; exact public syntax/version and unrelated profile/support choices remain open | Approval of every implementation detail, test, transport or support claim |
| **Not established** | No evidence sufficient for the claim | Impossible, rejected or a root non-goal |

Nguyên tắc đọc:

1. **Giữ mục tiêu gốc §23.** Nhiều Object Types chia sẻ semantic contract để consumer đọc và thực hiện công việc đa type; không hạ mục tiêu vì chưa có runtime.
2. **Python class không phải ontology contract.** Chỉ declaration có identity/version và quan hệ được Load/Link kiểm mới tạo membership; mixin, `Protocol`, `issubclass` và duck typing không thay thế nó.
3. **Interface, Composition, query và authority là các khái niệm tách biệt.** Interface khai shape; Composition ghim tập member; query thực hiện operation trên tập đó; host cấp quyền riêng cho từng concrete type.
4. **Approval is not implementation.** The selected structural/membership/query semantics constrain M2/M3, but this document does not claim an implemented API, provider, public version, runtime conformance or change to Sprint 12 status.

### 1.2 Phạm vi C09 và phần giao task khác

**Trong phạm vi:** lựa chọn structural/behavioral; membership và Composition versioned; export/inspection scope; Link conformance; Inbox query/Function đa type; per-member authority/capability; global ordering/count/page/cursor; snapshot/artifact/ref; evolution; hai miền; fail-closed cases và bàn giao M2/M3.

| Concern | Contract liên quan | Ranh giới của T11 |
| --- | --- | --- |
| Object/property lifecycle, required/null/absent/denied (C01–C02) | [T04](../../../artifacts/sprint-12/tasks/S12-T04.md) | Composition không tạo object hay thay semantics field; hai member Inbox dùng cùng required, non-null logical fields. |
| Definition, owner/export và instance key (C03–C04) | [T05](../../../artifacts/sprint-12/tasks/S12-T05.md) | Interface/Composition và member dùng identity/version/owner chính xác; instance vẫn là `(type, tenant, key)`, revision tách khỏi key. |
| Link/traversal (C05–C06) | [T07](../../../artifacts/sprint-12/tasks/S12-T07.md) | Composition không phải graph traversal, consumer JOIN hay quyền đi qua Link; T07 giữ route/policy riêng. |
| Ref và boundary (C07) | [T09](../../../artifacts/sprint-12/tasks/S12-T09.md) | Query row/ref luôn concrete, có scope provenance và live re-authorization; không có `ObjectRef[Interface]`. |
| Value semantics (C08) | [Value model](value-model.md) | `status` dùng string exact; `submitted_at` dùng timezone-aware UTC instant theo T08, không suy codec nominal mới. |
| ObjectSet/query and Function (C10) | [T10](../../../artifacts/sprint-12/tasks/S12-T10.md) | T11 thêm exact Composition làm input cho một logical operation; giữ field gate trước provider, pushdown, coherent page/count và live keyset qua trang. |
| Artifact/evolution (C11) | [T13 / evolution](schema-evolution.md) | T11 yêu cầu pin exact closure/member digest; T13/D12-06 quyết định canonical artifact format, compat class và retention. |
| Logical-to-physical mapping (C12) | [T12 / mapping](logical-physical-mapping.md) | Từng member cần mapping/capability tương thích; không đổi tên field vật lý thành contract chung. |
| Authority/redaction (F08, T03) | [Trust model](trust-model.md#42-query-và-metadata) | Không có grant qua Interface/Composition; host kiểm từng concrete type và field/operation. |
| Profile/API and policy (D12-01/03/06) | [Owner decisions](../../sprint-plans/sprint-12.md#owner-decisions) | Initial embedded Python/SQLite profile and host-owned fail-closed authority semantics are selected. Exact imports/errors, authority-source details, provider support, compatibility windows and release policy remain open. |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/` hay runtime trong T11; chưa có first-class Interface/Composition, Link conformance, snapshot membership edge, artifact role, multi-type query hoặc Function dependency.
- Fixture và implementation lane ở §5–§7 là oracle/kế hoạch M2–M3, không phải test mới hoặc support claim.
- The owner approved the C09 design semantics in this document; the multi-type Interface/Composition/query/Function implementation and all runtime/product claims remain unverified. Sprint plan status remains Main-owned.
- Không tuyên bố C09, F01/F03/F08/F12, production hay release đã PASS.

## 2. Mục tiêu gốc và hiện trạng

<a id="current-runtime"></a>

### 2.1 Mục tiêu gốc §23 được giữ nguyên

[§23](../05-ontology-meta-model.md#sec-23) định nghĩa Interface là cơ chế để nhiều Object Types chia sẻ một semantic contract, ví dụ `Approveable` cho `PurchaseOrder` và `ExpenseRequest`; mục tiêu có thể gồm shared functions, generic queries hoặc Actions trên nhóm object. §23 để mở structural hay behavioral, inheritance hay composition và polymorphic querying, đồng thời cảnh báo không mang toàn bộ inheritance model của OOP sang ontology.

 [§68](../14-research-questions.md#sec-68) retains the structural/behavioral question; [§70](../14-research-questions.md#sec-70) warns against copying OOP inheritance or locking the framework to one backend. The owner selected a **structural** shared contract for the required Inbox; no shared methods, handlers or side effects are implied.

### 2.2 Hiện trạng: không có Interface first-class

Source hiện tại không có Interface/Composition declaration, conformance check, membership inspection hay query đa type. Những seam cần mở:

| Bề mặt | Hiện trạng | Bằng chứng | Gap cho C09 |
| --- | --- | --- | --- |
| Declarations | `Module`, `ObjectType`, `Value`, `Link`, `ObjectRef`, `Action`, `Function`, `Effect`; không có Interface/Composition | Static: [`primitives.py`](../../../src/codology/declarations/primitives.py#L84-L218) | Thêm kind/declaration và grammar tường minh; không suy từ Python base. |
| Load/ownership/export | Load gắn một owner cho mỗi definition; `Module.exports` là ranh giới identity | Static: [`loading.py`](../../../src/codology/model/loading.py#L131-L210), [`primitives.py`](../../../src/codology/declarations/primitives.py#L122-L157) | Định nghĩa owner/export cho Interface, Composition và cross-module members; export không phải data grant. |
| Link/conformance | Resolve references, kiểm kind/export; `reads`/`writes` và `Link` target hiện chỉ nhận ObjectType | Static: [`linking.py`](../../../src/codology/model/linking.py#L114-L234) | Thêm exact Interface/Composition member references, field conformance và error families trước snapshot. |
| Snapshot | Immutable entries pin identity/version/owner/kind/dependencies; `definition_kind` không biết Interface/Composition | Static: [`snapshot.py`](../../../src/codology/model/snapshot.py#L105-L233) | Thêm exact membership edges và canonical member-set fingerprint. |
| Manifest | Pinner chỉ hỗ trợ Action/Function/Effect/ObjectType/Value roles | Static: [`manifest.py`](../../../src/codology/model/manifest.py#L444-L454) | Có artifact role/closure cho Interface, Composition và mọi member; không fallback `latest`. |
| Query/policy | Một `DefinitionKey`, `ReadGrant` và `QueryPolicy` cho mỗi query; provider nhận một `QueryRequest` | Static: [`query.py`](../../../src/codology/read/query.py#L124-L184), [`query_policy.py`](../../../src/codology/read/query_policy.py#L76-L114) | Một multi-type gate phải authorize toàn Composition và từng member trước provider. |
| Cursor/provider | Cursor scope hiện gắn một definition/grant/policy/binding; provider fetch trả một typed page | Static: [`query.py`](../../../src/codology/read/query.py#L311-L424), [`query.py`](../../../src/codology/read/query.py#L662-L698) | Cần global type/key order, member digest và per-member scope/capability trong một cursor. |
| Function | Read session chỉ cho query một exact dependency qua cùng single-type gate | Static: [`function_read.py`](../../../src/codology/read/function_read.py#L150-L262) | Function cần một Composition dependency và cùng một logical multi-type gate, vẫn read-only. |
| Ref/Action | Query row cấp ref concrete; engine so `DefinitionKey` exact rồi resolve dưới grant hiện tại | Static: [`query.py`](../../../src/codology/read/query.py#L228-L299), [`engine.py`](../../../src/codology/engine.py#L639-L736) | Giữ concrete ref/Action; không có Interface ref, dispatch hay authority kế thừa. |

### 2.3 Vì sao Python inheritance/Protocol không phải bằng chứng

Bảy quan sát của proposal S7 vẫn mô tả source hiện tại; chúng là static evidence, không phải test mới:

| # | Sự kiện | Bằng chứng | Hệ quả |
| --- | --- | --- | --- |
| P1 | `identity`/`version` đọc từ class body của chính declaration | [`Declaration._freeze`](../../../src/codology/declarations/primitives.py#L89-L109) dùng `cls.__dict__` | Base class không sở hữu hay kế thừa definition identity. |
| P2 | `properties` lấy annotation của chính class | [`raw_annotations`](../../../src/codology/declarations/annotations.py#L17-L19); [declaration test](../../../tests/test_declarations.py#L61-L68) | Mixin field không tự thành contract/member. |
| P3 | `links` chỉ lấy từ declaration class hiện tại | [`ObjectType.__init_subclass__`](../../../src/codology/declarations/primitives.py#L165-L189) | Inheritance không tự gộp property/link semantics. |
| P4 | Base thường không được đọc như Interface; `Protocol` không thay được declaration kind | Static: current declaration/metaclass behavior | Cú pháp Python không thêm conformance hay runtime type. |
| P5 | `Link`/`ObjectRef` target chỉ là ObjectType | [`_validate_target`](../../../src/codology/declarations/primitives.py#L208-L218) | Không có ref target Interface. |
| P6 | Invoke kiểm exact target; scoped resolve lấy grant theo exact definition | [`_arguments`](../../../src/codology/engine.py#L639-L674), [`_resolve_scoped`](../../../src/codology/engine.py#L719-L736) | Không dispatch theo `issubclass` hay duck type. |
| P7 | Query/grant/cursor/snapshot hiện không có multi-type member set | [`QueryRequest`](../../../src/codology/read/query.py#L319-L339), [`definition_kind`](../../../src/codology/model/snapshot.py#L228-L234) | N query ở consumer không phải một Composition query. |

The earlier evidence explains the implementation gap. S12 records owner-approved design semantics for this use case; this does not turn S7 fixtures into runtime evidence.

## 3. Owner-approved C09 design and representative workload

<a id="recommendation"></a>

### 3.1 Owner-approved end-to-end design

**Owner-approved C09 semantics:** use one structural Interface with explicit exact-version Composition membership; one global mixed-type Inbox query with ordering/page/count/cursor; one read-only Function over the same query gate; per-member authority; and concrete refs and Actions.

This is the selected logical contract for the workload in §3.2, not an implemented API or runtime result. It does not permit per-type query merging or partial member omission. Exact public names/version, operation-specific order fields and provider support remain unselected.

### 3.2 Workload đại diện và semantics chung

Inbox Procurement/Finance có ít nhất:

- `PurchaseOrder` thuộc module `procurement`;
- `ExpenseRequest` thuộc module `finance`;
- cả hai implement cùng `Reviewable@1.0.0`, với `status` và `submitted_at` cùng required/non-null logical type và cùng semantic meaning;
- `approval.inbox@1.0.0` là Composition có đúng hai concrete DefinitionKeys, không tự nhận mọi type có field trùng tên;
- consumer lọc trạng thái chờ review, đọc projection đã grant, phân trang và nhận filtered count trên **một tập xen kẽ toàn cục**.

`status` có cùng ý nghĩa “trạng thái review hiện tại”; `PENDING_REVIEW` có nghĩa request đang chờ reviewer trong cả hai domain. `submitted_at` là UTC instant khi item vào review queue, không phải physical creation/update timestamp tuỳ tiện. Tên/type/meaning phải được author và fixture xác nhận; Link chỉ kiểm shape, không chứng minh ngữ nghĩa nghiệp vụ.

### 3.3 Structural hay behavioral

Đề xuất structural only cho increment này. Interface mô tả identity/version và tập field logical required, exact type/nullability/semantic description. Không đặt method, handler, default, transition, permission, Link, `keyType`, side effect hay transaction behavior vào Interface. Semantics review và mọi mutation vẫn thuộc domain Action cụ thể.

So sánh tên field là cần nhưng chưa đủ: conformance runtime phải kiểm exact declaration shape; fixture author/domain phải xác nhận cùng nghĩa `status`/`submitted_at`. Optional/nullable field chỉ được đưa vào version mới sau quyết định field semantics của T04/T08; không nới coercion hoặc `Any`.

### 3.4 Composition hay inheritance

Đề xuất composition tường minh. Interface version mô tả shape; Composition có identity/version/owner/export riêng và pin (a) một exact Interface DefinitionKey, (b) danh sách tường minh các exact ObjectType DefinitionKeys conform với Interface đó, (c) digest/fingerprint xác định tập member. Member set không được suy từ `implements`, Python MRO, tên class, `hasattr`, registry tự quét hay deployment có thêm type.

Thêm/bỏ/đổi version member tạo Composition revision/digest mới; không thay shape version của Interface nếu shape không đổi. Member change là thay đổi quan sát được vì row/count/order có thể đổi. Exact SemVer class và artifact serialization được T13/D12-06 chốt; dù phân loại thế nào, consumer pin cũ không âm thầm theo `latest`.

### 3.5 Grouped hay global Inbox

Đề xuất **global order**, không grouped per-type page/count: sort `submitted_at ASC` (FIFO), sau đó `DefinitionKey.identity ASC`, `DefinitionKey.version ASC`, canonical host key ASC. Đây là total order qua mọi member, page limit áp dụng toàn Inbox, filtered count là tổng trên toàn authorized Composition trước pagination. `submitted_at` required/non-null; missing, null, corrupt hoặc comparator không tương thích làm cả request fail closed.

Grouped page/count là lựa chọn hợp lý cho các queue tách rời, nhưng không thỏa workload một Inbox xen kẽ. Nếu owner chọn grouped thay thế, phải đặc tả per-type page/count/cursor rõ, không dùng output grouped rồi gọi là global Inbox. T11 candidate chọn global để khớp workload; exact cross-provider key comparator là capability T12 phải chứng minh.

### 3.6 Per-member authority, provider capability và no partial result

Không có grant trên Interface hay Composition. Trước provider access, host/engine lấy grant sống và QueryPolicy theo **từng** concrete DefinitionKey, tenant/scope; kiểm các operation cần dùng (`projection`, `predicate`, `order`, `count`, `cursor`) và field tương ứng (`status`, `submitted_at`). Mapping logic-to-physical, value comparator, predicate/order/count pushdown và coherent read view phải được chứng minh cho mọi member.

Nếu một member trong Composition không có grant/field/operation/capability hoặc mapping hợp lệ, refuse toàn request trước khi đọc; không bỏ member, chạy phần còn lại, trả partial rows/count/cursor hoặc post-filter không giới hạn. Muốn expose subset, host phải chọn một Composition version khác có exact subset đã khai và authorize; không sinh subset động theo quyền rồi che nó bằng page/count.

Export/visibility của declaration cho phép reference đúng module boundary, không cấp quyền đọc row. Inspection (nếu consumer/tool được cấp) yêu cầu quyền metadata riêng trên exact Interface/Composition; chỉ trả metadata đã được phép, không mở directory tự động liệt kê mọi implementer. Inspection không thay query grant. Denial không tiết lộ hidden member name/count.

### 3.7 Function, refs và Actions

Function đọc được khai một exact Composition dependency và gọi một logical read-only multi-type operation qua cùng policy/capability gate. Function không gọi từng `query()` rồi merge, không truy cập raw provider, không tạo grant, Action, write hay ref authority; trusted Python vẫn không phải sandbox.

Mỗi kết quả giữ exact concrete DefinitionKey, tenant/scope context, canonical key, instance revision, selected values và ref do authorized query phát hành. Ref là target/version/key/revision concrete, có in-process provenance tenant/scope, không phải authority; resolve kiểm grant/policy sống, type/scope và revision. `ObjectRef[Interface]` bị từ chối.

Action tiếp theo vẫn khai chính xác `ObjectRef[PurchaseOrder]` hoặc `ObjectRef[ExpenseRequest]` cùng `reads`/`writes`/permission riêng. Consumer/host có thể dùng bảng dispatch tường minh theo exact DefinitionKey để chọn Action, nhưng không có shared Action, wildcard write hay implicit handler inheritance. Query thành công không cấp quyền invoke.

### 3.8 Owner-approved C09 rules and proof boundary

| ID | Selected rule | Enforce seam | Status |
| --- | --- | --- | --- |
| C09-T11-1 | Interface is a versioned structural definition, not an object, grant or Python base. | Declaration/Load/Link | Owner-approved semantics; no runtime implementation. |
| C09-T11-2 | `implements` and Composition membership are explicit and pin exact versions; Link checks cross-module export and required field shape. | Load/Link | Owner-approved semantics; author syntax and runtime conformance remain open. |
| C09-T11-3 | Composition snapshot/artifact pins the exact Interface, member set/digest and full closure. | Snapshot/manifest/T13 | Owner-approved pinning semantics; artifact roles/runtime are not implemented. |
| C09-T11-4 | One global Inbox query runs over the exact Composition; every member grant/policy/capability must pass or the whole request refuses. | Query/provider/T03/T12 | Owner-approved semantics; multi-type query implementation is absent. |
| C09-T11-5 | Page/count in a response share a coherent read view; cross-page cursor is live keyset and binds the Composition/query/authority/mapping inputs. | T10 query/cursor/provider | Selected design contract; multi-type consistency/provider behavior is unverified. |
| C09-T11-6 | A read-only Function uses the same gate; row/ref/Action stay concrete. | Function/engine/ref | Owner-approved semantics; runtime integration is absent. |
| C09-T11-7 | C09 runtime PASS only follows public-path positive/negative M2/M3 proof on the selected profile. | M2/M3 conformance lane | Required evidence; this document is not PASS. |

## 4. Hợp đồng author → query → Function → concrete ref

<a id="conditional-contract"></a>

§4 là contract candidate T11, không phải API đang có. Pseudo-declaration chỉ minh họa identity/version/member set; tên public class/error/profile còn phụ thuộc D12-01/D12-04.

### 4.1 Interface và Composition declarations

```text
Interface workflow.reviewable@1.0.0
  status       : String, required, non-null
  submitted_at : UtcInstant, required, non-null

Composition approval.inbox@1.0.0
  contract : workflow.reviewable@1.0.0
  members  : {
    procurement.purchase_order@1.0.0,
    finance.expense_request@1.0.0
  }
```

`String` nghĩa exact string semantics; `UtcInstant` là logical UTC/timezone-aware instant semantics có evidence trong Value model T08, không giả định một nominal Python `Value`/codec mới. Composition là exact member set; implementation có thể chọn declaration syntax khác sau khi owner chốt API, miễn giữ cùng contract.

Quy tắc authoring/inspection:

- Mỗi Interface, Composition và ObjectType có explicit identity/version và đúng một owning Module. Cross-module use phải qua đúng `Module.exports`; Composition owner phải có quyền reference/export cho từng member. `implements` target là exact Interface key/version, không phải Python class base.
- A member must explicitly implement the pinned Interface version. Extra ObjectType fields are allowed but invisible to the generic projection unless separately requested/granted. Missing, optional-in-place-of-required, nullable-in-place-of-non-null, wrong exact type/unit or conflicting same-name fields refuse Link.
- Composition membership là list/fingerprint bất biến theo exact `(identity, definition version)`; duplicate key, missing/ambiguous target, nonconforming/unexported member hoặc Inbox rỗng/lẻ hơn hai member trong fixture dừng ở Link/configuration. Không tự add members khi deployment mở rộng.
- Module export quyết định reference visibility; nó không cấp row/field/query/Action permission. Metadata inspect là operation riêng trên exact Interface/Composition, cần host authorization, và không tự liệt kê toàn bộ implementer. Không có quyền inspect thì refusal/redaction, không đoán membership qua count/error.
- Optional/nullable fields, Links, defaults, lifecycle, handlers và transition semantics không thuộc structural Interface increment này. Thay đổi chúng theo T04/T06/T08/domain contract.

### 4.2 Link, conformance và error boundary

| Gate/check | Allow oracle | Refusal oracle |
| --- | --- | --- |
| Interface/Composition reference | Exact identity/version tồn tại và đúng kind | Missing/wrong kind/version → unresolved/wrong-kind; không fallback version. |
| Ownership/export | Cross-module contract/member được owner export; Composition consumer dùng đúng export | Unexported → `NotExported`-class Link error; import path/class name không override export. |
| Field conformance | Mỗi required field tồn tại, exact logical type/optionality/unit/nullability và semantics được fixture xác nhận | Thiếu/sai/conflict → `InterfaceMismatch`-class Link error; không coerce, không chờ runtime. |
| Explicit membership | Composition có danh sách exact, non-empty member DefinitionKeys; mỗi member conform và không duplicate | Unknown, ambiguous, empty/duplicate/nonconforming member → `InvalidComposition`/reference Link error. |
| Side effects | Link/Load chỉ kiểm declaration graph; handler, Action và provider chưa chạy | Mọi refusal không tạo snapshot hay partial published Composition. |

`InterfaceMismatch`/`InvalidComposition` là error families được đề xuất; exact class name, public envelope và redaction do D12-01 chọn. Authoring errors được phép chỉ ra module, definition, field và expected/actual declaration metadata; không mang row/key/tenant data.

### 4.3 Snapshot, artifact closure, export và inspection

Snapshot cần entry/version/owner/export cho Interface và Composition, exact dependency edges `implements`, `contract` và từng `member`, cộng canonical member-set fingerprint. Fingerprint đầu vào gồm exact Composition key, exact Interface key/version và sorted exact concrete DefinitionKeys; không gồm tên Python class, table/column, runtime data hay quyền caller. Bất kỳ thay đổi membership nào tạo fingerprint và Composition revision mới.

Manifest/artifact pin phải bao gồm exact Composition, Interface, every concrete member definition, Function declaration nếu dùng, dependency closure và trusted content digests. C11/T13 phải thêm artifact roles/canonical serialization cho kinds mới. Missing member, unsupported role, digest mismatch, unexported dependency hoặc unavailable old closure fail trước handler/provider; không thay bằng `latest`.

Consumer request và cursor luôn mang Composition key/version/fingerprint. Consumer cũ được tiếp tục trên đúng old closure nếu artifact còn pin/available **và** current authority/capability còn cho phép. Khi old closure không còn, trả common missing/digest refusal; không dịch sang member set mới.

Inspection chỉ resolve Composition/Interface exact version; không có search “mọi type đang conform” mặc định. Host có thể cho author/admin kiểm declaration/member metadata dưới metadata policy riêng. Export, inspection hay thấy Composition không làm tăng row access.

### 4.4 Một logical multi-type Inbox query

Operation API name chưa được chốt; ngữ nghĩa cần tương đương một engine-owned `query_composition(composition, request, per_member_authority)` chứ không phải consumer merge:

1. Resolve exact Composition/Interface version và artifact/member digest; xác minh every member đã Link/conform và closure exact.
2. Host cấp current `ReadGrant` + `QueryPolicy` cho **từng** member DefinitionKey. Gate kiểm cùng principal và requested tenant/scope context, permission trên projection/filter/order/count/cursor, cùng field-level grants cho `status`/`submitted_at`.
3. Validate typed request; bind exact per-member logical-to-physical mappings, value/order comparators, pushdown/cost/cancellation/read-view capability. Mọi check phải qua trước provider fetch.
4. Gọi một logical provider operation cho exact Composition. Provider có thể dùng query plan nội bộ phù hợp adapter, nhưng phải thi hành toàn authorized set trong capability đã chứng minh; không expose raw rows hay client fan-out/merge.
5. Filter `status == "PENDING_REVIEW"`; order globally by `submitted_at ASC`, then exact DefinitionKey identity/version and canonical host key ASC; page limit áp dụng toàn tập. `count`, nếu yêu cầu và được grant, là exact filtered total trước pagination.
6. Page và optional count của cùng response mô tả một coherent request read view như T10. Chỉ trả projected concrete rows, count nếu được yêu cầu, và cursor nếu response hoàn tất; provider thiếu capability/read view, cancel, corrupt value hay partial error trả không rows/count/cursor.

Mỗi predicate/order/projection/count/limit phải pushdown được cho mọi member trong Composition hoặc có một bounded route được T10/T12 chứng minh. Không postfilter unbounded, không drop member/capability, không count qua hidden rows. Nếu principal chỉ được dùng một phần, request hiện tại bị refuse; host phải dùng Composition exact-subset đã version hóa, không filter thành member set ngầm.

### 4.5 Function, refs, action authorization

Function declaration pins one exact Composition dependency and its closure. FunctionRead gate obtains fresh grants/policies for all member keys and invokes the same operation above. Function may return the query result or derive bounded output from those rows; it cannot independently call raw adapter, omit a denied member, use an undeclared type, create cursor authority, write, mint ref or invoke Action. Any denial/cancel/provider failure produces no partial Function result.

Every returned row exposes a concrete identity and row-issued concrete reference, not `Reviewable` identity. The row target is exact DefinitionKey plus authorized tenant/scope context, canonical key and instance revision. The current in-process `VersionedRef` carries target/version/key/revision and sealed tenant/scope provenance but no authority; resolution still requires current exact `ReadGrant` and policy. Same key values across different types or tenants are distinct; the T05 uniqueness boundary remains `(logical type, tenant, key)`. A ref from another tenant/scope or definition is non-revealingly refused, never retargeted.

For `PurchaseOrder`, only an Action declared for `ObjectRef[PurchaseOrder]` with its exact Action permission/read/write set can proceed; `ExpenseRequest` follows its own Action/grants. A concrete Action mismatch, lost/revoked read/write grant or stale revision refuses before handler/commit. If a write is permitted, T04/T06 transaction/guard/ledger/outbox oracles remain authoritative; Composition/Function creates no cross-type write or partial state.

### 4.6 Cursor, snapshot and evolution

A continuation cursor binds at least:

- Composition identity/version, Interface identity/version, exact member-set fingerprint and pinned artifact/closure digest;
- principal, tenant and effective scope, every per-member grant identity/fingerprint and QueryPolicy revision;
- normalized predicate, selected projection, global order/tie-break, limit/page contract and count/cursor operation flags;
- every member mapping/value comparator and provider capability fingerprint, plus the global keyset position.

Reauthorize all members on every page before provider access. Grant/policy/member/mapping/capability/query-shape change, tampered cursor, or cursor from another Composition/principal/tenant invalidates it with no replacement page/count. The cursor is not an authority token or cross-request snapshot.

Within one response, page/count must use one coherent read view. Between requests, use T10 live-keyset semantics and recompute count for that request; inserts/deletes/order-key changes may alter later pages/count. Do not promise snapshot-stable membership or exactly-once traversal across pages. A long-lived data snapshot is not selected.

| Change | Candidate rule | Compatibility boundary |
| --- | --- | --- |
| Interface description/class rename without logical identity/shape change | No contract change if exact identity/version/member semantics stay equal | T13 decides packaging classification; no identity inferred from host name. |
| Add/rename/remove/type/nullability/unit/meaning of a contract field | Publish new exact Interface version; required or semantic break requires explicit new incompatible contract version and updated members | Old Composition remains bound to old exact closure; new consumer must pin new version. No latest alias. |
| Add/remove/replace a Composition member or concrete definition version | Publish a new Composition revision and fingerprint even if Interface shape is unchanged | Existing consumer/cursor stays on old exact set if retained and authorized; new set never rewrites it. SemVer class is T13/D12-06. |
| Query order/projection/Function contract changes | Version the exact query/Function contract and cursor scope | Old cursor refused under new shape; no silent reinterpretation. |
| Old Interface/Composition/member artifact missing or digest mismatch | Fail before provider/handler | Missing/digest refusal; never load current `latest` or silently shrink closure. |

These rules are compatibility inputs to T13’s B1→B2→B1 and exact-artifact lane, not a completed migration/release decision.

### 4.7 Public refusal and redaction

Build-time author/link errors may identify the definition and mismatching field. Runtime query/Function/ref errors use one profile-selected redacted envelope; no partial rows, count, cursor, hidden member name, hidden field/value, tenant/key existence, provider detail or type-specific error timing. Distinguish authorized stale revision only when T09 permits disclosure; otherwise return the common refusal. All expected identifiers are error families, not frozen public API names.

## 5. Fixtures and fail-closed oracles

<a id="fixtures"></a>

These are deterministic M2/M3 fixtures and expected public outcomes; none was run for this design task.

### 5.1 Two concrete types, one global Inbox

Primary fixture: `workflow.reviewable@1.0.0`; `procurement.purchase_order@1.0.0`; `finance.expense_request@1.0.0`; exact `approval.inbox@1.0.0`; tenant `A`, scope `team-1`. Both concrete definitions explicitly implement the shared shape. Alice has current grants/policies for both member types, including projection/filter/order/count/cursor on required fields.

| Row | Concrete type and key | `status` | `submitted_at` |
| --- | --- | --- | --- |
| PO-1 | `procurement.purchase_order@1.0.0` / `PO-1` | `PENDING_REVIEW` | 09:00Z |
| EX-1 | `finance.expense_request@1.0.0` / `EX-1` | `PENDING_REVIEW` | 09:05Z |
| PO-2 | `procurement.purchase_order@1.0.0` / `PO-2` | `PENDING_REVIEW` | 09:05Z |
| PO-3 | `procurement.purchase_order@1.0.0` / `PO-3` | `APPROVED` | 09:06Z |

For `status == PENDING_REVIEW`, global order and `limit=2`, page one is `PO-1, EX-1`; page two is `PO-2`; filtered count is `3` on each response when requested. The equal-time rows use DefinitionKey identity/version then canonical key tie-break. An independent fixture/DB observer computes the authorized set and order, not the consumer’s merged output.

`PendingReviewInbox` is a read-only Function with that one exact Composition dependency. Calling its public read path must return the same page/count/cursor as the logical query gate. It must not invoke two single-type queries and merge them.

### 5.2 Link/conformance and export cases

| Setup | Expected public outcome | Observer / invariant | Lane |
| --- | --- | --- | --- |
| PO and ExpenseRequest both conform to exact required shape and are listed in exact Composition | Load/Link succeeds; snapshot records Interface, Composition, exact member edges/fingerprint; manifest pins closure | No handler/provider execution during Link; member set equals fixture manifest | M2.1 author/Link/snapshot/artifact |
| `Budget` explicitly implements but lacks `submitted_at`; or `submitted_at` is nullable/wrong type | Link refuses with conformance error; no Composition snapshot | No query/provider/row; no partial published member | M2.1 negative Link |
| `AuditEvent` has same fields but no `implements`/Composition membership | Not a member; no Link error solely for its unrelated fields; never appears in Inbox | No duck typing or registry discovery | M2.1 + M2 query |
| Cross-module Interface/member not exported, wrong kind/version, duplicate exact member, unknown member | Link/config fails with `NotExported`, `WrongKind`, unresolved or Composition error family | No version fallback; no snapshot/manifest/publish | M2.1 negative Link |
| Additional unrelated field on a conforming ObjectType | Link remains conforming; generic projection excludes it unless separately requested/granted | No leak through row repr/inspection/error | M2.1 and M2.2 |

### 5.3 Query, field authority and global order

| Setup | Expected public outcome | Observer / invariant | Lane |
| --- | --- | --- | --- |
| Alice authorized for both members; positive `PENDING_REVIEW`, `submitted_at ASC`, global limit/count | Interleaved result exactly `PO-1, EX-1, PO-2`, count 3; cursor continues after `EX-1` | Compare concrete identity, values, total order, count/cursor to fixture-derived set | M2.2 SQLite primary; M3 selected installed profile |
| Bob has PO grant but no ExpenseRequest grant for the requested two-member Composition | Whole request is a redacted refusal before provider; no PO-only success, count or cursor | Provider-call counter unchanged; no hidden-member name or count oracle | M2.2 policy refusal |
| Alice lacks `predicate(status)`, `order(submitted_at)`, projection field, count or cursor operation on any member | Refuse whole request before provider; no `None`, omission or partial page | Authority trace and provider-call counter; hidden values cannot affect result | M2.2 policy refusal |
| One member mapping, exact UTC comparator, filter/order/count pushdown, bound or coherent request view is unavailable | Refuse whole operation; no client merge/unbounded post-filter/partial count | Capability/mapping record and no provider-call or no-result observer as defined by the failing phase | M2.2/T12 capability lane |
| `submitted_at` missing/null/corrupt or inconsistent semantic value in one member | Refuse the whole page/count; do not skip row or reorder it as if valid | Independent observer shows source data unchanged; no partial cursor | M2.2 value/provider refusal |
| `count` requested on filtered query | Count is the exact authorized filtered Composition set before page, not page length | Compare independently computed set/count; same request read view as page | M2.2 coherent page/count |
| Owner explicitly selects exact one-member Composition for a consumer with PO-only authority | Query the one-member version normally; do not silently shrink the two-member Composition | Inspect/pin one-member digest and verify its membership is declared/versioned | M2.1/M2.2 explicit subset |

### 5.4 Tenant, same-key, ref and Action cases

| Setup | Expected public outcome | Observer / state invariant | Lane |
| --- | --- | --- | --- |
| PO and ExpenseRequest use the same canonical key in tenant A | Both rows remain distinct by concrete DefinitionKey and type-specific mapping | Neither query nor Action resolves/updates the other type; revisions independent | M3 two-type fixture |
| Same type/key value exists in tenants A and B; request grant is tenant A | Only tenant A’s authorized row/count/cursor can appear | Tenant B row unchanged and invisible; no existence oracle | M3 synthetic tenants + independent observer |
| Ref issued from tenant A/scope uses same type/key as tenant B row, then caller supplies tenant B grant/context | Non-revealing refusal, never retarget to B | Ref provenance mismatch; B row/revision/ledger/outbox unchanged | M2.3/M3 concrete resolve |
| Query returns PO ref; consumer passes it to ExpenseRequest Action or uses wrong target/version | Refused before handler | No provider mutation, revision, ledger or outbox change | M2.3 engine + observer |
| Grant revoked after page, or state revision changes before invoke | Live re-authorization denies revoked access; stale authorized ref follows T09/T04 stale rule | No silent refresh/retry, no handler/write/partial transaction | M2.3/M3 revoke/stale lane |

### 5.5 Cursor, membership drift and old consumer

| Setup | Expected public outcome | Observer / invariant | Lane |
| --- | --- | --- | --- |
| Cursor malformed/tampered or reused across principal, tenant, scope, composition, query shape or member-policy revision | Invalid/common refusal before provider; no rows/count/cursor | Provider-call counter unchanged; cursor grants no authority | M2.2 cursor gate |
| Grant, field policy, mapping or capability changes between pages | Reauthorize all members; refuse old cursor before provider if any bound input changes | Revocation cannot be restored by cursor; no partial next page | M2.2 host authority + provider observer |
| Membership changes but caller pins old exact Composition and its full artifact closure remains available | Continue old member set only if all current grants/capabilities still allow it | Snapshot/manifest digest remains old; no current member silently enters | M2.1/M2.2 exact pin |
| Old consumer closure missing, changed digest, or old cursor used with new Composition revision | Refuse before provider; no fallback/latest and no implicit membership update | Missing/digest reason is redacted; no row/count/cursor | M2.1 artifact + M3 B1/B2/B1 |
| Insert before/after cursor, delete row or change order key between pages | Live-keyset behavior from T10; recompute count on each page; no cross-page snapshot guarantee | Independent transaction records mutation and expected current set | M3 data-change lane |
| Provider cannot give page and requested count one coherent request view | Refuse combined response rather than mix snapshots | Observer confirms no count/page partial response | M2.2 provider conformance |

### 5.6 Independent domain reuse: Library

Declare `library.book_reservation@1.0.0` and `library.interlibrary_loan@1.0.0` in Library-owned modules. Both explicitly implement the same exported `workflow.reviewable@1.0.0` with the same `PENDING_REVIEW` and queue-entry instant meaning. A `library.review_inbox@1.0.0` Composition pins those exact members. Run the same generic query and Function gate with new declarations, grants, mappings and synthetic rows; do not add a `library` branch to core or consumer query logic.

The positive oracle is independently calculated from the Library fixture and its host/provider observer. Repeat one nonconforming member, one ungranted member, a mapping/capability refusal and a stale cursor. The same read semantics must hold; only declarations, host grants, mappings and test data differ. This is planned M2/M3 evidence, not an assertion those domain types already exist.

### 5.7 Evidence boundary

Do not count as positive evidence: matching Python fields without Link; Interface/Composition metadata without pinned closure; two `query()` calls merged by app code; grouped pages presented as global; empty page after denied member; source inspection alone; mock provider replacing the selected real lane; or a stale cursor that returns a page anyway. Each refusal case needs public result plus provider/DB/Function/Action observer and no-partial invariant. Static doc checks in this task do not establish any runtime case.

## 6. Owner-approved C09 semantics and remaining details

<a id="owner-decisions"></a>

The owner selected the following logical contract. The exact public authoring syntax/version and provider/API surface are not approved here, and no runtime conformance is implied.

| Decision | Owner-approved semantics | Remaining / not inferred |
| --- | --- | --- |
| Shared shape | Structural Interface for required shared fields; no shared methods, state transitions, handler or side effects | Exact type/nullability per published Interface and author API version |
| Membership | Explicit version-pinned Composition with exact DefinitionKeys and digest; no inheritance or auto-discovery | Exact declaration syntax/implementation and per-version migration |
| Inbox query | One generic global mixed-type query with deterministic order, page, count and cursor; the representative fixture uses UTC `submitted_at`, then concrete identity/version/key | Universal business sort field, query API spelling and runtime/provider comparator |
| Authority | Check every concrete member, field and operation; missing permission/capability refuses the whole requested Composition | Exact source/API implementation and any subset-view syntax |
| Function / refs / Actions | One read-only Function uses the same query gate; refs and Actions remain concrete and independently authorized per member | No shared Action, `ObjectRef[Interface]` or Function-to-Action permission inheritance |
| Export / metadata | Module export governs cross-module references; metadata inspection has separate authority and never grants row access | Exact public member registry/inspection API |

These choices are design semantics only. The host-owned identity/authority contract, live checks and separate audit-export permission are defined in [Trust Model §7.3](trust-model.md#73-one-authorization-contract-for-function-and-action); exact stable imports/error versions remain open. No Interface/Composition runtime, multi-type query/cursor, Function dependency or second-domain execution is claimed.
## 7. A1–A5 trace and M2/M3 handoff

<a id="traceability"></a>

### 7.1 A1–A4 evidence trace

| Acceptance / claim | Current source and design evidence | T11 candidate / gap | Next independent proof |
| --- | --- | --- | --- |
| A1 — C09 origin and profile | Meta-model [§23](../05-ontology-meta-model.md#sec-23); source seams §2; related C01–C08/C10–C12 and T04/T07–T10 evidence linked above. Existing state is Static/Local and profile-bounded. | The owner-approved design target is explicit here, but current code has no Interface, Composition, conformance, multi-type cursor or artifact roles. | M2/M3 trace and prove the exact implementation; no support claim follows. |
| A2 — core contract | Current single-type gates in `query.py`, `query_policy.py`, `function_read.py`, `engine.py`; T04 field/revision, T09 ref, T10 page/count/cursor contracts. | §§3–4 specify author/Load/Link/Snapshot/artifact/bind/query/Function/ref/Action phases, ownership, fields/operations, no-partial errors, version pins and read-only state boundary. | M2 public declaration/query/Function behavior plus independent data/ref/handler observer; exact public names wait for D12-01. |
| A3 — two types and independent domain | Original PurchaseOrder/ExpenseRequest example §23; current module/export/query/runtime gaps in §2. | §5 uses two exact Finance/Procurement members and separate Library-owned member types with no consumer type branch; per-member authority denies whole Composition, with explicit subset alternative. | M2 positive/negative conformance and authorized-set tests; M3 repeat same contract in Library with host/provider observer. |
| A4 — fail closed/compatibility | T04 state/revision, T05 `(type, tenant, key)`, T09 concrete ref, T10 pre-provider policy/cursor and T13 compatibility seams. | §5 covers missing/nonconforming/unexported/denied member, field/capability/mapping, tenant/same key, stale/wrong ref, changed/tampered cursor, exact old/new Composition, data change and Function no-write; each has no-partial state oracle. | M2/M3 public-path refusal vectors and independent provider/DB/ledger/outbox observers; T13 B1→B2→B1 for retained/missing artifacts. |

### 7.2 A5 runnable M2/M3 package

| Order / lane | Seam and exact input | Required output and independent oracle | Stop condition |
| --- | --- | --- | --- |
| M2.1 — author/Load/Link | `primitives.py`, `loading.py`, `linking.py`; Interface fields, `implements`, exact Composition keys, cross-module exports | Valid PO/ExpenseRequest and invalid/missing/wrong-type/unexported members through public Load/Link; verify no snapshot/handler on refusal | D12-01 may delay public spelling only; do not drop conformance. |
| M2.1 — snapshot/artifact/inspect | `snapshot.py`, `manifest.py`; exact Interface/Composition/member/Function closure and inspection grant | Snapshot has explicit edges/fingerprint; trusted artifact/dependency pins retain exact closure for pending use; metadata inspect is separately authorized | Exact manifest/API version and artifact retention wiring are unimplemented; no `latest` fallback. |
| M2.2 — multi-type query/provider | `query.py`, `query_policy.py` plus T12 mapping/provider seam; exact Composition, per-member grants/policies, status filter, global order, page/count/cursor | One logical query returns PO/ExpenseRequest mixed page, exact count and bound cursor; instrumented/provider and independent file-backed DB observers verify authorized set, order, preflight and no-partial refusals | Any missing member policy/mapping/operator/comparator/coherent view refuses; no client merge or mock fallback. |
| M2.3 — Function and concrete Action | `function_read.py`, `engine.py`; Function exact Composition dependency then concrete issued row refs and per-type Action declarations | Same query gate through read-only Function; exact target/action/grant/revision verified independently; revoke/stale/wrong-type refuses without state/ledger/outbox partial change | No Function write or shared Action; D12-03 and T04/T09 rules remain binding. |
| M3 — independent domain and selected profile | Fresh synthetic Library modules/host/tenant/grants/mapping, same Interface/query/Function logic; clean installed candidate per T02/D12-01 | Positive and negative Library results match independently computed set/refusal; repeat only on profile/provider explicitly selected by owner | No silent backend fallback; D5 PG remains separate candidate lane only if selected. |

Sprint 12 scope is design, source cross-check and focused document validation only. No implementation, provider setup, external secret, user-run test or runtime proof is required for this task. M2/M3 lane is deterministic and runnable by repo-owned fixture/driver; case input, expected public result and observer are specified above, not delegated to the user.

### 7.3 Current vs planned and focused document checks

**Observed current seams:** declarations freeze their own annotations; Load assigns explicit owners; Link resolves exact refs and export/kind; Snapshot is immutable but has no Interface/Composition kinds; manifest rejects those roles; `query()` and `FunctionReadSession.query()` each use one exact definition; `QueryPolicy` is definition-bound; Action parameters resolve exact concrete refs. These are source facts, not newly executed behavior.

**Planned but not established:** Interface/Composition declarations and inspection, semantic conformance, membership fingerprint/manifest closure, single multi-type provider operation, all-member authority/capability gate, global cursor, multi-type Function, and M2/M3 positive/refusal cases. The artifact `artifacts/sprint-12/tasks/S12-T11.md` records the full source/claim/evidence table and focused-check output. Product index synchronization is limited to `docs/official/README.md`; plan status remains Main-owned; no changelog entry applies to design-only documentation.

## 8. Non-claims and related references

**Non-claims**

- This document records owner-approved T11/C09 design semantics, not proof of implementation, conformance, query, Function, Action, profile support or runtime PASS.
- The static S7 observations remain useful, but S7’s P0 deferral and grouped-query recommendation are historical. The owner-approved S12 semantics supersede those proposals; implementation and evidence are still pending.
- Exact author syntax/version, runtime conformance, support profile and release remain unapproved. No other D12 decision is implied by C09.
- No test, build, lint, provider scenario, snapshot mutation or Action was run as part of this documentation task.

**Liên kết**

- [Sprint 12 T11/A1–A5](../../sprint-plans/sprint-12.md#atomic-tasks) · [D12-04](../../sprint-plans/sprint-12.md#owner-decisions) · [T11 task evidence](../../../artifacts/sprint-12/tasks/S12-T11.md)
- [Meta-model §23](../05-ontology-meta-model.md#sec-23) · [Product readiness C09](../../product-readiness.md#ma-tran-core-ontology) · [Research §68](../14-research-questions.md#sec-68)
- [Object Model/T04](object-model.md) · [Link Traversal/T07](link-visibility-traversal.md) · [Value Model/T08](value-model.md) · [ObjectRef/T09](object-ref.md) · [ObjectSet and Query/T10](objectset-query.md)
- [Definition/Instance Identity](definition-identity.md) · [Logical-to-Physical Mapping/T12](logical-physical-mapping.md) · [Schema Evolution/T13](schema-evolution.md) · [Trust Model](trust-model.md)
- Source: [`primitives.py`](../../../src/codology/declarations/primitives.py) · [`loading.py`](../../../src/codology/model/loading.py) · [`linking.py`](../../../src/codology/model/linking.py) · [`snapshot.py`](../../../src/codology/model/snapshot.py) · [`manifest.py`](../../../src/codology/model/manifest.py) · [`query.py`](../../../src/codology/read/query.py) · [`query_policy.py`](../../../src/codology/read/query_policy.py) · [`function_read.py`](../../../src/codology/read/function_read.py) · [`engine.py`](../../../src/codology/engine.py)
- Existing scoped tests inspected as historical/local evidence only: [declarations](../../../tests/test_declarations.py#L61-L68) · [linking](../../../tests/test_linking.py#L260-L319).
