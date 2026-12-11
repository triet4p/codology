# S40-T09-A1 · Tài liệu chuyển phiên bản draft (PREP ONLY — chưa phát hành, không hứa)

**Trạng thái tài liệu:** DRAFT để review độc lập (cycle S40-T09-C1). Tài liệu này **không phải release notes đã phát hành**, không hứa bất kỳ version/policy/support nào, không ký readiness và không thay các quyết định OD-M6-01/02/03. Chữ "có" ở §1 nghĩa là "đã có evidence scoped trên đúng candidate/profile đã chạy", không nghĩa là "được hỗ trợ". Mọi ô cần owner chốt đều ghi GAP, không điền thay.

- **Task / attempt / agent:** S40-T09 / S40-T09-A1 / `S40T09Docs` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T09-C1, rồi worker commit + push sau PASS; freeze scope từ `ready_for_review`)
- **Base:** `6eaff5396e564439dc7c7db968b0f8fe5d68d090`
- **Criterion reference:** `docs/sprint-plans/sprint-40.md` T09 + T01 (ma trận + GAP G1–G8) + T02 (inventory hợp đồng) + T03 (build/provenance/clean-install) + T07 (rollout/rollback, migration preflight) + OD-M6 (chưa chốt)

## 0. Cách đọc bản draft này

- §1 là release-notes draft cho nhãn `0.1.0` đã có trong code (`__version__`, S40-T02 §4). Đặt tiêu đề `0.1.0` ở đây chỉ là tên bản draft theo version hiện hữu, **không** là quyết định phát hành `0.1.0`, không có ngày phát hành, không đổi `CHANGELOG.md` thành mục `[0.1.0]`.
- §2 là migration/deprecation draft: phần migration thu đúng cơ chế additive-only đã có evidence; phần deprecation là đề xuất chờ duyệt (S40-T02 §7), không có hiệu lực.
- §3 là hướng dẫn cài/nâng cấp theo ba đối tượng tác giả/consumer/adapter, khớp bề mặt đã inventory ở T02 và profile đã có evidence ở T01/T03. Hướng dẫn không biến profile nào thành mặc định được hứa.
- §4 gom mọi promise còn thiếu vào sổ GAP theo mã OD-M6. Đọc §4 trước (§1 khi cần một câu để đối chiếu ngoài phạm vi).

## 1. Release notes draft — nhãn `0.1.0` (PREP ONLY)

### 1.1. Có gì (theo evidence, không theo cam kết)

| Mục | Đã có gì | Evidence / phạm vi đúng |
| --- | --- | --- |
| Version hiện hữu trong code | `__version__ = "0.1.0"` là nguồn version động của package; `requires-python = ">=3.13"`; runtime dependency mặc định rỗng, extra `host` (argon2-cffi) và `postgres` (psycopg) pin cứng | S40-T02 §2, §4; `pyproject.toml:10-22` |
| Wheel exact + build tái lập | Wheel `codology-0.1.0-py3-none-any.whl` (153 file) build hai lượt offline từ cây `git archive` của đúng revision cho digest giống hệt `sha256:7abd4b88…07517`; 11/11 case của evidence script PASS | S40-T03 provenance (§Artifact đã build, §Clean-install); digest trùng quan sát ở S38-T01, ghi nhận như nhất quán chứ không dùng thay bằng chứng mới |
| Dependency closure + SBOM draft | Closure `[host]` khóa theo `uv.lock`: argon2-cffi 25.1.0, argon2-cffi-bindings 26.2.0, cffi 2.1.1, pycparser 3.12; SBOM draft CycloneDX 1.5 từ `uv.lock` gồm 44 component (4 `host-closure`, còn lại `lock-other`) | S40-T03 (§Dependency closure). SBOM là bản kê chuẩn bị, **không** phải attestation (§4) |
| Admission + clean-install | Chỉ 5 wheel đã pin (root + 4 closure `[host]`) được admit; wheel bị lật một byte bị từ chối (`DigestMismatch`) trước khi tạo destination; cài sạch non-editable ngoài checkout bằng seam hiện có (`uv pip install --no-index --no-build --require-hashes`), child `-I` xác nhận `codology.__file__` trong `site-packages` của chính env và `__version__ == 0.1.0` | S40-T03 (§Clean-install); lane tương ứng PASS local trên Windows/Python 3.13 ở S40-T04 (`WIN-INSTALL-HOST`) |
| Bề mặt import hiện hữu (đã inventory, chưa hứa) | Ba entry point được tuyển chọn: root `codology.__all__` 258 tên (257 tên + `__version__`), `codology.declarations` 36 tên, `codology.errors` 3 tên (`CodologyError`, `ErrorCode`, `ErrorPhase`); 112/149 module có `__all__` riêng | S40-T02 §1–§3. Đây là ảnh chụp tĩnh, không phải public contract đã duyệt (§1.2, GAP G1) |
| Capability đã có evidence scoped | Ở P38-INT (Windows/Python 3.13/SQLite file-backed): governed invoke/commit, host authority deny/revoke, durable store/resume sau restart, exact pin/replay không double-commit, admission/clean-install, app/automation/AI consumer trong lab — mỗi ô chỉ đúng phạm vi lane của nó, kèm `NOT_CHECKED` KO-ACL đi kèm ở hàng host authority | S40-T01 §1 (cột P38-INT); nhãn `EVIDENCED` không bắc cầu sang profile/candidate khác (S40-T01 §4) |
| CI local trên exact candidate | 17 PASS / 4 BLOCKED / 0 FAIL ở các lane local đã chạy (WIN-REG 261 passed cộng dồn bốn lane bắt buộc; WIN-INSTALL-HOST; hai spot-check S38 đúng caveat của lane gốc) | S40-T04 mapping §1. PASS local không điền thay lane remote (§1.2) |

### 1.2. Giới hạn — những gì bản draft này không có

| Giới hạn | Nội dung đúng, không suy diễn |
| --- | --- |
| GAP G1 — public API promise | Chưa owner nào biến bề mặt inventory thành hợp đồng tương thích. Đặc biệt, hàm lõi `invoke`/`ActionResult` của `codology.actions.engine` **không** nằm trong root `__all__`, trong khi consumer mẫu deep-import chúng cùng `codology.adapters.sqlite.*` (S40-T02 §2, §6). Consumer ngoài repo không được hứa import/error/schema ổn định cho tới OD-M6-01. |
| GAP G2 — support mặc định | Chưa có tập OS/Python/backend/capability nào được chọn làm "được hỗ trợ mặc định". Evidence chỉ scoped: Windows host + Python 3.13 + SQLite (+ closure `[host]`) là nơi các lane PASS local đã chạy (S40-T01 §2, S40-T04 §1). Ngoài tập đó là evidence lab hoặc chưa xét, không mặc định kế thừa. |
| GAP G3 — PostgreSQL (D5) | Hàng PostgreSQL là `NOT EVALUATED` ở cả P36-REG lẫn P38-INT; code `adapters/postgres/` tồn tại trong cây không phải evidence. Lane PG-BACKEND và PG-EXTRA-INSTALL đều `BLOCKED` ở S40-T04 (không binary/tier/workflow PostgreSQL trên exact candidate; wheelhouse local không có wheel `psycopg`). |
| GAP G4 — public wire | `host/rpc.py` không được mở thành bề mặt công khai; S37/S38 tuyên bố không mở public wire/SDK. Consumer ngoài chỉ được nhắc tới qua bề mặt T02 inventory, và bề mặt đó vẫn là GAP G1. |
| GAP G5 — delivery receiver | Không lane nào chứng minh receiver delivery (`NOT EVALUATED`); `LocalReceiver` có trong root `__all__` (S40-T02 §2) không đổi nhãn này. Không claim delivery ở bản draft này. |
| GAP G6 — KO-ACL | Vector X-01: consumer **bị tách bằng ACL/PID** không đọc được authority store (S40-T01 §3, G6) — giữ `NOT_CHECKED` ở mọi lane S38 và là residual mở của dossier S38-T07; carve-out chỉ được chấp nhận ở mức phi-production theo OD-M4-03 (một phần). Tách riêng giới hạn cùng-SID theo S40-T05 SEC-01: cùng-SID/cùng-tiến-trình là biên tin cậy hợp tác, không phải OS sandbox, và không phải actor của vector KO-ACL. Hàng host authority ở S40-T01 phải đọc kèm caveat này. |
| GAP G7 — version/deprecation/retention | Chưa có scheme version cho `0.1.0`, chu kỳ deprecation, thời hạn hỗ trợ bản cũ hay retention artifact/backup. Pin theo lane hiện tại (`2.0.0`, `omp/19.4.11`) là cơ chế runtime theo-lane, không phải chính sách release (S40-T02 §4, §8 T02-G5). |
| GAP G8 — AI consumer mặc định | Live turn của S38-T03 là evidence lab scoped (child `omp/19.4.11` pin cứng, cùng semantics pending/COMMITTED). Không có quyết định nào biến AI consumer thành mặc định, và không có AI quality benchmark; không suy nhãn mặc định/chất lượng từ live-turn PASS. |
| Sdist không được admit | Sdist mặc định của hatch chứa cây dev (`tests/`, `conformance/`, `examples/` — 929 file) nên bị provenance policy hiện có từ chối (`ForbiddenFile: …/conformance/__init__.py`); digest sdist chỉ được ghi inventory ở S40-T03. Chính sách sdist (loại cây dev khỏi sdist hay chỉ phát wheel) là GAP OD-M6-02-sdist; bản draft này không sửa cấu hình đóng gói. |
| Lane BLOCKED (S40-T04) | UBUNTU-REG, UBUNTU-INT, PG-BACKEND, PG-EXTRA-INSTALL, MACOS, PY312, PY314, OTHER-BACKEND đều `BLOCKED` trên exact candidate; workflow draft manual-only fail-closed (`blocked-guard` exit 1) và chưa từng chạy remote. Sàn khai báo `>=3.13` không phải bằng chứng chạy 3.14+, và 3.12 nằm ngoài sàn đó. |
| Security còn mở (S40-T05) | Register SEC-01…SEC-15 mở toàn bộ chờ tiêu chí OD-M6-03: 1 HIGH có điều kiện (SEC-01 biên tin cậy hợp tác cùng-SID, kèm vector KO-ACL `NOT_CHECKED` (consumer tách ACL/PID); lên CRITICAL nếu OD-M6-03 đưa actor không tin cậy vào profile), 7 MEDIUM (SEC-02…SEC-08), 7 LOW (SEC-09…SEC-15), 0 CRITICAL vô điều kiện trong phạm vi đã xét. Bản draft này không đóng, không suy giảm finding nào. |
| Live chưa chạy ở S40 | Thủ tục phục hồi (S40-T06), rollout/rollback (S40-T07) và runbook (S40-T08) là bản soạn sẵn gắn `PREREQ-ENV-*`/cổng chờ OD-M6-03; chưa có lần diễn tập live nào của S40 được thực hiện. Evidence lab của S38 (kể cả AI live turn) không điền thay các lần chạy live này. |
| Residual khác giữ nguyên | Traverse riêng ở P38-INT là `NOT EVALUATED`; F09 audit ở mức partial khiến M4 MỞ trong dossier S38-T07. Bản draft này không đóng điểm nào trong số đó. |

## 2. Migration / deprecation draft

### 2.1. Migration additive-only — phần đã có cơ chế và evidence

Đường migration duy nhất được nhắc ở đây là facade SQLite `codology.adapters.sqlite.schema_migration` cho hồ sơ host sở hữu DDL/dữ liệu (`docs/dev/schema-migration.md`). Thứ tự bắt buộc:

1. **Validate + preflight trên shadow.** Chạy `validate_modules()` và `preflight_binding()` cho mapping nguồn trên đúng tệp SQLite. Mapping nguồn/đích phải cùng `identity`, cùng definition `version`, cùng codec/currency và cùng tập link. `preflight_migration(plan, host)` audit tenant/key, đối chiếu `expected_counts` từ observer độc lập, sao tệp sang shadow và áp toàn bộ DDL ở đó, rồi chạy lại preflight của mapping đích trên shadow. Tệp business không đổi; `MigrationPreflight.ok` là điều kiện duy nhất để đi tiếp.
2. **Breaking bị từ chối tại preflight, trước mọi DDL và trước backup.** Các đổi lịch sử/ngoài lineage additive-nullable bị phân loại và từ chối với mã ổn định (ví dụ `definition_version_changed`, `codec_changed`, `identity_set_changed`, `addition_mismatch`, `link_target_changed`). Khi preflight thất bại: `apply_migration` không tạo điểm phục hồi và không viết vào tệp business.
3. **Apply chỉ từ một preflight hợp lệ.** Backup tệp thật bằng `sqlite3.backup()` trước DDL vào đường dẫn mới do host chọn, rồi DDL trong một `BEGIN IMMEDIATE`, ghi marker `codology_schema_version` mới (một hàng cho toàn tệp) kèm digest DDL, verify trong cùng transaction và commit. `MigrationReport` (digest trước/sau, row counts, đường dẫn backup) vào evidence, không kèm dump.
4. **Gate sau apply.** `require_binding_version(host, after_bindings, marker_mới)` phải xanh; mapping/marker cũ bị từ chối (`schema_version_drift`/`mapping_drift`). Marker schema và pin artifact là hai trục riêng: marker không pin package/definition/policy và không thay thế resolution của artifact.
5. **Pending sống qua migration additive.** Pending giữ pin của execution nguyên vẹn; replay/resume bằng đúng request key + intent gốc trả cùng execution, commit đúng một lần (evidence S38-T06: thêm cột nullable `memo`, marker `data-v2`, pin `2.0.0` giữ nguyên, hai đổi breaking đại diện — definition-version và codec — bị từ chối tại preflight trước mọi DDL/backup).

Giới hạn phải ghi kèm mỗi lần dùng: một marker cho toàn tệp nên hai tiến trình không migrate cùng một tệp đồng thời; không hứa zero-downtime hay hai schema version đọc đồng thời trong một tệp; facade này không xoá ledger/outbox và không hạ cấp khi rollback. Phạm vi breaking đã kiểm ở S38-T06 chỉ gồm hai đổi đại diện nêu trên — không lặp lại toàn bộ bảng mã từ chối của facade cho candidate này và không claim các đổi khác (rename key, identity-set, representation/scale) ngoài evidence đó.

### 2.2. Rollback app tách khỏi restore dữ liệu

- **Rollback app (default)** chỉ đổi default artifact cho request mới qua channel đã hỗ trợ; pending chạy tiếp bằng pin đã lưu của từng execution, không theo default mới; marker schema giữ nguyên version hiện hành; rollback point tạo lúc apply không bị restore đè lên file sống (digest không đổi là proof — S38-T06, S40-T07 §5–§6).
- **Restore dữ liệu** là lối thoát riêng sang thủ tục phục hồi S40-T06 (backup đã verify, target cô lập, proof data/authority/pin/reconcile), không nằm trong các stage rollout và không tự restore trong lúc canary đang mở.
- **Không có reverse migration tự động.** Nếu dữ liệu ghi sau migration nằm ngoài khả năng đọc của bản cũ thì dừng/forward-fix theo quyền host thay vì hạ marker tay. Cấm hạ marker, sửa pin/ledger tay để "làm như chưa rollout".

### 2.3. Deprecation — đề xuất chờ duyệt, chưa có hiệu lực

Phần này chép đề xuất ở S40-T02 §7 để OD-M6-01 xét, không phải chính sách đã ban hành:

- Ba vòng đời đề xuất: public candidate (chỉ thành promise sau OD-M6-01) → experimental (dùng thử, không hứa ổn định) → internal (đổi tự do). Di chuyển một tên giữa các vòng đời phải ghi vào changelog cùng commit.
- Đề xuất quy trình: tên public bị thay thế phải qua tối thiểu một chu kỳ phát hành "deprecated" (cảnh báo rõ ràng + tài liệu migration) trước khi xóa; xóa chỉ ở bước tăng version theo scheme đã duyệt. Vì package đang `0.1.0`, scheme (SemVer pre-1.0 hay scheme riêng) và số chu kỳ cảnh báo đều mở.
- Đề xuất phân loại breaking: đổi cấu trúc kế thừa của exception public tính như breaking change; tầng curated `codology.errors` (`code`/`phase`) là đường thoát ổn định đề xuất cho consumer cần phân loại lỗi không phụ thuộc họ module.
- **Không điền số:** mọi thời hạn cụ thể (số ngày/tháng hỗ trợ bản cũ, retention artifact/backup/log) đều là GAP cho tới khi owner chốt. Bản draft này cố ý không đặt thời hạn nào.

### 2.4. Format đã mã hóa trong code — rời rạc theo từng format

| Hằng / cơ chế | Giá trị hiện hữu | Hệ quả draft này ghi nhận |
| --- | --- | --- |
| Package version | `0.1.0` | Nguồn ở `src/codology/__init__.py`; chưa có scheme tăng version (GAP G7/T02-G5) |
| `MANIFEST_FORMAT` | `codology.manifest/1` | Manifest so khớp chuỗi format cứng, từ chối format lạ |
| `READ_MANIFEST_FORMAT` | `codology.manifest/2` | Như trên, trục riêng với manifest/1 |
| `LOCATOR_FORMAT_VERSION` | `1` | Locator so khớp `format_version` nguyên |
| Authority store `SCHEMA_VERSION` | `1` (+ `PRAGMA user_version`/`schema_meta`) | Fail-closed khi version lệch |
| `ANCHOR_SCHEMA_VERSION` | `1` | Recovery anchor theo version riêng |
| Launcher pin | `omp/19.4.11` | Cổng version cứng trước spawn, không fallback |

Chưa có chính sách chung cho việc tăng version, đọc format cũ hay tương thích chéo phiên bản. Khi một format tăng, reader cũ phải từ chối format mới bằng lỗi ở tầng áp dụng được, không suy diễn đọc được; chiều nâng cấp/đọc-xuyên phải có lane riêng trên exact candidate trước khi hứa (đề xuất S40-T02 §7).

## 3. Hướng dẫn cài / nâng cấp theo đối tượng

Phần chung cho cả ba đối tượng: chỉ cài artifact đã pin theo revision + digest từ nguồn tin cậy ngoài payload (`docs/dev/clean-install.md`); không dùng `latest`; cài non-editable vào env mới ngoài checkout; child kiểm bằng interpreter cách ly `-I` từ cwd ngoài checkout xác nhận `codology.__file__` nằm trong `site-packages` của chính env và inventory khớp đúng tập wheel đã admit. Profile đã có lane PASS local là Windows + Python 3.13 + SQLite + closure `[host]` (S40-T03/T04); mọi profile khác là `BLOCKED`/`NOT EVALUATED` (§1.2) — hướng dẫn dưới đây không biến chúng thành lựa chọn được hứa.

### 3.1. Tác giả (author của model/manifest/binding)

1. Khai model trên bề mặt authoring đã inventory: `codology.declarations` (36 tên, entry riêng, không qua root) cho khai báo tĩnh thuần metadata; validation qua `validate_modules()` và preflight binding trước khi chạm tệp (đường dùng ở `docs/dev/schema-migration.md` bước 1).
2. Ghi pin format của chính graph bạn đóng: `codology.manifest/1` cho manifest, `codology.manifest/2` cho read-manifest (S40-T02 §4). Đổi format là đổi trục riêng, không suy từ pin package.
3. Khi cần đổi schema cho bản nâng cấp: giữ cùng `identity`, cùng definition `version`, cùng codec/currency, cùng tập link; chỉ thêm cột nullable mới ở cuối danh sách cột đích qua `AddColumn`. Đổi identity/definition/codec/link-target là breaking và sẽ bị từ chối tại preflight (§2.1) — thiết kế lại lineage, không ép kiểu.
4. Đừng dựa vào deep-import làm hợp đồng: consumer mẫu hiện deep-import `actions.engine`, `actions.resume`, `adapters.sqlite.*` ngoài root `__all__` (S40-T02 §6). Nếu graph của bạn cần các bề mặt đó, ghi tường minh trong hồ sơ bàn giao là đang phụ thuộc bề mặt chưa hứa (GAP G1), để OD-M6-01 quyết thay bạn.

### 3.2. Consumer (app/automation/AI dùng thư viện qua biên host)

1. **Cài lần đầu.** Pull đúng wheel theo pin revision/digest, `admit_candidate()` lưu wheel đã kiểm với đúng một dòng hash cho từng wheel, `install_candidate()` dựng env mới và cài `--no-index --no-build --require-hashes` (không package index, không fallback ambient). Kiểm child trước khi giao env (§3 phần chung) và smoke từ cwd ngoài checkout trên bề mặt đã tài liệu hóa. Lệch origin/inventory hoặc bytes đổi sau admission làm cài đặt thất bại — dừng, không sửa tay inventory.
2. **Import đúng bề mặt bạn đã pin.** Root `codology` (258 tên) là tập được tuyển chọn rõ nhất, nhưng thiếu `invoke`/`ActionResult`; `codology.errors` (3 tên curated) và `codology.declarations` (36 tên) đứng riêng ngoài root. Cả ba đề xuất public đều chờ OD-M6-01 (GAP T02-G1/G2) — consumer phải kiểm đúng candidate đã cài của mình, không giả định tập root là đủ hay deep-import là bất biến.
3. **Phân loại lỗi.** Ưu tiên `code`/`phase` của tầng curated `codology.errors` khi cần xử lý lỗi không phụ thuộc họ module; base class của ~60 exception root-exported (phần lớn `ValueError`/`PermissionError`) chưa được quyết là hợp đồng hay không (GAP T02-G4).
4. **Nâng cấp.** Pin cả cặp B1 (đang chạy) và B2 (candidate) theo lane S40-T03: build/admit từng bản, cài env riêng ngoài checkout, probe origin/inventory từng bản. Execution đang pending giữ pin của bản đã tạo nó; replay bằng đúng request key + intent gốc, không mint key mới để làm mất pending. Request mới chuyển default theo stage đã ghi trước (S40-T07 §3); mất ACK sau commit ra `UNKNOWN` thì reconcile đúng một lần theo request key gốc, chưa kết luận được thì giữ đóng và escalate.
5. **AI consumer.** Chỉ chạy qua child `omp` pin đúng `omp/19.4.11` (cổng version cứng, không fallback) và cùng semantics pending/COMMITTED như app/job trong lab. Đây là thước lab, không phải mặc định sản phẩm (GAP G8); credential chỉ qua env, thiếu env chạy là `BLOCKED` exit 2 theo exit contract đã pin ở S38-T02.

### 3.3. Adapter (người viết/vận hành adapter lưu trữ/host)

1. **SQLite adapter.** Coi `adapters/sqlite/*` là experimental theo phân loại đề xuất S40-T02 §5 (docstring `__init__` tự gọi là "storage proofs"); migration đi qua facade ở §2.1, không tự viết DDL ngoài preflight/backup/gate. Provider phải giữ predicate tenant/scope trong WHERE và identifier validation trước khi quote (điểm dương đã kiểm ở S40-T05 §4 — giữ nguyên khi sửa adapter).
2. **PostgreSQL adapter.** Coi là experimental + `NOT EVALUATED` (GAP G3): chưa có lane backend trên exact candidate, chưa có closure `[postgres]` để admit local, và cài được extra cũng không thay lane backend. Không claim tương đương SQLite, không đưa vào hồ sơ nâng cấp như profile đã chạy cho tới khi có lane riêng và OD-M6-01 duyệt.
3. **Host/wire adapter.** `host/rpc.py` wire format là internal theo đề xuất (GAP G4): đổi wire là thay đổi nội bộ hai đầu (launcher pin + RPC), không phải thay đổi public. Launcher giữ cổng `omp/19.4.11` cứng, env allowlist, không shell; credential thiếu/sai thì dừng `BLOCKED`, không fallback sang build khác.
4. **Nâng cấp adapter/binding.** Sau migration additive, host phải gọi `require_binding_version` trước mỗi read; mapping cũ lệch marker bị từ chối. Đổi mapping vật lý (tên bảng/cột key/version/tenant/scope/FK) phải khai qua cặp binding trước/sau của `SchemaMigration` và qua preflight trên shadow — không sửa DDL sống trực tiếp rồi mới khai báo sau.

### 3.4. Thứ tự nâng cấp/rollback chuẩn (bản soạn sẵn, chưa chạy live ở S40)

Theo thủ tục S40-T07 §1–§6: cổng `PREREQ-ENV-*` (môi trường/threat profile, cặp hỗ trợ đúng không còn `BLOCKED`, vai được gán tên, cặp B1/B2 pin lại tại thời điểm chạy, fixture tổng hợp, tiêu chí canary/halt/retention đã duyệt) phải đủ trước mọi bước live; baseline B0 chụp bởi observer độc lập; canary theo cohort tổng hợp tăng dần với điều kiện thăng/halt ghi trước; migration additive (nếu có) qua cổng §2.1 ở stage preflight trước khi đổi default. Halt (RB-HALT-01…07) giữ admission/relay của cohort liên quan đóng và giữ nguyên state. Rollback an toàn mặc định chỉ đổi default cho request mới (§2.2); cần restore dữ liệu thì thoát sang S40-T06 bằng quyết định tường minh của incident lead. Chưa có người nhận on-call nào được gán ở S40 (S40-T08 giữ `CHƯA GÁN` chờ OD-M6-03) — không tự gán vai khi thực hiện theo hướng dẫn này.

## 4. Sổ GAP chờ OD-M6 (không hứa, không điền)

| Mã GAP | Nội dung chờ quyết định | Nguồn |
| --- | --- | --- |
| G1 / T02-G1, T02-G2 (OD-M6-01) | Tập public chính xác: root thiếu `invoke`/`ActionResult`/`resume`; deep-import có thuộc hợp đồng không; `codology.errors`/`codology.declarations` đứng ngoài root là chủ ý hay thiếu sót | S40-T01 G1; S40-T02 §8 |
| G2 / T02-G6 (OD-M6-01) | Support mặc định theo OS/Python/backend cho từng bề mặt | S40-T01 G2; S40-T02 §8 |
| G3 / T02-G3 một phần (OD-M6-01) | PostgreSQL (D5) như backend mặc định/tương đương SQLite | S40-T01 G3 |
| G4 (OD-M6-01) | Public wire `host/rpc.py` có thành bề mặt công khai không (đề xuất giữ internal) | S40-T01 G4; S40-T02 §5 |
| G5 / T02-G3 một phần (OD-M6-01) | Delivery receiver: claim, lane và quyết định riêng | S40-T01 G5 |
| G6 + SEC-01 (OD-M6-01/03) | KO-ACL/X-01 (consumer tách ACL/PID không đọc được authority store): giữ `NOT_CHECKED` và carve-out tường minh chờ quyết định owner, hoặc có lane tách ACL/PID thật thay `NOT_CHECKED`; riêng SEC-01 (biên tin cậy hợp tác cùng-SID/cùng-tiến-trình, không phải OS sandbox) chờ disposition theo OD-M6-03 — không tự chọn giải pháp/waiver | S40-T01 G6; S40-T05 SEC-01 |
| G7 / T02-G5 (OD-M6-01) | Scheme version cho `0.1.0`, chu kỳ deprecation, tăng format `manifest/N` + đọc xuyên phiên bản, thời hạn hỗ trợ/retention | S40-T01 G7; S40-T02 §7–§8 |
| T02-G4 (OD-M6-01) | Base class/hierarchy exception (~60 tên root-exported) có là hợp đồng, hay chỉ `code`/`phase` tầng curated | S40-T02 §3, §8 |
| G8 / T02-G7 (OD-M6-01) | AI/omp consumer làm mặc định; launcher pin đóng băng ở mức nào; thước chất lượng live turn | S40-T01 G8; S40-T02 §8 |
| OD-M6-02-license (OD-M6-02) | License và điều khoản công bố artifact | S40-T03 §Sổ GAP |
| OD-M6-02-channel (OD-M6-02) | Kênh phát hành, đặt tên/version pin, retention artifact | S40-T03 §Sổ GAP |
| OD-M6-02-signing (OD-M6-02) | Ký/attestation: authority, định dạng, nơi lưu digest tin cậy | S40-T03 §Sổ GAP |
| OD-M6-02-policy (OD-M6-02) | Chính sách dependency/provenance/SBOM bắt buộc ở admission của kênh phát hành | S40-T03 §Sổ GAP |
| OD-M6-02-sdist (OD-M6-02) | Chính sách sdist: loại cây dev khỏi sdist hay chỉ phát wheel (hiện sdist mặc định bị từ chối) | S40-T03 §Artifact đã build |
| OD-M6-03 (OD-M6-03) | Threat profile, tiêu chí xử lý SEC-01…SEC-15, recovery/retention, canary/halt/rollback criteria, người nhận on-call; SLO/RPO/RTO chỉ thành gate khi có phương pháp đo được duyệt | S40-T05 §6; S40-T07 §0; S40-T08 RB-PREREQ |

## 5. Truy vết nguồn (trace)

| Khẳng định trong draft | Nguồn trực tiếp |
| --- | --- |
| Nhãn EVIDENCED/EXPERIMENTAL/NOT EVALUATED, sổ G1–G8 | `artifacts/sprint-40/workers/S40-T01-A1-matrix.md` §1–§4 |
| Inventory 149 module, root 258, declarations 36, errors 3, ~200 exception, bảng format/version, §7 deprecation draft, sổ T02-G1…G7 | `artifacts/sprint-40/workers/S40-T02-A1-inventory.md` §1–§9 |
| Wheel hai lượt digest `7abd4b88…07517` (153 file), sdist bị từ chối (929 file), closure `[host]`, SBOM 44, admit/clean-install/tamper, sổ OD-M6-02 | `artifacts/sprint-40/workers/S40-T03-A1-provenance.md` |
| Lane PASS/BLOCKED, 17/4/0 local runs, `blocked-guard` fail-closed | `artifacts/sprint-40/workers/S40-T04-A1-mapping.md` §1–§2 |
| SEC-01…SEC-15 mở (1 HIGH có điều kiện, 7 MEDIUM, 7 LOW) | `artifacts/sprint-40/workers/S40-T05-A1-register.md` §5 |
| Additive giữ pin `2.0.0`, breaking denied tại preflight, default rollback không restore, marker `data-v2` | `artifacts/sprint-38/workers/S38-T06-A1.md` (Verification) + `docs/dev/schema-migration.md` |
| Entry/cặp B1-B2, canary 5 stage, migration preflight ở stage 1, rollback default + pending exact, bảng app-vs-restore, RB-HALT | `artifacts/sprint-40/workers/S40-T07-A1-procedure.md` §1–§8 |
| Cổng live `PREREQ-ENV-*`, vai `CHƯA GÁN`, không SLO | `artifacts/sprint-40/workers/S40-T07-A1-procedure.md` §0; `S40-T08-A1-runbook.md` §0–§1 |
| Clean-install non-editable, admit/install bằng hash, child `-I` | `docs/dev/clean-install.md` (Các bước 1–5); `S40-T03-A1-provenance.md` §Clean-install |

## 6. Giới hạn của draft này

- Bản draft chỉ tổng hợp đúng các nguồn trên; không chạy build/test/CI/live mới, không publish/ký artifact nào, không sửa source hay `CHANGELOG.md` (đổi `[Unreleased]` thành mục version có ngày sẽ là hành động phát hành, thuộc quyết định OD-M6-01/02 sau này).
- Mọi nhãn evidence khóa theo candidate/profile của lane gốc; thay đổi candidate/app/policy/graph/layout làm nhãn chịu tác động hết hiệu lực cho tới khi chạy lại đúng lane đó (quy tắc exact-candidate, S40-T01 §4).
- Không ô nào trong tài liệu này cấu thành support promise, version policy, release note đã phát hành hay readiness signature. Bước kế tiếp thuộc review độc lập C1; commit + push chỉ sau PASS theo route L+R của task.
