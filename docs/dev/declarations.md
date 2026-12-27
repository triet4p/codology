# Khai báo cấu trúc và hành vi

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Cách khai báo `ObjectType`/`Value`/`Link`/`Module` và `Action`/`Function`/governance từ README trước.

## Khai báo cấu trúc

```python
from decimal import Decimal

from codology.declarations import Link, Module, ObjectRef, ObjectType, Value


class Money(Value):
    amount: Decimal
    currency: str


class Budget(ObjectType):
    identity = "finance.budget"
    version = "1.0.0"
    keyType = "B"
    limit: Money
    reserved: Money


class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"
    budget = Link[Budget, "one", "navigable", "optional"]


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder,)


order_ref = ObjectRef[PurchaseOrder]
```

Identity và version phải được khai báo tường minh, không suy từ tên class. Identity là chuỗi tường minh khác rỗng; không có grammar bắt buộc hay quy tắc tiền tố theo module. Owner được lấy từ metadata của nhóm `ModuleDeclarations`, và reference liên module chỉ hợp lệ khi đích nằm trong `exports` của owner; export so theo identity, không theo class Python. Class khai báo và các collection đầu vào (`exports`, `links`, annotation) được sao chép và đóng băng lúc tạo; sửa chúng sau đó không làm đổi declaration. `exports` là ranh giới sở hữu, không phải quyền truy cập; việc kiểm tra reference liên module được thực hiện ở pha Link. Đổi tên class, file hay bảng/cột vật lý không đổi identity, version hay key tra cứu; xem [hợp đồng definition identity](../../docs/official/design/definition-identity.md).

## Interface structural và `implements`

`Interface` là definition versioned chỉ pin shape field; nó không có `keyType`, `links`, method, handler, permission hay grant và không phải target hợp lệ của `Link`/`ObjectRef`. `Field(...)` pin exact logical type, `required`, `nullable` và `unit` (chuỗi do workload chọn; `utc` cho UTC instant). Không có default, coercion hay suy từ Python base/mixin.

```python
from datetime import datetime

from codology.declarations import Field, Interface, ObjectType


class Reviewable(Interface):
    identity = "workflow.reviewable"
    version = "1.0.0"
    status = Field(str, required=True, nullable=False)
    submitted_at = Field(datetime, required=True, nullable=False, unit="utc")


class ExpenseRequest(ObjectType):
    identity = "finance.expense_request"
    version = "1.0.0"
    keyType = "EX"
    implements = (Reviewable,)  # hoặc "workflow.reviewable@1.0.0"
    status = Field(str, required=True, nullable=False)
    submitted_at = Field(datetime, required=True, nullable=False, unit="utc")
    cost_center: str  # extra field, không tự vào shared projection
```

`implements` phải khai tường minh trên `ObjectType` và pin đúng identity/version của Interface; class cùng shape, base Python, mixin hay type được deploy thêm không tạo conformance. Ở pha Link, reference phải resolve và nằm trong `exports` của owner khi khác module, rồi từng field của Interface được so với `Field(...)` của concrete type: thiếu hoặc lệch type, requiredness, nullability, unit, hoặc field trùng tên với `Link` đều bị từ chối trước khi publish snapshot. Extra field vẫn hợp lệ nhưng không tự trở thành field chung. Interface không kế thừa hành vi hay quyền của implementer và ngược lại; hai `ObjectType` có thể implement cùng một Interface version mà không chia sẻ handler hay grant.

## Composition membership chính xác

`Composition` là definition versioned có identity/version và owner/export riêng; nó pin đúng một `Interface` và một tập `members` tường minh, không rỗng. Không có membership tự quét từ `implements`, Python base/MRO, tên class, deployment hay field trùng tên.

```python
from codology.declarations import Composition, Module


class Inbox(Composition):
    identity = "approval.inbox"
    version = "1.0.0"
    contract = Reviewable  # hoặc "workflow.reviewable@1.0.0"
    members = (PurchaseOrder, ExpenseRequest)  # hoặc từng identity@version


class Approvals(Module):
    identity = "approvals"
    version = "1.0.0"
    exports = (Inbox,)
```

Mỗi member phải khai `implements` đúng identity/version của Interface đã pin; type cùng shape nhưng không khai implements hoặc chỉ được deploy thêm vẫn nằm ngoài tập. Ở pha Link, contract và từng member phải resolve, đúng kind/version, nằm trong `exports` của owner khi khác module, không trùng DefinitionKey và không rỗng; nếu không, dừng trước snapshot. Snapshot publish cạnh `implements`, `contract`, `member` và `composition.fingerprint`: `sha256` của exact Composition key, Interface key và các member key đã sort, không gồm tên Python, mapping, dữ liệu hay grant. Đổi thứ tự khai giữ nguyên fingerprint; thêm/bớt/đổi version member tạo membership và revision khác. Composition không mang grant, query, mapping hay dữ liệu row.

## Dependency Composition của Function

`Function` có thể khai một `dependency` duy nhất, pin đúng một `Composition` theo class đã load hoặc chuỗi `identity@version`. Ở pha Link, reference phải resolve, đúng kind `Composition`, đúng version và nằm trong `exports` của owner khi khác module; snapshot ghi chính xác một cạnh `dependency` tới Composition đó. Cạnh này **không** sinh `reads`/`writes` trên từng member, không cấp quyền đọc row và không gọi query.

```python
from codology.declarations import Function, Module


class PendingReviewInbox(Function):
    identity = "consumer.pending_review_inbox"
    version = "1.0.0"
    result = str
    permission = "inbox.read"
    dependency = ApprovalInbox  # hoặc "approval.inbox@1.0.0"

    def handler(self, ctx) -> None: ...
```

`Link[...]`, `ObjectRef[...]`, `reads`/`writes` và annotation tham số handler vẫn chỉ nhận `ObjectType`; khai `Interface` hay `Composition` ở những chỗ đó bị từ chối. Function khai sai kind/version, dependency không resolve/không export hoặc handler có tham số contract dừng ở Link, không publish snapshot và không chạy handler. Ranh giới này mới là pin tĩnh; query và Function runtime thuộc các bước sau.

## Khai báo hành vi và governance
Hợp đồng reader/export của các fact này, kind/edge exact và predicate AST có kiểu nằm trong [Hồ sơ IR hành vi](behavior-ir-profile.md); đây là metadata tĩnh, không phải quyết định quyền hay hành vi runtime.

`Action` khai báo `params` (annotation có kiểu), `reads`, `writes`, `permission` và `handler(self, ctx, ...)`; `Function` là view chỉ đọc có `result`, `reads` và `permission` riêng cho quyền gọi, được publish cùng cờ `exported` trong snapshot, chạy qua `call_function()` với input/output đã pin theo codec D1; handler đọc query/ref/traversal qua `FunctionContext` đúng dependency đã khai báo, field/edge grant live và session đóng cả khi lỗi hoặc cancel. Các nấc sau chỉ **thêm** thuộc tính: `calls` và `commitRequirement = CommitRequirement.ATOMIC` (liên module), rồi `approval` và `effects` (duyệt có điều kiện, effect sau commit). `Effect` khai `payload` (một `Value`) và `dedupKey` tùy chọn.

```python
from codology.declarations import (
    Action,
    Approval,
    Effect,
    ObjectRef,
    Param,
    Value,
)


class OrderApprovedPayload(Value):
    order: ObjectRef[PurchaseOrder]
    approved_amount: Money


class NotifyWarehouseOrderApproved(Effect):
    identity = "procurement.warehouse_order_approved"
    version = "1.0.0"
    payload = OrderApprovedPayload
    dedupKey = ("order",)


class ApprovePurchaseOrder(Action):
    identity = "procurement.approve_purchase_order"
    version = "1.0.0"
    order: ObjectRef[PurchaseOrder]
    reason: str
    reads = (PurchaseOrder,)
    writes = (PurchaseOrder,)
    permission = "purchase_order.approve"

    def handler(self, ctx, order: PurchaseOrder, reason: str) -> None: ...


approval = Approval.conditional(
    when=Param("order").normalized_amount >= 100_000,
    role="finance_director",
    self_approval=False,
)
```

`when` chỉ nhận predicate cấu trúc: so sánh `>`, `>=`, `<`, `<=`, `==`, `!=` và `all_of`/`any_of`/`not_` (hoặc `.and_`/`.or_`/`.not_`). Lambda, phép toán số học và method call bị từ chối ngay lúc khai báo, kèm tên biểu thức không được hỗ trợ. `>` và `>=` là hai toán tử khác nhau trong predicate. Khai báo không đánh giá predicate trên dữ liệu thật, không gọi handler và không giao effect.

Bề mặt kiểm tra tĩnh và preflight host cho author nằm ở [validate declaration và preflight](author-validation.md): một lệnh tuần tự Load → Link → Snapshot không DB, diagnostics gắn pha, và preflight opt-in do host cung cấp backend scope.
