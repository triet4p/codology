# Sprint 29 — Tiếp tục công việc qua restart và host khác mà không đổi đích

## Mục tiêu và trạng thái

**Hoàn tất theo profile SQLite lab và candidate đã kiểm.** Buyer tiếp tục duyệt đơn và thủ thư trả sách qua locator, session mới và host đã enroll trong cùng namespace/trust. [Review installed](../../artifacts/sprint-29/reviews/S29-T05-C1-R1.md) ghi các nhánh và ô chưa kiểm; không đóng M2/M3.

**Căn cứ:** [W1](../m2-closure-matrix.md#workflow), [ObjectRef T09](../official/design/object-ref.md#s12-t09), [S19](sprint-19.md) (candidate fast path), [S21](sprint-21.md) (candidate approval/resume) đã có Procurement–Finance layout chuẩn với durable `Budget`, `PurchaseOrder` đọc mới. Không suy write remap, Library hay mọi nhánh từ đó. S27 cung cấp Loan thực; dùng S28 cho hành trình Finance nếu thuộc exact baseline đã chọn, không đổi hợp đồng freshness của S28.

## Phạm vi và tiêu chí nghiệm thu đề xuất

Đề xuất: Procurement giữ durable `Budget` và đường `ApprovePurchaseOrder` commit ngay hoặc approval/resume; Library phát durable locator cho concrete Loan từ lượt mượn S27, gọi `ReturnLoan` để chuyển đang mượn sang đã trả (không purge/retarget Book), commit ngay. Owner chốt action/input, guards và binding matrix tại T01. Test cả restart tại host được cấu hình và host resolver khác đã enroll trong **cùng namespace/trust**, không chuyển store tùy ý.

**Quyết định owner:** Dùng một graph Procurement thống nhất dựa trên S28, bổ sung approval/resume và giữ freshness cho cả fast lẫn approval; host suy `amount_minor` từ PO đọc mới. `ReturnLoan` chỉ đọc/ghi Loan, chuyển `LENT` → `RETURNED`, giữ FK và history; Book retire không chặn trả, Loan không retire, không effect. Locator Loan ghim operation và revision exact.

| ID | Kết quả cần quan sát |
| --- | --- |
| **A1 · Trả sách trên đúng Loan** | Từ Loan đang mượn S27, Action có quyền kết thúc đúng lượt mượn và giữ history/FK nhất quán. Stale, sai state, field grant bị thu hoặc cùng key ngoài tenant không đổi row/revision/ledger; typed read của Loan xác nhận state mới qua quyền riêng. |
| **A2 · Tiếp tục đúng identity và pin** | Sau issuer exit, consumer chỉ chuyển opaque locator; session cũ hết giá trị. Resolver mới xác thực subject/enrollment, kiểm issuer/audience, integrity, exact definition/type/key, revision theo operation và operation pin trước dispatch. Sau resolve, fresh local ref bind tới Action exact. Phải từ chối khi sai tenant/scope/type/audience, stale, record bị đổi, thiếu pin, enrollment thiếu hoặc bị thu, hoặc quyền bị thu. Observer độc lập so locator/target/pin; không mint thay hoặc trả đường dự phòng. |
| **A3 · Fast và approval qua binding thật** | Trên hai layout của mỗi miền, bằng chính app/declared plans: Library Return và Procurement fast commit đúng một lần, cùng row/revision/ledger và intent nếu Action sinh effect. Procurement approval trên cả hai layout ghi pending với exact retained closure nhưng không đổi nghiệp vụ lúc chờ; resume bằng fresh requester/approver sau restart/host transition đạt đúng state và live commit reauth. Revoke sát commit, wrong storage/remapped FK hoặc changed closure từ chối ở seam tương ứng, không partial commit. Replay đúng pin/intent không rerun. |
| **A4 · Kết quả installed có thể đối chiếu** | Một wheel exact, một install mỗi candidate/run, cùng app bytes cho hai layout của từng miền; chạy A1–A3 với SQLite file-backed. Tối thiểu mỗi miền × layout có happy restart và cross-host đã enroll; cả hai đường Procurement có ca happy/deny, refusal vectors đặt theo biên mà chúng kiểm thay vì nhân mọi fault với mọi mode. Manifest/map và observer độc lập đối chiếu expected/observed; ghi rõ ô không kiểm. |

## Atomic tasks

Theo [quy ước chung](../PLAN.md#quy-uoc-s27-s32) và [`AGENTS.md`](../../AGENTS.md).

| ID · Một concern | Đầu ra/kiểm tập trung | Phụ thuộc · Route đề xuất |
| --- | --- | --- |
| [x] **S29-T01 · Chốt workflow durable sẽ claim** | Chốt locator target, exact Action/binding, restart/cross-host, revision/grants và bảng case theo miền; xác nhận chưa gán approval Library hay nhiều locator. | S27, S28 và S19/S21; owner đã chốt · Light |
| [x] **S29-T02 · Kết thúc lượt mượn bằng Action concrete** | A1 qua cổng Action/typed read, bắt đầu từ Loan thật S27 và không thay semantics retirement. [Review](../../artifacts/sprint-29/reviews/S29-T02-C1-R1.md) · `43ca8f5`. | T01 + S27 · Full |
| [x] **S29-T03 · Nối locator exact của Library vào Action** | A2 cho Return: nối issuer/resolver chung, tương thích enrollment và revision, chứng minh refusal trước dispatch cho locator/pin sai. [Review](../../artifacts/sprint-29/reviews/S29-T03-C1-R1.md) · `46b86c6`. | T02 · Full |
| [x] **S29-T04 · Nối durable write vào FIELD remap Procurement** | Bind Budget locator, PO/read, write, revision/enlistment và retained closure vào đúng file/schema; positive/negative fast lẫn approval ở A3. [Review](../../artifacts/sprint-29/reviews/S29-T04-C1-R1.md) · `26f3477`. | T01 + S21; mang thay đổi S28 vào exact binding được claim · Full |
| [x] **S29-T05 · Chứng minh hai miền qua process boundary trên wheel** | A3–A4 cho matrix đã chốt, dùng cùng đường admit/staging, observer đọc riêng locator store và business/ledger. [Review](../../artifacts/sprint-29/reviews/S29-T05-C1-R1.md) · stack tới `dc459d7`. | T03–T04 · Light + review bằng chứng |

**Ngoài sprint:** durable locator cho `PurchaseOrder`, nhiều locators trong một input, approval Library, cross-namespace, public wire và B1/B2. Đây là phạm vi đề xuất, không là quyền hoãn một yêu cầu đã duyệt; nếu profile closure đòi trường hợp ngoài trên, giữ ô mở và phân xử trong [S32](sprint-32.md). Mất ACK, recovery và receiver receipt sẽ kiểm theo profile vận hành S32, không lấy replay riêng của sprint này làm proof vận hành.
