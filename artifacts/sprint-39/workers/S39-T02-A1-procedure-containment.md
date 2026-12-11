# Thủ tục diễn tập containment của pilot — PREP ONLY (không chạy live)

- **Task / attempt / agent:** S39-T02 / S39-T02-A1 / `S39T02Prep` (`silver-task`, route L+R)
- **Criterion reference:** `docs/sprint-plans/sprint-39.md` T02 (`:22`) + OD-M5-02 (`:30`) + dossier T01 (`artifacts/sprint-39/workers/S39-T01-A1-dossier-pilot.md` §4–§7, BLOCKER B-01..B-12) + semantics reconcile/UNKNOWN S38-T05 (`artifacts/sprint-38/workers/S38-T05-A1.md` ca 1–3) và default rollback S38-T06 (`artifacts/sprint-38/workers/S38-T06-A1.md`)
- **Base:** `c161c47be5393db002b43bd327a883c5df29c96d` (`c161c47`, S39-T01)
- **Trạng thái:** **PREP ONLY — NO-GO cho live.** Tài liệu này soạn thủ tục/kịch bản để duyệt. Không bước live nào trong §4–§8 được thực thi tại attempt này; không fixture thật, không quyền thật, không chạm môi trường/quyền thật. Mọi bước live gắn nhãn `[PREREQ-LIVE: …]` — nhãn này là điều kiện tiên quyết phải thỏa và được ghi nhận trước khi bước đó được phép chạy trong một assignment live riêng (route F, sau khi có quyền rehearsal OD-M5-02).

## 1. Nguồn ràng buộc và ranh giới

- **S39-T02** (`docs/sprint-plans/sprint-39.md:22`): soạn thủ tục/kịch bản rehearsal (dừng tiếp nhận, cô lập, rollback/restore, UNKNOWN, kiểm trước mở lại); không chạy live vì chờ quyền rehearsal OD-M5-02.
- **OD-M5-02** (`docs/sprint-plans/sprint-39.md:30`): owner nghiệp vụ/dữ liệu/vận hành phê duyệt môi trường, quyền và điều kiện dừng/mở lại; **quyền rehearsal tách khỏi quyết định GO pilot**; sự cố/quyền mất thì dừng, chỉ mở lại khi người có thẩm quyền chấp thuận.
- **Dossier T01 §5** (dự thảo dừng/mở lại, chưa có hiệu lực cho tới khi ký — B-08) và **§7 bước 4**: rehearsal live thuộc route F với quyền rehearsal riêng; operator đại diện diễn tập containment, giữ pending/pin, reconcile chưa rõ, kiểm dữ liệu/audit trước mở lại.
- **S38-T05 semantics được dùng nguyên vẹn, không claim thêm:**

  - Reply `UNKNOWN` không có `execution_id` nghĩa là receipt mất ở biên đã chọn (ca 2: commit thật xuống SQLite rồi mới mất fast-invoke ack), **không** nghĩa là chưa commit — phải reconcile bằng record theo `request_key` ở session mới; replay lần hai không commit lần hai (begin-delta 0 trên đúng provider của record toolset, observer y nguyên).
  - Lỗi giữa invoke (ca 3): transaction rollback sạch, không mutation nửa vời; record cùng `request_key` trả `UNKNOWN` vì không có stored execution nào; retry cùng `request_key` ở session mới commit đúng một lần.
  - Chỉ claim exact-resolve ở trạng thái pending; sau COMMITTED thì dùng resume + record reconcile, không claim exact-resolve sau final commit.
- **S38-T06 semantics được dùng nguyên vẹn, không claim thêm:**

  - **Default rollback ≠ restore DB cũ**: đường phục vụ mặc định giữ nguyên schema đã nâng cấp; rollback point chỉ là file do host giữ ngoài băng, không được restore đè lên file sống. T06 **không** diễn tập thao tác restore của host và **không** claim reverse migration.
  - Pending pin `2.0.0` sống qua additive migration và commit đúng một lần; hai đổi breaking mẫu bị chặn tại preflight.
  - Hệ quả cho thủ tục này: bước restore (§4 bước 5) là một **mục tiêu của rehearsal phải chứng minh tường minh**, không được trình bày là đã được T06 chứng minh. Đường rollback được chọn phải được chốt ở entry (§3) và không được trộn hai nghĩa trong một lần chạy.
- **Không gate số:** thủ tục không đặt ngưỡng thời gian/lưu lượng/tỉ lệ lỗi/SLO/RPO/RTO nào, vì chưa có điều kiện đo và owner chưa duyệt (`docs/sprint-plans/sprint-39.md:13`; dossier T01 §5). Mọi ngưỡng nếu cần do owner ghi vào quyền rehearsal và gắn vào §3 như một ô đã ký, không suy diễn từ lab.

## 2. Vai trò và phân vai operator / observer

Quyền rehearsal tách khỏi GO pilot (OD-M5-02). Duyệt rehearsal không hàm ý duyệt GO và ngược lại. Bảng dưới đây phân định vai; mọi ô người đều chờ chỉ định (B-04/B-05) và thủ tục không tự điền tên.

| Vai | Trách nhiệm trong rehearsal | Cấm làm | Điều kiện có hiệu lực |
| --- | --- | --- | --- |
| **Operator đại diện** (thực thi) | Thực hiện các bước live §4: dừng tiếp nhận, cô lập phạm vi, giữ/đóng băng pending, rollback/restore theo đường đã chốt, mở lại từng bước khi được authority chấp thuận | Tự xác minh kết quả của chính mình thay observer; tự mở lại khi đã chạm điều kiện dừng; đổi profile/điểm diễn tập giữa chừng không qua entry lại | `[PREREQ-LIVE: người được chỉ định tên riêng theo OD-M5-01/02 (B-04), có mặt trong cửa sổ đã ký, được cấp quyền rehearsal ngắn hạn đúng phạm vi (B-07)]` |
| **Observer độc lập** (chỉ đọc) | Chụp baseline và mọi snapshot trước/sau từng bước; đối chiếu ledger/decision/outbox tương đương ở pilot (phạm vi audit theo B-10); phía đọc của reconcile UNKNOWN; ký từng dòng checklist §6 | Mọi thao tác mutation; decide thay approver; mở lại; tham gia thực thi bước mà mình sẽ xác minh | `[PREREQ-LIVE: người khác operator, chỉ có quyền đọc evidence/state trong phạm vi đã duyệt, được nêu tên riêng trước khi vào cửa sổ]` |
| **Người có thẩm quyền dừng/mở lại** | Chấp thuận mở lại rehearsal sau khi §6 thỏa; ra quyết định halt tiếp tục/dừng hẳn khi chạm §8; disposition nguyên nhân sự cố trong rehearsal | Mở lại thay owner khác ngoài thẩm quyền của mình; mở lại khi còn dòng checklist chưa ký | `[PREREQ-LIVE: được nêu tên riêng (B-04/B-08), không kiêm observer của cùng lần chạy]` |
| **Owner nghiệp vụ / dữ liệu / vận hành** | Ký quyền rehearsal (môi trường, phạm vi, cửa sổ, điểm đã chọn, đường rollback/restore); duyệt danh mục dữ liệu và trường evidence được lưu | — (ký ở cấp phê duyệt, không thực thi thay operator) | `[PREREQ-LIVE: chữ ký/phê duyệt ghi nhận được trong repo/plan trước cửa sổ (B-01..B-03, B-06..B-08)]` |
| **Người phê duyệt nghiệp vụ** (nếu kịch bản gồm decide) | Decide các invoke chờ phê duyệt; principal khác người khởi tạo (mẫu lab T03/T04, dossier T01 §4) | Tự khởi tạo rồi tự decide cùng invoke | `[PREREQ-LIVE: chỉ khi kịch bản đã chọn khai decide; người thật có tư cách đại diện (B-05)]` |

Nguyên tắc phân vai bất biến trong mọi lần chạy:

- Operator ≠ observer; observer không mutation; authority mở lại ≠ observer; người mở lại không tự kiểm phần việc của mình.
- Job kỹ thuật (provision/runner) không tương tác với người; người chỉ làm vận hành, phản hồi và phê duyệt thật (roadmap `docs/sprint-plans/sprint-39.md:11`).
- Ba vai operator/observer/authority phải có mặt (hoặc kênh liên lạc đã ký có mặt trong cửa sổ) trước khi bước live đầu tiên chạy; thiếu một vai là halt tại entry (§8).

## 3. Entry criteria — cửa vào rehearsal (tất cả phải thỏa)

Không bước live nào được bắt đầu khi còn một ô dưới đây chưa thỏa. Ô chưa thỏa thì ghi **BLOCKED** với mã B tương ứng, không chạy vòng giảm nhẹ. Đây là bản checklist để owner ký theo OD-M5-02; việc soạn checklist này không thỏa ô nào trong đó.

| # | Điều kiện vào | PREREQ / BLOCKER mở khoá bằng | Bằng chứng ghi nhận trước cửa sổ |
| --- | --- | --- | --- |
| E-1 | Quyền rehearsal riêng đã ký: môi trường, phạm vi, cửa sổ thời gian, quyền ngắn hạn — tách tường minh khỏi quyết định GO pilot | `[PREREQ-LIVE: phê duyệt OD-M5-02 ghi nhận được (B-07/B-08)]` | Văn bản phê duyệt nêu phạm vi rehearsal, thời hạn, vai được cấp quyền |
| E-2 | Operator đại diện và người có thẩm quyền dừng/mở lại được chỉ định bằng tên/vai; cả hai có mặt trong cửa sổ | `[PREREQ-LIVE: chỉ định B-04 đã mở]` | Danh sách vai đã ký, kênh liên lạc trong cửa sổ |
| E-3 | Observer độc lập được chỉ định bằng tên, khác operator, chỉ có quyền đọc | `[PREREQ-LIVE: chỉ định observer tách riêng (B-04)]` | Danh sách vai đã ký; cấu hình quyền đọc của observer |
| E-4 | Điểm đã chọn (chosen point) được chốt: đúng một phạm vi/tenant/workload unit đưa vào diễn tập, thuộc use case đã ký | `[PREREQ-LIVE: use case/workload B-01 đã mở; điểm chọn ghi trong quyền rehearsal]` | Mô tả điểm chọn, biên phạm vi, những gì **ngoài** điểm chọn bị cấm chạm |
| E-5 | Fixture/dữ liệu của điểm chọn thuộc danh mục owner dữ liệu đã duyệt; mặc định là fixture tổng hợp đã duyệt, dữ liệu thật chỉ khi owner duyệt tường minh từng loại | `[PREREQ-LIVE: danh mục dữ liệu + giảm lộ/lưu evidence B-03 đã mở]` | Danh mục trường evidence được lưu; cơ chế tạo fixture bằng job không tương tác |
| E-6 | Pilot profile exact tại môi trường rehearsal đã lập và admission trên môi trường đó: candidate revision/digest sẽ chạy, closure, graph/schema/contract, runtime tại host rehearsal | `[PREREQ-LIVE: môi trường + pilot profile B-06 đã mở; giá trị lab S38 không mượn thay]` | Manifest profile đã pin; kết quả admission trên môi trường rehearsal |
| E-7 | Điều kiện dừng/mở lại và tiêu chí halt (§8) đã ký cho lần chạy này; không ô ngưỡng số nào bị suy diễn | `[PREREQ-LIVE: điều kiện dừng/mở lại B-08 đã ký]` | Bản điều kiện đã ký gắn vào hồ sơ lần chạy |
| E-8 | Đường rollback/restore được chốt **một trong hai** và ghi tên người giữ rollback point: (a) default rollback theo nghĩa T06 (giữ schema sống, không restore đè), hoặc (b) host restore từ rollback point do rehearsal chứng minh | `[PREREQ-LIVE: lựa chọn đường + custodian do owner vận hành ký (B-06/B-07)]` | Ghi rõ (a)/(b); digest rollback point chụp ngay trước cửa sổ |
| E-9 | Phạm vi audit tối thiểu cho lần chạy đã chốt ở mức đủ để observer ký §6, hoặc gap được ghi tường minh là residual của lần chạy (không ký PASS cho phần thiếu) | `[PREREQ-LIVE: phạm vi audit B-10 được owner dữ liệu/vận hành chốt]` | Danh mục bề mặt observer đối chiếu (ledger/decision/outbox tương đương) |
| E-10 | Tiền đề claim được dùng trong kịch bản đã truy được trạng thái duyệt; ô chưa được owner duyệt (kể cả X-01 KO-ACL, traverse) không được kịch bản claim. Rehearsal chạy theo quyền riêng OD-M5-02; thỏa E-10 ở mức không claim B-09 ở rehearsal không mở khoá pilot GO — tiền đề đóng M4 (D-A) của D-C vẫn nguyên | `[PREREQ-LIVE: disposition B-09/B-11/B-12 cho đúng ô kịch bản dùng, hoặc kịch bản không claim các ô đó]` | Bảng ô claim ↔ trạng thái duyệt gắn hồ sơ lần chạy |
| E-11 | Trailer/kịch bản phụ (nếu có) đã chọn trước: biên mất receipt nào được gây/mô phỏng, ai gây, tại seam nào — không tự ý tại chỗ | `[PREREQ-LIVE: seam và biên đã chọn được owner duyệt trong quyền rehearsal]` | Mô tả kịch bản đã ký gồm từng bước §4 áp dụng |
| E-12 | Mọi vai xác nhận đã đọc tiêu chí halt §8 và quyền dừng của từng vai (bất kỳ vai nào cũng halt được) | `[PREREQ-LIVE: xác nhận của operator, observer, authority]` | Xác nhận ghi trong hồ sơ lần chạy |

Ghi chú entry:

- Entry là read-only và signed. Chưa thỏa E-1..E-12 thì rehearsal **không bắt đầu**, không "chạy thử một phần rồi bù sau".
- Profile đổi sau entry (candidate/app/policy/graph/layout) thì mất hiệu lực entry cho ô chịu tác động: re-pin và chạy bù đúng ô đó trước khi tiếp tục (nguyên tắc OD-M4-04, dossier T01 §2).
- Cửa sổ hết hạn giữa chừng là halt (§8), không tự gia hạn.

## 4. Kịch bản chính — từng bước live

Mỗi bước ghi: actor thực hiện, `[PREREQ-LIVE: …]`, trạng thái quan sát được kỳ vọng để observer đối chiếu. Thứ tự là bất biến: không bước sau khi bước trước chưa được observer xác nhận snapshot.

### Bước 0 — Preflight chỉ đọc `[PREREQ-LIVE: E-1..E-12 đã thỏa, trong cửa sổ đã ký]`

- **Actor:** operator thực hiện lệnh kiểm; observer chụp độc lập. Không mutation ở bước này.
- Kiểm profile đang chạy khớp pilot profile đã pin (E-6): revision/digest, graph/schema pin, runtime tại host rehearsal. Lệch pin là halt tại entry, không "chạy tiếp rồi tính sau".
- Kiểm grants sống của các principal tham gia kịch bản (snapshot reauthorize như mẫu T05 ca 1). Grant đã thu hồi/hết hạn là halt.
- Observer chụp baseline toàn điểm chọn trước mọi mutation: danh sách execution (kèm `request_key`, pin, trạng thái), quyết định, outbox/tác dụng phụ tương đương, và hàng dữ liệu nghiệp vụ thuộc điểm chọn. Baseline này là mốc đối chiếu của §5–§6.
- Kiểm rollback point: tồn tại, thuộc đúng điểm chọn, digest chụp và người giữ khớp E-8. Thiếu/sai digest là halt.
- **Kỳ vọng:** observer ký baseline; mọi sai lệch so với E-6/E-8 đều dừng tại đây.

### Bước 1 — Dừng tiếp nhận `[PREREQ-LIVE: operator có quyền dừng trong phạm vi đã duyệt (E-1/E-2)]`

- **Actor:** operator. Observer xác nhận.
- Vô hiệu hoá tiếp nhận workflow mới **chỉ trong điểm đã chọn**; phạm vi ngoài điểm chọn không bị chạm.
- Đánh dấu mốc thời gian dừng tiếp nhận (marker) để phân biệt execution sinh trước/sau mốc.
- In-flight đã tiếp nhận trước marker không bị huỷ tự ý: chuyển sang bước 3 để giữ nguyên và xử lý tường minh.
- **Kỳ vọng (observer kiểm):** sau marker, không execution mới nào xuất hiện trong điểm chọn; attempt tiếp nhận mới bị deny không tạo mutation (tinh thần deny T04: không decision, không mutation).

### Bước 2 — Cô lập `[PREREQ-LIVE: cơ chế cô lập thuộc phạm vi owner vận hành đã duyệt trong E-1; không tự chế cơ chế mới tại chỗ]`

- **Actor:** operator thực thi cô lập trong điểm chọn (vô hiệu hoá đường tiếp nhận còn lại và/hoặc thu hồi khả năng ghi của các principal thuộc kịch bản trên điểm chọn, theo đúng cơ chế đã ký).
- Cô lập là theo điểm chọn, không lan sang tenant/phạm vi khác; không xoá dữ liệu, không sửa lịch sử.
- **Kỳ vọng (observer kiểm):** invoke/decide thử thuộc điểm chọn đều bị deny không mutation và không lộ nội dung ngoài phạm vi; state ngoài điểm chọn y nguyên baseline. Quan sát thấy ghi lọt qua cô lập là halt (§8), không tự mở rộng cô lập quá phạm vi đã ký.

### Bước 3 — Giữ pending và pin `[PREREQ-LIVE: không cần quyền mới; là nghĩa vụ giữ nguyên, cấm chạy lại nghiệp vụ tự ý]`

- **Actor:** operator đóng băng; observer lập danh sách đóng băng.
- Lập danh sách mọi execution đang pending trong điểm chọn: `request_key`, execution id (nếu có), pin phiên bản, trạng thái, thời điểm.
- Đóng băng danh sách này: không retry tự động, không decide tự động, không bump phiên bản, không exact-resolve sau khi đã COMMITTED (T05). Pending sống qua các bước sau giữ nguyên pin (mẫu T06: pending pin `2.0.0` qua migration).
- Nếu kịch bản đã chọn gồm decide (E-11), decide chỉ do người phê duyệt riêng (vai §2) thực hiện ở bước được kịch bản chỉ định, và observer ghi quyết định đúng một lần; ngoài kịch bản đó, mọi decide là ngoài phạm vi.
- **Kỳ vọng:** danh sách đóng băng khớp snapshot observer; mọi thay đổi pending sau bước này phải truy được tới một bước/actor đã ký trong kịch bản.

### Bước 4 — Reconcile UNKNOWN `[PREREQ-LIVE: record toolset/session mới thuộc cơ chế đã duyệt; chỉ reconcile các execution không rõ kết quả, không suy đoán]`

- **Actor:** operator thực hiện reconcile ở session mới; observer phía đọc đối chiếu độc lập.
- Chỉ áp dụng cho execution thuộc điểm chọn mà caller nhận `UNKNOWN` không `execution_id`, hoặc kết quả chưa rõ sau halt/phục hồi. Với mỗi execution như vậy:
  1. Record-reconcile theo `request_key` (T05 ca 2): kết quả có thể là `COMMITTED` cùng execution/action như observer thấy — khi đó replay reconcile lần hai phải trả cùng execution, không commit lần hai, observer y nguyên quanh lần hai.
  2. Nếu record trả `UNKNOWN` vì không có stored execution nào (mẫu T05 ca 3 — invoke đã rollback sạch): chỉ retry cùng `request_key` ở session mới khi kịch bản đã chọn cho phép retry này, và chỉ sau khi observer đã xác nhận không có stored execution; retry commit đúng một lần được tính là execution của rehearsal, không tính là commit trùng.
  3. Nếu vẫn không phân định được (`UNKNOWN` treo): giữ nguyên trạng thái, ghi hồ sơ treo và là halt cho quyết định mở lại (§6 dòng bắt buộc) — không tự kết luận "chắc là chưa commit" hay "chắc đã commit". Việc ghi hồ sơ treo (kể cả disposition thành residual) chỉ bảo toàn bằng chứng, không thay thế reconcile có kết quả ở nhánh 1/2 và không gỡ chặn mở lại phần liên quan.
- Mọi reconcile ghi log cấu trúc tối thiểu: thời điểm, actor, `request_key`, kết quả reconcile, execution id/pin thu được (hoặc "treo"), snapshot observer trước/sau.
- **Kỳ vọng:** mọi `UNKNOWN` trong điểm chọn hoặc được reconcile có kết quả ở nhánh 1/2 (COMMITTED cùng execution, hoặc không-stored đã retry đúng một lần), hoặc còn treo có hồ sơ và vẫn chặn mở lại phần liên quan — treo không phải disposition để mở lại.

### Bước 5 — Rollback / restore tại điểm đã chọn `[PREREQ-LIVE: đúng đường đã chốt ở E-8; đường (b) chỉ khi quyền rehearsal nêu tên thao tác restore của host]`

Chọn đúng một đường đã ký ở E-8; bước này không trộn hai đường.

**Đường (a) — Default rollback theo nghĩa T06:**

- **Actor:** operator xác minh đường phục vụ mặc định. Không restore file nào.
- Kiểm: schema/phiên bản sống vẫn ở trạng thái sau nâng cấp đã pin; gate binding version hiện hành chấp nhận, gate mapping cũ bị từ chối đúng mã (mẫu T06 `schema_version_drift`); rollback point giữ nguyên digest từ lúc tạo tới khi kiểm, nội dung vẫn là trạng thái trước thay đổi.
- **Kỳ vọng:** file sống tiến hoá thật sau thay đổi và không bị restore đè; không reverse migration nào chạy; marker phiên bản không đổi ngược.

**Đường (b) — Host restore từ rollback point (mục tiêu rehearsal tự chứng minh, ngoài claim T06):**

- **Actor:** operator (người giữ rollback point thực hiện hoặc giám sát thao tác host theo cơ chế đã ký).
- Trước restore: chụp snapshot ngay trước restore của điểm chọn (observer ký), xác nhận tiếp nhận vẫn dừng từ bước 1 và pending đã đóng băng ở bước 3; ghi rõ phạm vi restore là đúng điểm chọn/E-4.
- Thực hiện restore; sau restore chụp snapshot và đối chiếu với baseline kỳ vọng đã định nghĩa tại entry (baseline trước thay đổi, hoặc baseline sau thay đổi nếu restore có chủ đích khác — phải ghi trước khi chạy, không định nghĩa ngược lại sau khi thấy kết quả).
- Sau restore phải reconcile lại mọi execution bị ảnh hưởng theo bước 4 trước khi sang §6; restore không được xoá dấu vết audit của giai đoạn trước restore — phần audit bị restore đè/không còn là gap phải ghi tường minh, không ký PASS cho phần đó.
- **Kỳ vọng:** snapshot sau restore khớp baseline kỳ vọng đã ghi ở entry; digest rollback point và thao tác restore truy được; bất kỳ lệch nào là halt, không restore lần hai tự ý để "sửa cho khớp".

### Bước 6 — Kiểm dữ liệu/audit trước mở lại `[PREREQ-LIVE: observer có quyền đọc đầy đủ các bề mặt đã chốt ở E-9]`

- **Actor:** observer thực hiện và ký từng dòng §6; operator chỉ cung cấp thao tác đọc theo yêu cầu.
- Không dòng nào được ký thay bằng lời nói của operator; dòng chưa kiểm được thì để trống và ghi lý do.
- **Kỳ vọng:** mọi dòng §6 ở trạng thái PASS hoặc gap đã disposition; còn dòng trống/gap chưa disposition thì không mở lại được. Riêng C-4: UNKNOWN chưa reconcile xong — kể cả đã ghi hồ sơ treo/disposition residual — vẫn chặn mở lại phần liên quan.

### Bước 7 — Mở lại phạm vi rehearsal (không phải GO pilot) `[PREREQ-LIVE: toàn bộ §6 thỏa + authority chấp thuận tường minh (E-2)]`

- **Actor:** authority ra quyết định; operator thực thi mở lại từng bước theo đúng thứ tự ngược có kiểm soát mà kịch bản đã ký chỉ định; observer chụp snapshot sau mỗi bước mở.
- Mở lại chỉ cho điểm chọn của rehearsal và chỉ trong phần cửa sổ còn hiệu lực; cửa sổ đã hết thì không mở lại, để trạng thái dừng và ghi hồ sơ.
- **Kỳ vọng:** tiếp nhận mới trở lại có kiểm soát sau marker mở lại; observer xác nhận không execution trùng, không pending bị mất/tự chạy; quyết định mở lại ghi tên authority, thời điểm, phạm vi.
- Bước này kết thúc rehearsal. Nó **không** là quyết định GO pilot (T03 cần quyết định GO riêng theo OD-M5-02, dossier T01 §7 bước 5) và không được dùng làm bằng chứng thay thế cho T03/T04.

### Bước 8 — Teardown và niêm phong hồ sơ `[PREREQ-LIVE: teardown fixture thuộc phạm vi đã duyệt ở E-5; giữ evidence theo danh mục B-03]`

- **Actor:** operator thực thi teardown của fixture/điểm chọn theo cơ chế đã ký; observer xác nhận trạng thái cuối.
- Dỡ fixture, thu hồi quyền rehearsal ngắn hạn, xoá dữ liệu tạm của rehearsal theo retention đã duyệt; bằng chứng (baseline, các snapshot, log reconcile, checklist §6 đã ký, quyết định mở lại/halt) được lưu dạng đã giảm lộ theo danh mục E-5.
- **Kỳ vọng:** không credential/locator thô/payload nhạy cảm trong hồ sơ; quyền rehearsal đã hết/thu hồi được xác nhận; hồ sơ là đầu vào truy vết cho T05 sau này, không tự nâng thành disposition OD-M5-03.

## 5. Quy tắc giữ pending/pin (áp dụng xuyên suốt bước 3–7)

- Pending là execution đã tiếp nhận và chưa quyết định cuối; pin là phiên bản đã ghi tại thời điểm tiếp nhận. Cả hai được đóng băng ở bước 3 và không đổi nếu không có bước kịch bản đã ký tạo ra thay đổi đó.
- Không auto-retry, không auto-decide, không chạy lại nghiệp vụ để "khôi phục" pending.
- Replay cùng `request_key` trả cùng execution — kể cả sau restart/session mới và sau thay đổi schema additive (T05 ca 1, T06). Replay không tạo ledger row thứ hai.
- Exact-resolve chỉ claim ở trạng thái pending; sau COMMITTED dùng resume + record reconcile (T05/T06). Thủ tục không claim exact-resolve sau final commit ở môi trường rehearsal.
- Decide (nếu có trong kịch bản) do principal riêng; một quyết định đúng một lần; deny/hết hạn/sai hình dạng không tạo mutation (mẫu T04, dossier T01 §4).
- Mọi thay đổi trạng thái pending trong lúc rehearsal phải truy được tới actor + bước đã ký; thay đổi không truy được là halt (§8).

## 6. Checklist kiểm dữ liệu/audit trước mở lại

Observer ký từng dòng; mọi dòng liên quan tới bước đã chạy trong kịch bản. Dòng không áp dụng phải ghi `N/A` kèm lý do kịch bản, không để trống.

| # | Hạng mục kiểm | Cách kiểm tối thiểu | Kết quả chặn mở lại khi |
| --- | --- | --- | --- |
| C-1 | Tính toàn vẹn dữ liệu của điểm chọn | So snapshot observer hiện tại với baseline bước 0 và các snapshot từng bước; chênh lệch phải truy được tới bước đã ký | Chênh lệch không truy được |
| C-2 | Không double-commit | Đếm execution/ledger tương đương theo `request_key`; mỗi `request_key` tối đa một execution committed; replay lần hai (nếu có) không thêm hàng | Xuất hiện commit trùng hoặc không đếm được |
| C-3 | Không mutation nửa vời | Mọi invoke lỗi giữa chừng trong kịch bản có observer equality quanh nó (mẫu T05 ca 3) | Thấy thay đổi một phần không có đối tác đi kèm |
| C-4 | Mọi UNKNOWN đã reconcile có kết quả | Đối chiếu log bước 4: chỉ tính đạt khi COMMITTED cùng execution (nhánh 1) hoặc không-stored-đã-retry đúng một lần (nhánh 2); UNKNOWN treo được ghi hồ sơ riêng và không tính là reconcile có kết quả | Còn UNKNOWN chưa reconcile xong — kể cả đã ghi hồ sơ treo hoặc đã disposition thành residual |
| C-5 | Pending và pin nguyên vẹn | Danh sách đóng băng bước 3 đối chiếu hiện tại; pin từng execution khớp; không pending mất/đổi pin không truy được | Mất pending, đổi pin, tự chạy |
| C-6 | Quyết định đúng một lần | Mỗi execution committed có đúng một quyết định hợp lệ; deny/decide sai không tạo quyết định | Thiếu/thừa quyết định |
| C-7 | Cô lập có hiệu lực trong lúc cần | Hồ sơ deny ở bước 2: không mutation, không decision, không lộ nội dung; ngoài điểm chọn y nguyên | Ghi lọt qua cô lập được quan sát |
| C-8 | Rollback/restore đúng đường đã chốt | Đường (a): digest rollback point không đổi, file sống không bị restore đè, gate đúng mã. Đường (b): snapshot sau restore khớp baseline kỳ vọng ghi ở entry | Sai đường, digest đổi, snapshot không khớp |
| C-9 | Audit đối chiếu được ở phạm vi đã chốt | Observer đối chiếu các bề mặt E-9 (ledger/decision/outbox tương đương); phần audit chưa nằm trong E-9 ghi là gap, không ký PASS thay | Không đối chiếu được phần đã chốt |
| C-10 | Correlation tối thiểu | Mỗi execution/decision truy được actor–tenant–revision–outcome ở mức E-9 đã chốt; thiếu thì ghi gap B-10 cho hồ sơ, không suy diễn | Thiếu mà không ghi gap |
| C-11 | Không lộ dữ liệu cấm trong hồ sơ | Quét hồ sơ/log: không credential/locator thô/payload nhạy cảm ngoài danh mục E-5 | Phát hiện giá trị thô |
| C-12 | Profile không trôi | Pin đang chạy khớp E-6 tại thời điểm kiểm; trôi thì phải có re-pin + chạy bù ô chịu tác động đã ghi | Trôi pin chưa disposition |
| C-13 | Quyền rehearsal còn hiệu lực | Grant/cửa sổ/vai còn sống tới lúc mở lại; hết hạn thì quyết định mở lại không được ký ở bước 7 | Quyền/cửa sổ hết hiệu lực |
| C-14 | Không rò rỉ xuyên phạm vi | State/audit ngoài điểm chọn y nguyên baseline; không execution ngoài điểm chọn bị tác động | Tác động ngoài điểm chọn |

## 7. Quyết định mở lại hay giữ dừng

- **Mở lại** chỉ khi: toàn bộ dòng §6 áp dụng đã PASS (gap không phải UNKNOWN chưa reconcile có thể được authority disposition tường minh thành residual của rehearsal — khi đó rehearsal không được trình bày là PASS toàn bộ; ngoại lệ residual này không áp cho C-4: UNKNOWN treo, dù đã ghi hồ sơ/disposition residual, vẫn chặn mở lại phần liên quan cho tới khi reconcile có kết quả ở nhánh 1/2), authority chấp thuận tường minh bằng tên, và cửa sổ/quyền còn hiệu lực (C-13).
- **Giữ dừng** trong mọi trường hợp còn lại. Giữ dừng không phải thất bại phải che giấu: hồ sơ ghi lý do, hạng mục còn mở, chủ sở hữu disposition tiếp theo và điều kiện để xét mở lại sau này.
- Không ai tự mở lại khi đã chạm điều kiện dừng (T03 của `docs/sprint-plans/sprint-39.md:23` áp cùng nguyên tắc, xem dossier T01 §5).
- Mở lại rehearsal ≠ GO pilot; sau rehearsal, pilot vẫn NO-GO cho tới quyết định GO riêng (dossier T01 §7 bước 5).

## 8. Tiêu chí halt (dừng ngay mọi bước mutation)

Bất kỳ vai nào (operator, observer, authority) cũng halt được. Halt nghĩa là: dừng mutation, giữ tiếp nhận đang dừng, bảo toàn dữ liệu/audit để kiểm tra, ghi halt log; không tự khôi phục tiếp nhận. Chạm một tiêu chí dưới đây là halt, không cần "đủ nặng":

| # | Tiêu chí halt | Hành động ngay |
| --- | --- | --- |
| H-1 | Thiếu/rớt một entry E-1..E-12, vai vắng mặt, cửa sổ hết hạn | Không bắt đầu hoặc dừng tại chỗ; ghi mã E tương ứng |
| H-2 | Quyền bị mất/thu hồi, grant hết hiệu lực, identity không khớp vai đã ký | Dừng tiếp nhận phạm vi liên quan; không cấp lại quyền tại chỗ ngoài cơ chế đã ký |
| H-3 | Observer không đối chiếu được state/audit (không đọc được, snapshot mâu thuẫn không truy được) | Bảo toàn hiện trạng; không suy đoán để đi tiếp |
| H-4 | Quan sát double-commit, mutation nửa vời, hoặc rò rỉ xuyên tenant/phạm vi, hoặc ghi lọt qua cô lập | Đóng băng; ghi bằng chứng; thông báo authority + owners trước mọi thao tác tiếp theo |
| H-5 | UNKNOWN chưa reconcile được — kể cả đã ghi treo đầy đủ dữ kiện — hoặc không ghi treo được đầy đủ dữ kiện | Giữ treo; chặn mở lại phần liên quan; ghi hồ sơ treo chỉ bảo toàn bằng chứng, không thay thế reconcile có kết quả; không tự retry ngoài nhánh bước 4 đã ký |
| H-6 | Profile trôi khỏi pin đã ký mà chưa re-pin/chạy bù | Dừng mutation trên ô chịu tác động |
| H-7 | Gặp dữ liệu ngoài danh mục đã duyệt (E-5) hoặc workload ngoài điểm chọn/use case đã ký | Dừng chạm vào dữ liệu đó; thông báo owner dữ liệu |
| H-8 | Rollback point thiếu/sai digest, hoặc snapshot sau restore không khớp baseline entry | Không restore lần hai tự ý; giữ nguyên hiện trạng để disposition |
| H-9 | Mất liên lạc với authority hoặc cửa sổ không còn người trực có thẩm quyền | Giữ dừng; không mở lại, không đi tiếp bước mutation |
| H-10 | Bất đồng vai về trạng thái hiện tại không giải quyết được bằng snapshot observer | Snapshot observer là mốc sự thật cho lần chạy; bất đồng còn lại ghi hồ sơ và giữ dừng |

**Tiếp tục sau halt** chỉ bằng entry lại: kiểm lại toàn bộ E-1..E-12 (đặc biệt ô đã gây halt), authority chấp thuận tiếp tục tường minh, và ghi rõ halt trước truy được tới quyết định tiếp tục. Kết quả lần chạy bị halt được ghi `HALTED`/`BLOCKED` với lý do — không ghi PASS.

## 9. Evidence của lần chạy (đầu ra tối thiểu khi live được phép)

Hồ sơ lần chạy live (không thuộc prep này) phải chứa tối thiểu: quyền rehearsal đã ký (E-1), danh sách vai (E-2/E-3), mô tả điểm chọn + fixture (E-4/E-5), manifest pilot profile (E-6), lựa chọn đường rollback/restore + digest (E-8), baseline và mọi snapshot observer theo bước, danh sách pending đóng băng, log reconcile từng `request_key`, checklist §6 đã ký từng dòng, halt log (nếu có), quyết định mở lại hoặc giữ dừng của authority, xác nhận teardown/thu hồi quyền. Trường được lưu tuân theo danh mục owner dữ liệu (E-5/B-03); thiếu trường nào so danh sách này thì lần chạy là BLOCKED, không phải PASS một phần.

## 10. Ánh xạ BLOCKER của dossier T01 vào cửa vào

Trạng thái tại prep này: mọi BLOCKER dưới đây vẫn mở trong nguồn đã đọc (dossier T01 §6) — bảng này chỉ nói ô nào phải mở trước khi bước live tương ứng được chạy.

| BLOCKER | Ô entry liên quan | Bước live bị chặn cho tới khi mở |
| --- | --- | --- |
| B-01 đối tác/use case/workload | E-4, E-5 | Chọn điểm diễn tập |
| B-02 sponsor nghiệp vụ ký phạm vi | E-1, E-4 | Duyệt phạm vi rehearsal |
| B-03 owner dữ liệu + danh mục evidence | E-5, E-9, C-11 | Tạo fixture, lưu hồ sơ |
| B-04 operator/authority chưa chỉ định | E-2, E-3 | Mọi bước live; quyết định mở lại |
| B-05 người thật/tư cách đại diện | E-2, vai phê duyệt §2 | Decide trong kịch bản (nếu có) |
| B-06 môi trường/pilot profile | E-6, E-8 | Preflight, rollback/restore |
| B-07 quyền chưa cấp; tách rehearsal khỏi GO | E-1 | Mọi bước live |
| B-08 điều kiện dừng/mở lại + cửa sổ chưa ký | E-7, E-12, §7–§8 | Mở lại, tiếp tục sau halt |
| B-09 tiền đề S38/M4 chưa truy được đã duyệt | E-10 | Claim kết quả rehearsal theo ô M3/M4 |
| B-10 phạm vi audit pilot | E-9, C-9, C-10 | Ký §6 cho phần audit |
| B-11 X-01 KO-ACL chưa kiểm | E-10 | Mọi claim ACL của rehearsal |
| B-12 traverse chưa chạy trên candidate đã pin | E-10 | Kịch bản dùng traversal |

## 11. Ranh giới không làm trong prep này và bước tiếp theo

- Không chạy rehearsal live, không tạo fixture thật, không cấp quyền thật, không bật môi trường, không liên hệ đối tác/người tham gia.
- Không làm S39-T03 (evidence thực địa), không S39-T04 (DX test), không lập S39-T05 dossier.
- Không tự quyết OD-M5-02, không tự điền tên người/tổ chức vào ô BLOCKER, không đặt gate số, không nâng claim F09 partial hay X-01 `NOT_CHECKED`, không suy diễn PASS cho traverse.
- Bước tiếp theo thuộc assignment riêng: khi OD-M5-02 cấp quyền rehearsal, một lần chạy live route F dùng thủ tục này (kèm hồ sơ §9) mới được xét; kết quả live đó là đầu vào, không thay thế, quyết định GO pilot của T03.

## 12. Kiểm chứng của prep

- Thủ tục đối chiếu trực tiếp với sprint-39 T02/OD-M5-02, dossier T01 §4–§7 + B-01..B-12, và semantics S38-T05 (ba ca restart/lỗi) / S38-T06 (default rollback không restore, pending pin qua upgrade) tại base `c161c47`; không chạy lại vector S38, không bật môi trường/quyền thật nào.
- Kiểm bao phủ bằng lệnh đếm trên chính file này được ghi trong record `S39-T02-A1.md` (số nhãn PREREQ, mục bắt buộc §3/§6/§8, mã B và mã C/H/E).
- Giới hạn: "chưa chỉ định/chưa ký" là kết luận theo nguồn trong repo tại base (như dossier T01 §8); quyết định ngoài repo phải được ghi vào repo/plan mới truy được trước khi mở khoá BLOCKER tương ứng.
