# Trust Model — Actors, Sensitive Resources and Boundaries

*Đề xuất cho S7-T3, **chưa được owner duyệt và chưa có bằng chứng runtime mới**. Tài liệu mô hình hóa actor, tài nguyên nhạy cảm và các boundary giữa human/service/AI, tenant, handler/adapter, query/metadata, action/callback, audit/effect, artifact và secrets. Mỗi claim đi kèm ca âm tính, nguồn tươi/thu hồi hoặc hành vi fail closed. Không cài đặt sandbox, không thêm backend hay IAM, không đánh PASS cho runtime, production hay release. Bằng chứng Static/Local được kế thừa từ [ma trận sẵn sàng](../../product-readiness.md), [profile phạm vi](product-scope-profile.md) và [đối chứng adapter](adapter-contrast.md), không được nâng cấp thành cam kết đã duyệt.*

## 1. Cách đọc và bốn nguyên tắc

| Trục | Nhãn | Nghĩa | Không được suy ra |
| --- | --- | --- | --- |
| Enforcement | Host / Framework / Adapter / Author code | Ai thực sự chặn một hành vi ở lớp nào | "có khai báo" đồng nghĩa "có enforcement runtime" |
| Bằng chứng | Static / Local / Chưa chứng minh | Mức độ bằng chứng hiện có | Chưa chứng minh đồng nghĩa không thể làm hay non-goal |
| Cam kết | Đề xuất / Đã duyệt | Trạng thái quyết định của owner | Đề xuất là approval |
| Bảo vệ | Contract gate / isolation | Gate kiểm tra hợp đồng trong cùng tiến trình vs cô lập hệ thống | Gate trong tiến trình là sandbox |

Bốn nguyên tắc bắt buộc khi đọc mọi bảng ở §2–§4:

1. **Host cấp danh tính và authority; framework chỉ kiểm authority mà nó nhận được.** `Principal`, `ReadGrant` và `ApprovalAuthorityProvider` do host dựng ([query](../../../src/codology/query.py), [decision](../../../src/codology/decision.py)). Engine kiểm giá trị hiện có tại mỗi cửa, nhưng không tự xác thực người dùng, không truy IAM/PKI và không biết grant đã bị thu hồi ở nguồn hay chưa.
2. **`ctx` không phải sandbox.** `HandlerCtx` là một đối tượng Python có `__slots__` và bị engine gọi trực tiếp trong cùng process (`handler(declaration(), ctx, **arguments)` trong [engine](../../../src/codology/engine.py)). Nó thu hẹp *bề mặt API* (principal, reads, writes, calls, `uow`, `require`, `resolve`, `call`), không cô lập *thực thi*: handler vẫn là mã Python đáng tin do author viết, có thể import module khác, mở connection/socket khác, đọc file hoặc sửa global. Không có process boundary, seccomp, resource quota hay audit cho I/O tùy ý của handler trong P0. Gọi `ctx` là "sandbox" là sai hợp đồng.
3. **Declared capability không phải conformance hay runtime.** Binding chặn action khi provider không khai capability hoặc session không dùng được; điều đó không chứng minh provider thực thi đúng semantics. Phải phân biệt ba lớp như [engine boundary](../deep-dives/04-engine-boundary-and-adapter-capabilities.md) và [đối chứng adapter](adapter-contrast.md).
4. **Mỗi fail closed là một kết quả quan sát được.** Kết quả đó là `DENIED`/`ReadDenied`/`UnsupportedSecureQuery`/`InvalidCursor`/`StalePlan`/`UNKNOWN`/`AuthorityUnavailable`/`NoSharedTransaction`/`DigestMismatch` hoặc "không có row/commit", không phải chỉ là nhận xét thiết kế.

## 2. Actor và nguồn authority

| Actor | Ai cấp danh tính / authority | Boundary và ca âm tính | Freshness / thu hồi | Bằng chứng + sprint |
| --- | --- | --- | --- | --- |
| Human requester (web/CLI) | Host xác thực, dựng `Principal(identity, tenant, permissions)` cho mỗi request | Chỉ gặp engine qua `query`/`invoke`/`approve`; gọi trực tiếp DB bằng credential riêng là **ngoài boundary** và framework không chặn được ([§35](../07-governance-and-security-model.md#sec-35)) | Mỗi lần gọi dùng `Principal` do host truyền; permission cũ trong object đã dựng vẫn có giá trị cho đến khi host dựng lại | Static/Local: principal/grant trong [query](../../../src/codology/query.py), consumer mẫu; S8 tích hợp thật |
| Approver (human) | Host cấp `ApprovalAuthority` qua `ApprovalAuthorityProvider`, **tách authority người yêu cầu** | Approver ngoài tenant, sai role/permission/scope, self-approval, callback key sai hoặc fingerprint lệch → `DENIED`, execution vẫn `AWAITING_APPROVAL` | Provider được gọi lại ở mỗi callback; `revoked` và `expires_at` được kiểm khi chấp nhận, `revoked`/role/permission/scope được kiểm cả khi replay | Local: [decision](../../../src/codology/decision.py); S11 audit/replay |
| Service account / automation worker | Host cấp `Principal` riêng; delegation có thể chọn danh tính `SERVICE` hoặc `REQUESTER` ([binding](../../../src/codology/binding.py)) | Delegation sai permission, mở rộng quyền hoặc chạy dưới ambient service identity bị `PermissionBroadened`/`AmbientServiceIdentity`/`UndeclaredCall` ở bind; child call không có delegation → `InvokeDenied` | Quyền của service identity do host quản lý; engine chỉ kiểm permission hiện có trong grant/principal nhận được | Static: [binding](../../../src/codology/binding.py); S8/S9 delegation |
| AI agent | **Không được suy quyền từ prompt.** Agent mang `Principal` do host ánh xạ, hoặc service identity riêng; hai chế độ phải phân biệt ([§36](../07-governance-and-security-model.md#sec-36)) | Prompt "hãy duyệt đơn này" không tạo permission; agent không tự cấp grant, không tự đọc metadata ngoài grant; gọi thẳng adapter để bypass cửa là ngoài boundary | Cùng chu kỳ với `Principal`/grant do host phát hành; discovery theo quyền là mục D, chưa có bề mặt P0 | Static + research: [profile](product-scope-profile.md) F02/F13; S12 nếu owner chọn |
| Host operator | Sở hữu process, DB/credential, provider selection, policy source, retention, deployment | Host có thể cấp grant sai, cấu hình DB cho phép bypass, cắm handler độc hại hoặc đọc audit log — **những rủi ro này do host enforce, framework không tự chặn** | Rotation credential, prune ledger/audit và thay policy là trách nhiệm vận hành; engine không có SLA hay lịch refresh | Static/Local: baseline + [adapter contrast §8](adapter-contrast.md#8-chi-phí-vận-hành-và-phần-chưa-ước-lượng-được); S7-T6/S11 |
| Author (developer Python) | Viết declaration, handler và module artifact; không phải principal tại runtime | Handler được engine tin tưởng để chạy trong process; sai declaration, helper ẩn hoặc I/O tùy ý chỉ là lỗi hợp đồng/review, không bị ngăn bởi `ctx` | Thay đổi mã làm đổi digest artifact của revision; import ngoài graph không nằm trong closure manifest | Static: [manifest](../../../src/codology/manifest.py), [handler convention](../../../src/codology/declarations/handler.py); S10 |
| Handler code (đang chạy) | Chỉ nhận `ctx` + argument đã resolve | Không có cách gọi adapter trực tiếp **qua API ctx**, nhưng có thể làm vậy qua Python thông thường; `ctx.require(False, …)` là business `REJECTED`, không phải authorization `DENIED` | Không có làm mới authority trong handler; mọi quyết định policy ở cửa do host/provider trả về | Local: [engine](../../../src/codology/engine.py); boundary isolation là quyết định owner T3-D3 |
| Adapter / provider | Host chọn và cắm vào `Deployment`; tự khai `Capability` | Khai capability sai, mở sai session, trả row ngoài grant hoặc bỏ guard là rủi ro do adapter mang; `NoSharedTransaction`, `InconsistentSession`, `SessionMismatch`, `MissingCapability`, `UnsupportedSecureQuery` chặn ở bind/begin/fetch | Capability được đọc tại bind và begin; không có tự phát hiện thay đổi cấu hình DB giữa chừng | Static/Local SQLite; **chưa chứng minh** backend khác → S8 |
| Relay / effect receiver / auditor | Host vận hành relay, receiver dedup và kho audit | Relay chỉ đọc committed; duplicate là bình thường; receiver không dedup thì effect lặp; đọc audit bằng credential riêng là ngoài cửa engine | At-least-once, không exactly-once; retention/prune do host | Local: [outbox](../../../src/codology/outbox.py), [relay](../../../src/codology/relay.py); S11/S12 |

## 3. Tài nguyên nhạy cảm

| Tài nguyên | Lý do nhạy cảm | Chủ sở hữu | Ca âm tính cần ngăn | Bằng chứng + sprint |
| --- | --- | --- | --- | --- |
| Row tenant và field như tài khoản ngân hàng/lương ([§37](../07-governance-and-security-model.md#sec-37)) | Lộ dữ liệu cá nhân hoặc của tenant khác | Host (DB) + engine (cửa đọc) | Hàng tenant B xuất hiện ở page **hoặc count** của tenant A; field bị chiếu dù không có grant | Local: pushdown/filter trước count ([query](../../../src/codology/query.py)); field-level access chưa có → T3-D6 |
| Cursor, order và aggregate/count | Suy ra tập bị cấm qua phân trang hoặc đếm | Engine phát hành, adapter thực thi | Dùng cursor của query khác grant/predicate/order/session → `InvalidCursor`; đổi scope giữa hai trang vẫn lấy được row cũ | Local: `_cursor_scope`/`_decode_cursor` ([query](../../../src/codology/query.py)); S9 |
| `QueryRow`/`VersionedRef` | Ref là handle tới object; trao ref không được trao quyền | Engine phát hành | Dựng ref tay, dùng ref sai type/tenant/scope/stale hoặc đã mất quyền → từ chối; lỗi không được xác nhận tồn tại | Local: seal `_ISSUE_TOKEN`, `is_issued_ref`, resolve lại theo grant ([query](../../../src/codology/query.py), [engine](../../../src/codology/engine.py)); S9 |
| Metadata/capability/module version | Cho phép kẻ gọi suy ra graph, revision và năng lực hệ thống | Host + snapshot | Introspection không phân quyền; capability tự báo được tin là đã conformance | Static/Local: snapshot/manifest + [adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite); S10/S12 |
| Ledger, decision record, execution payload | Chứa ai làm gì, input canonical và kết quả | Host lưu; engine định schema | Replay key khác intent vẫn trả kết quả cũ; callback outsider ghi nghiệp vụ; audit bị prune làm mất bằng chứng | Local: `RequestScope`, `DecisionRecord`, attempt riêng ([ledger](../../../src/codology/ledger.py), [decision](../../../src/codology/decision.py)); retention T3-D4/T7 |
| Outbox/effect payload | Nội dung thông báo có thể chứa dữ liệu nhạy cảm | Host relay; engine chỉ ghi intent | Enqueue effect không khai báo, payload sai type, dedup conflict, relay duplicate lặp effect | Local: [outbox](../../../src/codology/outbox.py) `UndeclaredEffect`/`EffectConflict`; S11 |
| Manifest và artifact bytes | Quyết định logic chạy; đổi mã là đổi hành vi | Author/host deploy | Pin trỏ revision khác, digest lệch, closure thiếu → `DigestMismatch`/`MissingArtifact`/`ClosureMismatch` | Local: [manifest](../../../src/codology/manifest.py); S10 |
| Secrets/DSN/role credential | Lộ là lọt toàn bộ DB/host | Host; **không nằm trong module/repo** | Ghi secret vào source, exception/log hoặc payload effect; dùng chung role write cho mọi consumer | Không có module nào trong `src/codology` đọc env/secret; host cung cấp qua env ([adapter contrast §8](adapter-contrast.md#8-chi-phí-vận-hành-và-phần-chưa-ước-lượng-được)); T3-D7 |
| Tiến trình và bộ nhớ handler | Mã chạy cùng process có thể đọc dữ liệu của nhau | Host | Handler đọc file/DB khác hoặc giữ bí mật trong global; không có isolation để chặn | Local: direct call trong [engine](../../../src/codology/engine.py); T3-D3 |

## 4. Boundary, claim và ca bác bỏ

### 4.1 Ai enforce cái gì

| Concern | Host enforce | Framework enforce | Adapter enforce | Không ai enforce trong P0 | Evidence/sprint |
| --- | --- | --- | --- | --- | --- |
| Xác thực người dùng, tenant membership | **Có** — dựng `Principal` | Không; chỉ đọc `identity`/`tenant`/`permissions` | Không | IAM/PKI/OIDC thật | Static/Local; S8 tích hợp, S12 |
| Cấp/thu grant và policy source | **Có** — dựng `ReadGrant`, authority provider | Kiểm grant hiện có tại cửa | Lọc row theo grant nhận được | Freshness từ nguồn, hard-fail vs advisory | Static/Local; T3-D1 |
| Tenant/scope trên read | Cấu hình DB/role | Authorize, đẩy predicate xuống trước count/page | Thực thi lọc vật lý | Property-level, aggregate tổng quát | Local; S9 |
| Quyền invoke/decision | Cấp principal/authority | Permission declare, delegation, callback gate | Không | Prompt-based AI authority | Local; S8/S9/S11 |
| Chạy handler | Deploy mã, kiểm supply chain | Gọi ctx thu hẹp API, resolve có kiểm | Không | Isolation process/quota của handler | Local; T3-D3 |
| Session/guard/atomicity | Cấp connection/transaction | Bind capability, session, guard, commit | Mở đúng session, `rowcount`, commit rõ | Hành vi driver ngoài ca kiểm | Local SQLite; S8 |
| Artifact integrity | Deploy file/module, quảný secret | Pin revision + digest + closure | Không | Chữ ký/kênh publish bất biến | Local; S10, T3-D5 |
| Audit/effect/retention | Lưu trữ, relay, prune, bảo vệ log | Ghi record cùng unit, schema envelope | Dedup trong transaction | Redaction nội dung nhạy cảm | Local; T3-D4, S7-T6, S11 |

### 4.2 Query và metadata

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| `query` authorize trước khi đọc: grant phải khớp principal, tenant, `DefinitionKey` và permission ([query:319-329](../../../src/codology/query.py)) | Mượn grant của principal khác, grant tenant khác, definition version cũ | Grant là object do host truyền mỗi lần; engine **không** tự refresh từ nguồn | `ReadDenied`, không trả row/count | Local; S8 tích hợp provider authority |
| Predicate chỉ gồm phép so sánh có pushdown đã kiểm | Toán tử/value không hỗ trợ, predicate tự dựng | Không áp dụng; giới hạn là tập hỗ trợ hiện tại | `UnsupportedSecureQuery`, không fallback sang lọc client-side | Local ([query:100-123](../../../src/codology/query.py)); S9 |
| Tenant/scope/predicate/order đi vào `QueryRequest` trước adapter | Bỏ cột tenant/scope trong mapping, decode cursor sai scope | Scope được băm lại từ grant hiện có; đổi grant làm cursor cũ vô hiệu | `UnsupportedSecureQuery`/`InvalidCursor`, không lộ row của truy vấn khác | Local ([query:380-412](../../../src/codology/query.py)); S8/S9 |
| Traversal `navigable` lẫn `internal` đều bị từ chối trên SQLite | Dùng Link để đọc đích hoặc suy cardinality qua count | Không có chính sách traversal tươi trong P0 | Refusal; **đây là hồi quy an toàn, không phải ca traversal thành công** | Local ([query:29](../../../src/codology/query.py), [adapter](../../../src/codology/adapter.py)); S9 trên adapter đã conformance |
| Row/ref phát hành có seal nội tiến trình | Tự dựng `VersionedRef` hoặc `QueryRow` | Seal là token tiến trình, **không phải chữ ký hay ranh giới mã độc** | `ValueError` khi khởi tạo, `InvokeDenied` khi resolve ref không issued | Local ([query:158-216](../../../src/codology/query.py)); S9 |
| Resolve ref kiểm grant hiện hành, không cấp quyền từ ref | Ref cũ sau thu hồi quyền, sai type ngoài read set | Grant do host truyền lại tại `invoke`; thu hồi có hiệu lực khi host ngừng phát hành | `InvokeDenied`, không trả object | Local ([engine:330-339](../../../src/codology/engine.py)); S9 |
| Error envelope có mã nhưng **chưa có redaction cam kết** | Thông điệp lỗi xác nhận tồn tại/sai tenant cho caller không có quyền | Chưa có schema error versioned | Mặc định `DENIED` detail chung cho lỗi ngoài `InvokeDenied`; không coi là bảo vệ đầy đủ | Static/Local ([engine:582-601](../../../src/codology/engine.py)); T3-D6, S7-T4 |

### 4.3 Action và callback

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| `invoke` kiểm action permission trước khi dựng ctx và chạy handler ([engine:419-422](../../../src/codology/engine.py)) | Principal hết permission nhưng vẫn gọi action | Permission lấy từ `Principal` do host dựng cho request này | `DENIED`, handler không chạy | Local; S8 |
| Chỉ đọc/ghi/call đã khai báo trong graph đã link | Ghi resource không enlist, call không khai báo, child revision khác | Declaration cố định tại snapshot/manifest pinned | `UnboundWrite` ở bind, `UnboundWriteAttempt`/`InvokeDenied` ở invoke | Local ([gate_support](../../../src/codology/gate_support.py), [binding](../../../src/codology/binding.py)); S9/S10 |
| Delegation thu hẹp, không nâng quyền | Ambient service identity, permission broadening, call ngoài `calls` | Grant delegation nằm trong binding artifact đã deploy; đổi cần bind lại | `AmbientServiceIdentity`/`PermissionBroadened`/`UndeclaredCall`/`InvokeDenied` | Static/Local ([binding:86-99](../../../src/codology/binding.py)); S9 |
| `ctx.require` là business rejection, không phải authorization | `require(False, …)` để "từ chối" người gọi | Không liên quan authority | `REJECTED` + rollback, không ghi `DENIED` | Local ([engine:323-328](../../../src/codology/engine.py)); S9 |
| Key scope là tenant + requester + action identity; fingerprint khóa intent | Replay cùng key nhưng intent khác, key của principal khác | Ledger do host lưu; retention/prune do host | `KEY_MISUSE` trong envelope `DENIED`; replay cùng key+intent không chạy lại handler | Local ([ledger:45-78](../../../src/codology/ledger.py), [engine:426-446](../../../src/codology/engine.py)); S11 |
| Guarded write và một commit vật lý | Guard lệch, session tách, provider đổi giữa chừng | Capability/session đọc tại bind và `begin`; không tự refresh | `StalePlan`, `NoSharedTransaction`/`InconsistentSession`/`SessionMismatch`, rollback sạch | Local SQLite; S8 trên backend đối chứng |
| Commit mơ hồ là `UNKNOWN`, không tự coi là rollback | Timeout/disconnect sau khi gửi commit | Trạng thái thực do provider/host xác định qua reconcile | `UNKNOWN` + caller dùng `reconcile`; cấm retry mù | Local ([ports:109-127](../../../src/codology/ports.py)); S8/S11 |
| Callback authority tách requester, kiểm live tenant/role/permission/scope/self-approval/revocation/expiry | Approver ngoài tenant, tự duyệt, đã thu hồi, deadline hết hạn, callback key cũ | `ApprovalAuthorityProvider.authorize` được gọi lại mỗi callback; `revoked` được kiểm cả khi replay | `DENIED`, chỉ audit attempt; execution giữ `AWAITING_APPROVAL` | Local ([decision:210-238](../../../src/codology/decision.py), [decision:379-467](../../../src/codology/decision.py)); S11 |
| Provider authority không available thì fail closed | IAM/policy provider outage, `TransactionUnavailable`/`CommitOutcomeUnknown` | Lỗi provider chuyển thành lỗi authority, không dùng giá trị cũ | `AuthorityUnavailable`, không ghi decision | Local ([decision:180-188](../../../src/codology/decision.py)); S8/S11 |

### 4.4 Handler, adapter và `ctx` không phải sandbox

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| `ctx` là bề mặt API thu hẹp, được engine tạo và truyền trực tiếp | Handler dùng `os`, socket, file, module khác hoặc global để truy cập ngoài khai báo | Không có cơ chế thu hồi quyền với mã đang chạy; chỉ review/deploy lại | **Không có fail closed tự động** — cần host enforce process/DB ACL; đây là rủi ro đã ghi, không phải tính năng bảo vệ | Local ([engine:261-387](../../../src/codology/engine.py)); T3-D3, S7-T6 |
| `HandlerConventionError` chỉ ép chữ ký `handler(self, ctx, …)` | Static method `handle`, handler thiếu `ctx` | Kiểm tại link, không kiểm nội dung thân handler | `HandlerConventionError`/`LinkError`, không chạy action | Static ([handler](../../../src/codology/declarations/handler.py)); S9 |
| `ctx.resolve` chỉ nhận ref issued và nằm trong read set | Ref tự dựng, sai definition, tenant khác | Resolve lại theo grant truyền vào invoke | `InvokeDenied`, không trả object | Local ([engine:330-339](../../../src/codology/engine.py)); S9 |
| `ctx.call` chỉ child đã khai báo, đúng revision, có delegation và permission | Child có approval/effects nhưng gọi đồng bộ, permission lệch | Linked revision pinned trong manifest | `InvokeDenied`, không dispatch child | Local ([engine:341-387](../../../src/codology/engine.py)); S9/S10 |
| Adapter phải khai capability và mở đúng session vật lý | Provider bỏ capability, hai provider chiếm cùng nhãn, `begin` sai label | Kiểm tại bind/begin; cấu hình DB thay đổi giữa chừng không tự phát hiện | `MissingCapability`/`InconsistentSession`/`NoSharedTransaction`/`SessionMismatch` trước handler | Static/Local ([binding:420-493](../../../src/codology/binding.py)); S8 |
| Adapter thực thi guard và trả `rowcount` đúng | `rowcount == 0` được coi là thành công, upsert/trigger làm sai số row | Mỗi invoke đọc kết quả trong cùng transaction | `StalePlan`, không ghi đè giá trị cũ | Local SQLite; **chưa chứng minh** PG → S8 ([adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite)) |
| Session read-only / split-session bị từ chối | Provider read-only phát hiện muộn ở lệnh write đầu | Điểm phát hiện do driver/host; chưa ước lượng | `TransactionUnavailable` hoặc rollback sạch; không row/ledger/outbox mới | Tiêu chí kiểm, chưa chạy ([adapter contrast §6](adapter-contrast.md#6-ca-từ-chối-read-only-và-split-session)); S8 |

### 4.5 Audit và effect

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| Ledger entry nằm trong cùng transaction với business write | Commit business nhưng ledger thiếu; replay trả kết quả sai | Ledger do host lưu; prune làm mất khả năng replay | Không có `COMMITTED` observable nếu ledger không cùng commit; `UNKNOWN` khi không rõ | Local ([engine:546-565](../../../src/codology/engine.py)); S8/S11 |
| Decision attempt có audit riêng, không commit nghiệp vụ khi callback bị deny | Callback outsider vẫn làm đổi order; retry callback trùng key ghi audit thứ hai | Authority provider được gọi lại cả khi replay | `DENIED` + attempt record; execution vẫn `AWAITING_APPROVAL` | Local ([decision:339-467](../../../src/codology/decision.py)); S11 |
| Effect chỉ là intent snapshot trong outbox, không phải gửi | Handler gọi "send" trực tiếp; payload sai `payload_type`; effect không khai báo | Dedup id ổn định theo execution+effect; duplicate relay là bình thường | `UndeclaredEffect`/`InvalidEffectPayload`/`EffectConflict`/`EffectNotBound`; không row chưa commit được relay | Local ([outbox](../../../src/codology/outbox.py)); S11 |
| Effect failure không kéo business commit về `FAILED` | Relay lỗi làm execution mất `before/after` | Trạng thái effect tách `execution.status` | Business `COMMITTED` + effect `PENDING_RETRY`/`FAILED`; caller đọc `read_effect_status` | Local ([profile §3.2](product-scope-profile.md#32-vòng-đời-definition-và-instance)); S11 |
| Nội dung audit/effect chưa được phân loại và redaction | Input canonical/changes chứa field nhạy cảm bị đọc bởi auditor không có quyền | Retention/prune chưa có chính sách | **Không có fail closed tự động**; host phải khóa kho audit và định retention | Local records + [§40](../07-governance-and-security-model.md#sec-40); T3-D4, S7-T6 |

### 4.6 Artifact và secrets

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| Manifest pin đúng revision và digest module đã load | Host import module khác revision, đổi handler in-place, closure thiếu child/effect | Digest là SHA-256 bytes module tại pin; thay mã làm đổi digest | `DigestMismatch`/`KindMismatch`/`MissingArtifact`/`ClosureMismatch`/`InvalidManifest` | Local ([manifest](../../../src/codology/manifest.py)); S10 |
| Closure chỉ phủ declaration trong graph | Import/helper ngoài graph, anonymous value, mutate code đã import | Các phần này **nằm ngoài** phạm vi pin; digest không tự giải quyết | Không có fail closed ở đây — phải ghi rõ giới hạn, không tuyên bố toàn bộ logic được pin | Static ([manifest:1-28](../../../src/codology/manifest.py)); S10, T3-D5 |
| Digest là integrity của artifact địa phương, **không phải chữ ký hay kênh publish** | Artifact độc hại được kèm digest đúng do host deploy | Không có publish pipeline, signing hay rotation khóa | Không có xác thực nguồn gốc trong P0; host sở hữu supply chain | Static/Local; T3-D5, S10 |
| Secret không nằm trong source/repo | DSN/role/password bị commit, lộ trong exception/log hoặc effect payload | Rotation do host; engine không đọc env, không có secret store | **Không có fail closed tự động**; host dùng env/secret manager, tách role read-only và review log | Không có truy cập env/credential trong `src/codology`; [adapter contrast §8](adapter-contrast.md#8-chi-phí-vận-hành-và-phần-chưa-ước-lượng-được); T3-D7 |

## 5. Quyết định owner cần chốt cho mô hình tin cậy

Các mục dưới là **đề xuất chờ owner**, không được tự coi là đã duyệt và không dùng để đánh fail task khác.

| ID | Quyết định | Lựa chọn hiện tại / trigger | Không được suy ra |
| --- | --- | --- | --- |
| T3-D1 | Nguồn policy và chế độ freshness: host-coded grant hay IAM/OPA; hard-fail hay advisory khi stale | P0 host-coded; owner chọn provider và ngưỡng trước S8 | Engine tự refresh/thu hồi tức thời |
| T3-D2 | AI agent mang danh tính người dùng hay service identity; có discovery theo quyền hay không | Hai chế độ phải phân biệt; discovery là D | Prompt là authority |
| T3-D3 | Chấp nhận handler là mã đáng tin trong cùng process hay yêu cầu isolation | P0 là in-process, `ctx` **không** phải sandbox | Gate ctx là tương đương sandbox |
| T3-D4 | Phân loại dữ liệu audit/effect, redaction và retention | Bản ghi hiện có; retention/prune do host/T6 | Mọi input được ghi nguyên văn là an toàn |
| T3-D5 | Artifact authenticity: pin/digest địa phương hay bundle ký/publish bất biến | P0 pin + digest module | Digest chứng minh nguồn gốc |
| T3-D6 | Property-level access và hợp đồng error/redaction | Chưa có; cần definition cho field nhạy cảm | `DENIED` chung là không lộ thông tin |
| T3-D7 | Lưu trữ/xoay secret, role read-only và bảo vệ log | Host qua env, không lưu repo | Engine quản lý credential |

## 6. Tự đối chiếu S7-T3, non-claims và liên kết

| Tiêu chí S7-T3 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Actor human/service/AI, tenant, handler/adapter, query/metadata, action/callback, audit/effect, artifact, secrets | §2 actor, §3 tài nguyên, §4 boundary | Đề xuất, chờ owner |
| Mỗi claim gắn negative case, freshness/revocation hoặc fail closed | Bảng §2–§4 có cột riêng cho ba nhóm này | Đề xuất; ca S8/S9/S11 chưa chạy |
| Phần do host enforce được chỉ ra | §1 nguyên tắc 1, §4.1 cột Host, §2 hàng host operator | Đề xuất |
| Không gọi `ctx` là sandbox | §1 nguyên tắc 2 + §4.4; nêu rõ direct call và không có isolation | Tuân thủ |
| Không dùng proposal làm approval hay bằng chứng runtime | §5 + non-claims dưới đây | Tuân thủ |

**Non-claims**

- Không có IAM thật, sandbox, process isolation, secret store, kênh publish/signing, property-level policy, redaction hay SLA được cài đặt hoặc tuyên bố trong Sprint 7.
- Không đổi P0, không thêm capability M/O, không xóa mục tiêu F/C, không sửa status của [sprint plan](../../sprint-plans/sprint-7.md), không sửa [profile](product-scope-profile.md) hay [đối chứng adapter](adapter-contrast.md) đã bàn giao.
- Mọi "fail closed" ở §4 là hợp đồng sẽ kiểm; trừ khi ghi Local, chúng chưa được chạy trên backend đối chứng. SQLite từ chối traversal là hồi quy an toàn, không phải ca traversal thành công.
- Không đánh PASS cho runtime, production hay release; T3 chỉ là hợp đồng và phương án kiểm chứng.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Ma trận sản phẩm](../../product-readiness.md) · [Profile phạm vi sản phẩm](product-scope-profile.md) · [Đối chứng adapter](adapter-contrast.md)
- [Governance and Security Model §§35–40](../07-governance-and-security-model.md#sec-35) · [Engine Boundary and Adapter Capabilities](../deep-dives/04-engine-boundary-and-adapter-capabilities.md) · [Implementation baseline](implementation-baseline.md)
- [Query](../../../src/codology/query.py) · [Engine](../../../src/codology/engine.py) · [Decision](../../../src/codology/decision.py) · [Binding](../../../src/codology/binding.py) · [Ledger](../../../src/codology/ledger.py) · [Outbox](../../../src/codology/outbox.py) · [Manifest](../../../src/codology/manifest.py) · [Ports](../../../src/codology/ports.py) · [Handler convention](../../../src/codology/declarations/handler.py)
