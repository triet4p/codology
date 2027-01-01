# Semantic diff và phân loại tương thích

[← Validate và preflight](author-validation.md) · [Bộ fixture test](author-test-kit.md) · [Profile và tương thích](profile-compatibility.md) · [Chạy kiểm tra](testing.md)

`diff_revisions()` là bề mặt author **experimental, in-process Python**. Nó so hai revision đã validate tĩnh, và khi có thì so cả binding đã preflight, rồi phân loại khác biệt **quan sát được** — gồm shape `Interface`, membership `Composition` và pin `dependency` của `Function`. Đây là metadata diff, không phải chứng nhận tương thích, không chạy consumer, không đọc quyền hay dữ liệu, và không thay migration/deploy rehearsal.

## Ghép hai revision đã xác minh

```python
from codology import (
    Capability,
    Provider,
    validate_modules,
)
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.value_codec import StorageProfile
from codology.author.diff import RevisionSide, diff_revisions

provider = Provider("compat-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION}))
before = validate_modules(*before_groups)
after = validate_modules(*after_groups)
if not before.ok or not after.ok:
    raise SystemExit("fix static diagnostics before diffing")

before_host = HostPreflight(StorageProfile.SQLITE, before_database, before_bindings, provider)
after_host = HostPreflight(StorageProfile.SQLITE, after_database, after_bindings, provider)
before_report = preflight_binding(before, before_host)
after_report = preflight_binding(after, after_host)

diff = diff_revisions(
    RevisionSide("B1", before, before_bindings, before_report),
    RevisionSide("B2", after, after_bindings, after_report),
)
for change in diff.changes:
    print(change.impact.value, change.kind.value, change.identity, change.reason)
```

`RevisionSide` chỉ nhận snapshot đã qua Load → Link → Snapshot. Nếu truyền `bindings`, phải kèm `PreflightReport` thành công cho **đúng** bộ binding đó; mapping chưa preflight bị từ chối bằng `DiffRefused`. Refusal nêu phase/code hoặc identity của revision, không mở backend và không lộ row, secret hay đường dẫn tuyệt đối.

Có thể bỏ `bindings` để chỉ so declaration. Khi đó kết quả ghi rõ mapping/deployment chưa được so; không được đọc là đã kiểm binding.

## Shared contract: shape, membership và Function pin

Bề mặt này chỉ đọc field spec đã khai và cạnh đã publish trong snapshot. Nó so `identity@version`, không so tên class Python, thứ tự khai `members`/`implements` hay tên bảng/cột. Khi có binding đã preflight, remap vật lý được báo riêng; khi không có binding, mapping không được coi là đã kiểm.

| Ca shared contract | Kết quả diff | Ý nghĩa với consumer pin cũ |
| --- | --- | --- |
| Đảo thứ tự `members`/`implements` hoặc đổi tên class vật lý, giữ identity/version/key | Không có change membership hay shape; `impact=None` nếu không có change khác | Cùng một contract pin; không có revision mới từ thứ tự hay tên Python. |
| Thêm, bớt, thay member hoặc chuyển member sang version khác | `MEMBER_ADDED`/`MEMBER_REMOVED`/`MEMBER_REPLACED`/`MEMBER_VERSION_MOVED` + `MEMBERSHIP_FINGERPRINT`, **BREAKING** | Tập hàng, thứ tự toàn cục và count của pin cũ có thể đổi; pin cũ không tự mở rộng theo member mới. |
| Đổi contract mà `Composition` pin, hoặc đổi required/nullable/type/unit của field chung | `CONTRACT_PIN` hoặc `CONTRACT_FIELD_*`, **BREAKING** (field optional mới là **MINOR** nhưng không chứng minh reader cũ đọc được) | Shape và closure của pin cũ không bị ghi đè; cần artifact cũ hoặc từ chối, không retarget. |
| Đổi `Function.dependency` tới `Composition` khác | `COMPOSITION_DEPENDENCY`, **BREAKING**; một cạnh `dependency` duy nhất | Không mở rộng thành `reads`/`writes` trên từng member và không fallback `latest`. |
| Chỉ đổi table/cột/key/tenant/scope đã preflight, giữ declaration | `BINDING_*`, **DEPLOYMENT** (Currency/schema-side link là **BREAKING** riêng) | Remap cần DDL/migration và mapping version mới; không phải thay đổi contract hay membership. |

Đây không phải B1/B2 rollout: tool không đổi default, không publish artifact, không migrate dữ liệu/ref/cursor và không chạy consumer cũ. Mỗi pin là một tập exact riêng; `SemanticDiff.certifies_compatibility` luôn `False`.

## Đọc kết quả

Mỗi `Change` có `kind`, `impact`, `identity`, `version`, `field`, `before`, `after`, `reason` và cờ `security` riêng. `semantic_diff.impact` là mức cao nhất đã quan sát; không có thuộc tính hay method nào trả “compatible”. `SemanticDiff.certifies_compatibility` luôn là `False`.

| Impact | Nghĩa hẹp trong tool | Không được suy ra |
| --- | --- | --- |
| **PATCH** | Public contract không đổi trong graph/declaration, nhưng bytes module đổi hoặc chỉ thêm bề mặt nội bộ. | Handler đã chạy đúng, consumer ngoài graph không bị ảnh hưởng, hay artifact đã được publish. |
| **MINOR** | Chỉ cộng bề mặt (export mới, property nullable, Link nội bộ) và không thấy lời gọi cũ bị đổi trong graph đã khai. | Consumer cũ đã được chạy; grant, binding, dữ liệu hay backend mới đã sẵn sàng. |
| **DEPLOYMENT** | Definition giữ nguyên nhưng mapping vật lý/bảng/cột/key/tenant/scope/FK đổi; cần DDL, migration và mapping version mới. | Migration đã chạy đúng, dữ liệu/ref cũ đã đối chiếu, hay rollback đã được chứng minh. |
| **BREAKING** | Một lời gọi/đọc/ghi cũ có thể nhận shape, quyết định quyền, kết quả hoặc lỗi khác; hoặc một giá trị từng hợp lệ nay bị từ chối. | Đây là kết luận release; việc migrate/deprecation do owner và rehearsal quyết định. |
| **UNKNOWN** | Không kết luận được từ metadata tĩnh: mở traversal phụ thuộc grant, bytes không đọc được, hoặc path walk hết budget. | Không phải “an toàn”; cần kiểm riêng trước khi tuyên bố bất cứ điều gì. |

`security=True` là **cờ rà soát**, thường gắn với permission/approval/commitRequirement/effect, key, Link target/cardinality/visibility, currency/unit hoặc tenant/scope. Cờ này không thay thế quyết định bảo mật và không tự nâng loại thay đổi.

## Fixture đã kiểm

Mỗi dòng là một fixture chạy riêng trong `tests/test_author_diff.py`; cột cuối là kết quả diff quan sát được, không phải kết quả consumer.

| Ca | Thay đổi | Kết quả diff |
| --- | --- | --- |
| Rename host | Đổi tên class/file, giữ identity/version/export/Link/approval | **PATCH** `artifact_bytes` cho từng definition; không có thay đổi contract; cảnh báo `version_reused` vì bytes đổi mà version giữ nguyên. |
| Additive | Thêm property `str \| None`, export mới và definition nội bộ | **MINOR** cho nullable property/export; definition nội bộ là **PATCH**; không coi default Python là default contract. |
| Tham số optional | Thêm `note: str = ""` vào Action, handler cũng có default | **BREAKING** `parameter_added` trong hiện trạng: engine so đúng tập tên tham số; default Python không làm lời gọi cũ hợp lệ. |
| Breaking cơ bản | Đổi `str → int`, thêm property bắt buộc, đổi `keyType`, Link target/cardinality/visibility, permission/approval/commitRequirement, bỏ export | **BREAKING** cho từng thay đổi; key/Link/policy mang cờ security; export bị bỏ không tự retarget. |
| Discovery ambiguity | Thêm Link thứ hai tạo tuyến thứ hai `Order → AuditLine → Budget` bên cạnh tuyến trực tiếp | **BREAKING** `discovery_ambiguity`; lời gọi discovery cũ có thể từ chối vì ambiguous thay vì trả target cũ. |
| Mở visibility | `internal → navigable` trên Link sẵn có | **UNKNOWN** + security; chỉ additive nếu grant đích vẫn tách riêng, mà grant không nằm trong diff tĩnh. |
| Digest-only | Chỉ đổi thân handler, metadata y nguyên | **PATCH** `artifact_bytes`; behavior vẫn **unknown** vì diff không đọc/không chạy handler. |
| Binding rename | Đổi bảng/cột/key/version column/FK, giữ nghĩa logic | **DEPLOYMENT** cho từng mapping; cần DDL/migration, audit key/tenant/ref và mapping version mới. |
| Codec/unit | Đổi `currency` đã pin trong binding | **BREAKING** + security `binding_currency`; cùng hệ số lưu trữ có thể mang nghĩa khác, không có FX hay coercion. |
| Policy | Đổi permission, approval role/self-approval, commitRequirement, reads/writes/effects | **BREAKING** + security; pending execution và reapproval phải được xử lý ngoài tool này. |
| Không đổi | Cùng declaration, cùng binding | Không change, `impact=None`; các non-claim và unobserved vẫn được trả về. |

Các ca shared contract chạy riêng trong `tests/test_shared_contract_diff.py`: reorder/rename vật lý, thêm/bớt/thay/move version member, required field, Function pin và remap có preflight. `tests/test_author_diff.py` giữ các ca declaration/binding cũ.

## Version warning và D1

D1 đã chốt bề mặt Python nhúng **experimental**, không có cam kết ổn định, wire/CLI hay chính sách versioning/deprecation. Vì vậy tool **không gate** release:

- Cảnh báo `version_reused` khi cùng version nhưng metadata/bytes đổi.
- Cảnh báo `version_changed_without_contract_change` khi version đổi nhưng không thấy thay đổi contract tĩnh.

Số version không thay thế digest, definition identity hay artifact revision. Byte đổi phải nằm trong artifact mới; manifest pin vẫn là nguồn cho `artifact_revision`/digest.

## Dependency và phần không quan sát được

`diff.dependencies` chỉ liệt kê **cạnh đã khai** trong snapshot (params, reads, writes, calls, links, result/payload, effects) trỏ tới definition đã đổi. Nó không suy consumer từ tên class, bảng, import hay suy đoán ngoài graph.

Mọi kết quả giữ danh sách `unobserved`, gồm tối thiểu:

- consumer ngoài graph: SDK/CLI đã cài, dashboard, ETL, quy trình người và service bên ngoài;
- thân handler và Python tùy ý; chỉ bytes module được so cho cùng identity/version;
- host policy, grant live, principal và quyết định authority;
- row, ref, cursor, cache và execution đang chờ;
- payload/dedupKey, sensitivity, derivation, field-level policy, codec revision và logical-to-physical field mapping không được snapshot IR công bố;
- data audit cho NULL/required, key trùng, Link dangling và unit/scale corruption;
- deploy/migration/backend behavior; snapshot hay preflight xanh không thay rehearsal.

## Authorization, giới hạn và non-claim

Đây là góc nhìn **author tin cậy**, cùng lớp với `describe_authored_model()`: nó chứa toàn bộ declaration và binding tác giả tự khai, nên host **không được** đưa trực tiếp cho caller. Tool không có tham số quyền, không tự cấp grant và không phải caller-facing projection. Nếu sau này expose diff cho caller, phải làm theo cửa `inspect_model()`: đọc grant live, chiếu theo quyền và từ chối thống nhất, không lộ identity/edge/mapping/field bị deny.

- Không có CLI, JSON/wire contract, serialization hay cam kết ổn định theo D1.
- Không chứng nhận tương thích, không thay consumer B1 cũ, migration data, binding preflight sản phẩm hay deploy rehearsal.
- Không phân tích được mọi Python; phân tích path discovery là xấp xỉ có budget, không phải bằng chứng discovery runtime.
- Không đọc business row, không gọi handler, không tự seed/provision, không lưu secret.

## Chạy kiểm tra

```bash
uv run pytest -q tests/test_author_diff.py tests/test_shared_contract_diff.py
uv run pyright src/codology/author/diff.py src/codology/author/diff_model.py src/codology/author/diff_rules.py src/codology/author/diff_types.py tests/test_author_diff.py tests/test_shared_contract_diff.py
uv run ruff check src/codology/author/diff.py src/codology/author/diff_model.py src/codology/author/diff_rules.py src/codology/author/diff_types.py tests/test_author_diff.py tests/test_shared_contract_diff.py docs/dev/semantic-diff.md
uv run ruff format --check src/codology/author/diff.py src/codology/author/diff_model.py src/codology/author/diff_rules.py src/codology/author/diff_types.py tests/test_author_diff.py tests/test_shared_contract_diff.py docs/dev/semantic-diff.md
```

## Báo cáo semantic diff và ghép cặp phiên bản (`codology.evolution`)

Phần này đặc tả **kiểu báo cáo và quy tắc ghép cặp**, không tính delta cấu trúc, hành vi hay dependency impact. Mọi tên trường, giá trị enum, trạng thái và quy tắc dưới đây khớp trực tiếp với `src/codology/evolution/report.py` và `src/codology/evolution/diff.py`.

### Đầu vào và ghép cặp

`pair_revisions(before, after)` nhận hai `DeclaredRevision(revision, document)` và trả `PairingResult(report, pairs, removed, added)`. `revision` là tên phiên bản do caller khai báo rõ ở mỗi vế; giá trị `None` hoặc chuỗi rỗng không được thay bằng bản mới nhất. `extract_definitions(document)` trả các `DefinitionRecord` đã kiểm, hoặc ném `PairingInputError(code, message, path=...)` cho entry đầu tiên sai.

Chỉ đọc các trường IR có thật:

- `irFormat` và `modules` bắt buộc ở cấp tài liệu (`irFormat` chỉ làm metadata hai vế, không nằm trong khoá ghép và không sinh diagnostic);
- các mục tuỳ chọn `objectTypes`, `values`, `interfaces`, `compositions` (theo thứ tự cố định này, từng phần tử theo chỉ số mảng);
- mỗi definition: `identity`, `version`, `kind`, `owner.identity`, `owner.version`, `exported`;
- `path` của record là JSON Pointer `/<section>/<index>`; `body` là bản sao của đối tượng IR để các bước sau đọc tiếp.

Khoá ghép là `PairingKey(owner_identity, identity, kind)`, trong đó `owner_identity` lấy từ `owner.identity`. `version` của definition và `owner.version` là giá trị before/after có thể đổi, **không** thuộc khoá ghép. Không đọc tên class Python, đường dẫn file nguồn hay thứ tự tập/array để quyết định ghép cặp.

### Kiểu báo cáo

`DiffReport` tuần tự hoá sang `format = "codology.evolution.diff-report/1"` với các khoá:

| Khoá JSON | Kiểu | Ý nghĩa |
| --- | --- | --- |
| `format` | `str` | Hằng `REPORT_FORMAT`. |
| `status` | `ReportStatus` | `evaluated` hoặc `not_evaluated`. |
| `beforeRevision`, `afterRevision` | `str \| None` | Hai revision được khai báo rõ. |
| `beforeIrFormat`, `afterIrFormat` | `str \| None` | Giá trị `irFormat` của từng vế; chỉ metadata. |
| `diagnostics` | `list[Diagnostic]` | Danh sách đã sắp xếp xác định. |
| `pairedKeys`, `removedCandidates`, `addedCandidates` | `list[PairingKey]` | Khoá đã sắp xếp, loại trùng; không chứa JSON Pointer phụ thuộc thứ tự mảng. |

`Diagnostic` mang đủ các trường sau (khoá camelCase trong JSON):

| Khoá JSON | Thuộc tính Python | Kiểu |
| --- | --- | --- |
| `diagnosticKind` | `diagnostic_kind` | `DiagnosticKind` |
| `identity` | `identity` | `str` |
| `owner` | `owner` | `str \| None` (`"<owner.identity>@<owner.version>"`) |
| `definitionKind` | `definition_kind` | `str \| None` |
| `declaredBeforeRevision` | `declared_before_revision` | `str \| None` |
| `declaredAfterRevision` | `declared_after_revision` | `str \| None` |
| `path` | `path` | `str` (JSON Pointer, `""` cho lỗi tài liệu) |
| `beforeValue`, `afterValue` | `before_value`, `after_value` | giá trị JSON-able (`null` nếu vắng) |
| `readDirection` | `read_direction` | `ReadDirection` |
| `readImpact` | `read_impact` | `Impact` |
| `sourceImpact` | `source_impact` | `Impact` |
| `reason` | `reason` | `str` |
| `knownDependencies` | `known_dependencies` | `tuple[str, ...]` |
| `knownConsumers` | `known_consumers` | `tuple[str, ...]` |
| `migrationNeed` | `migration_need` | `MigrationNeed` |
| `undetermined` | `undetermined` | `bool` |
| `deltaGroup`, `deltaKind` | `delta_group`, `delta_kind` | `str \| None` (chỉ thêm khi `diagnosticKind` là `"structural_delta"` hoặc `"behavioral_delta"`; xem các mục dưới) |

Giá trị enum chính xác:

- `ReportStatus`: `evaluated`, `not_evaluated`.
- `DiagnosticKind`: `not_evaluated`, `pairing_refused`, `definition_removed`, `definition_added`, `structural_delta`, `behavioral_delta`, `out_of_scope`.
- `ReadDirection`: `new_to_old`, `old_to_new`, `not_applicable`.
- `Impact`: `none`, `minor`, `breaking`, `undetermined`.
- `MigrationNeed`: `none`, `required`, `undetermined`.

Mọi diagnostic do lớp ghép cặp sinh ra có mặc định `readDirection = "not_applicable"`, `readImpact = "undetermined"`, `sourceImpact = "undetermined"`, `migrationNeed = "undetermined"`, `knownDependencies = []`, `knownConsumers = []`, `undetermined = true`: lớp này không kết luận ảnh hưởng hay migration.

### Trạng thái không đánh giá được và từ chối ghép

`status = "not_evaluated"`, `pairs = ()`, `pairedKeys = []`, và `removedCandidates`/`addedCandidates` là toàn bộ khoá của từng vế khi có một trong các ca sau; `removed`/`added` giữ các `DefinitionRecord` ứng viên tương ứng và mỗi record có một diagnostic `definition_removed`/`definition_added` (không trùng lặp):

1. Thiếu declared revision ở một hoặc hai vế → `DiagnosticKind.NOT_EVALUATED`, `path = ""`, `beforeValue`/`afterValue` là revision đã khai (hoặc `null`).
2. Thiếu hoặc sai `irFormat`, thiếu/sai `modules`, section definition không phải mảng, definition thiếu/sai `identity`/`version`/`kind`/`owner`, `exported` không phải boolean, hoặc trùng `PairingKey` trong cùng một vế → `DiagnosticKind.NOT_EVALUATED` tại JSON Pointer của lỗi; ca trùng khoá đưa descriptor của entry đầu và entry trùng vào `beforeValue`/`afterValue`. `PairingInputError` mang `code` tương ứng: `invalid_ir_format`, `invalid_section`, `invalid_definition`, `duplicate_pairing_key`.
3. Cùng `(owner.identity, identity)` nhưng `kind` khác nhau → `DiagnosticKind.PAIRING_REFUSED` với `beforeValue`/`afterValue` là hai `kind`, kèm hai diagnostic `definition_removed` và `definition_added` cho hai ứng viên. Không tự ghép khác `kind`.
4. Các definition chưa ghép ở hai vế có chung `(owner.identity, version, kind)` nhưng khác `identity` (đổi tên/ánh xạ chưa xác nhận) → `DiagnosticKind.PAIRING_REFUSED` với `beforeValue`/`afterValue` là danh sách `identity` mỗi vế, kèm diagnostic removed/added cho từng ứng viên. Không tự hợp nhất tên và không chọn phần tử khi cardinality giảm.

Khi không có ca nào trên, `status = "evaluated"`, `pairs` gồm mọi `PairingKey` chung theo thứ tự xác định, và mỗi khoá chỉ có ở một vế sinh đúng một diagnostic `definition_removed` hoặc `definition_added` với `beforeValue`/`afterValue` là `descriptor()` của record đó. Không đổi `irFormat` nào bị tính là đổi definition: chỉ `beforeIrFormat`/`afterIrFormat` thay đổi, còn `diagnostics` và `pairedKeys` giữ nguyên.

### Tuần tự hoá ổn định

`DiffReport.to_dict()` trả dict chỉ gồm `None`, `bool`, `int`, `float` hữu hạn, `str`, `list`, `dict`; khoá đối tượng được xếp theo UTF-16 code units (JCS). `DiffReport.canonical_bytes()` mã hoá dict đó bằng `canonical_structural_ir_bytes` thành UTF-8 compact. `Diagnostic.to_dict()` dùng cùng quy tắc cho `beforeValue`/`afterValue`: `set`/`frozenset` được chuyển thành `list` sắp theo canonical bytes, nên thứ tự lặp tập không làm đổi báo cáo; giá trị không có dạng JSON chuẩn bị từ chối bằng `TypeError`.

`diagnostics` được sắp theo canonical bytes của từng `diagnostic.to_dict()`; `pairedKeys`, `removedCandidates`, `addedCandidates` được sắp theo `(owner_identity, identity, kind)`. Báo cáo không chứa tên class Python, đường dẫn file nguồn hay JSON Pointer có chỉ số mảng trong phần danh sách khoá, nên đổi class khai báo, đổi đường dẫn nguồn hoặc đổi thứ tự mảng/tập không sinh delta giả và không đổi `canonical_bytes()`.

## Delta cấu trúc và wire trên definition đã ghép

`diff_structure(before, after)` trong `codology.evolution` trả `StructuralDiffResult(pairing, deltas, report, behavioral_deltas = ())`: `pairing` là kết quả của `pair_revisions`, `deltas` là tuple `StructuralDelta` đã sắp xếp theo canonical bytes, còn `report` là `DiffReport` gồm cả chẩn đoán ghép cặp ở trên lẫn chẩn đoán `DiagnosticKind.STRUCTURAL_DELTA` của từng delta. `behavioral_deltas` là nối thêm có tính cộng: khi cả hai vế có extension `org.codology.behavior/1` hợp lệ, các `BehavioralDelta` và chẩn đoán `behavioral_delta`/`out_of_scope` được gộp vào `report`; khi không có extension hành vi, `behavioral_deltas = ()` và `report` giữ nguyên như trước. Khi `status != "evaluated"`, `deltas = ()` và `report` giữ nguyên chẩn đoán ghép cặp; không suy delta cho definition đổi tên hay tài liệu sai.

Mỗi `StructuralDelta` mang `group` (`DeltaGroup`), `delta_kind`, `path`, `before_value`, `after_value`, `read_direction`, `reason`, `undetermined`, cùng `identity`/`owner`/`definition_kind`. Khi chiếu sang `Diagnostic`, `deltaGroup`/`deltaKind` được thêm vào JSON (khoá vẫn xếp theo JCS), còn `readImpact`, `sourceImpact`, `migrationNeed` luôn là `undetermined`, `knownDependencies`/`knownConsumers` rỗng: lớp này chỉ ghi nhận sự khác biệt quan sát được, không đánh giá chính sách, hành vi hay dependency impact. `undetermined = false` cho delta xác định được đúng trước/sau và chiều đọc; `undetermined = true` cho trường hợp thiếu fact ở một vế, giảm cardinality mà không chọn được phần tử, hoặc đổi tên chưa xác nhận.

### Đường dẫn ổn định

Delta path là JSON Pointer theo khoá định danh, **không dùng chỉ số mảng**: `/<section>/<owner.identity>/<identity>/<...>` cho definition, `/modules/<module.identity>/exports/<kind>/<identity>` cho export pin của module. Mỗi segment được escape theo RFC 6901 (`~` → `~0`, `/` → `~1`). Vì không phụ thuộc thứ tự mảng, đổi thứ tự definition/field/link/implements/members/exports/enum members không sinh delta giả và không đổi `canonical_bytes()`; `DefinitionRecord.path` (`/<section>/<index>`) của lớp ghép cặp vẫn giữ nguyên.

### Bảng phủ IR theo 8 nhóm

Chỉ đọc trường IR có thật ở `codology.ir.minimal/1` (`logicalType`, `fieldSpecs`) và `codology.ir.minimal/2` với `descriptorFormat` `/1` hoặc `/2` (`type.kind`, `scalar.name`, `constraints`, `enum.open`, `enum.members`, `valueRef.target`, `inlineValue.fields`, `required`, `nullable`, `unit`, `keyType`, `links`, `implements`, `contract`, `members`, `exported`, `modules[].exports`).

| Nhóm (`DeltaGroup`) | Trường IR đọc | `delta_kind` | Chiều đọc |
| --- | --- | --- | --- |
| `field_constraint` | `fields`/`fieldSpecs` (tên, `type.kind`, `decimal.constraints.precision`, `valueRef.target`, `inlineValue.fields`), `keyType` | `field_added`, `field_removed`, `field_type_kind_changed`, `precision_changed`, `value_ref_target_changed`, `key_type_changed` | thêm ở sau → `new_to_old`; bỏ ở sau → `old_to_new`; đổi kind/target/keyType → cả hai chiều; precision tăng → `old_to_new`, giảm → `new_to_old` |
| `domain_scalar_enum` | `type.name` hoặc `logicalType`; `enum.open`, `enum.members` | `scalar_name_changed`, `enum_open_changed`, `enum_member_added`, `enum_member_removed` | đổi scalar → cả hai chiều; `open` `false→true` → `old_to_new`, `true→false` → `new_to_old`; thêm token → `new_to_old`, bỏ token → `old_to_new` |
| `presence` | `required`, `nullable` của field | `field_required_changed`, `field_nullable_changed` | sau chặt hơn (`required true` hoặc `nullable false`) → `new_to_old`; trước chặt hơn → `old_to_new`; một vế không khai fact → `undetermined = true` |
| `unit_scale` | `unit`, `decimal.constraints.scale`, `money.constraints.currency`, `money.constraints.minor_unit_scale` | `unit_changed`, `scale_changed`, `currency_changed`, `minor_unit_scale_changed` | `unit`/`currency` đổi → cả hai chiều (không suy tỉ quy đổi); `scale`/`minor_unit_scale` tăng → `old_to_new`, giảm → `new_to_old` |
| `link` | `links` (`name`, `target`, `cardinality`, `required`, `navigable`, `visibility`) | `link_added`, `link_removed`, `link_target_changed`, `link_cardinality_changed`, `link_required_changed`, `link_navigable_changed`, `link_visibility_changed` | thêm/bỏ → `new_to_old`/`old_to_new`; đổi target → cả hai chiều; `one→many` → `old_to_new`; `many→one` → `new_to_old` với `undetermined = true` và **không chọn phần tử**; `required` theo quy tắc presence; `navigable`/`visibility` → `not_applicable` |
| `export` | `exported` của definition; `modules[].exports` (`kind`, `identity`, `version`) | `definition_export_changed`, `module_export_added`, `module_export_removed`, `module_export_pin_changed` | `not_applicable` (ranh giới module, không phải fact đọc payload) |
| `interface` | `implements` (pin `identity`/`version`); field của Interface được báo ở 4 nhóm field với section `interfaces` | `implements_added`, `implements_removed`, `implements_version_changed` | `not_applicable` (ràng buộc contract tĩnh) |
| `composition` | `contract` pin; `members` pin (`identity`/`version`) | `contract_changed`, `member_added`, `member_removed`, `member_version_changed`, `member_cardinality_decreased_ambiguous` | `contract` → `not_applicable`; thêm/bỏ member theo identity → `new_to_old`/`old_to_new`; đổi version pin → cả hai chiều; giảm số lượng kèm identity không khớp → `undetermined = true`, không tự chọn phần tử hay hợp nhất rename |

Quy tắc chiều: khi một thay đổi không tương thích theo cả hai hướng (ví dụ đổi `scalar.name`, `unit`, `currency`, `valueRef.target`, `link.target`, `keyType`), lớp này sinh **hai** `StructuralDelta`/`Diagnostic` cùng `path`/`beforeValue`/`afterValue`, một cho `new_to_old` và một cho `old_to_new`; khi chỉ một vế đặt expectation chặt hơn hoặc bổ sung fact thì chỉ sinh đúng một chiều đó. Các thay đổi thuộc ranh giới module/contract tĩnh dùng `not_applicable`.

### Điều IR không biểu diễn → undetermined / not_evaluated

Không bịa trường cho các khía cạnh không có trong IR hiện hành: giá trị mặc định của field, miền giá trị số ngoài `decimal.precision`/`scale` và `money.currency`/`minor_unit_scale`, ngữ nghĩa thứ tự field, quy tắc xử lý field lạ/missing/null khi đọc, ánh xạ rename đã xác nhận, phần tử được giữ lại khi cardinality giảm, danh sách dependency/consumer, quyết định policy và nhu cầu migration. Những phần này được để `undetermined`, báo removed+added riêng hoặc chuyển cho các lớp phân tích sau; `irFormat` và `descriptorFormat` chỉ là metadata hai vế, không tự sinh delta.

### Chạy kiểm tra

```bash
uv run pytest -q tests/test_semantic_diff_structural.py tests/test_semantic_diff_report.py
uv run pyright src/codology/evolution tests/test_semantic_diff_structural.py tests/test_semantic_diff_report.py
uv run ruff check src/codology/evolution tests/test_semantic_diff_structural.py docs/dev/semantic-diff.md
uv run ruff format --check src/codology/evolution tests/test_semantic_diff_structural.py docs/dev/semantic-diff.md
```

## Delta hợp đồng hành vi trên definition đã ghép

`diff_behavior(before, after)` (và `diff_behavior_pairing(before, after, pairing)` khi đã có cặp từ `pair_revisions`) trong `codology.evolution` trả `BehavioralDiffResult(pairing, deltas, report)`: `deltas` là tuple `BehavioralDelta` đã sắp xếp theo canonical bytes của diagnostic chiếu, còn `report` là `DiffReport` gồm chẩn đoán ghép cặp, `DiagnosticKind.BEHAVIORAL_DELTA` của từng delta và một chẩn đoán `DiagnosticKind.OUT_OF_SCOPE` cố định. Mọi chẩn đoán giữ `readImpact`, `sourceImpact`, `migrationNeed = undetermined` và `knownDependencies`/`knownConsumers` rỗng: lớp này chỉ nêu thay đổi **đã khai báo trong IR**, không đánh giá an toàn nghiệp vụ, policy hay ảnh hưởng bắc cầu.

Ghép cặp hành vi dùng đúng khoá `(owner.identity, identity, kind)` với `kind ∈ {Function, Action, Effect}` trong `extensions["org.codology.behavior/1"]`, tương tự khoá của `pair_revisions`. Thiếu extension, extension sai phiên bản, trùng khoá/đường dẫn (`calls`, `dedupKey`, ...), IR sai hình dạng ở bất kỳ pha so sánh nào (toán tử predicate lạ, `permission` không phải chuỗi, thiếu `params`/`approval.role`), đổi `kind` hoặc đổi tên chưa xác nhận (cùng `owner.identity`/`version`/`kind`) đều trả `status = not_evaluated`, `deltas = ()` và chẩn đoán `not_evaluated` kèm `out_of_scope`, không ném ngoại lệ; không suy delta khi ghép cặp cấu trúc không đánh giá được. Khi extension hành vi có mặt nhưng sai hình dạng, `diff_structure` cũng hạ cấp sang `status = not_evaluated`, `deltas = ()`, `behavioral_deltas = ()`.

### Đường dẫn ổn định và bảng phủ IR hành vi

Delta path là JSON Pointer theo khoá định danh, **không dùng chỉ số mảng**: `/extensions/org.codology.behavior~11/<functions|actions|effects>/<owner.identity>/<identity>/...`. Cạnh tập (`reads`, `writes`, `calls`, `effects`, `behaviorExports`) định vị theo `<edge>/<kind>/<identity>`; cạnh đơn (`dependency`, `payload`) theo tên cạnh; `params`, `approval`, `permission`, `dedupKey`, `commitRequirement` theo tên trường. Node predicate của `approval.when` định vị bằng anchor ổn định (`compare/<hash(left)>`, `all`, `any`, `not`) dưới `<op>/parts` hoặc `not/operand`, không phụ thuộc vị trí mảng hay toán tử; khi nhiều node cùng anchor trong một nhóm dùng hậu tố `-<n>` xếp theo canonical bytes. Mỗi segment escape theo RFC 6901.

| Nhóm (`BehavioralGroup`) | Trường IR đọc | `delta_kind` chính | Chiều đọc |
| --- | --- | --- | --- |
| `function_contract` | `Function.params`, `result`, `reads` | `param_added`, `param_removed`, `param_type_changed`, `param_order_changed`, `result_changed`, `reads_added`, `reads_removed`, `reads_version_changed` | thêm/bớt → `new_to_old`/`old_to_new`; đổi descriptor/child pin → cả hai chiều; đổi thứ tự `params` → `not_applicable`, `undetermined = true` |
| `action_contract` | `Action.params`, `reads`, `writes`, `commitRequirement` | `param_*`, `reads_*`, `writes_*`, `commit_requirement_added`, `commit_requirement_removed`, `commit_requirement_changed` | thêm/bớt → `new_to_old`/`old_to_new`; đổi pin/guarantee → cả hai chiều |
| `effect_contract` | `Effect.payload`, `dedupKey` | `payload_added`, `payload_removed`, `payload_version_changed`, `dedup_key_added`, `dedup_key_removed`, `dedup_key_order_changed` | thêm/bớt child pin/field → `new_to_old`/`old_to_new`; đổi pin → cả hai chiều; đổi thứ tự `dedupKey` → `not_applicable`, `undetermined = true` |
| `behavior_edge` | `Function.calls`, `Function.dependency`, `Action.calls`, `Action.effects` | `calls_added`, `calls_removed`, `calls_version_changed`, `effects_added`, `effects_removed`, `effects_version_changed`, `dependency_*` | thêm/bớt cạnh → `new_to_old`/`old_to_new`; đổi child revision pin → cả hai chiều (pin chính xác, không suy tương thích child) |
| `approval` | `Action.approval` (`role`, `selfApproval`, `when`) | `approval_added`, `approval_removed`, `approval_role_changed`, `approval_self_approval_changed`, `approval_operator_changed`, `approval_operand_changed`, `approval_predicate_added`, `approval_predicate_removed` | thêm/bớt rule/node → `new_to_old`/`old_to_new`; đổi role/flag/toán tử/toán hạng → cả hai chiều |
| `permission` | `Function.permission`, `Action.permission` | `permission_added`, `permission_removed`, `permission_changed` | thêm/bớt permission → `new_to_old`/`old_to_new`; đổi permission → cả hai chiều |
| `behavior_export` | `behaviorExports` | `behavior_export_added`, `behavior_export_removed`, `behavior_export_version_changed` | thêm/bớt export → `new_to_old`/`old_to_new`; đổi pin → cả hai chiều |
| `behavior_definition` | `functions`, `actions`, `effects` | `function_added`, `function_removed`, `action_added`, `action_removed`, `effect_added`, `effect_removed` | thêm → `new_to_old`; bớt → `old_to_new` |

`beforeValue`/`afterValue` mang đúng pin hoặc descriptor đã khai, `reason` nêu cạnh/đích và giới hạn không suy tương thích. Đổi thứ tự phần tử trong các tập/array (kể cả `parts` của `approval.when`), ngoại trừ thứ tự khai báo có nghĩa của `params` và `dedupKey`, không sinh delta giả và không đổi `canonical_bytes()`.

### Điều IR hành vi không biểu diễn → undetermined / out_of_scope

Không bịa trường cho handler body, mã nguồn Python, đường dẫn class, tác dụng phụ khi chạy, kết quả nghiệp vụ, ánh xạ role sang actor, quyết định authorization/policy và khả năng tương thích của child revision mới. Ảnh hưởng theo đồ thị bắc cầu không được suy ở lớp hành vi mà được tính riêng ở `codology.evolution.impact` (xem mục sau). Thay đổi **chỉ** ở các phần ngoài IR không sinh `BehavioralDelta` nào và **không** được đọc là "an toàn nghiệp vụ": báo cáo luôn giữ chẩn đoán `out_of_scope` với `undetermined = true` và mọi `readImpact`/`sourceImpact`/`migrationNeed` là `undetermined`.

## Ảnh hưởng theo đồ thị dependency trên IR đã ghép

`diff_dependency_impact(before, after, *, external_consumer_state=ExternalConsumerState.UNKNOWN)` trong `codology.evolution` trả `DependencyImpactResult(impact, report)`: `impact` là `DependencyImpact` với `changed` (định nghĩa có delta từ `diff_structure`/`diff_behavior`), `affected` (tập `AffectedDefinition` kèm `direct` và `paths`), `edges` (`ImpactEdge` đã khai), `external_consumer_state`, `undetermined` và `reason`; `report` là `DiffReport` hợp nhất chẩn đoán ghép cặp/cấu trúc/hành vi với `dependencyImpact` được gắn thêm. `collect_dependency_edges(document)` trả `DependencyGraph(edges, definitions, unresolved)` cho một revision đơn.

Cạnh dependency đi từ definition **phụ thuộc** tới definition **bị phụ thuộc**, trích từ các trường IR thật, định vị bằng JSON Pointer theo khoá định danh (không dùng chỉ số mảng):

| Nguồn IR | `edgeKind` | Đích |
| --- | --- | --- |
| `ObjectType.links[*].target`, `ObjectType.implements[*]`, field `valueRef`/`inlineValue` | `link`, `implements`, `field_value_ref` | `ObjectType`, `Interface`, `Value` |
| `Composition.contract`, `Composition.members[*]` | `composition_contract`, `composition_member` | `Interface`, `ObjectType` |
| `Function.params`, `Function.result`, `Function.reads`, `Function.calls`, `Function.dependency` | `param_type`, `result_type`, `reads`, `calls`, `dependency` | `Value`/`ObjectType`, `ObjectType`, `Action`/`Function`, `Composition` |
| `Action.params`, `reads`, `writes`, `calls`, `effects`; `Effect.payload` | `param_type`, `reads`, `writes`, `calls`, `effects`, `payload` | `Value`/`ObjectType`, `ObjectType`, `Action`/`Function`, `Effect`, `Value` |

`modules[*].exports` và `behaviorExports` là pin export, không phải cạnh dependency giữa definition; không được suy consumer từ tên class, bảng, import hay bên ngoài graph. Tham chiếu không phân giải được không bị bịa thành node: `unresolved` được ghi và `undetermined = true`.

Tập `affected` là tập các definition có ít nhất một đường đi một chiều tới một điểm đổi, đi ngược cạnh dependency bằng BFS có `visited` nên cạnh vòng không gây lặp vô hạn; `cycleEdges` trong `ImpactPath` giữ lại cạnh vòng đã khai làm bằng chứng. Mỗi `ImpactPath.edges` là chuỗi cạnh có hướng từ definition bị ảnh hưởng tới điểm đổi, `direct = true` khi path dài đúng một cạnh. Mọi tập `changed`, `affected`, `edges`, `paths` và `cycleEdges` đều xếp theo canonical bytes, độc lập với thứ tự mảng trong IR.

### Consumer ngoài đồ thị: `unknown` ≠ `verified_empty`

`ExternalConsumerState` có hai trạng thái trong `DiffReport` (`externalConsumerState`) và `DependencyImpact`:

- `unknown` (mặc định): chưa có dữ liệu consumer ngoài graph; `knownConsumers: []` trong chẩn đoán **không** được hiểu là đã xác minh không có consumer, và `undetermined = true`.
- `verified_empty`: chỉ do caller khẳng định khi đã xác minh đầy đủ không có consumer ngoài graph; `undetermined = false` nếu không có tham chiếu IR nào chưa phân giải.

Hai trạng thái sinh `canonical_bytes()` khác nhau; không bao giờ mặc định `verified_empty`.

## Giao diện API Python (`codology.evolution.diff_ir`)

`diff_ir(before, after, *, before_revision=None, after_revision=None, external_consumer_state=ExternalConsumerState.UNKNOWN)` là một lời gọi công khai duy nhất trả `DiffResult` gồm `report` (`DiffReport` đã hợp nhất structural + behavioral + dependency impact), `structural_deltas`, `behavioral_deltas`, `impact` và `status`. Mỗi vế nhận `DeclaredRevision(revision, document)` hoặc mapping IR thô kèm `before_revision`/`after_revision`; không bao giờ suy revision `latest`. Bề mặt nằm ở `codology.evolution`, không re-export lên `codology`: `codology/__init__.py` chỉ giữ portable core DB-free, còn `author.diff` (điểm vào experimental hiện có) cũng không được re-export ở top-level.

`DiffStatus` phân biệt ba trạng thái tường minh, độc lập với `ReportStatus` (`evaluated`/`not_evaluated`) của `DiffReport`:

| `DiffStatus` | Điều kiện |
| --- | --- |
| `unchanged` | `report.status = evaluated`, không structural/behavioral delta, không `definition_removed`/`definition_added`, không chẩn đoán `not_evaluated`/`pairing_refused`. |
| `changed` | `report.status = evaluated` và có ít nhất một delta hoặc một `definition_removed`/`definition_added`. |
| `not_evaluated` | Thiếu một vế, thiếu declared revision, IR sai/mơ hồ, từ chối ghép, hoặc bất kỳ chẩn đoán `not_evaluated`/`pairing_refused` nào; luôn có diagnostics, `impact = None`, không ném exception trần cho IR sai. |

`DiffResult.to_dict()` trả dict chỉ gồm kiểu JSON hợp lệ, khoá xếp theo UTF-16 code units, với `status` và `report` (chính `DiffReport.to_dict()`); `DiffResult.canonical_bytes()` mã hoá dict đó thành UTF-8 compact. Chạy hai lần hoặc hoán vị thứ tự definitions/exports/fields trong IR cho cùng `canonical_bytes()`. API chỉ báo delta quan sát được và ảnh hưởng đồ thị đã khai; không đưa verdict vi phạm/pass policy (thuộc lớp đánh giá riêng).

## Giao diện CLI (`codology-diff`)

`python -m codology.evolution.cli diff` (console script `codology-diff`) đọc hai file IR JSON và gọi đúng `diff_ir(...)` với hai revision được khai báo rõ; không suy revision `latest` và không đọc stdin:

```bash
uv run python -m codology.evolution.cli diff \
  --before-ir path/to/before.json --after-ir path/to/after.json \
  --before-revision v1 --after-revision v2 --json
```

Cả hai chế độ đều dựng từ cùng một `DiffResult`: với `--json`, stdout chỉ chứa `DiffResult.canonical_bytes()` (bằng `diff_ir(...).to_dict()` trên cùng cặp IR); không có `--json`, bản tóm tắt người đọc in `status`, hai revision, số `pairedKeys`, số chẩn đoán theo `diagnosticKind`, rồi từng dòng `reason`. Khi không đánh giá được, bản người đọc đi ra stderr và stdout rỗng; `--json` vẫn phát JSON chuẩn hoá có `diagnostics` máy đọc được, không traceback.

| Exit | `DiffStatus` | Ý nghĩa |
| --- | --- | --- |
| `0` | `unchanged` | Đánh giá xong, không delta quan sát được. |
| `1` | `changed` | Đánh giá xong, có delta hoặc definition thêm/bỏ quan sát được; **không** phải verdict policy hay khẳng định breaking. |
| `2` | `not_evaluated` | Thiếu/sai IR, JSON không hợp lệ, thiếu declared revision, từ chối ghép hoặc sai cú pháp CLI; không bao giờ trả thành công mặc định. |
| `3` | — | Dành riêng cho lớp verdict policy tách biệt; subcommand `diff` không bao giờ phát `3` (xem `policy` bên dưới). |

Mọi `readImpact`/`sourceImpact`/`migrationNeed` vẫn là `undetermined` trong báo cáo; CLI không tự suy breaking từ delta và không tự phán quyết chính sách.

## Bằng chứng Replenishment A/B/C

[Fixture ghim `conformance/evolution/fixtures/pinned/`](../../conformance/evolution/fixtures/pinned/README.md) cung cấp ba biến thể có provenance và digest trong `manifest.json`, dùng chung cho diff API/CLI và các thử chiều đọc/source:

| Biến thể | Definition | Hợp đồng |
| --- | --- | --- |
| A | `replenishment.product@1.0.0` | Lát cắt lịch sử `codology.corpus-a/1`: `/1` IR và payload được sao y byte; `/2` IR là phép chiếu biểu diễn từ declaration gốc đã ghim, **không** phải export lịch sử hay thay cho Corpus A `/1`. |
| B | `replenishment.product@1.0.0` (field-set), `@1.1.0` (control) | A + `safety_stock` tùy chọn, không nullable; `target_stock` giữ nguyên. |
| C | `replenishment.product@2.0.0` | Thay `target_stock` bắt buộc bằng `reorder_target` bắt buộc; không xác nhận ánh xạ rename; phần Function/Action vẫn giữ pin phụ thuộc của A để thấy ảnh hưởng. |

Mỗi biến thể có hai biểu diễn phối hợp: `codology.ir.minimal/2` cho `diff_ir`/`codology-diff` và `codology.ir.minimal/1` cho codec wire-seed cùng consumer Rust/TypeScript sinh ra. Payload dùng `codology.wire.seed/1`.

**Chiều đọc quan sát được (không suy từ JSON khác byte):**

| Chiều | Kết quả quan sát |
| --- | --- |
| B ← payload A | `safety_stock` vắng mặt được giữ vắng (không bịa `0`); `0` và `7` được phân biệt và giữ nguyên khi encode lại; `null` bị từ chối `NullNotAllowed` tại `fields.safety_stock`. |
| reader A ← payload B (Rust dynamic) | Chấp nhận vắng/`0`/`7`; ghi lại giữ đúng trạng thái và giá trị `safety_stock`, không mất field. |
| reader A ← payload B (TypeScript generated) | Từ chối cùng version vì field-set lạ: `GeneratedSchemaMismatch`, `expected 4 fields; found 5 fields` — đây là lý do field, không phải version. Control version-only (`@1.1.0` + payload hỏng) bị từ chối trước khi parse payload: `IR does not define replenishment.product@1.0.0 for metadata`. |
| C ← payload A / cũ / thiếu | `UnknownDefinition` tại `payload.identity/version`; giữ tên cũ trong envelope C → `UnknownField` tại `fields.target_stock`; thiếu trường mới → `MissingRequired` tại `fields.reorder_target`. |

**Ảnh hưởng source (build mã gọi cũ với gói sinh từ B/C):**

| Old call site | Gói B | Gói C |
| --- | --- | --- |
| Rust `native/rust/consumer/src/main.rs` | `E0063`: ``missing field `safety_stock` `` trong initializer `Product` | `E0609`: ``no field `target_stock` `` (available fields gồm `reorder_target`) và `E0560` |
| TypeScript `native/typescript/consumer/src/main.ts` | `tsc` exit `0` | `TS2339`: `Property 'target_stock' does not exist on type 'Product'` |

Như vậy B tương thích ở chiều đọc dữ liệu cũ nhưng **không** tự động an toàn ở chiều source cho mọi ngôn ngữ; Rust và TypeScript khác nhau. Diff API và CLI trên A→B (cả field-set lẫn `@1.1.0`) và A→C đều trả `changed`, exit `1`, cùng một `DiffReport`: `field_added` của B có `readDirection = new_to_old`; A→C có `field_removed` (`target_stock`, `old_to_new`), `field_added` (`reorder_target`, `new_to_old`), `module_export_pin_changed`, không tự ghép rename, và dependency impact nêu các Action/PurchaseOrder phụ thuộc trực tiếp. Mọi `readImpact`, `sourceImpact`, `migrationNeed` trong diff vẫn `undetermined`; bằng chứng build và decode ở trên là phép đo riêng, không biến diff thành chứng nhận tương thích.

Bằng chứng chạy và bảng chiều đọc đầy đủ: `uv run pytest tests/test_semantic_diff_replenishment.py -q`.

### Đối chiếu breaking B/C trên IR ghim

B→C (`b/ir.json` `1.0.0` → `c/ir.json` `2.0.0`) trả `changed` / CLI exit `1`, đúng bốn structural delta, không behavioral delta, không suy rename:

| `deltaKind` | Path | `readDirection` |
| --- | --- | --- |
| `field_removed` | `/objectTypes/replenishment.catalog/replenishment.product/fields/target_stock` | `old_to_new` |
| `field_removed` | `/objectTypes/replenishment.catalog/replenishment.product/fields/safety_stock` | `old_to_new` |
| `field_added` | `/objectTypes/replenishment.catalog/replenishment.product/fields/reorder_target` | `new_to_old` |
| `module_export_pin_changed` | `/modules/replenishment.catalog/exports/ObjectType/replenishment.product` | `not_applicable` |

B có `safety_stock` còn C không, nên B→C có thêm `field_removed safety_stock` (không phải delta bịa); riêng A→C chỉ có đúng `field_removed target_stock`, `field_added reorder_target`, `module_export_pin_changed` và **không** có delta cho `safety_stock` hay các field giữ nguyên (`name`, `on_hand`, `reserved_stock`). Mọi delta field mang `reason` `no rename mapping is assumed`: hai tên field là hai delta độc lập, không có ánh xạ rename được xác nhận.

Đồ thị impact của B→C chỉ gồm cạnh IR đã khai báo: `changed = [replenishment.product]`; `affected` là hai Action `replenishment.create_purchase_order`, `replenishment.place_purchase_order_from_proposal` (đường ảnh hưởng qua `param_type`) và `ObjectType replenishment.purchase_order` (qua `link`), tất cả `direct = true`. Ngoài các cạnh trên đường `affected`, báo cáo còn ghi 26 cạnh khai báo ở mức IR (gồm `reads`, `calls`, `effects`, `implements`, `composition_*`, `writes`, `payload`); chúng không đưa thêm định nghĩa nào vào `affected`. Hai Function trong behavior extension (`replenishment.available_stock_shortage`, `replenishment.replenishment_quantity`) có tham số tên `target_stock` nhưng **không** có cạnh kiểu tới `replenishment.product`, nên là bề mặt cần review chứ không phải bằng chứng graph truy cập field; handler body và consumer ngoài graph nằm ngoài đồ thị.

Ranh giới impact (mặc định `externalConsumerState = unknown`, `undetermined = true`): `dependencyImpact.reason` nêu rõ "External consumers beyond the declared IR graph are unknown; empty lists in diagnostic fields are not verified absence. Handler bodies and runtime behavior remain undetermined." Chẩn đoán `out_of_scope` tại `/extensions/org.codology.behavior~11` có `knownConsumers: []`, `undetermined: true`, `readImpact`/`sourceImpact`/`migrationNeed = undetermined`; `unknown` và `verified_empty` sinh `canonical_bytes()` khác nhau và không bao giờ mặc định `verified_empty`.

Chính sách dùng đúng input đã khai báo (`unknownFieldRead = reject`, `majorBump = report|block`): B `1.0.0` → biến thể C-like `1.0.0` (chiếu C field-set về cùng major, không sửa pin) bị chặn `violation` / CLI exit `3` với `same-major wire violation: field_removed .../fields/target_stock`; B `1.0.0` → C `2.0.0` phân biệt breaking đã dự kiến qua `majorBump`: `report` cho `no_violation` / CLI exit `1` nhưng vẫn liệt kê đầy đủ trong `reportedBreakages` (kèm `major bump report:`), còn `block` cho `violation` / exit `3`. Exit `1` trong bảng này là exit của `diff` (`changed`) hoặc `policy` (`no_violation` có breaking được báo), **không** phải exit của policy violation.

```sh
uv run pytest tests/test_semantic_diff_replenishment_bc.py -q
uv run python -m codology.evolution.cli diff \
  --before-ir conformance/evolution/fixtures/pinned/b/ir.json \
  --after-ir conformance/evolution/fixtures/pinned/c/ir.json \
  --before-revision 1.0.0 --after-revision 2.0.0 --json
```

### Đối chứng wire A/B trên bản A đóng băng đầy đủ

Bảng dưới đo bằng các tệp nguyên gốc từ `a-full/` (materialize byte-for-byte từ ba bundle, build lại reader A Rust/TypeScript và nạp `wire_seed.py` gốc) cùng payload và IR đã ghim trong `b/`. Reader B là codec `wire_seed` gốc chạy với `b/wire.ir.json` (B chỉ thêm field nên không có gói B sinh riêng; không dùng generator hiện hành thay đối chứng). Mọi kết quả chỉ là **wire**, không suy sang tương thích mã nguồn.

| Chiều | Reader / IR | Payload | Kết quả | Lý do / vị trí |
| --- | --- | --- | --- | --- |
| B ← A | `wire_seed` + `b/wire.ir.json` | `a-full/payloads/valid-oracle.json`, `a/payload-valid.json`, `a-full/payloads/valid-product-bounds.json` | accepted | `safety_stock` **vắng**, giữ vắng khi encode lại (không bịa `0`/`null`); oracle `3/1/10 → 2/8` |
| B ← B | `wire_seed` + `b/wire.ir.json` | `b/payload-absent.json` | accepted | `safety_stock` **vắng**, giữ vắng khi encode lại |
| B ← B | `wire_seed` + `b/wire.ir.json` | `b/payload-zero.json` | accepted | `safety_stock = 0` (`"0"` trên wire), giữ nguyên |
| B ← B | `wire_seed` + `b/wire.ir.json` | `b/payload-positive.json` | accepted | `safety_stock = 7` (`"7"` trên wire), giữ nguyên |
| B ← B | `wire_seed` + `b/wire.ir.json` | `b/payload-null.json` | rejected · field_error | `NullNotAllowed` tại `fields.safety_stock` |
| A ← B | Python/Rust/TS A gốc + `a/wire.ir.json` | `b/payload-absent.json` (không có field mới) | accepted | vắng `safety_stock`, encode lại không thêm field |
| A ← B | Python/Rust/TS A gốc + `a/wire.ir.json` | `b/payload-zero.json`, `b/payload-positive.json`, `b/payload-null.json` | rejected · field_error | `UnknownField` tại `fields.safety_stock` (lỗi field-set, **không** phải lỗi version) |
| A ← B | Python/Rust/TS A gốc + `a/wire.ir.json` | biến thể chỉ đổi `version` thành `1.1.0` | rejected · version_format_mismatch | `UnknownDefinition` tại `payload.identity/version` |
| A ← B | Python/Rust/TS A gốc + `a/wire.ir.json` | biến thể chỉ đổi `wireFormat` | rejected · version_format_mismatch | `UnsupportedWireFormat` tại `wireFormat` |
| A ← B | TS A gốc + `b/wire.versioned.ir.json` + payload hỏng | `b/malformed.payload.json` | rejected · version_format_mismatch | `INVALID_IR` tại `IR.metadata` trước khi đọc payload |
| A (dynamic) ← B | Rust A gốc + `b/wire.ir.json` | `b/payload-absent.json` / `zero` / `positive` | accepted | reader IR-driven chấp nhận và `--out` giữ nguyên trạng thái vắng / `"0"` / `"7"` (**không mất field**) |
| A (dynamic) ← B | Rust A gốc + `b/wire.ir.json` | `b/payload-null.json` | rejected · field_error | `NullNotAllowed` tại `fields.safety_stock` |
| A (generated) ← B | TS A gốc + `b/wire.ir.json` | `b/payload-absent.json` / `zero` / `positive` / `null` | rejected · field_error | `GeneratedSchemaMismatch` tại `replenishment.product@1.0.0.fields` (`expected 4 fields; found 5 fields`) trước khi đọc payload |

Rust A ở chế độ IR động **chịu đọc** field lạ và ghi lại đúng field đó, nhưng điều đó **không** có nghĩa ghi an toàn: gói A sinh không có `safety_stock` trong lược đồ đã generate (TS A chặn bằng `GeneratedSchemaMismatch` ở trên) nên không đại diện được field mới khi ghi theo hợp đồng A. Hai chiều được ghi riêng; không có giá trị mặc định `0`/`null` nào được tổng hợp cho `safety_stock` vắng. Bằng chứng chạy và bảng chiều đọc đầy đủ: `uv run pytest tests/test_semantic_diff_replenishment_wire_ab.py -q`.

### Đối chứng source A/B trên bản A đóng băng đầy đủ

Mã gọi A nguyên gốc được materialize byte-for-byte từ `a-full/frozen-a-rust.json` và
`a-full/frozen-a-typescript.json` vào workspace tạm; kiểm tra SHA-256 trước và sau mỗi lần
biên dịch:

- `native/rust/consumer/src/main.rs`: `23dfc1b49f56c6d4d53e349571c35d6a345ef5cbe14b8ce74fb664c59d540494`
- `native/typescript/consumer/src/main.ts`: `0aabcc0d4a0a17e106eb52749646095fc28d4ce7a4ffa765ba460e455db26945`

Gói domain B được sinh trong workspace tạm từ `b/wire.ir.json`
(`sha256:a6a914f8828e5b92ddfa69b93be366f5be43332a7aeeeef673a65e85531ac642`) bằng đúng
generator đã đóng băng trong `frozen-a-declarations.json`
(`rust_domain_gen.py` `165f1fb3…`, `ts_domain_gen.py` `dd721008…`); hai generator này sinh
lại gói A từ `a/wire.ir.json` khớp nguyên văn từng dòng, nên B khác A đúng ở `safety_stock`:
Rust `pub safety_stock: Option<i64>` trong `Product`, TypeScript `safety_stock?: bigint` trong
`interface Product` cùng `decodeProduct`/`encodeProduct`.

Bảng kết quả **source** (biên dịch lại mã gọi A) tách riêng với **wire** (T02):

| Target | Đối chứng A×A (control) | A×B source verdict | Vị trí / API bị ảnh hưởng | Wire A←B (T02, `a/wire.ir.json`) | source ≠ wire? |
| --- | --- | --- | --- | --- | --- |
| Rust | `cargo check --locked --offline -p replenishment-consumer --bin replenishment-consumer` exit `0` | **break** (`E0063`, exit `101`) | `consumer/src/main.rs:246:8`, struct literal `Ok(Product { … })` trong `map_product`: thiếu `safety_stock` của `replenishment_domain::Product` | B-absent accepted; B-zero / B-positive / B-null rejected `UnknownField @ fields.safety_stock` | **Có**: B-absent đọc được trên wire nhưng source Rust gãy; chiều field có giá trị thì cả hai đều chặn |
| TypeScript | `tsc --project tsconfig-a.json` exit `0` | **compatible** (exit `0`, không diagnostic) | không có; `safety_stock?: bigint` là optional nên `decodeProduct`, `encodeProduct` và các field A vẫn type-check | B-absent accepted; B-zero / B-positive / B-null rejected `UnknownField @ fields.safety_stock`; với `b/wire.ir.json` thì `GeneratedSchemaMismatch` | **Có**: source type-check xanh dù wire A←B (IR A) từ chối payload B có field mới, và gói A sinh không đại diện được field B khi chạy |

Diagnostic Rust đầy đủ (`rust-b`, caller nguyên văn):

```text
error[E0063]: missing field `safety_stock` in initializer of `replenishment_domain::Product`
   --> consumer\src\main.rs:246:8
    |
246 |     Ok(Product {
    |        ^^^^^^^ missing `safety_stock`

For more information about this error, try `rustc --explain E0063`.
error: could not compile `replenishment-consumer` (bin "replenishment-consumer") due to 1 previous error
```

**Đầu vào chính sách public API S77:** thêm field optional, non-nullable vào struct/interface
domain là **breaking ở nguồn Rust** (struct literal không có field default; `Option<i64>` vẫn bắt
buộc phải khai báo trong initializer), trong khi **không breaking ở nguồn TypeScript** (optional
property). Vì vậy không được gộp wire A←B (B-absent đọc được, B-with-field bị từ chối) và
source A×B thành một verdict chung “tương thích”; S77 phải tách chính sách theo target và theo
chiều đọc/ghi/compile. Bằng chứng: `uv run pytest tests/test_semantic_diff_replenishment_source_ab.py -q`.

## Chính sách tương thích có chiều (`codology.evolution.policy`)

`evaluate_policy(PolicyInput, DiffResult)` và `python -m codology.evolution.cli policy` tách riêng hai chiều đánh giá, không suy chiều ngược và không mặc định xanh:

- **Wire** (`new_reads_old`): reader mới nhận và hiểu đúng dữ liệu cũ hợp lệ, **trong phạm vi format IR / reader version đã khai báo**, có bằng chứng thử đọc gắn đúng reader/payload/format.
- **Source** (`old_call_site_against_new_package`): mã gọi cũ build với gói/tool sinh từ revision mới, đánh giá theo từng bề mặt đã khai báo (ví dụ `rust`, `typescript`) bằng bằng chứng build có nguyên nhân lỗi.
- **Chiều ngược** (`not_promised`): policy **không** suy `old_reads_new` từ verdict `new_reads_old`; chính sách field lạ khi ghi được ghi rõ là rủi ro chiều ngược, không biến thành pass hay violation của chiều thuận.

### Đầu vào bắt buộc (không có default, không dùng `latest`)

| Nhóm | Trường | Vai trò |
| --- | --- | --- |
| Revision | `beforeRevision`, `afterRevision` | Major được trích từ revision số `major.minor.patch`; quyết định cùng major / major mới. |
| Reader | `beforeReaderVersion`, `afterReaderVersion` | Phiên bản decoder / call site cũ và reader / gói mới; phải nằm trong phạm vi hỗ trợ. |
| Phạm vi hỗ trợ | `support.irFormats`, `support.readerVersions` | Chỉ đánh giá khi `beforeIrFormat`, `afterIrFormat` và hai reader version đều nằm trong danh sách này. |
| Field lạ | `unknownFieldRead`, `unknownFieldWrite` | `reject` / `ignore` / `preserve` / `not_applicable`; `unknownFieldRead` quyết định `field_removed` khi reader mới gặp field của dữ liệu cũ; `unknownFieldWrite` chỉ ghi chú rủi ro chiều ngược. |
| Metadata | `metadataChange` | `block` / `review` / `not_applicable` cho đổi pin `export`/`interface`/`composition` (`not_applicable` + có đổi metadata → `not_evaluated`). |
| Major mới | `majorBump` | `block` hoặc `report`: breaking ở major mới luôn được báo đầy đủ trong `reportedBreakages` / `diagnostics`; `report` không chặn, `block` chặn. |
| Source/API | `sourcePolicy.surfaces`, `sourcePolicy.onViolation` | Bề mặt được kiểm và hành động `block` / `report` khi có source violation. |
| Bằng chứng | `wireReadEvidence`, `sourceEvidence` | Probe đọc có outcome + reason, và build call site cũ có outcome + reason, gắn đúng revision/reader/format/surface; thiếu, mâu thuẫn hoặc có entry sai định dạng (kể cả khi entry khác hợp lệ) → `not_evaluated`, không bỏ qua entry hỏng. |

Thiếu bất kỳ input bắt buộc nào, sai định dạng, revision động (`latest`), format/reader ngoài phạm vi, thiếu baseline/diff chưa đánh giá, hoặc delta `undetermined` → `verdict = not_evaluated` và CLI exit `2`; không bao giờ trả pass mặc định.

### Verdict và exit

Kết quả máy đọc `codology.evolution.policy-result/1` gồm `status` (`no_violation` / `violation` / `not_evaluated`), `verdicts.wire`, `verdicts.source` (`pass` / `violation` / `not_evaluated`), `sourceSurfaces`, `reportedBreakages`, `diagnostics`, `directions.reverseWire = not_promised`, `inputs` và `diff` (chính `DiffResult.to_dict()`).

| Exit | `status` | Ý nghĩa trong CI |
| --- | --- | --- |
| `0` / `1` | `no_violation` | Không vi phạm policy đã khai báo; `0` = diff unchanged, `1` = diff changed (đọc kèm `status` và `reportedBreakages`, không coi `1` là vi phạm). |
| `2` | `not_evaluated` | Không đánh giá được: thiếu input/baseline/bằng chứng hoặc ngoài phạm vi hỗ trợ; fail-closed. |
| `3` | `violation` | Vi phạm chặn theo policy: wire cùng-major, hoặc source theo `sourcePolicy.onViolation = block`, hoặc major mới theo `majorBump = block`. |

```bash
uv run python -m codology.evolution.cli policy \
  --before-ir conformance/evolution/fixtures/pinned/a/ir.json \
  --after-ir conformance/evolution/fixtures/pinned/b/ir.json \
  --before-revision 1.0.0 --after-revision 1.0.0 \
  --policy path/to/policy.json --json
```

### Đối chứng trên fixture ghim

| Ca | Wire | Source | `status` / CLI | Lý do máy đọc |
| --- | --- | --- | --- | --- |
| A→B (`1.0.0`→`1.0.0`) | `pass` | `violation` (`rust` fail `E0063`, `typescript` pass) | `violation` / `3` khi `sourcePolicy.onViolation=block`; `no_violation` / `1` khi `report` | `safety_stock` optional: đọc payload A giữ vắng; call site Rust cũ gãy struct initializer. Hai verdict tách bạch. |
| A→variant C cùng major (`tests/fixtures/evolution/policy/c-same-major.ir.json`) | `violation` | `pass` | `violation` / `3` | Chặn đúng `field_removed .../fields/target_stock` và `field_added .../fields/reorder_target`; C pin và dữ liệu thật không bị sửa. |
| A→C (`1.0.0`→`2.0.0`) | `violation` | `violation` (`E0609`, `TS2339`) | `no_violation` / `1` với `majorBump=report`; `violation` / `3` với `block` | Breaking ở major mới luôn nằm trong `reportedBreakages`, không im lặng. |
| B→biến thể C-like cùng major (`1.0.0`→`1.0.0`, chiếu C về cùng major trong bộ nhớ) | `violation` | `violation` (`E0609`, `TS2339`) | `violation` / `3` | Ca lane `policy-b-to-c-same-major` (`pairAnchor` `B-additive`): chặn `same-major wire violation: field_removed .../fields/target_stock` và `.../fields/safety_stock`, cộng `field_added .../fields/reorder_target`; B/C pin không đổi. |
| B→C (`1.0.0`→`2.0.0`) | `violation` | `violation` (`E0609`, `TS2339`) | `no_violation` / `1` với `majorBump=report`; `violation` / `3` với `block` | Ca lane `policy-b-to-c-cross-major-report` và `policy-b-to-c-cross-major-block` (`pairAnchor` `B-additive`): `reportedBreakages`/diagnostics ghi rõ `major bump report:` cùng `field_removed target_stock`, `field_removed safety_stock`, `field_added reorder_target`. |
| Thiếu baseline / thiếu input / ngoài phạm vi / thiếu bằng chứng | `not_evaluated` (hoặc chỉ vế tương ứng) | `not_evaluated` (hoặc chỉ vế tương ứng) | `not_evaluated` / `2` | Không xanh; diagnostic nêu đúng input còn thiếu. |

### Cổng CI đã nối (phạm vi đã chốt)

Owner đã chốt phạm vi kiểm cho CI: **đúng các cặp hợp đồng đã ghim A→B, A→C, biến thể cùng-major và chuyển tiếp B→C** (cùng major B 1.0.0→C-like 1.0.0 và cross-major B 1.0.0→C 2.0.0, gồm report/block) với format/reader đã khai báo trong policy inputs cộng bằng chứng đo; chính sách field lạ theo khai báo đó (không `latest`), verdict wire/source tách riêng theo mô hình trên. Lane `evolution` cũng chọn các bộ kiểm cho wire/source A/B, B/C, hai khung migration Rust/TypeScript, oracle B→C và bảo toàn pin; lane `evolution-policy` đăng ký tường minh ba ca B→C nêu trên. `.github/workflows/regression.yml` đã nối hai bước `evolution` và `evolution-policy` (chạy trên `pull_request`, `push` vào `main` và `workflow_dispatch`, fail-closed như các lane khác): CI xanh khi hợp đồng đã ghim đạt, đỏ khi có vi phạm policy hoặc không đánh giá được. Cả hai bước dùng `if: ${{ !cancelled() }}` để vẫn chạy dù bước trước đó đỏ, nhờ vậy kết quả phân biệt không vi phạm/vi phạm/không đánh giá được luôn được phát; không dùng `continue-on-error`, nên bất kỳ bước đỏ nào vẫn làm job fail.

**Không tuyên bố** so sánh baseline tùy ý trên mọi PR, không lấy báo cáo ngoài phạm vi đầu vào, khác byte JSON hay build thành công làm cổng xanh; dùng đúng decoder/source version đã ghim, không đổi nhãn ref, không dùng `latest`. Hai lane vẫn không nằm trong composite `default` của `tests/test_tiers.json` nhưng là hai bước riêng bắt buộc trong workflow regression; quyền required check trên nhánh bảo vệ vẫn do owner bật trên GitHub.

### Lane evolution duy trì và sổ đăng ký baseline (`conformance/evolution/registry.json`)

[Sổ đăng ký baseline](../../conformance/evolution/REGISTRY.md) và [`registry.json`](../../conformance/evolution/registry.json) đưa cặp hợp đồng ghim, vector chiều đọc/source và đối chứng policy vào hai lane duy trì trong `tests/test_tiers.json`: `evolution` (154 node pytest trên toàn bộ bằng chứng diff, đọc/source A/B/C, chuyển tiếp B/C, hai khung migration Rust/TypeScript, oracle B→C, bảo toàn pin và policy đã ghim cộng `tests/test_evolution_registry.py`) và `evolution-policy` (`python -m conformance.evolution.lane`, 77 digest gốc, 26 ràng buộc anchor, 14 ca diff/policy gồm ba ca B→C). Hai lane này không nằm trong composite `default`, nhưng đã được nối thành hai bước riêng trong `.github/workflows/regression.yml` theo phạm vi đã chốt ở trên.

Mọi baseline phi-A ghi rõ A-anchor tương ứng theo SHA-256, revision và `irFormat`: `A-historical` (`codology.corpus-a/1`, `/1` lịch sử), `A-wire-pin` (bản sao byte y), `A-diff-pin` (`/2` chiếu từ declaration đã ghim, không thay A lịch sử); `B-additive` và `B-versioned-control` đối chiếu `A-diff-pin@1.0.0`, `C-breaking` đối chiếu `1.0.0` → `2.0.0`, `C-same-major-variant` và các counterexample policy đối chiếu đúng `A-diff-pin@1.0.0`. Ba ca chuyển tiếp B→C (`policy-b-to-c-same-major`, `policy-b-to-c-cross-major-report`, `policy-b-to-c-cross-major-block`) khai báo `pairAnchor: B-additive` ở cấp ca: lane kiểm before-baseline đúng `B-additive@1.0.0` (không suy về A-anchor), còn after-baseline là `C-same-major-variant@1.0.0` hoặc `C-breaking@2.0.0`. Ghép sai phiên bản (B với A khai báo `2.0.0`) hoặc trộn biểu diễn (`A /1` với `B /2`) bị từ chối `not_evaluated` / CLI exit `2` với lý do tường minh (`downgrade`, `behavior_extension_missing`), không bao giờ xanh mặc định. Harness thử sớm trước hợp đồng (`conformance/evolution/__main__.py` và `fixtures/{b,c}`) giữ nguyên byte làm bằng chứng gốc nhưng `verdictAuthority = false`.

### Chạy kiểm tra

```bash
uv run python tests/run_tiers.py --check
uv run python tests/run_tiers.py --lane evolution
uv run python tests/run_tiers.py --lane evolution-policy
uv run pytest -q tests/test_semantic_diff_policy.py tests/test_semantic_diff_cli.py tests/test_semantic_diff_api.py tests/test_semantic_diff_impact.py tests/test_semantic_diff_behavioral.py tests/test_semantic_diff_report.py tests/test_semantic_diff_structural.py tests/test_semantic_diff_ordering.py tests/test_import_boundaries.py
uv run pyright src/codology/evolution tests/test_semantic_diff_api.py tests/test_semantic_diff_cli.py tests/test_semantic_diff_policy.py
uv run ruff check src/codology/evolution tests/test_semantic_diff_api.py tests/test_semantic_diff_cli.py tests/test_semantic_diff_policy.py docs/dev/semantic-diff.md
uv run ruff format --check src/codology/evolution tests/test_semantic_diff_api.py tests/test_semantic_diff_cli.py tests/test_semantic_diff_policy.py docs/dev/semantic-diff.md
```

## Khung migration Rust

`codology.evolution.generate_rust_migration` (đồng thời xuất từ `codology.evolution`) sinh khung migration Rust từ **đúng hai tệp IR đã ghim** và hai gói domain Rust đã sinh từ chính hai digest IR đó. API không tra `latest`, không chọn bản gần nhất và không nhận chỉ một nhãn version: `source_ir`/`destination_ir` là tệp ghim tường minh, còn gói domain phải mang header sinh khớp canonical IR SHA-256. Vì vậy A và B cùng nhãn `replenishment.product@1.0.0` nhưng khác schema bị phân biệt bằng digest, và tráo gói A cho nguồn B bị từ chối ngay khi sinh.

- **File generator sở hữu:** `Cargo.toml` (dependency ghim `=version` và đường dẫn tương đối) và `src/lib.rs` (hằng identity/version/IR format/canonical IR SHA-256/file SHA-256/contract pin, dependency đã ghim, kiểu nguồn–đích từ gói domain, kiểm tra hợp đồng, bản sao an toàn và interface ánh xạ). Sinh lại luôn thay hai file này.
- **File ứng dụng sở hữu:** `src/application.rs`. Generator chỉ tạo stub khi file chưa có; khi đã có thì giữ nguyên từng byte, kể cả sau khi sửa logic viết tay. Không dùng marker comment trong file bị ghi đè.
- **Sao chép an toàn:** chỉ các field trùng tên, kiểu và presence ở hai IR (`name`, `on_hand`, `reserved_stock`) và các ref có cùng đích identity/version/schema khóa (`supplier`, `warehouse`) được sinh mã sao chép. Ref được dựng lại đúng kiểu đích từ khóa nguồn, không suy diễn lại kiểu/version.
- **Quyết định ứng dụng:** field đích không có bản sao an toàn (`reorder_target`) sinh method ánh xạ trong trait `ProductMapping`; field nguồn optional bị bỏ (`safety_stock`) sinh enum presence (`Absent`, `PresentZero`, `PresentPositive(i64)`, `PresentNegative(i64)`) và method disposition với `SafetyStockDisposition::Discarded`. Không sinh `0`/`null`/giá trị mặc định; `Option<i64>` của B giữ phân biệt vắng/0/dương/âm, còn C không có field `safety_stock` hay `target_stock`.
- **Fail-closed:** stub viết tay trả `MappingGap`; `migrate()` chỉ dựng `DestinationProduct` sau khi mọi ánh xạ và disposition thành công. Khi thiếu, kết quả là `MigrationError::MissingMapping` với `kind() == "missing_mapping"`, tên field đầy đủ (`replenishment.product.reorder_target`, rồi `replenishment.product.safety_stock` kèm requirement disposition) và identity/version/contract pin của cả hai phía; không trả destination một phần. Một lệnh bọc lỗi này thoát mã `1`.
- **Thứ tự kiểm:** `validate_source` chạy trước ánh xạ (kiểm tra hợp đồng gói domain nguồn đã ghim, kể cả ref) và `validate_destination` chạy sau khi dựng đích (kiểm tra hợp đồng gói đích). B safety_stock `null` bị reader wire B ghim từ chối trước khi vào kiểu `Option<i64>`; skeleton không biểu diễn được trạng thái null giả.
- **Posture của generator:** trả report `status = scaffolding_only`, `migrationReady = false` kèm danh sách `outstandingMappings`; sinh khung thành công không bao giờ là tuyên bố migration đã hoàn tất hay thành công.

Ví dụ gọi API trong process (chưa có CLI riêng):

```python
from codology.evolution import generate_rust_migration

report = generate_rust_migration(
    source_ir=pinned / "b/wire.ir.json",
    destination_ir=pinned / "c/wire.ir.json",
    source_domain_crate=work / "crates/replenishment-domain-b",
    destination_domain_crate=work / "crates/replenishment-domain-c",
    object_identity="replenishment.product",
    output_dir=work / "crates/replenishment-product-migration",
)
assert report.migration_ready is False
assert [item.field_identity for item in report.outstanding_mappings] == [
    "replenishment.product.reorder_target",
    "replenishment.product.safety_stock",
]
```

Bằng chứng chạy: `tests/test_evolution_migration_rust.py` dùng generator lịch sử đã ghim trong `frozen-a-declarations.json` để dựng gói domain B/C trong workspace tạm, biên dịch bằng Cargo offline, chạy probe gọi `migrate()` với stub (Err `missing_mapping` `reorder_target`, exit `1`), sửa logic viết tay trong `src/application.rs`, sinh lại và kiểm tra byte file ứng dụng cùng hành vi không đổi; khi chỉ còn thiếu disposition, lỗi là `missing_mapping` `replenishment.product.safety_stock`; khi hoàn tất, các field an toàn/ref được sao chép còn `reorder_target` lấy từ ánh xạ viết tay.

```bash
uv run pytest -q tests/test_evolution_migration_rust.py
uv run pyright src/codology/evolution/migration_rust.py src/codology/evolution/migration_rust_model.py src/codology/evolution/migration_rust_code.py src/codology/evolution/__init__.py tests/test_evolution_migration_rust.py
uv run ruff check src/codology/evolution/migration_rust.py src/codology/evolution/migration_rust_model.py src/codology/evolution/migration_rust_code.py src/codology/evolution/__init__.py tests/test_evolution_migration_rust.py docs/dev/semantic-diff.md
```

## Khung migration TypeScript

`codology.evolution.generate_ts_migration` (đồng thời xuất từ `codology.evolution`) sinh khung migration TypeScript từ **đúng hai tệp IR đã ghim** và hai gói domain TypeScript đã sinh từ chính hai digest IR đó. API không tra `latest`, không chọn bản gần nhất và không nhận chỉ một nhãn version: `source_ir`/`destination_ir` là tệp ghim tường minh, còn gói domain phải có `package.json` với tên/version chính xác và `src/index.ts` mang header sinh khớp canonical IR SHA-256. Vì vậy A và B cùng nhãn `replenishment.product@1.0.0` nhưng khác schema bị phân biệt bằng digest, và tráo gói A cho nguồn B bị từ chối ngay khi sinh.

- **File generator sở hữu:** `package.json` (dependency ghim version chính xác, không `^`/`~`/`latest`/`*`; gói migration `replenishment-product-migration`, `type: module`), `tsconfig.json` (NodeNext, `strict`, `exactOptionalPropertyTypes`, `noUncheckedIndexedAccess`, phát `dist/`) và `src/index.ts` (hằng identity/version/IR format/canonical IR SHA-256/file SHA-256/contract pin/tên gói domain + version chính xác, import kiểu và hằng từ hai gói domain đã ghim, kiểm tra hợp đồng, bản sao an toàn, kiểu presence và interface ánh xạ). Sinh lại luôn thay ba file này.
- **File ứng dụng sở hữu:** `src/application.ts`. Generator chỉ tạo stub khi file chưa có; khi đã có thì giữ nguyên từng byte, kể cả sau khi sửa logic viết tay. Không dùng marker comment trong file bị ghi đè.
- **Sao chép an toàn:** chỉ các field trùng tên, kiểu và presence ở hai IR (`name`, `on_hand`, `reserved_stock`) và các ref có cùng đích identity/version/schema khóa (`supplier`, `warehouse`) được sinh mã sao chép. Số nguyên dùng `bigint` của TypeScript, giữ chính xác giá trị int64 (kể cả `"9007199254740993"` khi giải mã payload wire dạng chuỗi thập phân), không đi qua `number`/float. Ref được dựng lại đúng kiểu đích từ khóa nguồn, không suy diễn lại kiểu/version.
- **Quyết định ứng dụng:** field đích không có bản sao an toàn (`reorder_target`) sinh method ánh xạ trong interface `ProductMapping`; field nguồn optional bị bỏ (`safety_stock`) sinh kiểu presence có discriminator (`absent`, `present_zero`, `present_positive`, `present_negative`) và method disposition trả `SafetyStockDisposition` (`"discarded"`). Không sinh `0`/`null`/giá trị mặc định; B giữ phân biệt vắng/0/dương/âm, còn C không có field `safety_stock` hay `target_stock`.
- **Biên kiểm tra và fail-closed:** `validateSource` chạy trước ánh xạ (kiểm tra hằng hợp đồng của gói domain nguồn, từ chối field lạ, field bắt buộc thiếu, `null` cho field không nullable, `undefined` hiện diện và số `number` thay cho `bigint`); lỗi nguồn là `invalid_source`, tách bạch với `missing_mapping`. Stub viết tay trả `MappingGap` thất bại; `migrate()` trả `MigrationResult` phân biệt (`{ ok: false, error }` với `kind: "missing_mapping"`, `requirement`, tên field đầy đủ `replenishment.product.reorder_target` rồi `replenishment.product.safety_stock`, cùng identity/version/contract pin của cả hai phía), không bao giờ trả destination một phần hay destination bịa đặt. `validateDestination` chạy sau khi dựng đích; một probe Node thoát mã `1` khi còn thiếu ánh xạ.
- **Thứ tự kiểm:** `validateSource` → các ánh xạ (`mapReorderTarget`) → presence + disposition (`disposeSafetyStock`) → dựng `DestinationProduct` → `validateDestination`. An toàn kiểu nhờ `bigint` và `exactOptionalPropertyTypes`; từ chối field lạ ở biên đảm bảo unknown khác với field đã biết bị bỏ.
- **Posture của generator:** trả report `status = scaffolding_only`, `migrationReady = false` kèm danh sách `outstandingMappings`; sinh khung thành công không bao giờ là tuyên bố migration đã hoàn tất hay thành công.

Ví dụ gọi API trong process (chưa có CLI riêng):

```python
from codology.evolution import generate_ts_migration

report = generate_ts_migration(
    source_ir=pinned / "b/wire.ir.json",
    destination_ir=pinned / "c/wire.ir.json",
    source_domain_package=work / "node_modules/@codology/replenishment-domain-b",
    destination_domain_package=work / "node_modules/@codology/replenishment-domain-c",
    object_identity="replenishment.product",
    output_dir=work / "packages/replenishment-product-migration",
)
assert report.migration_ready is False
assert [item.field_identity for item in report.outstanding_mappings] == [
    "replenishment.product.reorder_target",
    "replenishment.product.safety_stock",
]
```

Bằng chứng chạy: `tests/test_evolution_migration_typescript.py` dùng generator `ts_domain_gen.py` lịch sử đã ghim trong `frozen-a-declarations.json` để dựng gói domain B/C (cùng `minimal-ir`/`wire-seed`) trong workspace tạm, biên dịch offline bằng `tsc` của repo, chạy probe Node giải mã payload B bằng codec đã ghim (on_hand `"9007199254740993"` giữ nguyên thành `bigint`), gọi `migrate()` với stub (Err `missing_mapping` `reorder_target`, exit `1`, không destination), kiểm tra các biên `null`/field lạ/float/`undefined`/thiếu field đều là `invalid_source` và presence `absent`/`present_zero`/`present_positive`/`present_negative`, sửa logic viết tay trong `src/application.ts` (sentinel + fingerprint), làm hỏng file generator rồi sinh lại để kiểm tra byte file ứng dụng và hành vi không đổi, file generator được khôi phục; khi chỉ còn thiếu disposition, lỗi là `missing_mapping` `replenishment.product.safety_stock`; khi hoàn tất, destination không chứa `safety_stock`, payload C mã hóa lại giữ `"9007199254740993"` và `reorder_target` lấy từ ánh xạ viết tay cho cả ba trạng thái vắng/0/dương.

```bash
uv run pytest -q tests/test_evolution_migration_typescript.py
uv run pyright src/codology/evolution/migration_ts.py src/codology/evolution/migration_ts_model.py src/codology/evolution/migration_ts_code.py src/codology/evolution/migration_ts_check.py src/codology/evolution/__init__.py tests/test_evolution_migration_typescript.py
uv run ruff check src/codology/evolution/migration_ts.py src/codology/evolution/migration_ts_model.py src/codology/evolution/migration_ts_code.py src/codology/evolution/migration_ts_check.py src/codology/evolution/__init__.py tests/test_evolution_migration_typescript.py docs/dev/semantic-diff.md
```

## Mẫu mapping B→C ứng dụng sở hữu

Hai file ánh xạ cụ thể cho `replenishment.product` B→C (`replenishment.product@1.0.0` → `@2.0.0`) nằm trong `conformance/evolution/fixtures/migration-bc/`: `application.rs` và `application.ts`. Đây là mã ứng dụng sở hữu (không phải output generator); test sao chép đúng byte hai file này vào `src/application.rs` / `src/application.ts` của khung đã sinh trong workspace tạm, sinh lại khung để xác nhận generator giữ nguyên byte file ứng dụng, rồi biên dịch/chạy cả Rust và TypeScript.

- **Rename thuần:** `reorder_target = target_stock` (giá trị int chính xác, cùng đơn vị, không điều chỉnh theo reservation/safety_stock).
- **Loại bỏ `safety_stock` tường minh:** vắng → vắng; giá trị hiện diện (`0`, `7`, ...) bị loại bỏ, không gộp vào `reorder_target` và không mang qua field lạ. Module ứng dụng ghi nhận mất mát bằng `safety_stock_loss` (Rust) / `safetyStockLoss` (TypeScript): `Absent`/`absent` khi vắng, `DiscardedValue(n)`/`discarded_value` khi có giá trị. C không có field `safety_stock` hay `target_stock`.
- **Ref giữ nguyên:** `supplier` và `warehouse` được skeleton sinh sao chép đúng kind/identity/version/key (`ObjectType:replenishment.supplier@1.0.0#SU-01`, `ObjectType:replenishment.warehouse@1.0.0#WH-01`).
- **Thứ tự kiểm:** nguồn được giải mã/kiểm trước (codec B đã sinh: `decodeProduct` dùng `wire-seed` ở TypeScript, `codology-wire` ở Rust, cùng `validateSource`/`validate_source`), rồi mới ánh xạ, rồi `validateDestination`/`validate_destination` sau khi dựng đích. Lỗi nguồn không bao giờ là `missing_mapping` và không tạo destination.

Bảng oracle chạy thật cho cả Rust và TypeScript (cùng logical field, không so byte thứ tự khóa):

| Input B (on_hand, reserved_stock, target_stock) | safety_stock | reorder_target | available | shortage | safety loss |
| --- | --- | --- | --- | --- | --- |
| 3, 1, 10 | vắng | 10 | 2 | 8 | none |
| 3, 1, 10 | "0" | 10 | 2 | 8 | discarded 0 |
| 3, 1, 10 | "7" | 10 | 2 | 8 | discarded 7 |
| 11, 1, 10 | vắng | 10 | 10 | 0 | none |
| 12, 1, 10 | vắng | 10 | 11 | 0 | none |
| 9007199254740993, 3, 10 | vắng/"0"/"7" | 10 | 9007199254740990 | 0 | none / discarded 0 / discarded 7 |

Vector âm cho cả hai implementation (payload B ghim hoặc dẫn xuất, source boundary, không destination, khác `missing_mapping`):

| Vector | Rust wire | TypeScript wire | Canonical |
| --- | --- | --- | --- |
| thiếu field bắt buộc (`error-missing-required`, thiếu `target_stock` dẫn xuất) | `MissingRequired` | `MissingRequired` | `missing_required` |
| sai kiểu (`error-wrong-type`) | `WrongValueType` | `WrongValueType` | `wrong_type` |
| tràn int64 (`error-overflow`) | `BadInt64` | `BadInt64Value` | `integer_out_of_range` |
| sai ref kind/version (`error-wrong-ref-kind`, `error-wrong-ref-version`) | `RefMismatch` | `RefMismatch` | `reference_mismatch` |
| field lạ (dẫn xuất thêm `unexpected_extra`) | `UnknownField` | `UnknownField` | `unknown_field` |
| `safety_stock: null` (`b/payload-null.json`) | `NullNotAllowed` | `NullNotAllowed` | `null_not_allowed` |

Với TypeScript, probe còn chứng minh `validateSource` trả `invalid_source` (khác `missing_mapping`) cho `safety_stock: null`, field lạ, `number` thay `bigint`, thiếu field bắt buộc; và `migrateWith` với mapping trả `reorder_target` sai kiểu (number) bị `validateDestination` chặn với `invalid_destination`. Ở Rust, kiểu tĩnh `i64`/struct đích cố định khiến đích sai từ mapping không biểu diễn được; `validate_source`/`validate_destination` kiểm contract pin và nguồn sai bị codec wire + kiểu domain từ chối trước khi vào `migrate`.

```bash
uv run pytest -q tests/test_evolution_migration_bc_oracle.py
uv run pyright tests/test_evolution_migration_bc_oracle.py
uv run ruff check tests/test_evolution_migration_bc_oracle.py docs/dev/semantic-diff.md
```

## Giữ pin qua migration B→C

`tests/test_evolution_migration_pin_preservation.py` chứng minh đường đọc/chuyển đổi B→C không tự nâng revision của ref, không retarget link theo key trùng và không sửa pin của yêu cầu đang chờ. Phạm vi dừng ở đường đọc/migration; runtime tiếp tục yêu cầu chờ dưới pin + quyền là phạm vi S74, không được implement hay tuyên bố ở đây.

- **Ref giữ nguyên tuyệt đối:** với ba payload B ghim (`payload-absent.json`, `payload-zero.json`, `payload-positive.json`), cả Rust và TypeScript đều encode đích C với đúng `ObjectType:replenishment.supplier@1.0.0#SU-01` và `ObjectType:replenishment.warehouse@1.0.0#WH-01` (kind, identity, revision, key trùng đúng object ref của payload B nguồn); `reorder_target` đúng bằng `target_stock` nguồn, không có `target_stock`/`safety_stock`. Bản ghi registry/fixture có revision cao hơn (`B-versioned-control` 1.1.0, fixture `error-wrong-ref-version` supplier@1.1.0 key `SU-01`) nhưng generator vẫn ghim đúng digest B 1.0.0/C 2.0.0 và từ chối mọi ref khác revision/kind.
- **Link/trường đổi tên:** `target_stock` → `reorder_target` là ánh xạ giá trị thuần, không đổi target của `supplier`/`warehouse`; ref có key trùng nhưng khác kind/revision/identity (kể cả một ref `replenishment.warehouse@1.0.0#WH-01` hợp lệ đặt vào link `supplier`) bị từ chối `reference_mismatch` ở cả hai implementation; B đọc field `reorder_target` bị từ chối `unknown_field` (rename không tự áp lên nguồn B).
- **Fail-closed khi chọn pin/ref:** cả `generate_rust_migration` và `generate_ts_migration` từ chối, không tạo thư mục output hay chọn ứng viên gần nhất/latest:

| Ca từ chối | Rust | TypeScript | Kết quả |
| --- | --- | --- | --- |
| IR nguồn có hai revision cùng identity (`product@1.0.0` + `@1.1.0`, registry `B-versioned-control`) | `MigrationGenerationError` `source pinned IR must contain exactly one replenishment.product definition.` | `TsMigrationGenerationError` `source pinned IR maps multiple identities to the TypeScript type name Product.` | Không chọn; không output |
| IR đích có hai revision cùng identity (`product@2.0.0` + `@1.0.0`) | `MigrationGenerationError` `destination pinned IR must contain exactly one replenishment.product definition.` | `TsMigrationGenerationError` `destination pinned IR maps multiple identities to the TypeScript type name Product.` | Không chọn; không output |
| Hai định nghĩa trùng `identity@version` trong IR nguồn | `MigrationGenerationError` `source pinned IR contains duplicate definition replenishment.product@1.0.0.` | cùng lỗi | Không chọn; không output |
| IR nguồn 1.1.0 đi với domain crate/package sinh từ 1.0.0 | `MigrationGenerationError` `... is not generated from the pinned source contract IR digest ...` | cùng lỗi | Từ chối theo digest, không theo nhãn version |
| Nguồn/đích đổi target `warehouse` sang `@1.1.0` (kể cả khi field đổi tên hợp lệ) | `MigrationGenerationError` `reference 'warehouse' targets different pinned contracts; reference retargeting is not synthesized.` | cùng lỗi | Không retarget |
| Đích đổi tên link `supplier` → `vendor` | `MigrationGenerationError` `destination reference 'vendor' has no pinned source reference; reference mapping is application-owned and not synthesized.` | cùng lỗi | Không suy diễn/sinh link mới |
| Đích đổi target link `supplier` sang identity `replenishment.warehouse` | `MigrationGenerationError` `reference 'supplier' targets different pinned contracts; reference retargeting is not synthesized.` | cùng lỗi | Không thay thế theo key/kiểu |

- **Pin yêu cầu chờ bất biến:** dùng fixture `examples/evolution_pending/replay_pin.py` (bảng `request_ledger`, cột `candidate_pin` thêm bằng `migrate`) và document `RevisionPin` (`codology.artifacts.revision_resolution`) làm pin chính xác lưu cạnh yêu cầu `AWAITING_APPROVAL`; sau khi chạy đọc payload B, sinh khung Rust/TS và chạy migration B→C thật ở cả hai implementation, file SQLite, backup, bytes `candidate_pin`/`payload` (`CAST AS BLOB`), mọi file ghim và `BoundAction` từ `examples/evolution_binding` đều giữ nguyên byte/logic; `read_committed_pin` vẫn trả `("AWAITING_APPROVAL", <pin B digest>)` chứ không bị thay bằng pin đích C.

```bash
uv run pytest -q tests/test_evolution_migration_pin_preservation.py
uv run pyright tests/test_evolution_migration_pin_preservation.py
uv run ruff check tests/test_evolution_migration_pin_preservation.py docs/dev/semantic-diff.md
```
