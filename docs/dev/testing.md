# Chạy kiểm tra và đối chứng

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Lệnh kiểm tra, conformance và cấu hình PostgreSQL thật từ README trước. Đọc cùng [bằng chứng và giới hạn](evidence-and-limits.md) để phân biệt kết quả đã kiểm với cam kết hỗ trợ.

## Chạy kiểm tra

```bash
uv run python -c "import codology; print(codology.__version__)"
uv run python -m examples.procurement_finance
uv run python -m examples.break_glass_access
uv run python -m examples.break_glass_access --runtime
uv run python -m examples.atomic_approval
uv run python -m examples.conditional_approval
uv run python -m conformance
uv run pytest
uv run --locked pyright
uv run --locked ruff check .
uv run --locked ruff format --check .
```

`uv run --locked pyright`, `uv run --locked ruff check .` và `uv run --locked ruff format --check .` là cổng toàn repo phải xanh cho mọi thay đổi. Phạm vi Python được duy trì gồm `src/`, `tests/`, `examples/`, `conformance/`, `consumer_packages/` và `adapter_packages/` (khai báo trong `[tool.pyright]` của `pyproject.toml`); `artifacts/` và `experiments/` là thư mục cục bộ, ngoài phạm vi này. Tồn đọng cũ (265 lỗi Ruff, 68 file chưa định dạng, 413 lỗi Pyright toàn repo) đã được sửa; đợt rà soát trên toàn bộ phạm vi được duy trì cũng đã sửa các lỗi còn sót trong `conformance/` và các package consumer/adapter, gồm import từ module định nghĩa thay vì module tái xuất và wiring host dùng chung giữa SQLite/PostgreSQL. Các lệnh Pyright giới hạn phía dưới vẫn giữ làm kiểm tra tập trung cho từng gói; cổng Ruff/Pyright của workflow dùng scope tường minh trong mục [Workflow regression](#workflow-regression-github-actions) ở dưới.

### Tầng kiểm tra: một selector versioned duy nhất

Nguồn duy nhất cho lựa chọn theo tầng là [`tests/test_tiers.json`](../../tests/test_tiers.json) (schema `codology.test-tiers/v1`), thực thi qua `tests/run_tiers.py`. Mọi lane pytest khai báo selector và số node thu thập kỳ vọng theo từng lớp test; runner đối chiếu số thu thập thật với khai báo (đọc báo cáo JUnit của chính lần chạy), nên mất vector, thêm vector chưa đăng ký, lane rỗng hoặc bất kỳ skip nào trong lane bắt buộc đều fail với lý do có tên lane — không lane nào được xanh giả bằng skip/`BLOCKED`. Thêm hoặc bớt test phải cập nhật JSON trong cùng thay đổi.

| Lane | Nội dung | Thu thập kỳ vọng (phiên bản hiện tại) |
|---|---|---:|
| `fast` | Logic/**khai báo thuần, không DB/provisioning/cài wheel**: `test_annotations.py`, `test_handler.py`, `test_definition_identity.py`, `test_portable_function_gate.py` (cổng Function tại bộ nhớ cộng kiểm tra nhập khẩu trình thông dịch mới không kéo host/DB) | 20 |
| `scoped` | Hồi quy mặc định: cổng và caller thật trên SQLite file-backed do test sở hữu (baseline 87 node cộng caller mở rộng của các đợt restructure trước: migration, link traversal/query, query pages/aggregate/domain-read, typed active/exact read, host invoke, waiting, guarded-create seam, ví dụ replenishment portable) | 244 |
| `import-boundary` | Quét AST ranh giới import recovery/effect trên cây nguồn thật | 11 |
| `conformance-subset` | Đúng một node SQLite của conformance harness, không kéo ca PostgreSQL thiếu precondition vào lane này | 1 |
| `default` | Composite của bốn lane trên — cổng CI mặc định, không phải bare `pytest` | 276 |
| `proof-*` | Lane chứng minh opt-in theo claim (installed candidate, cross-process, cutover, ma trận runner): chỉ chạy khi gọi đích danh, không nằm trong `default` | theo từng lane |

```bash
uv run python tests/run_tiers.py --check            # chỉ đối chiếu cấu hình + số thu thập, không chạy test
uv run python tests/run_tiers.py --lane fast        # unit nhanh, không provisioning
uv run python tests/run_tiers.py --lane default     # cổng mặc định (fast + scoped + import-boundary + conformance-subset)
uv run python tests/run_tiers.py --lane proof-queue-read-matrix   # proof opt-in một lane, không tương tác
uv run python tests/run_tiers.py --list             # liệt kê lane và mục tiêu thu thập
```

Exit code của runner: `0` đạt; `1` lane fail (test sai, lane rỗng, skip trong lane bắt buộc, hoặc lệch số thu thập); `2` lỗi cấu hình/cách gọi. Lane proof dạng script truyền thẳng exit code của script con — `2` ở đó giữ nguyên nghĩa `BLOCKED` đã ghi của từng runner, không đọc là đạt. Bare `uv run pytest` ở khối lệnh trên chỉ là thu thập khám phá toàn cây (gồm file proof và file chờ điều kiện ngoài như PostgreSQL): kết quả của nó không phải cổng theo tầng và skip trong đó không được tính là xanh.

Session fixture proof (`installed`/`provisioned`, audit, pending pair) đăng ký lười trong `tests/conftest.py`: module hỗ trợ nặng chỉ được import khi một test thật sự yêu cầu fixture. Nhờ vậy lane `fast` không nạp module provisioning, không chạy DB/wheel nào, dù vẫn thu thập dưới `tests/` như mọi lane khác; process con duy nhất trong lane là kiểm tra nhập khẩu trình thông dịch mới của `test_portable_function_gate.py`.

Mapping chuyển đổi (former → retained) nằm ngay trong trường `former` của từng lane trong JSON: selector baseline 113 node và các selector ad-hoc cho caller/migration/hotspot của từng đợt restructure trước đều map về lane `fast`/`scoped`/`import-boundary`/`conformance-subset` tương ứng ở trên; các entry proof đã có (`tests/run_durable_process.py`, `conformance.queue_read_matrix`, cutover rehearsal, installed durable Library/Procurement) được giữ nguyên lệnh con, chỉ đổi đường vào thành lane `proof-*` opt-in.

Bộ chạy `conformance` dùng hai topology độc lập, chung một expected outcome và đọc state bằng kết nối đối soát riêng. Exit `0` chỉ khi mọi topology chạy và đạt; exit `2` nghĩa là có topology mục tiêu không hội đủ điều kiện, exit `1` là ca đã chạy nhưng sai kỳ vọng. Khi thiếu driver/endpoint hoặc provider PostgreSQL, bộ chạy ghi rõ `missing precondition` và `INCOMPLETE`, không dùng provider thay thế và không đọc là xanh/conformance. Fixture FIELD (`conformance/field_fixture.py`) dùng cùng runner và consumer nhưng đổi tên bảng/cột vật lý; một lớp map trong `conformance/fieldmap.py` dịch tên field đã khai sang cột và trả `values` theo tên đã khai, không đổi declaration, handler hay caller. Fixture canonical (`conformance/canonical.py`) đổi thêm tên cột key, seed cùng key ở tenant/type khác và có biến thể DDL không unique để kiểm từ chối trùng trước page/count/ref cùng provenance của ref.

### Workflow regression (GitHub Actions)

Cổng mặc định cho pull request là workflow đã version hóa `.github/workflows/regression.yml` (chạy trên `pull_request`, `push` vào `main`, và gọi thủ công): checkout sạch, `setup-uv` + Python 3.13, `uv sync --locked` tôn trọng lockfile, rồi lần lượt Ruff lint/format theo scope tường minh, Pyright strict theo scope tường minh, đối chiếu selector bằng `--check`, và bốn lane bắt buộc `fast` / `scoped` / `import-boundary` / `conformance-subset` của selector versioned ở trên. Các lệnh sau đây là đúng các lệnh của workflow, chạy được nguyên văn ở local:

```bash
uv run --locked ruff check src/codology/adapters/sqlite src/codology/actions tests/test_query.py tests/test_transaction.py
uv run --locked ruff format --check src/codology/adapters/sqlite src/codology/actions tests/test_query.py tests/test_transaction.py
uv run --locked pyright src/codology/adapters/sqlite/migration_plan.py src/codology/adapters/sqlite/link_routes.py src/codology/adapters/sqlite/provider.py src/codology/actions/engine.py tests/test_query.py tests/test_transaction.py
uv run --locked python tests/run_tiers.py --check
uv run --locked python tests/run_tiers.py --lane fast
uv run --locked python tests/run_tiers.py --lane scoped
uv run --locked python tests/run_tiers.py --lane import-boundary
uv run --locked python tests/run_tiers.py --lane conformance-subset
```

Workflow không dùng secret hay dịch vụ ngoài, quyền chỉ có `contents: read`, và không bước nào được hạ mức lỗi hay bỏ qua khi đỏ: lỗi Ruff/Pyright, test fail, lane rỗng, skip trong lane bắt buộc hoặc lệch số thu thập đều làm workflow fail. Trên GitHub Actions các bước dừng tuần tự tại cổng đỏ đầu tiên; từng cổng vẫn chạy độc lập bằng đúng lệnh ở trên. Lệnh tổng hợp một lần của bốn lane kiểm tra là `uv run python tests/run_tiers.py --lane default`.

Lane proof (`proof-*`: cài candidate, cross-process, cutover, ma trận runner) không nằm trong workflow mặc định và không chạy trên pull request. Chúng chỉ chạy qua `.github/workflows/proof.yml` khi gọi thủ công (`workflow_dispatch`) với đúng một lane được chọn theo claim; workflow proof không gắn với trigger pull request/push nên không chặn cổng mặc định. Ở local, gọi đích danh từng lane bằng `uv run python tests/run_tiers.py --lane <proof-lane>` như các lệnh ở trên.

Trạng thái hiện tại của scope cổng (đo trên cây sạch): cả bốn lane kiểm tra và các bước Ruff/Pyright của workflow đều đạt — các lỗi có sẵn trong scope (Ruff trong `durable_store.py`, định dạng trong thư mục SQLite adapter, và `reportPrivateUsage` tại `engine.py` khi import `_SEAL`/`_Registration`/`_Stale` từ `uow_context`) đã được sửa, và ba cổng toàn repo cũng đạt 0 như ghi ở trên. Workflow giữ nguyên scope tường minh và tính fail-closed; các quyết định còn mở thuộc quyền chủ dự án nằm ngoài repo: duyệt hệ điều hành runner (đề xuất `ubuntu-latest`), duyệt SHA các action đã pin (`actions/checkout`, `astral-sh/setup-uv`) trước khi merge, và bật required check trên nhánh bảo vệ nếu có quyền.

### Hai fixture miền độc lập

```bash
uv run pytest -q tests/test_domain_read_matrix.py
uv run ruff check examples/domain_read tests/test_domain_read_matrix.py
```

Bộ test dựng authority và SQLite file-backed riêng cho bốn tổ hợp `(procurement_finance|library) × (standard|field_remap)` rồi dọn trong `finally`; không prompt, credential ambient hay provider thay thế.

### Ma trận runner SQLite một lệnh

```bash
uv run python -m conformance.queue_read_matrix
```

Lệnh này dựng riêng bốn fixture `(procurement_finance|library) × (standard|field_remap)` trên SQLite file-backed trong `.tmp/`, tạo credential lab tự sinh cho ba role app/provisioner/observer rồi retire trong `finally`. Oracle đọc trực tiếp `examples/domain_read/manifest.json`, không dùng fixture builder hay consumer để suy expected; observer mở connection read-only riêng để đối chiếu business row, revision, ledger và outbox. Mỗi lần chạy ghi báo cáo máy đọc được dưới `artifacts/queue-read-matrix/<run-id>.json`, gồm source/closure digest, phiên bản Python/SQLite, seed/layout, từng case cùng expected/observed, refusal code/phase và lý do blocked; credential, cursor/ref thô, payload và SQL bị loại khỏi báo cáo.

Mỗi tổ hợp chạy sáu case: publish/author, pin–metadata–evolution, global inbox, continuation sống, Function/ref và nhất quán hai miền/hai layout. Tổng cộng 24 case. Exit `0` khi tất cả PASS, `1` khi có case chạy nhưng sai oracle, `2` khi setup không xong và case được ghi `BLOCKED`/không đánh giá; không có mock provider dương, PostgreSQL fallback hay chuyển blockage thành xanh. Dùng `--report <đường-tương-đối>` để đổi nơi lưu báo cáo; `--scratch` chỉ nhận đường tương đối nằm trong `.tmp/queue-read-matrix/`.

### Durable locator process lane

Run the M2 SQLite lane and its focused typed-read, Link traversal, durable trust and pin-refusal suites without prompts or external credentials:

```bash
uv run python tests/run_durable_process.py
```

The runner provisions a run-owned `.tmp/` root, generated issuer/resolver credentials and a separately provisioned authenticated locator channel. Host A issues through the public consumer API and exits; a fresh process for A reopens its file-backed fixture with a new session, and host B is provisioned in one process then reopened in another with fresh authority. B receives only the locator envelope over the authenticated channel. A separate observer process takes read-only SQLite snapshots before and after B's resolve to verify the exact record/target and no mutation. The resolver verifies the fixture Function artifact's pinned digest before returning the exact projection and fresh ref. The same command executes named focused pytest suites; any nonzero test result cannot become a pass.

The report also includes a unique run ID, runner source digest, fixture identity, Python/SQLite versions and expected-versus-observed state.
The machine-readable JSON omits raw locator and credential values. Exit `0` means the process lanes and all listed suites passed; exit `1` means an executed assertion or suite failed; exit `2` reports setup/runtime inability as blocked. Scratch is removed in `finally`. Cross-process transfers cover the real Library flow from standard Host A to remapped Host B and the versioned Procurement/Finance route `PurchaseOrder@2 → Budget@2 → BudgetPool`, plus Clinic and the conformance route. A named eight-vector child-process refusal matrix covers wrong tenant/scope canaries, revoked resolver enrollment, stale exact revision, missing exact pin with a valid default, prior-session handle, retired target and purged target; each vector compares independent before/after observer digests and host key state across reopen. Focused suites add denied field/hop and Link refusal cases. This remains M2 SQLite evidence only: not OS isolation, installed-wheel M3, or production support.

Ca đọc/resolve trên PostgreSQL dùng server cô lập do host cấp, driver `psycopg[binary]==3.3.9` đã pin trong dependency group `dev` và ba endpoint riêng cho writer, reader (read-only) và observer. Đặt `CODOLOGY_TEST_POSTGRES_DSN`, `CODOLOGY_TEST_POSTGRES_READ_DSN` và `CODOLOGY_TEST_POSTGRES_OBSERVER_DSN` trong môi trường host; `CODOLOGY_TEST_POSTGRES_SCHEMA` là tiền tố schema thử nghiệm (mặc định `codology_read_`). Giá trị DSN/secret chỉ tồn tại ở môi trường, không ghi vào repo hay artifact. Fixture `conformance/postgres.py` tạo DDL/seed FIELD trong một schema riêng cho từng ca, còn `conformance/secure_read.py` chạy cùng một câu gọi `query → row.as_ref() → resolve` trên SQLite FIELD và PostgreSQL rồi so sánh set/order/count/page và giá trị; `uv run python -m conformance.secure_read` in record môi trường không chứa secret. Fixture `conformance/postgres_unit.py` mở một connection/transaction vật lý cho `SessionPlan`, chạy guarded write xuyên module trên chính connection đó, lấy transaction id từ connection đang thực thi và đối soát state bằng observer riêng; `tests/test_postgres_unit.py` kiểm invoke không request key, rollback sau lỗi giữa chừng, writer cạnh tranh, business reject và refusal capability/session/read-only. `tests/test_postgres_ledger.py` kiểm sổ yêu cầu/replay trong cùng transaction và observer độc lập. `conformance/commit_fault.py` tiêm có kiểm soát một lỗi tại ranh giới commit (trước khi gửi COMMIT hoặc sau khi COMMIT bền mà mất xác nhận); `tests/test_postgres_commit_boundary.py` đối chiếu `UNKNOWN` không được công bố là rollback/success, không replay handler, reconcile theo key gốc với quyền đọc execution record, và observer độc lập thấy đúng đường commit bền hoặc không commit. `conformance/postgres_outbox.py` gắn declaration/handler break-glass nguyên bản vào schema PostgreSQL riêng có bảng outbox với dedup unique; `tests/test_postgres_outbox.py` kiểm intent PENDING, ledger và hai write commit trong một transaction, observer chỉ thấy sau commit, replay không enqueue lại, dedup conflict và lỗi ghi outbox rollback sạch, cùng refusal khi thiếu capability hay sai enlistment. Đây là ca lỗi tại biên, không phải failover; `conformance/postgres_approval.py` và `conformance/postgres_approval_ports.py` dùng nguyên declaration/handler của conditional approval trên schema PostgreSQL riêng: execution chờ duyệt chỉ ghi ledger rồi nhả connection, callback ghi decision/audit trong transaction riêng, và resume phân giải manifest đã ghim trên dữ liệu hiện tại rồi commit business write, ledger, outcome và outbox trong một transaction; `tests/test_postgres_approval.py` đối chiếu từng bước bằng observer và dùng authority host giả lập (role/permission/revocation) — chưa phải xác thực hay policy thật (T12/T13) và không mở retention, migration hay workflow platform. `python -m conformance` vẫn báo `INCOMPLETE` cho topology PostgreSQL vì runner chung chưa có đủ provider/outbox/host (T14), không ca nào được thay bằng provider giả.


### Kiểm tra ranh giới import

Check này là test pytest được phát hiện trong luồng pytest hiện có; nó quét AST của đúng mười một module recovery/effect đã chọn (`ledger`, `results`, `decision`, `waiting`, `outbox`, `relay`, `engine`, `resume`, `adapters.postgres.relay`, `adapters.postgres.redrive`, `adapters.postgres.containment`) từ `src/codology/` và xét cả import lồng trong hàm/nhánh. Test `test_selected_recovery_and_effect_imports_follow_boundaries` chạy scan trên source tree thật; các test tổng hợp riêng kiểm tra cạnh cho phép và cấm. Chạy riêng:

```bash
uv run pytest -q tests/test_import_boundaries.py
```

Kết quả vi phạm trong source tree hoặc ca tổng hợp làm test thất bại với exit khác `0`; diagnostic có dạng `codology.<source> -> <target> [<rule>]`, ví dụ `codology.actions.outbox -> codology.actions.relay [outbox intent must not depend on relay delivery]`. Cơ chế cũng từ chối `__import__` và `importlib.import_module`, với diagnostic `codology.<source> -> <dynamic import> [dynamic imports are forbidden]`. Xem [cấu trúc nguồn](source-layout.md#ranh-giới-recovery-và-effect) để biết chiều cấm và phạm vi không được cưỡng chế. Đây là kiểm source-level, không phải phép kiểm mọi import/package hoặc cam kết hỗ trợ.

Các test đi kèm chứng minh cạnh cho phép (`engine → outbox`, `relay_adapter → relay`, `adapters.postgres.relay → relay`, `adapters.postgres.redrive → adapters.postgres.relay`, `adapters.postgres.containment → adapters.postgres.relay`), cạnh cấm báo nguồn/đích/quy tắc, dynamic import bị chặn và các public import path được liệt kê vẫn khả dụng. Không có miễn trừ package-wide; test không tạo ngoại lệ cho module/path ngoài phạm vi quét.


### Lab relay claim PostgreSQL (thử nghiệm)

Lab dựng cluster PostgreSQL 16 cục bộ với credential tự sinh, cài wheel candidate non-editable và kiểm claim/lease, kill/reclaim cùng fencing trên process thật:

```bash
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_relay_lab.py
```

Đây là bằng chứng lab cần PostgreSQL 16, không phải check mặc định của repo và không cấp claim relay, delivery hay support production.


### Lab relay PostgreSQL với receiver bền độc lập (thử nghiệm)

Lab này dùng relay PostgreSQL đã cài non-editable và receiver loopback trong process riêng, với SQLite store tách khỏi database nghiệp vụ. Các barrier xác định ca từ chối trước commit, mất ACK sau commit/restart, ACK sai sau commit và payload mismatch; observer đọc receipt/effect độc lập. Chạy:

```bash
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_relay_receiver_lab.py
```

Kết quả chỉ áp dụng cho candidate và receiver lab đã ghi trong evidence; không chứng minh delivery guarantee hay production support cho hệ thống ngoài.

### Lab PostgreSQL effect redrive (thử nghiệm)

Lab cài candidate wheel non-editable, dựng PostgreSQL 16 cô lập và receiver loopback có receipt bền riêng. Nó kiểm preview không ghi, authorize/audit actor-lý do, từ chối sai role/tenant, receipt unresolved/untrusted, effect đã giao hoặc worker đang giữ; hai sender OS process qua barrier cạnh tranh claim, observer độc lập so snapshot business/ledger/approval, kiểm counter handler và lần giao lỗi tiếp theo vẫn giữ execution `COMMITTED`. Chạy:

```bash
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_redrive_lab.py
```

Evidence chỉ áp dụng cho wheel, PostgreSQL và receiver loopback trong run; authorization và receipt verification là ranh giới do host cung cấp, không phải production support claim.

### Lab containment sau rewind effect (thử nghiệm)

Lab cài candidate wheel non-editable, dựng PostgreSQL 16.9 cô lập, backup trước khi receiver commit effect, giao thật qua relay cùng receiver loopback, rồi restore backup cũ sang database scratch mới. Nó kiểm relay bị đóng bởi quarantine, receipt còn thì reconcile đúng dedup ID và lần gửi lại chỉ nhận receipt `replayed`, còn receipt mất hoặc retention mismatch thì giữ quarantine, ghi duplicate risk/escalation và không gửi. Dry-run retention đọc cùng state đã restore và giữ outbox chưa xử lý, relay hold, redrive window và receiver dedup còn cần bởi backup. Chạy:

```bash
uv run --no-sync python artifacts/sprint-11/artifacts/postgres_containment_lab.py
```

Evidence chỉ áp dụng cho wheel, PostgreSQL, backup/restore và receiver loopback trong run; không phải production restore, exactly-once hay external delivery claim.

### Các kiểm tra khác

Hồi quy trọng điểm và kiểm phạm vi mới:

```bash
uv run pytest -q tests/test_atomic_approval_example.py tests/test_conditional_approval_example.py
uv run pytest -q tests/test_break_glass_access_example.py tests/test_break_glass_access_runtime.py tests/test_purchase_order_cli.py
uv run pytest -q tests/test_conformance_harness.py tests/test_field_binding_codec.py tests/test_canonical_key_ref.py tests/test_link_ri.py tests/test_guarded_write_scope.py
uv run pyright conformance tests/test_conformance_harness.py tests/test_field_binding_codec.py tests/test_canonical_key_ref.py tests/test_link_ri.py tests/test_guarded_write_scope.py
uv run pytest -q tests/test_host_authority.py
uv run pyright src/codology/host/authority/store.py src/codology/host/authority/schema.py src/codology/host/authority/records.py src/codology/host/authority/reads.py src/codology/host/authority/credentials.py tests/test_host_authority.py
uv run pytest -q tests/test_host_login.py
uv run pyright src/codology/host/authority/login.py tests/test_host_login.py
uv run pytest -q tests/test_host_bootstrap.py
uv run pyright src/codology/host/authority/bootstrap.py src/codology/host/console.py tests/test_host_bootstrap.py
uv run pytest -q tests/test_host_recovery.py
uv run pyright src/codology/host/authority/recovery.py src/codology/host/authority/recovery_anchor.py src/codology/host/authority/recovery_records.py src/codology/host/console.py tests/test_host_recovery.py
uv run pytest -q tests/test_host_grants.py
uv run pyright src/codology/host/authority/grants.py src/codology/host/console.py tests/test_host_grants.py
uv run pytest -q tests/test_host_session.py
uv run pyright src/codology/host/authority/session.py tests/test_host_session.py
uv run pytest -q tests/test_host_policy.py
uv run pyright src/codology/host/authority/policy.py tests/test_host_policy.py
uv run pytest -q tests/test_host_launcher.py
uv run pyright src/codology/host/launcher.py tests/test_host_launcher.py
uv run pytest -q tests/test_host_rpc.py
uv run pyright src/codology/host/rpc.py tests/test_host_rpc.py
uv run pytest -q tests/test_host_operator.py
uv run pyright src/codology/host/operator.py src/codology/host/console.py tests/test_host_operator.py
uv run pytest -q tests/test_host_business.py
uv run pyright src/codology/host/business.py tests/test_host_business.py
CODOLOGY_HOST_RPC_LIVE=1 uv run pytest -q -s tests/test_host_rpc_live.py
CODOLOGY_HOST_BUSINESS_LIVE=1 uv run pytest -q -s tests/test_host_business_live.py
uv run pytest -q tests/test_host_policy_gates.py
uv run pyright tests/test_host_policy_gates.py tests/test_host_policy_gates_live.py
CODOLOGY_HOST_POLICY_GATES_LIVE=1 uv run pytest -q -s tests/test_host_policy_gates_live.py
uv run pytest -q tests/test_postgres_secure_read.py tests/test_postgres_unit.py tests/test_postgres_ledger.py tests/test_postgres_commit_boundary.py tests/test_postgres_outbox.py tests/test_postgres_approval.py
uv run pyright conformance/postgres.py conformance/postgres_unit.py conformance/commit_fault.py conformance/secure_read.py conformance/postgres_outbox.py conformance/postgres_approval.py conformance/postgres_approval_ports.py tests/test_postgres_secure_read.py tests/test_postgres_unit.py tests/test_postgres_ledger.py tests/test_postgres_commit_boundary.py tests/test_postgres_outbox.py tests/test_postgres_approval.py

uv run pyright examples/break_glass_access examples/purchase_order_cli \
  tests/test_break_glass_access_example.py tests/test_break_glass_access_runtime.py tests/test_purchase_order_cli.py

uv run pytest -q tests/test_authoring.py tests/test_loading.py tests/test_linking.py tests/test_snapshot.py
uv run pytest -q tests/test_structural_interface.py tests/test_declarations.py tests/test_loading.py tests/test_linking.py tests/test_authoring.py
uv run pyright src/codology/declarations/primitives.py src/codology/declarations/__init__.py src/codology/model/loading.py src/codology/model/linking.py src/codology/model/validation.py src/codology/adapters/sqlite/preflight.py tests/test_structural_interface.py
uv run pytest -q tests/test_exact_composition.py tests/test_structural_interface.py tests/test_declarations.py tests/test_loading.py tests/test_linking.py tests/test_authoring.py tests/test_snapshot.py
uv run pyright src/codology/declarations/primitives.py src/codology/declarations/__init__.py src/codology/model/loading.py src/codology/model/linking.py src/codology/model/snapshot.py src/codology/model/validation.py src/codology/adapters/sqlite/preflight.py tests/test_exact_composition.py
uv run pytest -q tests/test_function_dependency.py tests/test_exact_composition.py tests/test_structural_interface.py tests/test_declarations.py tests/test_loading.py tests/test_linking.py tests/test_snapshot.py
uv run pyright src/codology/declarations/primitives.py src/codology/declarations/behavior.py src/codology/declarations/__init__.py src/codology/model/loading.py src/codology/model/linking.py src/codology/model/snapshot.py src/codology/model/validation.py src/codology/adapters/sqlite/preflight.py tests/test_function_dependency.py
uv run ruff check src/codology/declarations/primitives.py src/codology/declarations/behavior.py src/codology/model/loading.py src/codology/model/linking.py src/codology/model/snapshot.py tests/test_function_dependency.py
uv run ruff format --check src/codology/declarations/primitives.py src/codology/declarations/behavior.py src/codology/model/loading.py src/codology/model/linking.py src/codology/model/snapshot.py tests/test_function_dependency.py
uv run pytest -q tests/test_read_manifest.py tests/test_manifest.py tests/test_snapshot.py tests/test_exact_composition.py tests/test_function_dependency.py
uv run pyright src/codology/model/read_manifest.py src/codology/__init__.py tests/test_read_manifest.py
uv run ruff check src/codology/model/read_manifest.py src/codology/__init__.py tests/test_read_manifest.py
uv run ruff format --check src/codology/model/read_manifest.py src/codology/__init__.py tests/test_read_manifest.py
uv run pyright src/codology/adapters/sqlite/preflight.py tests/test_authoring.py
uv run ruff check src/codology/adapters/sqlite/preflight.py src/codology/__init__.py tests/test_authoring.py
uv run ruff format --check src/codology/adapters/sqlite/preflight.py src/codology/__init__.py tests/test_authoring.py
uv run pytest -q tests/test_author_inspection.py tests/test_authoring.py tests/test_snapshot.py tests/test_linking.py tests/test_host_policy.py tests/test_host_function_policy.py tests/test_host_link_policy.py
uv run pyright src/codology/author/inspection.py src/codology/host/read/inspection.py src/codology/host/read/authority.py src/codology/__init__.py tests/test_author_inspection.py
uv run ruff check src/codology/author/inspection.py src/codology/host/read/inspection.py src/codology/host/read/authority.py src/codology/__init__.py tests/test_author_inspection.py
uv run ruff format --check src/codology/author/inspection.py src/codology/host/read/inspection.py src/codology/host/read/authority.py src/codology/__init__.py tests/test_author_inspection.py
uv run pytest -q tests/test_author_testkit.py tests/test_authoring.py tests/test_author_inspection.py
uv run pytest -q tests/test_author_testkit.py tests/test_function_call.py tests/test_atomic_approval_example.py tests/test_governed_read_example.py
uv run pytest -q tests/test_governed_read_surface.py tests/test_author_inspection.py
uv run pyright src/codology/errors.py src/codology/host/read/governed_read.py tests/test_governed_read_surface.py
uv run pyright src/codology/author/testkit.py tests/test_author_testkit.py
uv run ruff check src/codology/author/testkit.py src/codology/__init__.py tests/test_author_testkit.py docs/dev/author-test-kit.md
uv run ruff format --check src/codology/author/testkit.py src/codology/__init__.py tests/test_author_testkit.py docs/dev/author-test-kit.md
uv run pytest -q tests/test_author_diff.py tests/test_shared_contract_diff.py
uv run pyright src/codology/author/diff.py src/codology/author/diff_model.py src/codology/author/diff_rules.py src/codology/author/diff_types.py tests/test_author_diff.py tests/test_shared_contract_diff.py tests/diff_domains
uv run ruff check src/codology/author/diff.py src/codology/author/diff_model.py src/codology/author/diff_rules.py src/codology/author/diff_types.py src/codology/__init__.py tests/test_author_diff.py tests/test_shared_contract_diff.py tests/diff_domains docs/dev/semantic-diff.md
uv run ruff format --check src/codology/author/diff.py src/codology/author/diff_model.py src/codology/author/diff_rules.py src/codology/author/diff_types.py src/codology/__init__.py tests/test_author_diff.py tests/test_shared_contract_diff.py tests/diff_domains docs/dev/semantic-diff.md
uv run pytest -q tests/test_set_read_admission.py
uv run pyright src/codology/read/set_read_contract.py src/codology/host/read/set_read_gate.py src/codology/__init__.py tests/test_set_read_admission.py tests/set_read_support.py tests/set_read_model.py
uv run ruff check src/codology/read/set_read_contract.py src/codology/host/read/set_read_gate.py src/codology/__init__.py tests/test_set_read_admission.py tests/set_read_support.py tests/set_read_model.py docs/dev/engine.md
uv run ruff format --check src/codology/read/set_read_contract.py src/codology/host/read/set_read_gate.py src/codology/__init__.py tests/test_set_read_admission.py tests/set_read_support.py tests/set_read_model.py
uv run pytest -q tests/test_set_read_sqlite.py
uv run pyright src/codology/read/set_read_compare.py src/codology/adapters/sqlite/set_read.py tests/test_set_read_sqlite.py
uv run ruff check src/codology/read/set_read_compare.py src/codology/adapters/sqlite/set_read.py tests/test_set_read_sqlite.py
uv run ruff format --check src/codology/read/set_read_compare.py src/codology/adapters/sqlite/set_read.py tests/test_set_read_sqlite.py
uv run pytest -q tests/test_set_read_handoff.py
uv run pytest -q tests/test_set_read_handoff_scope.py
uv run pyright src/codology/host/read/set_read_handoff.py tests/test_set_read_handoff.py tests/test_set_read_handoff_scope.py
uv run ruff check src/codology/host/read/set_read_handoff.py tests/test_set_read_handoff.py tests/test_set_read_handoff_scope.py
uv run ruff format --check src/codology/host/read/set_read_handoff.py tests/test_set_read_handoff.py tests/test_set_read_handoff_scope.py
uv run pytest -q tests/test_set_read_query.py
uv run pyright src/codology/host/read/set_read_query.py tests/test_set_read_query.py
uv run ruff check src/codology/host/read/set_read_query.py tests/test_set_read_query.py
uv run ruff format --check src/codology/host/read/set_read_query.py tests/test_set_read_query.py
uv run pytest -q tests/test_function_set_read.py
uv run pyright src/codology/host/read/function_set_read.py src/codology/host/read/function_call.py src/codology/host/read/function.py tests/test_function_set_read.py
uv run ruff check src/codology/host/read/function_set_read.py src/codology/host/read/function_call.py src/codology/host/read/function.py tests/test_function_set_read.py
uv run ruff format --check src/codology/host/read/function_set_read.py src/codology/host/read/function_call.py src/codology/host/read/function.py tests/test_function_set_read.py
uv run pytest -q tests/test_function_dependency.py tests/test_function_call.py tests/test_function_read.py tests/test_host_function_policy.py tests/test_set_read_query.py tests/test_set_read_admission.py tests/test_set_read_handoff.py tests/test_import_boundaries.py
```
