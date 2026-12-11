# S36-T08-A1 — Mapping shared vs kept (provision candidate trùng)

Cơ sở: clone profiles `S36-T01-A1.md`/`S36-T01-A1-baseline.json`. Chỉ orchestration cơ học tương đương được gộp; pins, trust manifests, oracles và expected rows từng lane giữ nguyên. Không có thay đổi nào trong `src/`.

## 1. Book / Loan / traversal candidate inputs (62% / 61% / 61% → biến mất khỏi top clone)

Module chung mới: `tests/candidate_provision_support.py` (743 dòng) — engine tham số hoá bằng `CandidateInputSpec`, mỗi lane module còn ~114–129 dòng.

- **Shared (cơ học):** `_document`, `_relative`, `_snapshot`, `_roles`, `_app`, `_candidate`, `load_candidate_inputs`, `_write_json`, `_run_lab` (qua `run_command` với prefix/stderr-limit/strip của họ lab), `_materialize_source` (git worktree), `_discard_source`, `_check_revision`, `_build_root` (build offline + provenance), `dependency_pins` (không closure-assert), `_stage_app` (manifest + roles), `_wheel_pin_record`, `_provision_from`, `provision_candidate`, `run_candidate_main`, `content_digest`, `sha256_file`, dataclass `CandidateInputs`.
- **Kept riêng từng lane (trong `book_candidate_inputs.py` / `loan_candidate_inputs.py` / `traversal_candidate_inputs.py`):**
  - Toàn bộ hằng pin: `FORMAT`, `CONFIG_NAME`, `SNAPSHOT_NAME`, `LOCK_NAME`, `EXPECTED_REVISION`, `EXPECTED_ROOT_DIGEST`, `EXTRAS`, `ROOTS`, `FIXTURE_INPUT`, `ROLE_FILES`, `APP_FILES` — kiểm chứng bằng AST đối chiếu HEAD: khớp tuyệt đối cả ba lane.
  - Error class riêng (`BookCandidateInputError` / `Loan…` / `Traversal…`) kế thừa `CandidateInputError` dùng chung với `label` riêng — message giữ nguyên văn (`"book candidate input refused: …"`).
  - `snapshot_format` (`codology.<lane>-app-snapshot/1`), `label` (tiền tố source dir + message stage), docstring module và docstring `provision` của lane.
  - **Quirk giữ nguyên:** traversal kiểm root digest ở provision path nhưng **không** ở load path (`verify_root_digest_on_load=False`); book/loan kiểm cả hai (`True`). Không "sửa" khác biệt này.
- **Surface cũ bỏ:** các helper private `_digest`, `_sha256`, `_document`, `_snapshot`, `_roles`, `_app`, `_candidate`, `_run`, `_materialize_source`, `_discard_source`, `_check_revision`, `_build_root`, `_dependency_pins`, `_stage_app`, `_wheel_pin_record`, `_provision_from`, `_DIGEST`, `_SNAPSHOT_ROOT` không còn ở lane module. Đã rà import toàn cây: không consumer ngoài nào import các tên này; consumer chỉ dùng `APP_FILES`, `CONFIG_NAME`, `EXPECTED_REVISION`, `EXPECTED_ROOT_DIGEST`, `EXTRAS`, `ROLE_FILES`, `ROOTS`, error class, `load`, `provision` (và `FIXTURE_INPUT` ở traversal) — tất cả giữ nguyên, kể cả qua alias `BookCandidateInputs = CandidateInputs` (cùng một class).

## 2. Installed traversal authority vs results (48% → biến mất khỏi top clone)

Module chung mới: `tests/installed_traversal_support.py` (344 dòng).

- **Shared (cơ học):** `RouteSpec` + `ROUTES` (bảng vật lý đóng băng, giống hệt hai lane), `document_digest`, `business_state`, `observe` (observer vật lý suy ra target set từ physical rows — thân hàm giống hệt nhau trước refactor), `clean_environment`, `run_child` (script/vector là tham số của lane), `copied_inputs`, `installed_inputs` (admit + install + copy runner), container `InstalledTraversalReport` (`add`/`to_dict`), hằng `COMBINATIONS`.
- **Kept riêng từng lane:**
  - Oracle đóng băng trước child: authority `_LOGICAL` + `_grant_for` + vector revoke + `_grants_remaining` (kiểm actual grant removal); results literal seed expectations + `_mode_view`/`_rows`/`_concatenated`/`_no_canary` và mọi assertion result-shape (dedupe/order/count/pagination/projection/revision).
  - `_EXPECTED_ROWS` từng lane — **khác nhau thật** (procurement: authority kỳ vọng POOL-2+POOL-1, results chỉ POOL-1); không gộp.
  - Report fixture + context riêng (authority thêm khoá `"sync"`), `group`/`criterion` riêng qua subclass mỏng `AuthorityReport`/`ResultReport`.
  - Hằng lane `_EXPECTED_WHEEL`, `_TENANT`, `_SCOPE`, `_CANARY_LABELS`, `_CANARY_ORDINAL`, `_REPORT_ENV`, `_INPUTS`, runner paths; script argv giữ nguyên (authority: `authority_runner.py` tương đối + vector `all`; results: path tuyệt đối trong app + `VECTORS[0]`).
  - Observer dùng chung chỉ suy **observed** state từ physical rows; expected không suy từ observer — độc lập oracle giữ nguyên.

## 3. Durable / pending support (47% → 43%, 253 → 204 blocks)

Dùng chung từ `tests/candidate_provision_support.py`: `sha256_file`, `run_command` (mặc định đúng ngữ nghĩa durable/pending: message `"command failed: …"`, stderr tail 2000, stdout không strip), `clean_environment(uv_no_index=True)`, `dependency_pins(..., expected_closure=<pin của lane>)`, `build_root_wheel(...)`, `stage_app(...)`, `materialize_revision(...)`. Mỗi lane giữ wrapper mỏng `_materialize`/`_build_root`/`_dependency_pins`/`_stage_app`/`_clean_environment` truyền pin của chính lane; `_sha256` là alias import.

- **Kept riêng từng lane:**
  - Pins: `EXPECTED_REVISION` (durable) / `PINNED_REVISION` + `REVISIONS` + `BUNDLE_FILES` + `CANDIDATES` (pending), `EXPECTED_ROOT_DIGEST`, `EXPECTED_CLOSURE` (nội dung giống nhau nhưng hằng thuộc lane, truyền vào hàm chung), `EXPECTED_INVENTORY`, `APP_FILES` (+ bundle file của pending), `_snapshot()` của durable.
  - **`_candidate_config` giữ riêng cả hai lane** — đây là builder trust manifest (`ExecutionBindingTrust`, graph/revision pins, ontology bytes); pending thêm pair identity (`"candidate": name`, revision riêng từng candidate, trả `ontology_digest`). Gộp hàm này sẽ phải hợp nhất trust-pin semantics, trái contract "giữ riêng trust manifests, bundle pin".
  - Profile khác nhau: durable một wheel cài một lần + fixtures `provisioned`/`installed` + `_write_report`/`record_case` autouse; pending một root wheel cài hai lần (`provisioned_pair`, `CandidatePair`, child launcher `spawn/run/finish_child`, restart oracle qua `sealed_revision`/`pair_facts`).
  - Phần clone còn lại 204 blocks/43% chủ yếu là `_candidate_config` và fixture/child-launcher song song — giữ có chủ đích theo contract.

## 4. Ngoài scope (không động vào)

- `tests/inbox_candidate_inputs.py` — biến thể kề theo T01, ngoài cặp T08; giữ nguyên.
- Hai surface traversal × queue không hợp nhất thành một request; không bật CI; không đổi pin/oracle/expected nào.
