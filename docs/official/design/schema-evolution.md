# Schema Evolution — Version Axes, Semantic Diff and Migration Rehearsal (C11)

*Đề xuất cho S7-T19, **chưa được owner duyệt và chưa tạo bằng chứng runtime mới**. Tài liệu tách năm trục version của definition, ref, artifact, data và binding; mô tả semantic diff nhìn thấy gì và mù gì; phân loại thay đổi additive, host rename và các thay đổi phá consumer; và đặc tả bài diễn tập S10 chạy consumer cũ, dữ liệu/ref qua migration, rollback/restart với pending giữ đúng pinned revision và live authorization, cùng hành vi fail closed khi artifact thiếu. Mọi fixture ở đây là **đặc tả**, không phải kết quả đã chạy.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn bằng chứng và quyết định

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, kiểu dữ liệu hoặc mã nguồn hiện có | Đã chạy đúng trên dữ liệu hay tiến trình thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng sau migration, rollback, restart hay trên backend khác |
| **Chưa chứng minh** | Không thấy bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S10, kèm tiêu chí quan sát được | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T19-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu tự chọn công nghệ, registry hay ngưỡng thời gian |

Không có mục nào trong tài liệu này được **owner duyệt**. Toàn bộ mục §3–§5 ở trạng thái **Đề xuất**; các kết quả **Local** chỉ là bằng chứng hiện trạng được trích dẫn, không chứng minh C11 hay S10.

### 1.2 Sáu nguyên tắc bắt buộc

1. **Version thuộc về thứ đã publish, không thuộc host code.** `identity` ổn định; `version` là trường riêng; đổi tên class, file, module class, bảng hay cột không được tự đổi definition version ([definition identity §2](definition-identity.md#2-hiện-trạng-identity-và-version-hôm-nay)).
2. **Năm trục version không thay thế nhau.** Definition, ref, artifact, data và binding có nguồn sự thật, owner và vòng đời khác nhau; một trục khớp không chứng minh bốn trục còn lại khớp.
3. **Ba pha tĩnh xanh không phải giấy chứng nhận tương thích.** Load/Link/binding chỉ kiểm cấu trúc và export; chúng không đọc thân handler, không biết dữ liệu hiện có và không thấy consumer ngoài graph ([evolution §2.1](evolution-and-cross-domain.md#21-phần-contract-quan-sát-được-và-phần-mù)).
4. **Pinned revision thắng default revision.** Execution đang `AWAITING_APPROVAL` resume bằng đúng manifest đã ghim; không có đường "lấy latest" ngầm định ở bất kỳ cửa resume nào.
5. **Artifact thiếu/sai phải fail closed.** Không thay bằng version mới nhất, không chạy byte khác byte đã duyệt; từ chối trước handler và trước write.
6. **Diff chỉ được tuyên bố trong phạm vi nó nhìn thấy.** Thân handler, dữ liệu hiện có, mapping vật lý, provider và consumer ngoài graph là **chưa quan sát được**; phải ghi riêng, không suy ra "tương thích".

### 1.3 Phạm vi C11 và phần giao task khác

**Trong phạm vi:** bảng năm trục version; quy tắc bất biến và nơi pin; semantic diff và giới hạn; phân loại additive/rename/breaking cho property, type, nullability, unit, Link cardinality/visibility, key, export và identity; hướng migrate/rollback; bài diễn tập S10 với consumer cũ, dữ liệu/ref, pending, live auth và artifact thiếu; giới hạn của diff với hành vi/downstream không khai báo.

| Concern | Chủ sở hữu | Ràng buộc từ C11 |
| --- | --- | --- |
| Logical ID/version, duplicate, export, rename | C03 / [definition identity](definition-identity.md) | C11 phân loại PATCH/MINOR/MAJOR cho thay đổi identity/export; không tự đổi grammar |
| Canonical key, uniqueness, instance revision | C04 / [instance identity](instance-identity.md) | Đổi giá trị key/scope là migration dữ liệu và ref, không phải rename host |
| Property/type/metadata, required/nullable, unit | C02/C08 / [property model](property-metadata-model.md), [value model](value-model.md) | C11 chỉ phân loại; enforcement và codec thuộc hai tài liệu đó |
| Link cardinality/visibility/traversal | C05/C06 / [link relationship](link-relationship.md), [link visibility](link-visibility-traversal.md) | Đổi cardinality/visibility là thay đổi contract; traversal cần capability + grant đích |
| Ref in-process/wire, stale, live auth | C07 / [object ref](object-ref.md) | Ref cũ không tự trỏ sang definition version mới; wire version là lựa chọn riêng |
| Query page/cursor/count | C10 / [ObjectSet](objectset-query.md) | Cursor/expected set phát hành dưới grant cũ phải vô hiệu khi policy đổi |
| Mapping vật lý, codec, capability | C12 / [logical-to-physical mapping](logical-physical-mapping.md) | Đổi mapping là deployment/migration, không phải definition version; manifest không pin mapping |
| Package, error schema, build/channel | T4 / [quality policy](quality-compatibility-policy.md#6-phiên-bản-contract-data-và-artifact) | C11 dùng lại sáu lớp của T4; package/error schema không nằm trong bảng năm trục |

### 1.4 Non-claims

- Không sửa `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime; không thêm migration tool, registry, publish pipeline, semantic-diff tool hay deprecation window trong Sprint 7.
- Không fixture nào ở §4–§5 được chạy. Cột **Local** trích test/source đã có; **Đề xuất S10** là tiêu chí phải chứng minh sau.
- Không tuyên bố đã migrate dữ liệu, đã rollback, đã chạy consumer cũ qua version mới, đã publish/cài artifact ngoài checkout, đã có multi-version hay đã chứng minh tương thích public/wire.
- Không đánh PASS cho C11, F01/F03/F10, runtime, production hay release; owner decisions `T19-D1`–`T19-D8` là đề xuất.

## 2. Hiện trạng: năm trục version hôm nay

<a id="current-runtime"></a>

### 2.1 Những gì đã có bằng chứng

| Trục | Cơ chế hiện có | Bằng chứng | Điều chưa có |
| --- | --- | --- | --- |
| Definition | `Declaration.identity`/`version` frozen; `DefinitionKey(identity, version)`; lookup không `latest` | **Static:** `_require_text`/`DefinitionKey` ([primitives.py](../../../src/codology/declarations/primitives.py), [snapshot.py:145-169](../../../src/codology/snapshot.py#L145-L169)); **Local:** host rename giữ lookup (`tests/test_snapshot.py`) | Grammar/SemVer validation, publish registry, alias/tombstone, hai version đồng thời |
| Ref | `VersionedRef` mang `definition` (identity + version), canonical key, instance revision | **Static/Local:** [object-ref §2.2](object-ref.md#22-versionedref-handle-runtime-do-row-phát-hành); ref không cấp quyền | Wire codec/schema version, migrate ref cũ sang definition version mới |
| Artifact | `pin_manifest` ghi identity/version/kind/SHA-256 module cho root, children, effects, ontology; `manifest_digest` định danh pin | **Local:** [test_manifest.py:261-352](../../../tests/test_manifest.py#L261-L352), digest bytes/line endings [test_manifest.py:529-555](../../../tests/test_manifest.py#L529-L555) | Build wheel/sdist, registry, signing, retention, pin provider/mapping/dependency |
| Data | Bảng SQLite của example/adapter; instance revision tăng `+1`; DDL/seed cục bộ | **Local:** `ResourceBinding`/`apply` ([adapter.py:176-341](../../../src/codology/adapter.py#L176-L341)), DDL example | Schema version, migration/backfill/verify/rollback, data audit |
| Binding | `ResourceBinding` map identity/version/table/column/key/revision/tenant/scope/currency/links; `Deployment`/`Enlistment`/`Capability` | **Local:** wiring example, [binding tests](../../../tests/test_binding.py), [logical-physical mapping §2](logical-physical-mapping.md#current-runtime) | Revision của chính mapping, preflight version binding, field map, FK/RI, conformance record |

### 2.2 Artifact pin hôm nay pin đúng cái gì

`pin_manifest` đi theo closure `calls`/`reads`/`writes` đã khai từ root Action và ghi một `ArtifactRevision` cho từng revision có identity bền ([manifest.py:293-318](../../../src/codology/manifest.py#L293-L318)). Digest là SHA-256 trên **bytes source module** đã chuẩn hóa line ending, và handler của Action/Function phải nằm trong chính module đó ([manifest.py:473-515](../../../src/codology/manifest.py#L473-L515)). Các thuộc tính quan trọng:

- `resolve_manifest` chọn đúng revision set, kiểm kind, closure, digest, và fail closed trước khi logic chạy ([manifest.py:319-404](../../../src/codology/manifest.py#L319-L404)).
- Manifest được mã hóa canonical JSON, chỉ chấp nhận format `codology.manifest/1` và từ chối field lạ/thiếu ([manifest.py:238-286](../../../src/codology/manifest.py#L238-L286)).
- Pending execution lưu nguyên manifest và material intent; resume decode lại, kiểm `manifest_digest`, rồi resolve với revision sets hiện có ([waiting.py:267-347](../../../src/codology/waiting.py#L267-L347), [resume.py:563-631](../../../src/codology/resume.py#L563-L631)).
- Artifact pin **không** bao gồm `ResourceBinding`, DDL, dữ liệu, driver, dependency Python, grant hay cấu hình host. Đây là giới hạn trung tâm của mọi kết luận "đã pin".

### 2.3 Bằng chứng Local cho các mảnh của bài diễn tập

| Hành vi | Kết quả đã quan sát | Nguồn |
| --- | --- | --- |
| Pin revision chính xác và bỏ default | Resolve chọn set khớp pinned root, không lấy bản mới hơn | [test_manifest.py:313-341](../../../tests/test_manifest.py#L313-L341) |
| Manifest persist đọc lại trên revision set nạp mới | `decode_manifest(persisted)` resolve được sau khi nạp lại graph | [test_manifest.py:331-341](../../../tests/test_manifest.py#L331-L341) |
| Thiếu root/child artifact | `MissingArtifact` trước handler | [test_manifest.py:354-372](../../../tests/test_manifest.py#L354-L372) |
| Artifact đổi bytes / closure đổi | `DigestMismatch`/`ClosureMismatch` | [test_manifest.py:343-353](../../../tests/test_manifest.py#L343-L353), [test_manifest.py:374-392](../../../tests/test_manifest.py#L374-L392) |
| Source artifact bị xóa | `MissingArtifact` | [test_manifest.py:420-433](../../../tests/test_manifest.py#L420-L433) |
| Pending sống qua restart + default revision mới | Replay giữ nguyên `execution_id` và `pinned_manifest`; resume commit theo pinned | [test_conditional_approval_example.py:142-164](../../../tests/test_conditional_approval_example.py#L142-L164) |
| Resume kiểm live requester/approver | Mất quyền → `DENIED`, ledger vẫn `AWAITING_APPROVAL`, không write; cấp lại thì commit | [test_resume.py:62-91](../../../tests/test_resume.py#L62-L91) |
| Pending không giữ transaction/session | Không business write, không outbox, chỉ ledger `AWAITING_APPROVAL` | [test_waiting.py:381-405](../../../tests/test_waiting.py#L381-L405) |

Các mảnh **chưa** có: build/install artifact ngoài checkout, chạy consumer cũ qua version mới, migrate schema/dữ liệu, rollback default với pending của version mới, audit data vi phạm invariant, và mã lỗi riêng cho artifact thiếu.

## 3. Năm trục version

<a id="version-axes"></a>

### 3.1 Bảng định nghĩa, tham chiếu, artifact, dữ liệu và binding

| Trục | Nguồn sự thật | Ai sở hữu / cấp | Đổi khi nào | Ai quan sát | Bất biến sau publish? | Được pin bởi | Khôi phục / migrate | Trạng thái |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **Definition** | `Declaration.identity` + `version` | Author, qua owner module | Contract công khai đổi (kể cả chỉ đổi semantics) | Registry, `DefinitionKey`, ref, manifest, SDK/tool sinh từ identity | **Có (hợp đồng)** — publish xong không sửa tại chỗ; registry cưỡng chế chưa có | Pinned root/children/effects/ontology trong manifest | Publish version mới; rename identity = MAJOR + migration note | Static + Local |
| **Ref** | `VersionedRef.definition` + canonical key + instance revision | Query phát hành dưới grant | Chỉ khi query lại hoặc instance revision đổi; không đổi do default revision | Caller, handler `ctx.resolve`, audit payload | Không phải artifact; là handle | Không pin; ledger canonical input giữ giá trị đã gửi | Query lại dưới definition version mới; không tự retarget | Static + Local; wire là **Đề xuất** |
| **Artifact** | SHA-256 bytes source module (line ending chuẩn hóa); envelope `codology.manifest/1` | Build/publish (chưa có pipeline) | Byte source hoặc tập revision closure đổi | `resolve_manifest`, resume, audit | **Có** theo digest; không có registry cưỡng chế | `PinnedManifest`, `manifest_digest`, stored `pinned_manifest` | Giữ artifact cũ tới hết retention; thiếu = fail closed; không fallback | Local cho pin/resolve; build/publish **Chưa chứng minh** |
| **Data** | DDL vật lý + row/value + instance revision + thứ tự seed/migration | Host/DB owner | Schema, codec, backfill, sửa dữ liệu, migration | Adapter, handler qua typed read, consumer qua query | **Không** — dữ liệu sống thay đổi | Không được pin trong manifest; chỉ material intent pin object version/value | Expand → backfill → verify → contract; rollback có điểm quay lại | Local cho schema example; migration **Chưa chứng minh** |
| **Binding** | `ResourceBinding` (table, columns, key/revision/tenant/scope, currency, links) + `Deployment`/`Enlistment`/`Capability` | Host/adapter config | Đổi vị trí/ánh xạ/codec/capability hoặc provider | Mọi read/write, preflight, conformance | Không có version riêng cho nội dung mapping | **Không** — manifest chỉ pin source definition | Coi là deployment migration; phải chạy lại conformance; không đổi identity/ref | Local cho wiring; version/preflight **Đề xuất** |

### 3.2 Quan hệ với sáu lớp của T4

| Lớp T4 | Trục C11 tương ứng | Ghi chú |
| --- | --- | --- |
| Package | Ngoài bảng C11 | Version wheel/sdist; publish bất biến; S10 build/install |
| Definition/contract | Definition | Bảng SemVer PATCH/MINOR/MAJOR của C11 |
| Ref | Ref | Gồm definition version + instance revision; wire schema là lựa chọn `T12-D2` |
| Artifact | Artifact | Manifest digest hiện tại; registry/signing/retention chưa có |
| Data/physical schema | Data + Binding | Hai trục tách vì DDL/dữ liệu và mapping có owner/rollback khác nhau |
| Error/result schema | Ngoài bảng C11 | Envelope đổi mã là MAJOR; schema versioned thuộc T3/T4 |

Module version không phải trục compat: nó là version của nhóm sở hữu và không tự lan sang definition/export ([definition identity §3.2](definition-identity.md#32-version-bốn-nghĩa-phải-tách)). `ResourceBinding.version` cũng chỉ là definition version mà mapping phục vụ; nó **không** phải revision của nội dung mapping, DDL hay dữ liệu.

### 3.3 Quy tắc nền

| ID | Quy tắc | Trạng thái |
| --- | --- | --- |
| C11-V1 | Mỗi artifact có đúng một trục; không dùng definition version thay cho digest hay schema version | Hợp đồng |
| C11-V2 | Definition/artifact đã publish là bất biến; sửa nghĩa phải publish bản mới | Static cho declaration; artifact registry **Đề xuất** |
| C11-V3 | Lookup/resume luôn version-explicit; không `latest`, không fallback khi pinned thiếu | Local |
| C11-V4 | Ref không mang tenant/scope/bảng/cột và không cấp quyền; đổi definition version không tự đổi ref cũ | Static + Local |
| C11-V5 | Manifest chỉ pin source definition + closure; data/binding/provider/dependency phải có bằng chứng riêng | Static |
| C11-V6 | Binding thay đổi là deployment migration; phải chứng minh mapping đầy đủ và chạy lại conformance | **Đề xuất** |
| C11-V7 | Data migration là hoạt động tường minh, có version/điểm rollback và audit; không ép kiểu/đổi đơn vị ngầm | **Đề xuất** |
| C11-V8 | Pending giữ pinned manifest; rollback chỉ đổi default, không hồi tố execution đã tạo | Local cho pinned replay; rollback **Đề xuất** |

## 4. Semantic diff và phân loại tương thích

<a id="semantic-diff"></a>

### 4.1 Diff nhìn thấy gì hôm nay

`snapshot()` là IR tĩnh bất biến nhưng **hẹp hơn** contract đầy đủ. Nó công bố identity/version/owner/kind, dependency edges, biểu thức approval đã chuẩn hóa, `permission` và `commitRequirement` ([snapshot.py:117-176](../../../src/codology/snapshot.py#L117-L176)). Nó không công bố:

- annotation property, required/nullable/default, unit, sensitivity, derivation;
- `Link` cardinality/visibility/inverse và export set;
- thân handler, `handler_digest`, import/dependency ngoài khai báo;
- mapping, codec, capability, policy field-level và dữ liệu hiện có.

Vì vậy **semantic diff hiện tại mới là đề xuất**: cần một projection/introspection mở rộng (nối `registry/introspect.py` ở [evolution §4.6](evolution-and-cross-domain.md#46-ánh-xạ-vào-declarations-và-registry), lớp version theo [T4 §6](quality-compatibility-policy.md#6-phiên-bản-contract-data-và-artifact)) trước khi S10 có thể so type/nullability/unit/cardinality/visibility/export. Diff đề xuất phải xuất ba tầng tách biệt, theo [evolution §2.4](evolution-and-cross-domain.md#24-semantic-diff-mẫu):

| Tầng | Nội dung | Được phép tuyên bố |
| --- | --- | --- |
| **Detected graph** | Chỉ cạnh đã khai: `calls`, `reads`/`writes`, permission reference, export, artifact sinh từ identity | "Đã kiểm trong graph đã khai" |
| **Unobservable** | SDK/CLI đã cài, dashboard, SOP, consumer ngoài registry, cache/ref/cursor đang giữ, tải duyệt | "Chưa quan sát được; cần inventory/changelog/migration note" |
| **Security flags** | `permission`, `approval`, `self_approval`, `commitRequirement`, đơn vị tiền tệ, visibility/cardinality/key | Luôn gắn cờ, kể cả diff một dòng |

Diff còn phải chạy **data audit độc lập** cho invariant mới (NULL trên required, value ngoài Literal, duplicate key trong scope, target Link thiếu, value sai unit/scale); IR diff không thấy row.

### 4.2 Quy tắc phân loại

Áp dụng cho thay đổi chưa có trong bảng:

- **MAJOR** khi một lời gọi/đọc/ghi hợp lệ hôm nay có thể nhận kết quả, mã envelope, quyết định quyền, shape dữ liệu hoặc lỗi khác đi; hoặc khi một giá trị/row từng được chấp nhận nay bị từ chối; hoặc tên/schema consumer-facing gãy.
- **MINOR** khi chỉ cộng bề mặt hoặc nới điều kiện mà **mọi lời gọi cũ vẫn giữ nguyên kết quả**, consumer đúng contract không phải sửa nhánh, và dữ liệu cũ vẫn hợp lệ.
- **PATCH** khi public contract không đổi nhưng byte artifact đổi (thân handler, refactor nội bộ, rename host). Vẫn **bắt buộc** publish version mới kèm digest mới để audit phân biệt byte đã chạy.
- **Blast radius không đổi phân loại.** Ít hay nhiều consumer chạm đều giữ nguyên lớp; độ lớn chỉ quyết định rollout/deprecation.
- **Không có "MAJOR do lo xa" hay "MINOR vì static xanh".** Lớp do tác động quan sát được quyết định, không do việc Load/Link/binding có rớt hay không.

Dạng render đề xuất cho một thay đổi phá contract (chưa có tool; đây là định dạng đầu ra mong đợi, không phải kết quả chạy):

```text
Definition: procurement.purchase_order
Version: 1.0.0 -> 2.0.0 (MAJOR)
~ ObjectType
  ~ property approved_amount: Money(USD) -> Money(VND)
      unit comparison: changed            (security)
      data audit: required before publish (scale/currency mismatch)
  ~ property reason: str -> str | None
      nullability: required -> optional   (read shape may omit value)
  ~ link budget: one -> many
      cardinality: single -> collection   (consumer read shape breaks)
Detected dependents:
  - Action procurement.approve_purchase_order@1.1.0 (approval reads approved_amount)
  - generated SDK/query schema derived from identity
Unobservable:
  - installed CLI/SDK versions, dashboards, ETL, human SOP, refs held outside process
Security-related changes: 1
Potential breaking changes: 3
```

### 4.3 Ma trận thay đổi, compat và migrate

<a id="compat-matrix"></a>

Mỗi dòng là một **fixture compat độc lập**: dựng A1, dựng A2 với đúng thay đổi, chạy semantic diff (khi có tool), assert lớp PATCH/MINOR/MAJOR, rồi chạy consumer/data cũ theo cột cuối. "Pha tĩnh xanh" chỉ ghi Load/Link/binding hiện tại có bắt được thay đổi hay không — không phải kết luận tương thích.

| ID | Thay đổi | Ví dụ | Pha tĩnh | Consumer quan sát | Lớp | Migrate / điều kiện |
| --- | --- | --- | --- | --- | --- | --- |
| `F-C11-A1` | Thêm definition nội bộ, không export | `PurchaseOrderDraft` chỉ dùng trong module | Xanh | Không đổi | **PATCH** | Không migrate; không export |
| `F-C11-A2` | Thêm definition export (ObjectType/Function/Action) | `security_audit.active_privileged_sessions` | Xanh | Bề mặt mới, bề mặt cũ giữ nguyên | **MINOR** | Publish bản mới; consumer cũ không cần đổi |
| `F-C11-A3` | Thêm property optional/nullable có default | `note: str \| None = None` | Xanh (chưa validate metadata) | Row mới có thể có/không có key; write cũ vẫn hợp lệ nếu optional | **MINOR** | Backfill nếu reader giả định key luôn có; field policy/decoder phải chấp nhận NULL |
| `F-C11-A4` | Thêm property/param **bắt buộc** không default | `cost_center: str` | Xanh nếu chỉ khai báo | Write/read cũ thiếu giá trị → lỗi/không hợp lệ | **MAJOR** | Backfill + publish MAJOR + compat fixture; không tự coi default của Python là default contract |
| `F-C11-A5` | Thêm param optional có default | `reason: str = ""` | Xanh | **Hiện tại** engine so exact set tên param, lời gọi cũ thiếu param → `InvokeDenied` | **Đề xuất MINOR**, **hiện trạng là MAJOR-in-practice** | Chỉ MINOR sau khi engine chấp nhận param thiếu có default; nếu không phải publish MAJOR |
| `F-C11-HOST-RENAME` | Đổi tên class/file/module class; giữ identity/version | `ApprovePurchaseOrder` → `ApprovePO` | Xanh | Lookup/ref/dependency/export giữ nguyên **nếu** mọi forward reference và `exports` được cập nhật | **PATCH** (ontology) | Không migrate dữ liệu; SDK/tool phải sinh tên từ identity; nếu tên consumer-facing đổi thì **SDK MAJOR** |
| `F-C11-HOST-MAPPING` | Đổi tên bảng/cột/`key_column`/`version_column` | `purchase_orders` → `po`; `id` → `po_key` | Xanh (declaration không đổi) | Ref mang key logic không đổi; dữ liệu đọc/ghi qua mapping mới | **Không đổi definition SemVer**; là **deployment migration** | DDL/mapping migration + kiểm state độc lập + rollback point; manifest không pin mapping |
| `F-C11-TYPE` | Đổi kiểu property/param | `int` → `str`; `str` → `str \| int`; `Money` → `int` | Xanh (annotation thô, chưa validate runtime) | Value/row cũ có thể sai kiểu, predicate/so sánh đổi nghĩa | **MAJOR** | Data audit + convert có kiểm soát; codec hai đầu; không ép kiểu ngầm |
| `F-C11-NULL` | Đổi required ↔ optional/nullable | `reason: str` → `reason: str \| None`; ngược lại | Xanh | Reader có thể gặp thiếu/NULL; hoặc write cũ bị từ chối | **MAJOR** cả hai chiều | Backfill trước khi siết; reader phải xử lý thiếu; owner chốt semantics `T9-D2` |
| `F-C11-UNIT` | Đổi unit/currency/comparisonUnit/precision | USD → VND; `comparisonUnit` `min` → `h`; scale đổi | Xanh nếu literal hợp lệ | Cùng con số, nghĩa khác; ngưỡng/approval/permission có thể đổi nhánh | **MAJOR** + security flag | Quote/conversion tường minh có `quote_version`; data conversion có audit; không FX ngầm |
| `F-C11-CARD` | Đổi cardinality/min/max/required của Link | `one` → `many`; `many` → `one`; thêm required | Xanh (Link chỉ là spec) | Shape đọc đổi (single vs list), write/target thiếu bị từ chối | **MAJOR** | Data audit target thiếu/duplicate; backfill/inverse; `T14-D1`/`T14-D2` |
| `F-C11-VISIBILITY` | Đổi `navigable` → `internal` | Cạnh bị đóng | Xanh | Traversal từng hợp lệ nay bị từ chối | **MAJOR** | Deprecation window; consumer chuyển sang query/resolve được cấp quyền |
| `F-C11-VISIBILITY-OPEN` | Đổi `internal` → `navigable` | Cạnh mở cho traversal | Xanh | Không đổi lời gọi cũ; bề mặt mới nếu có grant đích + capability/conformance | **MINOR** chỉ khi grant đích là riêng; nếu tự cấp cho reader nguồn thì **MAJOR** + security flag | Adapter conformance + policy đích trước khi mở; `T15-D1`/`T15-D2` |
| `F-C11-EXPORT` | Bỏ/thêm export của một definition | Bỏ Action khỏi `Module.exports`; export thêm một Function | Bỏ export: Link fail nếu còn tham chiếu, ngược lại xanh; thêm export: xanh | Consumer ngoài graph gãy (bỏ) hoặc có bề mặt mới (thêm) | Bỏ = **MAJOR**; thêm = **MINOR** | Inventory consumer + migration note; alias/redirect **chưa có** (`T10-D4`) |
| `F-C11-IDENTITY` | Đổi/tái dùng logical identity | `x.y` → `x.z`; dùng lại `x.y` cho nghĩa khác | Link fail ở tham chiếu cũ nếu còn; ngược lại xanh | Lookup/ref/SDK/tool cũ gãy hoặc trỏ sai nghĩa | **MAJOR** | Publish identity mới + migration note; cấm tái dùng identity; `T10-D4` |
| `F-C11-KEY` | Đổi grammar/giá trị key hoặc scope duy nhất | `PO-1` → `po-0001`; `(identity, tenant, key)` → thêm scope | Xanh (keyType descriptive) | Ref cũ không resolve; row cũ có thể trùng key trong scope mới | **MAJOR** | Migration key + ref + audit; không tái dùng key; `T11-D7`/`T11-D8` |
| `F-C11-APPROVAL` | Đổi toán tử/ngưỡng/permission/commitRequirement | `>` → `>=`; thu hẹp permission | Xanh | Nhánh kết quả/quyền khác tại điểm biên | **MAJOR** + security flag | Reapproval cho pending nếu material đổi; không tự nâng pending |
| `F-C11-HANDLER` | Đổi thân handler, contract y nguyên | Sửa `ctx.require`, cách tính reserved | Xanh; binding không đọc thân | Có thể đổi semantics mà không đổi chữ ký | **PATCH** + digest mới | Publish bản mới; compat test/migration note cho execution ghim digest cũ |

**Đọc bảng:** additive chỉ giữ contract khi nó không đổi kết quả của lời gọi cũ (`A1`–`A3`); thêm bắt buộc (`A4`) hoặc param optional chưa được engine chấp nhận (`A5`) đã là MAJOR trong thực tế. Host rename giữ contract ở mức ontology khi identity/version và tên consumer-facing ổn định (`HOST-RENAME`); đổi bảng/cột là migration deployment, không phải version definition (`HOST-MAPPING`). Mọi thay đổi type/nullability/unit, cardinality/visibility, key/export hoặc identity đều **có thể phá** và mặc định MAJOR; chỉ `VISIBILITY-OPEN` có điều kiện MINOR khi quyền đích là riêng và adapter đã conformance.

### 4.4 Đường migrate và rollback

| Tình huống | Đường đề xuất | Điều kiện / giới hạn hiện tại |
| --- | --- | --- |
| Additive MINOR | Publish version mới; default chuyển sang bản mới; consumer cũ đọc bề mặt cũ | Chỉ đúng nếu mọi lời gọi cũ giữ kết quả; param optional hiện chưa được engine chấp nhận thiếu (`F-C11-A5`) |
| Breaking MAJOR | Publish MAJOR; deprecation window; consumer cập nhật; dữ liệu migrate có kiểm | Chưa có registry/deprecation window; một load set/provider chỉ phục vụ một version mỗi identity (`T10-D3`), nên expand–contract chưa chạy được |
| Host rename | Giữ identity/version; cập nhật `exports` và forward reference; tên consumer sinh từ identity | Không cần đổi dữ liệu/ref; nếu SDK dùng host name thì SDK MAJOR |
| Mapping rename | DDL/migration + `ResourceBinding` mới; ref/dữ liệu vẫn dùng key logic | Phải chứng minh mapping đầy đủ, kiểm state độc lập; version binding preflight là gap `T18-D5` |
| Data migration | Audit → expand → backfill → verify → contract; giữ rollback point và audit | Chưa có tool/format; không được sửa published definition; data version chưa được đặt tên |
| Ref migration | Query lại dưới definition version mới; ref cũ chỉ dùng với grant/version cũ | Không auto-retarget; `allow_version_change` chỉ cho instance revision, không đổi `DefinitionKey` |
| Pending xuyên rollout | Giữ pinned manifest/digest; resume recompute + live auth; material đổi → reapproval | **Local** cho pinned replay/live auth; migration dữ liệu khi pending là **Đề xuất** |
| Rollback | Chỉ đổi default về version cũ; execution đã tạo vẫn chạy pinned; `COMMITTED` không hồi tố | **Local** cho pinned replay; rollback default + pending version mới là **Đề xuất** |
| Artifact thiếu | Fail closed; không fallback; cần can thiệp/retention | **Local** cho `MissingArtifact`/`DigestMismatch`; nhánh resume `DENIED` là **Static**; mã lỗi vận hành riêng là **Đề xuất** |

## 5. Bài diễn tập S10

<a id="s10-rehearsal"></a>

### 5.1 Mục tiêu và môi trường

Bài diễn tập phải chạy **cùng một declaration/handler** trên artifact đã build, với consumer cũ, dữ liệu cũ, một pending execution và authority live. Mọi kết quả đọc bằng kết nối độc lập, không qua object engine trả về. Điều kiện ghi:

- Ghi rõ artifact identity/version/digest, revision set nạp, revision mặc định, principal/grant, DB/schema, seed và thời điểm.
- Không dùng `latest`; mọi resolve/resume chỉ định version hoặc pinned manifest.
- Artifact A1 và A2 là hai bản bất biến; A2 không sửa A1.
- Không ghép transaction giữa hai backend; không dùng 2PC.

### 5.2 Các bước bắt buộc

| ID | Hành động | Kết quả mong đợi | Trạng thái hiện tại |
| --- | --- | --- | --- |
| S1 | Build A1/A2 từ revision đã ghim, ghi metadata version + danh sách file | Artifact bất biến, digest khớp | **Chưa chứng minh**; build/install thuộc T4/S10 |
| S2 | Cài A1 ngoài checkout, chạy consumer cũ | Import/version đúng, consumer đọc envelope cũ | **Chưa chứng minh** |
| S3 | Seed schema + dữ liệu cũ (tenant/scope, row version) | Snapshot trước được ghi lại | **Local** cho DDL example |
| S4 | Consumer cũ `query → ref → invoke` dưới A1 | Thành công; envelope đúng contract | **Local** analog ([test_purchase_order_cli.py](../../../tests/test_purchase_order_cli.py)) |
| S5 | Tạo pending dưới A1, lưu manifest + digest + material intent | `AWAITING_APPROVAL`, không business write/outbox | **Local** ([test_waiting.py:381-405](../../../tests/test_waiting.py#L381-L405)) |
| S6 | Restart process; nạp A1+A2; đặt default A2 | Pending vẫn tồn tại; không chạy A2 cho record cũ | **Local** analog ([test_conditional_approval_example.py:142-164](../../../tests/test_conditional_approval_example.py#L142-L164)) |
| S7 | Replay cùng request key | Trả cùng `execution_id`/`pinned_manifest`, không tạo ledger row mới | **Local** |
| S8 | Thu hồi quyền requester/approver; thử resume; cấp lại | `DENIED`, pending/ledger không đổi; cấp lại thì commit được | **Local** ([test_resume.py:62-91](../../../tests/test_resume.py#L62-L91)) |
| S9 | Migrate dữ liệu additive khi pending đang sống | Row cũ đọc được; không phá pinned; audit migration đầy đủ | **Đề xuất**; chưa có tool |
| S10 | Dùng ref/row cũ qua migration | Ref cũ vẫn trỏ definition version cũ; không tự nhảy sang A2; query lại để lấy ref mới | **Đề xuất**; `T11-D9`/`T12-D5` |
| S11 | Resume pending dưới A2 là default | Resolve đúng pinned A1 root/children/effects, digest khớp, không dùng default; material không đổi → commit một lần | **Local** cho resolve/replay; migration đồng thời **Đề xuất** |
| S12 | Rollback default về A1 khi có pending tạo dưới A2 | Pending A2 vẫn resume bằng A2; `COMMITTED` cũ không đổi | **Đề xuất** |
| S13 | Xóa/đổi artifact pinned; sửa digest; thêm revision ngoài closure | Fail closed trước handler/write; pending giữ `AWAITING_APPROVAL`; có tín hiệu vận hành phân biệt "artifact thiếu" | **Local** cho exception `MissingArtifact`/`DigestMismatch`/`ClosureMismatch`; nhánh resume `DENIED` là **Static** (chưa có test); pending unchanged + tín hiệu riêng **Đề xuất** (`T19-D7`) |
| S14 | Consumer cũ đọc kết quả sau migration | Nếu thay đổi MINOR/PATCH: không phải sửa; nếu MAJOR: consumer cũ phải được thay hoặc nhận lỗi rõ, không tự thích nghi | **Đề xuất**; chưa có wire schema |
| S15 | Audit invariant dữ liệu mới + đọc state độc lập | Không row vi phạm; revision `+1` đúng một lần; ledger/outbox khớp | **Local** pattern T14/T18; S10 phải chạy |
| S16 | Lưu bằng chứng: manifest cũ/mới, decision live, migration log | Audit tái lập được; cả manifest cũ và quyết định mới được giữ | **Local** cho stored manifest; migration log **Đề xuất** |

### 5.3 Tiêu chí đạt và điều cấm

- Đạt khi **mọi** bước S1–S16 có kết quả quan sát được, ghi rõ môi trường và state độc lập; bước nào không chạy được phải ghi "chưa chứng minh", không suy ra từ bước khác.
- Cấm dùng static Load/Link/binding xanh làm bằng chứng compat; cấm coi "đổi `ResourceBinding` thành công" là đã migrate dữ liệu; cấm resume bằng default revision; cấm chạy handler/ghi khi artifact pin thiếu hoặc digest lệch.
- Cấm tuyên bố "old consumer tương thích" khi chưa chạy chính consumer/binary cũ; cấm tuyên bố "rollback an toàn" khi chưa có pending của version mới và artifact cũ còn đọc được.
- Không đánh PASS C11/F01/F03/F10/runtime/production/release từ bài diễn tập; kết quả S10 là bằng chứng cho owner quyết định release sau này.

## 6. Giới hạn của diff và những gì phải kiểm riêng

<a id="diff-limits"></a>

### 6.1 Hành vi không khai báo

| Vùng mù | Vì sao diff không thấy | Cần kiểm bằng |
| --- | --- | --- |
| Thân handler | Chỉ digest byte; IR không đọc code tuỳ ý | Review + compat fixture + audit digest; diff chỉ báo "byte đổi" |
| Ngưỡng/điều kiện nghiệp vụ trong handler | `ctx.require`, tính toán, thứ tự side effect | Boundary fixture tại đúng điểm biên; không thay bằng static |
| Import/đọc môi trường/file/network trong handler | Không bị cấm tuyệt đối bởi Load/Link; `ctx` không phải sandbox | Trust boundary review; test cô lập; không suy từ diff |
| Effect payload và retry semantics | Payload Value có thể đổi mà consumer ngoài không thấy | Effect schema/consumer test; outbox audit |
| Mapping/DDL/codec/capability | Không nằm trong definition artifact hay manifest | Conformance record S8/S9 + state độc lập |
| Dữ liệu hiện có | Diff so declaration, không so row | Data audit: NULL, kiểu, unit, duplicate key, target thiếu, scope |
| Driver/isolation/transaction | Ngoài artifact | Conformance trên backend thật; không suy từ SQLite |

### 6.2 Downstream ngoài detected graph

Các đối tượng sau **không** xuất hiện trong `calls`/`reads`/`writes`/`exports` và phải được liệt kê tường minh bằng inventory/changelog/migration note:

- SDK, CLI, app hoặc automation đã cài bản cũ; schema/tool sinh từ identity.
- Dashboard, báo cáo, ETL, event consumer đọc ledger/outbox/DB trực tiếp.
- SOP con người, approval queue, on-call runbook và chính sách dual-control.
- Ref/cursor/row đang được giữ ngoài process, cache hoặc job nền.
- Tenant/scope/grant do host cấp; thay đổi policy không nằm trong artifact.

Không có registry consumer hay telemetry trong repo hiện tại, nên diff **không được** tuyên bố "không còn consumer nào". Câu đúng là "chưa quan sát được; cần inventory và migration note".

### 6.3 Giới hạn cơ chế hiện tại

1. **Manifest format chỉ có `/1`.** `decode_manifest` từ chối format/field lạ; không có forward compatibility cho manifest tương lai.
2. **Một version mỗi identity trong một load set/provider.** Không thể chạy A1 và A2 đồng thời trong cùng process/provider; expand–contract cần cơ chế mới (`T10-D3`).
3. **Manifest không pin mapping/dependency/backend.** Cùng digest có thể chạy với `ResourceBinding` hoặc driver khác; "artifact khớp" không đồng nghĩa "hành vi khớp".
4. **Digest trên source module, không phải wheel.** Python version, dependency, cấu hình và môi trường không được pin.
5. **Pending chỉ giữ manifest/material intent, không giữ transaction/session.** Resume phải recompute trên world hiện tại; dữ liệu đổi giữa approve và resume có thể làm `StalePlan` hoặc reapproval.
6. **Không có retention policy cho artifact đã ghim.** Xóa source/artifact là fail closed, nhưng vận hành phải bảo đảm artifact còn đọc được tới khi hết execution liên quan (`T19-D1`/`T19-D7`).
7. **Rollback không hồi tố.** `COMMITTED` và quyết định đã ghi giữ nguyên; rollback chỉ đổi default/đường phục vụ, không sửa lịch sử.

## 7. Quyết định owner

<a id="owner-decisions"></a>

| ID | Quyết định | Đề xuất mặc định | Trigger xem lại | Hệ quả nếu chưa chốt |
| --- | --- | --- | --- | --- |
| `T19-D1` | Vòng đời artifact: build, publish, ký, kênh, retention | Artifact bất biến + retention theo execution; chưa chọn kênh | Có bản build ngoài checkout hoặc pending cần giữ lâu | Không thể chứng minh S10/S13; nguy cơ mất pinned artifact |
| `T19-D2` | Bề mặt semantic diff: field/type/nullability/unit/Link/export; nơi chạy (CI/publish) | Mở rộng projection từ snapshot + tool riêng | Có consumer thật cần diff trước publish | Diff hiện chỉ thấy một phần; không đủ phân loại |
| `T19-D3` | Gate compat và thẩm quyền phân loại PATCH/MINOR/MAJOR; deprecation window | Gate ở publish/CI; owner duyệt ngoại lệ | Có pipeline publish hoặc release đầu tiên | SemVer là tài liệu, không được enforce |
| `T19-D4` | Multi-version đồng thời / registry | Cần cơ chế trước expand–contract | Có yêu cầu zero-downtime hoặc nhiều consumer version | Migration breaking phải dừng dịch vụ hoặc không khả thi |
| `T19-D5` | Tooling và owner của data/schema migration | Migration tường minh, có version + rollback + audit | Có schema/key/unit change thật | Không có đường migrate dữ liệu an toàn |
| `T19-D6` | Migrate ref cũ và wire ref version | Ref cũ giữ version cũ; query lại để lấy ref mới; wire có version riêng nếu chọn | Owner chọn public wire hoặc cần ref xuyên version | Ref cũ có thể bị dùng sai hoặc gãy âm thầm |
| `T19-D7` | Hành vi khi artifact thiếu/sai và tín hiệu vận hành | Fail closed + mã/tín hiệu riêng, không chỉ `DENIED` chung | Có sự cố artifact/pending thật | Không phân biệt lỗi cấu hình với lỗi nghiệp vụ |
| `T19-D8` | Rollout/rollback với pending và reapproval; ai vận hành | Pinned giữ nguyên; rollback đổi default; material đổi → reapproval | Có release/pilot hoặc pending xuyên deploy | Runbook/owner vận hành chưa tồn tại |

Không `T19-D*` nào được owner duyệt trong sprint này; bảng trên là danh sách chờ quyết định, không phải approval. Các quyết định của T1/T3/T4/T9/T10/T11/T12/T13/T14/T15/T16/T17/T18 vẫn do task tương ứng sở hữu; C11 không thay thế. `T4-D6` (SemVer contract/data/artifact) là quyết định gần nhất và được C11 triển khai ở mức phân loại/fixture, không tự duyệt.

## 8. Tự đối chiếu tiêu chí và liên kết

<a id="traceability"></a>

| Mệnh đề S7-T19 | Nơi đáp ứng |
| --- | --- |
| Bảng version definition/ref/artifact/data/binding | §3.1; quan hệ sáu lớp T4 ở §3.2; quy tắc §3.3 |
| Semantic diff/compat fixtures | §4.1 (phạm vi diff), §4.2 (quy tắc), §4.3 `F-C11-*` |
| Additive/rename host giữ contract | `F-C11-A1`–`A5`, `F-C11-HOST-RENAME`, `F-C11-HOST-MAPPING` |
| Đổi type/nullability/unit có thể phá | `F-C11-TYPE`, `F-C11-NULL`, `F-C11-UNIT` |
| Cardinality/visibility có thể phá | `F-C11-CARD`, `F-C11-VISIBILITY`, `F-C11-VISIBILITY-OPEN` |
| Key/export/identity có thể phá | `F-C11-KEY`, `F-C11-EXPORT`, `F-C11-IDENTITY` |
| Nêu cách phân loại và migrate | §4.2–§4.4; cột "Lớp"/"Migrate" trong §4.3 |
| Bài diễn tập S10: consumer cũ + dữ liệu/ref qua migration | §5.2 S1–S4, S9–S10, S14–S15 |
| Rollback/restart với pending giữ pinned revision | §5.2 S6–S7, S11–S12; bằng chứng Local ở §2.3 |
| Live auth | §5.2 S8; `resume()` kiểm requester/approver live |
| Artifact thiếu fail closed | §5.2 S13; `MissingArtifact`/`DigestMismatch`/`ClosureMismatch` trong §2 |
| Giới hạn diff với hành vi/downstream không khai báo | §6.1–§6.3 |
| Tách existing vs proposed vs owner-approved | §1.1, nhãn từng bảng, §7; không mục nào owner-approved |

### 8.1 Non-claims

- Không có semantic-diff tool, migration tool, artifact registry, signing, retention, deprecation window hay multi-version trong repo hiện tại.
- Không chứng minh consumer cũ tương thích, dữ liệu migrate được, rollback an toàn, ref cũ sống qua migration hay artifact cài ngoài checkout chạy được.
- Không đánh PASS C11/F01/F03/F10/runtime/production/release; không thay đổi status plan hay `docs/product-readiness.md`.
- Baseline S6, nợ strict và giới hạn test vẫn theo [quality policy](quality-compatibility-policy.md), không bị tài liệu này hợp thức hóa.

### 8.2 Liên kết

- [Ma trận core C01–C12](../../product-readiness.md#ma-tran-core-ontology) — hàng C11 và cách đọc mức bằng chứng.
- [Evolution & cross-domain](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) — bảng SemVer gốc, semantic diff mẫu và quy tắc rollout/pending.
- [Definition identity](definition-identity.md#3-quy-tắc-logical-id-và-version) — bốn nghĩa version, rename host và duplicate identity.
- [Instance identity](instance-identity.md#fixtures) — canonical key, scope và đổi mapping.
- [ObjectRef](object-ref.md#current-runtime) — ref sống qua migration, stale và live auth.
- [Property, type and metadata](property-metadata-model.md) — required/nullable/unit/field policy.
- [Value model](value-model.md#proposed-semantics) — exactness, codec và unit.
- [Link relationship](link-relationship.md#ri-invariants) — cardinality/inverse/RI.
- [Link visibility & traversal](link-visibility-traversal.md) — `internal`/`navigable`, policy đích.
- [ObjectSet/query](objectset-query.md#proposed-semantics) — cursor/count và policy xuyên page.
- [Logical-to-physical mapping](logical-physical-mapping.md#fixtures) — mapping/conformance và non-equivalence.
- [Quality & compatibility policy](quality-compatibility-policy.md#6-phiên-bản-contract-data-và-artifact) — sáu lớp version và T4-D6.
- [Framework design v0.1](framework-design-v0.1.md#10-tiến-hóa-và-workflow-developer) — pinned root manifest và rollout/rollback.
- [Consumer contract](consumer-contract.md#5-ma-trận-hành-động-consumer) — envelope và ma trận hành động.
- [Developer contract](developer-contract.md#43-tạm-dừng-awaiting_approval-không-transaction-manifest-ghim-material-intent) — manifest/material intent khi treo.
