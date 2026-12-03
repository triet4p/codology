# ObjectRef — Declared Target, Typed Runtime Handle and Resolution Boundary (C07)

*C07 contract and evidence boundary. The owner-approved design requires a durable host-resolvable identity for long-lived workflows across process/host restart, while `VersionedRef` stays an in-process handle and OMP host handles remain short-lived/session-bound. The exact durable representation, public API/version, transport and wire encoding remain unselected; no runtime evidence is added.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn không được gộp

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, chữ ký class hoặc source hiện có | Đã chạy đúng trên dữ liệu thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng trên backend, tenant, process hay codec khác |
| **Chưa chứng minh** | Không có bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S9/S10 | Đã được owner duyệt hoặc đã có runtime PASS |
| **Owner decision** | Long-lived workflows need exact durable identity/resolve; short-lived OMP handles stay session-bound | A portable `VersionedRef`, universal transport, public wire format or runtime support |

Ba nguyên tắc đọc bắt buộc:

1. **Target khai báo không phải handle runtime.** `ObjectRef[T]` là primitive M2, là *spec* của đích; handle mà consumer cầm là `VersionedRef` do `QueryRow.as_ref()` phát hành, và object đưa vào handler là `ResolvedObject` ([object model §4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới)). Cả ba cùng mang thông tin định danh nhưng không hoán đổi được cho nhau.
2. **Hai version trên handle khác nghĩa.** `DefinitionKey.version` là version contract M1; `instance_version` là revision của state M0. Không một trường nào là version của wire schema hay revision artifact. Xem [instance identity §2.4](instance-identity.md) và [quality policy §6](quality-compatibility-policy.md#6-phiên-bản-contract-data-và-artifact).
3. **Ref không cấp quyền.** Seal của ref là bằng chứng provenance nội tiến trình, không phải chữ ký hay grant. Mọi resolve/invoke vẫn kiểm principal, grant, definition, tenant/scope và revision hiện hành ([trust model §1](trust-model.md#1-cách-đọc-và-bốn-nguyên-tắc), [trust model §4.2](trust-model.md#42-query-và-metadata)).

### 1.2 Phạm vi C07 và phần giao task khác

**In scope:** declared target; exact logical identity/version and host-provisioned key; state revision as a separate freshness guard; durable host resolution for long-lived workflows; distinct short-lived session handles; `query → row → ref → resolve/invoke`; live re-authorization and non-revealing failures. The exact wire/transport is not selected.

| Concern | Chủ sở hữu | Ràng buộc từ C07 |
| --- | --- | --- |
| Canonical key, uniqueness, ai cấp key | C04, [instance identity](instance-identity.md) | Ref mang key do host/upstream cấp, không tự sinh key trong ref |
| Definition identity/version và export | C03, [definition identity](definition-identity.md) | `DefinitionKey` lấy từ row; target đã khai báo phải resolve và export được tại Link |
| Hình dạng Object đã resolve, state mode | C01, [object model](object-model.md) | `ResolvedObject` là kết quả resolve, không phải ref; ghi lại ref cùng revision |
| Property-level policy, redaction chung | C02/T3-D6, [trust model](trust-model.md) | C07 chỉ yêu cầu không tạo existence oracle cho ref; schema lỗi đầy đủ do owner chốt |
| Traversal Link `navigable` | C05/C06, T14/T15 | Không dùng traversal để thay resolve đã kiểm grant; SQLite từ chối vẫn là hồi quy an toàn |
| Codec/Value, mapping vật lý, migration | C08/C12/C11 | Wire ref (nếu có) là codec riêng; không suy ra từ schema bảng hay manifest |
| Public SDK/HTTP/MCP | F02/F13, T1 | Chỉ là trigger cho wire ref; không tự mở transport hay công bố API |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`; không thêm codec, serializer, ký số hay endpoint. Mọi fixture ở §4 là đặc tả, chưa chạy trong Sprint 7.
 - No public wire ref or transport-independent token is selected or implemented. A long-lived workflow must instead be able to resolve a durable exact logical identity through its trusted host; this does not make `VersionedRef` portable or grant authority.
- Không tự duyệt `T12-D*`, không đổi status plan, không đánh PASS cho C07, F01/F03/F08 hay runtime/production/release.

## 2. Hiện trạng: target khai báo và handle runtime

<a id="current-runtime"></a>

### 2.1 `ObjectRef[T]` là target đã khai báo, không phải handle có key

[`ObjectRef`](../../../src/codology/declarations/primitives.py#L255-L268) là class có `target: object`, chấp nhận `ObjectRef[Target]`. Cùng bộ lọc [`_validate_target`](../../../src/codology/declarations/primitives.py#L206-L216) với `Link` chỉ nhận lớp con `ObjectType` hoặc chuỗi forward-reference khác rỗng; mọi giá trị khác bị `DeclarationError`. Ở pha Link, target phải phân giải được, khớp annotation handler và nằm trong `exports` của module sở hữu; [test_linking.py:260–319](../../../tests/test_linking.py#L260-L319) kiểm target sai, tham số trần `PurchaseOrder` và forward name không resolve (`ObjectRefMismatch`/`UnresolvedReference`). [Author §2.3](developer-contract.md#23-objectref-và-function) gọi `ObjectRef[T]` là tham chiếu có kiểu và từ chối tham số `str` trần vì mất khả năng kiểm tra.

Hệ quả quan trọng: chữ `T` trong `ObjectRef[T]`/`VersionedRef[T]` là gợi ý kiểu tĩnh của Python, **bị xóa khi chạy**. Runtime không dùng `isinstance(handle, T)` để quyết định type; nó so `DefinitionKey` của handle với target mà Link đã resolve (`ref_target(hint)`), rồi so lại với read set của action ([engine.py:627–638](../../../src/codology/engine.py#L627-L638), [engine.py:330–339](../../../src/codology/engine.py#L330-L339)). "Typed" ở đây nghĩa là target đã khai báo + kiểm `DefinitionKey` tại invoke, không phải instance của class Python `T`.

### 2.2 `VersionedRef`: handle runtime do row phát hành

| Bề mặt | Dữ liệu mang | Hành vi hiện trạng | Không phải |
| --- | --- | --- | --- |
| [`VersionedRef`](../../../src/codology/query.py#L228-L263) | `definition: DefinitionKey`, `key`, `instance_version`, `Issuance` provenance and `_signature` | Frozen/slots; `issue()` binds definition/key/revision and tenant/scope provenance with an HMAC under a process-random key. A non-`Issuance` seal is rejected; a mismatched signature is not accepted by `is_issued_ref`. | A portable credential, authorization grant, or proof that the row still exists |
| [`QueryRow.as_ref`](../../../src/codology/query.py#L265-L299) | Exact definition/key/revision plus values and issuance provenance | The supported engine path copies the authorized row's tuple and provenance into a ref. Python-callable issuance helpers are inside the trusted host process, not a boundary for untrusted code. | Raw row API for a handler or authorization by itself |
| [`is_issued_ref`](../../../src/codology/query.py#L505-L515) | Exact `VersionedRef` type, non-empty `Issuance` tenant/scopes, and constant-time HMAC comparison | Detects tampered ref fields within the issuing process; engine still performs live authorization and scoped resolution. | A cross-process signature, authenticity of arbitrary sender bytes, or protection from malicious same-process code |
| [`ResolvedObject`](../../../src/codology/engine.py#L146-L168) | `definition`, `key`, `version`, `values` + seal engine | Engine phát hành sau resolve có grant; `ref` property tái phát `VersionedRef` cùng revision | Instance của class declaration; handle mang authority |
| [`_arguments`](../../../src/codology/engine.py#L610-L645) / [`ctx.resolve`](../../../src/codology/engine.py#L330-L339) | Tham số `ObjectRef[T]` và ref đưa vào | Tên tham số phải khớp, ref phải issued, `definition` phải đúng target, rồi resolve có grant | Tin key/version do caller tự khai |
| [`_resolve_scoped`](../../../src/codology/engine.py#L690-L707) | Ref + principal + grants hiện có | Kiểm grant, `authorize_read`, tenant/scope/key ở provider; row thiếu → `InvokeDenied`; revision lệch → stale | Tra cứu theo key trần hay bản sao Object cũ |
| [`SQLiteProvider.resolve`](../../../src/codology/adapter.py#L787-L827) | Ref + `ReadGrant` | Từ chối ref không issued/sai definition; lọc `tenant = ?`, `scope IN (...)`, `key = ?`; `.fetchone()` | Kiểm giá trị `instance_version` trong SQL; unique do schema |
| [`ledger.canonicalize/_restore`](../../../src/codology/ledger.py#L107-L180) | Intent replay nội bộ | Ghi ref dạng tag `[definition, key, instance_version]` và dựng lại bằng `VersionedRef.issue` sau kiểm cấu trúc | Public wire codec: không có schema version, integrity hay hợp đồng consumer |

Kết luận **Static/Local**: ref hôm nay là một handle in-process, có kiểu theo declaration và `DefinitionKey`, mang canonical key và hai version, nhưng không có định danh process-to-process và không tự cấp quyền. `ResolvedObject` khác `QueryRow` ở chỗ đã qua cửa grant và có values cho handler ([object model §4.2–4.4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới)).

### 2.3 Hai version cùng nằm trên handle

| Trường | Nơi sống | Nghĩa | Đổi khi nào | Không được hiểu là |
| --- | --- | --- | --- | --- |
| `definition.version` trong `DefinitionKey` | Declaration, binding, grant, ref | Version contract của definition M1 ([C03](definition-identity.md)) | Thay đổi semantics đã publish; PATCH/MINOR/MAJOR theo [evolution §2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) | Revision của một row; version của codec |
| `instance_version` (`version` trên `ResolvedObject`) | Cột version → row → ref → resolved | Revision của state M0 | Mỗi guarded write thành công `+1`; lệch thì `StalePlan` ([engine.py:705–707](../../../src/codology/engine.py#L705-L707), [adapter.py:289–341](../../../src/codology/adapter.py#L289-L341)) | Definition version hay version artifact |
| Artifact digest / module version | Manifest, `Module.version` | Byte mã đã pin / nhóm definition | Deploy hoặc thay module | Không nằm trong ref |

Ref cũ sau write trở stale đúng theo revision đã phát hành; engine **không** tự refresh và `resume` có cờ nội bộ `allow_version_change` không phải quyền công khai bỏ qua stale ([instance identity §2.4](instance-identity.md)).

### 2.4 In-process hay wire: trạng thái đề xuất

[Profile §1.3](product-scope-profile.md#13-profile-môi-trường-đề-xuất-p0) và [quality policy §4](quality-compatibility-policy.md#4-support-matrix-đề-xuất) đặt transport hiện tại là gọi hàm Python trong một process; [profile §6](product-scope-profile.md) xếp public wire ref vào nhóm R, trigger là consumer ngoài tiến trình (SDK/HTTP). Vì vậy:

- **Đề xuất P0 (chưa duyệt):** giữ ref **in-process**. `_ISSUE_TOKEN` là object identity trong process, không serialize được thành giá trị có nghĩa ở process khác; seal không bao giờ là trường dữ liệu công khai. Handle được phát lại từ query tại mỗi process, không chuyển seal đi.
- **Wire là lựa chọn owner, không mặc định:** nếu chọn công bố, phải có codec riêng với (1) schema version của wire, (2) target identity + definition version, (3) canonical key, (4) instance revision, (5) chính sách integrity/tamper do owner chốt, và (6) live re-authorization ở process nhận. Ref nhận được không được dùng trực tiếp làm `VersionedRef` issued; process nhận phải tạo lại handle trong cửa query/invoke đã authorize. Không suy từ codec ledger nội bộ sang hợp đồng public.
- **Không có wire trong snapshot hiện tại:** không có encode/decode public cho ref, không có URL/JSON schema, không có SDK/HTTP/MCP; vì thế mọi ca round-trip ở §4.6 là tiêu chí S9/S10 **nếu** owner chọn, không phải kết quả đã chạy.

### 2.5 Live auth và lỗi không lộ tồn tại

| Cửa | Hành vi hiện trạng | Bằng chứng | Hệ quả với ref |
| --- | --- | --- | --- |
| Query | `_authorize` kiểm principal ↔ grant (identity, tenant, definition, permission) trước fetch; ref chỉ ra từ row trong page đã authorize | [query.py:259–305](../../../src/codology/query.py#L259-L305), [query.py:319–334](../../../src/codology/query.py#L319-L334) | Phát hành ref không đồng nghĩa cấp quyền vĩnh viễn |
| Invoke | Action permission được kiểm trước khi dựng ctx; tham số `ObjectRef[T]` phải khớp target đã Link; grant và read set được kiểm lại | [developer §2.4](developer-contract.md#24-action-trường-nào-thuộc-nấc-nào), [engine.py:627–638](../../../src/codology/engine.py#L627-L638) | Ref của type khác hoặc ngoài `reads` bị chặn trước handler |
| Resolve | `authorize_read` với principal/grant hiện có; provider lọc tenant/scope/key; row thiếu và ngoài scope cùng trả `None` → `InvokeDenied` | [engine.py:690–707](../../../src/codology/engine.py#L690-L707), [adapter.py:787–827](../../../src/codology/adapter.py#L787-L827) | Không có đường dùng key trần để thăm dò tenant khác |
| Freshness | Host dựng `Principal`/`ReadGrant` cho mỗi request; engine không tự refresh IAM. Revocation có hiệu lực khi host ngừng phát hành grant | [trust model §4.1–4.3](trust-model.md#41-ai-enforce-cái-gì) | "Quyền đã mất" là ca invoke với principal/grant mới, không phải sửa ref cũ |
| Envelope | `InvokeDenied` → `DENIED` với `detail = str(exc)`; lỗi khác → detail chung `_DENIED_DETAIL`; stale → `StalePlan` + detail chung; commit mơ hồ → `UNKNOWN` + detail chung | [engine.py:582–601](../../../src/codology/engine.py#L582-L601), [constants](../../../src/codology/engine.py#L108-L110) | Có mã ổn định tương đối, **chưa** có schema error versioned hay cam kết redaction ([trust model §4.2](trust-model.md#42-query-và-metadata), [quality §5](quality-compatibility-policy.md#5-public-api-deprecated-api-và-ranh-giới-tương-thích)) |

Đánh giá trung thực về **không lộ tồn tại**: hiện tại `resolve` không trả row hay count cho key ngoài grant, và các message như "outside the current tenant or scope" không xác nhận key có tồn tại ở tenant khác. Tuy nhiên caller vẫn thấy các `detail` khác nhau cho "không có grant", "ngoài read set", "ref không issued" và "row thiếu"; đó là kênh cần được thu hẹp bằng hợp đồng error/redaction chưa duyệt (`T12-D3`, nối `T3-D6`/`T4-D5`). Không được viết lại thành "đã redaction đầy đủ".

## 3. Đề xuất semantics cho ref

<a id="proposed-semantics"></a>

| ID | Quy tắc đề xuất | Trạng thái / enforce |
| --- | --- | --- |
| C07-R1 | Target của `ObjectRef[T]` phải là `ObjectType` hoặc forward name phân giải được và export được tại Link; annotation handler phải khớp | Static/Local; Link enforce |
| C07-R2 | Runtime chỉ chấp nhận `VersionedRef` do query issued hiện tại; key/version do caller tự dựng không có authority | Static/Local; query seal + engine `_arguments`/`ctx.resolve` |
| C07-R3 | Kiểu runtime là `DefinitionKey`, không phải generic `T`; phải bằng target đã Link và nằm trong read set | Static/Local; engine enforce |
| C07-R4 | Ref mang `(definition identity, definition version, canonical key, instance revision)`; hai version giữ nghĩa riêng | Static/Local; adapter + engine |
| C07-R5 | Mọi resolve/invoke kiểm lại grant, principal, tenant/scope và revision hiện hành; ref cũ không tự gia hạn | Local hiện tại; S8/S9 lặp trên backend đối chứng |
| C07-R6 | Ref không chứa authority, không chứa tên cột/bảng, không chứa secret hay payload nghiệp vụ | Đề xuất giữ; C04/C12 ràng buộc |
| C07-R7 | Mọi lỗi do ref (sai type/scope/tenant, tự dựng, row thiếu, hết quyền) trả cùng một mã `DENIED` và detail chung; không trả row/count/cursor/target tồn tại | Đề xuất cần `T12-D3`; trừ stale (đã có `StalePlan` riêng cho caller được authorize) |
| C07-R8 | P0 giữ ref in-process; public wire chỉ khi owner chọn, kèm schema version, integrity và live re-validation ở process nhận | Đề xuất + `T12-D1/D2/D4` |
| C07-R9 | Sai/thiếu/tamper wire field hoặc sai wire schema version bị từ chối trước khi engine resolve; không fallback sang ref nội bộ | Đề xuất có điều kiện, `T12-D2`; chưa có codec |
| C07-R10 | Ref replay trong ledger là intent nội bộ, không phải API công khai; restore không thay live authorization | Static; không mở rộng thành wire |

## 4. Fixture C07 — cùng đường `query → row → ref → resolve/invoke`

<a id="fixtures"></a>

Mọi ca dùng chung declaration/handler của ví dụ Procurement/Finance và wiring SQLite, rồi lặp trên backend đối chứng theo [adapter contrast §5](adapter-contrast.md). Không serialize ref giữa hai deployment: mỗi deployment phát lại ref từ query của chính nó. Nhãn **Local** là bằng chứng đã có; **Chưa chứng minh** là tiêu chí S8/S9; **Đề xuất** là hợp đồng chờ owner.

### 4.1 F-C07-RESOLVE — ca thành công một đường

| Bước | Kết quả quan sát được | Bằng chứng hiện trạng | Hợp đồng S8/S9 |
| --- | --- | --- | --- |
| `query` với grant đúng cho `PurchaseOrder` | Page có row `PO-1`, definition identity/version, revision `1`; count không gồm tenant/scope khác | **Local**: authorize trước fetch, pushdown ([query.py](../../../src/codology/query.py#L259-L305)) | Lặp trên backend đối chứng; expected set/order do fixture định |
| `row.as_ref()` | `VersionedRef` mang đúng bộ ba; handle không có `values`, tự dựng bị `ValueError` | **Local**: [query.py:158–216](../../../src/codology/query.py#L158-L216) | Không chuyển seal qua process |
| `invoke(parameters={"order": ref, ...})` | Tham số khớp `ObjectRef[PurchaseOrder]`; `ctx.resolve` trả `ResolvedObject` cùng definition/key/revision | **Local**: [test_invoke.py:348–364](../../../tests/test_invoke.py#L348-L364) | Traversal Link không thay đường này |
| Handler ghi qua `register_mutation` rồi commit | `COMMITTED`, một transaction id cho mọi write, version thành `2`, ledger/outbox cùng unit | **Local**: [test_invoke.py:348–364](../../../tests/test_invoke.py#L348-L364) | Một commit vật lý, replay cùng request key không chạy lại handler |
| Resolve lại ref cũ | `StalePlan`, không ghi đè; ref mới từ query mới có revision `2` | **Local**: [test_invoke.py:431–446](../../../tests/test_invoke.py#L431-L446) | Không tự refresh revision |

### 4.2 F-C07-TYPE — ref sai target

| Dựng | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| Truyền ref `Budget` vào tham số `ObjectRef[PurchaseOrder]` | `DENIED`, không execution, không write, state không đổi | **Local**: [test_invoke.py:417–428](../../../tests/test_invoke.py#L417-L428) + [engine.py:634–635](../../../src/codology/engine.py#L634-L635) |
| Handler annotation `Budget` nhưng declarations khai `ObjectRef[PurchaseOrder]` | Link bị chặn (`ObjectRefMismatch`) trước runtime | **Local**: [test_linking.py:260–280](../../../tests/test_linking.py#L260-L280) |
| Tham số là `str`/dict trần chứa key | `DENIED` vì ref không issued; key trần không được resolve | **Local**: [engine.py:627–632](../../../src/codology/engine.py#L627-L632) |
| Forward name không phân giải hoặc target không export | Link fail closed; không có ref để gọi | **Static/Local**: [test_linking.py:305–319](../../../tests/test_linking.py#L305-L319), [developer §2.2](developer-contract.md#22-objecttype-value-link) |

### 4.3 F-C07-SCOPE — ref đúng type nhưng scope hiện tại khác

**Dựng:** query ở scope `team1` để lấy ref; invoke cùng ref với grant/scopes `team2`, principal và definition giữ nguyên.

| Kết quả mong đợi | Trạng thái |
| --- | --- |
| `DENIED`, handler không chạy, không execution/write/ledger/outbox | **Local**: [test_invoke.py:400–414](../../../tests/test_invoke.py#L400-L414) |
| Không trả row, count, cursor hay field của page `team1` qua error detail | **Local** cho lọc scope; detail chung là đề xuất `T12-D3` |
| Ref không tự đổi scope; phải query lại dưới grant mới | Đề xuất, S9 |

### 4.4 F-C07-TENANT — cùng key ở hai tenant

**Dựng:** seed cùng canonical key `PO-1` ở tenant A và B, cùng type/scope; ref A đưa vào invoke dưới grant tenant B. DDL mẫu hiện dùng `id TEXT PRIMARY KEY` nên **chưa đại diện được ca cùng key hai tenant**; đây là đặc tả S8, không phải ca đã chạy ([instance identity F-C04-TENANT](instance-identity.md)).

| Kết quả mong đợi | Trạng thái |
| --- | --- |
| Ref A dưới grant B → `DENIED`; tenant B không thấy row A qua resolve, page, count hay cursor | **Static/Local** cho lọc tenant; ca cụ thể **Chưa chứng minh** S8 |
| Error detail không xác nhận `PO-1` tồn tại ở tenant khác | Đề xuất `T12-D3`; nếu owner không chọn uniqueness theo tenant thì ghi lý do thay ca, không âm thầm bỏ |
| Mutation từ ref A chỉ sửa row A; state tenant B giữ nguyên | Hợp đồng S8 |

### 4.5 F-C07-STALE, FORGED và MẤT QUYỀN

| Ca | Dựng và kết quả quan sát được | Trạng thái |
| --- | --- | --- |
| F-C07-STALE | Sau khi lấy ref, tăng `version` của row bằng kết nối độc lập; invoke trả `StalePlan`, `execution is None`, `writes == ()`, state giữ nguyên | **Local**: [test_invoke.py:431–446](../../../tests/test_invoke.py#L431-L446) |
| F-C07-FORGED | Gọi constructor `VersionedRef(...)` trực tiếp, tự chép seal từ object khác, hoặc dùng dict `{"definition": ..., "key": "PO-1", "instance_version": 1}` → `ValueError` lúc dựng hoặc `DENIED` tại `_arguments`/`ctx.resolve`; không resolve theo key đoán được | **Static/Local**: [query.py:158–184](../../../src/codology/query.py#L158-L184), [query.py:337–341](../../../src/codology/query.py#L337-L341), [test trust](trust-model.md#44-handler-adapter-và-ctx-không-phải-sandbox) |
| F-C07-AUTH-LOST | Lấy ref với principal có permission, rồi invoke với principal đã mất permission → `DENIED` trước handler, state không đổi | **Local**: [test_invoke.py:383–398](../../../tests/test_invoke.py#L383-L398) |
| F-C07-NO-GRANT | Ref đúng target nhưng invoke không có grant cho definition đó → `DENIED`, không row | **Local**: [engine.py:698–701](../../../src/codology/engine.py#L698-L701) |
| F-C07-MISSING | Ref issued cho key đã xoá/chưa seed → cùng `DENIED` như ref ngoài scope; không page/count xác nhận tồn tại | **Local** cho `row is None`; anti-oracle là đề xuất `T12-D3` |

The ref's HMAC uses a process-random key and binds its definition/key/revision to `Issuance` tenant/scope provenance; it detects field tampering within that process, but is not a portable or independently verifiable credential. `VersionedRef.issue` and `issue_provenance` are callable by Python host code, so this is not a sandbox or a defense against malicious code in the trusted process. Every resolve still needs the live grant, read set, tenant/scope and current revision; the external host boundary must never feed child-supplied raw bytes to these helpers. See [trust model §4.4](trust-model.md#44-handler-adapter-và-ctx-không-phải-sandbox).

### 4.6 F-C07-ERROR — lỗi không lộ tồn tại

| Kết quả cần so sánh | Hợp đồng đề xuất | Hiện trạng |
| --- | --- | --- |
| Key thiếu, key ở tenant khác, scope khác, hết quyền, ref tự dựng | Cùng mã `DENIED` + cùng detail chung; không có row/count/cursor/metadata hay thông báo "tồn tại/không tồn tại" | **Local**: cùng mã `DENIED`; detail vẫn khác nhau theo message `InvokeDenied` ([engine.py:582–591](../../../src/codology/engine.py#L582-L591)) → `T12-D3` |
| Ref stale sau thay đổi state của resource caller được authorize | `StalePlan` + detail chung; chỉ caller có grant mới được phép biết state đã đổi | **Local**: [engine.py:592–596](../../../src/codology/engine.py#L592-L596) |
| Commit không rõ kết quả | `UNKNOWN` + detail chung; không tự coi là rollback hay gợi ý ref cũ still valid | **Local**: [engine.py:597–601](../../../src/codology/engine.py#L597-L601) |
| Wire ref bị từ chối (nếu có) | Cùng envelope từ chối chung; không nêu field nào đúng/tenant nào có row | Đề xuất có điều kiện, `T12-D2/D3` |

Không thay ca này bằng "trả page rỗng cho người không có grant", "thử resolve bằng key trần" hay thông điệp xác nhận tồn tại ở tenant khác.

### 4.7 F-C07-WIRE — chỉ khi owner chọn public wire

<a id="wire-cases"></a>

**Đề xuất có điều kiện, chưa có codec và chưa chạy.** Giả định envelope do owner chọn có: `wire_version` (schema của chính ref), `definition.identity`, `definition.version`, `key`, `instance_version` và trường integrity theo `T12-D4`; không chứa `_seal`, secret hay payload nghiệp vụ.

| Ca | Kết quả mong đợi | Trạng thái |
| --- | --- | --- |
| F-C07-WIRE-ROUNDTRIP | encode → decode → validate → tạo lại handle issued trong process nhận; cùng target/definition version/key/revision; invoke thành công dưới grant **mới** của process nhận. Byte encode tái lập được cho cùng input | **Chưa chứng minh / đề xuất**; trigger SDK/HTTP ([profile §6](product-scope-profile.md)) |
| F-C07-WIRE-REJECT-BAD | JSON/codec sai, field thiếu/thừa, key rỗng, revision không phải `int` hoặc âm, target không phải identity hợp lệ → reject trước engine; không row, không invoke | **Đề xuất**, `T12-D2` |
| F-C07-WIRE-REJECT-VERSION | `wire_version` thiếu, cũ không được duyệt hoặc mới hơn codec hiện tại → reject; không fallback, không tự convert definition version hay instance revision | **Đề xuất**, `T12-D2/D5` |
| F-C07-WIRE-TAMPER | Đổi key, revision, identity hoặc definition version sau encode → reject theo chính sách integrity do owner chọn; nếu chính sách cho qua bước codec thì live re-authorization vẫn phải chặn quyền và stale | **Đề xuất**, `T12-D4` |
| F-C07-WIRE-NO-AUTH | Wire ref hợp lệ nhưng process nhận không có grant/read set → `DENIED`; round-trip không phải authority | **Đề xuất**, S9/S10 |

Không dùng codec ledger nội bộ ([ledger.py:107–180](../../../src/codology/ledger.py#L107-L180)) làm bằng chứng cho các ca trên: nó có tag riêng, không có `wire_version`, không có integrity và không phải hợp đồng consumer.

## 5. Quyết định owner cần chốt

<a id="owner-decisions"></a>

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T12-D1 | In-process hay public wire | P0 in-process; wire khi có consumer SDK/HTTP thật | Wire mở §4.7, cần codec + integration test | In-process ref tự mang qua process |
| T12-D2 | Schema `wire_version`, field bắt buộc/tùy chọn và quy tắc tương thích | Không đặt version trong Sprint 7; owner chốt trước S10 | Round-trip/reject biến dạng cùng bản schema; compat fixture cũ | Revision instance hay definition version đóng vai schema version |
| T12-D3 | Error code và mức redaction cho ref failures | P0 có mã `DENIED`/`StalePlan`; detail chung là đề xuất, nối T3-D6/T4-D5 | Đổi envelope, test anti-oracle, consumer cũ đọc mã | Các message hiện tại đã là cam kết redaction |
| T12-D4 | Integrity cho wire ref: host MAC, signature hay chỉ live re-auth | Chưa chọn; không tự thêm crypto hay dependency | Tamper case §4.7 được định nghĩa cụ thể | Seal nội bộ là chữ ký |
| T12-D5 | Ref sống qua migration definition version hay không | Theo C03/C11/T19: ref cũ không tự đổi version; trigger migration rõ ràng | Compat fixture old consumer + old data/ref | Definition version và instance revision gộp được |

Các quyết định T1-D*, T3-D1/D6, T4-D5, T10-D*, T11-D1–D9 vẫn do task tương ứng sở hữu; C07 không thay thế chúng.

## 6. Tự đối chiếu, non-claims và liên kết

<a id="traceability"></a>

| Tiêu chí C07 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Declared target | §2.1, F-C07-TYPE: `ObjectRef[T]`, `_validate_target`, Link export/annotation | Static/Local; S9 lặp |
| Typed runtime handle mang key và hai version khác nghĩa | §2.2–2.3: `VersionedRef`/`ResolvedObject`, key, `DefinitionKey.version`, `instance_version` | Static/Local; không tin generic `T` |
| In-process/wire choice | §2.4, `T12-D1/D2/D4`, F-C07-WIRE | In-process đề xuất P0; wire chờ owner |
| Live auth, không cấp quyền từ ref | §2.5, F-C07-AUTH-LOST/NO-GRANT, C07-R5 | Local; S8 tích hợp authority thật |
| `row → ref → resolve/invoke` thành công | F-C07-RESOLVE | Local; S9 trên backend đối chứng |
| Sai type/scope/tenant, stale, tự dựng, mất quyền | F-C07-TYPE/SCOPE/TENANT/STALE/FORGED/AUTH-LOST, C07-R2/R3/R8 | Local + đặc tả S8; không giả đã chạy hết |
| Lỗi không lộ tồn tại | §2.5, F-C07-ERROR, `T12-D3` | Mã có sẵn; redaction là đề xuất chưa duyệt |
| Round-trip/reject nếu công bố wire | F-C07-WIRE (§4.7) | Đề xuất có điều kiện; không codec public hiện nay |
<a id="s12-t09"></a>

## 6. S12-T09 — Durable identity and session-bound references

*This section records the owner-approved lifetime distinction for S12-T09, not a public API decision or runtime evidence. It preserves the embedded host boundary and does not make `VersionedRef` portable.*

The trusted host authenticates the user and owns authority, storage and resolution. Long-lived workflows require a durable identity that the host can resolve after process or host restart. Keep that identity exact and host-resolvable; never resolve by class/table name, identity alone, moving default or `latest`, and never treat it as authority. For a selected external OMP interaction, keep the existing host-issued opaque handle in memory and bound to the current authenticated session; every resolve or Action call rechecks current authority. Loss/restart invalidates the session handle, but does not remove the separate durable-identity requirement.

This is a host-owned resolution requirement, not a general Codology wire API, remote engine or transport-independent reference format. It does not require every consumer to run in-process or require Codology to operate a central service. The exact durable representation, endpoint/tool syntax, audience/integrity/version envelope, Value wire set and cross-host migration contract remain open.

### 6.1 Evidence comparison (A1)

| Boundary | What exists in the inspected snapshot | Lifetime, audience, and trust | Recommended use / evidence limit |
| --- | --- | --- | --- |
| Issued `VersionedRef` | `QueryRow.as_ref()` issues a frozen in-process ref holding exact `DefinitionKey`, canonical key, and state revision; its HMAC is bound to process-local `Issuance` tenant/scope provenance. `ObjectRef[T]` supplies a declared target, not a serialized handle. | No portable wire form. It is not a grant. Resolve/invoke still checks the linked target, read set, current grants, tenant/scope, and revision. A write can make the ref stale. Python issuance helpers run only inside the trusted host process; `ctx` is not a sandbox. | Keep as the engine-facing value inside the embedded host. Do not pass its object, signature, seal, or a reconstructed dictionary across the process boundary. Source: [`VersionedRef`](../../../src/codology/query.py#L228-L263), [`QueryRow.as_ref`](../../../src/codology/query.py#L265-L299), [`is_issued_ref`](../../../src/codology/query.py#L505-L515). |
| `HostLinkReadToolset` handle | The host mints a random `hlref_…` token and keeps a process-local record with the row, `HostSession` object, child, channel, subject, tenant, definition identity, and issue time. The row retains its exact definition version, key, and revision. Resolve takes a fresh authority snapshot, resolves the stored ref, compares definition/key/revision, and reapplies the field policy. | Bound to one in-memory ticket, child, channel, subject, and tenant; default handle TTL is 600 seconds and the bounded store can evict old handles. Closing the toolset clears handles. It is a map lookup, not a MAC or signature; a restart loses it. `HostSession` itself is an empty, non-serializable in-memory ticket; its registry uses 15-minute idle and 8-hour absolute timeouts. | This is the closest existing pattern for the proposed consumer handle, but it is currently a read/resolve tool, not an Action invocation contract or public wire format. Its current JSON reply exposes `definition`, `key`, and `revision` and is a bare JSON string without a business envelope version; `_reply` refuses values not JSON-serializable, so it is not a typed Value codec. The proposed consumer contract must not accept those fields as a way to mint authority. Source: [`host_link_read.py`](../../../src/codology/host_link_read.py#L187-L215), [handle issue/resolve](../../../src/codology/host_link_read.py#L507-L605), [JSON reply](../../../src/codology/host_link_read.py#L695-L700), [`HostSession`](../../../src/codology/host_session.py#L58-L77). |
| OMP host integration | `host_launcher` starts an operator-pinned OMP child on pipes, verifies its observed tools, and does not pass a DSN. `HostRpcChannel` negotiates OMP protocol v2, registers an allowlist, checks call correlation, and asks the session registry for fresh grants before each callback. | The channel and child are session-local; a repeated callback ID is refused and a call is answered at most once within that channel. The child still runs under the same OS account as its parent: this is not an OS sandbox or a security boundary against same-account code. | Use this as the realistic M4 integration seam. Keep OMP transport version distinct from a host-tool business-envelope version; neither version is a definition version, instance revision, artifact digest, or Value codec revision. The source does not establish a public business-tool schema or durable operation replay. Source: [`host_launcher.py`](../../../src/codology/host_launcher.py#L1-L20), [`HostRpcChannel`](../../../src/codology/host_rpc.py#L1-L20), [v2 negotiation and re-authorization](../../../src/codology/host_rpc.py#L355-L427). |

### 6.2 Recommended D12-05 choice and exact binding

**Owner-approved durable identity and distinct session handle:** Persist an exact logical target identity sufficient for the trusted host to resolve the same instance across restarts: definition identity/version, tenant/host identity as required by that host's namespace, and the never-reused canonical key. State revision is separate; operations that depend on a particular state revision must pin/check it and refuse as stale rather than silently refresh or retarget. Current authority and the exact artifact/dependency pin are rechecked for every operation.
The durable identity is not an issued `VersionedRef`, grant, credential, or universal token; its encoding and API/version are unselected. The OMP handle below remains short-lived in-memory session state and expires on session/process restart. It must not be used as the durable workflow identity.

The host-held handle record MUST pin these distinct values:

| Value | Binding rule |
| --- | --- |
| Target type and definition | Exact `DefinitionKey(identity, definition_version)` registered by the host. Compare it to the exact `ObjectRef[T]` target linked into the Action or Function. Never resolve by class name, table name, identity alone, or `latest`. |
| Tenant and audience | Tenant comes from the verified host session, never a child argument. Bind the token to the same `HostSession` object, child, channel, authenticated subject, and tenant. Scope is checked from the fresh grant; it is not an extra identity namespace. |
| Instance | Exact host-issued canonical `key` and `instance_version` from the authorized query row. The current handle record can retain the row/ref; any explicit record must preserve the same tuple. Same key under a different type or tenant is not the same target. |
| Expiry and process | Issue time and bounded TTL, plus live membership in the current process's handle table. Expire on TTL, eviction, close/logout, session expiry/revocation, child/channel replacement, or process restart, whichever occurs first. |
| Action pin | The Action/dependency manifest and artifact digest are separate from the object ref. The host selects and validates the exact Action pin; a handle does not pin or authorize executable code. |
| Authority | No grant, principal, permission, secret, or provider connection is carried in the handle. The host reconstructs a `VersionedRef` only from its own authorized row record and performs live checks before use. |

The application may return the selected projection and the opaque handle to the child. It should not expose tenant, hidden fields, or an unrestricted raw key/revision merely to make the handle work. If a display or audit view needs target metadata, it is output data, not a token-construction API. Do not parse token claims or accept caller-supplied bytes describing a ref.

The random lookup token provides integrity by virtue of host-held state and the active audience binding; it is not a cryptographic assertion or stateless signature. `VersionedRef` does contain an HMAC-SHA256 signature under a process-random key, bound to the definition/key/revision and `Issuance` tenant/scope provenance. That signature is process-local, not a portable credential or a grant; Python issuance helpers remain callable by trusted host code. If an implementation later selects stateless or cross-restart tokens, the owner must select an actual authenticated format, key rotation/retention, expiry, audience, revocation, and replay behavior; until then, refuse rather than inventing that format.

### 6.3 Read → transfer → resolve/invoke

1. **Authenticate and bind.** The trusted host verifies login and active tenant membership, opens a `HostSession`, launches the pinned OMP child, and binds one host-tool channel. Do not give the child a principal selector, tenant authority, grant, DSN, secret, or direct provider port.
2. **Read through the host.** An allowlisted query tool resolves a host-registered target and route, reads a fresh authority/policy snapshot, and runs the governed query. The caller can select only declared targets/routes and bounded query inputs. The host applies tenant, edge, field, and row policy before returning a projection.
3. **Issue and transfer.** For each returned row, the host creates the opaque handle and stores its exact target definition/version, tenant, key, revision, session/audience, and expiry. The OMP child receives a versioned result envelope containing the authorized projection and the handle string. It may return that handle only as an argument to the corresponding host tool; it cannot turn visible key/version fields into an issued ref.
4. **Resolve or invoke.** The host callback validates the envelope and tool schema, authorizes the same live session again, looks up the handle in that session's store, and checks the exact registered `DefinitionKey`, tenant/audience, and stored key/revision. A read resolve calls the provider with the stored issued ref and rechecks row/revision plus field policy. An Action tool validates its exact Action version and parameters, converts an ObjectRef argument only from the stored host record, then calls the existing governed `engine.invoke()` path; the engine rechecks Action permission and the declared read set before handler work. No consumer-side SQL or direct engine/provider bypass.
5. **Return a safe outcome.** Return only a versioned business result/error envelope through the OMP tool reply. Refusal does not return a partial page, row, target-existence hint, write, ledger transition, or outbox intent. `AWAITING_APPROVAL` and `UNKNOWN` remain Action outcomes, not transport errors to “fix” by issuing a new action key.

The current `HostLinkReadToolset` proves a source-level read/resolve seam only. It does not implement or prove the proposed Action tool, the versioned business envelope, typed wire Values, or an external consumer integration.

### 6.4 Envelope, errors, and typed Values (A2)

Use two separate versions: the OMP pipe protocol is transport framing; the business tool has its own explicit contract version. For a first loopback contract vector, recommend a v1-shaped envelope such as:

```json
{"contract_version":1,"ok":true,"data":{"values":{"status":{"type":"string","value":"PENDING"}},"ref":{"kind":"object_ref","handle":"<opaque host handle>"}}}
{"contract_version":1,"ok":false,"error":{"code":"REFUSED","message":"request refused"}}
```

The number `1` is a **candidate version for the proposed envelope**, not an approved public version or a change to OMP protocol v2. Reject missing, unknown, or incompatible contract versions before resolving a handle or calling a handler; never guess, coerce, or fallback. A public stable envelope/error code and redaction guarantee remain owner decisions, coordinated with D12-01/D12-03/D12-06.

Recommended safe error mapping:

| Condition | Consumer-visible outcome | State oracle |
| --- | --- | --- |
| Malformed envelope, bad field/tag, invalid token bytes, tampering, wrong type, wrong tenant/scope, cross-session replay, missing or revoked authority | One non-identifying `REFUSED`; internal reason may be recorded only in protected host audit. | No row/count/cursor, handler call, execution transition, business write, ledger change, or outbox intent. Do not reveal which target/key/tenant exists. |
| Unsupported envelope version | `UNSUPPORTED_VERSION` without echoing payload details. | Refuse before lookup/handler; no state change. |
| Exact authorized target exists, but its current state revision differs from the issued ref | `STALE`; disclose this only after current authorization allows the caller to resolve that exact target. | No automatic refresh or write. Consumer re-queries and recomputes intent. If authority is absent, return `REFUSED` instead. |
| Authority/provider unavailable or exact definition/Action pin missing | Generic `UNAVAILABLE` or `REFUSED`, per the host's selected policy; never report a fallback target. | Fail closed before handler; no partial mutation. Re-authenticate/requery or reconcile as appropriate. |
| Action result | Preserve the governed Action outcome (`COMMITTED`, `AWAITING_APPROVAL`, `DENIED`, `REJECTED`, `StalePlan`, `UNKNOWN`) in the result contract; do not conflate it with envelope parsing/transport failure. | `UNKNOWN` is caller uncertainty, not proof of rollback or execution failure. Reconcile by the same key. |

`ValueCodec` revision 1 is a storage/host binding, not a value-wire codec. It supports exact `str`, `int` (not `bool`), `bool`, pinned `Decimal`, pinned `MinorMoney`, `date`, aware instant, `timedelta`, and nullable `None`; it does not create a runtime nominal `Value` class or encode a public wire payload. Use an explicit wire tag plus canonical JSON-safe representation, selected per field contract. Suggested vectors:

| Logical type | Suggested envelope value | Required validation |
| --- | --- | --- |
| `str`, `bool` | JSON string or boolean, with declared type tag | Exact type; valid Unicode scalar text; never accept a numeric boolean alias. |
| `int` | `{"type":"int64","value":"1250"}` | Canonical base-10 integer string in signed-64 range; avoids JSON/JavaScript precision loss; reject `bool`. |
| `Decimal` | `{"type":"decimal","value":"12.50","scale":2,"unit":"percent_point"}` | Finite canonical decimal text, exact pinned scale and unit; no JSON float, rounding, rescaling, or implicit unit conversion. |
| `MinorMoney` | `{"type":"minor_money","minor":"1250","currency":"USD","exponent":2}` | Exact minor-unit integer and pinned currency/exponent; reject mismatch; no implicit FX. |
| `date` | `{"type":"date","value":"2026-12-03"}` | Gregorian calendar date, not an instant. |
| Aware `datetime` | `{"type":"instant","value":"2026-12-03T12:34:56.123456Z"}` | Exact microsecond instant normalized to UTC; reject naive or unsupported named-zone input. |
| `timedelta` | `{"type":"duration_us","value":"-1"}` | Signed decimal microseconds within range; do not parse as a wall-clock time. |
| Nullable field | Explicit `null` only when the pinned field contract is nullable | Do not conflate null, absent, false, or denied. |

Do not encode nominal `Value` instances, arbitrary Python objects, `bytes`, or `float` until an owner-selected identity/version and exact runtime codec exist. Physical SQL coefficients/columns, `ValueCodec`'s internal revision, definition version, state revision, envelope version, OMP protocol version, and Action artifact digest are distinct and never substitute for one another. Source baseline: [Value contract §2/§7](value-model.md#2-pinned-logical-and-physical-matrix).

### 6.5 Required decision vectors (A4) and observables

Each vector is a **future conformance/loopback specification**, not a test run in this task. Use synthetic rows with the same key under different definitions and tenants, a pinned host registry, an independent read-only state observer, and the real host/child boundary selected for M4. Record public envelope and audit reason separately.

| Vector | Setup / stimulus | Required result | Independent oracle / lane |
| --- | --- | --- | --- |
| Positive read → transfer → resolve | Query a permitted row under session S1; transfer the returned handle through the registered OMP tool; resolve it with the same child/channel and live grant. | Projection and exact target resolve; the host state retains `DefinitionKey` version, tenant, canonical key, and original revision. | Values equal the authorized query row; no direct provider call from child. Loopback M4 with a real pinned child. |
| Long-lived identity after process/host restart | Persist the exact logical definition/version, identity namespace, tenant where applicable, and canonical key; restart the host and resolve under a fresh authority decision. | Resolve only the same target if exact definition/artifact and current host mapping remain available; refuse missing, stale, revoked or ambiguous target without `latest` or key reuse. | Independent observer verifies the resolved target and unchanged state on refusal. This is a required future lane, not current runtime evidence. |
| Positive typed Action | Pass the handle as a parameter declared `ObjectRef[T]` to a selected, exact Action pin; host maps only stored state to the issued ref and obtains a fresh Action/read grant. | Existing `engine.invoke()` outcome; handler runs only after exact type and live policy checks. | Observe the Action's expected writes and one ledger/outbox outcome on its enlisted session. Do not treat the design record as runtime proof. |
| Wrong type / same key | Use a handle issued for `PurchaseOrder` where the Action expects `Budget`, with the same key text. | `REFUSED` before handler; do not retarget by key. | Handler count and business/ledger/outbox state unchanged. |
| Wrong definition or envelope version | Alter definition version in a presented envelope, submit an unknown `contract_version`, or ask for an unavailable definition pin. | Reject before lookup/handler; no `latest` fallback and no reinterpretation as an instance revision or codec version. | No state change; exact pin and refusal are visible to protected test observer only. |
| Wrong scope or tenant | Reuse the handle under a grant for another scope or tenant; seed the same key in both tenants where the selected fixture supports it. | Generic `REFUSED`; no key-existence oracle or row/count/cursor leak. | Other tenant/scope row and all mutation state unchanged. |
| Malformed or tampered | Truncate/change one token byte; add unknown fields; supply wrong tagged Value, overflow, fractional loss, corrupt time, or a raw dict containing identity/key/revision. | `REFUSED` / `UNSUPPORTED_VERSION` as applicable, before handle lookup or internal ref issuance. | No handler, resolve, write, ledger, or outbox effect. |
| Stale revision | Read revision r, update the row through a separate authorized path to r+1, then resolve/invoke the original handle. | `STALE` only when the caller still has authority to know the exact target changed; otherwise `REFUSED`. Never refresh the stored handle silently. | No write or new Action execution; fresh query returns r+1. |
| Revoked or expired | Revoke permission/membership or field access after query; also test idle/absolute session expiry and handle TTL expiry. | Next callback refuses before returning data or starting handler; user must reauthenticate, then query again. | No stale grant cache, partial result, write, ledger transition, or outbox intent. |
| Cross-session replay | Copy an S1 handle into a different subject, tenant, session ticket, child, or channel, including a new session for the same subject. | Generic `REFUSED`; no rebinding to the new audience. | No data or state change in either session. |
| Lost handle / host restart / upgrade | Close/logout, restart the host, evict/expire a handle, replace the child/channel, or lose the exact definition/Action pin during upgrade. | The old OMP session handle refuses. A separately persisted durable identity may resolve only the same exact target under a valid pin and current authority; stale/missing identity or artifact refuses without retargeting. | No new handle from old bytes, no unintended Action execution, no lost pending pin. |
| No raw-byte minting | Present plausible serialized claims `(identity, definition_version, tenant, key, revision)` or an old ref's signature without a handle issued by this live host store. | Reject. The external boundary must never pass child-supplied bytes to `VersionedRef.issue` or `issue_provenance`; it looks up only a live host-owned query record. Those helpers are callable inside trusted Python, which is not a sandbox. | No provider lookup by caller key; no handler or state change. |
| Action retry after lost response | Simulate commit followed by lost tool response; repeat the same Action with the same tenant/principal/action-scoped `request_key` and identical intent. Then reuse that key with a different intent. | Same key + same intent replays/reconciles the saved Action outcome; different intent is `KEY_MISUSE`. After `UNKNOWN`, reconcile first and do not create a new key. | Exactly one business execution/ledger transition/outbox intent; no claim of exactly-once transport. |

An opaque ref may be reused in the same live session for another read; it is not a one-shot operation nonce and does not itself deduplicate a mutation. OMP callback correlation IDs prevent duplicate answers within a channel only. Action idempotency is the durable operation rule: the host scopes a stable `request_key` to tenant/principal/Action/target and canonical intent, reauthorizes each attempt, and reconciles the same key after uncertainty. Neither the ref nor its replay can grant permission.

### 6.6 A1–A5 handoff, limits, and owner decision

| Acceptance | T09 contribution and next proof |
| --- | --- |
| A1 — Trace/profile | Distinguishes in-process `VersionedRef`, the durable host-resolvable identity required for long-lived workflows, the existing read-only session handle, internal OMP JSONL RPC, and a proposed host-tool business envelope. A transport-independent public ref is not implied. |
| A2 — Contract | Specifies exact target identity, tenant/host namespace as applicable, state revision when needed, current authority, exact artifact pin, phase checks and refusal oracles; envelope and wire versions remain open. |
| A3 — Shared contract/two domains | The bridge is generic over exact host-registered definitions and reuses governed operations. The owner-approved multi-type Composition/query/Function semantics are in T11; concrete refs/Actions remain per member. Runtime proof remains with M2–M4. |
| A4 — Fail closed/compatibility | The vectors cover wrong type/version/scope, malformed/tampered handles, stale/revoked authority, cross-session replay, lost pins and no-partial Action state. Exact artifact closure and B1→B2→B1 compatibility remain with T13. |
| A5 — Runnable handoff | M2/M3 must implement durable exact-target lookup and live reauthorization for long workflows; a selected M4 OMP handle remains session-bound. The first selected profile is embedded Python/SQLite; PostgreSQL is an optional comparison/candidate lane, not mandatory. No mock or transcript substitutes for an assigned external-process proof. |

The M4 fixture needs only synthetic identities/data and short-lived lab secrets owned by the host; do not request real user credentials, a production DSN, or user-run setup. Stop before handler execution if OMP negotiation/tool inventory, session authority, exact definition/Action pin, codec, or provider capability is missing. Do not fall back to a mock or backend. Capture child protocol observations, public envelope, protected audit reason, and independent observer state separately. No runtime, external-consumer, production, or release proof is claimed here.

**Remaining owner decisions:** The durable identity/resolve requirement is approved, but D12-05 has not selected its exact public API/version, encoding, transport, integrity/audience envelope, or typed Value wire set. D12-01 selects the embedded Python/SQLite starting profile, not a stable import/error contract or production support matrix. D12-03 selects host-owned fail-closed authorization semantics, not a concrete IAM, freshness SLA or sandbox. D12-06 selects exact trusted artifact/dependency pins and pending-workflow preservation, but no fixed retention/deprecation period, support/release claim or pilot authorization. No runtime behavior is claimed.

**Evidence labels:** source descriptions above are static inspection of the cited implementation; prior tests linked by C07/C08 are scoped historical evidence, not rerun here. The proposed vectors are not runtime PASS. See [S12-T09 evidence](../../../artifacts/sprint-12/tasks/S12-T09.md), [Sprint 12 task and owner decision](../../sprint-plans/sprint-12.md#atomic-tasks), and [A1–A5](../../sprint-plans/sprint-12.md#nghiem-thu-sprint-12--m1).

## 7. Tự đối chiếu, non-claims và liên kết


**Non-claims**

- Không đánh PASS cho runtime, production hay release; không có fixture nào trong tài liệu này được chạy để tạo bằng chứng mới.
- Không tuyên bố public wire, codec versioned, chữ ký, error redaction đầy đủ, property-level access hay traversal `navigable` thành công. SQLite từ chối traversal là hồi quy an toàn, không thay ca resolve có grant.
- Không đổi [profile](product-scope-profile.md), [đối chứng](adapter-contrast.md), [mô hình tin cậy](trust-model.md), [identity](instance-identity.md), [chất lượng](quality-compatibility-policy.md) hay status của [kế hoạch](../../sprint-plans/sprint-7.md) đã bàn giao.

**Liên kết**

- [Ma trận C01–C12](../../product-readiness.md#ma-tran-core-ontology) · [Kế hoạch hiện hành](../../sprint-plans/sprint-7.md) · [Bản gốc §20](../../research/init.md#L1777-L1955)
- [Author §2.2–2.3](developer-contract.md#22-objecttype-value-link) · [Consumer §2.3](consumer-contract.md#23-từ-row-sang-invoke) · [Object model](object-model.md) · [Instance identity](instance-identity.md) · [Trust model](trust-model.md) · [Quality policy](quality-compatibility-policy.md)
- [Query](../../../src/codology/query.py) · [Engine](../../../src/codology/engine.py) · [Adapter](../../../src/codology/adapter.py) · [Primitives](../../../src/codology/declarations/primitives.py) · [Ledger](../../../src/codology/ledger.py)
- [Invoke tests](../../../tests/test_invoke.py) · [Linking tests](../../../tests/test_linking.py) · Worker record: [C07](../../../artifacts/sprint-7/s7-t12-worker.md)
