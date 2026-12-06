# Quality & Compatibility Policy — Baseline S6, Strict/CI và Support Matrix

*Đề xuất cho S7-T4, **chưa được owner duyệt và không có bằng chứng runtime mới**. Tài liệu ghi đúng hồ sơ chất lượng đã bàn giao ở Sprint 6, đề xuất phạm vi strict/CI, ma trận hỗ trợ Python/OS/dependency, nhãn public/deprecated API, phiên bản contract/data/artifact, build/install và kênh phân phối. Mỗi quyết định kèm bằng chứng cần thu; đề xuất không phải gate đã áp dụng, không hợp thức hóa baseline đỏ và không đánh PASS cho runtime, production hay release. Nhãn Static/Local/Chưa chứng minh kế thừa từ [ma trận sẵn sàng](../../product-readiness.md) và [review bàn giao S6-T5](../../../artifacts/sprint-6/reviews/S6-T5-C1.md).*

## 1. Cách đọc: ba trục không trộn

| Trục | Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- | --- |
| Bằng chứng | **Review S6** | Reviewer đã chạy lại lệnh được ghi trong hồ sơ bàn giao và nêu kết quả | Full suite đã xanh hay gate release đã đạt |
| Bằng chứng | **Static/Local** | Có cấu hình/manifest hoặc kết quả trên một host + SQLite | Tự đúng trên Python/OS/backend khác |
| Bằng chứng | **Chưa chứng minh** | Không có bằng chứng trong hồ sơ đã đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| Quyết định | **Đề xuất / Đã duyệt** | Đề xuất chờ owner; không mục nào tự thành đã duyệt | Đề xuất là cam kết hỗ trợ |
| Gate | **Hiện tại / Đề xuất / Chưa gate** | Lệnh nào đang được dùng, lệnh nào chỉ đề xuất, lệnh nào chưa có điều kiện đo | Lệnh đề xuất đã chạy xanh |

Ba nguyên tắc bắt buộc khi đọc mọi bảng từ §2 trở đi:

1. **22 lỗi Pyright strict toàn repo là nợ có từ trước, không phải lỗi mới của Sprint 7.** Chúng không được xóa, `ignore` hàng loạt hoặc đổi cấu hình để trông như xanh; cũng không được dùng để đánh fail task khác. Ngược lại, scoped xanh không được gọi là "full strict đã đạt".
2. **Review S6-T5 không chạy full pytest.** Reviewer chỉ chạy hai tập hồi quy trọng điểm và các lệnh ghi trong hồ sơ bàn giao. Không được viết lại thành "đã review toàn bộ suite".
3. **Không đặt ngưỡng số khi chưa có điều kiện đo và phê duyệt.** Coverage, latency, throughput, SLA, retention hay cửa deprecation chỉ là gate sau khi owner duyệt kèm điều kiện đo; xem [§83–86](../../official/17-evaluation-and-success-criteria.md#sec-83) và [evaluation §83](../../official/17-evaluation-and-success-criteria.md#sec-83).

## 2. Baseline chất lượng S6 — đối chiếu chính xác

| Hạng mục | Hồ sơ S6 đã ghi / reviewer đã chạy lại | Điều chưa có | Nguồn |
| --- | --- | --- | --- |
| Type-check | `pyproject.toml` đặt `typeCheckingMode = "strict"`, `include = ["src", "tests", "examples"]`, `pythonVersion = "3.13"`. Review S6-T5: scoped `pyright examples/break_glass_access examples/purchase_order_cli` + ba test mới → **0 errors**; full repo `pyright` → **22 errors**. | 22 lỗi nằm ở `src/codology/engine.py`, `money.py`, `outbox.py`, `uow.py` và `tests/resume_support.py`, `tests/test_outbox.py`; chưa có bản đồ file:line/cách xử lý được duyệt. | [pyproject](../../../pyproject.toml), [review S6-T5](../../../artifacts/sprint-6/reviews/S6-T5-C1.md), [author guide §9](../../author-extension-guide.md) |
| Test | Review chạy `pytest -q tests/test_atomic_approval_example.py tests/test_conditional_approval_example.py` → **24 passed** và `pytest -q tests/test_break_glass_access_example.py tests/test_break_glass_access_runtime.py tests/test_purchase_order_cli.py` → **23 passed**; các entry point ví dụ in `ALL CHECKS PASSED` / `RUNTIME CHECKS PASSED`. | **Full pytest suite không nằm trong review**; không có số tổng số test, không có ngưỡng coverage. | [review S6-T5](../../../artifacts/sprint-6/reviews/S6-T5-C1.md), [README chạy kiểm tra](../../../README.md) |
| Lint/format | `ruff check .` → all checks passed; `ruff format --check .` → 98 files formatted (kết quả review). | Không có chế độ CI bắt buộc; cấu hình Ruff chỉ là file config trong repo. | [pyproject](../../../pyproject.toml), [review S6-T5](../../../artifacts/sprint-6/reviews/S6-T5-C1.md) |
| Đóng gói | Hatchling build backend, wheel target `src/codology`, version lấy từ `src/codology/__init__.py` (báo `0.1.0`), `requires-python = ">=3.13"`, `uv.lock`, cài editable qua `uv sync`. | Chưa có wheel/sdist được build/publish, chưa cài sạch ngoài checkout, chưa có kênh phân phối hay license file. | [pyproject](../../../pyproject.toml), [baseline triển khai](implementation-baseline.md), [ma trận F14](../../product-readiness.md) |
| CI/release | Review xác nhận gói bàn giao source/editable tái lập được; snapshot khảo sát không thấy config CI/release. | Không có pipeline, chính sách dependency/security, release notes hay quy trình hỗ trợ. | [review S6-T5](../../../artifacts/sprint-6/reviews/S6-T5-C1.md), [ma trận F14](../../product-readiness.md) |
| Phạm vi runtime của baseline | SQLite file-backed, một process, principal/grant do host dựng trong mã, relay local at-least-once. | Chưa có backend thứ hai được conformance, IAM thật, HTTP/SDK/MCP hay multi-process. | [profile P0](product-scope-profile.md#13-profile-môi-trường-đề-xuất-p0), [đối chứng adapter](adapter-contrast.md) |

**Kết luận baseline:** S6 là mốc bàn giao MVP với quality debt đã được công khai, không phải gate release. 22 lỗi strict và việc full pytest không được chạy là **hai dữ kiện riêng**; không dữ kiện nào được coi là lỗi mới, cũng không dữ kiện nào được hợp thức hóa thành "đạt". Mọi thay đổi code sau này phải giữ nguyên tập scoped xanh và **không thêm lỗi strict mới**; việc xử lý 22 lỗi cũ là đề xuất cần owner phê duyệt (T4-D1).

## 3. Đề xuất phạm vi strict và CI

### 3.1 Bậc gate đề xuất

| Bậc | Phạm vi / lệnh đề xuất | Trạng thái hiện tại | Gate đề xuất | Bằng chứng cần thu | Quyết định |
| --- | --- | --- | --- | --- | --- |
| A — hồi quy trọng điểm | `uv run ruff check .`, `uv run ruff format --check .`, hai tập pytest trọng điểm, scoped `pyright` như [author guide §9](../../author-extension-guide.md) | Đã chạy trong review S6-T5; kết quả ở §2 | Giữ là gate bắt buộc cho mọi thay đổi; không đổi phạm vi để che lỗi | Exit code 0 + số test passed + danh sách path scoped, lưu cùng snapshot/profile của ca | T4-D2 |
| B — full pytest | `uv run pytest` (toàn `testpaths = ["tests"]`) | **Không chạy trong review S6**; chưa có kết quả toàn suite | Đề xuất thành gate chỉ sau khi chạy xanh và ghi rõ môi trường; không dùng coverage số khi chưa duyệt | Log đầy đủ: Python/OS, lệnh, tổng collected/passed/failed/skipped, thời điểm và revision | T4-D2 |
| C — full strict | `uv run pyright` toàn repo | 22 lỗi cũ đã ghi; scoped xanh | Đề xuất đạt 0 errors sau khi xử lý nợ theo T4-D1; **trước đó chỉ báo cáo là nợ, không đánh fail công việc mới vì lỗi cũ và không gọi là gate xanh** | Danh sách 22 lỗi ở mức file:line tại thời điểm sửa, bản ghi "không thêm lỗi mới" giữa hai lần chạy, lệnh và output cuối | T4-D1 |
| D — conformance/hiệu năng | Fixture S8 của [đối chứng adapter](adapter-contrast.md) và protocol [S7-T5](../../sprint-plans/sprint-7.md) | Chưa có kết quả; S7 chỉ viết hợp đồng | Không gate ở S7; ngưỡng nào (nếu có) do owner duyệt với điều kiện đo | Kết quả local/conformance/pilot tách riêng, gắn snapshot/profile; không trộn với kết quả tĩnh | T4-D2, T5 |

### 3.2 Quy tắc xử lý nợ strict

| Quy tắc đề xuất | Lý do | Bằng chứng cần thu |
| --- | --- | --- |
| Đóng băng danh sách 22 lỗi như baseline; mỗi lỗi có owner/path dự kiến khi bắt đầu sửa, không coi là regression của task khác | Tránh đổ lỗi lẫn và tránh "sửa cho xanh" bằng cách nới scope | File:line inventory đối chiếu với output `uv run pyright` hiện tại |
| Không thêm `ignore`, `type: ignore`, exclude path hay nới cấu hình chỉ để giảm số lỗi | Sửa cấu hình không sửa kiểu; làm mất ý nghĩa strict | Diff cấu hình Pyright giữa hai revision + giải thích từng dòng thay đổi (nếu có) |
| Mọi path mới hoặc path đang sửa phải giữ scoped 0 errors; nếu phát sinh lỗi cũ bị kéo vào, ghi rõ "có từ trước" kèm bằng chứng so sánh baseline | Phân biệt lỗi mới và nợ cũ mà không chối bỏ nợ | Output scoped trước/sau, kèm revision và lệnh y hệt |
| Không gộp kết quả scoped xanh thành tuyên bố "repo strict xanh" | Scoped chỉ phủ ví dụ và test mới | Output full-repo pyright được lưu riêng, có nhãn debt |

## 4. Support matrix đề xuất

Đây là **ma trận đề xuất**, không phải danh sách đã kiểm chứng. Điều kiện của P0 vẫn giữ nguyên: SQLite file-backed, một process, gọi hàm Python in-process, host-coded identity ([profile §1.3](product-scope-profile.md#13-profile-môi-trường-đề-xuất-p0)).

| Chiều | Tier 1 đề xuất | Chưa thuộc tier 1 | Bằng chứng hiện có | Bằng chứng cần thu | Quyết định |
| --- | --- | --- | --- | --- | --- |
| Python | CPython 3.13.x, `requires-python = ">=3.13"`, `.python-version` = `3.13`, `pythonVersion = "3.13"` | Python 3.12, 3.14+, PyPy, implementation khác | [pyproject](../../../pyproject.toml), [baseline](implementation-baseline.md), [yêu cầu dev](../../../docs/dev/setup.md) | Log `python -VV` và `uv run python -VV` của host/CI; chạy lại gate A trên đúng patch version định công bố; ghi patch cụ thể vào release note | T4-D3 |
| Hệ điều hành | Hệ điều hành của host/CI nơi gate A tái lập được; từng bản được công bố phải có log tái lập | Linux/macOS/container/kiến trúc CPU khác cho đến khi có log tương ứng | Review S6 ghi kết quả lệnh nhưng **không lưu tên/version OS trong hồ sơ đối chiếu** | Trong log CI ghi OS + version + architecture (`platform`/thông tin hệ thống do môi trường cung cấp), bản SQLite/driver, và đường dẫn tương đối của artifact; không hardcode machine path | T4-D3 |
| Dependency runtime | Không dependency runtime (`dependencies = []`); package `codology` import được không cần DB/credential/SDK | ORM, framework web, SDK backend, broker | [pyproject](../../../pyproject.toml), [cài đặt dev](../../../docs/dev/setup.md) | `uv sync --frozen` trong môi trường sạch + `uv run python -c "import codology; print(codology.__version__)"`; kiểm `uv.lock` khớp manifest | T4-D3, T4-D8 |
| Dependency dev | `pytest>=8.3`, `pyright>=1.1.400`, `ruff>=0.11`, `ipykernel>=7.4.0`, khóa bằng `uv.lock` | Nâng major tool mà chưa chạy lại gate A–C | [pyproject](../../../pyproject.toml), [uv.lock](../../../uv.lock) | Chạy gate A sau mỗi lần cập nhật lock; ghi version tool thực tế trong log CI; chính sách security/advisory do owner chốt | T4-D8 |
| Backend đối chứng | SQLite file-backed, một session vật lý | PostgreSQL/psycopg 3 là **đề xuất đối chứng S8**, chưa phải năng lực hỗ trợ; ORM bị loại trong đề xuất | [đối chứng adapter §2](adapter-contrast.md#2-đề-xuất-backenddriver-và-lý-do-chọn) | Kết quả fixture S8 dùng nguyên declaration/handler; capability overlap và ca read-only/split-session có kết quả quan sát được | T4-D4 |
| Transport/topology | In-process Python, một process | HTTP/REST/GraphQL, SDK sinh tự động, MCP, remote engine | [profile §1.3](product-scope-profile.md#13-profile-môi-trường-đề-xuất-p0) | Chỉ thu bằng chứng nếu owner chọn use case mới; không dùng lựa chọn chưa duyệt để đánh fail | T1-D1/D6 |

Không có OS hay Python nào ở cột "chưa thuộc tier 1" bị xóa khỏi mục tiêu gốc: chúng giữ nhãn chưa chứng minh và có bằng chứng cần thu như trên. Ma trận không đặt số phiên bản PostgreSQL hay ngưỡng hiệu năng làm điều kiện đạt ([adapter contrast §8](adapter-contrast.md#8-chi-phí-vận-hành-và-phần-chưa-ước-lượng-được)).

## 5. Public API, deprecated API và ranh giới tương thích

| Nhóm | Bề mặt hiện có | Đề xuất nhãn | Bằng chứng hiện có | Bằng chứng cần thu / hệ quả | Quyết định |
| --- | --- | --- | --- | --- | --- |
| Declaration và pipeline tĩnh | `codology.declarations`; `load`, `link`, `snapshot`, lỗi Load/Link | Public theo module path hiện tại | [profile §3.1](product-scope-profile.md), ví dụ và test Load/Link | Compat fixture rename host giữ `identity`/lookup; semantic diff S7-T19 | T4-D5 |
| Manifest / execution | `pin_manifest`, `resolve_manifest`, `encode_manifest`, `decode_manifest`, `manifest_digest`; `invoke`, `approve`, `reject`, `resume`, `reconcile` | Public theo module path hiện tại; facade package root là lựa chọn mở | [profile §3.1](product-scope-profile.md); import hiện tại ở `codology.actions.engine`/`codology.actions.results`, không re-export ở `codology.__init__` | Quyết định D2 của T1: giữ path hiện tại hay thêm facade; nếu thêm, compat test cho cả hai đường import | T4-D5 (nối T1-D2) |
| Ports/adapter/relay | `codology.actions.ports`, `codology.adapters.sqlite.provider` (`SQLiteProvider`), `deliver_committed`, `read_effect_status` | Public là extension point; schema bảng SQLite **không** public | [profile §3.1](product-scope-profile.md), [đối chứng adapter §4](adapter-contrast.md#4-capability-overlap-với-sqlite) | Fixture S8 đổi mapping vật lý mà không đổi declaration/handler; capability thiếu fail closed | T4-D4/D5 |
| Internal | Module bắt đầu `_`, helper không có trong guide, cột/bảng SQLite vật lý | Không cam kết; có thể đổi không báo trước | [profile §3.1](product-scope-profile.md) | Kiểm tra import/comment không lệ thuộc internal; không cần migration note cho internal | T4-D5 |
| Error envelope | Mã `DENIED`/`REJECTED`/`StalePlan`/`UNKNOWN`, `UnsupportedSecureQuery` | Có mã nhưng **chưa có schema error versioned, chưa cam kết redaction** | [trust model §4.2](trust-model.md#42-query-và-metadata) | Definition cho error code + ví dụ không lộ tồn tại; thuộc T3-D6/F13, không tự tính public ổn định | T4-D5/T3-D6 |
| Deprecated | Hiện **không có API nào được công bố deprecated** | Đề xuất quy trình: công bố trong changelog + migration note → ghi nhãn deprecated → chỉ gỡ sau quyết định owner | [CHANGELOG](../../../CHANGELOG.md), [evolution contract](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) | Cửa deprecation và thời gian giữ tương thích chỉ thành gate khi owner duyệt; không tự đặt số chu kỳ | T4-D6 |

## 6. Phiên bản contract, data và artifact

| Lớp | Nguồn sự thật hiện có | Trạng thái | Quy tắc đề xuất | Bằng chứng cần thu | Quyết định / sprint |
| --- | --- | --- | --- | --- | --- |
| Package | `src/codology/__init__.py` → `0.1.0`; Hatchling dynamic version | Local | SemVer cho package; version publish là bất biến, không sửa tại chỗ | Build wheel/sdist từ revision đã ghim, đọc metadata version, cài vào env sạch | T4-D7, S10/S13 |
| Definition / contract | `identity` + `version` khai báo tường minh; lookup không có `latest` | Static + local | Giữ `identity` khi host rename; PATCH/MINOR/MAJOR theo [bảng SemVer](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning); đổi thân handler vẫn publish PATCH kèm digest mới | Fixture semantic diff: additive, rename host, đổi type/nullability/unit, cardinality/visibility, key/export; old consumer + data qua migration | T4-D6, S7-T19 → S10 |
| Ref | `VersionedRef` mang type + definition version + key + instance revision | Local, in-process | Hai version khác nghĩa phải được ghi riêng; public wire ref là lựa chọn riêng, không mặc định | Round-trip/reject biến dạng chỉ nếu owner chọn public wire | T4-D5, S7-T12 → S10 |
| Artifact | `pin_manifest` ghim revision + SHA-256 bytes module; `manifest_digest` định danh pin | Local | Artifact đã pin không đổi tại chỗ; thiếu/sai digest/closure fail closed; publish ký/kênh bất biến **chưa có** | Artifact lifecycle S10: publish, migrate, rollback/restart với pending giữ đúng revision, artifact thiếu fail closed | T4-D6/T3-D5, S10 |
| Data / physical schema | Bảng SQLite của example/adapter; `ResourceBinding` map identity/version/table/column/key/revision/tenant/scope/currency | Local; **schema không phải public contract** | Không hứa đổi tên cột hay hoán đổi DB trước conformance; mức mapping do T18 chốt | Cùng declaration/handler, mapping vật lý khác giữa SQLite và backend đối chứng; sai mapping chặn ở biên tương ứng | T4-D6, S7-T18 → S8 |
| Error/result schema | `ActionResult`/`ExecutionRecord`/effect status trong code và consumer contract | Local, chưa versioned | Không công bố schema ổn định khi chưa có definition + compat test | Định nghĩa field/mã, test old consumer đọc envelope mới | T4-D5, S10 |

Chương trình SemVer ở [evolution contract §2.2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) là **thiết kế hợp đồng**, không phải bằng chứng tương thích đã chạy. Không suy ra khả năng migrate, rollback hay public/wire compatibility từ manifest pin hiện có.

## 7. Build/install và kênh phân phối

| Bước | Hiện trạng S6 | Đề xuất | Bằng chứng cần thu (không chạy trong S7) | Quyết định |
| --- | --- | --- | --- | --- |
| Build | Hatchling wheel config; chưa thấy wheel/sdist được build trong hồ sơ | `uv build` tạo wheel + sdist từ revision đã ghim; kiểm nội dung package chỉ chứa `src/codology` | Log build + metadata version + liệt kê file trong artifact | T4-D7 |
| Install | `uv sync` cài editable + nhóm dev; repro tách biệt bằng `UV_PROJECT_ENVIRONMENT=.tmp/verify/venv` | Cài wheel vào env sạch **ngoài checkout**, không dùng source tree; chạy gate A từ env đó | Lệnh, `python -VV`, output import/version, kết quả gate A; path tương đối trong `.tmp/` | T4-D7 |
| Kênh phân phối | Không có kênh, publish pipeline hay signing | Chọn giữa artifact store nội bộ do host/owner vận hành và kênh công khai; không tự publish | Chính sách tên/kênh, quyền publish, kiểm tra artifact/pull sạch, supply chain theo [trust model §4.6](trust-model.md#46-artifact-và-secrets) | T4-D7, T3-D5 |
| License/ownership | Không có license file trong snapshot đã đối chiếu | Owner chọn license và chủ sở hữu phát hành trước khi công bố kênh | Quyết định owner ghi trong roadmap; file license được thêm khi có quyết định | T4-D7 |
| Dependency/security | `uv.lock` khóa dev dependency; chưa có policy advisory/rotation | Chính sách cập nhật lock, review dependency mới (kể cả `psycopg` đề xuất ở T2), xử lý advisory do owner chốt | Log `uv lock --check`/`uv sync --frozen`, danh mục dependency thực tế, kết quả quét advisory nếu có công cụ được duyệt | T4-D8 |
| Release notes/support | Chưa có quy trình hỗ trợ hay ownership | Ghi thay đổi public/deprecated, migration note và giới hạn đã biết cho mỗi bản; ownership vận hành thuộc S7-T6 | Changelog + release note đối chiếu SemVer; không tự nhận deploy hay SLA | T4-D6, T7 |

## 8. Quyết định owner cần chốt

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trạng thái | Bằng chứng cần thu | Ảnh hưởng |
| --- | --- | --- | --- | --- |
| T4-D1 | Khi nào full-repo strict 0 errors thành gate và ai xử lý 22 lỗi cũ | Giữ gate A; xử lý nợ theo §3.2, gate C chỉ sau khi owner duyệt | Inventory file:line + output trước/sau + xác nhận không thêm lỗi mới | S8–S13 mọi thay đổi code |
| T4-D2 | Bậc CI bắt buộc và phạm vi từng bậc | Bậc A bắt buộc; B/C đề xuất; D chỉ sau owner duyệt ngưỡng | Log CI cho từng bậc với revision và môi trường | F11, S10–S13 |
| T4-D3 | Python/OS/dependency tier 1 được công bố | CPython 3.13.x, OS có log tái lập, dev dep khóa bằng `uv.lock` | `python -VV`, OS/arch, `uv sync --frozen`, kết quả gate A | F14, S13 |
| T4-D4 | Backend nào thuộc matrix hỗ trợ | SQLite P0; PostgreSQL/psycopg là đối chứng S8, chưa là cam kết | Fixture S8 và bảng capability có kết quả quan sát | F10, T2, S8 |
| T4-D5 | Bề mặt public, facade package root và error schema versioned | Giữ module path hiện tại; facade/error schema là lựa chọn mở nối T1-D2/T3-D6 | Compat test cho import; definition error + ca không lộ tồn tại | F13, S10 |
| T4-D6 | Quy tắc SemVer cho contract/data/artifact và cửa deprecation | Theo §6; không tự đặt thời gian deprecation hay migrate gate | Semantic diff + old consumer/migration/rollback; release note | C03/C07/C11/C12, S7-T19, S10 |
| T4-D7 | Build, cài sạch, kênh và license | Wheel/sdist + env sạch; kênh/license do owner chọn trước publish | Log build/install + quyết định kênh/license | F14, S10/S13 |
| T4-D8 | Chính sách dependency/security và thêm driver đối chứng | Giữ `uv.lock`; `psycopg` chỉ thêm khi owner duyệt | `uv lock --check`, danh mục dep, advisory review | T2 §8, S8 |

## 9. Tự đối chiếu S7-T4, non-claims và liên kết

| Tiêu chí S7-T4 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Baseline S6 đúng: strict Pyright 22 lỗi đã ghi, full pytest không nằm trong review | §2 (nguồn, file, scoped 0 errors, 24+23 passed, không full suite) | Đối chiếu hồ sơ, không chạy lại |
| Đề xuất phạm vi strict/CI | §3 (bậc A–D, quy tắc nợ) | Đề xuất, chờ T4-D1/D2 |
| Support matrix Python/OS/deps | §4 (có cột chưa có bằng chứng và bằng chứng cần thu) | Đề xuất, chờ T4-D3/D4/D8 |
| Public/deprecated API | §5 (public/internal, facade mở, không có deprecated hiện tại) | Đề xuất, chờ T4-D5/D6 |
| Phiên bản contract/data/artifact | §6 (sáu lớp, nguồn sự thật, bằng chứng cần thu) | Đề xuất, chờ T4-D6 |
| Build/install và kênh phân phối | §7 (build, cài sạch, kênh, license, release notes) | Đề xuất, chờ T4-D7 |
| Mỗi quyết định có bằng chứng cần thu | Cột "Bằng chứng cần thu" ở §3–§7 và bảng §8 | Đáp ứng; chưa thu ở S7 |
| Không hợp thức hóa baseline đỏ / không coi là lỗi mới | §1 nguyên tắc 1, §2 kết luận, §3.2 | Tuân thủ |

**Non-claims**

- Không có lệnh build, lint, type-check hay test nào được chạy lại trong Sprint 7 bởi tài liệu này; mọi số liệu ở §2 là trích review S6-T5 và hồ sơ đã ghi.
- Không tuyên bố full pytest xanh, full-repo strict xanh, wheel/sdist tồn tại, cài sạch ngoài checkout thành công, CI chạy được hay kênh phân phối/license đã có.
- Không đổi P0, không thêm capability M/O, không xóa mục tiêu F/C, không sửa [status plan](../../sprint-plans/sprint-7.md), [profile](product-scope-profile.md), [đối chứng adapter](adapter-contrast.md) hay [trust model](trust-model.md) đã bàn giao.
- Không đặt ngưỡng số, SLA, cửa deprecation hay quyết định release; không tự nhận quyền publish/deploy/commit/push.
- Không ghi PASS cho runtime, production hay release; §3–§7 là hợp đồng đề xuất và phương án thu bằng chứng.

**Liên kết**

- [Sprint 7 — hợp đồng và phương án kiểm chứng](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận sản phẩm F/C](../../product-readiness.md)
- [Review bàn giao S6-T5](../../../artifacts/sprint-6/reviews/S6-T5-C1.md) · [Hướng dẫn author §9](../../author-extension-guide.md) · [README sản phẩm](../../../README.md) · [Tài liệu developer](../../../docs/dev/README.md) · [pyproject](../../../pyproject.toml) · [uv.lock](../../../uv.lock)
- [Implementation baseline](implementation-baseline.md) · [Product scope profile](product-scope-profile.md) · [Adapter contrast](adapter-contrast.md) · [Trust model](trust-model.md)
- [Evolution & cross-domain](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) · [Developer contract](developer-contract.md) · [Consumer contract](consumer-contract.md)
- [Đánh giá §83–86](../../official/17-evaluation-and-success-criteria.md#sec-83) · [Changelog](../../../CHANGELOG.md)
