# Sprint 28 — Duyệt đơn dựa trên hạn mức ngân sách còn hiệu lực

## Mục tiêu và trạng thái

**Đang thực hiện · contract T01 đã duyệt.** Procurement nhận quyết định dựa trên hạn mức Finance có nguồn xác định. Sau khi duyệt, phần đã giữ và số còn lại có thể đối chiếu đúng; nếu Finance đổi đầu vào giữa lúc tính và commit, kết quả cũ không được ghi. Dùng lại hành trình duyệt ngay/chờ duyệt.

[Lane L2](../m2-closure-matrix.md#lifecycle) và [metadata §6.2](../official/design/property-metadata-model.md#62-s12-owner-approved-writable-derived-contract) yêu cầu invariant, chưa có bằng chứng enforce. [`ReserveBudget`](../../examples/procurement_finance/runtime.py#L38-L78) tính `ceiling - reserved` hiện thời, không lưu derived value kèm provenance, và guard revision của Budget không chứng minh freshness của một nguồn khác. [S16](sprint-16.md) có live field-write, delegated reserve và commit/approval; dùng lại, không mở hệ policy hay UoW riêng. S27 không chặn thiết kế/kiểm tập trung này.

## Phạm vi và tiêu chí nghiệm thu đề xuất

**Chọn trước khi code:** T01 đề xuất `Budget.available_after_reservation` persisted (minor units cùng currency/scale), lấy từ một record hạn mức Finance có revision độc lập với Budget và số đã giữ sau reservation. Finance sở hữu nguồn và cập nhật qua đường host có quyền; chọn source/mapping co-located có thể kiểm version trong cùng transaction với ghi, provenance tối thiểu để kiểm lại, và quy tắc đọc fail-closed nếu công bố field này. Owner xác nhận tên/kiểu, canonical source, compute phase và policy read/write; không thay ngầm hợp đồng `ceiling` cũ, không giả lập nguồn bằng target revision hay tự đặt TTL.

**Quyết định T01:** Nguồn Finance riêng, revision độc lập, cùng SQLite file; Finance cập nhật qua Action có quyền. `available_after_reservation` là `MinorMoney` USD/2, tính trong `ReserveBudget`; lưu provenance gồm key, revision, ceiling và reserved sau ghi; guard nguồn trong cùng transaction. `Budget.ceiling` giữ legacy, không dùng quyết định. Resume giữ pin và yêu cầu duyệt lại khi nguồn material đổi. Không xuất derived qua projection/Function: auditor lab đối chiếu raw; đọc có freshness nguyên tử để sau. [Đề xuất và vector](../../artifacts/sprint-28/workers/S28-T01-A1.md) · [quyết định](../../.agents/memory/decisions.md#2026-12-09-keep-the-derived-budget-result-private-until-freshness-can-be-read-atomically).

| ID | Kết quả cần quan sát |
| --- | --- |
| **A1 · Quyết định và lưu kết quả đúng đơn vị** | Luồng duyệt với số tiền được cấp quyền và nguồn hiện hành đúng currency/scale: Action Finance tính kết quả, ghi reserved/derived/provenance và revision chính xác, cùng commit với đơn/ledger/outbox intent. Input thiếu/sai nguồn, sai currency/scale, overflow hoặc không đủ hạn mức không được coerced hay ghi dở. Quyền đọc không là quyền đặt derived hoặc sửa nguồn; requester không truyền derived như giá trị đáng tin. |
| **A2 · Không duyệt trên phép tính đã cũ** | Giữa plan và commit, thay revision của nguồn hợp lệ nhưng giữ nguyên revision Budget; guard nguồn từ chối trước ghi hoặc trong cùng transaction không có partial commit. Mất live field/delegation grant hoặc storage không thể enlist nguồn/guard cũng từ chối. Sau `AWAITING_APPROVAL`, resume tính lại bằng nguồn và quyền hiện hành với pin cũ; một ca hạn mức còn đủ duyệt đúng giá trị mới, một ca không còn đủ không sinh mutation/intent. |
| **A3 · Giá trị đọc có căn cứ** | Nếu field được serve theo quyết định T01, reader/Function có quyền thấy exact typed value và không thấy stale/corrupt provenance dưới dạng success; kiểm source đổi sau commit và field bị deny, không trả page một phần hay synthesize giá trị mới lúc đọc. Nếu owner chọn không serve field, chứng minh projection/Function không xuất field và auditor lab chỉ đối chiếu giá trị đã ghi qua oracle ngoài consumer. |
| **A4 · Quyết định lặp được trên candidate** | Cùng app trên SQLite chuẩn và FIELD remap có đổi cột nguồn/derived/provenance thật; wheel cài sạch chạy ít nhất một ca commit ngay, một ca nguồn đổi ở A2 và resume với giá trị nguồn mới; chạy tập trung A1–A3 đã chọn trước đó từ checkout. Observer lấy expected từ input/manifest, đọc source revision, raw value, Budget/PO revision, ledger và intent, không gọi hàm tính của sản phẩm. |

## Atomic tasks

Theo [quy ước chung](../PLAN.md#quy-uoc-s27-s32) và [`AGENTS.md`](../../AGENTS.md).

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S28-T01 · Chốt nghĩa số còn lại và nguồn thật** | Quyết định dependency có revision riêng, currency/scale, bên sửa, apply phase, provenance và read exposure; nêu vector race bằng barrier và expected từ fixture. | S16 + L2; owner xác nhận · Light |
| [x] **S28-T02 · Bind nguồn Finance đã xác thực** | Nối source/version/codec vào đúng SQLite file, tenant, capability và layout; kiểm source thiếu/sai, unit mismatch và drift. [Review](../../artifacts/sprint-28/reviews/S28-T02-C1-R1.md) · [checkpoint](../../artifacts/sprint-28/checkpoints/S28-T02-C1.md). | T01 · Full |
| [x] **S28-T03 · Tính derived trong quyết định reserve** | A1: exact value/provenance theo công thức và typed amount, authorized writer riêng; kiểm giá trị ở seam nghiệp vụ trước guard transaction. [Review](../../artifacts/sprint-28/reviews/S28-T03-C1-R2.md). | T02 · Light + review bằng chứng |
| [x] **S28-T04 · Enforce freshness tại lần commit ghi** | Nối guard nguồn vào atomic writes cho invoke/resume, live reauth; so A2 trong lost freshness, grant và enlistment cases. [Review](../../artifacts/sprint-28/reviews/S28-T04-C1-R1.md) · [checkpoint](../../artifacts/sprint-28/checkpoints/S28-T04-C1.md). | T02–T03 · Full |
| [x] **S28-T05 · Giữ biên đọc derived** | A3 theo lựa chọn T01, qua đúng typed read/Function đã cấp quyền; kiểm projection và refusal theo contract, không thêm freshness engine tổng quát. [Review](../../artifacts/sprint-28/reviews/S28-T05-C1-R1.md). | T04 · Light + review bằng chứng |
| [~] **S28-T06 · Chứng minh duyệt ngân sách trên wheel exact** | A4, chạy representative business paths trên hai layout, ghi cả vector không chạy và giới hạn. | T05 · Light + review bằng chứng |

**Ngoài sprint:** rule language tổng quát, FX, numeric TTL/SLA, remote source đa transaction, mọi kiểu Value, audit export và delivery thực. Một source không thể tham gia điều kiện commit giữ lane mở; target revision đúng không được dùng để thay thế.
