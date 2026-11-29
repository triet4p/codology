# Interface and Polymorphism — Structural Conformance, Composition and Deferred Multi-Type Query (C09)

*Đề xuất cho S7-T16, **chưa được owner duyệt và không tạo bằng chứng runtime mới**. Tài liệu giữ nguyên mục tiêu gốc §23, chứng minh vì sao Python inheritance/Protocol hiện tại không phải ontology contract, rồi khuyến nghị owner hoãn C09 cho profile P0 và chỉ chọn một increment structural dựa trên composition khi có use case. Nếu owner chọn, tài liệu đặc tả contract, per-type policy và fixture hai type phù hợp + một type sai + interface evolution để S9/S10 chứng minh. Bằng chứng hiện trạng là Static/Local đọc từ source, test và [ma trận sản phẩm](../../product-readiness.md#ma-tran-core-ontology); mọi fixture ở §5 là **đặc tả có điều kiện**, không phải kết quả đã chạy.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn và bốn nguyên tắc

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, source, chữ ký hoặc ngữ nghĩa Python áp lên chúng | Đã có contract ontology hay đã chạy đúng |
| **Local** | Test/source cụ thể trên host + SQLite/in-process đã có trong repo | Đúng trên backend, tenant hay profile khác |
| **Chưa chứng minh** | Không thấy bằng chứng tương ứng trong hồ sơ đã đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S9/S10 nếu owner chọn, kèm fixture phải chạy | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T16-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu tự chọn ngôn ngữ, API hay ngưỡng số |

Bốn nguyên tắc đọc:

1. **Mục tiêu §23 không bị xóa hay viết lại.** Interface vẫn là một candidate của meta-model; việc hoãn chỉ có nghĩa "chưa thuộc profile đầu tiên", không phải non-goal ([product scope §6](product-scope-profile.md), [readiness C09](../../product-readiness.md#ma-tran-core-ontology)).
2. **Python class không phải ontology contract.** `class PurchaseOrder(ObjectType)` là definition do author khai báo; `class PurchaseOrder(ObjectType, Approveable)` chỉ là cú pháp Python trừ khi Load/Link gán nghĩa ontology cho base đó. Hiện tại không có nghĩa đó — xem §2.3.
3. **Interface không phải Object và không phải grant.** Một Interface (nếu chọn) là definition M1 chia sẻ **hình dạng contract**; nó không tạo instance, không cấp quyền, không thay `DefinitionKey` của object, và không biến `ResolvedObject` thành instance của class nào.
4. **Đề xuất không phải approval.** Khuyến nghị ở §3 và contract ở §4 chỉ có hiệu lực khi owner chốt `T16-D*`. Không dùng chúng để đánh fail task khác, đổi status plan hay tuyên bố S9 đã có việc.

### 1.2 Phạm vi C09 và phần giao task khác

**Trong phạm vi:** use case quyết định có chọn Interface hay không; structural so với behavioral; composition so với inheritance; query đa type hoặc hoãn kèm trigger; contract conformance/per-type policy/interface evolution nếu chọn; và bằng chứng vì sao Python inheritance không đủ.

| Concern | Chủ sở hữu | Ràng buộc từ C09 |
| --- | --- | --- |
| Tầng Object, `QueryRow`, `ResolvedObject` (C01) | S7-T8, [object model](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới) | Interface không tạo object/handle mới; object vẫn là handle concrete theo `DefinitionKey` |
| Property/type/metadata, required/nullable (C02) | S7-T9, [property model](property-metadata-model.md#trang-thai) | Conformance so tên + kiểu đã khai; optional member phụ thuộc quyết định required/nullable của C02 |
| Definition identity/version, export (C03) | S7-T10, [definition identity](definition-identity.md#host-rename) | Interface là definition có identity/version/owner; `implements` là tham chiếu version-explicit |
| `ObjectRef`/`VersionedRef` (C07) | S7-T12, [object ref](object-ref.md#proposed-semantics) | Ref vẫn concrete; không có `VersionedRef[Interface]` hay interface-wide authority |
| Query/ObjectSet, page/cursor/count (C10) | S7-T17 | Multi-type query là increment riêng; C09 chỉ chốt membership và policy, C10 chốt page/count/cursor |
| Schema evolution, SemVer, artifact (C11) | S7-T19, [evolution §2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) | Interface version, member change và artifact role phải theo bảng PATCH/MINOR/MAJOR |
| Logical-to-physical mapping (C12) | S7-T18 | Cùng logical member có thể map cột khác nhau theo type; interface query cần mapping này |
| Trust boundary, grant, redaction | S7-T3, [trust model](trust-model.md#42-query-và-metadata) | Không có grant cấp qua interface; mỗi type vẫn cần `ReadGrant`/permission riêng |
| Profile và mức cam kết | S7-T1, [product scope](product-scope-profile.md) | C09 là **R** cho P0; không mặc định first-class |
| Discovery/AI dùng interface làm nhóm | F02/F13, S10/S12 | Chỉ là trigger; không mở transport hay metadata surface ở S7 |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime trong Sprint 7; không thêm `Interface` primitive, không đổi Load/Link/Snapshot/manifest.
- Không fixture nào ở §5 được chạy mới. Cột **Hiện trạng** chỉ trích source/test đã có; cột **Đề xuất S9/S10** là tiêu chí phải chứng minh **nếu owner chọn Interface**.
- Không tuyên bố conformance structural đã được enforce, query đa type đã có, shared Action/Function qua interface đã chạy, hay interface đã được version/pin như artifact.
- Không đánh PASS cho C09, F01/F03/F08/F12, runtime, production hay release; không thay quyết định owner và không đổi status của [sprint plan](../../sprint-plans/sprint-7.md).

## 2. Mục tiêu gốc và hiện trạng

<a id="current-runtime"></a>

### 2.1 Mục tiêu gốc §23 được giữ nguyên

[§23](../05-ontology-meta-model.md#sec-23) định nghĩa Interface là cơ chế để nhiều Object Types chia sẻ một semantic contract, ví dụ `Approveable` cho `PurchaseOrder` và `ExpenseRequest`; mục tiêu là hỗ trợ shared functions, generic queries hoặc Actions trên nhóm object. Cùng mục đó nêu ba câu hỏi **chưa chốt**: interface chỉ structural hay còn behavioral; inheritance, composition và polymorphic querying ra sao; và cảnh báo không mang toàn bộ inheritance model của OOP sang ontology một cách máy móc.

[§68](../14-research-questions.md#sec-68) giữ "Interfaces — structural hay behavioral contracts?" là open question; [§70](../14-research-questions.md#sec-70) cảnh báo framework chỉ có schema, lặp ORM và khóa backend. Vì vậy tài liệu này **không** biến cú pháp minh họa `class PurchaseOrder(ObjectType, Approveable)` thành cam kết, và không chọn behavioral contract thay owner.

### 2.2 Hiện trạng: không có Interface first-class

Tìm trong `src/`, `tests/`, `examples/` không thấy primitive, declaration kind, conformance check hay query đa type nào tên `Interface`. Bảng dưới là bề mặt thực tế mà một Interface sẽ phải đi qua:

| Bề mặt | Hiện trạng | Bằng chứng | Hệ quả cho C09 |
| --- | --- | --- | --- |
| Declaration kinds | `Module`, `ObjectType`, `Value`, `Link`, `ObjectRef`, `Action`, `Function`, `Effect`; không có `Interface` | Static: [`primitives.py`](../../../src/codology/declarations/primitives.py#L82-L268) | Interface phải là declaration kind mới hoặc một dạng `Value`/metadata mới — chưa chọn |
| Base của `ObjectType` | Không kiểm tra base; base lạ được Python chấp nhận nhưng framework không đọc | Static: [`ObjectType.__init_subclass__`](../../../src/codology/declarations/primitives.py#L158-L188) chỉ kiểm `keyType`/`links` | Thêm một base không tạo contract; xem §2.3 |
| `Link`/`ObjectRef` target | Chỉ chấp nhận `ObjectType` hoặc forward string | Static: [`_validate_target`](../../../src/codology/declarations/primitives.py#L206-L216) | Interface không thể là `Link`/`ObjectRef` target nếu không đổi luật |
| `reads`/`writes` của Action/Function | Chỉ nhận `ObjectType` | Static: [`linking.py:215–220`](../../../src/codology/linking.py#L215-L220) | `reads=(Approveable,)` bị `WrongKind` trước runtime |
| Snapshot | `definition_kind` chỉ trả sáu kind; dependency là cặp identity/version/owner/kind | Static: [`snapshot.py:192–222`](../../../src/codology/snapshot.py#L192-L222) | Không có entry/edge membership; phải thêm kind + edge nếu chọn |
| Manifest | Chỉ pin `Action`/`Function`/`Effect`/`ObjectType`/`Value`; kind khác bị `UnsupportedArtifact` | Static: [`manifest.py:444–453`](../../../src/codology/manifest.py#L444-L453) | Nếu `implements` được ghi thành dependency, Interface chưa có role sẽ làm pin fail cho tới khi C11 thêm role/format |
| Query | Một `from_`, một `ReadGrant`, một `QueryRequest.definition`, cursor scope theo một definition | Static: [`query.py:68–89`](../../../src/codology/query.py#L68-L89), [`query.py:236–305`](../../../src/codology/query.py#L236-L305) | Không có multi-type query; muốn có phải mở contract mới |
| Invoke/ref | Ref phải issued; `DefinitionKey` phải khớp chính xác `ObjectRef[T].target`; grant tra theo ref definition | Static: [`engine.py:621–645`](../../../src/codology/engine.py#L621-L645), [`gate_support.py:67–88`](../../../src/codology/gate_support.py#L67-L88) | `ObjectRef[Interface]` không đi qua được cửa hiện tại |
| Handler runtime | `ResolvedObject` là handle value theo tên cột, không phải instance của class declaration | Static/Local: [`engine.py:147–175`](../../../src/codology/engine.py#L147-L175), [object model §4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới) | `isinstance`/method dispatch không phải runtime type semantics |

Kết luận: C09 là **nghiên cứu/chưa chứng minh**, không phải tính năng ẩn. Không được viết "interface đã có ở mức declaration" chỉ vì Python cho phép đa kế thừa.

### 2.3 Vì sao Python inheritance/Protocol không phải bằng chứng

Bảy quan sát dưới đây đọc trực tiếp từ source và được xác nhận bằng introspection read-only trong tiến trình (không phải test mới của repo). Chúng là lý do kỹ thuật để tiêu chí "không lấy Python inheritance làm bằng chứng" không phải một yêu cầu hình thức.

| # | Sự kiện | Bằng chứng | Hệ quả |
| --- | --- | --- | --- |
| P1 | `identity`/`version` chỉ đọc từ **class body của chính definition**, không đọc base | [`Declaration._freeze`](../../../src/codology/declarations/primitives.py#L89-L108) dùng `cls.__dict__`; `_require_text` nói rõ không suy từ host class | `class Child(BaseObject)` không có `identity`/`version` riêng bị `DeclarationError`; ontology không "thừa kế" definition |
| P2 | `properties` chỉ lấy annotation **của chính class**, không gộp annotation từ base/mixin | [`raw_annotations`](../../../src/codology/declarations/annotations.py#L17-L19) dùng `inspect.get_annotations(..., eval_str=False)`; [test_declarations](../../../tests/test_declarations.py#L61-L68) khẳng định chỉ có field khai trong body | Trong hiện trạng, mixin khai `status: str` **không** xuất hiện trong `properties`; nó không phải member của contract |
| P3 | `links` chỉ lấy từ `cls.__dict__`, không gộp base | [`ObjectType.__init_subclass__`](../../../src/codology/declarations/primitives.py#L171-L188) lặp `cls.__dict__` | Kể cả `ObjectType` kế thừa `ObjectType` cũng không thừa kế link/property contract; `issubclass` đúng nhưng contract rỗng |
| P4 | Base lạ được chấp nhận nhưng vô nghĩa; `typing.Protocol` không dùng được | Quan sát hiện trạng: `class WithMixin(ObjectType, Mixin)` tạo được nhưng `properties == {}`; `class WithProtocol(ObjectType, P)` lỗi `TypeError: metaclass conflict` | Không thể dùng `Protocol` làm Interface; mixin chỉ là trang trí Python |
| P5 | `Link`/`ObjectRef` từ chối target không phải `ObjectType` | [`_validate_target`](../../../src/codology/declarations/primitives.py#L206-L216) | Một class `Approveable` thường không thể làm target; không có "reference tới interface" |
| P6 | Resolve/invoke so `DefinitionKey` chính xác, không so tập member | [`ref_target`](../../../src/codology/gate_support.py#L67-L74), [`_arguments`](../../../src/codology/engine.py#L621-L645), [`_resolve_scoped`](../../../src/codology/engine.py#L690-L707) | Ref của `PurchaseOrder` không khớp `ObjectRef[Approveable]`; không có fallback theo `issubclass` |
| P7 | Query/grant/cursor và snapshot không có khái niệm nhóm type | [`QueryRequest`](../../../src/codology/query.py#L236-L248), [`ReadGrant`](../../../src/codology/query.py#L68-L89), [`definition_kind`](../../../src/codology/snapshot.py#L217-L222) | Không thể trả một page trộn type hay một count theo interface nếu không mở contract mới |

Hệ quả trực tiếp: một "Interface" chỉ là Python base sẽ **không** xuất hiện trong `properties`, `links`, `snapshot`, `manifest`, grant, ref hay query; nó không tạo conformance, không tạo per-type policy và không tạo interface evolution. Dùng nó làm bằng chứng sẽ là bằng chứng về cú pháp Python, không phải về ontology contract.

## 3. Khuyến nghị owner

<a id="recommendation"></a>

### 3.1 Tóm tắt khuyến nghị

**Đề xuất: giữ C09 ở trạng thái R (deferred) cho profile P0.** Không thêm `Interface` primitive, conformance check hay multi-type query vào S9 theo mặc định. Lý do không phải "khó", mà là:

- chưa có use case nào được owner duyệt cần nhóm type ở runtime;
- các thành phần nền mà interface phụ thuộc (logical property mapping C12, optional/required C02, per-type grant mở rộng, artifact role C11) chưa chốt;
- lợi ích có thể đạt bằng composition/duplicate declaration ở chi phí thấp hơn trong P0;
- thêm một primitive chỉ để mô tả nhóm mà không có hành vi sẽ lặp lại rủi ro "framework chỉ có schema" ở [§70](../14-research-questions.md#sec-70).

**Nếu owner chọn Interface**, increment đầu tiên đề xuất chỉ gồm: **structural contract** + **composition tường minh** + **link-time conformance** + **membership edge trong snapshot**. Multi-type query, shared Action/Function và interface-typed ref là các increment riêng, chỉ mở khi có trigger cụ thể. Behavioral contract và Python inheritance không được đề xuất ở bất kỳ increment nào.

### 3.2 Use case và lý do quyết định

| ID | Use case | Nó cần gì | Cách làm hôm nay và chi phí | Kết luận cho P0 |
| --- | --- | --- | --- | --- |
| U1 | Hộp thư duyệt đa loại: `PurchaseOrder`, `ExpenseRequest`, `AccessRequest` cùng chờ duyệt; một danh sách có thứ tự, phân trang và count | Structural contract (`status`, `amount`), membership tường minh, multi-type query với grant từng type | Chạy N query riêng rồi merge ở consumer: count/cursor không so sánh được, policy lặp, thứ tự toàn cục không có; hoặc N Action gần giống nhau | **Chưa đủ để chọn ngay**; đây là trigger mạnh nhất khi có consumer thật |
| U2 | Báo cáo/tổng hợp theo thuộc tính chung (`status`, `amount`) trên nhiều type | Multi-type projection/filter/count; logical property mapping C12; consistency policy | N query + cộng count ở client; dễ đếm trùng/không nhất quán giữa các lần đọc; không có pushdown chung | **Chưa chọn**; cần C12 và C10 trước |
| U3 | Một Action/handler dùng chung cho nhiều type | Behavioral contract/dispatch; per-type permission/write; atomic write set mở rộng | Viết một Action cho mỗi type, giữ policy và write rõ ràng; hoặc helper Python ngoài engine (không qua governance) | **Không chọn**; duplicate declaration an toàn hơn trong P0 |
| U4 | Author tooling/test kit generic trên mọi type có một property | Structural typing ở mức author-time; không cần runtime polymorphism | Generic function/typevar Python; có thể kiểm bằng introspection tĩnh | **Không phải trigger**; không cần Interface runtime |
| U5 | AI/app discovery nhóm thực thể theo interface | Metadata interface + membership có phân quyền; phụ thuộc F02/F13/S12 | Chưa có introspection ngoài tiến trình; discovery thuộc S10/S12 | **Không thuộc P0**; trigger khi có consumer discovery thật |

Không use case nào trong U1–U5 đang có consumer, fixture hay owner decision trong profile P0. Vì vậy khuyến nghị defer là dựa trên use case chứ không phải né tránh kỹ thuật. Nếu U1 hoặc U2 được duyệt cùng consumer thật, phần được chọn nên giới hạn ở structural + read-only multi-type query như §4; U3 vẫn cần quyết định riêng.

### 3.3 Structural hay behavioral

**Đề xuất: chỉ structural nếu chọn.** Contract structural gồm tên member, kiểu đã khai và (khi C02 chốt) optional/required, unit; conformance kiểm ở Link trước snapshot. Nó không bao gồm handler, method, default behavior hay side effect.

Behavioral contract bị hoãn vì:

- handler thuộc `Action`/`Function` với một `DefinitionKey`; engine thực thi đúng một handler đã khai và kiểm `reads`/`writes`/`permission` theo definition đó ([developer contract §2.4](developer-contract.md#24-action-trường-nào-thuộc-nấc-nào));
- một shared behavioral contract cần dispatch trước handler, xác định concrete type, grant, write set và atomic session **trước** khi chạy — chưa có semantics này ở C01/C05/C07/C10;
- chưa có use case U3 được duyệt, và duplicate Action theo type hiện rẻ hơn, dễ audit hơn.

Nếu owner chọn behavioral sau này, nó phải là một contract riêng với dispatch rule và per-type authority, không được suy ra từ structural Interface.

### 3.4 Composition hay inheritance

**Đề xuất: composition tường minh, không dùng Python inheritance làm cơ chế contract.** ObjectType khai `implements = (Approveable@1.0.0, ...)` (tên field là đề xuất), và Link kiểm từng member. Các lý do:

- P1–P3: Python base không mang identity/version/properties/links, nên "inheritance" hiện tại không những không đủ mà còn tạo cảm giác sai rằng contract được thừa kế;
- identity/version thuộc từng definition (C03); một Interface là definition riêng, không phải base class ẩn;
- composition tránh MRO, trùng tên member, diamond và thứ tự resolution — những thứ không có ngữ nghĩa nghiệp vụ trong meta-model;
- export/ownership/policy vẫn theo identity của Interface và của từng ObjectType (T3), không theo import path;
- semantic diff C11 có thể phân loại thay đổi member/implementer rõ ràng, thay vì suy từ diff class Python.

Nếu owner muốn giữ cú pháp minh họa `class X(ObjectType, Interface)`, Load/Link phải gán nghĩa ontology cho base đó (không dựa MRO), và phải từ chối `Protocol`/mixin thường; đây là thay đổi loader lớn hơn và vẫn không được phép thừa kế handler/behavior. Khuyến nghị không chọn hướng này ở increment đầu.

### 3.5 Query đa type: hoãn, kèm điều kiện và trigger

**Đề xuất: hoãn multi-type query khỏi increment Interface đầu tiên.** Lý do:

- `query` hiện nhận một `from_`, một `grant`, một `target` và trả một `QueryPage` của một definition ([query contract](../../../src/codology/query.py#L259-L305)); mở rộng nó thành union là thay đổi public contract, không phải chi tiết cài đặt;
- policy hiện là definition-level; một interface-wide grant sẽ là authority mới, trái nguyên tắc "ref/declaration không cấp quyền" (T3);
- predicate dùng tên field vật lý; C12 chưa có mapping logic → physical độc lập, nên cùng member `amount` có thể là cột khác nhau giữa các type — chưa thể pushdown thống nhất;
- cursor hiện gắn một definition + grant + predicate + order; cursor trộn type cần scope mới và một thứ tự toàn cục có thật, nếu không sẽ tạo cảm giác nhất quán giả.

**Nếu owner chọn**, contract tối thiểu phải có:

1. **Authority từng type:** mỗi member type cần `ReadGrant` riêng; không có grant qua Interface; principal không có grant cho type nào thì type đó không đóng góp row/count/cursor. Nếu không có grant nào, trả cùng envelope deny như query thường, không trả page rỗng để che.
2. **Kết quả theo type trước:** increment đầu trả page/row theo từng type (grouped) với count riêng; chỉ interleave khi có thứ tự toàn cục xác định (ví dụ order key + definition identity + canonical key) và cursor mang đủ vị trí từng type. Không giả vờ có cursor toàn cục khi thứ tự không ổn định.
3. **Pushdown hoặc refusal:** predicate/order trên member phải pushdown được cho **mọi** member đã authorize; nếu một member không đủ capability, từ chối toàn query (`UnsupportedSecureQuery`) thay vì lặng lẽ bỏ type đó. Không postfilter unbounded.
4. **Cursor scope:** gồm interface identity/version, member set hiện hành, grant/scope từng type, predicate/order; đổi grant/member/version làm cursor cũ `InvalidCursor`. Không dùng cursor của interface version khác.
5. **Count:** chỉ trên tập đã authorize + capability-supported; không có count toàn cục bỏ qua policy; không suy tồn tại của type không đọc được từ count/page/cursor/error.
6. **Không dùng `UNION ALL` ngoài engine** hay merge ở client rồi gọi là interface query; đó là đường bypass policy.

Trigger xem lại: U1 hoặc U2 có consumer thật, C12 mapping đã chốt, C10 page/count contract đã rõ, và per-type grant được owner duyệt. Trước các điều kiện đó, "multi-type query" chỉ là đề xuất, không phải scope S9.

### 3.6 Resolve/invoke và per-type policy

- **Ref vẫn concrete.** `VersionedRef` mang `DefinitionKey` của object; không có `VersionedRef[Interface]`, không có interface-wide authority. `ctx.resolve`/invoke kiểm grant của đúng definition như hiện tại ([`_resolve_scoped`](../../../src/codology/engine.py#L690-L707)).
- **Shared Action chỉ sau khi mở write/read set.** Hôm nay `reads`/`writes` chỉ nhận `ObjectType` ([`linking.py:215–220`](../../../src/codology/linking.py#L215-L220)) và `_arguments` so `DefinitionKey` chính xác ([`engine.py:621–645`](../../../src/codology/engine.py#L621-L645)); `ObjectRef[Interface]` không thể resolve. Nếu chọn shared Action, deployment phải expand `reads`/`writes` thành tập concrete **trước** handler, mỗi type có permission riêng, write qua một session enlisted; không có wildcard write cho "mọi member".
- **Handler nhận object concrete.** Handler có thể rẽ nhánh theo `obj.definition.identity` nếu cần, nhưng không dùng `isinstance`/method của class declaration làm type check (P6, [object model §4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới)).
- **Quyền từng type:** query trả row của type nào thì resolve/invoke row đó vẫn kiểm grant của type đó; interface không nâng quyền, không "mượn" grant của member khác.

### 3.7 Quy tắc C09 đề xuất

| ID | Quy tắc | Trạng thái nếu owner chọn | Enforce dự kiến |
| --- | --- | --- | --- |
| C09-R1 | Interface là definition M1 có `identity`/`version`/owner/export; không phải Python ABC/Protocol | Đề xuất | Load/Link + snapshot |
| C09-R2 | Conformance là **tường minh** qua `implements`, không suy từ `hasattr`/duck typing/Python base | Đề xuất | Link trước snapshot |
| C09-R3 | Chỉ structural contract; không handler/method/default behavior trong Interface | Đề xuất | Declaration + Link |
| C09-R4 | Python inheritance/mixin không phải carrier contract và không phải bằng chứng | Đề xuất | Load/Link từ chối base lạ nếu chọn |
| C09-R5 | Ref/row/handle vẫn concrete; không có interface-typed ref hay grant | Đề xuất | Ref/engine |
| C09-R6 | Per-type grant và permission; interface không cấp quyền | Đề xuất | Query/invoke |
| C09-R7 | Multi-type query là increment riêng, chỉ pushdown/bounded và không postfilter | Đề xuất | Query/provider |
| C09-R8 | Interface version mô tả shape; member set được pin trong deployment/snapshot và diff phải báo thay đổi | Đề xuất | C11/S10 |
| C09-R9 | Thay đổi member/implementer phân loại PATCH/MINOR/MAJOR; breaking fail closed | Đề xuất | C11/Link |
| C09-R10 | Không PASS C09/runtime cho tới khi fixture §5 chạy trên profile đã chọn | Bắt buộc | S9/S10 |

## 4. Hợp đồng có điều kiện nếu owner chọn

<a id="conditional-contract"></a>

Toàn bộ §4 là **đặc tả đề xuất**, không phải API đang có. Tên class/field chỉ để thảo luận; owner chốt ở `T16-D*`.

### 4.1 Khai báo Interface và `implements`

```python
# ĐỀ XUẤT — không phải API hiện có
class Approveable(Interface):
    identity = "procurement.approveable"
    version = "1.0.0"
    status: str
    amount: int


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    status: str
    amount: int
    implements = (Approveable,)


class ExpenseRequest(ObjectType):
    identity = "finance.expense_request"
    version = "1.0.0"
    status: str
    amount: int
    implements = (Approveable,)
```

Quy tắc đề xuất:

- `Interface` có `identity`/`version` bắt buộc, thuộc đúng một `Module`; muốn dùng cross-module thì phải nằm trong `exports` như mọi definition C03.
- Member là property có kiểu đã khai; `links`, `keyType`, handler, default behavior **không** thuộc Interface ở increment đầu. Optional member chỉ mở sau khi C02 chốt required/nullable.
- `implements` là tham chiếu version-explicit tới Interface; Link kiểm target tồn tại, đúng kind `Interface`, export hợp lệ, và version khớp. Không dùng base class Python làm dữ liệu conformance.
- Một ObjectType có thể implement nhiều Interface nếu không trùng member với kiểu khác nhau; trùng tên khác kiểu là lỗi Link, không "last wins".
- Interface không phải `Link`/`ObjectRef` target trong increment đầu; nếu owner muốn link tới interface, đó là quyết định riêng (khuyến nghị không).
- Interface có thể không có implementer; nhưng một interface query không có member nào trong deployment hiện hành là lỗi cấu hình (xem §4.3), không phải page rỗng im lặng.

### 4.2 Conformance ở Link

| Kiểm tra | Kết quả mong đợi | Không được làm |
| --- | --- | --- |
| Interface tồn tại, đúng `Interface`, đúng version | Link xanh, edge `implements` xuất hiện trong snapshot | Suy interface từ tên class hay Python `issubclass` |
| Interface được export khi implementer khác module | Link xanh; owner interface nằm trong `exports` | Bỏ qua export vì "chỉ là interface" |
| Mọi required member có mặt | Link xanh khi tên và kiểu khớp chính xác | Chấp nhận thiếu member rồi fail ở runtime |
| Kiểu member khớp | Cùng kiểu đã khai (bao gồm unit/optionality khi C02 có) | Coi subclass/`Any`/`object` là tương đương |
| Member thừa trên ObjectType | Được phép; không trở thành member interface | Ép ObjectType chỉ có đúng member interface |
| Trùng tên member khác kiểu giữa nhiều interface | `InterfaceMismatch` với tên field và hai interface | Chọn một kiểu theo thứ tự MRO |
| Thiếu/sai target, version, export | `UnresolvedReference`/`WrongKind`/`NotExported` như C03 | Bỏ qua edge và coi như không implement |
| Implementer không khai `implements` dù có đủ field | **Không** phải member; không lỗi | Duck typing theo tên field |

Mã lỗi conformance (đề xuất): `InterfaceMismatch` kế thừa `LinkError`, mang `module`, `identity` của implementer, `field` dạng `implements.<interface identity>` hoặc `properties.<member>`, `interface` identity/version, và member liên quan. Không chứa row, tenant hay dữ liệu runtime.

Snapshot (nếu chọn) thêm entry kind `Interface` và edge membership kiểu `implements` với `target_identity`/`target_version`/`target_owner`/`target_kind`; manifest cần role/artifact kind mới cho Interface trước khi pin được — nếu không, `_role_of` từ chối và `pin_manifest` fail ([`manifest.py:444–453`](../../../src/codology/manifest.py#L444-L453)). Đây là chi phí C11 thực, không phải chi tiết tài liệu.

### 4.3 Query đa type (nếu chọn)

API đề xuất (tên tạm): `query_interface(*, provider, principal, interface: DefinitionKey, target: type[Interface], grants: Mapping[DefinitionKey, ReadGrant], order, predicate=None, cursor=None, limit=20, count_requested=False)`.

| Khía cạnh | Đề xuất |
| --- | --- |
| Authority | Mỗi member type cần grant riêng; truyền mapping grant theo `DefinitionKey`; không có grant interface |
| Target/member set | Member set lấy từ snapshot/deployment đã link, không từ Python registry; phải pin interface version và member set |
| Predicate/order | Chỉ member interface; map logical → physical theo C12; nếu thiếu mapping/pushdown cho một member đã authorize thì refuse toàn query |
| Unauthorized member | Bị loại khỏi row/count/cursor theo policy; không lộ tên type hay số row |
| Count | Tổng count trên member đã authorize + pushdown được; không có count unfiltered |
| Cursor | Bind interface key/version + member set + grants/scopes + predicate/order; thay đổi bất kỳ thành phần nào → `InvalidCursor` |
| Kết quả | Increment đầu: grouped theo type với order/count riêng; interleave chỉ khi có total order xác định |
| Empty member set | `UnsupportedSecureQuery` hoặc mã cấu hình tương đương; không trả page rỗng |
| Provider thiếu capability | Refuse toàn query; không bỏ member hoặc postfilter ở client |

Ca bác bỏ bắt buộc: predicate/order trên field không phải member; member type không grant; grant hết hạn giữa hai page; cursor từ member set/interface version khác; provider không pushdown; count vượt policy; member set rỗng; query interface chỉ có một member trùng type. Mỗi ca phải có observed result (mã lỗi, không row/count/cursor), không chỉ mô tả.

### 4.4 Resolve/invoke và shared Action (nếu chọn)

- Row từ interface query vẫn là `QueryRow` concrete; `row.as_ref()` cho `VersionedRef` concrete; `ctx.resolve` kiểm grant concrete.
- `ObjectRef[Interface]` **không** được hỗ trợ trong increment đầu. Nếu owner chọn sau, ref phải resolve concrete trước khi kiểm policy, và lỗi phải không tiết lộ member set.
- Shared Action (nếu chọn): `reads`/`writes` khai interface + deployment expand thành tập concrete đã pin; `bind_action` kiểm từng type, permission từng type, một session enlisted; nếu một type thiếu quyền/capability → từ chối trước handler, không ghi một phần.
- Handler nhận `ResolvedObject` concrete; nhánh theo `obj.definition.identity` là tường minh và audit được; `isinstance(obj, SomeClass)` không có nghĩa.
- Write qua interface không được là wildcard: chỉ member đã expand + permission + `writes` khai mới được ghi; split session/ambiguous commit vẫn fail closed như C12/T18.

### 4.5 Interface evolution

Bảng dưới đề xuất phân loại; chưa có tooling semantic diff cho Interface, nên đây là contract cho S10/C11.

| Thay đổi | Ví dụ | Link/consumer | SemVer đề xuất |
| --- | --- | --- | --- |
| Docs/description, host rename giữ identity | Đổi tên class `Approveable` | Không đổi contract | PATCH |
| Thêm optional member (sau khi C02 có optional) | `approved_at: str \| None` | Implementer cũ vẫn conform nếu optional; consumer request `1.0.0` không tự thấy field mới và phải nâng `1.1.0` (P0 không phục vụ đồng thời hai version) | MINOR |
| Thêm required member | `approver: str` | Mọi implementer fail Link tới khi cập nhật; consumer query thấy field mới | MAJOR |
| Xoá/đổi tên member | `status` → `state` | Implementer cũ fail Link; consumer cũ gãy | MAJOR |
| Đổi kiểu/unit/optionality member | `amount: int` → `Money`; required → optional | Conformance fail hoặc nghĩa dữ liệu đổi; consumer phải sửa | MAJOR |
| Thêm implementer | Thêm `AccessRequest` | Interface version không đổi (đề xuất); deployment/member set đổi; query result set/count đổi | MINOR deployment + migration note |
| Bỏ implementer | Bỏ `ExpenseRequest` | Interface version không đổi; consumer phụ thuộc type đó mất row; phải công bố | Breaking behavior + migration note |
| Đổi interface identity | `procurement.approveable` → `approval.approveable` | MAJOR theo C03; ref/grant/manifest cũ fail closed | MAJOR |
| Đổi version implementer | `PurchaseOrder@1.0.0` → `1.1.0` | Interface conformance kiểm lại; consumer thấy definition version mới | Theo C03/C11 của implementer |

Quy tắc evolution:

1. **Interface version mô tả shape, không mô tả tập implementer.** Member set là dữ liệu deployment/snapshot; semantic diff phải báo added/removed implementer như thay đổi quan sát được dù interface version không đổi (`T16-D5`).
2. **Không phục vụ đồng thời hai version của một identity trong một load set/provider** (C03 B2/B8). Consumer cũ query interface version cũ gặp version mới phải fail closed (`UnknownDefinition`/`UnsupportedSecureQuery`), không fallback "latest".
3. **Pending/artifact:** nếu interface hoặc implementer là dependency của manifest, thiếu artifact/role phải fail closed trước logic (C11), không chạy bản mới thay bản ghim.
4. **Không dùng Python `issubclass` để suy compat.** Compat dựa trên conformance đã link + version + snapshot, không dựa MRO.

### 4.6 Lỗi và không rò dữ liệu

- Link error của conformance nêu interface/member/field, không nêu row hay tenant; đây là lỗi build-time và được phép chi tiết.
- Query deny vì thiếu grant trả `ReadDenied`/`UnsupportedSecureQuery` với envelope hiện có; không trả row, count, cursor, tên type hay số member bị ẩn.
- Resolve/invoke ref concrete giữ `DENIED`/`StalePlan`; ref không phải member hoặc sai interface version bị từ chối trước handler, không liệt kê member set.
- Ref của type không khai `implements` dù có đủ field bị từ chối như ref sai type; không có duck typing.

## 5. Fixture C09 (chỉ có hiệu lực nếu owner chọn)

<a id="fixtures"></a>

Các fixture dưới là **đặc tả hành vi phải kiểm**, không phải test đã chạy trong S7. Chúng dùng cùng declaration/handler và wiring SQLite của ví dụ hiện có, rồi lặp trên backend đối chứng nếu C09 được chọn cho S9/S10.

### 5.1 Khai báo và thiết lập dùng chung

```python
class Approveable(Interface):            # đề xuất
    identity = "procurement.approveable"
    version = "1.0.0"
    status: str
    amount: int

class PurchaseOrder(ObjectType): ...      # conform, implements=(Approveable,)
class ExpenseRequest(ObjectType): ...     # conform, implements=(Approveable,)
class Budget(ObjectType): ...             # KHÔNG conform: thiếu status hoặc amount sai kiểu
class AuditEvent(ObjectType): ...         # có status/amount nhưng KHÔNG khai implements
```

- Module `procurement` export `PurchaseOrder`, `Approveable`; module `finance` export `ExpenseRequest`, `Budget`, `AuditEvent`.
- Seed cùng tenant `A`, scope `team1`: `PO-1` status `PENDING_APPROVAL`, amount `100`; `EX-1` status `PENDING_APPROVAL`, amount `50`; `BUD-1` có `status` nhưng `amount` là `MinorMoney` hoặc thiếu; `AE-1` có `status`/`amount` nhưng không khai `implements`.
- Grant: `alice` có grant cho `PurchaseOrder` và `ExpenseRequest`; `bob` chỉ có grant `PurchaseOrder`; `carol` không có grant nào. Mỗi grant có permission đọc riêng; invoke permission tách riêng.

### 5.2 F-C09-CONFORM — hai type phù hợp

| Bước | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| `link(load(procurement, finance))` với `PurchaseOrder.implements=(Approveable,)`, `ExpenseRequest.implements=(Approveable,)` | Link xanh; snapshot có entry `procurement.approveable@1.0.0` kind `Interface`; hai edge `implements` trỏ đúng concrete `DefinitionKey` | **Đề xuất S9**, chưa chạy |
| `Budget` không khai `implements` dù thiếu member | Không có edge; không lỗi vì không tham gia | **Đề xuất S9** |
| Member bổ sung trên ObjectType (`priority: str`) | Vẫn conform; `priority` không thuộc interface query | **Đề xuất S9** |
| Python base `class PurchaseOrder(ObjectType, Approveable)` | Trong hiện trạng, không được dùng làm ca conform; `properties` vẫn rỗng với member interface (P2/P4) | **Static hiện trạng** |

### 5.3 F-C09-INVALID — một type sai bị từ chối

| Ca | Thiết lập | Kết quả mong đợi | Trạng thái |
| --- | --- | --- | --- |
| I1 — thiếu member | `class Budget(ObjectType): implements=(Approveable,)` nhưng không có `status` | `InterfaceMismatch` ở Link, `field` nêu member `status`, module `finance`, identity `finance.budget`; không snapshot, không row | **Đề xuất S9** |
| I2 — sai kiểu | `Budget` có `amount: MinorMoney` trong khi interface khai `int` | `InterfaceMismatch` ở `properties.amount`; không coerce ngầm | **Đề xuất S9** |
| I3 — interface không export | `PurchaseOrder` implement interface ở module khác nhưng chưa export | `NotExported` ở Link, như C03 | **Đề xuất S9** |
| I4 — interface sai version | `implements=(Approveable@2.0.0,)` khi load chỉ có `1.0.0` | `UnknownDefinition`/`UnresolvedReference`; không fallback version | **Đề xuất S9** |
| I5 — duck typing | `AuditEvent` có `status`/`amount` nhưng không khai `implements` | Không phải member; interface query không trả row. Nếu owner mở interface-typed ref (`T16-D7`), ref `AuditEvent` bị `DENIED`; nếu chưa mở, `ObjectRef[Approveable]` bị từ chối ở Link (P5) | **Đề xuất S9** |
| I6 — Python mixin | `class AuditEvent(ObjectType, ApproveableMixin)` | Không conform; `properties` không chứa member mixin; nếu Interface là `Protocol` thì lỗi metaclass | **Static hiện trạng** |

Không được dùng I1–I4 làm bằng chứng "conformance đã có" trước khi Load/Link được mở; hiện tại chúng chỉ là hành vi mong đợi.

### 5.4 F-C09-QUERY-POLICY — per-type policy khi query

Giả định owner chọn multi-type query theo §4.3; đây là ca bắt buộc.

| Ca | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| `alice` query interface `1.0.0` | Trả `PO-1` và `EX-1`, không trả `BUD-1`/`AE-1`; count `2`; cursor next page ổn định theo order đã chốt | **Đề xuất S9** |
| `bob` chỉ có grant `PurchaseOrder` | Chỉ trả `PO-1`; count `1`; cursor/không error không xác nhận `EX-1` tồn tại | **Đề xuất S9** |
| `carol` không có grant nào | `ReadDenied`, không row/count/cursor, không nêu tên type | **Đề xuất S9** |
| Order theo `amount` desc | Expected order/set ghi rõ; nếu grouped theo type thì thứ tự trong từng type ổn định; không dùng thứ tự Python `dict` | **Đề xuất S9** |
| Predicate `status == "PENDING_APPROVAL"` | Pushdown cho cả hai type; nếu một type không pushdown được → `UnsupportedSecureQuery`, không bỏ type | **Đề xuất S9** |
| Cursor lấy dưới `alice`, dùng lại dưới `bob` | `InvalidCursor` vì grant scope khác; không trả page thay thế | **Đề xuất S9** |
| Member set đổi giữa hai page (thêm implementer/deploy) | Cursor cũ `InvalidCursor`; query mới pin member set mới | **Đề xuất S9** |
| Interface version khác | `UnknownDefinition`/`UnsupportedSecureQuery`; không fallback version | **Đề xuất S9** |

### 5.5 F-C09-RESOLVE/INVOKE — per-type policy khi resolve/invoke

Các ca ref interface-typed chỉ áp dụng nếu owner mở `T16-D7`; nếu không, `ObjectRef[Interface]` bị từ chối ở Link (P5).

| Ca | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| `alice` lấy ref `PO-1`/`EX-1` từ interface query rồi `ctx.resolve` | Resolve concrete theo từng `DefinitionKey`; đúng grant/tenant/scope; handler nhận `ResolvedObject` concrete | **Đề xuất S9** |
| `bob` lấy ref `EX-1` (không có grant) | `DENIED` trước handler; không row/object; state không đổi | **Đề xuất S9** |
| Ref `Budget` vào tham số `ObjectRef[Approveable]` | `DENIED`; không thử resolve theo key hay duck type | **Đề xuất S9** |
| Ref `AuditEvent` (đủ field, không implements) | `DENIED`; không phải member | **Đề xuất S9** |
| Shared Action `reads=(Approveable,)`, `writes=(Approveable,)` | Deployment expand member set đã pin; `bob` thiếu permission của `ExpenseRequest` → `DENIED` trước handler; write chỉ trên member được phép + enlisted; split session fail closed | **Đề xuất S9, chỉ nếu chọn U3** |
| Handler rẽ nhánh `obj.definition.identity` | Hợp lệ; `isinstance(obj, PurchaseOrder)` không dùng làm kiểm tra | **Đề xuất S9** |

### 5.6 F-C09-EVOLUTION — interface evolution

| Ca | Thiết lập | Kết quả mong đợi | Trạng thái |
| --- | --- | --- | --- |
| E1 — additive optional | `Approveable@1.0.0` → `1.1.0` thêm optional `approved_at`; implementer khai `1.1.0` | Link xanh; consumer request `1.0.0` gặp `UnknownDefinition` nếu load set chỉ có `1.1.0` (không fallback); consumer `1.1.0` thấy field theo C02 | **Đề xuất S10** |
| E2 — additive required | `1.1.0` → `2.0.0` thêm `approver: str` bắt buộc | Implementer cũ fail Link tới khi cập nhật; không query `2.0.0` với member `1.x` | **Đề xuất S10** |
| E3 — rename member | `status` → `state` ở `2.0.0` | Implementer cũ fail Link; consumer cũ query `1.0.0` không resolve `2.0.0`; không alias ngầm | **Đề xuất S10** |
| E4 — đổi kiểu/unit | `amount: int` → `Money` | Conformance fail; nếu implementer cập nhật thì consumer phải đọc kiểu mới; C08 codec phải hỗ trợ | **Đề xuất S10** |
| E5 — thêm implementer | `AccessRequest` implement `1.0.0` | Interface version không đổi; snapshot/deployment member set đổi; interface query expected set/count đổi; semantic diff báo added member | **Đề xuất S10** |
| E6 — bỏ implementer | Bỏ `ExpenseRequest` khỏi `implements` | Interface version không đổi; consumer phụ thuộc `ExpenseRequest` mất row; migration note + breaking behavior | **Đề xuất S10** |
| E7 — interface identity rename | `procurement.approveable` → `approval.approveable` | MAJOR theo C03; ref/grant/manifest cũ fail closed; không alias | **Đề xuất S10** |
| E8 — pending/artifact | Execution ghim `Approveable@1.0.0`, artifact thiếu | Fail closed trước handler; không chạy interface version mới thay bản ghim | **Đề xuất S10** |

### 5.7 Điều không được dùng làm bằng chứng

- `issubclass(PurchaseOrder, Approveable)` hoặc `isinstance`/`hasattr` của Python;
- `typing.Protocol` hay mixin thường, kể cả khi class tạo được;
- khai báo `implements` mà không có Link check;
- một `query` riêng từng type rồi merge ở client, gọi là interface query;
- page rỗng, `UnsupportedSecureQuery` hay link fail **không** được tính là "ca thành công";
- demo S6, fixture typed không backend, hoặc snapshot có entry nhưng chưa có conformance/query/ref thật.

## 6. Quyết định owner cần chốt

<a id="owner-decisions"></a>

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt hay dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T16-D1 | C09 first-class trong P0 hay deferred | **Deferred** cho P0; trigger U1/U2 có consumer thật + owner duyệt | Giữ roadmap S9–10 không có interface mặc định | Hoãn = non-goal hoặc xóa C09 khỏi mục tiêu |
| T16-D2 | Structural hay behavioral | **Structural only**; behavioral là decision riêng, không trong increment đầu | Cần Link conformance + snapshot edge; không dispatch | Python method/handler dùng chung đã có |
| T16-D3 | Composition hay inheritance | **Composition** qua `implements`; không Python base | Loader/Link thêm kind + edge; author viết `implements` | `class X(ObjectType, I)` là contract |
| T16-D4 | Multi-type query | **Hoãn**; nếu chọn, per-type grant + pushdown + cursor scope mới; grouped trước | API/query contract mới; S10 compat; C12 phụ thuộc | `query` hiện trả union hoặc count toàn cục |
| T16-D5 | Interface version có bao gồm member set | **Không**; version = shape; member set pin trong snapshot/deployment; diff báo membership | Consumer phải pin member set; thêm/bớt implementer là observable change | Thêm implementer là PATCH im lặng |
| T16-D6 | Interface-wide grant hay per-type grant | **Per-type grant**; không interface-wide authority | Query interface nhận mapping grant; deny từng type | Có grant interface là đọc mọi member |
| T16-D7 | Shared Action/`ObjectRef[Interface]` | **Không** trong increment đầu; shared Action nếu U3 được duyệt, với expand concrete + per-type permission | Cần C07/C12/C11 mở rộng; write set pin | Ref interface tự resolve hay tự cấp quyền |

## 7. Tự đối chiếu tiêu chí S7-T16

| Tiêu chí S7-T16 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Khuyến nghị owner dựa trên use case | §3.1–§3.2, §6 | Có; khuyến nghị defer + trigger |
| Structural/behavioral | §3.3, `T16-D2` | Đề xuất structural; behavioral hoãn |
| Composition/inheritance | §3.4, `T16-D3`, §2.3 | Đề xuất composition; Python inheritance bị loại |
| Query đa type hoặc chưa hỗ trợ kèm lý do/trigger | §3.5, `T16-D4` | Deferred + trigger và contract nếu chọn |
| Nếu chọn: fixture hai type phù hợp, một type sai | §5.1–§5.3 | Đặc tả có điều kiện |
| Per-type policy lúc query/resolve | §5.4–§5.5, §4.3–§4.4 | Đặc tả có điều kiện |
| Interface evolution | §4.5, §5.6 | Đặc tả có điều kiện |
| Không lấy Python inheritance làm bằng chứng | §2.3, §5.7 | Có bằng chứng source + quan sát |
| Giữ mục tiêu gốc, phân biệt hiện trạng/đề xuất/owner decision | §1, §2.1, §2.2, §3, §6 | Có |

## 8. Non-claims và liên kết

<a id="traceability"></a>

**Non-claims**

- Tài liệu này không chứng nhận C09 đã đạt, không chứng nhận interface/conformance/multi-type query đã có, và không thay review S6.
- Không có `Interface` primitive, declaration kind, snapshot edge, manifest role, grant shape hay query API nào được cài trong Sprint 7.
- Các fixture §5 chưa chạy; chúng chỉ có hiệu lực nếu owner chọn C09. Các quan sát P1–P7 là Static/introspection, không phải test mới.
- `T16-D1–D7` là đề xuất, không phải approval; không có ngưỡng số hay chọn công nghệ chưa duyệt nào được dùng để đánh fail task khác.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận sẵn sàng F/C](../../product-readiness.md#ma-tran-core-ontology) · [Ma trận core C09](../../product-readiness.md#ma-tran-core-ontology)
- [Meta-model §23](../05-ontology-meta-model.md#sec-23) · [Câu hỏi mở §68](../14-research-questions.md#sec-68) · [Bản gốc §23](../../research/init.md#L2013-L2032)
- [Product Scope Profile](product-scope-profile.md) · [Trust Model](trust-model.md#42-query-và-metadata) · [Object Model](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới) · [Property, Type and Metadata](property-metadata-model.md#trang-thai)
- [Definition Identity](definition-identity.md#host-rename) · [Object Reference](object-ref.md#proposed-semantics) · [Evolution & Cross-Domain](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) · [Consumer Contract](consumer-contract.md#2-query--objectreft--invoke)
- Source: [declarations/primitives.py](../../../src/codology/declarations/primitives.py) · [linking.py](../../../src/codology/linking.py) · [query.py](../../../src/codology/query.py) · [engine.py](../../../src/codology/engine.py) · [snapshot.py](../../../src/codology/snapshot.py) · [manifest.py](../../../src/codology/manifest.py) · [gate_support.py](../../../src/codology/gate_support.py)
- Test: [test_declarations.py](../../../tests/test_declarations.py#L61-L68) · [test_linking.py](../../../tests/test_linking.py#L260-L319) · Worker record: [S7-T16](../../../artifacts/sprint-7/s7-t16-worker.md)
