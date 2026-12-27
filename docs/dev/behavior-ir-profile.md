# Hồ sơ IR hành vi

[← Tài liệu developer](README.md) · [Hồ sơ IR cấu trúc](structural-ir-profile.md) · [Sổ đối chiếu mô hình và IR](../next-roadmap/semantic-model-and-ir.md) · [Khai báo](declarations.md)

**Trạng thái:** đặc tả cho phần mở rộng hành vi `org.codology.behavior/1` trên `codology.ir.minimal/2`. Python `export_behavior_ir()` xuất Function và Action đã Link; Action hiện xuất `approval: null` và `effects: []`, còn approval expression và Effect edges/records fail closed. Reader behavior-aware chưa được hỗ trợ. Đây là hợp đồng metadata tĩnh, không phải tuyên bố profile đã phát hành; exporter không diễn giải lại `/1` lịch sử hoặc đổi encoding của structural `/2`.

## 1. Nguồn ngữ nghĩa và phiên bản được hỗ trợ

Nguồn duy nhất là khai báo đã Load/Link. Dùng identity/version/owner từ Load và target kind, exact target revision, visibility cùng handler-contract facts từ kết quả Link. Link kiểm handler signature nhưng chỉ inspect, không gọi handler. Không suy metadata từ thân handler, tên class, import path, docstring, Python `__qualname__`, hoặc quy ước ngầm.

| Thành phần | Hợp đồng được chấp nhận |
|---|---|
| Structural base | `irFormat: "codology.ir.minimal/2"` theo [hồ sơ structural](structural-ir-profile.md) |
| Behavior extension | key namespaced chính xác `org.codology.behavior/1` trong root `extensions` |
| Definition kinds | `Function`, `Action`, `Effect`; các record và edge schema dưới đây thuộc extension `/1` |
| Profile cũ / tương lai | `/1` không mang behavior; extension version khác `/1` không tương thích với reader `/1`. Không thử version gần nhất, không nâng nhãn, không fallback. |

`org.codology.behavior/1` là extension tường minh của structural document, không phải field core mới, cũng không phải `irFormat` mới. Reader chỉ hiểu structural `/2` được bỏ qua extension này như quy tắc `extensions` đã chốt; reader được hỏi về metadata hành vi phải nhận đúng extension `/1`. Nếu thiếu extension, query hành vi trả lỗi profile/metadata không hỗ trợ, không trả catalog rỗng. Catalog rỗng chỉ hợp lệ khi extension có mặt và ba collection rỗng.

## 2. Bao extension, kind và edge schema

Giá trị extension là object đóng, bắt buộc đủ bốn array: `behaviorExports`, `functions`, `actions`, `effects`; array rỗng có nghĩa là không có member tương ứng trong phạm vi IR. `behaviorExports` là set exact ref của mọi Function/Action/Effect mà Module owner đã export trong các module nằm trong document; mỗi ref phải có đúng một behavior record và owner khớp. Unknown property ở extension hoặc record, missing field, sai discriminator, duplicate record/edge và ref thiếu/sai kind/sai revision đều là lỗi. Không có default ngầm; field nullable phải xuất hiện tường minh với `null`.

Mọi record có `identity`, `version`, `kind`, `owner` và chỉ các field nêu trong bảng. `owner` là cặp `{identity, version}` của Module đã có trong structural `/2`; không suy từ package. Mỗi reference edge là `{kind, identity, version}` và phải trỏ đúng definition đã link trong structural closure, không `latest` hoặc identity-only target. Structural targets tuân export visibility trong structural `/2`; behavior targets liên module phải có trong `behaviorExports` và owner khớp.

| Record kind | Field bắt buộc ngoài định danh/owner | Ý nghĩa |
|---|---|---|
| `Function` | `params`, `result`, `reads`, `calls`, `permission`, `dependency` | `params` là array tham số có thứ tự; `reads` là set ref `ObjectType`; `calls` là set ref `Function` hoặc `Action`; `dependency` là ref `Composition` hoặc `null`. Không có `writes`, `approval` hay `effects`. |
| `Action` | `params`, `reads`, `writes`, `calls`, `permission`, `commitRequirement`, `approval`, `effects` | `reads`/`writes` là set ref `ObjectType`; `calls` là set ref `Function` hoặc `Action`; `effects` là set ref `Effect`; `commitRequirement` là `"ATOMIC"` hoặc `null`; `approval` là expression record hoặc `null`. |
| `Effect` | `payload`, `dedupKey` | `payload` là ref `Value`; `dedupKey` là dãy tên field trực tiếp của payload (có thể rỗng), giữ nguyên thứ tự. Effect không có permission hay execution/delivery record. |

`params` là array `{name, type}` theo đúng thứ tự declaration đã được Link đối chiếu với thứ tự tham số handler. Tên lặp bị từ chối. `type` là closed descriptor:

- `{"kind":"scalar","name":"bool"|"bytes"|"float"|"int"|"str"}`;
- `{"kind":"valueRef","target":{"kind":"Value","identity":"…","version":"…"}}` cho Value đã định danh;
- `{"kind":"objectRef","target":{"kind":"ObjectType","identity":"…","version":"…"}}` cho annotation `ObjectRef[T]`;
- `{"kind":"objectType","target":{"kind":"ObjectType","identity":"…","version":"…"}}` cho result trực tiếp có kiểu ObjectType.

Function `result` dùng scalar, `valueRef` hoặc `objectType`; không có `any`, `string` fallback hay opaque annotation. Một loại annotation/type chưa được biểu diễn bởi schema này làm xuất/đọc thất bại cho definition đó cho tới khi có extension version mới. Param descriptor, result, payload và mọi edge phải khớp kind/revision trong structural graph; Link là nguồn resolved target, không tự resolve lại một chuỗi dễ nhập nhằng.

`permission` là chuỗi label không rỗng, xuất đúng như khai báo. Nó không phải `Permission` definition, principal, role binding hay grant. `role` bên trong approval cũng chỉ là label. `dependency` chỉ ghi Composition được Function ghim; không thay thế query hoặc xác minh dữ liệu Composition đang sống.

## 3. Biểu thức Approval là dữ liệu, không phải mã

Approval xuất `role`, `selfApproval` boolean bắt buộc và `when` dưới dạng AST JSON đóng. Không lưu source text, lambda, callable, bytecode, Python expression hoặc chuỗi có thể eval. Grammar `/1`:

```json
{
  "role": "finance_director",
  "selfApproval": false,
  "when": {
    "op": "all",
    "parts": [
      {
        "op": "compare",
        "operator": ">=",
        "left": {"kind": "field", "parameter": "order", "path": ["amount"]},
        "right": {"kind": "literal", "type": {"kind": "scalar", "name": "int"}, "value": 100000}
      },
      {
        "op": "compare",
        "operator": "!=",
        "left": {"kind": "field", "parameter": "reason", "path": []},
        "right": {"kind": "literal", "type": {"kind": "scalar", "name": "str"}, "value": ""}
      }
    ]
  }
}
```

Fragment này thể hiện cùng predicate shape với `examples/conditional_approval/declarations.py`; nó không phải tài liệu IR đầy đủ. Node tags và fields là chính xác:

- `compare`: `op`, `operator`, `left`, `right`; `operator` chỉ `>`, `>=`, `<`, `<=`, `==`, `!=`. `left` luôn là field path; `right` là field path hoặc literal.
- `all` / `any`: `op`, `parts`; `parts` có ít nhất hai predicate. `not`: `op`, `operand`.
- field: `kind: "field"`, exact declared `parameter`, `path` là dãy segment tên field; dãy rỗng chỉ chính parameter. Resolve từng segment case-sensitive qua fields đã khai báo của `ObjectType`, named `Value` hoặc inline Value trong structural `/2`; không đi qua `Link` hay tên field không tồn tại.
- literal: `kind: "literal"`, scalar `type`, JSON scalar `value`. Reader xác định kiểu số theo giá trị JSON, không theo loại token viết (`int` hay `float`): `bool` chỉ nhận boolean và không bao giờ là số; `int` nhận mọi JSON number có giá trị nguyên trong safe integer range `[-9007199254740991, 9007199254740991]`; `float` nhận mọi JSON number ánh xạ thành IEEE-754 binary64 hữu hạn, chuẩn hóa thành float và chuẩn hóa cả `-0`/`+0` thành `0`; `str` chỉ nhận string. Type tag của literal vẫn phải khớp exact scalar type của field, không coercion giữa `int` và `float`. Bytes, null, array, object, số nguyên ngoài safe range và số không thể biểu diễn hữu hạn bị từ chối.

Khi Link/export kiểm predicate, parameter root phải có trong `params`, field path phải resolve đầy đủ, và literal/field phải có cùng exact scalar type. Chỉ `int`/`float` cho ordered operators; `==`/`!=` cho scalar cùng type. Không chuyển kiểu giữa scalar type, không đoán type từ literal, không mặc định path trống thành field nào khác. Reader áp dụng các quy tắc giá trị trên cho cả token số JCS do exporter tạo và cách viết số JSON hợp lệ khác. Presence/nullability của dữ liệu thực không được xác nhận ở đây; runtime/host quyết định cách xử lý giá trị sống.

## 4. Set, sequence và canonical order

`behaviorExports` và các definition arrays (`functions`, `actions`, `effects`) là set keyed bởi `(kind, identity, version)`. `reads`, `writes`, `calls`, `effects` là set direct-edge theo exact target `(kind, identity, version)`; duplicate bị từ chối. Chúng không biểu diễn thứ tự thực thi, số lần gọi, transitive reads/writes hay thứ tự giao effect. Query phải giữ edge kinds riêng; không gộp Action root có `writes: []` với tác động write của child.

`params`, `approval.when` `all`/`any` children, `FieldRef.path` và `Effect.dedupKey` là sequences có nghĩa. Giữ nguyên thứ tự và không sort/flatten/reassociate expression tree; `>` và `>=`, `all` và `any`, hay hoán vị children vẫn là những cấu trúc khác nhau trong oracle. `params` giữ handler signature order; `dedupKey` giữ thứ tự composite key. Các set arrays canonical-sort theo tuple target key (hoặc definition key) trước khi serialize; không reorder sequence. JSON object key order không mang nghĩa. Một exporter khác phải tạo cùng canonical bytes cho cùng linked metadata theo JCS và các thứ tự trên. Dạng token số không tạo kiểu riêng cho reader: JCS có thể viết float `1.0` thành `1`, `1e20` thành `100000000000000000000` và `-0.0` thành `0`, vẫn giữ literal `type` là `float`. Reader xử lý cùng giá trị số như nhau dù JSON đầu vào dùng một cách viết hợp lệ không canonical; float được chuẩn hóa thành binary64 hữu hạn, còn int phải nguyên và nằm trong safe range. Quy tắc này thay thế việc từ chối literal chỉ vì token int/float không khớp từ vựng với scalar tag; boolean vẫn không phải số.

## 5. Fail-closed, diagnostics và extension safety

Behavior-aware reader từ chối toàn bộ behavior extension khi gặp field/kind/operator chưa biết, missing mandatory fact, null ở field không nullable, malformed expression, invalid literal/path, duplicate set member, unresolved reference, wrong target kind/version hoặc unsupported descriptor. Không bỏ node lạ, dùng defaults, ép thành string/any, xóa cạnh, hoặc trả một catalog thiếu phần. Sai field ở extension có JSON Pointer vào extension member; sai reference/edge gắn owner definition và expected/actual khi có.

Không biết extension `org.codology.behavior/1` vẫn có thể an toàn cho structural-only reader vì nó bổ sung facts hành vi nhưng không đổi structural identity/kind/owner/export, field shape hay structural edge. Không vì vậy mà một behavior-aware reader được bỏ qua field lạ bên trong extension: dữ liệu đó là core của schema behavior `/1`. Unknown extension namespace khác vẫn theo [quy tắc extension structural](structural-ir-profile.md#6-extension-an-toàn-và-diagnostics); nếu cần để đánh giá tính hợp lệ hành vi thì không còn ignorable, cần version mới.

`approval: null`, `dependency: null`, `commitRequirement: null`, empty arrays và empty `dedupKey` đều là facts tường minh; missing field không tương đương với bất kỳ trạng thái nào trên. Nếu snapshot thiếu metadata bắt buộc hoặc không có exact Link target, exporter phải lấy fact từ linked model khi fact đó có trong model, nếu không thì báo lỗi; không suy ra từ body handler hay tự tắt visibility check.

## 6. Metadata tĩnh không phải quyền hay thực thi

IR chỉ mô tả chữ ký, result, direct graph edges, declared permission label, approval predicate structure, role label, self-approval flag, commit requirement khai báo, effect payload type và dedup fields. Nó không chạy/evaluate Function, Action hay approval; không sinh intent, ledger entry, receipt, DB access hoặc transaction; không chứng minh `ATOMIC` được backend thực hiện; không đọc session/principal/grant hiện hành; không cấp quyền vì principal tự mang role/permission string. Host/provider vẫn xác thực session, grant, scope, current data, approval state, transactional ability, execution và kết quả hiển thị.

**Bằng chứng regression cho ranh giới tĩnh:** exporter Python được thử với Function/Action handler dạng raising spy, cả khi xuất thành công và khi call target sai kind; reader Python/Rust/TypeScript từ chối field thực thi, credential, session, grant, connection, config-secret, intent, execution, ledger và receipt ngoài schema đóng. Fixture JSON và IR do exporter sinh cũng được quét theo key allowlist của schema. Host counter-proof lấy permission label từ behavior IR rồi xác nhận host fixture vẫn từ chối khi thiếu grant, không gọi handler và không đổi business state, write observer, request ledger hay outbox; các test authorized-path hiện hữu tiếp tục là bằng chứng riêng cho hành vi được cấp quyền.

## 7. Sổ oracle cho Function, Action, Effect và governance

**Oracle độc lập:** mỗi reader dùng fixture JSON viết tay theo schema này, không dùng output exporter làm expected. Oracle là typed query result của fixture; mỗi đối chứng chỉ đổi một attribute so với fixture dương. Chạy cùng bytes và cùng mutation qua từng reader; mọi reader phải trả cùng fact hoặc phân loại lỗi tương đương. Phiên bản áp dụng cho mọi hàng dưới đây là structural `/2` + `org.codology.behavior/1` và exact referenced definition versions; profile `/1`, extension lạ và definition revision gần nhất đều không được thay thế.

| Hàng | Fact bắt buộc | Reader query / oracle dương | Đối chứng một thuộc tính và kết quả |
|---|---|---|---|
| Function | Exact identity/version/owner; ordered typed params; result; permission; `reads`, `calls`, exact nullable Composition dependency. | Lookup exact Function `replenishment.available_stock_shortage@1.0.0` phải trả `available_stock:int`, `target_stock:int` theo thứ tự, result `int`, permission `replenishment.available_stock_shortage.invoke`, reads/calls rỗng, dependency `null`. Fixture hand-authored từ linked declaration, không gọi handler. | Chỉ đổi `permission` thành `replenishment.available_stock_shortage.inspect`; cùng lookup phải trả đúng label mới, không giữ cache/giá trị cũ. Thiếu `result` hoặc permission là reject, không có default. |
| Action | Exact identity/version/owner; ordered params; direct reads/writes/calls; permission; commit requirement; approval/null; effect edges. | Lookup exact `replenishment.place_purchase_order_from_proposal@1.0.0` phải phân biệt direct `writes: []` với exact child call `replenishment.create_purchase_order@1.0.0`, giữ 3 reads, permission, `ATOMIC`, approval `null`, và Effect edge riêng. Fixture hand-authored từ linked declarations; không gọi Action. | Chỉ đổi version của `calls[0]` sang `1.1.0` khi revision đó không có trong structural closure: reject missing exact target, không retarget tới child revision gần nhất. |
| Effect | Exact identity/version/owner; exact Value payload ref; ordered dedup field sequence. | Lookup `replenishment.purchase_order_submission@1.0.0` trả payload `replenishment.purchase_order_submission_payload@1.0.0` và `dedupKey: ["local_order_key"]`; query chỉ mô tả shape, không enqueue. | Chỉ đổi `dedupKey[0]` từ `local_order_key` sang `request_key` (field hợp lệ khác của payload): query phải trả key mới; nếu chỉ đổi sang tên không có trong payload thì reject. |
| Approval | `role`, explicit `selfApproval`, non-executable AST, all operator nodes and exact typed operands/paths. | Lookup `procurement.approve_purchase_order@2.0.0` giữ role `finance_director`, `selfApproval: false`, root `all`, `order.amount >= int(100000)` và `reason != str("")`. Oracle là AST query, không phải kết quả duyệt. | Chỉ đổi `>=` thành `>`: AST query phải khác. Riêng các ca âm bắt buộc: operator chưa biết, path `order.missing`, hoặc literal tag `str` tại `order.amount` đều bị từ chối; không dump source hay mặc định toán hạng. |
| Permission và dependency governance | Explicit permission labels; approval role/self-approval facts; every direct typed edge and exact pinned Function dependency (or explicit null). Không có live authorization field. | Trên cùng fixture dương, truy vấn `permission`/`role` trả đúng literal; Function dependency query trả exact Composition ref. Oracle so sánh label/ref và xác nhận không có trường principal/grant/current decision trong record. | Đổi duy nhất permission hoặc role phải đổi đúng label trong query, không cấp grant. Đổi duy nhất dependency revision sang ref không có trong closure phải reject. Missing permission, role, `selfApproval` hoặc dependency field (dù giá trị kỳ vọng null) reject. |

Các oracle này đóng hợp đồng reader; chúng không tuyên bố dữ liệu hoặc quyền live, không thực hiện sample action và không thay các kiểm chứng biên host. Python xuất Function, Action, Effect và Approval AST metadata từ khai báo đã Link bằng `export_behavior_ir()`; Action `approval: null` vẫn được ghi rõ, còn non-null approval giữ nguyên cây, operator/order, typed literals, field paths, role và self-approval. Python `read_behavior_ir()`, Rust `BehaviorIrDocument::load_str()` và TypeScript `BehaviorIrDocument.parse()` trả catalog typed chỉ sau khi validate toàn bộ behavior extension `/1` cùng structural graph `/2`; cả ba giữ query exact identity/version/kind, không fallback và không import declaration hay chạy handler. Approval chỉ là metadata, không được đánh giá; permission và role label không phải live grants. Exporter không gọi handler, gửi Effect hay tạo intent/ledger/receipt.
