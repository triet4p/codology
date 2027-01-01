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

Giá trị enum chính xác:

- `ReportStatus`: `evaluated`, `not_evaluated`.
- `DiagnosticKind`: `not_evaluated`, `pairing_refused`, `definition_removed`, `definition_added`.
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
