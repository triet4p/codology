# Cấu trúc nguồn — bản đồ thư mục cấp repo

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Đây là bản đồ duy nhất về vai trò từng thư mục trong repo. Mọi thay đổi thêm,
đổi tên hoặc retire một thư mục cấp cao phải sửa trang này trước (và các link
tới nó), thay vì để từng tài liệu tự suy ra từ cây thư mục. Trang này cố ý
không liệt kê từng file: danh sách file chi tiết mục rữa rất nhanh. Vai trò
theo *module sở hữu* nằm ở mục 2, chi tiết hợp đồng nằm ở các trang được link.

Nguyên tắc đặt chỗ: hỏi "ai tiêu thụ thứ này, và nó được cài/chạy như thế nào?"
— thư viện phát hành, kịch bản học, regression test, harness đối chứng, hay
package cài độc lập. Mỗi vai trò có một nhà duy nhất dưới đây; vật liệu dùng
chung cho hai vai trò nằm ở nhà sở hữu của nó và các nhà còn lại dẫn link tới,
không sao chép.

## 1. Thư mục cấp repo

| Thư mục | Vai trò | Tracked / vào wheel? | Đặt ở đây | Không đặt ở đây |
|---|---|---|---|---|
| `src/codology/` | Thư viện `codology` — phần duy nhất được đóng vào *wheel* của core (`[tool.hatch.build.targets.wheel] packages = ["src/codology"]` trong `pyproject.toml`); sdist theo mặc định hatchling gồm cây được track (`tests/`, `docs/`, `conformance/`,…), không giới hạn ở `src/codology/` | Tracked; vào wheel (sdist gồm cả cây track) | Declarations, model, read, actions, host, adapter tích hợp sẵn, `adapter_sdk`, author tooling, plugin registry, artifact build/channel của thư viện | Kịch bản mẫu, test, harness, DB thật/credential, logic chỉ để phục vụ một ví dụ |
| `tests/` | Regression test của repo (pytest) | Tracked; không vào wheel | `test_<domain>.py` theo đúng tên miền module sở hữu; module hỗ trợ dùng chung (`conftest.py`, `*_support.py`, `*_inputs.py`, `*_runner.py` — không tự collect); `typing/` cho kiểm `assert_type`/lỗi kiểu có chủ đích; `run_tiers.py` + `test_tiers.json` là selector lane versioned | Mã thư viện (đưa vào `src/`), fixture chỉ dùng bởi một kịch bản học (đưa vào `examples/<scenario>/`) |
| `examples/` | Kịch bản học/chạy được, một thư mục cho một kịch bản | Tracked; không vào wheel | Scenario có `__main__.py` chạy bằng `python -m examples.<scenario>`: `procurement_finance`, `break_glass_access`, `atomic_approval`, `conditional_approval`, `purchase_order_cli` (CLI consumer), `governed_read`, `replenishment`; `domain_read`, `inbox_contract`, `library_queue_traversal` có README riêng, không `__main__`. Riêng `logical_projection` và `evolution_binding`/`evolution_candidate`/`evolution_pending` là module lab/hỗ trợ không có entry point (không `__main__`, không README) — được test và ví dụ khác import. Wiring/SQL/seed của chính kịch bản nằm trong thư mục kịch bản đó | Logic dùng chung nhiều kịch bản/thư viện; bằng chứng đối chứng chính thức (đó là `conformance/`); package cài độc lập (đó là `consumer_packages/` hay `adapter_packages/`) |
| `conformance/` | Harness đối chiếu hợp đồng/capability giữa các backend và topology, chạy bằng `uv run python -m conformance` (exit `0`=đạt, `2`=thiếu điều kiện chạy và báo rõ, `1`=ca đã chạy bị fail) | Tracked; không vào wheel | Runner/topology/fixture hai tenant, observer đọc độc lập, các ma trận theo backend (`postgres*`, `queue_read_*`, `value_matrix`…) | Adapter sản phẩm hay tuyên bố hỗ trợ: conformance PostgreSQL tại đây là bằng chứng đối chứng, không phải cam kết support (xem [profile](profile-compatibility.md)); mã thư viện |
| `consumer_packages/<package>/` | Consumer cài độc lập: một distribution riêng với `pyproject.toml` riêng (hiện có `host_tool_consumer`) | Tracked; không vào wheel core, phát hành/cài như wheel riêng | Client mẫu cho *người tiêu thụ* Codology/host tool catalog; khai báo phụ thuộc bản thân tới `codology` ở mức distribution, không import nội bộ core ngoài hợp đồng đã công bố | Mã dùng chung với nhiều consumer (đưa vào `src/codology/`), kịch bản học một lần (đó là `examples/`) |
| `adapter_packages/<package>/` | Adapter tham chiếu cài ngoài core: distribution riêng (hiện có `replenishment_reference_adapter`) | Tracked; không vào wheel core, phát hành/cài như wheel riêng | Adapter ngoài viết qua `codology.adapter_sdk`/plugin convention, phụ thuộc `codology`, được host chọn tường minh; là mẫu cho tác giả adapter bên ngoài | Adapter tích hợp sẵn của core (đó là `src/codology/adapters/<backend>/`) |
| `native/rust/` | Workspace Rust bản địa: `codology-ir` (đọc IR động), `codology-wire` (codec seed), `generated/replenishment-domain` (sinh bởi `codology.author.rust_domain_gen`, không sửa tay), `replenishment-consumer` (binary A) | Tracked; không vào wheel | Consumer/SDK bản địa đọc IR + corpus A, build bằng Cargo không cần Python | Mã Python của core (`src/codology/`); crate đã phát hành 1.x |
| `native/typescript/` | Workspace TypeScript bản địa (Node + TypeScript ghim): `@codology/minimal-ir` (đọc IR động), `@codology/wire-seed` (codec seed, Int64 qua `bigint`), `generated/replenishment-domain` (sinh bởi `codology.author.ts_domain_gen`, không sửa tay), `consumer/` (CLI consumer A) | Tracked; không vào wheel | Consumer/SDK bản địa đọc IR + corpus A, build bằng npm/TypeScript không cần Python | Mã Python của core (`src/codology/`); package npm đã phát hành 1.x |
| `docs/dev/` | Tài liệu developer: cài đặt, kiểm tra, vận hành, hợp đồng kỹ thuật đang duy trì | Tracked; không vào wheel | Cách làm và lệnh chạy được hôm nay; trang này là bản đồ thư mục. Điểm vào: [mục lục developer](README.md) | Tuyên bố tầm nhìn sản phẩm dài hạn (đó là `docs/official/`); kế hoạch theo sprint (đó là `docs/sprint-plans/`) |
| `docs/official/` | Chuẩn thiết kế/sản phẩm: vision, meta-model, design (kèm `design/`, `deep-dives/`) | Tracked | Nội dung có tính chuẩn lâu dài mà `docs/dev/` dẫn chiếu tới | Hướng dẫn thao tác ngắn hạn, log công việc |
| [`docs/next-roadmap/`](../next-roadmap/index.md) | Định hướng sản phẩm Codology 1.0.0 và các hợp đồng mục tiêu | Tracked | Compiler, runtime, IR, SDK, tương thích và tiêu chí nghiệm thu liên ngôn ngữ | Trạng thái sprint, hướng dẫn dùng bản đã phát hành, bằng chứng chạy |
| `docs/sprint-plans/` | Kế hoạch sprint theo giai đoạn | Tracked | Tiêu chí và phân công theo sprint — nơi *duy nhất* trong tài liệu bền nên nêu ID sprint/task | Bằng chứng chạy, hợp đồng API |
| `docs/` (thư mục con còn lại và file lẻ ở gốc `docs/`) | Tài liệu tổng quát ngoài các nhóm trên: `PLAN.md`, `ROADMAP.md`, `product-readiness.md`, `author-extension-guide.md`, `research/`, file lẻ khác | Tracked | Roadmap/readiness và tài liệu còn lại; khi một file lớn lên theo một vai trò ở trên thì chuyển vào đúng nhóm đó | — |
| `.github/workflows/` | CI của repo | Tracked | Workflow mặc định `regression.yml` (PR/push `main`) và `proof.yml` (gọi thủ công theo claim) — chi tiết lệnh trong [testing](testing.md) | Script cục bộ, secret thật |
| `rules/` + `aw-swe.lock` (root) | Rule catalog aw-swe vendor từ binary (`aw-swe catalog init --trigger python`) và pin Ruff/digest | Tracked | Chỉ cập nhật bằng re-vendor; không sửa tay record | Mã nguồn, cấu hình dự án |
| `.swe/` | Policy và scope manifest aw-swe của project | Tracked khi commit (approved ref) | `policy.toml`; `scope/<task>.toml` là approved ref để `check`/`receipt` đọc khi phán quyết | Bằng chứng chạy thô (thuộc `artifacts/` cục bộ) |
| `skills/<skill>/` | **Dự trữ, chưa tồn tại.** Nơi công bố skill agentic cho người dùng Codology tại repo root này | Khi được tạo: tracked; không vào wheel, không bị thư viện import | Mỗi skill một thư mục gồm `SKILL.md`, reference cần thiết và script hỗ trợ nếu có; đường dẫn trong skill tương đối theo thư mục skill | Mã thư viện (skill *dùng* thư viện qua API công khai, không thay thế nó) |
| `.agents/memory/` | Bộ nhớ agent của repo (quyết định/bài học đã ghi) | Tracked | Decision/lesson đã chốt cho các agent làm việc trong repo này | Tài liệu người dùng, bằng chứng phát hành |

File ở gốc repo: `README.md` (trang sản phẩm), `CHANGELOG.md` (lịch sử người
dùng thấy), `AGENTS.md` (hướng dẫn agent làm trong repo), `pyproject.toml` +
`uv.lock` (build, phụ thuộc, cấu hình Ruff/Pyright/pytest), `.python-version`.

### Thư mục cục bộ — không phải nhà của mã nguồn

Các thư mục sau bị `.gitignore` giữ ngoài lịch sử và chỉ tồn tại trên máy làm
việc. Không đặt mã nguồn, test hay tài liệu bền vào đây, và tài liệu công khai
không được dẫn link vào chúng như bằng chứng duy nhất:

| Thư mục | Vai trò thật |
|---|---|
| `artifacts/` (gốc repo) | Hồ sơ làm việc cục bộ của agent/worker (state, checkpoint, evidence theo sprint). **Phân biệt với** `src/codology/artifacts/`, module thư viện được đóng vào wheel. File mới viết vào `artifacts/` là cục bộ ngay cả khi thư mục từng chứa file được track trong lịch sử; muốn công bố một kết quả thì viết lại thành tài liệu ở `docs/` với link bền. Sau cutover lịch sử công khai, thư mục gốc `artifacts/` không được track: liên kết cũ vào đây chỉ vị trí hồ sơ cục bộ, có thể không phân giải được trong bản clone mới và không phải bằng chứng truy cập được công khai |
| `experiments/` | Scratch thử nghiệm cục bộ; một thử nghiệm chỉ thành mã nguồn bền khi được chuyển vào `examples/`, `tests/` hoặc `conformance/` đúng vai trò |
| `.tmp/`, `.venv/`, `dist/`, `build/`, cache (`.pytest_cache/`, `.ruff_cache/`, `__pycache__/`) | Scratch, môi trường và đầu ra build cục bộ; `dist/` là nơi `uv build` ghi wheel/sdist, không phải nguồn |

## 2. `src/codology/` theo module sở hữu

Root `codology` (`__init__.py`) chỉ re-export nhóm portable và không import
host, adapter hay driver lúc import. Đường import công khai do
[ma trận tương thích](profile-compatibility.md#profile-matrix) quyết định,
không suy ra từ việc module nằm trong package hay có trong `__all__`.

| Module | Sở hữu |
|---|---|
| `declarations/` | Metadata backend-independent: primitive, behavior, handler convention, annotation thô (resolve ở Link) |
| `model/` | Pipeline tĩnh thuần: `loading` (thu thập/kiểm identity+field), `linking` (resolve reference/export/kind/chữ ký handler), `snapshot`, `validation`, `manifest` và `read_manifest` (digest/pin revision chính xác); `value_types` là kiểu logic dùng chung; `ir` giữ chiếu/canonical bytes lịch sử `/1`; `structural_ir` đọc tài liệu `/2`, còn `structural_ir_export` chiếu đủ closure từ mô hình đã Link và phát JCS bytes; `module_projection`/`object_projection` là các lát cắt nội bộ; `wire_seed` là codec payload seed theo tài liệu IR |
| `read/` | Hợp đồng đọc portable: mapping/binding không connection, query có policy, link graph/plan/traversal, typed object, exact-read và durable locator (port, không store) |
| `actions/` | Runtime ghi: binding/ports/uow, `engine` (invoke/reconcile), `resume`, ledger/waiting/results/decision (hợp đồng và record dùng chung), outbox/relay cục bộ, function call |
| `host/` | Authority và composition do host sở hữu: `authority/` (account/tenant/grant/credential/session/policy/key/recovery), `read/` (governed read do host phát hành), invoke/preview/approval/break-glass, console/launcher/RPC/operator. Ngoài biên portable: caller cần symbol của host thì dùng đường canonical `codology.host.*` |
| `adapters/` | Provider tích hợp sẵn *trong wheel core*: `sqlite/`, `postgres/`, `databricks/` và `value_codec` dùng chung không mở connection. **Khác với** `adapter_packages/` — adapter cài ngoài core |
| `adapter_sdk/` | Hợp đồng cho adapter ngoài: binding request và conformance theo capability để `adapter_packages/` (và adapter của người dùng) cài và kiểm mà không sửa core |
| `author/` | Tooling tác giả không đọc backend: inspection tĩnh, semantic diff, testkit; `compiler_api` (check, export `/1`, export structural `/2` + chẩn đoán) và `cli` (console script `codology`) |
| `evolution/` | Báo cáo semantic diff có tuần tự hoá ổn định, ghép cặp definition theo identity/owner/kind từ hai revision khai báo rõ, delta cấu trúc/hành vi, dependency impact và `cli` (console script `codology-diff`) |
| `artifacts/` (module) | Build/verify artefact, kênh phân phối theo digest, candidate/install và resolve revision đã pin — mã thư viện, không phải thư mục hồ sơ ở gốc repo |
| `plugins/` | Registry plugin của host (đăng ký từ metadata, activate tường minh); package plugin cài độc lập nằm ở `consumer_packages/`/`adapter_packages/` theo vai trò của chúng |
| `errors.py`, `money.py`, `py.typed` | Lỗi dùng chung của package, `MinorMoney` và marker kiểu cho người dùng type-checker |

Entry point `python -m codology` không tồn tại (không có `__main__.py` trong
`src/codology/`); điểm chạy của repo là `python -m examples.<scenario>` và
`python -m conformance` như bảng trên.

## 3. Đặt một thứ mới vào đâu

- Symbol/hợp đồng mới thuộc thư viện → module sở hữu trong `src/codology/`
  (mục 2); chỉ re-export ở root khi thuộc nhóm portable theo
  [profile](profile-compatibility.md#profile-matrix).
- Backend tích hợp sẵn mới → `src/codology/adapters/<backend>/`. Adapter mà
  người ngoài cài riêng → `adapter_packages/<package>/` với `pyproject.toml`
  riêng, qua `adapter_sdk`.
- Client/consumer mẫu mà người dùng cài riêng → `consumer_packages/<package>/`.
- Kịch bản để học/chạy một lần → `examples/<scenario>/`; cần đối chiếu hợp
  đồng giữa backend/topology → `conformance/`; cần khóa hồi quy → `tests/`.
- Cách làm/lệnh mới cho developer → `docs/dev/`; chuẩn thiết kế mới →
  `docs/official/`; việc theo sprint → `docs/sprint-plans/`.
- Skill agentic công bố kèm repo → `skills/<skill>/` (mục 1, đang dự trữ).
- Bằng chứng/hồ sơ của một lượt làm việc → `artifacts/` cục bộ; muốn nó sống
  bền thì viết thành lệnh/tài liệu tái lập được ở `docs/dev/` hoặc test ở
  `tests/`. Thử-và-bỏ → `experiments/` hoặc `.tmp/` rồi xóa.

Cấm kỵ chung, áp mọi thư mục: credential/secret thật; đường dẫn tuyệt đối hay
máy cụ thể; ID sprint/task trong tên file, identifier hay doc comment của mã
durable (ID giai đoạn chỉ sống ở `docs/sprint-plans/`, `artifacts/` cục bộ và
commit message); DB/wheel/cache sinh ra nằm tracked. Không chuyển logic vào
ví dụ/harness/provider chỉ để né một cạnh import cấm ở mục 4.

## 4. Ranh giới recovery và effect

`src/codology/` là package runtime. Đặt hợp đồng và record dùng chung tại các
module sở hữu chúng (`ledger`, `waiting`, `results`, `decision`, `outbox`);
bộ điều phối invoke ở `engine` và resume ở `resume`; giao thức relay ở
`relay`; provider cụ thể ở `codology.adapters.sqlite.*` hoặc
`codology.adapters.postgres.*`. Host composition (`codology.host.*`), ví dụ
(`examples/`) và harness đối chứng (`conformance/`) nằm ngoài các hợp đồng
runtime. Thay đổi mã mới nên ở module chịu trách nhiệm trực tiếp; không chuyển
logic sang ví dụ/harness hoặc provider chỉ để né một cạnh cấm.

Check dependency hiện hành áp dụng cho mười một module: `ledger`, `results`,
`decision`, `waiting`, `outbox`, `relay`, `engine`, `resume`,
`adapters.postgres.relay`, `adapters.postgres.redrive`,
`adapters.postgres.containment`. Nó cấm:

- Các hợp đồng `ledger`, `results`, `decision`, `waiting` phụ thuộc ngược vào
  `engine`/`resume`, `relay`/`relay_adapter`, provider cụ thể
  (`codology.adapters.sqlite.*` hoặc `codology.adapters.postgres.*`) hoặc
  wiring `codology.host.*`, `examples`, `conformance`.
- `outbox` phụ thuộc vào `relay`/`relay_adapter`, provider cụ thể hoặc wiring
  host/example/conformance.
- `relay` phụ thuộc vào `outbox`, `engine`, `resume`, `decision`,
  `relay_adapter`, provider cụ thể hoặc wiring host/example/conformance.
- `engine`, `resume`, `decision` phụ thuộc vào `relay_adapter`, provider cụ
  thể hoặc wiring host/example/conformance.
- `adapters.postgres.relay`, `adapters.postgres.redrive`,
  `adapters.postgres.containment` phụ thuộc vào `outbox`, `engine`, `resume`,
  `decision`, `relay_adapter` hoặc wiring host/example/conformance. Các module
  PostgreSQL này không phụ thuộc provider cụ thể khác; ngoại lệ cạnh cùng
  backend được nêu dưới đây.

Đây là các cấm cụ thể theo module, không phải allowlist toàn package hay yêu
cầu đồ thị import không có chu kỳ. `engine → outbox`,
`relay_adapter → relay`, `adapters.postgres.relay → relay` và các cạnh cùng
backend `adapters.postgres.redrive → adapters.postgres.relay`,
`adapters.postgres.containment → adapters.postgres.relay` được phép và có
test. `adapters.postgres.relay` cũng được phép dùng codec `ledger`; SCC
`ledger/query/schema/value_codec` cũ đã được cắt và `query`/`schema` hiện ở
`read/`, không tạo chu kỳ mới. Mọi cạnh ngoài tập/module và quy tắc trên không
được check này cưỡng chế. Không có ngoại lệ package-wide. Hai composition
private cùng backend đang được giữ ngoài phạm vi check là
`resume_adapter → adapter` và `adapters.postgres.approval →
adapters.postgres.unit`; chúng không phải API công khai hay giấy phép cho cạnh
mới.

Đường import public được xác định bởi
[ma trận tương thích](profile-compatibility.md#profile-matrix), không suy ra từ
việc module nằm trong package hoặc tên xuất hiện trong `__all__`. Test biên
xác nhận một số import hiện hành: các tên relay local ở `codology` root,
`codology.actions.engine.invoke`/`reconcile`,
`codology.actions.results.reconcile`, và
`codology.actions.resume.resume`/`reconcile_execution`. Đây không phải cam kết
cho helper/private path khác; dùng hợp đồng và profile đã công bố để phân loại.
Không mô tả implementation nội bộ như API được hỗ trợ.

Root `codology` chỉ re-export nhóm portable và không import host, adapters hay
driver ở thời điểm import; caller cần symbol của host/adapters/tooling author
dùng đường canonical tương ứng.

## 5. Đường import cũ → đường canonical (đổi một lần)

Trước phát hành `0.1.0`, các module sau từng nằm ở root `codology` (hoặc ở
package phẳng tương ứng) và đã chuyển sang đường canonical dưới đây. Đây là
đổi đường một lần, **không có alias tương thích cho đường cũ**; root
`codology` chỉ còn re-export nhóm portable (model, read, actions, author
inspection tĩnh, money, errors) cùng `__version__` và `py.typed`, để import
base không cần driver hay I/O. Tên trước đây lấy qua `from codology import ...`
thuộc adapter/host/tooling author nay dùng `codology.adapters.*`,
`codology.host.read.*`, `codology.author.diff`/`codology.author.testkit`.

| Đường cũ | Đường canonical hiện hành |
| --- | --- |
| `codology.value_codec.LogicalType` | `codology.model.value_types.LogicalType` (`from codology import LogicalType` không đổi) |
| Load/Link/Snapshot, validate tĩnh và manifest ở package gốc | `codology.model.loading` / `linking` / `snapshot` / `validation` / `manifest` / `read_manifest`; `preflight_binding()` từng ở `codology.authoring`, nay `codology.adapters.sqlite.preflight` |
| `codology.query`, `query_policy`, `schema`, `function_read`, set-read contract/compare, Link graph/plan/discovery/query/traversal | `codology.read.<tên>`; `ResourceBinding`: `codology.adapter` → `codology.read.mapping` (provider SQLite nay là `codology.adapters.sqlite.provider`, không còn định nghĩa record này) |
| Typed record/key và cổng đọc ở root | `codology.read.typed_object`, `codology.read.exact_read`, `codology.read.durable_locator`; phần SQLite: `codology.adapters.sqlite.typed_provider`, `exact_read`, `durable_store`, `storage` |
| Runtime Action/workflow ở root | `codology.actions.binding`, `ports`, `engine`, `uow`, `gate_support`, `write_scope`, `ledger`, `results`, `waiting`, `decision`, `resume`, `outbox`, `relay` |
| Thực thi SQLite ở root | `codology.adapters.sqlite.provider` (`SQLiteProvider`, `SQLiteUnitOfWork`, `SQLiteDecisionUnit`), `guarded_sql`, `link_execution`, `link_routes`, `set_read`, `resume`, `relay`, `preflight`; encoding vật lý dùng chung ở `codology.adapters.value_codec`; `TypedProvider`/`TypedUnit` ở `codology.adapters.sqlite.typed_provider` |
| `codology.postgres_*` | `codology.adapters.postgres.adapter` (`bind_postgres`), `binding`, `unit`, `approval`, `link_routes`, `relay`, `redrive`, `containment` |
| `codology.author_diff*`, `codology.author_testkit` | `codology.author.diff`, `diff_model`, `diff_rules`, `diff_types`, `testkit`; `describe_authored_model()` vẫn ở `codology.author.inspection` |
| `codology.artifact_build`, `artifact_channel`, `revision_resolution` | `codology.artifacts.build`, `channel`, `revision_resolution` |
| Rehearsal migration SQLite ở root (`codology.schema_migration` và các module gốc tương ứng) | `codology.adapters.sqlite.schema_migration`, `migration_support`, `migration_plan`, `representation` |

Các định dạng `codology.manifest/1` và `codology.manifest/2`, encoding
durable, ranh giới transaction/commit cùng ngữ nghĩa approval/resume,
idempotency theo `request_key`, outbox và relay giữ nguyên; tên symbol ở root
cho phần portable giữ nguyên. Profile PostgreSQL vẫn experimental, không
export ở root, driver `psycopg` vẫn import lazy và host vẫn cấp
DSN/role/schema/catalog tường minh. Runner evidence đã ghim trong `artifacts/`
là bản lịch sử, không phải đường import hiện hành.
