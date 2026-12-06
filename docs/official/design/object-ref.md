# ObjectRef — Declared Target, Typed Runtime Handle and Resolution Boundary (C07)

*C07 contract and evidence boundary. The owner-approved design requires a durable host-resolvable identity for long-lived workflows across process/host restart, while `VersionedRef` stays an in-process handle and OMP host handles remain short-lived/session-bound. The exact public API/version, transport and wire encoding remain unselected. S13 local Python/SQLite evidence now covers host-owned immutable storage, issuer enrollment/audience, pin persistence and issuance from an authorized governed-read row; it does not establish durable resolve or cross-host transfer.*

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
| Public SDK/HTTP/MCP or other consumer boundary | F02/F13, T1 | D12-05 requires host-resolvable durable identity; each public API/transport remains a separate owner decision |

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
| [`VersionedRef`](../../../src/codology/read/query.py#L228-L263) | `definition: DefinitionKey`, `key`, `instance_version`, `Issuance` provenance and `_signature` | Frozen/slots; `issue()` binds definition/key/revision and tenant/scope provenance with an HMAC under a process-random key. A non-`Issuance` seal is rejected; a mismatched signature is not accepted by `is_issued_ref`. | A portable credential, authorization grant, or proof that the row still exists |
| [`QueryRow.as_ref`](../../../src/codology/read/query.py#L265-L299) | Exact definition/key/revision plus values and issuance provenance | The supported engine path copies the authorized row's tuple and provenance into a ref. Python-callable issuance helpers are inside the trusted host process, not a boundary for untrusted code. | Raw row API for a handler or authorization by itself |
| [`is_issued_ref`](../../../src/codology/read/query.py#L505-L515) | Exact `VersionedRef` type, non-empty `Issuance` tenant/scopes, and constant-time HMAC comparison | Detects tampered ref fields within the issuing process; engine still performs live authorization and scoped resolution. | A cross-process signature, authenticity of arbitrary sender bytes, or protection from malicious same-process code |
| [`ResolvedObject`](../../../src/codology/engine.py#L146-L168) | `definition`, `key`, `version`, `values` + seal engine | Engine phát hành sau resolve có grant; `ref` property tái phát `VersionedRef` cùng revision | Instance của class declaration; handle mang authority |
| [`_arguments`](../../../src/codology/engine.py#L610-L645) / [`ctx.resolve`](../../../src/codology/engine.py#L330-L339) | Tham số `ObjectRef[T]` và ref đưa vào | Tên tham số phải khớp, ref phải issued, `definition` phải đúng target, rồi resolve có grant | Tin key/version do caller tự khai |
| [`_resolve_scoped`](../../../src/codology/engine.py#L690-L707) | Ref + principal + grants hiện có | Kiểm grant, `authorize_read`, tenant/scope/key ở provider; row thiếu → `InvokeDenied`; revision lệch → stale | Tra cứu theo key trần hay bản sao Object cũ |
| [`SQLiteProvider.resolve`](../../../src/codology/adapters/sqlite/provider.py#L787-L827) | Ref + `ReadGrant` | Từ chối ref không issued/sai definition; lọc `tenant = ?`, `scope IN (...)`, `key = ?`; `.fetchone()` | Kiểm giá trị `instance_version` trong SQL; unique do schema |
| [`ledger.canonicalize/_restore`](../../../src/codology/ledger.py#L107-L180) | Intent replay nội bộ | Ghi ref dạng tag `[definition, key, instance_version]` và dựng lại bằng `VersionedRef.issue` sau kiểm cấu trúc | Public wire codec: không có schema version, integrity hay hợp đồng consumer |

Kết luận **Static/Local**: ref hôm nay là một handle in-process, có kiểu theo declaration và `DefinitionKey`, mang canonical key và hai version, nhưng không có định danh process-to-process và không tự cấp quyền. `ResolvedObject` khác `QueryRow` ở chỗ đã qua cửa grant và có values cho handler ([object model §4.2–4.4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới)).

### 2.3 Hai version cùng nằm trên handle

| Trường | Nơi sống | Nghĩa | Đổi khi nào | Không được hiểu là |
| --- | --- | --- | --- | --- |
| `definition.version` trong `DefinitionKey` | Declaration, binding, grant, ref | Version contract của definition M1 ([C03](definition-identity.md)) | Thay đổi semantics đã publish; PATCH/MINOR/MAJOR theo [evolution §2](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning) | Revision của một row; version của codec |
| `instance_version` (`version` trên `ResolvedObject`) | Cột version → row → ref → resolved | Revision của state M0 | Mỗi guarded write thành công `+1`; lệch thì `StalePlan` ([engine.py:705–707](../../../src/codology/engine.py#L705-L707), [adapter.py:289–341](../../../src/codology/adapters/sqlite/provider.py#L289-L341)) | Definition version hay version artifact |
| Artifact digest / module version | Manifest, `Module.version` | Byte mã đã pin / nhóm definition | Deploy hoặc thay module | Không nằm trong ref |

Ref cũ sau write trở stale đúng theo revision đã phát hành; engine **không** tự refresh và `resume` có cờ nội bộ `allow_version_change` không phải quyền công khai bỏ qua stale ([instance identity §2.4](instance-identity.md)).

### 2.4 In-process handle and durable host identity

`VersionedRef` remains an in-process engine value: `_ISSUE_TOKEN` and its HMAC seal are process-local and are never serialized as a durable identity. D12-05 now requires a separate host-resolvable identity for long-lived workflows after process restart and an authorized host transition. That requirement does **not** make `VersionedRef` portable and does not select a public token, API, transport, or wire schema.

In the S13 lab profile, a host-configured issuer creates the immutable record from the target `QueryRow` returned by its governed Link query. The target definition, canonical key, tenant/scope provenance and observed revision come from that authorized row; issuer identity/audience, host namespace, lineage and operation-pin reference come from host configuration/enrollment. The host persists record and pin reference before exposing the opaque locator, and an unknown commit outcome exposes no locator and cannot be reissued under the same lineage and row revision with the same pin configuration. The same host profile now exposes an exact resolver seam: a configured resolver rechecks its own enrollment and the recorded issuer, the record integrity and lifecycle, the exact `DefinitionKey`, host namespace, tenant/scope, the configured operation-pin reference and the current live read grant before touching the business provider. It reads only the projection the current field policy still allows through a narrow exact lookup, issues a new in-process ref from that row and reports stale only after those checks when the exact revision is required. Cross-process restart, authorized-host transfer and a public consumer API remain unimplemented and are described as design vectors in §7.

The record/exchange version, if used by a selected host profile, is distinct from OMP framing, definition version, instance revision, artifact digest and Value codec revision. Unsupported or malformed records fail closed before provider resolution or handler execution. No candidate version such as `contract_version: 1` is approved for a public contract. Existing ledger ref encoding is internal and is not evidence of a durable resolver or external codec.

### 2.5 Live auth và lỗi không lộ tồn tại

| Cửa | Hành vi hiện trạng | Bằng chứng | Hệ quả với ref |
| --- | --- | --- | --- |
| Query | `_authorize` kiểm principal ↔ grant (identity, tenant, definition, permission) trước fetch; ref chỉ ra từ row trong page đã authorize | [query.py:259–305](../../../src/codology/read/query.py#L259-L305), [query.py:319–334](../../../src/codology/read/query.py#L319-L334) | Phát hành ref không đồng nghĩa cấp quyền vĩnh viễn |
| Invoke | Action permission được kiểm trước khi dựng ctx; tham số `ObjectRef[T]` phải khớp target đã Link; grant và read set được kiểm lại | [developer §2.4](developer-contract.md#24-action-trường-nào-thuộc-nấc-nào), [engine.py:627–638](../../../src/codology/engine.py#L627-L638) | Ref của type khác hoặc ngoài `reads` bị chặn trước handler |
| Resolve | `authorize_read` với principal/grant hiện có; provider lọc tenant/scope/key; row thiếu và ngoài scope cùng trả `None` → `InvokeDenied` | [engine.py:690–707](../../../src/codology/engine.py#L690-L707), [adapter.py:787–827](../../../src/codology/adapters/sqlite/provider.py#L787-L827) | Không có đường dùng key trần để thăm dò tenant khác |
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
| C07-R8 | A durable exact host-resolvable identity is required for long-lived workflows; `VersionedRef` remains in-process and OMP handles remain session-bound | Owner-approved lifetime semantics; public API, record/exchange format and transport remain open |
| C07-R9 | A selected host profile must reject malformed, tampered, wrong-audience or unsupported-version durable records before provider lookup/ref issuance; never fall back to a local ref or `latest` | Candidate fail-closed contract; no durable codec or cross-host runtime proof |
| C07-R10 | Durable record restore does not restore authority; verify trusted store/record lineage and exact pins, then reauthorize live. Ledger ref replay remains internal | Static/current limits plus proposed restore rule; no public ledger codec |

## 4. Fixture C07 — cùng đường `query → row → ref → resolve/invoke`

<a id="fixtures"></a>

Mọi ca dùng chung declaration/handler của ví dụ Procurement/Finance và wiring SQLite, rồi lặp trên backend đối chứng theo [adapter contrast §5](adapter-contrast.md). Không serialize ref giữa hai deployment: mỗi deployment phát lại ref từ query của chính nó. Nhãn **Local** là bằng chứng đã có; **Chưa chứng minh** là tiêu chí S8/S9; **Đề xuất** là hợp đồng chờ owner.

### 4.1 F-C07-RESOLVE — ca thành công một đường

| Bước | Kết quả quan sát được | Bằng chứng hiện trạng | Hợp đồng S8/S9 |
| --- | --- | --- | --- |
| `query` với grant đúng cho `PurchaseOrder` | Page có row `PO-1`, definition identity/version, revision `1`; count không gồm tenant/scope khác | **Local**: authorize trước fetch, pushdown ([query.py](../../../src/codology/read/query.py#L259-L305)) | Lặp trên backend đối chứng; expected set/order do fixture định |
| `row.as_ref()` | `VersionedRef` mang đúng bộ ba; handle không có `values`, tự dựng bị `ValueError` | **Local**: [query.py:158–216](../../../src/codology/read/query.py#L158-L216) | Không chuyển seal qua process |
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
| F-C07-FORGED | Gọi constructor `VersionedRef(...)` trực tiếp, tự chép seal từ object khác, hoặc dùng dict `{"definition": ..., "key": "PO-1", "instance_version": 1}` → `ValueError` lúc dựng hoặc `DENIED` tại `_arguments`/`ctx.resolve`; không resolve theo key đoán được | **Static/Local**: [query.py:158–184](../../../src/codology/read/query.py#L158-L184), [query.py:337–341](../../../src/codology/read/query.py#L337-L341), [test trust](trust-model.md#44-handler-adapter-và-ctx-không-phải-sandbox) |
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

### 4.7 F-C07-DURABLE — persisted host identity, not a portable ref

<a id="wire-cases"></a>
<a id="durable-reopen-cases"></a>

The durable record and restart/authorized-host vectors are specified in §7.2–§7.6. These are future conformance/loopback cases, not a selected universal wire format or tests run in this document.

| Case | Required result | Independent oracle / lane |
| --- | --- | --- |
| F-C07-DURABLE-PERSIST | After an authorized query, the host persists an immutable exact target record and any required operation pin before returning an opaque locator. A failed persistence step returns no locator. | Separate observer verifies record/target/pin after the issuer process exits; no runtime proof claimed. |
| F-C07-DURABLE-REOPEN | Transfer the locator through the selected host boundary; a fresh process in the configured authorized resolver namespace recovers the same target and resolves it only under fresh authority. | Separate read-only observer checks exact definition, tenant/identity namespace, key and state revision; exercise both supported domain fixtures. |
| F-C07-DURABLE-REFUSE | A wrong host/audience, unknown issuer, revoked trust, changed record, wrong type/version/scope, unsupported record version or missing exact artifact pin refuses before handler work. | Compare one non-identifying public refusal with protected test-only reason; verify no provider disclosure or state change. |
| F-C07-DURABLE-NO-MINT | Raw caller fields, a serialized `VersionedRef`, an old HMAC seal, or a prior OMP `hlref_` cannot construct a durable record or a fresh issued ref. | No provider lookup by caller-supplied key; no handler, ledger, business write or outbox intent. |

Action retry remains separate from reference reuse. A stable durable locator is not a one-shot nonce or an idempotency key; Action replay/reconcile uses the same scoped `request_key` and canonical intent, and `UNKNOWN` is reconciled before any retry. The internal ledger codec ([`ledger.py`](../../../src/codology/ledger.py#L107-L180)) is not a public or durable-record transfer format.

## 5. Remaining owner decisions and engineering recommendations

D12-05 approves the lifetime outcome: exact durable host resolution across restart/authorized-host transitions, distinct from short-lived OMP handles. It does not select a public API, record schema, transport, cryptographic mechanism, host enrollment scheme, error contract, typed Value wire set, or fixed retention period. The older T12-D1 question about whether a durable identity is needed is superseded; the rows below identify remaining details, not new owner approvals.

| ID | Remaining concern | Conservative candidate for a selected host profile | Not approved / must not be inferred |
| --- | --- | --- | --- |
| T12-D1 | Durable record versus in-process ref | Keep `VersionedRef` in-process; persist an independent host-owned locator/record for long workflows | A portable `VersionedRef`, universal token, stable public API or transport |
| T12-D2 | Stored-record and transfer versions | Version each selected record/exchange boundary separately; reject unsupported versions and never reinterpret another version axis | Public field set, version number, wire compatibility policy or `contract_version: 1` |
| T12-D3 | Error and redaction contract | Use non-identifying refusal classes; expose `STALE` only after current authorization establishes the exact target | Stable error codes, message shape or a completed redaction guarantee |
| T12-D4 | Record integrity and host audience | Require host-controlled authenticated storage/transfer and configured issuer/audience trust; missing or unverifiable trust refuses | MAC/signature algorithm, key lifecycle, certificates, enrollment protocol or central trust service |
| T12-D5 | Definition/data migration | Preserve exact definition pin and key; explicit host-owned migration only, with no automatic identity or revision retargeting | Implicit version conversion, reverse migration or fixed retention/deprecation window |

Other decisions remain with their owners: D12-01 owns the stable product API/profile boundary; D12-03 owns concrete authority source and redaction details; D12-06/T13 owns compatibility and retention; C04/C11 own identity and migration semantics; T11/D12-04 owns shared multi-type behavior. This section does not replace them.

## 6. Tự đối chiếu, non-claims và liên kết

<a id="traceability"></a>

| Tiêu chí C07 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Declared target | §2.1, F-C07-TYPE: `ObjectRef[T]`, `_validate_target`, Link export/annotation | Static/Local; S9 lặp |
| Typed runtime handle carries key and distinct version axes | §2.2–2.3: `VersionedRef`/`ResolvedObject`, key, `DefinitionKey.version`, `instance_version` | Static/Local; generic `T` is not runtime identity |
| Durable lifetime and session-handle boundary | §2.4, §7; D12-05 | Durable host resolution is owner-approved; portable `VersionedRef` and universal token are not |
| Live auth, no authority from reference | §2.5, F-C07-AUTH-LOST/NO-GRANT, C07-R5 | Local seam; host identity/authority integration is a separate proof |
| `row → ref → resolve/invoke` success | F-C07-RESOLVE | Local; backend and authorized-host lanes remain future evidence |
| Wrong type/scope/tenant, stale, forged, lost authority | F-C07-TYPE/SCOPE/TENANT/STALE/FORGED/AUTH-LOST; §7.5 | Local plus specified fail-closed vectors; not all vectors have run |
| Durable persist/transfer/reopen and refusal | F-C07-DURABLE (§4.7), §7.5–7.6 | Design vectors only; no durable runtime support claim |
<a id="s12-t09"></a>

## 7. S12-T09 — Durable identity and session-bound references

*D12-05 approves durable exact identity/resolve across process restart and an authorized host while keeping OMP handles short-lived. This section specifies a conservative design candidate, not a public API, universal wire format, runtime implementation, production support, or additional owner decision.*

The recommended profile is a host-owned durable resolver namespace containing immutable records addressed by opaque, host-generated locators. Authorized host instances in that configured namespace can resolve a locator after restart; transfer carries the locator over a host-selected authenticated boundary, not a self-authorizing payload. A recipient must either read the same authoritative namespace or receive a record through an explicit authenticated host-owned migration. This does not require a Codology central service or authorize arbitrary cross-host import. The initial SQLite profile is a file-backed host store; the design remains multi-backend and does not make SQLite a product ceiling.

The locator is neither an issued `VersionedRef`, permission, bearer credential, Action key, nor an OMP handle. Trust in it comes from the host-controlled record store and configured issuer/audience relation, not from its secrecy or from a digest carried beside untrusted bytes. If a selected profile cannot authenticate the record, issuer and recipient host, it refuses. The algorithm, enrollment mechanism, stable public API and transport remain open.

The lab implementation now provides a separate SQLite enrollment registry and resolver boundary (`codology.host.authority.resolver_trust`). A resolver authenticates its own stable enrollment and the issuer credential, checks both enrollments are fresh and unrevoked in its configured namespace, and requires the issuer's configured audience to match its stable host identity before forwarding the locator. The API accepts no caller-asserted issuer, subject, tenant or audience. This is a host-integration gate only: it does not implement durable records, locator issuance, cross-process transport, production IAM or provider resolution.

### 7.1 Evidence comparison (A1)

| Boundary | What exists in the inspected snapshot | Lifetime, audience and trust | Recommended use / evidence limit |
| --- | --- | --- | --- |
| Issued `VersionedRef` | `QueryRow.as_ref()` issues a frozen in-process ref with exact `DefinitionKey`, canonical key, state revision and process-local `Issuance` provenance/HMAC. | Does not survive process restart as a meaningful issued ref; not a grant or proof that the row still exists. Resolve/invoke checks the linked target, read set, current grants, tenant/scope and revision. | Keep as the engine-facing value. Never serialize its object, seal or HMAC as the durable record. Source: [`VersionedRef`](../../../src/codology/read/query.py#L228-L263), [`QueryRow.as_ref`](../../../src/codology/read/query.py#L265-L299), [`is_issued_ref`](../../../src/codology/read/query.py#L505-L515). |
| `HostLinkReadToolset` handle | Random `hlref_` lookup token backed by an in-memory record of row/ref and host-session audience fields; resolve rechecks fresh authority, exact definition/key/revision and field policy. | Bound to current `HostSession`, child/channel, subject and tenant; default handle TTL is 600 seconds; close, expiry, eviction or process loss invalidates it. No Action/durable-record contract exists. | Retain only for a fresh OMP interaction. It cannot be persisted or replayed in a later process/session. Source: [`host_link_read.py`](../../../src/codology/host_link_read.py#L187-L215), [issue/resolve](../../../src/codology/host_link_read.py#L507-L605), [`HostSession`](../../../src/codology/host/authority/session.py#L58-L77). |
| OMP host integration | Operator-pinned child on stdio, negotiated protocol v2, observed tool allowlist, call correlation and per-callback session authorization; DSN is not passed. | Child/channel are session-local and run under the parent OS account; not an OS sandbox or general host-to-host trust system. | Real M4 child seam only. OMP protocol version is distinct from business envelope and durable-record versions. Source: [`launcher.py`](../../../src/codology/host/launcher.py#L1-L20), [`rpc.py`](../../../src/codology/host/rpc.py#L355-L427). |
| Durable record/resolver | `codology.read.durable_locator` provides the host-level record/port contract and `codology.adapters.sqlite.durable_store` provides the file-backed SQLite implementation. It writes immutable versioned exact-target records with opaque random IDs, separate pin references and lifecycle state, and HMAC integrity under an injected host trust root; `HostResolverBoundary` authenticates hosts before invoking record lookup. | Persistence/reopen, tamper/unsupported-format refusal, lifecycle transitions, duplicate refusal and uncertain-commit reconciliation are locally exercised. `host_operation_pin.resolve_operation_pin()` now verifies exact host-trusted Function/Action identity, actual manifest/artifact digests and the actual complete dependency closure before downstream work. Durable record-to-provider resolve, authorized-row issuance, fresh local ref and cross-process runner remain unimplemented; no production IAM, public wire contract or transport is claimed. | Sources: [`durable_locator.py`](../../../src/codology/durable_locator.py), [`host_resolver_trust.py`](../../../src/codology/host/authority/resolver_trust.py), [`host_operation_pin.py`](../../../src/codology/host_operation_pin.py); focused evidence: [`S13-T07-A1`](../../../artifacts/sprint-13/tasks/S13-T07-A1.md), [`S13-T08-A1`](../../../artifacts/sprint-13/tasks/S13-T08-A1.md). |

### 7.2 Durable record and exact binding (A1–A2)

The following is a **logical record contract**, not a finalized database schema or public payload. A host may choose storage layout, but must preserve these semantics:

| Record element | Required meaning and check |
| --- | --- |
| `record_format_version` | Version of the stored record representation, separate from every other version axis. Unknown or incompatible versions refuse; no heuristic upgrade. |
| `namespace_id`, `record_id` | Stable host-owned resolver namespace and opaque unique locator. The host does not reuse an identifier after retirement, deletion or recreation. Locator secrecy is not authorization. |
| Issuer and lineage | Stable issuer-host/namespace identity, issuance time, and authenticated initiating subject or workflow lineage for protected audit only. Never store a reusable principal, grant, secret or provider connection as authority. |
| Audience | Exact configured resolver host or a fixed host group within the trusted namespace. No caller-selected host, wildcard audience or automatic trust of a same-named host. A recipient authenticates as a currently enrolled host before reading a record. |
| Exact target | Concrete kind plus `DefinitionKey(identity, definition_version)`, host identity namespace, tenant and never-reused canonical key. Never identify by Python class, table, identity alone, or moving default. |
| Scope binding | Preserve the stable partition/scope identifier if the host's identity model makes it part of the target. Otherwise retain issuance scope/policy revision only as protected lineage and require the new live grant to cover the exact target under the host's documented scope semantics. Scope is not a grant or a guessed extra key namespace. |
| State condition | Record the observed `instance_version` separately from definition version. State-sensitive Actions bind to that exact revision and refuse `STALE`; a read-only Function may request current state only when its exact operation contract explicitly allows it under fresh read authority. Never silently refresh an Action's material intent. |
| Optional operation pin | For a pending workflow, store separately the exact Function/Action `DefinitionKey`, trusted manifest/closure digest and dependency pins required to resume. The object identity record does not pin executable bytes by itself. A missing or changed required pin refuses before handler execution; no B2/default/latest fallback. |
| Integrity and lifecycle | Host-controlled authenticated storage/transfer, integrity validation before lookup, active/revoked/tombstoned lifecycle state, and non-reuse after retirement. Corrupt, rolled-back or unverifiable records are quarantined/refused. No fixed TTL, retention or deprecation period is selected here. |

Only the trusted host's query/workflow boundary may issue a record, using an authorized row and verified host identity. Persist the record and any pending-workflow operation pin in the host-owned durable store before returning its locator; if the write/commit is uncertain, return no usable locator until the host reconciles the store. On transfer, send only the opaque locator and the minimum versioned envelope needed by that selected boundary. A host-mediated export/import must authenticate the issuer and recipient, validate the full record and exact pins, preserve its identity and lineage, and commit atomically before acknowledging transfer. A raw payload, user-controlled field map or backup copied outside that trust path is not importable.

Illustrative private seams (names are explanatory only, **not** an approved Python/API surface):

```text
issue_durable_identity(authorized_query_row, audience, operation_pin?) -> locator
resolve_durable_identity(locator, authenticated_host, principal, expected_target,
                         operation_pin?, revision_policy) -> fresh local VersionedRef
```

The host obtains target, tenant, scope and revision from its own authorized row/mapping, not caller fields. Resolver input must match the Action/Function's exact linked `ObjectRef[T]`; the host constructs a new `VersionedRef` only from a row fetched under current authority. It never calls `VersionedRef.issue` with transfer bytes or trusts a caller-supplied key.

For cross-host integrity, a configured shared resolver store may return the authenticated record to enrolled hosts; an explicit store-to-store migration must use the host's separately selected integrity/trust mechanism, whose trust root is not inside the transferred payload. A plain digest next to attacker-controlled bytes is insufficient. The required integrity semantics are specified, but no MAC/signature algorithm, key rotation scheme, certificate, enrollment flow or revocation database is selected. Unavailable, expired, revoked or ambiguous host trust fails closed.

### 7.3 Persist → transfer → resolve/invoke

1. **Issue from an authorized read.** The trusted host authenticates the user/service, establishes tenant and any applicable scope, reads current policy, and runs a governed query against a host-registered exact definition. Only a row returned by that gate may seed a durable record. No child or consumer can mint one from raw key/revision bytes.
2. **Persist before exposure.** The host stores the immutable record, lineage and any pending Function/Action pin in its durable namespace. Commit must be confirmed before returning the locator. A crash before commit yields no published locator; an ambiguous commit requires host reconciliation, not reissue under a new ID.
3. **Transfer within an authorized namespace.** The issuer hands the locator to the configured recipient over a host-selected authenticated channel. A recipient host verifies its own identity/enrollment, issuer namespace and record audience, then reads the same authoritative store or executes an explicit trusted migration. A new process/session can use the durable locator; an arbitrary host cannot. The locator itself conveys no permission.
4. **Resolve after restart.** The recipient validates the selected envelope/record version, trusted-store integrity and lifecycle state, issuer/audience, exact namespace, target, tenant and scope binding, state condition and exact operation pin before provider or handler work. It authenticates a fresh user/service principal and obtains live permission for each operation. It resolves only the exact `DefinitionKey` and never by `latest`, class/table name, key alone or an inferred mapping.
5. **Re-issue locally and execute the right gate.** Under fresh authority, the host fetches the exact target and checks its current revision. It then creates an in-process `VersionedRef` from the trusted row. A Function additionally requires its own exact `Function.invoke` permission and declared read set; it remains read-only and rechecks each governed read. An Action separately checks `Action.invoke`, read/write/delegation/approval rights, and reauthorizes at commit. A denied check happens before handler work when possible; a commit-time denial rolls back state, ledger and outbox together.
6. **Return an outcome, not an identity oracle.** Return only the selected boundary's non-identifying refusal or authorized result. Do not return a partial page, existence hint, hidden target, or stale state when authorization is missing. Action `AWAITING_APPROVAL`, `UNKNOWN` and other engine outcomes remain distinct from transfer/record parsing failures.

**Freshness and revocation:** Recheck host enrollment/trust, user or service membership, tenant/scope, exact operation, field/read grants and current mapping at each resolve/invoke and again before Action commit. Do not carry the original grant or use cached authority after restart. If host trust or authority is unavailable, refuse. A revocation applies at the next authorization gate observed; this document sets no numeric freshness SLA and does not claim cancellation of trusted Python already executing.

**Revision and replay:** Identity is stable while state changes. A state-dependent Action retains its issued revision and returns `STALE` rather than silently changing intent; an explicitly current-state read is a new authorized read of the same exact key/definition, not a definition-version fallback. Reusing a locator for an authorized read is allowed and is not an operation nonce. OMP callback IDs deduplicate only within their channel. Action idempotency is independent: same scoped `request_key` plus same canonical intent replays/reconciles; changed intent is `KEY_MISUSE`; after `UNKNOWN`, reconcile before another attempt.

### 7.4 Record/exchange versions, errors and typed Values (A2)

Keep these axes separate: stored-record version; selected transfer-envelope/API version; OMP protocol version; `DefinitionKey.version`; `instance_version`; exact artifact/manifest and dependency digests; and the Value codec revision. None substitutes for another. A host-selected boundary must version its own record and transfer semantics, reject missing/unknown/incompatible versions and malformed required fields before lookup, and never reinterpret an old OMP handle or ledger tuple as a durable identity. A breaking record change needs an explicit host-owned migration; preserve old pending records and pins or refuse before execution. No version number, public schema, compatibility window or fixed retention period is approved.

The durable locator alone contains no Value payload. Where a selected Function/Action boundary transfers typed values, use the exact pinned field/parameter contract and an explicitly versioned, lossless codec; `ValueCodec` is storage-bound, not a wire codec. A conservative synthetic candidate can use declared tags and canonical JSON-safe values: `str`, `bool` distinct from `int`; signed-64 `int` encoded as canonical decimal text; finite `Decimal` with exact pinned scale/unit; `MinorMoney` with exact minor units/currency/exponent; ISO Gregorian `date`; aware UTC instant at the supported precision; signed microsecond `timedelta`; and explicit `null` only for nullable fields. Reject `float`, `bytes`, arbitrary Python objects, unknown nominal `Value`, lossy coercion, rounding, unit conversion, unsupported scale, naive datetimes and unrecognized tags. This is a profile-specific test proposal, not an approved universal Value wire set.

Candidate failure classes are also not a stable API: malformed/tampered/unauthorized/wrong host/wrong type/tenant/scope → one non-identifying `REFUSED`; unsupported selected envelope version → `UNSUPPORTED_VERSION`; exact authorized target with mismatched required state revision → `STALE`; missing trust/provider/pin → generic `UNAVAILABLE` or `REFUSED`. Reveal `STALE` only after current authorization permits knowledge of that exact target. Keep internal audit reasons protected and separate from the public response; preserve Action outcomes (`COMMITTED`, `AWAITING_APPROVAL`, `DENIED`, `REJECTED`, `StalePlan`, `UNKNOWN`) rather than folding them into transport errors. D12-01/D12-03 still own public API/error/redaction decisions.

Restore and migration are host-owned. Restore only from a trusted backup, validate record integrity, namespace/issuer continuity, tombstones/revocations, operation pins and data mapping before reopening the resolver. Reconcile rollback-prone trust/revocation state against its authoritative source; quarantine a backup when lineage or revocation freshness cannot be established. Record-schema or store migration must preserve locator, exact target, scope semantics, observed revision, lineage and operation/artifact pins; verify source and destination independently and commit atomically. Do not rename/reuse keys, promote a newer definition, rewrite a revision, downgrade schema/audit or silently regenerate a locator. Missing, duplicate, corrupt or untrusted mappings refuse. D12-02/D12-06/T13 retain ownership of purge, retention and migration policy; no duration is set here.

### 7.5 Required decision vectors and independent oracles (A3–A4)

All rows below are future M2/M3 conformance or M4 loopback specifications, **not tests run here**. Use two independently authored domains—Procurement/Finance (`PurchaseOrder`, `ExpenseRequest`, and a concrete `Budget` target where needed) and Library (`BookReservation`, `InterlibraryLoan`)—with separate definitions, host configuration, grants, mappings and fixtures but the same generic resolver. Seed duplicate key text across different concrete types and tenants where the selected schema permits it. The consumer must not branch on domain/type to resolve a record.

| Vector | Setup / required result | Independent oracle / lane |
| --- | --- | --- |
| Persist, restart, authorized resolve | Host A authorizes a query, persists an exact target and operation pin, returns a locator, then exits. A fresh authorized host process resolves the same target after restart under new authority. | Separate read-only DB connection verifies definition identity/version, tenant/identity namespace, canonical key and pinned revision; the query projection is identical to the allowed row. SQLite file-backed M2, then clean installed M3 candidate. |
| Authorized host transfer | Send only the locator from issuer to an enrolled resolver in the configured audience; fresh host/user authority allows the exact resolve. | Record issuer/audience and protected audit reason are checked separately; two domain fixtures pass through the same host contract. |
| Wrong host, issuer, audience or revoked enrollment | Use an untrusted host, wrong audience, revoked/rotated credential or unavailable trust source. | Generic refusal before provider lookup; no row, count, handler call or state change; protected observer records the denial class only. |
| Wrong type, version, tenant or scope | Present a locator for a concrete target whose same key exists under another definition/tenant, request a different linked `ObjectRef[T]`, or use a grant outside the recorded target scope. | Refuse without retargeting or existence oracle; independent observer confirms all canary rows and counts are unchanged. |
| Malformed, tampered or replayed data | Alter record bytes/store fields, change locator/version, use an unsupported format, copy a raw claim map, serialized `VersionedRef`/HMAC, or replay an old `hlref_` in a new session. | Refuse before provider lookup or issued-ref creation; no handler, execution, ledger, write or outbox change. |
| Stale and lifecycle change | Advance target revision; retire/purge it; delete and recreate with a different row; or make the exact definition mapping unavailable. | State-sensitive Action returns authorized `STALE` or non-identifying refusal; missing/deleted/recreated/ambiguous target and missing exact pin refuse without `latest`; no action or partial state. |
| Revocation at each gate | Revoke membership/field/read permission after issue, before Function read, before Action invocation, and after planning but before Action commit. | Refuse at the next gate; Function returns no partial value, Action commits nothing, and separate observer verifies business row, revision, ledger and outbox unchanged. |
| Function/Action separation | Resolve through an exact read-only Function and a separately permissioned Action in each domain; try using read authority for mutation and a Function for write/Action access. | Function's declared read gate only; Action has distinct invoke/read/write/delegation/approval rights and commit reauthorization; no Function write port, no Action handler on denied preflight. |
| Lost Action response | Commit an Action, drop its reply, then reconcile/retry with the same scoped `request_key` and intent; reuse it with changed intent. | Same intent returns/reconciles the one result; changed intent is `KEY_MISUSE`; independent DB/ledger/outbox observer confirms one business execution and no blind rerun after `UNKNOWN`. |
| Restore and migration | Restore trusted backup and migrate record store version with full exact pins; repeat with corrupt, stale, untrusted, missing-tombstone, duplicate or incomplete backup. | Valid path preserves locator and target; invalid path remains quarantined/refused. Verify from independent source/destination snapshots and an external trust/revocation source; no default downgrade or data/schema/audit rewind. |
| Typed values | Round-trip permitted exact typed parameters/results; test bool/int confusion, int overflow, Decimal scale/unit, Money currency/exponent, invalid date/instant/duration, nullability and unknown tags. | Compare decoded logical values and canonical bytes at both ends; unsupported/coercive value refuses before Function/Action handler and leaves state unchanged. |

For every refusal, compare the public response across equivalent hidden/missing/wrong-scope targets and record the internal cause only in protected test audit. An independent read-only observer checks rows, revision, Action execution/ledger and outbox; a handler counter proves pre-handler refusals. Do not use the host's own response as the only state oracle, or count a static schema/metadata check as the consumer-behavior proof.

### 7.6 Reproducible implementation lanes (A5)

| Lane | Reproducible scenario | Required evidence / stop condition |
| --- | --- | --- |
| M2 — profile seam | A noninteractive harness provisions a disposable file-backed SQLite namespace and synthetic principals/hosts. Issuer A and resolver B have distinct stable host identities/credentials. Process A queries, persists the record and exact operation pin, transfers the locator through the selected host boundary (or performs the explicit authenticated host-owned import), then exits. Process B starts clean and resolves/invokes with fresh authority. Run positive and refusal vectors in both domains. | Record which topology was selected, candidate bytes/config, run ID, exact identity/pin, fixture digest, public response, protected audit class and independent DB/ledger/outbox snapshot. A shared Python object, copied file without authenticated import, or same-process registry does not count as transfer/restart. Missing artifact, trust, authority or codec is blocked/refused; no mock fallback. |
| M3 — installed candidate and compatibility | Install a trusted candidate non-editable outside the source checkout in separate B1/B2 environments, with separate issuer/resolver host configurations and a selected authenticated registry/transfer boundary. Repeat the process-separated cross-host resolve in both domains; exercise standard SQLite and FIELD remap with unchanged logical target. Keep a B1 pending workflow on its exact artifact closure while B2 is the new-request default; verify B1→B2→B1 without retargeting. | Verify trusted package/closure digest outside payload, imported origin, run identity, issuer/audience binding and separate observer state. Missing B1 artifact, unsupported record version or mapping drift refuses before handler; no `latest`, mock or backend fallback. PostgreSQL is optional only for a separately selected lane, not an M3 prerequisite. |
| M4 — real external OMP host | Use the operator-pinned OMP child, stdio protocol v2, observed allowlist and fresh per-callback authority. Exercise host-owned durable resolve after host restart/authorized-host transition; issue a new ephemeral OMP handle only after reauthorization. | Observe actual child protocol, host audit and independent state separately. No DSN/secret to child, no fake child/transcript, no durable reuse of `HostSession`/`hlref_`; stop if tools, host trust, exact pin or provider capability are absent. |

The harness is synthetic and host-owned; it does not request user setup, real credentials, production data or a production DSN. Teardown only the run's scratch resources. A missing prerequisite is `blocked`/`not evaluated`, never a green substitute.

### 7.7 A1–A5 contribution, owner boundaries and evidence status

| Acceptance | T09 contract and next proof |
| --- | --- |
| A1 — Trace/profile | Separates declared `ObjectRef[T]`, in-process `VersionedRef`, durable host record/locator, OMP session handle and OMP transport. Compares their issuer, identity, trust, audience and lifetime without implying a universal wire or runtime support. |
| A2 — Contract | Defines logical record fields, host-only issuance/persistence, authorized transfer/resolution, exact target/scope/versions/lineage, integrity/audience, Function/Action gates, lifecycle, restore, refusal classes and version axes; all API/encoding details remain candidates. |
| A3 — Shared contract/two domains | One type-generic record/resolver is exercised with separate Procurement/Finance and Library declarations, mappings, grants and fixtures; per-member concrete types/ref/Actions remain exact. |
| A4 — Fail closed/compatibility | §7.5 covers wrong host/audience/type/tenant/scope/version, tamper, stale/revoked, deletion/recreation, missing pin, restore/migration, OMP replay, Action retry and no-partial state. B1→B2→B1 uses T13's exact trusted artifact pins, never a moving default. |
| A5 — Runnable handoff | §7.6 binds M2 process-separated SQLite, M3 clean installed B1/B2 and two-domain fixtures, independent oracles and stop conditions; M4 owns the real selected OMP child boundary. Nothing here is represented as run evidence. |

**Remaining owner decisions:** D12-05 approves the durable exact-resolution outcome and the separate ephemeral OMP-handle lifetime. It does not approve a database schema, public/import API, token or record encoding, transport, crypto algorithm, host enrollment/rotation mechanism, fixed retention, stable error schema, universal Value codec, support matrix or production use. D12-01 owns stable API/profile; D12-03 owns concrete IAM/freshness/redaction; D12-06/T13 owns compatibility and retention; T11/D12-04 owns shared type semantics. SQLite is first profile, not a product ceiling; PostgreSQL is optional, not mandatory.

**Evidence status:** Source comparisons are static descriptions of the cited implementation and prior A1 inspection. The R1 PASS applies only to the old session-only candidate; it remains historical and is not evidence for this durable revision. All §7.5–§7.6 vectors are designed, not run. No runtime, restart, cross-host, external-consumer, production or release proof is claimed.

See [S12-T09-A2 evidence](../../../artifacts/sprint-12/tasks/S12-T09-A2.md), [Sprint 12 task and owner decision](../../sprint-plans/sprint-12.md#atomic-tasks), [A1–A5](../../sprint-plans/sprint-12.md#nghiem-thu-sprint-12--m1), [owner decision log](../../../.agents/memory/decisions.md#2026-12-03-adopt-owner-approved-durable-workflow-contracts), and [M2–M3 implementation guide](../../dev/m2-m3-implementation-guide.md).

## 8. Tự đối chiếu, non-claims và liên kết


**Non-claims**

- Không đánh PASS cho runtime, production hay release; không có fixture nào trong tài liệu này được chạy để tạo bằng chứng mới.
- Không tuyên bố public wire, codec versioned, chữ ký, error redaction đầy đủ, property-level access hay traversal `navigable` thành công. SQLite từ chối traversal là hồi quy an toàn, không thay ca resolve có grant.
- Không đổi [profile](product-scope-profile.md), [đối chứng](adapter-contrast.md), [mô hình tin cậy](trust-model.md), [identity](instance-identity.md), [chất lượng](quality-compatibility-policy.md) hay status của [kế hoạch](../../sprint-plans/sprint-7.md) đã bàn giao.

**Liên kết**

- [Ma trận C01–C12](../../product-readiness.md#ma-tran-core-ontology) · [Kế hoạch hiện hành](../../sprint-plans/sprint-7.md) · [Bản gốc §20](../../research/init.md#L1777-L1955)
- [Author §2.2–2.3](developer-contract.md#22-objecttype-value-link) · [Consumer §2.3](consumer-contract.md#23-từ-row-sang-invoke) · [Object model](object-model.md) · [Instance identity](instance-identity.md) · [Trust model](trust-model.md) · [Quality policy](quality-compatibility-policy.md)
- [Query](../../../src/codology/read/query.py) · [Engine](../../../src/codology/engine.py) · [Adapter](../../../src/codology/adapters/sqlite/provider.py) · [Primitives](../../../src/codology/declarations/primitives.py) · [Ledger](../../../src/codology/ledger.py)
- [Invoke tests](../../../tests/test_invoke.py) · [Linking tests](../../../tests/test_linking.py) · Worker record: [C07](../../../artifacts/sprint-7/s7-t12-worker.md)
