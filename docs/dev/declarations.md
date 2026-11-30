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

## Khai báo hành vi và governance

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
