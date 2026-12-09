# Đọc có quản trị: từ khai báo đến consumer

Ví dụ chạy được trên API công khai: author khai ba miền độc lập, host dựng authority/wiring thật, consumer chỉ gọi tool đã được host cho phép. Không SQL, không tự dựng principal hay grant ở phía consumer, không transport mới — consumer dùng chính cửa `HostToolCall`/`dispatch` đã có của host.

## Tái lập

Từ gốc repo:

```bash
uv run python -m examples.governed_read
uv run pytest -q tests/test_governed_read_example.py
```

Lệch chạy tạo file SQLite và authority riêng trong `.tmp/governed-read-*`, in bốn báo cáo: Library mapping gốc, Library mapping đổi vật lý, Clinic, và tuyến Procurement/Finance. `tests/test_governed_read_example.py` kiểm lại Library/Clinic bằng `tmp_path`; T12 process lane đối chiếu cả ba miền bằng observer độc lập. Cả hai miền giờ đều có layout `primary` và `remapped`; chế độ sau đổi tên bảng lẫn cột FK của đường đi, không chỉ giá trị hiển thị.

## Ai làm gì

| Vai trò | File | Trách nhiệm |
| --- | --- | --- |
| Author | `model.py` | `ObjectType` có `identity`/`version`, `Link` khai rõ cardinality/optionality/`navigable`, `Module.exports`, `Function` có `permission`, `reads` và handler chỉ đọc qua `ctx.query()/resolve()/traverse()` |
| Host | `mapping.py`, `wiring.py`, `book_creation.py`, `book_creation_admission.py`, `book_mapping.py`, `book_creation_write.py`, `loan_creation.py`, `loan_creation_admission.py`, `loan_mapping.py`, `loan_creation_write.py`, `loan_link_mapping.py`, `loan_lending.py` | DDL/FK/unique, `ResourceBinding`/`LinkBinding`, `prove_link_mapping`, authority store + session registry, grant đúng tuple, toolset và limits; `book_creation.py` chuẩn hóa input tạo `Book` ở biên host, `book_creation_admission.py` kiểm quyền tạo trên authority sống, còn `book_creation_write.py` ghi row và key trong một transaction trên layout đã chứng minh (xem dưới); họ module `loan_*` làm đúng ba vai trò đó cho draft `Loan` gắn exact `Member`, `loan_link_mapping.py` chứng minh bind ghi của hai cạnh `Loan` vào storage, và `loan_lending.py` là cổng host của Action `LendBook` chuyển draft thành đang mượn qua scoped unit of work của engine (xem dưới) |
| Consumer | `consumer.py` | `GovernedReadConsumer.read/resolve/call_function/inspect/run_flow`; chỉ nhận `GovernedReader` do host tạo từ toolset đã bind session và grant snapshot; Function vẫn đi qua tool callback riêng |

`model.py` có Library (Member → Loan → Book, cùng tuyến Member → Reservation → Book), Clinic (Sample → Aliquot → Finding), và Procurement/Finance (PurchaseOrder v2 → Budget v2 → BudgetPool). Tuyến Finance dùng lớp fixture versioned riêng; `runtime.PurchaseOrder` và `runtime.Budget` v1 không bị sửa. Cùng consumer generic chạy trên cả ba; không có nhánh theo domain trong engine.

Chuẩn hóa input tạo `Book` (`book_creation.py`, phía host): `normalize_book_creation()` nhận mapping logical chỉ gồm `label`/`rank`, trả `BookCreationValues` đã typed cho writer sau này. `label` bắt buộc và không null; thiếu `rank` thì giá trị lưu là `0`, còn `rank` tường minh phải là `int` đúng kiểu (`bool` không được tính là `int`, `None` không kích hoạt default). Thiếu `label`, `None`, sai kiểu, hoặc bất kỳ field nào khác (gồm key/tenant/scope/revision do host sở hữu) đều bị từ chối toàn bộ. Đây chỉ là chuẩn hóa giá trị: chưa có writer, chưa cấp key/tenant/scope/revision; quyền tạo được kiểm riêng ở admission dưới đây.

Admission tạo `Book` (`book_creation_admission.py`, phía host): `admit_book_creation()` nhận `PrincipalBoundary`, session ticket, grants snapshot của host, `BookCreationValues` đã chuẩn hóa và đích yêu cầu (tenant/scope/definition). Nó kiểm lại quyền sống qua boundary cho đúng capability `write`/`create` trên exact `Book` (`guide.library_book.create`) ở đúng tenant của session và đúng một scope đã cấp, rồi đối chiếu tenant/scope/definition của quyết định với đích yêu cầu. Actor chỉ có quyền đọc, authority thiếu hoặc không khả dụng (grant đã thu hồi, session đã logout/sai binding), tenant/scope/definition sai, hoặc quyền host do caller tự khai báo (kể cả `declared` chứa tenant/permission/actor, grant record giả hay admission context tự dựng) đều bị từ chối bằng một thông điệp thống nhất không lộ tenant/scope/grant/row và không ghi gì. Thành công chỉ trả `BookCreationAdmission` nội bộ gồm exact definition, tenant, scope, subject, values và initial revision `1` cho writer sau này dùng (`require_book_creation_admission()` kiểm lại trước khi tiêu thụ): chưa cấp key, chưa ghi row, chưa có create result, và quyền tạo không tự cấp quyền đọc kết quả.

Ghi nguyên tử `Book` (`book_creation_write.py`, phía host): `create_book()` nhận admission context đã kiểm, canonical key do host cấp, provider + `HostKeyRegistry` đã bind cùng file, và một `BookLayout` bằng chứng vật lý (`book_mapping.py`: layout chuẩn và layout đổi tên bảng cùng mọi cột key/tenant/scope/revision/`rank`). Nó kiểm lại admission ngay tại biên ghi, đối chiếu storage binding đã chứng minh của provider với layout (đúng file, bảng, cột tenant/key/revision và cột scope của resource binding), rồi mở đúng file đó trong một transaction: kiểm tra kết nối đang ghi đúng file và bảng có đủ cột vật lý của layout, ghi row nghiệp vụ gồm `label`/`rank` đã chuẩn hóa với tenant/scope/revision khởi tạo từ admission, và chèn record `active` — cả hai cùng commit hoặc cùng rollback qua `HostKeyRegistry.create_atomically()`. Tạo trùng cùng `(type, tenant, key)` kể cả khác scope, key đã tombstone `retired`/`purged`, row có sẵn nhưng thiếu registry và registry active nhưng thiếu row đều bị từ chối thống nhất không lộ thông tin đích, không overwrite, không repair ngầm; `issue()` giữ nguyên hợp đồng bootstrap idempotent cho caller cũ. Lỗi ở lần ghi thứ hai (record đăng ký) rollback lần ghi đầu (row), và bằng chứng sai file/sai mapping bị từ chối trước khi ghi gì.

Chuẩn hóa input tạo `Loan` (`loan_creation.py`, phía host): `normalize_loan_creation()` nhận mapping logical chỉ gồm `label`/`member`, trả `LoanCreationValues` đã typed gồm `label` và `member_key`. `label` bắt buộc và không null; `member` là canonical key của đúng `Member` mà hồ sơ thuộc về. Mọi field khác — gồm `status`, `book` và key/tenant/scope/revision do host sở hữu — đều bị từ chối toàn bộ. `LOAN_DRAFT_STATUS` (`DRAFT`) là giá trị host ghi lưu thật lúc tạo, không phải input người tạo được đặt.

Admission tạo `Loan` (`loan_creation_admission.py`, phía host): `admit_loan_creation()` kiểm lại quyền sống qua boundary cho đúng capability `write`/`create` trên exact `Loan` (`guide.library_loan.create`) ở đúng tenant của session và đúng một scope đã cấp, giống mẫu admission `Book` ở trên. Thành công chỉ trả `LoanCreationAdmission` nội bộ gồm exact definition, tenant, scope, subject, values đã chuẩn hóa (gồm member key) và initial revision `1` cho writer dùng: chưa cấp key, chưa ghi row, và việc member còn tồn tại/active/đúng tenant/scope được writer chứng minh tại biên ghi.

Ghi nguyên tử `Loan` (`loan_creation_write.py`, phía host): `create_loan()` nhận admission context đã kiểm, canonical key do host cấp, provider + `HostKeyRegistry` đã bind cùng file, và một `LoanLayout` bằng chứng vật lý (`loan_mapping.py`: layout chuẩn `lib_loans`/`status`/`member_id`/`book_id` và layout remapped `loan_record_v2`/`status_value`/`owner_ref`/`title_ref`, kèm bảng `Member` tương ứng). Nó kiểm lại admission tại biên ghi, đối chiếu storage binding đã chứng minh của provider cho cả `Loan` và `Member` với layout, rồi trong một transaction kiểm tra đúng file/bảng/cột, kiểm tra member row ở đúng tenant và scope đã admission kèm registry record `active` của exact member đó, và ghi row draft (`label`, `status = DRAFT` lưu thật, revision khởi tạo, cột owner là FK tới member, cột book `NULL`) cùng record `active` — cùng commit hoặc cùng rollback qua `HostKeyRegistry.create_atomically()`. Member thiếu/sai tenant/sai scope/không active, key trùng hoặc tombstone, row/registry lẻ và lỗi ghi registry đều bị từ chối thống nhất không lộ thông tin đích, không overwrite, không repair ngầm.

Bind ghi Link vào storage (`loan_link_mapping.py`, phía host): `prove_loan_link_write_binding()` chứng minh hai cạnh `Member.loans` (`many`/`optional`, FK phía target trên hàng `Loan`) và `Loan.book` (`one`/`optional`, FK phía source trên hàng `Loan`) cho đường ghi sau này, trên layout chuẩn và layout FIELD-remapped. Ngoài mapping proof đã seal của đường đọc, nó kiểm layout tường minh (`LoanLinkLayout`: bảng/cột của `Loan`/`Member`/`Book` kèm cột owner/title), đúng version/bảng/cột tenant/key/revision/scope của từng `ResourceBinding`, đúng phía FK và `unique_target = False`, provider permit (storage binding và resource mapping của provider cùng tên đúng file và cột vật lý), schema vật lý (`NOT NULL` ở cột owner và tenant/scope/key/revision, cột title nullable, unique `(tenant, key)` từng bảng, không unique trên `(tenant, owner)`/`(tenant, title)`, hai FK hợp phần `(tenant, fk)` đúng bảng cha với `ON DELETE`/`ON UPDATE` là `NO ACTION`) và `foreign_key_check` trên bảng `Loan` rỗng. Mọi drift — binding sai layout, sai phía FK, provider khác file/mapping, schema hỏng (`ON DELETE CASCADE`, owner nullable, unique title, FK sai bảng cha) hoặc dữ liệu dangling — bị từ chối thống nhất theo đúng pha: layout hỏng bị từ chối lúc dựng record, drift binding/provider/schema/dữ liệu bị từ chối lúc chứng minh, còn drift sau khi đã chứng minh (thêm unique trên title, phát sinh dangling, provider khác file) bị `LoanLinkWriteProof.permits()`/`require_permits()` từ chối lúc dùng lại. Proof đã seal không tự dựng được, không cấp quyền và không ghi row; đường chuyển trạng thái `LendBook` tiêu thụ proof này ở đoạn dưới.

Cho mượn sách bằng `LendBook` (`model.py`, `loan_lending.py`, phía host): `LendBook` (`guide.library_lend_book` `1.0.0`, permission `guide.library_loan.lend`, tham số `loan: ObjectRef[Loan]` và `book: ObjectRef[Book]`, `reads = (Member, Loan, Book)`, `writes = (Loan,)`, commit `ATOMIC`) là chuyển trạng thái duy nhất của lượt mượn — handler chỉ nhận đúng một `Loan` đang lưu `DRAFT` chưa gắn sách và ghi `status = LENT` cùng FK sách tới đúng một `Book` đó, với revision được kiểm theo ref đã cấp. `loan_lending.py` là cổng host đưa lời gọi qua engine invoke trên scoped unit of work sẵn có, không tự dựng mutation plan: nó kiểm lại quyền qua principal boundary cho invoke, từng read grant của `Member`/`Loan`/`Book` bằng fresh ref do query đã cấp, và từng field-write claim của đúng field ghi thật (`status` cho field trạng thái, `book` cho cạnh Link) — tại lúc đăng ký mutation và một lần nữa trên guarded plan chính xác ngay trước commit vật lý, nên mất quyền field/Link ở commit vẫn rollback toàn bộ business/ledger/outbox. Proof bind ghi `LoanLinkWriteProof` được kiểm lại với provider sống ở cả hai pha, codec logical→vật lý suy ra từ layout đã chứng minh (`status`/`book` → `status`/`book_id` ở layout chuẩn, `status_value`/`title_ref` ở layout remapped), và cả `Loan` lẫn `Book` phải còn record `active` trong registry lúc gọi và lúc commit. Sách thiếu/sai type/sai tenant/ở scope chưa cấp/đã retire, FK dangling, request thứ hai trên ref/revision cũ, hoặc drift schema/mapping sau khi chứng minh đều bị từ chối không đổi business state, ledger hay outbox; commit thành công ghi FK/state/revision cùng một request-ledger entry trong một transaction.

## Hợp đồng lượt mượn Library (`Loan`/`Member`/`Book`) — hợp đồng đã chốt, tạo draft và cho mượn đã triển khai

Phần này ghi hợp đồng lượt mượn đã chốt cho [Sprint 27](../../docs/sprint-plans/sprint-27.md) (A1–A3): đề xuất miền trong sprint được dùng làm baseline đã duyệt để triển khai, các tên gọi thông thường (field, literal trạng thái, permission, cột vật lý) được chọn theo quy ước sẵn có của fixture và ghi tường minh bên dưới. Đường tạo draft `Loan` đã triển khai: field `status`, DDL/binding/projection, chuẩn hóa input, admission và ghi nguyên tử row/FK/key đều có trong fixture (xem ba đoạn `Loan` phía trên); bind ghi vào storage và Action `LendBook` cũng đã triển khai (xem các đoạn tương ứng phía trên), không suy ra từ đường tạo draft. Phần cuối mục này ghi các điểm đã xử lý ở đường tạo draft, bind ghi và cho mượn, phân biệt với quyết định binding có từ trước vốn không thay đổi.

### Thực thể, hướng Link, FK và cardinality

Các definition hiện hành giữ nguyên: `guide.library_member` (`Member`: `label`), `guide.library_loan` (`Loan`: `label` và field trạng thái `status` đã thêm cùng đường tạo draft — xem cuối mục), `guide.library_book` (`Book`: `label`, `rank`), đều version `1.0.0`. Hai cạnh của tuyến `Member → Loan → Book` đã khai và đã bind như sau:

| Cạnh đã khai | Hướng | Phía giữ FK vật lý | Cột FK (chuẩn / remapped) | Cardinality khai báo | min/max cho mỗi source | Optionality |
| --- | --- | --- | --- | --- | --- | --- |
| `Member.loans` → `Loan` | `Member → Loan` | target-FK: cột owner nằm trên hàng `Loan` | `member_id` / `owner_ref` | `many`, `navigable` | 0..n `Loan` cho mỗi `Member` | `optional` |
| `Loan.book` → `Book` | `Loan → Book` | source-FK: cột title nằm trên hàng `Loan` | `book_id` / `title_ref` | `one`, `navigable` | 0..1 `Book` cho mỗi `Loan` | `optional` |

Quy tắc vật lý đi kèm, đối chiếu với DDL hiện hành của fixture:

- Hàng `Loan` giữ **đúng một** `Member` ở tầng vật lý: cột owner `NOT NULL` và FK hợp phần `(tenant, owner) → Member (tenant, id)`. `Member` không active, sai tenant hoặc thiếu quan hệ này đều là lỗi ở tầng tạo/lưu, không phải absence hợp lệ.
- Cột title trỏ `Book` là **nullable** với FK hợp phần `(tenant, title) → Book (tenant, id)`: draft chưa gắn sách (`title`/`book_id` là `NULL`) là ca hợp lệ, phân biệt rõ với FK trỏ tới đích không tồn tại (dangling), vốn là hỏng dữ liệu chứ không phải “không có sách”.
- Không có `UNIQUE` trên cột title và không có cạnh ngược khai trên `Book`: nhiều `Loan` có thể cùng trỏ một `Book` (fixture seed hiện hành đã có hai `Loan` cùng một `Book`). Đây là nghĩa đã chốt: không áp ràng buộc duy nhất trên `Book`, không tự suy inverse hay cascade; hai lượt mượn cùng một bản sách ở tầng dữ liệu là hợp lệ trong phạm vi sprint này.
- Hai FK đều không khai `ON DELETE`: retire không xóa hàng đích, không xóa hàng `Loan` và không xóa/chỉnh FK; purge là thao tác host riêng và bị từ chối khi còn hàng con tham chiếu. Không tự suy cascade hay inverse từ FK.
- Không thêm cạnh khai báo `Loan.member`: “đúng một `Member`” được giữ bởi cột owner `NOT NULL` + FK hợp phần và kiểm tra active/cùng tenant/cùng scope của host lúc tạo, phía khai báo chỉ có `Member.loans` (0..n). Exact graph/binding hiện hành giữ nguyên, không suy inverse từ FK.

### Trạng thái, chuyển trạng thái và actor

`Loan` có field logic `status: str` với hai literal theo quy ước sẵn có của repo (chuỗi hoa, gạch dưới như `PENDING_APPROVAL`/`APPROVED`):

| Giá trị `status` | Ý nghĩa | `Book` gắn kèm |
| --- | --- | --- |
| `DRAFT` (mới tạo) | Hồ sơ mượn do host mở; host **luôn ghi `DRAFT` lưu thật** lúc tạo (không synthesize khi đọc, người tạo không được đặt/ghi đè) | trống (`NULL`), cũng là giá trị duy nhất lúc tạo |
| `LENT` (sau `LendBook`) | Đã cho mượn một cuốn sách xác định | đúng một `Book` đang active |

Chuyển trạng thái duy nhất trong sprint này là Action concrete `LendBook` (`guide.library_lend_book` `1.0.0`, permission `guide.library_loan.lend`, tham số `loan: ObjectRef[Loan]` và `book: ObjectRef[Book]`, `reads = (Member, Loan, Book)`, `writes = (Loan,)`): chỉ từ `DRAFT`, gắn đúng một `Book` active cùng tenant và scope được cấp, và ghi FK sách + `status = LENT` + revision cùng một ledger commit. `NULL` ở cột sách hợp lệ cho draft nhưng **không hợp lệ cho lần cho mượn**: đó là guard của lần chuyển trạng thái, không phải đổi khai báo `Loan.book` thành `required` (đổi khai báo sẽ phá ca draft trống sách). Trả sách/hủy/hết hạn nằm ngoài Sprint 27: không có trạng thái hay Action đó trong hợp đồng này.

Input tạo draft gồm đúng `label` (bắt buộc, `str`, không null — giữ yêu cầu `label` hiện hành của `Loan`) và `Member` đích do host xác minh; mọi field khác (gồm `status`, `Book`, key/tenant/scope/revision do host sở hữu) đều bị từ chối toàn bộ, nên gắn sách không thể lách qua `LendBook` bằng đường tạo.

Actor theo hợp đồng:

- **Host/actor nội bộ được host cấp quyền tạo**: mở draft `Loan` bằng capability `write`/`create` trên exact `Loan` (`guide.library_loan.create`, cùng mẫu với `guide.library_book.create`), ở đúng tenant của session và một scope đã cấp. Tạo hồ sơ không phải CRUD chung cho consumer và quyền đọc không suy ra quyền tạo.
- **Thủ thư (principal của Action)**: gọi `LendBook` bằng permission `guide.library_loan.lend`, tách khỏi quyền đọc; quyền ghi cạnh Link (`book`) và field `status` phải còn hiệu lực tại thời điểm commit.
- **Consumer chỉ đọc**: đọc typed `Loan` đã commit rồi theo `Member → Loan → Book`, và gọi `LibrarySummary` qua cùng cổng đọc; không tự ghép kết quả ở app.
- **Host**: cấp key, gán tenant/scope/revision khởi tạo (`1`), ghi `status = DRAFT` lúc tạo và retire `Loan`/`Book`.

### Chính sách retire

Retire giữ nguyên nghĩa hiện hành của host: thao tác riêng theo expected revision, hàng nghiệp vụ và FK còn nguyên, registry chuyển retired, key không tái dùng, không purge và không cascade ngầm. Áp cho lượt mượn:

- Retire một `Loan` hoặc một `Book` làm mất các đường traversal chỉ đi qua node đã retire đó; đích còn đường active khác vẫn được trả theo tập đường mới, đúng với hành vi traversal đã kiểm trước đó.
- Hàng `Loan` đã retire rời khỏi tập typed active và không còn được đọc/traverse như đang hoạt động; ref/handle phiên cũ không lách qua cổng kiểm cũ.
- Retire không dùng để che lỗi registry/proof sai hay quyền đã thu hồi: thiếu/sai bằng chứng vòng đời hoặc drift binding vẫn từ chối toàn request, không biến thành trang rỗng hay tập đã lọc ngầm.
- Host được retire `Loan` ở cả hai trạng thái (`DRAFT` hay `LENT`) và retire `Book` kể cả khi đang được một `Loan` tham chiếu: FK còn nguyên, chỉ các đường đi qua node đã retire bị loại khỏi tập đọc/traversal như trên.

### Ma trận dương/âm A1–A3

Ma trận dưới đây là hợp đồng kiểm mà các task triển khai phải chứng minh; cột “kỳ vọng” phân biệt `NULL` hợp lệ với lỗi.

| Nhóm | Ca dương (hợp lệ) | Ca âm (phải từ chối, không đổi state/ledger/registry) |
| --- | --- | --- |
| A1 · Host mở draft | Đúng quyền tạo một draft với `status = DRAFT` đã lưu và đúng một `Member` active cùng tenant/scope; hàng `Loan`, FK owner và registry key cùng một commit; `Book` trống là hợp lệ | Sai tenant/scope; `Member` không active/không tồn tại; thiếu quan hệ bắt buộc (owner `NULL`); key trùng hoặc đã tombstone; lỗi ghi registry; tạo ngoài quyền; input đặt `status`/`Book` hoặc field host sở hữu (key/tenant/scope/revision) |
| A2 · `LendBook` gắn sách | Fresh concrete refs/grants và checked revision; ghi FK sách, trạng thái đang mượn và revision cùng ledger trong một commit | Sách thiếu/`NULL` cho lần cho mượn; FK dangling; sai type/tenant; sách đã retire; sách ở scope chưa được cấp; request thứ hai trên trạng thái/revision cũ (stale); mất quyền Link/field-write tại commit; mapping/FK drift (sai phía FK, sai `ON DELETE`, `foreign_key_check` lệch) bị từ chối thay vì suy tên cột |
| A3 · Đọc và vòng đời | Từ chính `Loan` đã commit (không reseed): đọc typed `Loan`, theo `Member → Loan → Book`; `LibrarySummary` trả kết quả qua cùng cổng; sau retire vẫn còn đường active khác thì đích đó vẫn đúng | Đích chỉ tới được qua `Loan`/`Book` đã retire phải vắng khỏi page/count/continuation; `Loan` đã retire vắng khỏi tập typed active; handle phiên cũ bị từ chối; Function cho đúng kết quả theo tập đường mới, không ghép ở app |

### Điểm đã xử lý ở đường tạo draft, bind ghi và cho mượn

Đối chiếu hợp đồng trên với fixture: đường tạo draft, bind ghi Link vào storage và `LendBook` đã xử lý các điểm của mình tường minh như dưới:

- **Field `status` (đã có cùng đường tạo draft).** `Loan` khai `status: str`; bảng `Loan`, `ResourceBinding` và projection (`label` + `status`) đã có `status`, và seed hiện hành nhận giá trị tương ứng (`LENT` khi đã có sách, `DRAFT` khi trống). Tên cột vật lý: layout chuẩn `status`, layout remapped `status_value` (theo mẫu `rank` → `rank_value` ở fixture `Book` FIELD remap), được bind tường minh trong layout của writer chứ không suy từ tên logic.
- **Bind ghi hai cạnh `Loan` (đã có).** `loan_link_mapping.py` chứng minh exact FK side (`loans` target-FK, `book` source-FK), tenant/scope/key/revision từng endpoint, cardinality/optionality (`many`/`optional` và `one`/`optional`), `unique_target = False`, nullable của cột title và `NOT NULL` của cột owner, hai FK hợp phần với `NO ACTION`, không unique trên title, `foreign_key_check` rỗng và provider permit trên cả hai layout; proof được kiểm lại lúc dùng nên drift sau chứng minh vẫn bị từ chối thay vì suy tên cột. Xem đoạn “Bind ghi Link vào storage” ở trên.
- **Đường tạo draft, bind ghi và Action `LendBook` (đã có).** Chuẩn hóa/admission/ghi nguyên tử draft `Loan` đã có như các đoạn phía trên; `model.py` khai `LendBook` và `loan_lending.py` đưa nó qua engine invoke trên scoped unit of work — gắn sách không lách qua đường tạo draft, và proof bind ghi được kiểm lại lúc cho mượn thay vì suy tên cột.

Không có mâu thuẫn với quyết định binding có từ trước: optionality và FK side của `Member.loans`/`Loan.book` giữ nguyên (`optional` source-FK cho `book` là điều kiện của ca draft trống sách), exact graph không thêm cạnh, và nghĩa retire/active giữ nguyên hành vi host hiện hành. Các lựa chọn đã chốt trong mục này: literal `DRAFT`/`LENT` và host luôn ghi mặc định (không override lúc tạo); không thêm `Loan.member`; `label` bắt buộc khi tạo draft và input tạo không gồm `Book`/`status`; permission `guide.library_loan.create` và `guide.library_loan.lend` với tuple `reads=(Member, Loan, Book)`, `writes=(Loan,)` của `LendBook`; retire `Loan` mọi trạng thái và `Book` đang được tham chiếu đều được phép với FK còn nguyên; trả/hủy ngoài phạm vi sprint; nhiều `Loan` cùng một `Book` hợp lệ; cột vật lý `status`/`status_value` cho hai layout.

## Consumer dùng hợp đồng nào

- **Chuỗi Link chỉ định:** `read(source, links=("loans", "book"))`. Engine kiểm từng cạnh theo thứ tự, policy từng node và capability tuyến; caller không tự JOIN hay đọc từng hop.
- **Tìm theo loại nguồn/đích:** `read(source, target=target)`. Chỉ trả plan khi đúng một tuyến khai báo, bind, `navigable`, được grant và capability hỗ trợ.
- **Nhập nhằng:** khi cấp thêm grant cho cạnh `reservations`, discovery bị từ chối với một thông điệp thống nhất; consumer báo `discovery: refused` rồi yêu cầu caller chỉ định chuỗi Link, và retry `("reservations", "book")` thành công. Lỗi không nêu số tuyến, tên cạnh, key hay đích bị ẩn.
- **Không có tuyến:** `read(Reservation, target=Member)` trả cùng dạng từ chối, không kèm row/count/cursor; consumer ghi `no_path.result = "refused"` và dừng, không fallback sang đọc toàn tập.
- **Ref/resolve và Function:** row trả `handle` opaque; `resolve(target, handle)` đọc lại quyền và field policy hiện hành; `call_function()` gọi Function đã publish bằng dependency read sống. Deny ở bất kỳ bước nào cũng là một thông điệp, không partial result.
- **Đường Python trực tiếp:** `consumer.py` nhận `host.reader` (`codology.host.read.governed_read.GovernedReader`) cho `read`/`resolve`; không dựng `HostToolCall`, không nhận grant hay SQL. Lỗi được rút về `CodologyError` coarse ở package, rồi consumer ví dụ đổi thành `RouteUnavailable` thống nhất. Function vẫn là tool callback riêng, không thuộc đường đọc/traverse/issue/resolve này.
- **Phát hành durable locator (do host cấu hình):** khi host có trusted issuer, `GovernedReader.issue()` nhận cùng hai route mode và bắt buộc `operation_ref` của host workflow; page commit atomically, retry cùng ref trả lại đúng locator, ref mới là operation độc lập, và commit không xác nhận trả `OUTCOME_UNKNOWN`/`read` cho tới khi host reconcile operation đã ghi. Target đã retire/purge bị từ chối trước khi ghi record. `resolve_durable()` kiểm trust/record/lifecycle/target/pin/policy rồi phát ref mới. Ví dụ `run_flow` không bật issuer/resolver; đường lab có kiểm riêng.
- **Inspect và giới hạn:** `inspect()` chỉ liệt kê tên tool, tham số được phép và biên cố định (`max_limit=50`, `max_links=16`, handle TTL, depth/rows của traversal và discovery). Không lộ SQL, grant, tenant hay mapping nội bộ.

## Đổi mapping và đổi nghiệp vụ

`mapping.py` giữ nguyên declarations, authority và consumer khi đổi layout:

- Library gốc: `lib_members`, `lib_loans`/`lib_reservations` với FK `member_id`, `book_id`.
- Library `remapped`: `member_record_v2`, `loan_record_v2`/`reservation_record_v2` với FK `owner_ref`, `title_ref`, seed label/rank khác.
- Procurement/Finance gốc: `procurement_orders` → `finance_budgets` (`budget_id`) → `finance_budget_pools` (`pool_id`).
- Procurement/Finance `remapped`: `purchase_order_record_v2` → `budget_record_v2` (`budget_ref`) → `budget_pool_record_v2` (`pool_ref`). Cùng graph, definition version, consumer và seed key/value; chỉ tên vật lý của bảng và FK đường đi đổi.

Cùng `run(host)` trả cùng key và cùng hành vi nhập nhằng/no-path, nhưng giá trị đọc và kết quả Function đổi theo dữ liệu mới (`manual` → `manual-v2`, `rank 1` → `4`, `9` → `21`). Consumer không sửa vì cột vật lý; façade consumer không biết tên bảng hay tên cột FK. Mapping proof gắn với đúng file SQLite: FK/constraint đổi sau khi bind, proof của file khác hoặc endpoint sai version đều bị từ chối, kể cả khi cùng identity logic.

## Giới hạn

Chỉ SQLite file-backed với mapping đã prove; durable issuance chỉ ghi metadata identity/pin vào host-owned store sau governed read, không ghi nghiệp vụ. Ví dụ dùng `GovernedReader` cho đường read/resolve trực tiếp trong process; host-level resolver (`codology.host.read.durable_resolver` + `host_link_durable_resolve`) và `GovernedReader.issue/resolve_durable` có kiểm lab riêng, nhưng `run_flow` không wire issuer/resolver và ví dụ chưa chứng minh restart/xuyên host. Không PostgreSQL, OMP turn/tool mới, sandbox Python, snapshot xuyên request, FK/inverse tự suy hay Action/effect. Việc dời hướng dẫn developer chi tiết từ `README.md` sang `docs/dev/` vẫn thuộc S9-T22.

- Phát hành durable locator là profile SQLite lab phía host: enrollment cung cấp issuer audience, host config cung cấp namespace/lineage/pin và observer độc lập đọc được record đã lưu. `GovernedReader` chỉ chuyển locator/bản chiếu typed cho consumer; resolve lab tái dùng enrollment/trust, exact lookup và live read grant để phát ref mới từ row. Đây không phải `VersionedRef` portable, production IAM, trao đổi OMP handle hay wire API; runner tách process thuộc lane riêng.
