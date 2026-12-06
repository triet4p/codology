# Schema Evolution — Version Axes, Semantic Diff and Migration Rehearsal (C11)

*S7-T19/S10 legacy design proposal; chưa được owner duyệt và không tạo bằng chứng runtime mới. §§1–8 giữ lại phân tích version axes, semantic diff và rehearsal trước đây. **§9 là candidate hiện hành của S12-T13** cho compatibility: nó nối T09 ref/wire, T11 Interface/Composition và T12 mapping/provider, đồng thời supersedes các đề xuất cũ khi có khác biệt. Không mục nào tự thành owner approval, runtime PASS, support hay release.*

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
| Definition | `Declaration.identity`/`version` frozen; `DefinitionKey(identity, version)`; lookup không `latest` | **Static:** `_require_text`/`DefinitionKey` ([primitives.py](../../../src/codology/declarations/primitives.py), [snapshot.py:145-169](../../../src/codology/model/snapshot.py#L145-L169)); **Local:** host rename giữ lookup (`tests/test_snapshot.py`) | Grammar/SemVer validation, publish registry, alias/tombstone, hai version đồng thời |
| Ref | `VersionedRef` mang `definition` (identity + version), canonical key, instance revision | **Static/Local:** [object-ref §2.2](object-ref.md#22-versionedref-handle-runtime-do-row-phát-hành); ref không cấp quyền | Wire codec/schema version, migrate ref cũ sang definition version mới |
| Artifact | `pin_manifest` ghi identity/version/kind/SHA-256 module cho root, children, effects, ontology; `manifest_digest` định danh pin | **Local:** [test_manifest.py:261-352](../../../tests/test_manifest.py#L261-L352), digest bytes/line endings [test_manifest.py:529-555](../../../tests/test_manifest.py#L529-L555) | Build wheel/sdist, registry, signing, retention, pin provider/mapping/dependency |
| Data | Bảng SQLite của example/adapter; instance revision tăng `+1`; DDL/seed cục bộ | **Local:** `ResourceBinding`/`apply` ([adapter.py:176-341](../../../src/codology/adapters/sqlite/provider.py#L176-L341)), DDL example | Schema version, migration/backfill/verify/rollback, data audit |
| Binding | `ResourceBinding` map identity/version/table/column/key/revision/tenant/scope/currency/links; `Deployment`/`Enlistment`/`Capability` | **Local:** wiring example, [binding tests](../../../tests/test_binding.py), [logical-physical mapping §2](logical-physical-mapping.md#current-runtime) | Revision của chính mapping, preflight version binding, field map, FK/RI, conformance record |

### 2.2 Artifact pin hôm nay pin đúng cái gì

`pin_manifest` đi theo closure `calls`/`reads`/`writes` đã khai từ root Action và ghi một `ArtifactRevision` cho từng revision có identity bền ([manifest.py:293-318](../../../src/codology/model/manifest.py#L293-L318)). Digest là SHA-256 trên **bytes source module** đã chuẩn hóa line ending, và handler của Action/Function phải nằm trong chính module đó ([manifest.py:473-515](../../../src/codology/model/manifest.py#L473-L515)). Các thuộc tính quan trọng:

- `resolve_manifest` chọn đúng revision set, kiểm kind, closure, digest, và fail closed trước khi logic chạy ([manifest.py:319-404](../../../src/codology/model/manifest.py#L319-L404)).
- Manifest được mã hóa canonical JSON, chỉ chấp nhận format `codology.manifest/1` và từ chối field lạ/thiếu ([manifest.py:238-286](../../../src/codology/model/manifest.py#L238-L286)).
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

`snapshot()` là IR tĩnh bất biến nhưng **hẹp hơn** contract đầy đủ. Nó công bố identity/version/owner/kind, dependency edges, biểu thức approval đã chuẩn hóa, `permission` và `commitRequirement` ([snapshot.py:117-176](../../../src/codology/model/snapshot.py#L117-L176)). Nó không công bố:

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

## 9. S12-T13 — Compatibility contract and M2/M3 handoff

<a id="s12-t13-contract"></a>

This is the current owner-approved design contract for C11/T13, not a second evolution contract or runtime result. It applies exact pinning, compatible B1 behavior and default-only rollback to the approved C09, ref and mapping semantics. D12-01/02/03/04/05/06 have selected design semantics in the decision log; exact public API/version, provider support, numeric retention/deprecation, workload SLO and pilot/release authority remain open. No pending decision is inferred from this prose.

### 9.1 Evidence, profile and ownership boundary (A1)

| Claim / source | Observed baseline | T13 candidate / limit |
| --- | --- | --- |
| C11 artifact pin | **Local:** `codology.manifest/1` validates exact revision closure and module-source digests; pending records preserve the pinned manifest; missing, digest-mismatched or closure-mismatched artifacts are rejected by the resolver. See §2.2–§2.3 and [manifest tests](../../../tests/test_manifest.py). | Pin rules below extend the contract to Interface/Composition and installed package identity. Current code does not pin a wheel, mapping, provider, data, grants or wire envelope. |
| Pending and authority | **Local:** replay keeps the stored manifest; resume rechecks current requester/approver authority; a denied resume leaves pending state unchanged. See §2.3 and [resume tests](../../../tests/test_resume.py). | A B1 pending execution never adopts B2 because its default changed. Resolve its exact B1 closure and reauthorize live, or refuse without invoking the handler or writing. |
| C07 boundary | **Local in-process:** `VersionedRef` carries exact definition version, canonical key and instance revision; it is not authority. The owner requires a separate durable host-resolvable identity for long-lived workflows; OMP handles remain session-bound. | Exact durable representation/API/transport is open; neither an OMP handle nor `VersionedRef` is a durable portable ref. |
| C09 membership | **Owner-approved design:** exact structural Interface and explicit version-pinned Composition, global multi-type query/Function, per-member authority, and concrete refs/Actions. | No multi-type query, cursor, membership migration or old-consumer behavior is runtime-proven. |
| C12 host mapping | **T12 design:** host-owned logical-to-physical mapping, codec/schema, physical-session and capability preflight, with independent state observation. | S10 PostgreSQL results remain scoped observations, not a PostgreSQL support promise; D12-01 does not require PostgreSQL for the initial profile. |
| Profile and release | The owner selected embedded Python/SQLite as the initial profile and a design that permits multiple backends; the separate D5 PostgreSQL experiment remains optional. | Exact imports/errors, provider support matrix, production and release authorization remain unselected. |

The T09/T11/T12 task records were worker candidates at their recorded R1 state; their review-gate outcomes remain separate from this owner decision. The decision log supersedes only their pending status for the semantics listed here. “Static,” “Local,” “candidate,” “not evaluated” and “owner-approved design” remain distinct; this section supplies no runtime evidence.

For this section, **B1** is an installed old consumer plus its exact package/definition pin and fixture state; **B2** is a separately built immutable candidate. `B1 → B2 → B1` changes the default for new work and then changes it back; it does not mean rewriting a published definition or downgrading stored data. An additive change must preserve the old B1 consumer's observable calls, results, authorization and errors on the B2 deployment without a type-specific consumer branch. If B1's exact closure or matching host binding is unavailable, refusal is safe handling of a pending pin, but it does **not** pass the old-consumer additive-compatibility check.

### 9.2 Contract participants, phases and exact pin (A2)

| Participant / port | Responsibility and boundary |
| --- | --- |
| Author / package | Publish immutable definition versions and exact declaration/handler bytes. Class, module, table and column names are not logical identity. Author does not grant row access or choose the host's data migration. |
| Host / deployment owner | Own the trusted artifact source, exact artifact/dependency closure, default revision, installed package, schema/data/backup, mapping revision, physical session, capability evidence, tenant/scope grants and migration/cutover/restore. | Pending workflows must keep every exact trusted artifact and dependency needed for resolution; no fixed retention duration, deprecation window, named release operator or release policy is selected. |
| Load / Link / Snapshot | Check exact identity/version/kind, export and required Interface conformance; freeze the exact Composition membership. A refusal creates no published snapshot or partial membership. These phases do not run a handler or prove row data. |
| Manifest resolver / host preflight | Verify the trusted package pin, complete exact closure and each digest; compare host binding/schema/session/capability to the selected deployment record. Missing, wrong or drifted inputs refuse before provider access, Function/Action handler or write. |
| Query / traversal / Function | Apply fresh source, member, field, operation and every-hop authority before provider access. Query/count/page use one authorized set; Function is read-only and cannot omit a denied member or return partial output. |
| Ref / Action | Resolve only the exact concrete target, definition version, tenant/scope and instance revision; reauthorize current read/write/Action authority. A mismatch refuses before Action handler or mutation. |
| Consumer | Uses the exact requested contract and version; never asks for implicit `latest`, merges per-type queries, supplies a raw key as a ref, or changes branches based on concrete type. |

Current and proposed digest layers are deliberately separate:

| Layer | Exact content to verify | Boundary / status |
| --- | --- | --- |
| Installed package and dependencies | For M2/M3, record package name/version, SHA-256 of exact wheel bytes, and the exact trusted dependency closure/lock (including resolved artifact identity/version/digest); verify the installed candidate came from those bytes and dependencies. | Owner-approved pin requirement for long-lived pending workflows; the current `pin_manifest` does not hash a wheel or full runtime dependency set. No public pin schema or implementation claim. |
| Module source | Existing `ArtifactRevision` records exact identity/version/kind and the SHA-256 of normalized module-source bytes. | **Local** current behavior; not the wheel digest and not a complete host deployment pin. |
| Execution manifest | Preserve the strict `codology.manifest/1` canonical JSON and its `manifest_digest`; include the exact pinned root and every existing declared closure revision (calls, reads, writes, effects and ontology dependencies). Resolve by exact revision/kind/digest/closure only. | **Local** for current supported roles. `/1` rejects unknown fields/unsupported roles; do not reinterpret it to make new C09 roles appear supported. |
| Interface / Composition extension | Add explicit Interface and Composition artifact roles under a new strict versioned manifest (`codology.manifest/2` candidate). For a multi-type query/Function include the exact Composition, exact Interface, every concrete member definition and every declared operation dependency. For a Link route include every exact source, edge and intermediate/target definition dependency. Reject duplicate, missing, unexported, wrong-kind or unsupported closure entries. | Proposed M2 contract; no implementation or owner approval is claimed. `/1` remains unchanged. |
| Composition fingerprint | SHA-256 of canonical UTF-8 JSON with format `codology.composition-members/1`, the exact Composition identity/version, exact Interface identity/version, and the unique member list sorted by `(identity, version)`. It excludes Python names, physical mappings, rows, grants and runtime authority. | Proposed deterministic fingerprint from T11; any member/Interface version change yields a different fingerprint and a new immutable Composition revision. |
| Host deployment record | Bind the verified package and manifest digests to the exact mapping/schema revision, codec, provider/driver, physical catalog/session and conformance/capability record used for the run. | T12 host-owned companion evidence, not folded into the ontology digest. The current source manifest does not pin these values. |

For B1 and B2, the host must retain the exact trusted package bytes and dependency closure needed by every pending execution until that workflow no longer needs them. Retire/purge remains explicit; pruning may not remove an artifact required by a live pin. No fixed retention duration is approved. A source digest alone is not proof that a wheel, dependency, mapping or database is the one used. Missing or changed bytes, incomplete closure or changed membership fingerprint is never resolved by trying B2, another artifact or `latest`; keep the original pin and record a redacted internal refusal reason.

### 9.3 Additive and breaking decision matrix

An already published exact definition/Interface/Composition version is immutable. The owner approved additive evolution only when the unchanged B1 consumer retains its observable behavior under B2, with exact pins and current authority; otherwise the change requires a new contract or an explicit refusal. The matrix below classifies examples, not runtime results. No fixed deprecation period, registry or multi-version provider is approved.

| Surface | Additive / non-breaking only when | Breaking / migration rule |
| --- | --- | --- |
| Property | Add a genuinely optional field that is absent from B1's explicit projection, predicates, ordering, count semantics, Function output and Action input; old stored rows remain valid and no implicit all-fields serialization changes. An independent new optional field may be MINOR. | Add a required field without an explicit compatible default/backfill, expose a field in an old result, or change required/nullable/absent semantics: MAJOR. Backfill and validate before enabling readers; do not treat Python defaults as persisted defaults. |
| Type / signature | Add a separate exported ObjectType, Function or Action without changing an existing definition or dependency; old calls and result shapes remain unchanged. | Change an existing property, parameter, result type, accepted value, return envelope, or type identity: MAJOR. No coercion or fallback to another definition. |
| Unit / precision | Add a separately named, unused optional property with explicit unit metadata and no change to existing comparison or output. | Change an existing unit, currency, scale, precision, rounding, comparison unit or conversion rule: MAJOR plus a security flag. Require an explicit versioned conversion/quote where applicable, data audit and approval; no implicit FX or reinterpretation of stored numbers. |
| Logical key / scope | Add an independent new type/key namespace without changing old identity. A physical key-column rename is a deployment migration only if canonical `(type, tenant, key)` and revision are preserved exactly. | Change key grammar/meaning, type/tenant/scope uniqueness, issuance or reuse: MAJOR. Migrate rows and refs explicitly; check collision, duplicate and target identity. Never retarget or reuse an old key. |
| Link | Add a separately declared optional edge only if old routes/results are unchanged and the new edge needs its own destination authority and proven provider capability. | Change cardinality/min-max, requiredness, target identity, direction, integrity or a route already used by consumers: MAJOR. Audit dangling/duplicate/cross-tenant rows; do not infer inverse, cascade or resolver behavior. |
| Export | Add a new independent export while preserving all old exports and operations: MINOR. Export permits reference only. | Remove/rename an existing export or alter an exported dependency used by a consumer: MAJOR. Inventory external consumers; an export never implies read, field, query or Action permission. |
| Visibility | Add a new `navigable` route only if it does not broaden any existing grant or result; target grant and traversal capability remain independently required. | `navigable → internal`, or opening a route that changes prior reachability, data exposure or policy outcome: MAJOR/security-sensitive. Bind exact graph, per-hop grants/capabilities and cursor scope; no fallback discovery. |
| Interface shape | Add only a separately versioned optional contract field whose omission is valid for old conformers and whose explicit consumer projection/result is unchanged. | Change required field/type/nullability/unit/semantics: MAJOR and new exact Interface version; update and Link-check all member declarations. Never mutate the old Interface version. |
| Interface membership | Add a conforming type to a new independent Composition without changing an existing Composition: additive package surface only. Explicitly adding a member to an existing Inbox contract creates a new immutable Composition/fingerprint. | Add/remove/replace a member in the Composition consumed by an old query/Function: MAJOR because the authorized set, count, global order, page contents and cursor scope can change. Old consumers keep the exact old set or refuse; do not silently shrink, filter or auto-upgrade membership. |
| Behavior / Function / Action | Add an independent Function/Action or change handler bytes without changing any output, permission decision, effect, state transition or error: new definition is MINOR / unchanged-contract handler revision is PATCH with a new digest. | Change query output/order, Function result, Action validation/guard, approval boundary, permission, outcome code, effect payload, retry/reconcile behavior or mutation: MAJOR. Test boundary inputs and independent state; handler digest alone cannot prove semantic compatibility. |
| Ref / wire | In-process refs stay in-process. If D12-05 later approves an envelope with expressly reserved optional fields, an optional field is additive only when old decoding is exact and unknown-field rules are approved. | Current design has no public wire ref. Any envelope version, target/type, key encoding, revision, integrity, audience/session or Value-tag change is MAJOR by default; reject malformed, unknown or wrong versions before resolution. Do not deserialize child bytes into an issued `VersionedRef`. |
| Mapping / schema | A physical table/column rename is not a definition SemVer change only when exact logical fields, keys, tenant/scope, revisions, codec and Link behavior remain identical and new host preflight/conformance passes. | Mapping/schema, codec, provider capability or physical-session drift blocks that deployment before provider/handler/write. It is a host migration, not permission to reinterpret a definition pin; data meaning changes use the corresponding MAJOR rule above. |

For a MINOR/unchanged-contract claim, run the actual B1 consumer against B2's exact installed candidate and observe the same relevant output, errors, authority result and state. Merely loading B2's metadata or recompiling the consumer is not compatibility evidence. If the host cannot serve B1's exact closure and binding while B2 is default, B1 must refuse without side effects; the additive compatibility claim remains unproven.

### 9.4 B1 → B2 → B1 migration, readiness, restore and cutover

| Order / owner | Required action and independent oracle | Failure / stop rule |
| --- | --- | --- |
| 1. Freeze B1 — author + host | Record B1 package digest, manifest digest and full closure, definition/Interface/Composition versions and fingerprint, consumer build, host profile, mapping/schema revision, provider/capabilities, fixture seed, grants, active cursors, pending execution IDs, and independent pre-change rows/revisions/ledger/audit/outbox. Preserve exact artifacts. | No artifact/version may be inferred from a host class name or mutable checkout. Missing B1 artifact or incomplete consumer inventory is a compatibility gap, not a green baseline. |
| 2. Build and classify B2 — author | Build B2 as a new immutable artifact; produce semantic diff and select one concrete additive and one breaking case from §9.3. Prove exact definition/Link/export/conformance and closure before any runtime. Inventory declared and known external consumers; call external consumers not in the graph “not observed.” | Wrong package or module digest, unsupported manifest role, ambiguous dependency, nonconforming member or unexported dependency refuses before snapshot publication/handler. |
| 3. Prepare host migration — host migrator | Back up a consistent B1 database/schema and separately preserve exact artifact closure plus pending/ledger/audit/outbox records. Apply a versioned, forward data/mapping migration to a staged copy; audit required/null/type/unit/key/Link invariants, cross-tenant uniqueness and revisions with an independent observer. Keep data migration and mapping revision separate from definition version. | Stop before cutover on any mismatch, duplicate, orphan, invalid unit/codec, wrong physical catalog/session, missing capability or audit gap. Do not use a mock/other DB when the selected lane is unavailable. |
| 4. Preflight B2 — host/deployment | Verify trusted package bytes, strict manifest format, every exact closure/source digest, Composition fingerprint, schema/catalog, codec, mapping revision, physical session, role/capability and transaction enlistment. Revalidate current authority at request time, not from a backup or pin. | Fail closed before provider access or Function/Action handler/write. Return the profile-selected redacted refusal; preserve an internal reason without exposing hidden type, key, tenant or provider detail. |
| 5. B1 → B2 cutover — host release owner | Change the default only after staged migration and independent readiness checks. New executions pin exact B2 package/manifest/dependency digests. B1 consumers may continue only through their exact B1 contract/closure and compatible host binding, with current authority; otherwise refuse. Never reinterpret B1 cursor, ref, Function, Action or pending input as B2. | A new default does not authorize an old consumer or grant. No partial multi-type page/count/cursor and no handler/write on compatibility mismatch. |
| 6. Restore / restart — host operator | Restore a consistent data/schema and ledger/audit/outbox point with the corresponding exact artifact and dependency closure and deployment record. Resolve pending by its stored exact pin, then reauthenticate requester/approver and recompute against live state. The OMP session handle expires across restart; a separate durable identity may resolve only the same target under the exact pin and live authority. | Missing/corrupt artifact, closure mismatch, lost live authority or stale material means refusal/denial and unchanged pending/business state; never fall back to B2 or `latest`. |
| 7. Roll back B2 → B1 default — host release owner | Move only the default for new executions back to B1. Keep the expanded B2-compatible schema/data, all audit/ledger/outbox/revision history, and both exact artifact closures. A B2 pending execution remains pinned to B2 and resumes with live authority or refuses; committed outcomes stay committed. | Do **not** down-migrate schema as rollback, rewind/delete audit or ledger/outbox, restore a pre-cutover DB to erase changes, or change a pending pin. Any disaster data restore is a separate host-owned recovery decision, not the compatibility rollback. |

An additive B1 consumer that must still work in the B2 deployment is a positive compatibility check, not merely “safe refusal.” A breaking B1 request sent to a B2-only contract is an explicit no-side-effect refusal; a retained exact B1 lane may continue under its own grant. B1/B2 definitions for the same identity are not claimed to coexist in one current load set/provider: the present design records that limitation in §6.3. M2/M3 must use separate exact candidate environments or implement and prove an approved multi-version mechanism before claiming coexistence.

### 9.5 A2 operation matrix and two-domain cases

The same operation order and checks apply to the S12 Procurement/Finance Inbox and the independent Library fixture. These are synthetic M2/M3 cases, not existing product modules or runtime proof.

| Operation | Procurement / Finance case | Independent Library case | B1/B2 compatibility oracle |
| --- | --- | --- | --- |
| Query, count and page | B1 `approval.inbox@1.0.0` pins `PurchaseOrder@1.0.0` + `ExpenseRequest@1.0.0`, `workflow.reviewable@1.0.0`, explicit `status` filter and global `submitted_at` ordering. B2 may add an optional concrete-only `review_note` excluded from the Interface projection. | B1 `library.review_inbox@1.0.0` pins `BookReservation` + `InterlibraryLoan` under the same exact Interface. B2 may add an optional concrete-only note, without a per-domain consumer branch. | B1 consumer sees the same projected authorized set/order/count after an additive field. A new B2 Composition that adds a conforming `SupplierInvoice` or fixture-only `BookAcquisitionRequest` is an explicit new membership contract; new B2 consumer sees the expanded set, B1 does not. Denied/hidden member yields no rows or count, not a filtered partial success. |
| Cursor | Cursor binds exact Composition/Interface/member fingerprint, artifact closure, principal/tenant/scope, each member's grant/policy, query shape, mapping/comparator/capability fingerprint and keyset position. | Same binding; the Library implementation uses the same cursor rules and provider port. | Additive field outside query shape leaves B1 cursor scope unchanged only if all bound inputs remain equal. A new member/version, grant, policy, mapping, capability, comparator or query-shape change invalidates the cursor before provider access; no old-cursor reinterpretation. Cross-request pages remain live-keyset, not snapshot-stable. |
| Link traversal | From `PurchaseOrder`, exercise one exact explicit route and one unique discovery route through the bound budget graph; include ambiguous discovery and an unavailable/denied target. | Use a Library-owned route with Library definitions and bindings; no Procurement-specific core branch. | Pin exact edge/endpoints and require source, edge, intermediate and target grant plus capability before provider access. Visibility/cardinality or route drift invalidates the old plan/cursor; no partial target rows/count/cursor or fallback to legacy traversal. |
| Resolve | Return concrete PO or expense ref; a same-valued key on another type/tenant is a different target. | Return concrete reservation or loan ref; the shared Interface never becomes a ref target. | Resolve only exact type/definition/key/instance revision with live authority. A B1 ref is not upgraded to B2; stale, revoked, wrong-scope or unavailable pin refuses without retargeting. |
| Function | B1 `approval.inbox` Function reads only the exact B1 Composition; B2 Function version may read the new explicit B2 Composition. | A Library-owned Function uses that domain's Composition through the same read-only gate. | Preflight closure and every member's read/field/policy/capability before provider/Function execution. No per-type branching, raw adapter access, writes, omitted denied members or partial result. |
| Action / pending | An Action accepts a concrete `PurchaseOrder` or `ExpenseRequest` ref and retains the declared reads/writes, permission, guard, approval and atomicity. | A Library Action is separately declared and authorized for a concrete reservation/loan. | Create `AWAITING_APPROVAL` under B1 before cutover. After B2 default, resume the exact B1 manifest and recompute with live requester/approver authority and current world state, or refuse before handler/write and leave pending/ledger/business/outbox unchanged. If B1 closure is absent, do not use B2. Replay same request key + identical intent; reconcile `UNKNOWN`, never blindly rerun. |

The positive member-extension case adds one conforming concrete type through an explicit Link step, publishes a new Composition fingerprint/version, and lets an unmodified *new-contract* consumer query both old and new concrete rows through the same operation. A nonconforming, duplicate, unexported or wrong-version member is rejected at Link before Snapshot/provider/handler. Old B1 consumers remain bound to the old Composition, or fail closed if the old exact closure is unavailable. The second domain repeats the same fixtures and oracles with its own modules, mapping, principal and data; no domain-name condition enters core.

### 9.6 Failure and state-invariant table (A4)

| Input / mismatch | Public outcome | Independent state / timing oracle |
| --- | --- | --- |
| Missing, wrong or tampered package/module digest; manifest format, kind, closure or member fingerprint mismatch | Profile-selected generic refusal; disclose no artifact path or hidden member. | Reject before Function/Action handler, provider access or write. B1 pending remains `AWAITING_APPROVAL`; no business revision, ledger/outbox mutation or replacement pin. |
| Interface/member missing, duplicate, wrong version/kind, unexported or nonconforming | Author-time Link refusal; runtime composition drift uses redacted refusal. | No Snapshot/partial publication at Link; runtime no rows/count/cursor and no provider call. |
| Lost/revoked authority; wrong tenant/scope; hidden member/field; grant removed between pages | Generic deny/refusal; reveal `STALE` only if T09's approved policy permits that authorized disclosure. | Recheck every member and hop on every request/page; no hidden type/field/key existence, partial count or replacement cursor. |
| Stale/tampered/cross-consumer cursor; changed Composition/query/grant/mapping/capability | Cursor refusal under the selected error schema; no implicit restart at page one. | Refuse before provider access; no result/count/cursor. Caller must issue a fresh authorized query. |
| Wrong target type/version/key/tenant, expired host handle, stale revision or malformed wire/Value | Generic ref refusal; stale is specific only under approved redaction rules. | Reject before resolve/Action handler. No raw bytes mint a `VersionedRef`; no retarget or coercive Value conversion. |
| Wrong physical catalog/session/schema, mapping/codec drift, missing pushdown/transaction capability | Deployment/preflight refusal, redacted by profile. | Prove mismatch before provider/handler/write; no alternate adapter/DSN, SQL fallback, client-side unbounded filter or partial result. |
| Corrupt required/null/type/unit/key/Link data | Refuse the operation; no `None`, row drop or coercion presented as success. | Independent observer identifies corrupt row/invariant without exposing it to an unauthorized principal; no partial page/count/cursor. Action ledger/business/outbox stay unchanged before commit. |
| B1 artifact or live grant unavailable during pending resume | Refuse/deny and retain pending for host intervention; never run B2. | No handler, write, approval downgrade, audit rewind, new attempt or change to B1 manifest. |
| Action response lost / replayed request key | Return the existing idempotent result or `UNKNOWN` for reconciliation; changed intent under the same key refuses. | Observer sees at most one committed state transition/ledger/outbox intent; `UNKNOWN` is reconciled, not blindly rerun. |

Exact public error codes and envelope version remain D12-01/D12-05 owner choices. Internal evidence records the minimal cause, exact digest/closure and preflight phase with secrets, payloads, raw SQL and hidden resource identifiers redacted.

### 9.7 M2/M3 implementation and evidence lanes (A5)

| Lane | Seam and input | Expected output / independent oracle | Driver and stop condition |
| --- | --- | --- | --- |
| M2.1 author/metadata | T11 declarations plus B1/B2 Interface, Composition, member, export and artifact-role fixtures. | Exact Snapshot, member fingerprint and strict manifest closure; conforming member accepted; nonconforming/unexported/duplicate/wrong-version member refused before handler. Semantic diff identifies the matrix class. | Isolated author/Load/Link/Snapshot/artifact runner. Stop on missing D12-04 semantics or unsupported exact closure; static success is not runtime compatibility. |
| M2.2 data/mapping preflight | T12 logical fields/key/revision/tenant/scope/Links, versioned migration, codec, host schema/catalog/session and capability record. | Host-owned preflight plus independent observer comparing schema, exact rows, keys/revisions, Link RI, audit/ledger/outbox; fail before operation on drift. | SQLite file-backed and explicitly remapped fixture first; PostgreSQL is an optional separate comparison lane, not required for the initial profile. |
| M2.3 query/traverse/Function | T07/T10/T11 exact Composition, grants for every concrete member/hop, fields, global ordering, count, page/cursor, explicit/discovery route. | Compare every page/count/result against fixture-derived authorized set and an independent DB observer; deny hidden member or revoke between pages with no partial output; Function remains read-only. | One bounded provider operation or a proven bounded plan; stop rather than client-merge/postfilter when pushdown, comparator, read view or capability is absent. |
| M2.4 resolve/Action/compat | T09 durable exact identity resolution and distinct session-handle boundary, T13 exact B1/B2 package/dependency pins, pending executions, live grants and versioned migration. | Run installed, unmodified B1 consumer against B2 additive and breaking cases; preserve exact pending pins or refuse; after default-only rollback verify pending B2 exact-pin resume or refusal. Independent observer checks revisions, ledger, audit and outbox. | Exact durable/transport API is open; current load sets do not serve two versions of one identity. |
| M3 candidate proof | Clean non-editable installed product candidate and exact trusted package/dependency closure; selected host/profile, provider, two-domain fixtures and observers. | Run the B1 → B2 → B1 lane, old/new consumer behavior, restore/restart, schema/data migration, cursor/ref invalidation and no-rewind audit assertions. | SQLite primary/remap is first; run PostgreSQL only as a separately authorized evaluation/claim lane. Report `PASS`/`blocked`/`not evaluated`; never infer support. |

S12 performs document/source inspection only. M2/M3 steps are planned checks, not CI/runtime results. The harness must be noninteractive, build/install outside the checkout, verify the exact target before writes, use separate app/migrator/observer roles and short-lived synthetic credentials, capture redacted evidence and tear down on failure. Do not request user provisioning, secrets or manual test execution.

| Sprint 12 acceptance | T13 evidence in this section |
| --- | --- |
| A1 · Trace/profile | §9.1 names C11/C07/C09/C12 sources, current observations, candidate gaps, profile and pending owners. |
| A2 · Contract | §9.2–§9.4 define author/host/consumer ports, version/digest axes, validation/preflight/runtime gates, state, error/redaction boundary, migration and allow/refuse oracle. |
| A3 · Shared contract/two domains | §9.5 uses the T11 Procurement/Finance and Library fixtures, exact member extension/nonconformance and per-member authority/count/page behavior. |
| A4 · Fail closed/compatibility | §9.3–§9.6 define the additive/breaking matrix, B1 → B2 → B1, stale/ref/cursor/wire/mapping/corrupt-data refusal and no-write/audit invariants. |
| A5 · M2/M3 handoff | §9.4 and §9.7 name owner, seam, input, output, driver, independent observer and stop condition for each lane. |

### 9.8 Owner-approved semantics, remaining decisions and non-claims

- **D12-01:** The initial profile is embedded Python with SQLite, and provider contracts must permit multiple backends. PostgreSQL is an optional separately evaluated candidate, not a prerequisite. Exact imports, API/error versions, support matrix and production authorization remain open.
- **D12-02:** Host-provisioned keys are never reused after retirement; retirement and purge are explicit with no implicit cascade; used Links declare direction/cardinality and explicit reverse/association semantics when needed; writable derived values require enforced source/freshness; unit/currency comparisons are exact and mismatch-refusing. Per-domain shapes, APIs and enforcement remain unimplemented; no fixed retention window is selected.
- **D12-03:** Host identity/authority fails closed; Function and Action use one host-owned decision contract with separate permissions, live operation checks and Action commit reauthorization; audit export is separately controlled. Concrete IAM, numeric freshness SLA and sandbox/isolation are not selected; handlers are trusted in-process Python.
- **D12-04:** Explicit version-pinned structural membership, one global mixed-type Inbox query and read-only Function, per-member authority and concrete refs/Actions are approved design semantics. No C09 runtime is implemented.
- **D12-05:** Long-lived workflows require durable host-resolvable exact identity across process/host restart; OMP handles remain short-lived and session-bound. Exact public API/version, encoding, integrity/audience envelope and universal transport are not selected.
- **D12-06:** Pending workflows keep exact trusted artifact/dependency pins; additive B1 behavior is preserved; rollback changes the default only and does not rewind schema/audit. No fixed retention/deprecation window, SLO, pilot authorization, product support or production claim is approved.
- No runtime, multi-version, migration, B1/B2 consumer, backup/restore, rollback or release result is claimed here. Existing Local observations are baseline only; T13 vectors require M2/M3 execution and independent evidence.
- No Sprint plan status, readiness verdict or owner authority is changed by this documentation sync.

**Related contracts:** [T09 ObjectRef and host boundary](object-ref.md#s12-t09) · [T11 Interface/Composition](interface-polymorphism.md#conditional-contract) · [T12 mapping/provider](logical-physical-mapping.md#s12-t12-contract) · [T10 query](objectset-query.md#s12-contract) · [T07 traversal](link-visibility-traversal.md) · [T13 task criteria and A1–A5](../../sprint-plans/sprint-12.md#atomic-tasks) · [T13 evidence](../../../artifacts/sprint-12/tasks/S12-T13.md)
