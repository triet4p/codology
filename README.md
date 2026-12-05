# Codology

Codology (Ontology as Code) là framework Python để định nghĩa thực thể, quan hệ và hành vi nghiệp vụ thành một hợp đồng có kiểu, có version và được kiểm tra trước khi nối backend. Engine nhúng thực thi hợp đồng đó trên hạ tầng hiện có của host: đọc có policy, traverse Link qua cùng planner/executor khi caller chọn chuỗi tường minh hoặc discovery tuyến duy nhất, gọi Function và ghi nguyên tử đều đi qua cùng một biên được ủy quyền. Package Python là `codology`; OaC là tên khái niệm, không phải tên package.

**Dành cho ai**

- Developer và author nghiệp vụ cần định nghĩa luật một lần rồi dùng lại cho ứng dụng, automation và AI consumer.
- Host ứng dụng cần policy, tenant/scope, approval và giao dịch bền ngay tại cửa thực thi, không chép luật vào từng caller.
- Người tích hợp muốn đổi mapping vật lý hoặc backend mà không sửa contract nghiệp vụ.

**Vấn đề được giải quyết**

Luật nghiệp vụ thường bị nhân bản giữa API, UI, script và AI consumer; kiểu/khái niệm lệch giữa định nghĩa và lưu trữ; quyền và ngữ nghĩa giao dịch rải rác ở tầng gọi. Codology giữ một nguồn định nghĩa đã khai báo, kiểm tra trước khi chạy và dùng chung hợp đồng cho đọc, traverse, Function và ghi.

Sau lỗi ở biên commit, `UNKNOWN` không có nghĩa là rollback: chỉ record đáng tin mới cho execution; chỉ `NOT_COMMITTED` do provider xác nhận chưa thử COMMIT mới cho phép retry tường minh bằng đúng `request_key` gốc.

Codology đang phát triển. Profile thiết kế ban đầu là Python nhúng + SQLite, với hợp đồng provider được thiết kế để có thể hỗ trợ backend khác; PostgreSQL là lane đánh giá tùy chọn, không bắt buộc cho profile đầu. Kết quả chạy hiện có chỉ giới hạn ở profile Python/SQLite đã kiểm và các lane PostgreSQL được ghi nhận; chúng **không** phải cam kết hỗ trợ sản phẩm hay phát hành. Một số semantics mới được owner duyệt đã có lát cắt runtime có bằng chứng, gồm registry SQLite host-owned cho canonical key trong typed reads; phần còn lại vẫn là thiết kế. Xem [bằng chứng và giới hạn](docs/dev/evidence-and-limits.md) trước khi dùng làm tiêu chí.

Host có thể phát hành durable locator ngay từ governed Link query và resolver đã enrollment resolve locator đó dưới quyền hiện hành. Host kiểm record/trust/lifecycle, exact `DefinitionKey`, tenant/scope, pin và live read grant trước khi đọc đúng row; narrow exact lookup chỉ lấy projection còn được phép, rồi phát `VersionedRef` mới từ row đó. Consumer Python nhúng trong host dùng `codology.governed_read.GovernedReader` do host cấp để đọc, traverse, phát hành và resolve locator mà không nhận grant, SQL hay đối tượng store; lỗi chỉ lộ `code`/`phase` coarse từ `codology.errors`. Phát hành durable cần `operation_ref` do host workflow cấp: retry cùng operation trả lại đúng locator cũ, operation mới phát locator mới, còn commit không xác nhận trả `OUTCOME_UNKNOWN` và không phát locator cho tới khi host reconcile; key đã retire chặn cả governed read/traverse lẫn issue. `VersionedRef` và OMP session handle vẫn chỉ dùng trong process/session. Profile lab này chưa chứng minh resolve xuyên host.

Author có thể khai `Interface` structural versioned với `Field(...)` pin exact type, requiredness, nullability và unit rồi khai `implements` tường minh trên từng `ObjectType`; Load/Link kiểm exact version, export và field shape trước khi publish. Interface không mang hành vi, quyền, Link hay default, và shape trùng tên hay Python inheritance không tự tạo conformance; xem [khai báo](docs/dev/declarations.md).

Author cũng khai `Composition` có identity/version/owner và export riêng, pin một `Interface` exact cùng tập `members` tường minh, không rỗng. Load/Link từ chối member trùng, chưa resolve, sai kind/version, không export hoặc không khai `implements` đúng contract; snapshot ghi cạnh `contract`/`member` và fingerprint canonical của tập member, không đổi khi đảo thứ tự khai báo. Composition không cấp quyền đọc, mapping hay query đa type; xem [khai báo](docs/dev/declarations.md).
Author cũng khai `Function` với `dependency` trỏ tới đúng một `Composition` đã export ở identity/version cụ thể (class đã load hoặc `"identity@version"`). Load/Link ghi một cạnh `dependency` riêng trong snapshot, không biến member thành `reads`/`writes`; sai kind/version, dependency không resolve/không export hay annotation handler là `Interface`/`Composition` bị từ chối trước khi publish. Đây là pin tĩnh, chưa phải Function read runtime; xem [khai báo](docs/dev/declarations.md).

Host có thể pin một **read closure** đã Link bằng `pin_read_manifest()` trên root `Composition` hoặc `Function`; định dạng strict `codology.manifest/2` giữ exact Interface, Composition, member, Function và dependency, mỗi revision kèm digest SHA-256 của source module thật. `resolve_read_manifest()` chỉ nhận deployment bất biến khớp đúng version, closure, contract, kind và bytes; host catalog bind đúng root và không fallback sang `latest`. Định dạng `/1` của Action giữ nguyên; read closure không tự cấp grant, policy hay quyền đọc; xem [engine](docs/dev/engine.md).

Host có thể dựng một **whole-set read request** trên read closure đã verify bằng `SetReadDeployment` cố định cho từng concrete member (mapping, comparator, page bound, capability) và `admit_set_read()`. Gate đọc một live authority snapshot, kiểm mọi member/field/operation cùng mapping/comparator/bounds/capability trước khi `SetReadProvider.fetch()` được gọi; không nhận grant từ caller, không dùng `FieldQueryAuthority` và không để provider tự quyết quyền theo row. Refusal là `CodologyError` coarse tại `PREFLIGHT`. `SQLiteSetReadDriver` thực thi một request đã admit trên đúng một file/session SQLite read-only đã bind: một câu `UNION ALL` đẩy predicate, projection, thứ tự toàn cục, keyset, limit và filtered count; comparator String/UTC instant/key do host chọn quyết định thứ tự, không phải collation mặc định. Thiếu read view, cancel, vượt work bound hoặc dữ liệu sort hỏng từ chối toàn bộ result. Xem [engine](docs/dev/engine.md).

Host có thể cấp grant metadata riêng (`HostMetadataGrant`) trên đúng identity/version của một definition cùng các field/member được nêu rõ; `inspect_model()` đọc grant live trên mỗi lời gọi và chỉ trả metadata có grant đó, gồm field spec của `Interface` và contract/member của `Composition`. Read grant, Link grant hay `exported` không thay metadata grant và ngược lại; item bị che và item absent cho cùng kết quả, không lộ tên, count, cạnh hay fingerprint của tập bị che; xem [validate/inspect theo quyền](docs/dev/author-validation.md).

**Đi tiếp**

- [Tài liệu developer](docs/dev/README.md) — cài đặt, sử dụng, kiến trúc, ví dụ, kiểm thử/đối chứng, vận hành và giới hạn (toàn bộ chi tiết trước đây trong README).
- [Đối chiếu mức sẵn sàng](docs/product-readiness.md) — trạng thái từng mục tiêu, phần đã kiểm/chưa kiểm và quyết định hoãn.
- [Roadmap](docs/PLAN.md) · [Kế hoạch Sprint 10](docs/sprint-plans/sprint-10.md) · [Kế hoạch Sprint 9](docs/sprint-plans/sprint-9.md).
