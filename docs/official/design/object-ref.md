# ObjectRef — Declared Target, Typed Runtime Handle and Resolution Boundary (C07)

*Đề xuất cho C07, **chưa được owner duyệt và không tạo bằng chứng runtime mới**. Tài liệu phân biệt `ObjectRef[T]` như target đã khai báo với handle runtime do row phát hành, làm rõ hai loại version cùng nằm trên handle, chọn in-process hay wire (kèm điều kiện), và quy định resolve/invoke kiểm live authority cùng lỗi không lộ tồn tại. Bằng chứng **Static/Local** được đọc từ source, test và [ma trận sản phẩm](../../product-readiness.md#ma-tran-core-ontology); mọi fixture ở §4 là đặc tả sẽ chạy ở conformance S8/runtime S9, không phải kết quả đã đạt.*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn không được gộp

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, chữ ký class hoặc source hiện có | Đã chạy đúng trên dữ liệu thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng trên backend, tenant, process hay codec khác |
| **Chưa chứng minh** | Không có bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S9/S10 | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T12-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu này tự chọn công nghệ hay ngưỡng số cho owner |

Ba nguyên tắc đọc bắt buộc:

1. **Target khai báo không phải handle runtime.** `ObjectRef[T]` là primitive M2, là *spec* của đích; handle mà consumer cầm là `VersionedRef` do `QueryRow.as_ref()` phát hành, và object đưa vào handler là `ResolvedObject` ([object model §4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới)). Cả ba cùng mang thông tin định danh nhưng không hoán đổi được cho nhau.
2. **Hai version trên handle khác nghĩa.** `DefinitionKey.version` là version contract M1; `instance_version` là revision của state M0. Không một trường nào là version của wire schema hay revision artifact. Xem [instance identity §2.4](instance-identity.md) và [quality policy §6](quality-compatibility-policy.md#6-phiên-bản-contract-data-và-artifact).
3. **Ref không cấp quyền.** Seal của ref là bằng chứng provenance nội tiến trình, không phải chữ ký hay grant. Mọi resolve/invoke vẫn kiểm principal, grant, definition, tenant/scope và revision hiện hành ([trust model §1](trust-model.md#1-cách-đọc-và-bốn-nguyên-tắc), [trust model §4.2](trust-model.md#42-query-và-metadata)).

### 1.2 Phạm vi C07 và phần giao task khác

**Trong phạm vi:** declared target; hình dạng handle runtime mang key và hai version; lựa chọn in-process/wire kèm điều kiện; đường `query → row → ref → resolve/invoke`; live re-authorization; lỗi không lộ tồn tại; ca sai type/scope/tenant, stale, tự dựng/tamper, mất quyền; round-trip và reject nếu công bố wire.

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
- Không tuyên bố ref có thể mang qua process, không tuyên bố seal là chữ ký, không tuyên bố error envelope đã versioned/redaction đầy đủ.
- Không tự duyệt `T12-D*`, không đổi status plan, không đánh PASS cho C07, F01/F03/F08 hay runtime/production/release.

## 2. Hiện trạng: target khai báo và handle runtime

<a id="current-runtime"></a>

### 2.1 `ObjectRef[T]` là target đã khai báo, không phải handle có key

[`ObjectRef`](../../../src/codology/declarations/primitives.py#L255-L268) là class có `target: object`, chấp nhận `ObjectRef[Target]`. Cùng bộ lọc [`_validate_target`](../../../src/codology/declarations/primitives.py#L206-L216) với `Link` chỉ nhận lớp con `ObjectType` hoặc chuỗi forward-reference khác rỗng; mọi giá trị khác bị `DeclarationError`. Ở pha Link, target phải phân giải được, khớp annotation handler và nằm trong `exports` của module sở hữu; [test_linking.py:260–319](../../../tests/test_linking.py#L260-L319) kiểm target sai, tham số trần `PurchaseOrder` và forward name không resolve (`ObjectRefMismatch`/`UnresolvedReference`). [Author §2.3](developer-contract.md#23-objectref-và-function) gọi `ObjectRef[T]` là tham chiếu có kiểu và từ chối tham số `str` trần vì mất khả năng kiểm tra.

Hệ quả quan trọng: chữ `T` trong `ObjectRef[T]`/`VersionedRef[T]` là gợi ý kiểu tĩnh của Python, **bị xóa khi chạy**. Runtime không dùng `isinstance(handle, T)` để quyết định type; nó so `DefinitionKey` của handle với target mà Link đã resolve (`ref_target(hint)`), rồi so lại với read set của action ([engine.py:627–638](../../../src/codology/engine.py#L627-L638), [engine.py:330–339](../../../src/codology/engine.py#L330-L339)). "Typed" ở đây nghĩa là target đã khai báo + kiểm `DefinitionKey` tại invoke, không phải instance của class Python `T`.

### 2.2 `VersionedRef`: handle runtime do row phát hành

| Bề mặt | Dữ liệu mang | Hành vi hiện trạng | Không phải |
| --- | --- | --- | --- |
| [`VersionedRef`](../../../src/codology/query.py#L158-L184) | `definition: DefinitionKey`, `key: str`, `instance_version: int`, `_seal` | Frozen/slots; chỉ `issue()` tạo được handle; constructor có seal sai → `ValueError`; key phải text, revision phải `int` | Chữ ký, grant hay bằng chứng row tồn tại |
| [`QueryRow.as_ref`](../../../src/codology/query.py#L187-L216) | Cùng bộ ba cộng `values` read-only | Chỉ row do adapter phát hành trong query đã authorize mới tạo ref; `as_ref` chép nguyên bộ ba | Raw row API cho handler |
| [`is_issued_ref`](../../../src/codology/query.py#L337-L341) | Kiểu chính xác `VersionedRef` + identity của `_ISSUE_TOKEN` | Tự dựng bằng constructor hoặc subclass bị từ chối; token nằm trong process | MAC/ký số/định danh ổn định qua process |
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

`_ISSUE_TOKEN` nằm trong cùng process và không phải chữ ký: mã Python có thể gọi `VersionedRef.issue`, nhưng vẫn phải qua grant, read set, tenant/scope và guard. Không được dùng ca tự dựng để tuyên bố "seal chặn mã độc"; xem [trust model §4.4](trust-model.md#44-handler-adapter-và-ctx-không-phải-sandbox).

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
| Tách runtime thật / đề xuất / owner choice | §1.1, §2.2, §5, non-claims dưới đây | Tuân thủ |

**Non-claims**

- Không đánh PASS cho runtime, production hay release; không có fixture nào trong tài liệu này được chạy để tạo bằng chứng mới.
- Không tuyên bố public wire, codec versioned, chữ ký, error redaction đầy đủ, property-level access hay traversal `navigable` thành công. SQLite từ chối traversal là hồi quy an toàn, không thay ca resolve có grant.
- Không đổi [profile](product-scope-profile.md), [đối chứng](adapter-contrast.md), [mô hình tin cậy](trust-model.md), [identity](instance-identity.md), [chất lượng](quality-compatibility-policy.md) hay status của [kế hoạch](../../sprint-plans/sprint-7.md) đã bàn giao.

**Liên kết**

- [Ma trận C01–C12](../../product-readiness.md#ma-tran-core-ontology) · [Kế hoạch hiện hành](../../sprint-plans/sprint-7.md) · [Bản gốc §20](../../research/init.md#L1777-L1955)
- [Author §2.2–2.3](developer-contract.md#22-objecttype-value-link) · [Consumer §2.3](consumer-contract.md#23-từ-row-sang-invoke) · [Object model](object-model.md) · [Instance identity](instance-identity.md) · [Trust model](trust-model.md) · [Quality policy](quality-compatibility-policy.md)
- [Query](../../../src/codology/query.py) · [Engine](../../../src/codology/engine.py) · [Adapter](../../../src/codology/adapter.py) · [Primitives](../../../src/codology/declarations/primitives.py) · [Ledger](../../../src/codology/ledger.py)
- [Invoke tests](../../../tests/test_invoke.py) · [Linking tests](../../../tests/test_linking.py) · Worker record: [C07](../../../artifacts/sprint-7/s7-t12-worker.md)
