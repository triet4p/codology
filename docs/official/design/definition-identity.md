# Definition Identity — Logical ID, Version, Ownership and Rename (C03)

*Hợp đồng C03, ban đầu đề xuất cho S7-T10. Owner đã chọn T10-D1 trong quyết định S9-T01: giữ logical identity là chuỗi tường minh không rỗng, xác minh namespace/owner qua metadata, lookup theo cặp `(identity, version)` chính xác và không `latest`; không thêm grammar hay quy tắc tiền tố module. T10-D2–D8 vẫn là đề xuất chờ owner. Tài liệu tách hiện trạng khỏi hợp đồng còn phải kiểm chứng: S9 conformance/S10 compatibility không phải kết quả đã chạy. Quyết định owner được Main relay từ form S9-T01; không có session URI ổn định đã xác minh. Tính tương thích là tradeoff được nêu lúc chọn, không suy thêm động cơ. Không đổi profile P0, không đánh PASS cho runtime, production hay release.*

## 1. Cách đọc, phạm vi và non-claims

### 1.1 Ba trục không được gộp

| Trục | Nhãn | Nghĩa ở tài liệu này | Không được suy ra |
| --- | --- | --- | --- |
| Hiện trạng | **Static** | Hành vi đọc được từ khai báo, source hoặc chữ ký hiện có | Đã chạy đúng trên dữ liệu thật |
| Hiện trạng | **Local** | Test/source cụ thể trên host + SQLite/in-process đã có trong repo | Đúng trên backend, tenant hay phiên bản khác |
| Hiện trạng | **Chưa chứng minh** | Không thấy bằng chứng tương ứng trong hồ sơ đã đối chiếu | Không thể làm, đã bị owner loại hoặc là non-goal |
| Hợp đồng | **S9 conformance / S10 compat** | Tiêu chí phải chứng minh ở sprint sau, kèm kết quả mong đợi | Kết quả đã đạt |
| Quyết định | **Đề xuất / Owner đã duyệt** | T10-D1 về identity linh hoạt, metadata ownership và exact-version lookup đã được owner chọn qua S9-T01; T10-D2–D8 vẫn chờ | Chỉ disposition T10-D1 được duyệt; không kéo theo quyết định khác |

Definition identity là khái niệm **M1** (author khai báo), khác primitive M2 và instance M0. Tài liệu này chỉ bàn định danh **definition**; canonical key, phạm vi duy nhất và vòng đời của **instance** thuộc C04/S7-T11. Câu "identity" trong tài liệu này luôn là logical ID/version của definition, không phải khóa dòng, không phải `instance_version`.

### 1.2 Phạm vi C03 và phần giao task khác

**Trong phạm vi:**

- Quy tắc logical ID và version: nguồn sự thật, dạng đề xuất, nơi enforce, điều cấm (suy từ class/file/bảng, nhúng version vào identity, tái dùng identity).
- Namespace, owner và export: phần nào độc lập với class/file/table, phần nào không.
- Đường identity đi qua lookup, ref, dependency, deployment binding và manifest.
- Bốn ca nghiệm thu: host rename giữ contract; duplicate identity; cross-module unexported; rename logical ID kèm đối chiếu compat.
- Fixture đặc tả và quyết định owner cần chốt trước S9/S10.

**Ngoài phạm vi (do task khác quyết định):**

| Concern | Task / nguồn | Tài liệu này chỉ nêu ràng buộc |
| --- | --- | --- |
| Hình dạng `ObjectType`, `QueryRow`, `ResolvedObject` (C01) | S7-T8, [object model](object-model.md) | Dùng `DefinitionKey` làm handle; không chốt shape instance |
| Canonical key, uniqueness, ai cấp key (C04) | S7-T11 | `keyType` chỉ là metadata; identity definition không phải key instance |
| `ObjectRef` in-process/wire (C07) | S7-T12 | Ref mang `DefinitionKey`; wire shape không quyết định ở đây |
| Semantic diff, SemVer chi tiết, migration, rollback (C11) | S7-T19, [evolution contract](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) | Tài liệu này chỉ áp bảng MAJOR cho identity rename |
| Logical-to-physical mapping (C12) | S7-T18 | `ResourceBinding` map identity/version sang bảng/cột; mức mapping không chốt ở đây |
| Public API, support matrix, kênh publish | S7-T4, [quality policy](quality-compatibility-policy.md) | Giữ module path hiện tại; publish/semantic diff tooling chưa có |
| Export là ranh giới sở hữu, **không** phải ranh giới quyền | S7-T3, [trust model](trust-model.md) | Export không cấp grant; quyền vẫn do principal/grant quyết định |

### 1.3 Non-claims

- Không thay đổi `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime trong Sprint 7.
- Không có fixture nào dưới đây được chạy mới. Cột **Local** chỉ trích test/source đã có; cột **S9/S10** là tiêu chí phải chứng minh sau.
- Không tuyên bố grammar identity/version được validate, alias/redirect tồn tại, hai version của cùng identity phục vụ đồng thời, migration đã chạy, consumer cũ đã đối chiếu hay publish registry đã có.
- Không đánh PASS cho C03, F01/F02/F12, runtime, production hoặc release; không thay thế quyết định owner.

## 2. Hiện trạng: identity và version hôm nay

### 2.1 Nơi identity/version sống và được đọc

`Declaration` giữ `identity`/`version` như trường metadata tường minh; `DeclarationMeta` freeze class ngay sau khi thân class được xử lý, nên set/delete sau đó bị `AttributeError` ([`primitives.py`](../../../src/codology/declarations/primitives.py)). `Declaration._freeze` đọc **chính class body** của declaration (`cls.__dict__`), không đọc giá trị kế thừa, rồi gọi `_require_text` cho `identity`/`version`.

`_require_text` chỉ chấp nhận `str` khác rỗng sau `strip()`, và thông điệp lỗi nói rõ: *"it is never derived from the host class name"*. Đây là **hằng số hành vi** của C03, không phải quy ước tài liệu.

| Loại declaration | `identity` | `version` | Nơi enforce |
| --- | --- | --- | --- |
| `Module` | Bắt buộc | Bắt buộc | `Module.__init_subclass__` → `_freeze(require_identity=True)`; Load kiểm lại |
| `ObjectType` | Bắt buộc | Bắt buộc | `ObjectType.__init_subclass__` → `_freeze(True)` |
| `Action`, `Function`, `Effect` | Bắt buộc | Bắt buộc | `_freeze(True)` trong [`behavior.py`](../../../src/codology/declarations/behavior.py) |
| `Value` | Tùy chọn | Tùy chọn (nếu có một trường thì cả hai phải hợp lệ) | `Value` → `_freeze(False)` |
| `Link`, `ObjectRef` | Không có | Không có | Là spec, không phải definition; target là class hoặc tên/identity |

**Grammar hiện tại:** chỉ "chuỗi khác rỗng". Không có kiểm dấu chấm, chữ hoa/thường, charset, độ dài, tiền tố namespace hay SemVer. `load` đọc lại bằng `_declared_text` và coi chuỗi rỗng là `None`; module thiếu identity/version bị `LoadError`, definition thiếu identity trở thành anonymous (chỉ `Value` hợp lệ theo nghĩa thực dụng).

### 2.2 Owner và export: đọc theo identity, không theo class/file

- **Owner** là `Module` identity trong nhóm `ModuleDeclarations`, không phải import path, không phải tên file, không phải tên class. Docstring của [`loading.py`](../../../src/codology/model/loading.py) nói rõ: *"Ownership comes from the explicit groups supplied by the author, never from a Python import path or a host class name."*
- Mỗi definition thuộc **đúng một** module: cùng một class được khai trong hai nhóm → `LoadError` với `field="owner"`; hai class `Module` khác nhau dùng cùng module identity → `DuplicateIdentity`; nhóm lặp cho cùng một class module được merge.
- `Module.exports` là tuple **class declaration**, nhưng `Module.__init_subclass__` từ chối entry không phải declaration hoặc không có `identity` chuỗi. `Module.is_exported` so sánh **identity** của entry với identity của target, không so class.
- Vì Load đã chặn identity trùng toàn bộ load set, câu "cùng identity ở module khác được coi là cùng definition" trong author guide **không đạt tới được**: identity trong một load set ánh xạ tới đúng một owner.

Bảng dưới trả lời trực tiếp yêu cầu "độc lập với class/file/table":

| Bề mặt host | Có đổi contract C03? | Nơi được đọc |
| --- | --- | --- |
| Tên class Python (`__name__`/`__qualname__`) | **Không** với identity, lookup, ref, dependency; **có** với forward reference viết bằng tên class và nội dung thông điệp lỗi | Namespace của Link, `__qualname__` trong error |
| Đường dẫn file / import path | **Không** | Load/Link/Snapshot không đọc |
| Tên bảng/cột vật lý | **Không** | Chỉ `ResourceBinding` của adapter |
| Tên class `Module` | **Không**; chuỗi `Module.identity` mới là ranh giới | `LoadedModule`, `exports` check |
| `identity` khai báo | **Có** | `LoadedDefinition`, `DefinitionKey`, Snapshot, ref, manifest |
| `Module.identity` | **Có** với owner/export và `Dependency.target_owner` | Khóa `LoadedModule`, check export |

### 2.3 Identity đi qua lookup, ref, dependency, deployment và manifest

| Sản phẩm consumer thấy | Khóa bằng | Ghi chú hiện trạng |
| --- | --- | --- |
| `Snapshot.lookup(identity, version)` | `DefinitionKey(identity, version)` | Không có `latest`, không fallback theo identity; `versions_of(identity)` liệt kê version đã publish ([`snapshot.py`](../../../src/codology/model/snapshot.py)) |
| `SnapshotEntry` | `identity` + `version` + `owner` + `kind` | Không giữ class; `dependencies` mang `target_identity`/`target_version`/`target_owner`/`target_kind`; `exported` là kết quả tra `Module.exports` theo identity lúc publish, không phải quyền gọi |
| `UnknownDefinition` | cặp identity + version | Mang `available` là tuple version của identity đó (rỗng nếu identity chưa từng publish) |
| `ReadGrant.definition` | `DefinitionKey` | `ReadGrant` từ chối definition không phải `DefinitionKey`; `_authorize` so cả identity và version ([`query.py`](../../../src/codology/read/query.py)) |
| `VersionedRef.definition` | `DefinitionKey` | Ref mang type identity + definition version + key + instance revision; không cấp quyền |
| `SQLiteProvider.resources` | `identity` | `ResourceBinding` giữ identity/version/table/columns; provider từ chối map trùng identity và kiểm `binding.version == request.definition.version` khi fetch/resolve ([`adapter.py`](../../../src/codology/adapters/sqlite/provider.py)) |
| `bind_action(published, deployment, DefinitionKey)` | cặp identity + version | Tra `published.lookup(action.identity, action.version)`; `Enlistment.resource`, `DelegationGrant.caller`/`call` là **chuỗi identity** ([`binding.py`](../../../src/codology/binding.py)) |
| `ArtifactRevision` | identity + version + kind + digest | Digest SHA-256 trên bytes source module; `Value` anonymous không có identity bền nên không được pin ([`manifest.py`](../../../src/codology/model/manifest.py)) |

Hệ quả: mọi thứ consumer dùng để tra cứu và tham chiếu đều bám `identity`/`version`, không bám class. Nhưng có **ba chỗ** còn phụ thuộc host name, cần nêu đúng thay vì tuyên bố tuyệt đối:

1. Namespace của Link dựng từ `declaration.__name__` **và** từ identity; annotation forward dạng chuỗi `"Budget"` phụ thuộc tên class, còn `"finance.budget"` phụ thuộc identity ([`linking.py`](../../../src/codology/model/linking.py)).
2. Thông điệp lỗi Load/Link dùng `__qualname__` của declaration; đổi tên class đổi text lỗi nhưng không đổi mã lỗi hay field.
3. `Module.exports` khai bằng class; đổi tên class phải cập nhật danh sách export, dù identity không đổi.

## 3. Quy tắc logical ID và version

### 3.1 Identity string và ownership: owner-selected contract

**Owner decision (T10-D1, S9-T01):** giữ nguyên contract source hiện tại: identity là chuỗi tường minh không rỗng. Không thêm grammar ký tự/segment hay ràng buộc identity phải có tiền tố bằng `Module.identity`. Xác định namespace/owner bằng metadata sở hữu module và `exports`, không parse owner từ chuỗi identity. Identity và version tách biệt; lookup chính xác theo `(identity, version)`, không `latest`/fallback. Identity không phụ thuộc tên class, file, table hay physical column.

**Provenance:** owner chọn qua form S9-T01; Main relay quyết định trong attempt này. Không có session URI ổn định đã xác minh. Tính tương thích được nêu là tradeoff; không ghi thêm lý do chưa được xác nhận. Quyết định này không duyệt SemVer validation, nhiều version đồng thời, alias/tombstone hay các D1–D8 khác.

| Concern | Hiện trạng | Contract được chọn | Evidence cần ở T02 |
| --- | --- | --- | --- |
| Grammar identity | Declaration chỉ yêu cầu chuỗi tường minh không rỗng; không kiểm charset/segment | Giữ behavior đó; không enforce `<domain>.<snake_name>` hoặc module-prefix | Empty/whitespace-only bị từ chối; non-empty ngoài grammar đề xuất (ví dụ `legacy:purchase-order`) được tra đúng |
| Namespace/ownership | Owner là module metadata; cross-module reference cần export; không kiểm identity prefix | Xác minh metadata owner/export; không suy owner từ chuỗi ID | ID không có tiền tố giống module vẫn hợp lệ nếu owner/export metadata đúng; sai owner hoặc thiếu export bị từ chối |
| Identity và host/storage names | Identity/version là trường tường minh; binding chứa physical table/column riêng | Rename class/file/table/column không đổi logical identity hay lookup key | Cùng identity/version sau rename vẫn lookup/ref/dependency đúng; mapping vật lý đổi riêng |
| Version | Lookup exact `(identity, version)`, hiện không có `latest`; SemVer không kiểm ở Load | Giữ exact version/no fallback; T10-D2 về grammar/validation SemVer vẫn pending | Thiếu/sai version không fallback sang version khác; không suy multi-version trong một load set |

### 3.2 Version: bốn nghĩa phải tách

| Version | Nơi sống | Nghĩa | Không phải |
| --- | --- | --- | --- |
| Definition version | `Declaration.version` | Phiên bản contract của definition; một phần của `DefinitionKey` | Instance revision; module version |
| Module version | `Module.version` | Phiên bản nhóm sở hữu; không tự lan sang definition hay export | Version của từng definition trong module |
| Instance revision | `instance_version` trên row/ref | Revision trạng thái của instance, adapter tăng khi ghi (C04/T8) | Definition version; lịch sử state |
| Artifact revision/digest | `ArtifactRevision` trong manifest | Pin byte source của revision đã chạy | Version label; intent fingerprint |

**Quy tắc hiện trạng (đã có bằng chứng):**

- Lookup luôn cần **cặp** `(identity, version)`; không có `latest`, không fallback. `UnknownDefinition` nêu các version sẵn có của identity.
- Version là trường riêng; identity không chứa version. `DefinitionKey` là `(identity, version)` và là handle duy nhất đi qua snapshot/ref/binding/manifest.
- Cùng một identity với **hai version khác nhau trong cùng một load set bị từ chối** (`DuplicateIdentity`): `LoadedDeclarations.definitions` key theo identity, và test hiện có dùng đúng ca này (`tests/test_loading.py::test_load_rejects_duplicate_identity_with_both_owners` với `version="2.0.0"` so với bản `1.x`). `Snapshot` có cấu trúc `versions` để liệt kê nhiều version, nhưng dữ liệu đó chỉ có thể đến từ các lần publish khác nhau, không phải một load set.
- Version không được validate SemVer ở Load. Phân loại PATCH/MINOR/MAJOR và semantic diff là hợp đồng [evolution §2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) và C11/T19; chưa có tooling.
- `Value` anonymous không có identity/version bền: dùng làm property type được, không lookup/ref/pin được.

**Hệ quả compat cần owner quyết định:** vì một load set không thể chứa hai version của cùng identity và provider cũng từ chối map trùng identity, hiện **không có cách phục vụ đồng thời `1.0.0` và `1.1.0`** của một definition trong một tiến trình. Đây là giới hạn của cơ chế hiện tại, không phải tuyên bố rằng multi-version là non-goal.

### 3.3 Ownership và export

| Quy tắc | Hiện trạng | Hệ quả |
| --- | --- | --- |
| Mặc định nội bộ; `exports` là ngoại lệ duy nhất | Có; không có cờ `private`/`public` | Thêm definition nội bộ không đổi contract consumer |
| Cross-module reference chỉ hợp lệ khi đích nằm trong `exports` của owner | Có, kiểm ở Link cho mọi cạnh khai báo | Vi phạm → `NotExported` kèm module/identity/field |
| Cùng owner thì không cần export | Có (`target.owner == item.owner`) | Tách file trong cùng module không phá reference |
| Export theo identity, không theo class | Có (`Module.is_exported` so identity) | Đổi tên class + cập nhật `exports` giữ nguyên hiệu lực |
| Export không cấp quyền | Có; grant/permission quyết định ở query/invoke (T3) | Export một Action không cho ai chạy nó |
| Identity-less `Value` không export được | Có: `exports` từ chối entry không có identity | `Value` cấu trúc đi qua property type, không qua export |
| Đổi owner = đổi `target_owner` của mọi cạnh phụ thuộc | Có: `Dependency.target_owner` là module identity | Là thay đổi contract, không phải refactor nội bộ |

## 4. Bốn ca nghiệm thu

<a id="host-rename"></a>

### 4.1 Case A — host rename giữ public lookup/ref/dependency

**Định nghĩa host rename:** đổi tên class, đổi tên/move file, đổi tên class `Module`, đổi tên bảng/cột vật lý, đổi display/doc — **không** đổi `identity`, `version` hay semantics.

| Bước | Hành vi mong đợi | Bằng chứng hiện trạng | Hợp đồng S9/S10 |
| --- | --- | --- | --- |
| H1 — public lookup | `snapshot.lookup(identity, version)` trả entry tương đương trước/sau rename | **Local:** `tests/test_snapshot.py::test_host_class_rename_keeps_identity_and_lookup` so `entries.keys()` và toàn bộ `SnapshotEntry` (gồm `dependencies`, `owner`, `kind`) | Lặp trên snapshot build từ CI thật; ghi identity set |
| H2 — ref | `VersionedRef` cũ vẫn mang `DefinitionKey` cũ; resolve theo grant hiện hành không phụ thuộc class | **Static:** ref dựng từ `row.definition`; adapter chỉ đọc identity/version | Ca ref sống qua rename host, kèm kiểm grant |
| H3 — dependency | `SnapshotEntry.dependencies` giữ `target_identity`/`target_version`/`target_owner` | **Local:** H1 so cả entry nên dependency bằng nhau; integration test kiểm cạnh `(field, target identity)` | Ca dependency sau rename class/module; `target_owner` không đổi |
| H4 — export | `Module.exports` cập nhật class mới; `is_exported` vẫn đúng theo identity | **Local:** H1 dựng `RenamedFinance` với export mới | Ca quên cập nhật export → `NotExported` (âm tính) |
| H5 — forward reference | Tham chiếu viết bằng identity (`"finance.budget"`, `Link["..."]`) không đổi; tham chiếu viết bằng tên class phải sửa theo tên mới | **Local:** `test_link_resolves_exported_cross_module_calls_and_forward_references` (identity string), `tests/test_linking.py::test_ambiguous_host_name_requires_a_full_identity` (tên class trùng) | Khuyến nghị identity string cho mọi tham chiếu liên module; kiểm lint/author guide |
| H6 — physical mapping | Đổi bảng/cột chỉ là `ResourceBinding` mới cùng identity/version; declaration không đổi | **Static:** `ResourceBinding(identity, version, table, ...)`; ví dụ [`wiring.py`](../../../examples/atomic_approval/wiring.py) tách `DefinitionKey` khỏi tên bảng | Fixture S8/S9 đổi table name, giữ identity; cùng declaration/handler |
| H7 — artifact/manifest | Digest là SHA-256 trên bytes source module (chuẩn hóa line ending); đổi tên class trong file đổi digest, đổi tên file mà giữ bytes thì digest giữ nguyên; pin giữ identity/version/kind | **Local:** `test_digest_covers_the_loaded_source_bytes`, `test_digest_normalizes_line_endings`; `test_resolution_skips_a_host_set_whose_composition_changed_the_child` | Publish PATCH kèm digest mới (T19); pending giữ revision cũ fail closed nếu thiếu |

**Kết luận Case A:** rename host **an toàn** cho lookup/ref/dependency/export/ref-vật lý khi identity giữ nguyên, với hai điều kiện bắt buộc: (a) `exports` được cập nhật theo class mới; (b) mọi forward reference dùng tên class được cập nhật hoặc chuyển sang identity string. Điều kiện (b) hiện chỉ được phát hiện ở Link (`UnresolvedReference`/`NotExported`), không có kiểm tra tĩnh riêng — đây là gap được ghi ở T10-D5.

**Fixture F-C03-HOST-RENAME** (đặc tả, chưa chạy mới): dựng `ReserveBudget`/`Finance` gốc, snapshot; dựng lại với class đổi tên `RenamedReserveBudget`/`RenamedFinance`, giữ `identity="finance.reserve_budget"`, `version="1.0.0"`; assert H1–H5. Kỳ vọng: entries và lookup bằng nhau, `versions_of` như cũ, không lỗi Load/Link. Phần H6–H7 thuộc fixture S8/S10.

<a id="duplicate-identity"></a>

### 4.2 Case B — duplicate identity

| Ca | Kích hoạt | Kết quả hiện trạng | Bằng chứng |
| --- | --- | --- | --- |
| B1 — cùng identity ở hai module | Hai definition cùng `identity` | `DuplicateIdentity` ở Load; mang `module`, `identity`, `field="identity"`, `declaration`, `conflicting_module`, `conflicting_declaration` | **Local:** `test_load_rejects_duplicate_identity_with_both_owners`; integration `test_duplicate_identity_is_rejected_at_load_with_both_declarations` |
| B2 — cùng identity, **hai version khác nhau** | Bản `1.1.0` và legacy `2.0.0` trong cùng load set | Vẫn `DuplicateIdentity`; **không** được coi là hai phiên bản hợp lệ | **Local:** chính test B1 dùng version `2.0.0` |
| B3 — cùng identity, cùng module | Hai definition trong một nhóm | `DuplicateIdentity` (nhánh `definitions` index) | **Local:** cùng test B1/B2 đi qua nhánh này |
| B4 — cùng tên class, identity khác | Hai class `Budget` ở hai module | Load thành công; hai identity riêng; forward reference bằng tên class trở nên ambiguous → `UnresolvedReference` đòi full identity | **Local:** `test_load_never_derives_identity_from_host_class_name`; `test_ambiguous_host_name_requires_a_full_identity` |
| B5 — identity rỗng/blank | `identity=""` hoặc whitespace | `DeclarationError` ngay khi tạo class với loại bắt buộc identity; `Value` anonymous nếu bỏ hẳn | **Static:** `_require_text`; `_freeze` |
| B6 — hai class `Module` cùng module identity | Hai Module class cùng `identity` | `DuplicateIdentity` với module identity, trước khi index definition | **Static:** `loading.load` nhánh `owner is not module` |
| B7 — một class thuộc hai module | Cùng declaration trong hai nhóm | `LoadError` `field="owner"` | **Local:** `test_load_rejects_a_definition_claimed_by_two_modules` |
| B8 — hai `ResourceBinding` cùng identity | Provider nhận hai binding (kể cả khác version) | `ValueError` "resource ... is mapped twice" | **Static:** `SQLiteProvider.__init__` |
| B9 — duplicate trong snapshot | Hai entry cùng `DefinitionKey` | Không xảy ra được: snapshot build từ load set đã unique identity | **Static:** `Snapshot.entries` |

**Quy tắc C03 rút ra:** identity là duy nhất trong toàn bộ load set, **xuyên version**; version không phải cách hợp lệ để khai hai bản của cùng identity. Muốn phục vụ nhiều version đồng thời phải có cơ chế mới (T10-D3), và hiện tại câu trả lời trung thực là "không hỗ trợ".

**Fixture F-C03-DUPLICATE** (D1–D8 tương ứng B1–B8): mỗi ca assert đúng lớp lỗi và các trường chẩn đoán; ca B2 là ca compat quan trọng nhất vì nó phân biệt "trùng identity" với "hai phiên bản".

<a id="unexported"></a>

### 4.3 Case C — cross-module unexported

| Ca | Kích hoạt | Kết quả hiện trạng | Bằng chứng |
| --- | --- | --- | --- |
| U1 — reference tới Action không export | Module khác `calls`/`reads`/`ObjectRef` tới definition không nằm trong `exports` | `NotExported` ở Link; mang `module`, `identity` (của definition đang link), `field` | **Local:** `tests/test_linking.py::test_unexported_finance_action_is_rejected_at_link`; integration `test_missing_export_is_rejected_at_link_for_the_call_edge` |
| U2 — cùng owner | Definition cùng module tham chiếu nhau, không export | Hợp lệ (`target.owner == item.owner`) | **Local:** model Procurement tự tham chiếu `PurchaseOrder` |
| U3 — forward name không bypass export | Viết bằng tên class hoặc identity string | Vẫn resolve target rồi kiểm export; vi phạm → `NotExported` | **Local:** U1 dùng identity string `"finance.reserve_budget"` |
| U4 — bỏ khỏi `exports` | Xoá entry khỏi `exports` | Link fail ngay ở cạnh còn tham chiếu | **Local:** U1 |
| U5 — `Value` anonymous cấp liên module | Finance dùng `Money` cấu trúc của Procurement làm property type | **Được phép**: `_check_export` bỏ qua target `identity is None` | **Local:** `tests/test_linking.py` cạnh `("params.amount", None)`; `Budget` của Finance dùng `Money` |
| U6 — export nhưng thiếu quyền | Gọi Action đã export khi thiếu grant/permission | Export không cấp quyền; query/invoke từ chối theo T3 | **Local:** test invoke/query deny (không phải ca identity) |
| U7 — snapshot chứa definition nội bộ | `snapshot` publish mọi definition có identity | Có: `snapshot` lặp `all_definitions`, không lọc `exports` | **Static:** `snapshot()`; F02 external introspection chưa có nên chưa có policy che nội bộ |

**Điểm cần phát biểu chính xác:** comment trong `_check_export` nói `Value` không identity "cannot be named across modules", nhưng code hiện **cho phép** dùng nó làm property type ở module khác, và test đang dựa vào hành vi đó. Đây là **ranh giới identity** (không có identity thì không export/pin/lookup được) chứ không phải lỗi export; tài liệu giữ hành vi hiện tại và nêu quyết định T10-D5 để owner xác nhận hoặc siết lại.

**Fixture F-C03-UNEXPORTED** (U1–U7): U1/U4 kỳ vọng `NotExported` với `field` đúng; U2/U3/U5 kỳ vọng link thành công; U6 kỳ vọng deny ở invoke; U7 kỳ vọng entry nội bộ có mặt trong snapshot và ghi rõ đây **không** phải bề mặt introspection công khai.

<a id="id-rename"></a>

### 4.4 Case D — rename logical ID và đối chiếu compat

**Phân loại:** đổi `identity` = xoá definition cũ + thêm definition mới; theo [bảng SemVer](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) dòng 12 đây là **MAJOR**, kèm migration note. Đổi tên host giữ identity là **PATCH** (dòng 2) và không nằm trong case này.

| Bước | Kích hoạt | Kết quả mong đợi/quan sát được | Trạng thái |
| --- | --- | --- | --- |
| R1 — lookup cũ | `lookup(old_identity, version)` sau rename | `UnknownDefinition`; `available` rỗng cho identity cũ (hoặc chỉ các version cũ nếu còn publish) | **Static:** `Snapshot.lookup` |
| R2 — lookup mới | `lookup(new_identity, version)` | Trả entry mới; `owner`/`kind`/`dependencies` như khai báo mới | **Static** |
| R3 — ref cũ | `ctx.resolve(old_ref)` trong execution mới | `InvokeDenied` "no current read grant covers this ref's definition" vì `grants` key theo `DefinitionKey`; không có fallback theo identity | **Static:** `engine._resolve_scoped` |
| R4 — query/grant cũ | `ReadGrant` cầm `DefinitionKey` cũ | `_authorize` từ chối (`grant.definition != from_`); provider còn kiểm `binding.version` | **Static** |
| R5 — binding/deployment cũ | `bind_action` với `DefinitionKey` cũ | `UnknownDefinition` trước khi lập plan; `Enlistment.resource`/`DelegationGrant.caller` cũ không khớp identity mới | **Static:** `binding.bind_action` |
| R6 — manifest đã pin | Pending execution ghim revision identity cũ | Resolution fail closed trước logic (`test_missing_root_artifact_is_rejected_before_logic`); không resume mù, không chạy bản mới thay bản ghim | **Local** cho cơ chế pin; ca rename là **hợp đồng S10** |
| R7 — dependent đã khai báo | Consumer `calls`/`reads`/`links` dùng identity cũ | `UnresolvedReference` ở Link tới khi cập nhật; `Dependency` cũ biến mất khỏi entry mới | **Local:** `test_typo_in_call_fails_at_link_with_module_identity_and_field` cho hình dạng lỗi |
| R8 — consumer ngoài graph | SDK/CLI/dashboard sinh từ identity cũ | Không quan sát được từ registry; phải liệt kê tường minh và công bố migration note | **Chưa chứng minh** (T19) |

**Những gì chưa có (không được giả định):**

- Không có alias/redirect bảng ánh xạ identity cũ → mới; không có "rename shim" để consumer cũ tiếp tục tra được.
- Không có phục vụ đồng thời hai identity/version trong một load set (B2) hay một provider (B8).
- Không có lịch sử identity, không có tombstone registry, không có deprecation window cho identity; `Identity` đã xoá chỉ còn trong manifest/artifact đã pin.
- Không có kiểm tra "identity chưa từng publish" khi build; nên tái dùng identity cho nghĩa khác hiện không bị chặn ở static layer.

**Quy tắc compat đề xuất:**

1. Không đổi identity khi semantics không đổi; đổi tên hiển thị/class/file là đủ.
2. Khi buộc phải đổi identity: MAJOR, migration note, inventory dependent đã khai báo, danh sách consumer ngoài graph, và kế hoạch cho execution đang pending/ref cũ.
3. Không tái dùng identity cũ cho nghĩa mới; coi identity đã publish là bất biến vĩnh viễn.
4. Alias/redirect (nếu owner chọn) là cơ chế mới, cần hợp đồng riêng và compat test; không được làm mờ việc "definition cũ không còn".

**Fixture F-C03-ID-RENAME** (R1–R8): dựng graph có definition A; publish snapshot; "rename" thành B (identity mới, cùng shape); chạy R1–R7 và ghi kết quả. Phần R1–R5/R7 là hành vi suy ra từ source (chưa chạy thành test rename); R6 thuộc S10 với artifact/manifest thật.

## 5. Bảng tổng hợp quy tắc C03

<a id="bang-quy-tac"></a>

| ID | Quy tắc | Hiện trạng | Đề xuất | Ai enforce | Sprint |
| --- | --- | --- | --- | --- | --- |
| C03-R1 | Identity/version tường minh, không suy từ class/file/table/column | Enforced | Giữ; T10-D1 xác nhận identity không phụ thuộc host/storage names | Declaration metaclass, Load | S9 |
| C03-R2 | Identity là chuỗi không rỗng, không thêm syntax hoặc module-prefix rule | Enforced cho non-empty string | Owner chọn giữ behavior hiện tại; namespace/owner qua metadata | Declaration, module metadata, Link | S9 |
| C03-R3 | Version là trường riêng; lookup đúng cặp, không `latest` | Enforced | Owner xác nhận exact-version/no-fallback; SemVer validation vẫn chờ T10-D2 | Snapshot/binding | S9 |
| C03-R4 | Identity duy nhất toàn load set, xuyên version | Enforced | Giữ; tách "coexistence nhiều version" thành cơ chế riêng (T10-D3) | Load | S9–S10 |
| C03-R5 | Owner = module identity, một owner duy nhất | Enforced | Giữ | Load | S9 |
| C03-R6 | Export theo identity; mặc định nội bộ | Enforced | Giữ; xác nhận `Value` anonymous được dùng làm property type liên module (T10-D5) | Link | S9 |
| C03-R7 | Export không cấp quyền | Enforced (T3) | Giữ; nhắc lại trong author guide | Engine/query | S9 |
| C03-R8 | Rename host giữ identity không đổi lookup/ref/dependency | Local một phần | Fixture S9 trên graph thật | Load/Link/Snapshot | S9 |
| C03-R9 | Đổi identity là MAJOR, cần migration + dependent inventory | Contract design | Enforce ở pipeline publish khi có | Publish/CI | S10 |
| C03-R10 | Không tái dùng identity đã publish; không alias ngầm | Không kiểm | Cần sổ identity hoặc quyết định alias tường minh | Publish/CI | S10 |

## 6. Quyết định owner cần chốt cho C03

T10-D1 đã có disposition owner như ghi dưới đây; T10-D2–D8 vẫn là đề xuất chờ owner. Không mục nào khác tự thành approval hay dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trạng thái | Vì sao cần trước S9/S10 | Không được suy ra |
| --- | --- | --- | --- | --- |
| T10-D1 | Grammar identity và quan hệ namespace ↔ owner | **Owner chọn:** giữ chuỗi identity tường minh không rỗng như source hiện tại; không ép `<domain>.<snake_name>` hay prefix khớp module. Xác minh owner/namespace bằng metadata; dùng exact `(identity, version)`, không `latest`. Identity độc lập class/file/table/column. | Chốt đầu vào identity cho T02; provenance là lựa chọn owner qua form S9-T01, do Main relay; không có session URI ổn định. Compatibility là tradeoff được nêu, không suy thêm lý do. | Không duyệt SemVer validation (T10-D2), multi-version serving (T10-D3), alias/tombstone (T10-D4/D8), hay D1–D8 khác |
| T10-D2 | Grammar/validation version và nơi kiểm SemVer | Version là SemVer; validate ở pipeline publish, không ở Load runtime | Tránh đổi hành vi load của consumer hiện có | Số version hiện tại là SemVer đã kiểm |
| T10-D3 | Có phục vụ đồng thời nhiều version của một identity không, và bằng cơ chế gì | Hiện không; đề xuất nghiên cứu registry/snapshot đa version thay vì nới Load | S10 cần compat consumer cũ song song bản mới | Thêm key `(identity, version)` vào Load là đủ |
| T10-D4 | Chính sách đổi identity: alias/redirect hay cắt MAJOR | Đề xuất cắt MAJOR + migration note; alias là lựa chọn riêng có hợp đồng | Quyết định compat program S10 | Đã có alias hoặc deprecation window |
| T10-D5 | `Value` anonymous cấp liên module và kiểm forward reference | Giữ hành vi hiện tại (property type được phép); khuyến nghị identity string cho tham chiếu; cấm export entry không identity | Link phải ổn định trước S9 | Comment "cannot be named" đang được enforce |
| T10-D6 | Tên consumer-facing (SDK/CLI/MCP) sinh từ identity | Bắt buộc sinh từ identity; host name chỉ nội bộ | Host rename phải là PATCH thật sự | Tên class là nguồn tên công khai |
| T10-D7 | Owner/export của definition nội bộ trong snapshot/introspection | Hiện publish tất cả; đề xuất giữ static, tách policy introspection ở S10 | F02 external introspection cần ranh giới | Snapshot đã là bề mặt introspection có phân quyền |
| T10-D8 | Có sổ identity đã publish/tombstone hay không | Đề xuất có khi pipeline publish hình thành | Chặn tái dùng identity cho nghĩa khác | Static layer hiện chặn được |

Các quyết định T1-D1/D2/D5, T3-D1/D5, T4-D5/D6, T8-D1–D7, T9-D1–D8 vẫn thuộc task tương ứng; tài liệu này không thay thế. C03 **không** quyết định shape `ObjectRef` wire (T12), canonical key (T11) hay migration kỹ thuật (T19).

## 7. Tự đối chiếu tiêu chí S7-T10

| Tiêu chí S7-T10 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Quy tắc logical ID/version | §2.1, §3.1, §3.2, §5, §6 | T10-D1 owner chọn identity không grammar, metadata ownership và exact version/no fallback; SemVer validation vẫn pending ở T10-D2; không phải runtime PASS |
| Namespace/owner/export độc lập với class/file/table | §2.2, §3.1, §3.3, C03-R5/R6 | Owner/export kiểm bằng metadata; identity prefix không phải quy tắc; fixture T02/S9 cần chứng minh |
| Case rename host giữ public lookup/ref/dependency | §4.1 (H1–H7), F-C03-HOST-RENAME | Lookup/dependency có Local test; ref/physical/manifest là hợp đồng S9/S10 |
| Case duplicate identity | §4.2 (B1–B9), F-C03-DUPLICATE | Local cho B1–B4/B7; B2 là ca compat trọng tâm |
| Case cross-module unexported | §4.3 (U1–U7), F-C03-UNEXPORTED | Local cho `NotExported`; U5/U7 nêu đúng hành vi thay vì lặp lại comment |
| Case rename logical ID đối chiếu compat | §4.4 (R1–R8), F-C03-ID-RENAME | R1–R5/R7 suy ra từ source; R6/R8 là hợp đồng S10 |
| Tách hiện trạng khỏi hợp đồng tương lai và quyết định owner | §1.1, cột trạng thái ở §4, §6 | Tuân thủ; không ca S9/S10 nào được ghi là đã chạy |
| Không hạ C-ID khỏi mục tiêu, không implementation/release claim | §1.3, §9 | C03 giữ là nền tảng; không PASS |

## 8. Bằng chứng Local cho hợp đồng identity

Các ca dưới đây đã được chạy trên graph in-process trong repository, không phải trên consumer ngoài graph hay backend khác:

| Ca | Bằng chứng | Quan sát |
| --- | --- | --- |
| Identity ngoài grammar đề xuất, owner và export theo metadata | [test_definition_identity.py](../../../tests/test_definition_identity.py) | ID dạng `legacy:purchase-order/2024` load/link/snapshot được; owner là module đã khai, cạnh `reads` mang đúng identity/version/owner; definition không export bị `NotExported` ở Link; identity rỗng/khoảng trắng và version khoảng trắng bị `DeclarationError` lúc khai báo. |
| Rename host, file và bảng vật lý | cùng test ở trên và [test_manifest.py](../../../tests/test_manifest.py) | Đổi tên class declaration và module mà giữ identity/version thì toàn bộ `SnapshotEntry` và dependency bằng nhau; đổi tên file mà giữ bytes thì manifest/root digest và pin như cũ; `ResourceBinding` đổi `table` nhưng identity/version và key tra cứu không đổi. |
| Trùng identity, sai/thiếu version, hai version | [test_loading.py](../../../tests/test_loading.py), [test_snapshot.py](../../../tests/test_snapshot.py), [test_manifest.py](../../../tests/test_manifest.py), [test_definition_identity.py](../../../tests/test_definition_identity.py) | Cùng identity dù khác version trong một load set bị `DuplicateIdentity` ở Load; `lookup` sai/thiếu version nêu các version có sẵn và không trả bản khác; khi host giữ hai revision set, manifest chọn đúng bản đã ghim, trong đó cùng identity có hai version. |

Phần còn lại của §4 vẫn là đặc tả hoặc hợp đồng chưa chạy: ref sống qua rename có grant, introspection/phân quyền, migration và consumer ngoài graph tiếp tục nằm ngoài bằng chứng Local này.

## 9. Non-claims và liên kết

**Non-claims**

- Chưa có grammar validator cho identity/version, alias/redirect, multi-version serving, publish registry hay deprecation window được cài đặt hoặc chứng minh trong Sprint 7. Owner đã chọn identity flexible (chuỗi không rỗng) cho T10-D1; SemVer validation, aliases và multi-version vẫn chưa chọn/chưa được cài đặt.
- Các fixture §4 là đặc tả; §8 ghi những ca đã có bằng chứng Local bổ sung. H1, H4, B1–B5, B7, U1–U5 và R7 có bằng chứng Local; H2/H6, B6/B8/B9, R1–R5 là đọc mã (Static) hoặc được §8 bao phủ ở dạng in-process; H3/H5, H7, R6, R8 vẫn là hợp đồng S9/S10.
- Không tuyên bố host rename đã được chứng minh trên consumer ngoài graph, SDK sinh tự động hay dữ liệu đã migrate; đây là phần "chưa quan sát được" của [evolution §2.4](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning).
- T10-D1 có owner disposition theo S9-T01; T10-D2–D8 vẫn là đề xuất. Không có ngưỡng số hay lựa chọn công nghệ chưa duyệt được dùng để đánh fail task khác.
- Không sửa trạng thái plan, không commit/push/checkpoint; không đánh PASS cho C03, F01/F02/F12, runtime, production hay release.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận sẵn sàng F/C](../../product-readiness.md#ma-tran-core-ontology)
- [Profile sản phẩm](product-scope-profile.md) · [Mô hình tin cậy](trust-model.md) · [Object model](object-model.md) · [Property/type/metadata](property-metadata-model.md) · [Chính sách chất lượng](quality-compatibility-policy.md)
- [Meta-model §§19–20](../05-ontology-meta-model.md#sec-19) · [Developer Contract §2.1–2.3](developer-contract.md) · [Consumer Contract §2](consumer-contract.md) · [Evolution & Cross-Domain §2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning)
- Source: [primitives](../../../src/codology/declarations/primitives.py) · [behavior](../../../src/codology/declarations/behavior.py) · [loading](../../../src/codology/model/loading.py) · [linking](../../../src/codology/model/linking.py) · [snapshot](../../../src/codology/model/snapshot.py) · [query](../../../src/codology/read/query.py) · [adapter](../../../src/codology/adapters/sqlite/provider.py) · [binding](../../../src/codology/binding.py) · [manifest](../../../src/codology/model/manifest.py)
- Test: [loading](../../../tests/test_loading.py) · [linking](../../../tests/test_linking.py) · [snapshot](../../../tests/test_snapshot.py) · [integration](../../../tests/test_procurement_finance_integration.py) · [manifest](../../../tests/test_manifest.py)
- Ví dụ: [wiring SQLite](../../../examples/atomic_approval/wiring.py) · Worker record: [S7-T10](../../../artifacts/sprint-7/s7-t10-worker.md)
