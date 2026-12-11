# S36-T07-A1 — Case matrix overlap (loan · host invoke/record · two-surface Library)

**Base:** `b299479` (sau stack T06). **Attempt:** S36-T07-A1 · route L+R · silver.
**Rule gộp (plan):** chỉ gộp/xóa khi cùng invariant + phase + oracle + profile và đã có test giữ; giữ khác biệt grant/state/cổng. Hai surface traversal (revoke) và queue (read grant) không gộp thành một request.
**Profile ghi trong matrix:** `scoped` = lane default của `tests/test_tiers.json`; `exploratory` = chỉ bare `pytest` toàn cây (không thuộc lane nào ở T06) — các file exploratory không đổi lane ở T07.

## Kết luận gộp/xóa (former → retained)

| # | Former (đã xóa/gộp) | Retained | Lý do trục-trục | Tier đổi |
|---|---|---|---|---|
| 1 | `tests/test_link_traversal.py::test_target_set_is_consistent_and_independent_observer_sees_no_side_effects` (10→9 node) | `test_route_fans_out_and_deduplicates_fan_in_targets_in_one_read` (không sửa thân) | Cùng invariant (route đọc ra đúng target set đã dedupe, không side-effect), cùng phase (một lần `execute_link_route` trên cùng `_setup`), cùng oracle (observer snapshot + `_Measurements.entries[0]`), cùng profile (scoped, layout mặc định, không parametrize). Mọi assert của former bị retained bao trọn: tuple `("C-1","C-2")` ⇒ `len==2` và `len({(definition,key)})==2`; retained đã assert `read_statements==1` và observer không đổi, cộng thêm label/depth/expansions/cardinality. | `test_link_traversal` 10→9; scoped 236→235; default 262→261 |
| 2 | `tests/test_host_record.py::test_invoke_only_principal_cannot_read_record` | `test_revoked_record_permission_leaks_no_result` (thêm assert ledger của former) | Hai thân trùng setup từng dòng (provision `_FULL_GRANTS` → writer invoke → seed → `revoke(*_RECORD_GRANT)` → reader `include_invoke=False` → reconcile refused): cùng invariant (thiếu record grant lúc reconcile ⇒ refused, không leak), cùng grant/state/phase (grant bị thu hồi sau khi seed, trước reconcile), cùng profile (exploratory checkout). Tên former gây hiểu nhầm là principal "chưa từng có" record grant — thân thật cũng revoke. Union: retained giữ assert `execution_id not in texts` + `_COUNTS` và nhận thêm assert `ledger_rows == [COMMITTED row]` của former; không mất assert nào. | host_record exploratory: 8→7 node; không thuộc lane ⇒ không đổi `test_tiers.json` |

Không có thay đổi nào khác. Helper/setup trùng (xem mục cuối) không xóa case nào — thuộc nhóm chia sẻ cơ học T08.

## Loan lending (`tests/test_loan_lending.py`, exploratory, 32 node, oracle: fresh read-only snapshot bản đồ vật lý + FK check; parametrize standard/remapped)

| Case | Invariant | Grant/state/cổng (phase) | Verdict |
|---|---|---|---|
| test_lend_created_draft_commits_fk_state_revision_and_ledger_together | LendBook: DRAFT→LENT ghi FK/state/revision/ledger cùng nhau | invoke grant sống, draft tạo qua writer thật | KEEP — happy path của LendBook; returning là action khác |
| test_lend_seeded_draft_and_replay_same_request_key_commits_once | Cùng request key ⇒ replay, commit đúng một lần | same-key replay | KEEP — returning happy-path cũng replay nhưng action/state khác (LENT→RETURNED) |
| test_second_request_on_stale_refs_refuses_without_changes | Key mới + ref stale (sau commit) ⇒ refused, snapshot giữ nguyên | stale-ref phase sau commit | KEEP — khác returning `stale_ref_after_return` ở state đích (LENT vs RETURNED) |
| test_already_lent_loan_with_fresh_ref_is_rejected_without_changes | Lend trên loan đã LENT (ref tươi) ⇒ REJECTED | business transition | KEEP — ô khác của ma trận transition với draft/returned phía returning |
| test_missing_book_after_ref_issuance_refuses_without_changes | Book bị xóa sau khi cấp ref ⇒ refused | use-phase | KEEP — khác dangling (proof-gate) ở phase |
| test_dangling_book_fk_refuses_at_the_proof_gate_without_changes | FK treo ⇒ REFUSED tại proof gate | proof phase | KEEP |
| test_wrong_ref_types_and_null_book_refuse_without_changes | Sai type/null ở cả hai đầu ⇒ refused | ref-type gate | KEEP — returning chỉ có loan-arg đơn, không có null-book/2-arg |
| test_book_under_other_tenant_refuses_without_changes | Book khác tenant ⇒ refused | tenant gate | KEEP — returning `same_key_other_tenant` là loan-owned-by-other-tenant, cổng khác |
| test_book_under_ungranted_scope_refuses_without_changes | Book ngoài scope grant ⇒ DENIED | scope grant | KEEP — returning không có vector scope cho book (return không cần book authority) |
| test_retired_book_refuses_without_changes | Book retired ⇒ lend refused | retired gate | KEEP — cặp đối nghịch với returning `retired_book_does_not_block_return` (kỳ vọng ngược nhau) |
| test_retired_loan_refuses_without_changes | Loan DRAFT retired (rev 1) ⇒ lend refused | retired gate, state DRAFT | KEEP — khác returning retired-loan (state LENT rev 2, action ReturnLoan) |
| test_field_or_link_write_lost_at_commit_rolls_back_everything | Mất ghi status/book lúc commit ⇒ rollback toàn bộ (DENIED) | commit phase, 2 param status/book | KEEP — returning chỉ mất ghi status của ReturnLoan; write-set khác |
| test_schema_drift_after_proof_refuses_at_use_without_changes | Schema drift sau proof ⇒ REFUSED lúc dùng | use phase | KEEP — returning không có vector drift |
| test_revoked_invoke_permission_refuses_without_changes | Thu hồi invoke permission ⇒ refused | grant phase | KEEP — returning không có vector revoke-invoke tương ứng cho hành động này |
| test_proof_for_another_file_refuses_without_changes | Proof của file khác ⇒ refused | proof binding | KEEP |

## Loan returning (`tests/test_loan_returning.py`, exploratory, 23 node, cùng oracle snapshot + typed-read/audit khi ghi)

| Case | Invariant | Grant/state/cổng | Verdict |
|---|---|---|---|
| test_return_created_lent_loan_commits_state_revision_ledger_and_typed_read | ReturnLoan: LENT→RETURNED + ledger + typed-read dưới Loan grant riêng | write grant status; read grant tách biệt | KEEP — happy path + typed-read oracle riêng, không có ở lending |
| test_return_does_not_need_member_or_book_authority | Return không cần member/book authority | thiếu grant phụ | KEEP — invariant quyền tối thiểu riêng của return |
| test_retired_book_does_not_block_return_and_history_survives | Book retired vẫn return được, lịch sử giữ | retired gate (âm) | KEEP — đối nghịch trực tiếp với lending retired-book |
| test_stale_ref_after_return_refuses_without_changes | Ref stale sau RETURNED ⇒ refused | stale phase | KEEP — state khác lending stale |
| test_draft_loan_is_rejected_without_changes | Return trên DRAFT ⇒ REJECTED | business transition | KEEP |
| test_returned_loan_with_fresh_ref_is_rejected_without_changes | Return lần hai (key mới, ref tươi) ⇒ REJECTED + snapshot không đổi (gồm ledger) | business transition | KEEP — xem cặp audit bên dưới |
| test_status_write_lost_at_commit_rolls_back_everything | Mất ghi status lúc commit ⇒ rollback (DENIED) | commit phase | KEEP — write-set/action khác lending |
| test_same_key_other_tenant_refuses_without_changes | Loan của tenant khác cùng key ⇒ refused | tenant gate của loan | KEEP — khác lending other-tenant (book) |
| test_retired_loan_refuses_without_changes | Loan LENT retired (rev 2) ⇒ return refused | retired gate, state LENT | KEEP — khác lending retired (DRAFT) và khác audit-denied ở oracle (snapshot 2 layout vs audit fact 1 layout) |
| test_wrong_ref_types_refuse_without_changes | Ref BOOK thay LOAN / None ⇒ REFUSED | ref-type gate | KEEP — 1-arg, khác lending 2-arg+null |
| test_return_commit_records_one_atomic_fact_and_replay_adds_none | Return commit ghi đúng một audit fact (đủ cột/scopes/changes/correlation), replay không thêm fact | audit oracle | KEEP — invariant là hình dạng audit fact; happy-path snapshot không quan sát audit table |
| test_second_return_is_business_rejected_and_recorded_as_attempt | Return lần hai ⇒ REJECTED và ghi attempt REJECTED vào audit | audit oracle | KEEP — oracle khác `returned_loan_with_fresh_ref` (audit table vs snapshot toàn cục); invariant ghi attempt là riêng |
| test_retired_loan_refusal_records_denied_attempt_without_business_write | Retired loan ⇒ REFUSED + đúng một audit fact DENIED, không ghi business | audit oracle | KEEP — như trên: oracle audit ≠ snapshot; gộp sẽ đổi oracle của retained đã khóa |

## Host invoke (`tests/test_host_invoke.py`, scoped 16 node) ↔ Host record (`tests/test_host_record.py`, exploratory 8→7 node)

| Case | Invariant | Grant/state/cổng | Verdict |
|---|---|---|---|
| invoke: test_invoke_commits_cross_module_writes_with_ledger_and_guards | Invoke ghi hai module trong một transaction, ledger+guards đúng | root+child claims | KEEP |
| invoke: test_replay_returns_stored_execution_without_running_handlers | Replay trả execution đã lưu, handler không chạy lại | same-key | KEEP — khác record reconcile (đọc lại ở session chỉ-đọc) |
| invoke: test_changed_intent_under_the_same_key_is_denied_without_writes | Intent khác dưới cùng key ⇒ denied | same-key | KEEP |
| invoke: test_missing_child_claim_refuses_before_any_handler | Thiếu child claim ⇒ refuse trước handler | child grant | KEEP — grant khác missing-read-grant |
| invoke: test_missing_read_grant_refuses_before_any_handler | Thiếu read grant ⇒ refuse trước handler | read grant | KEEP |
| invoke: test_replay_without_display_grant_leaks_no_result | Replay khi mất display grant ⇒ không leak kết quả | display grant, replay phase | KEEP — khác record revoked (surface reconcile) |
| invoke: test_wrong_scope_and_self_declared_authority_are_refused | Sai scope/self-declared authority ⇒ refused | scope/authority gate của invoke | KEEP — record wrong-scope là cổng record+tenant khác |
| invoke: test_stale_ref_and_forged_handle_never_write | Stale ref/handle giả ⇒ không ghi | ref gate | KEEP |
| invoke: test_missing_live_field_write_grant_refuses_without_mutation | Mất live field-write grant ⇒ không mutation (handler đã chạy 1 lần) | write grant, sau planning | KEEP — phase khác missing-claim (trước handler) |
| invoke: test_revocation_after_planning_rolls_back_the_full_unit | Thu hồi grant (3 param) giữa chừng ⇒ rollback unit | failure mode: revoked | KEEP — cặp với unavailable: failure mode khác |
| invoke: test_unavailable_authority_after_planning_rolls_back_the_full_unit | Authority unavailable (`OperationalError`) sau planning ⇒ rollback | failure mode: unavailable | KEEP — oracle rollback giống, nhưng cổng lỗi khác; xóa một trong hai sẽ mất failure mode |
| invoke: test_closed_session_cannot_invoke | Session đóng ⇒ không invoke | session gate | KEEP — khác closed-session của record (reconcile) |
| invoke: test_tool_surface_is_exactly_the_declared_allowlist | Tool surface invoke đúng `(query, host_read_resolve, invoke)` | surface | KEEP — khác record surface (chỉ `(record,)`) |
| invoke: test_lost_commit_ack_returns_unknown_then_replays_exact_intent | Mất ACK ⇒ UNKNOWN rồi replay đúng intent | commit-ack phase | KEEP — khác record unknown-key (đọc, không chạy handler) |
| record: test_record_reconciles_stored_execution_without_invoke_authority | Reconcile đọc execution đã lưu dù không còn invoke authority | record grant, read surface | KEEP — surface riêng, cốt lõi disposition hai mặt invoke/record |
| record: test_unknown_key_runs_no_handler_and_infers_no_rollback | Key lạ ⇒ UNKNOWN, không chạy handler, không suy rollback | read surface | KEEP |
| record: test_invoke_only_principal_cannot_read_record | — | — | **MERGED → test_revoked_record_permission_leaks_no_result** (union assert ledger) |
| record: test_revoked_record_permission_leaks_no_result | Mất record grant ⇒ refused, không leak execution_id | record grant revoked sau seed | KEEP (retained của phép gộp #2) |
| record: test_wrong_scope_and_self_declared_tenant_are_refused | Sai tenant tự khai / sai scope record ⇒ refused | tenant+scope gate của record | KEEP |
| record: test_other_requester_and_other_tenant_cannot_read_the_record | Requester/tenant khác ⇒ UNKNOWN không leak | ownership gate | KEEP |
| record: test_closed_session_cannot_reconcile | Session đóng ⇒ không reconcile | session gate | KEEP |
| record: test_tool_surface_is_exactly_the_declared_allowlist | Tool surface record đúng `(record,)` với schema request_key | surface | KEEP — schema khác invoke |

## Two-surface Library — traversal vs queue (giữ hai surface riêng, không gộp một request)

| Case | Surface + invariant | Grant/cổng | Verdict |
|---|---|---|---|
| `test_library_queue_traversal.py::test_member_edges_and_queue_agree_on_authorized_active_set` [primary/remapped] | Bridge: traversal MEMBER→BR/ILL và queue LibraryLoanQueue cùng quan sát active-set được ủy quyền; chúng *thỏa thuận* nhưng không đồng nhất (hiệu BR-4/ILL-3 thuộc traversal) | member read grant | KEEP — đây là case nối hai surface có chủ ý (M2/M3), không phải gộp surface |
| `…::test_queue_refuses_before_fetch_when_member_read_revoked` | Queue refuse trước fetch (provider_calls không tăng) khi member read bị thu hồi; traversal cùng đều raise | queue read grant | KEEP — cổng queue khác traversal intermediate revoke |
| `…::test_retired_row_leaves_traversal_and_queue_together` | Retire một hàng ⇒ cả hai surface cùng mất hàng đó | lifecycle | KEEP |
| `test_link_traversal.py::test_intermediate_revocation_is_checked_before_adapter_execution` | Revoke hop trung gian bị chặn trước khi adapter chạy (fetch_calls==0, không measurement) | intermediate grant, entry phase | KEEP — khác queue (target read grant) và khác active-lifecycle (live cursor/handle) |
| `test_link_traversal.py::test_target_set_is_consistent_and_independent_observer_sees_no_side_effects` | — | — | **DELETED-SUBSUMED → fan-out case** (gộp #1) |
| `test_link_traversal.py` (8 case còn lại: fan-out, optional/null, dangling, scope/projection, cycle, budgets, work/cancel/timeout, mapping-proof) | Route execution thuần: dedupe, corrupt, budget, cancellation, proof binding | route authority | KEEP — không case nào trùng trục với queue surface |
| `test_link_active_lifecycle.py::test_revoked_intermediate_refuses_a_live_cursor` | Thu hồi giữa chừng ⇒ cursor sống bị refuse | traversal, continuation phase | KEEP — phase khác entry-revoke |
| `test_link_active_lifecycle.py::test_revoked_intermediate_refuses_a_live_handle` | Thu hồi ⇒ live handle bị refuse | traversal, resolve phase | KEEP |
| `test_link_active_lifecycle.py` (11 case còn lại: active paging sau retire, exact-target drop, aggregate, thiếu lifecycle claim/proof, drift/dangling, issue active-paths, 4 resolve case) | Active-set lifecycle + saved-plan resolve | lifecycle proof/claim | KEEP — oracle riêng (physical oracle `_oracle`), không trùng queue |
| `test_loan_lifecycle_journey.py` (2 case, 4 node) | Journey create→lend→đọc active-paths→retire→cursor; thiếu proof thì refuse | composition | KEEP — oracle discovery/typed/function riêng; không thay được lending hay active-lifecycle riêng lẻ |

## Cặp kề đã xét và giữ (không phải vector trùng)

- **Host live** (`test_host_invoke_live.py`, `test_host_record_live.py`): profile model thật qua omp, khác checkout — giữ.
- **`test_loan_durable_return.py` / `test_loan_durable_return_audit.py`**: phase durable locator/pin door trước dispatch + audit tại door; khác checkout returning ở cổng. Giữ.
- **Helper/setup trùng** (lending↔returning `_world/_snapshot/_ref/_create_draft`, invoke↔record `linked/state/ledger_rows`…): trùng khung cơ học, oracle từng case vẫn riêng. Đây là phạm vi chia sẻ provisioning của T08, không xóa case nào ở T07.
- **File exploratory ngoài lane** (loan lending/returning, host record, library queue traversal, journey, durable): T06 đã chốt thành phần lane; T07 không thêm lane, chỉ đổi expected count của scoped/default do gộp #1.

## Đếm sau gộp

- `test_link_traversal.py`: 10 → 9 node (scoped). scoped 236 → 235; default 262 → 261.
- `test_host_record.py`: 8 → 7 node (exploratory, không lane).
- Tổng vector bị loại bỏ: 2 case; cả hai đều còn test giữ bao trọn/gộp union — không mất oracle nào.
