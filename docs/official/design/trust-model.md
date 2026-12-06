# Trust Model — Actors, Sensitive Resources and Boundaries

*§1–§6 are historical S7 design/evidence context. §7 records the owner-approved S12 security semantics and current implementation gaps; the decision log is the durable record. This is not runtime evidence. The selected boundary is host-authenticated identity/authority with fail-closed checks, one shared Function/Action decision contract with separate permissions, live reauthorization and separately authorized audit export. Handlers remain trusted in-process Python; this document does not implement IAM, a sandbox, production audit controls or a release claim.*

## 1. Cách đọc và bốn nguyên tắc

| Trục | Nhãn | Nghĩa | Không được suy ra |
| --- | --- | --- | --- |
| Enforcement | Host / Framework / Adapter / Author code | Ai thực sự chặn một hành vi ở lớp nào | "có khai báo" đồng nghĩa "có enforcement runtime" |
| Bằng chứng | Static / Local / Chưa chứng minh | Mức độ bằng chứng hiện có | Chưa chứng minh đồng nghĩa không thể làm hay non-goal |
| Cam kết | Đề xuất / Đã duyệt | Trạng thái quyết định của owner | Đề xuất là approval |
| Bảo vệ | Contract gate / isolation | Gate kiểm tra hợp đồng trong cùng tiến trình vs cô lập hệ thống | Gate trong tiến trình là sandbox |

Bốn nguyên tắc bắt buộc khi đọc mọi bảng ở §2–§4:

1. **Host cấp danh tính và authority; framework chỉ kiểm authority mà nó nhận được.** `Principal`, `ReadGrant` và `ApprovalAuthorityProvider` do host dựng ([query](../../../src/codology/read/query.py), [decision](../../../src/codology/decision.py)). Engine kiểm giá trị hiện có tại mỗi cửa, nhưng không tự xác thực người dùng, không truy IAM/PKI và không biết grant đã bị thu hồi ở nguồn hay chưa.
2. **`ctx` không phải sandbox.** `HandlerCtx` là một đối tượng Python có `__slots__` và bị engine gọi trực tiếp trong cùng process (`handler(declaration(), ctx, **arguments)` trong [engine](../../../src/codology/engine.py)). Nó thu hẹp *bề mặt API* (principal, reads, writes, calls, `uow`, `require`, `resolve`, `call`), không cô lập *thực thi*: handler vẫn là mã Python đáng tin do author viết, có thể import module khác, mở connection/socket khác, đọc file hoặc sửa global. Không có process boundary, seccomp, resource quota hay audit cho I/O tùy ý của handler trong P0. Gọi `ctx` là "sandbox" là sai hợp đồng.
3. **Declared capability không phải conformance hay runtime.** Binding chặn action khi provider không khai capability hoặc session không dùng được; điều đó không chứng minh provider thực thi đúng semantics. Phải phân biệt ba lớp như [engine boundary](../deep-dives/04-engine-boundary-and-adapter-capabilities.md) và [đối chứng adapter](adapter-contrast.md).
4. **Mỗi fail closed là một kết quả quan sát được.** Kết quả đó là `DENIED`/`ReadDenied`/`UnsupportedSecureQuery`/`InvalidCursor`/`StalePlan`/`UNKNOWN`/`AuthorityUnavailable`/`NoSharedTransaction`/`DigestMismatch` hoặc "không có row/commit", không phải chỉ là nhận xét thiết kế.

## 2. Actor và nguồn authority

| Actor | Ai cấp danh tính / authority | Boundary và ca âm tính | Freshness / thu hồi | Bằng chứng + sprint |
| --- | --- | --- | --- | --- |
| Human requester (web/CLI) | Host xác thực, dựng `Principal(identity, tenant, permissions)` cho mỗi request | Chỉ gặp engine qua `query`/`invoke`/`approve`; gọi trực tiếp DB bằng credential riêng là **ngoài boundary** và framework không chặn được ([§35](../07-governance-and-security-model.md#sec-35)) | Mỗi lần gọi dùng `Principal` do host truyền; permission cũ trong object đã dựng vẫn có giá trị cho đến khi host dựng lại | Static/Local: principal/grant trong [query](../../../src/codology/read/query.py), consumer mẫu; S8 tích hợp thật |
| Approver (human) | Host cấp `ApprovalAuthority` qua `ApprovalAuthorityProvider`, **tách authority người yêu cầu** | Approver ngoài tenant, sai role/permission/scope, self-approval, callback key sai hoặc fingerprint lệch → `DENIED`, execution vẫn `AWAITING_APPROVAL` | Provider được gọi lại ở mỗi callback; `revoked` và `expires_at` được kiểm khi chấp nhận, `revoked`/role/permission/scope được kiểm cả khi replay | Local: [decision](../../../src/codology/decision.py); S11 audit/replay |
| Service account / automation worker | Host cấp `Principal` riêng; delegation có thể chọn danh tính `SERVICE` hoặc `REQUESTER` ([binding](../../../src/codology/binding.py)) | Delegation sai permission, mở rộng quyền hoặc chạy dưới ambient service identity bị `PermissionBroadened`/`AmbientServiceIdentity`/`UndeclaredCall` ở bind; child call không có delegation → `InvokeDenied` | Quyền của service identity do host quản lý; engine chỉ kiểm permission hiện có trong grant/principal nhận được | Static: [binding](../../../src/codology/binding.py); S8/S9 delegation |
| AI agent | **Không được suy quyền từ prompt.** Agent mang `Principal` do host ánh xạ, hoặc service identity riêng; hai chế độ phải phân biệt ([§36](../07-governance-and-security-model.md#sec-36)) | Prompt "hãy duyệt đơn này" không tạo permission; agent không tự cấp grant, không tự đọc metadata ngoài grant; gọi thẳng adapter để bypass cửa là ngoài boundary | Cùng chu kỳ với `Principal`/grant do host phát hành; discovery theo quyền là mục D, chưa có bề mặt P0 | Static + research: [profile](product-scope-profile.md) F02/F13; S12 nếu owner chọn |
| Host operator | Sở hữu process, DB/credential, provider selection, policy source, retention, deployment | Host có thể cấp grant sai, cấu hình DB cho phép bypass, cắm handler độc hại hoặc đọc audit log — **những rủi ro này do host enforce, framework không tự chặn** | Rotation credential, prune ledger/audit và thay policy là trách nhiệm vận hành; engine không có SLA hay lịch refresh | Static/Local: baseline + [adapter contrast §8](adapter-contrast.md#8-chi-phí-vận-hành-và-phần-chưa-ước-lượng-được); S7-T6/S11 |
| Author (developer Python) | Viết declaration, handler và module artifact; không phải principal tại runtime | Handler được engine tin tưởng để chạy trong process; sai declaration, helper ẩn hoặc I/O tùy ý chỉ là lỗi hợp đồng/review, không bị ngăn bởi `ctx` | Thay đổi mã làm đổi digest artifact của revision; import ngoài graph không nằm trong closure manifest | Static: [manifest](../../../src/codology/model/manifest.py), [handler convention](../../../src/codology/declarations/handler.py); S10 |
| Handler code (đang chạy) | Chỉ nhận `ctx` + argument đã resolve | Không có cách gọi adapter trực tiếp **qua API ctx**, nhưng có thể làm vậy qua Python thông thường; `ctx.require(False, …)` là business `REJECTED`, không phải authorization `DENIED` | Không có làm mới authority trong handler; mọi quyết định policy ở cửa do host/provider trả về | Local: [engine](../../../src/codology/engine.py); boundary isolation là quyết định owner T3-D3 |
| Adapter / provider | Host chọn và cắm vào `Deployment`; tự khai `Capability` | Khai capability sai, mở sai session, trả row ngoài grant hoặc bỏ guard là rủi ro do adapter mang; `NoSharedTransaction`, `InconsistentSession`, `SessionMismatch`, `MissingCapability`, `UnsupportedSecureQuery` chặn ở bind/begin/fetch | Capability được đọc tại bind và begin; không có tự phát hiện thay đổi cấu hình DB giữa chừng | Static/Local SQLite; **chưa chứng minh** backend khác → S8 |
| Relay / effect receiver / auditor | Host vận hành relay, receiver dedup và kho audit | Relay chỉ đọc committed; duplicate là bình thường; receiver không dedup thì effect lặp; đọc audit bằng credential riêng là ngoài cửa engine | At-least-once, không exactly-once; retention/prune do host | Local: [outbox](../../../src/codology/outbox.py), [relay](../../../src/codology/relay.py); S11/S12 |

## 3. Tài nguyên nhạy cảm

| Tài nguyên | Lý do nhạy cảm | Chủ sở hữu | Ca âm tính cần ngăn | Bằng chứng + sprint |
| --- | --- | --- | --- | --- |
| Row tenant và field như tài khoản ngân hàng/lương ([§37](../07-governance-and-security-model.md#sec-37)) | Lộ dữ liệu cá nhân hoặc của tenant khác | Host (DB/policy) + engine (cửa đọc) | Hàng tenant B làm đổi page/count của tenant A; field bị chiếu dù không có grant | Local: tenant/scope được pushdown trước page/count; `QueryPolicy` kiểm operation/field và redacts projection ở engine sau fetch; provider-side field suppression và live host IAM chưa được chứng minh ([metadata model](property-metadata-model.md)); T03/M3 |
| Cursor, order và aggregate/count | Suy ra tập bị cấm qua phân trang hoặc đếm | Engine phát hành, adapter thực thi | Dùng cursor của query khác grant/predicate/order/session → `InvalidCursor`; đổi scope giữa hai trang vẫn lấy được row cũ | Local: `_cursor_scope`/`_decode_cursor` ([query](../../../src/codology/read/query.py)); S9 |
| `QueryRow`/`VersionedRef` | Ref là handle tới object; trao ref không được trao quyền | Engine phát hành | Dựng ref tay, dùng ref sai type/tenant/scope/stale hoặc đã mất quyền → từ chối; lỗi không được xác nhận tồn tại | Local: seal `_ISSUE_TOKEN`, `is_issued_ref`, resolve lại theo grant ([query](../../../src/codology/read/query.py), [engine](../../../src/codology/engine.py)); S9 |
| Metadata/capability/module version | Cho phép kẻ gọi suy ra graph, revision và năng lực hệ thống | Host + snapshot | Introspection không phân quyền; capability tự báo được tin là đã conformance | Static/Local: snapshot/manifest + [adapter contrast §4](adapter-contrast.md#4-capability-overlap-với-sqlite); S10/S12 |
| Ledger, decision record, execution payload | Chứa ai làm gì, input canonical và kết quả | Host lưu; engine định schema | Replay key khác intent vẫn trả kết quả cũ; callback outsider ghi nghiệp vụ; audit bị prune làm mất bằng chứng | Local: `RequestScope`, `DecisionRecord`, attempt riêng ([ledger](../../../src/codology/ledger.py), [decision](../../../src/codology/decision.py)); retention T3-D4/T7 |
| Outbox/effect payload | Nội dung thông báo có thể chứa dữ liệu nhạy cảm | Host relay; engine chỉ ghi intent | Enqueue effect không khai báo, payload sai type, dedup conflict, relay duplicate lặp effect | Local: [outbox](../../../src/codology/outbox.py) `UndeclaredEffect`/`EffectConflict`; S11 |
| Manifest và artifact bytes | Quyết định logic chạy; đổi mã là đổi hành vi | Author/host deploy | Pin trỏ revision khác, digest lệch, closure thiếu → `DigestMismatch`/`MissingArtifact`/`ClosureMismatch` | Local: [manifest](../../../src/codology/model/manifest.py); S10 |
| Secrets/DSN/role credential | Lộ là lọt toàn bộ DB/host | Host; **không nằm trong module/repo** | Ghi secret vào source, exception/log hoặc payload effect; dùng chung role write cho mọi consumer | Không có module nào trong `src/codology` đọc env/secret; host cung cấp qua env ([adapter contrast §8](adapter-contrast.md#8-chi-phí-vận-hành-và-phần-chưa-ước-lượng-được)); T3-D7 |
| Tiến trình và bộ nhớ handler | Mã chạy cùng process có thể đọc dữ liệu của nhau | Host | Handler đọc file/DB khác hoặc giữ bí mật trong global; không có isolation để chặn | Local: direct call trong [engine](../../../src/codology/engine.py); T3-D3 |

## 4. Boundary, claim và ca bác bỏ

### 4.1 Ai enforce cái gì

| Concern | Host enforce | Framework enforce | Adapter enforce | Không ai enforce trong P0 | Evidence/sprint |
| --- | --- | --- | --- | --- | --- |
| Xác thực người dùng, tenant membership | **Có** — dựng `Principal` | Không; chỉ đọc `identity`/`tenant`/`permissions` | Không | IAM/PKI/OIDC thật | Static/Local; S8 tích hợp, S12 |
| Cấp/thu grant và policy source | **Có** — host dựng `Principal`, `ReadGrant` và authority provider | Kiểm grant/policy đã nhận tại cửa | Lọc row theo grant nhận được | `FunctionReadAuthority` được hỏi theo mỗi thao tác đọc; Action root vẫn nhận `Principal`/grants từ host và không tự refresh source. Chưa có contract freshness/revoke chung giữa hai đường | Static/Local; đề xuất D12-03 |
| Tenant/scope/field trên read | Host gắn policy với principal/tenant | Kiểm tenant/scope và `QueryPolicy` trước fetch; projection bị redacted trước trả caller | Thực thi row scope; hiện chưa có đảm bảo provider loại mọi field bị hạn chế khỏi SELECT | Read field grant không tự cấp quyền invoke, metadata, link hay write; Action có authority `write` riêng theo resource/field/scope cho đúng field mutation đăng ký | Local cho read SQLite; S16-T02 trên host field-write gate |
| Quyền invoke/decision | Cấp principal/authority | Permission declare, delegation, callback gate | Không | Prompt-based AI authority | Local; S8/S9/S11 |
| Chạy handler | Deploy mã, kiểm supply chain | Gọi ctx thu hẹp API, resolve có kiểm | Không | Isolation process/quota của handler | Local; T3-D3 |
| Session/guard/atomicity | Cấp connection/transaction | Bind capability, session, guard, commit | Mở đúng session, `rowcount`, commit rõ | Hành vi driver ngoài ca kiểm | Local SQLite; S8 |
| Artifact integrity | Deploy file/module, quảný secret | Pin revision + digest + closure | Không | Chữ ký/kênh publish bất biến | Local; S10, T3-D5 |
| Audit/effect/retention | Lưu trữ, relay, prune, bảo vệ log | Ghi record cùng unit, schema envelope | Dedup trong transaction | Phân loại/redaction nội dung và quyền read/export audit chưa được hoàn tất | Local; T3-D4 lịch sử, D12-03 |

### 4.2 Query và metadata

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| `query` authorize trước khi đọc: grant phải khớp principal, tenant, `DefinitionKey` và permission ([query](../../../src/codology/read/query.py), [policy](../../../src/codology/read/query_policy.py)) | Mượn grant của principal khác, grant tenant khác, definition version cũ | `query()` chỉ kiểm policy/grant được truyền vào; `FunctionReadSession` hỏi `FunctionReadAuthority` lại cho từng operation. Nó không làm mới IAM ngoài host | `ReadDenied`, không row/count; policy revision gắn cursor | Local; nguồn authority/freshness của host vẫn thuộc D12-03 |
| Predicate chỉ gồm phép so sánh có pushdown đã kiểm | Toán tử/value không hỗ trợ, predicate tự dựng | Không áp dụng; giới hạn là tập hỗ trợ hiện tại | `UnsupportedSecureQuery`, không fallback sang lọc client-side | Local ([query:100-123](../../../src/codology/read/query.py)); S9 |
| Tenant/scope/predicate/order đi vào `QueryRequest` trước adapter | Bỏ cột tenant/scope trong mapping, decode cursor sai scope | Scope được băm lại từ grant hiện có; đổi grant làm cursor cũ vô hiệu | `UnsupportedSecureQuery`/`InvalidCursor`, không lộ row của truy vấn khác | Local ([query:380-412](../../../src/codology/read/query.py)); S8/S9 |
| Traversal `navigable` lẫn `internal` đều bị từ chối trên SQLite | Dùng Link để đọc đích hoặc suy cardinality qua count | Không có chính sách traversal tươi trong P0 | Refusal; **đây là hồi quy an toàn, không phải ca traversal thành công** | Local ([query:29](../../../src/codology/read/query.py), [adapter](../../../src/codology/adapters/sqlite/provider.py)); S9 trên adapter đã conformance |
| Row/ref phát hành có seal nội tiến trình | Tự dựng `VersionedRef` hoặc `QueryRow` | Seal là token tiến trình, **không phải chữ ký hay ranh giới mã độc** | `ValueError` khi khởi tạo, `InvokeDenied` khi resolve ref không issued | Local ([query:158-216](../../../src/codology/read/query.py)); S9 |
| Resolve ref kiểm grant hiện hành, không cấp quyền từ ref | Ref cũ sau thu hồi quyền, sai type ngoài read set | Grant do host truyền lại tại `invoke`; thu hồi có hiệu lực khi host ngừng phát hành | `InvokeDenied`, không trả object | Local ([engine:330-339](../../../src/codology/engine.py)); S9 |
| Error envelope có mã nhưng **chưa có redaction cam kết** | Thông điệp lỗi xác nhận tồn tại/sai tenant cho caller không có quyền | Chưa có schema error versioned | Mặc định `DENIED` detail chung cho lỗi ngoài `InvokeDenied`; không coi là bảo vệ đầy đủ | Static/Local ([engine:582-601](../../../src/codology/engine.py)); T3-D6, S7-T4 |

### 4.3 Action và callback

| Claim (enforcement) | Ca âm tính | Freshness / thu hồi | Fail-closed quan sát được | Evidence + sprint |
| --- | --- | --- | --- | --- |
| `invoke` kiểm action permission trước khi dựng ctx và chạy handler ([engine](../../../src/codology/engine.py)) | Principal hết permission nhưng vẫn gọi action | Root invoke đọc permission từ `Principal` host đưa vào; không gọi authority source live tại cửa | `DENIED`, handler không chạy nếu permission vắng | Local; shared live Function/Action gate là đề xuất T03, không phải claim hiện tại |
| Chỉ đọc/ghi/call đã khai báo trong graph đã link | Ghi resource không enlist, field không có host grant, call không khai báo, child revision khác | Declaration cố định tại snapshot/manifest; host field-write grant được đọc live trên field mutation thực tế | `UnboundWrite` ở bind, `UnboundWriteAttempt`/`InvokeDenied` ở invoke; không có business/ledger/outbox commit | Local ([gate_support](../../../src/codology/actions/gate_support.py), [binding](../../../src/codology/actions/binding.py), [host invoke](../../../src/codology/host/invoke.py)); S9/S16-T02 |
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
| Manifest pin đúng revision và digest module đã load | Host import module khác revision, đổi handler in-place, closure thiếu child/effect | Digest là SHA-256 bytes module tại pin; thay mã làm đổi digest | `DigestMismatch`/`KindMismatch`/`MissingArtifact`/`ClosureMismatch`/`InvalidManifest` | Local ([manifest](../../../src/codology/model/manifest.py)); S10 |
| Closure chỉ phủ declaration trong graph | Import/helper ngoài graph, anonymous value, mutate code đã import | Các phần này **nằm ngoài** phạm vi pin; digest không tự giải quyết | Không có fail closed ở đây — phải ghi rõ giới hạn, không tuyên bố toàn bộ logic được pin | Static ([manifest:1-28](../../../src/codology/model/manifest.py)); S10, T3-D5 |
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
- [Query](../../../src/codology/read/query.py) · [Engine](../../../src/codology/engine.py) · [Decision](../../../src/codology/decision.py) · [Binding](../../../src/codology/binding.py) · [Ledger](../../../src/codology/ledger.py) · [Outbox](../../../src/codology/outbox.py) · [Manifest](../../../src/codology/model/manifest.py) · [Ports](../../../src/codology/ports.py) · [Handler convention](../../../src/codology/declarations/handler.py)

## 7. S12 contract — trust, authority and security oracles

### 7.1 Decision state and evidence boundary

This section records the owner-approved S12 security semantics, not an implementation result. The durable decision is in the [decision log](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts). Existing source evidence is scoped and no new runtime check is claimed.

| Decision area | Owner-approved semantics | Remaining / not implied |
| --- | --- | --- |
| Initial profile | Embedded Python + SQLite first; provider contracts permit multiple backends. PostgreSQL is optional, not mandatory for the initial profile. | Exact public imports/error versions, supported provider matrix, production or release. |
| Host identity and authority | The host supplies authenticated identity and current authority; unavailable, stale or mismatched authority fails closed. | Concrete IAM and numeric freshness/revocation SLA. |
| Function and Action | One host-owned authorization contract applies to both boundaries with separate Function/Action and dependency permissions, live checks and Action commit reauthorization. | Shared implementation, exact public API/version and broader SLO are not established. |
| Audit and handlers | Audit read/export is separately controlled; handlers are trusted in-process Python only. | Exact audit policy/retention and any sandbox/isolation. `ctx` is not a sandbox. |

For multi-type consumers, apply the same current authority boundary to every concrete member, field and operation. C09's explicit version-pinned structural membership and global mixed query/Function are owner-approved design semantics, not runtime behavior.

`ctx` is an API-surface restriction, not isolation. `Principal`, `ReadGrant`, `QueryPolicy`, an exported declaration, `navigable` Link, issued `VersionedRef`, artifact digest, adapter capability, or cursor is not by itself an authority grant. Python code already loaded in the host process can construct or call other objects, import modules, open its own connection/socket, read files, or mutate globals. If handlers or consumers are not trusted, refuse to execute them until the host supplies and separately verifies an isolation boundary; this contract does not provide one.

### 7.2 Actors, authority and freshness

| Actor | Authority and secret ownership | Required boundary and freshness | Not established |
| --- | --- | --- | --- |
| Host / authentication adapter | Authenticate a human, service or AI subject; map it to principal identity and tenant; source and revoke permissions; own DB/session credentials, provider configuration, policy source and deployment. | The host is the sole identity/authority source. It constructs authority from authenticated host context, never from handler parameters or a consumer-supplied grant; missing, stale, malformed or unavailable authority fails closed at each gate. | Real IAM/PKI/OIDC, a numeric freshness/revocation SLA, secure secret store or production rotation. |
| Business consumer | Request a specific exported Function or Action and typed inputs; it does not own identity, provider credentials or grants. | May request an operation but cannot widen tenant, scope, field, Link, write or callback rights. A host integration must keep trust-bearing objects behind its trusted boundary. | Same-process Python callers cannot be treated as adversaries without isolation. |
| Function handler | Author-owned Python code; the framework context exposes only the selected read dependencies and no write/Action/effect port. | Treat handler as trusted. Recheck authority for each query/ref/Link operation; return no Function value when any declared read is denied or unavailable. | `FunctionContext` is not a sandbox and cannot block ambient Python I/O or direct provider access. |
| Action handler | Author-owned Python code; framework UoW and declarations bound its intended reads/writes/calls. | Treat handler as trusted. Gate Action invocation separately from each dependency/read/write; revalidate the current authority and state before commit. | No protection from a handler that bypasses `ctx` via Python, another connection, or external side effects. |
| Provider / adapter | Host selects a DB role, physical session, mapping and provider; provider reads and writes the host's data. | Enforce tenant/scope and selected field/Link predicates in the provider where supported; reject wrong mapping/capability/session rather than post-filtering without a bound. Bind preflight to the actual opened storage/session. | A declared capability is not conformance; direct DB access with another credential is outside the framework gate. |
| Approver / operator | Host authenticates a separate actor and supplies current approval authority; audit operator has its own read/export rights. | Re-authorize on each callback and replay; check tenant, role, permission, scope, self-approval rule, expiry and revocation. Requester permission never implies approver authority. | A synthetic role is not a real approval separation or operator identity. |

### 7.3 One authorization contract for Function and Action

Use one owner-approved host-owned authorization decision contract at both Function and Action entry boundaries and every governed dependency operation. It is not a caller-facing grant API. The conceptual decision binds authenticated principal and host-derived tenant/scope, operation kind, exact `DefinitionKey` version, per-definition grant, field/Link operations and current policy revision. The host supplies identity/authority; framework/provider gates enforce the result and pass only the minimum approved scope onward. The shared decision boundary is a design constraint; the current independent code seams have not yet been integrated.

Use the same host-owned authority contract, identity/scope binding, freshness rule and denial/redaction invariant for both paths, while keeping permission names and operations separate:

| Gate | Independent permission being checked | Additional governed rights |
| --- | --- | --- |
| Function entry | `Function.invoke` for the exact exported Function/version. | Read rights for each declared dependency, query operation and field, ref resolution, and every Link edge/target. A Function never gains write, Action, approval or effect rights. |
| Action entry | `Action.invoke` for the exact Action/version. | Each read/write definition and field, child Action delegation, transaction/capability, and any approval/effect contract. A read grant or shared Function gate never grants mutation. |
| Approval callback/resume | A distinct, current approver authority for that decision. | Tenant, role, permission, scope, self-approval, expiry, revocation and the exact pending execution/callback. |
| Audit read/export | Explicit audit-read or audit-export permission. | Resource scope, record filters, tenant boundary and export operation. Permission to create an audit event is not permission to inspect or export it. |

The current code is a seam, not an already shared implementation. `call_function()` checks Function permission on its `Principal`; `FunctionReadSession` asks its host-pinned authority for a grant/policy and Link/definition authority for each read. `query()` validates a supplied `QueryPolicy` before provider fetch. `engine.invoke()` currently checks Action permission on its input `Principal` and uses host-supplied grants/provider; it does not share that Function authority decision. Approval callbacks use a separate provider. M2 must integrate these seams under one host-owned contract without merging permissions or claiming a new public surface.

Refuse with no stale-cache fallback when authority is missing, throws, is malformed/expired, mismatches principal/tenant/definition, or cannot provide the revision needed by the operation. Refuse before provider/handler work. A revocation is effective at the next gate that observes the new host state; this does not promise cancellation of trusted Python already running or instant distributed revocation during a transaction. The owner selected these semantics; concrete authority-source integration, exact revision/expiry representation and any stronger revocation guarantee remain unimplemented/unselected.

### 7.4 Tenant, field, Link and metadata rules

| Resource | Recommended authorization key | Deny behavior |
| --- | --- | --- |
| Tenant and scope | Authenticated principal + host-derived tenant + exact grant scope + logical definition/version. Never trust request tenant alone; `(type, tenant, key)` is the read boundary. | No cross-tenant or out-of-scope row, ref, Link target, page cardinality, count or cursor. Refs and identical keys in another tenant do not retarget. |
| Field | Exact definition/version + tenant + field + operation (`projection`, `predicate`, `order`, `count`, `cursor`; any later aggregate must be separately selected). | Deny before provider work when the requested field/operation is not granted; return no partial page or count. Redact projection before returning. Do not infer field permission from Object-level read, Action write, or another field's permission. |
| Link | Source definition/tenant + exact Link declaration and binding + every intermediate/target definition, tenant and read grant. | `exported` and `navigable` establish reference/traversal eligibility, not data authority. Deny internal, unexported, unbound, ambiguous, wrong-target, unauthorized or stale routes with no target identity, path, row, count or cursor. |
| Metadata | Separate introspection/metadata operation, exact definition and each field/member exposed. | No inventory of hidden definitions, fields, descriptions, units, sensitivity labels, capability or member presence without explicit grant. Metadata absence/denial must not disclose which hidden item exists. |
| Audit | Separate audit read/export operation and authorized tenant/record scope. | Do not expose records, existence, count or export receipt on denial. Writer-side event emission does not confer read/export authority. |

The initial profile is embedded Python/SQLite, with the host as identity and authority owner; provider contracts remain designed for multiple backends. For multi-type consumers, authorize each concrete type, field and operation independently. C09's explicit version-pinned structural membership, global order/page/count/cursor and shared read-only Function are owner-approved semantics; a denied member must not change visible output or leak its type. No multi-type runtime is implemented.

Current evidence is bounded: `QueryPolicy` has explicit operation/field sets, verifies principal/tenant/definition, and `query()` rejects unauthorized filter/order/count/cursor use before `provider.fetch()`. Projection values are redacted at the engine after the provider has returned the mapped row; this is not proof the physical query avoids selecting a restricted mapped column. `FunctionReadSession` asks its host authority for each read and route. These are existing source/test seams, not proof of live IAM, universal provider-side field suppression, PostgreSQL behavior or a completed Action gate. `FieldQueryAuthority` is a compatibility adapter that treats a field-only authority as allowing its defined read operations; do not reuse it as an invoke, write, metadata or audit permission.

### 7.5 Fail-closed decision table

Every row below is a proposed oracle for synthetic fixtures, not a newly run check. A refusal is a whole-operation outcome; do not convert one into an empty-success response, partial result, fallback identity, or policy downgrade.

| Scenario | Expected public result | Independent observer / invariant |
| --- | --- | --- |
| Valid Function invocation with its separate invoke permission and current read/field/Link grants. | One typed result and value-free provenance; no write port. | Provider sees only permitted requests; no Action, write, ledger or outbox state changes. |
| Valid Action invocation with current invoke/read/write authority and bound transaction. | One explicit `COMMITTED`, `REJECTED`, or declared `AWAITING_APPROVAL` outcome. | Observer sees either the complete authorized write + ledger + outbox intent in one enlisted transaction, or no mutation; never a partial commit. |
| Missing, malformed, stale, mismatched or unavailable authority; a grant for another principal, tenant or definition; caller attempts to supply/widen a grant. | One coarse authorization refusal; no stale fallback or handler/provider call. | Provider/handler call count is zero; for an Action, business rows, ledger and outbox are unchanged. Record only a minimized internal decision event if its audit sink is available. |
| Same logical key/data in tenant B while tenant A is authorized; mismatched scope or revoked scope. | No tenant-B row/ref/target; count and page reflect only A's authorized set. A direct cross-scope ref/Link request is refused without confirming target existence. | Paired fixture changes only B's canary; A's rows, order, count and cursor availability remain unchanged. |
| Denied field used in projection, predicate, sort, count or cursor, or the field-policy source fails. | Coarse refusal before provider work for a denied request; no partial projection/page, count, cursor or field name. Reuse of a cursor after policy revision changes is `InvalidCursor`/the selected generic refusal. | No canary value, count, order, cursor scope or hidden-field name escapes; state is unchanged. Projection masking is not evidence of provider column suppression. |
| Link is `internal`/unexported, binding is stale/wrong, target or intermediate grant is absent, or route/capability cannot be proven. | Refuse the whole route; no target identity, path, row, cardinality, count or cursor. | No provider fetch past the failing preflight/gate; no partial traversal result. `navigable` alone never grants target access. |
| Metadata inspection or audit read/export lacks its independent permission. | Same coarse refusal as other protected-resource denials; no record, field, type, count or export receipt. | No unauthorized audit read or downstream export; writer-only permission is unchanged. |
| Required audit sink is unavailable. | Recommended fail closed before a protected state-changing operation/commit; do not report a successful audited operation. | No business/ledger/outbox change. D12-03 must decide which read/deny events require durable audit and which diagnostics may be best-effort. |
| Provider mapping/capability/session differs from preflight, or an atomic Action spans sessions. | Refuse before handler or write; do not fallback to another provider/backend. | No SQL/business write, ledger, outbox intent, or partial result. Verify physical session identity and storage fingerprint independently. |
| Authority or guarded object revision changes after Action handler execution but before commit. | Refuse/`StalePlan`; no business commit. | Re-read through an independent connection: business rows, ledger and outbox unchanged. A handler's direct external side effect remains outside this contract. |
| Commit outcome cannot be determined. | Explicit `UNKNOWN`; do not call it rollback or retry the Action with a fresh key. Reconcile using the original tenant/principal/Action scope and request key. | Observer/reconciler determines the durable outcome; no second handler execution or duplicate effect intent. This is distinct from a known refusal. |
| Approval is denied, revoked, expired, mismatched or replayed by an unauthorized approver. | Coarse `DENIED`; pending execution stays `AWAITING_APPROVAL`. | No business mutation; only a separately protected minimal attempt record. Replay rechecks live authority and does not re-run the requester handler. |

### 7.6 Redaction, canary and side-channel oracle

Recommend one stable coarse public class (`DENIED`) for missing-versus-forbidden resource, cross-tenant, field, Link, metadata, cursor-policy and audit-access refusals. Preserve `REJECTED` for a business condition and `UNKNOWN` for an epistemically uncertain commit; do not merge these categories. The public detail must not include field/type/tenant existence, grant source, policy rule, SQL, physical mapping, key/ref, cursor, canary, raw exception or handler stack. Exact error names/messages/version remain conditional on D12-01; current source-level static messages do not establish a versioned public redaction guarantee.

Use paired synthetic fixture databases with the same authorized rows and request but a different secret canary only in a denied field, hidden tenant, hidden Link target or protected metadata. Compare the public status/code and message class, returned rows/values, page length/order, count, cursor presence and ability to continue, metadata shape, and Action outcome. The authorized observer compares actual DB state, ledger, outbox intent and redacted audit event. The public observations must be indistinguishable except for permitted data; an unauthorized canary must never change visible count/order/page or appear in errors or provenance.

For timing, collect repeated paired runs under the same environment and classify latency into a documented coarse class (for example, same request class and overlapping median/high-percentile bucket) for denied-versus-absent/cross-tenant/hidden-field/hidden-Link variants. A consistent class difference attributable only to the canary is a failed oracle requiring investigation. This is a gross side-channel check, not constant-time proof; numerical bucket/tolerance and any latency SLO require owner approval. No timing experiment is performed by this design task.

### 7.7 Audit, result atomicity and no partial outcomes

Recommend a host-owned, access-controlled audit sink with minimum decision facts: opaque correlation ID, authenticated actor reference, tenant/scope identifier only where required, exact operation and definition version, decision class, policy revision, and timestamp. Do not log credentials, payload/input, row values, field canaries, raw SQL, physical mapping, cursor/ref, callback secret, or raw exception. If a target identifier is operationally necessary, keep it in a protected audit field, not the public response. A security event writer and an audit reader/exporter are separate privileges. Retention, immutability, encryption, and retention period remain host-owner decisions under D12-03/D12-06.

No partial outcome means: a denied query/Function returns no partial data/count/cursor/result; a denied Link returns no partial target set; a known Action refusal/stale guard rolls back business rows, request ledger and outbox intent together; a successful atomic Action commits all declared business writes and ledger/outbox intent together. Approval wait is an explicit durable `AWAITING_APPROVAL` state, not a partial success. If commit is ambiguous, return `UNKNOWN` and reconcile the original scope/key; never infer no-write or blindly rerun. This does not cover direct Python I/O or an external side effect issued by trusted handler code outside the declared ports.

### 7.8 Preflight and TOCTOU

| Phase | Checks and binding | Failure behavior |
| --- | --- | --- |
| Load/Link/bind preflight | Exact exported identity/version and pinned declarations; dependency/call graph; field/Link declarations; exact logical-to-physical mapping, tenant/scope keys and provider capability; write enlistment/session topology; host authority and audit port configuration. Secret values stay in host/provider configuration and are never copied into the artifact or error. | Reject invalid/missing/incompatible declaration, mapping, capability, policy shape or shared transaction before handler execution. Passing preflight establishes neither current authority nor runtime conformance. |
| Request entry and each read | Authenticate current host principal; check the operation-specific invoke permission; ask the host authority for current scoped grant/policy; bind principal, tenant, exact definition/member, field operations, Link chain and policy revision. Re-resolve refs under that authority. | Deny before provider work when authority is unavailable, stale, mismatched or revoked. No ambient service identity, stale cache, alternative tenant, unbounded client-side postfilter or hidden-member fallback. |
| Cursor/page continuation | Re-authorize all current operations and fields; compare policy revision, scope, definition and binding fingerprint before fetching the next page. | Refuse old cursor after authority or mapping change; no rows/count from a stale cursor. |
| Action commit boundary | Recheck current Action/write/read authority, exact bound session/mapping and optimistic object revisions in the same enlisted unit; write business rows, ledger and outbox intent atomically. | On a known denial/stale/capability change, roll back the full unit. On lost commit acknowledgement, surface `UNKNOWN` and reconcile; never retry under a new scope/key. |
| Approval/resume | Re-authenticate requester and approver independently; resolve the pinned manifest and current grant/role/scope/revocation/expiry before resuming. | Deny and keep the prior pending state unchanged; do not switch to latest artifact or a service identity. |

Preflight is a point-in-time check and can race with policy, schema, mapping, capability, provider session, artifact, or secret rotation. Bind a fingerprint/revision to the actual runtime resource; recheck it at the next operation/commit boundary and refuse on drift. If the host cannot make authority revision and provider transaction mutually observable, specify revocation as effective at the next live gate rather than claiming instantaneous cross-system revocation. A post-check race with an external IAM source cannot be solved by a database transaction alone; D12-03 must choose whether stronger coordination is required.

### 7.9 A1–A5 trace and M2–M3 handoff

| Criterion / claim trace | T03 disposition and owner | Positive and negative oracle | Next seam / lane |
| --- | --- | --- | --- |
| A1 — F08 governance; F09 audit/provenance; F03/F04/F05–F07 governed reads, Functions, Actions and effects; C02 field metadata; C06 Link visibility; C07 ref; C10 query/count/cursor; C11 exact pin | Owner-approved design requires a host identity/authority gate, trusted in-process handlers, one Function/Action decision contract with separate permissions, current checks and separate audit export. Existing profile evidence remains bounded. | Allow and deny scoped operations; prove stale/revoked/wrong-tenant/field/Link authority fails closed and no partial state. | M2/M3 implementation and independent audit/state evidence; not a runtime PASS. |
| A2 — contract boundary and phase | Shared host-owned authorization semantics are approved; exact public API/import/error version remains open. Static validation/bind, request gate, each-read reauthorization and pre-commit revalidation are distinct. | Bind subject, exact version, operation, dependency/field/Link scope and policy revision; refusal returns no sensitive detail. | M2 integrates Function/FunctionReadSession and `engine.invoke()` behind the same decision contract with separate permissions. |
| A3 — shared contract and concrete members | Per-type, per-tenant, per-field and per-operation authority; version-pinned structural membership and global mixed query are approved. | Independently allow/deny each member; hidden members do not affect output/count/order/cursor. | Implement and prove the C09 Inbox/Function gate on the selected provider. |
| A4 — fail closed, redaction and compatibility | Decision table §7.5 covers authority failure, tenant/field/Link/metadata, provider drift, audit, Action commit, approval and `UNKNOWN`; exact API/error version and retention remain open. | Check public response and independent state/audit observer; B1/B2 pins do not retarget authority. | M3 lanes per SQLite-first profile; no support or production claim. |
| A5 — runnable handoff and stop conditions | Synthetic fixtures and independent observers can design the lanes; real IAM, production data and user setup are not prerequisites. | Fail on canary leakage, provider/handler after refusal, partial Action state or replayed handler. | M2/M3; PostgreSQL comparison is optional and not required for the first profile. |

**Focused lane setup:** use deterministic synthetic principals/roles, tenants A/B, two concrete business types, allowed and denied fields, a hidden Link target, policy revisions and unique canary strings. Run the host/engine and selected provider only after the contract is implemented. An independent observer connection checks rows, ledger and outbox; an audit observer uses a separate least-privilege identity. M3 uses exact installed artifact/digest and reports SQLite baseline separately from the owner-authorized D5 PostgreSQL evaluation. Missing external IAM, secret, backend or owner decision is `blocked`/`not evaluated`, never a mock PASS.

**Non-claims:** This is a design decision and source trace only. It does not implement the shared Action gate, prove live host authority/revocation, establish a numeric freshness SLA or error version, prove provider-side field suppression, validate a backend, establish production audit retention/export, or isolate handlers. `ctx` is not a sandbox.
