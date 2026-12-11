# S40-T02 · Inventory hợp đồng public API (PREP ONLY — chưa duyệt)

**Trạng thái tài liệu:** DRAFT để review độc lập (cycle S40-T02-C1). Tài liệu này
**không hứa** bất kỳ hợp đồng tương thích nào, không biến bề mặt nào thành
public API, và không thay quyết định OD-M6-01. Mọi phân loại
`public (đề xuất)` / `experimental (đề xuất)` / `internal (đề xuất)` là đề xuất
từ bằng chứng trong code, chờ owner duyệt theo OD-M6-01 (xem sổ GAP §8).

- **Base:** `dd01add4ce6204649fc4387b4c6eeb7bd1b47234`
- **Phạm vi:** chỉ đọc thật `src/codology` (149 module `.py`) + `pyproject.toml`
  + ví dụ consumer trong `examples/` ở dạng tài liệu. **Không chạy** consumer
  cũ live (route F của S40-T02 gốc được giữ nguyên), không build/provenance
  (S40-T03), không ký readiness.
- **Phương pháp:** quét AST toàn cây (module, `__all__`, class/function công
  khai, exception, hằng format/version) ngày lập inventory này; đối chiếu
  docstring bề mặt của từng package `__init__.py`. Số đếm exception dùng
  heuristic AST (tên kết thúc `Error`/`Denied`/`Refused` hoặc base chứa
  `Error`/`Exception`) — là số inventory, không phải cam kết phân loại từng lớp.

## 1. Bề mặt import — ba entry point có `__all__` được tuyển chọn

Phần lớn module trong cây có `__all__` riêng (112/149 module kể cả
`__init__.py`) nhưng có `__all__` không có nghĩa là bề mặt được hứa. Chỉ ba
entry point dưới đây có dấu hiệu được tuyển chọn làm bề mặt tiêu thụ:

| Entry point | Số tên trong `__all__` | Căn cứ trong code |
| --- | --- | --- |
| `codology` (root, `src/codology/__init__.py`) | 258 (257 tên + `__version__`) | Docstring root tự mô tả là "portable core"; adapter/host/effect tooling "live in their own modules and are never imported here"; import root "must never require a database, credentials, or a backend SDK" (`__init__.py:1-8`) |
| `codology.declarations` (`src/codology/declarations/__init__.py`) | 36 | Docstring riêng: bề mặt khai báo tĩnh thuần metadata, không import engine/binding/adapter (`declarations/__init__.py:1-6`). **Không** được root re-export |
| `codology.errors` (`src/codology/errors.py`) | 3 (`CodologyError`, `ErrorCode`, `ErrorPhase`) | Docstring tự khai là "curated error surface" cho actor path in-process, đồng thời nói exception host module-specific "stay outside any consumer compatibility promise" (`errors.py:8-10`). **Không** được root re-export |

Các package con còn lại đều có `__init__.py` một dòng docstring, không
re-export tên nào: `actions`, `adapters`, `adapters/postgres`,
`adapters/sqlite`, `artifacts`, `author`, `host`, `host/authority`,
`host/read`, `model`, `read`. 26 module không phải `__init__` không có
`__all__` (ví dụ `actions/binding.py`, `actions/ports.py`,
`adapters/sqlite/migration_plan.py`, nhiều module `author/diff_*`) — nhưng
lưu ý root vẫn tuyển tên trực tiếp từ một số module không `__all__` riêng
(`actions.binding` 27 tên, `actions.ports` 10 tên trong §2): việc tuyển chọn
xảy ra ở tầng root, không phải ở module nguồn.

## 2. Root `codology.__all__` theo module nguồn (257 tên + `__version__`)

`__version__ = "0.1.0"` (`__init__.py:314`) là nguồn version động của package
(`pyproject.toml:21-22`); `requires-python = ">=3.13"`, `dependencies = []`,
extra tùy chọn `host` (argon2-cffi) và `postgres` (psycopg) pin cứng
(`pyproject.toml:10-19`).

| Module nguồn | Số tên | Nội dung chính |
| --- | ---: | --- |
| `actions.binding` | 27 | Binding, capability/provider, delegation errors |
| `actions.decision` | 6 | `ApprovalAuthority`, `DecisionProvider`, `approve`/`reject` |
| `actions.ledger` | 5 | `LedgerEntry`, `RequestScope`, `DuplicateRequest` |
| `actions.outbox` | 5 | `EffectEnvelope`, `EffectIntent`, `payload_of` |
| `actions.ports` | 10 | `UnitOfWork`, `TransactionProvider`, `GuardedWrite` |
| `actions.relay` | 15 | `deliver_committed`, `LocalReceiver`, effect status |
| `actions.uow` | 2 | `commit_guarded_writes` |
| `actions.waiting` | 16 | Approval/awaiting encode-decode, `APPROVAL_TTL` |
| `author.inspection` | 12 | Inspection views + `describe_authored_model` |
| `model.linking` | 10 | `link`, `LinkError` family |
| `model.loading` | 8 | `load`, `LoadError` family |
| `model.manifest` | 17 | Manifest encode/decode/pin/resolve, `MANIFEST_FORMAT` |
| `model.read_manifest` | 12 | Read-manifest, `READ_MANIFEST_FORMAT` |
| `model.snapshot` | 14 | `snapshot`, biểu thức snapshot |
| `model.validation` | 5 | `validate_modules`, `AuthorValidation` |
| `model.value_types` | 1 | `LogicalType` |
| `money` | 1 | `MinorMoney` |
| `read.function_read` | 6 | Function read provider/session |
| `read.link_discovery` | 7 | `discover_link_route` |
| `read.link_query` | 5 | `query_link_route` |
| `read.link_traversal` | 10 | `execute_link_route` (tên hàm trong `__all__`) |
| `read.query` | 20 | `query`/`aggregate`, `Principal`, cursor |
| `read.query_policy` | 6 | Query policy issue/authorize |
| `read.schema` | 19 | `LogicalSchema`, projection |
| `read.set_read_contract` | 11 | Set-read contract types |
| `read.typed_object` | 7 | `TypedObject`, `LogicalKey` |

Đáng chú ý: hàm lõi `invoke` và kiểu `ActionResult` của
`codology.actions.engine` **không** nằm trong root `__all__` — consumer thật
trong `examples/` phải deep-import chúng (§6). Đây là điểm inventory quan
trọng nhất cho OD-M6-01: bề mặt root hiện tại chưa bao phủ đường invoke chính.

## 3. Errors — ba tầng đang tồn tại song song

AST đếm được ~200 định nghĩa exception-ish toàn cây. Chỉ 60 tên trong số đó
nằm trong root `__all__`; phần còn lại là exception module-specific không
được tuyển chọn. Ba tầng:

- **Tầng curated (đề xuất public):** `codology.errors` —
  `CodologyError` chỉ mang hai trường ổn định `code` (`ErrorCode`, 6 giá trị:
  `INVALID_INPUT`, `DENIED`, `UNSUPPORTED`, `CONFLICT`, `UNAVAILABLE`,
  `OUTCOME_UNKNOWN`) và `phase` (`ErrorPhase`, 12 giá trị từ `load` đến
  `commit`); message cố định generic, không lặp input/SQL/policy
  (`errors.py:20-71`). Đây là tầng duy nhất tự khai là curated, nhưng nằm
  ngoài root `__all__` (GAP T02-G2).
- **Tầng root-exported:** 60 exception thuộc các họ `BindingError`,
  `OutboxError`, `RelayError`, `ManifestError`, `LinkError`, `LoadError`,
  `SchemaError`, `ReadDenied`, v.v. Phần lớn kế thừa `ValueError`/
  `PermissionError` — base class là một phần hành vi quan sát được mà
  OD-M6-01 chưa quyết có phải hợp đồng hay không (GAP T02-G4).
- **Tầng module-specific (đề xuất internal/experimental):** toàn bộ exception
  trong `host/` (authority, rpc, launcher, read boundary…), `adapters/`
  (sqlite/postgres), `artifacts/` (build/channel), `author/testkit.py`. Chính
  `errors.py:8-10` tuyên bố các exception host này ở ngoài mọi promise —
  inventory này không nâng chúng lên.

`codology.declarations.__all__` chứa thêm 3 exception không qua root:
`DeclarationError`, `HandlerConventionError`, `UnsupportedApprovalExpression`.

## 4. Schema / format / version được mã hóa trong code

| Hằng / cơ chế | Giá trị | Vị trí |
| --- | --- | --- |
| Package version | `0.1.0` | `src/codology/__init__.py:314` |
| `MANIFEST_FORMAT` | `codology.manifest/1` | `model/manifest.py:47` |
| `READ_MANIFEST_FORMAT` | `codology.manifest/2` | `model/read_manifest.py:52` |
| `LOCATOR_FORMAT_VERSION` | `1` | `read/durable_locator.py:19` |
| Authority store `SCHEMA_VERSION` | `1` (kèm `PRAGMA user_version` + `schema_meta`) | `host/authority/schema.py:14` |
| `ANCHOR_SCHEMA_VERSION` | `1` | `host/authority/recovery_anchor.py:48` |
| `_GUARD_SCHEMA_VERSION` | `1` (private) | `host/authority/login.py:276` |
| Launcher pin | `omp/19.4.11` | `host/launcher.py:38` |
| `APPROVAL_TTL` | 24 giờ | `actions/waiting.py:53` |
| Handle TTL (host business/link read) | 600 giây | `host/business.py:68`, `host/read/link.py:72` |

Cơ chế versioning hiện có là rời rạc theo từng format: manifest so khớp
chuỗi format cứng và từ chối format lạ (`model/manifest.py:159-161`),
locator so khớp `format_version` nguyên (`read/durable_locator.py:181`),
authority store fail-closed khi version lệch. Chưa có chính sách chung nào
cho việc tăng version, đọc format cũ, hay tương thích chéo (GAP T02-G5,
khớp G7 của S40-T01). Pin vận hành (manifest pin, operation pin
`host/read/operation_pin.py`, `VersionedRef` trong `read/query.py`) là cơ chế
runtime theo-lane, không phải chính sách release version.

## 5. Phân loại đề xuất (chưa duyệt — chờ OD-M6-01)

| Bề mặt | Đề xuất | Căn cứ |
| --- | --- | --- |
| Root `codology.__all__` (258) | public candidate | Root tự tuyển chọn + docstring portable-core; nhưng `invoke`/`ActionResult` thiếu mặt (§2) nên tập này chưa đủ làm hợp đồng consumer |
| `codology.declarations` (36) | public candidate (entry riêng) | `__all__` + docstring authoring surface; cần OD chốt việc đứng ngoài root là chủ ý hay thiếu sót |
| `codology.errors` (3) | public candidate (entry riêng) | Tự khai curated; cần OD chốt có re-export qua root hay giữ submodule |
| Module con có `__all__` nhưng không qua root/declarations/errors (vd `actions.engine`, `actions.resume`, `host.*`, `author.testkit/diff`) | experimental/internal theo từng module | Consumer thật đang deep-import (§6); chưa quyết deep-import có thuộc hợp đồng hay không |
| `adapters/sqlite/*` | experimental | `__init__` tự gọi là "storage proofs"; evidence S38 scoped, không có lane riêng cho từng module |
| `adapters/postgres/*` | experimental | `__init__` tự gọi là "Experimental"; S40-T01 G3: NOT EVALUATED |
| `host/rpc.py` wire format | internal (đề xuất giữ) | S40-T01 G4; S37/S38 tuyên bố không mở public wire |
| `artifacts/*` (build/channel/candidate) | internal | Tooling build/attest thuộc S40-T03, không phải bề mặt consumer |
| Tên private (`_` prefix), module không `__all__` không qua root | internal | Quy ước Python + không tuyển chọn |

## 6. Ví dụ consumer cũ (dạng tài liệu — KHÔNG chạy)

Hai ví dụ trong `examples/` cho thấy mẫu import thật của consumer hiện hành:

- `examples/atomic_approval/consumer.py` + `wiring.py`: import root
  (`from codology import ...`) **cộng** deep-import
  `codology.actions.engine` (`ActionResult`, `invoke`),
  `codology.adapters.sqlite.*` (`SQLiteProvider`, `StorageBinding`,
  `ObjectReadGate`, audit recorder).
- `examples/break_glass_access/consumer.py`: import root cộng
  `codology.actions.engine`, `codology.actions.decision`,
  `codology.actions.resume`.

Hệ quả inventory: ngay cả consumer mẫu trong repo cũng phụ thuộc bề mặt
deep-import (`actions.engine`, `actions.resume`, `adapters.sqlite.*`) nằm
ngoài root `__all__`. Nếu OD-M6-01 chỉ hứa tập root hiện tại, các consumer
này vỡ hợp đồng ngay ở ví dụ mẫu; nếu hứa cả deep-import, tập hứa phình
theo mọi module có `__all__`. Quyết chọn thuộc OD-M6-01 (GAP T02-G1) — ở đây
chỉ ghi nhận, không điền thay. Kiểm consumer cũ bằng chạy thật thuộc route F
của S40-T02 gốc, không làm ở prep này.

## 7. Migration/deprecation policy — DRAFT đề xuất (chưa duyệt)

Đề xuất quy trình để OD-M6-01 xét, không có hiệu lực cho tới khi duyệt:

- **Ba vòng đời:** public candidate lên lịch promise sau OD-M6-01 →
  experimental (được dùng thử, không hứa ổn định) → internal (đổi tự do).
  Di chuyển một tên giữa các vòng đời phải ghi vào changelog cùng commit.
- **Deprecation:** tên public bị thay thế phải qua tối thiểu một chu kỳ
  phát hành "deprecated" (cảnh báo runtime/log rõ ràng, tài liệu migration)
  trước khi xóa; xóa chỉ ở major bump theo scheme đã duyệt. Vì package đang
  `0.1.0`, scheme (SemVer pre-1.0 hay scheme riêng) và số chu kỳ cảnh báo là
  câu hỏi mở cho OD-M6-01 (GAP T02-G5).
- **Format versioned (§4):** khi `codology.manifest/N`, locator format hoặc
  authority schema tăng, reader cũ phải từ chối format mới bằng lỗi curated
  ở tầng áp dụng được, không suy diễn đọc được; chiều nâng cấp/đọc-xuyên
  phải có lane riêng trên exact candidate (S40-T04) trước khi hứa.
- **Exception:** tên exception public đổi cấu trúc kế thừa (`ValueError` →
  base khác) tính như breaking change; tầng curated `codology.errors` là
  đường thoát ổn định cho consumer cần phân loại lỗi không phụ thuộc họ
  module.
- Mọi thời hạn cụ thể (số ngày/tháng hỗ trợ bản cũ, retention) đều là GAP
  cho tới khi owner chốt — draft này cố ý không điền số.

## 8. Sổ GAP cần OD-M6-01 (không hứa, không điền)

| Mã | Lỗ hổng | Liên kết |
| --- | --- | --- |
| T02-G1 | Tập public chính xác: root hiện tại thiếu `invoke`/`ActionResult`/`resume`; deep-import của consumer mẫu có thuộc hợp đồng hay không | S40-T01 G1 |
| T02-G2 | `codology.errors` và `codology.declarations` đứng ngoài root `__all__`: chủ ý entry riêng hay thiếu sót cần re-export | S40-T01 G1 |
| T02-G3 | Trạng thái wire `host/rpc.py`, receiver (`actions.relay` có `LocalReceiver` trong root nhưng delivery NOT EVALUATED), PostgreSQL D5 | S40-T01 G3, G4, G5 |
| T02-G4 | Base class exception (`ValueError`/`PermissionError`) và hierarchy 60 tên root-exported có là hợp đồng, hay chỉ `code`/`phase` của tầng curated | — |
| T02-G5 | Scheme versioning cho `0.1.0`, chu kỳ deprecation, tăng format `manifest/N` + đọc xuyên phiên bản | S40-T01 G7 |
| T02-G6 | Support mặc định theo OS/Python/backend cho bề mặt này (evidence chỉ có Python 3.13/Windows/SQLite scoped) | S40-T01 G2 |
| T02-G7 | AI/omp consumer như bề mặt mặc định; launcher pin `omp/19.4.11` đóng băng ở mức nào | S40-T01 G8 |

## 9. Giới hạn của inventory này

- Chỉ là ảnh chụp tĩnh tại base `dd01add`; không chạy import thật, không
  chạy consumer cũ (route F giữ nguyên cho lượt thi hành chính thức).
- Không ôn lại evidence S36/S38 theo từng tên — nhãn support của từng bề mặt
  nằm ở ma trận S40-T01; tài liệu này chỉ phân loại bề mặt theo căn cứ code.
- Không ô nào cấu thành promise, release note hay readiness. Bước kế tiếp:
  review độc lập C1; commit + push chỉ sau PASS theo route L+R của attempt.
